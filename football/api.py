from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import unicodedata

from fastapi import FastAPI, Query, Request
from fastapi.responses import FileResponse, JSONResponse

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
def live():
    data, observed = feed.get("matches", status="LIVE", ttl=30)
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
def analysis(match_id: int):
    match, observed = feed.get(f"matches/{match_id}", ttl=30)
    result = {"fixture": fixture(match), "source": source(observed), "prediction": None}
    kickoff = timestamp(match["utcDate"])
    competition = match["competition"]
    if competition.get("type") != "LEAGUE" or not competition.get("code"):
        return {**result, "reason": "The baseline currently supports domestic leagues."}
    season = date.fromisoformat(match["season"]["startDate"]).year
    data, history_observed = feed.get(
        f"competitions/{competition['code']}/matches", season=season, status="FINISHED", ttl=1800
    )
    history = history_before(data["matches"], min(kickoff, now()))
    home, away = match["homeTeam"]["id"], match["awayTeam"]["id"]
    if home and away:
        result["form"] = {
            "home": team_form(history, home)[:20], "away": team_form(history, away)[:20],
        }
    result["history_source"] = source(history_observed)
    if match["status"] not in {"SCHEDULED", "TIMED"} or kickoff <= now():
        return {**result, "reason": "Pre-match probabilities are available only before kickoff."}
    prediction = forecast(history, home, away) if home and away else None
    if prediction is None:
        return {**result, "reason": "The baseline requires 30 league results and five results for each team."}
    return {
        **result, "prediction": prediction,
        "explanation": "The baseline estimates scoring rates from prior league results, recent scoring and conceding, and league home advantage. It does not use lineups or in-match events.",
    }
