// Single source of truth for model ids, thresholds and endpoints. Import from here; never inline a model string.
export const MODELS = {
  perceive: process.env.SF_MODEL_PERCEIVE ?? 'gemini-4-neon', // eyes + ears: photo/screenshot + audio -> Intent
  compile: process.env.SF_MODEL_COMPILE ?? 'gemini-4-carbon', // reasoning: Intent + real option matrix -> Rule, and counterexample repair
  worker: process.env.SF_MODEL_WORKER ?? 'gemini-4-hydrogen', // parallel workers: eval user-simulator, sandbox auditor
  decision: 'gemini-decision-1', // calibrated grounding + intent oracle (zero output tokens)
  agent: 'antigravity-preview-09-2026',
} as const;

// Neon/Hydrogen reject "minimal". Carbon has three levels and defaults to medium.
export const THINKING = {
  perceive: process.env.SF_THINK_PERCEIVE ?? 'medium',
  compile: process.env.SF_THINK_COMPILE ?? 'medium',
  worker: process.env.SF_THINK_WORKER ?? 'low',
} as const;

export const TH = {
  groundConfident: 0.75, // Decision-1 choice confidence below this => human picks the product
  oracleConfident: 0.75, // Decision-1 noul confidence at/above this => verdict is binding without a human
  grayLo: 0.35, // P(yes) inside [grayLo, grayHi] is never trusted without a human
  grayHi: 0.65,
  maxAsks: 3, // at most this many one-tap questions per request
  maxRepairs: 2, // Carbon repair rounds
  maxSelections: 24, // focus variants per battery
  maxCandidates: 24, // catalog candidates shown to Decision-1
  maxTargets: 12,
  thumbs: 8, // candidate thumbnails attached to the grounding decision
} as const;

// AUTOPILOT: the system finishes on its own whenever it safely can. Decision-1's calibrated confidence is the gate:
//   confident            -> proceed silently
//   leaning, not certain -> proceed and SHOW the assumption as a one-tap chip (never a blocking question)
//   cannot tell at all   -> the only time a human is asked
// Uncertain "should I alert?" cases resolve to the conservative answer (stay silent) — a missed edge case beats a false alarm.
export const AUTO = {
  enabled: process.env.SF_AUTOPILOT !== '0',
  groundProceed: 0.5, // top candidate probability at/above which autopilot proceeds (shown as an assumption if below groundConfident)
} as const;

export const SHOP = {
  url: 'https://mcp.shop.com/',
  protocol: '2026-07-28',
  client: { name: 'signalforge', version: '0.1.0' },
  pollSeconds: Number(process.env.SF_POLL_SECONDS ?? 60),
  ctx: { address_country: 'US', currency: 'USD' },
} as const;

export const PORT = Number(process.env.PORT ?? 8787);
