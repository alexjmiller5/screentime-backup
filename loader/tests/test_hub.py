import json

import httpx
import pytest

from core.hub import Hub


def test_a_batch_over_the_write_budget_goes_out_again_in_smaller_parts():
    sent = []

    def answer(request):
        rows = json.loads(request.content)["rows"]
        over = len(rows) > 3
        if not over:
            sent.extend(r["id"] for r in rows)
        rule = [{"id": r["id"], "rule": "write-budget"} for r in rows] if over else []
        return httpx.Response(200, json={"rejected": rule})

    hub = Hub("https://hub.test", "t", httpx.MockTransport(answer))
    hub.upsert("things", [{"id": str(i)} for i in range(25)], 10)
    assert sorted(sent, key=int) == [str(i) for i in range(25)]


def test_any_other_rejection_fails():
    answer = httpx.MockTransport(
        lambda _: httpx.Response(200, json={"rejected": [{"id": "1", "rule": "type"}]})
    )
    with pytest.raises(RuntimeError):
        Hub("https://hub.test", "t", answer).upsert("things", [{"id": "1"}])


def test_a_read_starts_again_when_the_table_changes():
    answers = iter(
        [
            httpx.Response(200, json={"rows": [{"id": "1"}], "next_cursor": "c"}),
            httpx.Response(409, json={"error": "query_changed"}),
            httpx.Response(200, json={"rows": [{"id": "1"}], "next_cursor": "d"}),
            httpx.Response(200, json={"rows": [{"id": "2"}], "next_cursor": None}),
        ]
    )
    hub = Hub("https://hub.test", "t", httpx.MockTransport(lambda _: next(answers)))
    assert hub.rows("things", ["id"]) == [{"id": "1"}, {"id": "2"}]
