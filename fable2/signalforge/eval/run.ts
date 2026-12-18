// Runs the SAME held-out tasks through (B0) one Gemini 4 Neon call and (S) the full SignalForge pipeline, then scores both
// with the deterministic scorer. Usage: npm run eval:run -- --label v1 [--limit 20] [--systems baseline,signalforge,signalforge_ask] [--conc 6]
import { cpSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { z } from 'zod';
import { MODELS, THINKING } from '../src/config.ts';
import { verdictFor } from '../src/evaluate.ts';
import { interactJSON, type Part } from '../src/gemini.ts';
import { COMPILE_SYSTEM, RULE_SCHEMA } from '../src/prompts.ts';
import { runPipeline, type Human } from '../src/pipeline.ts';
import * as shop from '../src/shop.ts';
import { RuleDraft, type ProductMatrix, type Rule } from '../src/types.ts';
import { goldRule, scoreTask, summarize, type SystemOutput, type Task, type TaskScore } from './score.ts';

const arg = (k: string, d: string) => { const i = process.argv.indexOf(`--${k}`); return i > 0 ? process.argv[i + 1] : d; };
const LABEL = arg('label', 'run');
const SYSTEMS = arg('systems', 'baseline,signalforge').split(',');
const CONC = Number(arg('conc', '6'));
const file = JSON.parse(readFileSync('eval/tasks/tasks.json', 'utf8'));
const tasks: Task[] = file.tasks.slice(0, Number(arg('limit', '100000')));
const media = (t: Task) => (t.image_path ? { b64: readFileSync(t.image_path).toString('base64'), mime: t.image_path.endsWith('png') ? 'image/png' : t.image_path.endsWith('webp') ? 'image/webp' : 'image/jpeg' } : null);

// ---------- S: full pipeline; a simulated shopper answers its questions from the hidden gold target ----------
async function signalforge(t: Task, autopilot = true): Promise<SystemOutput> {
  const gold = goldRule(t);
  const human: Human = {
    pickProduct: async () => t.gold.product_id,
    clarify: async () => t.clarification_answer ?? `${t.gold.target_selections[0].map((o) => `${o.name}: ${o.label}`).join(', ')}${t.gold.price ? `, ${t.gold.price.op === 'lt' ? 'under' : 'at most'} $${(t.gold.price.amount / 100).toFixed(2)}` : ''}`,
    answerCases: async (asks) => Object.fromEntries(asks.map((a) => [a.id, a.id === 'boundary' ? (t.gold.price?.op === 'lte' ? 'ALERT' : 'SILENT') : a.world ? verdictFor(gold, a.world.lastKnown, { ...a.world.obs, ...(a.world.obs.ok ? { variants: a.world.obs.variants.map((v) => ({ ...v, variant_id: `sim:${v.variant_id}` })) } : {}) } as any).verdict : 'SILENT'])),
  };
  const o = await runPipeline({ image: media(t), text: t.utterance, url: t.suite === 'link' ? t.url : null, market: false, autopilot, profile: [] }, human);
  const status: SystemOutput['status'] = o.status === 'proven' ? 'RULE' : o.status === 'not_offered' ? 'NOT_OFFERED' : o.status === 'error' ? 'ERROR' : 'ASK';
  return { status, product_id: o.chosen ?? null, rule: o.rule ?? null, questions: o.questions_asked, ms: o.ms, calls: o.calls.length, note: o.message };
}

// ---------- B0: one model call, same inputs, same catalog data, same output contract; no grounding decision, no proof, no repair ----------
const BASELINE_SYSTEM = `${COMPILE_SYSTEM}

In this task there is no pre-extracted "intent": you get the shopper's photo and their raw words. Instead of "product" the input has "candidates", a list of catalog products. Set "product_index" to the index of the product the shopper showed and compile the rule against that candidate's options.`;
const BASE_SCHEMA = { ...RULE_SCHEMA, properties: { ...RULE_SCHEMA.properties, product_index: { type: 'integer' } }, required: [...RULE_SCHEMA.required, 'product_index'] };
const BaseOut = RuleDraft.extend({ product_index: z.number().int() });
async function baseline(t: Task): Promise<SystemOutput> {
  const t0 = Date.now();
  try {
    const img = media(t);
    let mats: ProductMatrix[];
    if (t.suite === 'link' && t.url) {
      const { products } = await shop.lookup([t.url]);
      const c = products[0] ? shop.toCandidate(products[0], 'url') : null;
      mats = c ? [await shop.fetchMatrix(c.product_id, undefined, c.seller_domain)] : [];
    } else {
      const cands = img ? await shop.searchPhoto(img.b64, img.mime, undefined, 8).catch(() => []) : [];
      mats = cands.map((c) => ({ product_id: c.product_id, title: c.title, seller: { name: c.seller, domain: c.seller_domain }, currency: c.price?.currency ?? 'USD', base_price: c.price?.amount ?? 0, image: c.image, url: c.url, options: c.options.map((o) => ({ name: o.name, values: o.values.map((label) => ({ label, available: null, exists: null })) })) }));
    }
    if (!mats.length) return { status: 'ASK', questions: 0, ms: Date.now() - t0, calls: 0, note: 'no candidates' };
    const parts: Part[] = [];
    if (img) parts.push({ type: 'image', data: img.b64, mime_type: img.mime });
    parts.push({ type: 'text', text: JSON.stringify({ shopper_said: t.utterance, candidates: mats.map((m, i) => ({ index: i, title: m.title, seller: m.seller.name, currency: m.currency, base_price: m.base_price, options: m.options })) }) });
    const r = await interactJSON({ model: MODELS.perceive, system: BASELINE_SYSTEM, input: parts, schema: BASE_SCHEMA, zod: BaseOut, thinking: THINKING.perceive });
    const d = r.data;
    const ms = Date.now() - t0;
    if (d.status === 'NOT_OFFERED') return { status: 'NOT_OFFERED', questions: 0, ms, calls: 1 };
    if (d.status === 'NEEDS_CLARIFICATION') return { status: 'ASK', questions: 1, ms, calls: 1 };
    const m = mats[d.product_index];
    if (!m || shop.validateSelections(m, d.target_selections).length || !d.target_selections.length) return { status: 'ERROR', questions: 0, ms, calls: 1, note: 'invalid_labels' };
    const rule: Rule = { version: 1, product_id: m.product_id, product_title: m.title, seller: m.seller.name, targets: d.target_selections.map((selection) => ({ variant_id: null, selection, product_id: m.product_id })), require_available: d.require_available, price: d.price, trigger: d.trigger, explanation: d.explanation };
    return { status: 'RULE', product_id: m.product_id, rule, questions: 0, ms, calls: 1 };
  } catch (e: any) { return { status: 'ERROR', questions: 0, ms: Date.now() - t0, calls: 1, note: String(e?.message ?? e).slice(0, 120) }; }
}

// signalforge = AUTOPILOT (asks only when it truly cannot proceed); signalforge_ask = interactive (asks about every uncertain case)
const impl: Record<string, (t: Task) => Promise<SystemOutput>> = { baseline, signalforge: (t) => signalforge(t, true), signalforge_ask: (t) => signalforge(t, false) };
const results: Record<string, { out: SystemOutput; score: TaskScore }[]> = {};
for (const sys of SYSTEMS) {
  results[sys] = [];
  let next = 0;
  await Promise.all(Array.from({ length: CONC }, async () => {
    while (next < tasks.length) {
      const t = tasks[next++];
      const out = await impl[sys](t).catch((e) => ({ status: 'ERROR', questions: 0, ms: 0, calls: 0, note: String(e?.message ?? e).slice(0, 120) }) as SystemOutput);
      const score = scoreTask(t, out);
      results[sys].push({ out, score });
      console.log(sys.padEnd(12), t.id, t.kind.padEnd(14), score.outcome.padEnd(16), score.error_class ?? '', `fp=${score.fp} fn=${score.fn}`, `${out.ms}ms`);
    }
  }));
}

const dir = `eval/results/${new Date().toISOString().replace(/[:.]/g, '-')}-${LABEL}`;
mkdirSync(dir, { recursive: true });
const summary = { label: LABEL, ran_at: new Date().toISOString(), tasks_built_at: file.built_at, seed: file.seed, utterance_source: file.utterance_source, models: MODELS, n: tasks.length, systems: Object.fromEntries(Object.entries(results).map(([k, v]) => [k, { overall: summarize(v.map((x) => x.score)), by_kind: Object.fromEntries(['clear', 'underspecified', 'not_offered'].map((kind) => [kind, summarize(v.filter((x) => x.score.kind === kind).map((x) => x.score))])), by_suite: Object.fromEntries(['link', 'photo'].map((s) => [s, summarize(v.filter((x) => x.score.suite === s).map((x) => x.score))])) }])), failures: Object.fromEntries(Object.entries(results).map(([k, v]) => [k, v.filter((x) => !['correct', 'correct_refusal'].includes(x.score.outcome)).map((x) => { const t = tasks.find((y) => y.id === x.score.task)!; return { task: t.id, kind: t.kind, suite: t.suite, outcome: x.score.outcome, error_class: x.score.error_class, said: t.utterance, product: t.matrix.title, gold: t.gold.target_selections.map((s) => s.map((o) => o.label).join('/')), got: x.out.rule?.targets.map((g) => g.selection.map((o) => o.label).join('/')) ?? null, note: x.out.note ?? null }; })])) };
const pct = (x: number | null) => (x == null ? 'n/a' : `${(x * 100).toFixed(1)}%`);
const row = (name: string, s: ReturnType<typeof summarize>) => `| ${name} | ${s.n} | ${s.correct} (${pct(s.success_rate)}) | ${s.unsafe_deploys} | ${s.abstained} | ${s.errors} | ${s.false_alerts}/${s.scenarios} (${pct(s.false_alert_rate)}) | ${pct(s.miss_rate)} | ${s.questions_per_task.toFixed(2)} | ${(s.median_ms / 1000).toFixed(1)}s |`;
const md = [`# SignalForge eval — ${LABEL}`, '', `Ran ${summary.ran_at}. ${tasks.length} held-out tasks built ${file.built_at} (seed ${file.seed}; requests phrased by: ${file.utterance_source}). Scoring is deterministic: both rules are executed on the same counterfactual battery; "correct" means behaviourally identical to the hidden gold rule on every scenario.`, '', '| system | N | correct | unsafe deploys | abstained | errors | false alerts | miss rate | questions/task | median latency |', '|---|---|---|---|---|---|---|---|---|---|', ...Object.entries(summary.systems).map(([k, v]: any) => row(k, v.overall)), '', '## By task kind', '', '| system / kind | N | correct | unsafe deploys | abstained | errors | false alerts | miss rate | questions/task | median latency |', '|---|---|---|---|---|---|---|---|---|---|', ...Object.entries(summary.systems).flatMap(([k, v]: any) => Object.entries(v.by_kind).map(([kind, s]: any) => row(`${k} / ${kind}`, s))), '', '## Every failure (nothing hidden)', '', ...Object.entries(summary.failures).flatMap(([k, v]: any) => [`### ${k}`, '', ...v.map((f: any) => `- **${f.task}** [${f.kind}/${f.suite}] ${f.outcome}${f.error_class ? ` — ${f.error_class}` : ''}: said “${f.said}” on *${f.product}*; gold ${JSON.stringify(f.gold)}; got ${JSON.stringify(f.got)}${f.note ? ` (${f.note})` : ''}`), ''])].join('\n');
writeFileSync(`${dir}/summary.json`, JSON.stringify(summary, null, 1));
writeFileSync(`${dir}/raw.json`, JSON.stringify(results));
writeFileSync(`${dir}/REPORT.md`, md);
cpSync(`${dir}/summary.json`, 'eval/results/latest.json');
cpSync(`${dir}/REPORT.md`, 'eval/results/latest.md');
console.log(`\n${md.split('## By task kind')[0]}\nwrote ${dir}`);
