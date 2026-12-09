"""The decision engine: redact -> consent -> scope guard -> (parse -> CHECK 1 -> price -> draft -> CHECK 2 ->
narrate -> CHECK 3) x up to 3 attempts -> deliver, deny by design, or refuse by name.

Outcomes
    delivered  all three checks passed (on attempt 1, 2 or 3)
    denied     the request itself is out of scope or infeasible: answered at once, never retried
    refused    the model failed the checks three times: a named refusal, never a wrong answer
"""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable

from . import DISCLAIMER, checks, compliance, privacy
from .audit import AuditChain, sha256_text
from .catalog import Catalog
from .config import Settings
from .llm import LLM, MockLLM, ALL_FAULTS
from .observability import LATENCY_BUCKETS_MS, Metrics, log_event, trace_id_var
from .pricing import PriceResult, RequestInfeasible, price
from .risk_model import RiskModel, feature_vector
from .search import HybridSearch

DENIAL_MESSAGES = {
    "below_moq": "The requested quantity is below this product's minimum order quantity.",
    "colors_exceed_max": "The requested number of imprint colors exceeds what this product supports.",
    "lead_time_infeasible": "The requested delivery date cannot be met, even with rush production.",
    "qty_above_limit": "The requested quantity is above the self-service limit; a sales representative must quote it.",
    "product_not_found": "No catalog product matched the request.",
    "quantity_missing": "Please tell me how many units you need (for example: '500 tote bags, 1-color logo').",
    "consent_required": "Consent to process your request is required when you provide contact details.",
}


@dataclass
class QuoteRequest:
    message: str
    customer_email: str | None = None
    ship_to_state: str | None = None
    consent: dict[str, bool] = field(default_factory=dict)
    gpc: bool = False  # Global Privacy Control signal (Sec-GPC: 1)
    simulate_faults: list[str] = field(default_factory=list)


@dataclass
class Decision:
    id: str
    trace_id: str
    ts: str
    outcome: str  # delivered | denied | refused
    code: str | None
    public_message: str | None
    attempts: int
    latency_ms: float
    message_redacted: str | None  # erased on deletion / retention expiry
    redactions: dict[str, int]
    subject: str | None
    parsed: dict | None = None
    product: dict | None = None
    quote: dict | None = None
    narrative: str | None = None
    review: dict | None = None
    attempt_trail: list[dict] = field(default_factory=list)
    privacy_actions: list[str] = field(default_factory=list)
    audit_hashes: list[str] = field(default_factory=list)
    detail: dict | None = None
    retain_until: str | None = None
    erased: bool = False
    llm: str = ""

    def public(self) -> dict:
        return {"id": self.id, "trace_id": self.trace_id, "outcome": self.outcome, "code": self.code,
                "message": self.public_message, "attempts": self.attempts, "quote": self.quote,
                "narrative": self.narrative, "review": self.review, "product": self.product,
                "checks": self.attempt_trail, "privacy": {"redactions": self.redactions, "actions": self.privacy_actions},
                "audit_block_hashes": self.audit_hashes, "detail": self.detail, "latency_ms": round(self.latency_ms, 2),
                "disclaimer": DISCLAIMER}


class DecisionStore:
    def __init__(self) -> None:
        self._items: dict[str, Decision] = {}
        self._lock = threading.Lock()

    def add(self, d: Decision) -> None:
        with self._lock:
            self._items[d.id] = d

    def get(self, decision_id: str) -> Decision | None:
        return self._items.get(decision_id)

    def all(self) -> list[Decision]:
        with self._lock:
            return list(self._items.values())

    def erase_subject(self, subject: str) -> int:
        """Right to delete: keep an anonymous tombstone (id, outcome, hashes), drop all content."""
        n = 0
        with self._lock:
            for d in self._items.values():
                if d.subject == subject and not d.erased:
                    _erase(d)
                    n += 1
        return n

    def find_subject(self, subject: str) -> list[Decision]:
        with self._lock:
            return [d for d in self._items.values() if d.subject == subject and not d.erased]

    def purge_expired(self, now: datetime) -> int:
        n = 0
        with self._lock:
            for d in self._items.values():
                if not d.erased and d.retain_until and datetime.fromisoformat(d.retain_until) <= now:
                    _erase(d)
                    n += 1
        return n


def _erase(d: Decision) -> None:
    d.message_redacted = None
    d.narrative = None
    d.parsed = None
    d.detail = None
    d.subject = None
    d.erased = True


class QuoteEngine:
    def __init__(self, settings: Settings, catalog: Catalog, search: HybridSearch, audit: AuditChain,
                 metrics: Metrics, store: DecisionStore, ledger: privacy.ConsentLedger,
                 sale_share: privacy.SaleShareRegistry, risk: RiskModel,
                 llm_factory: Callable[[list[str]], LLM] | None = None):
        self.s, self.catalog, self.search, self.audit = settings, catalog, search, audit
        self.metrics, self.store, self.ledger, self.sale_share, self.risk = metrics, store, ledger, sale_share, risk
        self._llm_factory = llm_factory or (lambda faults: MockLLM(faults))

    # ------------------------------------------------------------------ helpers
    def _block(self, event: str, trace_id: str, payload: dict, d: Decision) -> None:
        d.audit_hashes.append(self.audit.append(event, trace_id, payload).block_hash)

    def _finish(self, d: Decision, t0: float) -> Decision:
        d.latency_ms = (time.perf_counter() - t0) * 1000
        d.retain_until = (datetime.now(timezone.utc) + timedelta(days=self.s.retention_days)).isoformat()
        self.metrics.inc("fama_decisions_total", outcome=d.outcome, code=d.code or "none")
        self.metrics.observe("fama_decision_latency_ms", d.latency_ms, LATENCY_BUCKETS_MS)
        self.metrics.observe("fama_attempts", float(d.attempts), [1, 2, 3])
        self.store.add(d)
        log_event("decision", decision_id=d.id, outcome=d.outcome, code=d.code, attempts=d.attempts,
                  latency_ms=round(d.latency_ms, 2))
        return d

    def _deny(self, d: Decision, t0: float, code: str, message: str, detail: dict | None = None) -> Decision:
        d.outcome, d.code, d.public_message, d.detail = "denied", code, message, detail
        self._block("quote.denied", d.trace_id, {"decision": d.id, "code": code, "by_design": True, "retried": False,
                                                 "subject": d.subject}, d)
        return self._finish(d, t0)

    # ------------------------------------------------------------------ main flow
    def handle(self, req: QuoteRequest, trace_id: str | None = None) -> Decision:
        t0 = time.perf_counter()
        trace_id = trace_id or uuid.uuid4().hex[:16]
        trace_id_var.set(trace_id)
        did = "q_" + uuid.uuid4().hex[:12]
        clean, counts = privacy.redact(req.message)
        for kind, n in counts.items():
            self.metrics.inc("fama_pii_redactions_total", float(n), type=kind)
        subject = privacy.pseudonym(req.customer_email, self.s.pii_salt) if req.customer_email else None
        d = Decision(id=did, trace_id=trace_id, ts=datetime.now(timezone.utc).isoformat(), outcome="", code=None,
                     public_message=None, attempts=0, latency_ms=0.0, message_redacted=clean, redactions=counts, subject=subject)
        faults = [f for f in req.simulate_faults if f in ALL_FAULTS] if self.s.allow_fault_simulation else []
        llm = self._llm_factory(faults)
        d.llm = llm.name
        d.privacy_actions.append("pii_redacted_before_model:" + (",".join(sorted(counts)) or "none"))
        self._block("quote.received", trace_id, {"decision": did, "message_sha256": sha256_text(clean), "redactions": counts,
                                                 "subject": subject, "purpose": "quote_processing"}, d)

        # privacy: GPC and consent (purpose limitation)
        if subject:
            if req.gpc or self.sale_share.is_opted_out(subject):
                self.sale_share.opt_out(subject)
                d.privacy_actions.append("do_not_sell_share_honoured")
            for purpose, granted in req.consent.items():
                if purpose in privacy.PURPOSES:
                    self.ledger.record(subject, purpose, bool(granted))
            if not self.ledger.has_consent(subject, "quote_processing"):
                return self._deny(d, t0, "consent_required", DENIAL_MESSAGES["consent_required"])
            d.privacy_actions.append("consent_verified:quote_processing")
        d.privacy_actions.append("purpose_limited:quote_processing")

        # denial by design, before any model sees the text
        denied = checks.scope_guard(clean)
        if denied:
            return self._deny(d, t0, denied[0], denied[1])

        if not checks.text_numbers(clean):  # nothing to quote without a quantity: ask, don't guess
            return self._deny(d, t0, "quantity_missing", DENIAL_MESSAGES["quantity_missing"])

        feedback: list[str] = []
        last: list[checks.Violation] = []
        for attempt in range(1, self.s.max_attempts + 1):
            d.attempts = attempt
            entry: dict = {"attempt": attempt, "query": "skipped", "output": "skipped", "narrative": "skipped", "violations": []}
            d.attempt_trail.append(entry)
            self.metrics.inc("fama_attempts_total")
            try:
                parsed = llm.parse(clean, attempt, feedback)
            except Exception as exc:  # model/transport failure is a failed attempt, never a crash
                last = [checks.Violation("query", "model_error", "", type(exc).__name__)]
                entry["query"] = "fail"
                entry["violations"] = [v.to_dict() for v in last]
                feedback = [v.code for v in last]
                self._attempt_block(d, entry)
                continue
            # CHECK 1 - query
            v1 = checks.check_query(parsed, clean, self.catalog)
            entry["query"] = "fail" if v1 else "pass"
            if v1:
                last = v1
                entry["violations"] = [v.to_dict() for v in v1]
                self._count_failures(v1)
                feedback = [f"{v.check}:{v.code}:{v.field}" for v in v1]
                self._attempt_block(d, entry)
                continue
            if req.ship_to_state and not parsed.get("ship_to_state"):
                parsed["ship_to_state"] = req.ship_to_state.upper()[:2]
            d.parsed = parsed

            # resolve the product deterministically (hybrid search) unless the model named a verified sku
            sku = parsed.get("sku")
            if not sku:
                hits = self.search.search(parsed["product_query"], k=3)
                if not hits or hits[0].lexical_rank is None:  # a vector-only match is a suggestion, never a resolution
                    entry["output"] = entry["narrative"] = "n/a"
                    self._attempt_block(d, entry)
                    return self._deny(d, t0, "product_not_found", DENIAL_MESSAGES["product_not_found"])
                sku = hits[0].sku
            product = self.catalog.get(sku)
            d.product = {"sku": product.sku, "name": product.name, "category": product.category}

            # authoritative numbers; an infeasible REQUEST is denied by design, not retried
            need_by = self.s.today() + timedelta(days=parsed["need_by_days"]) if parsed.get("need_by_days") else None
            colors = parsed.get("colors") or 1
            try:
                truth: PriceResult = price(product, parsed["qty"], colors, need_by, self.s.today())
            except RequestInfeasible as exc:
                entry["output"] = entry["narrative"] = "n/a"
                self._attempt_block(d, entry)
                return self._deny(d, t0, exc.code, DENIAL_MESSAGES.get(exc.code, exc.code), exc.detail)

            # CHECK 2 - output
            try:
                draft = llm.draft({**parsed, "colors": colors}, product, {"as_of": self.s.today()}, attempt, feedback)
            except Exception as exc:
                draft = {}
                entry["draft_error"] = type(exc).__name__
            v2 = checks.check_output(draft, truth)
            entry["output"] = "fail" if v2 else "pass"
            if v2:
                last = v2
                entry["violations"] = [v.to_dict() for v in v2]
                self._count_failures(v2)
                feedback = [f"{v.check}:{v.code}:{v.field}" for v in v2]
                self._attempt_block(d, entry)
                continue

            # risk review: deterministic rules + advisory SHAP score (can only add review)
            triggers = compliance.review_triggers(product, parsed)
            expl = self.risk.explain(feature_vector(product, parsed, truth))
            review_required = bool(triggers) or expl.probability >= self.s.risk_threshold

            # CHECK 3 - narrative
            facts_sheet = checks.narrative_facts(product, truth, review_required)
            try:
                narrative = llm.narrate(facts_sheet, attempt, feedback)
            except Exception as exc:
                narrative, entry["narrative_error"] = "", type(exc).__name__
            v3 = checks.check_narrative(narrative, checks.build_facts(product, truth, review_required))
            entry["narrative"] = "fail" if v3 else "pass"
            if v3:
                last = v3
                entry["violations"] = [v.to_dict() for v in v3]
                self._count_failures(v3)
                feedback = [f"{v.check}:{v.code}" for v in v3]
                self._attempt_block(d, entry)
                continue

            self._attempt_block(d, entry)
            d.outcome, d.narrative = "delivered", narrative
            d.quote = _quote_dict(truth)
            d.review = {"needs_compliance_review": review_required, "rule_triggers": [t.to_dict() for t in triggers],
                        "model_score": expl.to_dict(), "threshold": self.s.risk_threshold,
                        "note": "Deterministic rules decide; the advisory score can only add review."}
            self._block("quote.delivered", trace_id, {"decision": did, "attempts": attempt, "narrative_sha256": sha256_text(narrative),
                                                      "quote_sha256": sha256_text(repr(sorted(d.quote.items()))),
                                                      "review_required": review_required, "subject": subject}, d)
            return self._finish(d, t0)

        # three failed attempts: refuse by name, never answer anyway
        d.outcome, d.code = "refused", "checks_exhausted"
        d.public_message = ("I could not produce an answer that passed every verification check after "
                            f"{self.s.max_attempts} attempts, so I am not giving one. A human sales representative will follow up.")
        d.detail = {"last_violations": [v.to_dict() for v in last]}
        self._block("quote.refused", trace_id, {"decision": did, "code": d.code, "attempts": d.attempts,
                                                "last_violation_codes": sorted({v.code for v in last}), "subject": subject}, d)
        return self._finish(d, t0)

    def _count_failures(self, violations: list[checks.Violation]) -> None:
        for v in violations:
            self.metrics.inc("fama_check_failures_total", check=v.check, code=v.code)

    def _attempt_block(self, d: Decision, entry: dict) -> None:
        self._block("attempt.checked", d.trace_id, {"decision": d.id, "attempt": entry["attempt"], "query": entry["query"],
                                                    "output": entry["output"], "narrative": entry["narrative"],
                                                    "violation_codes": sorted({v["code"] for v in entry["violations"]})}, d)


def _quote_dict(r: PriceResult) -> dict:
    return {"sku": r.sku, "qty": r.qty, "colors": r.colors, "unit_price": str(r.unit_price), "setup_fee": str(r.setup_fee),
            "subtotal": str(r.subtotal), "rush": r.rush, "rush_surcharge": str(r.rush_surcharge), "total": str(r.total),
            "all_in_unit": str(r.all_in_unit), "delivery_date": r.delivery_date.isoformat(),
            "lead_business_days": r.lead_business_days}
