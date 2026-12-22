import io
import tempfile
import unittest
import wave
from pathlib import Path

from PIL import Image

from src.media import Library
from test.test_xp3 import archive


def png(color="red"):
    out = io.BytesIO()
    Image.new("RGBA", (12, 8), color).save(out, "PNG")
    return out.getvalue()


def sound():
    out = io.BytesIO()
    with wave.open(out, "wb") as f:
        f.setparams((1, 2, 8000, 0, "NONE", ""))
        f.writeframes(b"\x80\x01" * 8000)
    return out.getvalue()


class Media(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.game = base / "game"
        self.game.mkdir()
        self.store = base / "store"
        self.lib = Library(self.game, self.store)
        (self.game / "data.xp3").write_bytes(
            archive(
                [
                    ("bg/school_sunset.png", png(), 0),
                    ("ch/lin_happy.png", png("blue"), 0),
                    ("voice/v1.wav", sound(), 0),
                    (
                        "chapter.ks",
                        "[bg storage=school_sunset]\n[image layer=1 storage=lin_happy]\n[voice storage=v1]\n【林】\n你好[p]\n再见[p]".encode(),
                        0,
                    ),
                    ("../evil.png", png(), 0),
                    ("secret.png", png(), 0x80000000),
                ],
                chain=True,
            )
        )

    def test_scan_and_get(self):
        self.assertEqual(self.lib.scan()["count"], 3)
        self.assertFalse(self.lib.cache.exists())
        items = self.lib.listing()
        v = next(i for i in items if i["kind"] == "voice")
        self.assertEqual(v["meta"]["duration_ms"], 1000)
        self.assertEqual(v["meta"]["rate"], 8000)
        self.assertEqual(v["meta"]["channels"], 1)
        self.assertEqual(self.lib.read(v["id"]), sound())
        self.assertEqual(len(list(self.lib.cache.iterdir())), 1)
        self.assertEqual(Library(self.game, self.store).listing(), items)
        self.assertEqual(len(list(self.game.iterdir())), 1)

    def test_links(self):
        self.lib.scan()
        rows = self.lib.links("data.xp3!/chapter.ks", 1)
        self.assertEqual({r["kind"] for r in rows}, {"background", "sprite", "voice"})
        self.assertEqual(next(r for r in rows if r["kind"] == "voice")["speaker"], "林")
        self.assertFalse(self.lib.links("data.xp3!/chapter.ks", 2))
        self.assertEqual(
            self.lib.match("voice", scene="data.xp3!/chapter.ks", line=1, speaker="林")[
                "decision"
            ],
            "reuse",
        )
        self.assertEqual(
            self.lib.match("voice", scene="data.xp3!/chapter.ks", line=2, speaker="林")[
                "decision"
            ],
            "generate",
        )

    def test_renpy(self):
        (self.game / "a.rpy").write_text(
            'define l = Character("林")\nimage bg room = "room.png"\nscene bg room\nplay music "theme.wav"\nvoice "v1.wav"\nl "你好"\n',
            encoding="utf8",
        )
        (self.game / "room.png").write_bytes(png())
        (self.game / "theme.wav").write_bytes(sound())
        self.lib.scan("full")
        self.assertEqual(
            {r["kind"] for r in self.lib.links("a.rpy", 1)},
            {"background", "bgm", "voice"},
        )
        self.assertEqual(len(list(self.lib.cache.iterdir())), 3)

    def test_match(self):
        self.lib.scan("index")
        bg = self.lib.match("background", location="school", time="sunset")
        self.assertEqual(bg["decision"], "reuse")
        self.assertEqual(bg["item"]["meta"]["width"], 12)
        self.lib.read(bg["item"]["id"])
        self.assertFalse(self.lib.cache.exists())
        self.assertEqual(
            self.lib.match("background", location="beach")["decision"], "generate"
        )
        self.assertEqual(
            self.lib.match("sprite", character="lin", expression="sad")["decision"],
            "fallback",
        )
        self.assertEqual(
            self.lib.match("sprite", character="other")["decision"], "generate"
        )

    def test_changes(self):
        path = self.game / "bg_room.png"
        path.write_bytes(png())
        (self.game / "bad.png").write_bytes(b"bad")
        (self.game / "copy.png").symlink_to(path)
        self.assertEqual(self.lib.scan()["count"], 4)
        item = self.lib.match("background", location="room")["item"]
        self.lib.read(item["id"])
        path.write_bytes(png("green"))
        with self.assertRaises(ValueError):
            self.lib.read(item["id"])
        self.lib.scan()
        self.assertNotEqual(
            self.lib.match("background", location="room")["item"]["hash"], item["hash"]
        )
        path.unlink()
        self.assertEqual(self.lib.scan()["count"], 3)

    def test_labels_and_thresholds(self):
        self.lib.scan()
        item = self.lib.listing("sprite")[0]
        self.lib.label(
            item["id"],
            "sprite",
            {"character": "林", "expression": "微笑", "outfit": "制服"},
        )
        self.lib.scan()
        self.assertEqual(
            self.lib.match("sprite", character="林", expression="微笑")["decision"],
            "reuse",
        )
        self.assertEqual(
            self.lib.match("sprite", character="林", outfit="便服")["decision"],
            "generate",
        )
        self.assertEqual(
            self.lib.match(
                "sprite", character="林", expression="其他", thresholds=[0.9, 0.85]
            )["decision"],
            "generate",
        )
        with self.assertRaises(ValueError):
            self.lib.label(item["id"], "voice", {})

    def test_actions(self):
        from unittest.mock import patch

        from src import game_library, reading

        catalog = game_library.Catalog(self.store)
        game = catalog.register(self.game, start=False)
        with patch.object(game_library, "catalog", catalog):

            def call(action, **params):
                return reading.handle(
                    {"game": game.id, "action": "asset-" + action, **params}
                )

            self.assertEqual(call("scan")["count"], 3)
            self.assertEqual(len(call("list", limit=2)["items"]), 2)
            result = call("match", kind="background", query={"location": "school"})
            self.assertEqual(
                call("cache", id=result["item"]["id"])["bytes"], len(png())
            )
            self.assertEqual(
                len(call("links", scene="data.xp3!/chapter.ks", line=1)["links"]), 3
            )

    def test_cg_and_corruption(self):
        (self.game / "cg_final.png").write_bytes(png())
        (self.game / "final.ks").write_text(
            "[bg storage=cg_final]\n终章", encoding="utf8"
        )
        self.lib.scan()
        self.assertEqual(self.lib.match("cg", tags="final")["decision"], "generate")
        self.assertEqual(
            self.lib.match("cg", scene="final.ks", line=1)["decision"], "reuse"
        )
        item = self.lib.listing("cg")[0]
        self.lib.read(item["id"])
        (self.lib.cache / item["hash"]).write_bytes(b"bad")
        self.assertEqual(self.lib.read(item["id"]), png())

    def test_rescan_and_ambiguous_reference(self):
        from unittest.mock import patch

        first = self.lib.scan()
        with patch(
            "src.media.entries", side_effect=AssertionError("unchanged archive")
        ):
            self.assertEqual(first, self.lib.scan())
        (self.game / "v1.wav").write_bytes(sound())
        self.assertEqual(self.lib.scan()["unresolved"], 1)
        self.assertEqual(
            self.lib.match("voice", scene="data.xp3!/chapter.ks", line=1, speaker="林")[
                "decision"
            ],
            "generate",
        )

    def test_numbered_and_tag_matching(self):
        (self.game / "bg001.png").write_bytes(png())
        (self.game / "se_door.wav").write_bytes(sound())
        self.lib.scan()
        self.assertEqual(len(self.lib.listing("background")), 2)
        self.assertEqual(self.lib.match("se", effect="door")["decision"], "reuse")
        self.assertEqual(
            self.lib.match("voice", scene="data.xp3!/chapter.ks", line=1, speaker="乙")[
                "decision"
            ],
            "generate",
        )
        with self.assertRaises(ValueError):
            self.lib.match("bgm", thresholds=[0.2, 0.7])
