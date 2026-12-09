"""Wiring: builds every component once and hands them to the API (and to tests)."""

from __future__ import annotations

from dataclasses import dataclass

from . import privacy
from .audit import AuditChain
from .catalog import Catalog
from .config import Settings
from .engine import DecisionStore, QuoteEngine
from .llm import build_llm
from .observability import Metrics, configure_logging
from .risk_model import RiskModel, load_or_train
from .search import HybridSearch


@dataclass
class Runtime:
    settings: Settings
    catalog: Catalog
    search: HybridSearch
    audit: AuditChain
    metrics: Metrics
    store: DecisionStore
    ledger: privacy.ConsentLedger
    sale_share: privacy.SaleShareRegistry
    risk: RiskModel
    engine: QuoteEngine


_RISK_CACHE: dict[str, RiskModel] = {}


def build_runtime(settings: Settings | None = None, risk: RiskModel | None = None) -> Runtime:
    s = settings or Settings.from_env()
    configure_logging()
    catalog = Catalog.load(s.catalog_path)
    if risk is None:
        key = str(s.model_dir)
        if key not in _RISK_CACHE:  # training + SHAP init costs seconds; share it across app instances
            _RISK_CACHE[key] = load_or_train(s.model_dir)
        risk = _RISK_CACHE[key]
    audit, metrics, store = AuditChain(s.audit_path), Metrics(), DecisionStore()
    ledger, sale_share = privacy.ConsentLedger(), privacy.SaleShareRegistry()
    search = HybridSearch(catalog)
    engine = QuoteEngine(s, catalog, search, audit, metrics, store, ledger, sale_share, risk,
                         llm_factory=lambda faults: build_llm(s.llm_backend, faults))
    return Runtime(s, catalog, search, audit, metrics, store, ledger, sale_share, risk, engine)
