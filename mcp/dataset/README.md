# Mock travel data

Seed for the MCP servers in this folder. All records are synthetic. The clock is live `Asia/Kolkata` time. Outbound flights roll to **today**, **tomorrow**, and the **return day**. Every route in the file, return routes included, has flights on all three days. Hotel stays and trip costs also use that three-day window starting today.

| File | Contents |
| --- | --- |
| `workshop.json` | Live clock metadata, currency, default user |
| `flights.json` | Flight inventory with `today` / `tomorrow` / `return` offsets |
| `flight-policies.json` | Cancellation terms |
| `stays.json` | H101 ₹12,000 comfortable; H102 ₹7,000 |
| `trip-costs.json` | Food ₹3,000, local ₹1,500, activities ₹1,500 |
| `bookings.json` | Starts as `[]` |
| `preferences.json` | Starts as `{}` |
| `scenario-controls.json` | Booking failure and hotel reprice |

Class totals for one traveler, today through the return day:

- Premium: F102 ₹5,000 + F201 ₹5,000 + H101 ₹12,000 + costs ₹6,000 = **₹28,000**
- Alternative: same flights + H102 ₹7,000 + costs ₹6,000 = **₹23,000**
