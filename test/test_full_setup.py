import tempfile
import threading
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch, Mock
from src import full_setup as setup, model_center as center, reading


class FullSetup(TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for p in (
            patch.object(setup, "ENV", self.root / "env"),
            patch.object(
                setup, "wheel", return_value=("-metal", "macosx_11_0_arm64", "a" * 64)
            ),
            patch.object(center, "job", {}),
            patch.object(center, "cancel", threading.Event()),
        ):
            p.start()
            self.addCleanup(p.stop)

    def test_fixed_plan(self):
        self.assertEqual(
            set(setup.MODELS),
            {
                "llm",
                "e5",
                "siglip",
                "vl",
                "turbo",
                "pix2pix",
                "sense",
                "ecapa",
                "qwen",
            },
        )
        with patch("threading.Thread") as thread:
            for model in ("../etc", "edit", ["turbo"]):
                with self.assertRaises(ValueError):
                    reading.handle(dict(action="model-setup", model=model))
            thread.assert_not_called()
            status = reading.handle(dict(action="model-setup"))
            self.assertTrue(status["job"]["running"])
            thread.assert_called_once()
            with self.assertRaises(ValueError):
                reading.handle(dict(action="model-setup"))
            reading.handle(dict(action="model-cancel"))
            self.assertTrue(center.cancel.is_set())

    def test_complete(self):
        with (
            patch.object(setup, "plan", return_value=dict(required=0, free=100)),
            patch.object(setup, "prepare") as prepare,
            patch.object(setup, "check") as check,
            patch.object(setup, "activate") as activate,
            patch.object(center, "work") as work,
        ):
            center.run("model-setup", None)
            prepare.assert_called_once()
            self.assertEqual(
                [c.args[1] for c in work.call_args_list], list(setup.MODELS)
            )
            self.assertEqual(
                {c.args[0] for c in check.call_args_list},
                {"e5", "llm", "voice", "siglip", "vl", "turbo", "pix2pix"},
            )
            activate.assert_called_once()
            self.assertTrue(center.job["success"])
            self.assertFalse(center.job["running"])

    def test_disk_and_cancel(self):
        with (
            patch.object(setup, "plan", return_value=dict(required=100, free=0)),
            patch.object(setup, "prepare") as prepare,
        ):
            center.run("model-setup", None)
            self.assertIn("磁盘", center.job["message"])
            prepare.assert_not_called()
        with (
            patch.object(setup, "plan", return_value=dict(required=0, free=100)),
            patch.object(setup, "prepare", side_effect=center.cancel.set),
            patch.object(center, "work") as work,
        ):
            center.run("model-setup", None)
            work.assert_not_called()
            self.assertIn("暂停", center.job["message"])

    def test_repair(self):
        with (
            patch.object(setup, "plan", return_value=dict(required=0, free=100)),
            patch.object(setup, "prepare"),
            patch.object(setup, "check", side_effect=RuntimeError("private")),
            patch.object(center, "work"),
            patch.object(setup, "activate") as activate,
        ):
            center.run("model-setup", None)
            self.assertFalse(center.job["success"])
            self.assertNotIn("private", str(center.job))
            activate.assert_not_called()

    def test_managed_runtime(self):
        import sys
        from src import local_qwen

        with (
            patch.object(local_qwen, "MANAGED", False),
            patch.object(sys, "path", list(sys.path)),
        ):
            setup.python().parent.mkdir(parents=True)
            setup.python().touch()
            setup.packages().mkdir(parents=True)
            self.assertFalse(setup.activate())
            (setup.ENV / "deps").touch()
            (setup.ENV / "ready").touch()
            self.assertTrue(setup.activate())
            self.assertTrue(setup.activate())
            self.assertTrue(local_qwen.MANAGED)
            self.assertEqual(sys.path.count(str(setup.packages())), 1)

    def test_managed_cpu(self):
        import sys
        from src import local_qwen as q

        runtime = Mock()
        runtime.llama_supports_gpu_offload.return_value = False
        q.model.cache_clear()
        self.addCleanup(q.model.cache_clear)
        with (
            patch.object(q, "MANAGED", True),
            patch.object(q, "WEIGHTS") as weights,
            patch.dict(sys.modules, llama_cpp=runtime),
        ):
            weights.stat.return_value.st_size = 6577841376
            q.model()
            self.assertEqual(runtime.Llama.call_args.kwargs["n_gpu_layers"], 0)

    def test_existing_environment_skips_installer(self):
        setup.python().parent.mkdir(parents=True)
        setup.python().touch()
        (setup.ENV / "deps").touch()
        with (
            patch.object(setup, "has_lexical", return_value=True),
            patch.object(setup, "command") as command,
            patch.object(center.voice_setup, "download") as download,
        ):
            setup.prepare()
            download.assert_not_called()
            command.assert_called_once_with(
                [setup.python(), "-I", "-m", "pip", "check"], 120
            )

    def test_upgrade_only_installs_dictionary_dependencies(self):
        setup.python().parent.mkdir(parents=True)
        setup.python().touch()
        (setup.ENV / "deps").touch()
        with (
            patch.object(setup, "command") as run,
            patch.object(center.voice_setup, "download") as download,
        ):
            self.assertTrue(setup.plan()["lexical_missing"])
            setup.prepare()
            download.assert_not_called()
            self.assertIn("requirements-rag.txt", str(run.call_args_list))
            self.assertNotIn("requirements-full.txt", str(run.call_args_list))
