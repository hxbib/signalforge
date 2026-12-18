// MARKET stage — "one product, lowest price (if available) across a litany of storefronts".
// Discovery is cheap; trust is not. Every extra storefront must pass three gates before it can ever fire an alert:
//   1. SAME ITEM   — Decision-1 (calibrated, with photos): same brand/model/edition/colorway/width, not a look-alike
//   2. SELLER TRUST — Decision-1 rubric: "cheapest" from an unverified seller is shown, never silently watched
//   3. VARIANT PROOF — Hydrogen maps the shopper's wanted variant onto THIS store's labels; the same scenario battery
//                      + oracle + evaluator must agree, exactly like the anchor rule
import { TH } from './config.ts';
import { norm } from './evaluate.ts';
import type { CallMeta, Part } from './gemini.ts';
import { fetchImage, key, type Clarification, type MarketListing, type Models, type TeachInput } from './pipeline.ts';
import { buildBattery } from './scenarios.ts';
import * as shop from './shop.ts';
import type { HumanAnswers, Intent, Offer, OracleAnswer, ProductMatrix, Rule, Target } from './types.ts';
import { crossCheck, repairFeedback } from './verify.ts';

// tooGood: a listing this far under the store the shopper showed, with no ratings at all, is never auto-trusted — whatever the model says.
export const MARKET = { maxListings: 16, maxMapped: 6, sameP: 0.8, trustMin: 1.0, thumbs: 8, focus: 8, tooGood: 0.25 } as const;
const GENERIC = new Set(['store', 'shop', 'official', 'officiel', 'outlet', 'outlets', 'online', 'company']);
/** does the storefront's web address contain a distinctive word of the store's name? ("Start Fitness" -> startfitness.co.uk) */
export const nameInHost = (seller: string, url: string | null): boolean => {
  let host = '';
  try { host = new URL(url ?? '').host.toLowerCase().replace(/[^a-z0-9]/g, ''); } catch { return true; } // no address to compare: no opinion
  const words = norm(seller).split(/[^a-z0-9]+/).filter((w) => w.length >= 4 && !GENERIC.has(w));
  return words.length === 0 || words.some((w) => host.includes(w));
};
const median = (xs: number[]) => { const s = [...xs].sort((a, b) => a - b); return s.length ? (s.length % 2 ? s[(s.length - 1) / 2] : (s[s.length / 2 - 1] + s[s.length / 2]) / 2) : 0; };

export async function runMarket(a: {
  input: TeachInput; intent: Intent; clarifications: Clarification[]; humanAnswers: HumanAnswers;
  anchor: ProductMatrix; anchorRule: Rule; anchorProof: { agree: number; total: number };
  cap: { amount: number } | null; hints: string[]; ctx: shop.ShopCtx; models: Models; policy?: 'ask' | 'conservative';
}): Promise<{ offers: Offer[]; targets: Target[]; calls: CallMeta[] }> {
  const calls: CallMeta[] = [];
  const anchorKey = `${a.anchor.product_id}@${a.anchor.seller.domain}`;
  const anchorOffer: Offer = { key: anchorKey, product_id: a.anchor.product_id, title: a.anchor.title, seller: a.anchor.seller.name, seller_domain: a.anchor.seller.domain, price: { amount: a.anchor.base_price, currency: a.anchor.currency }, available: null, image: a.anchor.image, url: a.anchor.url, same: { p: 1, confidence: 1 }, trust: null, discount_vs_median: null, tier: 'trusted', status: 'included', reason: 'the listing you showed', targets: a.anchorRule.targets, proof: a.anchorProof };

  // 1. discover: similar-to-anchor ∪ title search ∪ whichever seller Shop features for the same universal product
  const found = await shop.searchSimilar(a.anchor.product_id, a.anchor.title, a.ctx);
  const featured = await shop.getProduct(a.anchor.product_id, null, a.ctx).then((p) => shop.toCandidate(p, 'similar')).catch(() => null);
  const seen = new Set([anchorKey]);
  const cands = [featured, ...found].filter((c): c is NonNullable<typeof c> => {
    if (!c || !c.price || !c.seller_domain) return false;
    const k = `${c.product_id}@${c.seller_domain}`;
    if (seen.has(k)) return false;
    seen.add(k);
    return norm(c.price.currency) === norm(a.anchor.currency) && (c.condition.length === 0 || c.condition.includes('new'));
  }).slice(0, MARKET.maxListings);
  if (!cands.length) return { offers: [anchorOffer], targets: [], calls };

  const med = median([a.anchor.base_price, ...cands.map((c) => c.price!.amount)]);
  const listings: MarketListing[] = cands.map((c) => ({ key: `${c.product_id}@${c.seller_domain}`, cand: c, discount: med ? (med - c.price!.amount) / med : null, n: cands.length + 1 }));

  // 2+3. ONE Decision-1 pass: same item? + seller trust, with photos
  const thumbs: Part[] = [];
  const [anchorImg, ...imgs] = await Promise.all([a.anchor.image ? fetchImage(a.anchor.image, 256) : null, ...cands.slice(0, MARKET.thumbs).map((c) => (c.image ? fetchImage(c.image, 256) : null))]);
  if (anchorImg) thumbs.push({ type: 'text', text: 'Catalog photo of the ANCHOR:' }, { type: 'image', data: anchorImg.b64, mime_type: anchorImg.mime });
  imgs.forEach((m, i) => { if (m) thumbs.push({ type: 'text', text: `Catalog photo of listing ${key(i)}:` }, { type: 'image', data: m.b64, mime_type: m.mime }); });
  const judged = await a.models.market(a.input, a.intent, a.anchor, listings, thumbs);
  calls.push(judged.meta);

  const offers: Offer[] = listings.map((l) => {
    const j = judged.answers[l.key];
    const same = j?.same ?? null;
    const trust = j?.trust ?? null;
    const vsAnchor = a.anchor.base_price ? (a.anchor.base_price - l.cand.price!.amount) / a.anchor.base_price : 0;
    // code-level guards, independent of the model's opinion: no ratings AND (far under the shown store OR name/address mismatch)
    const tooGood = vsAnchor >= MARKET.tooGood && !l.cand.rating;
    const mismatch = !l.cand.rating && !nameInHost(l.cand.seller, l.cand.url);
    const guard = tooGood || mismatch;
    const tier: Offer['tier'] = !guard && trust && trust.score >= MARKET.trustMin ? 'trusted' : 'unverified';
    let reason: string | null = null;
    if (!same || same.p < MARKET.sameP || same.confidence < TH.oracleConfident) reason = `not confirmed as the same item (p=${(same?.p ?? 0).toFixed(2)})`;
    else if (tier === 'unverified' && !a.input.includeUnverified) reason = tooGood ? `unverified seller — ${Math.round(vsAnchor * 100)}% under the store you showed, no ratings; shown, not watched` : mismatch ? 'unverified seller — store name does not match its web address, no ratings; shown, not watched' : 'unverified seller — shown, not watched';
    return { key: l.key, product_id: l.cand.product_id, title: l.cand.title, seller: l.cand.seller, seller_domain: l.cand.seller_domain, price: l.cand.price, available: l.cand.available, image: l.cand.image, url: l.cand.url, same, trust, discount_vs_median: l.discount, tier, status: reason ? 'excluded' : 'included', reason, targets: [], proof: null };
  });

  // 4. map + prove the wanted variant on each surviving storefront, in parallel (Gemini 4 Hydrogen workers)
  const survivors = offers.filter((o) => o.status === 'included').sort((x, y) => x.price!.amount - y.price!.amount);
  survivors.slice(MARKET.maxMapped).forEach((o) => { o.status = 'excluded'; o.reason = `beyond the ${MARKET.maxMapped} cheapest verified storefronts`; });
  await Promise.all(survivors.slice(0, MARKET.maxMapped).map(async (o) => {
    try {
      const m = await shop.fetchMatrix(o.product_id, a.ctx, o.seller_domain);
      const product = { title: m.title, seller: m.seller.name, currency: m.currency, base_price: m.base_price, options: m.options };
      const anchor_rule = { explanation: a.anchorRule.explanation, selections_on_the_anchor_store: a.anchorRule.targets.filter((t) => t.seller_domain === a.anchor.seller.domain || !t.seller_domain).map((t) => t.selection), note: 'This is another storefront selling the same item. Its option names and labels may differ. Select the variants that mean the same thing.' };
      let feedback: unknown;
      for (let round = 0; round < 3; round++) {
        const c = await a.models.compile({ intent: a.intent, clarifications: a.clarifications, product, anchor_rule, feedback }, 'worker');
        calls.push(c.meta);
        if (c.draft.status !== 'OK') { o.status = 'excluded'; o.reason = `wanted variant not offered here: ${c.draft.explanation}`.slice(0, 160); return; }
        const errs = shop.validateSelections(m, c.draft.target_selections);
        if (errs.length || !c.draft.target_selections.length) { feedback = { validation_errors: errs.length ? errs : ['target_selections is empty'] }; continue; }
        const bound = await shop.bindTargets(m.product_id, c.draft.target_selections, a.ctx, o.seller_domain);
        if (!bound.targets.length) { o.status = 'excluded'; o.reason = 'wanted variant does not exist at this store'; return; }
        const rule: Rule = { ...a.anchorRule, product_id: m.product_id, product_title: m.title, seller: m.seller.name, targets: bound.targets };
        const battery = buildBattery(m, a.cap, [...a.hints, ...bound.targets.flatMap((t) => t.selection.map((s) => s.label))], { group: o.key, max: MARKET.focus });
        const or = await a.models.oracle(a.input, a.intent, a.clarifications, m, battery);
        calls.push(or.meta);
        const answers: Record<string, OracleAnswer> = or.answers;
        const v = crossCheck(rule, battery, answers, a.humanAnswers, a.policy ?? 'ask');
        o.proof = { agree: v.agree, total: v.total };
        if (v.counterexamples.length === 0) { o.targets = bound.targets; o.price = { amount: m.base_price, currency: m.currency }; return; }
        feedback = { previous_rule: c.draft, counterexamples: repairFeedback(v) };
      }
      o.status = 'excluded'; o.reason = 'variant mapping could not be proven on this store';
    } catch (e: any) {
      o.status = 'excluded'; o.reason = `lookup failed: ${e?.code ?? e?.message ?? e}`.slice(0, 120);
    }
  }));

  const rank = (o: Offer) => (o.status === 'included' ? 0 : 1);
  const all = [anchorOffer, ...offers].sort((x, y) => rank(x) - rank(y) || (x.price?.amount ?? 1e12) - (y.price?.amount ?? 1e12));
  return { offers: all, targets: offers.filter((o) => o.status === 'included').flatMap((o) => o.targets), calls };
}
