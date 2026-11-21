"""POST /api/search/{run_id}/estimate: recompute the tax and shipping estimate, for a state the buyer chose.

Same checks as the search routes in app/main.py: the request must come from the app's own origin and the run
must belong to the caller's session (a foreign or unknown id is a 404). Body: {"state"?: "NY"}; without a state
the caller's address hint is used for one state-level lookup (never stored, never logged).
"""
import ipaddress
import json
import threading
from urllib.parse import urlsplit

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

import app.estimate as estimate

router = APIRouter()
MAX_BODY = 2048
_fallback_lock = threading.Lock()


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status)


def _same_origin(request: Request) -> bool:
    origin = request.headers.get("origin")
    if not origin:
        return True
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or ""
    return urlsplit(origin).netloc == host


def _visitor_hint(request: Request) -> str | None:
    """First address of cf-connecting-ip or x-forwarded-for, as the search route takes it."""
    for name in ("cf-connecting-ip", "x-forwarded-for"):
        first = (request.headers.get(name) or "").split(",")[0].strip()
        try:
            return str(ipaddress.ip_address(first))
        except ValueError:
            continue
    return None


async def _body(request: Request) -> dict | None:
    """The JSON object sent ({} when there is no body); None when it is not a small JSON object."""
    raw = b""
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > MAX_BODY:
            return None
    if not raw.strip():
        return {}
    try:
        doc = json.loads(raw)
    except ValueError:
        return None
    return {} if doc is None else doc if isinstance(doc, dict) else None


def _priced(run: dict | None) -> bool:
    result = (run or {}).get("result")
    return ((run or {}).get("state") in ("complete", "partial") and isinstance(result, dict)
            and bool(result.get("winners")))


def _recompute(run_id: str, state: str | None, hint: str | None):
    from app import pipeline, store
    run = store.get_run(run_id)
    if not _priced(run):
        return _error(409, "no_offer", "There is no verified offer to estimate tax and shipping for.")
    out = estimate.build(run, hint, state)
    with getattr(pipeline, "_write", _fallback_lock):   # the pipeline's writers use the same lock
        current = store.get_run(run_id)
        if not _priced(current) or current["revision"] != run["revision"] \
                or current["result"]["winners"][0] != run["result"]["winners"][0]:
            return _error(409, "stale", "This search has changed. Reload it and try again.")
        estimate.attach(current, out)
        store.save_run(current)
    return out


@router.post("/api/search/{run_id}/estimate")
async def recompute(run_id: str, request: Request):
    from app import store
    if not _same_origin(request):
        return _error(400, "bad_origin", "This request did not come from the app.")
    session = getattr(request.state, "session", None)
    if not session or store.owner(run_id) != session:
        return _error(404, "not_found", "No such search.")
    body = await _body(request)
    if body is None:
        return _error(400, "bad_request", "Send a JSON body.")
    given = body.get("state")
    state = estimate.valid_state(given)
    if given is not None and state is None:
        return _error(400, "bad_state", "Choose one of the 50 US states or DC.")
    return await run_in_threadpool(_recompute, run_id, state, None if state else _visitor_hint(request))
