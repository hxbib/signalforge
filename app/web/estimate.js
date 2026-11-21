import { h, fill, icon, safeUrl, money, moneyShort, clock, postJson, errorText } from './dom.js';

export const ESTIMATE_WAIT_MS = 30000;
const KEY_PAUSE_MS = 1000;

const STATES = [
  ['AL', 'Alabama'], ['AK', 'Alaska'], ['AZ', 'Arizona'], ['AR', 'Arkansas'], ['CA', 'California'], ['CO', 'Colorado'],
  ['CT', 'Connecticut'], ['DE', 'Delaware'], ['DC', 'District of Columbia'], ['FL', 'Florida'], ['GA', 'Georgia'],
  ['HI', 'Hawaii'], ['ID', 'Idaho'], ['IL', 'Illinois'], ['IN', 'Indiana'], ['IA', 'Iowa'], ['KS', 'Kansas'],
  ['KY', 'Kentucky'], ['LA', 'Louisiana'], ['ME', 'Maine'], ['MD', 'Maryland'], ['MA', 'Massachusetts'],
  ['MI', 'Michigan'], ['MN', 'Minnesota'], ['MS', 'Mississippi'], ['MO', 'Missouri'], ['MT', 'Montana'],
  ['NE', 'Nebraska'], ['NV', 'Nevada'], ['NH', 'New Hampshire'], ['NJ', 'New Jersey'], ['NM', 'New Mexico'],
  ['NY', 'New York'], ['NC', 'North Carolina'], ['ND', 'North Dakota'], ['OH', 'Ohio'], ['OK', 'Oklahoma'],
  ['OR', 'Oregon'], ['PA', 'Pennsylvania'], ['RI', 'Rhode Island'], ['SC', 'South Carolina'], ['SD', 'South Dakota'],
  ['TN', 'Tennessee'], ['TX', 'Texas'], ['UT', 'Utah'], ['VT', 'Vermont'], ['VA', 'Virginia'], ['WA', 'Washington'],
  ['WV', 'West Virginia'], ['WI', 'Wisconsin'], ['WY', 'Wyoming'],
];

const isObj = (v) => !!v && typeof v === 'object' && !Array.isArray(v);
const text = (v) => (typeof v === 'string' ? v.trim() : '');
const num = (v) => (typeof v === 'number' && Number.isFinite(v) ? v : null);
const stateName = (code) => (STATES.find(([c]) => c === code) || [code, code])[1];
const absUrl = (v) => (/^https?:\/\//i.test(text(v)) ? safeUrl(text(v)) : null);
const host = (url) => new URL(url).hostname.replace(/^www\./, '');
const memory = { runId: null, open: false, last: null, refocus: null };

export function estimateOf(run) {
  const e = run && run.result && run.result.estimate;
  return isObj(e) ? e : null;
}

export function estimateFrom(body) {
  const looks = (o) => isObj(o) && typeof o.status === 'string' && (o.estimate === true || 'shipping' in o || 'tax' in o || 'region' in o);
  if (looks(body)) return body;
  if (isObj(body) && looks(body.estimate)) return body.estimate;
  if (isObj(body) && isObj(body.result) && looks(body.result.estimate)) return body.result.estimate;
  return null;
}

function regionOf(e) {
  if (!isObj(e.region)) return null;
  const code = text(e.region.state).toUpperCase();
  const name = text(e.region.name) || stateName(code);
  return name ? { code, name, source: text(e.region.source) } : null;
}

function taxOf(e) {
  const t = isObj(e.tax) ? e.tax : null;
  const cents = t ? num(t.cents) : null;
  if (cents === null) return null;
  return { cents, basis: text(t.basis).split(';')[0].trim() || 'state base rate', rate: num(t.rate_pct), asOf: text(t.as_of), source: text(t.source) };
}

function shippingOf(e, currency) {
  const s = isObj(e.shipping) ? e.shipping : {};
  const flat = num(s.cents);
  const over = num(s.threshold_cents);
  let words = null;
  if (s.status === 'free') words = 'free';
  else if (s.status === 'flat' && flat !== null) words = `${money(flat, currency)} flat`;
  else if (s.status === 'free_over' && over !== null) words = `${flat ? `${money(flat, currency)}, ` : ''}free over ${moneyShort(over, currency)}`;
  return { words, quote: words ? text(s.quote) : '', url: absUrl(s.url), note: text(s.note), settled: flat !== null, read: clock(num(s.read_at)), cached: s.cached === true };
}

function parts(run, e) {
  const result = run.result || {};
  const currency = text(e.currency) || result.currency;
  const winners = Array.isArray(result.winners) ? result.winners : [];
  const seller = winners.length > 1 ? text(winners[0] && (winners[0].seller_name || winners[0].seller)) : '';
  const tax = taxOf(e);
  return { currency, seller, region: regionOf(e), tax, taxMoney: tax && money(tax.cents, currency),
    ship: shippingOf(e, currency), total: money(num(e.total_cents), currency) };
}

function summary(p, spoken) {
  const at = p.seller ? ` at ${p.seller}` : '';
  const shipping = `shipping ${p.ship.words || 'not stated'}`;
  const noTax = p.region ? `tax not available for ${p.region.name}` : 'tax needs your state';
  if (p.total) return { lead: `Estimated total${at}`, value: p.total, more: [p.taxMoney ? `tax ${p.taxMoney}${p.region ? ` (${(!spoken && p.region.code) || p.region.name})` : ''}` : null, shipping].filter(Boolean).join(' · ') };
  if (p.taxMoney) return { lead: 'Estimated tax', where: p.region ? ` (${p.region.name})` : '', value: p.taxMoney, more: shipping };
  if (p.ship.words) return { lead: `Shipping${at}`, value: p.ship.words, more: noTax };
  return { lead: 'Tax and shipping', value: 'not estimated', more: p.region ? '' : noTax };
}

export function estimateSentence(run, e = estimateOf(run)) {
  if (!e || e.status !== 'done') return '';
  const s = summary(parts(run, e), true);
  return `${s.lead}${s.where || ''}: ${s.value}${s.more ? `, ${s.more.replace(/ · /g, ', ')}` : ''}. This is an estimate.`;
}

function refocus(root, pick) {
  const want = memory.refocus;
  memory.refocus = null;
  const active = document.activeElement;
  if (!want || (active && active !== document.body && !root.contains(active))) return;
  const node = pick(want);
  if (node) node.focus({ preventScroll: true });
}

function waiting(root, actions, stalled) {
  const tag = h('span', { class: 'est-tag' }, 'Estimate');
  if (!stalled) {
    const line = h('p', { class: 'estimate est-wait', tabindex: '-1' }, tag, h('span', { class: 'spin', 'aria-hidden': 'true' }),
      h('span', { class: 'est-text' }, 'Estimating tax and shipping…'));
    fill(root, line);
    refocus(root, () => line);
    return;
  }
  const again = h('button', { type: 'button', class: 'est-again' }, 'Check again');
  again.addEventListener('click', () => { again.disabled = true; memory.refocus = 'block'; actions.refresh(); });
  fill(root, h('p', { class: 'estimate est-wait' }, tag,
    h('span', { class: 'est-text' }, `The tax and shipping estimate has not arrived after ${Math.round(ESTIMATE_WAIT_MS / 1000)} s.`), again));
  refocus(root, () => again);
}

export function renderEstimate(root, run, actions, view = {}) {
  if (memory.runId !== run.run_id) Object.assign(memory, { runId: run.run_id, open: false, last: null, refocus: null });
  const e = view.estimate === undefined ? estimateOf(run) : view.estimate;
  const held = document.activeElement;
  if (!memory.refocus && held && root.contains(held)) memory.refocus = held.tagName === 'SUMMARY' || held.tagName === 'A' ? 'block' : 'select';
  const was = memory.last;
  memory.last = e ? e.status : null;
  if (!e) { memory.refocus = null; root.replaceChildren(); return; }
  if (e.status === 'running') { waiting(root, actions, view.stalled); return; }

  const done = e.status === 'done';
  const p = parts(run, e);
  const s = done ? summary(p) : { lead: 'Tax and shipping', value: 'unavailable', more: '' };
  const at = p.seller ? ` at ${p.seller}` : '';
  const note = text(e.note);
  const source = p.tax && absUrl(p.tax.source);
  const table = p.tax ? [p.tax.rate !== null ? `Tax rate ${Number(p.tax.rate.toFixed(3))}%` : null,
    p.tax.asOf ? `as of ${p.tax.asOf}` : null, !source && p.tax.source ? `source: ${p.tax.source}` : null].filter(Boolean).join(' · ') : '';

  const msg = h('span', { class: 'est-msg', role: 'status' });
  const select = h('select', { id: 'est-state', class: 'est-select',
    'aria-label': `${p.region ? 'Not your state? Change' : 'Your state? Choose'} the state used for the tax estimate` },
    h('option', { value: '' }, p.region ? 'Change' : 'Choose'),
    STATES.map(([code, name]) => h('option', { value: code, disabled: !!p.region && p.region.code === code }, name)));
  let pending = null;
  let lastKey = null;
  async function send() {
    clearTimeout(pending);
    pending = null;
    const code = select.value;
    if (!code || select.disabled || !select.isConnected || memory.runId !== run.run_id) return;
    select.disabled = true;
    msg.textContent = `Updating the estimate for ${stateName(code)}…`;
    let r;
    try { r = await postJson(`/api/search/${encodeURIComponent(run.run_id)}/estimate`, { state: code }); } catch { r = null; }
    if (memory.runId !== run.run_id) return;
    if (r && r.ok) {
      const doc = estimateFrom(r.body);
      memory.last = 'running';
      memory.refocus = 'select';
      actions.refresh(doc ? { estimate: doc } : undefined);
      return;
    }
    select.disabled = false;
    select.value = '';
    msg.textContent = r ? errorText(r, 'The estimate was not updated') : 'The server could not be reached. Try again.';
  }
  select.addEventListener('pointerdown', () => { lastKey = null; });
  select.addEventListener('keydown', (e) => {
    lastKey = e.key;
    if (!pending) return;
    if (e.key === 'Enter') { e.preventDefault(); send(); }
    if (e.key === 'Escape') { e.preventDefault(); clearTimeout(pending); pending = null; select.value = ''; msg.textContent = ''; }
  });
  select.addEventListener('blur', () => { if (pending) send(); });
  select.addEventListener('change', () => {
    clearTimeout(pending);
    pending = null;
    if (!select.value) { msg.textContent = ''; return; }
    if (lastKey === null || lastKey === 'Enter' || lastKey === ' ') { send(); return; }
    msg.textContent = `${stateName(select.value)} — updating when you stop, or press Enter.`;
    pending = setTimeout(send, KEY_PAUSE_MS);
  });

  const details = h('details', { class: 'estimate est' },
    h('summary', null,
      h('span', { class: 'est-tag' }, 'Estimate'),
      h('span', { class: 'est-sum' }, s.lead, s.where ? h('span', { class: 'est-sum-more' }, s.where) : null, ': ', h('strong', null, s.value),
        s.more ? h('span', { class: 'est-sum-more' }, ` · ${s.more}`) : null),
      h('span', { class: 'est-toggle' }, h('span', { class: 'est-toggle-word' }, 'Details'), icon('chev'))),
    h('div', { class: 'est-body' },
      done ? h('ul', { class: 'est-lines' },
        h('li', null, p.taxMoney
          ? [`Estimated tax (${p.region ? `${p.region.name}, ` : ''}${p.tax.basis}): `, h('strong', null, p.taxMoney)]
          : p.region ? `Estimated tax (${p.region.name}): not available` : 'Estimated tax: not estimated — choose your state below'),
        h('li', null, p.ship.words
          ? [`Shipping${at}: ${p.ship.words}`, p.ship.quote ? [' — ', h('span', { class: 'est-quote' }, `“${p.ship.quote}”`)] : null]
          : `Shipping${at}: not stated — check at the merchant`,
        p.ship.url ? [' ', h('a', { class: 'est-link', href: p.ship.url, target: '_blank', rel: 'noopener noreferrer' }, 'shipping policy', icon('out'),
          h('span', { class: 'visually-hidden' }, ` on ${host(p.ship.url)} (opens in a new tab)`))] : null,
        p.ship.read ? [' ', h('span', { class: 'est-read' }, '(read ', p.ship.read, p.ship.cached ? ', reading reused)' : ')')] : null),
        p.total ? h('li', { class: 'est-total' }, `Estimated total${at}: `, h('strong', null, p.total)) : null,
      ) : null,
      done && !p.ship.settled && p.ship.note ? h('p', { class: 'est-note' }, p.ship.note) : null,
      note ? h('p', { class: 'est-note' }, note) : null,
      table || source ? h('p', { class: 'est-note' }, table,
        source ? [table ? ' · ' : null, h('a', { class: 'est-link', href: source, target: '_blank', rel: 'noopener noreferrer' }, `tax table: ${host(source)}`, icon('out'),
          h('span', { class: 'visually-hidden' }, ' (opens in a new tab)'))] : null) : null,
      h('p', { class: 'est-state' },
        p.region && p.region.source === 'ip' ? `${p.region.name} was guessed from your network address. ` : null,
        p.region && p.region.source === 'buyer' ? `${p.region.name} is the state you chose. ` : null,
        h('label', { for: 'est-state' }, p.region ? 'Not your state?' : 'Your state?'), ' ', select, ' ', msg)));
  details.open = memory.open;
  details.addEventListener('toggle', () => { memory.open = details.open; });
  fill(root, details);

  if (was === 'running' && actions.announce) actions.announce(done ? estimateSentence(run, e) : 'The tax and shipping estimate is unavailable.');
  refocus(root, (want) => (want === 'select' && details.open ? select : details.querySelector('summary')));
}
