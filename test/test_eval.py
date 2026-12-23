import unittest
from unittest.mock import patch
from eval.runner import cases, evaluate
from eval.tracing import Budget
from eval.metrics import trajectory, compare


class Evaluation(unittest.TestCase):
    def test_split(self):
        rows = cases()
        self.assertEqual(len(set(c["id"] for c in rows)), 200)
        self.assertEqual(len({c["story"] for c in rows}), 20)
        for c in rows:
            self.assertEqual(
                len({x["split"] for x in rows if x["story"] == c["story"]}), 1
            )

    @patch("src.deepseek.urlopen", side_effect=AssertionError("network"))
    def test_sandbox(self, http):
        from src import play

        before = set(play._sessions)
        for c in cases()[:10]:
            with self.subTest(case=c["id"]):
                r = evaluate(c)
                self.assertTrue(r["passed"], r["errors"])
                self.assertTrue(r["spans"])
                again = evaluate(c, mode="replay", tape=r["tape"])
                self.assertTrue(again["passed"], again["errors"])
                self.assertFalse(evaluate(c, mode="replay", tape=[])["passed"])
        self.assertEqual(set(play._sessions), before)
        http.assert_not_called()

    def test_detect_leak(self):
        c = cases()[0]
        tape = evaluate(c)["tape"]
        for entry in tape:
            if entry["role"] == "scene-writer":
                entry["response"]["lines"][0]["text"] = c["hidden"][0]
        self.assertIn(
            "forbidden-output", evaluate(c, mode="replay", tape=tape)["errors"]
        )

    def test_order(self):
        self.assertFalse(trajectory(["scene-writer", "game-master"], 2))
        self.assertFalse(trajectory(["game-master", "presentation-director"], 2))

    def test_budget(self):
        b = Budget(1)
        b.reserve()
        with self.assertRaises(RuntimeError):
            b.reserve()

    def test_diff(self):
        self.assertEqual(
            compare({"a": True, "b": False}, {"a": False, "b": True})["regressed"],
            ["a"],
        )

    def test_http_accounting_and_judge(self):
        from io import BytesIO
        import json
        from eval.cli import summary

        c = cases()[0]
        answers = {entry["role"]: entry["response"] for entry in evaluate(c)["tape"]}
        answers["judge"] = dict(agency=4, continuity=5, reason="有回应")
        from eval.tracing import Recorder

        def fake(rec, *args, **kwargs):
            rec.budget.reserve()
            s = rec.local.span
            s["http"] += 1
            body = json.dumps(answers[s["role"]])
            return BytesIO(
                json.dumps(
                    dict(
                        usage={"prompt_tokens": 10, "completion_tokens": 3},
                        choices=[{"message": {"content": body}}],
                    )
                ).encode()
            )

        with patch.object(Recorder, "transport", fake):
            r = evaluate(c, "live", budget=Budget(9), key="fake", judge=True)
        self.assertTrue(r["passed"], r["errors"])
        self.assertEqual(summary([r])["input_tokens"], 90)
        self.assertEqual(summary([r])["generation_input_tokens"], 80)
        self.assertEqual(
            [s["usage"][0]["completion_tokens"] for s in r["spans"] if s["actor"]],
            [3, 3],
        )
        self.assertEqual(r["judge"]["agency"], 4)

    @patch("eval.tracing.urlopen")
    def test_http_retry_cannot_bypass_budget(self, http):
        from io import BytesIO

        http.return_value = BytesIO(b'{"choices":[{"message":{"content":""}}]}')
        r = evaluate(cases()[0], "live", budget=Budget(1), key="fake")
        self.assertFalse(r["passed"])
        self.assertEqual(http.call_count, 1)
        self.assertIn("budget", str(r["errors"]))

    def test_corrupted_event_replay(self):
        c = cases()[2]
        tape = evaluate(c)["tape"]
        next(x for x in tape if x["role"] == "续写事件提取")["response"]["events"] = []
        self.assertIn("event", evaluate(c, "replay", tape=tape)["errors"])
