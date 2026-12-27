# MCP server and mock data

```text
Set up the mock travel MCP servers in mcp/.

If mcp/ already exists: do not rebuild it. Run ./setup.sh, mcp/reset.py,
list_tools.py and smoke_test.py, and report. Stop there.

If mcp/ is missing, build it:

STACK
- Python. mcp/requirements.txt: mcp==2.3.0, pydantic==2.14.4, own venv mcp/.venv.
- Two stdio servers using mcp.server.mcpserver.MCPServer:
  mcp/servers/airline.py and mcp/servers/itinerary.py.
- Logic in service modules separate from the servers, so it can be tested
  without MCP. One store module reads and writes the JSON, with atomic writes.

TOOLS (every tool returns JSON with "ok"; errors have "error_code" and "error")
airline:
  search_flights(origin, destination, departure_date, max_fare_inr?, time_of_day=any)
    morning < 12:00, afternoon 12:00-16:59, evening >= 17:00; city names map to IATA
  get_flight_details(flight_id) -> flight, remaining seats, cancellation policy
  book_flight(request_id, user_id, flight_id, passenger_ids, fare_inr_per_passenger)
    refused unless env TRAVEL_ALLOW_BOOKING_MUTATIONS=1; check fare, passenger
    ownership and seats; same request_id and details returns the same booking;
    reference DEMO-0001, DEMO-0002, ...
  get_booking(reference?, request_id?)
itinerary (read-only):
  search_hotels(destination, check_in, check_out, guests=1, comfort_level=any, refresh=false)
  search_activities(destination, start_date, end_date, time_window=any)
  get_destination_estimates(destination, start_date, end_date)

DATA in mcp/dataset/ (all synthetic; TRAVEL_DATASET_DIR overrides the folder)
  workshop.json, airports.json, flights.json, flight-policies.json, stays.json,
  trip-costs.json, travelers.json, bookings.json ([]), preferences.json ({}),
  scenario-controls.json, README.md
- Dates are never fixed. Store day words (today, tomorrow, return = today + 2) and
  turn them into real Asia/Kolkata dates on every read.
- Airports BLR, GOI, BOM, DEL with city aliases. Give each route flights on all
  three days.
- BLR->GOI today: F101 morning 8000, F102 afternoon 5000, and a few others.
  Every morning flight costs more than 7000. Tomorrow is F121, F122 and so on;
  return day is F141, F142 and so on, same pattern.
- GOI->BLR return day: F201 5000.
- Stays for today to return day: H101 comfortable 12000, H102 basic 7000.
- Trip costs: food 3000, local transport 1500, activities 1500.
- Users U001 and U002, each with their own passengers. P001 belongs to U001.
- Cancellation policies: at least refundable with a fee, and non-refundable.
- Scenario controls, off by default: a booking provider error and a hotel reprice.
- mcp/reset.py restores bookings, preferences and scenario controls.
- mcp/README.md: layout, tools, how to run and reset.

CHECKS
- Both servers start over stdio and list exactly the tools above.
- BLR->GOI under 7000 includes F102 today, F122 tomorrow, F142 on the return day.
- Morning under 7000 is empty.
- F102 + F201 + H101 + costs = 28000. With H102 it is 23000.
- book_flight without the env switch returns an error and writes nothing.
```
