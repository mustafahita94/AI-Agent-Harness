#!/usr/bin/env python3
"""Reset booking, preference, and scenario files to the seed values."""

from __future__ import annotations

import json
from pathlib import Path

DATASET = Path(__file__).resolve().parent / "dataset"
SEED_CONTROLS = {
    "profiles": {
        "booking-failure": {
            "operation": "book_flight",
            "flight_id": "F102",
            "outcome": "provider_error",
            "error_code": "MOCK_PROVIDER_FAILURE",
        },
        "hotel-reprice": {
            "operation": "validate_or_refresh_stay",
            "after": "initial_stay_search",
            "stay_id": "H101",
            "set_total_inr": 15000,
        },
    },
    "controls": {
        "reprice_f102": {
            "flight_id": "F102",
            "set_fare_inr_per_passenger": 6200,
        }
    },
}


def main() -> None:
    (DATASET / "bookings.json").write_text("[]\n", encoding="utf-8")
    (DATASET / "preferences.json").write_text("{}\n", encoding="utf-8")
    (DATASET / "scenario-controls.json").write_text(
        json.dumps(SEED_CONTROLS, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"reset {DATASET}")


if __name__ == "__main__":
    main()
