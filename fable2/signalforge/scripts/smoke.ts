// First thing to run. Proves, with real calls: Shop MCP, Gemini 4 Neon (image), Carbon (JSON), Hydrogen (text), Decision 1 (noul+choice+score).
// Usage: npm run smoke     Never prints the key.
import { MODELS } from '../src/config.ts';
import { decide, interactJSON, interactText } from '../src/gemini.ts';
import { fetchImage } from '../src/pipeline.ts';
import { PERCEIVE_SYSTEM, INTENT_SCHEMA } from '../src/prompts.ts';
import { searchPhoto, searchText } from '../src/shop.ts';
import { Intent } from '../src/types.ts';
import { z } from 'zod';

const step = async (name: string, f: () => Promise<string>) => {
  const t0 = Date.now();
  try { const msg = await f(); console.log(`PASS ${name.padEnd(34)} ${String(Date.now() - t0).padStart(6)}ms  ${msg}`); return true; } catch (e: any) { console.log(`FAIL ${name.padEnd(34)} ${String(Date.now() - t0).padStart(6)}ms  ${String(e?.message ?? e).slice(0, 300)}`); return false; }
};
let img: { b64: string; mime: string } | null = null;
const ok: boolean[] = [];
ok.push(await step('shop.dev search_catalog (text)', async () => { const c = await searchText('black trail running shoe', undefined, 3); img = c[0]?.image ? await fetchImage(c[0].image, 800) : null; return `${c.length} products; first: ${c[0]?.title}`; }));
ok.push(await step('shop.dev search_catalog (photo)', async () => { const c = await searchPhoto(img!.b64, img!.mime, undefined, 3); return `${c.length} products; first: ${c[0]?.title}`; }));
ok.push(await step(`${MODELS.perceive} image -> Intent JSON`, async () => { const r = await interactJSON({ model: MODELS.perceive, system: PERCEIVE_SYSTEM, input: [{ type: 'image', data: img!.b64, mime_type: img!.mime }, { type: 'text', text: 'Typed text from the shopper: "tell me when these are under $120 in a ten and a half"' }], schema: INTENT_SCHEMA, zod: Intent, thinking: 'medium' }); return `query="${r.data.search_query}" cap=${r.data.price_cap?.amount_minor} wanted=${JSON.stringify(r.data.wanted_options)}`; }));
ok.push(await step(`${MODELS.compile} structured JSON`, async () => { const r = await interactJSON({ model: MODELS.compile, system: 'Return JSON.', input: [{ type: 'text', text: 'Is 14999 less than 15000? Answer in the schema.' }], schema: { type: 'object', properties: { answer: { type: 'boolean' } }, required: ['answer'] }, zod: z.object({ answer: z.boolean() }), thinking: 'medium' }); return `answer=${r.data.answer}`; }));
ok.push(await step(`${MODELS.worker} text`, async () => (await interactText({ model: MODELS.worker, input: 'Say "ready" and nothing else.', thinking: 'low' })).text.slice(0, 40)));
ok.push(await step(`${MODELS.decision} noul+choice+score`, async () => { const r = await decide([{ type: 'image', data: img!.b64, mime_type: img!.mime }, { type: 'text', text: 'A shopper showed this photo.' }], { is_shoe: { type: 'noul', instructions: 'Does the photo show footwear?' }, kind: { type: 'choice', instructions: 'What kind of product is it?', criteria: { apparel: 'Clothing', footwear: 'Shoes, boots, sandals', other: 'Anything else' } }, quality: { type: 'score', instructions: 'Rate the photo quality.', criteria: ['Unusable', 'Usable', 'Clear studio photo'] } }); return JSON.stringify(r.answers).slice(0, 220); }));
console.log(ok.every(Boolean) ? '\nALL SMOKE CHECKS PASSED' : '\nSMOKE FAILED — fix before building anything else (see SPEC.md §6)');
process.exit(ok.every(Boolean) ? 0 : 1);
