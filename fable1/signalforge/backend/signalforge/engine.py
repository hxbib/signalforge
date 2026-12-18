"""Deterministic core. No I/O, no models, no clocks. Pure functions only."""
from __future__ import annotations
from .contracts import Observation, Rule, StepResult, Verdict, WatchState, VariantObs


def money(cents: int | None, currency: str | None = None) -> str:
    if cents is None:
        return "?"
    return f"{'$' if (currency or 'USD') == 'USD' else (currency + ' ')}{cents // 100}.{cents % 100:02d}"


def _variant_value(rule: Rule, v: VariantObs | None) -> tuple[str, str]:
    if v is None:
        return "UNKNOWN", "variant_missing"
    if rule.require_available:
        if v.available is None:
            return "UNKNOWN", f"availability_unknown:{v.id}"
        if v.available is False:
            return "FALSE", f"out_of_stock:{v.id}"
    if rule.price_max_cents is not None:
        if v.price_cents is None:
            return "UNKNOWN", f"price_unknown:{v.id}"
        if v.price_cents > rule.price_max_cents:
            return "FALSE", f"price_above_ceiling:{v.id}"
    return "TRUE", f"match:{v.id}"


def evaluate(rule: Rule, obs: Observation) -> Verdict:
    """Tri-state truth of the rule on one observation. UNKNOWN is never treated as FALSE."""
    if obs.status != "ok":
        return Verdict(value="UNKNOWN", reasons=[f"source_unavailable:{obs.error or ''}"])
    if obs.product_id != rule.product_id:
        return Verdict(value="UNKNOWN", reasons=["product_identity_mismatch"])
    if rule.currency and obs.currency and obs.currency != rule.currency:
        return Verdict(value="UNKNOWN", reasons=[f"currency_mismatch:{obs.currency}"])
    by_id = {v.id: v for v in obs.variants}
    vals, reasons, matched = [], [], []
    for vid in rule.target_variant_ids:
        val, why = _variant_value(rule, by_id.get(vid))
        vals.append(val)
        reasons.append(why)
        if val == "TRUE":
            matched.append(vid)
    if rule.quantifier == "any":
        value = "TRUE" if "TRUE" in vals else ("UNKNOWN" if "UNKNOWN" in vals else "FALSE")
    else:
        value = "FALSE" if "FALSE" in vals else ("UNKNOWN" if "UNKNOWN" in vals else "TRUE")
    return Verdict(value=value, reasons=reasons, matched_variant_ids=matched)


def near_misses(rule: Rule, prev: Observation | None, obs: Observation) -> list[dict]:
    """Changes a human would find relevant that did NOT satisfy the rule. Feeds the 'why not' ledger."""
    if obs.status != "ok" or prev is None or prev.status != "ok":
        return []
    out: list[dict] = []
    before = {v.id: v for v in prev.variants}
    targets = set(rule.target_variant_ids)
    for v in obs.variants:
        b = before.get(v.id)
        if b is None:
            continue
        restocked = b.available is False and v.available is True
        cheaper = (b.price_cents is not None and v.price_cents is not None and v.price_cents < b.price_cents)
        name = v.title or str(v.id)
        if v.id not in targets:
            if restocked:
                out.append({"code": "wrong_variant_restocked", "variant_id": v.id,
                            "text": f"{name} came back in stock, but it is not the variant you asked for."})
            elif cheaper:
                out.append({"code": "wrong_variant_price_drop", "variant_id": v.id,
                            "text": f"{name} dropped to {money(v.price_cents, obs.currency)}, but it is not the variant you asked for."})
            continue
        over = rule.price_max_cents is not None and v.price_cents is not None and v.price_cents > rule.price_max_cents
        if restocked and over:
            out.append({"code": "restocked_above_ceiling", "variant_id": v.id,
                        "text": f"{name} is back at {money(v.price_cents, obs.currency)}, above your limit of {money(rule.price_max_cents, obs.currency)}."})
        elif cheaper and over:
            out.append({"code": "price_drop_not_enough", "variant_id": v.id,
                        "text": f"{name} dropped to {money(v.price_cents, obs.currency)}, still above your limit of {money(rule.price_max_cents, obs.currency)}."})
        elif cheaper and rule.require_available and v.available is False:
            out.append({"code": "price_ok_but_out_of_stock", "variant_id": v.id,
                        "text": f"{name} dropped to {money(v.price_cents, obs.currency)} but is still out of stock."})
    return out


def step(rule: Rule, state: WatchState, obs: Observation, prev: Observation | None = None) -> StepResult:
    """Advance the watch by one observation.

    Alert exactly when the rule goes from known-FALSE to TRUE, or is TRUE on the first definite
    observation and trigger == 'true_now_or_becomes_true'. UNKNOWN never changes last_known,
    so an outage can neither create nor swallow an alert.
    """
    verdict = evaluate(rule, obs)
    new = state.model_copy()
    alert = False
    if verdict.value == "UNKNOWN":
        new.unknown_streak += 1
    else:
        new.unknown_streak = 0
        if verdict.value == "TRUE":
            if state.last_known == "FALSE":
                alert = True
            elif state.last_known is None and rule.trigger == "true_now_or_becomes_true":
                alert = True
        new.last_known = verdict.value
    if alert:
        new.alerts += 1
    misses = [] if alert else near_misses(rule, prev, obs)
    return StepResult(state=new, verdict=verdict, alert=alert, near_misses=misses)


def run_sequence(rule: Rule, steps: list[Observation]) -> int:
    """Number of alerts a rule produces over a sequence, from a fresh state."""
    state, prev, n = WatchState(), None, 0
    for obs in steps:
        r = step(rule, state, obs, prev)
        state, prev = r.state, obs
        n += int(r.alert)
    return n
