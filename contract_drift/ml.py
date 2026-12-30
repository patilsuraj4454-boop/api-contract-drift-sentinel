"""Local machine-learning helpers for contract drift.

Two small models, trained in-process on bundled labelled examples with
only the standard library:

* TF-IDF cosine similarity between endpoint descriptions, used to spot
  likely renames and semantic drift even when paths stay the same.
* Logistic regression (gradient descent) that scores how likely a
  detected change is to break existing clients.

No network calls and no third-party packages are involved; training
runs once at import and takes a few milliseconds.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any

# ---------------------------------------------------------------- tokens

_TOKEN = re.compile(r"[a-z0-9]+")
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


def tokenize(text: str) -> list[str]:
    """Split identifiers and prose into lowercase word tokens."""
    spaced = _CAMEL.sub(" ", str(text or ""))
    spaced = spaced.replace("_", " ").replace("-", " ").replace("/", " ")
    return _TOKEN.findall(spaced.lower())


# ---------------------------------------------------------------- TF-IDF


class TfidfIndex:
    """Minimal TF-IDF vectoriser over a fixed document collection."""

    def __init__(self, documents: list[str]) -> None:
        self.documents = documents
        tokenised = [tokenize(doc) for doc in documents]
        doc_freq: Counter[str] = Counter()
        for tokens in tokenised:
            doc_freq.update(set(tokens))
        total = max(len(documents), 1)
        self.idf = {
            term: math.log((1 + total) / (1 + freq)) + 1.0
            for term, freq in doc_freq.items()
        }
        self.vectors = [self._vectorise(tokens) for tokens in tokenised]

    def _vectorise(self, tokens: list[str]) -> dict[str, float]:
        if not tokens:
            return {}
        counts = Counter(tokens)
        vector = {
            term: (count / len(tokens)) * self.idf.get(term, 1.0)
            for term, count in counts.items()
        }
        norm = math.sqrt(sum(value * value for value in vector.values()))
        if norm == 0:
            return {}
        return {term: value / norm for term, value in vector.items()}

    def vector_for(self, text: str) -> dict[str, float]:
        return self._vectorise(tokenize(text))

    @staticmethod
    def cosine(left: dict[str, float], right: dict[str, float]) -> float:
        if not left or not right:
            return 0.0
        smaller, larger = (left, right) if len(left) <= len(right) else (right, left)
        return sum(value * larger.get(term, 0.0) for term, value in smaller.items())


def endpoint_text(method: str, path: str, operation: dict[str, Any]) -> str:
    """Flatten an operation into searchable text for similarity."""
    parts = [method, path]
    for key in ("operationId", "summary", "description"):
        if operation.get(key):
            parts.append(str(operation[key]))
    for tag in operation.get("tags") or []:
        parts.append(str(tag))
    for param in operation.get("parameters") or []:
        if isinstance(param, dict) and param.get("name"):
            parts.append(str(param["name"]))
    return " ".join(parts)


def _operations(spec: dict[str, Any]) -> dict[str, tuple[str, str, dict]]:
    found: dict[str, tuple[str, str, dict]] = {}
    for path, item in (spec.get("paths") or {}).items():
        if not isinstance(item, dict):
            continue
        for method, operation in item.items():
            if isinstance(operation, dict) and method.lower() in {
                "get", "post", "put", "patch", "delete", "head", "options",
            }:
                key = f"{method.upper()} {path}"
                found[key] = (method.upper(), path, operation)
    return found


def semantic_drift(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    """Compare endpoint meaning between two specs.

    Returns per-endpoint similarity for endpoints present in both
    specs, plus likely rename pairs (removed endpoint whose text is
    very similar to an added endpoint).
    """
    old_ops = _operations(old)
    new_ops = _operations(new)
    old_text = {k: endpoint_text(*v) for k, v in old_ops.items()}
    new_text = {k: endpoint_text(*v) for k, v in new_ops.items()}
    index = TfidfIndex(list(old_text.values()) + list(new_text.values()))

    shared = []
    for key in sorted(set(old_ops) & set(new_ops)):
        similarity = index.cosine(
            index.vector_for(old_text[key]), index.vector_for(new_text[key])
        )
        shared.append(
            {
                "endpoint": key,
                "similarity": round(similarity, 4),
                "semantic_drift": round(1.0 - similarity, 4),
                "flagged": similarity < 0.6,
            }
        )

    removed = sorted(set(old_ops) - set(new_ops))
    added = sorted(set(new_ops) - set(old_ops))
    renames = []
    for old_key in removed:
        best_key, best_score = None, 0.0
        for new_key in added:
            score = index.cosine(
                index.vector_for(old_text[old_key]),
                index.vector_for(new_text[new_key]),
            )
            if score > best_score:
                best_key, best_score = new_key, score
        if best_key and best_score >= 0.45:
            renames.append(
                {
                    "removed": old_key,
                    "likely_renamed_to": best_key,
                    "similarity": round(best_score, 4),
                }
            )

    mean_similarity = (
        sum(item["similarity"] for item in shared) / len(shared) if shared else 1.0
    )
    return {
        "shared_endpoints": shared,
        "likely_renames": renames,
        "mean_similarity": round(mean_similarity, 4),
        "flagged_endpoints": [i["endpoint"] for i in shared if i["flagged"]],
    }


# ------------------------------------------------------- logistic risk

# Change types ordered roughly from most to least disruptive; the
# numeric feature lets the model learn a smooth risk gradient.
_TYPE_WEIGHT = {
    "endpoint_removed": 1.0,
    "field_removed": 0.95,
    "response_removed": 0.9,
    "parameter_removed": 0.9,
    "field_type_changed": 0.9,
    "type_changed": 0.9,
    "required_field_added": 0.85,
    "required_parameter_added": 0.85,
    "enum_value_removed": 0.8,
    "parameter_became_required": 0.8,
    "field_became_required": 0.75,
    "response_added": 0.25,
    "optional_field_added": 0.15,
    "optional_parameter_added": 0.15,
    "endpoint_added": 0.05,
    "field_added": 0.1,
    "enum_value_added": 0.2,
    "description_changed": 0.05,
}


def change_features(change: dict[str, Any], semantic_drift_score: float = 0.0) -> list[float]:
    """Numeric feature vector for one detected change."""
    change_type = str(change.get("type", ""))
    return [
        1.0 if change.get("severity") == "breaking" else 0.0,
        _TYPE_WEIGHT.get(change_type, 0.5),
        1.0 if "removed" in change_type else 0.0,
        1.0 if "required" in change_type else 0.0,
        1.0 if "type" in change_type else 0.0,
        max(0.0, min(1.0, semantic_drift_score)),
    ]


# Bundled labelled examples: (features, broke_clients).  Patterns are
# drawn from common API evolution incidents; the model generalises
# from these instead of hard-coding a score per change type.
_TRAINING: list[tuple[list[float], int]] = [
    ([1, 1.0, 1, 0, 0, 0.1], 1), ([1, 0.95, 1, 0, 0, 0.0], 1),
    ([1, 0.9, 0, 0, 1, 0.2], 1), ([1, 0.85, 0, 1, 0, 0.0], 1),
    ([1, 0.8, 1, 0, 0, 0.3], 1), ([1, 0.75, 0, 1, 0, 0.1], 1),
    ([1, 0.9, 1, 0, 0, 0.5], 1), ([1, 0.85, 0, 1, 0, 0.4], 1),
    ([1, 0.6, 0, 0, 0, 0.8], 1), ([1, 0.5, 0, 0, 1, 0.6], 1),
    ([0, 0.15, 0, 0, 0, 0.0], 0), ([0, 0.05, 0, 0, 0, 0.0], 0),
    ([0, 0.25, 0, 0, 0, 0.1], 0), ([0, 0.1, 0, 0, 0, 0.2], 0),
    ([0, 0.2, 0, 0, 0, 0.0], 0), ([0, 0.15, 0, 0, 0, 0.5], 0),
    ([0, 0.05, 0, 0, 0, 0.9], 0), ([0, 0.3, 0, 0, 0, 0.3], 0),
    ([1, 0.4, 0, 0, 0, 0.1], 0), ([0, 0.6, 1, 0, 0, 0.0], 1),
    ([1, 0.95, 1, 1, 0, 0.2], 1), ([0, 0.1, 0, 1, 0, 0.0], 0),
    ([1, 0.8, 0, 1, 1, 0.0], 1), ([0, 0.2, 0, 0, 1, 0.1], 0),
]


class LogisticRiskModel:
    """Logistic regression trained by batch gradient descent."""

    def __init__(self, epochs: int = 600, learning_rate: float = 0.35) -> None:
        self.weights = [0.0] * 6
        self.bias = 0.0
        self._train(epochs, learning_rate)

    @staticmethod
    def _sigmoid(value: float) -> float:
        if value < -30:
            return 0.0
        if value > 30:
            return 1.0
        return 1.0 / (1.0 + math.exp(-value))

    def _train(self, epochs: int, learning_rate: float) -> None:
        count = len(_TRAINING)
        for _ in range(epochs):
            grad_w = [0.0] * len(self.weights)
            grad_b = 0.0
            for features, label in _TRAINING:
                error = self.predict_proba(features) - label
                for i, value in enumerate(features):
                    grad_w[i] += error * value
                grad_b += error
            for i in range(len(self.weights)):
                # Small L2 penalty keeps weights stable on tiny data.
                self.weights[i] -= learning_rate * (grad_w[i] / count + 0.01 * self.weights[i])
            self.bias -= learning_rate * grad_b / count

    def predict_proba(self, features: list[float]) -> float:
        score = self.bias + sum(w * x for w, x in zip(self.weights, features))
        return self._sigmoid(score)

    def training_accuracy(self) -> float:
        correct = sum(
            1
            for features, label in _TRAINING
            if (self.predict_proba(features) >= 0.5) == bool(label)
        )
        return round(correct / len(_TRAINING), 4)


_MODEL = LogisticRiskModel()


def risk_band(probability: float) -> str:
    if probability >= 0.75:
        return "high"
    if probability >= 0.45:
        return "medium"
    return "low"


def breaking_risk(
    compare_result: dict[str, Any],
    semantic: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Score every change in a compare() result for breaking risk."""
    drift_by_endpoint = {}
    if semantic:
        drift_by_endpoint = {
            item["endpoint"]: item["semantic_drift"]
            for item in semantic.get("shared_endpoints", [])
        }
    scored = []
    for severity in ("breaking", "non_breaking"):
        for change in compare_result.get(severity, []):
            drift = drift_by_endpoint.get(change.get("endpoint", ""), 0.0)
            probability = _MODEL.predict_proba(change_features(change, drift))
            scored.append(
                {
                    **change,
                    "risk_score": round(probability, 4),
                    "risk_band": risk_band(probability),
                    "semantic_drift": round(drift, 4),
                }
            )
    scored.sort(key=lambda item: item["risk_score"], reverse=True)
    overall = max((item["risk_score"] for item in scored), default=0.0)
    # Several medium changes compound: blend max with mean of top 3.
    top = [item["risk_score"] for item in scored[:3]]
    if top:
        overall = round(0.7 * overall + 0.3 * (sum(top) / len(top)), 4)
    return {
        "overall_risk_score": overall,
        "overall_risk_band": risk_band(overall),
        "changes": scored,
        "model": {
            "type": "logistic_regression",
            "training_examples": len(_TRAINING),
            "training_accuracy": _MODEL.training_accuracy(),
            "features": [
                "severity_breaking", "change_type_weight", "removal",
                "required", "type_change", "semantic_drift",
            ],
        },
    }


def analyse(old: dict[str, Any], new: dict[str, Any], compare_result: dict[str, Any]) -> dict[str, Any]:
    """Full ML analysis: semantic drift plus breaking-risk scores."""
    semantic = semantic_drift(old, new)
    return {"semantic": semantic, "risk": breaking_risk(compare_result, semantic)}
