import base64
import gzip
import json
from unittest import TestCase
from unittest.mock import patch

from src import knowledge, reading
from src.knowledge import Knowledge
from test import test_play


class PortableKnowledge(TestCase):
    def setUp(self):
        p = test_play.Play("test_after")
        p.setUp()
        self.addCleanup(p.doCleanups)
        self.player = p
        src = knowledge.legacy
        src.sync(p.book, "雨天")
        src.step(
            lambda *_: [
                {"kind": "事件", "people": ["甲"], "summary": "准备乘车", "refs": [1]}
            ]
        )
        src.profile_step(
            lambda *_: [
                {
                    "name": "甲",
                    "field": "身份",
                    "target": "",
                    "text": "旅客",
                    "refs": [1],
                }
            ]
        )
        self.file = reading.handle({"action": "gwl-knowledge-export"})["file"]
        self.dest = Knowledge(p.root / "destination.db")
        self.dest.sync(p.book)
        ctx = patch.object(knowledge, "legacy", self.dest)
        ctx.start()
        self.addCleanup(ctx.stop)

    def load(self, action="gwl-import"):
        return reading.handle({"action": action, "file": self.file})

    @patch("src.knowledge.ask", side_effect=AssertionError("local inference"))
    def test_no_model(self, ask):
        raw = gzip.decompress(base64.b64decode(self.file)[6:]).decode()
        for s in ("车来了", "未来秘密", "在这里等我", "trace", "未选秘密"):
            self.assertNotIn(s, raw)
        self.assertEqual(self.load("gwl-preview")["kind"], "knowledge")
        self.assertFalse(self.dest.read("雨天", 3))
        self.assertEqual(self.load()["added"], 1)
        self.assertEqual(self.load()["added"], 0)
        fresh = Knowledge(self.dest.path)
        self.assertFalse(fresh.read("雨天", 2))
        self.assertEqual(fresh.read("雨天", 3)[0]["summary"], "准备乘车")
        self.assertEqual(
            fresh.profile("雨天", 3, "甲")["基础信息"]["身份"][0]["text"], "旅客"
        )
        self.player.turn(self.player.call("play-start", key="雨天", n=3))
        self.assertIn("旅客", str(self.player.calls))
        self.player.calls.clear()
        info = self.player.call("ending-info", key="雨天", n=3)
        ref = self.player.call(
            "ending-start", key="雨天", n=3, title="雨", version=info["version"]
        )
        self.player.turn(ref)
        self.assertIn("旅客", str(self.player.calls))
        ask.assert_not_called()

    def test_fill_missing_profile_without_replacing_local_notes(self):
        self.dest.priority = "雨天"
        self.dest.step(
            lambda *_: [
                {"kind": "事件", "people": [], "summary": "本机笔记", "refs": [1]}
            ]
        )
        self.assertEqual(self.load()["added"], 1)
        self.assertEqual(self.dest.read("雨天", 3)[0]["summary"], "本机笔记")
        self.assertTrue(self.dest.profile("雨天", 3, "甲")["基础信息"]["身份"])
        self.assertEqual(self.load()["added"], 0)

    def test_trailing_member(self):
        self.file = base64.b64encode(
            base64.b64decode(self.file) + gzip.compress(b"{}")
        ).decode()
        with self.assertRaises(ValueError):
            self.load()
        self.assertFalse(self.dest.read("雨天", 3))

    def test_wrong_script(self):
        self.player.book["雨天"][0][1] = "另一个版本"
        with self.assertRaises(ValueError):
            self.load()
        self.assertFalse(self.dest.read("雨天", 3))

    def test_bad_reference(self):
        blob = base64.b64decode(self.file)
        obj = json.loads(gzip.decompress(blob[6:]))
        obj["blocks"][0]["notes"][0]["refs"] = [99]
        self.file = base64.b64encode(
            blob[:6] + gzip.compress(json.dumps(obj).encode())
        ).decode()
        with self.assertRaises(ValueError):
            self.load()
        self.assertFalse(self.dest.read("雨天", 3))
