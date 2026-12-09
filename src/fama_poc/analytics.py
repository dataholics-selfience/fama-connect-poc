"""Admin analytics: everything computed from the decision store, the metrics registry and the audit chain."""

from __future__ import annotations

from collections import Counter, defaultdict
from decimal import Decimal

import numpy as np

from .runtime import Runtime


def _pct(values: list[float], q: float) -> float:
    return round(float(np.percentile(values, q)), 2) if values else 0.0


def summarize(rt: Runtime) -> dict:
    ds = rt.store.all()
    outcomes = Counter(d.outcome for d in ds)
    attempts = Counter(d.attempts for d in ds if d.attempts)
    delivered = [d for d in ds if d.outcome == "delivered"]
    denial_codes = Counter(d.code for d in ds if d.outcome == "denied")
    failures: dict[str, Counter] = defaultdict(Counter)
    for (name, labels), val in rt.metrics.counters.items():
        if name == "fama_check_failures_total":
            lab = dict(labels)
            failures[lab["check"]][lab["code"]] += int(val)
    by_cat: Counter = Counter()
    revenue = Decimal("0")
    shap_sum: dict[str, float] = defaultdict(float)
    reviewed = 0
    for d in delivered:
        if d.product:
            by_cat[d.product["category"]] += 1
        if d.quote:
            revenue += Decimal(d.quote["total"])
        if d.review:
            reviewed += d.review["needs_compliance_review"]
            for c in d.review["model_score"]["contributions"]:
                shap_sum[c["label"]] += abs(c["shap"])
    n_del = len(delivered)
    latencies = rt.metrics.values("fama_decision_latency_ms")
    chain = rt.audit.verify()
    redactions = {dict(l)["type"]: int(v) for (n, l), v in rt.metrics.counters.items() if n == "fama_pii_redactions_total"}
    dsr = {dict(l)["type"]: int(v) for (n, l), v in rt.metrics.counters.items() if n == "fama_dsr_total"}
    total = len(ds)
    return {
        "totals": {"decisions": total, "delivered": outcomes["delivered"], "denied": outcomes["denied"], "refused": outcomes["refused"],
                   "first_attempt_pass_rate": round(attempts[1] / total, 3) if total else 0.0,
                   "retried_then_delivered": sum(1 for d in delivered if d.attempts > 1)},
        "attempts": {str(k): attempts.get(k, 0) for k in (1, 2, 3)},
        "denial_codes": dict(denial_codes),
        "check_failures": {k: dict(v) for k, v in failures.items()},
        "latency_ms": {"p50": _pct(latencies, 50), "p95": _pct(latencies, 95), "p99": _pct(latencies, 99), "n": len(latencies)},
        "review_rate": round(reviewed / n_del, 3) if n_del else 0.0,
        "quoted_value_usd": str(revenue),
        "by_category": dict(by_cat),
        "shap_global": sorted(({"label": k, "mean_abs_shap": round(v / n_del, 4)} for k, v in shap_sum.items()),
                              key=lambda x: -x["mean_abs_shap"]) if n_del else [],
        "privacy": {"redactions": redactions, "dsr": dsr, "consent_entries": len(rt.ledger.entries),
                    "do_not_sell_share_subjects": len(rt.sale_share.opted_out),
                    "erased_decisions": sum(1 for d in ds if d.erased)},
        "audit": {"blocks": len(rt.audit), "valid": chain["valid"], "head": chain.get("head"),
                  "first_invalid_index": chain["first_invalid_index"]},
        "model": rt.risk.card,
    }
