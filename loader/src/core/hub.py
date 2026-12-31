"""The hub calls this loader needs."""

import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

import httpx


class Hub:
    def __init__(self, url: str, token: str, transport: httpx.BaseTransport | None = None):
        self.http = httpx.Client(
            base_url=url.rstrip("/"),
            headers={"Authorization": f"Bearer {token}"},
            timeout=60,
            transport=transport or httpx.HTTPTransport(retries=2),
        )

    def _send(self, method: str, path: str, **kwargs) -> httpx.Response:
        # Every request here is a read or a repeatable upsert, so a retry is safe.
        for attempt in range(6):
            response = self.http.request(method, path, **kwargs)
            if response.status_code not in {429, 500, 502, 503, 504} or attempt == 5:
                break
            print(f"{path} answered {response.status_code}, trying again", flush=True)
            time.sleep(2**attempt)
        response.raise_for_status()
        return response

    def files(self, prefix: str) -> list[str]:
        keys, cursor = [], None
        while True:
            params = {"prefix": prefix} | ({"cursor": cursor} if cursor else {})
            page = self._send("GET", "/v1/files", params=params).json()
            keys += [o["key"] for o in page["objects"]]
            cursor = page.get("cursor")
            if not cursor:
                return keys

    def download(self, key: str, path: Path) -> None:
        path.write_bytes(self._send("GET", f"/v1/files/{quote(key)}").content)

    def rows(self, table: str, columns: list[str], since: tuple[str, str] | None = None) -> list:
        """Every row, or the rows whose column is at least a value: ("date", "2026-01-01")."""
        body = {"table": table, "columns": columns, "limit": 200}
        wanted = [{"column": since[0], "op": "gte", "value": since[1]}] if since else []
        if wanted:
            body["filter"] = wanted[0]
        out, resumes, start = {}, 0, time.monotonic()
        while True:
            try:
                page = self._send("POST", "/v1/rows/query", json=body).json()
            except httpx.HTTPStatusError as error:
                # The catalog changed, which cancels the cursor. Pages come in id order: go on
                # from the last row.
                if error.response.status_code != 409 or resumes == 20:
                    raise
                resumes += 1
                print(f"{table}: read cancelled after {len(out)} rows, going on", flush=True)
                body.pop("cursor", None)
                if out:
                    last = {"column": "id", "op": "gte", "value": next(reversed(out))}
                    body["filter"] = {"and": [*wanted, last]}
                time.sleep(1)
                continue
            out |= {r["id"]: r for r in page["rows"]}
            if not page.get("next_cursor"):
                print(
                    f"{table}: read {len(out)} rows in {time.monotonic() - start:.0f} s", flush=True
                )
                return list(out.values())
            body["cursor"] = page["next_cursor"]

    def upsert(self, table: str, rows: list[dict], size: int = 100) -> None:
        todo, start = list(rows), time.monotonic()
        while todo:
            now = datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
            batch = [{**r, "updated_at": now} for r in todo[:size]]
            body = {"table": table, "columns": sorted(batch[0]), "rows": batch}
            rejected = self._send("POST", "/v1/rows/push", json=body).json()["rejected"]
            # A batch over the hub's write budget is retryable; the hub hides the rule from this token.
            late = {r["id"] for r in rejected if r.get("retryable")}
            if len(late) < len(rejected) or (late and size == 1):
                raise RuntimeError(f"hub rejected {len(rejected)} rows of {table}: {rejected[:3]}")
            todo = [r for r in todo[:size] if r["id"] in late] + todo[size:]
            if late:
                size //= 2
        if rows:
            took = time.monotonic() - start
            print(f"{table}: wrote {len(rows)} rows in {took:.0f} s, {size} at a time", flush=True)
