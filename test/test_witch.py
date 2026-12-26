import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from src import witch
from src.game_library import Catalog, Game
from src.reading import handle
from src.storage import backup, restore


class WitchTests(unittest.TestCase):
    def test_visible_dialogue(self):
        frame = dict(lines=[], dialogue=["小雪", "「今天", "下雨了。」", "Q.SAVE Q.LOAD AUTO"])
        self.assertEqual(witch.dialogue(frame), ("dialogue", "小雪", "「今天下雨了。」"))
        frame.update(lines=["【小雨】"], dialogue=["「好啊。」"])
        self.assertEqual(witch.dialogue(frame), ("dialogue", "小雨", "「好啊。」"))
        frame.update(lines=[], dialogue=["小雨：我们出发吧！"])
        self.assertEqual(witch.dialogue(frame), ("dialogue", "小雨", "我们出发吧！"))
        frame.update(dialogue=["天空暗了下来。"])
        self.assertEqual(witch.dialogue(frame)[0], "narration")
        frame.update(lines=["NEW GAME","CONTINUE","CONFIG"])
        self.assertEqual(witch.dialogue(frame)[0], "menu")
        frame.update(lines=[], dialogue=["SAVE LOAD AUTO"])
        self.assertEqual(witch.dialogue(frame)[0], "unknown")

    def test_scene_numbers_and_encoding(self):
        text = json.dumps({"序章":{"scenes":[{"lines":[]},{"lines":[["","下雨了。"]]}]}})
        self.assertEqual(witch.parse(text, "script.json"), {"剧本 · 序章/2":[["旁白","下雨了。"]]})
        for bad in ["{}", "[]", "null", "[1]", "[[1,2]]", "1", '{"lines":[{}]}']:
            with self.assertRaises(ValueError):
                witch.parse(bad, "story.json")
        with self.assertRaises(ValueError):
            witch.parse("a\x00b", "text.txt")

    def scan_game(self, game):
        game.update()
        limit = time.monotonic() + 5
        while game.scanning and time.monotonic() < limit:
            time.sleep(.02)
        self.assertFalse(game.scanning)
        self.assertFalse(game.error, game.error)

    def test_import_restart_and_isolation(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            exe = root / "game" / "SabbatOfTheWitch.exe"
            exe.parent.mkdir()
            exe.touch()
            catalog = Catalog(root / "db")
            game = catalog.register(exe, start=False)
            self.scan_game(game)
            self.assertTrue(game.status()["witch"])
            self.assertEqual(game.title, "魔女的夜宴")
            body = dict(action="witch-import", game=game.id, name="第一幕.txt", text="雨停了。\n小雨：我们走吧。")
            with patch("src.game_library.catalog", catalog):
                self.assertEqual(handle(body), {"added":1,"lines":2})
                self.assertEqual(handle(body)["added"], 0)
                with self.assertRaises(ValueError):
                    handle(dict(body, text="不一样"))
                self.assertEqual(handle(dict(game=game.id))["scenes"], {"剧本 · 第一幕":2})
            self.assertTrue(game.pending.is_set())
            archive = backup(game.folder)
            self.assertEqual((archive / witch.FILE).read_bytes(), (game.folder / witch.FILE).read_bytes())
            restore(archive, root / "restored")
            self.assertTrue((root / "restored" / witch.FILE).exists())
            other = Game(root / "other", catalog.base)
            with self.assertRaises(ValueError):
                other.import_witch(body)
            reopened = Game(exe, catalog.base, game.id)
            self.scan_game(reopened)
            self.assertEqual(game.book, reopened.book)
            self.assertEqual(reopened.book["剧本 · 第一幕"][1], ["小雨","我们走吧。"])
            self.assertEqual(list(exe.parent.iterdir()), [exe])
