"""Property-based fuzzing of the watch engine against one rule. Standard library only, so the exact
same file runs locally AND inside a Managed Agent sandbox.

    python -m signalforge.fuzz rule.json obs.json 20000 1234      (prints one JSON line)

Properties (must hold for EVERY random observation sequence):
  P1 an alert happens only on a step whose verdict is TRUE
  P2 no alert while the source is unavailable
  P3 alerts <= number of FALSE->TRUE transitions among definite verdicts (+1 for first-seen TRUE if asked)
  P4 alerts == that number exactly (no missed transition)
  P5 repeating any step twice in a row never adds an alert (idempotent re-delivery)
  P6 shuffling the variant list inside any step never changes the outcome
"""
from __future__ import annotations
import json, random, sys
from .contracts import Observation, Rule, WatchState
from .engine import evaluate, step


def random_obs(rng: random.Random, base: Observation, rule: Rule) -> Observation:
    o = base.model_copy(deep=True)
    r = rng.random()
    if r < 0.12:
        o.status, o.error, o.variants = "unavailable", rng.choice(["rate_limited", "transport", "malformed_response"]), []
        return o
    if r < 0.15:
        o.product_id = (o.product_id or "") + "-x"
    if r < 0.18:
        o.currency = "EUR"
    ceiling = rule.price_max_cents
    for v in o.variants:
        v.available = rng.choice([True, False, False, None]) if rng.random() < 0.9 else v.available
        if ceiling is not None:
            v.price_cents = rng.choice([ceiling, ceiling + 1, ceiling - 1, ceiling * 100, max(1, ceiling // 2), None])
    if rng.random() < 0.1:
        o.variants = [v for v in o.variants if rng.random() < 0.7]
    return o


def expected_alerts(rule: Rule, seq: list[Observation]) -> int:
    """Independent re-statement of the alert rule, written without calling step()."""
    last, n = None, 0
    for o in seq:
        val = evaluate(rule, o).value
        if val == "UNKNOWN":
            continue
        if val == "TRUE" and (last == "FALSE" or (last is None and rule.trigger == "true_now_or_becomes_true")):
            n += 1
        last = val
    return n


def run(rule: Rule, seq: list[Observation]) -> tuple[int, list[str]]:
    state, prev, n, bad = WatchState(), None, 0, []
    for i, o in enumerate(seq):
        r = step(rule, state, o, prev)
        if r.alert and r.verdict.value != "TRUE":
            bad.append(f"P1 step {i}")
        if r.alert and o.status != "ok":
            bad.append(f"P2 step {i}")
        state, prev, n = r.state, o, n + int(r.alert)
    return n, bad


def fuzz(rule: Rule, base: Observation, n: int = 5000, seed: int = 1) -> dict:
    rng = random.Random(seed)
    failures: list[dict] = []
    for case in range(n):
        seq = [random_obs(rng, base, rule) for _ in range(rng.randint(1, 8))]
        got, bad = run(rule, seq)
        want = expected_alerts(rule, seq)
        if got > want:
            bad.append("P3 extra alert")
        if got < want:
            bad.append("P4 missed alert")
        doubled = [o for o in seq for _ in (0, 1)]
        if run(rule, doubled)[0] != got:
            bad.append("P5 duplicate delivery changed alerts")
        shuffled = []
        for o in seq:
            c = o.model_copy(deep=True)
            rng.shuffle(c.variants)
            shuffled.append(c)
        if run(rule, shuffled)[0] != got:
            bad.append("P6 variant order changed alerts")
        if bad and len(failures) < 5:
            failures.append({"case": case, "violations": bad,
                             "sequence": [{"status": o.status, "product_id": o.product_id, "currency": o.currency,
                                           "variants": [[v.alias or v.id, v.available, v.price_cents] for v in o.variants]} for o in seq]})
    return {"sequences": n, "seed": seed, "violations": len(failures), "counterexamples": failures,
            "properties": ["P1", "P2", "P3", "P4", "P5", "P6"]}


if __name__ == "__main__":
    rule = Rule.model_validate_json(open(sys.argv[1]).read())
    base = Observation.model_validate_json(open(sys.argv[2]).read())
    print("FUZZ_RESULT " + json.dumps(fuzz(rule, base, int(sys.argv[3]) if len(sys.argv) > 3 else 5000,
                                           int(sys.argv[4]) if len(sys.argv) > 4 else 1)))
