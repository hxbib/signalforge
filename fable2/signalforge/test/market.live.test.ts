// MARKET stage against the REAL Shop catalog with scripted stand-ins for the model calls (test-only).
// World: the shopper wants size "10" of a shoe under a cap. A listing is "the same item" when its title shares the anchor's key words.
import test from 'node:test';
import assert from 'node:assert/strict';
import { runPipeline, type Human, type Models } from '../src/pipeline.ts';
import { evalRule, norm } from '../src/evaluate.ts';
import { mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { observe } from '../src/shop.ts';
import type { Intent, OracleAnswer, RuleDraft, Selection } from '../src/types.ts';

const live = process.env.SF_LIVE === '1';
const meta = (model: string) => ({ model, ms: 1 });
const toks = (s: string) => norm(s).split(/[^a-z0-9.]+/).filter(Boolean);
const isTen = (sel: Selection) => sel.some((o) => toks(o.label).includes('10') && !/kids|youth|women/i.test(o.label));
const CAP = 20000;

test('market: same item across storefronts, unverified sellers are shown not watched, every offer is proven', { skip: !live }, async () => {
  const intent: Intent = { is_watch_request: true, transcript: 'Brooks Ghost 16 wide in a ten, tell me when I can get it under two hundred', saw: 'black Brooks Ghost 16 running shoe', visible_text: [], search_query: 'Brooks Ghost 16 WIDE FIT (2E) Mens Running Shoes Black', product_url: null, wanted_options: [{ option: 'size', values: ['10'] }], selected_in_image: [], price_cap: { amount_minor: CAP, currency: 'USD', inclusive: false }, trigger: 'when_true', ships_to_country: null, ambiguities: [] };
  const models: Models = {
    perceive: async () => ({ intent, meta: meta('stub') }),
    ground: async (_i, _n, cands) => {
      const c = cands.find((x) => /ghost 16/i.test(x.title) && x.price?.currency === 'USD' && x.options.some((o) => o.values.some((v) => toks(v).includes('10')))) ?? cands[0];
      return { choice: c.product_id, confidence: 0.9, probs: { [c.product_id]: 0.9 }, isWatch: 0.99, meta: meta('stub') };
    },
    compile: async (payload: any) => {
      const opts = payload.product.options as { name: string; values: { label: string }[] }[];
      const sizeOpt = opts.find((o) => o.values.some((v) => isTen([{ name: o.name, label: v.label }])));
      if (!sizeOpt) return { draft: { status: 'NOT_OFFERED', target_selections: [], require_available: true, price: null, trigger: 'when_true', explanation: 'no size 10 here', question: null, assumed: [] } as RuleDraft, meta: meta('stub') };
      const sel: Selection = opts.map((o) => ({ name: o.name, label: o === sizeOpt ? o.values.find((v) => isTen([{ name: o.name, label: v.label }]))!.label : o.values[0].label }));
      return { draft: { status: 'OK', target_selections: [sel], require_available: true, price: { op: 'lt', amount: CAP, currency: payload.product.currency }, trigger: 'when_true', explanation: 'size 10 under $200', question: null, assumed: [] }, meta: meta('stub') };
    },
    oracle: async (_i, _n, _c, _m, scenarios) => {
      const answers: Record<string, OracleAnswer> = {};
      for (const s of scenarios) {
        const active = s.obs.ok ? s.obs.variants.find((v) => v.available) : undefined;
        const yes = s.kind === 'T_FIRST_TRUE' ? true : !!active && isTen(active.selection) && active.price.amount < CAP;
        answers[s.id] = { p: yes ? 0.96 : 0.04, confidence: 0.92 };
      }
      return { answers, meta: meta('stub') };
    },
    market: async (_i, _n, anchor, listings) => {
      const words = toks(anchor.title).filter((w) => ['brooks', 'ghost', '16', 'wide'].includes(w));
      const answers: any = {};
      listings.forEach((l, i) => {
        const same = words.every((w) => toks(l.cand.title).includes(w));
        answers[l.key] = { same: { p: same ? 0.95 : 0.05, confidence: 0.9 }, trust: { score: i % 3 === 0 ? 0.2 : 1.6, confidence: 0.8 } };
      });
      return { answers, meta: meta('stub') };
    },
  };
  const human: Human = { pickProduct: async () => null, clarify: async () => null, answerCases: async (asks) => Object.fromEntries(asks.map((a) => [a.id, 'SILENT' as const])) };
  const out = await runPipeline({ text: 'x' }, human, () => {}, models);
  console.log('status', out.status, out.message ?? '', '| anchor:', out.matrix?.title, '@', out.matrix?.seller.name, '| ms', out.ms);
  for (const o of out.offers ?? []) console.log(`   ${o.status.padEnd(8)} ${o.tier.padEnd(10)} ${String(o.price?.amount).padStart(6)} ${o.seller.slice(0, 26).padEnd(26)} proof=${o.proof ? o.proof.agree + '/' + o.proof.total : '-'} targets=${o.targets.length} ${o.reason ?? ''}`);
  assert.equal(out.status, 'proven');
  assert.ok((out.offers ?? []).length >= 2, 'expected more than the anchor offer');
  const included = out.offers!.filter((o) => o.status === 'included');
  assert.ok(included.every((o) => o.tier === 'trusted' && o.targets.length > 0 && o.proof && o.proof.agree === o.proof.total));
  assert.ok(out.offers!.some((o) => o.status === 'excluded'));
  assert.equal(out.rule!.targets.length, included.reduce((n, o) => n + o.targets.length, 0));
  assert.ok(out.rule!.targets.every((t) => isTen(t.selection) && t.variant_id?.startsWith('gid://shopify/ProductVariant/')));
  // one batched live observation across every storefront; the evaluator reports the LOWEST qualifying offer first
  const obs = await observe(out.rule!.targets.map((t) => t.variant_id!));
  const ev = evalRule(out.rule!, obs);
  console.log('   live:', ev.state, '| lowest:', ev.matches[0] ? `${ev.matches[0].price.amount} @ ${ev.matches[0].seller}` : '-', '| offers in stock under cap:', ev.matches.length, 'of', out.rule!.targets.length);
  assert.ok(obs.ok);
  if (ev.matches.length > 1) assert.ok(ev.matches[0].price.amount <= ev.matches[1].price.amount);
  assert.equal(out.questions_asked, 0, 'autopilot is the default: nobody was asked anything');

  // the watch loop + persistence on the same live data: first check alerts with the LOWEST offer, the second stays quiet
  process.env.SF_DATA_DIR = mkdtempSync(`${tmpdir()}/sf-`);
  const store = await import('../src/store.ts');
  const { checkWatch } = await import('../src/runtime.ts');
  store.load();
  const w = { id: 'w-test', created_at: new Date().toISOString(), status: 'armed' as const, rule: out.rule!, contract_hash: out.verification!.contract_hash, proven: true, agree: 1, total: 1, request: { transcript: intent.transcript, saw: intent.saw }, image: null, offers: out.offers ?? [], lastKnown: 'NONE' as const };
  store.commit({ t: 'watch', watch: w });
  if (ev.state === 'TRUE') {
    const alert = await checkWatch(store.watches.get('w-test')!, obs);
    assert.ok(alert, 'a when_true rule that is already true alerts on the first check');
    assert.equal(alert!.best.price.amount, Math.min(...alert!.matches.map((m) => m.price.amount)));
    assert.ok(alert!.best.checkout_url?.startsWith('https://'));
    console.log('   alert:', alert!.best.price.amount, '@', alert!.best.seller, '| checkout:', alert!.best.checkout_url!.slice(0, 60) + '…');
    assert.equal(store.watches.get('w-test')!.lastKnown, 'TRUE');
    assert.equal(await checkWatch(store.watches.get('w-test')!, await observe(out.rule!.targets.map((t) => t.variant_id!))), null, 'no repeat alert while it stays true');
    assert.equal(store.alerts.length, 1);
  } else {
    assert.equal(await checkWatch(store.watches.get('w-test')!, obs), null);
    assert.equal(store.alerts.length, 0);
    console.log('   no qualifying offer right now: no alert, state', store.watches.get('w-test')!.lastKnown, '—', store.watches.get('w-test')!.last?.why);
  }
});
