# Addendum B — autopilot (added 14:35 ET; wins over SPEC.md and Addendum A where they differ)

The user's instruction: the models handle everything, with as little user interaction as possible. Autopilot is now
the default. One input in, armed watch out, **zero required clicks**. `pytest` now prints **8 passed**.

## B1. Behaviour (implemented and tested with model stand-ins)

| Moment | Careful mode (old default, `auto=0`) | Autopilot (new default, `auto=1`) |
|---|---|---|
| Product pick, Decision 1 confidence < 0.75 | stops at `needs_product` | takes Decision 1's choice anyway; confidence is stored in `session.picked_confidence` and the UI shows "Not this? Change". Stops only if Decision 1 answers `other` or nothing was found. |
| What-if the witnesses dispute | stops at `needs_answers`; human clicks | new stage `judge`: **Carbon at high thinking as appeals judge**. It sees what the rule does, the blind reviewer's reason and Decision 1's probability, and rules on each disputed what-if. `certain=true` → `resolved_by_judge`. `certain=false` → `assumed`. Both let the watch arm. If the rule is on the losing side, Neon repairs it. |
| Judge call fails | — | majority of the three leanings, marked `assumed`. |
| All checks pass | waits for `POST /arm` | arms itself: live watch + Reality Lab twin, `status = "armed"`. |
| Condition already true when armed | silent | one `already` event: "Already available: <store> … at $X" with the checkout link. Not counted as an alert. |
| Human disagrees with an assumption later | — | `POST /api/sessions/{id}/adjudicate` works after arming: Neon repairs, the corrected rule is hot-swapped into both running monitors (`rule_updated` event). If it cannot be repaired the monitors stop. |
| Human changes product or listings after arming | — | `choose_product` and `rebuild` stop the old monitors, rebuild, and autopilot arms again. |

Autopilot still asks in exactly two cases: no product found (`needs_product`), or the Builder cannot compile the
request without inventing something (`needs_clarification`, e.g. "tell me when it's cheap" with no number in
single-store scope). Never invent a price limit to avoid a question.

It never purchases. The alert carries a checkout link and the human decides.

New session fields: `auto`, `picked_confidence`, `assumptions_made[]` (`scenario_id`, `title`, `alert`, `why`,
`certain`). New what-if statuses: `resolved_by_judge`, `assumed`. Each what-if may carry `judge {alert, certain, why}`.
Stages are now 10 (`judge` after `consensus`; `skipped` when there is nothing to settle or in careful mode).
New form field on `POST /api/sessions`: `auto` (`1` default, `0` careful). New event kinds: `already`, `rule_updated`.

## B2. Model jobs after this change (use this table in Q&A)

| Model | Jobs |
|---|---|
| `gemini-4-neon` | read image + voice; compile the rule; repair it |
| `gemini-4-carbon` | blind adversarial labels on every what-if; **appeals judge** on the disputed ones |
| `gemini-decision-1` | pick the product; same-product yes/no per store listing; vote on every what-if. **Its confidence is the router**: ≥ 0.75 settles, below that escalates to Carbon instead of to a human |
| `gemini-4-hydrogen` | eval personas; sandbox agent |

## B3. UI changes (W2). The goal: it should feel like magic, and still show its work

- **One gesture.** With an image present, releasing the `Hold to speak` button submits. Pasting or dropping an image
  with text already typed submits. Keep the `Forge watch` button for everything else. No scope or mode decision is
  required: the scope switch and a small `Careful mode` checkbox sit collapsed under "Options".
- **No stops.** While `running`, the stage rail animates through all 10 stages; the listings strip, the rule
  sentence and the what-if wall fade in as their data arrives in the polled session, without waiting for the end.
- **Armed is the landing state.** When `status == "armed"`, show in this order, on one screen:
  1. Result line in 26 px: `rule_summary`, then "Watching N listings in M stores" (or "N variants at <store>").
  2. If the monitor has an `already` event: a green card "Already available: <text>" with `Buy` links. This is the
     most common first result for price requests; make it the visual climax.
  3. **"What I assumed"**: one chip per `assumptions_made` entry where `certain == false`: the `why` text, with
     `Flip` → `POST adjudicate {scenario_id, alert: !alert}`. If the list is empty show "No assumptions needed".
     If `picked_confidence < 0.75`: a chip "Picked <product title> (62% sure)" with `Change` opening the candidates.
     In sweep scope: a chip "U listings left out as unsure" opening the listings strip.
  4. Price board / live watch and the Reality Lab (as specified before).
  5. The what-if wall and proof strip, collapsed to one line ("27 what-ifs checked: 24 agreed, 3 settled by Carbon,
     1 repair · 11/11 invariants · 2,000 histories") and expandable. New card colours: `resolved_by_judge` teal
     `#2dd4bf`, `assumed` amber outline with a small "assumed" tag. Each card shows a fourth pill `Judge` when present.
- Start the sandbox run automatically once the session is armed (`POST sandbox`), show its result in the proof line
  when it arrives. It never blocks anything.
- Optional, only after everything else works: read `rule_summary` aloud with the browser `speechSynthesis` API when
  the session becomes armed.
- Careful mode keeps the earlier screens (`needs_answers`, `ready` with an `Arm this watch` button).

## B4. Eval changes (W4, W3)

- `sf_auto` is now autopilot: it arms unless it cannot compile. `sf_human` is careful mode with the simulated human.
  The Proof table shows both next to the baseline, plus a new column **assumptions** (what-ifs armed on an uncertain
  ruling). Label the rows "Autopilot (no human)", "Careful (asks a human)", "Baseline (one call)".
- Expect autopilot to arm more wrong watches than careful mode on tasks contributors marked "intentionally vague".
  Report it as measured. The honest claim is the comparison between all three rows, not that autopilot is perfect.

## B5. Demo changes (replaces the 0:55–1:45 rows)

| Time | Action | Line |
|---|---|---|
| 0:55 | Nothing to click: the watch is already armed. Point at the result line and the "Already available" card or the price board. | "I haven't touched anything. It found it in M stores, threw out the look-alikes, wrote the watch, checked it and armed it." |
| 1:10 | Expand the proof line; point at one what-if settled by Carbon and one repair. | "Neon wrote the rule. Carbon judged the what-ifs blind. Decision 1 scored all of them in one call, and where it wasn't confident it escalated to Carbon, not to me. This one the first draft got wrong; it repaired itself." |
| 1:25 | Point at "What I assumed"; judge flips one chip. | "It tells you what it assumed. One tap overturns it and the running watch is corrected." |
| 1:45 | Reality Lab, as before. | as before |

Q&A addition. *Where is the human in control?* The watch only reads. Every assumption is visible and reversible,
nothing is ever bought, and careful mode asks before arming. *Isn't the judge the same model as the blind reviewer?*
Yes, at a higher thinking level and with both sides' evidence in front of it; that is why its uncertain rulings are
shown as assumptions rather than hidden, and why the eval reports autopilot and careful mode separately.
