import sqlite3
import struct
import tempfile
from contextlib import closing
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from src.rag import RagEngine
from src.story_index import StoryIndex
from test.test_rag import load_distance


class MultiIndex(TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.idx = StoryIndex(Path(folder.name) / "vectors.sqlite3")
        self.book = {
            "a": [["甲", "在这里等。"]] * 8
            + [["乙", "银色发夹"]]
            + [["乙", "回家"]] * 3
            + [["旁白", "翌日、駅前。"], ["甲", "未来秘密"]],
            "b": [["丙", "互斥秘密"]],
        }
        self.calls = []
        p = patch("src.story_index.load_vec", load_distance)
        p.start()
        self.addCleanup(p.stop)

    def encode(self, texts):
        self.calls.extend(texts)
        return [struct.pack("<ff", 1, 0) for _ in texts]

    def test_migrate_resume_and_force(self):
        with closing(sqlite3.connect(self.idx.path)) as db:
            db.execute(
                "CREATE TABLE memories(scene TEXT,first INTEGER,last INTEGER,body TEXT,digest TEXT,vector BLOB)"
            )
        self.idx.build(self.book, self.encode)
        with closing(self.idx.connect()) as db:
            self.assertEqual(
                {x[0] for x in db.execute("SELECT DISTINCT level FROM rag_chunks")},
                {0, 1, 2, 3},
            )
            self.assertFalse(
                db.execute(
                    "SELECT 1 FROM sqlite_master WHERE name='memories'"
                ).fetchone()
            )
        self.calls.clear()
        StoryIndex(self.idx.path).build(self.book, self.encode)
        self.assertEqual(self.calls, [])
        self.book["a"][0][1] = "修正内容"
        self.idx.build(self.book, self.encode)
        self.assertNotIn("互斥秘密", str(self.calls))
        self.assertNotIn("未来秘密", str(self.calls))
        del self.book["b"]
        self.idx.build(self.book, self.encode, force=True)
        self.assertIn("未来秘密", str(self.calls))
        self.assertEqual(self.idx.search("b", 1, "秘密"), [])

    def test_rollback_interrupted_scene(self):
        def fail(texts):
            if "互斥" in str(texts):
                raise RuntimeError("interrupted")
            return self.encode(texts)

        with self.assertRaises(RuntimeError):
            self.idx.build(self.book, fail)
        self.calls.clear()
        self.idx.build(self.book, self.encode)
        self.assertNotIn("发夹", str(self.calls))
        self.assertIn("互斥", str(self.calls))

    def test_window_and_dedup(self):
        for idx in (None, self.idx):
            if idx:
                idx.build(self.book, self.encode)
            hits = RagEngine(idx).search(self.book, [("a", 3, 12)], [], "银色发夹")
            self.assertEqual(sum("发夹" in h["text"] for h in hits), 1)
            self.assertNotIn("秘密", str(hits))
            self.assertTrue(all(h["first"] >= 3 and h["last"] <= 12 for h in hits))
            self.assertIn("回家", hits[0]["text"])
            self.assertIn("等", hits[0]["text"])

    def test_offline_lexical_store(self):
        with patch("src.story_index.shared_encoder", side_effect=ImportError):
            self.idx.build(self.book)
        self.assertFalse(self.idx.ready)
        self.assertTrue(self.idx.available)
        self.assertIn(
            "发夹",
            RagEngine(self.idx).search(self.book, [("a", 1, 12)], [], "发夹")[0][
                "text"
            ],
        )

    def test_gap_transition_and_overlap(self):
        book = {
            "shared": [
                ["甲", "未选秘密"],
                ["乙", "在天台等我。"],
                ["甲", "天台见。"],
                ["乙", "好。"],
                ["旁白", "翌日、雨。"],
                ["乙", "新的场景"],
                ["丙", "互斥秘密"],
                ["乙", "归来"],
                ["丙", "未来秘密"],
            ]
        }
        self.idx.build(book, self.encode)
        for idx in (None, self.idx):
            hits = RagEngine(idx).search(
                book, [("shared", 2, 6), ("shared", 8, 8)], [], "天台", 4
            )
            self.assertNotIn("秘密", str(hits))
            self.assertEqual(sum("天台" in h["text"] for h in hits), 1)
            self.assertTrue(all(not (h["first"] < 5 <= h["last"]) for h in hits))

    def test_retrieve_scoped_facts(self):
        from types import SimpleNamespace
        from src.identity import Perspective

        view = Perspective(self.book, "a", 9)
        world = SimpleNamespace(view=view, book=self.book, turns=[], ranges=view.ranges)
        rows = [
            dict(kind="原文", scene="a", line=i, id=str(i), text=t)
            for i, (_, t) in enumerate(self.book["a"][:9], 1)
        ]
        rows.extend(
            [
                dict(
                    kind="约定",
                    scene="a",
                    line=9,
                    lines=[1, 9],
                    id="ok",
                    text="约好看流星雨",
                ),
                dict(
                    kind="事件",
                    scene="a",
                    line=9,
                    lines=[1, 10],
                    id="bad",
                    text="未来流星雨",
                ),
            ]
        )
        hits, trace = RagEngine(None).for_play(world, "流星雨", ["甲"], rows)
        self.assertEqual(hits, [dict(id="ok", text="约好看流星雨")])
        self.assertEqual(trace["levels"], [4])
