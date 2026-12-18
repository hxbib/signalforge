// Shop MCP client (https://shop.dev/docs). Stateless JSON-RPC over HTTPS, no key needed for catalog tools.
// Every behaviour below was verified against the live server on 2026-11-21:
//  * lookup_catalog / get_product HIDE out-of-stock variants unless filters.available=false (they come back as not_found)
//  * get_product silently relaxes an impossible selection (selected: [] and up to 10 variants, no warning)
//  * prices are integers in minor units; results can be in another currency than context.currency
import { SHOP } from './config.ts';
import { norm, subsetSel } from './evaluate.ts';
import type { Candidate, Observation, ProductMatrix, Selection, Target, VariantObs } from './types.ts';

export type ShopCtx = { address_country: string; currency: string };
export class ShopError extends Error {
  constructor(public code: string, message: string, public retryAfter?: number, public status?: number) {
    super(message);
  }
}

export async function shopCall(name: string, args: unknown, timeoutMs = 15000): Promise<any> {
  let res: Response;
  try {
    res = await fetch(SHOP.url, {
      method: 'POST',
      signal: AbortSignal.timeout(timeoutMs),
      headers: {
        'Content-Type': 'application/json',
        Accept: 'application/json, text/event-stream',
        'MCP-Protocol-Version': SHOP.protocol,
        'Mcp-Method': 'tools/call',
        'Mcp-Name': name,
      },
      body: JSON.stringify({
        jsonrpc: '2.0', id: 1, method: 'tools/call',
        params: {
          name, arguments: args,
          _meta: {
            'io.modelcontextprotocol/protocolVersion': SHOP.protocol,
            'io.modelcontextprotocol/clientInfo': SHOP.client,
            'io.modelcontextprotocol/clientCapabilities': {},
          },
        },
      }),
    });
  } catch (e: any) {
    throw new ShopError('network', e?.message ?? 'network error');
  }
  let body: any;
  try { body = await res.json(); } catch { throw new ShopError('bad_response', `HTTP ${res.status} with non-JSON body`, undefined, res.status); }
  if (body?.error) throw new ShopError('request_error', body.error.message ?? 'request error', undefined, res.status);
  if (!res.ok) throw new ShopError(`http_${res.status}`, `HTTP ${res.status}`, undefined, res.status);
  const result = body?.result;
  const doc = result?.structuredContent;
  if (result?.isError && !doc) {
    const meta = result?._meta?.['com.shopify/error'] ?? {};
    const text = (result?.content ?? []).filter((p: any) => p.type === 'text').map((p: any) => p.text).join('\n');
    throw new ShopError(meta.code ?? 'tool_error', text || 'tool error', meta.retry_after);
  }
  if (!doc) throw new ShopError('bad_response', 'no structuredContent');
  if (doc.ucp?.status === 'error') {
    const m = (doc.messages ?? []).find((x: any) => x.type === 'error') ?? doc.messages?.[0];
    throw new ShopError(m?.code ?? 'ucp_error', m?.content ?? 'catalog error');
  }
  return doc;
}

const selOf = (v: any): Selection => (v?.options ?? []).map((o: any) => ({ name: String(o.name), label: String(o.label) }));
export const toVariantObs = (v: any, productId?: string): VariantObs => ({
  variant_id: v.id,
  selection: selOf(v),
  available: v.availability?.available === true,
  price: { amount: v.price?.amount, currency: v.price?.currency },
  checkout_url: v.checkout_url ?? null,
  url: v.url ?? null,
  seller: v.seller ? { name: v.seller.name, domain: v.seller.domain } : null,
  product_id: productId,
});
const imageOf = (p: any): string | null => {
  const m = (p.media ?? []).find((x: any) => x.type === 'image') ?? (p.media ?? [])[0];
  return m?.type === 'image' ? m.url : m?.preview?.url ?? null;
};
export const toCandidate = (p: any, via: Candidate['via'][number]): Candidate => {
  const v = p.variants?.[0];
  return {
    product_id: p.id, title: p.title, seller: v?.seller?.name ?? '', seller_domain: v?.seller?.domain ?? '',
    price: v?.price ?? null, available: v?.availability?.available ?? null, image: imageOf(p), url: v?.url ?? null,
    options: (p.options ?? []).map((o: any) => ({ name: o.name, values: (o.values ?? []).map((x: any) => x.label) })),
    condition: v?.condition ?? [], // seller-specific (variant) rating only: the product-level rating aggregates every seller of a universal product, so it says nothing about THIS store
    rating: v?.rating ? { value: v.rating.value, count: v.rating.count } : null, via: [via],
  };
};

// available:false => also return items that cannot be bought right now. ALWAYS set it: we watch out-of-stock things.
const ALL = { available: false };

export async function searchText(query: string, ctx: ShopCtx = SHOP.ctx, limit = 12): Promise<Candidate[]> {
  const doc = await shopCall('search_catalog', { catalog: { query, context: ctx, filters: ALL, pagination: { limit } } });
  return (doc.products ?? []).map((p: any) => toCandidate(p, 'text'));
}
/** photo search. imageB64 = raw file bytes in base64 (JPEG/PNG/WebP/AVIF/HEIC), keep under ~3 MiB */
export async function searchPhoto(imageB64: string, mime: string, ctx: ShopCtx = SHOP.ctx, limit = 12): Promise<Candidate[]> {
  const doc = await shopCall('search_catalog', { catalog: { like: [{ image: { content_type: mime, data: imageB64 } }], context: ctx, filters: ALL, pagination: { limit } } });
  return (doc.products ?? []).map((p: any) => toCandidate(p, 'photo'));
}
/** ids: product ids, variant ids, product page URLs, GTINs (1..50) */
export async function lookup(ids: string[], ctx: ShopCtx = SHOP.ctx): Promise<{ products: any[]; notFound: string[] }> {
  const doc = await shopCall('lookup_catalog', { catalog: { ids, context: ctx, filters: ALL } });
  const notFound = (doc.messages ?? []).filter((m: any) => m.code === 'not_found').map((m: any) => String(m.content));
  return { products: doc.products ?? [], notFound };
}
/** `shop` pins ONE seller (seller.domain). Without it Shop returns whichever seller it features for this universal product. */
export async function getProduct(id: string, selected: Selection | null, ctx: ShopCtx = SHOP.ctx, shop?: string | null): Promise<any> {
  const doc = await shopCall('get_product', { catalog: { id, ...(selected?.length ? { selected } : {}), context: ctx, filters: shop ? { ...ALL, shops: [shop] } : ALL } });
  return doc.product;
}

export async function fetchMatrix(productId: string, ctx: ShopCtx = SHOP.ctx, shop?: string | null): Promise<ProductMatrix> {
  const p = await getProduct(productId, null, ctx, shop);
  const v = p.variants?.[0];
  return {
    product_id: p.id, title: p.title,
    seller: { name: v?.seller?.name ?? '', domain: v?.seller?.domain ?? '' },
    currency: v?.price?.currency ?? ctx.currency,
    base_price: v?.price?.amount ?? p.price_range?.min?.amount ?? 0,
    image: imageOf(p), url: v?.url ?? null,
    options: (p.options ?? []).map((o: any) => ({ name: o.name, values: (o.values ?? []).map((x: any) => ({ label: x.label, available: x.available ?? null, exists: x.exists ?? null })) })),
  };
}

/**
 * Bind each selection to the merchant's exact variant. get_product may silently relax the selection, so a variant
 * only counts when it carries EVERY requested {name,label}. Anything else is reported, never substituted.
 */
export async function bindTargets(productId: string, selections: Selection[], ctx: ShopCtx = SHOP.ctx, shop?: string | null): Promise<{ targets: Target[]; problems: string[] }> {
  const targets: Target[] = [];
  const problems: string[] = [];
  await Promise.all(selections.map(async (sel) => {
    try {
      const p = await getProduct(productId, sel, ctx, shop);
      const hit = (p.variants ?? []).find((v: any) => subsetSel(sel, selOf(v)) && (!shop || v.seller?.domain === shop));
      if (!hit) problems.push(`not offered: ${sel.map((o) => `${o.name}=${o.label}`).join(', ')}`);
      else if (!targets.some((t) => t.variant_id === hit.id)) targets.push({ variant_id: hit.id, selection: selOf(hit), product_id: productId, seller: hit.seller?.name, seller_domain: hit.seller?.domain });
    } catch (e: any) {
      problems.push(`lookup failed for ${sel.map((o) => o.label).join('/')}: ${e?.code ?? e?.message}`);
    }
  }));
  targets.sort((a, b) => String(a.variant_id).localeCompare(String(b.variant_id)));
  return { targets, problems };
}

/** One observation for a set of bound variant ids (batched 50 per call). Errors become ok:false, never "out of stock". */
export async function observe(variantIds: string[], ctx: ShopCtx = SHOP.ctx): Promise<Observation> {
  const at = new Date().toISOString();
  try {
    const variants: VariantObs[] = [];
    for (let i = 0; i < variantIds.length; i += 50) {
      const { products } = await lookup(variantIds.slice(i, i + 50), ctx);
      for (const p of products) for (const v of p.variants ?? []) if (variantIds.includes(v.id)) variants.push(toVariantObs(v, p.id));
    }
    return { ok: true, at, variants };
  } catch (e: any) {
    return { ok: false, at, error: { code: e?.code ?? 'error', message: e?.message ?? String(e), retry_after: e?.retryAfter } };
  }
}

/** validate a compiler draft against the real matrix: every {name,label} must exist verbatim (after normalization) and be complete */
export function validateSelections(matrix: ProductMatrix, selections: Selection[]): string[] {
  const errs: string[] = [];
  for (const sel of selections) {
    for (const o of sel) {
      const opt = matrix.options.find((m) => norm(m.name) === norm(o.name));
      if (!opt) errs.push(`option "${o.name}" does not exist; valid options: ${matrix.options.map((m) => m.name).join(', ')}`);
      else if (!opt.values.some((x) => norm(x.label) === norm(o.label))) errs.push(`label "${o.label}" is not a value of "${opt.name}"; valid labels: ${opt.values.map((x) => x.label).join(' | ')}`);
    }
    for (const m of matrix.options) if (!sel.some((o) => norm(o.name) === norm(m.name))) errs.push(`selection ${JSON.stringify(sel)} is missing option "${m.name}"`);
  }
  return [...new Set(errs)].slice(0, 8);
}

/** Other storefronts that may sell the same item: similar-to-anchor search ∪ title search. Caller must verify "same item". */
export async function searchSimilar(anchorId: string, title: string, ctx: ShopCtx = SHOP.ctx, limit = 24): Promise<Candidate[]> {
  const [a, b] = await Promise.all([
    shopCall('search_catalog', { catalog: { like: [{ id: anchorId }], context: ctx, filters: ALL, pagination: { limit } } }).catch(() => ({ products: [] })),
    shopCall('search_catalog', { catalog: { query: title, context: ctx, filters: ALL, pagination: { limit } } }).catch(() => ({ products: [] })),
  ]);
  const out = new Map<string, Candidate>();
  const A = (a.products ?? []).map((p: any) => toCandidate(p, 'similar'));
  const B = (b.products ?? []).map((p: any) => toCandidate(p, 'text'));
  for (let i = 0; i < Math.max(A.length, B.length); i++) for (const c of [A[i], B[i]]) if (c && !out.has(`${c.product_id}@${c.seller_domain}`)) out.set(`${c.product_id}@${c.seller_domain}`, c);
  return [...out.values()];
}
