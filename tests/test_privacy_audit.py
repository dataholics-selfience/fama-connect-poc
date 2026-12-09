import json

import pytest

from fama_poc import privacy
from fama_poc.audit import AuditChain, GENESIS_HASH
from conftest import STANDARD


# ---------------------------------------------------------------- redaction
@pytest.mark.parametrize("text,kind", [
    ("mail me at jane.doe@example.com", "email"), ("call (415) 555-0134 please", "phone"), ("call 415-555-0134", "phone"),
    ("ssn 123-45-6789", "ssn"), ("card 4111 1111 1111 1111", "card"), ("ship to 742 Evergreen Terrace Road", "address"),
])
def test_pii_is_redacted_before_the_model_and_values_never_returned(text, kind):
    clean, counts = privacy.redact(text)
    assert counts.get(kind) == 1 and f"[{kind.upper()}]" in clean
    for raw in ("jane.doe", "555-0134", "123-45-6789", "4111", "Evergreen"):
        assert raw not in clean


def test_luhn_guard_does_not_redact_ordinary_long_numbers():
    clean, counts = privacy.redact("order reference 1234567890123")
    assert "card" not in counts and "1234567890123" in clean


def test_the_model_never_sees_pii_and_the_raw_text_is_never_stored(quote, rt):
    d = quote(STANDARD + ". Email jane.doe@example.com, phone 415-555-0134", customer_email="jane.doe@example.com",
              consent={"quote_processing": True})
    assert d["outcome"] == "delivered" and d["privacy"]["redactions"] == {"email": 1, "phone": 1}
    stored = rt.store.get(d["id"])
    dump = json.dumps(stored.__dict__, default=str) + json.dumps(rt.audit.blocks(1000)) + rt.metrics.render()
    assert "jane.doe" not in dump and "555-0134" not in dump


# ---------------------------------------------------------------- consent, GPC, purpose limitation
def test_contact_details_without_consent_are_denied_by_design(quote):
    d = quote(customer_email="a@example.com")
    assert d["outcome"] == "denied" and d["code"] == "consent_required" and d["attempts"] == 0


def test_consent_is_recorded_and_withdrawal_wins(client, quote):
    assert quote(customer_email="a@example.com", consent={"quote_processing": True})["outcome"] == "delivered"
    client.post("/v1/privacy/consent", json={"email": "a@example.com", "purpose": "quote_processing", "granted": False})
    assert quote(customer_email="a@example.com")["code"] == "consent_required"


def test_unknown_purpose_is_rejected(client):
    assert client.post("/v1/privacy/consent", json={"email": "a@example.com", "purpose": "sell_it", "granted": True}).status_code == 422


def test_global_privacy_control_is_honoured(client, rt):
    r = client.post("/v1/quotes", headers={"Sec-GPC": "1"}, json={"message": STANDARD, "customer_email": "g@example.com",
                                                                  "consent": {"quote_processing": True}})
    assert "do_not_sell_share_honoured" in r.json()["privacy"]["actions"]
    assert rt.sale_share.is_opted_out(privacy.pseudonym("g@example.com", rt.settings.pii_salt))


# ---------------------------------------------------------------- data-subject requests
def test_access_delete_and_opt_out_flow_keeps_the_chain_valid(client, quote, rt):
    email = "dsr@example.com"
    d = quote(customer_email=email, consent={"quote_processing": True, "marketing_email": False})
    acc = client.post("/v1/privacy/requests", json={"type": "access", "email": email}).json()
    assert [x["id"] for x in acc["decisions"]] == [d["id"]] and len(acc["consent_history"]) == 2

    dele = client.post("/v1/privacy/requests", json={"type": "delete", "email": email}).json()
    assert dele["decisions_erased"] == 1 and dele["consent_entries_removed"] == 2 and dele["chain_valid_after_delete"] is True
    gone = client.post("/v1/privacy/requests", json={"type": "access", "email": email}).json()
    assert gone["decisions"] == [] and gone["consent_history"] == []
    erased = rt.store.get(d["id"])
    assert erased.erased and erased.message_redacted is None and erased.narrative is None and erased.parsed is None
    assert rt.audit.verify()["valid"]  # tombstone + hashes survive, content does not

    oo = client.post("/v1/privacy/requests", json={"type": "opt_out_sale_share", "email": email}).json()
    assert oo["honoured"] is True


def test_retention_purge_erases_expired_content_only(client, quote, rt):
    quote(customer_email="r@example.com", consent={"quote_processing": True})
    from datetime import datetime, timedelta, timezone
    assert rt.store.purge_expired(datetime.now(timezone.utc)) == 0
    assert rt.store.purge_expired(datetime.now(timezone.utc) + timedelta(days=rt.settings.retention_days + 1)) == 1


def test_invalid_privacy_request_type_is_rejected(client):
    assert client.post("/v1/privacy/requests", json={"type": "sell", "email": "a@b.co"}).status_code == 422


# ---------------------------------------------------------------- audit chain
def test_chain_verifies_and_every_decision_leaves_blocks(client, quote):
    d = quote()
    v = client.get("/v1/audit/verify").json()
    assert v["valid"] and v["checked"] == len(d["audit_block_hashes"]) >= 3


def test_tampering_with_any_block_is_detected_at_exactly_that_block():
    chain = AuditChain()
    for i in range(6):
        chain.append("evt", "t", {"i": i})
    assert chain.verify()["valid"]
    chain._tamper_for_test(3, {"i": 999})
    v = chain.verify()
    assert v["valid"] is False and v["first_invalid_index"] == 3


def test_genesis_anchoring_and_linkage():
    chain = AuditChain()
    b0, b1 = chain.append("a", "t", {}), chain.append("b", "t", {})
    assert b0.previous_hash == GENESIS_HASH and b1.previous_hash == b0.block_hash


def test_chain_persists_and_a_reloaded_file_edit_is_detected(tmp_path):
    path = tmp_path / "chain.jsonl"
    chain = AuditChain(str(path))
    for i in range(4):
        chain.append("evt", "t", {"i": i})
    assert AuditChain(str(path)).verify()["valid"]
    lines = path.read_text().splitlines()
    doc = json.loads(lines[2]); doc["payload"]["i"] = 42
    lines[2] = json.dumps(doc)
    path.write_text("\n".join(lines) + "\n")
    assert AuditChain(str(path)).verify()["first_invalid_index"] == 2
