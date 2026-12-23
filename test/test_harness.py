import unittest
from unittest.mock import Mock

from src.deepseek import ProviderFailure
from src.harness import CircuitBreaker, CircuitOpen, ImportModel, is_provider_transient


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
