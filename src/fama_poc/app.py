"""FastAPI application. Every route is a thin wrapper over the engine and its stores."""

from __future__ import annotations

import hmac
from datetime import datetime, timezone
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from jinja2 import Environment, FileSystemLoader, select_autoescape
from pydantic import BaseModel, Field

from . import DISCLAIMER, __version__, analytics, privacy, regpack
from .config import Settings
from .engine import QuoteRequest
from .observability import new_trace_id, trace_id_var
from .runtime import Runtime, build_runtime

TEMPLATES = Environment(loader=FileSystemLoader(Path(__file__).parent / "templates"),
                        autoescape=select_autoescape(["html"]))


class QuoteIn(BaseModel):
    message: str = Field(min_length=3, max_length=1000, description="Free-text quote request.")
    customer_email: str | None = Field(default=None, max_length=254)
    ship_to_state: str | None = Field(default=None, min_length=2, max_length=2)
    consent: dict[str, bool] = Field(default_factory=dict, description="e.g. {'quote_processing': true}")
    simulate_faults: list[str] = Field(default_factory=list, max_length=3,
                                       description="DEMO ONLY: fault injected into the mock model, one per attempt.")


class ConsentIn(BaseModel):
    email: str = Field(max_length=254)
    purpose: str
    granted: bool


class PrivacyRequestIn(BaseModel):
    type: str = Field(pattern="^(access|delete|opt_out_sale_share)$")
    email: str = Field(max_length=254)


def create_app(settings: Settings | None = None, runtime: Runtime | None = None) -> FastAPI:
    rt = runtime or build_runtime(settings)
    app = FastAPI(title="Fama Connect PoC - quote agent with a deterministic triple check", version=__version__,
                  description=DISCLAIMER)
    app.state.rt = rt

    def require_admin(x_admin_token: str | None = Header(default=None), token: str | None = Query(default=None)) -> None:
        supplied = x_admin_token or token or ""
        if not hmac.compare_digest(supplied.encode(), rt.settings.admin_token.encode()):
            raise HTTPException(status_code=401, detail="admin token required")

    @app.middleware("http")
    async def trace(request: Request, call_next):
        tid = request.headers.get("x-trace-id", "")[:32] or new_trace_id()
        trace_id_var.set(tid)
        response = await call_next(request)
        response.headers["X-Trace-Id"] = tid
        response.headers["X-Demo-Disclaimer"] = "demonstration-only"
        return response

    # ------------------------------------------------------------------ public
    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def home() -> str:
        return TEMPLATES.get_template("index.html").render(disclaimer=DISCLAIMER, version=__version__)

    @app.get("/healthz")
    def healthz() -> dict:
        return {"status": "ok", "version": __version__, "llm": rt.settings.llm_backend, "disclaimer": DISCLAIMER}

    @app.get("/v1/catalog")
    def catalog() -> dict:
        return {"synthetic": True, "products": [{"sku": p.sku, "name": p.name, "category": p.category, "moq": p.moq,
                                                  "max_colors": p.max_colors, "origin": p.origin} for p in rt.catalog.all()]}

    @app.get("/v1/search")
    def search(q: str = Query(min_length=2, max_length=120), k: int = Query(3, ge=1, le=10)) -> dict:
        return {"query": q, "hits": [{"sku": h.sku, "name": rt.catalog.get(h.sku).name, "rrf_score": h.score,
                                      "lexical_rank": h.lexical_rank, "vector_rank": h.vector_rank}
                                     for h in rt.search.search(q, k)]}

    @app.post("/v1/quotes")
    def create_quote(body: QuoteIn, sec_gpc: str | None = Header(default=None)) -> JSONResponse:
        req = QuoteRequest(message=body.message, customer_email=body.customer_email, ship_to_state=body.ship_to_state,
                           consent=body.consent, gpc=(sec_gpc == "1"), simulate_faults=body.simulate_faults)
        d = rt.engine.handle(req, trace_id=trace_id_var.get() if trace_id_var.get() != "-" else None)
        # HTTP 200 describes transport; `outcome` describes the decision (delivered | denied | refused).
        return JSONResponse(d.public(), headers={"X-Outcome": d.outcome})

    @app.get("/v1/quotes/{decision_id}")
    def get_quote(decision_id: str) -> dict:
        d = rt.store.get(decision_id)
        if not d:
            raise HTTPException(404, "unknown decision")
        return d.public()

    # ------------------------------------------------------------------ audit + regulator pack
    @app.get("/v1/audit/verify")
    def audit_verify() -> dict:
        return rt.audit.verify()

    @app.get("/v1/audit/blocks")
    def audit_blocks(limit: int = Query(50, ge=1, le=500), trace_id: str | None = None) -> dict:
        return {"blocks": rt.audit.blocks(limit, trace_id), "chain": rt.audit.verify()}

    @app.get("/v1/regulator-pack/{decision_id}", response_model=None)
    def regulator_pack(decision_id: str, format: str = Query("json", pattern="^(json|html)$"),
                       _: None = Depends(require_admin)):
        d = rt.store.get(decision_id)
        if not d:
            raise HTTPException(404, "unknown decision")
        pack = regpack.build(rt, d)
        if format == "html":
            return HTMLResponse(TEMPLATES.get_template("regpack.html").render(p=pack))
        return pack

    # ------------------------------------------------------------------ privacy (CCPA/CPRA-style rights)
    @app.post("/v1/privacy/consent")
    def privacy_consent(body: ConsentIn) -> dict:
        subject = privacy.pseudonym(body.email, rt.settings.pii_salt)
        try:
            entry = rt.ledger.record(subject, body.purpose, body.granted)
        except ValueError:
            raise HTTPException(422, "unknown purpose")
        blk = rt.audit.append("privacy.consent", trace_id_var.get(), {"subject": subject, "purpose": body.purpose, "granted": body.granted})
        return {"subject": subject, "entry": entry.__dict__, "audit_block_hash": blk.block_hash}

    @app.post("/v1/privacy/requests")
    def privacy_request(body: PrivacyRequestIn, sec_gpc: str | None = Header(default=None)) -> dict:
        """Access / delete / opt-out. Production must verify the requester's identity first (documented limit)."""
        subject = privacy.pseudonym(body.email, rt.settings.pii_salt)
        rt.metrics.inc("fama_dsr_total", type=body.type)
        if body.type == "access":
            records = [{"id": d.id, "ts": d.ts, "outcome": d.outcome, "message_redacted": d.message_redacted,
                        "quote": d.quote} for d in rt.store.find_subject(subject)]
            blk = rt.audit.append("privacy.access", trace_id_var.get(), {"subject": subject, "records": len(records)})
            return {"type": "access", "subject": subject, "decisions": records, "consent_history": rt.ledger.history(subject),
                    "do_not_sell_share": rt.sale_share.is_opted_out(subject), "audit_block_hash": blk.block_hash}
        if body.type == "delete":
            erased = rt.store.erase_subject(subject)
            consent_removed = rt.ledger.erase_subject(subject)
            blk = rt.audit.append("privacy.delete", trace_id_var.get(), {
                "subject": subject, "decisions_erased": erased, "consent_entries_removed": consent_removed,
                "retained": "pseudonymous audit blocks and a do-not-sell suppression flag, if any"})
            return {"type": "delete", "decisions_erased": erased, "consent_entries_removed": consent_removed,
                    "audit_block_hash": blk.block_hash, "chain_valid_after_delete": rt.audit.verify()["valid"]}
        rt.sale_share.opt_out(subject)
        blk = rt.audit.append("privacy.opt_out_sale_share", trace_id_var.get(), {"subject": subject, "signal": "gpc" if sec_gpc == "1" else "request"})
        return {"type": "opt_out_sale_share", "subject": subject, "honoured": True, "audit_block_hash": blk.block_hash,
                "note": "This demo never sells or shares data; the flag is recorded and enforced."}

    @app.post("/v1/admin/retention/purge")
    def purge(_: None = Depends(require_admin)) -> dict:
        n = rt.store.purge_expired(datetime.now(timezone.utc))
        blk = rt.audit.append("privacy.retention_purge", trace_id_var.get(), {"decisions_purged": n})
        return {"purged": n, "audit_block_hash": blk.block_hash}

    # ------------------------------------------------------------------ explainability, analytics, ops
    @app.get("/v1/explainability/model-card")
    def model_card() -> dict:
        return rt.risk.card

    @app.get("/v1/admin/analytics")
    def admin_analytics(_: None = Depends(require_admin)) -> dict:
        return analytics.summarize(rt)

    @app.get("/admin", response_class=HTMLResponse, include_in_schema=False)
    def admin_page(_: None = Depends(require_admin), token: str | None = Query(default=None)) -> str:
        data = analytics.summarize(rt)
        recent = [d for d in rt.store.all()][-15:][::-1]
        return TEMPLATES.get_template("admin.html").render(a=data, recent=recent, disclaimer=DISCLAIMER, token=token or "",
                                                           version=__version__)

    @app.get("/metrics", response_class=PlainTextResponse)
    def metrics() -> str:
        rt.metrics.inc("fama_metrics_scrapes_total")
        return rt.metrics.render() + f"fama_audit_blocks {len(rt.audit)}\n"

    return app


def get_app() -> FastAPI:  # `uvicorn fama_poc.app:get_app --factory`
    return create_app()
