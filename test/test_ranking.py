from unittest import TestCase, skipUnless

from src.eval_rag import evaluate
from src.ranking import bm25, rank
from test.rag_support import HAS_E5


class RetrievalQuality(TestCase):
    def test_lexical(self):
        result = evaluate()
        self.assertEqual(result["leaks"], 0)
        self.assertGreaterEqual(result["recall3"], 0.9)
        self.assertGreaterEqual(result["mrr6"], 0.85)

    @skipUnless(
        HAS_E5,
        "requires local E5 and sqlite-vec",
    )
    def test_real_embeddings(self):
        result = evaluate(True)
        self.assertEqual(result["leaks"], 0)
        self.assertGreaterEqual(result["recall3"], 0.9)
        self.assertGreaterEqual(result["mrr6"], 0.85)

    def test_bm25_length_and_frequency(self):
        once, twice, long = bm25("船票", ["船票丢了", "船票船票", "船票" + "雨" * 100])
        self.assertGreater(twice, once)
        self.assertGreater(once, long)

    def test_rerank_chronology_and_pair(self):
        rows = [
            (dict(text=t), 0.75)
            for t in ["甲与乙是朋友", "甲与乙是恋人", "甲与丙是搭档"]
        ]
        for q, expected in [("甲乙最早的关系", "朋友"), ("甲乙现在的关系", "恋人")]:
            self.assertIn(expected, rank(q, rows, 1, ["甲", "乙", "丙"])[0]["text"])

    def test_semantic_floor_for_old_turns(self):
        rows = [(dict(text="塔顶"), 0.49), (dict(text="灯光"), 0.8)]
        self.assertEqual(rank("航标", rows, 3, threshold=0.5), [dict(text="灯光")])

    def test_japanese_lexical(self):
        from src.eval_rag import evaluate_japanese

        result = evaluate_japanese()
        self.assertGreaterEqual(result["n"], 8)
        self.assertEqual(result["leaks"], 0)
        self.assertGreaterEqual(result["recall3"], 0.9)
        self.assertGreaterEqual(result["mrr6"], 0.85)

    @skipUnless(HAS_E5, "requires E5")
    def test_japanese_hybrid(self):
        from src.eval_rag import evaluate_japanese

        result = evaluate_japanese(True)
        self.assertEqual(result["leaks"], 0)
        self.assertGreaterEqual(result["recall3"], 0.9)
        self.assertGreaterEqual(result["mrr6"], 0.85)

    @skipUnless(HAS_E5, "requires E5")
    def test_language_pairs(self):
        from src.eval_rag import evaluate_languages

        for direction, metrics in evaluate_languages().items():
            with self.subTest(direction=direction):
                self.assertEqual(metrics["leaks"], 0)
                self.assertGreaterEqual(metrics["top3"], 14)
                self.assertGreaterEqual(metrics["top1"], 13)
