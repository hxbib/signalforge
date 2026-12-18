"""Counterfactual scenarios built by MUTATING THE REAL OBSERVATION. No model writes these.

Two families:
  * judged scenarios (restock / price_drop / already_true): one concrete change; whether the user
    wants an alert is a question of INTENT, so witnesses (rule, breaker, referee, human) vote.
  * invariants: properties every correct watch must have regardless of intent; expected alert
    counts are derived from the rule's own single-step behaviour (metamorphic), so they need no oracle.
"""
from __future__ import annotations
import random
from .contracts import Observation, Rule, Scenario, Gold
from .engine import money, run_sequence

MAX_JUDGED_VARIANTS = 12


def _clone(obs: Observation, **variant_updates) -> Observation:
    o = obs.model_copy(deep=True)
    for v in o.variants:
        if v.id in variant_updates:
            for k, val in variant_updates[v.id].items():
                setattr(v, k, val)
    return o


def all_out(obs: Observation) -> Observation:
    o = obs.model_copy(deep=True)
    for v in o.variants:
        v.available = False
    return o


def _name(obs: Observation, vid: str) -> str:
    for v in obs.variants:
        if v.id == vid:
            return v.title or str(vid)
    return str(vid)


def restock(obs: Observation, vid: str, price: int | None = None, sid: str | None = None) -> Scenario:
    base = all_out(obs)
    cur = next(v for v in obs.variants if v.id == vid)
    p = cur.price_cents if price is None else price
    after = _clone(base, **{vid: {"available": True, "price_cents": p}})
    return Scenario(id=sid or f"restock:{vid}:{p}", kind="restock", variant_id=vid, price_cents=p,
                    title=f"{_name(obs, vid)} comes back in stock at {money(p, obs.currency)}",
                    steps=[base, after])


def price_drop(obs: Observation, vid: str, price: int) -> Scenario:
    cur = next(v for v in obs.variants if v.id == vid)
    start = max((cur.price_cents or price) , price + 1)
    base = _clone(obs, **{vid: {"available": True, "price_cents": start}})
    for v in base.variants:
        if v.id != vid:
            v.available = False
    after = _clone(base, **{vid: {"price_cents": price}})
    return Scenario(id=f"price_drop:{vid}:{price}", kind="price_drop", variant_id=vid, price_cents=price,
                    title=f"{_name(obs, vid)} is in stock and its price drops from {money(start, obs.currency)} to {money(price, obs.currency)}",
                    steps=[base, after])


def already_true(obs: Observation, vid: str, price: int | None = None) -> Scenario:
    cur = next(v for v in obs.variants if v.id == vid)
    p = cur.price_cents if price is None else price
    first = _clone(all_out(obs), **{vid: {"available": True, "price_cents": p}})
    return Scenario(id=f"already_true:{vid}:{p}", kind="already_true", variant_id=vid, price_cents=p,
                    title=f"{_name(obs, vid)} is ALREADY in stock at {money(p, obs.currency)} the moment the watch starts",
                    steps=[first])


def pick_variants(obs: Observation, focus_ids: list[str], seed: int = 7) -> list[str]:
    """Focus variants first, then their nearest siblings (share most option values), then random fill."""
    ids = [v.id for v in obs.variants]
    focus = [i for i in dict.fromkeys(focus_ids) if i in ids]
    by_id = {v.id: v for v in obs.variants}

    def closeness(v):
        best = 0
        for f in focus:
            fo = by_id[f].options
            best = max(best, sum(1 for k, val in v.options.items() if fo.get(k) == val))
        return best

    rest = [v for v in obs.variants if v.id not in focus]
    rng = random.Random(seed)
    rng.shuffle(rest)
    rest.sort(key=closeness, reverse=True)
    return (focus + [v.id for v in rest])[:MAX_JUDGED_VARIANTS]


def judged_menu(obs: Observation, focus_ids: list[str], price_points: list[int]) -> list[Scenario]:
    """The what-ifs that witnesses vote on. Deterministic given (obs, focus_ids, price_points)."""
    out: list[Scenario] = []
    chosen = pick_variants(obs, focus_ids)
    for vid in chosen:
        out.append(restock(obs, vid))
    probes: list[int] = []
    for c in dict.fromkeys(price_points):
        probes += [c, c + 1, max(1, round(c * 0.9))]
    for vid in chosen[:2]:
        for p in dict.fromkeys(probes):
            out.append(restock(obs, vid, p))
        for c in dict.fromkeys(price_points):
            out.append(price_drop(obs, vid, c))
    if chosen:
        out.append(already_true(obs, chosen[0]))
    seen, uniq = set(), []
    for s in out:
        if s.id not in seen:
            seen.add(s.id)
            uniq.append(s)
    return uniq


def invariants(rule: Rule, obs: Observation) -> list[Scenario]:
    """Metamorphic properties. Built around a state the RULE itself calls TRUE, so they need no oracle."""
    vid = rule.target_variant_ids[0]
    p = rule.price_max_cents
    base = all_out(obs)
    true_obs = base.model_copy(deep=True)
    for v in true_obs.variants:
        if v.id in rule.target_variant_ids:
            v.available = True
            if p is not None:
                v.price_cents = p
    down = Observation(status="unavailable", error="rate_limited", store=obs.store, source_kind=obs.source_kind)
    garbage = Observation(status="unavailable", error="malformed_response", store=obs.store, source_kind=obs.source_kind)
    lookalike = true_obs.model_copy(deep=True)
    lookalike.product_id = (obs.product_id or "") + "-lookalike"
    other_ccy = true_obs.model_copy(deep=True)
    other_ccy.currency = "EUR" if (obs.currency or "USD") != "EUR" else "USD"
    vanished = true_obs.model_copy(deep=True)
    vanished.variants = [v for v in vanished.variants if v.id not in rule.target_variant_ids]
    shuffled = true_obs.model_copy(deep=True)
    shuffled.variants = list(reversed(shuffled.variants))
    first_alert = 1 if rule.trigger == "true_now_or_becomes_true" else 0

    def inv(i, title, steps, n, why):
        return Scenario(id=f"inv:{i}", kind="invariant", title=title, steps=steps, expect_alerts=n, why=why, variant_id=vid)

    return [
        inv("transition", "Out of stock, then your target matches", [base, true_obs], 1, "A real false→true transition alerts exactly once."),
        inv("duplicate", "Target matches and stays matching for three checks", [base, true_obs, true_obs, true_obs], 1, "Same state seen again must not alert again."),
        inv("outage_no_alert", "The source is rate-limited, nothing else changes", [base, down, base], 0, "An outage is UNKNOWN, never a change."),
        inv("outage_then_true", "Store errors, then recovers with your target matching", [base, down, true_obs], 1, "The transition survives an outage: alert once."),
        inv("true_outage_true", "Matching, store errors, matching again", [base, true_obs, garbage, true_obs], 1, "An outage must not re-fire an alert."),
        inv("flap", "Matches, stops matching, matches again", [base, true_obs, base, true_obs], 2, "A second real transition is a second alert."),
        inv("first_seen", "The first check already matches", [true_obs], first_alert, "First observation alerts only if you asked to be told when it is already true."),
        inv("lookalike", "A different product id appears at the same address with matching variants", [base, lookalike], 0, "Identity is the product id, not the title."),
        inv("currency", "The store starts answering in another currency", [base, other_ccy], 0, "Prices in another currency are UNKNOWN, not cheap."),
        inv("vanished", "Your target variant disappears from the catalog", [base, vanished], 0, "A missing variant is UNKNOWN, never a match."),
        inv("reordered", "The store returns variants in a different order", [base, shuffled], 1, "Order of variants must not matter."),
    ]


def run_invariants(rule: Rule, obs: Observation) -> list[dict]:
    out = []
    for s in invariants(rule, obs):
        got = run_sequence(rule, s.steps)
        out.append({"id": s.id, "title": s.title, "why": s.why, "expected": s.expect_alerts, "got": got,
                    "pass": got == s.expect_alerts})
    return out


def rule_says_alert(rule: Rule, s: Scenario) -> bool:
    return run_sequence(rule, s.steps) >= 1


def gold_says_alert(gold: Gold, s: Scenario) -> bool:
    """Independent oracle for eval. Deliberately does NOT call the engine."""
    if s.variant_id not in gold.target_variant_ids:
        return False
    if gold.price_max_cents is not None and (s.price_cents is None or s.price_cents > gold.price_max_cents):
        return False
    if s.kind == "already_true":
        return gold.notify_if_already_true
    return True


def scoring_matrix(obs: Observation, gold: Gold, cap: int = 60) -> list[Scenario]:
    """Exhaustive-ish matrix for scoring a rule against gold: every variant (capped) x price probes."""
    out: list[Scenario] = []
    ids = pick_variants(obs, gold.target_variant_ids)
    extra = [v.id for v in obs.variants if v.id not in ids][: max(0, cap - len(ids))]
    for vid in ids + extra:
        out.append(restock(obs, vid))
        if gold.price_max_cents is not None:
            c = gold.price_max_cents
            for p in (c, c + 1, max(1, c - 1), c * 100, max(1, c // 100)):
                out.append(restock(obs, vid, p))
            out.append(price_drop(obs, vid, c))
    for vid in gold.target_variant_ids[:2]:
        out.append(already_true(obs, vid, gold.price_max_cents))
    seen, uniq = set(), []
    for s in out:
        if s.id not in seen:
            seen.add(s.id)
            uniq.append(s)
    return uniq
