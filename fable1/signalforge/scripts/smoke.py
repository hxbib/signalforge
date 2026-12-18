"""FIRST THING TO RUN. Proves every external dependency with one real call each and prints a table.
    cd backend && python ../scripts/smoke.py
Exit code 0 only if Neon, Carbon, Decision 1 and Shop MCP all answered. Never prints the key."""
import asyncio, base64, sys, os, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))
from pydantic import BaseModel
from signalforge import llm, shopmcp

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAIAAABLbSncAAAAFklEQVR4nGP8z8DAwMDAxAADIA4jAwAfHAEBsvCfJgAAAABJRU5ErkJggg==")


class Ping(BaseModel):
    color: str
    ok: bool


async def check(name, coro):
    t = time.time()
    try:
        out = await coro
        print(f"PASS  {name:34s} {int((time.time()-t)*1000):6d} ms  {str(out)[:90]}")
        return True
    except Exception as e:
        print(f"FAIL  {name:34s} {repr(e)[:160]}")
        return False


async def main():
    ask = [llm.text("Reply with the dominant color of the image and ok=true."), llm.media("image", PNG, "image/png")]
    r = [await check("shop.dev search_catalog", shopmcp.search("ceramic coffee dripper", limit=2))]
    for model in (llm.NEON, llm.CARBON, llm.HYDROGEN):
        ok = await check(f"{model} structured+image", llm.generate_json("smoke", model, ask, Ping, "low"))
        if not ok and llm.FLAGS["inline_media"]:
            llm.FLAGS["inline_media"] = False
            ask = [llm.text("Reply with the dominant color of the image and ok=true."), llm.media("image", PNG, "image/png")]
            ok = await check(f"{model} (Files API media)", llm.generate_json("smoke", model, ask, Ping, "low"))
        r.append(ok or model == llm.HYDROGEN)
    r.append(await check("gemini-decision-1 noul+choice", llm.decide("smoke", [llm.text("The sky on a clear day."), llm.media("image", PNG, "image/png")], {
        "is_blue": {"type": "noul", "instructions": "Is the sky described as clear?"},
        "pick": {"type": "choice", "instructions": "What is described?", "criteria": {"sky": "The sky.", "sea": "The sea.", "other": "Something else."}}})))
    await check("managed agent sandbox (optional)", llm.sandbox("smoke", "Run `python3 -c \"print(6*7)\"` and reply with only the number.", max_total_tokens=20000))
    print("FLAGS", llm.FLAGS, "<- if these changed, hard-code the new defaults in backend/signalforge/llm.py")
    sys.exit(0 if all(r) else 1)

asyncio.run(main())
