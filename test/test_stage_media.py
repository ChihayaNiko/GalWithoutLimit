from unittest import TestCase
from unittest.mock import patch

from src import game_library, reading
from src.game_sources import scan
from src.media import Library
from test import test_media, test_play


class StageMedia(TestCase):
    def setUp(self):
        p = test_play.Play("test_after")
        p.setUp()
        self.addCleanup(p.doCleanups)
        root = p.root / "source"
        root.mkdir()
        for name in ("车站", "甲_平静", "乙_微笑", "cg_end"):
            (root / (name + ".png")).write_bytes(test_media.png())
        for name in ("bgm_rain", "se_door", "voice"):
            (root / (name + ".wav")).write_bytes(test_media.sound())
        (root / "雨天.ks").write_text(
            "[bg storage=车站][image storage=甲_平静][playbgm storage=bgm_rain][playse storage=se_door][voice storage=voice]甲：车来了\n乙：在这里等我\n[image storage=乙_微笑][cg storage=cg_end]丙：未来秘密",
            encoding="utf8",
        )
        g = game_library.Game(root, p.root / "games")
        g.book = scan(root)[0]
        self.lib = Library(root, g.folder)
        self.lib.scan()
        self.g = g
        self.p = p
        ctx = patch.dict(game_library.catalog.games, {g.id: g})
        ctx.start()
        self.addCleanup(ctx.stop)
        p.results["presentation-director"]["cues"][0]["effect"] = "door"

    def call(self, action, **args):
        return reading.handle(dict(game=self.g.id, action=action, **args), "test")

    def create(self, after=False):
        pos = {"key": "雨天.ks", "n": 2}
        if after:
            info = self.call("ending-info", **pos)
            ref = self.call("ending-start", **pos, title="雨", version=info["version"])
        else:
            ref = self.call("play-start", **pos)
        return self.call(
            "play-turn", **ref, actors=["甲", "乙"], wish="等车", send=True
        )["ref"]

    def test_side(self):
        ref = self.create()
        plan = self.call("play-media", **ref, back=0)
        self.assertEqual(plan["status"], "ready")
        self.assertEqual(set(plan["sprites"]), {"甲"})
        self.assertTrue(plan["bgm"] and plan["background"] and plan["effects"][0])
        self.assertEqual(
            self.call("play-asset", **ref, back=0, asset=plan["background"])[1],
            test_media.png(),
        )
        for kind in ("voice", "cg"):
            with self.assertRaises(ValueError):
                self.call(
                    "play-asset", **ref, back=0, asset=self.lib.listing(kind)[0]["id"]
                )
        self.call("play-close", **ref)
        with self.assertRaises(ValueError):
            self.call("play-media", **ref, back=0)

    def test_after(self):
        ref = self.create(True)
        plan = self.call("play-media", **ref, back=0)
        self.assertTrue(plan["background"])
        self.assertEqual(self.call("play-media", **ref, back=0), plan)
        self.assertNotIn(
            plan["background"],
            self.call("gwl-export", **ref, kind="save", cursor=0, title="雨")[
                "content"
            ],
        )
        with self.assertRaises(ValueError):
            self.call("play-media", **ref, back=1)
        self.lib.path.unlink()
        self.assertEqual(self.call("play-media", **ref, back=0)["status"], "unindexed")
