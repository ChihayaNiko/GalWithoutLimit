import io
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from PIL import Image
from src import visual, asset_agent, stage_media
from src.media import Library
from src.game_sources import scan


class Visual(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name) / "game"
        root.mkdir()
        for name, color in [
            ("甲_body", "red"),
            ("甲_face_微笑", "blue"),
            ("乙_body", "green"),
            ("bg_class", "gray"),
            ("bg_copy", "gray"),
        ]:
            img = Image.new("RGBA", (32, 40), color)
            if "face" in name:
                img.paste((0, 0, 0, 0), (0, 10, 32, 40))
            img.save(root / (name + ".png"))
        (root / "a.ks").write_text(
            "[image storage=甲_body]甲：开始\n[image storage=甲_face_微笑][bg storage=bg_class]甲：你好\n[image storage=乙_body]乙：再见",
            encoding="utf8",
        )
        self.g = SimpleNamespace(
            root=root, folder=Path(tmp.name) / "data", book=scan(root)[0]
        )
        self.lib = Library(root, self.g.folder)
        self.lib.scan()
        self.ids = {Path(r["source"]).stem: r["id"] for r in self.lib.listing()}
        self.w = SimpleNamespace(
            book=self.g.book,
            ranges=[("a.ks", 1, 2)],
            turns=[
                dict(
                    lines=[dict(speaker="甲", text="早")],
                    presentation=dict(
                        scene="教室",
                        mood="calm",
                        cues=[dict(expression="微笑", line=1)],
                    ),
                )
            ],
        )

    def test_index(self):
        stat = visual.build(self.g, "basic")
        self.assertEqual(stat["unique"], 4)
        self.assertEqual(visual.build(self.g, "basic")["processed"], 0)
        view = asset_agent.scope(self.g, "a.ks", 2)
        self.assertIn("甲", visual.profiles(view))
        self.assertNotIn("乙", visual.profiles(view))
        self.assertTrue(visual.search(view, "", self.ids["甲_body"]))
        with self.assertRaises(ValueError):
            visual.search(view, "", self.ids["乙_body"])

    def test_stage(self):
        visual.build(self.g, "basic")

        def play(action, **kw):
            return stage_media.handle(
                self.g, self.w, dict(action=action, back=0, **kw), 1
            )

        plan = play("play-media")
        ident = plan["sprites"]["甲"]["微笑"]
        self.assertTrue(ident)
        raw = play("play-asset", asset=ident)[1]
        im = Image.open(io.BytesIO(raw))
        self.assertEqual(im.getpixel((2, 2))[:3], (0, 0, 255))
        self.assertEqual(im.getpixel((2, 30))[:3], (255, 0, 0))
        self.w.ranges = [("a.ks", 1, 1)]
        with self.assertRaises(ValueError):
            play("play-asset", asset=ident)

    def test_models(self):
        with (
            patch("src.visual_models.encode_image", return_value=[1.0, 0.0]),
            patch(
                "src.visual_models.describe",
                return_value={"location": "教室", "character": "假名"},
            ),
            patch("src.visual_models.encode_text", return_value=[1.0, 0.0]),
        ):
            visual.build(self.g, "describe")
            visual.build(self.g, "embed")
            view = asset_agent.scope(self.g, "a.ks", 2)
            self.assertNotIn("假名", visual.profiles(view))
            self.assertEqual(
                visual.search(view, "教室", None, "background")[0]["score"], 1
            )
            self.assertEqual(
                stage_media.resolve(self.g, self.w, self.w.turns[0])["background"],
                self.ids["bg_class"],
            )

    def test_manual_and_model_priority(self):
        args = dict(scene="a.ks", line=2)
        visual.build(self.g, "basic")
        visual.handle(
            self.g,
            dict(
                args,
                action="visual-label",
                id=self.ids["bg_class"],
                labels={"location": "车站"},
            ),
        )
        with patch(
            "src.visual_models.describe",
            return_value={"location": "教室", "character": "错人"},
        ):
            visual.build(self.g, "describe")
        view = asset_agent.scope(self.g, "a.ks", 2)
        self.assertEqual(view.items[self.ids["bg_class"]]["labels"]["location"], "车站")
        self.assertIsNone(
            stage_media.resolve(self.g, self.w, self.w.turns[0])["background"]
        )
        with self.assertRaises(ValueError):
            visual.handle(
                self.g,
                dict(
                    args,
                    action="visual-label",
                    id=self.ids["乙_body"],
                    labels={"character": "甲"},
                ),
            )

    def test_mcp_snapshot(self):
        import asyncio
        from src.knowledge_mcp import call_tools

        visual.build(self.g, "basic")
        view = asset_agent.scope(self.g, "a.ks", 2)
        result = asyncio.run(
            call_tools(
                asset_agent.server_for(view),
                [
                    ("visual.get_profile", {"character": "甲"}),
                    ("visual.search_similar", {"asset_id": self.ids["甲_body"]}),
                    (
                        "visual.plan_composition",
                        {"character": "甲", "expression": "微笑"},
                    ),
                ],
            )
        )
        self.assertEqual(len(result[0][0]["layers"]), 2)
        self.assertNotIn(self.ids["乙_body"], str(result))
        self.assertEqual(result[2][0]["id"], next(iter(view.recipes)))

    def test_invalidated_content_and_region(self):
        with (
            patch(
                "src.visual_models.describe",
                return_value={"face_box": [0, 0, 500, 500]},
            ),
            patch("src.visual_models.encode_image", return_value=[1.0, 0.0]),
        ):
            visual.build(self.g, "describe")
            visual.build(self.g, "embed")
        view = asset_agent.scope(self.g, "a.ks", 2)
        self.assertIn("face", view.vectors[self.ids["甲_body"]])
        (self.g.root / "甲_body.png").unlink()
        self.assertEqual(asset_agent.scope(self.g, "a.ks", 2).status, "rescan")

    def test_unloaded_text_encoder_and_bad_reply(self):
        with patch("src.visual_models.describe", side_effect=[{}, "invalid", {}, {}]):
            result = visual.build(self.g, "describe")
        self.assertEqual(result["skipped"], 1)
        view = asset_agent.scope(self.g, "a.ks", 2)
        with patch("src.visual_models.loaded", return_value=False):
            with self.assertRaisesRegex(ValueError, "SigLIP"):
                visual.search(view, "下雨天")
        self.assertTrue(visual.search(view, "", self.ids["甲_body"]))

    def test_native_and_portable_cosine(self):
        with patch("src.visual_models.encode_image", return_value=[0.8, 0.6]):
            visual.build(self.g, "embed")
        view = asset_agent.scope(self.g, "a.ks", 2)
        with patch("src.visual_models.encode_text", return_value=[1.0, 0.0]):
            self.assertEqual(
                visual.search(view, "test", native=False), visual.search(view, "test")
            )
            self.assertAlmostEqual(visual.search(view, "test")[0]["score"], 0.8)
        from importlib.util import find_spec

        if find_spec("sqlite_vec"):
            h = view.hashes[self.ids["甲_body"]]
            self.assertAlmostEqual(
                visual.distances(
                    view.visual_path, [h], visual.unit([1.0, 0.0]), "full"
                )[h],
                0.8,
                places=5,
            )

    def test_legacy_portable_cues(self):
        from src.gwl import portable, FIELDS

        turn = dict.fromkeys(FIELDS)
        turn["presentation"] = dict(
            scene="学校",
            mood="calm",
            weather="晴",
            time="傍晚",
            cues=[dict(line=1, expression="平静", pause=0, outfit="制服", pose="正面")],
        )
        result = portable(turn)["presentation"]
        self.assertNotIn("weather", result)
        self.assertNotIn("pose", result["cues"][0])
        self.assertIn("pose", turn["presentation"]["cues"][0])
