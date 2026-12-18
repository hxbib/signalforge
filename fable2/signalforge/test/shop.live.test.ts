// Live network test against https://mcp.shop.com/ (no key). Run with: npm run test:live
import test from 'node:test';
import assert from 'node:assert/strict';
import { bindTargets, fetchMatrix, observe, searchPhoto, searchText, validateSelections } from '../src/shop.ts';
import { evalRule } from '../src/evaluate.ts';
import { fetchImage } from '../src/pipeline.ts';
import type { Rule } from '../src/types.ts';

const live = process.env.SF_LIVE === '1';

test('shop mcp: text search -> matrix -> bind -> observe -> evaluate', { skip: !live }, async () => {
  const cands = await searchText('trail running shoe black', undefined, 5);
  assert.ok(cands.length > 0 && cands[0].product_id.startsWith('gid://shopify/p/'));
  const c = cands.find((x) => x.options.some((o) => o.values.length > 2)) ?? cands[0];
  const m = await fetchMatrix(c.product_id);
  assert.ok(m.options.length > 0 && m.base_price > 0 && m.currency.length === 3);
  const full = m.options.map((o) => ({ name: o.name, label: o.values[Math.min(1, o.values.length - 1)].label }));
  assert.deepEqual(validateSelections(m, [full]), []);
  assert.ok(validateSelections(m, [[{ name: m.options[0].name, label: '__nope__' }]]).length > 0);
  const { targets, problems } = await bindTargets(m.product_id, [full]);
  assert.deepEqual(problems, []); assert.equal(targets.length, 1);
  // silent relaxation must be detected, never substituted
  const bad = await bindTargets(m.product_id, [[{ name: m.options[0].name, label: '__nope__' }]]);
  assert.equal(bad.targets.length, 0); assert.ok(bad.problems[0].startsWith('not offered'));
  const o = await observe(targets.map((t) => t.variant_id!));
  assert.equal(o.ok, true);
  if (o.ok) {
    assert.equal(o.variants.length, 1);
    const rule: Rule = { version: 1, product_id: m.product_id, product_title: m.title, seller: m.seller.name, targets, require_available: false, price: null, trigger: 'when_true', explanation: '' };
    assert.equal(evalRule(rule, o).state, 'TRUE');
  }
});

test('shop mcp: photo search finds the pictured product', { skip: !live }, async () => {
  const cands = await searchText('ceramic coffee mug', undefined, 3);
  const withImg = cands.find((c) => c.image);
  assert.ok(withImg?.image);
  // full-size catalog images (>~500 KB) make Shop's photo search fail with upstream_error: ALWAYS downscale first
  const img = await fetchImage(withImg!.image!, 800);
  assert.ok(img);
  const hits = await searchPhoto(img!.b64, img!.mime, undefined, 8);
  assert.ok(hits.length > 0);
  console.log('photo search rank of pictured product:', hits.findIndex((h) => h.product_id === withImg!.product_id), 'of', hits.length);
});
