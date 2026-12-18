// Drives the REAL pipeline + REAL Shop MCP with scripted stand-ins for the model calls (test-only; the app never uses these).
// The stand-in compiler is deliberately bad: 1st draft invents a label, 2nd picks the wrong variant, 3rd is right but uses "lte"
// while the oracle is unsure at the exact price limit. The pipeline must catch and fix all three.
import test from 'node:test';
import assert from 'node:assert/strict';
import { runPipeline, type Human, type Models, type PipelineEvent } from '../src/pipeline.ts';
import { verdictFor } from '../src/evaluate.ts';
import type { Intent, OracleAnswer, Rule, RuleDraft, Selection } from '../src/types.ts';

const live = process.env.SF_LIVE === '1';
const meta = (model: string) => ({ model, ms: 1 });
const intent: Intent = { is_watch_request: true, transcript: 'tell me when this is under a hundred fifty in my size', saw: 'a black trail running shoe', visible_text: [], search_query: 'trail running shoe black', product_url: null, wanted_options: [], selected_in_image: [], price_cap: { amount_minor: 15000, currency: 'USD', inclusive: null }, trigger: 'when_true', ships_to_country: null, ambiguities: [] };

async function run(autopilot: boolean, groundConfidence = 0.93) {
  let goldSel: Selection = [];
  let compiles = 0;
  const gold = (): Rule => ({ version: 1, product_id: '', product_title: '', seller: '', targets: [{ variant_id: null, selection: goldSel }], require_available: true, price: { op: 'lt', amount: 15000, currency: 'USD' }, trigger: 'when_true', explanation: '' });
  const models: Models = {
    perceive: async () => ({ intent, meta: meta('stub-perceive') }),
    ground: async (_i, _n, cands) => {
      const c = cands.find((x) => x.options.some((o) => o.values.length >= 3) && x.price?.currency === 'USD') ?? cands[0];
      return { choice: c.product_id, confidence: groundConfidence, probs: { [c.product_id]: Math.max(groundConfidence, 0.6) }, isWatch: 0.99, meta: meta('stub-ground') };
    },
    compile: async (payload: any) => {
      compiles++;
      const opts = payload.product.options as { name: string; values: { label: string }[] }[];
      const big = opts.findIndex((o) => o.values.length >= 3);
      goldSel = opts.map((o, i) => ({ name: o.name, label: o.values[i === big ? 1 : 0].label }));
      const wrongSel = opts.map((o, i) => ({ name: o.name, label: o.values[i === big ? 2 : 0].label }));
      const base: RuleDraft = { status: 'OK', target_selections: [goldSel], require_available: true, price: { op: 'lte', amount: 15000, currency: payload.product.currency }, trigger: 'when_true', explanation: 'x', question: null, assumed: [] };
      if (compiles === 1) return { draft: { ...base, target_selections: [[{ name: opts[0].name, label: '__invented__' }]] }, meta: meta('stub-compile') };
      if (compiles === 2) { assert.ok(payload.feedback?.validation_errors?.length); return { draft: { ...base, target_selections: [wrongSel] }, meta: meta('stub-compile') }; }
      assert.ok(payload.feedback?.counterexamples?.length, 'repair round must receive counterexamples');
      return { draft: base, meta: meta('stub-compile') };
    },
    market: async () => { throw new Error('market stage is disabled in this test'); },
    oracle: async (_i, _n, _c, _m, scenarios) => {
      const answers: Record<string, OracleAnswer> = {};
      for (const s of scenarios) answers[s.id] = s.kind === 'IN_AT_CAP' ? { p: 0.5, confidence: 0.2 } : { p: verdictFor(gold(), s.lastKnown, s.obs).verdict === 'ALERT' ? 0.96 : 0.04, confidence: 0.92 };
      return { answers, meta: meta('stub-oracle') };
    },
  };
  const asked: string[] = [];
  const human: Human = {
    pickProduct: async (_c, _p, suggested) => { asked.push('pick'); return suggested; },
    clarify: async () => { throw new Error('should not need clarification'); },
    answerCases: async (asks) => { asked.push(...asks.map((a) => a.id)); return Object.fromEntries(asks.map((a) => [a.id, 'SILENT' as const])); },
  };
  const events: PipelineEvent[] = [];
  const out = await runPipeline({ text: 'x', market: false, autopilot }, human, (e) => events.push(e), models);
  console.log(`autopilot=${autopilot} status`, out.status, out.message ?? '', '| product:', out.matrix?.title, '| repairs', out.repairs, '| asked', asked, '| assumptions', out.assumptions.map((a) => a.id), '| verified', out.verification?.agree, '/', out.verification?.total, '| ms', out.ms);
  assert.equal(out.status, 'proven');
  assert.equal(compiles, 3);
  assert.equal(out.rule!.price!.op, 'lt');
  assert.ok(out.rule!.targets.length === 1 && out.rule!.targets[0].variant_id!.startsWith('gid://shopify/ProductVariant/'));
  assert.ok(goldSel.every((g) => out.rule!.targets[0].selection.some((o) => o.label === g.label)));
  assert.equal(out.verification!.agree, out.verification!.total);
  assert.ok(events.some((e) => e.type === 'repair' && e.by === 'boundary-patch'));
  assert.ok(events.filter((e) => e.type === 'repair').length >= 2);
  return { out, asked, events };
}

test('interactive: wrong drafts are caught and repaired; the boundary is asked exactly once', { skip: !live }, async () => {
  const { asked, out } = await run(false);
  assert.deepEqual(asked, ['boundary']);
  assert.equal(out.assumptions.length, 0);
});

test('AUTOPILOT: same repairs, ZERO questions; the uncertain boundary resolves conservatively and is disclosed', { skip: !live }, async () => {
  const { asked, out, events } = await run(true);
  assert.deepEqual(asked, []);
  assert.equal(out.questions_asked, 0);
  assert.deepEqual(out.assumptions.map((a) => a.id), ['boundary']);
  assert.deepEqual(out.assumptions[0].flip, { boundary: 'ALERT' });
  assert.ok(!events.some((e) => e.type === 'need'));
});

test('AUTOPILOT: a leaning-but-not-certain product match proceeds and is shown as an assumption; interactive mode asks', { skip: !live }, async () => {
  const auto = await run(true, 0.6);
  assert.deepEqual(auto.asked, []);
  assert.deepEqual(auto.out.assumptions.map((a) => a.kind), ['product', 'boundary']);
  const manual = await run(false, 0.6);
  assert.deepEqual(manual.asked, ['pick', 'boundary']);
});
