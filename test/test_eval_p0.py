"""Scorer contracts only. No model, dataset runner or HTTP."""

import unittest
from eval.p0 import score, aggregate
from eval.performance import performance


class Contracts(unittest.TestCase):
    def test_one_prediction_cannot_satisfy_two_facts(self):
        g = dict(kind="事件", terms=[["红票"]], refs=[1])
        c = dict(agent=1, inputs={"lines": [["夏", "红票"]]}, gold=[g, g])
        p = dict(
            kind="事件", summary="红票", refs=[1], certainty="explicit", people=["夏"]
        )
        self.assertEqual(score(c, [p])["tp"], 1)
        self.assertEqual(score(c, [dict(p, refs=[2])])["supported"], 0)

    def test_false_alarm(self):
        row = score(dict(agent=6, gold=False), dict(verdict="rewrite", issues=["矛盾"]))
        self.assertEqual(aggregate([row])["6"]["false_positive_rate"], 1)

    def test_role_boundary(self):
        c = dict(agent=5, gold=dict(terms=[["核实"]], forbidden=["白鹭"]))
        r = score(c, dict(intent="先核实白鹭的消息"))
        self.assertTrue(r["leak"])
        self.assertFalse(r["passed"])

    def test_unknown_cost(self):
        span = dict(role="judge", http=1, usage=[], ms=1, status="error")
        self.assertIsNone(performance([dict(spans=[span])], None)["cost"])

    def test_cached_cost(self):
        u = dict(prompt_tokens=100, prompt_cache_hit_tokens=50, completion_tokens=10)
        s = dict(role="writer", http=1, usage=[u], ms=1, status="ok")
        price = dict(input=2, cached=1, output=5, currency="CNY")
        self.assertAlmostEqual(performance([dict(spans=[s])], price)["cost"], 0.0002)

    def test_wrong_quote_costs_evidence(self):
        c = dict(
            agent=3,
            inputs={"lines": [["夏", "钥匙在窗台"]]},
            gold=[dict(kind="物品", terms=[["钥匙"]], refs=["S1"])],
        )
        item = dict(kind="物品", text="钥匙在窗台", refs=["S1"], quote="钥匙在柜子")
        result = score(c, [item])
        self.assertEqual(result["tp"], 1)
        self.assertFalse(result["passed"])

    def test_memory_denominator_includes_aborts(self):
        from eval.retention import summary

        r = summary(
            [
                {"retention": {"horizon": 50, "answer": True, "reached": True}},
                {"retention": {"horizon": 50}},
            ]
        )
        self.assertEqual(r["50"]["answer"], 0.5)
