"""Deterministic pricing and lead-time engine - the single authority on every number.

The language model never calculates anything that reaches the customer: check 2 recomputes
the draft with this module and refuses on any difference, down to the cent.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from .catalog import Product

CENT = Decimal("0.01")
PROOF_BDAYS = 2  # art proof approval, business days
TRANSIT_BDAYS = 3  # ground transit, business days
MAX_QTY = 1_000_000


def money(value: Decimal | int | str) -> Decimal:
    """Quantize to cents with half-up rounding (the convention printed on invoices)."""
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


def add_business_days(start: date, n: int) -> date:
    """Add ``n`` Mon-Fri days. Holidays are out of scope for the demo (documented)."""
    d = start
    while n > 0:
        d += timedelta(days=1)
        if d.weekday() < 5:
            n -= 1
    return d


class RequestInfeasible(Exception):
    """The request itself cannot be served (a denial by design - never retried)."""

    def __init__(self, code: str, detail: dict):
        super().__init__(code)
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class PriceResult:
    sku: str
    qty: int
    colors: int
    tier_min_qty: int
    unit_price: Decimal
    extra_color_per_unit: Decimal
    subtotal: Decimal
    rush: bool
    rush_pct: Decimal
    rush_surcharge: Decimal
    setup_fee: Decimal
    total: Decimal
    all_in_unit: Decimal
    standard_delivery: date
    rush_delivery: date | None
    delivery_date: date
    lead_business_days: int

    def money_values(self) -> set[Decimal]:
        """Every dollar amount the narrative is allowed to mention."""
        vals = {self.unit_price, self.subtotal, self.setup_fee, self.total, self.all_in_unit}
        if self.colors > 1:
            vals.add(self.extra_color_per_unit)
        if self.rush:
            vals.add(self.rush_surcharge)
        return {money(v) for v in vals}


def price(product: Product, qty: int, colors: int, need_by: date | None, as_of: date) -> PriceResult:
    """Price one quote line. Raises :class:`RequestInfeasible` for requests the catalog cannot serve."""
    if qty > MAX_QTY:
        raise RequestInfeasible("qty_above_limit", {"max_qty": MAX_QTY})
    if qty < product.moq:
        raise RequestInfeasible("below_moq", {"moq": product.moq, "qty": qty})
    if colors > product.max_colors:
        raise RequestInfeasible("colors_exceed_max", {"max_colors": product.max_colors, "colors": colors})

    tier = product.tier_for(qty)
    extra = product.extra_color_per_unit * max(colors - 1, 0)
    subtotal = money((tier.unit_price + extra) * qty)

    std_bdays = PROOF_BDAYS + product.lead_days + TRANSIT_BDAYS
    std_date = add_business_days(as_of, std_bdays)
    rush_date = None
    if product.rush_days is not None:
        rush_date = add_business_days(as_of, PROOF_BDAYS + product.rush_days + TRANSIT_BDAYS)

    rush = False
    chosen, bdays = std_date, std_bdays
    if need_by is not None and std_date > need_by:
        if rush_date is not None and rush_date <= need_by:
            rush, chosen = True, rush_date
            bdays = PROOF_BDAYS + product.rush_days + TRANSIT_BDAYS
        else:
            earliest = rush_date or std_date
            raise RequestInfeasible("lead_time_infeasible", {
                "need_by": need_by.isoformat(), "earliest_delivery": earliest.isoformat(),
                "rush_available": rush_date is not None})

    surcharge = money(subtotal * product.rush_pct) if rush else Decimal("0.00")
    setup = money(product.setup_per_color * colors)
    total = money(subtotal + surcharge + setup)
    return PriceResult(
        sku=product.sku, qty=qty, colors=colors, tier_min_qty=tier.min_qty, unit_price=money(tier.unit_price),
        extra_color_per_unit=money(extra if colors > 1 else product.extra_color_per_unit), subtotal=subtotal,
        rush=rush, rush_pct=product.rush_pct if rush else Decimal("0.00"), rush_surcharge=surcharge,
        setup_fee=setup, total=total, all_in_unit=money(total / qty), standard_delivery=std_date,
        rush_delivery=rush_date, delivery_date=chosen, lead_business_days=bdays,
    )
