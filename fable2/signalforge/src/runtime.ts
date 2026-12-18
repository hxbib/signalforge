// The watch loop. Deterministic: no model call ever decides an alert. One batched catalog read per tick for ALL watches.
import { randomUUID } from 'node:crypto';
import { SHOP } from './config.ts';
import { evalRule, step } from './evaluate.ts';
import { observe } from './shop.ts';
import { alerts, commit, watches, type Alert, type Watch } from './store.ts';
import type { Observation } from './types.ts';

type Listener = (e: { type: 'alert'; alert: Alert } | { type: 'tick'; at: string; watches: number }) => void;
const listeners = new Set<Listener>();
export const onRuntime = (f: Listener) => { listeners.add(f); return () => listeners.delete(f); };
const ids = (w: Watch) => w.rule.targets.map((t) => t.variant_id).filter((x): x is string => !!x);
const slice = (obs: Observation, w: Watch): Observation => (obs.ok ? { ...obs, variants: obs.variants.filter((v) => ids(w).includes(v.variant_id)) } : obs);

/** evaluate one watch against an observation; double-check with a fresh read before any alert */
export async function checkWatch(w: Watch, obs: Observation): Promise<Alert | null> {
  const ev = evalRule(w.rule, slice(obs, w));
  const st = step(w.rule, w.lastKnown, ev);
  let fired: Alert | null = null;
  let lastKnown = st.lastKnown;
  let why = st.why;
  if (st.alert) {
    await new Promise((r) => setTimeout(r, 1200));
    const recheck = await observe(ids(w));
    const ev2 = evalRule(w.rule, recheck);
    if (ev2.state === 'TRUE') {
      fired = { id: randomUUID(), watch_id: w.id, at: new Date().toISOString(), why: st.why, best: ev2.matches[0], matches: ev2.matches, evidence: { first: slice(obs, w), recheck } };
    } else {
      lastKnown = ev2.state === 'FALSE' ? 'FALSE' : w.lastKnown; // not confirmed: no alert, do not pretend it was true
      why = `not confirmed on re-check (${ev2.state.toLowerCase()}) — no alert`;
    }
  }
  commit({ t: 'state', id: w.id, lastKnown, last: { at: obs.at, state: ev.state, why, reasons: ev.reasons.slice(0, 8), best: ev.matches[0] ?? null } });
  if (fired) { commit({ t: 'alert', alert: fired }); listeners.forEach((f) => f({ type: 'alert', alert: fired! })); }
  return fired;
}

let busy = false;
export async function tick() {
  if (busy) return; // single-flight
  busy = true;
  try {
    const armed = [...watches.values()].filter((w) => w.status === 'armed');
    const all = [...new Set(armed.flatMap(ids))];
    if (!all.length) return;
    const obs = await observe(all);
    for (const w of armed) await checkWatch(w, obs);
    listeners.forEach((f) => f({ type: 'tick', at: obs.at, watches: armed.length }));
  } finally { busy = false; }
}
export function startRuntime() {
  setInterval(() => { tick().catch((e) => console.error('tick failed', e?.message)); }, SHOP.pollSeconds * 1000);
  console.log(`runtime: ${watches.size} watches, ${alerts.length} alerts on record, polling every ${SHOP.pollSeconds}s`);
}
