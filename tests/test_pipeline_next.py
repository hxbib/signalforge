"""Pipeline tests for branch `next` (docs/CONTRACT.md section 8): colour in identity, the empty-note default, the
fast bind and the estimate hook. The lanes are the fakes of tests/test_pipeline_lane.py; no network, no model calls."""
import copy
import sqlite3
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app  # noqa: E402,F401
from app import pipeline, store  # noqa: E402
from app.contracts import DEFAULT_GOAL, new_run, public  # noqa: E402
from tests.test_pipeline_lane import (ANCHOR, ROW, UPID, ModelCallError, answer, fakes, make_run,  # noqa: E402,F401
                                      rows_of)

VISITOR = "203.0.113.7"
CAUTION = "The photo looks {}, but this listing says {}. Check the colour before buying."
FAST_ROWS = ["view", "gate", "goal", "identity", "screen", "bind", "offers"]
CARBON_ROWS = ["view", "gate", "goal", "identity", "bind", "screen", "offers"]
DONE = {"status": "done", "estimate": True, "region": {"state": "NY", "name": "New York", "source": "ip"},
        "tax": {"rate_pct": 4.0, "cents": 49, "basis": "state base rate; local tax and category exemptions not included",
                "as_of": "2026-01-01", "source": "https://tax.example/table"},
        "shipping": {"status": "unknown", "cents": None, "threshold_cents": None, "quote": "", "url": None},
        "total_cents": None, "note": "Estimate: state base tax only; shipping is not stated."}


def products(fakes, listed, ps=None):
    """One catalog product per (title, color_words) pair, one listing each; ps are the screen probabilities."""
    fakes.anchors, fakes.rows = [], []
    for i, (title, colors) in enumerate(listed):
        upid = f"gid://shopify/p/{i}"
        anchor = {**ANCHOR, "upid": upid, "title": title}
        if colors is not None:
            anchor["color_words"] = list(colors)
        fakes.anchors.append(anchor)
        fakes.rows.append({**ROW, "product": upid, "listing": f"gid://variant/{i}", "title": title})
        fakes.product_rows[upid] = [dict(fakes.rows[-1])]
    if ps is not None:
        fakes.screen_p = list(ps)
    return [a["upid"] for a in fakes.anchors]


def taupe_shoes(fakes):
    fakes.nothing_printed()
    fakes.visual.update({"name": "adidas Ultraboost 1.0 Running Shoes", "brand": "adidas",
                         "variant_details": ["beige", "taupe", "monochromatic"]})


def work(note=""):
    run_id = make_run(note)
    pipeline._work(run_id, None)
    return store.get_run(run_id)


# ---------------------------------------------------------------- colour in identity

def test_choice_options_are_scored_by_probability_plus_a_colour_bonus_with_conflicts_last(fakes):
    taupe_shoes(fakes)
    ids = products(fakes, [("Ultraboost 1.0 White/White/White", ["white"]), ("Ultraboost 1.0 Wonder Taupe", ["beige"]),
                           ("Ultraboost 1.0", []), ("Ultraboost 1.0 Core Black", ["black"]),
                           ("Ultraboost 1.0 Sand Strata", ["beige", "grey"])], ps=[0.9, 0.4, 0.7, 0.8, 0.6])
    run = work()
    options = run["question"]["options"]
    assert run["state"] == "needs_detail" and run["question"]["kind"] == "choice"
    assert [o["id"] for o in options] == [ids[4], ids[2], ids[1], ids[0], ids[3], "none"]
    assert [o.get("color") for o in options] == ["match", "unknown", "match", "conflict", "conflict", None]
    assert [o.get("p") for o in options] == [0.6, 0.7, 0.4, 0.9, 0.8, None]
    assert "color" not in options[-1] and options[0]["label"] == "Ultraboost 1.0 Sand Strata (1 seller)"
    assert run["target"]["bound"] is False and "color" not in run["target"] and "color_caution" not in run["result"]


def test_colourways_with_near_equal_probability_put_the_photo_colour_first_and_the_other_colour_last(fakes):
    taupe_shoes(fakes)
    ids = products(fakes, [("Ultraboost 1.0 White/White/White", ["white"]), ("Ultraboost 1.0", []),
                           ("Ultraboost 1.0 Wonder Taupe", ["beige"])], ps=[0.88, 0.87, 0.86])
    options = work()["question"]["options"]
    assert [o["id"] for o in options] == [ids[2], ids[1], ids[0], "none"]
    assert [(o.get("color"), o.get("p")) for o in options[:-1]] == [("match", 0.86), ("unknown", 0.87), ("conflict", 0.88)]


def test_right_product_with_unknown_colour_beats_a_low_probability_sibling_that_names_the_colour(fakes):
    fakes.nothing_printed()
    fakes.visual.update({"name": "LEGO Botanicals Mini Orchid", "brand": "LEGO", "variant_details": ["white", "pink"]})
    ids = products(fakes, [("LEGO Botanicals Pretty Pink Flower Bouquet 10342", ["pink"]),
                           ("LEGO Botanicals Mini Orchid 10343", [])], ps=[0.2, 0.9])
    options = work()["question"]["options"]
    assert [o["id"] for o in options] == [ids[1], ids[0], "none"]
    assert [(o.get("color"), o.get("p")) for o in options[:-1]] == [("unknown", 0.9), ("match", 0.2)]


@pytest.mark.parametrize("match_p,expected", [(0.45, [0, 1, 2, 6, 3]), (0.81, [6, 0, 1, 2, 3]), (0.05, [0, 1, 2, 3, 4])])
def test_five_options_are_the_top_five_by_score_over_all_anchors(fakes, match_p, expected):
    taupe_shoes(fakes)
    listed = [(f"Ultraboost 1.0 edition {i}", []) for i in range(6)] + [("Ultraboost 1.0 Wonder Taupe", ["beige"])]
    ids = products(fakes, listed, ps=[0.9, 0.8, 0.7, 0.6, 0.5, 0.4, match_p])
    options = work()["question"]["options"]
    assert [o["id"] for o in options] == [ids[i] for i in expected] + ["none"]
    assert [o.get("p") for o in options[:-1]] == [[0.9, 0.8, 0.7, 0.6, 0.5, 0.4, match_p][i] for i in expected]


def test_colour_conflicts_come_after_every_other_option_but_are_never_removed(fakes):
    taupe_shoes(fakes)
    ids = products(fakes, [("Shoe black", ["black"]), ("Shoe white", ["white"]), ("Shoe", []), ("Shoe red", ["red"])],
                   ps=[0.95, 0.9, 0.1, 0.99])
    options = work()["question"]["options"]
    assert [o["id"] for o in options] == [ids[2], ids[3], ids[0], ids[1], "none"]
    assert [o.get("color") for o in options] == ["unknown", "conflict", "conflict", "conflict", None]


def test_photo_without_a_colour_keeps_the_probability_order_and_says_unknown(fakes):
    fakes.nothing_printed()
    ids = products(fakes, [("Mug white", ["white"]), ("Mug black", ["black"]), ("Mug", [])], ps=[0.2, 0.9, 0.5])
    options = work()["question"]["options"]
    assert [o["id"] for o in options] == [ids[1], ids[2], ids[0], "none"]
    assert [o.get("color") for o in options] == ["unknown", "unknown", "unknown", None]


def test_without_the_screen_colour_still_orders_and_ties_keep_the_catalog_order(fakes):
    taupe_shoes(fakes)
    fakes.screen_error = ModelCallError("screen", "gemini-decision-1", "HTTP 500")
    ids = products(fakes, [("Shoe white", ["white"]), ("Shoe", None), ("Shoe taupe", ["beige"]), ("Shoe sand", ["beige"])])
    options = work()["question"]["options"]
    assert [o["id"] for o in options] == [ids[2], ids[3], ids[1], ids[0], "none"]
    assert [o.get("color") for o in options] == ["match", "match", "unknown", "conflict", None]
    assert all("p" not in o for o in options)


def test_colour_module_missing_means_no_colour_keys_and_the_old_order(fakes):
    taupe_shoes(fakes)
    fakes.color = False
    ids = products(fakes, [("Shoe white", ["white"]), ("Shoe taupe", ["beige"])], ps=[0.9, 0.4])
    run = work()
    assert [o["id"] for o in run["question"]["options"]] == [ids[0], ids[1], "none"]
    assert all("color" not in o for o in run["question"]["options"])
    run = answer(run["run_id"], choice=ids[0])
    assert run["state"] == "complete" and "color" not in run["target"] and "color_caution" not in run["result"]


def test_colour_reader_that_fails_never_fails_the_run(fakes, monkeypatch, capsys):
    taupe_shoes(fakes)
    ids = products(fakes, [("Shoe white", ["white"]), ("Shoe taupe", ["beige"])], ps=[0.9, 0.4])

    def broken(name):
        if name == "app.color":
            return SimpleNamespace(words=lambda text: [][1], verdict=lambda a, b: "match")
        return fakes.lane(name)
    monkeypatch.setattr(pipeline, "_lane", broken)
    run = work()
    assert run["state"] == "needs_detail" and [o["id"] for o in run["question"]["options"]] == [ids[0], ids[1], "none"]
    assert all("color" not in o for o in run["question"]["options"])
    run = answer(run["run_id"], choice=ids[1])
    assert run["state"] == "complete" and run["error"] is None
    assert "color" not in run["target"] and "color_caution" not in run["result"]
    assert "colour reading failed: IndexError" in capsys.readouterr().err


def test_buyer_choice_of_another_colour_is_bound_with_a_caution(fakes):
    taupe_shoes(fakes)
    ids = products(fakes, [("Ultraboost 1.0 White/White/White", ["white"]), ("Ultraboost 1.0 Wonder Taupe", ["beige"])],
                   ps=[0.9, 0.4])
    run = answer(work()["run_id"], choice=ids[0])
    assert run["state"] == "complete" and run["target"]["identity_basis"] == "buyer_choice"
    assert run["target"]["color"] == {"photo": ["beige"], "listing": ["white"], "verdict": "conflict"}
    assert run["result"]["color_caution"] == CAUTION.format("beige", "white")
    assert run["result"]["status"] == "single_offer" and run["result"]["winners"]


def test_buyer_choice_of_the_matching_colour_has_no_caution(fakes):
    taupe_shoes(fakes)
    ids = products(fakes, [("Ultraboost 1.0 White/White/White", ["white"]), ("Ultraboost 1.0 Wonder Taupe", ["beige"])],
                   ps=[0.9, 0.4])
    run = answer(work()["run_id"], choice=ids[1])
    assert run["target"]["color"] == {"photo": ["beige"], "listing": ["beige"], "verdict": "match"}
    assert "color_caution" not in run["result"] and run["target"]["title"] == "Ultraboost 1.0 Wonder Taupe"


@pytest.mark.parametrize("fast,basis_row", [("1", "Printed model number binds the exact product"),
                                            ("0", "Gemini 4 Carbon binds the exact product")])
def test_automatic_bind_writes_the_colour_and_cautions_on_a_conflict(fakes, monkeypatch, fast, basis_row):
    monkeypatch.setenv("SF_FAST_BIND", fast)
    fakes.visual["variant_details"] = ["cream", "black", "gum sole"]
    fakes.anchors[0]["color_words"] = ["white", "grey", "red"]
    run = work()
    assert run["state"] == "complete" and run["target"]["identity_basis"] == "model_number"
    assert rows_of(run)["bind"]["label"] == basis_row
    assert run["target"]["color"] == {"photo": ["cream", "black"], "listing": ["white", "grey", "red"],
                                      "verdict": "conflict"}
    assert run["result"]["color_caution"] == CAUTION.format("cream and black", "white, grey and red")


def test_visual_match_bind_is_cautioned_too(fakes, monkeypatch):
    monkeypatch.setenv("SF_VISUAL_MATCH", "1")
    fakes.nothing_printed()
    fakes.choice_slot = 0
    fakes.visual["variant_details"] = ["green"]
    products(fakes, [("Tug toy brown", ["brown"]), ("Other toy", []), ("Third toy", [])], ps=[0.86, 0.31, 0.2])
    run = work()
    assert run["target"]["identity_basis"] == "visual_match" and run["target"]["color"]["verdict"] == "conflict"
    assert run["result"]["color_caution"] == CAUTION.format("green", "brown")


@pytest.mark.parametrize("details,name,listed,verdict", [
    (["navy blue"], "Mug", ["blue", "white"], "match"),
    ([], "Red kettle", ["red"], "match"),
    (["taupe"], "Shoe", [], "unknown"),
    (["taupe"], "Shoe", None, "unknown"),
    ([], "Shoe", ["white"], "unknown"),
])
def test_bound_target_always_carries_its_colour_reading_and_no_caution_without_a_conflict(fakes, details, name, listed,
                                                                                         verdict):
    fakes.visual.update({"variant_details": details, "name": name})
    if listed is not None:
        fakes.anchors[0]["color_words"] = listed
    run = work()
    assert run["target"]["bound"] is True and run["target"]["color"]["verdict"] == verdict
    assert run["target"]["color"]["listing"] == (listed or []) and "color_caution" not in run["result"]


@pytest.mark.parametrize("product_colors,verdict", [(["beige", "white", "black"], "match"), ([], "unknown")])
def test_winning_listing_of_another_colour_is_cautioned_even_when_the_product_is_not(fakes, product_colors, verdict):
    taupe_shoes(fakes)
    fakes.nothing_printed(bind_slot=0)
    fakes.anchors[0]["color_words"] = product_colors
    fakes.rows = [{**ROW, "title": "Ultraboost 1.0 White/White/White", "color_words": ["white"]},
                  {**ROW, "listing": "gid://variant/2", "seller": "gid://seller/2", "color_words": ["beige"]}]
    run = work()
    assert run["state"] == "complete" and run["target"]["color"]["verdict"] == verdict
    assert run["result"]["winners"][0]["listing"] == ROW["listing"]
    assert run["result"]["color_caution"] == CAUTION.format("beige", "white")


@pytest.mark.parametrize("winner_colors", [["beige"], ["white", "beige"], [], None, "white"])
def test_winning_listing_that_names_the_photo_colour_or_none_gets_no_caution(fakes, winner_colors):
    taupe_shoes(fakes)
    fakes.nothing_printed(bind_slot=0)
    fakes.anchors[0]["color_words"] = ["beige", "white"]
    fakes.rows = [dict(ROW), {**ROW, "listing": "gid://variant/2", "seller": "gid://seller/2", "color_words": ["white"]}]
    if winner_colors is not None:
        fakes.rows[0]["color_words"] = winner_colors
    run = work()
    assert run["state"] == "complete" and "color_caution" not in run["result"]


def test_buyer_choice_reads_the_winning_listing_colour_from_the_fresh_catalog_rows(fakes):
    taupe_shoes(fakes)
    ids = products(fakes, [("Ultraboost 1.0", ["beige", "white"]), ("Other shoe", [])], ps=[0.9, 0.4])
    fakes.product_rows[ids[0]] = [{**ROW, "product": ids[0], "color_words": ["white"]}]
    run = answer(work()["run_id"], choice=ids[0])
    assert run["target"]["identity_basis"] == "buyer_choice" and run["target"]["color"]["verdict"] == "match"
    assert run["result"]["color_caution"] == CAUTION.format("beige", "white")


def test_no_winner_means_no_listing_level_caution(fakes):
    taupe_shoes(fakes)
    fakes.nothing_printed(bind_slot=0)
    fakes.winners = []
    fakes.anchors[0]["color_words"] = ["beige"]
    fakes.rows[0]["color_words"] = ["white"]
    assert "color_caution" not in work()["result"]


# ---------------------------------------------------------------- empty note

@pytest.mark.parametrize("note", ["", "   "])
def test_empty_note_makes_no_goal_call_and_uses_the_default_request(fakes, note):
    run = work(note)
    assert run["state"] == "complete" and "goal" not in fakes.calls
    assert rows_of(run)["goal"] == {"id": "goal", "label": "No note: default request", "status": "done", "ms": 0,
                                    "detail": "new · US online · item price"}
    assert [r["id"] for r in run["progress"]][:3] == ["view", "gate", "goal"]
    assert run["goal"] == {"operation": "compare", "market": "US", "basis": "item", "fulfillment": "online_us",
                           "location": "", "watch_words": "", "unsupported": []} == DEFAULT_GOAL
    assert "goal" not in {r["job"] for r in run["receipts"]["models"]}
    assert not [a for a in run["assumptions"] if a["id"].startswith("scoped_")] and "watch" not in rows_of(run)


def test_a_note_is_still_read_by_carbon(fakes):
    run = work("under $25 please")
    assert fakes.calls.count("goal") == 1
    assert rows_of(run)["goal"] == {"id": "goal", "label": "Gemini 4 Carbon reads the request", "status": "done",
                                    "ms": 4, "detail": "compare · item price · US online"}
    assert [r for r in run["receipts"]["models"] if r["job"] == "goal"] == [
        {"job": "goal", "model": "fake-goal", "id": "g", "ms": 4}]


def test_default_request_row_is_there_before_the_photo_is_read(fakes):
    fakes.inspect_gate = threading.Event()
    run_id = make_run()
    worker = threading.Thread(target=pipeline._work, args=(run_id, None))
    worker.start()
    deadline = time.time() + 5
    while "inspect" not in fakes.calls and time.time() < deadline:
        time.sleep(0.01)
    early = rows_of(store.get_run(run_id))
    fakes.inspect_gate.set()
    worker.join(5)
    assert early["view"]["status"] == "running" and early["goal"]["status"] == "done" and early["goal"]["ms"] == 0
    assert store.get_run(run_id)["state"] == "complete"


def test_view_failure_with_an_empty_note_leaves_the_default_row_done(fakes):
    fakes.inspect_error = ModelCallError("view", "gemini-4-neon", "HTTP 503 from the model service")
    run = work()
    rows = rows_of(run)
    assert run["state"] == "unavailable" and "goal" not in fakes.calls
    assert rows["view"]["status"] == "failed" and rows["gate"]["status"] == "skipped"
    assert rows["goal"]["status"] == "done" and rows["goal"]["label"] == "No note: default request"


def test_words_typed_as_an_answer_are_read_by_carbon_on_the_rerun(fakes):
    fakes.visual["target_count"] = "many"
    fakes.decision.update({"pass": False, "choice": "multiple"})
    run = work()
    assert run["question"]["kind"] == "text" and "goal" not in fakes.calls
    fakes.visual["target_count"] = "one"
    fakes.decision.update({"pass": True, "choice": "single"})
    run = answer(run["run_id"], text="the blue box")
    assert run["state"] == "complete" and fakes.calls.count("goal") == 1
    assert rows_of(run)["goal"]["label"] == "Gemini 4 Carbon reads the request"
    assert [r["job"] for r in run["receipts"]["models"]].count("goal") == 1


# ---------------------------------------------------------------- fast bind

def test_printed_model_number_binds_without_the_carbon_call(fakes):
    run = work()
    assert run["state"] == "complete" and "bind" not in fakes.calls
    assert fakes.calls == ["inspect", "catalog", "screen", "compare"]
    assert [r["id"] for r in run["progress"]] == FAST_ROWS and all(r["status"] == "done" for r in run["progress"])
    assert rows_of(run)["bind"] == {
        "id": "bind", "label": "Printed model number binds the exact product", "status": "done", "ms": 0,
        "detail": "Test Brand X100 · Decision 1 confirms X100 is printed on the item (0.96, needs 0.75) · "
                  "the only catalog product that carries it"}
    assert {r["job"] for r in run["receipts"]["models"]} == {"view", "gate", "screen"}
    target = run["target"]
    assert target["bound"] is True and target["identity_basis"] == "model_number" and target["upid"] == UPID
    assert run["result"]["status"] == "single_offer" and run["result"]["screen"]["listings"] == 1
    assert fakes.compared_rows[0]["screen_p"] == 0.91


@pytest.mark.parametrize("setting,fast", [(None, True), ("1", True), ("", True), ("on", True), ("0", False),
                                          (" 0 ", False)])
def test_fast_bind_is_on_unless_switched_off_with_0(fakes, monkeypatch, setting, fast):
    if setting is None:
        monkeypatch.delenv("SF_FAST_BIND", raising=False)
    else:
        monkeypatch.setenv("SF_FAST_BIND", setting)
    run = work()
    assert run["state"] == "complete" and run["target"]["identity_basis"] == "model_number"
    assert ("bind" not in fakes.calls) == fast
    assert [r["id"] for r in run["progress"]] == (FAST_ROWS if fast else CARBON_ROWS)
    assert rows_of(run)["bind"]["label"] == ("Printed model number binds the exact product" if fast
                                             else "Gemini 4 Carbon binds the exact product")
    assert ("bind" in {r["job"] for r in run["receipts"]["models"]}) == (not fast)


@pytest.mark.parametrize("printed_p,fast", [(0.75, True), (1.0, True), (0.7499, False), (0.0, False)])
def test_fast_bind_needs_decision_1_to_confirm_the_print(fakes, printed_p, fast):
    fakes.printed_p = printed_p
    run = work()
    if fast:
        assert run["state"] == "complete" and "bind" not in fakes.calls
        assert f"({printed_p:.2f}, needs 0.75)" in rows_of(run)["bind"]["detail"]
    else:
        assert fakes.calls.index("screen") < fakes.calls.index("bind")
        assert [r["id"] for r in run["progress"]] == ["view", "gate", "goal", "identity", "screen", "bind"]
        assert rows_of(run)["bind"]["label"] == "Gemini 4 Carbon binds the exact product"
        assert run["state"] == "needs_detail" and run["question"]["kind"] == "choice" and "compare" not in fakes.calls
        assert run["target"]["bound"] is False


def test_fast_bind_needs_exactly_one_catalog_product_carrying_the_number(fakes):
    twin = {**ANCHOR, "upid": "gid://shopify/p/twin", "title": "Test Brand X100 (2-pack)"}
    fakes.anchors = [dict(ANCHOR), twin]
    run = work()
    assert fakes.calls.count("bind") == 1 and [r["id"] for r in run["progress"]] == CARBON_ROWS
    assert run["target"]["identity_basis"] == "model_number" and run["target"]["upid"] == UPID


@pytest.mark.parametrize("title", ["Test Brand X1000", "Test Brand", "Test Brand X100-B", "Test Brand NX100"])
def test_fast_bind_needs_the_number_as_a_whole_title_token(fakes, title):
    fakes.anchors[0]["title"] = title
    work()
    assert fakes.calls.count("bind") == 1


@pytest.mark.parametrize("title,part", [("Test Brand (X100) charger", "X100"), ("Test Brand x100", "X100"),
                                        ("Test Brand WH-1000XM5", "WH1000XM5"), ("Test Brand X-100", "x 100")])
def test_fast_bind_ignores_case_and_punctuation_in_the_number(fakes, title, part):
    fakes.anchors[0]["title"] = title
    fakes.visual.update({"part_number": part, "evidence": [f"{part} printed on the box"]})
    run = work()
    assert "bind" not in fakes.calls and run["target"]["identity_basis"] == "model_number"


@pytest.mark.parametrize("change,why", [
    ({"brand": "Other Brand"}, "the brand does not match the catalog product"),
    ({"brand": ""}, "no brand was read"),
    ({"evidence": ["a white box"]}, "the number is not quoted from print"),
    ({"part_number": "X1"}, "the number is too short to be a model number"),
])
def test_fast_bind_needs_the_deterministic_check_a_carbon_pick_must_pass(fakes, monkeypatch, change, why):
    monkeypatch.setenv("SF_BIND_PRECHECK", "0")          # the pre-check off: the bind is Carbon's, as before it existed
    fakes.visual.update(change)
    fakes.anchors[0]["title"] = "Test Brand X100 X1"
    run = work()
    assert fakes.calls.count("bind") == 1, why
    assert [r["id"] for r in run["progress"]] == CARBON_ROWS, why


# ---------------------------------------------------------------- bind pre-check

NOTHING_ROWS = ["view", "gate", "goal", "identity", "screen", "bind"]
ASK = "I could not confirm the exact product from the photo alone. Is it one of these?"


def test_nothing_to_confirm_skips_the_carbon_call_and_asks_at_once(fakes):
    taupe_shoes(fakes)                                   # no model number, no barcode: no pick could pass the check
    ids = products(fakes, [("Ultraboost 1.0", []), ("Ultraboost 1.0 Wonder Taupe", ["beige"])], ps=[0.5, 0.6])
    run = work()
    rows = rows_of(run)
    assert fakes.calls == ["inspect", "catalog", "screen"] and [r["id"] for r in run["progress"]] == NOTHING_ROWS
    assert run["state"] == "needs_detail" and run["question"]["kind"] == "choice" and run["question"]["text"] == ASK
    assert [o["id"] for o in run["question"]["options"]] == [ids[1], ids[0], "none"]      # still ordered by the screen
    assert rows["bind"]["label"] == pipeline.NO_BIND_LABEL and rows["bind"]["status"] == "done"
    assert rows["bind"]["ms"] == 0 and rows["screen"]["status"] == "done"
    assert [m["job"] for m in run["receipts"]["models"]] == ["view", "gate", "screen"]    # no bind receipt: no call
    assert run["result"]["status"] == "needs_identity" and run["target"]["bound"] is False


@pytest.mark.parametrize("change,why", [
    ({"brand": "Other Brand"}, "the brand does not match the catalog product"),
    ({"brand": ""}, "no brand was read"),
    ({"evidence": ["a white box"]}, "the number is not quoted from print"),
    ({"part_number": "X1"}, "the number is too short to be a model number"),
])
def test_a_number_that_cannot_be_confirmed_skips_the_carbon_call_too(fakes, change, why):
    fakes.visual.update(change)
    fakes.anchors[0]["title"] = "Test Brand X100 X1"
    run = work()
    assert "bind" not in fakes.calls and run["state"] == "needs_detail", why
    assert [r["id"] for r in run["progress"]] == NOTHING_ROWS, why


def test_one_confirmable_product_among_many_still_goes_to_carbon(fakes):
    fakes.bind_slot = None                               # Carbon declines; the call is made because a pick could pass
    fakes.anchors = [{**ANCHOR, "upid": "gid://shopify/p/other", "title": "Some other product"}, dict(ANCHOR),
                     {**ANCHOR, "upid": "gid://shopify/p/twin", "title": ANCHOR["title"] + " (2-Pack)"}]
    run = work()
    assert fakes.calls.count("bind") == 1 and run["state"] == "needs_detail"
    assert rows_of(run)["bind"]["label"] == "Gemini 4 Carbon binds the exact product"


@pytest.mark.parametrize("setting,called", [("0", True), ("1", False), ("", False), ("off", False)])
def test_bind_precheck_is_on_unless_switched_off_with_0(fakes, monkeypatch, setting, called):
    monkeypatch.setenv("SF_BIND_PRECHECK", setting)
    fakes.nothing_printed()
    run = work()
    assert ("bind" in fakes.calls) is called and run["state"] == "needs_detail"
    assert [r["id"] for r in run["progress"]] == (CARBON_ROWS[:-1] if called else NOTHING_ROWS)


def test_bind_precheck_stands_aside_while_the_visual_match_rule_is_on(fakes, monkeypatch):
    monkeypatch.setenv("SF_VISUAL_MATCH", "1")           # that rule needs Carbon's pick, so the call is made
    fakes.nothing_printed()
    work()
    assert fakes.calls.count("bind") == 1


def test_bind_precheck_asks_even_when_the_screen_fails(fakes):
    fakes.nothing_printed()
    fakes.screen_error = ModelCallError("screen", "gemini-decision-1", "timed out")
    run = work()
    rows = rows_of(run)
    assert "bind" not in fakes.calls and run["state"] == "needs_detail" and run["question"]["kind"] == "choice"
    assert rows["screen"]["status"] == "failed" and rows["bind"]["status"] == "done"
    assert all("p" not in o for o in run["question"]["options"])


def test_bind_precheck_without_a_deterministic_check_leaves_the_bind_to_carbon(fakes, monkeypatch):
    def lane(name):
        ns = fakes.lane(name)
        if name == "app.models":
            del ns.corroborate
        return ns
    monkeypatch.setattr(pipeline, "_lane", lane)
    fakes.nothing_printed()
    work()
    assert fakes.calls.count("bind") == 1


def test_fast_bind_is_refused_when_the_models_lane_has_no_deterministic_check(fakes, monkeypatch):
    def lane(name):
        ns = fakes.lane(name)
        if name == "app.models":
            del ns.corroborate
        return ns
    monkeypatch.setattr(pipeline, "_lane", lane)
    run = work()
    assert fakes.calls.count("bind") == 1 and run["state"] == "complete"


def test_fast_bind_follows_the_check_outcome(fakes):
    fakes.corroborated = ("barcode", "")
    work()
    assert fakes.calls.count("bind") == 1


def test_fast_bind_check_that_fails_hands_the_bind_to_carbon(fakes, monkeypatch):
    def corroborate(*args, **kwargs):
        raise TypeError("unexpected anchor shape")
    monkeypatch.setattr(fakes, "corroborate", corroborate)
    run = work()
    assert fakes.calls.count("bind") == 1 and run["state"] == "complete"
    assert [r["id"] for r in run["progress"]] == CARBON_ROWS


def test_failed_screen_hands_the_bind_to_carbon(fakes):
    fakes.screen_error = ModelCallError("screen", "gemini-decision-1", "timed out")
    run = work()
    assert fakes.calls == ["inspect", "catalog", "screen", "bind", "compare"]
    rows = rows_of(run)
    assert [r["id"] for r in run["progress"]] == FAST_ROWS
    assert rows["screen"]["status"] == "failed" and rows["bind"]["label"] == "Gemini 4 Carbon binds the exact product"
    assert rows["bind"]["ms"] == 6 and run["state"] == "complete" and run["target"]["identity_basis"] == "model_number"


def test_carbon_failure_after_an_unconfirmed_print_is_surfaced(fakes, monkeypatch):
    def bind(*args, **kwargs):
        raise ModelCallError("bind", "gemini-4-carbon", "HTTP 500")
    monkeypatch.setattr(fakes, "bind", bind)
    fakes.printed_p = 0.2
    run = work()
    rows = rows_of(run)
    assert run["state"] == "unavailable" and run["result"] is None
    assert rows["screen"]["status"] == "done" and rows["bind"]["status"] == "failed"
    assert run["error"]["message"] == "gemini-4-carbon could not complete the bind step: HTTP 500"


def overlap(fakes, monkeypatch):
    """Fake bind and screen that record whether the other one was running at the same time."""
    began = {"bind": threading.Event(), "screen": threading.Event()}
    seen = {}
    real_bind, real_screen = fakes.bind, fakes.screen

    def bind(*args, **kwargs):
        began["bind"].set()
        seen["bind_saw_screen"] = began["screen"].wait(0.5)
        return real_bind(*args, **kwargs)

    def screen(*args, **kwargs):
        began["screen"].set()
        seen["screen_saw_bind"] = began["bind"].wait(0.5)
        return real_screen(*args, **kwargs)

    monkeypatch.setattr(fakes, "bind", bind)
    monkeypatch.setattr(fakes, "screen", screen)
    return seen


def test_carbon_bind_and_screen_still_run_side_by_side(fakes, monkeypatch):
    monkeypatch.setenv("SF_FAST_BIND", "0")
    seen = overlap(fakes, monkeypatch)
    run = work()
    assert seen == {"bind_saw_screen": True, "screen_saw_bind": True} and run["state"] == "complete"


def test_fast_bind_lets_the_screen_answer_before_anything_is_decided(fakes, monkeypatch):
    seen = overlap(fakes, monkeypatch)
    run = work()
    assert seen == {"screen_saw_bind": False} and run["state"] == "complete"
    assert rows_of(run)["bind"]["label"] == "Printed model number binds the exact product"


def test_nothing_printed_goes_to_carbon_as_before(fakes):
    fakes.nothing_printed(bind_slot=0)
    run = work()
    assert fakes.calls.count("bind") == 1 and [r["id"] for r in run["progress"]] == CARBON_ROWS
    assert run["target"]["identity_basis"] == "model_number"


def test_unclear_photo_makes_no_screen_and_no_bind_call(fakes):
    fakes.decision.update({"pass": False, "confidence": 0.6})
    run = work()
    assert run["question"]["kind"] == "text" and "screen" not in fakes.calls and "bind" not in fakes.calls


# ---------------------------------------------------------------- estimate hook

class Estimator:
    """Stands in for app.estimate.build(run, ip)."""

    def __init__(self, out=DONE, error=None, hold=False):
        self.out, self.error = out, error
        self.gate = threading.Event()
        if not hold:
            self.gate.set()
        self.calls = []

    def __call__(self, run, ip, state=None):
        self.calls.append((run["run_id"], ip, copy.deepcopy(run)))
        self.gate.wait(5)
        if self.error:
            raise self.error
        return copy.deepcopy(self.out)


def estimate_of(run_id):
    return (store.get_run(run_id).get("result") or {}).get("estimate")


def estimated(run_id, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        estimate = estimate_of(run_id)
        if estimate and estimate.get("status") != "running":
            return estimate
        time.sleep(0.01)
    raise AssertionError("the estimate stayed running")


def called(estimator, timeout=5.0):
    deadline = time.time() + timeout
    while not estimator.calls and time.time() < deadline:
        time.sleep(0.01)
    assert estimator.calls, "build was never called"
    return estimator.calls[0]


def estimates_finished():
    for thread in threading.enumerate():
        if thread.name == "estimate":
            thread.join(5)
            assert not thread.is_alive()


def stored_text(run_id):
    with sqlite3.connect(store.DB_PATH) as conn:
        return conn.execute("SELECT doc FROM runs WHERE run_id=?", (run_id,)).fetchone()[0]


def work_as(ip, note=""):
    run_id = make_run(note)
    pipeline._run_hints.put(run_id, ip)
    pipeline._work(run_id, None)
    return run_id


def test_no_estimate_key_at_all_when_the_lane_is_absent(fakes):
    run = work()
    assert run["state"] == "complete" and run["result"]["winners"] and "estimate" not in run["result"]


def test_broken_estimate_lane_means_no_estimate_key_and_the_run_is_untouched(fakes, monkeypatch):
    def lane(name):
        if name == "app.estimate":
            raise SyntaxError("half-written module")
        return fakes.lane(name)
    monkeypatch.setattr(pipeline, "_lane", lane)
    run = work()
    assert run["state"] == "complete" and run["error"] is None and "estimate" not in run["result"]


def test_estimate_lane_without_build_means_no_estimate_key(fakes, monkeypatch):
    monkeypatch.setattr(pipeline, "_lane", lambda name: object() if name == "app.estimate" else fakes.lane(name))
    assert "estimate" not in work()["result"]


def test_estimate_can_be_switched_off_with_SF_ESTIMATE_0(fakes, monkeypatch):
    fakes.estimate = Estimator()
    monkeypatch.setenv("SF_ESTIMATE", "0")
    run_id = work_as(VISITOR)
    run = store.get_run(run_id)
    assert run["state"] == "complete" and "estimate" not in run["result"] and fakes.estimate.calls == []
    assert pipeline._run_hints.peek(run_id) is None
    monkeypatch.setenv("SF_ESTIMATE", "1")
    assert estimated(work_as(VISITOR)) == DONE


def test_winner_is_answered_first_and_the_estimate_follows_in_the_background(fakes):
    fakes.estimate = Estimator(hold=True)
    run_id = work_as(VISITOR)
    first = store.get_run(run_id)
    assert first["state"] == "complete" and first["_ended_ms"] and first["result"]["status"] == "single_offer"
    assert first["result"]["estimate"] == {"status": "running", "estimate": True}
    got_id, got_ip, got_run = called(fakes.estimate)
    assert (got_id, got_ip) == (run_id, VISITOR)
    assert got_run["state"] == "complete" and got_run["result"]["winners"][0]["seller_name"] == "Test Seller"
    assert estimate_of(run_id) == {"status": "running", "estimate": True}
    elapsed = public(first)["elapsed_ms"]
    fakes.estimate.gate.set()
    assert estimated(run_id) == DONE
    last = store.get_run(run_id)
    assert last["state"] == "complete" and last["revision"] == first["revision"]
    assert public(last)["elapsed_ms"] == elapsed and last["_ended_ms"] == first["_ended_ms"]
    assert {k: v for k, v in last["result"].items() if k != "estimate"} == \
        {k: v for k, v in first["result"].items() if k != "estimate"}
    assert len(fakes.estimate.calls) == 1


def test_partial_run_with_a_winner_is_estimated_too(fakes):
    fakes.source_status = "limited"
    fakes.estimate = Estimator()
    run_id = work_as(VISITOR)
    assert store.get_run(run_id)["state"] == "partial" and estimated(run_id)["status"] == "done"


def test_estimate_is_marked_an_estimate_whatever_the_lane_returns(fakes):
    fakes.estimate = Estimator(out={k: v for k, v in DONE.items() if k != "estimate"})
    assert estimated(work_as(VISITOR))["estimate"] is True


@pytest.mark.parametrize("scenario", ["question", "no_catalog_product", "no_winner", "catalog_down", "model_down"])
def test_no_winner_means_no_estimate(fakes, scenario):
    fakes.estimate = Estimator()
    if scenario == "question":
        fakes.nothing_printed()
    elif scenario == "no_catalog_product":
        fakes.anchors = []
    elif scenario == "no_winner":
        fakes.winners = []
    elif scenario == "catalog_down":
        fakes.catalog_error = TimeoutError("catalog")
    else:
        fakes.inspect_error = ModelCallError("view", "gemini-4-neon", "HTTP 503")
    run_id = work_as(VISITOR)
    run = store.get_run(run_id)
    assert run["state"] in ("needs_detail", "complete", "unavailable")
    assert "estimate" not in (run["result"] or {}) and fakes.estimate.calls == []
    assert pipeline._run_hints.peek(run_id) == (VISITOR if scenario == "question" else None)


def test_estimate_after_the_buyer_picks_uses_the_hint_kept_through_the_question(fakes):
    fakes.estimate = Estimator()
    fakes.nothing_printed()
    run_id = work_as(VISITOR)
    assert store.get_run(run_id)["state"] == "needs_detail" and fakes.estimate.calls == []
    run = answer(run_id, choice=UPID)
    assert run["state"] == "complete" and run["target"]["identity_basis"] == "buyer_choice"
    assert estimated(run_id) == DONE and called(fakes.estimate)[1] == VISITOR
    assert pipeline._run_hints.peek(run_id) is None


def test_visitor_address_is_used_once_and_never_stored(fakes):
    fakes.estimate = Estimator()
    run_id = work_as(VISITOR)
    assert estimated(run_id) == DONE and called(fakes.estimate)[1] == VISITOR
    assert pipeline._run_hints.peek(run_id) is None
    assert VISITOR not in stored_text(run_id) and VISITOR not in str(public(store.get_run(run_id)))


def test_run_without_a_hint_is_estimated_with_no_address(fakes):
    fakes.estimate = Estimator()
    run_id = work_as(None)
    assert estimated(run_id) == DONE and called(fakes.estimate)[1] is None


def test_failed_estimate_is_unavailable_with_a_safe_note_and_leaks_nothing(fakes, capsys):
    fakes.estimate = Estimator(error=RuntimeError(f"GET https://ipwho.is/{VISITOR} timed out /home/secret"))
    run_id = work_as(VISITOR)
    assert estimated(run_id) == {"status": "unavailable", "estimate": True,
                                 "note": "Tax and shipping could not be estimated just now."}
    run = store.get_run(run_id)
    assert run["state"] == "complete" and run["error"] is None and run["result"]["status"] == "single_offer"
    printed = capsys.readouterr()
    assert VISITOR not in printed.err + printed.out and "secret" not in printed.err + printed.out
    assert "RuntimeError" in printed.err and VISITOR not in stored_text(run_id) and "secret" not in stored_text(run_id)


@pytest.mark.parametrize("out", [None, "done", {}, {"status": "running", "estimate": True}, {"status": "ok"},
                                 {**DONE, "note": f"looked up {VISITOR}"}, {**DONE, "region": {"ip": VISITOR}},
                                 {**DONE, "tax": {1, 2}}])
def test_estimate_that_is_not_a_final_object_or_carries_the_address_is_unavailable(fakes, out):
    fakes.estimate = Estimator(out=out)
    run_id = work_as(VISITOR)
    assert estimated(run_id) == {"status": "unavailable", "estimate": True,
                                 "note": "Tax and shipping could not be estimated just now."}
    assert VISITOR not in stored_text(run_id)


def test_lane_reported_unavailable_estimate_is_kept_as_returned(fakes):
    out = {"status": "unavailable", "estimate": True, "region": None, "tax": None, "shipping": {"status": "unknown"},
           "total_cents": None, "note": "No winning offer to estimate."}
    fakes.estimate = Estimator(out=out)
    assert estimated(work_as(VISITOR)) == out


RECEIPT = {"job": "shipping_policy", "model": "gemini-4-carbon", "id": "s", "ms": 8}
WITH_RECEIPT = {**DONE, "shipping": {**DONE["shipping"], "receipt": RECEIPT}}


@pytest.fixture
def estimate_attach():
    """The estimate lane's own attach(run, estimate): plain code, no call is made in it."""
    return pytest.importorskip("app.estimate").attach


def test_estimate_lanes_attach_lists_the_policy_read_receipt_once(fakes, estimate_attach):
    fakes.estimate, fakes.attach = Estimator(out=WITH_RECEIPT), estimate_attach
    run_id = work_as(VISITOR)
    assert estimated(run_id) == WITH_RECEIPT
    run = store.get_run(run_id)
    assert [r["job"] for r in run["receipts"]["models"]] == ["view", "gate", "screen", "shipping_policy"]
    run["result"]["estimate"] = {"status": "running", "estimate": True}
    store.save_run(run)
    pipeline._save_estimate(run_id, run["revision"], WITH_RECEIPT, estimate_attach)
    after = store.get_run(run_id)
    assert after["result"]["estimate"] == WITH_RECEIPT and after["receipts"]["models"].count(RECEIPT) == 1


def test_estimate_without_a_model_call_adds_no_receipt(fakes, estimate_attach):
    fakes.estimate, fakes.attach = Estimator(), estimate_attach
    run_id = work_as(VISITOR)
    assert estimated(run_id) == DONE
    assert [r["job"] for r in store.get_run(run_id)["receipts"]["models"]] == ["view", "gate", "screen"]


def test_failed_estimate_goes_through_attach_without_a_receipt(fakes, estimate_attach):
    fakes.estimate, fakes.attach = Estimator(error=RuntimeError("boom")), estimate_attach
    run_id = work_as(VISITOR)
    assert estimated(run_id)["status"] == "unavailable"
    assert [r["job"] for r in store.get_run(run_id)["receipts"]["models"]] == ["view", "gate", "screen"]


def test_attach_that_fails_still_leaves_the_estimate_written(fakes, capsys):
    def attach(run, estimate):
        raise KeyError("receipts")
    fakes.estimate, fakes.attach = Estimator(out=WITH_RECEIPT), attach
    run_id = work_as(VISITOR)
    assert estimated(run_id) == WITH_RECEIPT
    assert "was not attached: KeyError" in capsys.readouterr().err


def test_lane_without_attach_gets_the_estimate_written_plainly(fakes):
    fakes.estimate = Estimator(out=WITH_RECEIPT)
    run_id = work_as(VISITOR)
    assert estimated(run_id) == WITH_RECEIPT
    assert [r["job"] for r in store.get_run(run_id)["receipts"]["models"]] == ["view", "gate", "screen"]


def test_build_cannot_change_the_stored_run(fakes):
    def build(run, ip):
        run["result"]["winners"].clear()
        run["state"] = "unavailable"
        return copy.deepcopy(DONE)
    fakes.estimate = build
    run_id = work_as(VISITOR)
    assert estimated(run_id) == DONE
    run = store.get_run(run_id)
    assert run["state"] == "complete" and len(run["result"]["winners"]) == 1


def test_late_estimate_never_overwrites_a_newer_revision(fakes):
    fakes.estimate = Estimator(hold=True)
    run_id = work_as(VISITOR)
    called(fakes.estimate)
    newer = store.get_run(run_id)
    newer["revision"] += 1
    newer["note"] = "written by the newer revision"
    store.save_run(newer)
    fakes.estimate.gate.set()
    estimates_finished()
    run = store.get_run(run_id)
    assert run["revision"] == 2 and run["note"] == "written by the newer revision"
    assert run["result"]["estimate"] == {"status": "running", "estimate": True}


def test_late_estimate_never_overwrites_the_state_the_buyer_chose(fakes):
    fakes.estimate = Estimator(hold=True)
    run_id = work_as(VISITOR)
    called(fakes.estimate)
    chosen = {**DONE, "region": {"state": "CA", "name": "California", "source": "buyer"}}
    run = store.get_run(run_id)
    run["result"]["estimate"] = chosen
    store.save_run(run)
    fakes.estimate.gate.set()
    estimates_finished()
    assert estimate_of(run_id) == chosen


def test_late_estimate_is_not_written_onto_a_closed_run(fakes):
    fakes.estimate = Estimator(hold=True)
    run_id = work_as(VISITOR)
    called(fakes.estimate)
    run = store.get_run(run_id)
    run["_closed"] = run["revision"]
    store.save_run(run)
    fakes.estimate.gate.set()
    estimates_finished()
    assert estimate_of(run_id) == {"status": "running", "estimate": True}


def test_slow_estimate_is_stopped_with_a_safe_note_and_its_late_answer_is_dropped(fakes, monkeypatch):
    monkeypatch.setattr(pipeline, "ESTIMATE_LIMIT_S", 0.05)
    fakes.estimate = Estimator(hold=True)
    run_id = work_as(VISITOR)
    slow = {"status": "unavailable", "estimate": True,
            "note": "The tax and shipping estimate took too long and was stopped."}
    assert estimated(run_id) == slow
    fakes.estimate.gate.set()
    estimates_finished()
    assert estimate_of(run_id) == slow


def test_restart_closes_an_estimate_that_was_still_running(fakes):
    done = new_run("")
    done.update(state="complete", result={"status": "winner", "winners": [{"seller": "s"}],
                                          "estimate": {"status": "running", "estimate": True}})
    store.create_run(done, "s", b"img")
    settled = new_run("")
    settled.update(state="complete", result={"status": "winner", "winners": [{"seller": "s"}], "estimate": dict(DONE)})
    store.create_run(settled, "s", b"img")
    assert pipeline.recover_interrupted() == 0
    after = store.get_run(done["run_id"])
    assert after["state"] == "complete" and after["result"]["winners"] == [{"seller": "s"}]
    assert after["result"]["estimate"] == {
        "status": "unavailable", "estimate": True,
        "note": "The tax and shipping estimate was interrupted by a server restart."}
    assert store.get_run(settled["run_id"])["result"]["estimate"] == DONE


def test_estimate_failure_in_the_final_save_path_leaves_no_running_estimate(fakes, monkeypatch):
    fakes.estimate = Estimator()
    real_save, saves = pipeline.Steps.save, []

    def save(self):
        saves.append(self.run["state"])
        if self.run["state"] == "complete" and (self.run.get("result") or {}).get("estimate"):
            raise sqlite3.OperationalError("disk I/O error")
        real_save(self)
    monkeypatch.setattr(pipeline.Steps, "save", save)
    run_id = work_as(VISITOR)
    run = store.get_run(run_id)
    assert run["state"] == "unavailable" and run["error"]["code"] == "internal"
    assert "estimate" not in (run["result"] or {}) and fakes.estimate.calls == []


# ---------------------------------------------------------------- the visitor hint

def test_start_keeps_the_given_hint_for_the_estimate(fakes):
    fakes.estimate = Estimator()
    run_id = make_run()
    pipeline.start(run_id, VISITOR)
    assert estimated(run_id) == DONE and called(fakes.estimate)[1] == VISITOR


def test_start_without_a_hint_uses_the_owner_sessions_then_the_current_requests(fakes):
    fakes.estimate = Estimator()
    marker = pipeline.VISITOR.set("198.51.100.20")
    try:
        first = make_run()
        pipeline.start(first)
        pipeline.remember_visitor("session-a", VISITOR)
        second = make_run()
        pipeline.start(second)
    finally:
        pipeline.VISITOR.reset(marker)
        pipeline._session_hints.take("session-a")
    assert estimated(first) == DONE and estimated(second) == DONE
    assert {run_id: ip for run_id, ip, _ in fakes.estimate.calls} == {first: "198.51.100.20", second: VISITOR}


def test_timeout_guard_drops_the_hint(fakes, monkeypatch):
    monkeypatch.setattr(pipeline, "RUN_LIMIT_S", 0.1)
    fakes.inspect_gate = threading.Event()
    run_id = make_run()
    pipeline.start(run_id, VISITOR)
    assert pipeline._run_hints.peek(run_id) == VISITOR
    deadline = time.time() + 5
    while store.get_run(run_id)["state"] != "unavailable" and time.time() < deadline:
        time.sleep(0.02)
    assert store.get_run(run_id)["error"]["code"] == "timeout" and pipeline._run_hints.peek(run_id) is None
    fakes.inspect_gate.set()


def test_hints_are_bounded_short_lived_and_taken_once(monkeypatch):
    hints = pipeline._Hints(limit=2, ttl_s=10.0)
    hints.put("a", "192.0.2.1")
    hints.put("b", "192.0.2.2")
    hints.put("c", "192.0.2.3")
    assert len(hints) == 2 and hints.peek("a") is None and hints.peek("b") == "192.0.2.2"
    hints.put("", "192.0.2.4")
    hints.put("d", None)
    assert len(hints) == 2 and hints.peek("d") is None and hints.peek(None) is None
    assert hints.take("b") == "192.0.2.2" and hints.take("b") is None and len(hints) == 1
    clock = [1000.0]
    monkeypatch.setattr(pipeline.time, "monotonic", lambda: clock[0])
    aged = pipeline._Hints(limit=5, ttl_s=10.0)
    aged.put("old", "192.0.2.5")
    clock[0] += 10.5
    assert aged.peek("old") is None and aged.take("old") is None
    aged.put("old", "192.0.2.5")
    clock[0] += 11
    aged.put("new", "192.0.2.6")
    assert len(aged) == 1 and aged.peek("new") == "192.0.2.6"
