"""Check the mock data gives the numbers in the problem statement. No model, no keys.

Run with: mcp/.venv/bin/python smoke_test.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "mcp"))
from store import DatasetStore  # noqa: E402

store = DatasetStore()
days = store.workshop()
flights = store.flights()


def route(day):
    return {f["id"]: f for f in flights if f["origin"] == "BLR" and f["destination"] == "GOI"
            and f["departure_at"].startswith(days[day])}


fares = {f["id"]: f["fare_inr_per_passenger"] for f in flights}
stays = {s["id"]: s["total_inr"] for s in store.stays()}
costs = sum(item["total_inr"] for item in store.trip_costs()[0]["items"])
morning = [f for day in ("today", "tomorrow", "return_date") for f in route(day).values()
           if int(f["departure_at"][11:13]) < 12 and f["fare_inr_per_passenger"] <= 7000]

checks = {
    "F102 flies today": "F102" in route("today"),
    "F122 flies tomorrow": "F122" in route("tomorrow"),
    "F142 flies on the return day": "F142" in route("return_date"),
    "no morning flight under 7000": not morning,
    "trip with H101 costs 28000": fares["F102"] + fares["F201"] + stays["H101"] + costs == 28000,
    "trip with H102 costs 23000": fares["F102"] + fares["F201"] + stays["H102"] + costs == 23000,
}
for name, ok in checks.items():
    print("PASS " if ok else "FAIL ", name)
sys.exit(0 if all(checks.values()) else 1)
