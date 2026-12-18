import test from 'node:test';
import assert from 'node:assert/strict';
import { goldRule, scoreTask, summarize, type Task } from '../eval/score.ts';
import type { ProductMatrix, Selection } from '../src/types.ts';

const matrix: ProductMatrix = { product_id: 'gid://shopify/p/G', title: 'Shoe', seller: { name: 'S', domain: 's.myshopify.com' }, currency: 'USD', base_price: 12000, image: null, url: null, options: [{ name: 'Size', values: ['8', '9', '10', '11'].map((label) => ({ label, available: true, exists: true })) }] };
const sel = (l: string): Selection => [{ name: 'Size', label: l }];
const task = (over: Partial<Task> = {}): Task => ({ id: 't1', kind: 'clear', suite: 'link', utterance: '', utterance_source: 'template', style: '', image_path: null, url: null, matrix, gold: { product_id: matrix.product_id, seller_domain: 's.myshopify.com', target_selections: [sel('10')], price: { op: 'lt', amount: 10000, currency: 'USD' }, trigger: 'when_true' }, clarification_answer: null, ...over });
const sys = (rule: any, product_id = matrix.product_id) => ({ status: 'RULE' as const, product_id, rule, questions: 0, ms: 10, calls: 1 });

test('scoring: exact, boundary, wrong variant, wrong product, abstain, refusal', () => {
  const t = task();
  assert.equal(scoreTask(t, sys(goldRule(t))).outcome, 'correct');
  assert.equal(scoreTask(t, sys({ ...goldRule(t), price: { op: 'lte', amount: 10000, currency: 'USD' } })).error_class, 'price_boundary');
  assert.equal(scoreTask(t, sys({ ...goldRule(t), targets: [{ variant_id: 'x', selection: sel('9') }] })).error_class, 'wrong_variant');
  assert.equal(scoreTask(t, sys({ ...goldRule(t), trigger: 'on_change_to_true' })).error_class, 'trigger');
  const wp = scoreTask(t, sys(goldRule(t), 'gid://shopify/p/OTHER'));
  assert.equal(wp.error_class, 'wrong_product'); assert.ok(wp.fn > 0 && wp.fp === 0);
  assert.equal(scoreTask(t, { status: 'ASK', questions: 1, ms: 5, calls: 1 }).outcome, 'abstained');
  assert.equal(scoreTask(task({ kind: 'not_offered' }), { status: 'NOT_OFFERED', questions: 0, ms: 5, calls: 1 }).outcome, 'correct_refusal');
  assert.equal(scoreTask(task({ kind: 'not_offered' }), sys(goldRule(t))).outcome, 'wrong_rule');
  const s = summarize([scoreTask(t, sys(goldRule(t))), wp]);
  assert.equal(s.n, 2); assert.equal(s.correct, 1); assert.equal(s.unsafe_deploys, 1); assert.ok(s.miss_rate! > 0);
});
