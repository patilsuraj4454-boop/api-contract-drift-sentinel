import json
import unittest
from pathlib import Path

from contract_drift import compare, ml_analyse, semantic_drift
from contract_drift.ml import LogisticRiskModel, TfidfIndex, tokenize

ROOT = Path(__file__).resolve().parent.parent


def load(name):
    return json.loads((ROOT / "samples" / name).read_text())


class TestMl(unittest.TestCase):
    def test_tokenize_splits_identifiers(self):
        self.assertEqual(tokenize("getUser_orders/{id}"), ["get", "user", "orders", "id"])

    def test_tfidf_similarity(self):
        index = TfidfIndex(["list orders for customer", "delete legacy report"])
        same = index.cosine(index.vector_for("list orders"), index.vector_for("list orders"))
        diff = index.cosine(index.vector_for("list orders"), index.vector_for("delete report"))
        self.assertGreater(same, diff)

    def test_semantic_drift_sample(self):
        result = semantic_drift(load("old.json"), load("new.json"))
        self.assertIn("mean_similarity", result)
        self.assertIsInstance(result["likely_renames"], list)

    def test_risk_scores_breaking_higher(self):
        old, new = load("old.json"), load("new.json")
        result = ml_analyse(old, new, compare(old, new))
        changes = result["risk"]["changes"]
        self.assertTrue(changes)
        breaking = [c for c in changes if c["severity"] == "breaking"]
        other = [c for c in changes if c["severity"] != "breaking"]
        self.assertGreater(
            min(c["risk_score"] for c in breaking),
            max(c["risk_score"] for c in other),
        )
        self.assertGreaterEqual(result["risk"]["model"]["training_accuracy"], 0.8)

    def test_model_probabilities_bounded(self):
        model = LogisticRiskModel(epochs=50)
        self.assertTrue(0.0 <= model.predict_proba([1, 1, 1, 0, 0, 0]) <= 1.0)


if __name__ == "__main__":
    unittest.main()
