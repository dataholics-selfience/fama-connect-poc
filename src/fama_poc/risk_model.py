"""Advisory 'needs compliance review' score with SHAP explanations.

HONESTY NOTE: the training data is SYNTHETIC and its labels come from a hand-written rule plus noise,
so the model re-learns that rule. Its purpose is to demonstrate the explainability plumbing - training,
per-decision SHAP values, an additivity proof, a model card - not to predict real-world risk.
The deterministic rules in ``compliance.py`` stay the authority: this score can only add review.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from sklearn.ensemble import GradientBoostingClassifier
from sklearn.metrics import roc_auc_score
from sklearn.model_selection import train_test_split

from .catalog import Product
from .pricing import PriceResult

FEATURES = ["childrens_product", "food_contact", "prop65_flag", "imported", "made_in_usa_claim_requested",
            "marketing_claim_requested", "ship_to_california", "order_value_usd", "quantity", "color_count", "rush_order"]
LABELS = {
    "childrens_product": "Children's product", "food_contact": "Food-contact product", "prop65_flag": "Prop 65 flag",
    "imported": "Imported product", "made_in_usa_claim_requested": "'Made in USA' claim requested",
    "marketing_claim_requested": "Other marketing claim requested", "ship_to_california": "Ships to California",
    "order_value_usd": "Order value (USD)", "quantity": "Quantity", "color_count": "Imprint colors", "rush_order": "Rush order",
}
MODEL_FILE, CARD_FILE = "risk_model.joblib", "model_card.json"


def feature_vector(product: Product, parsed: dict, r: PriceResult) -> list[float]:
    claims = {c.lower() for c in parsed.get("claims_requested", [])}
    return [float(product.childrens_product or bool(parsed.get("childrens_use"))), float(product.food_contact),
            float(product.prop65_flag), float(product.origin != "US"), float("made in usa" in claims),
            float(bool(claims - {"made in usa"})), float(parsed.get("ship_to_state") == "CA"),
            float(r.total), float(r.qty), float(r.colors), float(r.rush)]


def synthetic_dataset(n: int = 4000, seed: int = 11) -> tuple[np.ndarray, np.ndarray]:
    """Generate n synthetic orders. Labels: logistic rule + noise (documented above)."""
    rng = np.random.default_rng(seed)
    kids = rng.random(n) < 0.15
    food = rng.random(n) < 0.3
    p65 = rng.random(n) < 0.2
    imported = rng.random(n) < 0.7
    usa_claim = rng.random(n) < 0.12
    mkt_claim = rng.random(n) < 0.15
    ca = rng.random(n) < 0.2
    qty = np.exp(rng.normal(6.0, 1.0, n)).clip(25, 50000).round()
    value = qty * rng.uniform(1, 14, n) + rng.uniform(30, 300, n)
    colors = rng.integers(1, 6, n)
    rush = rng.random(n) < 0.2
    logit = (-3.0 + 2.4 * kids + 1.0 * food + 1.3 * p65 * (0.5 + ca) + 1.6 * (usa_claim & imported)
             + 0.9 * mkt_claim + 0.0001 * value + 0.15 * (colors > 3) + 0.2 * rush + rng.normal(0, 0.35, n))
    y = (rng.random(n) < 1 / (1 + np.exp(-logit))).astype(int)
    X = np.column_stack([kids, food, p65, imported, usa_claim, mkt_claim, ca, value, qty, colors, rush]).astype(float)
    return X, y


@dataclass
class Explanation:
    probability: float
    base_value: float
    contributions: list[dict]  # sorted by |shap| desc: feature, label, value, shap
    additivity_error: float
    additive: bool

    def to_dict(self) -> dict:
        return {"probability": round(self.probability, 4), "base_value": round(self.base_value, 4),
                "contributions": self.contributions, "additivity_error": self.additivity_error, "additive": self.additive}


class RiskModel:
    def __init__(self, clf: GradientBoostingClassifier, card: dict):
        import shap  # imported lazily: it is slow to import and only needed to explain

        self.clf, self.card = clf, card
        self._explainer = shap.TreeExplainer(clf)

    def explain(self, x: list[float]) -> Explanation:
        arr = np.asarray([x], dtype=float)
        raw = float(self.clf.decision_function(arr)[0])
        sv = np.asarray(self._explainer.shap_values(arr))[0]
        base = float(np.ravel(self._explainer.expected_value)[0])
        err = abs(base + float(sv.sum()) - raw)  # SHAP local accuracy: base + sum(shap) == model output
        contrib = [{"feature": f, "label": LABELS[f], "value": float(v), "shap": round(float(s), 5)}
                   for f, v, s in zip(FEATURES, x, sv)]
        contrib.sort(key=lambda c: -abs(c["shap"]))
        prob = float(self.clf.predict_proba(arr)[0, 1])
        return Explanation(prob, base, contrib, err, err < 1e-6)

    def global_importance(self, X: np.ndarray) -> list[dict]:
        sv = np.abs(np.asarray(self._explainer.shap_values(X))).mean(axis=0)
        return sorted(({"feature": f, "label": LABELS[f], "mean_abs_shap": round(float(s), 5)} for f, s in zip(FEATURES, sv)),
                      key=lambda d: -d["mean_abs_shap"])


def train(n: int = 4000, seed: int = 11) -> tuple[GradientBoostingClassifier, dict, np.ndarray]:
    X, y = synthetic_dataset(n, seed)
    Xtr, Xte, ytr, yte = train_test_split(X, y, test_size=0.25, random_state=seed, stratify=y)
    clf = GradientBoostingClassifier(n_estimators=80, max_depth=3, learning_rate=0.1, random_state=seed).fit(Xtr, ytr)
    card = {"model": "GradientBoostingClassifier(n_estimators=80, max_depth=3)", "task": "advisory 'needs compliance review' score",
            "data": f"{n} SYNTHETIC orders, labels from a hand-written logistic rule + noise (seed {seed})",
            "auc_holdout": round(float(roc_auc_score(yte, clf.predict_proba(Xte)[:, 1])), 4),
            "positive_rate": round(float(y.mean()), 4), "features": FEATURES,
            "intended_use": "Demonstrate SHAP plumbing. Not predictive of real compliance risk.",
            "limits": "Re-learns its own synthetic rule; deterministic rules remain the authority; score can only add review."}
    return clf, card, Xte


def save(clf: GradientBoostingClassifier, card: dict, directory: Path) -> None:
    """Write the model (joblib) and its model card (JSON). Artifacts are generated locally by
    ``scripts/setup_explainability.py`` and git-ignored: never load a pickle you did not create yourself."""
    import joblib

    directory.mkdir(parents=True, exist_ok=True)
    joblib.dump(clf, directory / MODEL_FILE)
    (directory / CARD_FILE).write_text(json.dumps(card, indent=2) + "\n", encoding="utf-8")


def load_or_train(directory: Path, n: int = 4000, seed: int = 11) -> RiskModel:
    """Load artifacts/risk_model.joblib if present, else train in memory (a few seconds) - never silently stale."""
    path = Path(directory) / MODEL_FILE
    card_path = Path(directory) / CARD_FILE
    if path.exists() and card_path.exists():
        import joblib
        return RiskModel(joblib.load(path), json.loads(card_path.read_text(encoding="utf-8")))
    clf, card, _ = train(n, seed)
    return RiskModel(clf, card)
