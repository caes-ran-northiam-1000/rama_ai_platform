from evaluation import evaluate_rankings, ndcg_at_k, precision_at_k, recall_at_k, reciprocal_rank


def test_ranking_metrics():
    ranked = ["d3", "d2", "d1"]
    relevant = {"d1", "d2"}
    assert precision_at_k(ranked, relevant, 2) == 0.5
    assert recall_at_k(ranked, relevant, 2) == 0.5
    assert reciprocal_rank(ranked, relevant) == 0.5
    assert 0 < ndcg_at_k(ranked, {"d1": 2, "d2": 1}, 3) <= 1


def test_evaluate_dataset():
    dataset = [{"query": "q1", "relevant_document_ids": ["d1"]}]
    result = evaluate_rankings(dataset, lambda q: [{"document_id": "d1"}, {"document_id": "d2"}])
    assert result["cases"] == 1
    assert result["metrics"]["mrr"] == 1
