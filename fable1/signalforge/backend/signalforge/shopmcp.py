"""Shop MCP (https://shop.dev) adapter. Free, no key. One HTTP POST per tool call, no session.

Verified live on 2026-11-21: search_catalog, lookup_catalog (URL and variant gid), get_product(selected=...).
Facts this module relies on (all observed):
  * search returns ONE featured variant per product; get_product returns ONE variant for a selection.
  * if a selection does not exist, Shop silently RELAXES it, so we accept a variant only when its
    options equal the combination we asked for.
  * sold-out variants still exist with availability.available == false, and lookup_catalog by variant
    gid returns them. So a watch tick is ONE lookup_catalog call for up to 50 variant gids.
  * prices are integers in minor units: {"amount": 6400, "currency": "CAD"}.
"""
from __future__ import annotations
import asyncio, base64, hashlib, itertools, json, re
from datetime import datetime, timezone
import httpx
from .contracts import Observation, VariantObs

URL = "https://mcp.shop.com/"
PROTO = "2026-07-28"
CONTEXT = {"address_country": "US", "currency": "USD"}
MAX_COMBOS = 48
_client: httpx.AsyncClient | None = None
_sem = asyncio.Semaphore(6)


class SourceError(Exception):
    def __init__(self, code: str, message: str = "", retry_after: int | None = None):
        super().__init__(f"{code}: {message}")
        self.code, self.retry_after = code, retry_after


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


async def call(name: str, arguments: dict) -> dict:
    """One tool call. Returns structuredContent. Raises SourceError on any failure."""
    global _client
    if _client is None:
        _client = httpx.AsyncClient(timeout=20)
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
        "name": name, "arguments": arguments,
        "_meta": {"io.modelcontextprotocol/protocolVersion": PROTO,
                  "io.modelcontextprotocol/clientInfo": {"name": "signalforge", "version": "0.1.0"},
                  "io.modelcontextprotocol/clientCapabilities": {}}}}
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
               "MCP-Protocol-Version": PROTO, "Mcp-Method": "tools/call", "Mcp-Name": name}
    try:
        async with _sem:
            r = await _client.post(URL, headers=headers, json=body)
        if r.status_code != 200:
            raise SourceError(f"http_{r.status_code}", r.text[:200])
        data = r.json()
    except SourceError:
        raise
    except Exception as e:  # network, timeout, bad JSON
        raise SourceError("transport", repr(e)[:200])
    if data.get("error"):
        raise SourceError("rpc_error", str(data["error"].get("message"))[:200])
    res = data.get("result") or {}
    if res.get("isError"):
        meta = (res.get("_meta") or {}).get("com.shopify/error") or {}
        text = " ".join(p.get("text", "") for p in res.get("content", []) if p.get("type") == "text")
        raise SourceError(meta.get("code") or "tool_error", text[:200], meta.get("retry_after"))
    doc = res.get("structuredContent")
    if not isinstance(doc, dict):
        raise SourceError("malformed_response", "no structuredContent")
    return doc


def _variant(v: dict) -> VariantObs:
    opts = {o["name"]: o["label"] for o in v.get("options") or []}
    price = v.get("price") or {}
    lp = v.get("list_price") or {}
    return VariantObs(id=v["id"], title=" / ".join(opts.values()) or (v.get("title") or ""), options=opts,
                      available=(v.get("availability") or {}).get("available"),
                      price_cents=price.get("amount"), compare_at_cents=lp.get("amount"),
                      url=v.get("url"), checkout_url=v.get("checkout_url"))


def _image(p: dict) -> str | None:
    for m in p.get("media") or []:
        if m.get("type") == "image" and m.get("url"):
            return m["url"]
    return None


def summarize(p: dict) -> dict:
    """Small card for a search result / candidate list."""
    v = (p.get("variants") or [{}])[0]
    return {"product_id": p["id"], "title": p.get("title", ""), "image_url": _image(p),
            "price_cents": (v.get("price") or {}).get("amount"), "currency": (v.get("price") or {}).get("currency"),
            "seller": (v.get("seller") or {}).get("name", ""), "store": (v.get("seller") or {}).get("domain", ""),
            "url": v.get("url"), "options": {o["name"]: [x["label"] for x in o.get("values", [])] for o in p.get("options") or []}}


async def search(query: str = "", image: bytes | None = None, mime: str = "image/jpeg", limit: int = 6) -> list[dict]:
    cat: dict = {"context": CONTEXT, "pagination": {"limit": limit}}
    if query:
        cat["query"] = query
    if image is not None and len(image) < 3_000_000:
        cat["like"] = [{"image": {"content_type": mime, "data": base64.b64encode(image).decode()}}]
    if "query" not in cat and "like" not in cat:
        return []
    doc = await call("search_catalog", {"catalog": cat})
    return [summarize(p) for p in doc.get("products", [])]


def _labels_match(wanted: list[str], opts: dict[str, str]) -> bool:
    """Every wanted value (as the shopper said it) must appear in one of the offer's option labels."""
    labels = [_norm(x) for x in opts.values()]
    for w in wanted:
        wn = _norm(w)
        if wn and not any(wn == l or wn in l.split() or l.startswith(wn + " ") for l in labels):
            return False
    return True


async def sweep(query: str, like_product_id: str | None = None, sizes: list[str] | None = None,
                colors: list[str] | None = None, limit: int = 50) -> Observation:
    """Cross-store read: every in-stock NEW listing Shop returns for this product, as ONE Observation whose
    'variants' are OFFERS (one per store listing). Nothing here decides whether a listing is the same product."""
    filters: dict = {"condition": ["new"]}
    attrs = [{"name": n, "values": v} for n, v in (("Size", sizes or []), ("Color", colors or [])) if v]
    if attrs:
        filters["attributes"] = attrs
    cat: dict = {"query": query, "context": CONTEXT, "filters": filters, "pagination": {"limit": limit}}
    if like_product_id:
        cat["like"] = [{"id": like_product_id}]
    doc = await call("search_catalog", {"catalog": cat})
    offers: dict[str, VariantObs] = {}
    image = None
    for p in doc.get("products", []):
        v = p["variants"][0]
        o = _variant(v)
        if sizes and not _labels_match(sizes, o.options):
            continue                      # Shop's size filter is fuzzy; keep only listings whose own label matches
        seller = (v.get("seller") or {}).get("name", "?")
        o.options = {"Store": seller, **o.options}
        o.title = f"{seller}: {p.get('title', '')[:60]}" + (f" ({' / '.join(list(o.options.values())[1:])})" if len(o.options) > 1 else "")
        o.image_url = _image(p)
        o.listing_title = p.get("title", "")
        offers[o.id] = o
        image = image or _image(p)
    ids = list(offers)[:50]
    if ids:                               # keep only offers a lookup can actually re-read (what the watch tick will use)
        chk = await call("lookup_catalog", {"catalog": {"ids": ids, "context": CONTEXT}})
        seen = {v["id"] for p in chk.get("products", []) for v in p.get("variants", [])}
        offers = {i: offers[i] for i in ids if i in seen}
    variants = sorted(offers.values(), key=lambda v: (v.price_cents is None, v.price_cents or 0))
    for i, v in enumerate(variants, 1):
        v.alias = f"v{i}"
    return Observation(fetched_at=now(), source_kind="shop_mcp", store="(many stores)", seller_name="every Shopify store on Shop",
                       product_id="sweep:" + (like_product_id or query), title=query, image_url=image,
                       options={"Store": sorted({v.options["Store"] for v in variants})},
                       currency=CONTEXT["currency"], variants=variants,
                       raw_sha256=hashlib.sha256(json.dumps([[v.id, v.available, v.price_cents] for v in variants]).encode()).hexdigest())


async def lookup_url(url: str) -> dict | None:
    doc = await call("lookup_catalog", {"catalog": {"ids": [url.split("?")[0]], "context": CONTEXT}})
    ps = doc.get("products", [])
    return summarize(ps[0]) if ps else None


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9.]+", " ", s.lower()).strip()


def _combos(options: dict[str, list[str]], hints: list[str], featured: dict[str, str]) -> list[dict[str, str]]:
    """All option combinations if small; otherwise the ones a human could plausibly mean."""
    names = list(options)
    if not names:
        return []
    every = [dict(zip(names, c)) for c in itertools.product(*[options[n] for n in names])]
    if len(every) <= MAX_COMBOS:
        return every
    hn = [_norm(h) for h in hints if h]

    def hit(label: str) -> bool:
        ln = _norm(label)
        return any(h and (h == ln or h in ln.split() or ln in h.split() or h in ln) for h in hn)

    def score(c: dict[str, str]) -> int:
        return sum(2 for n in names if hit(c[n])) + sum(1 for n in names if featured.get(n) == c[n])

    return sorted(every, key=score, reverse=True)[:MAX_COMBOS]


async def load_catalog(product_id: str, hints: list[str] | None = None) -> Observation:
    """Bind-time read: discover variants (gid, options, stock, price) by walking option combinations."""
    doc = await call("get_product", {"catalog": {"id": product_id, "context": CONTEXT}})
    p = doc["product"]
    options = {o["name"]: [x["label"] for x in o.get("values", [])] for o in p.get("options") or []}
    first = _variant(p["variants"][0])
    found: dict[str, VariantObs] = {first.id: first}

    async def one(combo: dict[str, str]):
        try:
            d = await call("get_product", {"catalog": {"id": product_id, "context": CONTEXT,
                           "selected": [{"name": k, "label": v} for k, v in combo.items()]}})
            v = _variant(d["product"]["variants"][0])
            if v.options == combo:          # Shop relaxes impossible selections; keep exact matches only
                found[v.id] = v
        except SourceError:
            pass

    await asyncio.gather(*[one(c) for c in _combos(options, hints or [], first.options)])
    variants = sorted(found.values(), key=lambda v: [options.get(k, []).index(x) if x in options.get(k, []) else 99
                                                     for k, x in v.options.items()])
    for i, v in enumerate(variants, 1):
        v.alias = f"v{i}"
    seller = p["variants"][0].get("seller") or {}
    raw = json.dumps([[v.id, v.available, v.price_cents] for v in variants]).encode()
    return Observation(fetched_at=now(), source_kind="shop_mcp", store=seller.get("domain", ""),
                       seller_name=seller.get("name", ""), product_id=p["id"], title=p.get("title", ""),
                       image_url=_image(p), options=options, currency=(p["variants"][0].get("price") or {}).get("currency"),
                       variants=variants, raw_sha256=hashlib.sha256(raw).hexdigest())


async def poll(base: Observation) -> Observation:
    """Watch-time read: ONE lookup_catalog call for every tracked variant. Never raises."""
    ids = [v.id for v in base.variants][:50]
    shell = base.model_copy(deep=True, update={"fetched_at": now(), "variants": [], "status": "ok", "error": None})
    try:
        doc = await call("lookup_catalog", {"catalog": {"ids": ids, "context": CONTEXT}})
    except SourceError as e:
        shell.status, shell.error = "unavailable", e.code
        return shell
    alias = {v.id: v for v in base.variants}
    is_sweep = (base.product_id or "").startswith("sweep:")
    got: dict[str, VariantObs] = {}
    pid = None
    for p in doc.get("products", []):
        for v in p.get("variants", []):
            if v["id"] in alias:
                pid = p["id"]
                o = _variant(v)
                b = alias[o.id]
                o.alias = b.alias
                if is_sweep:              # offers keep the store-qualified name they were verified under
                    o.title, o.options, o.image_url, o.listing_title = b.title, b.options, b.image_url, b.listing_title
                got[o.id] = o
    if not got:
        shell.status, shell.error = "unavailable", "empty_lookup"
        return shell
    shell.product_id = base.product_id if is_sweep else pid
    shell.variants = [got[i] for i in ids if i in got]     # a missing variant => engine says UNKNOWN
    cur = next((v for v in doc["products"][0]["variants"] if v.get("price")), None)
    if cur:
        shell.currency = cur["price"].get("currency")
    shell.raw_sha256 = hashlib.sha256(json.dumps([[v.id, v.available, v.price_cents] for v in shell.variants]).encode()).hexdigest()
    return shell


# ---------------------------------------------------------------- Reality Lab (clearly labelled simulation)
LAB: dict[str, Observation] = {}
LAB_OUTAGE: set[str] = set()


def lab_create(lab_id: str, live: Observation) -> Observation:
    o = live.model_copy(deep=True, update={"source_kind": "lab"})
    LAB[lab_id] = o
    return o


def lab_set(lab_id: str, variant_id: str, available: bool | None = None, price_cents: int | None = None) -> Observation:
    o = LAB[lab_id]
    for v in o.variants:
        if v.id == variant_id:
            if available is not None:
                v.available = available
            if price_cents is not None:
                v.price_cents = price_cents
    return o


def lab_poll(lab_id: str) -> Observation:
    o = LAB[lab_id].model_copy(deep=True, update={"fetched_at": now()})
    if lab_id in LAB_OUTAGE:
        o.status, o.error, o.variants = "unavailable", "simulated_outage", []
    return o
