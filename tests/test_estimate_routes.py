"""POST /api/search/{run_id}/estimate over the real app. Geo and the policy read are fakes that live only in this
file (no network, no model calls); the tax rates are made up so no real rate is restated here."""
import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app  # noqa: E402,F401
import app.estimate as estimate  # noqa: E402
from app import main, store  # noqa: E402
from app.contracts import new_run  # noqa: E402
from app.estimate import tax_table  # noqa: E402

VISITOR = "8.8.4.4"   # a public address used only as a test value
OFFER = {"seller": "gid://shopify/Shop/1", "seller_name": "Demo Store", "listing": "gid://shopify/ProductVariant/111",
         "title": "Demo Set", "url": "https://store.example.com/products/demo-set?variant=111", "item_cents": 6000,
         "currency": "USD", "stock": "in_stock", "verified": True}
RECEIPT = {"job": "shipping_policy", "model": "gemini-4-carbon", "id": "int_1", "ms": 9, "retained": False}
SHIPPING = {"status": "free_over", "cents": 0, "threshold_cents": 5000, "quote": "Free shipping on orders over $50.",
            "url": "https://store.example.com/policies/shipping-policy", "note": "n", "read_at": 1795300000,
            "receipt": RECEIPT}


@pytest.fixture
def lane(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "runs.sqlite")
    monkeypatch.setattr(store, "_ready", False)
    monkeypatch.setattr(tax_table, "RATES", {"NY": "7.00", "CA": "8.875", "OR": "0.00"})
    seen = {"ips": [], "offers": [], "region": {"state": "CA", "name": "California", "source": "ip"}}

    def region_for(ip):
        seen["ips"].append(ip)
        return dict(seen["region"]) if seen["region"] and ip else None

    def shipping_for(offer, item_cents):
        seen["offers"].append((offer, item_cents))
        return json.loads(json.dumps(SHIPPING))

    monkeypatch.setattr(estimate, "region_for", region_for)
    monkeypatch.setattr(estimate, "shipping_for", shipping_for)
    return seen


@pytest.fixture
def client(lane):
    c = TestClient(main.app)
    assert c.get("/api/health").status_code == 200       # the first response sets the session cookie
    return c


def finished(client, state="complete", winners=(OFFER,), **result):
    run = new_run("")
    run.update(state=state, result={"status": "winner", "winners": [dict(w) for w in winners], **result})
    store.create_run(run, client.cookies.get("sf_session"), b"jpeg")
    return run["run_id"]


def post(client, run_id, body=None, **headers):
    return client.post(f"/api/search/{run_id}/estimate", json=body, headers=headers)


def test_lane_router_is_loaded():
    assert main.LANES.get("app.estimate.routes") is True


def test_buyer_state_recomputes_stores_and_returns_the_estimate(client, lane):
    run_id = finished(client)
    r = post(client, run_id, {"state": "NY"})
    assert r.status_code == 200
    out = r.json()
    assert out["status"] == "done" and out["estimate"] is True
    assert out["region"] == {"state": "NY", "name": "New York", "source": "buyer"}
    assert out["tax"]["cents"] == 420 and out["shipping"]["status"] == "free_over" and out["total_cents"] == 6420
    assert lane["ips"] == [] and lane["offers"] == [(OFFER, 6000)]
    seen = client.get(f"/api/search/{run_id}").json()
    assert seen["result"]["estimate"] == out and seen["revision"] == 1 and seen["state"] == "complete"
    assert seen["receipts"]["models"] == [RECEIPT]
    again = post(client, run_id, {"state": "ca"}).json()
    assert again["region"]["state"] == "CA" and again["region"]["source"] == "buyer" and again["tax"]["cents"] == 533
    seen = client.get(f"/api/search/{run_id}").json()
    assert seen["result"]["estimate"] == again and seen["receipts"]["models"] == [RECEIPT]   # receipt listed once


def test_partial_runs_with_a_winner_are_estimated_too(client):
    run_id = finished(client, state="partial")
    assert post(client, run_id, {"state": "OR"}).json()["total_cents"] == 6000


def test_without_a_state_the_callers_address_is_looked_up_once_and_not_kept(client, lane):
    run_id = finished(client)
    r = post(client, run_id, {}, **{"x-forwarded-for": f"{VISITOR}, 10.0.0.1"})
    out = r.json()
    assert r.status_code == 200 and out["region"] == {"state": "CA", "name": "California", "source": "ip"}
    assert lane["ips"] == [VISITOR]
    assert VISITOR not in r.text and VISITOR not in json.dumps(store.get_run(run_id))
    lane["ips"].clear()
    assert post(client, run_id, None, **{"cf-connecting-ip": "2001:4860:4860::8888", "x-forwarded-for": VISITOR}).status_code == 200
    assert lane["ips"] == ["2001:4860:4860::8888"]
    lane["ips"].clear()
    out = post(client, run_id, None, **{"x-forwarded-for": "not-an-address"}).json()     # no usable hint: no region
    assert lane["ips"] == [None] and out["region"] is None and out["tax"] is None and out["total_cents"] is None
    assert out["status"] == "done"


@pytest.mark.parametrize("state", ["ZZ", "PR", "", "New York", 36, ["NY"], {"code": "NY"}, False])
def test_an_unknown_state_is_a_400_and_nothing_is_computed(client, lane, state):
    run_id = finished(client)
    r = post(client, run_id, {"state": state})
    assert r.status_code == 400 and r.json()["error"]["code"] == "bad_state"
    assert lane["offers"] == [] and "estimate" not in store.get_run(run_id)["result"]


def test_a_json_null_state_means_no_state(client, lane):
    run_id = finished(client)
    out = post(client, run_id, {"state": None}).json()
    assert out["status"] == "done" and out["region"] is None and lane["ips"] == [None]


def test_foreign_and_unknown_runs_are_404(client, lane):
    run_id = finished(client)
    stranger = TestClient(main.app)
    for who, rid in ((stranger, run_id), (client, "run_does_not_exist"), (stranger, "run_does_not_exist")):
        r = post(who, rid, {"state": "NY"})
        assert r.status_code == 404 and r.json() == {"error": {"code": "not_found", "message": "No such search."}}
    assert lane["offers"] == [] and "estimate" not in store.get_run(run_id)["result"]


def test_cross_origin_post_is_refused(client, lane):
    run_id = finished(client)
    r = post(client, run_id, {"state": "NY"}, origin="https://evil.example")
    assert r.status_code == 400 and r.json()["error"]["code"] == "bad_origin" and lane["offers"] == []
    assert post(client, run_id, {"state": "NY"}, origin="http://testserver").status_code == 200
    r = post(client, run_id, {"state": "NY"}, **{"origin": "https://demo.example", "x-forwarded-host": "demo.example"})
    assert r.status_code == 200


@pytest.mark.parametrize("state,result", [
    ("complete", {"status": "no_verified_offer", "winners": []}),
    ("needs_detail", {"status": "needs_identity", "winners": []}),
    ("verifying", {"status": "winner", "winners": [OFFER]}),     # still working: nothing final to estimate
    ("unavailable", None),
])
def test_runs_without_a_final_winner_are_409(client, lane, state, result):
    run = new_run("")
    run.update(state=state, result=result)
    store.create_run(run, client.cookies.get("sf_session"), b"jpeg")
    r = post(client, run["run_id"], {"state": "NY"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "no_offer" and lane["offers"] == []


def test_a_run_that_changed_while_estimating_is_not_overwritten(client, lane, monkeypatch):
    run_id = finished(client)

    def answered_meanwhile(offer, item_cents):
        current = store.get_run(run_id)
        current["revision"] += 1
        store.save_run(current)
        return dict(SHIPPING)
    monkeypatch.setattr(estimate, "shipping_for", answered_meanwhile)
    r = post(client, run_id, {"state": "NY"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "stale"
    assert "estimate" not in store.get_run(run_id)["result"]


def test_a_buyer_estimate_replaces_a_running_placeholder(client):
    run_id = finished(client, estimate={"status": "running", "estimate": True})
    out = post(client, run_id, {"state": "NY"}).json()
    assert store.get_run(run_id)["result"]["estimate"] == out and out["status"] == "done"


def test_body_may_be_absent_but_must_be_a_small_json_object(client, lane):
    run_id = finished(client)
    assert client.post(f"/api/search/{run_id}/estimate").status_code == 200
    assert client.post(f"/api/search/{run_id}/estimate", content=b"null").status_code == 200
    lane["offers"].clear()
    for raw in (b"[1, 2]", b"{not json", b'"NY"', b"7", b'{"state": "NY", "pad": "' + b"x" * 5000 + b'"}'):
        r = client.post(f"/api/search/{run_id}/estimate", content=raw, headers={"content-type": "application/json"})
        assert r.status_code == 400 and r.json() == {"error": {"code": "bad_request", "message": "Send a JSON body."}}
    assert lane["offers"] == []
