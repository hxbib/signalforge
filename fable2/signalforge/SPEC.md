# SignalForge — master build spec (Gemini 4 NYC Hackathon)

**Show it. Say it. It finds the lowest trustworthy price across every Shopify storefront, stands watch, and proves its rule before it runs.**

Problem statement: **5 Sigma**. Bonus track: **Build with Commerce (shop.dev)**. Hard deadline: **5:00 PM ET, Nov 21 2026** (submit by 4:40).
Official rules and the Google builder guide are in `reference/` (read-only, git-ignored — do not publish them). You (Gemini 4 Carbon) are the orchestrator. Gemini 4 Neon subagents implement tracks. Everything in `src/`, `eval/`, `test/`, `scripts/` already exists, typechecks and is tested — **do not rewrite it; extend it.** Read §1 and §5 first, then start §6 immediately.

---

## 1. What is already built and verified (do not redo)

| File | What it is | Verified how |
|---|---|---|
| `src/evaluate.ts` | Pure tri-state evaluator + transition system. Lowest qualifying offer is always `matches[0]`. | `npm test` |
| `src/scenarios.ts` | Deterministic counterfactual battery from the real option matrix (rule-independent) + invariants | `npm test` |
| `src/verify.ts` | Cross-check rule vs Decision-1 oracle vs human answers; one boundary question; capped asks; contract hash | `npm test` |
| `src/shop.ts` | Shop MCP client (search text/photo/similar, lookup, get_product pinned to a seller, bind, batched observe) | live, `npm run test:live` |
| `src/pipeline.ts` | Perceive → Ground → Compile → Prove → Market. **Autopilot by default** (§3a): zero questions in the normal case; interactive mode kept behind `autopilot:false` | live Shop data + scripted model stand-ins, both modes |
| `src/market.ts` | Same item across storefronts: discover → same-item gate → seller-trust gate (Decision 1 **plus two code guards**) → per-store variant proof | live: other stores found, each mapping proven 32/32; cheap no-rating look-alike stores excluded with a reason |
| `src/gemini.ts`, `src/prompts.ts` | SDK wrapper (Interactions + Decisions) and all prompts/schemas | typechecked against `@google/genai@3.3.0`; **not yet executed — no key here** |
| `src/store.ts`, `src/runtime.ts`, `src/server.ts` | JSONL persistence + shopper profile, single-flight poller with re-check before alert, HTTP + SSE API with auto-arm and `/revise` | watch loop + persistence tested on live data (first check alerts with the lowest offer and a checkout link, second stays quiet); server boots |
| `eval/build_tasks.ts`, `eval/run.ts`, `eval/score.ts` | Held-out task builder, baseline + full system runner, deterministic scorer + report | scorer unit-tested; builder run live with `--no-llm` |
| `scripts/smoke.ts` | Real-call smoke test of Shop MCP + Neon + Carbon + Hydrogen + Decision 1 | Shop half passes; Gemini half needs the key |

Commands: `npm i` · `npm test` (11 pass, offline) · `npm run test:live` (17 pass incl. 6 against Shop MCP, no key) · `npm run typecheck` · `npm run smoke` · `npm run dev` (API on :8787) · `npm run eval:build -- --n 60` · `npm run eval:run -- --label v1`.

**The only unverified code path is the Gemini calls.** The first ten minutes exist to verify them (§6).

---

## 2. Rules we must satisfy (from the official participant guide)

- [ ] One problem statement: **5 Sigma**. A real task agents struggle with, done reliably, **evaluated on inputs we did not prepare, against a simple baseline**, with failures shown and what we changed.
- [ ] **≥2 Gemini 4 models, each with a clear job** (we use three) **+ Decisions API**.
- [ ] **Beyond a text box**: camera/photo/screenshot + voice are the primary input.
- [ ] Not allowed: text-only chatbot, scripted-input demo, eval made only of examples we wrote to pass, image analyzer, **dashboard as the main feature**.
- [ ] Public repo. New work only; judges must be able to tell what was built today → `README.md` "Built during the hackathon" section + commit history starting today.
- [ ] No code/data/assets without rights; no platform-policy violations → **no scraping that circumvents bot protection** (see §9).
- [ ] 1-minute demo video showing only what was built. Team members added on the submission form.
- [ ] Judging: Live demo on unrehearsed inputs 35% · Proof it works 25% · Creativity 20% · Gemini 4 + Decisions use 20%. Finals: equal weights. 3 min demo + 2 min Q&A.
- [ ] Builder-guide prohibitions: no `temperature/top_p/top_k`, no `minimal` thinking on Neon/Hydrogen, no manual context caching, no mocked responses, no exposed keys, human approval before anything touching money.

## 3. The product

**Person:** a shopper who knows exactly which variant they want and what they will pay, and has been burned by "back in stock" emails for the wrong size and by "lowest price" links to sketchy stores.

**Task agents fail at today:** holding a precise shopping intent over time across a litany of storefronts. Six failure modes, each reproduced against the live Shop catalog today (keep these in the README; they are the motivation for every stage):
1. Photo search's top hit is a near-duplicate (showed men's Black/Black, got women's Black/Magnet).
2. `get_product` silently relaxes an impossible selection (size "99" → `selected: []`, 10 variants, no warning).
3. Out-of-stock variants vanish from `lookup_catalog` (`not_found`) unless `filters.available=false`.
4. Results come back in another currency (EUR listing under a USD context).
5. One universal product id is sold by many storefronts; `get_product` returns whichever seller Shop features — $144.00 at the store you showed vs $99.28 at another — unless you pin `filters.shops`.
6. "Lowest price" across storefronts is dominated by look-alikes (other colorway / width / edition) and unverified sellers 40% under market. Merchant labels differ per store ("10", "US 10", "10 US", "Black/Black/Ebony 020/US 10 / EU 44").

**The loop (each stage is one card in the UI):**

| Stage | Who | Job |
|---|---|---|
| 1 Perceive | **Gemini 4 Neon** (eyes + ears) | One multimodal call: photo/screenshot + raw audio → typed `Intent` |
| 2 Ground | Shop MCP + **Decision 1** | link ∪ photo search ∪ text search → calibrated `choice` over ≤24 candidates with photos; low confidence → human picks |
| 3 Compile | **Gemini 4 Carbon** (reasoning) | Intent + the merchant's real option matrix → typed rule; later repairs it from counterexamples |
| 4 Prove | evaluator × **Decision 1** × human | 60–100 counterfactual scenarios; rule verdicts by code, intent verdicts by Decision 1 in one pass; disagreement → Carbon repair; genuine ambiguity → a visible assumption on the safe side (autopilot, default) or ONE one-tap question (interactive); result = a contract the rule must satisfy |
| 5 Market | Shop MCP + **Decision 1** + **Gemini 4 Hydrogen** workers | Same item on other storefronts: same-item gate, seller-trust rubric, per-store variant mapping in parallel, each proven with the same battery |
| 6 Watch | deterministic runtime | One batched catalog read per tick for all offers; re-check before alerting; alert = lowest qualifying offer + merchant checkout link; human taps to buy |

Principle: **Gemini understands and judges; code decides.** No model call ever fires an alert. Unknown is never "out of stock".

## 3a. Autopilot — it should feel like magic (default ON)

The shopper shows and speaks **once**. Everything else happens by itself, and the system says what it assumed instead of asking.

**Decision 1's calibrated confidence is the autonomy gate** (its fourth job, on top of product choice, scenario judging, and same-item + seller trust):

| Decision 1 says | Autopilot does |
|---|---|
| confident (≥0.75) | proceeds silently |
| leaning (top candidate ≥0.5) | proceeds and shows a one-tap **assumption chip** ("Assumed you mean X — tap another to switch") |
| cannot tell | the only time it asks (pick a photo, or one missing option such as size) |

Rules already implemented:
- **Uncertain "should I alert?" cases never become questions.** They resolve to the safe side — stay silent; a missed edge case beats a false alarm — except "it is already available at your price", where telling the shopper is the safe side. Each one is listed as an assumption with its flip (`verify.ts`, policy `'conservative'`).
- **Nothing is asked twice.** Every answer is saved to a shopper profile (`data/profile.json`) and handed to Carbon as `known_preferences`; Carbon also uses the variant visibly selected in a screenshot (`intent.selected_in_image`) before asking. What it inferred comes back in `draft.assumed`.
- **A proven rule arms itself** and runs its first check at once; if the condition already holds the alert and checkout link appear within the same flow. Watching spends nothing; **buying always needs the human's tap** (builder-guide rule).
- **One tap changes any assumption:** `POST /api/sessions/:id/revise` with `{answers: assumption.flip}`, `{pick: {product_id}}` or `{includeUnverified: true}` re-runs from the earlier outcome (no new perceive call), replaces the watch, and returns a new `session_id` to stream.
- The session stream ends with an `armed` event carrying `{watch, alert, say}`; `say` is one sentence to show and speak.
- Interactive mode (`autopilot:false` in the teach body, or `SF_AUTOPILOT=0`) keeps the question cards; the eval reports both.

Never trade safety for magic: unproven rules do not arm; unverified sellers are shown but not watched; assumptions are always visible.

## 4. The 3-minute live demo (unrehearsed inputs — build toward exactly this)

1. (0:00) "Agents can search once. They can't be trusted to hold an intent." Ask a judge to pick **any product on any Shopify store** (or hold up something they're wearing to the webcam) and **say** what they want out loud: size, price.
2. (0:20) Perceive card fills: transcript + what it saw. Ground card: candidate strip with calibrated probabilities; near-duplicates visibly rejected.
3. (0:45) Compile card: rule in plain English with the merchant's exact labels. Proof card: the scenario grid turns green on its own; if a repair happened, show the counterexample that triggered it. **Nobody is asked anything** — assumption chips appear instead ("Only alerting below $150.00, not at exactly $150.00 — tap to change"). Tap one to show the rule re-prove itself.
4. (1:20) Market card: price ladder across storefronts — "you showed $144 at Start Fitness; same shoe, your size, in stock at 5 verified stores, lowest $98.99". Unverified sellers greyed out with the reason. Look-alikes listed as rejected.
5. (1:45) It has already armed itself and speaks one sentence. If the condition is already true the alert is on screen **now** with a real merchant checkout link for the exact variant (open it). Otherwise it says "armed — right now: …", then the What-if lab (clearly labelled simulation): judge drags the price / flips stock and watches the same evaluator alert or stay silent, with reasons.
6. (2:20) `/eval` page: baseline vs SignalForge on N held-out tasks, false alerts avoided, every failure listed, what we changed between v1 and v2.
7. (2:45) One line each on the three models + Decision 1. Done.

Q&A crib: *Why two models + Decisions?* perception vs compilation vs calibrated judging; Decision 1 judges ~100–700 scenarios in one pass with zero output tokens, which is what makes exhaustive checking affordable. *Isn't the oracle a model too?* Yes — a different model on an easier task (judging one concrete case), and the human is the arbiter of every disagreement; the offline eval uses no model for scoring. *Other retailers?* §9, stated honestly.

## 5. Orchestration — tracks, owners, clock

Create the public GitHub repo first, commit the kit as-is with message `kit: core engine, Shop MCP client, eval harness (built today)`, then fan out. One subagent per track; no two tracks edit the same file.

| Track | Owner | Files (exclusive) | Done when |
|---|---|---|---|
| **A. Gemini live wiring** | Neon #1 (start first, blocks everyone) | `src/gemini.ts`, `src/prompts.ts`, `scripts/smoke.ts` | `npm run smoke` all PASS; one full `/api/teach` run on a real photo+audio reaches `proven` |
| **B. Frontend** | Neon #2 | `web/**` | §7 flow works end to end against the API, on laptop and phone widths |
| **C. Eval** | Neon #3 | `eval/**`, `web/src/EvalPage.*` | `eval:build` (60 tasks, Hydrogen simulator) + `eval:run -- --label v1` done by 3:45; v2 after fixes |
| **D. Runtime + docs** | Neon #4 | `src/runtime.ts`, `src/store.ts`, `scripts/soak.ts`, `README.md`, `docs/**` | soak script arms ~40 real watches from eval products; README + provenance complete |
| **R. Beyond Shopify (optional)** | Neon #5 | `src/sources/**` only | §9; merge only if green by 4:00 |
| **M. Managed Agent auditor (optional)** | Neon #6 | `src/auditor.ts` only | §10; merge only if green by 4:00 |

`src/evaluate.ts`, `src/scenarios.ts`, `src/verify.ts`, `src/types.ts`, `src/pipeline.ts`, `src/market.ts`, `src/shop.ts`, `src/server.ts` are **orchestrator-owned**: a subagent that needs a change there proposes a diff to you; you apply it and re-run `npm test && npm run test:live`.

Clock (ET): **now → +10 min** repo + smoke (§6) · **→ 3:30** tracks A–D in parallel · **3:30** integration checkpoint: three fresh unrehearsed requests end to end; start eval v1 · **3:50** read failures, fix the top class, run eval v2 · **4:10** FEATURE FREEZE, UI polish only · **4:20** record the 1-minute video · **4:40** submit · **4:40–5:00** rehearse the demo twice with inputs nobody has tried.

Cut order when behind: M → R → soak → voice answers to the rare question (keep chips) → What-if lab → webcam capture (keep paste/upload + mic) → Market card polish. **Never cut:** smoke-verified real model calls, the proof card, eval v1 with a baseline, the README provenance section.

## 6. First ten minutes (exact)

```bash
npm i && cp .env.example .env    # put the event key in GEMINI_API_KEY; never commit .env
npm test && npm run test:live && npm run typecheck
npm run smoke
```
Facts verified from the installed SDK typings (`@google/genai@3.3.0`, pinned on purpose): fields are snake_case (`system_instruction`, `generation_config.thinking_level`, `response_format: {type:'text', mime_type:'application/json', schema}`, `output_text`); inline media is `{type:'image'|'audio', data: <base64>, mime_type}`; `audio/webm` is an accepted audio type; Decisions is `ai.decisions.create({model, input, questions})` on a `v1beta` client and returns `answers[key]` as `{noul, confidence}` / `{choice, confidence, probabilities}` / `{score, confidence}`.

If smoke fails, fix in this order and change nothing else:
1. `response_format` rejected → `interactJSON` already retries with the schema in the prompt; if Neon also rejects `nullable`, replace `nullable: true` with `type: ['string','null']` style in `src/prompts.ts`.
2. Decisions 404/400 on `v1beta` → check the live docs MCP (`npx add-mcp "https://gemini-api-docs-mcp.dev"`) for the current path; keep the `decide()` signature unchanged.
3. Audio rejected → convert in the browser to `audio/wav` (16 kHz mono PCM) before upload; fallback of last resort is the Web Speech API transcript sent as `text` (label it in the UI as "typed").
4. Carbon slower than ~20 s per compile → set `SF_THINK_COMPILE=low`; if still slow, `SF_MODEL_COMPILE=gemini-4-neon` for the interactive path and keep Carbon for repairs (state this honestly in the README).
5. A model id is not provisioned → `gemini-4-argon` is an allowed Gemini 4 model; keep two distinct Gemini 4 models at minimum.

## 7. Frontend (Track B) — a guided flow, not a dashboard

Vite + React + TypeScript in `web/` (`react@19.1.10`, `vite@8.3.8`, `@vitejs/plugin-react@6.3.0`; dev proxy `/api` → `http://localhost:8787`). Import `evalRule`, `step`, `fmtMoney` straight from `../src/evaluate.ts` for the What-if lab (it is pure). One page, top to bottom:

1. **Show & Say — one gesture.** Large drop zone (paste, drag, file picker with `capture="environment"` for phones) and a "Use camera" button (webcam frame). The moment an image lands, start recording; stop and **submit automatically after ~1.2 s of silence** (RMS on an `AnalyserNode`), with a visible level meter and a manual stop. Optional text and link fields stay collapsed. Submit → `POST /api/teach`. No other click is needed in the normal case.
2. **Forge** — five cards that light up from the SSE stream `GET /api/sessions/:id/stream` (events `stage`, `need`, `repair`, `final`; payloads are the `PipelineEvent` type in `src/pipeline.ts`). Show the model name and latency on each card.
   - Perceive: transcript, "saw", constraint chips, ambiguities.
   - Ground: candidate thumbnails with probability bars; on `need: pick` make them tappable → `POST /pick {product_id}`.
   - Compile: `rule.explanation`, target labels as chips, price + trigger; JSON toggle. On `need: clarify` show the question with the product's option labels as quick-reply chips → `POST /clarify {answer}`.
   - Proof: grid, rows = variants, columns = scenario kinds (`IN_LOW`, `IN_AT_CAP`, `IN_OVER`, `OUT`), cell colour by `check.status` (agree green, agree_soft pale green, counterexample red, ask amber), tooltip = description + P(yes) + confidence + rule reasons. On `need: cases` render each `ask.question` as a big Yes/No card → `POST /answers {answers: {[ask.id]: 'ALERT'|'SILENT'}}`. On `repair` animate the red cells and list the counterexamples. Footer: "proven on N/N · contract `hash`".
   - Market: price ladder sorted ascending; included offers show seller, price, proof `agree/total`; excluded ones are greyed with `offer.reason`; lowest included is highlighted.
   - **Assumption chips** (from `final.data.assumptions`, type `Assumption`): under the Proof card, each chip is one sentence; chips with a `flip` are tappable → `POST /api/sessions/:id/revise {answers: chip.flip}` → swap to the returned `session_id` stream. Tapping another candidate in Ground → `/revise {pick: {product_id}}`. The Market card's "include unverified sellers" toggle → `/revise {includeUnverified: true}`.
   - The rare question (`need` event) is answered by chip tap **or by voice**: record and `POST /clarify {audio}`; show the returned transcript.
3. **Armed** — on the `armed` event show the watch card and speak `say` with `speechSynthesis.speak(new SpeechSynthesisUtterance(say))` (mute toggle). In interactive mode show an Arm button → `POST /api/sessions/:id/arm`. The watch card: current state + reasons, next check countdown, "Check now" (`POST /api/watches/:id/check`), alert card with **Checkout** (opens `best.checkout_url`), and the What-if lab (labelled "Simulation"): variant picker, price slider, stock toggle → build an `Observation` and run `verdictFor` locally.
4. **Ledger** (collapsed strip) — `GET /api/watches` (+ SSE `/api/alerts/stream`), a "forget me" button (`DELETE /api/profile`, use it before each judge), and a link to `/eval` rendering `GET /api/eval/latest`.

Paste-ready capture helpers:
```ts
// Always downscale: Shop photo search fails on large files, and Neon is faster.
export async function toJpeg(file: Blob, max = 1024): Promise<{ b64: string; mime: string }> {
  const bmp = await createImageBitmap(file);
  const k = Math.min(1, max / Math.max(bmp.width, bmp.height));
  const c = Object.assign(document.createElement('canvas'), { width: Math.round(bmp.width * k), height: Math.round(bmp.height * k) });
  c.getContext('2d')!.drawImage(bmp, 0, 0, c.width, c.height);
  return { b64: c.toDataURL('image/jpeg', 0.85).split(',')[1], mime: 'image/jpeg' };
}
export async function recordAudio(): Promise<{ stop: () => Promise<{ b64: string; mime: string }> }> {
  const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
  const rec = new MediaRecorder(stream, { mimeType: 'audio/webm' });
  const chunks: Blob[] = [];
  rec.ondataavailable = (e) => chunks.push(e.data);
  rec.start();
  return { stop: () => new Promise((res) => { rec.onstop = async () => { stream.getTracks().forEach((t) => t.stop()); const buf = new Uint8Array(await new Blob(chunks).arrayBuffer()); let s = ''; buf.forEach((b) => (s += String.fromCharCode(b))); res({ b64: btoa(s), mime: 'audio/webm' }); }; rec.stop(); }) };
}
export async function webcamFrame(video: HTMLVideoElement) { const c = Object.assign(document.createElement('canvas'), { width: video.videoWidth, height: video.videoHeight }); c.getContext('2d')!.drawImage(video, 0, 0); return toJpeg(await new Promise<Blob>((r) => c.toBlob((b) => r(b!), 'image/jpeg', 0.9))); }
```
Look: dark, calm, one accent colour; large type; the Forge cards are the hero. No KPI tiles, no charts on the main page.

## 8. Evaluation (Track C) — 25% of the score, and the point of 5 Sigma

- **Test set = inputs we did not prepare.** `npm run eval:build -- --n 60 --seed 20261121` draws real products from the live catalog by seeded RNG, draws a hidden target from each product's real option matrix, and has **Gemini 4 Hydrogen** (a shopper simulator that never sees the system) phrase a messy spoken request in one of 8 styles. 65% clear, ~23% deliberately underspecified (right behaviour: ask), ~12% asking for a variant that does not exist (right behaviour: refuse). 70% link+photo+speech, 30% photo+speech only.
- **Attendee tasks (do this, it is the strongest answer to "you wrote your own test"):** add `/contribute` — a visitor pastes a product link, says/types a request, then sets the gold themselves with form controls (variant labels, price, lt/lte, trigger). Append as tasks with `utterance_source: "attendee"`. The human on the team collects 8–15 of these around 3:30.
- **Baseline B0:** one Gemini 4 Neon call with the same photo, words, catalog data and output contract (`eval/run.ts`). **System S (`signalforge`):** the full pipeline on **autopilot**, no profile; it may ask only when it cannot proceed, a simulated shopper answers from the hidden gold, and every question is counted. Also run `signalforge_ask` (interactive) once: `--systems baseline,signalforge,signalforge_ask`. Report all three; questions/task is the autonomy number.
- **Scoring is code only** (`eval/score.ts`): both rules run on the same battery; report success rate, **unsafe deploys**, abstentions, false-alert rate, miss rate, questions per task, median latency, by kind and suite, plus every failure.
- **Iterate once, visibly:** run `--label v1`, read `eval/results/latest.md`, fix the largest failure class (prompt or threshold, never the tasks or the scorer), run `--label v2`. Put v1 → v2 and the remaining failures in the README under "Where it still fails and what we changed". Never edit a task or a gold label after seeing results; never report a number the script did not print.
- Optional `--tts`: synthesize the utterances with `gemini-3.8-flash-tts` and feed audio instead of text to both systems (consult the docs MCP for the call shape; skip if it costs more than 15 minutes).

Soak (Track D): `scripts/soak.ts` arms ~40 real watches from eval products (out-of-stock variants → restock; in-stock → price at/below today's price minus 1 minor unit so they start false) and leaves the server running. Report whatever real alerts fire before judging, with evidence, including zero.

## 9. Beyond Shopify — what is true and what to build (Track R, optional)

Verified from a server today with plain honest GETs: a Shopify storefront's own `/products/<handle>.js` returned **429**; REI and B&H **403**; Walmart a bot-challenge page; Best Buy a tarpit timeout; Amazon no data; nike.com returned usable schema.org JSON-LD. So:

- **Tier A — typed and sanctioned (P0):** Shop MCP. One endpoint, 1B+ products, millions of stores, cross-store offers, checkout links. Per-store `products.json` is only a best-effort *second source* (it needs each domain up front, has no cross-store discovery and is rate-limited per store).
- **Tier B — typed, single source:** a generic `src/sources/jsonld.ts` adapter: fetch the product URL, parse `application/ld+json` `Product` → `offers[]` → `Observation` (`price` × 100 → minor units, `availability` ends with `InStock`). Works where the page is served to a plain client (many brand sites). Respect robots.txt; on 403/429/challenge mark the source `unreachable` — **never** rotate proxies, spoof browsers or solve challenges (that is the "platform policies" disqualification).
- **Tier C — leads, never alerts:** Gemini 4 Hydrogen workers, one per retailer (Amazon, Walmart, Target, Best Buy, Nike…), each one Interactions call with the built-in `google_search` and `url_context` tools, returning `{retailer, url, title, price, currency, in_stock, quote}`. Show them in the Market ladder as "lead — unverified, tap to check". A lead is promoted only if Tier B (or an official API) confirms it; a lead alone can never fire an alert.
- Official APIs if a key is at hand (Best Buy Products API, eBay Browse API) slot in behind the same `Observation` shape. Amazon needs an approved affiliate account — out of scope today; say so.

Pitch line: "Typed, double-checked facts across every Shopify storefront today; beyond Shopify we show leads and label the evidence tier — we would rather say 'unverified' than cry wolf."

## 10. Managed Agent auditor (Track M, optional — Best use of Managed Agents)

"Who checks the checker?" After a rule is proven, send the DSL semantics (the doc comments of `evaluate.ts`), the rule and the scenario worlds (not our verdicts) to `antigravity-preview-09-2026` in a Google-hosted sandbox (`environment: 'remote'`, `agent_config: {type: 'antigravity', model: 'gemini-4-hydrogen'}`, `v1beta` client). Ask it to write its own evaluator in Python in the sandbox, run every scenario, and return `{scenario_id: 'ALERT'|'SILENT'}` as JSON. Compare with ours; show "independently re-derived N/N in a sandbox" on the Proof card; any disagreement blocks arming. Read-only on our side: we never execute its code.

## 11. Submission

README sections, in this order: one-line pitch · 60-second GIF/video link · **Built during the hackathon** (everything in this repo; first commit timestamp; AI coding tools used, listed truthfully; "the team's earlier monitoring projects are unrelated and none of their code is used") · the six failure modes · how it works (stage table) · model roles · eval (table from `eval/results/latest.md`, v1 → v2, every remaining failure) · limits (Shop catalog freshness ≤10 min for price/stock; polling can miss short restocks; seller-trust is a judgement, shown not hidden; non-Shopify tiers) · run it (`npm i && npm run dev`, `cd web && npm run dev`).

Video (60 s, screen recording of the real app, real calls): show & say → cards filling → the one question → market ladder → alert with checkout → eval table. No slides.

Before submitting: repo public; `.env` not committed (`git ls-files | grep -i env` shows only `.env.example`); demo link opens in a private window; all team members on the form; submit by 4:40.

## 12. Honesty rules (non-negotiable)

No mocked model responses anywhere in the app. Every assumption autopilot makes is shown to the shopper; nothing is silently guessed. Scripted model stand-ins exist only in `test/*.live.test.ts` and are labelled. The What-if lab is always labelled "Simulation". Never call a simulated transition a live alert. Report eval numbers exactly as printed, including bad ones.
