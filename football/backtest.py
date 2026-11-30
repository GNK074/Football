"""Rolling-origin evaluation with a fixed model and an expanding frequency baseline."""
import argparse
import json
import math
from collections import Counter

from .model import VERSION, forecast, history_before
from .provider import FootballData, goals, timestamp


def outcome(match):
    home, away = goals(match)
    return 0 if home > away else 1 if home == away else 2


def metrics(rows):
    count = len(rows)
    if not count:
        return None
    buckets = {}
    for probabilities, actual in rows:
        confidence = max(probabilities)
        bucket = min(9, int(confidence * 10))
        buckets.setdefault(bucket, []).append((confidence, probabilities.index(confidence) == actual))
    return {
        "sample": count,
        "accuracy": sum(p.index(max(p)) == y for p, y in rows) / count,
        "brier_multiclass": sum(sum((v - (i == y)) ** 2 for i, v in enumerate(p)) for p, y in rows) / count,
        "log_loss": -sum(math.log(max(p[y], 1e-15)) for p, y in rows) / count,
        "top_label_ece_10_bins": sum(abs(sum(c - hit for c, hit in group)) for group in buckets.values()) / count,
    }


def evaluate(matches):
    eligible = [match for match in matches if match["status"] == "FINISHED" and goals(match) is not None]
    model, benchmark = [], []
    for target in sorted(eligible, key=lambda match: timestamp(match["utcDate"])):
        history = history_before(eligible, timestamp(target["utcDate"]))
        prediction = forecast(history, target["homeTeam"]["id"], target["awayTeam"]["id"])
        if prediction is None:
            continue
        actual = outcome(target)
        counts = Counter(map(outcome, history))
        model.append((prediction["outcomes"], actual))
        benchmark.append(([(counts[i] + 1) / (len(history) + 3) for i in range(3)], actual))
    return {
        "eligible": len(eligible),
        "coverage": len(model) / len(eligible) if eligible else 0,
        "model": metrics(model),
        "historical_frequency": metrics(benchmark),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--competition", default="PL")
    parser.add_argument("--seasons", nargs="+", type=int, required=True)
    args = parser.parse_args()
    feed = FootballData()
    seasons = {}
    for season in sorted(set(args.seasons)):
        data, retrieved = feed.get(f"competitions/{args.competition}/matches", season=season, status="FINISHED")
        seasons[season] = {"retrieved_at": retrieved.isoformat(), **evaluate(data["matches"])}
    print(json.dumps({"provider": feed.name, "competition": args.competition, "model_version": VERSION, "seasons": seasons}, indent=2))


if __name__ == "__main__":
    main()
