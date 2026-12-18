"""Typed schemas shared by all agents.

Every LLM agent returns one of these Pydantic models (structured output),
so downstream agents and the symbolic verifier work on data, not free text.
"""
from typing import List, Literal, Optional

from pydantic import BaseModel, Field


# ── Planner ───────────────────────────────────────────────────────────────────
class TripRequest(BaseModel):
    """Structured version of the user's free-text travel request."""

    origin: str = Field(description="Starting city. Use 'Delhi' if the user did not say, and record that in assumptions.")
    destination: str = Field(description="Main destination city / region.")
    days: int = Field(ge=1, le=30, description="Trip length in days. Default 3 if not stated.")
    budget_inr: Optional[int] = Field(
        default=None, description="TOTAL budget for the whole group in INR. null if the user gave no budget."
    )
    travelers: int = Field(default=1, ge=1, le=20, description="Number of travellers. Default 1.")
    start_date: Optional[str] = Field(default=None, description="Start date as YYYY-MM-DD if given, else null.")
    interests: List[str] = Field(default_factory=list, description="e.g. spiritual, adventure, heritage, food")
    origin_iata: Optional[str] = Field(default=None, description="IATA code of the airport nearest the origin, e.g. DEL.")
    destination_iata: Optional[str] = Field(
        default=None,
        description="IATA code of the commercial airport nearest the destination (e.g. Manali -> KUU, Kedarnath -> DED). null if none within ~250 km.",
    )
    needs_flight: bool = Field(
        description="true only if flying is a sensible way to reach the destination from the origin "
        "(long distance AND an airport near the destination AND budget allows). false for short trips or tight budgets."
    )
    assumptions: List[str] = Field(default_factory=list, description="Every default you filled in, in plain words.")


# ── Transport / hotels (grounded extraction from search results) ─────────────
class TransportOption(BaseModel):
    mode: Literal["flight", "train", "bus", "taxi", "self-drive", "other"]
    route: str = Field(description="e.g. 'Delhi ISBT -> Manali (Volvo)'")
    approx_fare_inr_per_person: Optional[int] = Field(
        default=None, description="One-way fare per person ONLY if a number appears in the sources; else null."
    )
    duration: Optional[str] = None
    source_url: Optional[str] = Field(default=None, description="URL of the search result the fare came from.")


class TransportOptions(BaseModel):
    options: List[TransportOption]


class HotelOption(BaseModel):
    name: str
    price_per_night_inr: Optional[int] = Field(
        default=None, description="Price per night ONLY if it is written in the sources; else null."
    )
    area: Optional[str] = None
    source_url: Optional[str] = None


class HotelOptions(BaseModel):
    hotels: List[HotelOption]


# ── Itinerary ─────────────────────────────────────────────────────────────────
CostCategory = Literal["transport", "accommodation", "food", "activities", "local_travel", "misc"]


class CostItem(BaseModel):
    category: CostCategory
    item: str
    amount_inr: int = Field(ge=0, description="Cost for the WHOLE group, in INR.")


class DayPlan(BaseModel):
    day: int = Field(ge=1)
    title: str
    activities: List[str]
    stay: Optional[str] = Field(default=None, description="Where the group sleeps that night. null on the last day.")
    costs: List[CostItem]


class Itinerary(BaseModel):
    days: List[DayPlan]
    claimed_total_inr: int = Field(description="Your own total of every amount_inr in every day.")
    notes: List[str] = Field(default_factory=list)


# ── Verifier ──────────────────────────────────────────────────────────────────
class Violation(BaseModel):
    code: str
    severity: Literal["error", "warning"]
    message: str


class VerificationReport(BaseModel):
    passed: bool
    computed_total_inr: int
    budget_inr: Optional[int]
    violations: List[Violation]
