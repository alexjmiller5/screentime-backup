import struct
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from core import parse, rows

NY = ZoneInfo("America/New_York")


def at(text):
    return datetime.fromisoformat(text).replace(tzinfo=NY).timestamp()


def seg(start, minutes, hourly=False, app="a.b.game", device="D"):
    return {(device, at(start), hourly): {("app", app): minutes * 60}}


def test_focus_record():
    data = b"\x18\x01\x21" + struct.pack("<d", 100.5) + b"\x32\x05a.b.c"
    assert parse.focus_event(data) == (parse.COCOA + 100.5, "a.b.c", True)
    assert parse.focus_event(data[:-2]) is None
    assert parse.focus_event(b"\xff") is None


def test_sessions_pair_events_and_mark_guessed_ends():
    events = {
        (0, "a", True),
        (60, "a", False),
        (100, "a", True),
        (160, "a", True),
        (170, "a", False),
    }
    assert rows.sessions(events) == [
        ("a", 0, 60, False),
        ("a", 100, 160, True),
        ("a", 160, 170, False),
    ]
    assert rows.sessions({(0, "a", True), (99999, "a", False)}) == [("a", 0, 4 * 3600, True)]
    assert (
        rows.sessions({(0, "com.apple.springboard.x", True), (9, "com.apple.springboard.x", False)})
        == []
    )


def test_hours_split_at_local_midnight_and_survive_the_clock_change():
    got = rows.by_hour([("a", at("2026-11-01T23:30:00"), at("2026-11-02T00:15:00"))], NY)
    assert got == {("2026-11-01", 23, "a"): 1800, ("2026-11-02", 0, "a"): 900}
    # 1:00 happens twice on this day: both hours land in hour 1.
    start = at("2026-11-01T01:00:00")
    assert rows.by_hour([("a", start, start + 7200)], NY) == {("2026-11-01", 1, "a"): 7200}


def test_a_day_adds_only_what_its_hours_lack():
    found = seg("2026-12-01T00:00:00", 50) | seg("2026-12-01T09:00:00", 30, hourly=True)
    assert rows.segment_hours(found, NY)["D"] == {
        ("2026-12-01", 9, "app", "a.b.game"): 1800,
        ("2026-12-01", None, "app", "a.b.game"): 1200,
    }


def test_the_same_day_kept_for_two_time_zones_counts_once():
    found = seg("2026-09-08T00:00:00", 50) | seg("2026-09-07T18:00:00", 40)
    assert rows.segment_hours(found, NY)["D"] == {("2026-09-08", None, "app", "a.b.game"): 3000}
    # Two days in a row do not overlap, also when the clock change makes one 23 hours long.
    found = seg("2026-03-08T00:00:00", 50) | seg("2026-03-09T00:00:00", 40)
    assert sum(rows.segment_hours(found, NY)["D"].values()) == 5400


def test_only_the_best_source_counts_and_website_time_leaves_the_browser():
    def row(source, minutes, kind="app", app="a.b.game", date="2026-12-01"):
        r = {"source": source, "kind": kind, "device_id": "mac", "date": date}
        return r | {"app_id": app, "minutes": minutes}

    table = {
        "game": row("screen_time", 10),
        "chrome": row("screen_time", 30, app="com.google.Chrome"),
        "safari": row("screen_time", 10, app="com.apple.Safari"),
        "web": row("screen_time", 20, "website", "a.example"),
        "focus": row("focus_events", 10),
        "own": row("knowledge", 10),
        "other day": row("knowledge", 5, app="com.google.Chrome", date="2026-12-02"),
        "only web": row("screen_time", 9, "website", "a.example", date="2026-12-02"),
    }
    rows.count(table)
    assert {k: r["counted_minutes"] for k, r in table.items()} == {
        "game": 10, "chrome": 15, "safari": 5, "web": 20,
        "focus": 0, "own": 0, "other day": 0, "only web": 9,
    }  # fmt: skip


@pytest.mark.parametrize(
    ("bundle", "name"),
    [
        ("com.google.ios.youtube", "YouTube"),
        ("com.acme.game", "Game"),
        ("com.google.Chrome.app.zz", "Chrome App"),
    ],
)
def test_names(bundle, name):
    assert rows.app_name(bundle) == name


def test_a_generic_ending_never_names_an_app():
    assert rows.app_name("com.airbnb.app") == "Airbnb"
    assert rows.app_name("com.example.beta.ios") == "Example"
    assert rows.app_name("com.app") == "App"
    assert rows.app_name("notion.id") == "Notion"
    assert rows.app_name("Other") == "Other"
