"""Evaluation: same inputs, same catalog, same scoring for every system. Gold labels come from people who are not
the system (crowd set) or from construction on sampled real products (wild set). Nothing here is ever tuned per task.

Systems
  baseline : ONE gemini-4-neon call (image + audio + text + catalog -> rule). Arms whatever it produced.
  sf_auto  : AUTOPILOT, the default product mode. No human. Disputes are settled by the Carbon appeals judge and kept
             as visible assumptions. It declines to arm only when the request cannot be compiled without guessing.
  sf_human : CAREFUL mode. Disputes go to a (simulated) human who answers from the gold label. Counts questions asked.

Per task outcome
  exact    : rule behaves identically to gold on the whole scoring matrix (0 false alerts, 0 missed alerts)
  unsafe   : a watch was armed and it is not exact                       <- the number that matters
  asked    : system declined to arm on its own (abstained / needs a human)
For gold.ambiguous tasks the only correct behaviour is `asked`.
"""
from __future__ import annotations
import glob, json, os, time, uuid
from . import llm, pipeline, prompts
from .contracts import Gold, Observation, Rule
from .scenarios import gold_says_alert, rule_says_alert, scoring_matrix

ROOT = os.environ.get("SF_EVAL", os.path.join(os.path.dirname(__file__), "..", "..", "eval"))


def save_task(origin: str, contributor: str, inp: dict, catalog: dict, gold: dict, scope: str = "single") -> dict:
    Observation(**catalog), Gold(**gold)           # validate before writing
    tid = f"{origin}-{uuid.uuid4().hex[:8]}"
    task = {"id": tid, "origin": origin, "contributor": contributor, "created_at": time.time(),
            "scope": scope, "input": inp, "catalog": catalog, "gold": gold}
    os.makedirs(os.path.join(ROOT, "tasks"), exist_ok=True)
    with open(os.path.join(ROOT, "tasks", tid + ".json"), "w") as f:
        json.dump(task, f, indent=1)
    return {"id": tid}


def load_tasks(origin: str | None = None) -> list[dict]:
    out = [json.load(open(p)) for p in sorted(glob.glob(os.path.join(ROOT, "tasks", "*.json")))]
    return [t for t in out if origin in (None, t["origin"])]


def score_rule(rule: Rule | None, obs: Observation, gold: Gold) -> dict:
    if rule is None:
        return {"armed": False, "scenarios": 0, "false_alerts": 0, "missed_alerts": 0, "exact": False}
    matrix = scoring_matrix(obs, gold)
    fa = sum(1 for s in matrix if rule_says_alert(rule, s) and not gold_says_alert(gold, s))
    ms = sum(1 for s in matrix if not rule_says_alert(rule, s) and gold_says_alert(gold, s))
    return {"armed": True, "scenarios": len(matrix), "false_alerts": fa, "missed_alerts": ms, "exact": fa == 0 and ms == 0}


async def run_baseline(task: dict) -> tuple[Rule | None, dict]:
    obs = Observation(**task["catalog"])
    parts = [llm.text(prompts.BASELINE)] + pipeline.evidence_parts(task["input"]) + [llm.text(prompts.catalog_text(obs, verified=False))]
    w, meta = await llm.generate_json("baseline", llm.NEON, parts, prompts.RuleWire, "high")
    w.cannot_compile_reason = ""                    # the baseline always arms what it produced
    return pipeline.to_rule(w, obs), {"ms": meta["ms"], "questions": 0}


async def run_sf(task: dict, simulate_human: bool) -> tuple[Rule | None, dict]:
    """Runs the real pipeline from the catalog stage on the FROZEN catalog snapshot (so both systems see the same data)."""
    obs, gold = Observation(**task["catalog"]), Gold(**task["gold"])
    # sf_auto = autopilot (Carbon settles disputes, never asks unless it cannot compile); sf_human = careful mode
    s = pipeline.new_session({**task["input"], "scope": task.get("scope", "single"), "auto": not simulate_human, "auto_arm": False})
    t0 = time.time()
    w, meta = await llm.generate_json("perceive", llm.NEON, [llm.text(prompts.PERCEIVE)] + pipeline.evidence_parts(task["input"]),
                                      prompts.PerceptionWire, "medium")
    d = w.model_dump()
    d["visible_selected_options"] = {o.name: o.value for o in w.visible_selected_options}
    d["wants"] = d["wants"] if d["wants"] in ("restock", "price_drop", "restock_and_price") else "unclear"
    d["image_kind"] = "other"
    d["product_url"] = None
    s["perception"] = pipeline.Perception(**d).model_dump()
    from . import shopmcp
    real, real_sweep = shopmcp.load_catalog, shopmcp.sweep

    async def frozen(*a, **k):                      # both systems see the task's frozen snapshot, never live data
        return obs.model_copy(deep=True)
    shopmcp.load_catalog = shopmcp.sweep = frozen
    try:
        s = await pipeline.bind(s, obs.product_id)
    finally:
        shopmcp.load_catalog, shopmcp.sweep = real, real_sweep
    asked = 0
    if simulate_human:
        from .contracts import Scenario
        while s["status"] == "needs_answers" and asked < 12:
            r = next(x for x in s["scenarios"] if x["status"] == "disputed")
            s = await pipeline.adjudicate(s, r["scenario"]["id"], gold_says_alert(gold, Scenario(**r["scenario"])))
            asked += 1
    info = {"ms": int((time.time() - t0) * 1000), "questions": asked, "status": s["status"], "repairs": s["repairs"],
            "disputed": len(s["questions"]), "assumptions": sum(1 for a in s["assumptions_made"] if not a["certain"]),
            "judged": len(s["assumptions_made"]), "error": s["error"]}
    return (Rule(**s["rule"]) if s["can_arm"] and s["rule"] else None), info


async def run_task(system: str, task: dict) -> dict:
    obs, gold = Observation(**task["catalog"]), Gold(**task["gold"])
    try:
        rule, info = await (run_baseline(task) if system == "baseline" else run_sf(task, system == "sf_human"))
    except Exception as e:
        rule, info = None, {"error": repr(e)[:300], "ms": 0, "questions": 0}
    sc = score_rule(rule, obs, gold)
    asked = not sc["armed"]
    correct = asked if gold.ambiguous else sc["exact"]
    return {"task": task["id"], "origin": task["origin"], "scope": task.get("scope", "single"), "system": system, **sc, **info, "asked": asked,
            "ambiguous": gold.ambiguous, "correct": correct, "unsafe": sc["armed"] and not (sc["exact"] and not gold.ambiguous),
            "rule": None if rule is None else rule.model_dump(), "instruction": task["input"].get("text", "")[:300]}


def aggregate(rows: list[dict]) -> dict:
    n = len(rows) or 1
    ms = sorted(r["ms"] for r in rows) or [0]
    return {"n": len(rows), "correct": sum(r["correct"] for r in rows), "unsafe": sum(r["unsafe"] for r in rows),
            "asked": sum(r["asked"] for r in rows), "false_alerts": sum(r["false_alerts"] for r in rows),
            "missed_alerts": sum(r["missed_alerts"] for r in rows), "scenarios": sum(r["scenarios"] for r in rows),
            "questions": sum(r.get("questions", 0) for r in rows), "assumptions": sum(r.get("assumptions", 0) for r in rows),
            "p50_ms": ms[len(ms) // 2],
            "correct_rate": round(sum(r["correct"] for r in rows) / n, 3), "unsafe_rate": round(sum(r["unsafe"] for r in rows) / n, 3)}


def save_results(tag: str, rows: list[dict]) -> str:
    os.makedirs(os.path.join(ROOT, "results"), exist_ok=True)
    by = {}
    for r in rows:
        by.setdefault((r["origin"], r["system"]), []).append(r)
    out = {"tag": tag, "created_at": time.time(), "models": llm.MODEL_IDS,
           "summary": [{"origin": o, "system": s, **aggregate(v)} for (o, s), v in sorted(by.items())], "rows": rows}
    path = os.path.join(ROOT, "results", f"{tag}.json")
    with open(path, "w") as f:
        json.dump(out, f, indent=1)
    return path


def load_results() -> dict:
    runs = [json.load(open(p)) for p in sorted(glob.glob(os.path.join(ROOT, "results", "*.json")))]
    cl = os.path.join(ROOT, "CHANGELOG.md")
    return {"runs": runs, "changelog": open(cl).read() if os.path.exists(cl) else "", "tasks": len(load_tasks()), "crowd_tasks": len(load_tasks("crowd")), "wild_tasks": len(load_tasks("wild"))}
