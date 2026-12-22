import json
from unittest import TestCase
from unittest.mock import patch
from tempfile import TemporaryDirectory
from pathlib import Path
from src import reading
from test import test_play


class Packages(TestCase):
    def setUp(self):
        self.player = test_play.Play("test_after")
        self.player.setUp()
        self.addCleanup(self.player.doCleanups)
        self.call = self.player.call
        self.turn = self.player.turn

    def after(self):
        c = self.call("ending-info", key="雨天", n=2)
        return self.call(
            "ending-start", key="雨天", n=2, title="雨", version=c["version"]
        )

    def export(self, ref, kind="save", cursor=0):
        return self.call("gwl-export", **ref, kind=kind, title="约定", cursor=cursor)[
            "content"
        ]

    def read(self, content, action="gwl-import"):
        return reading.handle(dict(action=action, content=content))

    def test_after_other_device(self):
        a = self.turn(self.after())["ref"]
        b = self.turn(a)["ref"]
        content = self.export(b, cursor=1)
        for secret in ["车来了", "未来秘密", "他线", "trace", b["world"], "在这里等我"]:
            self.assertNotIn(secret, content)
        with TemporaryDirectory() as tmp, patch.object(reading, "RUN", Path(tmp)):
            self.assertTrue(self.read(content, "gwl-preview")["compatible"])
            self.assertFalse((Path(tmp) / "worldlines.sqlite3").exists())
            x = self.read(content)
            self.assertEqual(x["cursor"], 1)
            self.assertNotEqual(x["ref"]["world"], b["world"])
            self.assertEqual(self.turn(x["ref"])["ref"]["revision"], 4)
            self.assertNotEqual(x["ref"], self.read(content)["ref"])

    def test_side(self):
        a = self.turn(self.player.start())["ref"]
        content = self.export(a)
        self.call("play-close", **a)
        x = self.read(content)
        self.assertEqual(self.turn(x["ref"])["ref"]["revision"], 2)
        self.assertFalse((self.player.root / "worldlines.sqlite3").exists())

    def test_share(self):
        a = self.turn(self.after())["ref"]
        s = self.turn(self.call("play-start", **a))["ref"]
        content = self.export(s, "story")
        for field in [
            "wish",
            "events",
            "trace",
            "车来了",
            "未来秘密",
            "plan",
            "在这里等我",
        ]:
            self.assertNotIn(field, content)
        self.assertEqual(len(json.loads(content)["turns"]), 1)
        self.player.book.clear()
        x = self.read(content, "gwl-preview")
        self.assertFalse(x["compatible"])
        self.assertEqual(x["turns"][0]["lines"][0]["text"], "等车吧。")
        with self.assertRaises(ValueError):
            self.read(content)

    def test_bad_files(self):
        ref = self.turn(self.after())["ref"]
        content = self.export(ref)

        def bad(**kw):
            return json.dumps(dict(json.loads(content), **kw))

        for val in [
            "not json",
            bad(version=True),
            bad(cursor=-1),
            bad(assets=[]),
            bad(version=2),
            bad(turns=[]),
            content.replace("等车吧。", "data:image/png;base64,abc"),
        ]:
            with self.subTest(val=val[:30]), self.assertRaises(ValueError):
                self.read(val)
        self.player.book["雨天"][0][1] = "变动"
        with self.assertRaises(ValueError):
            self.read(content)
        self.assertEqual(len(self.call("world-list")["worlds"]), 1)

    def test_private_memory_and_history(self):
        self.player.results["续写事件提取"] = dict(
            events=[dict(name="甲", kind="经历", text="等车", quote="等车吧。")]
        )
        ref = self.turn(self.after())["ref"]
        s = self.turn(self.call("play-start", **ref))["ref"]
        content = self.export(s)
        raw = json.loads(content)
        self.assertEqual(len(raw["source"]["history"]), 1)
        x = self.read(content)
        self.assertEqual(x["turns"][0]["events"][0]["text"], "等车")
        self.assertEqual(x["turns"][0]["plans"], "甲：留在这里\n乙：留在这里")
        self.assertEqual(len(json.loads(self.export(x["ref"], "story"))["turns"]), 1)
        raw["turns"][0]["events"][0]["quote"] = "没说过的话"
        with self.assertRaises(ValueError):
            self.read(json.dumps(raw))

    def test_preview_metadata_and_stale_export(self):
        ref = self.turn(self.player.start())["ref"]
        content = self.call(
            "gwl-export", **ref, kind="story", title="雨", summary="在车站", cursor=0
        )["content"]
        self.assertEqual(self.read(content, "gwl-preview")["summary"], "在车站")
        self.turn(ref)
        with self.assertRaises(ValueError):
            self.export(ref)
        with self.assertRaises(ValueError):
            self.read(
                content.replace('"version":1', '"version":1,"version":1'), "gwl-preview"
            )

    def test_confirmed_promise(self):
        self.player.results["scene-writer"]["lines"] = [
            dict(speaker="甲", text="一起等车吧。"),
            dict(speaker="乙", text="一言为定。"),
        ]
        self.player.results["presentation-director"]["cues"].append(
            dict(line=2, expression="微笑", pause=120)
        )
        self.player.results["续写事件提取"] = dict(
            events=[
                dict(
                    name="甲",
                    kind="约定",
                    text="一起等车",
                    topic="等车",
                    quote="一起等车吧。",
                )
            ]
        )
        ref = self.turn(self.after())["ref"]
        x = self.read(self.export(ref))
        self.assertEqual(len(x["turns"][0]["events"]), 2)
