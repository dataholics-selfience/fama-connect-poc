"""Synthetic promotional-products catalog.

Every product here is invented. The generator is seeded, so ``data/catalog.json`` is
reproducible byte for byte (a test asserts it). Nothing is scraped from any real vendor.
"""

from __future__ import annotations

import json
import random
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

# (name, category, description, tags, base unit price at tier 1, children?, food?, prop65?, origin)
_TEMPLATES: list[tuple] = [
    ("Insulated Steel Bottle 20oz", "drinkware", "Double-wall vacuum insulated stainless bottle, keeps drinks cold 24h", ["thermos", "bottle", "tumbler", "insulated"], 11.40, 0, 1, 0, "Imported"),
    ("Insulated Steel Tumbler 30oz", "drinkware", "Stainless tumbler with press-in lid, fits cup holders", ["tumbler", "thermos", "insulated", "travel mug"], 12.90, 0, 1, 0, "Imported"),
    ("Ceramic Coffee Mug 11oz", "drinkware", "Classic glossy ceramic mug, dishwasher safe", ["mug", "coffee", "ceramic"], 3.85, 0, 1, 1, "Imported"),
    ("Recycled Plastic Water Bottle 24oz", "drinkware", "Single-wall bottle made from recycled plastic, screw cap", ["bottle", "water", "recycled", "sports"], 2.95, 0, 1, 0, "US"),
    ("Kids Sipper Bottle 12oz", "kids", "Spill-resistant sipper bottle sized for children", ["kids", "children", "bottle", "sipper"], 4.60, 1, 1, 0, "Imported"),
    ("Cotton Canvas Tote Bag", "bags", "12oz natural cotton canvas tote with reinforced handles", ["tote", "bag", "cotton", "canvas", "shopping"], 3.20, 0, 0, 0, "US"),
    ("Non-Woven Grocery Tote", "bags", "Lightweight laminated non-woven reusable shopping tote", ["tote", "bag", "grocery", "reusable"], 1.45, 0, 0, 0, "Imported"),
    ("Drawstring Backpack", "bags", "Polyester cinch backpack with front pocket", ["backpack", "drawstring", "bag", "gym"], 2.10, 0, 0, 0, "Imported"),
    ("Insulated Lunch Cooler", "bags", "Zippered insulated lunch bag with bottle holder", ["cooler", "lunch", "bag", "insulated"], 6.30, 0, 1, 0, "Imported"),
    ("Cotton Crew T-Shirt", "apparel", "Midweight 100% cotton unisex crew neck", ["tshirt", "t-shirt", "shirt", "cotton", "apparel"], 5.40, 0, 0, 0, "Imported"),
    ("Youth Cotton T-Shirt", "kids", "Soft cotton youth tee in children's sizes", ["tshirt", "t-shirt", "youth", "kids", "children"], 5.10, 1, 0, 0, "Imported"),
    ("Embroidered Dad Cap", "apparel", "Unstructured six-panel cotton twill cap", ["cap", "hat", "embroidered", "headwear"], 6.75, 0, 0, 0, "Imported"),
    ("Fleece Quarter-Zip", "apparel", "Midweight microfleece quarter-zip pullover", ["fleece", "jacket", "pullover", "apparel"], 17.80, 0, 0, 0, "Imported"),
    ("Click Ballpoint Pen", "writing", "Retractable ballpoint pen, black ink, plastic barrel", ["pen", "ballpoint", "writing", "click"], 0.55, 0, 0, 0, "US"),
    ("Metal Stylus Pen", "writing", "Aluminum pen with capacitive stylus tip", ["pen", "stylus", "metal", "writing"], 1.30, 0, 0, 0, "Imported"),
    ("Spiral Notebook 5x7", "office", "70-sheet spiral notebook with printed cover", ["notebook", "journal", "paper", "office"], 1.95, 0, 0, 0, "US"),
    ("Sticky Note Cube", "office", "400 colored sticky notes in a cube", ["sticky", "notes", "cube", "office"], 2.40, 0, 0, 0, "Imported"),
    ("Wireless Charging Pad", "tech", "10W Qi charging pad with imprint area", ["charger", "wireless", "tech", "qi"], 8.90, 0, 0, 1, "Imported"),
    ("Power Bank 5000mAh", "tech", "Slim lithium power bank with USB-C", ["power bank", "battery", "charger", "tech"], 9.70, 0, 0, 1, "Imported"),
    ("Bluetooth Speaker Mini", "tech", "Pocket Bluetooth speaker with lanyard", ["speaker", "bluetooth", "audio", "tech"], 10.60, 0, 0, 1, "Imported"),
    ("USB Flash Drive 16GB", "tech", "Swivel flash drive with full-color decoration", ["usb", "flash drive", "storage", "tech"], 4.35, 0, 0, 0, "Imported"),
    ("Silicone Wristband", "wellness", "Debossed silicone wristband, adult size", ["wristband", "bracelet", "silicone", "awareness"], 0.42, 0, 0, 0, "Imported"),
    ("Hand Sanitizer 2oz", "wellness", "Pocket-size gel sanitizer with printed label", ["sanitizer", "hand", "wellness", "gel"], 1.85, 0, 0, 0, "US"),
    ("Bamboo Utensil Set", "outdoor", "Reusable bamboo fork, knife and spoon in a pouch", ["utensil", "bamboo", "eco", "cutlery", "reusable"], 3.05, 0, 1, 0, "Imported"),
    ("Compact Umbrella", "outdoor", "Manual open folding umbrella with sleeve", ["umbrella", "rain", "outdoor"], 7.20, 0, 0, 0, "Imported"),
    ("Plush Bear 8in", "kids", "Soft plush bear with imprinted shirt", ["plush", "toy", "bear", "kids", "children"], 5.95, 1, 0, 0, "Imported"),
    ("Stress Ball Star", "wellness", "Foam stress ball in star shape", ["stress", "ball", "foam", "toy"], 0.78, 0, 0, 0, "Imported"),
]

_BREAK_POINTS = [1, 2, 4, 10]  # tier thresholds as multiples of the MOQ
_BREAK_DISCOUNTS = [Decimal("1.00"), Decimal("0.92"), Decimal("0.85"), Decimal("0.78")]


@dataclass(frozen=True)
class PriceBreak:
    min_qty: int
    unit_price: Decimal


@dataclass(frozen=True)
class Product:
    sku: str
    name: str
    category: str
    description: str
    tags: tuple[str, ...]
    price_breaks: tuple[PriceBreak, ...]
    setup_per_color: Decimal
    extra_color_per_unit: Decimal
    max_colors: int
    moq: int
    lead_days: int  # production business days, standard
    rush_days: int | None  # production business days when rushed; None = no rush offered
    rush_pct: Decimal  # surcharge on subtotal when rushed
    childrens_product: bool
    food_contact: bool
    prop65_flag: bool
    origin: str  # "US" or "Imported"
    verified_claims: tuple[str, ...] = field(default_factory=tuple)

    def tier_for(self, qty: int) -> PriceBreak:
        eligible = [b for b in self.price_breaks if b.min_qty <= qty]
        return eligible[-1] if eligible else self.price_breaks[0]


def generate(seed: int = 7) -> list[dict]:
    """Return the catalog as plain dicts. Deterministic for a given seed."""
    rng = random.Random(seed)
    cat_prefix = {"drinkware": "DW", "bags": "BG", "apparel": "AP", "writing": "WR", "office": "OF",
                  "tech": "TC", "wellness": "WL", "outdoor": "OD", "kids": "KD"}
    counters: dict[str, int] = {}
    rows: list[dict] = []
    for name, cat, desc, tags, base, kid, food, p65, origin in _TEMPLATES:
        counters[cat] = counters.get(cat, 0) + 1
        sku = f"{cat_prefix[cat]}-{1000 + counters[cat]}"
        moq = rng.choice([25, 50, 100, 100, 250]) if base > 1.0 else rng.choice([250, 250, 500])
        breaks = [
            {"min_qty": moq * m, "unit_price": f"{(Decimal(str(base)) * d):.2f}"}
            for m, d in zip(_BREAK_POINTS, _BREAK_DISCOUNTS)
        ]
        lead = rng.choice([7, 10, 10, 12, 15])
        rush = lead - rng.choice([4, 5]) if rng.random() < 0.7 else None
        claims: list[str] = []
        if origin == "US":
            claims.append("Made in USA")
        if cat == "kids":
            claims.append("Third-party tested")
        rows.append({
            "sku": sku, "name": name, "category": cat, "description": desc, "tags": tags,
            "price_breaks": breaks,
            "setup_per_color": f"{rng.choice([35, 45, 50, 55]):.2f}",
            "extra_color_per_unit": f"{rng.choice([0.10, 0.12, 0.15, 0.20]):.2f}",
            "max_colors": rng.choice([4, 4, 5, 6]), "moq": moq,
            "lead_days": lead, "rush_days": rush,
            "rush_pct": f"{rng.choice([0.15, 0.20, 0.25]):.2f}",
            "childrens_product": bool(kid), "food_contact": bool(food), "prop65_flag": bool(p65),
            "origin": origin, "verified_claims": claims,
        })
    return rows


def _to_product(r: dict) -> Product:
    return Product(
        sku=r["sku"], name=r["name"], category=r["category"], description=r["description"],
        tags=tuple(r["tags"]),
        price_breaks=tuple(PriceBreak(b["min_qty"], Decimal(b["unit_price"])) for b in r["price_breaks"]),
        setup_per_color=Decimal(r["setup_per_color"]), extra_color_per_unit=Decimal(r["extra_color_per_unit"]),
        max_colors=r["max_colors"], moq=r["moq"], lead_days=r["lead_days"], rush_days=r["rush_days"],
        rush_pct=Decimal(r["rush_pct"]), childrens_product=r["childrens_product"],
        food_contact=r["food_contact"], prop65_flag=r["prop65_flag"], origin=r["origin"],
        verified_claims=tuple(r["verified_claims"]),
    )


class Catalog:
    """Read-only catalog. The agent has no write path to it (check 1 enforces read-only)."""

    def __init__(self, rows: list[dict]):
        self._products = {r["sku"]: _to_product(r) for r in rows}

    @classmethod
    def load(cls, path: Path) -> "Catalog":
        return cls(json.loads(Path(path).read_text(encoding="utf-8")))

    def get(self, sku: str) -> Product | None:
        return self._products.get(sku)

    def all(self) -> list[Product]:
        return list(self._products.values())

    def __contains__(self, sku: object) -> bool:
        return sku in self._products

    def __len__(self) -> int:
        return len(self._products)
