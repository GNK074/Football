import json
import os
import time
from datetime import datetime, timezone
from threading import Lock
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from dotenv import load_dotenv

load_dotenv()


class FeedUnavailable(RuntimeError):
    pass


class FootballData:
    name = "football-data.org"

    def __init__(self):
        self.cache = {}
        self.lock = Lock()
        self.next_request = 0.0

    def get(self, path, *, ttl=60, **filters):
        token = os.getenv("FOOTBALL_DATA_TOKEN")
        if not token:
            raise FeedUnavailable("Football data credentials are missing.")
        url = "https://api.football-data.org/v4/" + path + "?" + urlencode(filters)
        with self.lock:
            cached = self.cache.get(url)
            if cached and time.monotonic() - cached[0] < ttl:
                return cached[1:]
            time.sleep(max(0, self.next_request - time.monotonic()))
            self.next_request = time.monotonic() + 6.2
            try:
                with urlopen(Request(url, headers={"X-Auth-Token": token}), timeout=12) as response:
                    data = json.load(response)
            except HTTPError as error:
                if error.code == 429:
                    retry = error.headers.get("Retry-After", "60")
                    self.next_request = time.monotonic() + (min(int(retry), 60) if retry.isdigit() else 60)
                raise FeedUnavailable(f"Football data provider returned HTTP {error.code}.") from None
            except (URLError, TimeoutError, ValueError):
                raise FeedUnavailable("Football data provider is unavailable.") from None
            if len(self.cache) >= 128:
                self.cache.pop(next(iter(self.cache)))
            result = data, datetime.now(timezone.utc)
            self.cache[url] = (time.monotonic(), *result)
            return result


def timestamp(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def goals(match):
    score = match.get("score") or {}
    full = score.get("fullTime") or {}
    home, away = full.get("home"), full.get("away")
    if all(type(value) is int and value >= 0 for value in (home, away)):
        return home, away
    return None


def completed(match, cutoff):
    return (
        match["status"] == "FINISHED"
        and goals(match) is not None
        and timestamp(match["utcDate"]).timestamp() + 4 * 3600 <= cutoff.timestamp()
    )
