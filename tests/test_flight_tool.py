from unittest.mock import MagicMock, patch

from tools import flight_tool


def _flight(dep, arr, airline="IndiGo", num="6E123", t="2026-12-18T06:10:00+00:00"):
    return {"departure": {"iata": dep, "airport": dep, "scheduled": t},
            "arrival": {"iata": arr, "airport": arr, "scheduled": t},
            "airline": {"name": airline}, "flight": {"iata": num}, "flight_status": "scheduled"}


def test_only_requested_route_is_returned(monkeypatch):
    monkeypatch.setenv("AVIATIONSTACK_API_KEY", "x")
    payload = {"data": [_flight("ADL", "PUG", "National Jet"), _flight("DEL", "KUU"),
                        _flight("DEL", "KUU", num="AI999")]}  # last one is a codeshare duplicate
    resp = MagicMock()
    resp.json.return_value = payload
    with patch.object(flight_tool.requests, "get", return_value=resp) as get:
        out = flight_tool.search_flights("del", "kuu")
    params = get.call_args.kwargs["params"]
    assert params["dep_iata"] == "DEL" and params["arr_iata"] == "KUU"
    assert len(out) == 1 and out[0]["airline"] == "IndiGo"
