"""Turn decoded measurements into rows of the two usage tables."""

import hashlib
import re
from collections import defaultdict
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from core.names import app_name

HOUR = 3600
DAY = 24 * HOUR
MAX_SESSION = 4 * HOUR  # a longer one means the "lost focus" event is missing
# The lock screen and home screen hold focus while nobody uses the device.
SHELL = re.compile(
    r"^com\.apple\.(loginwindow|springboard|control-center|coversheet"
    r"|notificationcenter|usernotificationcenter)",
    re.IGNORECASE,
)
# Best first: Apple's own totals match the Settings pane; the others fill its gaps.
SOURCES = ["screen_time", "focus_events", "knowledge"]


def iso(unix: float) -> str:
    return (
        datetime.fromtimestamp(unix, UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    )


def row_id(*parts) -> str:
    return hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:32]


def sessions(events: set) -> list[tuple[str, float, float, bool]]:
    """[(app, start, end, estimated)] from (time, app, gained focus) events."""
    opened, out = {}, []
    for at, app, gained in sorted(events):
        start = opened.get(app)
        if start is not None and at > start:
            # Gaining focus twice in a row: the end in between was never recorded.
            out.append(
                (app, start, min(at, start + MAX_SESSION), gained or at > start + MAX_SESSION)
            )
            del opened[app]
        if gained:
            opened[app] = at
    return [s for s in out if not SHELL.match(s[0])]


def by_hour(spans, zone: ZoneInfo) -> dict[tuple[str, int, str], float]:
    """{(local date, hour, app): seconds}"""
    out = defaultdict(float)
    for app, start, end in spans:
        while start < end:
            stop = min(end, (start // HOUR + 1) * HOUR)
            local = datetime.fromtimestamp(start, zone)
            out[local.date().isoformat(), local.hour, app] += stop - start
            start = stop
    return out


def segment_hours(segments: dict, zone: ZoneInfo) -> dict[str, dict]:
    """{device: {(date, hour or None, kind, app): seconds}}. What a day's file holds beyond
    its hourly files becomes a row without an hour."""
    out = defaultdict(lambda: defaultdict(float))
    hours = defaultdict(dict)
    for (device, start, hourly), used in segments.items():
        if hourly:
            hours[device][start] = used
            local = datetime.fromtimestamp(start, zone)
            for (kind, app), seconds in used.items():
                out[device][local.date().isoformat(), local.hour, kind, app] += seconds
    rest = defaultdict(list)
    for (device, start, hourly), used in segments.items():
        if hourly:
            continue
        covered = defaultdict(float)
        # Compare by time, not by date: abroad, Apple's day starts at another hour than ours.
        for at in range(int(start), int(start) + DAY, HOUR):
            for key, seconds in hours[device].get(float(at), {}).items():
                covered[key] += seconds
        left = {k: s - covered[k] for k, s in used.items() if s - covered[k] >= 1}
        rest[device].append((sum(left.values()), start, left))
    for device, found in rest.items():
        taken = []
        # After a trip Apple holds the same day once per time zone. Of days that overlap,
        # only the one with the most time outside the hourly files counts.
        for _, start, left in sorted(found, key=lambda f: (-f[0], f[1])):
            if any(abs(start - other) < DAY - HOUR for other in taken):  # a DST day has 23 hours
                continue
            taken.append(start)
            noon = datetime.fromtimestamp(start + DAY // 2, zone).date().isoformat()
            for (kind, app), seconds in left.items():
                out[device][noon, None, kind, app] += seconds
    return out


BROWSERS = {
    "com.google.chrome",
    "com.google.chrome.ios",
    "com.apple.safari",
    "com.apple.mobilesafari",
    "org.mozilla.firefox",
}


def usage(found: dict, zone: ZoneInfo) -> dict[str, dict]:
    """{row id: row} for every source; `apple_id` is the device as that source names it."""
    out = {}

    def add(source, apple_id, date, hour, kind, app, seconds):
        minutes = round(seconds / 60, 2)
        if minutes <= 0 or (kind == "app" and SHELL.match(app)):
            return
        out[row_id(source, apple_id, date, hour, kind, app)] = {
            "date": date,
            "hour": hour,
            "apple_id": apple_id,
            "kind": kind,
            "app": app_name(app) if kind == "app" else app,
            "app_id": app,
            "minutes": minutes,
            "source": source,
        }

    for apple_id, events in found["focus"].items():
        spans = [(app, a, b) for app, a, b, _ in sessions(events)]
        for (date, hour, app), seconds in by_hour(spans, zone).items():
            add("focus_events", apple_id, date, hour, "app", app, seconds)
    for apple_id, spans in found["knowledge"].items():
        for (date, hour, app), seconds in by_hour(spans, zone).items():
            add("knowledge", apple_id, date, hour, "app", app, seconds)
    for apple_id, used in segment_hours(found["segments"], zone).items():
        for (date, hour, kind, app), seconds in used.items():
            add("screen_time", apple_id, date, hour, kind, app, seconds)
    return out


def session_rows(found: dict) -> dict[str, dict]:
    out = {}
    for apple_id, events in found["focus"].items():
        for app, start, end, estimated in sessions(events):
            out[row_id(apple_id, app, iso(start))] = {
                "started_at": iso(start),
                "ended_at": iso(end),
                "minutes": round((end - start) / 60, 2),
                "apple_id": apple_id,
                "app": app_name(app),
                "app_id": app,
                "is_estimated": int(estimated),
            }
    return out


def count(rows: dict[str, dict]) -> None:
    """Set the minutes to add up. The sources measure the same minutes, so for each device
    and day only the best source with app data counts. Only Apple reports websites; their
    time is inside a browser's, so the browsers of that day count that much less."""
    best = {}
    for r in rows.values():
        if r["kind"] == "app":
            key, rank = (r["device_id"], r["date"]), SOURCES.index(r["source"])
            best[key] = min(rank, best.get(key, rank))
    web, browser = defaultdict(float), defaultdict(float)
    for r in rows.values():
        key = r["device_id"], r["date"]
        counted = r["kind"] == "website" or SOURCES.index(r["source"]) == best[key]
        r["counted_minutes"] = r["minutes"] if counted else 0
        if r["kind"] == "website":
            web[key] += r["minutes"]
        elif counted and r["app_id"].lower() in BROWSERS:
            browser[key] += r["minutes"]
    for r in rows.values():
        key = r["device_id"], r["date"]
        if r["counted_minutes"] and r["app_id"].lower() in BROWSERS:
            left = max(0, 1 - web[key] / browser[key])
            r["counted_minutes"] = round(r["minutes"] * left, 2)
