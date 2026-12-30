import io
import json
import plistlib
import tarfile
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from core import load, parse

NY = ZoneInfo("America/New_York")
DEVICE = "11111111-2222-3333-4444-555555555555"
PREFIX = "raw/screen-time/"


def activity(days):
    """device-activity.tar.gz with {local start: (hourly, minutes)}."""
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as tar:
        for start, (hourly, minutes) in days.items():
            apps = [{"bundleIdentifier": "a.b.game", "totalActivityDuration": minutes * 60.0}]
            sites = [{"domain": "example.com", "totalActivityDuration": 60.0}]
            body = {
                "value": {
                    "categoryActivities": [
                        {
                            "applicationActivities": apps,
                            "webDomainActivities": sites if hourly else [],
                        }
                    ]
                }
            }
            data = plistlib.dumps(body, fmt=plistlib.FMT_BINARY)
            unix = datetime.fromisoformat(start).replace(tzinfo=NY).timestamp()
            info = tarfile.TarInfo(
                f"com.apple.DeviceActivity/Cloud/u/{DEVICE}/{'Hourly' if hourly else 'Daily'}"
                f"/ActivitySegments/{unix - parse.COCOA}.plist"
            )
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return out.getvalue()


class FakeHub:
    def __init__(self, files):
        self.data = {PREFIX + k: v for k, v in files.items()}
        self.tables = {load.USAGE: {}, load.SESSIONS: {}, load.DEVICES: {}}
        self.writes = 0

    def files(self, prefix):
        return list(self.data)

    def download(self, key, path):
        path.write_bytes(self.data[key])

    def rows(self, table, columns, since=None):
        found = [{c: r.get(c) for c in columns} for r in self.tables[table].values()]
        return [r for r in found if not since or (r[since[0]] or "") >= since[1]]

    def upsert(self, table, rows, size=100):
        assert len({frozenset(r) for r in rows}) <= 1, "one push has one set of columns"
        self.writes += len(rows)
        for r in rows:
            self.tables[table].setdefault(r["id"], {}).update(r)


def total(hub):
    live = [r for r in hub.tables[load.USAGE].values() if not r.get("deleted_at")]
    return sum(r["counted_minutes"] for r in live if r["kind"] == "app")


def test_later_snapshots_replace_partial_days_without_counting_twice():
    hub = FakeHub(
        {
            "2026-12-06-macbook/device-activity.tar.gz": activity(
                {"2026-12-05T00:00:00": (False, 10), "2026-12-06T00:00:00": (False, 50)}
            )
        }
    )
    first = load.run(hub, PREFIX, days=None)
    assert (first["new_devices"], total(hub)) == (1, 60)
    # The hourly file of the 6th arrives a week later; the first covered day is left alone.
    hub.data[PREFIX + "2026-12-13-macbook/device-activity.tar.gz"] = activity(
        {
            "2026-12-05T00:00:00": (False, 1),
            "2026-12-06T00:00:00": (False, 80),
            "2026-12-06T09:00:00": (True, 80),
        }
    )
    load.run(hub, PREFIX, today=date(2026, 12, 13))
    assert total(hub) == 10 + 80
    before = hub.writes
    again = load.run(hub, PREFIX, today=date(2026, 12, 13))
    assert (again["usage_written"], hub.writes) == (0, before)


def test_known_devices_and_deleted_rows_are_kept():
    hub = FakeHub(
        {"2026-12-06/device-activity.tar.gz": activity({"2026-12-06T09:00:00": (True, 5)})}
    )
    hub.tables[load.DEVICES]["phone"] = {"id": "phone", "apple_ids": json.dumps([DEVICE])}
    load.run(hub, PREFIX, days=None)
    rows = hub.tables[load.USAGE]
    assert {(r["device_id"], r["kind"], r["app"]) for r in rows.values()} == {
        ("phone", "app", "Game"),
        ("phone", "website", "example.com"),
    }
    gone = next(i for i, r in rows.items() if r["kind"] == "app")
    rows[gone] |= {"deleted_at": "2026-12-07T00:00:00.000Z", "minutes": 1}
    load.run(hub, PREFIX, days=None)
    assert rows[gone]["deleted_at"] and rows[gone]["minutes"] == 1


def test_file_names_and_missing_snapshots():
    keys = [PREFIX + "2026-12-06/" + "a" * 64 + "-knowledgeC.db.gz", PREFIX + "notes/x"]
    assert load.snapshots(keys, PREFIX) == [("2026-12-06", "knowledgeC.db.gz", keys[0])]
    assert load.knowledge_device("2026-12-06-macbook") == "knowledge-macbook"
    with pytest.raises(RuntimeError, match="no snapshot"):
        load.run(FakeHub({}), PREFIX)
