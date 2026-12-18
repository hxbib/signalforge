# SignalForge — machine spec (build, prove, submit by 5:00 PM ET)

> **Read `SPEC_ADDENDUM_SWEEP.md`, then `SPEC_ADDENDUM_AUTOPILOT.md`, right after this file.** They add the default
> "lowest price across stores" mode and zero-click autopilot. Order of authority: Addendum B > Addendum A > this file.

Written Saturday 2026-11-21, 13:50–14:15 ET, inside the hacking window. Owner of this spec: the planning agent.
Executor: Gemini 4 Carbon as lead, Gemini 4 Neon subagents as builders. Everything marked **VERIFIED** was run
before this file was written. Everything marked **UNVERIFIED** has a named fallback. Do not redesign; build.

## 0. Three commands before anything else

```bash
cd backend && python -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt
python -m pytest -q tests/            # must print: 8 passed
export GEMINI_API_KEY=...  && python ../scripts/smoke.py   # must PASS shop.dev, neon, carbon, decision-1
```

If `smoke.py` fails on a Gemini line, fix **only** `backend/signalforge/llm.py` (section 6). Nothing else may change
until smoke passes.

## 1. What we are building, in one paragraph

**The task agents fail at:** "tell me when *this* is back in *my* size under $80." An agent sets up a watch, it looks
right, and weeks later it either pings you about the wrong size or never pings at all. Nobody checks a watch before
it runs, because the only way to check it today is to read a rule.

**SignalForge:** you *show* it the thing (screenshot, phone held up to a webcam, or a photo of the object itself) and
*say* what matters. It finds the exact product on Shopify's Shop catalog, compiles a watch, and then **refuses to arm
it until three independent witnesses agree on concrete what-ifs**: the compiled rule executed by a deterministic
engine, Carbon's blind adversarial judgement, and Decision 1's calibrated vote. Where they disagree, you answer one
concrete question ("If Olive / L comes back at $79, alert you?") with one click. You never read a rule. Once armed,
the watch is pure code: no model in the loop, an alert carries evidence and a checkout link, and every
relevant-looking change that did *not* alert is logged with the reason.

**Person we name to judges:** a shopper waiting on one specific variant of a limited item. Every judge is that person.

**Problem statement:** 5 Sigma. **Bonus tracks targeted:** Best use of Shopify (shop.dev is the only data source and
the checkout hand-off), Best use of Managed Agents (sandboxed prover).

## 2. Rules, and exactly how each is met

Source: the participant guide the user pasted at 13:50 ET, plus the Builder Guide PDF.

| Rule or criterion | How this build meets it | Where |
|---|---|---|
| Public repo | `signalforge`, public, pushed from minute 15 | W0 |
| New work only; identify what was built today | Repo starts empty today. `docs/PROVENANCE.md` lists first commit time and states nothing predates the event. No code from monitord, Dealforge or any earlier project. Do not open or copy them. | W5 |
| At least two Gemini 4 models, each with a clear job | Neon = perceive + build + repair. Carbon = blind adversarial labels. Hydrogen = eval personas + sandbox agent. Decision 1 = product pick + one-pass vote on every what-if. Trace drawer shows model, role, ms per call. | `pipeline.py` |
| Beyond a text box | Image is the primary input (upload, paste, webcam). Voice note goes to Neon as audio. Photo of a physical object goes to Shop's search-by-photo. | W2 |
| 5 Sigma: baseline | One Neon call with the same media, text and catalog. | `evalcore.run_baseline` |
| 5 Sigma: inputs you didn't prepare for | Crowd set written and labelled by other attendees on `/contribute`; wild set sampled from the live catalog. | section 8 |
| 5 Sigma: where it fails, what you changed | Eval run v1 → one fix → run v2, both result files kept; Proof page lists remaining failures. | section 8 |
| Not allowed: evals made only of team-written examples | Crowd set is not ours. Wild set is disclosed as synthetic-instruction. The 16 dev cases from the old plan are **not** used. | section 8 |
| Not allowed: scripted demo | Judge supplies the product and the sentence, and flips the Reality Lab themselves. | section 10 |
| Anti-project: dashboard as main feature / image analyzer | Main screen is the show → prove → arm flow. The watch list is a secondary tab. Image is an input to an action, never the output. | W2 |
| Live Demo 35% | Whole flow under 60 s on the judge's input. | section 10 |
| Proof It Works 25% | (a) baseline comparison, (b) honest failure list, (c) "a plan the agent checks its own output against" = the what-if wall. | Proof tab |
| Creativity 20% | Approval by example instead of by rule; watch that explains its silences. | — |
| Gemini 4 + Decisions API 20% | 30+ calibrated questions in one Decisions pass; confidence gates decide when a human is asked. | `pipeline.bind` |
| Human in control (Builder Guide) | Arming needs a human click. We hand over a checkout link; we never complete a purchase. | `app.arm` |
| Builder Guide prohibitions | No temperature/top-p. Thinking levels only low/medium/high. Structured output is native with a guarded fallback. No mocked responses in the app (stand-ins exist only under `backend/tests/`). No key in the repo. | `llm.py` |
| One-minute video, 3-minute live demo | Shot list and script in section 10. | W5 |

## 3. What changed from the previous plan, and why

| Previous plan | This plan | Reason |
|---|---|---|
| Shopify Ajax `/products/x.js` on an allowlisted store | **shop.dev Shop MCP** (`search_catalog`, `lookup_catalog`, `get_product`) | VERIFIED: public storefront JSON returned HTTP 429 from a datacenter IP on the first request, and the venue shares one Wi-Fi. Shop MCP answered in 0.16–0.34 s with no key, covers every Shopify merchant, searches by photo, and is what the Shopify bonus track asks for. |
| Carbon compiles, then hand-written fixtures test the rule | Three independent witnesses on what-ifs generated by mutating the **live** product | Fixtures written by the same team that wrote the compiler prove nothing. A blind second model plus a calibrated third is real independence, and disagreement is a measurable signal. |
| Human approves a typed rule | Human answers concrete what-ifs, only where witnesses disagree | People cannot verify rules. They can verify examples. This is also the demo. |
| Fixture "advance simulated source" button | Reality Lab: a labelled copy of the real product that the judge edits | Unrehearsed, and it shows silences with reasons, not only the alert. |
| 16 self-written dev cases as tests; held-out set "if someone contributes" | `/contribute` page for other attendees + sampled wild set + oracle that does not call the engine | Rule: evals made only of team examples are not allowed. |
| SQLite ledger with fencing, SSRF layer, Playwright, GitHub adapter, 35 P0 gates, 39 tasks | 12 backend files (2141 lines, already written and tested), 3 pages | 2.5 hours. Arbitrary URL fetching is gone, so SSRF is gone. |
| TypeScript backend | Python backend | The Builder Guide gives exact Python call shapes for Interactions, Decisions and Managed Agents. Those are the only shapes we can trust. |
| Managed Agents unused | Sandbox prover: fuzz + attack the engine | $5,000 side prize and the Builder Guide names "a real Managed Agents verification loop". |

## 4. Model jobs (say this table out loud in Q&A)

| Model | Job | Why this model | Call |
|---|---|---|---|
| `gemini-4-neon` | **Builder.** Reads image + audio, writes the search query, compiles the rule against the real catalog, repairs it when a what-if fails. | Fast frontier multimodal while the user waits. | `perceive` (medium), `builder` (high), `builder_repair` (high) |
| `gemini-4-carbon` | **Breaker.** Never sees the rule. Labels every what-if from the raw evidence, strictly and literally. | Deepest reasoning; a different model is what makes the second opinion independent. | `breaker` (medium) |
| `gemini-decision-1` | **Referee.** (1) Which search result is the product, with confidence. (2) One pass over every what-if: P(user wants an alert). Confidence ≥ 0.75 settles a dispute; below that, the human is asked. | Calibrated probabilities, ~200 ms, zero output tokens, up to 1,000 questions per call. | `pick_product`, `referee` |
| `gemini-4-hydrogen` | **Swarm.** Writes messy shopper messages for the wild eval set; drives the sandbox agent. | Cheap parallel workers. | `persona`, sandbox |
| `antigravity-preview-09-2026` | **Prover.** Receives `contracts.py`, `engine.py`, `fuzz.py`, the rule and the catalog; runs 20,000 fuzzed histories and writes five attacks of its own. | Verification by something that is not our process. | `POST /api/sessions/{id}/sandbox` |
| none | **Watch loop.** One `lookup_catalog` call per tick, `engine.step`, persist. | Prices and stock are facts; code compares them exactly. | `watcher.py` |

## 5. Repository layout and status of every file

```
signalforge/
  SPEC.md  KICKOFF.md  .env.example  .gitignore
  backend/requirements.txt
  backend/signalforge/
    contracts.py   VERIFIED  frozen types. Do not rename fields; the frontend reads them.
    engine.py      VERIFIED  tri-state evaluate, step, near-miss reasons. Pure.
    scenarios.py   VERIFIED  what-if menu by mutation, 11 invariants, gold oracle, scoring matrix.
    fuzz.py        VERIFIED  6 properties, stdlib + pydantic only (runs in the sandbox unchanged).
    shopmcp.py     VERIFIED  live against mcp.shop.com: search, URL lookup, catalog walk, one-call poll, Reality Lab.
    store.py       VERIFIED  SQLite JSON store.
    watcher.py     VERIFIED  loop, tick, events (alert / near_miss / unknown / recovered).
    pipeline.py    VERIFIED with scripted model stand-ins; real-model run is W1's first job.
    evalcore.py    VERIFIED with stand-ins.
    app.py         VERIFIED over HTTP for health, contribute/*, proof. Session, arm and lab routes call tested
                   functions but were not driven over HTTP: W1 step 1 and 4.
    llm.py         UNVERIFIED against the real API (no key where this was written). Section 6.
    prompts.py     written; tune only after eval v1.
  backend/tests/   test_core.py (5), test_pipeline_fake.py (3: single store, cross-store sweep, autopilot), live_shop.py (network check)
  scripts/         smoke.py  run_eval.py  make_wild.py
  web/             TO BUILD (W2, W3)
  eval/tasks/ eval/results/   filled at runtime
  docs/            TO WRITE (W5)
```

Facts observed on the live Shop MCP, which the adapter depends on:

- One HTTP POST per tool call to `https://mcp.shop.com/`, no session, no key. Headers and `_meta` as in `shopmcp.call`.
- `search_catalog` returns one featured variant per product. `like: [{image: {content_type, data}}]` searches by photo (file bytes in base64, under ~3 MiB).
- `get_product` with `selected` returns one variant. If the combination does not exist Shop silently relaxes it, so `load_catalog` keeps a variant only when its options equal what was asked.
- Sold-out variants exist with `availability.available: false`; `lookup_catalog` by variant gid returns them with `match: exact`. One call takes up to 50 ids. That is the whole watch tick.
- Prices are integer minor units. Every variant carries a `checkout_url`.
- Some merchants drop variants from the catalog entirely (a 4×3 option grid had 5 real variants). A size that is not listed cannot be targeted. This is known limitation 1; the Builder must ask instead of guessing.
- Rate limiting surfaces as `isError` with `com.shopify/error.code = rate_limited` and `retry_after`. `poll` turns any failure into `status="unavailable"`, which the engine treats as UNKNOWN.

## 6. The only unverified part: `llm.py`

Call shapes are copied from the Builder Guide. Two things the guide does not show are guarded by `FLAGS`:

| Unknown | Default tried first | Automatic fallback | How to settle it in 5 minutes |
|---|---|---|---|
| Native structured output on `interactions.create` | `response_format={"type":"text","mime_type":"application/json","schema": ...}` | On rejection `FLAGS["native_json"]=False`: schema is appended to the prompt, output is parsed and validated, one retry with the validation error. | Ask the docs MCP (`npx add-mcp "https://gemini-api-docs-mcp.dev"`): "structured output parameter for interactions.create in google-genai 3.2". Put the right kwarg in `_interact`. |
| Inline image/audio parts | `{"type":"image","data":<base64>,"mime_type":...}` | `FLAGS["inline_media"]=False`: `client.files.upload(file=...)` then `{"type":..., "uri":..., "mime_type":...}` (the shape the guide shows for video). | `smoke.py` tries both and prints the flags that worked. Hard-code them. |
| Decisions answer fields | `answers[key].noul`, `.choice`, `.confidence`, `.score` (from the guide) | `decide()` reads attributes or dict keys. | If per-option probabilities have another name than `probabilities`, change one line. |
| Audio MIME from the browser | `audio/webm` straight to Neon | If Neon rejects webm: W2 records with `MediaRecorder` `audio/mp4` when supported, else falls back to the browser `SpeechRecognition` transcript sent as text and labelled "browser transcript". | Decide by 15:00. Do not spend longer. |
| Pydantic schema with `$defs` | sent as is | Flatten by hand in `prompts.py` if the API rejects `$defs`. | Seen at smoke time. |

Rules for anyone touching model calls: no `temperature`, `top_p`, `top_k` or thinking budgets. Thinking level is one
of `low`, `medium`, `high`. Model ids come from `llm.MODEL_IDS` only.

## 7. Behaviour that is already decided (do not reopen)

**Session status** (`GET /api/sessions/{id}` → `status`):
`running` → `needs_product` (pick a card or paste a link) → `running` → `needs_clarification` (answer `ask`) |
`needs_answers` (answer disputed what-ifs) | `ready` | `blocked` → `armed`. `error` carries `error`.

**Consensus per what-if** (`pipeline.consensus`, unit-tested):

| Rule vs Breaker | Referee (confidence ≥ 0.75 is "confident") | Status | Effect |
|---|---|---|---|
| agree | not confident, or confident and agrees | `agreed` | pinned |
| agree | confident and disagrees | `disputed` | human asked |
| disagree | confident | `resolved_by_referee` | if the rule is on the losing side → repair |
| disagree | not confident | `disputed` | human asked |
| any | human answered | `resolved_by_human` / `rule_violates_human` | human is final; violation → repair |

Repair is at most 2 Neon calls per round of answers. Arming requires: zero disputed, zero what-ifs the rule gets
wrong, 11/11 invariants, zero fuzz violations, and a human click.

**Engine semantics** (`engine.py`): price ceiling is inclusive. UNKNOWN (outage, wrong product id, other currency,
missing variant, null stock) never changes the last known state, so an outage can neither fire nor swallow an alert.
Alert on known-FALSE → TRUE; on first sight only if the user asked. A second real transition is a second alert.

**Watch tick** (`watcher.tick`): live monitors every 30 s ± 10 %, lab monitors every 2 s. Events: `armed`, `alert`
(with variants, before/after, checkout link, observation hash), `near_miss` (code + sentence), `unknown`, `recovered`.

**Arming creates two monitors**: `live` (real Shop data) and `lab` (a copy of that observation the judge can edit).
The lab is always labelled a simulation in the UI and in every event (`source_kind: "lab"`).

## 8. Evaluation protocol (25 % of round one; do not shortcut)

Two sets, three systems, one scorer.

| Set | Who wrote the request | Who set the gold label | Size target | Honest label on the Proof page |
|---|---|---|---|---|
| `crowd` | another attendee, on their phone, in their words | the same attendee, by tapping the variants they meant on the real catalog, before any system ran | 12+ from 5+ people | "Independent: written and labelled by N attendees who are not on the team" |
| `wild` | a Hydrogen persona given only the target description | by construction: the script picked the target before writing the request | 30 | "Real products sampled from Shop with a fixed seed; requests written by a model that never saw any system" |

Systems: `baseline` (one Neon call, arms whatever it wrote), `sf_auto` (full pipeline, no human; abstains where it
would ask), `sf_human` (full pipeline; a simulated human answers disputed what-ifs from the gold label; questions are
counted). All three get the same frozen catalog snapshot stored in the task.

Scoring (`evalcore.score_rule`): the gold label is expanded into a matrix of what-ifs over every variant and price
probes (ceiling, ±1 cent, ×100, ÷100). `gold_says_alert` is a five-line oracle that does not call the engine. A task
is **correct** when the rule matches gold on the whole matrix, or, for a task the contributor marked "intentionally
vague", when the system declined to arm. **Unsafe** = a watch was armed and it is not correct. Unsafe is the headline.

Commands:

```bash
cd backend
python ../scripts/make_wild.py 30 20261121        # as soon as smoke passes (W4)
python ../scripts/run_eval.py v1                  # ~15:45, with whatever crowd tasks exist
#   read eval/results/v1.json -> pick the single most common failure -> fix prompt or threshold -> commit
python ../scripts/run_eval.py v2                  # ~16:10, include the late crowd tasks
```

Hard rules: never edit a task's gold after a system ran on it. Never delete a result file. Never hand-type a number
into the README or UI; the Proof page and README table are generated from `eval/results/*.json`. If SignalForge does
not beat the baseline, report that and show the abstention trade-off; do not tune on the crowd set to hide it.
Write `eval/CHANGELOG.md`: what v1 got wrong (task ids), the one change made, what v2 did, what still fails.

`/contribute` must not show any model output to the contributor before they save: independence is the point.

## 9. Workstreams (one Neon subagent each; files do not overlap)

Clock is ET. Carbon is the lead: it runs W0 itself, then spawns W1–W5 in parallel and integrates.

### W0 — bootstrap (Carbon, 14:15 → 14:30)
1. Unzip this package into the empty public repo. First commit message: `Initial import: spec and seed written 2026-11-21 during the hack window`. Push.
2. The three commands in section 0. Settle section 6. Commit the flags.
3. `cd backend && python -m tests.live_shop` from the **demo laptop on venue Wi-Fi**. Must print variants and `poll ok`.
4. Start `uvicorn signalforge.app:app --port 8000 --reload` and `curl localhost:8000/api/health`.
5. Spawn W1–W5 with the prompts in `KICKOFF.md`.

### W1 — backend with real models (owns `backend/signalforge/pipeline.py`, `prompts.py`, `llm.py`, `app.py`)
1. Drive the real pipeline from a script, no UI: `POST /api/sessions` with a real product screenshot and the text "tell me when the black one in size 9 is under $90", poll until not `running`. Fix whatever breaks. Repeat with 5 different products from different merchants, one with a voice note, one photo of a physical object.
2. Acceptance: status ends in `ready` or `needs_answers`; `scenarios` has 5–40 entries (fewer on small catalogs) each with all three witnesses filled; `trace` shows neon, carbon and decision-1; total wall time under 45 s (if over, drop `builder` to `medium` thinking, then `breaker` to `low`).
3. Measure and write into `docs/LATENCY.md`: ms per stage over 5 runs.
4. Then: `POST /arm`, flip the lab over HTTP, confirm `alert` and `near_miss` events. Kill and restart uvicorn; confirm monitors, state and events are still there and no duplicate alert appears.
5. Do not change `contracts.py`, `engine.py`, `scenarios.py`. If a contract must change, tell Carbon, who tells W2.

### W2 — the flow UI (owns `web/` except `web/src/pages/Contribute.tsx` and `Proof.tsx`)
Vite + React + TypeScript, no component library, one `styles.css`. `vite.config.ts` proxies `/api` to `localhost:8000`.
`npm run build` outputs `web/dist`, which `app.py` serves. Types: mirror `contracts.py` and the session dict in `pipeline.new_session` by hand into `web/src/types.ts`.

Look: near-black background `#0b0d10`, panels `#14181d`, text `#e8ecf1`, muted `#8b95a3`, alert green `#3ddc84`, silent grey `#5b6573`, dispute amber `#ffb020`, human violet `#a78bfa`, lab hazard yellow `#facc15`. System font stack, 15 px base, 8 px radius, no gradients, no emoji except 🔔 and 🔕 on what-if cards. Must be readable from three metres on a projector: what-if titles 17 px.

Top bar: `SignalForge` · tabs `Forge` `Watches` `Proof` · a `Trace` button opening a drawer that lists `session.trace` (role, model, ms).

`Forge` page, by `session.status`:

| Status | Screen |
|---|---|
| none | Headline "Show it. Say it. It proves the watch before it runs." One large drop zone accepting drop, click, and Ctrl+V paste. Three buttons under it: `Upload image`, `Use camera` (getUserMedia → video preview → `Snap`), `Hold to speak` (MediaRecorder; show seconds; release to stop; show a playable chip). A text box "…or type what matters". A collapsed "Have the product link?" field. Primary button `Forge watch` → `POST /api/sessions` (multipart: `image`, `audio`, `text`, `url`). |
| `running` | The 9 stages from `session.stages` as a vertical rail: label, model badge, spinner or ✓, `ms`, `note`. Poll `GET /api/sessions/{id}` every 700 ms until status changes; keep polling at 2 s while a sandbox run is `running`. `build`, `break` and `referee` run at the same time: show them side by side. |
| `needs_product` | `session.ask`, then `session.candidates` as cards (image, title, seller, price). Click → `POST choose_product {product_id}`. Below: paste-a-link field → `{url}`. If `candidate_vote` exists show "Decision 1: 0.62 confident" on the top card. |
| `needs_clarification` | `session.ask` as a question with a text field → `POST clarify {text}`. |
| `needs_answers`, `ready`, `blocked` | Section A, product strip: image, title, seller, "Live from shop.dev · HH:MM:SS", then `rule_summary` in 22 px, then `assumptions` as small chips. If `repairs > 0`: amber banner "First draft was wrong on a what-if. Repaired in N round(s)." Section B, **what-if wall**: one card per `session.scenarios`, disputed first. Card: title; big 🔔 ALERT or 🔕 SILENT from `final_alert` (or `?` when disputed); three witness pills `Rule` `Breaker` `Referee 93%` coloured green/grey by vote, referee pill shows `round(p*100)%` and is hollow when confidence < 0.75; breaker `why` on hover. Border colour by status (agreed green, resolved_by_referee blue `#60a5fa`, resolved_by_human violet, disputed amber). Disputed cards carry two buttons `Alert me` / `Stay silent` → `POST adjudicate {scenario_id, alert}`; replace the session with the response. Section C, **proof strip**: "11/11 invariants" expandable to the list from `session.invariants` (title, why, pass); "2,000 random histories, 0 violations" from `session.fuzz`; button `Prove in sandbox` → `POST sandbox`, then show `session.sandbox` (running / "20,000 histories, 0 violations; 5 agent-written attacks, 0 broke it" / error text). Section D: `blockers` list and the button `Arm this watch` (disabled unless `can_arm`) → `POST arm`. |
| `armed` | Two panels side by side from `GET /api/monitors/{id}` polled every 1 s. Left **Live watch**: green dot, "checked N times, last HH:MM:SS", a row per target variant with stock and price from `last`, the event ledger. Right **Reality Lab**: hazard-yellow dashed border and a fixed label "SIMULATION — a copy of the live product. Change it and see what the watch does." A grid of every variant from the lab monitor's `last`: stock toggle and price field (dollars, convert to cents) → `POST /api/lab/{id} {variant_id, available, price_cents}`; a `Simulate outage` toggle → `{outage: true|false}`. Ledger rows: `alert` green with the sentence and a `Buy now` link to `checkout_url` (opens in a new tab; we never submit it); `near_miss` grey "Stayed silent: …"; `unknown` amber; `recovered` muted. Play a short beep and flash the panel on a new alert. |

`Watches` tab: list from `GET /api/monitors` (title, summary, kind, checks, last verdict), click to open the armed view. Keep it plain; it is not the feature.

Acceptance: on a 1280×720 window the what-if wall and the Arm button are visible without scrolling for a 24-card session. Works in Chrome. No console errors.

### W3 — proof and contribution pages (owns `web/src/pages/Contribute.tsx`, `web/src/pages/Proof.tsx`)
`/contribute` (phone first, 390 px wide, big targets, no camera API: use `<input type="file" accept="image/*">`):
1. "Help us test: 60 seconds." Fields: first name; product link (or a search box) → `POST /api/contribute/resolve` → pick a card → `GET /api/contribute/catalog?product_id=`.
2. "Screenshot the product page and upload it" (file input) and "In your own words: what should we tell you about?" (textarea; optional voice file).
3. "Tap every option you would actually accept" (variant chips from the catalog), "Maximum price (optional)", checkbox "Tell me even if it's already available now", checkbox "My request was vague on purpose: a good assistant should ask me".
4. `POST /api/contribute/save` (multipart: `image`, `text`, `contributor`, `catalog` = the catalog JSON string, `gold` = `{"target_variant_ids":[...],"price_max_cents":N|null,"notify_if_already_true":bool,"ambiguous":bool}`). Thank-you screen with the count so far. Never show any model output on this page.

`Proof` tab from `GET /api/proof`: for the latest run, one table per set with rows `baseline`, `sf_auto`, `sf_human` and columns tasks, correct, **unsafe watches armed**, asked a human, false alerts, missed alerts, questions per task, median seconds. Above each table the honest label from section 8. Below: "Where it still fails" = every row where an `sf_*` system is not correct (instruction, what it armed, FA/MISS). Then "What we changed" rendered from `eval/CHANGELOG.md` text (already served as the `changelog` field of `/api/proof`), and a run picker (v1, v2). No charts needed; numbers at 20 px.

### W4 — eval operator (owns `eval/`, `scripts/`)
Runs section 8 on the clock. Starts `make_wild.py` the moment smoke passes. Watches the task count from `/contribute`. Writes `eval/CHANGELOG.md`. Proposes the single v1 → v2 fix to Carbon; W1 implements it.

### W5 — sandbox, docs, submission (owns `docs/`, `README.md`, the `sandbox` route in `app.py` after W1 hands it over)
1. Run `POST /api/sessions/{id}/sandbox` on a real session. If the agent's reply does not contain the two marker lines, tighten `pipeline.SANDBOX_PROMPT`. Time-box: 30 minutes. If it cannot work, leave the button out and say so in the README; the local fuzz stays.
2. `README.md` from the template in section 11. `docs/PROVENANCE.md`: first commit hash and time, statement of new work, dependency list with licences (`google-genai`, `fastapi`, `uvicorn`, `httpx`, `pydantic`, `react`, `vite`), data source (shop.dev public Shop MCP, no key), AI assistance disclosure.
3. Public tunnel for phones: `cloudflared tunnel --url http://localhost:8000` (HTTPS, so camera and mic also work remotely). Give the user the `/contribute` link and a QR code by 15:30.
4. At 16:20 record the video (section 10), upload, fill the submission form with the user.

## 10. Demo, video, Q&A

**Three-minute live demo (the judge drives twice).**

| Time | Action | Line |
|---|---|---|
| 0:00 | Forge page is open. | "Agents that set up alerts fail silently: wrong size, forgotten price cap. You find out weeks later. SignalForge will not arm a watch until it has proven it understood you." |
| 0:15 | Hand over. Judge holds a phone with any Shopify product up to the webcam (or names one), holds the mic button and says what they care about. | "Pick anything you'd actually buy. Tell it what matters, your way." |
| 0:35 | Stages run. | "Neon read the picture and your voice. Shopify's Shop catalog found the exact product and every live variant. Decision 1 picked it with a confidence score." |
| 0:55 | What-if wall. Point at one disputed or repaired card. Judge clicks an answer. | "Neon wrote a rule. Carbon never saw it and judged these what-ifs from scratch. Decision 1 voted on all thirty in one pass. Where they disagree, you answer one concrete question. Nobody reads a rule." |
| 1:30 | Proof strip, sandbox result. | "Eleven invariants, thousands of random histories, and a Managed Agent in a sandbox attacking the engine." |
| 1:45 | Arm. Reality Lab. Judge restocks the wrong size, then the right one above the price, toggles an outage, then the right one. | "Now break it. This panel is a labelled copy of the live product." … "Silent, and it tells you why." … "Alert, with a checkout link. It never buys for you." |
| 2:30 | Proof tab. | Read the unsafe-watches row for baseline and SignalForge from the crowd table, then one failure that remains and what changed between v1 and v2. |
| 2:50 | Stop. | "Built today. Repo is public." |

If the venue network dies: the Reality Lab and the Proof tab work offline on an already-armed session. Keep one armed session open in a second tab as the fallback, and say that it was armed earlier.

**One-minute video (screen recording, voice-over, no slides):** 0–8 s the problem sentence over the empty Forge page; 8–25 s webcam snap + voice note, stages running; 25–40 s what-if wall, one click on a disputed card; 40–50 s Reality Lab: one silence with reason, one alert; 50–58 s Proof tab numbers; 58–60 s "Everything shown was built today at the Gemini 4 NYC hackathon." Record at 16:20 from the real app with real models.

**Q&A, answers that are true of this build:**

- *Couldn't one model call do this?* That is our baseline. The Proof tab shows how many wrong watches it armed on requests other attendees wrote, next to ours.
- *You're grading your own homework.* The what-ifs come from mutating the live product, not from a model. The crowd labels were tapped by other people before any system ran. The scorer's oracle does not call our engine.
- *Why three models?* Independence. Same model twice agrees with itself. Carbon is blind to Neon's rule; Decision 1 gives a calibrated number we threshold in code.
- *Is the watch real?* The live monitor polls Shop every 30 seconds with one call. Stock will not change in three minutes, so the lab is a labelled copy. Same engine, same rule.
- *What breaks?* Read from "Where it still fails". Known before eval: variants a merchant delisted cannot be targeted; "20 % off" is computed once at compile time; Shop asks that price and availability be treated as current for under 10 minutes, so this is not a sub-minute drop sniper.
- *What does Shopify get?* Discovery by photo and voice, exact variant binding, and a checkout hand-off on the alert, all on shop.dev with no key.
- *What was built today?* Everything in the repo. First commit time is in `docs/PROVENANCE.md`.

## 11. README template (W5 fills the brackets from files, never from memory)

```markdown
# SignalForge
Show it what you want, say what matters. It proves the watch on concrete what-ifs before it is allowed to run.
Built on 2026-11-21 at the Gemini 4 NYC Hackathon. Problem statement: 5 Sigma. Uses shop.dev.

## What it does            (the paragraph from SPEC section 1)
## Models and their jobs   (the table from SPEC section 4)
## Proof                   (generated table from eval/results/<latest>.json; link to eval/CHANGELOG.md)
## Where it still fails    (from the Proof page, verbatim)
## Run it                  (the three commands; `cd web && npm i && npm run build`; uvicorn)
## What was built during the event   (everything; first commit <hash> at <time> ET; see docs/PROVENANCE.md)
## Not built / limits      (single product per watch; Shopify merchants only; no purchase is ever completed)
```

## 12. Clock and stop rules

| ET | Must be true | If not |
|---|---|---|
| 14:30 | Smoke passes; repo public with seed; W1–W5 running | Carbon fixes `llm.py` personally; nothing else matters |
| 15:10 | Real pipeline returns `ready`/`needs_answers` on 3 different products (W1); Forge page reaches the what-if wall against the real API (W2) | Cut voice (text only) and webcam (upload only) |
| 15:30 | `/contribute` reachable from a phone; user starts collecting. Wild set of 30 saved | Cut wild to 15. Contribution over laptop hand-around instead of phones |
| 15:45 | Eval v1 running. Arm + Reality Lab work in the browser | Cut sandbox. Cut Watches tab |
| 16:10 | One fix made; eval v2 running with crowd tasks | Ship v1 only and say so |
| 16:20 | **Feature freeze.** Only bug fixes that a test proves | — |
| 16:40 | Video recorded and uploaded; README numbers generated; `git status` clean; repo opens in a private window | Record a simpler video: flow + lab, 45 s |
| 16:45 | **Submitted.** | Submit what exists. A late submission scores zero |
| 16:45–17:00 | User rehearses the 3-minute script twice with a stranger's product | — |

Cut order when behind: sandbox → Watches tab → wild set size → voice → webcam → clarify endpoint. Never cut: the
what-if wall with three witnesses, the Reality Lab, the crowd eval, the baseline row.

Never: invent a number; label lab events as live; add a mock path to the app; commit `.env`; tune on crowd gold;
copy code from a project that predates today.
