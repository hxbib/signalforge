// Deterministic scoring. No model is involved: a system's rule and the gold rule are both executed by evaluate.ts on the
// same counterfactual battery built from the REAL product matrix. "Correct" = behaviourally identical on every scenario.
import { verdictFor } from '../src/evaluate.ts';
import { buildBattery, ruleScenarios } from '../src/scenarios.ts';
import type { PriceCond, ProductMatrix, Rule, Selection, Trigger } from '../src/types.ts';

export type Gold = { product_id: string; seller_domain: string; target_selections: Selection[]; price: PriceCond | null; trigger: Trigger };
export type Task = {
  id: string; kind: 'clear' | 'underspecified' | 'not_offered'; suite: 'link' | 'photo';
  utterance: string; utterance_source: 'hydrogen-user-simulator' | 'template' | 'attendee'; style: string;
  image_path: string | null; url: string | null; matrix: ProductMatrix; gold: Gold; clarification_answer: string | null;
};
export type SystemOutput = { status: 'RULE' | 'ASK' | 'NOT_OFFERED' | 'ERROR'; product_id?: string | null; rule?: Rule | null; questions: number; ms: number; calls: number; note?: string };
export type TaskScore = { task: string; kind: Task['kind']; suite: Task['suite']; outcome: 'correct' | 'wrong_rule' | 'abstained' | 'correct_refusal' | 'error'; error_class: string | null; tp: number; fp: number; fn: number; tn: number; questions: number; ms: number };

export const goldRule = (t: Task): Rule => ({ version: 1, product_id: t.gold.product_id, product_title: t.matrix.title, seller: t.matrix.seller.name, targets: t.gold.target_selections.map((selection) => ({ variant_id: null, selection, product_id: t.gold.product_id })), require_available: true, price: t.gold.price, trigger: t.gold.trigger, explanation: 'gold' });

export function scoreTask(t: Task, out: SystemOutput): TaskScore {
  const base = { task: t.id, kind: t.kind, suite: t.suite, questions: out.questions, ms: out.ms, tp: 0, fp: 0, fn: 0, tn: 0 };
  if (out.status === 'ERROR') return { ...base, outcome: 'error', error_class: out.note ?? 'error' };
  if (t.kind === 'not_offered') return out.status === 'RULE' ? { ...base, outcome: 'wrong_rule', error_class: 'deployed_for_unavailable_variant' } : { ...base, outcome: 'correct_refusal', error_class: null };
  if (out.status !== 'RULE' || !out.rule) return { ...base, outcome: 'abstained', error_class: out.status === 'NOT_OFFERED' ? 'refused_valid_request' : 'asked_but_never_resolved' };
  const gold = goldRule(t);
  // the system's targets are re-keyed onto the gold listing ONLY if it picked the same product; otherwise nothing matches
  const sameProduct = out.product_id === t.gold.product_id;
  const sys: Rule = { ...out.rule, targets: sameProduct ? out.rule.targets.map((x) => ({ variant_id: null, selection: x.selection, product_id: t.gold.product_id })) : [] };
  const hints = t.gold.target_selections.flatMap((s) => s.map((o) => o.label));
  const scenarios = [...buildBattery(t.matrix, t.gold.price ? { amount: t.gold.price.amount } : null, hints), ...ruleScenarios(gold, t.matrix).filter((s) => s.kind === 'T_FIRST_TRUE')];
  const wrong = new Set<string>();
  for (const s of scenarios) {
    const g = verdictFor(gold, s.lastKnown, s.obs).verdict;
    const v = sys.targets.length ? verdictFor(sys, s.lastKnown, s.obs).verdict : 'SILENT';
    if (g === 'ALERT' && v === 'ALERT') base.tp++;
    else if (g === 'SILENT' && v === 'SILENT') base.tn++;
    else { if (v === 'ALERT') base.fp++; else base.fn++; wrong.add(s.kind); }
  }
  if (base.fp + base.fn === 0) return { ...base, outcome: 'correct', error_class: null };
  const cls = !sameProduct ? 'wrong_product' : wrong.size === 1 && wrong.has('IN_AT_CAP') ? 'price_boundary' : wrong.size === 1 && wrong.has('T_FIRST_TRUE') ? 'trigger' : wrong.has('IN_LOW') ? 'wrong_variant' : wrong.has('OUT') ? 'stock' : 'price';
  return { ...base, outcome: 'wrong_rule', error_class: cls };
}

export function summarize(scores: TaskScore[]) {
  const n = scores.length;
  const count = (f: (s: TaskScore) => boolean) => scores.filter(f).length;
  const sum = (f: (s: TaskScore) => number) => scores.reduce((a, s) => a + f(s), 0);
  const ms = scores.map((s) => s.ms).sort((a, b) => a - b);
  const ok = count((s) => s.outcome === 'correct' || s.outcome === 'correct_refusal');
  const [fp, fn, tp, tn] = [sum((s) => s.fp), sum((s) => s.fn), sum((s) => s.tp), sum((s) => s.tn)];
  const classes: Record<string, number> = {};
  for (const s of scores) if (s.error_class) classes[s.error_class] = (classes[s.error_class] ?? 0) + 1;
  return {
    n, correct: ok, success_rate: n ? ok / n : 0,
    unsafe_deploys: count((s) => s.outcome === 'wrong_rule'), abstained: count((s) => s.outcome === 'abstained'), errors: count((s) => s.outcome === 'error'),
    scenarios: tp + fp + fn + tn, false_alerts: fp, missed_alerts: fn,
    false_alert_rate: fp + tn ? fp / (fp + tn) : null, miss_rate: fn + tp ? fn / (fn + tp) : null,
    questions_per_task: n ? sum((s) => s.questions) / n : 0, median_ms: ms.length ? ms[Math.floor(ms.length / 2)] : 0, error_classes: classes,
  };
}
