// HTTP API + SSE. The pipeline runs server-side; the browser only shows it and answers its questions.
import { randomUUID } from 'node:crypto';
import { existsSync, readFileSync } from 'node:fs';
import { serve } from '@hono/node-server';
import { serveStatic } from '@hono/node-server/serve-static';
import { Hono } from 'hono';
import { streamSSE } from 'hono/streaming';
import { AUTO, MODELS, PORT } from './config.ts';
import { fmtMoney, verdictFor } from './evaluate.ts';
import { transcribe } from './gemini.ts';
import { runPipeline, type Human, type Outcome, type PipelineEvent, type TeachInput } from './pipeline.ts';
import { checkWatch, onRuntime, startRuntime, tick } from './runtime.ts';
import { observe } from './shop.ts';
import { alerts, commit, forget, load, loadProfile, profile, remember, watches, type Watch } from './store.ts';
import type { HumanAnswers } from './types.ts';

type Session = { id: string; events: (PipelineEvent & { seq: number; at: string })[]; subs: Set<(e: any) => void>; wait: { pick?: (v: string | null) => void; clarify?: (v: string | null) => void; cases?: (v: Record<string, 'ALERT' | 'SILENT'> | null) => void }; outcome?: Outcome; input: TeachInput; watch_id?: string; lastQuestion?: string };
const sessions = new Map<string, Session>();
const WAIT_MS = 10 * 60 * 1000;
const waitFor = <T>(set: (resolve: (v: T | null) => void) => void) => new Promise<T | null>((resolve) => { const t = setTimeout(() => resolve(null), WAIT_MS); set((v) => { clearTimeout(t); resolve(v); }); });

const app = new Hono();
app.onError((e, c) => c.json({ error: e.message }, 500));

app.get('/api/health', (c) => c.json({ ok: true, models: MODELS, key: !!(process.env.GEMINI_API_KEY ?? process.env.GOOGLE_API_KEY), watches: watches.size, alerts: alerts.length }));

/** Create the watch from a finished session and run the first check at once (a when_true rule can alert immediately). */
async function arm(s: Session, force = false) {
  const o = s.outcome;
  if (!o?.rule || !o.verification || !o.intent) throw new Error('nothing to arm yet');
  if (o.status !== 'proven' && !force) throw new Error(`rule is not proven (${o.status}); pass {force:true} to arm anyway`);
  const w: Watch = { id: randomUUID(), created_at: new Date().toISOString(), status: 'armed', rule: o.rule, contract_hash: o.verification.contract_hash, proven: o.status === 'proven', agree: o.verification.agree, total: o.verification.total, request: { transcript: o.intent.transcript, saw: o.intent.saw }, image: o.matrix?.image ?? null, offers: o.offers ?? [], lastKnown: 'NONE' };
  commit({ t: 'watch', watch: w });
  s.watch_id = w.id;
  const obs = await observe(w.rule.targets.map((t) => t.variant_id!).filter(Boolean));
  const alert = await checkWatch(w, obs);
  const watch = watches.get(w.id)!;
  const stores = new Set(w.rule.targets.map((t) => t.seller_domain ?? '')).size;
  const say = alert
    ? `It is available right now: ${fmtMoney(alert.best.price)}${alert.best.seller ? ` at ${alert.best.seller}` : ''}. Your checkout link is ready.`
    : `Armed. ${w.rule.explanation} Watching ${stores} store${stores === 1 ? '' : 's'}. Right now: ${watch.last?.why ?? 'not yet true'}.`;
  return { watch, alert, say };
}

function startSession(input: TeachInput): Session {
  const s: Session = { id: randomUUID(), events: [], subs: new Set(), wait: {}, input };
  sessions.set(s.id, s);
  const emit = (e: PipelineEvent) => {
    if (e.type === 'need' && e.need === 'clarify') s.lastQuestion = (e.data as any)?.question;
    const ev = { ...e, seq: s.events.length, at: new Date().toISOString() };
    s.events.push(ev); s.subs.forEach((f) => f(ev));
  };
  const human: Human = {
    pickProduct: () => waitFor<string>((r) => { s.wait.pick = r; }),
    clarify: () => waitFor<string>((r) => { s.wait.clarify = r; }),
    answerCases: () => waitFor<Record<string, 'ALERT' | 'SILENT'>>((r) => { s.wait.cases = r; }),
  };
  runPipeline(input, human, emit).then(async (o) => {
    s.outcome = o;
    // AUTOPILOT: a proven rule arms itself. Watching costs nothing and buys nothing; buying always needs the human's tap.
    if (o.status === 'proven' && (input.autopilot ?? AUTO.enabled)) {
      try { emit({ type: 'armed', ...(await arm(s)) }); } catch (e: any) { emit({ type: 'final', status: 'error', message: `could not arm: ${e?.message}` }); }
    }
  });
  return s;
}

// body: { image?: {b64,mime}, audio?: {b64,mime}, text?, url?, market?, includeUnverified?, autopilot? }  (downscale images to <=1024px JPEG in the browser)
app.post('/api/teach', async (c) => {
  const input = (await c.req.json()) as TeachInput;
  if (!input.image && !input.audio && !input.text && !input.url) return c.json({ error: 'show or say something' }, 400);
  const s = startSession({ ...input, profile: input.profile ?? profile.answers });
  return c.json({ session_id: s.id });
});

// One tap on an assumption chip or another candidate: re-run from the earlier outcome (no new perceive call) and replace the watch.
// body: { pick?: {product_id, seller_domain?}, answers?: {[assumption.id | scenario id]: 'ALERT'|'SILENT'}, includeUnverified?: boolean }
app.post('/api/sessions/:id/revise', async (c) => {
  const old = sessions.get(c.req.param('id'));
  const o = old?.outcome;
  if (!old || !o?.intent) return c.json({ error: 'session has no outcome yet' }, 409);
  const b = await c.req.json();
  const humanAnswers: HumanAnswers = { cases: { ...o.humanAnswers.cases }, boundaryInclusive: o.humanAnswers.boundaryInclusive };
  for (const [id, verdict] of Object.entries((b.answers ?? {}) as Record<string, 'ALERT' | 'SILENT'>)) {
    if (id === 'boundary') humanAnswers.boundaryInclusive = verdict === 'ALERT';
    else humanAnswers.cases[id] = verdict;
  }
  const chosen = b.pick?.product_id
    ? { product_id: b.pick.product_id as string, seller_domain: (b.pick.seller_domain ?? o.candidates?.find((x) => x.product_id === b.pick.product_id)?.seller_domain ?? null) as string | null }
    : o.chosen ? { product_id: o.chosen, seller_domain: o.matrix?.seller.domain ?? null } : null;
  if (old.watch_id) commit({ t: 'delete', id: old.watch_id });
  const s = startSession({ ...old.input, includeUnverified: b.includeUnverified ?? old.input.includeUnverified, profile: profile.answers, resume: { intent: o.intent, chosen, candidates: o.candidates, clarifications: o.clarifications, humanAnswers } });
  return c.json({ session_id: s.id });
});

app.get('/api/sessions/:id/stream', (c) => {
  const s = sessions.get(c.req.param('id'));
  if (!s) return c.json({ error: 'no such session' }, 404);
  return streamSSE(c, async (stream) => {
    const q: any[] = [...s.events];
    let wake: (() => void) | null = null;
    const sub = (e: any) => { q.push(e); wake?.(); };
    s.subs.add(sub);
    stream.onAbort(() => { s.subs.delete(sub); wake?.(); });
    while (!stream.aborted) {
      while (q.length) { const e = q.shift(); await stream.writeSSE({ id: String(e.seq), event: e.type, data: JSON.stringify(e) }); }
      await new Promise<void>((r) => { wake = r; setTimeout(r, 15000); });
      if (!q.length && !stream.aborted) await stream.writeSSE({ event: 'ping', data: '{}' });
    }
  });
});

app.post('/api/sessions/:id/pick', async (c) => { const s = sessions.get(c.req.param('id')); const b = await c.req.json(); s?.wait.pick?.(b.product_id ?? null); return c.json({ ok: !!s }); });
// body: { answer: string } or { audio: {b64,mime} } — a spoken answer is transcribed by Gemini 4 Neon. Remembered, so it is never asked again.
app.post('/api/sessions/:id/clarify', async (c) => {
  const s = sessions.get(c.req.param('id'));
  const b = await c.req.json();
  const answer: string | null = b.answer ?? (b.audio ? await transcribe(b.audio) : null);
  if (s && answer && s.lastQuestion) remember(s.lastQuestion, answer);
  s?.wait.clarify?.(answer);
  return c.json({ ok: !!s, answer });
});
// body: { answers: { [ask.id]: 'ALERT' | 'SILENT' } }
app.post('/api/sessions/:id/answers', async (c) => { const s = sessions.get(c.req.param('id')); const b = await c.req.json(); s?.wait.cases?.(b.answers ?? null); return c.json({ ok: !!s }); });

// Manual arm (interactive mode, or {force:true} for an unproven rule the human accepts anyway). Autopilot arms by itself.
app.post('/api/sessions/:id/arm', async (c) => {
  const s = sessions.get(c.req.param('id'));
  const b = await c.req.json().catch(() => ({}));
  if (!s) return c.json({ error: 'no such session' }, 404);
  if (s.watch_id) return c.json({ watch: watches.get(s.watch_id), alert: null, already: true });
  try { return c.json(await arm(s, !!b.force)); } catch (e: any) { return c.json({ error: e.message, status: s.outcome?.status }, 409); }
});

app.get('/api/profile', (c) => c.json(profile));
app.delete('/api/profile', (c) => { forget(); return c.json({ ok: true }); });

app.get('/api/watches', (c) => c.json({ watches: [...watches.values()].reverse(), alerts: [...alerts].reverse().slice(0, 100) }));
app.post('/api/watches/:id/check', async (c) => { const w = watches.get(c.req.param('id')); if (!w) return c.json({ error: 'no such watch' }, 404); const obs = await observe(w.rule.targets.map((t) => t.variant_id!).filter(Boolean)); const alert = await checkWatch(w, obs); return c.json({ watch: watches.get(w.id), alert, observation: obs }); });
app.delete('/api/watches/:id', (c) => { commit({ t: 'delete', id: c.req.param('id') }); return c.json({ ok: true }); });
app.post('/api/tick', async (c) => { await tick(); return c.json({ ok: true }); });

// What-if lab: the SAME evaluator on a hypothetical world. Clearly a simulation; never writes state, never alerts.
app.post('/api/whatif', async (c) => { const b = await c.req.json(); const r = verdictFor(b.rule, b.lastKnown ?? 'FALSE', b.obs); return c.json({ simulated: true, ...r }); });

app.get('/api/alerts/stream', (c) => streamSSE(c, async (stream) => {
  const q: any[] = [];
  let wake: (() => void) | null = null;
  const off = onRuntime((e) => { q.push(e); wake?.(); });
  stream.onAbort(() => { off(); wake?.(); });
  while (!stream.aborted) {
    while (q.length) { const e = q.shift(); await stream.writeSSE({ event: e.type, data: JSON.stringify(e) }); }
    await new Promise<void>((r) => { wake = r; setTimeout(r, 15000); });
    if (!q.length && !stream.aborted) await stream.writeSSE({ event: 'ping', data: '{}' });
  }
}));

app.get('/api/eval/latest', (c) => (existsSync('eval/results/latest.json') ? c.json(JSON.parse(readFileSync('eval/results/latest.json', 'utf8'))) : c.json({ error: 'no eval run yet' }, 404)));

app.use('/*', serveStatic({ root: './web/dist' }));
app.get('*', (c) => (existsSync('web/dist/index.html') ? c.html(readFileSync('web/dist/index.html', 'utf8')) : c.text('SignalForge API is up. Build the UI: cd web && npm run build', 200)));

load();
loadProfile();
startRuntime();
serve({ fetch: app.fetch, port: PORT }, (i) => console.log(`SignalForge listening on http://localhost:${i.port}`));
