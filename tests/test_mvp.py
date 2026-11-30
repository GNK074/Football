from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from football import api
from football.backtest import evaluate
from football.model import forecast, history_before
from football.provider import FeedUnavailable

NOW = datetime(2026, 11, 30, 12, tzinfo=timezone.utc)


def game(identifier, days, status="FINISHED"):
    return {
        "id": identifier,
        "utcDate": (NOW + timedelta(days=days)).isoformat(),
        "status": status,
        "homeTeam": {"id": 10, "name": "Atlético FC", "shortName": "Atlético"},
        "awayTeam": {"id": 20, "name": "Rovers FC", "shortName": "Rovers"},
        "competition": {"name": "League", "type": "LEAGUE", "code": "PL"},
        "season": {"startDate": "2026-08-01"},
        "score": {"fullTime": {"home": 2, "away": 1}},
    }


def test_history_excludes_future_and_unsettled_and_deduplicates():
    matches = [game(1, -2), game(1, -2), game(2, -0.05), game(3, 1), game(4, -1, "ABANDONED")]
    assert [match["id"] for match in history_before(matches, NOW)] == [1]


def test_probability_total_and_minimum_data():
    history = [game(i, i - 40) for i in range(35)]
    assert forecast(history[:29], 10, 20) is None
    assert forecast(history, 10, 99) is None
    prediction = forecast(history, 10, 20)
    assert abs(sum(prediction["outcomes"]) - 1) < 1e-12
    assert all(0 < value < 1 for value in prediction["outcomes"])


def test_walk_forward_coverage():
    report = evaluate([game(i, i - 40) for i in range(35)])
    assert report["model"]["sample"] == report["historical_frequency"]["sample"] == 5
    assert report["coverage"] == 5 / 35


def test_search_normalises_names_and_preserves_multiple_fixtures(monkeypatch):
    monkeypatch.setattr(api.feed, "get", lambda *args, **kwargs: ({"matches": [game(1, 1), game(2, 3)]}, NOW))
    response = TestClient(api.app).get("/api/search", params={"team_a": "rovers", "team_b": "ATLETICO"})
    assert response.status_code == 200
    assert [match["id"] for match in response.json()["fixtures"]] == [1, 2]


def test_finished_match_has_no_pre_match_prediction(monkeypatch):
    def fake_get(path, **kwargs):
        return (game(1, -1) if path == "matches/1" else {"matches": []}), NOW

    monkeypatch.setattr(api.feed, "get", fake_get)
    response = TestClient(api.app).get("/api/matches/1/analysis")
    assert response.status_code == 200
    assert response.json()["prediction"] is None


def test_upcoming_match_has_sourced_prediction(monkeypatch):
    def fake_get(path, **kwargs):
        matches = [game(i, i - 40) for i in range(35)]
        match = game(100, 1, "TIMED")
        match["homeTeam"]["lineup"] = [{"name": "Example Player"}, {"name": None}]
        return (match if path == "matches/100" else {"matches": matches}, NOW)

    monkeypatch.setattr(api, "now", lambda: NOW)
    monkeypatch.setattr(api.feed, "get", fake_get)
    response = TestClient(api.app).get("/api/matches/100/analysis")
    assert response.status_code == 200
    data = response.json()
    assert data["source"]["status"] == "provider_reported"
    assert data["history_source"]["provider"] == "football-data.org"
    assert data["lineups"] == {"home": ["Example Player"], "away": []}
    assert abs(sum(data["prediction"]["outcomes"]) - 1) < 1e-12


def test_provider_failure_returns_service_unavailable(monkeypatch):
    def fail(*args, **kwargs):
        raise FeedUnavailable("Provider unavailable.")

    monkeypatch.setattr(api.feed, "get", fail)
    assert TestClient(api.app).get("/api/live").status_code == 503


def test_live_refresh_conditions_on_current_score_and_freshness(monkeypatch):
    match = {**game(100, -0.05, "IN_PLAY"), "minute": 85, "lastUpdated": NOW.isoformat()}
    calls = []

    def fake_get(path, **kwargs):
        calls.append((path, kwargs["ttl"]))
        return (match if path == "matches/100" else {"matches": [game(i, i - 40) for i in range(35)]}, NOW)

    monkeypatch.setattr(api, "now", lambda: NOW)
    monkeypatch.setattr(api.feed, "get", fake_get)
    client = TestClient(api.app)
    endpoint = "/api/matches/100/analysis?refresh=true"
    prediction = client.get(endpoint).json()["prediction"]
    assert calls[0] == ("matches/100", 0)
    assert prediction["mode"] == "live"
    assert prediction["outcomes"][0] > 0.90
    assert prediction["scorelines"][0][:2] == [2, 1]
    match["lastUpdated"] = (NOW - timedelta(minutes=6)).isoformat()
    assert client.get(endpoint).json()["prediction"] is None
    match["lastUpdated"] = NOW.isoformat()
    del match["minute"]
    assert client.get(endpoint).json()["prediction"] is None


def test_matched_position_and_supplied_cash_out():
    client = TestClient(api.app)
    inputs = {"stake": "10", "odds": "3", "commission_percent": "5", "net_cash_out": "-2"}
    back = client.post("/api/position", json={**inputs, "side": "back"}).json()
    lay = client.post("/api/position", json={**inputs, "side": "lay"}).json()
    assert float(back["selection_wins"]) == 19
    assert float(back["selection_does_not_win"]) == -10
    assert float(lay["selection_wins"]) == -20
    assert float(lay["selection_does_not_win"]) == 9.5
    assert float(lay["maximum_loss"]) == 20
    assert float(lay["supplied_net_cash_out"]) == -2
    assert client.post("/api/position", json={**inputs, "side": "back", "odds": "1"}).status_code == 422
