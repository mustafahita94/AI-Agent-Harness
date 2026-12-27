# MCP servers

Standalone mock travel tools for the agent harness. The agent project only connects. It does not rebuild these servers.

Transport is **stdio**. A client starts a server process, discovers tools, calls them, then closes it. There is no long-running HTTP port.

This folder owns the servers and the mock store they read. The harness one level up connects to them.

## Layout

```text
mcp/
  servers/airline.py       flights, policy, booking
  servers/itinerary.py     hotels, activities, estimates
  dataset/                 synthetic JSON, live today/tomorrow/return dates
  reset.py                 restore bookings, preferences, scenario controls
```

Supporting modules such as `store.py` and `airline_service.py` exist so the servers can read and write that dataset.

## Setup

`../setup.sh` creates `mcp/.venv` with `mcp` and `pydantic`. To run things here by hand:

```bash
cd mcp
PY=".venv/bin/python"
```

## Start a server

The harness starts these itself. Run them by hand only to confirm they boot; they wait on stdin.

```bash
"$PY" servers/airline.py
"$PY" servers/itinerary.py
```

## What each server advertises

| Server | Tools |
| --- | --- |
| airline | `search_flights`, `get_flight_details`, `book_flight`, `get_booking` |
| itinerary | `search_hotels`, `search_activities`, `get_destination_estimates` |

List those tools from the repo root, without a model:

```bash
cd ..
PY=".venv/bin/python"
"$PY" list_tools.py --names-only
"$PY" list_tools.py --server airline --names-only
"$PY" list_tools.py --server itinerary --names-only
```

## Fixture smoke

```bash
"$PY" - <<'PY'
from airline_service import AirlineService
from schemas import SearchFlightsInput
svc = AirlineService()
today = svc.store.workshop()["today"]
tomorrow = svc.store.workshop()["tomorrow"]
morning = svc.search_flights(SearchFlightsInput(origin="BLR", destination="GOI", departure_date=today, max_fare_inr=7000, time_of_day="morning"))
any_fare = svc.search_flights(SearchFlightsInput(origin="BLR", destination="GOI", departure_date=today, max_fare_inr=7000, time_of_day="any"))
next_day = svc.search_flights(SearchFlightsInput(origin="BLR", destination="GOI", departure_date=tomorrow, max_fare_inr=7000, time_of_day="any"))
print("clock", svc.store.workshop()["clock_at"])
print("today", today, "tomorrow", tomorrow)
print("morning", morning["count"])
print("today", [(f["id"], f["fare_inr_per_passenger"]) for f in any_fare["flights"]])
print("tomorrow", [(f["id"], f["fare_inr_per_passenger"]) for f in next_day["flights"]])
PY
```

Expect a live clock for today, morning count `0` under ₹7,000, F102 at ₹5,000 today, F122 at ₹5,000 tomorrow, and F142 at ₹5,000 on the return day.

## Reset

```bash
"$PY" reset.py
```

Booking writes stay gated unless the harness sets `TRAVEL_ALLOW_BOOKING_MUTATIONS=1` on an isolated dataset copy.
