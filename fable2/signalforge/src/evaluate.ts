// PURE and deterministic. No I/O, no model calls, no Date. Shared by: the live runtime, the proof stage,
// the offline eval scorer and the browser What-if lab. If you change semantics here, every test must still pass.
import type { Eval, Known, Money, Observation, Rule, Selection, Target, VariantObs, Verdict } from './types.ts';

export const norm = (s: string) => s.normalize('NFKC').trim().replace(/\s+/g, ' ').toLowerCase();
export const selKey = (sel: Selection) =>
  [...sel].map((o) => `${norm(o.name)}=${norm(o.label)}`).sort().join('|');
export const selLabel = (sel: Selection) => sel.map((o) => `${o.name}: ${o.label}`).join(', ');
/** every {name,label} of `want` is present on `have` (exact after normalization; never substring) */
export const subsetSel = (want: Selection, have: Selection) =>
  want.every((w) => have.some((h) => norm(h.name) === norm(w.name) && norm(h.label) === norm(w.label)));

/** real variants match by exact id (seller-specific); simulated worlds match by listing + exact labels */
export const targetMatches = (t: Target, v: VariantObs) =>
  t.variant_id && !v.variant_id.startsWith('sim:')
    ? t.variant_id === v.variant_id
    : (!t.product_id || !v.product_id || t.product_id === v.product_id) && (!t.seller_domain || !v.seller?.domain || t.seller_domain === v.seller.domain) && subsetSel(t.selection, v.selection);

export function fmtMoney(m: Money): string {
  try {
    const f = new Intl.NumberFormat('en', { style: 'currency', currency: m.currency });
    return f.format(m.amount / 10 ** (f.resolvedOptions().maximumFractionDigits ?? 2));
  } catch {
    return `${(m.amount / 100).toFixed(2)} ${m.currency}`;
  }
}

export function evalRule(rule: Rule, obs: Observation): Eval {
  if (!obs.ok) return { state: 'UNKNOWN', matches: [], reasons: [`source error: ${obs.error.code}`] };
  const matches: Eval['matches'] = [];
  const reasons: string[] = [];
  let sawTarget = false;
  let unknown = false;
  for (const v of obs.variants) {
    if (!rule.targets.some((t) => targetMatches(t, v))) continue;
    sawTarget = true;
    const name = `${selLabel(v.selection)}${v.seller?.name ? ` @ ${v.seller.name}` : ''}`;
    if (rule.price && norm(v.price.currency) !== norm(rule.price.currency)) {
      unknown = true; // never convert currencies; a price in another currency proves nothing
      reasons.push(`${name}: priced in ${v.price.currency}, rule is in ${rule.price.currency}`);
      continue;
    }
    if (rule.require_available && !v.available) {
      reasons.push(`${name}: out of stock`);
      continue;
    }
    if (rule.price) {
      const ok = rule.price.op === 'lte' ? v.price.amount <= rule.price.amount : v.price.amount < rule.price.amount;
      if (!ok) {
        reasons.push(`${name}: ${fmtMoney(v.price)} is not ${rule.price.op === 'lte' ? 'at or below' : 'below'} ${fmtMoney(rule.price)}`);
        continue;
      }
    }
    reasons.push(`${name}: ${v.available ? 'in stock' : 'listed'} at ${fmtMoney(v.price)} — matches`);
    matches.push({ variant_id: v.variant_id, selection: v.selection, price: v.price, checkout_url: v.checkout_url, url: v.url, seller: v.seller?.name ?? null });
  }
  matches.sort((a, b) => a.price.amount - b.price.amount); // matches[0] is always the LOWEST qualifying offer
  if (matches.length) return { state: 'TRUE', matches, reasons };
  if (!sawTarget) return { state: 'UNKNOWN', matches, reasons: ['no watched variant was present in the observation'] };
  return { state: unknown ? 'UNKNOWN' : 'FALSE', matches, reasons };
}

/**
 * Transition system. `lastKnown` is the last non-UNKNOWN state.
 *  - UNKNOWN never alerts and never changes lastKnown (an outage is not "out of stock").
 *  - when_true:         alert when TRUE and lastKnown is FALSE or NONE (fires on first check if already true).
 *  - on_change_to_true: alert only on a witnessed FALSE -> TRUE.
 *  - TRUE after TRUE never re-alerts (also across UNKNOWN gaps).
 */
export function step(rule: Rule, lastKnown: Known, ev: Eval): { lastKnown: Known; alert: boolean; why: string } {
  if (ev.state === 'UNKNOWN') return { lastKnown, alert: false, why: `unknown — ${ev.reasons[0] ?? 'no data'}; state kept` };
  if (ev.state === 'FALSE') return { lastKnown: 'FALSE', alert: false, why: ev.reasons.join('; ') || 'condition not met' };
  if (lastKnown === 'TRUE') return { lastKnown: 'TRUE', alert: false, why: 'still true — already alerted' };
  if (lastKnown === 'FALSE') return { lastKnown: 'TRUE', alert: true, why: 'changed to true' };
  return rule.trigger === 'when_true'
    ? { lastKnown: 'TRUE', alert: true, why: 'true on first check' }
    : { lastKnown: 'TRUE', alert: false, why: 'already true when the watch started — baseline only' };
}

export function verdictFor(rule: Rule, lastKnown: Known, obs: Observation): { verdict: Verdict; ev: Eval; why: string } {
  const ev = evalRule(rule, obs);
  const st = step(rule, lastKnown, ev);
  return { verdict: st.alert ? 'ALERT' : 'SILENT', ev, why: st.why };
}
