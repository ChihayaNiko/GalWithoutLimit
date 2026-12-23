from unittest import TestCase
from src.rag import RagEngine
from src.evolution import replay


class StoryRetrieval(TestCase):
    def test_unrelated_is_empty(self):
        book = {"s": [["甲", "我们在车站等车。"], ["乙", "我带了雨伞。"]]}
        self.assertEqual(
            RagEngine(None).search(book, [("s", 1, 2)], [], "火星探测器的发射日期"), []
        )

    def test_plan(self):
        from src.story_query import understand

        q = understand("带她完成当时未兑现的约定", ["阿梨"])
        self.assertEqual(q.people, ("阿梨",))
        self.assertIn("promise", q.intents)
        self.assertGreater(len(q.queries), 1)
        self.assertEqual(understand("她还记得吗", ["阿梨", "小舟"]).people, ())
        ja = understand("彼女との最初の約束", ["葵"])
        self.assertIn("promise", ja.intents)
        self.assertEqual(ja.time, "early")

    def test_context(self):
        from src.story_context import pack

        rows = [dict(id=str(i), text="长对白" * 120 + str(i)) for i in range(60)]
        for mode in ("side", "after"):
            data, stats = pack(
                mode,
                {
                    "tail": rows,
                    "related": rows[::-1],
                    "notes": rows,
                    "recent": ["一起回家"] * 12,
                },
                None,
                1200,
            )
            self.assertLessEqual(stats["used"], 1200)
            self.assertTrue(data["related"])
            texts = [r["text"] for k in ("related", "tail", "notes") for r in data[k]]
            self.assertEqual(len(texts), len(set(texts)))
            self.assertEqual(data["recent"], ["一起回家"])

    def test_lifecycle(self):
        def entry(kind, topic="灯塔"):
            return dict(
                kind=kind, name="甲", topic=topic, text=kind + topic, quote=kind + topic
            )

        for start, progress, finish, key in [
            ("约定", "推进约定", "取消约定", "promises"),
            ("伏笔", "推进伏笔", "回收伏笔", "threads"),
        ]:
            prefix = [[entry(start)], [entry(progress)]]
            state = replay(prefix)["states"]["甲"]
            self.assertEqual(state[key]["灯塔"]["turn"], 2)
            closed = replay(prefix + [[entry(finish)]])["states"]["甲"]
            self.assertFalse(closed[key])
            self.assertEqual(closed["closed"][-1]["kind"], finish)
            self.assertIn("灯塔", replay(prefix)["states"]["甲"][key])
            with self.assertRaises(ValueError):
                replay([[entry(finish)]])

    def test_evidence_plans_and_private_actor(self):
        from test.test_play import Play

        f = Play("test_after")
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.results["scene-writer"]["lines"][0]["text"] = "旧信藏在钟楼里。"
        f.results["续写事件提取"] = {
            "events": [
                dict(
                    name="甲",
                    kind="伏笔",
                    topic="旧信",
                    quote="旧信藏在钟楼里",
                    text="旧信藏在钟楼里",
                )
            ]
        }
        first = f.turn(f.start())
        f.calls.clear()
        f.results["续写事件提取"] = {"events": []}
        result = f.call(
            "play-turn",
            **first["ref"],
            actors=["甲", "乙"],
            wish="那条线索呢",
            send=True,
        )
        contexts = {
            name: data["context"] for name, data in f.calls if "context" in data
        }
        for role in (
            "game-master",
            "scene-writer",
            "narrative-director",
            "canon-editor",
        ):
            self.assertIn("旧信", str(contexts[role]["threads"]))
            self.assertTrue(contexts[role]["citations"])
        for role, data in f.calls:
            if (
                role == "character-simulator"
                and data["context"]["self"]["name"] == "乙"
            ):
                self.assertNotIn("钟楼", str(data))
        report = result["turn"]["trace"][0]["retrieval"]
        self.assertNotIn("旧信", str(report))
        self.assertGreater(len(set(v["budget"] for v in report["roles"].values())), 1)

    def test_dense_negative(self):
        from test.rag_support import HAS_E5

        if not HAS_E5:
            self.skipTest("requires E5")
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from src.story_index import StoryIndex

        with TemporaryDirectory() as d:
            idx = StoryIndex(Path(d) / "index")
            book = {"s": [["甲", "我们在车站等车。"], ["乙", "我带了雨伞。"]]}
            idx.build(book)
            self.assertTrue(idx.ready)
            self.assertEqual(
                RagEngine(idx).search(book, [("s", 1, 2)], [], "火星探测器的发射日期"),
                [],
            )

    def test_thread_save_roundtrip(self):
        from test.test_gwl import Packages

        f = Packages("test_after_other_device")
        f.setUp()
        self.addCleanup(f.doCleanups)

        def step(ref, kind, text):
            f.player.results["scene-writer"]["lines"][0]["text"] = text
            f.player.results["续写事件提取"] = {
                "events": [
                    dict(name="甲", kind=kind, topic="怀表", quote=text, text=text)
                ]
            }
            return f.turn(ref)["ref"]

        ref = step(f.after(), "伏笔", "发现神秘怀表")
        second = f.read(f.export(ref))["ref"]
        done = step(second, "回收伏笔", "怀表的主人找到了")
        imported = f.read(f.export(done))
        closed = replay([turn["events"] for turn in imported["turns"]])["states"]["甲"]
        self.assertFalse(closed["threads"])
        self.assertEqual(closed["closed"][-1]["ref"], 1)
        original = f.read(f.export(ref))
        self.assertIn(
            "怀表",
            replay([turn["events"] for turn in original["turns"]])["states"]["甲"][
                "threads"
            ],
        )

    def test_multi_scene_abstention(self):
        from test.rag_support import HAS_E5

        if not HAS_E5:
            self.skipTest("requires E5")
        from src.eval_rag import BOOK
        from src.story_index import StoryIndex
        from tempfile import TemporaryDirectory
        from pathlib import Path

        with TemporaryDirectory() as d:
            idx = StoryIndex(Path(d) / "index")
            idx.build(BOOK)
            for q in (
                "火星探测器的发射日期",
                "量子计算机的芯片制程",
                "图书馆借书证过期",
            ):
                with self.subTest(q=q):
                    self.assertEqual(
                        RagEngine(idx).search(
                            BOOK, [(k, 1, 1) for k in list(BOOK)[:-2]], [], q
                        ),
                        [],
                    )

    def test_relationship_intent_prefers_specific_change(self):
        book = {"a": [["甲", "她向我告白了。"]], "b": [["乙", "我们终于冰释前嫌。"]]}
        results = RagEngine(None).search(
            book, [("a", 1, 1), ("b", 1, 1)], [], "为什么他们和好了？"
        )
        self.assertTrue(results)
        self.assertEqual(results[0]["scene"], "b")
        self.assertEqual(results[0]["confidence"], "context")

    def test_author_budget_tokenizer(self):
        from src.story_context import author_context
        from types import SimpleNamespace

        class Tokenizer:
            def encode(self, text, add_special_tokens):
                return SimpleNamespace(ids=range(len(text)))

        related = [dict(id=str(i), text="原文" * 100 + str(i)) for i in range(20)]
        citations = [dict(id=r["id"], refs=[r["id"]]) for r in related]
        materials, reports = author_context(
            "after",
            dict(related=related, tail=[], recent=[], notes=[], threads=[], facts=[]),
            Tokenizer(),
            citations,
        )
        for role, m in materials.items():
            report = reports[role]
            self.assertLessEqual(report["used"], report["budget"])
            self.assertEqual([r["id"] for r in m["citations"]], report["hits"])
            self.assertEqual([r["id"] for r in m["related"]], report["hits"])
            self.assertEqual(report["unit"], "e5_tokens")
