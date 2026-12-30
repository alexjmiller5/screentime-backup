"""Decode one Screen Time snapshot file. Three stores measure the same minutes:

- biome-streams.tar.gz: focus events of the devices that share with this Mac
- knowledgeC.db.gz: this Mac's own app sessions
- device-activity.tar.gz: Apple's hourly and daily totals per device, with websites
"""

import gzip
import plistlib
import re
import shutil
import sqlite3
import struct
import tarfile
import tempfile
from collections import defaultdict
from pathlib import Path

from ccl_segb import read_segb_file

COCOA = 978307200
FOCUS_FILE = re.compile(r"^App\.InFocus/remote/([0-9A-Fa-f-]{36})/[^/]+$")
SEGMENT_FILE = re.compile(
    r"^com\.apple\.DeviceActivity/Cloud/[^/]+/([0-9A-Fa-f-]{36})"
    r"/(Daily|Hourly)/ActivitySegments/([0-9.]+)\.plist$"
)


def _fields(data: bytes) -> dict[int, int | bytes]:
    """Top-level fields of one protobuf message."""
    out, i = {}, 0

    def varint() -> int:
        nonlocal i
        value = shift = 0
        while True:
            byte = data[i]
            i += 1
            value |= (byte & 0x7F) << shift
            if not byte & 0x80:
                return value
            shift += 7

    while i < len(data):
        tag = varint()
        number, wire = tag >> 3, tag & 7
        if wire == 0:
            out[number] = varint()
            continue
        if wire not in (1, 2, 5) or not number:
            raise ValueError("not a focus record")
        size = {1: 8, 5: 4}.get(wire) or varint()
        if i + size > len(data):
            raise ValueError("truncated record")
        out[number] = data[i : i + size]
        i += size
    return out


def focus_event(data: bytes) -> tuple[float, str, bool] | None:
    """(unix time, bundle id, gained focus); fields 4, 6 and 3 of the record."""
    try:
        fields = _fields(data)
    except (ValueError, IndexError):
        return None
    gained, at, bundle = fields.get(3), fields.get(4), fields.get(6)
    if not isinstance(gained, int) or not isinstance(bundle, bytes):
        return None
    if not isinstance(at, bytes) or len(at) != 8:
        return None
    # Milliseconds, so the same event in two snapshots compares equal.
    return round(struct.unpack("<d", at)[0] + COCOA, 3), bundle.decode(), gained == 1


def focus_events(path: Path) -> dict[str, set]:
    out = defaultdict(set)
    with tarfile.open(path) as tar, tempfile.TemporaryDirectory() as tmp:
        for member in tar:
            match = FOCUS_FILE.match(member.name)
            if not match or not member.isfile() or Path(member.name).name.startswith("._"):
                continue
            file = Path(tmp) / "segment"
            file.write_bytes(tar.extractfile(member).read())
            for record in read_segb_file(str(file)):
                if record.data and (event := focus_event(record.data)):
                    out[match[1].upper()].add(event)
    return out


def app_sessions(path: Path) -> set:
    """{(bundle id, start, end)} from knowledgeC, in unix time."""
    with tempfile.TemporaryDirectory() as tmp:
        plain = Path(tmp) / "knowledge.db"
        with gzip.open(path) as src, plain.open("wb") as dst:
            shutil.copyfileobj(src, dst)
        db = sqlite3.connect(plain)
        try:
            found = db.execute(
                "SELECT ZVALUESTRING, ZSTARTDATE, ZENDDATE FROM ZOBJECT "
                "WHERE ZSTREAMNAME = '/app/usage' AND ZVALUESTRING IS NOT NULL "
                "AND ZENDDATE > ZSTARTDATE"
            )
            return {(app, round(a + COCOA, 3), round(b + COCOA, 3)) for app, a, b in found}
        finally:
            db.close()


def segments(path: Path) -> dict[tuple[str, float, bool], dict[tuple[str, str], float]]:
    """{(device, start, hourly): {(kind, app or website): seconds}}"""
    out = {}
    with tarfile.open(path) as tar:
        for member in tar:
            match = SEGMENT_FILE.match(member.name)
            if not match:
                continue
            value = plistlib.loads(tar.extractfile(member).read())["value"]
            used = defaultdict(float)
            for category in value["categoryActivities"]:
                for web in category.get("webDomainActivities", []):
                    if "domain" in web:
                        used["website", web["domain"]] += web["totalActivityDuration"]
                for app in category.get("applicationActivities", []):
                    if "bundleIdentifier" in app:
                        used["app", app["bundleIdentifier"]] += app["totalActivityDuration"]
            out[match[1].upper(), float(match[3]) + COCOA, match[2] == "Hourly"] = dict(used)
    return out
