"""Read-only itinerary fixtures: hotels, activities, destination estimates."""

from __future__ import annotations

from typing import Any

from itinerary_schemas import (
    GetDestinationEstimatesInput,
    SearchActivitiesInput,
    SearchHotelsInput,
)
from store import DatasetStore


class ItineraryServiceError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message

    def as_dict(self) -> dict[str, Any]:
        return {"ok": False, "error_code": self.code, "error": self.message}


class ItineraryService:
    def __init__(self, store: DatasetStore) -> None:
        self.store = store

    def search_hotels(self, params: SearchHotelsInput) -> dict[str, Any]:
        stays = self.store.stays()
        matched: list[dict[str, Any]] = []
        for stay in stays:
            if not isinstance(stay, dict):
                continue
            if str(stay.get("destination") or "").upper() != params.destination:
                continue
            if stay.get("check_in") != params.check_in:
                continue
            if stay.get("check_out") != params.check_out:
                continue
            guests = params.guests if params.guests is not None else 1
            max_guests = stay.get("max_guests")
            if max_guests is not None and guests > int(max_guests):
                continue
            comfort = str(stay.get("comfort_level") or "").lower()
            if params.comfort_level != "any" and comfort != params.comfort_level:
                continue
            matched.append(self._public_stay(stay, refresh=params.refresh))

        # Mark initial search for hotel-reprice sequencing.
        if not params.refresh:
            self._mark_initial_stay_search()

        matched.sort(key=lambda s: (int(s.get("total_inr") or 0), str(s.get("id"))))
        return {
            "ok": True,
            "count": len(matched),
            "hotels": matched,
            "destination": params.destination,
            "check_in": params.check_in,
            "check_out": params.check_out,
        }

    def search_activities(self, params: SearchActivitiesInput) -> dict[str, Any]:
        activities: list[dict[str, Any]] = []
        for block in self.store.trip_costs():
            if not isinstance(block, dict):
                continue
            if str(block.get("destination") or "").upper() != params.destination:
                continue
            if not self._window_overlaps(
                block.get("start_date"),
                block.get("end_date"),
                params.start_date,
                params.end_date,
            ):
                continue
            for row in block.get("activities") or []:
                if not isinstance(row, dict) or not row.get("id"):
                    continue
                if not self._activity_available(row, params.start_date, params.end_date):
                    continue
                window = str(row.get("time_window") or "any").lower()
                if params.time_window != "any" and window != params.time_window:
                    continue
                activities.append(self._public_activity(row))

        activities.sort(key=lambda a: str(a.get("id")))
        return {
            "ok": True,
            "count": len(activities),
            "activities": activities,
            "destination": params.destination,
            "start_date": params.start_date,
            "end_date": params.end_date,
        }

    def get_destination_estimates(
        self, params: GetDestinationEstimatesInput
    ) -> dict[str, Any]:
        for block in self.store.trip_costs():
            if not isinstance(block, dict):
                continue
            if str(block.get("destination") or "").upper() != params.destination:
                continue
            if not self._window_overlaps(
                block.get("start_date"),
                block.get("end_date"),
                params.start_date,
                params.end_date,
            ):
                continue
            items = [
                {
                    "category": str(item.get("category")),
                    "description": item.get("description"),
                    "total_inr": int(item.get("total_inr") or 0),
                }
                for item in (block.get("items") or [])
                if isinstance(item, dict)
            ]
            by_cat = {i["category"]: i["total_inr"] for i in items}
            total = sum(by_cat.values())
            return {
                "ok": True,
                "destination": params.destination,
                "start_date": params.start_date,
                "end_date": params.end_date,
                "basis": block.get("basis"),
                "estimates": items,
                "food_inr": by_cat.get("food", 0),
                "local_transport_inr": by_cat.get("local_transport", 0),
                "activities_inr": by_cat.get("activities", 0),
                "total_inr": total,
            }
        return {
            "ok": True,
            "destination": params.destination,
            "start_date": params.start_date,
            "end_date": params.end_date,
            "estimates": [],
            "food_inr": 0,
            "local_transport_inr": 0,
            "activities_inr": 0,
            "total_inr": 0,
            "note": "No trip-cost fixture for this destination/window.",
        }

    def _public_stay(self, stay: dict[str, Any], *, refresh: bool) -> dict[str, Any]:
        total = int(stay.get("total_inr") or 0)
        stay_id = str(stay.get("id") or "")
        repriced = False
        if stay_id == "H101" and self._should_apply_hotel_reprice(refresh=refresh):
            profile = self._hotel_reprice_profile()
            if profile and profile.get("set_total_inr") is not None:
                total = int(profile["set_total_inr"])
                repriced = True
        return {
            "id": stay_id,
            "name": stay.get("name"),
            "destination": stay.get("destination"),
            "themes": list(stay.get("themes") or []),
            "comfort_level": stay.get("comfort_level"),
            "check_in": stay.get("check_in"),
            "check_out": stay.get("check_out"),
            "max_guests": stay.get("max_guests"),
            "total_inr": total,
            "available": True,
            "repriced": repriced,
        }

    def _public_activity(self, row: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": row.get("id"),
            "name": row.get("name"),
            "destination": row.get("destination"),
            "available_from": row.get("available_from"),
            "available_to": row.get("available_to"),
            "time_window": row.get("time_window"),
            "duration_hours": row.get("duration_hours"),
            "total_inr": int(row.get("total_inr") or 0),
            "themes": list(row.get("themes") or []),
        }

    def _hotel_reprice_profile(self) -> dict[str, Any] | None:
        controls = self.store.scenario_controls()
        active = controls.get("active_profiles") or []
        if "hotel-reprice" not in active:
            return None
        profiles = controls.get("profiles") or {}
        profile = profiles.get("hotel-reprice")
        return profile if isinstance(profile, dict) else None

    def _should_apply_hotel_reprice(self, *, refresh: bool) -> bool:
        profile = self._hotel_reprice_profile()
        if not profile:
            return False
        # After initial search (or explicit refresh), apply elevated price.
        state = self._reprice_state()
        if refresh:
            return True
        return bool(state.get("initial_stay_search_done"))

    def _mark_initial_stay_search(self) -> None:
        if not self._hotel_reprice_profile():
            return
        controls = self.store.scenario_controls()
        if not isinstance(controls, dict):
            return
        state = dict(controls.get("hotel_reprice_state") or {})
        if state.get("initial_stay_search_done"):
            return
        state["initial_stay_search_done"] = True
        controls["hotel_reprice_state"] = state
        self.store.write_json_atomic("scenario-controls.json", controls)

    def _reprice_state(self) -> dict[str, Any]:
        controls = self.store.scenario_controls()
        state = controls.get("hotel_reprice_state") or {}
        return state if isinstance(state, dict) else {}

    @staticmethod
    def _window_overlaps(
        block_start: Any,
        block_end: Any,
        start: str,
        end: str,
    ) -> bool:
        if not isinstance(block_start, str) or not isinstance(block_end, str):
            return False
        # Inclusive overlap of [start, end] with fixture window.
        return block_start <= end and block_end >= start

    @staticmethod
    def _activity_available(row: dict[str, Any], start: str, end: str) -> bool:
        avail_from = row.get("available_from")
        avail_to = row.get("available_to")
        if not isinstance(avail_from, str) or not isinstance(avail_to, str):
            return True
        return avail_from <= end and avail_to >= start
