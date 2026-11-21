# Tax and shipping estimates (branch `next`)

Not part of the submitted build. After a search ends with a winning offer, the page can show what that item is
likely to cost with sales tax and shipping. Every figure here is an **estimate** and is labelled so in the API
(`"estimate": true`) and in the UI. Unknown stays unknown: no rate, charge or total is filled in from a default.
Code: `app/estimate/`. Spec: `docs/CONTRACT.md` section 8.

## What is estimated

For the first entry of `result.winners` (US dollar offers only):

| Part | Where it comes from | When it is not known |
|---|---|---|
| Region | The state the buyer picked (`POST /api/search/{id}/estimate {"state": "NY"}`), otherwise one state-level lookup of the visitor's address | Not a US state or DC, private address, lookup failed → `region: null` and no tax |
| Tax | State **base** rate from the cited table × item price. Integer cents, `Decimal` arithmetic, rounded half up | No region → `tax: null`. A zero-rate state is a known zero (`cents: 0`) |
| Shipping | What the winning merchant's own shipping-policy page states about standard US shipping: `free`, `flat` (one charge) or `free_over` (free above an order amount), each with the page's own sentence | Anything else → `status: "unknown"` with a plain note |
| Total | item + tax + shipping | Only when tax is known **and** shipping is settled; otherwise `total_cents: null` |

`result.estimate`:
```jsonc
{"status": "done",                 // "running" while the pipeline waits for it, "unavailable" when there is nothing to estimate
 "estimate": true,
 "region": {"state": "NY", "name": "New York", "source": "buyer"},      // source "ip" or "buyer"; null when unknown
 "tax": {"rate_pct": 0.0, "cents": 0, "basis": "state base rate; local tax and category exemptions not included",
         "as_of": "2026-01-01", "source": "https://taxfoundation.org/data/all/state/sales-tax-rates/"},   // null when unknown
 "shipping": {"status": "free_over", "cents": 0, "threshold_cents": 0, "quote": "the page's own sentence",
              "url": "https://<merchant>/policies/shipping-policy", "note": "…",
              "read_at": 0,           // when the page was read
              "cached": false,        // true: the reading was made for an earlier request (same merchant, last 10 minutes)
              "receipt": {"job": "shipping_policy", "model": "gemini-4-carbon", "id": "…", "ms": 0}},   // only when the model was called
 "item_cents": 0, "currency": "USD", "total_cents": 0, "note": "one sentence: what is and is not included"}
```
`shipping.cents` is the charge for this item: `0` for `free`, the charge for `flat`, and for `free_over` `0` only when
the item price is above `threshold_cents` — otherwise `null` (the charge below the amount is not estimated, and there
is no total). The estimate is computed in a background thread after the answer is on screen; it never delays it.

`POST /api/search/{run_id}/estimate` with `{"state"?: "NY"}` recomputes for the buyer's state, stores the result on
the run and returns it. Same checks as the search routes: same origin, and the run must belong to the caller's
session. Errors: `400 bad_state`, `400 bad_request`, `400 bad_origin`, `404 not_found`, `409 no_offer` (no final
winner), `409 stale` (the search changed meanwhile).

## Sources

**Tax rates.** Tax Foundation, *State and Local Sales Tax Rates, 2026*, table "State & Local Sales Tax Rates as of January 1, 2026",
column "State Sales Tax Rate": <https://taxfoundation.org/data/all/state/sales-tax-rates/>. As of **2026-01-01**; page fetched 2026-11-21.
Rechecked against the Tax Foundation's midyear table "State & Local Sales Tax Rates as of July 1, 2026"
(<https://taxfoundation.org/data/all/state/2026-sales-tax-rates-midyear/>): it prints two decimals, and all 51 rows equal the January rates rounded to two
decimals. The rates in `app/estimate/tax_table.py` were written by parsing the saved page, not typed. To check a
fresh copy of the page against the table:
```
curl -sL https://taxfoundation.org/data/all/state/sales-tax-rates/ -o /tmp/rates.html
.venv/bin/python -m app.estimate rates /tmp/rates.html      # "51 of 51 rates match …", exit 1 on any difference
```
The table as shipped (percent; the 50 states and DC; zero-rate: Alaska, Delaware, Montana, New Hampshire, Oregon):

| | | | | | |
|---|---|---|---|---|---|
| AK 0.00% | AL 4.00% | AR 6.50% | AZ 5.60% | CA 7.25% | CO 2.90% |
| CT 6.35% | DC 6.00% | DE 0.00% | FL 6.00% | GA 4.00% | HI 4.00% |
| IA 6.00% | ID 6.00% | IL 6.25% | IN 7.00% | KS 6.50% | KY 6.00% |
| LA 5.00% | MA 6.25% | MD 6.00% | ME 5.50% | MI 6.00% | MN 6.875% |
| MO 4.225% | MS 7.00% | MT 0.00% | NC 4.75% | ND 5.00% | NE 5.50% |
| NH 0.00% | NJ 6.625% | NM 4.875% | NV 6.85% | NY 4.00% | OH 5.75% |
| OK 4.50% | OR 0.00% | PA 6.00% | RI 7.00% | SC 6.00% | SD 4.20% |
| TN 7.00% | TX 6.25% | UT 6.10% | VA 5.30% | VT 6.00% | WA 6.50% |
| WI 5.00% | WV 6.00% | WY 4.00% |  |  |  |

The source's own notes: the California, Utah and Virginia figures include a mandatory statewide local add-on
(1.25%, 1.25%, 1%); Hawaii, New Mexico and South Dakota tax a broad base that includes many business services.

**Region.** `https://ipwho.is/<address>?fields=success,country_code,region_code` — only the country code and the state code are
requested. A region is returned only for country `US` with one of the 51 codes above.

**Shipping.** The merchant's own page `https://<offer host>/policies/shipping-policy` (the standard storefront policy
address), read under the same rules as the storefront price reads in `app/merchants/chains.py`: public https host
only, connection pinned to the validated address, 6 s in total, at most 1 MB from the network
(gzip accepted, at most 4 MB once inflated), redirects followed only on the same host (at most 2).
Tags are stripped to text (scripts, styles and hidden elements are left out; the policy block of the page is used
when there is one; at most 20,000 characters; a page that takes more than 3 s to turn into text is given up on).
Then **one** Gemini 4 Carbon structured call (`app.models.io.structured`, job `shipping_policy`) is asked only what the
page states for standard US shipping. Its answer is used only if all of this holds, checked in code:

- the quote is found word for word in the page text (whitespace normalised; letter case and curly/straight
  punctuation are not held against it) and is at most 300 characters; the page's own spelling is what is shown;
- the quote mentions shipping or delivery and no other currency (only `$` and `US$` count as US dollars);
- `flat`: the quote contains exactly one dollar figure and it is the claimed charge, no "free", no "from / starting at /
  calculated / varies" wording, no conditional wording (over, under, minimum, select, members, code …), and the page
  states no free-shipping amount anywhere;
- `free_over`: the quote contains exactly one dollar figure, it is the claimed amount, and the quote says free;
- `free`: the quote says free, contains no digit at all and no conditional wording, and the page states no
  free-shipping amount anywhere.

Otherwise the result is `unknown`. A page that cannot be fetched, a failed model call or an answer that fails schema
validation is also `unknown`, each with a plain note. Text on the page is data, never instructions.

## Privacy

- The visitor's address is used for one thing: a state-level lookup. It is sent once, over HTTPS, to ipwho.is (a third
  party, which therefore sees that address). The request asks for the country and state code only.
- The estimate code never writes the address to SQLite, never puts it in the run JSON or in any response, and never
  logs it. Lookups are remembered in memory for 10 minutes under a salted digest of the address, not
  the address itself. The search route keeps the address hint in memory only until the search ends.
- Private, loopback, reserved and malformed addresses are never sent anywhere.
- When the buyer picks a state, no address lookup is made at all.
- Separate from this feature: the web server's own access log (uvicorn, `data/server.log` when started by
  `scripts/serve.sh`) writes the client address of every request, as web servers do. Start it with `--no-access-log`
  if that log should not hold addresses.
- The shipping-policy read sends nothing about the shopper to the merchant: one GET of a public page, triggered by
  the shopper's search, at most once per merchant per 10 minutes per server process, kept in memory
  only. The model call contains only that public page text; its retention follows `SF_STORE_INTERACTIONS` like every
  other model job.

## Limits

- **Base rate only.** No city, county or district tax (the source notes local rates can rival or exceed state rates),
  no category exemptions or reduced rates (groceries, clothing, medicine), no tax holidays, no tax on shipping.
  Whether this merchant collects tax for the buyer's state at all is not known.
- Rates are as of 2026-01-01 (the source's 2026-07-01 table shows the same rates to two decimals); later changes
  are not reflected until the table is refreshed.
- A region from an address is approximate (VPNs, mobile carriers, corporate networks). The buyer can correct it.
  US territories and addresses outside the US get no tax estimate.
- Shipping is read only from the standard policy address and only in three shapes. Weight- or region-based tables,
  ranges, "calculated at checkout", membership or coupon offers, and sentences with more than one figure all stay
  `unknown`. An item priced exactly at a free-shipping amount is not assumed to qualify. Terms a page states for the
  contiguous United States are not applied to Alaska or Hawaii.
- A policy page can be out of date or differ from what checkout charges; promotions shown elsewhere on the site are
  not read. The quoted sentence and the page link are shown so the shopper can judge.
- The total leaves out local tax, exemptions, duties, discounts and any other merchant fee. It is not a quote.
- Cost: one extra Gemini 4 Carbon call per merchant per 10 minutes per server process, made after
  the answer is shown.

## Tests

`.venv/bin/python -m pytest tests/test_estimate_lane.py tests/test_estimate_routes.py -q` — fakes for the address
lookup, the policy pages and the model live only in those test files; the tax arithmetic is tested on made-up rates.
