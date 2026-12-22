import base64
import gzip
import json
import shutil
from unittest import TestCase
from unittest.mock import patch

from src import asset_agent, game_library, reading
from src.media import Library
from test import test_stage_media


class PortableMedia(TestCase):
    def setUp(self):
        f = test_stage_media.StageMedia("test_side")
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.f = f
        root = f.p.root / "other-device"
        shutil.copytree(f.g.root, root)
        self.dest = game_library.Game(root, f.p.root / "second-library")
        self.dest.book = f.g.book.copy()
        self.dest.knowledge.sync(self.dest.book)
        self.lib = Library(root, self.dest.folder)
        ctx = patch.dict(game_library.catalog.games, {self.dest.id: self.dest})
        ctx.start()
        self.addCleanup(ctx.stop)

    def load(self, action="gwl-import", **kw):
        return reading.handle({"action": action, "game": self.dest.id, **kw})

    def export(self, after=False, kind="save"):
        ref = self.f.create(after)
        return self.f.call("gwl-export", **ref, kind=kind, title="雨", cursor=0)[
            "content"
        ]

    def test_private_roundtrip(self):
        for after in (False, True):
            content = self.export(after)
            obj = json.loads(content)
            self.assertEqual(obj["version"], 2)
            self.assertNotIn("se_door", content)
            self.assertNotIn(str(self.f.g.root), content)
            self.assertNotIn(self.f.lib.listing("background")[0]["id"], content)
            self.assertTrue(self.load("gwl-preview", content=content)["mediaCount"])
            out = self.load(content=content)
            self.lib.scan()
            plan = self.load("play-media", **out["ref"], back=0)
            self.assertTrue(plan["effects"][0])
            self.assertTrue(plan["background"])
            self.assertIn(plan["background"], plan["restored"])
            again = self.load(
                "gwl-export", **out["ref"], kind="save", title="雨", cursor=0
            )
            self.assertEqual(json.loads(again["content"])["media"], obj["media"])

    def test_untrusted(self):
        obj = json.loads(self.export())
        obj["media"][0]["hashes"]["background"] = "../path.png"
        with self.assertRaises(ValueError):
            self.load(content=json.dumps(obj))
        self.assertFalse((self.dest.folder / "worldlines.sqlite3").exists())
        self.assertNotIn("media", json.loads(self.export(kind="story")))

    def knowledge(self):
        self.f.g.knowledge.sync(self.f.g.book)
        self.f.g.knowledge.step(lambda *_: [])
        self.f.lib.label(
            self.f.lib.listing("background")[0]["id"],
            "background",
            {"location": "新地点"},
        )
        return self.f.call("gwl-knowledge-export")["file"]

    def test_knowledge_before_scan(self):
        file = self.knowledge()
        self.assertTrue(self.load("gwl-preview", file=file)["mediaCount"])
        self.assertFalse(self.lib.path.exists())
        self.assertGreater(self.load(file=file)["mediaAdded"], 0)
        self.assertEqual(self.load(file=file)["mediaAdded"], 0)
        self.lib.scan()

        def location():
            view = asset_agent.scope(self.dest, "雨天.ks", 1)
            return next(x for x in view.items.values() if x["kind"] == "background")[
                "labels"
            ]["location"]

        self.assertEqual(location(), "新地点")
        forwarded = self.load("gwl-knowledge-export")
        packet = json.loads(gzip.decompress(base64.b64decode(forwarded["file"])[6:]))
        self.assertIn({"location": "新地点"}, [x["labels"] for x in packet["media"]])
        self.lib.label(
            self.lib.listing("background")[0]["id"], "background", {"location": "本机"}
        )
        self.assertEqual(location(), "本机")

    def test_bad_knowledge(self):
        raw = base64.b64decode(self.knowledge())
        obj = json.loads(gzip.decompress(raw[6:]))
        self.assertNotIn("se_door.wav", str(obj))
        obj["media"][0]["labels"] = {"location": "file:///tmp/test"}
        file = base64.b64encode(
            raw[:6] + gzip.compress(json.dumps(obj).encode())
        ).decode()
        with self.assertRaises(ValueError):
            self.load(file=file)
        self.assertEqual(self.dest.knowledge.status()["done"], 0)

    def test_media_without_model_and_v1_option(self):
        self.f.g.knowledge.sync(self.f.g.book)
        package = self.f.call("gwl-knowledge-export")
        self.assertGreater(package["mediaCount"], 0)
        self.assertEqual(package["count"], 0)
        self.assertGreater(self.load(file=package["file"])["mediaAdded"], 0)
        ref = self.f.create()
        legacy = self.f.call(
            "gwl-export", **ref, title="雨", kind="save", cursor=0, includeMedia=False
        )
        self.assertEqual(json.loads(legacy["content"])["version"], 1)
        self.assertNotIn("effect", legacy["content"])

    def test_changed_content_falls_back(self):
        self.lib.scan()
        obj = json.loads(self.export())
        obj["media"][0]["hashes"]["background"] = "f" * 64
        ref = self.load(content=json.dumps(obj))["ref"]
        plan = self.load("play-media", **ref, back=0)
        self.assertTrue(plan["background"])
        self.assertNotIn(plan["background"], plan["restored"])
