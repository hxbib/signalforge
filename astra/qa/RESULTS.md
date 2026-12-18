# Handoff checks · November 21, 2026

**57 local automated regression tests passed.** The raw run is in test-run.txt. They exercise the merged reference implementation with synthetic or local development data. They do not measure competition performance.

| Exercised | What the checks establish |
|---|---|
| Purchase and sources | Exact GTIN, native Shop vs external rows, retailer URLs/conditions, strict stock, pickup/ZIP, unknown delivered cost, taxes/fees, tied winners, wrong item, source conflict, expired observation and partial coverage. A synthetic merchant feed and Shop response jointly rank through the same production evaluator. |
| Decision and interaction | An unambiguous gate skips the second call, a recoverable single item gets one automatic crop, a generic reference to two products cannot silently select one, and conflicting recovered model information keeps the ambiguity. Decision results in these tests are injected values; venue service calls are still required. |
| Watch | Restock vs price crossing, strict vs inclusive cap, four reachable interpretations, explicit phrase → proof with zero buyer answers, uncertain phrase → one meaningful question, unknown gap suppression, pause, restart, duplicate event and SQLite rollback. |
| Evaluation utilities | A synthetic WDC-shaped corpus produces four balanced strata and blinded inputs; matching digests, errors in denominator, false accepts, sealed five-basket inputs, tied-winner scoring and wrong-stock seller counts. No real test labels or benchmark result are shipped. |
| Packaging | The task dependency graph has 15 valid work items and the venue release ledger has 22 pending gates. Python syntax, file digests, archive CRC and an unpacked-copy regression run are checked during packaging. |

Run `python qa/check.py --verify-handoff` on the pristine extracted package. Run `python qa/check.py` after making implementation changes. Raw per-case data, private credentials and cached Python files are excluded from the ZIP.

**Must be exercised at the event:** runtime model keys and real Neon/Carbon/Decision 1 calls, actual shop.dev and major-retailer evidence, geographic fulfillment and source permissions, rights-cleared holdout scores, browser and deployment, a genuine one-minute recording, public links and confirmed submission. This package contains implementation code and an event plan; the competition app has not been deployed or submitted by this handoff.

