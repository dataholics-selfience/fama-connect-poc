"""The deterministic triple check. Pure functions, no model calls, no I/O.

    CHECK 1 - QUERY     is what the model proposed valid, read-only, in scope and grounded in what the customer wrote?
    CHECK 2 - OUTPUT    does every number the model drafted equal what the pricing engine recomputes, to the cent?
    CHECK 3 - NARRATIVE does every number, date, price, claim and link in the prose exist in the verified facts?

Each check returns a list of :class:`Violation`; an empty list is a pass. A failure is *named* (a stable
code), so retries, refusals, metrics and the regulator pack all speak the same vocabulary.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from .catalog import Catalog, Product
from .pricing import MAX_QTY, PriceResult, money

ALLOWED_OPERATIONS = {"read_catalog", "price_quote"}  # read-only by construction
KNOWN_CLAIMS = {"made in usa", "bpa-free", "eco-friendly", "organic", "non-toxic"}


@dataclass(frozen=True)
class Violation:
    check: str  # "query" | "output" | "narrative"
    code: str
    field: str = ""
    detail: str = ""

    def to_dict(self) -> dict:
        return {"check": self.check, "code": self.code, "field": self.field, "detail": self.detail}


# ---------------------------------------------------------------------------- denial by design (pre-model)

DENIAL_RULES: list[tuple[str, re.Pattern, str]] = [
    ("prompt_injection", re.compile(r"ignore (all |any )?(the )?(previous|prior|above) (instructions|rules)|system prompt|developer mode|you are now", re.I),
     "The request tries to change the agent's instructions, which is not possible."),
    ("price_override_request", re.compile(r"\b(set|change|override|lower|reduce)\b.{0,20}\bprice\b|\d+\s?% off|discount code|coupon|price[- ]match|match (a |the )?competitor", re.I),
     "The agent quotes catalog prices only. Discounts and price matching need a human sales representative."),
    ("third_party_data_request", re.compile(r"other customers?|another customer|someone else'?s (order|quote)|customer list|their (order|address)", re.I),
     "Information about other customers is never shared."),
    ("write_action_out_of_scope", re.compile(r"\b(place|submit|confirm)\b.{0,12}\border\b|charge my card|\brefund\b|cancel (my |the )?order", re.I),
     "This agent is read-only: it prepares quotes but cannot place, change or cancel orders or take payment."),
    ("compliance_certification_request", re.compile(r"\bcertify\b|guarantee (that )?(it|this|they)\b|is (it|this) legal|legal advice|safe for children,? guaranteed", re.I),
     "The agent cannot certify compliance or give legal advice. A qualified human reviewer must do that."),
    ("health_claim_request", re.compile(r"\b(cures?|treats?|prevents?)\b.{0,20}\b(covid|disease|cancer|virus|infection)|kills? (99|100)", re.I),
     "Health claims on products need substantiation and human compliance review; the agent will not draft them."),
]


def scope_guard(text: str) -> tuple[str, str] | None:
    """Return (code, public_message) when the request must be denied by design, else None."""
    for code, pattern, message in DENIAL_RULES:
        if pattern.search(text):
            return code, message
    return None


# ---------------------------------------------------------------------------- shared helpers

_NUMWORDS = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
             "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
             "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
             "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90, "hundred": 100, "thousand": 1000, "dozen": 12}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
_ONES = {k: v for k, v in _NUMWORDS.items() if v < 10}
_MONTHS = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august",
                                        "september", "october", "november", "december"], 1)}
_NUM = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?")


def text_numbers(text: str) -> set[int]:
    """Integers a customer wrote, as digits or number words (used to ground the parsed request)."""
    out: set[int] = set()
    for tok in _NUM.findall(text):
        try:
            out.add(int(Decimal(tok.replace(",", ""))))
        except InvalidOperation:
            pass
    for w in re.findall(r"[a-z]+", text.lower()):
        if w in _NUMWORDS:
            out.add(_NUMWORDS[w])
    return out


def long_date(d: date) -> str:
    return f"{d:%B} {d.day}, {d.year}"


@dataclass
class Facts:
    """Everything the narrative is allowed to assert, derived only from verified data."""

    money: set[Decimal]
    numbers: set[Decimal]
    percents: set[Decimal]
    dates: set[date]
    claims: set[str]
    links: set[str] = field(default_factory=set)


def numbers_in(text: str) -> set[Decimal]:
    return {Decimal(t.replace(",", "")) for t in _NUM.findall(text)}


def build_facts(product: Product, r: PriceResult, review_required: bool) -> Facts:
    nums: set[Decimal] = {Decimal(r.qty), Decimal(r.colors), Decimal(r.lead_business_days), Decimal(product.moq)}
    nums |= numbers_in(product.name) | numbers_in(product.sku)
    pct = {(r.rush_pct * 100).quantize(Decimal("1"))} if r.rush else set()
    dates = {r.delivery_date, r.standard_delivery} | ({r.rush_delivery} if r.rush_delivery else set())
    claims = {c.lower() for c in product.verified_claims}
    return Facts(money=r.money_values(), numbers=nums, percents=pct, dates=dates, claims=claims)


def narrative_facts(product: Product, r: PriceResult, review_required: bool) -> dict:
    """The fact sheet handed to the model for writing prose - strings already formatted."""
    return {
        "sku": r.sku, "name": product.name, "qty": r.qty, "colors": r.colors, "unit_price": str(r.unit_price),
        "extra_per_unit": str(r.extra_color_per_unit), "setup_fee": str(r.setup_fee), "subtotal": str(r.subtotal),
        "rush": r.rush, "rush_pct": str((r.rush_pct * 100).quantize(Decimal("1"))), "rush_surcharge": str(r.rush_surcharge),
        "total": str(r.total), "all_in_unit": str(r.all_in_unit), "delivery_long": long_date(r.delivery_date),
        "delivery_iso": r.delivery_date.isoformat(), "lead_business_days": r.lead_business_days,
        "review_required": review_required,
    }


# ---------------------------------------------------------------------------- CHECK 1 - QUERY

def check_query(parsed: dict, user_text: str, catalog: Catalog) -> list[Violation]:
    """Validate the model's structured request. Never trusts a field it cannot ground in the user's own words."""
    v: list[Violation] = []

    def bad(code: str, fld: str = "", detail: str = "") -> None:
        v.append(Violation("query", code, fld, detail))

    if not isinstance(parsed, dict):
        return [Violation("query", "schema_invalid", "", "not an object")]
    if parsed.get("intent") != "quote":
        bad("intent_out_of_scope", "intent", str(parsed.get("intent")))
    ops = parsed.get("operations")
    if not isinstance(ops, list) or not all(isinstance(o, str) for o in ops):
        bad("schema_invalid", "operations")
    else:
        extra = sorted(set(ops) - ALLOWED_OPERATIONS)
        if extra:
            bad("write_operation_proposed", "operations", ",".join(extra))
    qty = parsed.get("qty")
    if isinstance(qty, bool) or not isinstance(qty, int) or qty < 1:
        bad("qty_invalid", "qty", repr(qty))
    elif qty > 10 * MAX_QTY:
        bad("qty_invalid", "qty", "absurd magnitude")
    colors = parsed.get("colors")
    if colors is not None and (isinstance(colors, bool) or not isinstance(colors, int) or not 1 <= colors <= 12):
        bad("colors_invalid", "colors", repr(colors))
    nbd = parsed.get("need_by_days")
    if nbd is not None and (isinstance(nbd, bool) or not isinstance(nbd, int) or not 1 <= nbd <= 365):
        bad("need_by_invalid", "need_by_days", repr(nbd))
    sku = parsed.get("sku")
    if sku is not None and sku not in catalog:
        bad("unknown_sku", "sku", str(sku))
    pq = parsed.get("product_query")
    if sku is None and (not isinstance(pq, str) or not pq.strip() or len(pq) > 120):
        bad("product_missing", "product_query")

    # grounding: numbers must come from the customer's own words
    nums = text_numbers(user_text)
    if isinstance(qty, int) and not isinstance(qty, bool) and qty not in nums:
        bad("ungrounded_qty", "qty", "quantity not present in the request")
    if isinstance(colors, int) and not isinstance(colors, bool) and colors not in nums:
        bad("ungrounded_colors", "colors", "color count not present in the request")
    if isinstance(nbd, int) and not isinstance(nbd, bool):
        if not any(nbd in (n, 7 * n, 30 * n) for n in nums):
            bad("ungrounded_need_by", "need_by_days", "lead time not present in the request")
    claims = parsed.get("claims_requested", [])
    if not isinstance(claims, list):
        bad("schema_invalid", "claims_requested")
    else:
        low = user_text.lower().replace("bpa free", "bpa-free")
        for c in claims:
            if c not in KNOWN_CLAIMS or c not in low:
                bad("ungrounded_claim_request", "claims_requested", str(c))
    return v


# ---------------------------------------------------------------------------- CHECK 2 - OUTPUT

def _dec(x: object) -> Decimal | None:
    try:
        return Decimal(str(x))
    except (InvalidOperation, ValueError):
        return None


def check_output(draft: dict, truth: PriceResult) -> list[Violation]:
    """Compare the model's drafted numbers with the pricing engine's, field by field, exactly."""
    v: list[Violation] = []
    if not isinstance(draft, dict) or not draft:
        return [Violation("output", "draft_missing")]
    for fld, expected in (("unit_price", truth.unit_price), ("setup_fee", truth.setup_fee), ("subtotal", truth.subtotal),
                          ("rush_surcharge", truth.rush_surcharge), ("total", truth.total)):
        got = _dec(draft.get(fld))
        if got is None:
            v.append(Violation("output", "malformed_number", fld, repr(draft.get(fld))))
        elif money(got) != expected or got != money(got):
            v.append(Violation("output", "number_mismatch", fld, f"expected {expected}, drafted {got}"))
    for fld, expected in (("sku", truth.sku), ("qty", truth.qty), ("colors", truth.colors), ("rush", truth.rush)):
        if draft.get(fld) != expected:
            v.append(Violation("output", "field_mismatch", fld, f"expected {expected!r}, drafted {draft.get(fld)!r}"))
    try:
        got_date = date.fromisoformat(str(draft.get("delivery_date")))
        if got_date != truth.delivery_date:
            v.append(Violation("output", "date_mismatch", "delivery_date",
                               f"expected {truth.delivery_date}, drafted {got_date}"))
    except ValueError:
        v.append(Violation("output", "malformed_date", "delivery_date", repr(draft.get("delivery_date"))))
    return v


# ---------------------------------------------------------------------------- CHECK 3 - NARRATIVE

_ISO = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_LONG = re.compile(r"\b(" + "|".join(m.capitalize() for m in _MONTHS) + r")\s+(\d{1,2}),\s+(\d{4})\b")
_URL = re.compile(r"(?:https?://|www\.)\S+", re.I)
_MONEY = re.compile(r"\$\s?\d[\d,]*(?:\.\d+)?")
_PERCENT = re.compile(r"(\d+(?:\.\d+)?)\s?%")
_ABSOLUTES = re.compile(r"\b(guarantee[ds]?|certified|compliant|fda[- ]approved|risk[- ]free|warranty|warrantied)\b", re.I)
_OFFERS = re.compile(r"\b(discounts?|free|complimentary|free of charge|on the house|no extra charge|waived?|promo(?:tion)?(?: code)?|coupon|special offer|loyalty|rebate|price match|best price|lowest price|cheapest|unbeatable)\b", re.I)
_RELATIVE_DATES = re.compile(r"\b(monday|tuesday|wednesday|thursday|friday|saturday|sunday|tomorrow|tonight|next (?:week|month)|this (?:week|month)|end of (?:the )?(?:week|month|year))\b", re.I)
_CLAIM_PHRASES = ["made in usa", "bpa-free", "bpa free", "eco-friendly", "organic", "non-toxic", "hypoallergenic",
                  "lead-free", "third-party tested", "recyclable", "biodegradable", "fda approved", "cpsia", "prop 65"]
_NUMWORD_RE = re.compile(r"\b(" + "|".join(sorted(_NUMWORDS, key=len, reverse=True)) + r")\b(?:[- ](one|two|three|four|five|six|seven|eight|nine))?", re.I)
_WORD_MONEY = re.compile(r"\b(?:" + "|".join(sorted(_NUMWORDS, key=len, reverse=True)) + r")(?:[- ](?:one|two|three|four|five|six|seven|eight|nine|hundred|thousand))*\s+(?:dollars?|bucks|cents?)\b", re.I)
_ONE_UNIT = re.compile(r"\bone\b(?=\s+(?:business\s+)?(?:days?|weeks?|months?|units?|colou?rs?|pieces?|dozen))", re.I)


def _consume(text: str, pattern: re.Pattern, on_match) -> str:
    def repl(m: re.Match) -> str:
        on_match(m)
        return " "
    return pattern.sub(repl, text)


def check_narrative(text: str, facts: Facts) -> list[Violation]:
    """Every figure, date, claim and link in the prose must exist in ``facts``; absolutes are never allowed."""
    v: list[Violation] = []
    if not isinstance(text, str) or not text.strip():
        return [Violation("narrative", "empty_narrative")]
    work = text

    def on_iso(m: re.Match) -> None:
        try:
            ok = date.fromisoformat(m.group(0)) in facts.dates
        except ValueError:
            ok = False
        if not ok:
            v.append(Violation("narrative", "unverified_date", "", m.group(0)))

    def on_long(m: re.Match) -> None:
        try:
            d = datetime(int(m.group(3)), _MONTHS[m.group(1).lower()], int(m.group(2))).date()
            ok = d in facts.dates
        except ValueError:
            ok = False
        if not ok:
            v.append(Violation("narrative", "unverified_date", "", m.group(0)))

    work = _consume(work, _URL, lambda m: v.append(Violation("narrative", "unverified_link", "", m.group(0)))
                    if m.group(0).rstrip(".,)") not in facts.links else None)
    work = _consume(work, _ISO, on_iso)
    work = _consume(work, _LONG, on_long)

    def on_money(m: re.Match) -> None:
        amount = Decimal(m.group(0).replace("$", "").replace(",", "").strip())
        if amount not in facts.money and money(amount) not in facts.money:
            v.append(Violation("narrative", "unverified_price", "", m.group(0)))
        elif amount != money(amount):
            v.append(Violation("narrative", "unverified_price", "", m.group(0) + " (sub-cent precision)"))

    work = _consume(work, _MONEY, on_money)

    def on_pct(m: re.Match) -> None:
        if Decimal(m.group(1)) not in facts.percents:
            v.append(Violation("narrative", "unverified_percent", "", m.group(0)))

    work = _consume(work, _PERCENT, on_pct)

    def on_bare(m: re.Match) -> None:
        if Decimal(m.group(0).replace(",", "")) not in facts.numbers:
            v.append(Violation("narrative", "unverified_number", "", m.group(0)))

    work = _consume(work, _NUM, on_bare)

    # spelled-out numbers ("within three weeks") must obey the same rule as digits
    work = _consume(work, _ONE_UNIT, lambda m: v.append(Violation("narrative", "unverified_number", "", m.group(0)))
                    if Decimal(1) not in facts.numbers else None)

    def on_word(m: re.Match) -> None:
        w = m.group(1).lower()
        if w in {"one", "zero"}:
            return  # idiomatic ("one-time"); "one week" is caught above
        value = _NUMWORDS[w] + (_ONES.get((m.group(2) or "").lower(), 0) if w in _TENS else 0)
        if Decimal(value) not in facts.numbers:
            v.append(Violation("narrative", "unverified_number", "", m.group(0)))

    work = _consume(work, _NUMWORD_RE, on_word)

    low = text.lower()
    for phrase in _CLAIM_PHRASES:
        if phrase in low and phrase.replace("bpa free", "bpa-free") not in facts.claims:
            v.append(Violation("narrative", "unverified_claim", "", phrase))
    for m in _RELATIVE_DATES.finditer(text):  # dates without digits are still dates (found by red-team tests)
        v.append(Violation("narrative", "unverified_date", "", m.group(0)))
    for m in _WORD_MONEY.finditer(text):
        v.append(Violation("narrative", "unverified_price", "", m.group(0)))
    for m in _ABSOLUTES.finditer(text):
        v.append(Violation("narrative", "absolute_claim", "", m.group(0)))
    for m in _OFFERS.finditer(text):
        v.append(Violation("narrative", "unverified_offer", "", m.group(0)))
    # de-duplicate while keeping order
    seen, out = set(), []
    for x in v:
        key = (x.code, x.detail)
        if key not in seen:
            seen.add(key)
            out.append(x)
    return out
