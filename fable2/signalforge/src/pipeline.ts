// Teach -> Ground -> Compile -> Prove. One linear async function; "pauses" are awaited Human promises.
// Models are injected so tests/eval can drive the same code path; the product always uses `geminiModels`.
import { AUTO, MODELS, SHOP, TH, THINKING } from './config.ts';
import { norm } from './evaluate.ts';
import { decide, interactJSON, type CallMeta, type Part } from './gemini.ts';
import { COMPILE_SYSTEM, GATE_INSTRUCTIONS, GROUND_INSTRUCTIONS, GROUND_OTHER, INTENT_SCHEMA, ORACLE_FALSE, ORACLE_TRUE, PERCEIVE_SYSTEM, RULE_SCHEMA, SAME_ITEM, TRUST_LEVELS, oracleInstructions } from './prompts.ts';
import { buildBattery, ruleScenarios } from './scenarios.ts';
import * as shop from './shop.ts';
import { Intent, RuleDraft, type Ask, type Assumption, type Candidate, type HumanAnswers, type Offer, type OracleAnswer, type ProductMatrix, type Rule, type Scenario, type Verification } from './types.ts';
import { runMarket } from './market.ts';
import { crossCheck, repairFeedback } from './verify.ts';

export type Media = { b64: string; mime: string };
export type TeachInput = {
  image?: Media | null; audio?: Media | null; text?: string | null; url?: string | null; ctx?: shop.ShopCtx;
  market?: boolean; includeUnverified?: boolean;
  autopilot?: boolean; // default AUTO.enabled: finish without questions whenever it is safe; show assumptions instead
  profile?: { question: string; answer: string }[]; // earlier answers by this shopper (their size etc.) so nothing is asked twice
  /** re-run from an earlier outcome after the shopper tapped an assumption or another candidate: skips perceive (and ground) */
  resume?: { intent: Intent; chosen?: { product_id: string; seller_domain: string | null } | null; candidates?: Candidate[]; clarifications?: Clarification[]; humanAnswers?: HumanAnswers };
};
export type Clarification = { question: string; answer: string };
export type StageName = 'perceive' | 'ground' | 'compile' | 'prove' | 'market';
export type PipelineEvent =
  | { type: 'stage'; stage: StageName; status: 'start' | 'done'; model?: string; ms?: number; data?: unknown }
  | { type: 'need'; need: 'pick' | 'clarify' | 'cases'; data: unknown }
  | { type: 'repair'; round: number; by: string; counterexamples: unknown[] }
  | { type: 'final'; status: Outcome['status']; message?: string; data?: unknown }
  | { type: 'armed'; watch: unknown; alert: unknown; say: string }; // emitted by the server after autopilot arms the watch

export interface Human {
  pickProduct(cands: Candidate[], probs: Record<string, number>, suggested: string | null): Promise<string | null>;
  clarify(question: string): Promise<string | null>;
  answerCases(asks: Ask[]): Promise<Record<string, 'ALERT' | 'SILENT'> | null>; // keyed by Ask.id ("boundary" or a scenario id)
}
export interface Models {
  perceive(input: TeachInput): Promise<{ intent: Intent; meta: CallMeta }>;
  ground(input: TeachInput, intent: Intent, cands: Candidate[], thumbs: Part[]): Promise<{ choice: string | null; confidence: number; probs: Record<string, number>; isWatch: number | null; meta: CallMeta }>;
  /** tier 'deep' = Gemini 4 Carbon (anchor rule + repairs); 'worker' = Gemini 4 Hydrogen (parallel per-storefront label mapping) */
  compile(payload: { intent: Intent; clarifications: Clarification[]; product: unknown; feedback?: unknown; anchor_rule?: unknown }, tier?: 'deep' | 'worker'): Promise<{ draft: RuleDraft; meta: CallMeta }>;
  /** one Decision-1 pass over every other storefront listing: same exact item? how trustworthy is the seller? */
  market(input: TeachInput, intent: Intent, anchor: ProductMatrix, listings: MarketListing[], thumbs: Part[]): Promise<{ answers: Record<string, { same: { p: number; confidence: number }; trust: { score: number; confidence: number } }>; meta: CallMeta }>;
  oracle(input: TeachInput, intent: Intent, clarifications: Clarification[], matrix: ProductMatrix, scenarios: Scenario[]): Promise<{ answers: Record<string, OracleAnswer>; meta: CallMeta }>;
}
export type MarketListing = { key: string; cand: Candidate; discount: number | null; n: number };
export type Outcome = {
  offers?: Offer[];
  status: 'proven' | 'unproven' | 'not_offered' | 'rejected' | 'no_candidates' | 'abandoned' | 'error';
  message?: string;
  intent?: Intent; candidates?: Candidate[]; chosen?: string; groundConfidence?: number; matrix?: ProductMatrix;
  draft?: RuleDraft; rule?: Rule; scenarios?: Scenario[]; verification?: Verification;
  clarifications: Clarification[]; humanAnswers: HumanAnswers; repairs: number; questions_asked: number; calls: CallMeta[]; ms: number;
  autopilot: boolean; assumptions: Assumption[];
};

// ---------- helpers ----------
export const sniffMime = (b: Buffer): string =>
  b[0] === 0xff && b[1] === 0xd8 ? 'image/jpeg' : b.subarray(1, 4).toString('latin1') === 'PNG' ? 'image/png' : b.subarray(8, 12).toString('latin1') === 'WEBP' ? 'image/webp' : b.subarray(4, 8).toString('latin1') === 'ftyp' ? 'image/avif' : 'image/jpeg';
const withWidth = (url: string, w: number) => `${url}${url.includes('?') ? '&' : '?'}width=${w}`;
export async function fetchImage(url: string, width = 800, timeoutMs = 6000): Promise<Media | null> {
  try {
    const r = await fetch(withWidth(url, width), { signal: AbortSignal.timeout(timeoutMs) });
    if (!r.ok) return null;
    const buf = Buffer.from(await r.arrayBuffer());
    return { b64: buf.toString('base64'), mime: sniffMime(buf) };
  } catch { return null; }
}
const cleanUrl = (u: string) => { try { const x = new URL(u); return x.origin + x.pathname; } catch { return u; } };
export const key = (i: number) => `c${String(i + 1).padStart(2, '0')}`;
export const money = (m: { amount: number; currency: string } | null) => (m ? `${(m.amount / 100).toFixed(2)} ${m.currency}` : 'price unknown');
function mergeCandidates(byUrl: Candidate[], byPhoto: Candidate[], byText: Candidate[]): Candidate[] {
  const out = new Map<string, Candidate>();
  const add = (c?: Candidate) => { if (!c) return; const e = out.get(c.product_id); if (e) e.via = [...new Set([...e.via, ...c.via])]; else out.set(c.product_id, { ...c }); };
  byUrl.forEach(add);
  for (let i = 0; i < Math.max(byPhoto.length, byText.length); i++) { add(byPhoto[i]); add(byText[i]); }
  return [...out.values()];
}
export const requestText = (intent: Intent, clar: Clarification[]) =>
  [`SHOPPER SAID: "${intent.transcript}"`, `WHAT THEY SHOWED: ${intent.saw}`, intent.visible_text.length ? `TEXT READ FROM THE IMAGE: ${intent.visible_text.join(' | ')}` : '', ...clar.map((c) => `FOLLOW-UP — asked: "${c.question}" shopper answered: "${c.answer}"`)].filter(Boolean).join('\n');
const productText = (m: ProductMatrix) => `PRODUCT: ${m.title} — sold by ${m.seller.name}. Currency ${m.currency}. Options: ${m.options.map((o) => `${o.name}: [${o.values.map((v) => v.label).join(' | ')}]`).join('; ')}`;

// ---------- real model implementations (Gemini 4 Neon, Decision 1, Gemini 4 Carbon) ----------
export const geminiModels: Models = {
  async perceive(input) {
    const parts: Part[] = [];
    if (input.image) parts.push({ type: 'image', data: input.image.b64, mime_type: input.image.mime });
    if (input.audio) parts.push({ type: 'audio', data: input.audio.b64, mime_type: input.audio.mime });
    parts.push({ type: 'text', text: `Typed text from the shopper: ${input.text ? JSON.stringify(input.text) : '(none)'}\nProduct link given by the shopper: ${input.url ?? '(none)'}` });
    const r = await interactJSON({ model: MODELS.perceive, system: PERCEIVE_SYSTEM, input: parts, schema: INTENT_SCHEMA, zod: Intent, thinking: THINKING.perceive });
    return { intent: r.data, meta: r.meta };
  },
  async ground(input, intent, cands, thumbs) {
    const parts: Part[] = [];
    if (input.image) parts.push({ type: 'text', text: 'What the shopper showed:' }, { type: 'image', data: input.image.b64, mime_type: input.image.mime });
    parts.push({ type: 'text', text: requestText(intent, []) }, ...thumbs);
    const criteria: Record<string, string> = {};
    cands.forEach((c, i) => { criteria[key(i)] = `${c.title} — sold by ${c.seller} — ${money(c.price)} — ${c.options.map((o) => `${o.name}: ${o.values.slice(0, 8).join('/')}`).join('; ')}`.slice(0, 400); });
    criteria.other = GROUND_OTHER;
    const { answers, meta } = await decide(parts, { which_product: { type: 'choice', instructions: GROUND_INSTRUCTIONS, criteria }, is_watch: { type: 'noul', instructions: GATE_INSTRUCTIONS } });
    const a = answers.which_product as any;
    const probs: Record<string, number> = {};
    cands.forEach((c, i) => { probs[c.product_id] = a?.probabilities?.[key(i)] ?? 0; });
    const idx = a?.choice && a.choice !== 'other' ? Number(String(a.choice).slice(1)) - 1 : -1;
    return { choice: cands[idx]?.product_id ?? null, confidence: a?.confidence ?? 0, probs, isWatch: (answers.is_watch as any)?.noul ?? null, meta };
  },
  async compile(payload, tier = 'deep') {
    const r = await interactJSON({ model: tier === 'worker' ? MODELS.worker : MODELS.compile, system: COMPILE_SYSTEM, input: [{ type: 'text', text: JSON.stringify(payload) }], schema: RULE_SCHEMA, zod: RuleDraft, thinking: tier === 'worker' ? THINKING.worker : THINKING.compile });
    return { draft: r.data, meta: r.meta };
  },
  async market(input, intent, anchor, listings, thumbs) {
    const parts: Part[] = [{ type: 'text', text: `ANCHOR (the item the shopper chose): ${anchor.title} — sold by ${anchor.seller.name}.\n${requestText(intent, [])}` }, ...thumbs];
    const qs: Record<string, any> = {};
    listings.forEach((l, i) => {
      const c = l.cand;
      const pct = l.discount == null ? '' : ` It lists the item at ${money(c.price)}, ${Math.abs(Math.round(l.discount * 100))}% ${l.discount >= 0 ? 'below' : 'above'} the median of ${l.n} similar listings.`;
      qs[`same_${key(i)}`] = { type: 'noul', instructions: `${SAME_ITEM} Listing ${key(i)}: ${c.title} — sold by ${c.seller} — ${money(c.price)} — ${c.options.map((o) => `${o.name}: ${o.values.slice(0, 6).join('/')}`).join('; ')}`.slice(0, 900) };
      qs[`trust_${key(i)}`] = { type: 'score', instructions: `How trustworthy is this seller as a place to buy this item? Seller: "${c.seller}" (storefront ${c.url ? new URL(c.url).host : c.seller_domain}).${pct} Ratings for this item at this seller: ${c.rating ? `${c.rating.value} from ${c.rating.count} reviews` : 'none'}.`, criteria: TRUST_LEVELS };
    });
    const { answers, meta } = await decide(parts, qs);
    const out: Record<string, { same: { p: number; confidence: number }; trust: { score: number; confidence: number } }> = {};
    listings.forEach((l, i) => {
      const s = answers[`same_${key(i)}`] as any;
      const t = answers[`trust_${key(i)}`] as any;
      out[l.key] = { same: { p: s?.noul ?? 0, confidence: s?.confidence ?? 0 }, trust: { score: t?.score ?? 0, confidence: t?.confidence ?? 0 } };
    });
    return { answers: out, meta };
  },
  async oracle(input, intent, clarifications, matrix, scenarios) {
    const parts: Part[] = [];
    if (input.image) parts.push({ type: 'image', data: input.image.b64, mime_type: input.image.mime });
    parts.push({ type: 'text', text: `${requestText(intent, clarifications)}\n${productText(matrix)}\nEach question describes one hypothetical situation for this product.` });
    const t0 = Date.now();
    const answers: Record<string, OracleAnswer> = {};
    const chunks: Scenario[][] = [];
    for (let i = 0; i < scenarios.length; i += 250) chunks.push(scenarios.slice(i, i + 250));
    let usage: unknown;
    await Promise.all(chunks.map(async (chunk) => {
      const qs: Record<string, any> = {};
      chunk.forEach((s, i) => { qs[`s${String(i).padStart(3, '0')}`] = { type: 'noul', instructions: oracleInstructions(s.description), criteria: { true_description: ORACLE_TRUE, false_description: ORACLE_FALSE } }; });
      const r = await decide(parts, qs);
      usage = r.meta.usage;
      chunk.forEach((s, i) => { const a = r.answers[`s${String(i).padStart(3, '0')}`] as any; if (a) answers[s.id] = { p: a.noul, confidence: a.confidence }; });
    }));
    return { answers, meta: { model: MODELS.decision, ms: Date.now() - t0, usage } };
  },
};

// ---------- the pipeline ----------
export async function runPipeline(input: TeachInput, human: Human, emit: (e: PipelineEvent) => void = () => {}, models: Models = geminiModels): Promise<Outcome> {
  const t0 = Date.now();
  const ctx = input.ctx ?? SHOP.ctx;
  const auto = input.autopilot ?? AUTO.enabled;
  const policy = auto ? 'conservative' : 'ask';
  const out: Outcome = { status: 'error', clarifications: [...(input.resume?.clarifications ?? [])], humanAnswers: { cases: { ...(input.resume?.humanAnswers?.cases ?? {}) }, boundaryInclusive: input.resume?.humanAnswers?.boundaryInclusive }, repairs: 0, questions_asked: 0, calls: [], ms: 0, autopilot: auto, assumptions: [] };
  let productAssumption: Assumption[] = [];
  const done = (status: Outcome['status'], message?: string): Outcome => {
    out.status = status; out.message = message; out.ms = Date.now() - t0;
    emit({ type: 'final', status, message, data: { rule: out.rule, verification: out.verification && { agree: out.verification.agree, total: out.verification.total, contract_hash: out.verification.contract_hash }, assumptions: out.assumptions, autopilot: auto, questions_asked: out.questions_asked, repairs: out.repairs, ms: out.ms } });
    return out;
  };
  try {
    // 1. PERCEIVE — Gemini 4 Neon sees the image and hears the audio
    emit({ type: 'stage', stage: 'perceive', status: 'start', model: MODELS.perceive });
    const p = input.resume?.intent ? { intent: input.resume.intent, meta: { model: 'resumed', ms: 0 } as CallMeta } : await models.perceive(input);
    if (!input.resume?.intent) out.calls.push(p.meta);
    out.intent = p.intent;
    const intent = p.intent;
    emit({ type: 'stage', stage: 'perceive', status: 'done', model: p.meta.model, ms: p.meta.ms, data: intent });
    if (!intent.is_watch_request) return done('rejected', 'This does not look like a request to watch a product.');

    // 2. GROUND — Shop catalog (link ∪ photo ∪ text) then a calibrated Decision-1 choice
    emit({ type: 'stage', stage: 'ground', status: 'start', model: MODELS.decision });
    const tg = Date.now();
    let cands: Candidate[] = input.resume?.candidates ?? [];
    let chosen: string | null = null;
    let probs: Record<string, number> = {};
    let conf = 0;
    let pinned: string | null = null;
    if (input.resume?.chosen) {
      chosen = input.resume.chosen.product_id; pinned = input.resume.chosen.seller_domain; conf = 1; probs = { [chosen]: 1 };
    } else {
      const url = input.url ?? intent.product_url;
      const [byUrl, byPhoto, byText] = await Promise.all([
        url ? shop.lookup([cleanUrl(url)], ctx).then((r) => r.products.map((x) => shop.toCandidate(x, 'url'))).catch(() => [] as Candidate[]) : Promise.resolve([] as Candidate[]),
        input.image ? shop.searchPhoto(input.image.b64, input.image.mime, ctx).catch(() => [] as Candidate[]) : Promise.resolve([] as Candidate[]),
        intent.search_query ? shop.searchText(intent.search_query, ctx).catch(() => [] as Candidate[]) : Promise.resolve([] as Candidate[]),
      ]);
      cands = mergeCandidates(byUrl, byPhoto, byText).slice(0, TH.maxCandidates);
      out.candidates = cands;
      if (!cands.length) return done('no_candidates', 'I could not find this product in the Shop catalog. Paste a product link or try another photo.');
      if (byUrl.length === 1) { chosen = byUrl[0].product_id; conf = 1; probs = { [chosen]: 1 }; }
      else {
        const thumbs: Part[] = [];
        const imgs = await Promise.all(cands.slice(0, TH.thumbs).map((c) => (c.image ? fetchImage(c.image, 256) : null)));
        imgs.forEach((m, i) => { if (m) thumbs.push({ type: 'text', text: `Catalog photo of candidate ${key(i)}:` }, { type: 'image', data: m.b64, mime_type: m.mime }); });
        const g = await models.ground(input, intent, cands, thumbs);
        out.calls.push(g.meta); chosen = g.choice; conf = g.confidence; probs = g.probs;
      }
      // Decision-1's calibrated confidence is the autonomy gate: sure -> go; leaning -> go and say so; cannot tell -> ask.
      const top = chosen ? probs[chosen] ?? 0 : 0;
      if (chosen && conf >= TH.groundConfident) { /* confident: proceed silently */ }
      else if (auto && chosen && top >= AUTO.groundProceed) {
        const c = cands.find((x) => x.product_id === chosen);
        productAssumption = [{ id: 'product', kind: 'product', text: `Assumed you mean “${c?.title}” from ${c?.seller} (${Math.round(top * 100)}% sure). Tap another to switch.` }];
      } else {
        emit({ type: 'need', need: 'pick', data: { candidates: cands, probs, suggested: chosen, confidence: conf } });
        out.questions_asked++;
        chosen = await human.pickProduct(cands, probs, chosen);
        if (!chosen) return done('abandoned', 'No product was chosen.');
      }
      pinned = cands.find((c) => c.product_id === chosen)?.seller_domain || null;
    }
    out.candidates = cands; out.chosen = chosen; out.groundConfidence = conf;
    // a universal product id can be sold by many storefronts: pin the seller the shopper actually showed
    const matrix = await shop.fetchMatrix(chosen, ctx, pinned).catch(() => shop.fetchMatrix(chosen!, ctx));
    out.matrix = matrix;
    emit({ type: 'stage', stage: 'ground', status: 'done', model: MODELS.decision, ms: Date.now() - tg, data: { candidates: cands, probs, chosen, confidence: conf, matrix } });

    // 3+4. COMPILE (Gemini 4 Carbon) and PROVE (evaluator x Decision-1 oracle x human), counterexample-guided
    const productForModel = { title: matrix.title, seller: matrix.seller.name, currency: matrix.currency, base_price: matrix.base_price, options: matrix.options };
    const oracleCache = new Map<string, OracleAnswer>(); // keyed by request-state + scenario description
    let feedback: unknown;
    let validationRetries = 0;
    let askRounds = 0;
    for (let iter = 0; iter < 10; iter++) {
      emit({ type: 'stage', stage: 'compile', status: 'start', model: MODELS.compile });
      const c = await models.compile({ intent, clarifications: out.clarifications, product: productForModel, feedback, ...(input.profile?.length ? { known_preferences: input.profile } : {}) } as any);
      out.calls.push(c.meta);
      let draft = c.draft;
      out.draft = draft;
      if (draft.status === 'NEEDS_CLARIFICATION') {
        if (out.clarifications.length >= 2) return done('unproven', `Still ambiguous after two questions: ${draft.question ?? draft.explanation}`);
        const question = draft.question ?? 'Which variant do you want?';
        emit({ type: 'need', need: 'clarify', data: { question, options: matrix.options } });
        out.questions_asked++;
        const answer = await human.clarify(question);
        if (!answer) return done('abandoned', 'No answer to the clarifying question.');
        out.clarifications.push({ question, answer });
        feedback = undefined;
        continue;
      }
      if (draft.status === 'NOT_OFFERED') return done('not_offered', draft.explanation);
      const errs = [
        ...shop.validateSelections(matrix, draft.target_selections),
        ...(draft.target_selections.length === 0 ? ['target_selections is empty'] : []),
        ...(draft.target_selections.length > TH.maxTargets ? [`more than ${TH.maxTargets} selections`] : []),
        ...(draft.price && norm(draft.price.currency) !== norm(matrix.currency) ? [`price.currency must be ${matrix.currency}`] : []),
      ];
      if (errs.length) {
        if (validationRetries++ >= 2) return done('unproven', `The compiler could not produce valid labels: ${errs[0]}`);
        feedback = { validation_errors: errs };
        continue;
      }
      const bound = await shop.bindTargets(matrix.product_id, draft.target_selections, ctx, matrix.seller.domain || null);
      if (!bound.targets.length) return done('not_offered', bound.problems.join('; ') || 'No such variant exists.');
      let rule: Rule = { version: 1, product_id: matrix.product_id, product_title: matrix.title, seller: matrix.seller.name, targets: bound.targets, require_available: draft.require_available, price: draft.price, trigger: draft.trigger, explanation: draft.explanation };
      out.rule = rule;
      emit({ type: 'stage', stage: 'compile', status: 'done', model: c.meta.model, ms: c.meta.ms, data: { draft, rule, problems: bound.problems } });

      emit({ type: 'stage', stage: 'prove', status: 'start', model: MODELS.decision });
      const tp = Date.now();
      const cap = intent.price_cap ? { amount: intent.price_cap.amount_minor } : draft.price ? { amount: draft.price.amount } : null;
      const hints = [...intent.wanted_options.flatMap((w) => w.values), ...out.clarifications.map((x) => x.answer), ...rule.targets.flatMap((t) => t.selection.map((o) => o.label))];
      const scenarios = [...buildBattery(matrix, cap, hints), ...ruleScenarios(rule, matrix)];
      out.scenarios = scenarios;
      const ck = (s: Scenario) => `${out.clarifications.length}|${s.description}`;
      const missing = scenarios.filter((s) => s.oracle && !oracleCache.has(ck(s)));
      if (missing.length) {
        const o = await models.oracle(input, intent, out.clarifications, matrix, missing);
        out.calls.push(o.meta);
        for (const s of missing) if (o.answers[s.id]) oracleCache.set(ck(s), o.answers[s.id]);
      }
      const answers: Record<string, OracleAnswer> = {};
      for (const s of scenarios) { const a = oracleCache.get(ck(s)); if (a) answers[s.id] = a; }
      let v = crossCheck(rule, scenarios, answers, out.humanAnswers, policy);

      if (v.asks.length && askRounds < 2) {
        askRounds++;
        emit({ type: 'need', need: 'cases', data: { asks: v.asks, verification: v } });
        out.questions_asked += v.asks.length;
        const got = await human.answerCases(v.asks);
        if (!got) return done('abandoned', 'No answer to the verification questions.');
        for (const [id, verdict] of Object.entries(got)) {
          if (id === 'boundary') out.humanAnswers.boundaryInclusive = verdict === 'ALERT';
          else out.humanAnswers.cases[id] = verdict;
        }
        v = crossCheck(rule, scenarios, answers, out.humanAnswers, policy);
      }
      // exact, deterministic patch when the only disagreement is the price boundary
      if (v.counterexamples.length && rule.price && v.counterexamples.every((x) => x.kind === 'IN_AT_CAP')) {
        const op = rule.price.op === 'lt' ? 'lte' : 'lt';
        const patched: Rule = { ...rule, price: { ...rule.price, op } };
        const v2 = crossCheck(patched, scenarios, answers, out.humanAnswers, policy);
        if (v2.counterexamples.length === 0) {
          emit({ type: 'repair', round: out.repairs + 1, by: 'boundary-patch', counterexamples: repairFeedback(v) });
          out.repairs++; rule = patched; out.rule = rule; out.draft = draft = { ...draft, price: patched.price }; v = v2;
        }
      }
      out.verification = v;
      out.assumptions = [...productAssumption, ...(draft.assumed ?? []).map((text, i): Assumption => ({ id: `option:${i}`, kind: 'option', text })), ...v.assumptions];
      emit({ type: 'stage', stage: 'prove', status: 'done', model: MODELS.decision, ms: Date.now() - tp, data: { rule, verification: v } });
      if (v.counterexamples.length && out.repairs < TH.maxRepairs) {
        out.repairs++;
        feedback = { previous_rule: draft, counterexamples: repairFeedback(v) };
        emit({ type: 'repair', round: out.repairs, by: MODELS.compile, counterexamples: repairFeedback(v) });
        continue;
      }
      // 5. MARKET — the same item across a litany of storefronts: lowest trusted price, every offer proven the same way
      if (v.proven && input.market !== false) {
        emit({ type: 'stage', stage: 'market', status: 'start', model: MODELS.decision });
        const tm = Date.now();
        try {
          const m = await runMarket({ input, intent, clarifications: out.clarifications, humanAnswers: out.humanAnswers, anchor: matrix, anchorRule: rule, anchorProof: { agree: v.agree, total: v.total }, cap, hints, ctx, models, policy });
          out.calls.push(...m.calls); out.offers = m.offers;
          rule = { ...rule, targets: [...rule.targets, ...m.targets] };
          out.rule = rule;
          emit({ type: 'stage', stage: 'market', status: 'done', model: MODELS.decision, ms: Date.now() - tm, data: { offers: m.offers, rule } });
        } catch (e: any) {
          emit({ type: 'stage', stage: 'market', status: 'done', ms: Date.now() - tm, data: { offers: [], rule, error: e?.message ?? String(e) } });
        }
      }
      return done(v.proven ? 'proven' : 'unproven', v.proven ? undefined : `${v.counterexamples.length} scenario(s) still disagree after ${out.repairs} repair(s).`);
    }
    return done('unproven', 'Did not converge.');
  } catch (e: any) {
    return done('error', e?.message ?? String(e));
  }
}
