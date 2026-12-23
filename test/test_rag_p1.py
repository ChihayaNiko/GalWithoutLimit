import sqlite3
from unittest import TestCase
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from contextlib import closing
from src.story_index import StoryIndex
from src.rag import RagEngine


class P1(TestCase):
    def test_large_route(self):
        with (
            TemporaryDirectory() as tmp,
            patch("src.story_index.shared_encoder", side_effect=ImportError),
        ):
            idx = StoryIndex(Path(tmp) / "idx")
            lines = [["甲", "日常问候"] for _ in range(3600)]
            lines[1800] = ["乙", "暗号 ZK1977"]
            lines[2200] = ["丙", "暗号 禁止出现"]
            book = {"s": lines}
            idx.build(book)
            engine = RagEngine(idx)
            ranges = [("s", 1, 2100), ("s", 2300, 3500)]
            hits = engine.search(book, ranges, [], "ZK1977")
            self.assertIn("ZK1977", str(hits))
            self.assertLess(engine.stats["selected"], 1500)
            self.assertNotIn("禁止出现", str(engine.search(book, ranges, [], "暗号")))
            lines[1800] = ["乙", "新暗号 ZK2099"]
            self.assertIn("ZK2099", str(engine.search(book, ranges, [], "ZK2099")))
            self.assertFalse(engine.search(book, ranges, [], "ZK1977"))
            idx.build(book)
            with closing(sqlite3.connect(idx.path)) as db:
                self.assertEqual(
                    db.execute("SELECT count(*) FROM rag_pages").fetchone()[0], 38
                )
            idx.build({})
            with closing(sqlite3.connect(idx.path)) as db:
                self.assertEqual(
                    db.execute("SELECT count(*) FROM rag_pages").fetchone()[0], 0
                )

    def test_links(self):
        from src.story_graph import traverse

        rows = [
            dict(
                id="a",
                kind="约定",
                scene="s",
                line=1,
                text="约好看烟花",
                people=["甲"],
                fact_id=1,
            ),
            dict(
                id="b",
                kind="事件",
                scene="s",
                line=2,
                text="因为大雨所以祭典延期",
                people=["甲"],
                fact_id=2,
                related=1,
            ),
            dict(
                id="c",
                kind="事件",
                scene="s",
                line=3,
                text="秘密祭典",
                known=["乙"],
                related=2,
            ),
            dict(id="d", kind="事件", scene="s", line=4, text="未来祭典", related=2),
        ]
        links = traverse(rows, [("s", 1, 3)], ["甲"], "祭典为什么延期")
        self.assertIn("a", str(links))
        self.assertIn("b", str(links))
        self.assertNotIn("秘密", str(links))
        self.assertNotIn("未来", str(links))
        self.assertTrue(any(x["type"] == "原因" for x in links))
        self.assertTrue(any(x["type"] == "关联" for x in links))
        self.assertFalse(traverse(rows, [("s", 1, 3)], ["甲"], "宇宙飞船"))

    def test_character_isolation(self):
        from src.story_access import personal_recall
        from types import SimpleNamespace

        w = SimpleNamespace(
            book={
                "a": [
                    ["甲", "曾经去灯塔"],
                    ["乙", "灯塔秘密"],
                    ["甲", "灯塔口令"],
                    ["甲", "未来灯塔"],
                ]
            },
            ranges=[("a", 1, 3)],
            view=SimpleNamespace(canonical=lambda x: x),
        )
        gate = SimpleNamespace(blocked={("a", 3)}, safe=lambda t: True)
        result = personal_recall(w, "甲", "灯塔", gate)
        self.assertIn("曾经", str(result))
        for t in ("秘密", "口令", "未来"):
            self.assertNotIn(t, str(result))

    def test_diagnostics_and_cache(self):
        from src.story_index import query_vector
        from unittest.mock import Mock

        idx = StoryIndex(Path("unused"))
        idx.encoder = Mock()
        idx.encoder.queries.return_value = [b"one"]
        self.assertEqual(query_vector(idx, "私密查询"), b"one")
        self.assertEqual(query_vector(idx, "私密查询"), b"one")
        self.assertEqual(idx.encoder.queries.call_count, 1)
        idx.encoder = Mock()
        idx.encoder.queries.return_value = [b"two"]
        self.assertEqual(query_vector(idx, "私密查询"), b"two")

    def test_role_channels(self):
        from src.story_access import restrict_tools

        scope = {
            "world.get_snapshot": [],
            "character.get_self": [],
            "stage.get_lines": [],
        }
        self.assertEqual(
            set(restrict_tools("canon-editor", scope)), {"world.get_snapshot"}
        )
        self.assertEqual(
            set(restrict_tools("presentation-director", scope)), {"stage.get_lines"}
        )
        self.assertEqual(
            set(restrict_tools("character-simulator", scope)), {"character.get_self"}
        )
        self.assertFalse(restrict_tools("unknown", scope))

    def test_evaluation(self):
        from src.eval_routes import evaluate, synthetic

        book, cases = synthetic(3000)
        result = evaluate(book, cases, compare=True)
        for mode in ("indexed", "baseline"):
            self.assertEqual(result[mode]["top1"], 6)
            self.assertEqual(result[mode]["leaks"], 0)
            self.assertEqual(result[mode]["false_positive"], 0)
        with self.assertRaises(ValueError):
            evaluate(book, [dict(query="bad", ranges=[["s", 1, 2]], gold=[["s", 3]])])

    def test_projection_has_no_hidden_endpoints(self):
        from src.story_graph import traverse

        rows = [
            dict(
                id="z",
                scene="s",
                line=1,
                kind="事件",
                text="隐藏",
                known=["乙"],
                fact_id=29,
            ),
            dict(
                id="p",
                scene="s",
                line=2,
                kind="变化",
                text="大雨导致车辆停运",
                related=29,
            ),
        ]
        links = traverse(rows, [("s", 1, 2)], ["甲"], "车辆停运")
        self.assertEqual([link["refs"] for link in links], [["p"]])
        self.assertEqual(links[0]["cause"], "大雨")
        self.assertEqual(links[0]["effect"], "车辆停运")

    def test_play_graph_and_actor_tools(self):
        from test.test_play import Play

        f = Play("test_after")
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.book["雨天"][0][1] = "因为大雨所以车辆停运"
        output = f.call(
            "play-turn",
            **f.start(),
            actors=["甲", "乙"],
            wish="为什么车辆停运",
            send=True,
        )
        self.assertTrue(output["turn"]["trace"][0]["retrieval"]["graph"])
        for role, task in f.calls:
            if role == "narrative-director":
                self.assertEqual(task["context"]["links"][0]["cause"], "大雨")
            if role == "character-simulator":
                self.assertNotIn("links", task["context"])

    def test_full_fallback_and_page_consistency(self):
        with (
            TemporaryDirectory() as tmp,
            patch("src.story_index.shared_encoder", side_effect=ImportError),
        ):
            idx = StoryIndex(Path(tmp) / "idx")
            book = {"s": [["甲", "山间星光"] for i in range(1800)]}
            book["s"][872] = ["乙", "独一无二的吊坠"]
            idx.build(book)
            engine = RagEngine(idx)
            with closing(sqlite3.connect(idx.path)) as db:
                db.execute("VACUUM")
                self.assertIn(
                    "吊坠", str(engine.search(book, [("s", 1, 1800)], [], "吊坠"))
                )
                db.execute("DROP TABLE rag_words")
            self.assertIn(
                "吊坠", str(engine.search(book, [("s", 1, 1800)], [], "吊坠"))
            )
            self.assertFalse(engine.stats["accelerated"])
            idx.build(book)
            self.assertIn(
                "吊坠", str(engine.search(book, [("s", 1, 1800)], [], "吊坠"))
            )
            self.assertTrue(engine.stats["accelerated"])

    def test_dense_only_page_and_cutoff(self):
        from test.test_rag import encode, load_distance

        with (
            TemporaryDirectory() as tmp,
            patch("src.story_index.load_vec", load_distance),
        ):
            idx = StoryIndex(Path(tmp) / "idx")
            lines = [["甲", "今天一起回家"] for _ in range(3600)]
            lines[1920:2016] = [["乙", "医生正在值班"]] * 96
            lines[2880:2976] = [["丙", "医生未读秘密"]] * 96
            book = {"s": lines}
            idx.build(book, encode)
            engine = RagEngine(idx)
            hits = engine.search(book, [("s", 1, 2850)], [], "治疗")
            self.assertTrue(engine.stats["accelerated"])
            self.assertIn("正在值班", str(hits))
            self.assertNotIn("未读秘密", str(hits))
            self.assertLess(engine.stats["selected"], 1000)

    def test_shrinking_across_page_boundary_removes_fts_entry(self):
        with (
            TemporaryDirectory() as tmp,
            patch("src.story_index.shared_encoder", side_effect=ImportError),
        ):
            idx = StoryIndex(Path(tmp) / "idx")
            book = {"s": [["甲", "旧车站"]] * 96 + [["乙", "ZK7091"]]}
            idx.build(book)
            if not idx.state["fts5"]:
                self.skipTest("requires SQLite FTS5")
            with closing(sqlite3.connect(idx.path)) as db:
                query = "SELECT count(*) FROM rag_words WHERE rag_words MATCH 'zk7091'"
                self.assertEqual(db.execute(query).fetchone()[0], 1)
                book["s"].pop()
                idx.build(book)
                self.assertEqual(db.execute(query).fetchone()[0], 0)
                self.assertEqual(
                    db.execute("SELECT count(*) FROM rag_pages").fetchone()[0], 1
                )
                self.assertEqual(
                    db.execute("SELECT count(*) FROM rag_jobs").fetchone()[0], 0
                )
