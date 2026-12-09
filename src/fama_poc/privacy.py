"""Privacy by design: PII redaction before any model call, pseudonymous subjects, a consent ledger,
purpose limitation, retention, and data-subject requests.

Design mapping (not legal advice): CCPA/CPRA rights to know, delete and opt out of sale/sharing,
and the Global Privacy Control signal; state privacy laws with similar rights; CAN-SPAM for marketing
e-mail. There is no single federal "American GDPR" - see docs/COMPLIANCE_MAP.md.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone

POLICY_VERSION = "2026-12-demo"
PURPOSES = {
    "quote_processing": "Calculate and explain a price quote for the request you submitted.",
    "marketing_email": "Send promotional e-mail (CAN-SPAM: includes unsubscribe, honoured within 10 days).",
}

_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_SSN = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_CARD = re.compile(r"\b(?:\d[ -]?){13,19}\b")
_PHONE = re.compile(r"(?<!\d)(?:\+?1[ .\-]?)?\(?\d{3}\)?[ .\-]?\d{3}[ .\-]?\d{4}(?!\d)")
_ADDRESS = re.compile(
    r"\b\d{1,6}\s+(?:[A-Z][a-z]+\.?\s){1,3}(?:St|Street|Ave|Avenue|Rd|Road|Blvd|Boulevard|Dr|Drive|Ln|Lane|Way|Ct|Court)\b\.?")


def luhn_ok(digits: str) -> bool:
    nums = [int(c) for c in digits if c.isdigit()]
    if not 13 <= len(nums) <= 19:
        return False
    total = 0
    for i, n in enumerate(reversed(nums)):
        if i % 2 == 1:
            n *= 2
            n -= 9 if n > 9 else 0
        total += n
    return total % 10 == 0


def redact(text: str) -> tuple[str, dict[str, int]]:
    """Replace PII with typed placeholders. Returns (clean_text, counts_by_type). Never returns the values."""
    counts: dict[str, int] = {}

    def sub(pattern: re.Pattern, label: str, s: str, guard=None) -> str:
        def repl(m: re.Match) -> str:
            if guard and not guard(m.group(0)):
                return m.group(0)
            counts[label] = counts.get(label, 0) + 1
            return f"[{label.upper()}]"
        return pattern.sub(repl, s)

    text = sub(_EMAIL, "email", text)
    text = sub(_SSN, "ssn", text)
    text = sub(_CARD, "card", text, guard=luhn_ok)
    text = sub(_PHONE, "phone", text)
    text = sub(_ADDRESS, "address", text)
    return text, counts


def pseudonym(value: str, salt: bytes) -> str:
    """Stable keyed pseudonym (HMAC-SHA256). The raw e-mail is never stored or logged."""
    digest = hmac.new(salt, value.strip().lower().encode(), hashlib.sha256).hexdigest()
    return f"sub_{digest[:16]}"


@dataclass
class ConsentEntry:
    subject: str
    purpose: str
    granted: bool
    ts: str
    policy_version: str
    source: str  # "request" | "dsr" | "gpc"


@dataclass
class ConsentLedger:
    """Append-only consent history; the *latest* entry per (subject, purpose) wins."""

    entries: list[ConsentEntry] = field(default_factory=list)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def record(self, subject: str, purpose: str, granted: bool, source: str = "request") -> ConsentEntry:
        if purpose not in PURPOSES:
            raise ValueError(f"unknown purpose: {purpose}")
        entry = ConsentEntry(subject, purpose, granted, datetime.now(timezone.utc).isoformat(), POLICY_VERSION, source)
        with self._lock:
            self.entries.append(entry)
        return entry

    def has_consent(self, subject: str, purpose: str) -> bool:
        with self._lock:
            for e in reversed(self.entries):
                if e.subject == subject and e.purpose == purpose:
                    return e.granted
        return False

    def history(self, subject: str) -> list[dict]:
        with self._lock:
            return [e.__dict__.copy() for e in self.entries if e.subject == subject]

    def erase_subject(self, subject: str) -> int:
        """Delete personal history but keep one anonymous count (returned) for the audit trail."""
        with self._lock:
            before = len(self.entries)
            self.entries = [e for e in self.entries if e.subject != subject]
            return before - len(self.entries)


@dataclass
class SaleShareRegistry:
    """CCPA/CPRA 'Do Not Sell or Share' flags. The demo never sells or shares; the flag is honoured and proven."""

    opted_out: set[str] = field(default_factory=set)

    def opt_out(self, subject: str) -> None:
        self.opted_out.add(subject)

    def is_opted_out(self, subject: str) -> bool:
        return subject in self.opted_out
