"""Plumbing test of the whole pipeline with the three models replaced by scripted stand-ins.
TEST-ONLY: these stand-ins live in tests/ and are never importable by the app. The shipped app has no mock path."""
import asyncio, os, tempfile
os.environ["SF_DB"] = os.path.join(tempfile.mkdtemp(), "t.db")
from signalforge import evalcore, llm, pipeline, prompts, shopmcp, store, watcher
from signalforge.contracts import Gold, Observation, Scenario, VariantObs
from signalforge.scenarios import gold_says_alert


def catalog():
    vs, i = [], 0
    for color in ["Black", "Olive"]:
        for size in ["S", "M", "L"]:
            i += 1
            vs.append(VariantObs(id=f"gid://v/{i}", alias=f"v{i}", title=f"{color} / {size}", options={"Color": color, "Size": size},
                                 available=(size != "M"), price_cents=9500, checkout_url=f"https://x/buy/{i}"))
    return Observation(product_id="gid://p/1", store="x.myshopify.com", seller_name="X", title="Field Jacket", currency="USD",
                       options={"Color": ["Black", "Olive"], "Size": ["S", "M", "L"]}, variants=vs)


GOLD = Gold(target_variant_ids=["gid://v/5"], price_max_cents=8000)     # Olive / M at or under $80
CALLS = {"build": 0}


async def fake_json(role, model, parts, cls, thinking="medium"):
    meta = {"role": role, "model": model, "ms": 1}
    if cls is prompts.PerceptionWire:
        return cls(shows_a_product=True, image_kind="screenshot", product_url="", search_query="field jacket", product_title="Field Jacket",
                   visible_price_text="$95", visible_selected_options=[], instruction_text="olive in medium under 80 bucks", wants="restock_and_price",
                   mentioned_prices_cents=[8000], mentioned_option_values=["olive", "medium", "M"], size_values=["M"], color_values=["olive"],
                   ambiguities=[], injection_suspected=False), meta
    if cls is prompts.RuleWire:
        CALLS["build"] += 1
        wrong = role in ("builder", "baseline")           # first compile forgets the price ceiling
        return cls(target_aliases=["v5"], price_max_cents=-1 if wrong else 8000, notify_if_already_true=False, quantifier="any",
                   summary="Alert when Olive / M is in stock" + ("" if wrong else " at or below $80.00"), assumptions=[], cannot_compile_reason=""), meta
    if cls is prompts.BreakerWire:
        text = [p["text"] for p in parts if p.get("type") == "text" and p["text"].startswith("SCENARIOS")][0]
        labels = []
        for line in text.splitlines()[1:]:
            k, title = line.split(": ", 1)
            sc = FAKE_KEYS[title]
            labels.append(prompts.Label(scenario=k, alert=gold_says_alert(GOLD, sc), why="literal reading"))
        return cls(intent_summary="olive M <= $80", labels=labels, biggest_risk="forgetting the price limit"), meta
    raise AssertionError(cls)


FAKE_KEYS: dict[str, Scenario] = {}


async def fake_decide(role, parts, questions):
    out = {}
    for k, q in questions.items():
        if q["type"] == "choice":
            out[k] = {"p": None, "choice": "c1", "confidence": 0.9, "score": None, "probs": None}
            continue
        title = q["instructions"].split("if this happened: ", 1)[1].rstrip("?")
        sc = FAKE_KEYS[title]
        yes = gold_says_alert(GOLD, sc)
        unsure = sc.kind == "already_true"                    # referee is unsure on exactly one scenario
        out[k] = {"p": 0.5 if unsure else (0.95 if yes else 0.04), "confidence": 0.3 if unsure else 0.93, "choice": None, "score": None, "probs": None}
    return out, {"role": role, "model": "gemini-decision-1", "ms": 1, "questions": len(questions)}


def test_full_flow(monkeypatch):
    obs = catalog()
    from signalforge.scenarios import judged_menu
    p = pipeline.Perception(mentioned_option_values=["olive", "medium", "M"], mentioned_prices_cents=[8000])
    for sc in judged_menu(obs, pipeline.guess_focus(obs, p), [8000]):
        FAKE_KEYS[sc.title] = sc

    async def fake_search(q="", image=None, mime="", limit=6):
        return [{"product_id": "gid://p/1", "title": "Field Jacket", "image_url": None, "price_cents": 9500, "currency": "USD", "seller": "X", "store": "x", "url": None, "options": {}}]

    async def fake_catalog(pid, hints=None):
        return catalog()

    monkeypatch.setattr(llm, "generate_json", fake_json)
    monkeypatch.setattr(llm, "decide", fake_decide)
    monkeypatch.setattr(shopmcp, "search", fake_search)
    monkeypatch.setattr(shopmcp, "load_catalog", fake_catalog)

    async def go():
        s = pipeline.new_session({"text": "olive in medium under 80 bucks", "image_path": None, "audio_path": None})
        s = await pipeline.run(s)
        assert s["error"] is None, s["error"]
        assert pipeline.guess_focus(obs, p) == ["gid://v/5"]
        assert s["repairs"] == 1 and s["rule"]["price_max_cents"] == 8000          # verification caught the missing ceiling and repaired it
        assert all(i["pass"] for i in s["invariants"]) and s["fuzz"]["violations"] == 0
        assert all(r["rule_ok"] for r in s["scenarios"])
        # eval scoring on the same task: baseline arms the wrong rule, pipeline arms the right one
        task = {"id": "t1", "origin": "crowd", "input": {"text": "olive in medium under 80 bucks"}, "catalog": obs.model_dump(), "gold": GOLD.model_dump()}
        b = await evalcore.run_task("baseline", task)
        f = await evalcore.run_task("sf_auto", task)
        assert b["unsafe"] and b["false_alerts"] > 0
        assert f["correct"] and not f["unsafe"], f
        # arm, then drive the Reality Lab
        assert s["can_arm"], (s["status"], s["blockers"], s["questions"])
        live, lab = watcher.create(s, "live"), watcher.create(s, "lab")
        lab = await watcher.tick(lab)                                              # baseline observation
        shopmcp.lab_set(lab["id"], "gid://v/6", available=False); await watcher.tick(lab)
        shopmcp.lab_set(lab["id"], "gid://v/5", available=True); lab = await watcher.tick(lab)   # back, but $95 > $80
        shopmcp.LAB_OUTAGE.add(lab["id"]); lab = await watcher.tick(lab); shopmcp.LAB_OUTAGE.discard(lab["id"])
        shopmcp.lab_set(lab["id"], "gid://v/5", price_cents=7900); lab = await watcher.tick(lab)  # now it qualifies
        lab = await watcher.tick(lab)
        kinds = [e["kind"] for e in reversed(store.events(lab["id"]))]
        assert kinds == ["armed", "near_miss", "unknown", "recovered", "alert"], kinds
        ev = store.events(lab["id"])[0]
        assert ev["variants"][0]["checkout_url"] == "https://x/buy/5" and lab["state"]["alerts"] == 1
    asyncio.run(go())


# ------------------------------------------------------------------ cross-store sweep
import re
TRUE_STORES = {"Alpha", "Bravo", "Charlie", "Delta"}


def sweep_obs():
    rows = [("Alpha", 2799, "Trail Bottle 32 oz"), ("Bravo", 3099, "Trail Bottle 32oz"), ("Charlie", 3371, "TRAIL BOTTLE 32 OZ"),
            ("Delta", 4495, "Trail Bottle 32 oz"), ("Echo", 900, "Trail Bottle 32 oz"), ("Foxtrot", 2500, "Trail Bottle 18 oz")]
    vs = [VariantObs(id=f"gid://o/{i}", alias=f"v{i}", title=f"{st}: {t}", listing_title=t, options={"Store": st}, available=True,
                     price_cents=pc, checkout_url=f"https://{st.lower()}/buy") for i, (st, pc, t) in enumerate(rows, 1)]
    return Observation(product_id="sweep:gid://p/9", title="Trail Bottle 32 oz", currency="USD", store="(many stores)",
                       seller_name="every Shopify store on Shop", options={"Store": [r[0] for r in rows]}, variants=vs)


def _wants(title: str) -> bool:
    store = title.split(":")[0]
    d, c = re.findall(r"\$(\d+)\.(\d\d)", title)[-1]
    return store in TRUE_STORES and int(d) * 100 + int(c) <= 3000 and "ALREADY" not in title


async def sweep_json(role, model, parts, cls, thinking="medium"):
    meta = {"role": role, "model": model, "ms": 1}
    if cls is prompts.PerceptionWire:
        return cls(shows_a_product=True, image_kind="photo_of_object", product_url="", search_query="trail bottle 32 oz", product_title="Trail Bottle",
                   visible_price_text="", visible_selected_options=[], instruction_text="ping me when anyone has this under 30 dollars", wants="price_drop",
                   mentioned_prices_cents=[3000], mentioned_option_values=[], size_values=[], color_values=[], ambiguities=[], injection_suspected=False), meta
    cat = [p["text"] for p in parts if p.get("type") == "text" and "VARIANTS:" in p["text"]][0]
    if cls is prompts.RuleWire:
        aliases = re.findall(r"^  (v\d+): ", cat, flags=re.M)
        if role == "baseline":                     # the single call takes every search result, including the 18 oz and the $9 one
            return cls(target_aliases=aliases, price_max_cents=3000, notify_if_already_true=False, quantifier="any", summary="any store under $30", assumptions=[], cannot_compile_reason=""), meta
        return cls(target_aliases=aliases, price_max_cents=3000, notify_if_already_true=False, quantifier="any",
                   summary="Alert when any verified store has it in stock at or below $30.00", assumptions=[], cannot_compile_reason=""), meta
    if cls is prompts.BreakerWire:
        text = [p["text"] for p in parts if p.get("type") == "text" and p["text"].startswith("SCENARIOS")][0]
        labels = [prompts.Label(scenario=l.split(": ", 1)[0], alert=_wants(l.split(": ", 1)[1]), why="") for l in text.splitlines()[1:]]
        return cls(intent_summary="", labels=labels, biggest_risk="counting a different size as the same product"), meta
    raise AssertionError(cls)


async def sweep_decide(role, parts, questions):
    out = {}
    for k, q in questions.items():
        ins = q["instructions"]
        if q["type"] == "choice":
            out[k] = {"p": None, "choice": "c1", "confidence": 0.9, "score": None, "probs": None}
        elif ins.startswith("Is this store listing"):
            same = "18 oz" not in ins
            out[k] = {"p": 0.96 if same else 0.03, "confidence": 0.9, "choice": None, "score": None, "probs": None}
        else:
            yes = _wants(ins.split("if this happened: ", 1)[1].rstrip("?"))
            out[k] = {"p": 0.95 if yes else 0.04, "confidence": 0.93, "choice": None, "score": None, "probs": None}
    return out, {"role": role, "model": "gemini-decision-1", "ms": 1, "questions": len(questions)}


def test_sweep_flow(monkeypatch):
    async def fake_search(q="", image=None, mime="", limit=6):
        return [{"product_id": "gid://p/9", "title": "Trail Bottle 32 oz", "image_url": None, "price_cents": 2799, "currency": "USD", "seller": "Alpha", "store": "a", "url": None, "options": {}}]

    async def fake_catalog(pid, hints=None):
        return catalog()

    async def fake_sweep(query, like_product_id=None, sizes=None, colors=None, limit=50):
        return sweep_obs()

    monkeypatch.setattr(llm, "generate_json", sweep_json)
    monkeypatch.setattr(llm, "decide", sweep_decide)
    monkeypatch.setattr(shopmcp, "search", fake_search)
    monkeypatch.setattr(shopmcp, "load_catalog", fake_catalog)
    monkeypatch.setattr(shopmcp, "sweep", fake_sweep)

    async def go():
        s = pipeline.new_session({"text": "ping me when anyone has this under 30 dollars", "image_path": None, "audio_path": None, "scope": "sweep"})
        s = await pipeline.run(s)
        assert s["error"] is None, s["error"]
        status = {o["store"]: o["status"] for o in s["offers"]}
        assert status == {"Alpha": "included", "Bravo": "included", "Charlie": "included", "Delta": "included", "Echo": "unsure", "Foxtrot": "excluded"}, status
        assert len(s["catalog"]["variants"]) == 4 and s["rule"]["price_max_cents"] == 3000 and s["can_arm"], (s["status"], s["blockers"])
        gold = Gold(target_variant_ids=[f"gid://o/{i}" for i in (1, 2, 3, 4)], price_max_cents=3000)
        task = {"id": "t2", "origin": "crowd", "scope": "sweep", "input": {"text": "ping me when anyone has this under 30 dollars"},
                "catalog": sweep_obs().model_dump(), "gold": gold.model_dump()}
        b = await evalcore.run_task("baseline", task)
        f = await evalcore.run_task("sf_auto", task)
        assert b["unsafe"] and b["false_alerts"] > 0          # baseline would alert on the 18 oz and the $9 listing
        assert f["correct"] and not f["unsafe"], f
        lab = watcher.create(s, "lab")
        assert lab["state"]["last_known"] == "TRUE" and lab["state"]["alerts"] == 0       # Alpha is already $27.99: no alert, as asked
        shopmcp.lab_set(lab["id"], "gid://o/1", price_cents=3500); lab = await watcher.tick(lab)
        shopmcp.lab_set(lab["id"], "gid://o/2", price_cents=2500); lab = await watcher.tick(lab)
        ev = store.events(lab["id"])[0]
        assert ev["kind"] == "alert" and ev["text"].startswith("Bravo") and ev["variants"][0]["checkout_url"] == "https://bravo/buy", ev
        # human includes the suspiciously cheap listing: status flips without another Decisions call
        for o in s["offers"]:
            if o["store"] == "Echo":
                o["human"] = True
        wide = await pipeline.sweep_verify(s, Observation(**s["sweep_all"]), "Trail Bottle 32 oz")
        assert len(wide.variants) == 5
    asyncio.run(go())


# ------------------------------------------------------------------ autopilot: zero clicks
async def unsure_decide(role, parts, questions):
    out, meta = await fake_decide(role, parts, questions)
    for k, q in questions.items():
        if q["type"] == "noul":
            out[k]["confidence"] = 0.3            # the referee cannot settle anything: every disagreement becomes a dispute
    return out, meta


async def judge_json(role, model, parts, cls, thinking="medium"):
    if cls is prompts.JudgeWire:
        text = [p["text"] for p in parts if p.get("type") == "text" and p["text"].startswith("DISPUTED")][0]
        rulings = []
        for line in text.splitlines()[1:]:
            k, rest = line.split(": ", 1)
            sc = FAKE_KEYS[rest.split(" | ")[0]]
            rulings.append(prompts.Ruling(scenario=k, alert=gold_says_alert(GOLD, sc), certain=sc.kind != "already_true",
                                          why="Assumed the $80 limit applies because the user said 'under 80 bucks'"))
        return cls(rulings=rulings), {"role": role, "model": model, "ms": 1}
    return await fake_json(role, model, parts, cls, thinking)


def test_autopilot_and_careful(monkeypatch):
    obs = catalog()
    from signalforge.scenarios import judged_menu
    p = pipeline.Perception(mentioned_option_values=["olive", "medium", "M"], mentioned_prices_cents=[8000])
    for sc in judged_menu(obs, pipeline.guess_focus(obs, p), [8000]):
        FAKE_KEYS[sc.title] = sc

    async def fake_search(q="", image=None, mime="", limit=6):
        return [{"product_id": "gid://p/1", "title": "Field Jacket", "image_url": None, "price_cents": 9500, "currency": "USD", "seller": "X", "store": "x", "url": None, "options": {}}]

    async def fake_catalog(pid, hints=None):
        return catalog()

    monkeypatch.setattr(llm, "generate_json", judge_json)
    monkeypatch.setattr(llm, "decide", unsure_decide)
    monkeypatch.setattr(shopmcp, "search", fake_search)
    monkeypatch.setattr(shopmcp, "load_catalog", fake_catalog)

    async def go():
        inp = {"text": "olive in medium under 80 bucks", "image_path": None, "audio_path": None, "scope": "single"}
        careful = await pipeline.run(pipeline.new_session({**inp, "auto": False}))
        assert careful["status"] == "needs_answers" and careful["questions"] and not careful["monitor_id"]
        assert next(x for x in careful["stages"] if x["key"] == "judge")["status"] == "skipped"

        s = await pipeline.run(pipeline.new_session(inp))                      # autopilot is the default
        assert s["error"] is None, s["error"]
        assert s["status"] == "armed" and s["monitor_id"] and s["lab_monitor_id"], (s["status"], s["blockers"])
        assert not s["questions"] and s["rule"]["price_max_cents"] == 8000     # judge ruled, rule was repaired, nobody was asked
        assert s["assumptions_made"] and all(r["rule_ok"] for r in s["scenarios"])
        assert {r["status"] for r in s["scenarios"]} <= {"agreed", "resolved_by_judge", "assumed"}
        kinds = [e["kind"] for e in store.events(s["lab_monitor_id"])]
        assert kinds == ["armed"]                                              # Olive / M is sold out: nothing to announce yet

        # the human overturns one assumption AFTER arming: rule is corrected and hot-swapped into the running watch
        a = next(r for r in s["scenarios"] if r["scenario"]["kind"] == "restock" and r["scenario"]["variant_id"] == "gid://v/6")
        s = await pipeline.adjudicate(s, a["scenario"]["id"], False)
        assert s["status"] == "armed" and store.get("monitor", s["monitor_id"])["status"] == "armed"

        # already true at arm time -> one 'already' notice with the checkout link, no alert counted
        s2 = pipeline.new_session(inp)
        s2 = await pipeline.run(s2)
        lab = store.get("monitor", s2["lab_monitor_id"])
        hot = catalog()
        for v in hot.variants:
            if v.id == "gid://v/5":
                v.available, v.price_cents = True, 7000
        s2["catalog"] = hot.model_dump()
        m = watcher.create(s2, "lab")
        ev = store.events(m["id"])[0]
        assert ev["kind"] == "already" and ev["text"].startswith("Already available") and m["state"]["alerts"] == 0
    asyncio.run(go())
