// Cross-check a compiled rule against the intent oracle (Decision-1), human answers and code invariants.
// Deterministic given its inputs. The model never grades its own rule: verdicts come from evaluate.ts.
import { createHash } from 'node:crypto';
import { TH } from './config.ts';
import { fmtMoney, verdictFor } from './evaluate.ts';
import type { Ask, Assumption, Check, HumanAnswers, OracleAnswer, Rule, Scenario, Verdict, Verification } from './types.ts';

const lean = (a: OracleAnswer): Verdict => (a.p >= 0.5 ? 'ALERT' : 'SILENT');
const gray = (a: OracleAnswer) => a.p > TH.grayLo && a.p < TH.grayHi;
const binding = (a: OracleAnswer) => a.confidence >= TH.oracleConfident && !gray(a);

/**
 * policy 'ask'          — uncertain cases become one-tap questions for the human (interactive mode)
 * policy 'conservative' — AUTOPILOT: uncertain cases resolve to the safe answer on their own and are reported as assumptions.
 *                         Safe = stay silent, except "already true at the first check", where telling the shopper is the safe side.
 */
export function crossCheck(rule: Rule, scenarios: Scenario[], oracle: Record<string, OracleAnswer>, human: HumanAnswers = { cases: {} }, policy: 'ask' | 'conservative' = 'ask'): Verification {
  const byId = new Map(scenarios.map((s) => [s.id, s]));
  type Exp = { expected: Verdict | null; source: Check['source'] };
  const memo = new Map<string, Exp>();
  const expect = (s: Scenario): Exp => {
    const hit = memo.get(s.id);
    if (hit) return hit;
    let r: Exp = { expected: null, source: null };
    const a = oracle[s.id];
    if (!s.oracle) r = { expected: 'SILENT', source: 'invariant' };
    else if (human.cases[s.id]) r = { expected: human.cases[s.id], source: 'human' };
    else if (s.kind === 'IN_AT_CAP' && human.boundaryInclusive != null) {
      // one human answer about "exactly at the limit" settles every at-cap scenario
      const twin = byId.get(s.id.replace('IN_AT_CAP:', 'IN_LOW:'));
      const low = twin ? expect(twin).expected : null;
      r = human.boundaryInclusive ? { expected: low, source: low ? 'human' : null } : { expected: 'SILENT', source: 'human' };
    } else if (a && binding(a)) r = { expected: lean(a), source: 'decision-1' };
    memo.set(s.id, r);
    return r;
  };

  let checks: Check[] = scenarios.map((s) => {
    const { verdict, ev, why } = verdictFor(rule, s.lastKnown, s.obs);
    const { expected, source } = expect(s);
    const a = oracle[s.id];
    let status: Check['status'];
    if (expected) status = verdict === expected ? 'agree' : 'counterexample';
    else if (a && lean(a) === verdict && !gray(a)) status = 'agree_soft';
    else status = 'ask';
    return { scenario_id: s.id, kind: s.kind, description: s.description, rule: verdict, rule_reasons: ev.reasons.length ? ev.reasons : [why], expected, source, p: a?.p, confidence: a?.confidence, status };
  });

  const assumptions: Assumption[] = [];
  if (policy === 'conservative') {
    const unsure = checks.filter((c) => c.status === 'ask').sort((x, y) => Math.abs((x.p ?? 0.5) - 0.5) - Math.abs((y.p ?? 0.5) - 0.5));
    if (unsure.some((c) => c.kind === 'IN_AT_CAP')) assumptions.push({ id: 'boundary', kind: 'boundary', text: `Only alerting BELOW ${rule.price ? fmtMoney(rule.price) : 'your limit'}, not at exactly that price.`, flip: { boundary: 'ALERT' } });
    for (const c of unsure.filter((x) => x.kind !== 'IN_AT_CAP').slice(0, TH.maxAsks)) {
      const safe: Verdict = c.kind === 'T_FIRST_TRUE' ? 'ALERT' : 'SILENT';
      assumptions.push({ id: c.scenario_id, kind: 'case', text: c.kind === 'T_FIRST_TRUE' ? 'Alerting right away if it is already available at your price.' : `Not alerting when: ${c.description}`, flip: { [c.scenario_id]: safe === 'ALERT' ? 'SILENT' : 'ALERT' } });
    }
    checks = checks.map((c) => {
      if (c.status !== 'ask') return c;
      const expected: Verdict = c.kind === 'T_FIRST_TRUE' ? 'ALERT' : 'SILENT';
      return { ...c, expected, source: 'assumed', status: expected === c.rule ? 'agree_soft' : 'counterexample' };
    });
  }

  // ---- consolidate questions for the human: one boundary question + the most uncertain cases, capped ----
  const asks: Ask[] = [];
  const pending = checks.filter((c) => c.status === 'ask');
  const atCap = pending.filter((c) => c.kind === 'IN_AT_CAP');
  if (atCap.length && rule.price) {
    asks.push({ id: 'boundary', question: `If the price is exactly ${fmtMoney(rule.price)} — should I alert you?`, scenario_ids: atCap.map((c) => c.scenario_id) });
  } else if (atCap.length) {
    // no price in the rule but the shopper stated a cap: surface the most uncertain at-cap case verbatim
    atCap.sort((x, y) => Math.abs((x.p ?? 0.5) - 0.5) - Math.abs((y.p ?? 0.5) - 0.5));
    asks.push({ id: atCap[0].scenario_id, question: `${atCap[0].description} Alert you?`, scenario_ids: [atCap[0].scenario_id], p: atCap[0].p });
  }
  const others = pending.filter((c) => c.kind !== 'IN_AT_CAP').sort((x, y) => Math.abs((x.p ?? 0.5) - 0.5) - Math.abs((y.p ?? 0.5) - 0.5));
  for (const c of others) {
    if (asks.length >= TH.maxAsks) break;
    const sc = byId.get(c.scenario_id)!;
    asks.push({ id: c.scenario_id, question: `${c.description} Alert you?`, scenario_ids: [c.scenario_id], p: c.p, world: { obs: sc.obs, lastKnown: sc.lastKnown } });
  }
  // overflow beyond the cap: fall back to the oracle's lean so the loop always terminates (marked low-confidence)
  const asked = new Set(asks.flatMap((a) => a.scenario_ids));
  checks = checks.map((c) => {
    if (c.status !== 'ask' || asked.has(c.scenario_id)) return c;
    const a = oracle[c.scenario_id];
    const expected: Verdict = a ? lean(a) : c.rule;
    return { ...c, expected, source: 'decision-1-low', status: expected === c.rule ? 'agree_soft' : 'counterexample' };
  });

  const counterexamples = checks.filter((c) => c.status === 'counterexample');
  const agree = checks.filter((c) => c.status === 'agree' || c.status === 'agree_soft').length;
  const contract = checks.filter((c) => c.expected).map((c) => [c.scenario_id, c.expected, c.source]);
  const contract_hash = createHash('sha256').update(JSON.stringify(contract)).digest('hex').slice(0, 16);
  return { checks, counterexamples, asks, assumptions, agree, total: checks.length, proven: counterexamples.length === 0 && asks.length === 0, contract_hash };
}

/** Feedback handed to the compiler for a repair round. Expectations are fixed; only the rule may change. */
export function repairFeedback(v: Verification) {
  return v.counterexamples.slice(0, 12).map((c) => ({
    situation: c.description,
    shopper_expects: c.expected === 'ALERT' ? 'to be notified' : 'NOT to be notified',
    previous_rule: c.rule === 'ALERT' ? 'notified' : 'did not notify',
    because: c.rule_reasons.slice(0, 3),
    expectation_from: c.source,
  }));
}
