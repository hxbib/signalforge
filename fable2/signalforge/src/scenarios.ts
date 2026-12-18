// Deterministic counterfactual battery. Variant scenarios are built ONLY from the real option matrix and the
// shopper's stated price cap — never from the compiled rule — so they are an independent check of that rule.
import { TH } from './config.ts';
import { fmtMoney, norm, selKey, selLabel } from './evaluate.ts';
import type { Known, Observation, ProductMatrix, Rule, Scenario, ScenarioKind, Selection, VariantObs } from './types.ts';

const tokens = (s: string) => norm(s).split(/[^a-z0-9.]+/).filter(Boolean);
const related = (label: string, hint: string) => {
  const lt = new Set(tokens(label));
  return tokens(hint).some((t) => lt.has(t));
};

/** choose up to maxN labels of one option: hint hits, their neighbours, first/last, then an even stride */
function pickValues(labels: string[], hints: string[], maxN: number): string[] {
  if (labels.length <= maxN) return labels;
  const hit = new Set<number>();
  labels.forEach((l, i) => {
    if (hints.some((h) => related(l, h))) for (const j of [i, i - 1, i + 1]) if (j >= 0 && j < labels.length) hit.add(j);
  });
  const order = [...hit].sort((a, b) => a - b).slice(0, maxN);
  const out = new Set<number>(order);
  for (const j of [0, labels.length - 1]) if (out.size < maxN) out.add(j);
  const stride = Math.max(1, Math.floor(labels.length / maxN));
  for (let i = 0; i < labels.length && out.size < maxN; i += stride) out.add(i);
  for (let i = 0; i < labels.length && out.size < maxN; i++) out.add(i);
  return [...out].sort((a, b) => a - b).map((i) => labels[i]);
}

/** focus selections: full cartesian product of option labels, capped at TH.maxSelections */
export function focusSelections(matrix: ProductMatrix, hints: string[] = [], max: number = TH.maxSelections): Selection[] {
  const opts = matrix.options.filter((o) => o.values.length > 0);
  if (!opts.length) return [[]];
  const caps = opts.map((o) => o.values.length);
  const prod = () => caps.reduce((a, b) => a * b, 1);
  while (prod() > max) {
    const i = caps.indexOf(Math.max(...caps));
    if (caps[i] <= 1) break;
    caps[i]--;
  }
  const picked = opts.map((o, i) => pickValues(o.values.map((v) => v.label), hints, caps[i]));
  let sels: Selection[] = [[]];
  opts.forEach((o, i) => {
    sels = sels.flatMap((s) => picked[i].map((label) => [...s, { name: o.name, label }]));
  });
  return sels;
}

const simId = (sel: Selection, group = '') => `sim:${group}${selKey(sel)}`;

function world(matrix: ProductMatrix, focus: Selection[], active: Selection | null, a: { available: boolean; amount: number; currency?: string } | null, restAmount: number): Observation {
  const variants: VariantObs[] = focus.map((sel) => {
    const isActive = active !== null && selKey(sel) === selKey(active);
    return {
      variant_id: simId(sel, matrix.product_id + '@' + matrix.seller.domain + '#'),
      selection: sel,
      available: isActive && a ? a.available : false,
      price: { amount: isActive && a ? a.amount : restAmount, currency: isActive && a?.currency ? a.currency : matrix.currency },
      checkout_url: null,
      url: null,
      seller: matrix.seller,
      product_id: matrix.product_id,
    };
  });
  return { ok: true, at: 'scenario', variants };
}

/**
 * Variant scenarios (rule-independent). For every focus variant:
 *   IN_LOW     in stock just under the cap (or at today's price when no cap)
 *   IN_AT_CAP  in stock at exactly the cap          (only with a cap)
 *   IN_OVER    in stock one minor unit over the cap (only with a cap)
 *   OUT        out of stock at the low price
 * Every other variant in the world is out of stock (and above the cap), so each question isolates one variant.
 */
export function buildBattery(matrix: ProductMatrix, cap: { amount: number } | null, hints: string[] = [], o: { group?: string; max?: number } = {}): Scenario[] {
  const focus = focusSelections(matrix, hints, o.max ?? TH.maxSelections);
  const g = o.group ? `${o.group}#` : '';
  const at = o.group ? ` at ${matrix.seller.name}` : '';
  const cur = matrix.currency;
  const low = cap ? Math.max(1, cap.amount - 1) : matrix.base_price;
  const rest = cap ? cap.amount + Math.max(1000, Math.round(cap.amount * 0.1)) : matrix.base_price;
  const out: Scenario[] = [];
  const add = (kind: ScenarioKind, sel: Selection, available: boolean, amount: number) => {
    const price = fmtMoney({ amount, currency: cur });
    const who = selLabel(sel) || matrix.title;
    const description = available
      ? `The only variant that can be bought right now is [${who}]${at}, in stock at ${price}. Every other variant is out of stock.`
      : `[${who}]${at} is listed at ${price} but is OUT OF STOCK, and every other variant is out of stock too.`;
    out.push({ id: `${g}${kind}:${selKey(sel)}`, kind, selection: sel, description, obs: world(matrix, focus, sel, { available, amount }, rest), lastKnown: 'FALSE', oracle: true });
  };
  for (const sel of focus) {
    add('IN_LOW', sel, true, low);
    if (cap) {
      add('IN_AT_CAP', sel, true, cap.amount);
      add('IN_OVER', sel, true, cap.amount + 1);
    }
    add('OUT', sel, false, low);
  }
  return out;
}

/** Rule-dependent extras: one trigger-semantics question for the oracle plus code-only invariants (expected SILENT). */
export function ruleScenarios(rule: Rule, matrix: ProductMatrix): Scenario[] {
  const t = rule.targets[0];
  if (!t) return [];
  const cur = rule.price?.currency ?? matrix.currency;
  const good = rule.price ? Math.max(1, rule.price.amount - 1) : matrix.base_price;
  const v = (over: Partial<VariantObs> = {}): VariantObs => ({ variant_id: t.variant_id ?? simId(t.selection), selection: t.selection, available: true, price: { amount: good, currency: cur }, checkout_url: null, url: null, seller: matrix.seller, ...over });
  const ok = (variants: VariantObs[]): Observation => ({ ok: true, at: 'scenario', variants });
  const mk = (id: string, kind: ScenarioKind, description: string, obs: Observation, lastKnown: Known, oracle: boolean): Scenario => ({ id, kind, selection: t.selection, description, obs, lastKnown, oracle });
  const who = selLabel(t.selection) || matrix.title;
  const out: Scenario[] = [
    mk('T_FIRST_TRUE', 'T_FIRST_TRUE', `The watch was created a moment ago. At the very first check, [${who}] is ALREADY in stock at ${fmtMoney({ amount: good, currency: cur })} — nothing changed, it was like this before the shopper asked. Should they be notified right away?`, ok([v()]), 'NONE', true),
    mk('I_SOURCE_ERROR', 'I_SOURCE_ERROR', 'The catalog is unreachable or rate-limited for this check.', { ok: false, at: 'scenario', error: { code: 'rate_limited', message: 'simulated' } }, 'FALSE', false),
    mk('I_REPEAT', 'I_REPEAT', 'The condition was already true at the previous check, an alert was already sent, and nothing changed.', ok([v()]), 'TRUE', false),
    mk('I_UNKNOWN_GAP', 'I_UNKNOWN_GAP', 'The condition was true, the catalog was unreachable for a while, and it is true again now.', ok([v()]), 'TRUE', false),
  ];
  if (rule.price) {
    const other = norm(cur) === 'eur' ? 'USD' : 'EUR';
    out.push(mk('I_CURRENCY', 'I_CURRENCY', `[${who}] is in stock but the catalog returned its price in ${other} instead of ${cur}.`, ok([v({ price: { amount: good, currency: other } })]), 'FALSE', false));
  }
  return out;
}
