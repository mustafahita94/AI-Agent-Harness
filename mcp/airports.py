"""Resolve workshop city / alias names to IATA codes.

Models often pass ``Bengaluru`` instead of ``BLR``. The search schema
normalizes those aliases so MCP dispatch still hits fixture inventory.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

# Built-in aliases matching dataset/airports.json (used if the file is missing).
_FALLBACK: dict[str, str] = {
    "BLR": "BLR",
    "BENGALURU": "BLR",
    "BANGALORE": "BLR",
    "GOI": "GOI",
    "GOA": "GOI",
    "DABOLIM": "GOI",
    "BOM": "BOM",
    "MUMBAI": "BOM",
    "BOMBAY": "BOM",
    "DEL": "DEL",
    "DELHI": "DEL",
    "NEW DELHI": "DEL",
    "NEWDELHI": "DEL",
}


@lru_cache(maxsize=4)
def _alias_map(dataset_dir: str | None) -> dict[str, str]:
    mapping = dict(_FALLBACK)
    if not dataset_dir:
        return mapping
    path = Path(dataset_dir) / "airports.json"
    if not path.is_file():
        return mapping
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, TypeError):
        return mapping
    if not isinstance(rows, list):
        return mapping
    for row in rows:
        if not isinstance(row, dict):
            continue
        code = str(row.get("code") or "").strip().upper()
        if len(code) != 3:
            continue
        mapping[code] = code
        city = str(row.get("city") or "").strip().upper()
        if city:
            mapping[city] = code
        name = str(row.get("name") or "").strip().upper()
        if name:
            mapping[name] = code
        for alias in row.get("aliases") or []:
            key = str(alias).strip().upper()
            if key:
                mapping[key] = code
    return mapping


def resolve_airport_code(
    value: str,
    *,
    dataset_dir: str | Path | None = None,
) -> str:
    """Map a city name or IATA code to a 3-letter code when known."""
    raw = (value or "").strip()
    if not raw:
        return raw
    key = " ".join(raw.upper().split())
    compact = key.replace(" ", "")
    if dataset_dir is None:
        dataset_dir = Path(__file__).resolve().parent / "dataset"
    aliases = _alias_map(str(dataset_dir) if dataset_dir else None)
    if key in aliases:
        return aliases[key]
    if compact in aliases:
        return aliases[compact]
    # Already a plausible IATA code.
    if len(raw) == 3 and raw.isalpha():
        return raw.upper()
    return raw
