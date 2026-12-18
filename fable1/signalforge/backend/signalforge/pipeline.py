"""SHOW -> FIND -> BUILD || BREAK || REFEREE -> CONSENSUS -> REPAIR -> PROVE -> (human) ARM.

Three independent witnesses judge every concrete what-if scenario:
  rule    : Neon's compiled rule, EXECUTED by the deterministic engine
  breaker : Carbon's direct judgement from the raw evidence (never sees the rule)
  referee : Decision 1's calibrated probability for the same question
Agreement pins the scenario. Disagreement is settled by a confident referee, else by ONE click from the human.
The human never reads a rule; they answer concrete what-ifs, and only where the models disagree.
"""
from __future__ import annotations
import asyncio, re, time, uuid
from . import llm, prompts, shopmcp, store, watcher
from .contracts import Observation, Perception, Rule, Scenario, ScenarioResult, Witness
from .engine import money
from .scenarios import judged_menu, restock, rule_says_alert, run_invariants
from .fuzz import fuzz

TAU = 0.75            # referee confidence needed to settle a dispute without a human
PICK_TAU = 0.75       # confidence needed to auto-pick a product among search candidates
MAX_REPAIRS = 2
STAGES = [("perceive", "Read the image and the request", "gemini-4-neon"),
          ("find", "Find the exact product on Shop", "shop.dev + gemini-decision-1"),
          ("catalog", "Load every variant, live", "shop.dev"),
          ("sweep", "Same product in every store", "shop.dev + gemini-decision-1"),
          ("build", "Compile the watch rule", "gemini-4-neon"),
          ("break", "Independent adversarial labels", "gemini-4-carbon"),
          ("referee", "Calibrated vote on every what-if", "gemini-decision-1"),
          ("consensus", "Execute rule, compare witnesses, repair", "engine + gemini-4-neon"),
          ("judge", "Appeal: settle what the witnesses could not", "gemini-4-carbon"),
          ("prove", "Invariants and fuzzing", "engine")]


def new_session(inp: dict) -> dict:
    s = {"id": uuid.uuid4().hex[:10], "created_at": time.time(), "status": "running", "input": inp,
         "stages": [{"key": k, "label": l, "model": m, "status": "pending", "ms": 0, "note": ""} for k, l, m in STAGES],
         "perception": None, "candidates": [], "candidate_vote": None, "product": None, "catalog": None,
         "rule": None, "rule_summary": "", "assumptions": [], "repairs": 0, "scenarios": [], "invariants": [],
         "scope": inp.get("scope") or "single", "offers": [], "sweep_all": None,
         "auto": inp.get("auto", True), "auto_arm": inp.get("auto_arm", True), "assumptions_made": [], "picked_confidence": None,
         "fuzz": None, "sandbox": None, "questions": [], "blockers": [], "trace": [], "can_arm": False,
         "ask": "", "monitor_id": None, "lab_monitor_id": None, "error": None}
    store.put("session", s["id"], s)
    return s


def save(s: dict) -> None:
    store.put("session", s["id"], s)


class Stage:
    def __init__(self, s: dict, key: str):
        self.s, self.st = s, next(x for x in s["stages"] if x["key"] == key)

    def __enter__(self):
        self.t = time.time()
        self.st["status"] = "running"
        save(self.s)
        return self.st

    def __exit__(self, et, ev, tb):
        self.st["ms"] = int((time.time() - self.t) * 1000)
        if et is None:
            if self.st["status"] == "running":
                self.st["status"] = "done"
        else:
            self.st["status"], self.st["note"] = "error", str(ev)[:300]
        save(self.s)
        return False


def _read(path: str | None) -> bytes | None:
    if not path:
        return None
    with open(path, "rb") as f:
        return f.read()


def evidence_parts(inp: dict) -> list:
    """The raw evidence, identically for every model."""
    parts = []
    img, aud = _read(inp.get("image_path")), _read(inp.get("audio_path"))
    if img:
        parts.append(llm.media("image", img, inp.get("image_mime") or "image/jpeg"))
    if aud:
        parts.append(llm.media("audio", aud, inp.get("audio_mime") or "audio/webm"))
    parts.append(llm.text("USER TYPED TEXT: " + (inp.get("text") or "(none)")))
    return parts


def _norm(x: str) -> str:
    return re.sub(r"[^a-z0-9.]+", " ", x.lower()).strip()


def guess_focus(obs: Observation, p: Perception) -> list[str]:
    """Variants the request most plausibly points at. Deterministic; used only to choose WHICH what-ifs to ask."""
    hints = [_norm(h) for h in p.mentioned_option_values + list(p.visible_selected_options.values()) if h]
    scored = []
    for v in obs.variants:
        labels = [_norm(x) for x in v.options.values()]
        sc = sum(1 for h in hints if any(h == l or h in l.split() or (len(h) > 2 and h in l) for l in labels))
        scored.append((sc, v.id))
    top = max((sc for sc, _ in scored), default=0)
    ids = [i for sc, i in scored if sc == top and top > 0][:4]
    return ids or [obs.variants[0].id]


CHEAP = 0.5           # an offer under half the median verified price is never auto-included


async def sweep_verify(s: dict, cands: Observation, ref_title: str) -> Observation:
    """Which of the store listings are really the same product? One Decisions call, one calibrated answer per listing.
    Confident yes -> included. Confident no -> excluded. Unsure or suspiciously cheap -> left out until a human ticks it."""
    prior = {o["variant_id"]: o.get("human") for o in s["offers"]}
    if not s["offers"]:
        qs = {v.alias: {"type": "noul", "instructions":
                        "Is this store listing the exact same NEW, genuine product as the reference (same brand, model and "
                        "size or capacity; not an accessory, bundle, replica, or a different model)? "
                        f"Listing: '{v.listing_title}' sold by {v.options.get('Store')} at {money(v.price_cents, cands.currency)}"
                        + (f", options {' / '.join(list(v.options.values())[1:])}" if len(v.options) > 1 else "")}
              for v in cands.variants}
        ans, meta = await llm.decide("same_product", evidence_parts(s["input"]) + [llm.text("REFERENCE PRODUCT: " + ref_title)], qs)
        s["trace"].append(meta)
        s["offers"] = [{"variant_id": v.id, "title": v.title, "store": v.options.get("Store"), "price_cents": v.price_cents,
                        "image_url": v.image_url, "url": v.url, "p": ans[v.alias]["p"], "confidence": ans[v.alias]["confidence"],
                        "human": None, "status": "", "reason": ""} for v in cands.variants]
    yes = sorted(o["price_cents"] for o in s["offers"] if o["price_cents"] and (o["p"] or 0) >= 0.5 and (o["confidence"] or 0) >= TAU)
    median = yes[len(yes) // 2] if yes else 0
    for o in s["offers"]:
        o["human"] = prior.get(o["variant_id"], o["human"])
        strong = (o["confidence"] or 0) >= TAU
        if o["human"] is not None:
            o["status"], o["reason"] = ("included" if o["human"] else "excluded"), "you decided"
        elif strong and (o["p"] or 0) < 0.5:
            o["status"], o["reason"] = "excluded", "Decision 1: not the same product"
        elif not strong:
            o["status"], o["reason"] = "unsure", "Decision 1 is not confident"
        elif median and o["price_cents"] and o["price_cents"] < CHEAP * median:
            o["status"], o["reason"] = "unsure", f"less than half the typical price ({money(median, cands.currency)})"
        else:
            o["status"], o["reason"] = "included", "Decision 1: same product"
    keep = {o["variant_id"] for o in s["offers"] if o["status"] == "included"}
    out = cands.model_copy(deep=True)
    out.variants = [v for v in out.variants if v.id in keep]
    for i, v in enumerate(out.variants, 1):
        v.alias = f"v{i}"
    out.options = {"Store": sorted({v.options["Store"] for v in out.variants})}
    return out


def to_rule(w: prompts.RuleWire, obs: Observation) -> Rule | None:
    by_alias = {v.alias: v.id for v in obs.variants}
    ids = [by_alias[a] for a in dict.fromkeys(w.target_aliases) if a in by_alias]
    if not ids or w.cannot_compile_reason.strip():
        return None
    return Rule(product_id=obs.product_id, currency=obs.currency, target_variant_ids=ids,
                quantifier="all" if w.quantifier == "all" else "any",
                price_max_cents=None if w.price_max_cents is None or w.price_max_cents < 0 else w.price_max_cents,
                trigger="true_now_or_becomes_true" if w.notify_if_already_true else "becomes_true", summary=w.summary)


def consensus(rule_alert: bool, breaker: bool | None, p: float | None, conf: float | None, human: bool | None,
              judge: bool | None = None, judge_certain: bool = False):
    """-> (status, final_alert, rule_ok). Pure; unit-tested.
    Order of authority: human > Carbon appeals judge (autopilot only) > confident referee > agreement."""
    if human is not None:
        return ("resolved_by_human" if rule_alert == human else "rule_violates_human"), human, rule_alert == human
    if judge is not None:
        return ("resolved_by_judge" if judge_certain else "assumed"), judge, rule_alert == judge
    strong = p is not None and conf is not None and conf >= TAU
    d = None if p is None else p >= 0.5
    if breaker is None or breaker == rule_alert:
        if strong and d != rule_alert:
            return "disputed", None, True
        return "agreed", rule_alert, True
    if strong:
        return "resolved_by_referee", d, d == rule_alert
    return "disputed", None, True


def rejudge(s: dict) -> None:
    """Re-execute the current rule on every scenario and recompute statuses, questions and the arm gate."""
    obs, rule = Observation(**s["catalog"]), Rule(**s["rule"])
    for r in s["scenarios"]:
        sc = Scenario(**r["scenario"])
        ra = rule_says_alert(rule, sc)
        r["rule"] = {"alert": ra, "why": ""}
        j = r.get("judge") or {}
        st, final, ok = consensus(ra, r["breaker"]["alert"], r["referee"]["p"], r["referee"]["confidence"], r["human"]["alert"],
                                  j.get("alert"), bool(j.get("certain")))
        r["status"], r["final_alert"], r["rule_ok"] = st, final, ok
    s["questions"] = [r["scenario"]["id"] for r in s["scenarios"] if r["status"] == "disputed"]
    s["assumptions_made"] = [{"scenario_id": r["scenario"]["id"], "title": r["scenario"]["title"], "alert": r["final_alert"],
                              "why": (r.get("judge") or {}).get("why", ""), "certain": r["status"] == "resolved_by_judge"}
                             for r in s["scenarios"] if r["status"] in ("assumed", "resolved_by_judge")]
    s["invariants"] = run_invariants(rule, obs)
    s["blockers"] = []
    if s["questions"]:
        s["blockers"].append(f"{len(s['questions'])} what-if(s) need your answer")
    if any(not r["rule_ok"] for r in s["scenarios"]):
        s["blockers"].append("the rule still contradicts a verified what-if")
    if not all(i["pass"] for i in s["invariants"]):
        s["blockers"].append("an engine invariant failed")
    s["can_arm"] = not s["blockers"]
    s["status"] = "ready" if s["can_arm"] else ("needs_answers" if s["questions"] else "blocked")


def _failures(s: dict) -> list[dict]:
    return [r for r in s["scenarios"] if not r["rule_ok"]]


async def repair(s: dict) -> None:
    obs = Observation(**s["catalog"])
    while _failures(s) and s["repairs"] < MAX_REPAIRS:
        s["repairs"] += 1
        fails = "\n".join(
            f"- {r['scenario']['title']}: your rule said {'ALERT' if r['rule']['alert'] else 'SILENT'}, required "
            f"{'ALERT' if r['final_alert'] else 'SILENT'} ({'the human said so' if r['human']['alert'] is not None else 'independent review: ' + ((r.get('judge') or {}).get('why') or r['breaker']['why'])})"
            for r in _failures(s))
        parts = evidence_parts(s["input"]) + [llm.text(prompts.REPAIR), llm.text(prompts.catalog_text(obs)),
                                              llm.text("YOUR CURRENT RULE: " + s["rule_summary"]), llm.text("FAILURES:\n" + fails)]
        w, meta = await llm.generate_json("builder_repair", llm.NEON, parts, prompts.RuleWire, "high")
        s["trace"].append(meta)
        new = to_rule(w, obs)
        if new is None:
            break
        s["rule"], s["rule_summary"], s["assumptions"] = new.model_dump(), w.summary, w.assumptions
        rejudge(s)
    save(s)


async def appeal(s: dict) -> None:
    """Autopilot only. Disputed what-ifs go to Carbon at high thinking, which sees BOTH sides and the referee's number.
    Its ruling replaces the human click. Uncertain rulings are kept as visible, reversible assumptions."""
    open_ = [r for r in s["scenarios"] if r["status"] == "disputed"]
    if not open_:
        return
    obs = Observation(**s["catalog"])
    yn = lambda b: "?" if b is None else ("ALERT" if b else "SILENT")
    lines = "\n".join(f"{r['key']}: {r['scenario']['title']} | compiled rule: {yn(r['rule']['alert'])} | blind reviewer: {yn(r['breaker']['alert'])}"
                      f" ({r['breaker']['why']}) | calibrated P(alert)={r['referee']['p']} confidence={r['referee']['confidence']}" for r in open_)
    try:
        w, meta = await llm.generate_json("judge", llm.CARBON, [llm.text(prompts.JUDGE)] + evidence_parts(s["input"]) +
                                          [llm.text(prompts.catalog_text(obs)), llm.text("COMPILED RULE: " + s["rule_summary"]),
                                           llm.text("DISPUTED WHAT-IFS:\n" + lines)], prompts.JudgeWire, "high")
        s["trace"].append(meta)
        rulings = {v.scenario: v for v in w.rulings}
    except Exception:
        rulings = {}
    for r in open_:
        v = rulings.get(r["key"])
        if v is not None:
            r["judge"] = {"alert": v.alert, "certain": v.certain, "why": v.why}
        else:                               # judge unavailable: majority of the three leanings, flagged as an assumption
            votes = [r["rule"]["alert"], r["breaker"]["alert"], None if r["referee"]["p"] is None else r["referee"]["p"] >= 0.5]
            votes = [x for x in votes if x is not None]
            r["judge"] = {"alert": sum(votes) * 2 > len(votes), "certain": False, "why": "majority of the three witnesses"}
    rejudge(s)


def stop_monitors(s: dict) -> None:
    for key in ("monitor_id", "lab_monitor_id"):
        m = store.get("monitor", s[key]) if s.get(key) else None
        if m:
            m["status"] = "stopped"
            store.put("monitor", m["id"], m)
        s[key] = None


def arm(s: dict) -> dict:
    """Start the live watch and its Reality Lab twin. In autopilot the pipeline calls this itself."""
    if not s["can_arm"]:
        raise ValueError("cannot arm: " + "; ".join(s["blockers"] or [s["status"]]))
    if not s["monitor_id"]:
        s["monitor_id"] = watcher.create(s, "live")["id"]
        s["lab_monitor_id"] = watcher.create(s, "lab")["id"]
    s["status"] = "armed"
    save(s)
    return s


async def run(s: dict) -> dict:
    """Stage 1-2. Stops at needs_product when the product pick is not confident."""
    try:
        inp = s["input"]
        with Stage(s, "perceive") as st:
            w, meta = await llm.generate_json("perceive", llm.NEON, [llm.text(prompts.PERCEIVE)] + evidence_parts(inp),
                                              prompts.PerceptionWire, "medium")
            s["trace"].append(meta)
            d = w.model_dump()
            d["visible_selected_options"] = {o.name: o.value for o in w.visible_selected_options}
            d["wants"] = d["wants"] if d["wants"] in ("restock", "price_drop", "restock_and_price") else "unclear"
            d["image_kind"] = d["image_kind"] if d["image_kind"] in ("screenshot", "photo_of_screen", "photo_of_object", "none") else "other"
            d["product_url"] = inp.get("url") or d["product_url"] or None
            p = Perception(**d)
            s["perception"] = p.model_dump()
            st["note"] = p.instruction_text[:140]
        with Stage(s, "find") as st:
            cands: list[dict] = []
            if p.product_url:
                try:
                    hit = await shopmcp.lookup_url(p.product_url)
                    cands = [hit] if hit else []
                except shopmcp.SourceError:
                    cands = []
            exact = bool(cands)
            if not cands:
                img = _read(inp.get("image_path")) if p.image_kind == "photo_of_object" else None
                cands = await shopmcp.search(p.search_query or p.product_title or "", img, inp.get("image_mime") or "image/jpeg")
            s["candidates"] = cands
            if not cands:
                s["status"], s["ask"] = "needs_product", "I could not find this product on Shop. Paste the product page link."
                st["status"], st["note"] = "error", "no candidates"
                save(s)
                return s
            if exact:
                pick, conf = cands[0]["product_id"], 1.0
            else:
                criteria = {f"c{i+1}": f"{c['title']} sold by {c['seller']} at {money(c['price_cents'], c['currency'])}" for i, c in enumerate(cands)}
                criteria["other"] = "None of these is the product shown or described."
                ans, meta = await llm.decide("pick_product", evidence_parts(inp) + [llm.text("Perceived product: " + (p.product_title or p.search_query))],
                                             {"which": {"type": "choice", "instructions": "Which catalog entry is the exact product the user is showing or describing?", "criteria": criteria}})
                s["trace"].append(meta)
                a = ans["which"]
                s["candidate_vote"] = a
                key, conf = a["choice"], a["confidence"] or 0.0
                pick = cands[int(key[1:]) - 1]["product_id"] if key and key != "other" else None
            st["note"] = f"{len(cands)} candidate(s), confidence {conf:.2f}"
            s["picked_confidence"] = conf
            if not exact and (pick is None or (conf < PICK_TAU and not s["auto"])):
                s["status"], s["ask"] = "needs_product", "Which of these is it?"
                st["status"] = "done"
                save(s)
                return s
        return await bind(s, pick)
    except Exception as e:
        s["status"], s["error"] = "error", repr(e)[:400]
        save(s)
        return s


async def bind(s: dict, product_id: str) -> dict:
    """Stage 3-8, after the product is known (auto-picked or chosen by the human)."""
    try:
        inp, p = s["input"], Perception(**s["perception"])
        with Stage(s, "catalog") as st:
            obs = await shopmcp.load_catalog(product_id, p.mentioned_option_values + list(p.visible_selected_options.values()))
            s["catalog"], s["product"] = obs.model_dump(), next((c for c in s["candidates"] if c["product_id"] == product_id), None)
            st["note"] = f"{len(obs.variants)} variants from {obs.seller_name}"
        prices = p.mentioned_prices_cents[:2]
        with Stage(s, "sweep") as st:
            if s["scope"] != "sweep":
                st["status"], st["note"] = "skipped", "single-store watch"
            else:
                ref = (s["product"] or {}).get("title") or obs.title
                if s["sweep_all"] is None:
                    cands = await shopmcp.sweep(p.search_query or ref, product_id, p.size_values, p.color_values)
                    s["sweep_all"] = cands.model_dump()
                wide = await sweep_verify(s, Observation(**s["sweep_all"]), ref)
                n = {k: sum(1 for o in s["offers"] if o["status"] == k) for k in ("included", "unsure", "excluded")}
                st["note"] = f"{n['included']} verified listings in {len(wide.options.get('Store', []))} stores, {n['unsure']} unsure, {n['excluded']} rejected"
                if len(wide.variants) >= 2:
                    obs = wide
                    s["catalog"] = obs.model_dump()
                    stock = [v.price_cents for v in obs.variants if v.available and v.price_cents]
                    if not prices and stock:
                        prices = [min(stock) - 1]          # "beat today's lowest price"
                else:
                    s["scope"] = "single"
                    st["note"] += "; fewer than 2 verified listings, watching the one store"
        menu = judged_menu(obs, guess_focus(obs, p), prices)
        keys = {f"s{i+1}": sc for i, sc in enumerate(menu)}
        listing = "\n".join(f"{k}: {sc.title}" for k, sc in keys.items())
        ev, cat = evidence_parts(inp), llm.text(prompts.catalog_text(obs))

        async def build():
            with Stage(s, "build") as st:
                w, meta = await llm.generate_json("builder", llm.NEON, [llm.text(prompts.BUILD)] + ev + [cat], prompts.RuleWire, "high")
                s["trace"].append(meta)
                st["note"] = w.summary[:160] or w.cannot_compile_reason[:160]
                return w

        async def brk():
            with Stage(s, "break") as st:
                w, meta = await llm.generate_json("breaker", llm.CARBON, [llm.text(prompts.BREAK)] + ev + [cat, llm.text("SCENARIOS:\n" + listing)],
                                                  prompts.BreakerWire, "medium")
                s["trace"].append(meta)
                st["note"] = w.biggest_risk[:160]
                return {l.scenario: l for l in w.labels}

        async def referee():
            with Stage(s, "referee") as st:
                qs = {k: {"type": "noul", "instructions": f"Given what this user showed and asked for, would they want to be alerted if this happened: {sc.title}?"}
                      for k, sc in keys.items()}
                ans, meta = await llm.decide("referee", ev + [cat], qs)
                s["trace"].append(meta)
                st["note"] = f"{len(qs)} questions in one pass, {meta['ms']} ms"
                return ans

        res = await asyncio.gather(build(), brk(), referee(), return_exceptions=True)
        if isinstance(res[0], Exception):
            raise res[0]
        w, labels, votes = res[0], ({} if isinstance(res[1], Exception) else res[1]), ({} if isinstance(res[2], Exception) else res[2])
        if not labels and not votes:
            raise RuntimeError("both independent witnesses failed; refusing to arm an unverified rule")
        rule = to_rule(w, obs)
        if rule is None:
            s["status"], s["ask"] = "needs_clarification", (w.cannot_compile_reason or "Which exact variant do you want?")
            save(s)
            return s
        with Stage(s, "consensus") as st:
            s["rule"], s["rule_summary"], s["assumptions"] = rule.model_dump(), w.summary, w.assumptions
            s["scenarios"] = []
            for k, sc in keys.items():
                l, v = labels.get(k), votes.get(k) or {}
                s["scenarios"].append({"key": k, "scenario": sc.model_dump(), "rule": {"alert": None, "why": ""},
                                       "breaker": {"alert": None if l is None else l.alert, "why": "" if l is None else l.why},
                                       "referee": {"p": v.get("p"), "confidence": v.get("confidence")},
                                       "human": {"alert": None}, "status": "agreed", "final_alert": None, "rule_ok": True})
            rejudge(s)
            await repair(s)
            n = len(s["scenarios"])
            st["note"] = f"{sum(1 for r in s['scenarios'] if r['status'] == 'agreed')}/{n} agreed, {len(s['questions'])} disputed, {s['repairs']} repair(s)"
        with Stage(s, "judge") as st:
            if not s["auto"]:
                st["status"], st["note"] = "skipped", "careful mode: disputes go to you"
            elif not s["questions"]:
                st["status"], st["note"] = "skipped", "nothing to settle"
            else:
                k = len(s["questions"])
                await appeal(s)
                s["repairs"] = 0
                await repair(s)
                st["note"] = f"{k} settled by Carbon, {sum(1 for a in s['assumptions_made'] if not a['certain'])} kept as visible assumptions"
        with Stage(s, "prove") as st:
            s["fuzz"] = await asyncio.to_thread(fuzz, Rule(**s["rule"]), obs, 2000, int(time.time()) % 100000)
            if s["fuzz"]["violations"]:
                s["blockers"].append("fuzzing found a counterexample")
                s["can_arm"], s["status"] = False, "blocked"
            st["note"] = f"{sum(1 for i in s['invariants'] if i['pass'])}/{len(s['invariants'])} invariants, {s['fuzz']['sequences']} fuzzed sequences, {s['fuzz']['violations']} violations"
        if s["auto"] and s["auto_arm"] and s["can_arm"]:
            arm(s)
        save(s)
        return s
    except Exception as e:
        s["status"], s["error"] = "error", repr(e)[:400]
        save(s)
        return s


async def adjudicate(s: dict, scenario_id: str, alert: bool) -> dict:
    """The human answers one concrete what-if. Their answer is final and becomes a pinned test."""
    for r in s["scenarios"]:
        if r["scenario"]["id"] == scenario_id:
            r["human"] = {"alert": alert}
    rejudge(s)
    s["repairs"] = 0
    await repair(s)
    rejudge(s)
    if s["monitor_id"]:                       # already armed: the corrected rule replaces the running one
        if s["can_arm"]:
            for key in ("monitor_id", "lab_monitor_id"):
                watcher.update_rule(s[key], s["rule"], s["rule_summary"])
            s["status"] = "armed"
        else:
            stop_monitors(s)
    save(s)
    return s


SANDBOX_PROMPT = """You are an independent verifier in an isolated sandbox. Do exactly this and nothing else.
1. Create the directory `signalforge/` and write these files byte-for-byte:
{files}
2. Write rule.json and obs.json:
--- rule.json ---
{rule}
--- obs.json ---
{obs}
3. Run: pip install -q "pydantic>=2" && python -m signalforge.fuzz rule.json obs.json 20000 {seed}
4. Then act as an attacker: write attack.py with FIVE property tests of your own design (not copies of P1-P6) that try
   to make signalforge.engine.step alert twice for one uninterrupted TRUE period, alert during an outage, or miss a
   FALSE->TRUE transition. Run it.
5. Reply with exactly two lines and nothing else:
FUZZ_RESULT <the JSON printed in step 3>
ATTACK_RESULT {{"tests": 5, "broken": <how many of your tests falsified the engine>, "notes": "<one sentence>"}}"""
