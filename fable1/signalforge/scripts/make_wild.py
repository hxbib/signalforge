"""Build the 'wild' eval set: REAL products sampled from Shop, gold labels BY CONSTRUCTION, messy instructions written
by Hydrogen personas that never see any system output, image = the product's real photo.
    cd backend && python ../scripts/make_wild.py 30 20261121
This set is disclosed as synthetic-instruction / real-product. The independent set is the crowd set."""
import asyncio, os, random, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))
import httpx
from signalforge import evalcore, llm, prompts, shopmcp
from signalforge.engine import money

QUERIES = ["running shoes", "rain jacket", "hoodie", "denim jeans", "backpack", "ceramic mug", "yoga leggings", "wool beanie",
           "sunglasses", "water bottle", "dress shirt", "sneakers limited", "linen dress", "trail shoes", "phone case"]


async def main():
    n, seed = int(sys.argv[1]), int(sys.argv[2])
    rng = random.Random(seed)
    made = 0
    os.makedirs("uploads", exist_ok=True)
    async with httpx.AsyncClient(timeout=20, follow_redirects=True) as http:
        while made < n:
            hits = await shopmcp.search(rng.choice(QUERIES), limit=10)
            hit = rng.choice([h for h in hits if h["options"]] or hits)
            obs = await shopmcp.load_catalog(hit["product_id"])
            if len(obs.variants) < 3 or not obs.image_url:
                continue
            v = rng.choice(obs.variants)
            kind = rng.choice(["one", "one", "group", "one_price", "one_price", "group_price", "vague"])
            if kind.startswith("group") and obs.options:
                name = rng.choice(list(v.options))
                targets = [x for x in obs.variants if x.options.get(name) == v.options[name]]
                desc = f"ANY variant where {name} is '{v.options[name]}' becomes available"
            else:
                targets, desc = [v], f"exactly the variant '{v.title}' becomes available"
            ceiling = None
            if kind.endswith("price"):
                ceiling = int((v.price_cents or 5000) * rng.choice([0.7, 0.8, 0.9]) // 100 * 100)
                desc += f" AND costs {money(ceiling, obs.currency)} or less"
            gold = {"target_variant_ids": [t.id for t in targets], "price_max_cents": ceiling, "notify_if_already_true": False, "ambiguous": kind == "vague"}
            if kind == "vague":
                text = rng.choice(["let me know when this gets cheap", "tell me when it's back", "ping me if there's a good deal on one of these"])
            else:
                w, _ = await llm.generate_json("persona", llm.HYDROGEN, [llm.text(prompts.PERSONA.format(style=rng.choice(prompts.PERSONA_STYLES))),
                                               llm.text(f"PRODUCT: {obs.title}\nOPTIONS: {obs.options}\nTARGET: tell me when {desc}.")], prompts.PersonaWire, "low")
                text = w.instruction
            img = (await http.get(obs.image_url)).content
            path = os.path.join("uploads", f"wild_{made}.jpg")
            open(path, "wb").write(img)
            evalcore.save_task("wild", f"hydrogen-persona seed={seed}", {"image_path": path, "image_mime": "image/jpeg", "audio_path": None, "audio_mime": None, "text": text},
                               obs.model_dump(), gold)
            made += 1
            print(made, kind, "|", obs.title[:40], "|", text[:90])

asyncio.run(main())
