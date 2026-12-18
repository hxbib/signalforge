// Builds the held-out test set from the LIVE Shop catalog with a "sample the answer first" protocol:
//   1. a seeded RNG draws real products nobody on the team chose (category query -> random result),
//   2. the hidden gold target (variant labels, price limit, trigger) is drawn at random from the product's real option matrix,
//   3. a separate model (Gemini 4 Hydrogen as a shopper simulator) phrases a messy spoken request for that hidden target.
// The team never writes or sees a request before it is scored. Usage: npm run eval:build -- --n 60 --seed 20261121 [--no-llm]
import { mkdirSync, writeFileSync } from 'node:fs';
import { MODELS } from '../src/config.ts';
import { interactText } from '../src/gemini.ts';
import { fetchImage } from '../src/pipeline.ts';
import { fetchMatrix, shopCall, toCandidate } from '../src/shop.ts';
import type { PriceCond, Selection } from '../src/types.ts';
import type { Gold, Task } from './score.ts';

const arg = (k: string, d: string) => { const i = process.argv.indexOf(`--${k}`); return i > 0 ? process.argv[i + 1] : d; };
const N = Number(arg('n', '60'));
const SEED = Number(arg('seed', '20261121'));
const NO_LLM = process.argv.includes('--no-llm');
let state = SEED >>> 0;
const rnd = () => { state = (state + 0x6d2b79f5) >>> 0; let t = state; t = Math.imul(t ^ (t >>> 15), t | 1); t ^= t + Math.imul(t ^ (t >>> 7), t | 61); return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
const pick = <T>(xs: T[]): T => xs[Math.floor(rnd() * xs.length)];

const CATEGORIES = ['running shoes', 'rain jacket', 'hoodie', 'leggings', 'jeans', 'sneakers', 'hiking boots', 'backpack', 't-shirt', 'dress', 'sandals', 'beanie', 'sunglasses', 'water bottle', 'yoga mat', 'wool socks', 'swim trunks', 'puffer vest', 'baseball cap', 'sweatpants', 'flannel shirt', 'trail running shoes', 'slippers', 'belt', 'gloves', 'ceramic mug', 'bed sheets', 'throw blanket', 'phone case', 'watch strap'];
const STYLES = ['terse, almost telegraphic', 'rambling with filler words (um, like)', 'self-corrects once mid-sentence', 'polite and precise', 'distracted, mentions one irrelevant detail about their day', 'uses slang', 'non-native English speaker, simple grammar', 'whispering and brief'];
const USD = (minor: number) => `$${(minor / 100).toFixed(minor % 100 ? 2 : 0)}`;

const SIM_SYSTEM = `You role-play a real shopper speaking to a voice assistant while looking at a product. Output ONE natural spoken request (1-2 sentences) asking to be told when they can buy it under the hidden conditions.
Rules: speak in the given style. Refer to the product loosely ("these", "this jacket") or by a partial name; never read out the full title. Say sizes and colors the way people speak ("ten and a half", "a medium", "the black one"); do not copy label strings character-for-character unless a person naturally would. If there is a price limit, say it the way people speak. Mention ONLY what is in the hidden target. If told to omit something, do not hint at it. Output only the words spoken.`;

const tasks: Task[] = [];
const seen = new Set<string>();
mkdirSync('eval/tasks/img', { recursive: true });
for (let attempt = 0; tasks.length < N && attempt < N * 6; attempt++) {
  try {
    const doc = await shopCall('search_catalog', { catalog: { query: pick(CATEGORIES), context: { address_country: 'US', currency: 'USD' }, filters: { available: false }, pagination: { limit: 50 } } });
    const cands = (doc.products ?? []).map((p: any) => toCandidate(p, 'text')).filter((c: any) => c.price?.currency === 'USD' && c.image && c.seller_domain && c.options.some((o: any) => o.values.length >= 3) && !seen.has(c.product_id));
    if (!cands.length) continue;
    const c = pick(cands) as ReturnType<typeof toCandidate>;
    seen.add(c.product_id);
    const m = await fetchMatrix(c.product_id, undefined, c.seller_domain);
    if (m.seller.domain !== c.seller_domain || !m.options.length || m.currency !== 'USD') continue;
    const main = [...m.options].sort((a, b) => b.values.length - a.values.length)[0];
    const r = rnd();
    const kind: Task['kind'] = r < 0.65 ? 'clear' : r < 0.88 ? 'underspecified' : 'not_offered';
    const wanted: Record<string, string[]> = {};
    const mainVals = rnd() < 0.2 && main.values.length > 3 ? [pick(main.values).label, pick(main.values).label] : [pick(main.values).label];
    wanted[main.name] = [...new Set(mainVals)];
    for (const o of m.options) if (o !== main && o.values.length > 1 && (rnd() < 0.6 || o.values.length > 4)) wanted[o.name] = [pick(o.values).label];
    let sels: Selection[] = [[]];
    for (const o of m.options) sels = sels.flatMap((s) => (wanted[o.name] ?? o.values.map((v) => v.label)).map((label) => [...s, { name: o.name, label }]));
    if (sels.length > 12) continue;
    let price: PriceCond | null = null;
    if (rnd() < 0.6) price = { op: rnd() < 0.5 ? 'lt' : 'lte', amount: Math.max(100, Math.round((m.base_price * pick([0.7, 0.85, 1.0, 1.15])) / 100) * 100), currency: 'USD' };
    const trigger = rnd() < 0.7 ? 'when_true' : 'on_change_to_true';
    const gold: Gold = { product_id: m.product_id, seller_domain: m.seller.domain, target_selections: sels, price, trigger };
    const style = pick(STYLES);
    const spokenPrice = price ? (price.op === 'lt' ? `under ${USD(price.amount)}` : `${USD(price.amount)} or less`) : null;
    const said: Record<string, string[]> = { ...wanted };
    let clarification_answer: string | null = null;
    let fake: string | null = null;
    if (kind === 'underspecified') { delete said[main.name]; clarification_answer = `${main.name}: ${wanted[main.name].join(' or ')}.`; }
    if (kind === 'not_offered') { fake = /^\d/.test(main.values[0].label) ? String(Number.parseFloat(main.values[main.values.length - 1].label) + 7) : 'Ultraviolet Tie-Dye'; said[main.name] = [fake]; }
    const hidden = { product: m.title, wants: said, price_limit: spokenPrice, when: trigger === 'on_change_to_true' ? 'only when this CHANGES to being true (restock / price drop)' : 'whenever it is true, including right now', omit: kind === 'underspecified' ? `do not mention any ${main.name}` : null };
    let utterance: string;
    let utterance_source: Task['utterance_source'] = 'hydrogen-user-simulator';
    if (NO_LLM) {
      utterance_source = 'template';
      utterance = `${trigger === 'on_change_to_true' ? 'Tell me when this comes back' : 'Let me know when I can get this'}${Object.entries(said).map(([k, v]) => ` in ${k.toLowerCase()} ${v.join(' or ')}`).join(',')}${spokenPrice ? ` for ${spokenPrice}` : ''}.`;
    } else {
      utterance = (await interactText({ model: MODELS.worker, system: SIM_SYSTEM, input: `STYLE: ${style}\nHIDDEN TARGET: ${JSON.stringify(hidden)}`, thinking: 'low' })).text.replace(/^["']|["']$/g, '');
    }
    const id = `t${String(tasks.length + 1).padStart(3, '0')}`;
    const img = await fetchImage(m.image!, 800);
    const image_path = img ? `eval/tasks/img/${id}.${img.mime.split('/')[1]}` : null;
    if (img && image_path) writeFileSync(image_path, Buffer.from(img.b64, 'base64'));
    const suite: Task['suite'] = rnd() < 0.7 ? 'link' : 'photo';
    tasks.push({ id, kind, suite, utterance, utterance_source, style, image_path, url: m.url ? m.url.split('?')[0] : null, matrix: m, gold, clarification_answer });
    console.log(id, kind.padEnd(14), suite.padEnd(5), m.title.slice(0, 44).padEnd(44), '|', utterance.slice(0, 90));
  } catch (e: any) { console.error('skip:', e?.code ?? e?.message); }
}
writeFileSync('eval/tasks/tasks.json', JSON.stringify({ built_at: new Date().toISOString(), seed: SEED, protocol: 'sample-answer-first; products drawn from the live Shop catalog by seeded RNG; requests phrased by a shopper-simulator model that never sees the system under test', utterance_source: NO_LLM ? 'template' : 'hydrogen-user-simulator', tasks }, null, 1));
console.log(`wrote ${tasks.length} tasks to eval/tasks/tasks.json`);
