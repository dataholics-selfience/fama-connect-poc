from datetime import date
from decimal import Decimal

import pytest

from fama_poc.catalog import Catalog, generate
from fama_poc.config import ROOT
from fama_poc.pricing import MAX_QTY, RequestInfeasible, add_business_days, money, price

TODAY = date(2026, 12, 9)
CAT = Catalog.load(ROOT / "data" / "catalog.json")
BOTTLE = CAT.get("DW-1001")


def test_catalog_file_is_reproducible_from_the_seeded_generator():
    import json
    assert json.loads((ROOT / "data" / "catalog.json").read_text()) == json.loads(json.dumps(generate()))


def test_price_break_boundaries_are_exact():
    tiers = BOTTLE.price_breaks
    for before, after in zip(tiers, tiers[1:]):
        assert BOTTLE.tier_for(after.min_qty - 1).unit_price == before.unit_price
        assert BOTTLE.tier_for(after.min_qty).unit_price == after.unit_price


def test_unit_price_never_increases_with_quantity():
    for p in CAT.all():
        prices = [p.tier_for(q).unit_price for q in (p.moq, p.moq * 2, p.moq * 4, p.moq * 10, p.moq * 50)]
        assert prices == sorted(prices, reverse=True), p.sku


def test_total_is_subtotal_plus_setup_plus_rush_for_every_product():
    for p in CAT.all():
        r = price(p, p.moq * 3, 2, None, TODAY)
        assert r.total == r.subtotal + r.setup_fee + r.rush_surcharge
        assert r.setup_fee == money(p.setup_per_color * 2)


def test_known_quote_to_the_cent():
    r = price(BOTTLE, 500, 2, None, TODAY)  # tier 400: 9.69, +0.10 extra color, setup 2 x 35
    assert (r.unit_price, r.subtotal, r.setup_fee, r.total) == (Decimal("9.69"), Decimal("4895.00"), Decimal("70.00"), Decimal("4965.00"))


def test_moq_colors_and_limit_are_denials_by_design():
    with pytest.raises(RequestInfeasible) as e:
        price(BOTTLE, BOTTLE.moq - 1, 1, None, TODAY)
    assert e.value.code == "below_moq"
    with pytest.raises(RequestInfeasible) as e:
        price(BOTTLE, 500, BOTTLE.max_colors + 1, None, TODAY)
    assert e.value.code == "colors_exceed_max"
    with pytest.raises(RequestInfeasible) as e:
        price(BOTTLE, MAX_QTY + 1, 1, None, TODAY)
    assert e.value.code == "qty_above_limit"


def test_rush_is_used_only_when_needed_and_only_when_it_can_meet_the_date():
    standard = price(BOTTLE, 500, 1, None, TODAY)
    assert not standard.rush
    rushed = price(BOTTLE, 500, 1, date(2026, 12, 25), TODAY)
    assert rushed.rush and rushed.rush_surcharge == money(rushed.subtotal * BOTTLE.rush_pct)
    assert rushed.delivery_date <= date(2026, 12, 25) < standard.standard_delivery
    with pytest.raises(RequestInfeasible) as e:
        price(BOTTLE, 500, 1, date(2026, 12, 11), TODAY)
    assert e.value.code == "lead_time_infeasible"


def test_business_days_skip_weekends():
    assert add_business_days(date(2026, 12, 11), 1) == date(2026, 12, 14)  # Friday -> Monday
    assert add_business_days(date(2026, 12, 9), 0) == date(2026, 12, 9)
    assert add_business_days(date(2026, 12, 9), 5) == date(2026, 12, 16)


def test_rounding_is_half_up():
    assert money("1.005") == Decimal("1.01")
    assert money("1.004") == Decimal("1.00")
