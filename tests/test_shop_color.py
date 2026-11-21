"""Colour in the shop.dev catalog lane: the colour-specific search, its merge order and the anchors' colour words.
Fakes exist only here; no network is used. Amounts below are arbitrary test integers, not merchant prices."""
import pytest

import app  # noqa: F401
from app.merchants import shop

META = {"read_at": 1_800_000_000, "effective_at": 1_800_000_000, "response_hash": "h", "tool": "x"}


def variant(vid, seller_id, title, *, options=None, amount=100):
    v = {"id": f"gid://shopify/ProductVariant/{vid}", "title": title, "handle": f"h{vid}",
         "url": f"https://s{seller_id}.example/products/h{vid}?variant={vid}",
         "price": {"amount": amount, "currency": "USD"}, "availability": {"available": True},
         "condition": ["new"], "source": "shopify",
         "seller": {"id": f"gid://shopify/Shop/{seller_id}", "name": f"Seller {seller_id}",
                    "url": f"https://s{seller_id}.example"}}
    if options is not None:
        v["options"] = options
    return v


def prod(upid, title, variants=None):
    n = sum(ord(c) for c in upid)
    return {"id": f"gid://shopify/p/{upid}", "title": title,
            "variants": variants if variants is not None else [variant(n, n, title)]}


def upids(res):
    return [a["upid"].rsplit("/", 1)[1] for a in res["anchors"]]


class Catalog:
    """Stands in for reference/shop.py::call: search documents by exact query text, clusters by product id."""

    def __init__(self, by_query, image_doc=None, clusters=None, fail_queries=()):
        self.by_query, self.image_doc, self.clusters = by_query, image_doc, clusters or {}
        self.fail_queries = set(fail_queries)
        self.calls = []

    def __call__(self, tool, args):
        self.calls.append((tool, args))
        if tool == "search_catalog":
            if "like" in args:
                return self.image_doc or {"products": []}, dict(META, tool=tool)
            if args["query"] in self.fail_queries:
                raise shop.SourceError("Shop tool error")
            return self.by_query[args["query"]], dict(META, tool=tool)
        if args["id"] in self.clusters:
            return {"product": self.clusters[args["id"]]}, dict(META, tool=tool)
        docs = list(self.by_query.values()) + ([self.image_doc] if self.image_doc else [])
        found = next(p for d in docs for p in d["products"] if p["id"] == args["id"])
        return {"product": found}, dict(META, tool=tool)

    def text_queries(self):
        return [a["query"] for t, a in self.calls if t == "search_catalog" and "like" not in a]

    def count(self, tool):
        return sum(1 for t, _ in self.calls if t == tool)


GENERIC = "Acme Runner 2 Shoes"
TAUPE = "Acme Runner 2 Shoes taupe"
VISUAL = {"name": "Acme Runner 2 Shoes", "brand": "Acme", "part_number": "", "barcode": "",
          "variant_details": ["beige", "taupe", "monochromatic"], "query": "acme runner 2"}

G1 = prod("G1", "Runner 2 Shoes")
W = prod("W", "Acme - Men - Runner 2 - White/White/White")
K = prod("K", "Acme Runner 2 'Double Black'")
T1 = prod("T1", "Runner 2 Wonder Taupe AB1234")
W2 = prod("W2", "Acme Runner 2 'Triple White'")
T2 = prod("T2", "Acme Runner 2 Shoes", [variant(21, 21, "Acme Runner 2 Shoes", options=[
    {"name": "Color", "label": "Wonder Taupe / Aluminium"}, {"name": "Shoe size", "label": "9"}])])


def catalog(**kw):
    return Catalog({GENERIC: {"products": [G1, W, K, T1]}, TAUPE: {"products": [W2, T1, T2, G1]}}, **kw)


def test_no_model_number_adds_one_colour_search_with_the_most_specific_word(monkeypatch):
    fake = catalog()
    monkeypatch.setattr(shop._ref, "call", fake)
    res = shop.anchors_for(VISUAL)
    assert sorted(fake.text_queries()) == [GENERIC, TAUPE]          # exactly one extra search; "taupe", not "beige"
    assert res["query"] == GENERIC and res["color_query"] == TAUPE and res["photo_colors"] == ["beige"]
    searches = {r["mode"]: r for r in res["receipts"] if r["tool"] == "search_catalog"}
    assert set(searches) == {"text", "color"}
    assert searches["color"]["query"] == TAUPE and searches["text"]["query"] == GENERIC
    assert all(r["status"] == "ok" and r["source"] == "shop_catalog" for r in res["receipts"])


def test_colour_results_merge_ahead_and_matching_colour_comes_first(monkeypatch):
    fake = catalog()
    monkeypatch.setattr(shop._ref, "call", fake)
    res = shop.anchors_for(VISUAL)
    # merged catalog order is colour search then generic: W2, T1, T2, G1, W, K;
    # anchors: photo-colour match first, unknown colour next, a different colour last
    assert upids(res) == ["T1", "T2", "G1", "W2", "W", "K"]
    by = {a["upid"].rsplit("/", 1)[1]: a for a in res["anchors"]}
    assert [by[u]["catalog_rank"] for u in ("W2", "T1", "T2", "G1", "W", "K")] == [0, 1, 2, 3, 4, 5]
    assert by["T1"]["found_by"] == ["color", "text"] and by["T2"]["found_by"] == ["color"]
    assert by["G1"]["found_by"] == ["color", "text"] and by["W"]["found_by"] == ["text"]


def test_every_anchor_carries_color_words(monkeypatch):
    monkeypatch.setattr(shop._ref, "call", catalog())
    res = shop.anchors_for(VISUAL)
    by = {a["upid"].rsplit("/", 1)[1]: a["color_words"] for a in res["anchors"]}
    assert by == {"T1": ["beige"], "T2": ["beige"], "G1": [], "W2": ["white"], "W": ["white"], "K": ["black"]}


def test_color_words_cover_the_title_and_every_seller_variant(monkeypatch):
    cluster = prod("T1", "Runner 2 Wonder Taupe AB1234", [
        variant(1, 11, "Runner 2 Wonder Taupe AB1234"),
        variant(2, 22, "Acme Runner 2 (Taupe/Grey) AB1234"),
        variant(3, 33, "Runner 2 AB1234", options=[{"name": "Colour", "label": "Sand"},
                                                   {"name": "Size", "label": "Red"}]),
    ])
    monkeypatch.setattr(shop._ref, "call", catalog(clusters={"gid://shopify/p/T1": cluster}))
    res = shop.anchors_for(VISUAL)
    t1 = res["anchors"][0]
    assert t1["upid"] == "gid://shopify/p/T1" and t1["expanded"] is True
    assert t1["sellers"] == 4                            # the search row plus the three sellers get_product added
    # title, then each variant's title and colour option; "Size: Red" is not a colour option
    assert t1["color_words"] == ["beige", "grey"]


def test_budget_holds_with_the_extra_search(monkeypatch):
    fake = catalog()
    monkeypatch.setattr(shop._ref, "call", fake)
    res = shop.anchors_for(VISUAL)
    assert fake.count("search_catalog") == 2 and fake.count("get_product") == 4
    assert len(fake.calls) == res["calls"] == 6 and shop.MAX_CALLS == 8 and shop.MAX_PRODUCT_CALLS == 4
    expanded = [a["upid"].rsplit("/", 1)[1] for a in res["anchors"] if a["expanded"]]
    assert expanded == ["T1", "T2", "G1", "W2"]          # colour matches are expanded first

    fake = catalog(image_doc={"products": [prod("P", "Runner 2 photo match")]})
    monkeypatch.setattr(shop._ref, "call", fake)
    res = shop.anchors_for(VISUAL, image=b"\xff\xd8jpeg")
    assert fake.count("search_catalog") == 3 and fake.count("get_product") == 4
    assert len(fake.calls) == res["calls"] == 7 <= shop.MAX_CALLS
    assert upids(res) == ["T1", "T2", "G1", "P", "W2", "W", "K"]
    assert res["anchors"][3]["found_by"] == ["image"]
    assert shop.BUDGET_S == 12.0


def test_printed_model_number_keeps_the_old_behaviour(monkeypatch):
    visual = dict(VISUAL, part_number="ZZ9")
    query = "Acme ZZ9 Runner 2 Shoes"
    w9 = prod("W9", "Acme Runner 2 White ZZ9")
    fake = Catalog({query: {"products": [G1, T1, w9, K]}})
    monkeypatch.setattr(shop._ref, "call", fake)
    res = shop.anchors_for(visual)
    assert fake.text_queries() == [query]                 # no colour search
    assert res["color_query"] == "" and res["photo_colors"] == ["beige"]
    assert [r["mode"] for r in res["receipts"] if r["tool"] == "search_catalog"] == ["text"]
    # printed-number token first, then plain catalog rank: the taupe product is NOT moved up, the black one not down
    assert upids(res) == ["W9", "G1", "T1", "K"]
    assert fake.count("get_product") == 4 and len(fake.calls) == 5
    assert [a["color_words"] for a in res["anchors"]] == [["white"], [], ["beige"], ["black"]]


def test_no_colour_in_the_photo_means_no_extra_search(monkeypatch):
    visual = dict(VISUAL, variant_details=["monochromatic", "size 9"])
    fake = catalog()
    monkeypatch.setattr(shop._ref, "call", fake)
    res = shop.anchors_for(visual)
    assert fake.text_queries() == [GENERIC]
    assert res["color_query"] == "" and res["photo_colors"] == []
    assert upids(res) == ["G1", "W", "K", "T1"]           # catalog rank only
    assert all(isinstance(a["color_words"], list) for a in res["anchors"])


def test_query_that_already_names_the_shade_is_not_repeated(monkeypatch):
    visual = dict(VISUAL, name="Acme Runner 2 Wonder Taupe")
    query = "Acme Runner 2 Wonder Taupe"
    fake = Catalog({query: {"products": [W, G1, T1]}})
    monkeypatch.setattr(shop._ref, "call", fake)
    res = shop.anchors_for(visual)
    assert fake.text_queries() == [query] and res["color_query"] == ""
    assert upids(res) == ["T1", "G1", "W"]                # still ordered by the photo's colour


def test_colour_only_results_keep_the_colour_search_ahead(monkeypatch):
    a, b, c = prod("A", "Runner 2 Shoes"), prod("B", "Runner 2 Trainers"), prod("C", "Runner 2 Sneakers")
    fake = Catalog({GENERIC: {"products": [c, a]}, TAUPE: {"products": [a, b]}})
    monkeypatch.setattr(shop._ref, "call", fake)
    res = shop.anchors_for(VISUAL)
    assert upids(res) == ["A", "B", "C"]                  # no colour named anywhere: colour-search rank, then generic


def test_failed_colour_search_is_surfaced_and_the_generic_results_stand(monkeypatch):
    fake = catalog(fail_queries={TAUPE})
    monkeypatch.setattr(shop._ref, "call", fake)
    res = shop.anchors_for(VISUAL)
    failed = [r for r in res["receipts"] if r["status"] == "failed"]
    assert len(failed) == 1 and failed[0]["tool"] == "search_catalog" and failed[0]["mode"] == "color"
    assert upids(res) == ["T1", "G1", "W", "K"]           # generic rank, photo-colour match first, other colours last


def test_failed_generic_search_leaves_the_colour_results(monkeypatch):
    fake = catalog(fail_queries={GENERIC})
    monkeypatch.setattr(shop._ref, "call", fake)
    res = shop.anchors_for(VISUAL)
    failed = [r for r in res["receipts"] if r["status"] == "failed"]
    assert len(failed) == 1 and failed[0]["mode"] == "text"
    assert upids(res) == ["T1", "T2", "G1", "W2"]


def test_both_searches_failing_raises_with_receipts(monkeypatch):
    monkeypatch.setattr(shop._ref, "call", catalog(fail_queries={GENERIC, TAUPE}))
    with pytest.raises(shop.ShopError) as e:
        shop.anchors_for(VISUAL)
    assert sorted(r["mode"] for r in e.value.receipts) == ["color", "text"]
    assert all(r["status"] == "failed" for r in e.value.receipts)


@pytest.mark.parametrize("details, name, expected", [
    (["beige", "taupe", "monochromatic"], "Acme Runner 2 Shoes", "Acme Runner 2 Shoes taupe"),
    (["beige"], "Acme Runner 2 Shoes", "Acme Runner 2 Shoes beige"),
    (["navy blue", "white", "red"], "Acme Runner 2 Shoes", "Acme Runner 2 Shoes navy white"),    # two words at most
    (["off-white upper"], "Acme Runner 2 Shoes", "Acme Runner 2 Shoes off-white"),
    ([], "Acme Runner 2 Shoes Charcoal Grey", ""),               # the name already says it
    (["dark grey"], "Acme Runner 2 Shoes Charcoal", ""),         # the shade is already in the query
    (["monochromatic"], "Acme Runner 2 Shoes", ""),
    (None, "Acme Runner 2 Shoes", ""),
    ("taupe", "Acme Runner 2 Shoes", "Acme Runner 2 Shoes taupe"),
    (["taupe", 7, None], "Acme Runner 2 Shoes", "Acme Runner 2 Shoes taupe"),
])
def test_colour_query(details, name, expected):
    visual = {"name": name, "brand": "Acme", "part_number": "", "variant_details": details}
    query = shop._query(visual)
    assert shop._color_query(query, shop._photo_text(visual)) == expected      # "" = nothing to add, no extra search


def test_rows_carry_their_own_colour_words():
    doc = {"products": [prod("A", "Acme Runner 2 Shoes", [
        variant(1, 11, "Acme Runner 2 Shoes", options=[{"name": "Color", "label": "White"},
                                                       {"name": "Size", "label": "9"}]),
        variant(2, 22, "Acme Runner 2 Core Black / Cloud White"),
        variant(3, 33, "Acme Runner 2 Shoes", options=[{"name": "Size", "label": "Tan"}]),
        variant(4, 44, "Acme Runner 2 <b>Navy</b>", options=[{"name": "Colours", "label": "BLACK-"}]),
        variant(5, 55, "Acme Runner 2 Shoes"),
    ])]}
    assert [r["color_words"] for r in shop.rows_from(doc, 1)] == [["white"], ["black", "white"], [],
                                                                  ["blue", "black"], []]


def test_colour_option_names():
    opts = [{"name": "Color", "label": "White"}, {"name": "Colour", "label": "Sand"},
            {"name": "Colours", "label": "Red"},
            {"name": "Primary color", "label": "Navy"}, {"name": "Colorway", "label": "Bred"},
            {"name": "Colorful Size", "label": "Pink"}, {"name": "Size", "label": "Gold"}, {"name": "Color"},
            {"name": None, "label": "Green"}, "Color: Blue", None]
    assert shop._color_labels({"options": opts}) == ["White", "Sand", "Red", "Navy", "Bred"]
    assert shop._color_labels({}) == [] and shop._color_labels({"options": None}) == []
    for odd in (5, True, "Color: Red", {"name": "Color", "label": "Red"}):
        assert shop._color_labels({"options": odd}) == []


def test_colour_words_survive_the_query_length_cap(monkeypatch):
    long_name = "Acme " + " ".join(f"word{i}" for i in range(60))
    visual = {"name": long_name, "brand": "Acme", "part_number": "", "variant_details": ["taupe", "navy blue"]}
    query = shop._query(visual)
    assert len(query) > shop.MAX_QUERY
    got = shop._color_query(query, shop._photo_text(visual))
    assert len(got) <= shop.MAX_QUERY and got.endswith(" taupe navy") and got.startswith("Acme word0 word1")
    seen = []

    def call(tool, args):
        seen.append((tool, args))
        return {"products": []}, dict(META, tool=tool)
    monkeypatch.setattr(shop._ref, "call", call)
    res = shop.anchors_for(visual)
    sent = sorted(a["query"] for tool, a in seen if tool == "search_catalog")
    assert sent == sorted([query[:shop.MAX_QUERY], got]) and res["anchors"] == []


# ---------------------------------------------------------------- a family named only by its plain word

BEIGE, TAN = "Acme Runner 2 Shoes beige", "Acme Runner 2 Shoes tan"
PLAIN = dict(VISUAL, variant_details=["beige", "monochrome", "knit upper"])
B1 = prod("B1", "Acme Runner 2 Shoes Beige White CD5678")
S1 = prod("S1", "Acme Runner 2 Sand Strata")


def plain_catalog(**kw):
    return Catalog({GENERIC: {"products": [G1, W, K]}, BEIGE: {"products": [G1, B1]},
                    TAUPE: {"products": [T1, T2, W2]}, TAN: {"products": [G1, S1]}}, **kw)


@pytest.mark.parametrize("details, expected", [
    (["beige", "monochrome"], ["beige", "taupe", "tan"]),          # the catalog says "Wonder Taupe", never "beige"
    (["beige", "taupe"], ["taupe"]),                               # a shade was named: that word is the search
    (["tan", "taupe"], ["tan", "taupe"]),
    (["cream", "black"], ["cream black", "ivory black", "off-white black"]),
    (["blue", "cream"], ["blue cream", "navy cream", "blue ivory"]),          # the families take turns
    (["grey"], ["grey", "charcoal"]),                              # "gray" is a spelling, not a shade
    (["navy", "white"], ["navy white"]),
    (["white"], ["white"]),                                        # a family with no shade words
    (["monochrome"], []),
])
def test_colour_queries_try_the_shade_words_of_a_family_named_only_by_its_plain_word(details, expected):
    got = shop._color_queries(GENERIC, details + [GENERIC])
    assert got == [f"{GENERIC} {words}" for words in expected] and len(got) <= shop.MAX_COLOR_SEARCHES == 3


def test_plain_word_already_in_the_generic_query_still_gets_its_shades_searched():
    query = "Acme Runner 2 Shoes Beige"
    assert shop._color_queries(query, ["beige", query]) == [f"{query} taupe", f"{query} tan", f"{query} sand"]


def test_plain_colour_word_finds_the_colourway_the_catalog_names_by_a_shade(monkeypatch):
    fake = plain_catalog()
    monkeypatch.setattr(shop._ref, "call", fake)
    res = shop.anchors_for(PLAIN)
    assert sorted(fake.text_queries()) == sorted([GENERIC, BEIGE, TAUPE, TAN])
    assert res["color_query"] == BEIGE and res["color_queries"] == [BEIGE, TAUPE, TAN]
    by = {a["upid"].rsplit("/", 1)[1]: a for a in res["anchors"]}
    assert by["T1"]["found_by"] == ["color"] and by["T1"]["color_words"] == ["beige"]
    # the photo's colour family first (in merged catalog order), unknown colour next, other colours last
    assert upids(res) == ["B1", "T1", "T2", "S1", "G1", "W2", "W", "K"]
    assert [r["mode"] for r in res["receipts"] if r["tool"] == "search_catalog"].count("color") == 3


def test_budget_holds_with_three_colour_searches(monkeypatch):
    fake = plain_catalog()
    monkeypatch.setattr(shop._ref, "call", fake)
    res = shop.anchors_for(PLAIN)
    assert fake.count("search_catalog") == 4 and fake.count("get_product") == 4
    assert len(fake.calls) == res["calls"] == shop.MAX_CALLS == 8

    fake = plain_catalog(image_doc={"products": [prod("P", "Runner 2 photo match")]})
    monkeypatch.setattr(shop._ref, "call", fake)
    res = shop.anchors_for(PLAIN, image=b"\xff\xd8jpeg")
    assert fake.count("search_catalog") == 5 and fake.count("get_product") == 3
    assert len(fake.calls) == res["calls"] == shop.MAX_CALLS


def test_one_failed_shade_search_is_surfaced_and_the_others_stand(monkeypatch):
    fake = plain_catalog(fail_queries={TAN})
    monkeypatch.setattr(shop._ref, "call", fake)
    res = shop.anchors_for(PLAIN)
    searches = [r for r in res["receipts"] if r["tool"] == "search_catalog"]
    assert sorted(r["status"] for r in searches) == ["failed", "ok", "ok", "ok"]
    assert "T1" in upids(res) and "S1" not in upids(res)

