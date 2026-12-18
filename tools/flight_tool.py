"""AviationStack flight lookup.

Bug fixed: the old version ignored the user's query and returned 5 random live
flights from anywhere in the world (e.g. Adelaide -> Port Augusta for a Manali
trip). Now the route is filtered by IATA codes produced by the planner agent.

Note: the AviationStack free plan returns *schedules/status*, not ticket prices.
"""
import os
from typing import List, Optional

import requests
from dotenv import load_dotenv

load_dotenv()

API_URL = "http://api.aviationstack.com/v1/flights"  # free plan is HTTP only


def search_flights(dep_iata: str, arr_iata: str, flight_date: Optional[str] = None, limit: int = 10) -> List[dict]:
    """Return flights on the route dep_iata -> arr_iata (may be empty)."""
    api_key = os.getenv("AVIATIONSTACK_API_KEY")
    if not api_key:
        raise RuntimeError("AVIATIONSTACK_API_KEY is not set")

    params = {
        "access_key": api_key,
        "dep_iata": dep_iata.upper(),
        "arr_iata": arr_iata.upper(),
        "limit": limit,
    }
    if flight_date:
        params["flight_date"] = flight_date  # paid plans only; ignored on error below

    resp = requests.get(API_URL, params=params, timeout=20)
    data = resp.json()
    if "error" in data and flight_date:
        # free plan rejects flight_date -> retry without it
        params.pop("flight_date")
        data = requests.get(API_URL, params=params, timeout=20).json()
    if "error" in data:
        raise RuntimeError(data["error"].get("message", str(data["error"])))

    flights, seen = [], set()
    for f in data.get("data", []):
        dep, arr = f.get("departure") or {}, f.get("arrival") or {}
        # keep only the requested route (defensive: API sometimes returns codeshares)
        if (dep.get("iata") or "").upper() != dep_iata.upper() or (arr.get("iata") or "").upper() != arr_iata.upper():
            continue
        airline = (f.get("airline") or {}).get("name") or "Unknown"
        number = (f.get("flight") or {}).get("iata") or ""
        key = (airline, (dep.get("scheduled") or "")[11:16])
        if key in seen:  # drop codeshare duplicates
            continue
        seen.add(key)
        flights.append({
            "airline": airline,
            "flight": number,
            "from": dep.get("airport") or dep_iata,
            "to": arr.get("airport") or arr_iata,
            "departure": (dep.get("scheduled") or "")[11:16],
            "arrival": (arr.get("scheduled") or "")[11:16],
            "status": f.get("flight_status") or "unknown",
        })
    return flights


def flights_to_markdown(flights: List[dict], dep_iata: str, arr_iata: str) -> str:
    if not flights:
        return f"_No scheduled flights found today on **{dep_iata} → {arr_iata}** (AviationStack)._"
    rows = ["| Airline | Flight | Dep | Arr | Status |", "|---|---|---|---|---|"]
    for f in flights:
        rows.append(f"| {f['airline']} | {f['flight']} | {f['departure']} | {f['arrival']} | {f['status']} |")
    return f"**{flights[0]['from']} ({dep_iata}) → {flights[0]['to']} ({arr_iata})**\n\n" + "\n".join(rows)


if __name__ == "__main__":
    for f in search_flights("DEL", "KUU"):
        print(f)
