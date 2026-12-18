// Append-only JSONL log, replayed on boot. Durable enough to survive restarts; no native dependencies.
import { appendFileSync, existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import type { Eval, Known, Match, Observation, Offer, Rule } from './types.ts';

export type Watch = {
  id: string; created_at: string; status: 'armed' | 'paused';
  rule: Rule; contract_hash: string; proven: boolean; agree: number; total: number;
  request: { transcript: string; saw: string }; image: string | null; offers: Offer[];
  lastKnown: Known; last?: { at: string; state: Eval['state']; why: string; reasons: string[]; best: Match | null };
};
export type Alert = { id: string; watch_id: string; at: string; why: string; best: Match; matches: Match[]; evidence: { first: Observation; recheck: Observation } };
type Line = { t: 'watch'; watch: Watch } | { t: 'state'; id: string; lastKnown: Known; last: Watch['last'] } | { t: 'alert'; alert: Alert } | { t: 'delete'; id: string };

const DIR = process.env.SF_DATA_DIR ?? 'data';
const FILE = `${DIR}/log.jsonl`;
export const watches = new Map<string, Watch>();
export const alerts: Alert[] = [];

const apply = (l: Line) => {
  if (l.t === 'watch') watches.set(l.watch.id, l.watch);
  else if (l.t === 'state') { const w = watches.get(l.id); if (w) { w.lastKnown = l.lastKnown; w.last = l.last; } }
  else if (l.t === 'alert') alerts.push(l.alert);
  else if (l.t === 'delete') watches.delete(l.id);
};
export function load() {
  if (!existsSync(DIR)) mkdirSync(DIR, { recursive: true });
  if (!existsSync(FILE)) return;
  for (const line of readFileSync(FILE, 'utf8').split('\n')) if (line.trim()) try { apply(JSON.parse(line)); } catch { /* skip a torn last line */ }
}
export function commit(l: Line) { apply(l); appendFileSync(FILE, JSON.stringify(l) + '\n'); }

// What this shopper already told us (their size, etc.). Fed to the compiler so the same question is never asked twice.
const PFILE = `${DIR}/profile.json`;
export const profile: { answers: { question: string; answer: string; at: string }[] } = { answers: [] };
export function loadProfile() { if (existsSync(PFILE)) try { profile.answers = JSON.parse(readFileSync(PFILE, 'utf8')).answers ?? []; } catch { /* start empty */ } }
export function remember(question: string, answer: string) { profile.answers = [...profile.answers, { question, answer, at: new Date().toISOString() }].slice(-12); writeFileSync(PFILE, JSON.stringify(profile, null, 1)); }
export function forget() { profile.answers = []; writeFileSync(PFILE, JSON.stringify(profile, null, 1)); }
