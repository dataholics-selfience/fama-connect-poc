"""Append-only SHA-256 hash chain.

    block_hash = SHA-256( [index, ts, event_type, trace_id, canonical_payload, previous_hash] )

Changing any field of any block changes its hash and therefore breaks every block after it;
``verify`` names the first broken index. Payloads carry pseudonyms and digests, never raw personal
data, so the chain stays valid after a deletion request (the content it points to can be erased).
"""

from __future__ import annotations

import hashlib
import json
import threading
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

GENESIS_HASH = hashlib.sha256(b"fama-connect-poc/genesis/v1").hexdigest()


def canonical(payload: dict) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def compute_hash(index: int, ts: str, event_type: str, trace_id: str, payload_json: str, prev: str) -> str:
    material = json.dumps([index, ts, event_type, trace_id, payload_json, prev], ensure_ascii=True)
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


@dataclass
class Block:
    index: int
    ts: str
    event_type: str
    trace_id: str
    payload: dict
    previous_hash: str
    block_hash: str


class AuditChain:
    def __init__(self, path: str | None = None):
        self._blocks: list[Block] = []
        self._lock = threading.Lock()
        self._path = Path(path) if path else None
        if self._path and self._path.exists():
            for line in self._path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    self._blocks.append(Block(**json.loads(line)))

    def append(self, event_type: str, trace_id: str, payload: dict) -> Block:
        with self._lock:
            index = len(self._blocks)
            prev = self._blocks[-1].block_hash if self._blocks else GENESIS_HASH
            ts = datetime.now(timezone.utc).isoformat(timespec="microseconds")
            h = compute_hash(index, ts, event_type, trace_id, canonical(payload), prev)
            block = Block(index, ts, event_type, trace_id, payload, prev, h)
            self._blocks.append(block)
            if self._path:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                with self._path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(asdict(block)) + "\n")
            return block

    def verify(self) -> dict:
        """Recompute every hash. Returns validity and the first broken index, if any."""
        with self._lock:
            prev = GENESIS_HASH
            for b in self._blocks:
                if b.previous_hash != prev:
                    return {"valid": False, "checked": b.index, "first_invalid_index": b.index, "reason": "previous_hash mismatch"}
                if compute_hash(b.index, b.ts, b.event_type, b.trace_id, canonical(b.payload), b.previous_hash) != b.block_hash:
                    return {"valid": False, "checked": b.index, "first_invalid_index": b.index, "reason": "block_hash mismatch"}
                prev = b.block_hash
            return {"valid": True, "checked": len(self._blocks), "first_invalid_index": None, "reason": None,
                    "head": prev}

    def blocks(self, limit: int = 100, trace_id: str | None = None) -> list[dict]:
        with self._lock:
            items = [b for b in self._blocks if trace_id is None or b.trace_id == trace_id]
            return [asdict(b) for b in items[-limit:]]

    def __len__(self) -> int:
        return len(self._blocks)

    # Test helper only: simulates an attacker editing storage behind the application's back.
    def _tamper_for_test(self, index: int, payload: dict) -> None:
        self._blocks[index].payload = payload
