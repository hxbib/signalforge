# SignalForge · Carbon handoff

**Build a one-photo Dealza shopping agent for Gemini 4 NYC, Saturday November 21, 2026.** Someone shows the item they want. The app identifies the exact variant, finds the cheapest verified in-stock offer among retailers checked, and shows which cheaper-looking listing failed. A specific “tell me when…” request can also create a tested, reversible in-app watch on a permitted feed. **Primary track: 5 Sigma. Commerce bonus: shop.dev. Submission deadline: 5:00 PM New York.** Work from the actual clock. Internal freeze 4:15, form-ready 4:35, confirmation target 4:42.

## Paste this into Carbon

> Own this implementation end to end. Read START_HERE.md and spec/PRODUCT.md, immediately dispatch the four Neon lanes from ops/tasks.json, then read spec/INTERFACES.md, spec/RETAILERS.md, eval/PROTOCOL.md and ops/SHIP.md. Start with a single upload and a blank note. Use real Gemini 4 Neon, Gemini Decision 1 and Gemini 4 Carbon on the product path. Have the models do the searching, disambiguation and verification work on the shopper's behalf. Use merchant facts and executable rules to decide what qualifies. Surface a meaningful result before asking any optional question. Wire the supplied code into a browser, run the paired evaluation, and prepare the actual one-minute video and public links before the ET cutoffs. Nobody needs to approach another attendee. Follow the current source permissions and event rules. Disclose exactly what was written, integrated and verified during the event. Keep a human owner for the actual organizer submission and receipt.

## First 10 minutes

| Owner | First action | Evidence to share |
|---|---|---|
| Carbon | Start the event repo, assign disjoint paths, choose one launch command, open the official form, install/pin the event SDK and put credentials server-side. | SHA, venue clock, actual model IDs, first vertical-slice target. |
| Neon 1 · models | Run `python reference/find.py path/to/team-photo.jpg` on a real package with a visible barcode. Try a second photo without a barcode. Wire the outcome to the UI. | Correlated Neon + Decisions + Carbon traces, a real ambiguity and its resolution. |
| Neon 2 · commerce | Get a shopper-triggered Shop result and one actually working major-retailer evidence path. Check price basis, freshness and fulfillment separately for each. | Merchant link, listing ID, evidence fields, unresolved fields, permission for the use. |
| Neon 3 · interface | Implement the one-action flow and the evidence drawer. Start against the real server contract. | Browser recording of a fresh upload, keyboard access and one rejected offer. |
| Neon 4 · proof | Run the offline suite. Prepare the WDC sampler and five-shopping-case workflow, keep raw gold out of model inputs, wire the authorized-feed watch. | Test log, protocol freeze plan, rights-cleared shopping pool and who will seal the gold. |

## Run now

From the extracted directory containing this file, use Python 3.11+ in a new environment. Offline verification requires Pydantic 2 and Pillow. The live SDK version floor is taken from the supplied event guide.

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install 'pydantic>=2,<3' 'Pillow>=10'
python qa/check.py --verify-handoff
python -m pip install -r reference/requirements-live.txt
python reference/find.py ./private/new-photo.jpg
python reference/compare_offers.py 673419404235
```

Give the live SDK the event-issued `GEMINI_API_KEY` in the server environment. The barcode above is a development smoke input only. The no-note command runs the visible-barcode Shop path. With a trusted authorized SIGNALFORGE_MERCHANT_EXPORT it can also bind a printed model number and rank multiple sources. The web UI, active cross-provider orchestration, non-barcode catalog resolution, regional evidence and release assets are assigned work. There are no embedded merchant answers or claimed held-out scores. See qa/RESULTS.md for exactly what ran.

## Read by responsibility

- Product decisions, interaction budget and watch semantics — spec/PRODUCT.md
- Request/receipt contracts, endpoints, errors, ownership and persistence — spec/INTERFACES.md
- Merchant integrations, keys, identity, price basis and source permissions — spec/RETAILERS.md
- Frozen inputs, actual commands, labels, metrics and score interpretation — eval/PROTOCOL.md
- Timeline, live demo, one-minute video, attribution and submission — ops/SHIP.md
- Work dependencies, release gates and sources — ops/tasks.json, ops/gates.csv and ops/SOURCES.md

These are the current instructions. The two earlier packages and the initial wardrobe-monitor plan have been consolidated here. No second ZIP, sponsor PDF or earlier conversation is needed to start.

