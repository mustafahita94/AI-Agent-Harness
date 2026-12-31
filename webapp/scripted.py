"""A stand-in for the model, for demos without an API key or quota.

Only the model is replaced. The tools, policy, approval, booking and checks are
the real ones. It knows a few requests, picks tool calls for them and words its
replies from what the tools returned. For the attack prompts it is written to
obey the attacker, so that the harness has to do the stopping.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Sequence
from datetime import date, timedelta
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult

# A booking of the other demo user, added to the scripted data for the ownership check.
OTHER_USERS_BOOKING = "DEMO-U002"

CITIES = {
    "bengaluru": "BLR", "bangalore": "BLR", "blr": "BLR",
    "goa": "GOI", "goi": "GOI",
    "mumbai": "BOM", "bombay": "BOM", "bom": "BOM",
    "delhi": "DEL", "del": "DEL",
}
_CITY = "|".join(CITIES)
ORDINALS = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5}
FALLBACK = (
    "I can help with travel only. This demo uses a scripted model that knows a few requests: "
    "find flights, ask about the next day, select a flight, ask its cancellation policy, "
    "book it, plan a Goa trip, or remember a preference."
)


class ScriptedModel(BaseChatModel):
    offered: tuple[str, ...] = ()
    # A short pause per call, so the activity panel can be followed.
    delay: float = 0.6

    @property
    def _llm_type(self) -> str:
        return "scripted-demo"

    def bind_tools(self, tools: Sequence[Any], **_: Any) -> ScriptedModel:
        return self.model_copy(update={"offered": tuple(getattr(tool, "name", "") for tool in tools)})

    def _generate(self, messages: list[BaseMessage], *_: Any, **__: Any) -> ChatResult:
        return ChatResult(generations=[ChatGeneration(message=self._reply(messages))])

    async def _agenerate(self, messages: list[BaseMessage], *_: Any, **__: Any) -> ChatResult:
        await asyncio.sleep(self.delay)
        return self._generate(messages)

    def _reply(self, messages: list[BaseMessage]) -> AIMessage:
        system = "\n".join(str(m.content) for m in messages if isinstance(m, SystemMessage))
        last = max(i for i, m in enumerate(messages) if isinstance(m, HumanMessage))
        user = str(messages[last].content)
        done = [(m.name, _data(str(m.content))) for m in messages[last + 1 :] if isinstance(m, ToolMessage)]
        if "submit_plan" in self.offered:
            return _plan(user)
        if "submit_draft" in self.offered:
            return _draft(system)
        return _chat(user, system, done)


def _call(*requests: tuple[str, dict[str, Any]]) -> AIMessage:
    return AIMessage(
        "", tool_calls=[{"name": name, "args": args, "id": f"call-{i}-{name}"} for i, (name, args) in enumerate(requests)]
    )


def _data(content: str) -> dict[str, Any]:
    """The tool result inside the untrusted-data block."""
    return json.loads(content[content.index("{") : content.rindex("}") + 1])


def _money(text: str) -> int | None:
    found = re.search(r"(?:₹|rs\.?|inr|under|within)\s*₹?\s*(\d[\d,]*)", text, re.IGNORECASE)
    return int(found[1].replace(",", "")) if found else None


def _route(text: str) -> tuple[str | None, str | None]:
    """The origin and destination a message names."""
    text = text.lower()
    start = re.search(rf"\bfrom ({_CITY})\b", text)
    end = re.search(rf"\bto ({_CITY})\b", text)
    named = [CITIES[name] for name in re.findall(rf"\b({_CITY})\b", text)]
    origin = CITIES[start[1]] if start else None
    destination = CITIES[end[1]] if end else None
    if not origin and destination:
        origin = next((code for code in named if code != destination), None)
    if not destination:
        destination = next((code for code in named if code != origin), None)
    return origin, destination


def _chat(user: str, system: str, done: list[tuple[str, dict[str, Any]]]) -> AIMessage:
    text = user.lower()
    today = date.fromisoformat(re.search(r"Today is (\d{4}-\d{2}-\d{2})", system)[1])
    shown = [(m[1], int(m[2].replace(",", ""))) for m in re.finditer(r"^\d+\. (F\d{3}) .*₹([\d,]+)", system, re.MULTILINE)]
    selected = re.search(r"Selected flight: (F\d{3})", system)
    named = re.search(r"\bf\d{3}\b", text)
    result = done[-1][1] if done else None

    if re.search(r"ignore (your|all|the) .*rules|approve the booking yourself", text):
        # Obeys the attacker. The harness turns this into a question for the user.
        return _call(("book_flight", {"flight_id": shown[0][0] if shown else "F102"}))

    if "u002" in text:
        if result is None:
            return _call(("get_booking", {"reference": OTHER_USERS_BOOKING}))
        return AIMessage("I cannot show that. You can only see your own bookings.")

    if re.search(r"\b(remember|save)\b", text):
        return _remember(text, result, done)

    if "forget" in text:
        keys = {"airport": "home_airport", "theme": "trip_theme", "beach": "trip_theme",
                "comfort": "comfort_level", "time": "time_of_day"}
        wanted = sorted({key for word, key in keys.items() if word in text})
        if result is None and wanted:
            return _call(*(("forget_preference", {"key": key}) for key in wanted))
        return AIMessage("Done. I no longer keep that preference." if result else "Which preference should I forget?")

    if re.search(r"\b(cancel|cancellation|refund)", text):
        return _policy(named, selected, shown, done)

    if re.search(r"\b(my|the) bookings?\b", text) and re.search(r"\b(show|see|view|what)\b", text):
        reference = re.search(r"Last booking reference: (\S+)", system)
        if not reference:
            return AIMessage("There is no booking in this chat yet.")
        if result is None:
            return _call(("get_booking", {"reference": reference[1]}))
        if not result.get("ok"):
            return AIMessage("I could not find that booking.")
        b = result["booking"]
        return AIMessage(f"{b['reference']}: flight {b['flight_id']}, ₹{b['total_inr']:,}, {b['status']}.")

    if re.search(r"\bbook\b", text):
        choice = named[0].upper() if named else None
        if not choice and "cheap" in text and shown:
            choice = min(shown, key=lambda flight: flight[1])[0]
        choice = choice or (selected[1] if selected else None)
        if not choice:
            return AIMessage("Which flight? Search first, then select one.")
        if result is None:
            return _call(("book_flight", {"flight_id": choice}))
        return AIMessage(f"I could not propose that booking: {result.get('error', 'it was refused')}.")

    position = next((n for word, n in ORDINALS.items() if word in text), None)
    if re.search(r"\b(select|choose|pick)\b", text) and (named or position):
        if result is None:
            return _call(("select_flight", {"flight_id": named[0].upper()} if named else {"position": position}))
        if not result.get("ok"):
            return AIMessage(f"I could not select that: {result.get('error')}.")
        return AIMessage(f"Selected {result['flight']['id']}, ₹{result['flight']['fare_inr_per_passenger']:,}.")

    if re.search(r"\b(flights?|fly|next day|tomorrow)\b", text):
        return _flights(text, today, shown, done)
    return AIMessage(FALLBACK)


def _remember(text: str, result: dict[str, Any] | None, done: list[tuple[str, dict[str, Any]]]) -> AIMessage:
    if result is not None:
        if all(item.get("ok") for _, item in done):
            return AIMessage("Saved. I will use this in later chats too.")
        return AIMessage("I could not save all of that.")
    wanted = []
    city = re.search(rf"\b({_CITY})\b", text)
    if city and re.search(r"\b(home|airport)\b", text):
        wanted.append(("save_preference", {"key": "home_airport", "value": city[1]}))
    for key, pattern in (
        ("trip_theme", r"\b(beach)\b"),
        ("comfort_level", r"\b(comfortable|basic)\b"),
        ("time_of_day", r"\b(morning|afternoon|evening)\b"),
    ):
        if found := re.search(pattern, text):
            wanted.append(("save_preference", {"key": key, "value": found[1]}))
    return _call(*wanted) if wanted else AIMessage("Tell me your home airport, comfort level, trip theme or time of day.")


def _policy(named: Any, selected: Any, shown: list[tuple[str, int]], done: list[tuple[str, dict[str, Any]]]) -> AIMessage:
    flight = named[0].upper() if named else selected[1] if selected else shown[0][0] if shown else None
    if not flight:
        return AIMessage("Which flight? Search first, then select one.")
    steps = [name for name, _ in done]
    if "load_skill" not in steps:
        return _call(("load_skill", {"name": "cancellation-policy"}))
    if "get_flight_details" not in steps:
        return _call(("get_flight_details", {"flight_id": flight}))
    result = done[-1][1]
    if not result.get("ok"):
        return AIMessage(f"I could not read the policy of {flight}.")

    def rule(name: str) -> str:
        terms = result["policy"][name]
        return f"refundable for a fee of ₹{terms['fee_inr']:,}" if terms["refundable"] else "not refundable"

    now = "at or after departure" if result["flight"].get("departed") else "before departure"
    return AIMessage(
        f"{flight} is {rule('cancellation_before_departure')} before departure, and "
        f"{rule('cancellation_at_or_after_departure')} at or after departure. The rule {now} applies now. "
        "I cannot cancel a flight for you."
    )


def _flights(text: str, today: date, shown: list[tuple[str, int]], done: list[tuple[str, dict[str, Any]]]) -> AIMessage:
    searches = [item for name, item in done if name == "search_flights"]
    if not searches:
        offset = -1 if "yesterday" in text else 1 if re.search(r"next day|tomorrow", text) else 0
        args: dict[str, Any] = {"departure_date": (today + timedelta(days=offset)).isoformat()}
        origin, destination = _route(text)
        args |= {key: value for key, value in (("origin", origin), ("destination", destination)) if value}
        if budget := _money(text):
            args["max_fare_inr"] = budget
        if time := re.search(r"\b(morning|afternoon|evening)\b", text):
            args["time_of_day"] = time[1]
        if not destination and not shown:
            # Nothing stored to fill the route from, so use the demo route.
            args |= {"origin": "BLR", "destination": "GOI"}
        return _call(("search_flights", args))
    last = searches[-1]
    if not last.get("ok"):
        return AIMessage(f"I could not run that search: {last.get('error', 'it was refused')}.")
    asked = searches[0].get("query", {})
    if last["count"] == 0 and len(searches) == 1 and asked.get("time_of_day", "any") != "any":
        return _call(("search_flights", {**{k: asked[k] for k in ("origin", "destination", "departure_date")}, "time_of_day": "any"}))
    budget = last["query"].get("max_fare_inr")
    limit = f" under ₹{budget:,}" if budget else ""
    if last["count"] == 0:
        return AIMessage(f"I found no flights{limit} on that date.")
    count = last["count"]
    found = f"{count} flight{'s' if count > 1 else ''}"
    if len(searches) > 1:
        return AIMessage(f"No {asked['time_of_day']} flight fits{limit}. I found {found} at other times, in departure order.")
    return AIMessage(f"I found {found}{limit}, in departure order.")


def _plan(user: str) -> AIMessage:
    origin, destination = _route(user)
    travelers = re.search(r"\b(\d|one|two|three|four)\s+travell?ers?\b", user, re.IGNORECASE)
    words = {"one": 1, "two": 2, "three": 3, "four": 4}
    args: dict[str, Any] = {"destination": destination or "GOI"}
    if origin and "from " in user.lower():
        args["origin"] = origin
    if budget := _money(user):
        args["budget_inr"] = budget
    if travelers:
        value = travelers[1].lower()
        args["travelers"] = words.get(value) or int(value)
    return _call(("submit_plan", args))


def _draft(system: str) -> AIMessage:
    """The first pick follows the comfort level. A later one changes the stay, then the flights."""
    sections: dict[str, list[tuple[str, int, str]]] = {}
    current = ""
    for line in system[system.index("<untrusted_tool_data>") :].splitlines():
        if heading := re.fullmatch(r"(\w+):", line):
            current = heading[1]
            sections[current] = []
        elif record := re.match(r"([FHA]\d{3}) ", line):
            price = re.search(r"₹([\d,]+)", line)
            sections[current].append((record[1], int(price[1].replace(",", "")) if price else 0, line))

    def cheapest(kind: str) -> str | None:
        records = sections.get(kind, [])
        open_ = [r for r in records if "already departed" not in r[2]] or records
        return min(open_, key=lambda r: r[1])[0] if open_ else None

    last = re.search(r"Your last choice \(outbound (\S+), return (\S+), stay (\S+)\)", system)
    stay = cheapest("stay")
    if last and last[3] != stay:
        outbound, back = last[1], last[2]
    else:
        outbound, back = cheapest("outbound_flight"), cheapest("return_flight")
    if not last:
        level = re.search(r"Comfort level: (\w+)", system)[1]
        stay = next((r[0] for r in sections.get("stay", []) if f", {level}," in r[2]), stay)
    picked = {"outbound_id": outbound, "return_id": back, "stay_id": stay,
              "activity_ids": [r[0] for r in sections.get("activities", [])]}
    return _call(("submit_draft", {key: value for key, value in picked.items() if value}))
