"""Regenerate data/catalog.json from the seeded generator (synthetic data only)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from fama_poc.catalog import generate  # noqa: E402


def main() -> None:
    out = ROOT / "data" / "catalog.json"
    out.write_text(json.dumps(generate(), indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
    print(f"wrote {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
