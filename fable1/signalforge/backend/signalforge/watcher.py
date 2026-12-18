"""The watch loop. Deterministic: fetch -> engine.step -> persist. No model is ever called here."""
from __future__ import annotations
import asyncio, random, time, uuid
from . import shopmcp, store
from .contracts import Observation, Rule, WatchState
from .engine import money, step

LIVE_INTERVAL, LAB_INTERVAL = 30, 2


def create(session: dict, kind: str) -> dict:
    base = Observation(**session["catalog"])
    mid = uuid.uuid4().hex[:10]
    if kind == "lab":
        base = shopmcp.lab_create(mid, base)
    m = {"id": mid, "session_id": session["id"], "kind": kind, "status": "armed", "title": base.title,
         "image_url": base.image_url, "seller": base.seller_name, "rule": session["rule"], "summary": session["rule_summary"],
         "base": base.model_dump(), "last": base.model_dump(), "state": WatchState().model_dump(),
         "interval": LAB_INTERVAL if kind == "lab" else LIVE_INTERVAL, "next_at": 0, "checks": 0, "armed_at": time.time()}
    seed = step(Rule(**m["rule"]), WatchState(), base)      # the arm-time observation is fully known: start from it
    m["state"], m["verdict"] = seed.state.model_dump(), seed.verdict.model_dump()
    store.put("monitor", mid, m)
    store.add_event(mid, "armed", {"text": f"Armed: {m['summary']}"})
    if seed.alert:
        _alert(m, base, seed, base)
    elif seed.verdict.value == "TRUE":       # already satisfied and the user did not ask for an alert: still say so, once
        _alert(m, base, seed, base, kind="already")
    return m


def update_rule(mid: str, rule: dict, summary: str) -> None:
    """Hot-swap a corrected rule into a running monitor. State is re-derived from the last observation; no alert fires."""
    m = store.get("monitor", mid)
    if not m:
        return
    m["rule"], m["summary"] = rule, summary
    seed = step(Rule(**rule), WatchState(), Observation(**m["last"]))
    seed.state.alerts = m["state"].get("alerts", 0)
    m["state"], m["verdict"] = seed.state.model_dump(), seed.verdict.model_dump()
    store.put("monitor", mid, m)
    store.add_event(mid, "rule_updated", {"text": f"Watch corrected: {summary}"})


def _alert(m: dict, obs: Observation, r, prev: Observation, kind: str = "alert") -> None:
    hits = [v for v in obs.variants if v.id in r.verdict.matched_variant_ids]
    hits.sort(key=lambda v: v.price_cents or 0)
    before = {v.id: v for v in prev.variants}
    store.add_event(m["id"], kind, {
        "text": ("Already available: " if kind == "already" else "") + "; ".join(f"{v.title} is in stock at {money(v.price_cents, obs.currency)}" for v in hits[:3]),
        "variants": [{"title": v.title, "price_cents": v.price_cents, "checkout_url": v.checkout_url, "url": v.url,
                      "before": None if v.id not in before else {"available": before[v.id].available, "price_cents": before[v.id].price_cents}}
                     for v in hits],
        "reasons": r.verdict.reasons, "fetched_at": obs.fetched_at, "source_kind": obs.source_kind, "sha": obs.raw_sha256})


async def tick(m: dict) -> dict:
    rule, state, prev = Rule(**m["rule"]), WatchState(**m["state"]), Observation(**m["last"])
    base = Observation(**m["base"])
    if m["kind"] == "lab":
        if m["id"] not in shopmcp.LAB:            # process restarted: rebuild the lab from the last persisted state
            shopmcp.lab_create(m["id"], prev if prev.status == "ok" else base)
        obs = shopmcp.lab_poll(m["id"])
    else:
        obs = await shopmcp.poll(base)
    r = step(rule, state, obs, prev if prev.status == "ok" else None)
    m["checks"] += 1
    if r.verdict.value != "UNKNOWN" and state.unknown_streak > 0:
        store.add_event(m["id"], "recovered", {"text": f"Source is back after {state.unknown_streak} failed check(s)."})
    if r.alert:
        _alert(m, obs, r, prev)
    for nm in r.near_misses:
        store.add_event(m["id"], "near_miss", {**nm, "fetched_at": obs.fetched_at, "source_kind": obs.source_kind})
    if r.verdict.value == "UNKNOWN" and state.unknown_streak == 0:
        store.add_event(m["id"], "unknown", {"text": "Source could not be read; holding the last known state. No alert, no reset.",
                                             "reasons": r.verdict.reasons})
    m["state"] = r.state.model_dump()
    m["verdict"] = r.verdict.model_dump()
    if obs.status == "ok":
        m["last"] = obs.model_dump()
    m["last_checked"] = time.time()
    m["next_at"] = time.time() + m["interval"] * (1 + random.uniform(-0.1, 0.1))
    store.put("monitor", m["id"], m)
    return m


async def loop() -> None:
    while True:
        try:
            for m in store.all("monitor"):
                if m["status"] == "armed" and time.time() >= m.get("next_at", 0):
                    await tick(m)
        except Exception as e:     # the loop must never die
            print("watcher error", repr(e)[:200])
        await asyncio.sleep(0.5)
