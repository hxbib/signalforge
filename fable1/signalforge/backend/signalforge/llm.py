"""The ONLY file that talks to Gemini. Call shapes are copied from the official Builder Guide
(google-genai >= 3.2.0). If a shape is rejected at smoke time, fix it HERE and nowhere else.

    stable client : client.interactions.create(model=..., input=[...], generation_config={"thinking_level": ...})
    beta client   : beta.decisions.create(model="gemini-decision-1", input=[...], questions={...})
                    beta.interactions.create(agent="antigravity-preview-09-2026", environment="remote", agent_config={...}, input=...)

Two shapes are NOT shown in the Builder Guide and are therefore guarded by FLAGS with automatic fallback:
  FLAGS["native_json"]  : response_format={"type":"text","mime_type":"application/json","schema":...}
  FLAGS["inline_media"] : {"type":"image","data":<base64>,"mime_type":...}  (fallback: Files API upload -> "uri")
"""
from __future__ import annotations
import asyncio, base64, json, os, re, tempfile, time
from typing import Any, Type
from pydantic import BaseModel, ValidationError

MODEL_IDS = {
    "frontier_deep": "gemini-4-carbon",
    "frontier_fast": "gemini-4-neon",
    "fast_workhorse": "gemini-4-hydrogen",
    "decisions": "gemini-decision-1",
    "antigravity_agent": "antigravity-preview-09-2026",
}
NEON, CARBON, HYDROGEN, DECISION, AGENT = (MODEL_IDS[k] for k in
                                           ("frontier_fast", "frontier_deep", "fast_workhorse", "decisions", "antigravity_agent"))
FLAGS = {"native_json": True, "inline_media": True}
_clients: dict[str, Any] = {}


def client():
    if "c" not in _clients:
        from google import genai
        _clients["c"] = genai.Client()
    return _clients["c"]


def beta():
    if "b" not in _clients:
        from google import genai
        _clients["b"] = genai.Client(http_options={"api_version": "v1beta"})
    return _clients["b"]


def text(t: str) -> dict:
    return {"type": "text", "text": t}


def media(kind: str, data: bytes, mime: str) -> dict:
    """kind: image | audio | video."""
    if FLAGS["inline_media"] and kind != "video":
        return {"type": kind, "data": base64.b64encode(data).decode(), "mime_type": mime}
    suffix = "." + mime.split("/")[-1].split(";")[0]
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as f:
        f.write(data)
    up = client().files.upload(file=f.name)
    part = {"type": kind, "uri": up.uri, "mime_type": mime}
    if kind == "video":
        part["processing"] = "agentic"
    return part


def _extract_json(s: str) -> dict:
    s = s.strip()
    s = re.sub(r"^```(?:json)?|```$", "", s, flags=re.M).strip()
    i, j = s.find("{"), s.rfind("}")
    return json.loads(s[i:j + 1])


def _interact(model: str, parts: list, thinking: str, schema: dict | None):
    kw: dict = dict(model=model, input=parts, generation_config={"thinking_level": thinking})
    if schema is not None and FLAGS["native_json"]:
        kw["response_format"] = {"type": "text", "mime_type": "application/json", "schema": schema}
    return client().interactions.create(**kw)


async def generate_json(role: str, model: str, parts: list, cls: Type[BaseModel], thinking: str = "medium") -> tuple[BaseModel, dict]:
    """One structured call. Returns (validated object, trace meta). Raises RuntimeError after 2 bad outputs."""
    schema = cls.model_json_schema()
    hint = text("Return ONLY one JSON object, no prose, matching this JSON Schema exactly:\n" + json.dumps(schema))
    t0, last_err, out = time.time(), "", None
    for attempt in range(3):
        p = list(parts)
        if not FLAGS["native_json"]:
            p.append(hint)
        if last_err:
            p.append(text(f"Your previous output was rejected: {last_err[:400]}. Return corrected JSON only."))
        try:
            out = await asyncio.to_thread(_interact, model, p, thinking, schema)
        except Exception as e:
            msg = repr(e)
            if FLAGS["native_json"] and ("response_format" in msg or "schema" in msg.lower() or isinstance(e, TypeError)):
                FLAGS["native_json"] = False       # SDK/model rejected native structured output: fall back for the whole process
                continue
            if FLAGS["inline_media"] and ("data" in msg and "media" in msg.lower() or "inline" in msg.lower()):
                raise RuntimeError("inline media rejected: set FLAGS['inline_media']=False and rebuild parts") from e
            raise
        try:
            obj = cls.model_validate(_extract_json(out.output_text))
            meta = {"role": role, "model": model, "thinking": thinking, "ms": int((time.time() - t0) * 1000),
                    "interaction_id": getattr(out, "id", None), "attempts": attempt + 1, "native_json": FLAGS["native_json"]}
            return obj, meta
        except (ValidationError, ValueError) as e:
            last_err = str(e)
    raise RuntimeError(f"{role}: model output failed validation twice: {last_err[:300]}")


async def decide(role: str, parts: list, questions: dict) -> tuple[dict, dict]:
    """One Decisions API call. questions: {key: {"type": "noul"|"choice"|"score", "instructions": str, "criteria"?: ...}}
    Returns ({key: {"p": P(yes) | None, "choice": str | None, "score": float | None, "confidence": float | None, "probs": dict | None}}, meta)."""
    t0 = time.time()
    d = await asyncio.to_thread(lambda: beta().decisions.create(model=DECISION, input=parts, questions=questions))
    answers = d.answers
    out = {}
    for k in questions:
        a = answers[k] if not isinstance(answers, dict) else answers.get(k)
        g = (lambda n: a.get(n) if isinstance(a, dict) else getattr(a, n, None))
        out[k] = {"p": g("noul"), "choice": g("choice"), "score": g("score"), "confidence": g("confidence"),
                  "probs": g("probabilities")}
    return out, {"role": role, "model": DECISION, "ms": int((time.time() - t0) * 1000), "questions": len(questions)}


async def sandbox(role: str, prompt: str, model: str = HYDROGEN, max_total_tokens: int = 200_000) -> tuple[str, dict]:
    """Run a task in a Google-hosted Antigravity Managed Agent sandbox. Returns (output_text, meta)."""
    t0 = time.time()
    run = await asyncio.to_thread(lambda: beta().interactions.create(
        agent=AGENT, environment="remote",
        agent_config={"type": "antigravity", "model": model, "max_total_tokens": max_total_tokens},
        input=prompt))
    return run.output_text, {"role": role, "model": f"{AGENT} ({model})", "ms": int((time.time() - t0) * 1000),
                             "interaction_id": getattr(run, "id", None), "environment_id": getattr(run, "environment_id", None)}
