"""HTTP tests for branch `next` (docs/CONTRACT.md section 8): the visitor's address hint and the estimate hook.
The lanes behind the pipeline are fakes from tests/test_pipeline_lane.py; no network, no model calls."""
import logging
import sqlite3
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app  # noqa: E402,F401
from app import main, pipeline, store  # noqa: E402
from app.handoff import routes as handoff  # noqa: E402
from tests.test_api_lane import client, fakes, finished, photo, upload  # noqa: E402,F401
from tests.test_pipeline_lane import UPID  # noqa: E402
from tests.test_pipeline_next import DONE, Estimator, called, estimated  # noqa: E402

LAPTOP, PHONE = "203.0.113.7", "198.51.100.9"


def search(client, headers=None, note=""):
    r = client.post("/api/search", files={"image": ("p.jpg", photo(), "image/jpeg")}, data={"note": note},
                    headers=headers or {})
    assert r.status_code == 202
    return r.json()["run_id"]


@pytest.mark.parametrize("headers,expected", [
    ({"cf-connecting-ip": LAPTOP}, LAPTOP),
    ({"x-forwarded-for": f"{PHONE}, 10.0.0.1, 172.16.0.9"}, PHONE),
    ({"cf-connecting-ip": LAPTOP, "x-forwarded-for": PHONE}, LAPTOP),
    ({"cf-connecting-ip": "not an address", "x-forwarded-for": PHONE}, PHONE),
    ({"x-forwarded-for": "2001:db8::1"}, "2001:db8::1"),
    ({"x-forwarded-for": "unknown"}, None),
    ({"x-forwarded-for": f"{PHONE}:4711"}, None),
    ({"x-real-ip": LAPTOP, "forwarded": f"for={LAPTOP}"}, None),
    ({}, None),
])
def test_search_hands_the_first_forwarded_address_to_the_estimate(client, fakes, headers, expected):
    fakes.estimate = Estimator()
    run_id = search(client, headers)
    assert finished(client, run_id)["state"] == "complete"
    assert estimated(run_id) == DONE and called(fakes.estimate)[1] == expected


def test_estimate_shows_as_running_then_done_over_http(client, fakes):
    fakes.estimate = Estimator(hold=True)
    run_id = search(client, {"cf-connecting-ip": LAPTOP})
    doc = finished(client, run_id)
    assert doc["state"] == "complete" and doc["result"]["estimate"] == {"status": "running", "estimate": True}
    assert doc["result"]["price_cents"] == 1234
    fakes.estimate.gate.set()
    estimated(run_id)
    later = client.get(f"/api/search/{run_id}").json()
    assert later["result"]["estimate"] == DONE and later["elapsed_ms"] == doc["elapsed_ms"]
    assert later["revision"] == doc["revision"] and later["state"] == "complete"


def test_visitor_address_is_never_stored_or_served(client, fakes):
    fakes.estimate = Estimator()
    run_id = search(client, {"cf-connecting-ip": LAPTOP, "x-forwarded-for": PHONE})
    finished(client, run_id)
    estimated(run_id)
    with sqlite3.connect(store.DB_PATH) as conn:
        stored = conn.execute("SELECT session || doc FROM runs WHERE run_id=?", (run_id,)).fetchone()[0]
    served = client.get(f"/api/search/{run_id}").text + client.get(f"/api/search/{run_id}/proof").text
    for address in (LAPTOP, PHONE):
        assert address not in stored and address not in served
    assert pipeline._run_hints.peek(run_id) is None


def test_no_estimate_lane_means_no_estimate_key_over_http(client):
    run_id = search(client, {"cf-connecting-ip": LAPTOP})
    doc = finished(client, run_id)
    assert doc["state"] == "complete" and "estimate" not in doc["result"]
    assert pipeline._run_hints.peek(run_id) is None


def test_hint_survives_the_question_and_is_used_after_the_answer(client, fakes):
    fakes.estimate = Estimator()
    fakes.nothing_printed()
    run_id = search(client, {"cf-connecting-ip": LAPTOP})
    doc = finished(client, run_id)
    assert doc["state"] == "needs_detail" and "estimate" not in doc["result"] and fakes.estimate.calls == []
    r = client.post(f"/api/search/{run_id}/answer",
                    json={"revision": doc["revision"], "question_id": doc["question"]["question_id"], "choice": UPID})
    assert r.status_code == 202
    assert finished(client, run_id, revision=2)["state"] == "complete"
    assert estimated(run_id) == DONE and called(fakes.estimate)[1] == LAPTOP


def handoff_run(laptop_headers, phone_headers):
    """The real hand-off routes: the laptop makes a code, the phone sends the photo, the laptop owns the run."""
    handoff._tokens.clear()
    laptop, phone = TestClient(main.app), TestClient(main.app)
    made = laptop.post("/api/handoff", headers=laptop_headers)
    assert made.status_code == 200
    token = made.json()["token"]
    sent = phone.post(f"/api/handoff/{token}/photo", files={"image": ("p.jpg", photo(), "image/jpeg")},
                      headers=phone_headers)
    assert sent.status_code == 200 and sent.json() == {"ok": True}
    run_id = laptop.get(f"/api/handoff/{token}").json()["run_id"]
    assert finished(laptop, run_id)["state"] == "complete" and phone.get(f"/api/search/{run_id}").status_code == 404
    handoff._tokens.clear()
    pipeline._session_hints.take(laptop.cookies.get("sf_session"))
    return run_id


@pytest.mark.parametrize("laptop_headers,phone_headers,expected", [
    ({"cf-connecting-ip": LAPTOP}, {"cf-connecting-ip": PHONE}, LAPTOP),
    ({"x-forwarded-for": f"{LAPTOP}, 10.0.0.1"}, {}, LAPTOP),
    ({}, {"cf-connecting-ip": PHONE}, PHONE),
    ({}, {}, None),
])
def test_phone_handoff_prefers_the_laptops_address_then_the_phones(fakes, laptop_headers, phone_headers, expected):
    fakes.estimate = Estimator()
    run_id = handoff_run(laptop_headers, phone_headers)
    assert estimated(run_id) == DONE and called(fakes.estimate)[1] == expected


def test_address_of_one_request_does_not_leak_into_the_next(client, fakes):
    fakes.estimate = Estimator()
    first = search(client, {"cf-connecting-ip": LAPTOP})
    finished(client, first)
    estimated(first)
    second = search(client)
    finished(client, second)
    estimated(second)
    assert {run_id: ip for run_id, ip, _ in fakes.estimate.calls} == {first: LAPTOP, second: None}


def test_access_log_lines_never_carry_the_client_address():
    logger, seen = logging.getLogger("uvicorn.access"), []
    handler = logging.Handler()
    handler.emit = lambda record: seen.append(record.getMessage())
    level = logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    try:
        logger.info('%s - "%s %s HTTP/%s" %d', f"{LAPTOP}:0", "POST", "/api/search", "1.1", 202)
        logger.info("%s workers", 2)
    finally:
        logger.removeHandler(handler)
        logger.setLevel(level)
    assert seen == ['- - "POST /api/search HTTP/1.1" 202', "2 workers"]


def test_estimate_router_is_among_the_lazily_included_lanes(client):
    lanes = client.get("/api/health").json()["lanes"]
    assert "app.estimate.routes" in lanes and isinstance(lanes["app.estimate.routes"], bool)
    assert lanes["app.handoff.routes"] is True


def test_rejected_upload_keeps_no_hint(client, fakes):
    before = len(pipeline._run_hints)
    r = upload(client, data=b"this is not an image", name="note.txt", kind="text/plain")
    assert r.status_code == 400 and len(pipeline._run_hints) == before and fakes.calls == []
