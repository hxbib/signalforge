# Addendum A — "lowest price across stores" mode (added 14:13 ET; supersedes SPEC where they differ)

The user wants the deal-finder angle: one product, the lowest in-stock price across every Shopify storefront, and an
alert when it drops. This is now the **default mode** and the one to demo. Single-store variant watching stays as
the fallback and for restock requests.

## A1. What was verified live before writing this

- One `search_catalog` call (query + `like: [{id: <product gid>}]`, `condition: ["new"]`, limit 50) returned 47
  in-stock listings of a Hydro Flask 32 oz bottle across 39 stores, $27.99 to $44.95+.
- One `lookup_catalog` call accepts variant gids from many different products: 46 of 48 came back. `sweep()` keeps
  only the listings a lookup can re-read, so the watch tick stays one call.
- Search results are **not** all the same product. A "Panda Dunk" query in size 9 returned listings at $25 and $56
  next to $95–$170, and a "9 UK" among US 9s. Filtering these is the hard part and the reason this mode needs
  verification at all.

## A2. How it works (already implemented and tested)

1. `POST /api/sessions` takes a new form field `scope`: `sweep` (default) or `single`.
2. A `sweep` stage sits between `catalog` and `build` (10 stages in total with Addendum B's `judge`). In single scope it is marked `skipped`.
3. `shopmcp.sweep(query, product_id, sizes, colors)` returns ONE `Observation` whose `variants` are **offers**: one
   per store listing, `options = {"Store": seller, ...}`, title `"<Store>: <listing title> (<options>)"`,
   `product_id = "sweep:<gid>"`. Size and colour come from the two new Perception fields `size_values`,
   `color_values`; Shop's size filter is fuzzy, so listings whose own label does not match are dropped in code.
4. `pipeline.sweep_verify` asks Decision 1 **one yes/no question per listing in a single call**: is this the exact
   same new, genuine product as the reference? Result per listing is stored in `session.offers[]`:

   | Decision 1 | Price check | Status | Effect |
   |---|---|---|---|
   | yes, confidence ≥ 0.75 | at least half the median verified price | `included` | part of the watch |
   | yes, confidence ≥ 0.75 | under half the median | `unsure` ("less than half the typical price") | left out until a human ticks it |
   | confidence < 0.75 | any | `unsure` | left out until a human ticks it |
   | no, confidence ≥ 0.75 | any | `excluded` | never watched |

   Fewer than 2 included listings → the session falls back to single scope on its own and says so in the stage note.
5. The rest is unchanged: the included offers are the catalog. Neon compiles
   `Rule(target_variant_ids = offers, quantifier = "any", price_max_cents = X)`, which means "alert when any verified
   store has it in stock at or below X". Carbon and Decision 1 judge what-ifs such as "Bravo: … comes back in stock at
   $29.99". If the user gives no number ("tell me when it gets cheaper"), the ceiling is today's lowest in-stock
   price minus one cent, and the summary must state it.
6. Human control of listings: `POST /api/sessions/{id}/offers {variant_id, include}` sets one listing, then
   `POST /api/sessions/{id}/rebuild` re-runs from the sweep stage with no new search and no new Decisions call for
   listings.
7. Watcher: the monitor's state is now seeded from the arm-time observation, so "already at $27.99" is known-TRUE
   from the first second and does not fire unless the user asked for that. Alerts list every qualifying store,
   cheapest first, each with its own checkout link.

## A3. UI changes (W2)

- Forge input: a two-way switch above the `Forge watch` button: **Every Shopify store (lowest price)** | **This
  store only**. Sends `scope`.
- After the stage rail, when `session.scope == "sweep"`: a **listings strip** above the what-if wall. Header:
  "N verified listings in M stores · U unsure · R rejected", and the lowest verified in-stock price in 28 px with its
  store. Three collapsible groups from `session.offers` (included, unsure, excluded), each row: thumbnail, store,
  listing title, price, Decision 1 percentage (`round(p*100)`), `reason`. Unsure rows have `Include` / `Reject`
  buttons, included rows a small `Remove` → `POST offers`. After any change show a `Rebuild watch` button →
  `POST rebuild`, then poll as in `running`.
- Armed view, sweep scope: the Live panel becomes a **price board**: the monitor's `last.variants` that are in
  `rule.target_variant_ids`, sorted by price, with store, price, stock and a `Buy` link, the cheapest row
  highlighted; the ceiling drawn as a line between rows. The Reality Lab lists the same offers by store.

## A4. Eval changes (W3, W4)

- `/contribute` gets the same scope switch. In sweep scope, after the product is picked, call
  `GET /api/contribute/sweep?product_id=&query=<product title>` and show the raw listings (thumbnail, store, title,
  price). The contributor taps **every listing that is the exact product they would accept**, then enters the price
  limit. Save with `scope=sweep`, `catalog` = that whole raw Observation, `gold.target_variant_ids` = the tapped
  offers. No model output is shown; these are raw search results.
- Scoring is unchanged: the baseline (one Neon call on the raw listings, told that some may be different products)
  and SignalForge are both scored on the full raw list against the contributor's taps. A baseline that accepts a
  different size or a replica shows up as false alerts.
- `make_wild.py` produces single-scope tasks only. The sweep numbers come from the crowd set; say so on the Proof
  page. Target: at least 6 of the crowd tasks in sweep scope. The Proof table gains a `scope` column (it is in every
  result row).

## A5. Demo script changes (replaces the 0:15–0:55 rows of SPEC section 10)

| Time | Action | Line |
|---|---|---|
| 0:15 | Judge holds up or names any product and says a price: "tell me when anyone has this under forty dollars." | "Pick anything. Say what you'd pay." |
| 0:35 | Stages run; the listings strip fills. | "Shop found it in M stores. Decision 1 answered one calibrated question per listing, in one call: is this really the same product? These R are not: a different size, an accessory. These U look too cheap to trust, so they stay out until you say otherwise." |
| 0:55 | What-if wall, as before. | as before |
| 1:45 | Reality Lab: judge drops a rejected store's price (silent, with the reason), then a verified store's price (alert, with that store's checkout link). | "The cheapest price on the internet is useless if it's the wrong product." |

Q&A addition. *Is the cheapest listing real?* We never claim that. Listings under half the typical price are held
back, the store name is always shown, and the human decides. *Other retailers?* Shopify merchants today; any
retailer with a product API is one more adapter file. We do not scrape sites that forbid it.

## A6. Known limits to state honestly

- At most 50 listings per watch (one lookup call).
- "Same product" is Decision 1's judgement from titles, prices, options and the user's image; it is measured on the
  crowd set, not assumed.
- A listing that stops answering makes the overall state UNKNOWN until it answers again; an alert still fires when
  any verified listing qualifies, but a second alert after an unknown gap can be missed.
- Shipping and tax are not included in the price compared.
