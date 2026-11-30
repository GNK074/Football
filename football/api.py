from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Literal
import unicodedata

from fastapi import FastAPI, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from .model import forecast, history_before, team_form
from .provider import FeedUnavailable, FootballData, goals, timestamp

app = FastAPI(title="Football Intelligence", version="0.1.0")
feed = FootballData()
LIVE = {"IN_PLAY", "PAUSED", "LIVE", "EXTRA_TIME", "PENALTY_SHOOTOUT"}


@app.exception_handler(FeedUnavailable)
def unavailable(request: Request, error: FeedUnavailable):
    return JSONResponse(status_code=503, content={"detail": str(error)})


@app.get("/", include_in_schema=False)
def dashboard():
    return FileResponse(Path(__file__).with_name("dashboard.html"))


def now():
    return datetime.now(timezone.utc)


def source(observed):
    return {"provider": feed.name, "fetched_at": observed, "status": "provider_reported"}


def fixture(match):
    return {
        "id": match["id"], "home": match["homeTeam"].get("name"), "away": match["awayTeam"].get("name"),
        "competition": match["competition"].get("name"), "kickoff": match["utcDate"], "status": match["status"],
        "score": goals(match), "venue": match.get("venue"), "minute": match.get("minute"),
        "provider_updated_at": match.get("lastUpdated"),
    }


def normalize(value):
    value = unicodedata.normalize("NFKD", value.casefold())
    return " ".join("".join(character for character in value if character.isalnum() or character.isspace()).split())


def matches_name(team, query):
    return bool(query) and any(query == normalize(team.get(field) or "") for field in ("name", "shortName", "tla"))


@app.get("/api/live")
def live(refresh: bool = False):
    data, observed = feed.get("matches", status="LIVE", ttl=0 if refresh else 30)
    return {"source": source(observed), "fixtures": [fixture(match) for match in data["matches"] if match["status"] in LIVE]}


@app.get("/api/search")
def search(team_a: str = Query(min_length=2, max_length=100), team_b: str = Query(min_length=2, max_length=100)):
    today = now().date()
    first_day, last_day = today - timedelta(days=5), today + timedelta(days=5)
    data, observed = feed.get("matches", dateFrom=first_day, dateTo=last_day, ttl=300)
    a, b = normalize(team_a), normalize(team_b)
    fixtures = []
    for match in data["matches"]:
        home, away = match["homeTeam"], match["awayTeam"]
        if a != b and ((matches_name(home, a) and matches_name(away, b)) or (matches_name(home, b) and matches_name(away, a))):
            fixtures.append(fixture(match))
    return {
        "source": source(observed), "date_from": first_day, "date_to_exclusive": last_day,
        "fixtures": sorted(fixtures, key=lambda match: match["kickoff"]),
    }


@app.get("/api/matches/{match_id}")
def detail(match_id: int):
    match, observed = feed.get(f"matches/{match_id}", ttl=30)
    return {"fixture": fixture(match), "source": source(observed)}


@app.get("/api/matches/{match_id}/analysis")
def analysis(match_id: int, refresh: bool = False):
    match, observed = feed.get(f"matches/{match_id}", ttl=0 if refresh else 30)
    lineups = {
        side: [
            player["name"]
            for player in match[side + "Team"].get("lineup") or []
            if isinstance(player, dict) and isinstance(player.get("name"), str) and player["name"].strip()
        ]
        for side in ("home", "away")
    }
    result = {"fixture": fixture(match), "source": source(observed), "prediction": None, "lineups": lineups}
    kickoff = timestamp(match["utcDate"])
    pregame = match["status"] in {"SCHEDULED", "TIMED"} and kickoff > now()
    in_play = match["status"] in {"IN_PLAY", "PAUSED", "LIVE"}
    competition = match["competition"]
    if competition.get("type") != "LEAGUE" or not competition.get("code"):
        return {**result, "reason": "The baseline currently supports domestic leagues."}
    season = date.fromisoformat(match["season"]["startDate"]).year
    try:
        data, history_observed = feed.get(
            f"competitions/{competition['code']}/matches", season=season, status="FINISHED", ttl=1800
        )
    except FeedUnavailable:
        return {**result, "reason": "The fixture refreshed, but historical results are temporarily unavailable."}
    history = history_before(data["matches"], min(kickoff, now()))
    home, away = match["homeTeam"]["id"], match["awayTeam"]["id"]
    if home and away:
        result["form"] = {
            "home": team_form(history, home)[:20], "away": team_form(history, away)[:20],
        }
    result["history_source"] = source(history_observed)
    if not pregame and not in_play:
        return {**result, "reason": "Forecasts are unavailable for this match status."}
    inputs = {}
    explanation = "The baseline estimates scoring rates from prior league results and home advantage."
    if in_play:
        minute = match.get("minute")
        score = goals(match)
        updated = match.get("lastUpdated")
        if score is None or type(minute) is not int or not 0 <= minute < 90:
            return {**result, "reason": "Live prediction requires a provider-reported score and regulation match minute."}
        try:
            age = now() - timestamp(updated) if updated else None
        except (TypeError, ValueError, AttributeError):
            age = None
        if age is None or not timedelta(seconds=-30) <= age <= timedelta(minutes=5):
            return {**result, "reason": "Live prediction paused until the provider supplies a fresh match update."}
        inputs = {"score": score, "minute": minute}
        explanation = "This experimental live model uses the current score and scales expected remaining goals by regulation time left. Cards, substitutions and added time are outside this model."
    prediction = forecast(history, home, away, **inputs) if home and away else None
    if prediction is None:
        return {**result, "reason": "The baseline requires 30 league results and five results for each team."}
    return {
        **result, "prediction": prediction,
        "explanation": explanation,
    }


class Position(BaseModel):
    side: Literal["back", "lay"]
    stake: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    odds: Decimal = Field(gt=1, max_digits=9, decimal_places=4)
    commission_percent: Decimal = Field(ge=0, lt=100, max_digits=5, decimal_places=2)
    net_cash_out: Decimal | None = Field(default=None, max_digits=12, decimal_places=2)


@app.post("/api/position")
def position_analysis(position: Position):
    spread = position.stake * (position.odds - 1)
    win, lose = (spread, -position.stake) if position.side == "back" else (-spread, position.stake)
    multiplier = 1 - position.commission_percent / 100
    win = win * multiplier if win > 0 else win
    lose = lose * multiplier if lose > 0 else lose
    offer = position.net_cash_out
    return {
        "selection_wins": win,
        "selection_does_not_win": lose,
        "maximum_loss": -min(win, lose),
        "break_even_selection_probability": -lose / (win - lose),
        "supplied_net_cash_out": offer,
        "cash_out_vs_hold_worst": offer - min(win, lose) if offer is not None else None,
        "cash_out_vs_hold_best": offer - max(win, lose) if offer is not None else None,
    }
