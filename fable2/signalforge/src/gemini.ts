// Thin, typed wrapper over @google/genai 3.3.0 (Interactions + Decisions). Shapes verified against the SDK typings.
// No mocks: every exported function performs a real API call and throws on failure.
import { GoogleGenAI } from '@google/genai';
import type { ZodType } from 'zod';
import { MODELS } from './config.ts';

const key = () => {
  const k = process.env.GEMINI_API_KEY ?? process.env.GOOGLE_API_KEY;
  if (!k) throw new Error('GEMINI_API_KEY is not set (copy .env.example to .env)');
  return k;
};
let _ai: GoogleGenAI | undefined;
let _beta: GoogleGenAI | undefined;
export const ai = () => (_ai ??= new GoogleGenAI({ apiKey: key() })); // stable v1: Interactions model calls
export const beta = () => (_beta ??= new GoogleGenAI({ apiKey: key(), apiVersion: 'v1beta' })); // v1beta: Decisions + Managed Agents

export type Part =
  | { type: 'text'; text: string }
  | { type: 'image'; data: string; mime_type: string }
  | { type: 'audio'; data: string; mime_type: string };
export type CallMeta = { model: string; ms: number; id?: string; usage?: unknown };

const parseJSON = (text: string) => {
  const t = text.trim().replace(/^```(?:json)?\s*/i, '').replace(/\s*```$/, '');
  const i = t.indexOf('{');
  const j = t.lastIndexOf('}');
  return JSON.parse(i >= 0 && j > i ? t.slice(i, j + 1) : t);
};
const textOf = (r: any): string =>
  r.output_text ??
  (r.steps ?? []).filter((s: any) => s.type === 'model_output').flatMap((s: any) => s.content ?? []).filter((p: any) => p.type === 'text').map((p: any) => p.text).join('');

/** One Interactions call that must return JSON matching `schema`, validated by `zod`. Retries once without response_format, then once on invalid JSON. */
export async function interactJSON<T>(o: { model: string; system: string; input: Part[]; schema: object; zod: ZodType<T>; thinking?: string; timeoutMs?: number }): Promise<{ data: T; meta: CallMeta }> {
  const t0 = Date.now();
  const base: any = { model: o.model, system_instruction: o.system, input: o.input, generation_config: o.thinking ? { thinking_level: o.thinking } : undefined, store: false };
  const opts = { timeout_ms: o.timeoutMs ?? 90000 };
  let r: any;
  let lastErr: unknown;
  for (const attempt of [0, 1, 2]) {
    try {
      r = attempt === 0
        ? await ai().interactions.create({ ...base, response_format: { type: 'text', mime_type: 'application/json', schema: o.schema } }, opts)
        : await ai().interactions.create({ ...base, input: [...o.input, { type: 'text', text: `Return ONLY one JSON object, no prose, matching this JSON schema:\n${JSON.stringify(o.schema)}` }] }, opts);
      const data = o.zod.parse(parseJSON(textOf(r)));
      return { data, meta: { model: o.model, ms: Date.now() - t0, id: r.id, usage: r.usage } };
    } catch (e) {
      lastErr = e;
    }
  }
  throw new Error(`${o.model} failed: ${(lastErr as any)?.message ?? lastErr}`);
}

export type NoulQ = { type: 'noul'; instructions: string; criteria?: { true_description?: string; false_description?: string } };
export type ChoiceQ = { type: 'choice'; instructions: string; criteria: Record<string, string> };
export type ScoreQ = { type: 'score'; instructions: string; criteria: string[] };
export type Answers = Record<string, { type: 'noul'; noul: number; confidence: number } | { type: 'choice'; choice: string; confidence: number; probabilities: Record<string, number> } | { type: 'score'; score: number; confidence: number }>;

/** One Decisions API call: up to 1,000 independent questions over one shared multimodal input, zero output tokens. */
export async function decide(input: Part[], questions: Record<string, NoulQ | ChoiceQ | ScoreQ>, timeoutMs = 30000): Promise<{ answers: Answers; meta: CallMeta }> {
  const t0 = Date.now();
  const r: any = await beta().decisions.create({ model: MODELS.decision, input: input as any, questions: questions as any }, { timeout_ms: timeoutMs });
  if (!r?.answers) throw new Error(`decision-1 returned no answers${r?.prompt_feedback?.block_reason ? ` (blocked: ${r.prompt_feedback.block_reason})` : ''}`);
  return { answers: r.answers as Answers, meta: { model: MODELS.decision, ms: Date.now() - t0, usage: r.usage } };
}

/** Plain text generation (eval user-simulator etc.). */
export async function interactText(o: { model: string; system?: string; input: string | Part[]; thinking?: string }): Promise<{ text: string; meta: CallMeta }> {
  const t0 = Date.now();
  const r: any = await ai().interactions.create({ model: o.model, system_instruction: o.system, input: o.input as any, generation_config: o.thinking ? { thinking_level: o.thinking } : undefined, store: false } as any);
  return { text: textOf(r).trim(), meta: { model: o.model, ms: Date.now() - t0, id: r.id, usage: r.usage } };
}

/** Verbatim transcript of a short spoken answer (used when the shopper answers the one question by voice). */
export async function transcribe(audio: { b64: string; mime: string }): Promise<string> {
  const r = await interactText({ model: MODELS.perceive, input: [{ type: 'audio', data: audio.b64, mime_type: audio.mime }, { type: 'text', text: 'Transcribe this audio verbatim. Output only the spoken words.' }], thinking: 'low' });
  return r.text;
}
