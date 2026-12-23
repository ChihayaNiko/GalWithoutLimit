from contextlib import closing
import struct
from pathlib import Path
from types import SimpleNamespace
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from src import reading
from src.knowledge import Knowledge
from test.rag_support import HAS_VEC
from src.story_index import StoryIndex, search_path
from src.worldlines import World


def edge(key, target, *requires):
    return dict(id=key, label="选择" + key, to=target, requires=list(requires))


class Worlds(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.book = {
            "开头": [["甲", "共同的船票"], ["乙", "出发"]],
            "混合": [["丙", "互斥标记"], ["甲", "甲线独有"], ["甲", "未来标记"]],
            "尾声": [["乙", "下车"]],
            "结局": [["甲", "到家"], ["甲", "约定"]],
        }
        self.graph = dict(
            start="C",
            nodes={
                "C": dict(
                    scene="开头",
                    last=2,
                    next=[edge("a", "A"), edge("b", "B")],
                    facts=[dict(line=1, text="仅甲知情", known=["甲"])],
                ),
                "A": dict(scene="混合", first=2, last=3, next=[edge("aj", "J")]),
                "B": dict(scene="混合", last=1, next=[edge("bj", "J")]),
                "J": dict(
                    scene="尾声",
                    last=1,
                    next=[edge("ea", "E", "a"), edge("eb", "F", "b")],
                ),
                "E": dict(
                    scene="结局",
                    last=2,
                    facts=[
                        dict(
                            line=1,
                            pair=["甲", "乙"],
                            text="普通朋友",
                            known=["甲", "乙"],
                        ),
                        dict(
                            line=2, pair=["乙", "甲"], text="恋人", known=["甲", "乙"]
                        ),
                    ],
                ),
                "F": dict(scene="结局", last=1),
            },
        )
        self.knowledge = Knowledge(self.root / "knowledge.sqlite3")
        for target, value in [
            ("src.reading.library", lambda: self.book),
            ("src.reading.RUN", self.root),
            ("src.knowledge.legacy", self.knowledge),
            ("src.story_index.index", StoryIndex(self.root / "db")),
        ]:
            p = patch(target, value)
            p.start()
            self.addCleanup(p.stop)
        self.ref = reading.handle(
            dict(action="world-create", name="开始", graph=self.graph)
        )

    def call(self, action, **kw):
        return reading.handle(dict(self.ref, action=action, **kw), "fake")

    def step(self, **kw):
        self.ref = self.call("world-step", **kw)

    def finish(self):
        self.step(end=2)
        self.step(edge="a")
        self.step(end=3)
        self.step(edge="aj")
        self.step(edge="ea")
        self.step(end=2)

    def commit(self, paragraphs, events=None):
        with (
            patch("src.evolution.audit", return_value=[]),
            patch("src.evolution.extract_events", return_value=events or []),
        ):
            result = self.call("review", who="甲", wish="继续", paragraphs=paragraphs)
            self.ref = {k: result[k] for k in ("world", "revision")}

    def test_relation_history_is_explicit_and_scoped(self):
        self.finish()
        current = self.call("preview", who="甲", wish="甲乙现在的关系")
        self.assertNotIn("普通朋友", str(current))
        history = self.call("preview", who="甲", wish="甲乙最初的关系")
        memory = history["memory"]["原作已知事实与关系"]
        self.assertIn("最早记录：甲与乙：普通朋友", memory.replace("乙与甲", "甲与乙"))
        self.assertIn("当前记录：", memory)
        self.assertIn("恋人", memory)
        other = self.call("preview", who="乙", wish="最早的关系")
        self.assertNotIn("仅甲知情", str(other))

    def test_failed_cloud_extraction_does_not_commit(self):
        self.finish()
        with patch(
            "src.deepseek.DeepSeek.complete",
            side_effect=[dict(issues=[]), RuntimeError("超时")],
        ):
            with self.assertRaisesRegex(RuntimeError, "超时"):
                self.call("review", who="甲", wish="继续", paragraphs=["草稿"])
        reopened = World(self.root / "worldlines.sqlite3", self.book, self.ref)
        self.assertEqual(reopened.turns, [])

    def test_game_scope_and_graph_validation(self):
        other = SimpleNamespace(
            folder=self.root / "other",
            book=self.book,
            knowledge=self.knowledge,
            index=StoryIndex(self.root / "other.db"),
        )
        with patch("src.game_library.catalog.games", {"other": other}):
            with self.assertRaises(ValueError):
                self.call("world-open", game="other")
            self.assertEqual(
                reading.handle(dict(action="world-list", game="other"))["worlds"], []
            )
        self.graph["nodes"]["A"]["next"] = [edge("bad", "missing")]
        with self.assertRaises(ValueError):
            reading.handle(dict(action="world-create", name="无效", graph=self.graph))

    def test_cutoff_merge_and_choice_guard(self):
        with self.assertRaises(ValueError):
            self.step(edge="a")
        self.step(end=2)
        other = self.call("world-fork", at=2, name="B")
        self.step(edge="a")
        current = self.call(None, key="混合", n=3)
        self.assertNotIn("丙", current["cast"])
        self.assertEqual(current["context"], "甲：甲线独有")
        # Both matching lines are outside this route. Never pad with unrelated text.
        self.assertEqual(self.call("search", query="标记")["evidence"], [])
        matches = str(self.call("search", query="船票 甲线独有"))
        self.assertIn("共同的船票", matches)
        self.assertIn("甲线独有", matches)
        self.assertNotIn("互斥标记", matches)
        self.assertNotIn("未来标记", matches)
        with patch.object(
            reading.DeepSeek, "complete", return_value=dict(brief="笔记")
        ) as model:
            self.call("analyze", who="甲", wish="标记")
            prompt = str(model.call_args.args[2])
            self.assertIn("共同的船票", prompt)
            self.assertNotIn("互斥标记", prompt)
            self.assertNotIn("未来标记", prompt)
        self.step(end=3)
        self.step(edge="aj")
        with self.assertRaises(ValueError):
            self.step(edge="eb")
        self.assertEqual([o["id"] for o in self.call("world-open")["options"]], ["ea"])
        self.ref = other
        self.step(edge="b")
        self.step(edge="bj")
        self.assertNotIn("甲线独有", str(self.call("search", query="甲线")))
        self.assertEqual([o["id"] for o in self.call("world-open")["options"]], ["eb"])
        self.ref = self.call("world-fork", name="最初", at=1)
        self.assertEqual(self.call("world-open")["n"], 1)
        self.assertNotIn("出发", str(self.call("search", query="出发")))

    def test_relationship_and_actor_permissions(self):
        self.finish()
        snapshot = self.call("world-open")
        self.assertTrue(snapshot["ending"])
        self.assertEqual([c["edge"] for c in snapshot["choices"]], ["a", "aj", "ea"])
        memory = str(self.call("preview", who="乙", wish="继续"))
        self.assertIn("恋人", memory)
        self.assertNotIn("普通朋友", memory)
        self.assertNotIn("仅甲知情", memory)
        with patch("src.evolution.decide", return_value="等待") as model:
            self.call("decide", who="甲", actors=["甲", "乙"], wish="仅甲知情")
            a, b = model.call_args_list
            self.assertIn("仅甲知情", a.args[1])
            self.assertNotIn("仅甲知情", b.args[1])
            self.assertIn("恋人", b.args[1])
            self.assertNotIn("仅甲知情", b.args[2])

    def test_history_send_rewind_and_isolation(self):
        self.finish()
        clean = self.call("world-fork", at=self.ref["revision"], name="同位置")
        self.commit(
            ["灯塔的钥匙"],
            [dict(name="甲", kind="重要经历", quote="钥匙", text="收藏钥匙")],
        )
        self.commit(["风" * 750] * 3)
        self.commit(["雨" * 750] * 3)
        self.commit(
            ["独自搬家"], [dict(name="甲", kind="目标", quote="搬家", text="搬家")]
        )
        req = dict(who="甲", wish="灯塔", brief="约定")
        payload = self.call("preview", **req)
        self.assertLessEqual(len(payload["history"]), 3600)
        self.assertNotIn("钥匙", payload["history"])
        self.assertIn("灯塔的钥匙", str(payload["memory"]))
        with patch(
            "src.continuation.DeepSeek.complete", return_value=dict(paragraphs=["出门"])
        ) as model:
            with self.assertRaises(ValueError):
                self.call("write", send=True, confirmed={}, **req)
            model.assert_not_called()
            self.call("write", send=True, confirmed=payload, **req)
            sent = model.call_args.args[2]
            self.assertIn("恋人", str(sent))
            self.assertIn("收藏钥匙", str(sent))
            self.assertNotIn("互斥标记", str(sent))
        parent = self.ref
        self.ref = self.call("world-fork", at=parent["revision"] - 1, name="回退")
        for result in (
            self.call("preview", **req),
            self.call("search", query="搬家"),
            self.call("evolution"),
        ):
            self.assertNotIn("搬家", str(result))
        self.assertIn("收藏钥匙", str(self.call("evolution")))
        self.ref = parent
        self.assertIn("搬家", str(self.call("evolution")))
        self.call("world-delete")
        self.ref = clean
        self.assertNotIn("钥匙", str(self.call("preview", **req)))
        self.assertFalse(self.call("world-open")["turns"])

    @skipUnless(HAS_VEC, "requires sqlite-vec")
    def test_semantic_continuation_recall_follows_fork(self):
        self.finish()
        index = StoryIndex(self.root / "v.db")

        def encode(rows):
            return [
                (
                    struct.pack("<ff", 1, 0)
                    if "灯塔" in p or "导航" in p
                    else struct.pack("<ff", 0, 1)
                )
                for p in rows
            ]

        index.build(self.book, encode)
        with patch("src.story_index.index", index):
            before = self.ref["revision"]
            self.commit(["灯塔亮了"])
            self.commit(["雨" * 750] * 3)
            self.commit(["风" * 750] * 3)
            self.assertIn("灯塔亮了", str(self.call("preview", who="甲", wish="导航")))
            parent = self.ref
            self.ref = self.call("world-fork", name="复制", at=before + 1)
            self.assertIn("灯塔亮了", str(self.call("search", query="导航")))
            self.ref = parent
            self.ref = self.call("world-fork", name="撤回", at=before)
            self.assertNotIn("灯塔亮了", str(self.call("search", query="导航")))

    def test_stale_revision_source_and_untrusted_history(self):
        stale = World(self.root / "worldlines.sqlite3", self.book, self.ref)
        self.step(end=2)
        with self.assertRaises(ValueError):
            stale.append(dict(node="C", end=2))
        for param in (dict(history="其他线"), dict(ledger=[]), dict(route={})):
            with self.assertRaises(ValueError):
                self.call("preview", who="甲", **param)
        with patch(
            "src.evolution.review",
            return_value=dict(issues=["拒绝"], events=[], paragraphs=["草稿"]),
        ):
            self.call("review", who="甲", wish="继续", paragraphs=["草稿"])
        self.assertFalse(self.call("world-open")["turns"])
        self.book["开头"][0][1] = "重扫结果"
        with self.assertRaises(ValueError):
            self.call("search", query="开头")

    def test_knowledge_window_excluding_wrong_branch(self):
        self.step(end=2)
        self.step(edge="a")
        self.step(end=3)
        self.knowledge.sync(self.book)
        with closing(self.knowledge.connect()) as db, db:
            db.execute(
                "INSERT INTO notes VALUES(?,?,?,?,?,?,?)",
                ("混合", 1, "事件", "[]", "串线笔记", "[2]", "test"),
            )
        self.assertNotIn("串线笔记", str(self.call("knowledge")))
        self.assertIn("串线笔记", str(self.knowledge.read("混合", 3)))

    @skipUnless(HAS_VEC, "requires sqlite-vec")
    def test_vectors_filtered_before_limit_and_stale_text(self):
        index = StoryIndex(self.root / "v.db")
        book = {
            "mixed": [
                ["甲", text] for text in ["其他"] * 60 + ["本线"] * 6 + ["以后"] * 6
            ]
        }
        index.build(book, lambda rows: [struct.pack("<ff", 1, 0)] * len(rows))
        hits = search_path(index, book, [("mixed", 61, 67)], [], "查询", 1)
        self.assertIn("本线", hits[0]["text"])
        book["mixed"][60][1] = "已更新"
        self.assertIn(
            "已更新", str(search_path(index, book, [("mixed", 61, 66)], [], "查询"))
        )
