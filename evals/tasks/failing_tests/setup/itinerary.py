"""Tiny helpers for a travel-plan app."""
from datetime import datetime, timedelta


def parse_hhmm(s: str) -> datetime:
    return datetime.strptime(s, "%H:%M")


def schedule(start: str, stops: list[tuple[str, int]], travel_min: int = 15) -> list[tuple[str, str, str]]:
    """Return (name, arrive, leave) for each stop.

    stops: list of (name, minutes_to_stay). travel_min minutes between consecutive stops.
    """
    t = parse_hhmm(start)
    out = []
    for i, (name, stay) in enumerate(stops):
        if i > 0:
            t += timedelta(minutes=travel_min)
        arrive = t
        t = t + timedelta(minutes=stay)
        out.append((name, arrive.strftime("%H:%M"), arrive.strftime("%H:%M")))
    return out


def total_minutes(stops: list[tuple[str, int]], travel_min: int = 15) -> int:
    return sum(s for _, s in stops) + travel_min * len(stops)
