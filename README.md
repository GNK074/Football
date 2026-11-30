# Football Intelligence MVP

A standalone local FastAPI dashboard. It searches football-data.org fixtures across the account's competitions in a ten-day window, shows provider-reported status and scores, and estimates pre-match outcome probabilities for domestic league fixtures with enough prior results.

## Run locally

In PowerShell from this directory:

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements-dev.txt
.\.venv\Scripts\python -m uvicorn football.api:app --host 127.0.0.1 --port 8080
```

Place a football-data.org API token in the server-only `.env` file using `.env.example`. Open http://127.0.0.1:8080. Interactive API documentation is at http://127.0.0.1:8080/docs. Docker Compose is an alternative local launch option with the same `.env`, using `docker compose up --build`.

## Architecture and scope

The dashboard talks to the FastAPI service. The service uses a read-only provider adapter with bounded caching, timeouts and request pacing. Fixture responses identify their source and fetch time. A successful fetch timestamp measures the age of the API response. The provider can deliver delayed scores. Missing venue, minute or score fields remain unavailable.

The model estimates independent goal rates from current-season league averages and the latest 20 prior league matches per team. It requires 30 league results and five results per team. Predictions are limited to scheduled fixtures before kickoff. The dashboard explanation is generated from fixed model logic. This build uses a static frontend, an in-memory cache, and a single provider. It is intended for localhost use.

The account returned 13 competition codes on 30 November 2026: BSA, ELC, PL, CL, EC, FL1, BL1, SA, DED, PPL, CLI, PD and WC. This confirms listing access. Historical coverage was tested for the Premier League 2024/25 and 2025/26 seasons. The live listing returned zero active matches at the first check.

## Evaluation

```powershell
.\.venv\Scripts\python -m football.backtest --seasons 2024 2025
.\.venv\Scripts\python -m pytest -q
```

[evaluation.json](evaluation.json) contains rolling-origin metrics. Each fixture uses same-season results from kickoffs at least four hours earlier, a conservative completion proxy since the input has kickoff dates and final results. The fixed model and expanding outcome-frequency comparator score the same eligible predictions. This is a retrospective study with one league and two seasons. It does not provide contemporaneous archived inputs, prospective validation, or approval for production prediction use.
