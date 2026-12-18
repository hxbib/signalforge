"""HTTP API. Run: uvicorn signalforge.app:app --port 8000   (from backend/)"""
from __future__ import annotations
import asyncio, json, os, time, uuid
from contextlib import asynccontextmanager
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from . import evalcore, llm, pipeline, shopmcp, store, watcher

UPLOADS = os.environ.get("SF_UPLOADS", "uploads")
os.makedirs(UPLOADS, exist_ok=True)


@asynccontextmanager
async def lifespan(app):
    task = asyncio.create_task(watcher.loop())
    yield
    task.cancel()


app = FastAPI(title="SignalForge", lifespan=lifespan)


async def _save(f: UploadFile | None) -> tuple[str | None, str | None]:
    if f is None:
        return None, None
    data = await f.read()
    if not data:
        return None, None
    if len(data) > 12_000_000:
        raise HTTPException(413, "file too large (12 MB max)")
    path = os.path.join(UPLOADS, uuid.uuid4().hex + "_" + os.path.basename(f.filename or "upload"))
    with open(path, "wb") as out:
        out.write(data)
    return path, (f.content_type or "application/octet-stream").split(";")[0]


def _session(sid: str) -> dict:
    s = store.get("session", sid)
    if not s:
        raise HTTPException(404, "no such session")
    return s


@app.get("/api/health")
async def health():
    return {"ok": True, "models": llm.MODEL_IDS, "flags": llm.FLAGS, "time": time.time()}


@app.post("/api/sessions")
async def create_session(image: UploadFile | None = File(None), audio: UploadFile | None = File(None),
                         text: str = Form(""), url: str = Form(""), scope: str = Form("sweep"), auto: str = Form("1")):
    ip, im = await _save(image)
    ap, am = await _save(audio)
    if not (ip or ap or text.strip()):
        raise HTTPException(400, "show me something: an image, a voice note or text")
    s = pipeline.new_session({"image_path": ip, "image_mime": im, "audio_path": ap, "audio_mime": am,
                              "text": text.strip(), "url": url.strip() or None,
                              "scope": "sweep" if scope == "sweep" else "single", "auto": auto not in ("0", "false", "")})
    asyncio.create_task(pipeline.run(s))
    return {"id": s["id"]}


@app.get("/api/sessions/{sid}")
async def get_session(sid: str):
    return _session(sid)


class Choose(BaseModel):
    product_id: str | None = None
    url: str | None = None


@app.post("/api/sessions/{sid}/choose_product")
async def choose_product(sid: str, body: Choose):
    s = _session(sid)
    pid = body.product_id
    if body.url:
        hit = await shopmcp.lookup_url(body.url)
        if not hit:
            raise HTTPException(404, "Shop does not know that link")
        s["candidates"] = [hit] + s["candidates"]
        pid = hit["product_id"]
    if not pid:
        raise HTTPException(400, "product_id or url required")
    pipeline.stop_monitors(s)
    s["offers"], s["sweep_all"], s["can_arm"] = [], None, False
    for st in s["stages"][2:]:
        st.update(status="pending", ms=0, note="")
    s["status"], s["ask"] = "running", ""
    store.put("session", sid, s)
    asyncio.create_task(pipeline.bind(s, pid))
    return {"ok": True}


class Clarify(BaseModel):
    text: str


@app.post("/api/sessions/{sid}/clarify")
async def clarify(sid: str, body: Clarify):
    s = _session(sid)
    s["input"]["text"] = (s["input"].get("text") or "") + "\nUSER CLARIFICATION: " + body.text
    s["status"], s["ask"] = "running", ""
    for st in s["stages"][3:]:
        st.update(status="pending", ms=0, note="")
    store.put("session", sid, s)
    asyncio.create_task(pipeline.bind(s, (s["product"] or {}).get("product_id") or s["catalog"]["product_id"]))
    return {"ok": True}


class OfferPick(BaseModel):
    variant_id: str
    include: bool


@app.post("/api/sessions/{sid}/offers")
async def offers(sid: str, body: OfferPick):
    """Sweep mode: the human includes or rejects one store listing. Call /rebuild afterwards."""
    s = _session(sid)
    for o in s["offers"]:
        if o["variant_id"] == body.variant_id:
            o["human"] = body.include
            o["status"], o["reason"] = ("included" if body.include else "excluded"), "you decided"
    store.put("session", sid, s)
    return s


@app.post("/api/sessions/{sid}/rebuild")
async def rebuild(sid: str):
    """Re-run from the sweep stage with the human's listing choices (no new search)."""
    s = _session(sid)
    pipeline.stop_monitors(s)
    s["status"], s["can_arm"] = "running", False
    for st in s["stages"][3:]:
        st.update(status="pending", ms=0, note="")
    store.put("session", sid, s)
    asyncio.create_task(pipeline.bind(s, (s["product"] or {}).get("product_id") or s["catalog"]["product_id"]))
    return {"ok": True}


class Answer(BaseModel):
    scenario_id: str
    alert: bool


@app.post("/api/sessions/{sid}/adjudicate")
async def adjudicate(sid: str, body: Answer):
    return await pipeline.adjudicate(_session(sid), body.scenario_id, body.alert)


@app.post("/api/sessions/{sid}/arm")
async def arm(sid: str):
    """Human approval. The ONLY way a watch starts."""
    s = _session(sid)
    if not s["can_arm"]:
        raise HTTPException(409, "cannot arm: " + "; ".join(s["blockers"] or [s["status"]]))
    s = pipeline.arm(s)
    return {"monitor_id": s["monitor_id"], "lab_monitor_id": s["lab_monitor_id"]}


@app.post("/api/sessions/{sid}/sandbox")
async def sandbox(sid: str):
    """Send the engine + this rule to a Managed Agent sandbox for independent fuzzing and attack. Non-blocking."""
    s = _session(sid)
    if not s["rule"]:
        raise HTTPException(409, "no rule yet")
    s["sandbox"] = {"status": "running", "started": time.time()}
    store.put("session", sid, s)

    async def go():
        here = os.path.dirname(__file__)
        files = "\n".join(f"--- signalforge/{n} ---\n{open(os.path.join(here, n)).read()}" for n in ("contracts.py", "engine.py", "fuzz.py"))
        files += "\n--- signalforge/__init__.py ---\n"
        prompt = pipeline.SANDBOX_PROMPT.format(files=files, rule=json.dumps(s["rule"]), obs=json.dumps(s["catalog"]), seed=int(time.time()) % 100000)
        cur = _session(sid)
        try:
            out, meta = await llm.sandbox("sandbox_prover", prompt)
            res = {"status": "done", "raw": out[-1500:], "meta": meta}
            for line in out.splitlines():
                if line.startswith("FUZZ_RESULT "):
                    res["fuzz"] = json.loads(line[len("FUZZ_RESULT "):])
                if line.startswith("ATTACK_RESULT "):
                    res["attack"] = json.loads(line[len("ATTACK_RESULT "):])
            cur["trace"].append(meta)
        except Exception as e:
            res = {"status": "error", "error": repr(e)[:300]}
        cur["sandbox"] = res
        store.put("session", sid, cur)

    asyncio.create_task(go())
    return {"ok": True}


@app.get("/api/monitors")
async def monitors():
    return [{k: m.get(k) for k in ("id", "kind", "status", "title", "image_url", "seller", "summary", "checks", "last_checked", "state", "verdict", "session_id")}
            for m in store.all("monitor")]


@app.get("/api/monitors/{mid}")
async def monitor(mid: str):
    m = store.get("monitor", mid)
    if not m:
        raise HTTPException(404, "no such monitor")
    return {**m, "events": store.events(mid)}


class LabSet(BaseModel):
    variant_id: str | None = None
    available: bool | None = None
    price_cents: int | None = None
    outage: bool | None = None


@app.post("/api/lab/{mid}")
async def lab(mid: str, body: LabSet):
    """Reality Lab: the judge changes a SIMULATED copy of the product and watches what the armed rule does."""
    m = store.get("monitor", mid)
    if not m or m["kind"] != "lab":
        raise HTTPException(404, "not a lab monitor")
    if mid not in shopmcp.LAB:
        from .contracts import Observation
        shopmcp.lab_create(mid, Observation(**m["last"]))
    if body.outage is not None:
        (shopmcp.LAB_OUTAGE.add if body.outage else shopmcp.LAB_OUTAGE.discard)(mid)
    if body.variant_id:
        shopmcp.lab_set(mid, body.variant_id, body.available, body.price_cents)
    m["next_at"] = 0
    store.put("monitor", mid, m)
    return shopmcp.LAB[mid].model_dump()


# ------------------------------------------------------------------ independent eval set collection + proof
@app.post("/api/contribute/resolve")
async def contribute_resolve(url: str = Form(""), query: str = Form("")):
    """Step 1 for an outside contributor: find their product and return its real variants to label."""
    hit = await shopmcp.lookup_url(url) if url.strip() else None
    cands = [hit] if hit else await shopmcp.search(query)
    if not cands:
        raise HTTPException(404, "not found on Shop")
    return {"candidates": cands}


@app.get("/api/contribute/catalog")
async def contribute_catalog(product_id: str):
    return (await shopmcp.load_catalog(product_id)).model_dump()


@app.get("/api/contribute/sweep")
async def contribute_sweep(product_id: str, query: str):
    """Raw cross-store search results for a contributor to label. No model has touched these."""
    return (await shopmcp.sweep(query, product_id)).model_dump()


@app.post("/api/contribute/save")
async def contribute_save(image: UploadFile | None = File(None), audio: UploadFile | None = File(None), text: str = Form(""),
                          contributor: str = Form("anonymous"), catalog: str = Form(...), gold: str = Form(...),
                          scope: str = Form("single")):
    ip, im = await _save(image)
    ap, am = await _save(audio)
    return evalcore.save_task("crowd", contributor, {"image_path": ip, "image_mime": im, "audio_path": ap, "audio_mime": am, "text": text},
                              json.loads(catalog), json.loads(gold), "sweep" if scope == "sweep" else "single")


@app.get("/api/proof")
async def proof():
    return evalcore.load_results()


if os.path.isdir(os.environ.get("SF_WEB", "../web/dist")):
    _web = os.environ.get("SF_WEB", "../web/dist")
    app.mount("/assets", StaticFiles(directory=os.path.join(_web, "assets")), name="assets")

    @app.get("/{path:path}")
    async def spa(path: str):
        f = os.path.join(_web, path)
        return FileResponse(f if path and os.path.isfile(f) else os.path.join(_web, "index.html"))
