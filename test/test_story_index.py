import struct
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from src.live_reader import Matcher
from test.rag_support import HAS_VEC
from src.story_index import StoryIndex


class MemoryTest(TestCase):
    def test_ambiguous_and_repeated(self):
        m = Matcher(
            {"A": [["乙", "第一段落"], ["乙", "相同对白"]], "B": [["甲", "相同对白"]]}
        )
        self.assertIsNone(m.match("相同对白"))
        self.assertEqual(m.match("第一段落"), ("A", 1))
        self.assertIsNone(m.match("第一段落"))
        self.assertEqual(m.match("相同对白"), ("A", 2))

    @skipUnless(HAS_VEC, "requires sqlite-vec")
    def test_resume_and_scope(self):
        encoded = []

        def encode(rows):
            encoded.extend(rows)
            return [struct.pack("<ff", 1, 0) for _ in rows]

        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "rag.db"
            book = {"a": [["人", str(i)] for i in range(36)], "b": [["人", "其他路线"]]}
            db = StoryIndex(path)
            db.build(book, encode)
            self.assertEqual(len(encoded), 3)
            db = StoryIndex(path)
            db.build(book, encode)
            self.assertEqual(len(encoded), 3)
            self.assertEqual(db.search("a", 5, "问"), [])
            self.assertEqual([r["last"] for r in db.search("a", 35, "问")], [24])
            encoded.clear()
            del book["b"]
            book["a"][0][1] = "新文本"
            db.build(book, encode)
            self.assertEqual(len(encoded), 1)
            self.assertEqual(db.search("b", 10, "问"), [])
