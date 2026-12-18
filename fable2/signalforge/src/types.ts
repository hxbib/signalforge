import { z } from 'zod';

export const Money = z.object({ amount: z.number().int(), currency: z.string() });
export type Money = z.infer<typeof Money>;
export const OptionSel = z.object({ name: z.string(), label: z.string() });
export const Selection = z.array(OptionSel);
export type Selection = z.infer<typeof Selection>;

// ---- Stage 1 output (Gemini 4 Neon) ----
export const Intent = z.object({
  is_watch_request: z.boolean(),
  transcript: z.string(),
  saw: z.string(),
  visible_text: z.array(z.string()),
  search_query: z.string(),
  product_url: z.string().nullable(),
  wanted_options: z.array(z.object({ option: z.string(), values: z.array(z.string()) })),
  selected_in_image: z.array(z.object({ option: z.string(), value: z.string() })), // variant visibly selected on a product-page screenshot
  price_cap: z
    .object({ amount_minor: z.number().int(), currency: z.string().nullable(), inclusive: z.boolean().nullable() })
    .nullable(),
  trigger: z.enum(['when_true', 'on_change_to_true', 'unspecified']),
  ships_to_country: z.string().nullable(),
  ambiguities: z.array(z.string()),
});
export type Intent = z.infer<typeof Intent>;

// ---- Stage 3 output (Gemini 4 Carbon) ----
export const PriceCond = z.object({ op: z.enum(['lte', 'lt']), amount: z.number().int(), currency: z.string() });
export type PriceCond = z.infer<typeof PriceCond>;
export const RuleDraft = z.object({
  status: z.enum(['OK', 'NEEDS_CLARIFICATION', 'NOT_OFFERED']),
  target_selections: z.array(Selection),
  require_available: z.boolean(),
  price: PriceCond.nullable(),
  trigger: z.enum(['when_true', 'on_change_to_true']),
  explanation: z.string(),
  question: z.string().nullable(),
  assumed: z.array(z.string()), // inferences the compiler made instead of asking ("Assumed size 10.5 from your earlier answer")
});
export type RuleDraft = z.infer<typeof RuleDraft>;

export type Trigger = 'when_true' | 'on_change_to_true';
// One purchasable offer of the watched item: a variant at ONE seller. A universal product id (gid://shopify/p/..) can be
// sold by many storefronts, so an offer is identified by variant_id (seller-specific), never by product_id alone.
export type Target = { variant_id: string | null; selection: Selection; product_id?: string; seller?: string; seller_domain?: string };
export type Rule = {
  version: 1;
  product_id: string;
  product_title: string;
  seller: string;
  targets: Target[]; // OR. A target matches a variant when every {name,label} of the target is on the variant.
  require_available: boolean;
  price: PriceCond | null;
  trigger: Trigger;
  explanation: string;
};

// ---- Normalized source facts (Shop MCP) ----
export type VariantObs = {
  variant_id: string;
  selection: Selection;
  available: boolean;
  price: Money;
  checkout_url?: string | null;
  url?: string | null;
  seller?: { name: string; domain: string } | null;
  product_id?: string;
};
export type Observation =
  | { ok: true; at: string; variants: VariantObs[] }
  | { ok: false; at: string; error: { code: string; message: string; retry_after?: number } };

export type ProductMatrix = {
  product_id: string;
  title: string;
  seller: { name: string; domain: string };
  currency: string;
  base_price: number; // minor units of `currency`, price of the featured variant
  image: string | null;
  url: string | null;
  options: { name: string; values: { label: string; available: boolean | null; exists: boolean | null }[] }[];
};

export type Candidate = {
  product_id: string;
  title: string;
  seller: string;
  seller_domain: string;
  price: Money | null;
  available: boolean | null;
  image: string | null;
  url: string | null;
  options: { name: string; values: string[] }[];
  condition: string[];
  rating: { value: number; count: number } | null;
  via: ('photo' | 'text' | 'url' | 'similar')[];
};

// ---- Evaluation ----
export type TriState = 'TRUE' | 'FALSE' | 'UNKNOWN';
export type Known = 'TRUE' | 'FALSE' | 'NONE'; // last known (non-UNKNOWN) state; NONE = never observed
export type Verdict = 'ALERT' | 'SILENT';
export type Match = { variant_id: string; selection: Selection; price: Money; checkout_url?: string | null; url?: string | null; seller?: string | null };
export type Eval = { state: TriState; matches: Match[]; reasons: string[] };

export type ScenarioKind = 'IN_LOW' | 'IN_AT_CAP' | 'IN_OVER' | 'OUT' | 'T_FIRST_TRUE' | 'I_SOURCE_ERROR' | 'I_CURRENCY' | 'I_REPEAT' | 'I_UNKNOWN_GAP';
export type Scenario = {
  id: string;
  kind: ScenarioKind;
  selection: Selection | null; // the single "active" variant of the world, if any
  description: string; // plain English, shown to the human and asked to Decision-1
  obs: Observation; // the world, in the same shape the live adapter produces
  lastKnown: Known; // state before this observation
  oracle: boolean; // true => ask Decision-1; false => code invariant (expected SILENT)
};

export type OracleAnswer = { p: number; confidence: number };
export type HumanAnswers = { cases: Record<string, Verdict>; boundaryInclusive?: boolean | null };
export type CheckStatus = 'agree' | 'agree_soft' | 'counterexample' | 'ask';
export type Check = {
  scenario_id: string;
  kind: ScenarioKind;
  description: string;
  rule: Verdict;
  rule_reasons: string[];
  expected: Verdict | null;
  source: 'human' | 'decision-1' | 'decision-1-low' | 'assumed' | 'invariant' | null;
  p?: number;
  confidence?: number;
  status: CheckStatus;
};
export type Ask = { id: string; question: string; scenario_ids: string[]; p?: number; world?: { obs: Observation; lastKnown: Known } };
/** Something autopilot decided on its own. Shown as a chip; `flip` is what to send to /revise to change it. */
export type Assumption = { id: string; kind: 'product' | 'option' | 'boundary' | 'case'; text: string; flip?: Record<string, Verdict> };
export type Verification = {
  checks: Check[];
  counterexamples: Check[];
  asks: Ask[];
  assumptions: Assumption[];
  agree: number;
  total: number;
  proven: boolean;
  contract_hash: string;
};

// ---- Market stage: the same item across a litany of storefronts ----
export type Offer = {
  key: string; // `${product_id}@${seller_domain}`
  product_id: string; title: string; seller: string; seller_domain: string;
  price: Money | null; available: boolean | null; image: string | null; url: string | null;
  same: { p: number; confidence: number } | null; // Decision-1: is this the same exact item as the anchor?
  trust: { score: number; confidence: number } | null; // Decision-1 rubric 0..2 (unverified / plausible / established)
  discount_vs_median: number | null; // 0.38 = 38% below the median of same-item listings
  tier: 'trusted' | 'unverified';
  status: 'included' | 'excluded';
  reason: string | null;
  targets: Target[];
  proof: { agree: number; total: number } | null;
};
