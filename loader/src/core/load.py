"""Load Screen Time snapshots from the archive into the usage tables."""

import json
import os
import re
import tempfile
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from core import parse, rows
from core.hub import Hub

USAGE, SESSIONS, DEVICES = "screen_time", "screen_time_sessions", "screen_time_devices"
USAGE_COLUMNS = [
    "id", "date", "hour", "device_id", "kind", "app", "app_id", "minutes", "counted_minutes", "source",
]  # fmt: skip
SESSION_COLUMNS = [
    "id", "started_at", "ended_at", "minutes", "device_id", "app", "app_id", "is_estimated",
]  # fmt: skip
HASHED = re.compile(r"^[0-9a-f]{64}-")  # the older archive puts a checksum before the name


def snapshots(keys: list[str], prefix: str) -> list[tuple[str, str, str]]:
    """[(folder, file name, key)], oldest folder first."""
    out = []
    for key in keys:
        folder, _, name = key.removeprefix(prefix).partition("/")
        if name and re.match(r"\d{4}-\d{2}-\d{2}", folder):
            out.append((folder, HASHED.sub("", name), key))
    return sorted(out)


def knowledge_device(folder: str) -> str:
    """knowledgeC never names its Mac; the snapshot folder's suffix does."""
    return "knowledge" + folder[10:]


def collect(hub: Hub, files: list[tuple[str, str, str]]) -> dict:
    found = {"focus": defaultdict(set), "knowledge": defaultdict(set), "segments": {}}

    def read(file):
        folder, name, key = file
        kinds = {
            "biome-streams.tar.gz": parse.focus_events,
            "knowledgeC.db.gz": parse.app_sessions,
            "device-activity.tar.gz": parse.segments,
        }
        # A second snapshot on one day carries a checksum after the name.
        kind = next((k for k in kinds if name.startswith(k)), None)
        if not kind:
            return folder, None, None
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "file"
            hub.download(key, path)
            return folder, kind, kinds[kind](path)

    with ThreadPoolExecutor(4) as pool:
        # map keeps the order, so a later copy of an Apple segment replaces an earlier one.
        for folder, kind, data in pool.map(read, files):
            if kind == "biome-streams.tar.gz":
                for device, events in data.items():
                    found["focus"][device] |= events
            elif kind == "knowledgeC.db.gz":
                found["knowledge"][knowledge_device(folder)] |= data
            elif kind:
                found["segments"] |= data
    return found


def link_devices(hub: Hub, *tables: dict[str, dict]) -> int:
    """Replace each Apple id with our device; an unknown one becomes a new device."""
    known = {}
    for d in hub.rows(DEVICES, ["id", "apple_ids", "deleted_at"]):
        if not d["deleted_at"]:
            known |= dict.fromkeys(json.loads(d["apple_ids"] or "[]"), d["id"])
    new = {r["apple_id"] for t in tables for r in t.values()} - known.keys()
    hub.upsert(
        DEVICES,
        [
            {"id": rows.row_id(a), "name": f"New device {a[:8]}", "apple_ids": json.dumps([a])}
            for a in sorted(new)
        ],
    )
    known |= {a: rows.row_id(a) for a in new}
    for table in tables:
        for r in table.values():
            r["device_id"] = known[r["apple_id"]]
    return len(new)


def whole_days(usage: dict, sessions: dict, zone: ZoneInfo) -> str | None:
    """Drop what falls on the first day each source covers: these snapshots may hold only
    part of it, and the full day is already stored. Returns the first day left."""
    first = {}
    for r in usage.values():
        key = r["source"], r["apple_id"]
        first[key] = min(r["date"], first.get(key, r["date"]))
    for i in [i for i, r in usage.items() if r["date"] == first[r["source"], r["apple_id"]]]:
        del usage[i]

    def day(r):
        at = datetime.fromisoformat(r["started_at"])
        return at.astimezone(zone).date().isoformat()

    for i in [i for i, r in sessions.items() if day(r) <= first["focus_events", r["apple_id"]]]:
        del sessions[i]
    return min((r["date"] for r in usage.values()), default=None)


def changed(new: dict[str, dict], stored: dict[str, dict], columns: list[str]) -> list[dict]:
    out = []
    for i, r in new.items():
        row = {"id": i} | {c: r[c] for c in columns if c != "id"}
        old = stored.get(i)
        # A deleted row stays deleted: a snapshot must not bring it back.
        if old is None or (not old["deleted_at"] and any(old[c] != row[c] for c in columns)):
            out.append(row)
    return out


def run(hub: Hub, prefix: str, days: int | None = 21, today: date | None = None) -> dict:
    """Load the snapshots of the last `days` days, or every one (None)."""
    zone = ZoneInfo(os.environ.get("TIME_ZONE", "America/New_York"))
    files = snapshots(hub.files(prefix), prefix)
    if days is not None:
        since = ((today or datetime.now(UTC).date()) - timedelta(days=days)).isoformat()
        files = [f for f in files if f[0][:10] >= since]
    if not files:
        raise RuntimeError("no snapshot to load")
    start = time.monotonic()
    found = collect(hub, files)
    print(f"parsed {len(files)} files in {time.monotonic() - start:.0f} s", flush=True)
    usage, sessions = rows.usage(found, zone), rows.session_rows(found)
    if not usage:
        raise RuntimeError("the snapshots hold no usage")
    first = "" if days is None else whole_days(usage, sessions, zone)
    new_devices = link_devices(hub, usage, sessions)

    # Without a filter the hub walks the ids; with one it sorts every match again for each page.
    since = ("date", first) if first else None
    stored = {r["id"]: r for r in hub.rows(USAGE, [*USAGE_COLUMNS, "deleted_at"], since)}
    # A no-hour row holds what the hourly files lacked; once they catch up it would count twice.
    covered = {(r["device_id"], r["date"]) for r in usage.values() if r["source"] == "screen_time"}
    now = datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    outdated = [
        {"id": i, "deleted_at": now}
        for i, r in stored.items()
        if r["hour"] is None
        and not r["deleted_at"]
        and i not in usage
        and (r["device_id"], r["date"]) in covered
    ]
    for r in outdated:
        stored[r["id"]]["deleted_at"] = now
    # Rows from older snapshots take part in the choice of the best source too.
    merged = {i: dict(r) for i, r in stored.items() if not r["deleted_at"]} | usage
    rows.count(merged)
    use = changed(merged, stored, USAGE_COLUMNS)
    for batch in (use, outdated):
        hub.upsert(USAGE, batch)

    start = min((r["started_at"] for r in sessions.values()), default=None)
    old = {
        r["id"]: r
        for r in (
            hub.rows(
                SESSIONS,
                [*SESSION_COLUMNS, "deleted_at"],
                None if days is None else ("started_at", start),
            )
            if start
            else []
        )
    }
    ses = changed(sessions, old, SESSION_COLUMNS)
    hub.upsert(SESSIONS, ses)
    return {
        "files": len(files),
        "usage": len(usage),
        "usage_written": len(use),
        "sessions": len(sessions),
        "sessions_written": len(ses),
        "new_devices": new_devices,
    }
