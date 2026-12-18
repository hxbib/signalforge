import asyncio, pytest
from signalforge.contracts import Observation, VariantObs, Rule, WatchState, Gold
from signalforge.engine import evaluate, step, run_sequence
from signalforge import scenarios as S
from signalforge.fuzz import fuzz


def obs():
    vs = []
    i = 0
    for color in ["Black", "Olive"]:
        for size in ["S", "M", "L"]:
            i += 1
            vs.append(VariantObs(id=f"gid://v/{i}", alias=f"v{i}", title=f"{color} / {size}",
                                 options={"Color": color, "Size": size}, available=(size != "M"), price_cents=9500))
    return Observation(product_id="gid://p/1", store="x.myshopify.com", title="Field Jacket", currency="USD", variants=vs)


OLIVE_M = "gid://v/5"


def rule(**kw):
    d = dict(product_id="gid://p/1", currency="USD", target_variant_ids=[OLIVE_M], price_max_cents=8000)
    d.update(kw)
    return Rule(**d)


def test_tristate():
    o = obs()
    assert evaluate(rule(), o).value == "FALSE"                       # out of stock
    o2 = S._clone(o, **{OLIVE_M: {"available": True}})
    assert evaluate(rule(), o2).value == "FALSE"                      # in stock but $95 > $80
    o3 = S._clone(o, **{OLIVE_M: {"available": True, "price_cents": 8000}})
    assert evaluate(rule(), o3).value == "TRUE"                       # ceiling is inclusive
    o4 = S._clone(o, **{OLIVE_M: {"available": None}})
    assert evaluate(rule(), o4).value == "UNKNOWN"
    assert evaluate(rule(), Observation(status="unavailable", error="rate_limited")).value == "UNKNOWN"
    assert evaluate(rule(product_id="gid://p/2"), o3).value == "UNKNOWN"


def test_transitions_and_near_miss():
    o = obs()
    r = rule()
    hit = S._clone(o, **{OLIVE_M: {"available": True, "price_cents": 7900}})
    assert run_sequence(r, [o, hit]) == 1
    assert run_sequence(r, [o, hit, hit]) == 1
    assert run_sequence(r, [hit]) == 0
    assert run_sequence(rule(trigger="true_now_or_becomes_true"), [hit]) == 1
    wrong = S._clone(S.all_out(o), **{"gid://v/6": {"available": True}})
    res = step(r, WatchState(last_known="FALSE"), wrong, S.all_out(o))
    assert not res.alert and res.near_misses[0]["code"] == "wrong_variant_restocked"
    pricey = S._clone(S.all_out(o), **{OLIVE_M: {"available": True}})
    res = step(r, WatchState(last_known="FALSE"), pricey, S.all_out(o))
    assert not res.alert and res.near_misses[0]["code"] == "restocked_above_ceiling"


def test_invariants_all_pass_for_any_rule():
    for r in [rule(), rule(price_max_cents=None), rule(trigger="true_now_or_becomes_true"),
              rule(target_variant_ids=["gid://v/4", "gid://v/5", "gid://v/6"]), rule(quantifier="all", target_variant_ids=["gid://v/4", OLIVE_M])]:
        res = S.run_invariants(r, obs())
        assert all(x["pass"] for x in res), [x for x in res if not x["pass"]]


def test_menu_and_gold_scoring():
    o = obs()
    menu = S.judged_menu(o, [OLIVE_M], [8000])
    assert 10 <= len(menu) <= 40 and len({s.id for s in menu}) == len(menu)
    gold = Gold(target_variant_ids=[OLIVE_M], price_max_cents=8000)
    matrix = S.scoring_matrix(o, gold)
    good, forgot_price, wrong_size, dollars = rule(), rule(price_max_cents=None), rule(target_variant_ids=["gid://v/6"]), rule(price_max_cents=80)
    def errs(r):
        fa = sum(1 for s in matrix if S.rule_says_alert(r, s) and not S.gold_says_alert(gold, s))
        ms = sum(1 for s in matrix if not S.rule_says_alert(r, s) and S.gold_says_alert(gold, s))
        return fa, ms
    assert errs(good) == (0, 0)
    assert errs(forgot_price)[0] > 0          # false alerts above the ceiling
    assert errs(wrong_size)[0] > 0 and errs(wrong_size)[1] > 0
    assert errs(dollars)[1] > 0               # $80 compiled as 80 cents => misses everything


def test_fuzz_clean():
    for r in [rule(), rule(price_max_cents=None, trigger="true_now_or_becomes_true"), rule(quantifier="all", target_variant_ids=["gid://v/4", OLIVE_M])]:
        out = fuzz(r, obs(), n=1500, seed=3)
        assert out["violations"] == 0, out["counterexamples"][:1]
