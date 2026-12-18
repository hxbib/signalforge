import test from 'node:test';
import assert from 'node:assert/strict';
import { evalRule, step, subsetSel, verdictFor } from '../src/evaluate.ts';
import { buildBattery, focusSelections, ruleScenarios } from '../src/scenarios.ts';
import { crossCheck, repairFeedback } from '../src/verify.ts';
import { nameInHost } from '../src/market.ts';
import type { Observation, OracleAnswer, ProductMatrix, Rule, Selection, VariantObs } from '../src/types.ts';

const sizes = ['7', '7.5', '8', '8.5', '9', '9.5', '10', '10.5', '11', '11.5', '12', '13', '14', '15'];
const matrix: ProductMatrix = {
  product_id: 'gid://shopify/p/TEST', title: "Men's Roam Trail Running Shoe | Black/Black", seller: { name: 'KEEN', domain: 'keen.myshopify.com' },
  currency: 'USD', base_price: 16500, image: null, url: null,
  options: [
    { name: 'Numeric shoe size', values: sizes.map((label) => ({ label, available: true, exists: true })) },
    { name: 'Shoe fit', values: [{ label: 'Regular', available: true, exists: true }] },
  ],
};
const sel = (size: string): Selection => [{ name: 'Numeric shoe size', label: size }, { name: 'Shoe fit', label: 'Regular' }];
const rule = (over: Partial<Rule> = {}): Rule => ({
  version: 1, product_id: matrix.product_id, product_title: matrix.title, seller: 'KEEN',
  targets: [{ variant_id: 'v10', selection: sel('10') }], require_available: true,
  price: { op: 'lt', amount: 15000, currency: 'USD' }, trigger: 'when_true', explanation: '', ...over,
});
const v = (size: string, amount: number, available = true, currency = 'USD'): VariantObs => ({ variant_id: 'v' + size, selection: sel(size), available, price: { amount, currency } });
const obs = (...variants: VariantObs[]): Observation => ({ ok: true, at: 't', variants });

test('selection match is exact after normalization, never substring', () => {
  assert.equal(subsetSel([{ name: 'size', label: ' 10 ' }], [{ name: 'Size', label: '10' }]), true);
  assert.equal(subsetSel([{ name: 'Size', label: '10' }], [{ name: 'Size', label: '10.5' }]), false);
  assert.equal(subsetSel([{ name: 'Size', label: 'US 7' }], [{ name: 'Size', label: "Men's US 5.5 / Women's US 7" }]), false);
});

test('price boundaries: lt vs lte, minor units', () => {
  assert.equal(evalRule(rule(), obs(v('10', 14999))).state, 'TRUE');
  assert.equal(evalRule(rule(), obs(v('10', 15000))).state, 'FALSE');
  assert.equal(evalRule(rule({ price: { op: 'lte', amount: 15000, currency: 'USD' } }), obs(v('10', 15000))).state, 'TRUE');
  assert.equal(evalRule(rule({ price: { op: 'lte', amount: 15000, currency: 'USD' } }), obs(v('10', 15001))).state, 'FALSE');
});

test('wrong variant, out of stock, currency mismatch, outage', () => {
  assert.equal(evalRule(rule(), obs(v('10', 14000, false), v('10.5', 14000))).state, 'FALSE');
  assert.equal(evalRule(rule(), obs(v('10.5', 14000))).state, 'UNKNOWN'); // watched variant absent => unknown, not false
  assert.equal(evalRule(rule(), obs(v('10', 8499, true, 'EUR'))).state, 'UNKNOWN');
  assert.equal(evalRule(rule(), { ok: false, at: 't', error: { code: 'rate_limited', message: '' } }).state, 'UNKNOWN');
  assert.equal(evalRule(rule({ price: null }), obs(v('10', 99999))).state, 'TRUE');
});

test('transition system', () => {
  const T = evalRule(rule(), obs(v('10', 14000)));
  const F = evalRule(rule(), obs(v('10', 14000, false)));
  const U = evalRule(rule(), { ok: false, at: 't', error: { code: 'x', message: '' } });
  assert.deepEqual([step(rule(), 'NONE', T).alert, step(rule({ trigger: 'on_change_to_true' }), 'NONE', T).alert], [true, false]);
  assert.equal(step(rule(), 'FALSE', T).alert, true);
  assert.equal(step(rule({ trigger: 'on_change_to_true' }), 'FALSE', T).alert, true);
  assert.equal(step(rule(), 'TRUE', T).alert, false);
  assert.deepEqual(step(rule(), 'TRUE', U), { lastKnown: 'TRUE', alert: false, why: step(rule(), 'TRUE', U).why });
  assert.equal(step(rule(), 'FALSE', U).lastKnown, 'FALSE');
  assert.equal(step(rule(), 'TRUE', F).lastKnown, 'FALSE');
  // TRUE -> UNKNOWN -> TRUE never re-alerts; FALSE -> UNKNOWN -> TRUE alerts once
  let k = step(rule(), 'TRUE', U).lastKnown; assert.equal(step(rule(), k, T).alert, false);
  k = step(rule(), 'FALSE', U).lastKnown; assert.equal(step(rule(), k, T).alert, true);
});

test('battery: shape, cap, determinism', () => {
  const b = buildBattery(matrix, { amount: 15000 }, ['10']);
  assert.equal(focusSelections(matrix).length, 14);
  assert.equal(b.length, 14 * 4);
  assert.deepEqual(b.map((s) => s.id), buildBattery(matrix, { amount: 15000 }, ['10']).map((s) => s.id));
  assert.equal(buildBattery(matrix, null).length, 14 * 2);
  const big: ProductMatrix = { ...matrix, options: [matrix.options[0], { name: 'Color', values: ['Black', 'White', 'Red', 'Blue'].map((label) => ({ label, available: true, exists: true })) }] };
  const f = focusSelections(big, ['10', 'Black']);
  assert.ok(f.length <= 24 && f.length >= 12);
  assert.ok(f.some((s) => s.some((o) => o.label === '10')) && f.some((s) => s.some((o) => o.label === 'Black')));
  assert.equal(new Set(b.map((s) => s.id)).size, b.length);
});

// A perfect oracle derived from a gold rule, to test the cross-check without any model.
const oracleFrom = (gold: Rule, scenarios: ReturnType<typeof buildBattery>, conf = 0.95): Record<string, OracleAnswer> =>
  Object.fromEntries(scenarios.filter((s) => s.oracle).map((s) => [s.id, { p: verdictFor(gold, s.lastKnown, s.obs).verdict === 'ALERT' ? 0.97 : 0.03, confidence: conf }]));

test('cross-check: correct rule is proven; wrong size / wrong op / wrong trigger are caught', () => {
  const gold = rule();
  const scenarios = [...buildBattery(matrix, { amount: 15000 }, ['10']), ...ruleScenarios(gold, matrix)];
  const oracle = oracleFrom(gold, scenarios);
  const ok = crossCheck(gold, scenarios, oracle);
  assert.equal(ok.proven, true); assert.equal(ok.agree, ok.total); assert.equal(ok.total, 56 + 5);

  const wrongSize = crossCheck(rule({ targets: [{ variant_id: 'x', selection: sel('10.5') }] }), scenarios, oracle);
  assert.equal(wrongSize.proven, false);
  assert.ok(wrongSize.counterexamples.some((c) => c.scenario_id.startsWith('IN_LOW') && c.expected === 'ALERT' && c.rule === 'SILENT'));
  assert.ok(wrongSize.counterexamples.some((c) => c.expected === 'SILENT' && c.rule === 'ALERT'));
  assert.ok(repairFeedback(wrongSize).length > 0);

  const wrongOp = crossCheck(rule({ price: { op: 'lte', amount: 15000, currency: 'USD' } }), scenarios, oracle);
  assert.deepEqual(wrongOp.counterexamples.map((c) => c.kind), ['IN_AT_CAP']);

  const wrongTrig = crossCheck(rule({ trigger: 'on_change_to_true' }), scenarios, oracle);
  assert.deepEqual(wrongTrig.counterexamples.map((c) => c.kind), ['T_FIRST_TRUE']);

  const noStock = crossCheck(rule({ require_available: false }), scenarios, oracle);
  assert.ok(noStock.counterexamples.some((c) => c.kind === 'OUT'));
});

test('cross-check: uncertain boundary becomes ONE human question; the answer is binding', () => {
  const gold = rule({ price: { op: 'lte', amount: 15000, currency: 'USD' } });
  const draft = rule(); // compiled as "lt" while the shopper actually means "lte"
  const scenarios = [...buildBattery(matrix, { amount: 15000 }, ['10']), ...ruleScenarios(draft, matrix)];
  const oracle = oracleFrom(gold, scenarios);
  for (const s of scenarios) if (s.kind === 'IN_AT_CAP') oracle[s.id] = { p: 0.5, confidence: 0.3 }; // oracle unsure at the boundary
  const v1 = crossCheck(draft, scenarios, oracle);
  assert.equal(v1.proven, false);
  assert.deepEqual(v1.asks.map((a) => a.id), ['boundary']);
  assert.equal(v1.counterexamples.length, 0);
  const v2 = crossCheck(draft, scenarios, oracle, { cases: {}, boundaryInclusive: true });
  assert.deepEqual(v2.counterexamples.map((c) => c.scenario_id), [`IN_AT_CAP:${scenarios.find((s) => s.kind === 'IN_AT_CAP' && s.selection!.some((o) => o.label === '10'))!.id.split(':').slice(1).join(':')}`]);
  const v3 = crossCheck(gold, scenarios, oracle, { cases: {}, boundaryInclusive: true });
  assert.equal(v3.proven, true);
  const v4 = crossCheck(draft, scenarios, oracle, { cases: {}, boundaryInclusive: false });
  assert.equal(v4.proven, true);
});

test('cross-check: asks are capped and the loop always terminates', () => {
  const gold = rule({ price: null });
  const scenarios = [...buildBattery(matrix, null, []), ...ruleScenarios(gold, matrix)];
  const oracle = Object.fromEntries(scenarios.filter((s) => s.oracle).map((s) => [s.id, { p: 0.5, confidence: 0.1 }]));
  const v1 = crossCheck(gold, scenarios, oracle);
  assert.ok(v1.asks.length <= 3 && v1.asks.length > 0);
  const answers = Object.fromEntries(v1.asks.flatMap((a) => a.scenario_ids).map((id) => [id, verdictFor(gold, scenarios.find((s) => s.id === id)!.lastKnown, scenarios.find((s) => s.id === id)!.obs).verdict]));
  const v2 = crossCheck(gold, scenarios, oracle, { cases: answers });
  assert.ok(v2.asks.length <= 3);
});

test('AUTOPILOT policy: uncertain cases never become questions; they resolve to the safe side and are disclosed', () => {
  const gold = rule();
  const scenarios = [...buildBattery(matrix, { amount: 15000 }, ['10']), ...ruleScenarios(gold, matrix)];
  const oracle = oracleFrom(gold, scenarios);
  for (const s of scenarios) if (s.kind === 'IN_AT_CAP' || s.kind === 'T_FIRST_TRUE') oracle[s.id] = { p: 0.5, confidence: 0.2 };
  // strict rule: proven with no question; boundary + first-check assumptions are reported with their one-tap flips
  const strict = crossCheck(gold, scenarios, oracle, { cases: {} }, 'conservative');
  assert.equal(strict.proven, true); assert.equal(strict.asks.length, 0);
  assert.deepEqual(strict.assumptions.map((a) => a.id), ['boundary', 'T_FIRST_TRUE']);
  assert.deepEqual(strict.assumptions[0].flip, { boundary: 'ALERT' });
  assert.deepEqual(strict.assumptions[1].flip, { T_FIRST_TRUE: 'SILENT' });
  // a rule that alerts at exactly the limit is a counterexample under the safe default (so it gets tightened, not asked about)
  const loose = crossCheck(rule({ price: { op: 'lte', amount: 15000, currency: 'USD' } }), scenarios, oracle, { cases: {} }, 'conservative');
  assert.deepEqual([...new Set(loose.counterexamples.map((c) => c.kind))], ['IN_AT_CAP']);
  // a change-only rule conflicts with "tell me right away if it is already true" under the safe default
  const edge = crossCheck(rule({ trigger: 'on_change_to_true' }), scenarios, oracle, { cases: {} }, 'conservative');
  assert.deepEqual(edge.counterexamples.map((c) => c.kind), ['T_FIRST_TRUE']);
  // one tap on the chip (the flip) is binding and overrides the default
  const flipped = crossCheck(rule({ price: { op: 'lte', amount: 15000, currency: 'USD' } }), scenarios, oracle, { cases: {}, boundaryInclusive: true }, 'conservative');
  assert.equal(flipped.proven, true);
  // the same inputs in interactive mode ask instead
  assert.ok(crossCheck(gold, scenarios, oracle).asks.length > 0);
});

test('seller guard: a store whose name is not in its web address is never auto-trusted', () => {
  assert.equal(nameInHost('Start Fitness', 'https://www.startfitness.co.uk/products/x'), true);
  assert.equal(nameInHost('KEEN Footwear', 'https://www.keenfootwear.com/products/x'), true);
  assert.equal(nameInHost('Stanley 1913', 'https://www.stanley1913.com/products/x'), true);
  assert.equal(nameInHost('Crocs US Store', 'https://felvonaoutlet.vip/products/x'), false);
  assert.equal(nameInHost('US Olympics – Marathon Shop', 'https://orbinook.vip/products/x'), false);
  assert.equal(nameInHost('Sonny Angel Shop', 'https://angeldoll.work/products/x'), true); // "angel" matches: the price guard and Decision-1 must catch this one
  assert.equal(nameInHost('Anything', null), true);
});
