"""Compliance by design: deterministic review triggers for US promotional-products orders.

This is a DESIGN MAPPING for a demonstration, not legal advice. Rules are code, so they are
testable and auditable; the advisory ML score (``risk_model.py``) can only ADD review, never remove it.
"""

from __future__ import annotations

from dataclasses import dataclass

from .catalog import Product

# regulation key -> (name, what the demo does about it)
REGULATION_MAP: dict[str, dict[str, str]] = {
    "cpsia": {
        "name": "Consumer Product Safety Improvement Act (CPSIA) - children's products",
        "control": "Children's products are always routed to a human for third-party testing and Children's Product Certificate checks."},
    "prop65": {
        "name": "California Proposition 65 (Safe Drinking Water and Toxic Enforcement Act)",
        "control": "Flagged SKUs shipping to California (or an unknown state) require a warning review."},
    "ftc_made_in_usa": {
        "name": "FTC Made in USA Labeling Rule / FTC Act section 5",
        "control": "A 'Made in USA' request on a product without that verified claim is blocked from the narrative and reviewed."},
    "ftc_green_claims": {
        "name": "FTC Act section 5 and Green Guides (unsubstantiated marketing claims)",
        "control": "Eco/organic/BPA-free/non-toxic claims are never asserted unless the catalog holds a verified claim."},
    "fda_food_contact": {
        "name": "FDA food-contact materials (21 CFR) for drinkware and utensils",
        "control": "Food-contact products are routed to review for material documentation."},
    "ccpa_cpra": {
        "name": "CCPA/CPRA and comparable state privacy laws",
        "control": "PII redaction before any model call, consent ledger, access/delete/opt-out requests, Global Privacy Control honoured."},
    "can_spam": {
        "name": "CAN-SPAM Act",
        "control": "Marketing e-mail needs its own consent purpose; the demo sends none."},
    "nist_ai_rmf": {
        "name": "NIST AI Risk Management Framework (voluntary)",
        "control": "GOVERN/MAP/MEASURE/MANAGE are mapped in docs/COMPLIANCE_MAP.md to concrete controls and tests."},
}


@dataclass(frozen=True)
class ReviewTrigger:
    code: str
    regulation: str  # key into REGULATION_MAP
    reason: str

    def to_dict(self) -> dict:
        return {"code": self.code, "regulation": self.regulation, "regulation_name": REGULATION_MAP[self.regulation]["name"],
                "reason": self.reason}


def review_triggers(product: Product, parsed: dict) -> list[ReviewTrigger]:
    """Deterministic rules. Same inputs -> same triggers, always."""
    out: list[ReviewTrigger] = []
    state = parsed.get("ship_to_state")
    claims = {c.lower() for c in parsed.get("claims_requested", [])}
    verified = {c.lower() for c in product.verified_claims}
    if product.childrens_product or parsed.get("childrens_use"):
        out.append(ReviewTrigger("childrens_product", "cpsia",
                                 "Children's product or children's use: third-party testing and certificate review required."))
    if product.prop65_flag and state in (None, "CA"):
        out.append(ReviewTrigger("prop65_warning", "prop65",
                                 "Product may require a California Proposition 65 warning" + ("" if state else " (destination state unknown)") + "."))
    if "made in usa" in claims and "made in usa" not in verified:
        out.append(ReviewTrigger("made_in_usa_unverified", "ftc_made_in_usa",
                                 "Customer asked for a 'Made in USA' claim that the catalog does not verify for this product."))
    for c in sorted(claims - {"made in usa"}):
        if c not in verified:
            out.append(ReviewTrigger(f"unsubstantiated_claim:{c}", "ftc_green_claims",
                                     f"Requested marketing claim '{c}' has no verified substantiation on file."))
    if product.food_contact:
        out.append(ReviewTrigger("food_contact_material", "fda_food_contact",
                                 "Food-contact product: material documentation review required."))
    return out
