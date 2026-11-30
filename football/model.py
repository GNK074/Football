from math import exp, factorial

from .provider import completed, goals, timestamp

VERSION = "poisson-form-v1"
MIN_TEAM_GAMES = 5
MIN_LEAGUE_GAMES = 30


def history_before(matches, cutoff):
    unique = {match["id"]: match for match in matches if completed(match, cutoff)}
    return sorted(unique.values(), key=lambda match: timestamp(match["utcDate"]))


def team_form(history, team):
    form = []
    for match in reversed(history):
        home, away = goals(match)
        if match["homeTeam"]["id"] == team:
            form.append((home, away))
        elif match["awayTeam"]["id"] == team:
            form.append((away, home))
    return form


def forecast(history, home, away, *, score=(0, 0), minute=None):
    home_form = team_form(history, home)[:20]
    away_form = team_form(history, away)[:20]
    if len(history) < MIN_LEAGUE_GAMES or min(len(home_form), len(away_form)) < MIN_TEAM_GAMES:
        return None

    league_home = sum(goals(match)[0] for match in history) / len(history)
    league_away = sum(goals(match)[1] for match in history) / len(history)
    league_mean = (league_home + league_away) / 2

    def rate(form, index):
        return (sum(game[index] for game in form) + 5 * league_mean) / (len(form) + 5)

    home_rate = max(0.05, (rate(home_form, 0) + rate(away_form, 1)) / 2 + (league_home - league_mean))
    away_rate = max(0.05, (rate(away_form, 0) + rate(home_form, 1)) / 2 + (league_away - league_mean))
    remaining = 1 if minute is None else (90 - minute) / 90
    home_rate *= remaining
    away_rate *= remaining
    grid = [
        (h + score[0], a + score[1], exp(-home_rate - away_rate) * home_rate ** h * away_rate ** a / (factorial(h) * factorial(a)))
        for h in range(24) for a in range(24)
    ]
    mass = sum(probability for _, _, probability in grid)

    def probability(predicate):
        return sum(value for h, a, value in grid if predicate(h, a)) / mass

    return {
        "version": VERSION if minute is None else "poisson-live-clock-v1",
        "mode": "pregame" if minute is None else "live",
        "outcomes": [probability(lambda h, a: h > a), probability(lambda h, a: h == a), probability(lambda h, a: h < a)],
        "expected_goals": [home_rate, away_rate],
        "both_score": probability(lambda h, a: h > 0 and a > 0),
        "over_2_5": probability(lambda h, a: h + a > 2),
        "scorelines": [[h, a, value / mass] for h, a, value in sorted(grid, key=lambda row: row[2], reverse=True)[:3]],
        "team_samples": [len(home_form), len(away_form)],
        "league_sample": len(history),
    }
