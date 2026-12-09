"""Setup script for the explainability layer.

    python scripts/setup_explainability.py

1. generates SYNTHETIC orders (no real data exists in this repository),
2. trains the advisory 'needs compliance review' model,
3. proves SHAP additivity on a hold-out sample (base + sum(SHAP) == model output),
4. writes artifacts/risk_model.joblib (git-ignored), docs/explainability/model_card.json and a
   dependency-free SVG summary of global feature importance.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from fama_poc import risk_model as rm  # noqa: E402


def svg_bars(items: list[dict], title: str) -> str:
    width, row, left = 760, 26, 250
    mx = max((i["mean_abs_shap"] for i in items), default=1) or 1
    h = 60 + row * len(items)
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{h}" role="img" aria-label="{title}" font-family="system-ui,sans-serif" font-size="13">',
           '<rect width="100%" height="100%" fill="#ffffff"/>',
           f'<text x="16" y="26" font-size="15" font-weight="700" fill="#14213d">{title}</text>',
           '<text x="16" y="44" fill="#5b6577">SYNTHETIC data and model - demonstration only</text>']
    for n, it in enumerate(items):
        y = 62 + n * row
        w = it["mean_abs_shap"] / mx * (width - left - 90)
        out.append(f'<text x="16" y="{y + 14}" fill="#14213d">{it["label"]}</text>')
        out.append(f'<rect x="{left}" y="{y}" width="{w:.1f}" height="16" rx="4" fill="#1d4ed8"/>')
        out.append(f'<text x="{left + w + 8:.1f}" y="{y + 13}" fill="#5b6577">{it["mean_abs_shap"]:.3f}</text>')
    out.append("</svg>")
    return "\n".join(out)


def main() -> None:
    clf, card, Xte = rm.train()
    model = rm.RiskModel(clf, card)
    sample = Xte[:200]
    worst = max(model.explain(list(row)).additivity_error for row in sample)
    assert worst < 1e-6, f"SHAP additivity violated: {worst}"
    importance = model.global_importance(sample)
    card = {**card, "shap_additivity_max_error_on_200_holdout": worst, "global_importance": importance}
    rm.save(clf, card, ROOT / "artifacts")
    docs = ROOT / "docs" / "explainability"
    docs.mkdir(parents=True, exist_ok=True)
    (docs / "model_card.json").write_text(json.dumps(card, indent=2) + "\n", encoding="utf-8")
    (docs / "shap_summary.svg").write_text(svg_bars(importance, "Global importance - mean |SHAP| (log-odds)"), encoding="utf-8")
    print(f"AUC (synthetic hold-out): {card['auc_holdout']}")
    print(f"SHAP additivity max error on 200 hold-out rows: {worst:.2e}")
    print("wrote artifacts/risk_model.joblib, docs/explainability/model_card.json, docs/explainability/shap_summary.svg")


if __name__ == "__main__":
    main()
