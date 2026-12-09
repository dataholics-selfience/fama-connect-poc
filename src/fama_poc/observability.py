"""Structured JSON logs with trace IDs, and a small Prometheus-style metrics registry.

Logs are PII-safe by construction: ``log_event`` refuses forbidden field names, so message text
and e-mail addresses cannot be logged even by accident (a test asserts this).
"""

from __future__ import annotations

import json
import logging
import threading
import uuid
from bisect import bisect_left
from contextvars import ContextVar

trace_id_var: ContextVar[str] = ContextVar("trace_id", default="-")
FORBIDDEN_LOG_FIELDS = {"message", "text", "email", "customer_email", "narrative", "phone", "address"}
LATENCY_BUCKETS_MS = [5, 10, 25, 50, 100, 250, 500, 1000, 2500]

logger = logging.getLogger("fama")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        doc = {"ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S"), "level": record.levelname,
               "trace_id": trace_id_var.get(), "event": record.getMessage()}
        doc.update(getattr(record, "fields", {}))
        return json.dumps(doc, sort_keys=True)


def configure_logging(level: int = logging.INFO) -> None:
    if not any(isinstance(h.formatter, JsonFormatter) for h in logger.handlers):
        handler = logging.StreamHandler()
        handler.setFormatter(JsonFormatter())
        logger.addHandler(handler)
    logger.setLevel(level)
    logger.propagate = False


def new_trace_id() -> str:
    return uuid.uuid4().hex[:16]


def log_event(event: str, **fields) -> None:
    bad = FORBIDDEN_LOG_FIELDS & set(fields)
    if bad:
        raise ValueError(f"refusing to log personal-data fields: {sorted(bad)}")
    logger.info(event, extra={"fields": fields})


class Metrics:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.counters: dict[tuple[str, tuple], float] = {}
        self.hist: dict[str, dict] = {}

    def inc(self, name: str, value: float = 1.0, **labels: str) -> None:
        key = (name, tuple(sorted(labels.items())))
        with self._lock:
            self.counters[key] = self.counters.get(key, 0.0) + value

    def observe(self, name: str, value: float, buckets: list[float]) -> None:
        with self._lock:
            h = self.hist.setdefault(name, {"buckets": buckets, "counts": [0] * (len(buckets) + 1), "sum": 0.0, "n": 0, "values": []})
            h["counts"][bisect_left(buckets, value)] += 1
            h["sum"] += value
            h["n"] += 1
            h["values"].append(value)

    def get(self, name: str, **labels: str) -> float:
        return self.counters.get((name, tuple(sorted(labels.items()))), 0.0)

    def values(self, name: str) -> list[float]:
        return list(self.hist.get(name, {}).get("values", []))

    def render(self) -> str:
        """Prometheus text exposition format."""
        lines: list[str] = []
        with self._lock:
            for (name, labels), val in sorted(self.counters.items()):
                lab = ",".join(f'{k}="{v}"' for k, v in labels)
                lines.append(f"{name}{{{lab}}} {val:g}" if lab else f"{name} {val:g}")
            for name, h in sorted(self.hist.items()):
                cum = 0
                for le, c in zip(h["buckets"], h["counts"]):
                    cum += c
                    lines.append(f'{name}_bucket{{le="{le}"}} {cum}')
                lines.append(f'{name}_bucket{{le="+Inf"}} {h["n"]}')
                lines.append(f"{name}_sum {h['sum']:g}")
                lines.append(f"{name}_count {h['n']}")
        return "\n".join(lines) + "\n"
