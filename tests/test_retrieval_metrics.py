import unittest
import math

from rama_slm.knowledge.metrics import retrieval_metrics


class RetrievalMetricTests(unittest.TestCase):
    def test_metrics_use_ranked_relevant_ids_and_cutoff(self):
        metrics = retrieval_metrics(
            {"q1": ["A", "B", "C"]},
            {"q1": {"A", "C"}},
            cutoffs=(1, 2, 3),
        )

        self.assertEqual(metrics["precision@1"], 1.0)
        self.assertEqual(metrics["recall@1"], 0.5)
        self.assertEqual(metrics["mrr@1"], 1.0)
        self.assertEqual(metrics["precision@2"], 0.5)
        self.assertEqual(metrics["recall@2"], 0.5)
        self.assertEqual(metrics["mrr@2"], 1.0)
        self.assertEqual(metrics["recall@3"], 1.0)
        self.assertEqual(metrics["mrr@3"], 1.0)
        expected_ndcg = (1 + 1 / math.log2(4)) / (1 + 1 / math.log2(3))
        self.assertAlmostEqual(metrics["ndcg@3"], expected_ndcg)

    def test_empty_labels_and_invalid_cutoffs_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "labeled benchmark"):
            retrieval_metrics({}, {})
        with self.assertRaisesRegex(ValueError, "cutoffs must be positive"):
            retrieval_metrics({"q1": []}, {"q1": {"A"}}, cutoffs=(0,))


if __name__ == "__main__":
    unittest.main()
