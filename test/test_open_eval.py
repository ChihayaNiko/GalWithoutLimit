import unittest
from eval.open_data import load, verify, pipeline, pools
from eval.runner import evaluate


class OpenEval(unittest.TestCase):
    def test_dataset(self):
        meta = verify()
        self.assertEqual(meta["questions"], {"zh": 1190, "ja": 4442})
        self.assertGreater(meta["pairs"], 20)
        for lang in ["zh", "ja"]:
            rows = load("qa-" + lang)
            self.assertEqual(len(set(row["id"] for row in rows)), len(rows))
            for r in rows:
                for q in r["qas"]:
                    self.assertTrue(
                        all(r["text"].startswith(a, n) for n, a in q["answers"])
                    )
            for target, pool in pools(rows):
                self.assertEqual(len(pool), 8)
                self.assertIn(target, pool)
                self.assertEqual(8, len({x["text"] for x in pool}))

    def test_pipeline(self):
        rows = pipeline()
        self.assertGreater(len(rows), 500)
        self.assertEqual(len({r["id"] for r in rows}), len(rows))
        for family in ("crosswoz", "jmultiwoz", "asp-ja", "asp-zh"):
            r = next(x for x in rows if x["id"].startswith(family))
            self.assertNotIn(r["hidden"][0], str(r["opening"]))
            result = evaluate(r)
            self.assertTrue(result["passed"], result["errors"])
            with self.assertRaises(ValueError):
                evaluate(r, mode="live", key="dummy")

    def test_multi_turn(self):
        rows = [r for r in pipeline() if r["source"] in ("crosswoz", "jmultiwoz")]
        self.assertGreater(sum(r.get("rounds", 1) == 2 for r in rows), 500)
        self.assertGreater(len({r["line"] for r in rows}), len(rows) * 0.8)
        c = next(r for r in rows if r["id"] == "crosswoz.10651")
        self.assertTrue(evaluate(c)["passed"])

    def test_unicode_and_long_prompts(self):
        ids = {
            "crosswoz.11249",
            "jmultiwoz.dialogue_1348alif",
            "jmultiwoz.dialogue_4097otNs",
        }
        rows = [r for r in pipeline() if r["id"] in ids]
        self.assertEqual(len(rows), 3)
        for r in rows:
            result = evaluate(r)
            self.assertTrue(result["passed"], result["errors"])
