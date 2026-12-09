"""Regulator pack: one self-contained, verifiable record per decision.

It answers, for a single quote: what was asked (redacted), which checks ran on which attempt and why each
failed, which numbers were recomputed, why compliance review was or was not required (rules + SHAP), which
privacy actions were taken, and the audit blocks that prove none of it was edited afterwards.
"""

from __future__ import annotations

from datetime import datetime, timezone

from . import DISCLAIMER
from .compliance import REGULATION_MAP
from .engine import Decision
from .runtime import Runtime

LIMITS = [
    "Demonstration only: synthetic catalog, synthetic training data, mock language model by default.",
    "The advisory score re-learns a hand-written synthetic rule; deterministic rules are the authority.",
    "Hash chain proves tamper-evidence of this log, not who wrote it; production needs external anchoring and key custody.",
    "Regulatory mapping is a design illustration, not legal advice.",
]


def build(rt: Runtime, d: Decision) -> dict:
    relevant = {"ccpa_cpra", "nist_ai_rmf"}
    if d.review:
        relevant |= {t["regulation"] for t in d.review["rule_triggers"]}
    history = rt.ledger.history(d.subject) if d.subject else []
    return {
        "pack_version": "1.0", "generated_at": datetime.now(timezone.utc).isoformat(), "disclaimer": DISCLAIMER,
        "decision": {"id": d.id, "trace_id": d.trace_id, "ts": d.ts, "outcome": d.outcome, "code": d.code,
                     "attempts": d.attempts, "max_attempts": rt.settings.max_attempts, "latency_ms": round(d.latency_ms, 2),
                     "language_model": d.llm, "erased": d.erased},
        "request": {"message_redacted": d.message_redacted, "redactions": d.redactions, "subject": d.subject},
        "verification": {
            "rule": "Check 1 query, check 2 output, check 3 narrative; up to 3 attempts, then a named refusal. "
                    "Denials by design are answered at once and never retried.",
            "attempts": d.attempt_trail},
        "result": {"quote": d.quote, "narrative": d.narrative, "public_message": d.public_message, "detail": d.detail},
        "compliance": {"review": d.review,
                       "regulations": {k: REGULATION_MAP[k] for k in sorted(relevant)}},
        "privacy": {"actions": d.privacy_actions, "purpose": "quote_processing", "retain_until": d.retain_until,
                    "consent_history": [{"purpose": h["purpose"], "granted": h["granted"], "ts": h["ts"],
                                         "policy_version": h["policy_version"]} for h in history],
                    "do_not_sell_share": bool(d.subject and rt.sale_share.is_opted_out(d.subject))},
        "audit": {"blocks": rt.audit.blocks(limit=1000, trace_id=d.trace_id), "chain": rt.audit.verify()},
        "limits": LIMITS,
    }
