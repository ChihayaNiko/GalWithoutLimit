import tempfile
import unittest
from pathlib import Path
from subprocess import TimeoutExpired
from unittest.mock import Mock, patch

from src.deepseek import ProviderFailure
from src.harness import CircuitBreaker, CircuitOpen, Harness, ImportModel, is_provider_transient
from src.novel import NovelFailure


class HarnessTest(unittest.TestCase):
    def test_circuit_opens_and_allows_single_recovery_probe(self):
        now = 0
        breaker = CircuitBreaker(threshold=2, cooldown=30, clock=lambda: now)
        failing = Mock(side_effect=ProviderFailure("rate limit", transient=True))
        for _ in range(2):
            with self.assertRaises(ProviderFailure):
                breaker.call(failing, is_provider_transient)
        with self.assertRaises(CircuitOpen):
            breaker.call(failing, is_provider_transient)
        self.assertEqual(failing.call_count, 2)

        now = 31

        def probe():
            with self.assertRaises(CircuitOpen):
                breaker.call(failing, is_provider_transient)
            return "ok"

        self.assertEqual(breaker.call(probe, is_provider_transient), "ok")
        self.assertEqual(breaker.call(lambda: "closed", is_provider_transient), "closed")

    def test_import_retries_only_transient_failures(self):
        model = Mock()
        model.complete.side_effect = [ProviderFailure("rate", transient=True, retry_after=4), {"ok": True}]
        pause = Mock()
        importer = ImportModel(model, CircuitBreaker(), pause=pause)
        self.assertEqual(importer.complete("example"), {"ok": True})
        pause.assert_called_once_with(4)

        model.complete.reset_mock(side_effect=True)
        model.complete.side_effect = ProviderFailure("bad key")
        with self.assertRaises(ProviderFailure):
            importer.complete("example")
        model.complete.assert_called_once_with("example")

    def test_novel_failure_never_relaunches_and_opens_outer_circuit(self):
        harness = Harness("example")
        with patch("src.harness.write_novel", side_effect=TimeoutExpired("ainovel-cli", 1)) as run:
            for _ in range(3):
                with self.assertRaises(TimeoutExpired):
                    harness.run_novel(Path("work"), Path("story.md"), timeout=1)
            with self.assertRaises(CircuitOpen):
                harness.run_novel(Path("work"), Path("story.md"))
            self.assertEqual(run.call_count, 3)

    def test_novel_circuit_does_not_count_validation_errors(self):
        harness = Harness("example")
        with patch("src.harness.write_novel", side_effect=ValueError("bad brief")) as run:
            for _ in range(5):
                with self.assertRaisesRegex(ValueError, "bad brief"):
                    harness.run_novel(Path("work"))
            self.assertEqual(run.call_count, 5)

    def test_interrupted_run_without_committed_chapters_is_failure(self):
        harness = Harness("example")
        with tempfile.TemporaryDirectory() as path, patch("src.harness.write_novel", return_value=Path(path)):
            with self.assertRaisesRegex(NovelFailure, "还没有提交章节"):
                harness.run_novel(Path(path))

    def test_run_game_passes_materialized_markdown_to_writer(self):
        harness = Harness("example")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            brief = root / "story.md"
            game = root / "game"
            workspace = root / "book"

            def import_game(*args, **kwargs):
                brief.write_text("## 原作剧情\n续写从候车室开始。", encoding="utf-8")
                return brief

            def run_novel(path, material):
                self.assertEqual(path, workspace)
                self.assertEqual(material, brief)
                self.assertIn("候车室", material.read_text(encoding="utf-8"))
                return workspace / "output/novel"

            with (
                patch.object(harness, "import_game", side_effect=import_game),
                patch.object(harness, "run_novel", side_effect=run_novel) as write,
            ):
                self.assertEqual(harness.run_game(game, brief, workspace), workspace / "output/novel")
                write.assert_called_once_with(workspace, brief)
