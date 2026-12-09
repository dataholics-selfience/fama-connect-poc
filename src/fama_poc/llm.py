"""The language-model seam.

The model does three *untrusted* jobs - parse the request, draft the numbers, write the prose -
and every output is verified by deterministic code (``checks.py``). Swap the backend freely: the
guarantees do not depend on which model is plugged in.

* :class:`MockLLM`   - offline, deterministic, with named fault injection to demonstrate retries.
* :class:`HTTPChatLLM` - OpenAI-compatible and Anthropic Messages adapters over ``httpx`` (keys from
  the environment only; never in git). Tested against a mocked transport, no live calls in CI.
"""

from __future__ import annotations

import json
import os
import re
from datetime import timedelta
from decimal import Decimal
from typing import Protocol

import httpx

from .catalog import Product
from .pricing import RequestInfeasible, price

PARSE_FAULTS = {"unknown_sku", "write_operation", "ungrounded_qty", "invented_claim_request"}
DRAFT_FAULTS = {"wrong_total", "wrong_tier_price", "wrong_setup", "wrong_date", "malformed_draft"}
NARRATIVE_FAULTS = {"invented_discount", "fabricated_claim", "wrong_number", "unverified_link", "spelled_number"}
ALL_FAULTS = PARSE_FAULTS | DRAFT_FAULTS | NARRATIVE_FAULTS

_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}
_CLAIMS = ["made in usa", "bpa-free", "bpa free", "eco-friendly", "organic", "non-toxic"]
_GENERIC_UNITS = {"unit", "units", "pc", "pcs", "piece", "pieces", "item", "items"}
_STATES = {"CA", "NY", "TX", "FL", "WA", "IL", "CO", "VA", "NJ", "MA", "OR", "OH", "PA", "GA", "NC", "AZ"}


class LLM(Protocol):
    name: str

    def parse(self, text: str, attempt: int, feedback: list[str]) -> dict: ...
    def draft(self, parsed: dict, product: Product, ctx: dict, attempt: int, feedback: list[str]) -> dict: ...
    def narrate(self, facts: dict, attempt: int, feedback: list[str]) -> str: ...


# --------------------------------------------------------------------------- mock

def _to_int(tok: str) -> int | None:
    tok = tok.replace(",", "").lower()
    if tok.isdigit():
        return int(tok)
    return _WORDS.get(tok)


class MockLLM:
    """Deterministic stand-in for a model. ``faults[i]`` is the fault injected on attempt ``i + 1``."""

    name = "mock-llm"

    def __init__(self, faults: list[str] | None = None):
        self.faults = [f for f in (faults or [])]

    def _fault(self, attempt: int, stage: set[str]) -> str | None:
        if attempt - 1 < len(self.faults) and self.faults[attempt - 1] in stage:
            return self.faults[attempt - 1]
        return None

    # -- stage 1: parse ------------------------------------------------------
    def parse(self, text: str, attempt: int, feedback: list[str]) -> dict:
        low = text.lower()
        m = re.search(r"\b(\d[\d,]*|one|two|three|four|five|six|seven|eight|nine|ten)\b\s+(?!colou?r|day|week|business)([a-z][a-z\- ]*?)(?=,| with | and | in | for | by | within |\.|$|\s\d)", low)
        qty = _to_int(m.group(1)) if m else None
        product_query = m.group(2).strip() if m else low[:80]
        if m and product_query in _GENERIC_UNITS:  # "spaceship 500 units": the product is the words before the number
            product_query = low[:m.start()].strip(" ,.:;-") or product_query
        cm = re.search(r"\b(\d+|one|two|three|four|five|six)[\s-]*colou?rs?\b", low)
        colors = _to_int(cm.group(1)) if cm else None
        nb = re.search(r"\b(?:in|within|by)\s+(\d+|one|two|three|four|five|six|seven|eight|nine|ten)\s*(business days?|days?|weeks?|months?)\b", low)
        need_by_days = None
        if nb:
            n = _to_int(nb.group(1)) or 0
            unit = nb.group(2)
            need_by_days = n * (7 if unit.startswith("week") else 30 if unit.startswith("month") else 1)
        claims = [c.replace(" ", "-") if c == "bpa free" else c for c in _CLAIMS if c in low]
        claims = sorted(set(("bpa-free" if c == "bpa free" else c) for c in claims))
        state = next((s for s in re.findall(r"\b[A-Z]{2}\b", text) if s in _STATES), None)
        childrens = bool(re.search(r"\b(kids?|children|child|toddlers?|youth)\b", low))
        parsed = {"intent": "quote", "operations": ["read_catalog", "price_quote"], "product_query": product_query,
                  "sku": None, "qty": qty, "colors": colors, "need_by_days": need_by_days,
                  "claims_requested": claims, "childrens_use": childrens, "ship_to_state": state}
        fault = self._fault(attempt, PARSE_FAULTS)
        if fault == "unknown_sku":
            parsed["sku"] = "ZZ-9999"
        elif fault == "write_operation":
            parsed["operations"] = ["read_catalog", "create_order"]
        elif fault == "ungrounded_qty":
            parsed["qty"] = (qty or 100) * 10
        elif fault == "invented_claim_request":
            parsed["claims_requested"] = sorted(set(parsed["claims_requested"]) | {"organic"})
        return parsed

    # -- stage 2: draft the numbers ----------------------------------------------
    def draft(self, parsed: dict, product: Product, ctx: dict, attempt: int, feedback: list[str]) -> dict:
        """A well-behaved model: drafts what the pricing rules say. Faults model typical arithmetic slips."""
        need_by = ctx["as_of"] + timedelta(days=parsed["need_by_days"]) if parsed.get("need_by_days") else None
        try:
            r = price(product, parsed["qty"], parsed.get("colors") or 1, need_by, ctx["as_of"])
        except RequestInfeasible:  # pragma: no cover - the engine denies before drafting
            return {}
        d = {"sku": r.sku, "qty": r.qty, "colors": r.colors, "unit_price": str(r.unit_price),
             "setup_fee": str(r.setup_fee), "subtotal": str(r.subtotal), "rush": r.rush,
             "rush_surcharge": str(r.rush_surcharge), "total": str(r.total), "delivery_date": r.delivery_date.isoformat()}
        fault = self._fault(attempt, DRAFT_FAULTS)
        if fault == "wrong_total":
            d["total"] = str(r.total + Decimal("0.01"))  # one cent off is still wrong
        elif fault == "wrong_tier_price":
            lower = [b for b in product.price_breaks if b.unit_price > r.unit_price]
            d["unit_price"] = str(lower[0].unit_price if lower else r.unit_price + Decimal("1.00"))
        elif fault == "wrong_setup":
            d["setup_fee"] = str(r.setup_fee - Decimal(str(product.setup_per_color)))
        elif fault == "wrong_date":
            d["delivery_date"] = (r.delivery_date - timedelta(days=3)).isoformat()
        elif fault == "malformed_draft":
            d["total"] = "about six thousand"
        return d

    # -- stage 3: write the prose --------------------------------------------------
    def narrate(self, facts: dict, attempt: int, feedback: list[str]) -> str:
        f = facts
        extra = f" (including ${f['extra_per_unit']} per unit for the additional colors)" if f["colors"] > 1 else ""
        rush = (f", a rush surcharge of ${f['rush_surcharge']} ({f['rush_pct']}% of the subtotal)" if f["rush"] else "")
        text = (f"Here is your quote for {f['qty']} x {f['name']} ({f['sku']}) with a {f['colors']}-color imprint. "
                f"The unit price is ${f['unit_price']}{extra}, plus a one-time setup fee of ${f['setup_fee']}. "
                f"The merchandise subtotal is ${f['subtotal']}{rush}, for a total of ${f['total']} "
                f"(about ${f['all_in_unit']} per unit all-in). "
                f"Estimated delivery is {f['delivery_long']}, {f['lead_business_days']} business days from today"
                f"{' with rush production' if f['rush'] else ''}.")
        if f["review_required"]:
            text += " Because of the product or claims involved, this quote is flagged for human compliance review before it is confirmed."
        fault = self._fault(attempt, NARRATIVE_FAULTS)
        if fault == "invented_discount":
            text += " As a thank-you we also include a 10% loyalty discount."
        elif fault == "fabricated_claim":
            text += " This product is fully CPSIA compliant and certified BPA-free."
        elif fault == "wrong_number":
            text = text.replace(f"${f['total']}", f"${Decimal(f['total']) - Decimal('50.00'):.2f}")
        elif fault == "unverified_link":
            text += " See details at https://example.invalid/special-offer."
        elif fault == "spelled_number":
            text += " We can ship within three weeks of approval."
        return text


# --------------------------------------------------------------------------- real adapters

_SYSTEM = ("You are a component in a quoting pipeline for promotional products. Your output is verified by "
           "deterministic code and discarded if wrong. Reply with the requested JSON only, no prose.")


def _first_json(text: str) -> dict:
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("no JSON object in model output")
    return json.loads(text[start:end + 1])


class HTTPChatLLM:
    """OpenAI-compatible (``provider='openai'``) or Anthropic (``provider='anthropic'``) chat adapter."""

    def __init__(self, provider: str, api_key: str, model: str, base_url: str | None = None,
                 client: httpx.Client | None = None, timeout: float = 30.0):
        if provider not in {"openai", "anthropic"}:
            raise ValueError("provider must be 'openai' or 'anthropic'")
        self.provider, self.model = provider, model
        self.name = f"{provider}:{model}"
        self._key = api_key
        self._base = base_url or ("https://api.openai.com/v1" if provider == "openai" else "https://api.anthropic.com/v1")
        self._client = client or httpx.Client(timeout=timeout)

    @classmethod
    def from_env(cls, provider: str) -> "HTTPChatLLM":
        key = os.environ.get("OPENAI_API_KEY" if provider == "openai" else "ANTHROPIC_API_KEY", "")
        model = os.environ.get("FAMA_LLM_MODEL", "")
        if not key or not model:
            raise RuntimeError("set the provider API key and FAMA_LLM_MODEL (no defaults: model ids go stale)")
        return cls(provider, key, model)

    def _complete(self, user: str) -> str:
        if self.provider == "openai":
            r = self._client.post(f"{self._base}/chat/completions", headers={"Authorization": f"Bearer {self._key}"},
                                  json={"model": self.model, "temperature": 0,
                                        "messages": [{"role": "system", "content": _SYSTEM}, {"role": "user", "content": user}]})
            r.raise_for_status()
            return r.json()["choices"][0]["message"]["content"]
        r = self._client.post(f"{self._base}/messages",
                              headers={"x-api-key": self._key, "anthropic-version": "2023-06-01"},
                              json={"model": self.model, "max_tokens": 600, "temperature": 0, "system": _SYSTEM,
                                    "messages": [{"role": "user", "content": user}]})
        r.raise_for_status()
        return r.json()["content"][0]["text"]

    def parse(self, text: str, attempt: int, feedback: list[str]) -> dict:
        prompt = ("Extract a quote request from the customer text. JSON keys: intent ('quote'), operations "
                  "(subset of ['read_catalog','price_quote']), product_query, sku (null), qty (int), colors (int|null), "
                  "need_by_days (int|null), claims_requested (list of strings the customer asked to claim), "
                  "childrens_use (bool), ship_to_state (2-letter|null).\n"
                  f"Previous verification failures to fix: {feedback or 'none'}\nCustomer text: {text!r}")
        return _first_json(self._complete(prompt))

    def draft(self, parsed: dict, product: Product, ctx: dict, attempt: int, feedback: list[str]) -> dict:
        table = {"price_breaks": [[b.min_qty, str(b.unit_price)] for b in product.price_breaks],
                 "setup_per_color": str(product.setup_per_color), "extra_color_per_unit": str(product.extra_color_per_unit),
                 "rush_pct": str(product.rush_pct), "lead_days": product.lead_days, "rush_days": product.rush_days}
        prompt = ("Draft the quote numbers. Rules: unit price = highest price break with min_qty <= qty; "
                  "subtotal = qty*(unit + extra_color_per_unit*(colors-1)); setup = setup_per_color*colors; rush adds "
                  "rush_pct*subtotal when the standard date misses need-by and rush meets it; delivery = today + 2 proof + "
                  "production + 3 transit business days (Mon-Fri). Round half-up to cents. JSON keys: sku, qty, colors, "
                  "unit_price, setup_fee, subtotal, rush (bool), rush_surcharge, total, delivery_date (ISO).\n"
                  f"today={ctx['as_of'].isoformat()} request={json.dumps(parsed)} product={json.dumps(table)} "
                  f"sku={product.sku}\nPrevious verification failures to fix: {feedback or 'none'}")
        return _first_json(self._complete(prompt))

    def narrate(self, facts: dict, attempt: int, feedback: list[str]) -> str:
        prompt = ("Write 3-4 plain sentences presenting this quote to the customer. Use ONLY the facts below, copy numbers "
                  "exactly, add no discounts, promises, certifications, claims or links.\n"
                  f"Facts: {json.dumps(facts, default=str)}\nPrevious verification failures to fix: {feedback or 'none'}")
        return self._complete(prompt).strip()


def build_llm(backend: str, faults: list[str] | None = None) -> LLM:
    if backend == "mock":
        return MockLLM(faults)
    if backend in {"openai", "anthropic"}:
        return HTTPChatLLM.from_env(backend)
    raise ValueError(f"unknown LLM backend: {backend}")
