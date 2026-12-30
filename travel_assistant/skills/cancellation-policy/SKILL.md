---
name: cancellation-policy
description: Load for every question about cancelling a flight or a refund, before reading the policy.
---
1. Find the flight ID. Use the selected flight if the user says "that flight" or "my flight".
2. Call get_flight_details with that ID. Use only the policy it returns.
3. State whether it is refundable and the exact fee_inr, both before departure and at or after departure.
4. Say which of the two rules applies now: the flight's departed field tells you.
5. A null fee_inr with refundable false means the fare is not refunded. Do not state a fee.
6. You cannot cancel anything. Say so if the user asks you to.
