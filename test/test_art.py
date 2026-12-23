import json
import time
from unittest import TestCase
from unittest.mock import patch
from PIL import Image
from test import test_gwl_media


class Art(TestCase):
    def setUp(self):
        p = test_gwl_media.PortableMedia("test_private_roundtrip")
        p.setUp()
        self.addCleanup(p.doCleanups)
        self.p = p
        self.f = p.f

    def test_visual_save(self):
        stage = self.f.p.results["presentation-director"]
        stage.update(weather="雪", time="傍晚")
        stage["cues"][0]["pose"] = "正面"
        obj = json.loads(self.p.export())
        self.assertEqual(obj["version"], 3)
        ref = self.p.load(content=json.dumps(obj))["ref"]
        again = json.loads(
            self.p.load("gwl-export", **ref, title="雨", kind="save", cursor=0)[
                "content"
            ]
        )
        self.assertEqual(again["media"], obj["media"])
        obj["media"][0]["visual"]["weather"] = "../x"
        with self.assertRaises(ValueError):
            self.p.load(content=json.dumps(obj))

    def request(self, **changes):
        return self.f.call(
            "play-image",
            **self.ref,
            **dict(dict(back=0, line=1, operation="generate", start=True), **changes),
        )

    def finish(self):
        for _ in range(200):
            result = self.request(start=False)
            if result["state"] != "running":
                return result
            time.sleep(0.015)
        self.fail("job did not finish")

    def test_retry_cache(self):
        self.ref = self.f.create()
        with patch(
            "src.art.infer",
            side_effect=[
                Image.new("RGB", (512, 288)),
                Image.effect_noise((512, 288), 40).convert("RGB"),
            ],
        ) as backend:
            self.assertEqual(self.request()["state"], "running")
            out = self.finish()
            self.assertEqual(out["state"], "ready")
            self.assertEqual(self.request()["png"], out["png"])
            self.assertEqual(backend.call_count, 2)
            next(self.f.g.folder.glob("assets/generated/art/*.png")).write_bytes(b"bad")
            self.assertNotIn("png", self.request(start=False))

    def test_reject(self):
        self.ref = self.f.create()
        for kw in (
            dict(line=0),
            dict(operation="unknown"),
            dict(profile="untrusted"),
            dict(asset="other"),
            dict(prompt="override"),
        ):
            with self.assertRaises(ValueError):
                self.request(**kw)
        with patch(
            "src.art.infer", return_value=Image.new("RGB", (512, 288))
        ) as backend:
            self.request()
            self.assertEqual(self.finish()["state"], "failed")
            self.assertEqual(backend.call_count, 2)

    def test_knowledge_visual_labels(self):
        from src import visual, asset_agent
        from contextlib import closing
        import base64
        import gzip

        self.f.g.knowledge.sync(self.f.g.book)
        visual.build(self.f.g, "basic")
        item = self.f.lib.listing("background")[0]
        with closing(visual.connect(self.f.g)) as db, db:
            db.execute(
                "INSERT INTO bindings VALUES(?,?,?)",
                (
                    item["id"],
                    item["hash"],
                    json.dumps(dict(lighting="夕阳", tags="file:///private")),
                ),
            )
        packet = self.f.call("gwl-knowledge-export")["file"]
        raw = gzip.decompress(base64.b64decode(packet)[6:])
        self.assertEqual(json.loads(raw)["version"], 3)
        self.assertNotIn(b"private", raw)
        self.p.load(file=packet)
        self.p.lib.scan()
        items = asset_agent.scope(self.p.dest, "雨天.ks", 1).items.values()
        self.assertIn("夕阳", [x["labels"].get("lighting") for x in items])

    def test_edit_and_scope(self):
        from src import visual
        import base64
        from PIL import ImageEnhance

        orig = Image.effect_noise((256, 384), 44).convert("RGBA")
        orig.putalpha(Image.linear_gradient("L").resize(orig.size))
        (self.f.g.root / "甲_平静.png").write_bytes(visual.png(orig))
        self.f.lib.scan()
        self.ref = self.f.create()
        with patch(
            "src.art.infer", return_value=ImageEnhance.Brightness(orig).enhance(0.9)
        ) as backend:
            self.request(operation="sprite")
            for _ in range(200):
                out = self.request(operation="sprite", start=False)
                if out["state"] != "running":
                    break
                time.sleep(0.01)
            self.assertEqual(out["state"], "ready")
            im = visual.image(base64.b64decode(out["png"]))
            self.assertEqual(
                im.getchannel("A").tobytes(), orig.getchannel("A").tobytes()
            )
            self.assertEqual(backend.call_args.args[0], "pix2pix")
            (self.f.g.root / "甲_平静.png").unlink()
            with self.assertRaises(ValueError):
                self.request(operation="sprite", start=False)

    def test_restart_and_missing_model(self):
        self.ref = self.f.create()
        with patch("src.art.infer", side_effect=ImportError):
            self.request()
            self.assertEqual(self.finish()["state"], "failed")
        receipt = next(self.f.g.folder.glob("assets/generated/art/*.json"))
        receipt.write_text('{"state":"running"}')
        self.assertEqual(self.request(start=False)["state"], "interrupted")
        with patch("src.art.infer", return_value=Image.effect_noise((512, 288), 32)):
            self.request()
            self.assertEqual(self.finish()["state"], "ready")

    def test_pipeline_adapters(self):
        import sys
        from types import SimpleNamespace
        from unittest.mock import MagicMock
        from src import art, visual_models as models
        from pathlib import Path

        root = Path(self.f.p.root) / "weights"
        torch = MagicMock()
        torch.cuda.is_available.return_value = False
        torch.backends.mps.is_available.return_value = True
        diffusers = MagicMock()
        with (
            patch.dict(sys.modules, {"torch": torch, "diffusers": diffusers}),
            patch.object(models, "ROOT", root),
            patch.object(models, "_loaded", {}),
        ):
            for model, cls, steps in [
                ("turbo", diffusers.StableDiffusionPipeline, 2),
                ("pix2pix", diffusers.StableDiffusionInstructPix2PixPipeline, 15),
                ("zimage", diffusers.ZImagePipeline, 9),
                ("edit", diffusers.QwenImageEditPlusPipeline, 40),
            ]:
                for file in models.FILES[model]:
                    path = root / model / file
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.touch()
                pipe = cls.from_pretrained.return_value
                pipe.return_value = SimpleNamespace(images=["ok"])
                self.assertEqual(
                    art.infer(model, "scene", Image.new("RGBA", (128, 128)), 42), "ok"
                )
                self.assertTrue(
                    cls.from_pretrained.call_args.kwargs["local_files_only"]
                )
                self.assertEqual(pipe.call_args.kwargs["num_inference_steps"], steps)
                self.assertEqual(
                    "image" in pipe.call_args.kwargs, model in ("edit", "pix2pix")
                )
                if model in ("turbo", "pix2pix"):
                    self.assertIs(
                        cls.from_pretrained.call_args.kwargs["torch_dtype"],
                        torch.float32,
                    )
                    pipe.to.assert_called_with("mps")
                    self.assertEqual(
                        cls.from_pretrained.call_args.kwargs["variant"], "fp16"
                    )
                models.unload(model)
                self.assertFalse(models.loaded(model))

    def test_light_defaults(self):
        from src import visual_models as models

        self.assertLess(
            sum(models.RENDER[k] for k in ("turbo", "pix2pix")), 5_330_000_000
        )
        for k in ("turbo", "pix2pix"):
            self.assertTrue(
                all(
                    p.endswith((".fp16.safetensors", ".json", ".txt"))
                    for p in models.FILES[k]
                )
            )
        self.ref = self.f.create()
        with patch(
            "src.art.infer", return_value=Image.effect_noise((512, 288), 34)
        ) as backend:
            self.request()
            self.assertEqual(self.finish()["state"], "ready")
            self.assertEqual(backend.call_args.args[0], "turbo")
            self.assertIn("train station", backend.call_args.args[1])
            self.assertNotIn("等车吧", backend.call_args.args[1])
            self.assertEqual(
                self.request(profile="original", start=False)["state"], "missing"
            )

    def test_local_prompts(self):
        from src.art_prompts import prompt

        stage = dict(
            scene="教室",
            weather="雪",
            time="傍晚",
            mood="rain",
            cues=[dict(expression="微笑")],
        )
        english = prompt(stage, "generate", 1)
        for term in ("classroom", "snowy", "sunset"):
            self.assertIn(term, english)
        self.assertNotIn("rainy", english)
        self.assertIn("smile", prompt(stage, "sprite", 1))
        self.assertIn("snowy", prompt(stage, "background", 1))
        stage["cues"][0]["expression"] = "无法翻译的表情"
        with self.assertRaises(ValueError):
            prompt(stage, "sprite", 1)

    def test_light_download_selection(self):
        from src import visual_models as models
        from unittest.mock import Mock

        progress = Mock()
        with (
            patch("src.voice_setup.download") as download,
            patch.object(models, "ROOT", self.f.p.root / "downloads"),
            patch("shutil.disk_usage") as disk,
        ):
            disk.return_value.free = 10_000_000_000
            models.install("turbo", progress)
            models.install("pix2pix", progress)
            self.assertEqual(download.call_count, 27)
            for call in download.call_args_list:
                url, path, sha, cb = call.args
                self.assertEqual(len(sha), 64)
                self.assertIn(path.relative_to(models.ROOT).parts[0], models.LIGHT)
                self.assertNotIn("Qwen-Image", url)
                self.assertIs(cb, progress)
            with self.assertRaises(ValueError):
                models.install("edit", progress)

    def test_original_opt_in(self):
        self.ref = self.f.create()
        with patch(
            "src.art.infer", return_value=Image.effect_noise((512, 288), 32)
        ) as backend:
            self.request(profile="original")
            for _ in range(200):
                result = self.request(start=False, profile="original")
                if result["state"] != "running":
                    break
                time.sleep(0.015)
            self.assertEqual(result["state"], "ready")
            self.assertEqual(backend.call_args.args[0], "zimage")
            self.assertIn("车站", backend.call_args.args[1])
            self.assertEqual(self.request(start=False)["state"], "missing")

    def test_edit_reference_need_not_have_target_weather(self):
        stage = self.f.p.results["presentation-director"]
        stage.update(time="傍晚", weather="雨")
        self.ref = self.f.create()
        self.assertIsNone(self.f.call("play-media", **self.ref, back=0)["background"])
        self.assertEqual(
            self.request(operation="background", start=False)["state"], "missing"
        )
        stage.update(scene="无关地点")
        self.ref = self.f.create()
        with self.assertRaises(ValueError):
            self.request(operation="background", start=False)
