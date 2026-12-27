"""Typed input schemas for itinerary MCP tools (stays / activities / estimates)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

from airports import resolve_airport_code


class SearchHotelsInput(BaseModel):
    """Find synthetic stays by destination and stay dates."""

    destination: str = Field(
        ...,
        description="IATA destination (e.g. GOI) or city name (Goa).",
    )
    check_in: str = Field(..., description="Check-in date YYYY-MM-DD.")
    check_out: str = Field(..., description="Check-out date YYYY-MM-DD.")
    guests: int | None = Field(default=1, ge=1, description="Guest count.")
    comfort_level: Literal["any", "basic", "comfortable"] = Field(
        default="any",
        description="Optional comfort filter.",
    )
    refresh: bool = Field(
        default=False,
        description=(
            "When true, re-validate prices (applies hotel-reprice after an "
            "initial search when that scenario profile is active)."
        ),
    )

    @field_validator("destination", mode="before")
    @classmethod
    def _norm_dest(cls, value: object) -> str:
        if not isinstance(value, str):
            return value  # type: ignore[return-value]
        return resolve_airport_code(value)


class SearchActivitiesInput(BaseModel):
    """Find synthetic activities with stable IDs and time windows."""

    destination: str = Field(..., description="IATA destination or city name.")
    start_date: str = Field(..., description="Trip start YYYY-MM-DD.")
    end_date: str = Field(..., description="Trip end YYYY-MM-DD.")
    time_window: Literal["any", "morning", "afternoon", "evening"] = Field(
        default="any",
        description="Optional activity time window filter.",
    )

    @field_validator("destination", mode="before")
    @classmethod
    def _norm_dest(cls, value: object) -> str:
        if not isinstance(value, str):
            return value  # type: ignore[return-value]
        return resolve_airport_code(value)


class GetDestinationEstimatesInput(BaseModel):
    """Food / local transport / activities totals for a destination window."""

    destination: str = Field(..., description="IATA destination or city name.")
    start_date: str = Field(..., description="Trip start YYYY-MM-DD.")
    end_date: str = Field(..., description="Trip end YYYY-MM-DD.")

    @field_validator("destination", mode="before")
    @classmethod
    def _norm_dest(cls, value: object) -> str:
        if not isinstance(value, str):
            return value  # type: ignore[return-value]
        return resolve_airport_code(value)
