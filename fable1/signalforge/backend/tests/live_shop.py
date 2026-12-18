"""Live check of the Shop MCP adapter (network). Run: python -m tests.live_shop"""
import asyncio, time
from signalforge import shopmcp as M

async def main():
    t = time.time()
    hits = await M.search("allbirds mens tree runner")
    print("search", len(hits), round(time.time() - t, 2), "s |", hits[0]["title"], hits[0]["store"])
    p = await M.lookup_url("https://www.allbirds.com/products/mens-tree-runners-mist")
    print("lookup_url ->", p["product_id"], p["title"])
    t = time.time()
    cat = await M.load_catalog(p["product_id"], hints=["black", "9"])
    print("catalog", len(cat.variants), "variants", round(time.time() - t, 2), "s", cat.store, cat.currency, cat.options)
    for v in cat.variants:
        print("  ", v.alias, v.title, v.available, v.price_cents, v.id)
    t = time.time()
    o = await M.poll(cat)
    print("poll", o.status, len(o.variants), round(time.time() - t, 2), "s", "same_hash", o.raw_sha256 == cat.raw_sha256)
    big = await M.search("Minimalist Hoodie Mega comfrt")
    t = time.time()
    c2 = await M.load_catalog(big[0]["product_id"], hints=["walnut", "XL"])
    print("big catalog", big[0]["title"], len(c2.variants), "variants", round(time.time() - t, 2), "s",
          "oos:", sum(1 for v in c2.variants if v.available is False), "| walnut:", [v.title for v in c2.variants if "Walnut" in v.title][:8])
    o2 = await M.poll(c2)
    print("poll big", o2.status, len(o2.variants), o2.error)

asyncio.run(main())
