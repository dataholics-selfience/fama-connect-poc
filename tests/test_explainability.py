import json

import numpy as np

from fama_poc import risk_model as rm
from fama_poc.config import ROOT


def test_training_data_is_synthetic_reproducible_and_learnable():
    X1, y1 = rm.synthetic_dataset(500, seed=3)
    X2, y2 = rm.synthetic_dataset(500, seed=3)
    assert np.array_equal(X1, X2) and np.array_equal(y1, y2)
    assert X1.shape[1] == len(rm.FEATURES) and 0.05 < y1.mean() < 0.7


def test_model_learns_above_chance_and_card_discloses_synthetic_origin(rt):
    assert rt.risk.card["auc_holdout"] > 0.7
    assert "SYNTHETIC" in rt.risk.card["data"] and "Not predictive" in rt.risk.card["intended_use"]


def test_shap_is_additive_for_a_wide_sample_of_orders(rt):
    X, _ = rm.synthetic_dataset(150, seed=99)
    worst = max(rt.risk.explain(list(row)).additivity_error for row in X)
    assert worst < 1e-6  # base value + sum(SHAP) == the model's raw output, every row


def test_shap_attributes_children_products_to_the_childrens_flag(rt):
    base = [0, 0, 0, 1, 0, 0, 0, 500.0, 100, 1, 0]
    kids = list(base); kids[0] = 1
    e = rt.risk.explain(kids)
    assert e.contributions[0]["feature"] == "childrens_product" and e.contributions[0]["shap"] > 0
    assert e.probability > rt.risk.explain(base).probability


def test_generated_docs_match_the_committed_setup_output():
    card = json.loads((ROOT / "docs" / "explainability" / "model_card.json").read_text())
    assert card["shap_additivity_max_error_on_200_holdout"] < 1e-6 and (ROOT / "docs" / "explainability" / "shap_summary.svg").exists()
