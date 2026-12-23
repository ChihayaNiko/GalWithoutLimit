import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from src.game_library import Catalog, Game
from src.game_sources import scan
from src.reading import handle
from test.rag_support import HAS_E5


class LibraryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.catalog = Catalog(self.root / "db")

    def make(self, name, file, text):
        path = self.root / name
        path.mkdir()
        (path / file).write_text(text, encoding="utf8")
        game = self.catalog.register(path, start=False)
        game.book, game.report = scan(path)
        return game

    def test_scripts(self):
        a = self.make(
            "晴空",
            "story.rpy",
            'define a = Character("阿青")\nlabel start:\n    a "你好。"\n    "天亮了。"',
        )
        b = self.make(
            "山川", "story.ks", "*start\n【阿林】\n欢迎回来。[p]\n@jump target=abc"
        )
        self.assertEqual(
            a.book["story.rpy"], [["阿青", "你好。"], ["旁白", "天亮了。"]]
        )
        self.assertEqual(b.book["story.ks"], [["阿林", "欢迎回来。"]])

    def test_same_name_separate_games(self):
        a = self.make("甲", "main.txt", "小林：第一本书")
        b = self.make("乙", "main.txt", "小林：第二本书")
        self.assertNotEqual(a.index.path, b.index.path)
        with (
            patch("src.game_library.catalog", self.catalog),
            patch("src.reading.library", return_value={}),
        ):
            for g in (a, b):
                data = handle(dict(game=g.id, key="main.txt", n=1))
                self.assertEqual(data["context"], "小林：" + g.book["main.txt"][0][1])
            with self.assertRaises(ValueError):
                handle(dict(game="../../outside"))

    def test_ocr_replay(self):
        game = self.make("归途", "data.xp3", "opaque")
        self.assertFalse(game.book)
        self.assertEqual(game.report["packed"], 1)
        for i in range(2):
            game.record("「一起出发」", 123, "session", "甲")
        restored = Game(game.source, self.catalog.base)
        self.assertEqual(restored.book, {"OCR · session": [["甲", "「一起出发」"]]})
        self.assertTrue(game.pending.is_set())

    @unittest.skipUnless(
        HAS_E5,
        "requires index setup",
    )
    def test_background_search(self):
        import time

        games = []
        try:
            for title in ["花园", "公园"]:
                path = self.root / title
                path.mkdir()
                (path / "main.txt").write_text(
                    (title + "：今天去" + title + "。\n") * 6, encoding="utf8"
                )
                games.append(self.catalog.register(path))
            with (
                patch("src.game_library.catalog", self.catalog),
                patch("src.reading.library", return_value={}),
            ):
                for g in games:
                    for _ in range(200):
                        if g.index.state["stage"] == "索引就绪":
                            break
                        time.sleep(0.05)
                    self.assertEqual(g.index.state["count"], 1)
                    result = handle(
                        dict(
                            game=g.id,
                            key="main.txt",
                            n=6,
                            action="search",
                            query="去哪里",
                        )
                    )
                    self.assertIn(g.title, result["evidence"][0]["text"])
                    handle(dict(action="rag-rebuild", game=g.id))
                    for _ in range(200):
                        if (
                            not g.rebuild_requested
                            and g.index.state["stage"] == "索引就绪"
                        ):
                            break
                        time.sleep(0.05)
                    self.assertFalse(g.rebuild_requested)
                    self.assertEqual(g.index.state["reused"], 0)
                    self.assertEqual(g.index.state["stage"], "索引就绪")
        finally:
            self.catalog.stop()

    def test_scoped_rebuild(self):
        g = self.make("晴空", "main.txt", "甲：一起走吧。")
        with patch("src.game_library.catalog", self.catalog):
            with self.assertRaises(ValueError):
                handle(dict(game=g.id, action="rag-rebuild"))
            g.sync_allowed = True
            handle(dict(game=g.id, action="rag-rebuild"))
            self.assertTrue(g.pending.is_set())
            self.assertTrue(g.rebuild_requested)
