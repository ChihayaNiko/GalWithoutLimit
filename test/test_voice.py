import unittest
from unittest.mock import patch
from test import test_stage_media, test_media


class Voice(unittest.TestCase):
    def setUp(self):
        stage = test_stage_media.StageMedia("test_side")
        self.addCleanup(stage.doCleanups)
        stage.setUp()
        self.stage = stage

    def play(self, ref, **kw):
        params = dict(back=0, line=1, language="zh")
        params.update(kw)
        return self.stage.call("play-voice", **ref, **params)

    def test_original_without_models(self):
        self.stage.p.results["scene-writer"]["lines"][0]["text"] = "车来了"
        self.assertEqual(
            self.play(self.stage.create()), ("audio/wav", test_media.sound())
        )

    def test_scope_and_cache(self):
        ref = self.stage.create(True)
        with patch("src.voice.engine") as load:
            model = load.return_value
            model.analyze.return_value = dict(
                text="駅です",
                language="ja",
                emotion="NEUTRAL",
                vector=[1.0, 0.0],
                start=0,
                end=50000,
            )
            model.synthesize.return_value = test_media.sound()
            model.verify.return_value = {"similarity": 0.9}
            for _ in range(2):
                self.assertEqual(self.play(ref), ("audio/wav", test_media.sound()))
            model.synthesize.assert_called_once()
            self.assertEqual(model.synthesize.call_args.args[1]["text"], "駅です")
            self.assertEqual(model.synthesize.call_args.args[2:4], ("等车吧。", "zh"))
            self.play(ref, language="ja")
            self.assertEqual(model.synthesize.call_count, 2)
            model.analyze.assert_called_once()
            (self.stage.g.root / "voice.wav").write_bytes(b"changed")
            with self.assertRaises(ValueError):
                self.play(ref)

    def test_no_arbitrary_text_and_invalid_requests(self):
        ref = self.stage.create()
        for args in (
            dict(line=True),
            dict(line=2),
            dict(language="en"),
            dict(text="外部输入"),
        ):
            with self.assertRaises(ValueError):
                self.play(ref, **args)

    def test_reject_failed_verification(self):
        ref = self.stage.create()
        with patch("src.voice.engine") as load:
            model = load.return_value
            model.analyze.return_value = dict(
                text="你好", language="zh", emotion="", vector=[1.0]
            )
            model.verify.return_value = None
            with self.assertRaisesRegex(ValueError, "校验"):
                self.play(ref)

    def test_wrong_character(self):
        self.stage.p.results["scene-writer"]["lines"][0]["speaker"] = "乙"
        with self.assertRaisesRegex(ValueError, "参考"):
            self.play(self.stage.create())

    def test_missing_weights_never_download_during_play(self):
        from src import voice

        ref = self.stage.create()
        voice.engine.cache_clear()
        with patch.object(voice, "ROOT", self.stage.g.folder / "missing"):
            with self.assertRaisesRegex(ValueError, "未安装"):
                self.play(ref)
        self.assertEqual(
            self.stage.call("play-media", **ref, back=0)["status"], "ready"
        )

    def test_unread_voice_is_not_available(self):
        script = self.stage.g.root / "雨天.ks"
        script.write_text(
            "甲：车来了\n乙：在这里等我\n[voice storage=voice]甲：还没读到",
            encoding="utf8",
        )
        from src.game_sources import scan

        self.stage.g.book = scan(self.stage.g.root)[0]
        self.stage.lib.scan()
        with self.assertRaisesRegex(ValueError, "参考"):
            self.play(self.stage.create())

    def test_voice_cache_is_not_exported(self):
        ref = self.stage.create()
        with patch("src.voice.engine") as load:
            model = load.return_value
            model.analyze.return_value = dict(
                text="PRIVATE_REFERENCE", language="ja", emotion="", vector=[1.0]
            )
            model.synthesize.return_value = test_media.sound()
            model.verify.return_value = dict(similarity=0.9)
            self.play(ref)
        for kind in ("story", "save"):
            result = self.stage.call(
                "gwl-export", **ref, kind=kind, cursor=0, title="雨", includeMedia=True
            )
            self.assertNotIn("PRIVATE_REFERENCE", str(result))


class Installer(unittest.TestCase):
    def test_resume_and_verify(self):
        import io
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from src.voice_setup import transfer
        from src.media import digest

        with TemporaryDirectory() as root, patch("src.voice_setup.urlopen") as fetch:
            dest = Path(root) / "model"
            dest.with_suffix(".part").write_bytes(b"123")
            fetch.return_value = io.BytesIO(b"456")
            fetch.return_value.status = 206
            transfer("https://example.org/model", dest, digest(b"123456"))
            self.assertEqual(fetch.call_args.args[0].get_header("Range"), "bytes=3-")
            self.assertEqual(dest.read_bytes(), b"123456")
            fetch.return_value = io.BytesIO(b"broken")
            fetch.return_value.status = 200
            with self.assertRaises(ValueError):
                transfer("https://example.org/model", dest, digest(b"updated"))
            self.assertEqual(dest.read_bytes(), b"123456")


class AdapterContract(unittest.TestCase):
    def test_reference_text_and_language_pass_through(self):
        import sys
        import importlib.util
        from collections import OrderedDict
        from unittest.mock import MagicMock
        from types import SimpleNamespace

        spec = importlib.util.find_spec("src.voice_models")
        adapter = importlib.util.module_from_spec(spec)
        deps = {k: MagicMock() for k in ("torch", "soundfile", "numpy", "scipy.signal")}
        deps["torch"].inference_mode.return_value = lambda fn: fn
        with patch.dict(sys.modules, deps):
            spec.loader.exec_module(adapter)
        model = adapter.Models.__new__(adapter.Models)
        model.asr = MagicMock()
        model.asr.create_stream.return_value.result = SimpleNamespace(
            text="<|ja|>おはよう",
            lang="<|ja|>",
            emotion="<|HAPPY|>",
            event="<|Speech|>",
        )
        self.assertEqual(model.recognize([]), ("おはよう", "ja", "HAPPY", "speech"))
        model.tts = MagicMock()
        model.tts.generate_voice_clone.return_value = ([[0.1]], 24000)
        model.prompts = OrderedDict()
        profile = dict(text="おはよう", start=1, end=3)
        with patch.object(adapter, "decode", return_value=[0, 1, 2, 3]):
            for lang in ("ja", "zh"):
                model.synthesize(b"ref", profile, "早上好", lang, "key")
        model.tts.create_voice_clone_prompt.assert_called_once_with(
            ref_audio=([1, 2], 16000), ref_text="おはよう", x_vector_only_mode=False
        )
        self.assertEqual(
            [
                c.kwargs["language"]
                for c in model.tts.generate_voice_clone.call_args_list
            ],
            ["Japanese", "Chinese"],
        )
