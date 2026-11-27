/* PrinterOk (3D HUB AI OS engine) — SPA (no build step). All dynamic text goes through esc(); URLs through safeUrl(). */
'use strict';

// ───────────── helpers ─────────────
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const safeUrl = (u) => { u = String(u || ''); return (/^https?:\/\//i.test(u) || (/^\/[^/]/.test(u))) ? u : '#'; };
const uah = (k) => k == null ? '—' : (k / 100).toLocaleString('uk-UA', { minimumFractionDigits: k % 100 ? 2 : 0, maximumFractionDigits: 2 }) + ' грн';
const hours = (s) => s == null ? '—' : (s / 3600).toLocaleString('uk-UA', { maximumFractionDigits: 1 }) + ' год';
const fmtDate = (s) => s ? new Date(s).toLocaleString('uk-UA', { dateStyle: 'short', timeStyle: 'short' }) : '';
const app = () => $('#app');

const S = { me: null, opts: null, cats: [], providers: [], catName: {} };

async function api(method, path, body, { raw = false, quiet = false } = {}) {
  const init = { method, headers: { 'X-Hub-Client': '1' }, credentials: 'same-origin' };
  if (body instanceof FormData) init.body = body;
  else if (body !== undefined) { init.headers['Content-Type'] = 'application/json'; init.body = JSON.stringify(body); }
  const res = await fetch('/api/v1' + path, init);
  if (raw) return res;
  let data = null;
  try { data = await res.json(); } catch { /* empty */ }
  if (!res.ok) {
    let msg = data?.detail ?? `Помилка ${res.status}`;
    if (Array.isArray(msg)) msg = msg.map((d) => `${(d.loc || []).slice(-1)[0]}: ${d.msg}`).join('; ');
    if (!quiet) toast(msg, true);
    const err = new Error(msg); err.status = res.status; throw err;
  }
  return data;
}
const GET = (p, o) => api('GET', p, undefined, o);
const POST = (p, b, o) => api('POST', p, b ?? {}, o);
const PATCH = (p, b, o) => api('PATCH', p, b ?? {}, o);
const DEL = (p, o) => api('DELETE', p, undefined, o);

function toast(msg, err = false) {
  const t = document.createElement('div');
  t.className = 'toast' + (err ? ' err' : '');
  t.textContent = msg;
  $('#toasts').appendChild(t);
  setTimeout(() => t.remove(), err ? 6000 : 3000);
}

function modal(title, html, onMount) {
  const bg = document.createElement('div');
  bg.className = 'modal-bg';
  bg.innerHTML = `<div class="modal" role="dialog" aria-modal="true"><header><h3>${esc(title)}</h3>
    <button class="btn ghost iconbtn" data-close aria-label="Закрити">✕</button></header>${html}</div>`;
  const close = () => bg.remove();
  bg.addEventListener('click', (e) => { if (e.target === bg || e.target.closest('[data-close]')) close(); });
  document.addEventListener('keydown', function k(e) { if (e.key === 'Escape') { close(); document.removeEventListener('keydown', k); } });
  document.body.appendChild(bg);
  onMount?.(bg.querySelector('.modal'), close);
  return close;
}

const ACC = {
  UNKNOWN: ['Даних недостатньо', 'bad'],
  ROUGH_ESTIMATE: ['Приблизна оцінка', 'warn'],
  PROFILE_ESTIMATE: ['Оцінка за профілем друку', 'info'],
  SLICED_ESTIMATE: ['За даними слайсингу', 'info'],
  MANUALLY_CONFIRMED: ['Підтверджено менеджером', 'ok'],
  ACCEPTED_QUOTE: ['Погоджена ціна', 'ok'],
};
const MODE = {
  FIXED_PRICE: 'Фіксована ціна', AUTOMATIC_ESTIMATE: 'Автоматичний розрахунок', CATEGORY_RATE: 'Тариф категорії',
  MANUAL_QUOTE: 'Ручний прорахунок', CUSTOMER_SPECIFIC_PRICE: 'Індивідуальна ціна', WHOLESALE_PRICE: 'Оптова ціна', CONSIGNMENT_PRICE: 'Ціна під реалізацію',
};
function accBadge(acc, mode) {
  if (mode === 'FIXED_PRICE' && acc === 'MANUALLY_CONFIRMED') return '<span class="badge ok">Фіксована ціна</span>';
  const [l, c] = ACC[acc] || [acc, ''];
  return `<span class="badge ${c}" title="Рівень точності ціни">${esc(l)}</span>`;
}
const LIC = {
  VERIFIED_COMMERCIAL: ['Комерційна ліцензія ✓', 'ok'], COMMERCIAL_LICENSE_REQUIRED: ['Потрібна комерційна ліцензія', 'warn'],
  PERSONAL_USE_ONLY: ['Лише особисте використання', 'warn'], UNKNOWN: ['Ліцензія не перевірена', ''], EXPIRED: ['Ліцензія прострочена', 'bad'],
  RESTRICTED: ['Обмежено', 'bad'], CUSTOMER_DECLARED: ['Права заявлені клієнтом', 'info'],
};
const licBadge = (s) => { if (!s) return ''; const [l, c] = LIC[s] || [s, '']; return `<span class="badge ${c}">${esc(l)}</span>`; };
const RIGHT = { ALLOWED: ['дозволено', 'ok'], NOT_ALLOWED: ['заборонено', 'bad'], UNKNOWN: ['не перевірено', ''] };
const rightBadge = (r) => { const [l, c] = RIGHT[r] || RIGHT.UNKNOWN; return `<span class="badge ${c}">${l}</span>`; };
const TYPE = { READY_PRODUCT: 'Готовий виріб', EXTERNAL_MODEL: 'Модель для друку', CUSTOM_MODEL: 'Індивідуальне', CUSTOMER_UPLOADED_MODEL: 'Ваш файл' };
const STATUS_CLS = { NEW: 'accent', ACCEPTED: 'info', PRICING: 'warn', NEEDS_CLARIFICATION: 'bad', PRICED: 'info', AGREED: 'ok', IN_PRODUCTION: 'info', READY: 'ok', CANCELLED: '' };
const statusBadge = (s, label) => `<span class="badge ${STATUS_CLS[s] || ''}">${esc(label || s)}</span>`;

function qtyInput(value = 1, name = 'qty') {
  return `<span class="qty"><button type="button" data-act="dec" aria-label="Менше">−</button><input type="number" name="${name}" min="1" max="100000" value="${Number(value) || 1}" aria-label="Кількість"><button type="button" data-act="inc" aria-label="Більше">+</button></span>`;
}
const qtyOf = (el) => Math.max(1, Math.min(100000, parseInt($('.qty input', el)?.value, 10) || 1));

// ───────────── router ─────────────
const routes = [];
function route(pattern, handler, opts = {}) {
  const keys = [];
  const re = new RegExp('^' + pattern.replace(/:(\w+)/g, (_, k) => { keys.push(k); return '([^/]+)'; }) + '/?$');
  routes.push({ re, keys, handler, ...opts });
}
const here = () => location.pathname + location.search;
if ('scrollRestoration' in history) history.scrollRestoration = 'manual';

// Return URLs must be an internal SPA route of this site — never another origin (no open redirect).
function safeInternal(url) {
  if (typeof url !== 'string' || !url.startsWith('/') || url.startsWith('//') || /[\\\s]/.test(url)) return null;
  let u;
  try { u = new URL(url, location.origin); } catch { return null; }
  if (u.origin !== location.origin || /^\/(api|media|static)\//.test(u.pathname)) return null;
  if (!routes.some((r) => r.re.test(u.pathname))) return null;
  return u.pathname + u.search;
}

// ── per-history-entry view state: scroll, loaded catalog pages, clicked card, typed values ──
// Only fields inside [data-persist] are restored: server state (cart, favourites) is always re-read from the API.
function eachField(fn) {
  const seen = {};
  $$('[data-persist] input, [data-persist] select, [data-persist] textarea', app()).forEach((el) => {
    if (['password', 'file', 'hidden', 'submit', 'button'].includes(el.type)) return;
    const base = `${el.closest('[data-key]')?.dataset.key || el.closest('form')?.id || ''}|${el.name || el.dataset.opt || ''}`;
    seen[base] = (seen[base] ?? -1) + 1;
    fn(el, `${base}|${seen[base]}`);
  });
}
function snapshotFields() {
  const out = {};
  eachField((el, k) => { out[k] = (el.type === 'checkbox' || el.type === 'radio') ? el.checked : el.value; });
  return out;
}
function restoreFields(map) {
  if (!map) return;
  eachField((el, k) => {
    if (!(k in map)) return;
    if (el.type === 'checkbox' || el.type === 'radio') el.checked = !!map[k]; else el.value = map[k];
  });
}
S.view = { pages: 1, anchor: null, restore: null };
let rendering = false;
function saveView() {
  if (rendering) return;
  history.replaceState({ ...(history.state || {}), scroll: Math.round(window.scrollY), fields: snapshotFields(), pages: S.view.pages, anchor: S.view.anchor }, '');
}
let saveTimer = null;
const saveSoon = () => { clearTimeout(saveTimer); saveTimer = setTimeout(saveView, 150); };
window.addEventListener('scroll', saveSoon, { passive: true });
document.addEventListener('input', saveSoon);
document.addEventListener('change', saveSoon);

// ── unsaved-changes guard (admin editors) ──
const guard = { dirty: false, save: null, url: null, state: null };
function guardPage(el, save) {
  Object.assign(guard, { dirty: false, save, url: here(), state: history.state });
  const mark = (e) => { if (!e.target.closest('[data-noguard]')) guard.dirty = true; };
  el.addEventListener('input', mark);
  el.addEventListener('change', mark);
}
const markSaved = () => { guard.dirty = false; };
function guardBlocks(proceed) {
  if (!guard.dirty) return false;
  modal('Незбережені зміни', `<p>На цій сторінці є зміни, які ще не збережено.</p>
    <div style="display:flex;flex-direction:column;gap:8px;margin-top:12px">
      ${guard.save ? '<button class="btn primary" data-g="save">Зберегти та повернутися</button>' : ''}
      <button class="btn danger" data-g="leave">Повернутися без збереження</button>
      <button class="btn ghost" data-g="stay">Продовжити редагування</button></div>`, (m, close) => {
    m.addEventListener('click', async (e) => {
      const b = e.target.closest('[data-g]'); if (!b) return;
      if (b.dataset.g === 'stay') return close();
      if (b.dataset.g === 'save') {
        b.disabled = true;
        try { await guard.save(); } catch { b.disabled = false; return; } // API errors are already shown as a toast
      }
      guard.dirty = false; close(); proceed();
    });
  });
  return true;
}
window.addEventListener('beforeunload', (e) => { if (guard.dirty) { e.preventDefault(); e.returnValue = ''; } });

function go(url, replace = false) {
  const target = safeInternal(url) || '/';
  if (!replace && guardBlocks(() => go(target))) return;
  if (!replace) { clearTimeout(saveTimer); saveView(); }
  history[replace ? 'replaceState' : 'pushState']({ from: replace ? history.state?.from : here() }, '', target);
  render();
}
let skipGuardOnce = false;
window.addEventListener('popstate', () => {
  if (guard.dirty && !skipGuardOnce) {
    history.pushState(guard.state, '', guard.url); // undo the browser's step back until the user decides
    guardBlocks(() => { skipGuardOnce = true; history.back(); });
    return;
  }
  skipGuardOnce = false;
  render({ restore: true });
});
document.addEventListener('click', (e) => {
  if (!e.target.closest('details.usermenu')) $$('details.usermenu[open]').forEach((d) => { d.open = false; });
  const a = e.target.closest('a[href]');
  if (!a || a.target || a.hasAttribute('download') || e.metaKey || e.ctrlKey || e.shiftKey || e.button) return;
  const url = new URL(a.href, location.href);
  if (url.origin !== location.origin || url.pathname.startsWith('/api/') || url.pathname.startsWith('/media/')) return;
  e.preventDefault();
  if (a.hasAttribute('data-back') && a.dataset.hist === '1') { history.back(); return; } // previous entry IS the source page
  S.view.anchor = a.closest('[data-key]')?.dataset.key || null;
  go(url.pathname + url.search);
});

// ── BackNavigation: "← Назад до …" + breadcrumbs. Label depends on where the user came from. ──
S.pageTitles = {}; // admin.js registers its section titles here
function sourceLabel(url) {
  const u = new URL(url, location.origin), p = u.pathname, qs = u.searchParams;
  const seg = p.split('/').filter(Boolean);
  if (p === '/admin') return 'Назад до адмінпанелі';
  if (p.startsWith('/admin/')) {
    if (p === '/admin/model-quotes' && qs.get('id')) return 'Назад до заявки';
    if (/^\/admin\/products\/\d+$/.test(p)) return 'Назад до товару';
    const t = S.pageTitles[p];
    return t ? `Назад до розділу «${t}»` : 'Назад до адмінпанелі';
  }
  if (p === '/supplier') return qs.get('id') ? 'Назад до заявки' : 'Назад до кабінету постачальника';
  if (p === '/my-collections') return qs.get('tab') === 'col' ? 'Назад до колекції' : 'Назад до обраного';
  if (p === '/print-request') return 'Назад до заявки';
  if (p === '/print-calculator') return 'Назад до калькулятора';
  if (p.startsWith('/products/')) return 'Назад до товару';
  if (p === '/models/import') return 'Назад до імпорту моделі';
  if (p === '/models/upload') return 'Назад до завантаження моделі';
  if (p === '/drops') return 'Назад до актуального';
  if (/^\/drops\/\d+$/.test(p)) return 'Назад до актуальної партії';
  if (p.startsWith('/drops/')) return 'Назад до моделі партії';
  if (p === '/' || p.startsWith('/models')) {
    if (seg.length === 3 && seg[0] === 'models') return 'Назад до моделі';
    if (qs.get('q')) return 'Назад до результатів пошуку';
    const c = qs.get('category');
    if (c) return `Назад до категорії «${S.catName[c] || c}»`;
    return p === '/' ? 'Назад до каталогу' : 'Назад до моделей';
  }
  return 'Назад';
}
function crumbsHTML(list) {
  return `<ol class="crumbs">${list.map(([h, l], i) => (i === list.length - 1 || !h)
    ? `<li><span aria-current="page" title="${esc(l)}">${esc(l)}</span></li>`
    : `<li><a href="${esc(h)}">${esc(l)}</a></li>`).join('')}</ol>`;
}
function backNav({ fallback = '/', label = null, crumbs = null } = {}) {
  const from = safeInternal(history.state?.from);
  const useFrom = !!from && from !== here();
  const href = useFrom ? from : (safeInternal(fallback) || '/');
  const text = useFrom ? sourceLabel(from) : (label || sourceLabel(href));
  return `<nav class="backnav" aria-label="Навігація сторінкою">
    <a class="backbtn" href="${esc(href)}" data-back ${useFrom ? 'data-hist="1"' : ''}><span class="arr" aria-hidden="true">←</span>${esc(text)}</a>
    ${crumbs?.length ? crumbsHTML(crumbs) : ''}</nav>`;
}

let renderSeq = 0;
async function render({ restore = false } = {}) {
  const seq = ++renderSeq;
  const saved = restore ? { ...(history.state || {}) } : null; // captured before anything can overwrite it
  rendering = true;
  S.view = { pages: 1, anchor: saved?.anchor || null, restore: saved };
  Object.assign(guard, { dirty: false, save: null });
  const path = location.pathname;
  renderNav();
  const done = () => { if (seq === renderSeq) rendering = false; };
  for (const r of routes) {
    const m = path.match(r.re);
    if (!m) continue;
    const params = Object.fromEntries(r.keys.map((k, i) => [k, decodeURIComponent(m[i + 1])]));
    if (r.role && S.me?.user.role !== r.role && !(r.role === 'supplier' && S.me?.user.role === 'admin')) {
      app().innerHTML = `<div class="empty"><b>🔒</b>${S.me?.user.is_guest ? `Потрібен вхід ${r.role === 'admin' ? 'адміністратора' : 'постачальника'}.`
        : `Ваш обліковий запис не має прав ${r.role === 'admin' ? 'адміністратора' : 'постачальника'}.`}<br><br>
        ${S.me?.user.is_guest ? `<a class="btn primary" href="/login?next=${encodeURIComponent(path)}">Увійти</a>` : '<a class="btn" href="/">На головну</a>'}</div>`;
      done();
      return;
    }
    if (!restore) window.scrollTo(0, 0);
    app().onclick = null; app().onchange = null; // page-scoped delegated handlers
    try { await r.handler(params, new URLSearchParams(location.search), () => seq === renderSeq); }
    catch (e) { if (seq === renderSeq) app().innerHTML = `<div class="empty"><b>⚠️</b>${esc(e.message)}</div>`; }
    if (seq === renderSeq && saved) {
      restoreFields(saved.fields);
      await new Promise((res) => requestAnimationFrame(() => requestAnimationFrame(res)));
      window.scrollTo(0, saved.scroll || 0);
      const card = saved.anchor && app().querySelector(`[data-key="${CSS.escape(saved.anchor)}"]`);
      if (card) {
        const rc = card.getBoundingClientRect();
        if (rc.bottom < 60 || rc.top > window.innerHeight) card.scrollIntoView({ block: 'center' });
      }
    }
    done();
    return;
  }
  app().innerHTML = '<div class="empty"><b>404</b>Сторінку не знайдено. <a href="/">На головну</a></div>';
  done();
}

async function refreshMe() { S.me = await GET('/me'); renderNav(); }

const ROLE_LABEL = { admin: 'Адміністратор', supplier: 'Постачальник', customer: 'Покупець' };
function renderNav() {
  if (!S.me) return;
  const p = location.pathname;
  const u = S.me.user;
  const role = u.role;
  const items = [['/', 'Готові вироби'], ['/drops', 'Актуальне'], ['/models', 'Моделі для друку'], ['/models/upload', 'Свій файл'], ['/print-calculator', 'Калькулятор']];
  if (role === 'supplier' || role === 'admin') items.push(['/supplier', 'Постачальник']);
  const active = (h) => h === '/' ? (p === '/' || p.startsWith('/products')) : (p === h || (p.startsWith(h + '/') && !(h === '/models' && p === '/models/upload')));
  $('#nav').innerHTML = items.map(([h, l]) => `<a href="${h}" class="${active(h) ? 'active' : ''}">${l}</a>`).join('');
  $('#top-actions').innerHTML = `
    ${role === 'admin' ? `<a class="btn sm admin-btn" href="/admin" title="Адмінпанель — керування магазином" aria-label="Адмінпанель"><span aria-hidden="true">⚙</span><span class="hide-sm">Адмінпанель</span></a>` : ''}
    <a class="btn ghost sm" href="/my-collections" title="Обране та колекції" aria-label="Обране"><span class="heart on">♥</span>${S.me.favorites_count ? `<span class="pill-count">${S.me.favorites_count}</span>` : ''}</a>
    <a class="btn sm ${p === '/print-request' ? 'dark' : ''}" href="/print-request">Заявка${S.me.cart_count ? `<span class="pill-count">${S.me.cart_count}</span>` : ''}${S.me.unread ? ' 🔔' : ''}</a>
    ${u.is_guest ? '<a class="btn ghost sm" href="/login">Увійти</a>' : `<details class="usermenu"><summary class="btn ghost sm" aria-label="Профіль">👤<span class="hide-sm">${esc((u.name || '').split(' ')[0] || 'Профіль')}</span></summary>
      <div class="menu"><div class="who"><b>${esc(u.name || '')}</b><div class="muted">${esc(u.email || '')}</div><span class="badge ${role === 'admin' ? 'accent' : ''}">${ROLE_LABEL[role] || role}</span></div>
        ${role === 'admin' ? '<a class="accent" href="/admin">⚙ Керування магазином</a>' : ''}
        ${role === 'admin' || role === 'supplier' ? '<a href="/supplier">Кабінет постачальника</a>' : ''}
        <a href="/print-request">Мої заявки</a><a href="/my-collections">Обране та колекції</a>
        <button type="button" id="logout">Вийти</button></div></details>`}`;
  $('#logout')?.addEventListener('click', async () => { await POST('/auth/logout'); await refreshMe(); go('/'); });
}

// ───────────── global delegated actions ─────────────
document.addEventListener('click', async (e) => {
  const b = e.target.closest('[data-act]');
  if (!b) return;
  const act = b.dataset.act;
  if (act === 'inc' || act === 'dec' || act === 'dec0') {
    const inp = b.parentElement.querySelector('input');
    const min = act === 'dec0' || inp.min === '0' ? 0 : 1;
    inp.value = Math.max(min, (parseInt(inp.value, 10) || 0) + (act === 'inc' ? 1 : -1));
    inp.dispatchEvent(new Event('change', { bubbles: true }));
    return;
  }
  if (act === 'fav') {
    e.preventDefault();
    const body = b.dataset.type === 'READY_PRODUCT' ? { item_type: 'READY_PRODUCT', product_id: +b.dataset.id } : { item_type: 'EXTERNAL_MODEL', model_id: +b.dataset.id };
    const r = await POST('/favorites', body);
    b.querySelector('.heart')?.classList.toggle('on', r.favorite);
    b.setAttribute('aria-pressed', r.favorite);
    toast(r.favorite ? 'Додано в обране' : 'Прибрано з обраного');
    refreshMe();
    return;
  }
  if (act === 'add-product' || act === 'add-model') {
    e.preventDefault();
    const card = b.closest('[data-card]') || document;
    const body = act === 'add-product' ? { item_type: 'READY_PRODUCT', product_id: +b.dataset.id, qty: qtyOf(card) }
      : { item_type: 'EXTERNAL_MODEL', model_id: +b.dataset.id, qty: qtyOf(card) };
    await POST('/cart/items', body);
    toast(`Додано до заявки (${body.qty} шт.)`);
    refreshMe();
    return;
  }
  if (act === 'quick-estimate') {
    e.preventDefault();
    const card = b.closest('[data-card]');
    const out = $('.est', card);
    out.innerHTML = '<span class="muted small">Рахуємо…</span>';
    const r = await POST('/estimates', { item_type: 'EXTERNAL_MODEL', model_id: +b.dataset.id, qty: qtyOf(card) });
    out.innerHTML = r.unit_price_kop != null
      ? `<div><span class="price">${uah(r.unit_price_kop)}</span> <span class="muted small">/ шт · разом ${uah(r.total_price_kop)}</span></div>${accBadge(r.accuracy, r.mode)}`
      : `<div class="small">${accBadge('UNKNOWN')} ${esc(r.manual_reasons?.[0] || '')}</div>
         <button class="btn sm" data-act="ask-quote" data-id="${b.dataset.id}">Запит на прорахунок</button>`;
    return;
  }
  if (act === 'ask-quote') {
    e.preventDefault();
    const card = b.closest('[data-card]');
    requestModal([{ item_type: 'EXTERNAL_MODEL', model_id: +b.dataset.id, qty: card ? qtyOf(card) : 1, options: {} }]);
  }
});
document.addEventListener('change', (e) => {
  // any change of quantity invalidates a shown quick estimate in that card
  if (e.target.matches('.qty input')) { const card = e.target.closest('[data-card]'); const est = card && $('.est', card); if (est) est.innerHTML = ''; }
});

// ───────────── shared components ─────────────
function heartBtn(type, id, on) {
  return `<button class="btn iconbtn" data-act="fav" data-type="${type}" data-id="${id}" aria-pressed="${!!on}" aria-label="В обране"><span class="heart ${on ? 'on' : ''}">♥</span></button>`;
}

// Colour swatches. Hex values are validated on the server (#RRGGBB) and re-checked here before going into style="".
const HEX_RE = /^#[0-9a-fA-F]{6}$/;
function swatchBg(c) {
  const stops = [c.hex, ...(c.gradient || [])].filter((h) => HEX_RE.test(h || ''));
  if (stops.length > 1) return `linear-gradient(135deg, ${stops.join(', ')})`;
  return stops[0] || 'repeating-linear-gradient(45deg, #ccc 0 4px, #eee 4px 8px)';
}
const swatch = (c, cls = '') => `<span class="sw ${cls}" style="background:${swatchBg(c)}" title="${esc(c.name || '')}" aria-hidden="true"></span>`;

// ProductCard — the ONE card template for every catalog-like list (ready goods, models, favourites, collections, search).
// Fixed 1:1 photo box (object-fit: contain, nothing cropped or stretched), 2-line title, actions pinned to the bottom.
// edit: admin-only link to the item's editor (pencil in the photo's bottom-left corner).
function ProductCard({ key, href, img, alt, external = false, noimg = '<b>📦</b>', status = '', fav = '', title, meta = '', middle = '', foot = '', edit = '' }) {
  return `<article class="card pcard" data-card data-key="${esc(key)}">
    <div class="media-wrap"><a class="media" href="${esc(href)}" tabindex="-1" aria-hidden="true">${img
      ? `<img src="${esc(safeUrl(img))}" alt="${esc(alt || title)}" loading="lazy" decoding="async"${external ? ' referrerpolicy="no-referrer"' : ''}>`
      : `<div class="noimg"><div>${noimg}</div></div>`}</a>
      ${status ? `<span class="tl">${status}</span>` : ''}${fav ? `<span class="tr">${fav}</span>` : ''}
      ${edit ? `<a class="btn sm admin-edit" href="${esc(edit)}" title="Редагувати в адмінпанелі">✎ Редагувати</a>` : ''}</div>
    <div class="body">
      <a class="title" href="${esc(href)}" title="${esc(title)}">${esc(title)}</a>
      <div class="meta" title="${esc(meta)}">${esc(meta)}</div>
      ${middle}
      <div class="foot-actions">${foot}</div>
    </div></article>`;
}
const gridHTML = (cards, id = '') => `<div class="cq"><div class="pgrid"${id ? ` id="${id}"` : ''} data-persist>${cards}</div></div>`;
const isAdmin = () => S.me?.user.role === 'admin';
const stockBadge = (p) => p.stock > 0 ? '<span class="badge ok">В наявності</span>' : '<span class="badge">Під замовлення</span>';

function productCard(p, favIds) {
  return ProductCard({
    key: 'p' + p.id, href: `/products/${p.id}`, img: (p.images || [])[0], title: p.title, status: stockBadge(p),
    fav: heartBtn('READY_PRODUCT', p.id, favIds?.has('p' + p.id)), meta: S.catName[p.category_slug] || '',
    middle: `<div class="row"><span class="price">${p.price_kop != null ? uah(p.price_kop) : 'Ціна за запитом'}</span></div>`,
    foot: `<div class="actions">${qtyInput(1)}<button class="btn primary sm" data-act="add-product" data-id="${p.id}">До заявки</button></div>`,
    edit: isAdmin() ? `/admin/products/${p.id}` : '',
  });
}

function modelCard(m, favIds) {
  const link = `/models/${encodeURIComponent(m.provider_id)}/${encodeURIComponent(m.external_id)}`;
  const priceLine = m.price_kop != null ? `<span class="price">${uah(m.price_kop)}</span> <span class="badge ok">Встановлена ціна</span>`
    : m.profiles_count ? '<span class="badge info">Є дані друку — авторозрахунок</span>' : '<span class="badge">Ціна — після прорахунку</span>';
  const cats = (m.categories || []).map((c) => S.catName[c] || c).join(', ');
  return ProductCard({
    key: 'm' + m.id, href: link, img: (m.images || [])[0], external: true, title: m.title,
    noimg: `<b>🧊</b>${m.images_hidden ? 'Фото приховано: дозвіл не підтверджено' : 'Немає дозволеного прев\'ю'}`,
    status: `<span class="badge">${esc(m.provider_name)}</span>`, fav: heartBtn('EXTERNAL_MODEL', m.id, favIds?.has('m' + m.id)),
    meta: `${m.author ? 'Автор: ' + m.author + ' · ' : ''}${cats}`,
    middle: `<div class="badges">${licBadge(m.commercial_license_status)}${m.is_published ? '' : '<span class="badge warn">Приватна (на перевірці)</span>'}</div>
      <div class="swatches" ${m.has_palette ? `aria-label="Доступні кольори: ${esc((m.palette_preview || []).map((c) => c.name).join(', '))}"` : ''}>${(m.palette_preview || []).map((c) => swatch(c)).join('')}${m.has_palette && !(m.palette_preview || []).length ? '<span class="small muted">кольори тимчасово недоступні</span>' : ''}</div>
      <div class="row">${priceLine}</div><div class="est"></div>`,
    foot: `<div class="actions">${qtyInput(1)}<button class="btn sm" data-act="quick-estimate" data-id="${m.id}">Прорахувати</button></div>
      <div class="actions">${m.has_palette ? `<a class="btn primary sm" href="${link}">Обрати колір</a>` : `<button class="btn primary sm" data-act="add-model" data-id="${m.id}">До заявки</button>`}
        ${m.source_url ? `<a class="btn ghost sm" style="flex:0 0 auto" href="${esc(safeUrl(m.source_url))}" target="_blank" rel="noopener noreferrer" title="Оригінал на ${esc(m.provider_name)}" aria-label="Оригінал">↗</a>` : ''}</div>`,
  });
}

async function favoriteIds() {
  try { const f = await GET('/favorites'); return new Set(f.map((x) => x.product_id ? 'p' + x.product_id : 'm' + x.model_id)); } catch { return new Set(); }
}

function configFields(d = {}, { withQty = true } = {}) {
  const o = S.opts;
  const sel = (name, pairs, v) => `<select name="${name}">${pairs.map(([k, l]) => `<option value="${esc(k)}" ${k === v ? 'selected' : ''}>${esc(l)}</option>`).join('')}</select>`;
  return `
  <div class="grid2">
    ${withQty ? `<div class="field"><label>Кількість</label>${qtyInput(d.qty || 1)}</div>` : ''}
    <div class="field"><label>Матеріал</label>${sel('material', o.materials.filter((m) => m.available).map((m) => [m.code, m.name]), d.material || 'PLA')}</div>
    <div class="field"><label>Якість / деталізація</label>${sel('quality', Object.entries(o.quality).map(([k, v]) => [k, `${v.label} · шар ${v.layer_height ?? '?'} мм`]), d.quality || 'STANDARD')}</div>
    <div class="field"><label>Міцність</label>${sel('strength', Object.entries(o.strength), d.strength || 'NORMAL')}</div>
    <div class="field"><label>Колір</label><input name="color" maxlength="80" placeholder="напр. бірюзовий / як на фото" value="${esc(d.color || '')}"></div>
    <div class="field"><label>Кількість кольорів</label><input name="colors_count" type="number" min="1" max="16" value="${d.colors_count || 1}"></div>
    <div class="field"><label>Масштаб моделі</label><input name="scale" type="number" step="0.05" min="0.2" max="5" value="${d.scale || 1}"></div>
    <div class="field"><label>Розмір (побажання)</label><input name="size_note" maxlength="120" placeholder="напр. висота 15 см" value="${esc(d.size_note || '')}"></div>
    <div class="field"><label>Постобробка</label>${sel('post_processing', [['NONE', 'Без постобробки'], ['BASIC', 'Базова'], ['PAINT', 'Фарбування']], d.post_processing || 'NONE')}</div>
    <div class="field"><label>Пакування</label>${sel('packaging', [['STANDARD', 'Стандартне'], ['GIFT', 'Подарункове'], ['NONE', 'Без пакування']], d.packaging || 'STANDARD')}</div>
    <div class="field"><label>Бажаний термін</label><input name="desired_date" type="date" value="${esc(d.desired_date || '')}"></div>
  </div>
  <div class="field"><label class="check"><input type="checkbox" name="assembly" ${d.assembly ? 'checked' : ''}> Складання</label></div>
  <div class="field"><label class="check"><input type="checkbox" name="personalization" ${d.personalization ? 'checked' : ''}> Персоналізація (напис, ім'я)</label></div>
  <div class="field"><input name="personalization_text" maxlength="200" placeholder="Текст персоналізації" value="${esc(d.personalization_text || '')}"></div>`;
}
// Palette picker: each allowed colour gets its own quantity → one request line per colour.
function paletteFields(pal) {
  if (!pal.length) return '<div class="notice warn">Зараз немає доступних кольорів для цієї моделі. Спробуйте пізніше або напишіть нам.</div>';
  return `<div class="field"><label>Кольори та кількість</label><div class="palette">${pal.map((c) => `
    <div class="pc" data-pc="${c.id}" data-name="${esc(c.name)}" data-key="pc${c.id}">${swatch(c, 'lg')}
      <div class="pcn"><b>${esc(c.name)}</b><span class="small muted">${esc(c.material_code)}${c.effect !== 'NONE' ? ' · ' + esc(c.effect_label) : ''}${c.surcharge_kop ? ` · +${uah(c.surcharge_kop)}/шт` : ''}</span></div>
      <span class="qty"><button type="button" data-act="dec0" aria-label="Менше">−</button><input type="number" name="cq" min="0" max="100000" value="0" aria-label="Кількість: ${esc(c.name)}"><button type="button" data-act="inc" aria-label="Більше">+</button></span>
    </div>`).join('')}</div><p class="small muted" style="margin:6px 0 0">Показано лише кольори, які зараз є в наявності для цієї моделі.</p></div>`;
}

function readOptions(form) {
  const f = new FormData(form);
  const o = {};
  for (const k of ['material', 'quality', 'strength', 'color', 'size_note', 'post_processing', 'packaging', 'desired_date', 'personalization_text']) {
    const v = f.get(k); if (v != null && v !== '') o[k] = v;
  }
  o.colors_count = parseInt(f.get('colors_count'), 10) || 1;
  o.scale = f.get('scale') || '1';
  o.assembly = !!f.get('assembly');
  o.personalization = !!f.get('personalization');
  return o;
}
function optsSummary(o = {}) {
  const parts = [o.material, S.opts?.quality?.[o.quality]?.label, o.strength === 'REINFORCED' ? 'посилена' : null,
    o.scale && String(o.scale) !== '1' ? `масштаб ×${o.scale}` : null, o.color, o.colors_count > 1 ? `${o.colors_count} кольори` : null,
    o.size_note, o.post_processing === 'PAINT' ? 'фарбування' : o.post_processing === 'BASIC' ? 'постобробка' : null,
    o.packaging === 'GIFT' ? 'подарункове пакування' : null, o.assembly ? 'складання' : null, o.personalization ? 'персоналізація' : null];
  return parts.filter(Boolean).map(esc).join(' · ');
}
// Ready products have no print parameters: show only what the customer actually chose.
const itemOpts = (i) => i.item_type === 'READY_PRODUCT'
  ? optsSummary({ color: i.options?.color, packaging: i.options?.packaging, personalization: i.options?.personalization })
  : optsSummary(i.options);

function estimateView(r, { showBreakdown = true } = {}) {
  if (r.unit_price_kop == null) {
    return `<div class="result"><div class="badges">${accBadge('UNKNOWN')}</div>
      <p style="margin-top:8px"><b>Вартість не розраховано автоматично.</b> ${esc((r.manual_reasons || []).join('; '))}</p>
      <p class="small muted">Ми не вигадуємо ціну: менеджер прорахує її вручну. Створіть запит — ціна з'явиться у вашому кабінеті.</p>
      <button class="btn primary" data-ask-manual>Створити запит на прорахунок</button></div>`;
  }
  const lines = (r.lines || []).filter((l) => l.amount_kop !== 0 || ['material', 'machine'].includes(l.code));
  return `<div class="result">
    <div class="badges">${accBadge(r.accuracy, r.mode)}<span class="badge">${esc(MODE[r.mode] || r.mode)}</span>${r.pricing_version ? `<span class="badge">тарифи v${r.pricing_version}</span>` : ''}</div>
    <div style="margin-top:8px"><span class="big">${uah(r.unit_price_kop)}</span> <span class="muted">за шт.</span></div>
    <div>Разом за ${r.qty} шт.: <b>${uah(r.total_price_kop)}</b></div>
    ${r.accuracy !== 'MANUALLY_CONFIRMED' && r.accuracy !== 'ACCEPTED_QUOTE' ? '<p class="small muted" style="margin-top:6px">Це попередній розрахунок, а не остаточна пропозиція. Остаточну ціну підтверджує менеджер.</p>' : ''}
    ${(r.warnings || []).map((w) => `<div class="small" style="color:var(--warn)">⚠ ${esc(w)}</div>`).join('')}
    ${showBreakdown && lines.length ? `<details style="margin-top:8px"><summary>З чого складається ціна</summary><table class="breakdown">
      ${lines.map((l) => `<tr><td>${esc(l.label)}<div class="muted">${esc(l.detail || '')}</div></td><td class="mono">${uah(l.amount_kop)}</td></tr>`).join('')}
      </table>${r.production?.plates ? `<p class="small muted" style="margin-top:6px">Виробництво: ${esc(r.production.grams_total)} г · ${esc(r.production.print_hours)} год друку · столів: ${r.production.plates}</p>` : ''}</details>` : ''}
  </div>`;
}

function requestModal(items, after) {
  const u = S.me.user;
  modal('Запит на прорахунок / заявка', `
    <form id="rq">
      <p class="small muted">Заявка потрапить менеджеру та постачальнику. Позиції без ціни прорахуємо вручну — ціну побачите в кабінеті.</p>
      <div class="grid2">
        <div class="field"><label>Ім'я *</label><input name="contact_name" required maxlength="120" value="${esc(u.is_guest ? '' : u.name || '')}"></div>
        <div class="field"><label>Телефон</label><input name="contact_phone" maxlength="40" value="${esc(u.phone || '')}"></div>
        <div class="field"><label>Telegram</label><input name="contact_telegram" maxlength="60" placeholder="@username" value="${esc(u.telegram || '')}"></div>
        <div class="field"><label>E-mail</label><input name="contact_email" type="email" maxlength="120" value="${esc(u.email || '')}"></div>
      </div>
      ${coopFields()}
      <div class="field"><label>Коментар</label><textarea name="comment" maxlength="2000"></textarea></div>
      <button class="btn primary" type="submit">Надіслати</button>
    </form>`, (m, close) => {
    $('#rq', m).addEventListener('submit', async (e) => {
      e.preventDefault();
      const body = Object.fromEntries(new FormData(e.target));
      body.items = items;
      const r = await POST('/print-requests', body);
      close();
      toast(`Заявку №${r.number} надіслано`);
      await refreshMe();
      after ? after(r) : go('/print-request?sent=' + r.id);
    });
  });
}
function coopFields(d = {}) {
  return `<div class="grid3">
    <div class="field"><label>Тип клієнта</label><select name="customer_type">
      ${[['RETAIL', 'Приватна особа'], ['BUSINESS', 'Бізнес / магазин'], ['WHOLESALE', 'Оптовий клієнт'], ['PARTNER', 'Партнер']].map(([k, l]) => `<option value="${k}" ${d.customer_type === k ? 'selected' : ''}>${l}</option>`).join('')}</select></div>
    <div class="field"><label>Тип співпраці</label><select name="cooperation_type">
      ${[['RETAIL', 'Роздріб'], ['WHOLESALE', 'Опт'], ['CONSIGNMENT', 'Під реалізацію'], ['PARTNER', 'Партнерство']].map(([k, l]) => `<option value="${k}" ${d.cooperation_type === k ? 'selected' : ''}>${l}</option>`).join('')}</select></div>
    <div class="field"><label>Мета</label><select name="purpose">
      ${[['PERSONAL', 'Для себе / подарунок'], ['RESALE', 'Для продажу']].map(([k, l]) => `<option value="${k}" ${d.purpose === k ? 'selected' : ''}>${l}</option>`).join('')}</select></div>
  </div>`;
}

function chipsHTML(active, base, param = 'category') {
  const mk = (slug, name) => {
    const u = new URL(location.href); if (slug) u.searchParams.set(param, slug); else u.searchParams.delete(param); u.searchParams.delete('page');
    return `<a class="chip ${active === slug || (!active && !slug) ? 'on' : ''}" href="${base}${u.search}">${esc(name)}</a>`;
  };
  return `<div class="chips">${mk('', 'Усі')}${S.cats.map((c) => mk(c.slug, c.name)).join('')}</div>`;
}

function switcher(on) {
  return `<div class="switch">
    <a href="/" class="${on === 'ready' ? 'on' : ''}"><span class="ico">🛍️</span><div><b>Готові вироби</b><br><span>В наявності, фіксовані ціни</span></div></a>
    <a href="/models" class="${on === 'models' ? 'on' : ''}"><span class="ico">🧊</span><div><b>Обрати модель для друку</b><br><span>Бібліотеки моделей, прорахунок</span></div></a>
    <a href="/models/upload" class="${on === 'upload' ? 'on' : ''}"><span class="ico">📤</span><div><b>Завантажити власну модель</b><br><span>STL, 3MF, OBJ, STEP, ескізи</span></div></a>
  </div>`;
}

// infinite list helper. Remembers how many pages are loaded (S.view.pages) so "← Назад" can rebuild
// exactly the same list and return to the same card instead of the top of page 1.
async function infinite(container, sentinel, loadPage, renderItem) {
  let page = 1, loading = false, done = false;
  const next = async () => {
    if (loading || done) return;
    loading = true;
    try {
      const res = await loadPage(++page);
      container.insertAdjacentHTML('beforeend', res.items.map(renderItem).join(''));
      S.view.pages = page;
      done = !res.has_more;
      if (done) sentinel.textContent = '';
    } catch { page--; } finally { loading = false; }
  };
  const want = Math.min(S.view.restore?.pages || 1, 50);
  while (page < want && !done) await next(); // restore previously loaded pages before scroll is restored
  if (done) return;
  const io = new IntersectionObserver(async (ents) => {
    if (!ents[0].isIntersecting) return;
    await next();
    if (done) io.disconnect();
  }, { rootMargin: '600px' });
  io.observe(sentinel);
}

// ───────────── pages: ready products ─────────────
route('/', async (_, qs) => {
  const cat = qs.get('category') || '';
  const q = qs.get('q') || '';
  const params = new URLSearchParams({ per_page: 48 }); if (cat) params.set('category', cat); if (q) params.set('q', q);
  const [res, favs] = await Promise.all([GET('/products?' + params), favoriteIds()]);
  const filtered = cat || q;
  const crumbs = [['/', 'Головна'], ['/', 'Готові вироби']];
  if (cat) crumbs.push([q ? `/?category=${encodeURIComponent(cat)}` : null, S.catName[cat] || cat]);
  if (q) crumbs.push([null, `Пошук: «${q}»`]);
  app().innerHTML = `
    ${filtered ? backNav({ fallback: '/', label: 'Назад до всіх виробів', crumbs }) : ''}
    <section class="hero"><div><h1>${cat ? esc(S.catName[cat] || cat) : '3D-друк: готові вироби та моделі на замовлення'}</h1>
      <p>Обирайте готові вироби, моделі з бібліотек для друку або завантажте власний файл — усе в одній заявці з прозорим прорахунком.</p></div>
      ${switcher('ready')}</section>
    <form class="toolbar" id="ps"><div class="search"><input name="q" placeholder="Пошук серед готових виробів" value="${esc(q)}" aria-label="Пошук"></div>
      <button class="btn">Знайти</button></form>
    ${chipsHTML(cat, '/')}
    ${q ? `<p class="small muted">Знайдено: ${res.total}</p>` : ''}
    ${res.items.length ? `${gridHTML(res.items.map((p) => productCard(p, favs)).join(''), 'grid')}<div class="sentinel" id="sent">${res.has_more ? 'Завантаження…' : ''}</div>`
      : '<div class="empty"><b>🛍️</b>Нічого не знайдено</div>'}`;
  $('#ps').addEventListener('submit', (e) => { e.preventDefault(); const v = e.target.q.value.trim(); const u = new URLSearchParams(location.search); v ? u.set('q', v) : u.delete('q'); go('/?' + u); });
  if (res.has_more) await infinite($('#grid'), $('#sent'), (page) => GET('/products?' + new URLSearchParams({ ...Object.fromEntries(params), page })), (p) => productCard(p, favs));
});

route('/products/:id', async ({ id }) => {
  const [p, favs] = await Promise.all([GET('/products/' + id), favoriteIds()]);
  const imgs = p.images || [];
  const catHref = `/?category=${encodeURIComponent(p.category_slug || '')}`;
  app().innerHTML = `${backNav({ fallback: catHref, label: `Назад до категорії «${S.catName[p.category_slug] || 'Каталог'}»`,
      crumbs: [['/', 'Головна'], ['/', 'Готові вироби'], [catHref, S.catName[p.category_slug] || 'Інше'], [null, p.title]] })}
    <div class="detail" data-persist data-key="pd${p.id}">
    <div class="gallery"><div class="main">${imgs[0] ? `<img id="mainimg" src="${esc(safeUrl(imgs[0]))}" alt="${esc(p.title)}">` : '<div class="noimg"><b>📦</b></div>'}</div>
      ${imgs.length > 1 ? `<div class="thumbs">${imgs.map((u, i) => `<img src="${esc(safeUrl(u))}" class="${i ? '' : 'on'}" alt="">`).join('')}</div>` : ''}</div>
    <div class="panel" data-card>
      <div class="badges"><span class="badge">${esc(S.catName[p.category_slug] || '')}</span><span class="badge ok">${p.stock > 0 ? 'В наявності: ' + p.stock : 'Під замовлення'}</span></div>
      <h1 style="margin-top:10px">${esc(p.title)}</h1>
      <div class="small muted">Артикул ${esc(p.sku)}</div>
      <p class="muted">${esc(p.description || '')}</p>
      <div style="font-size:30px;font-weight:800;margin:10px 0">${p.price_kop != null ? uah(p.price_kop) : 'Ціна за запитом'}</div>
      ${p.wholesale?.length ? `<p class="small">Оптові ціни: ${p.wholesale.map((w) => `від ${w.min_qty} шт. — <b>${uah(w.unit_price_kop)}</b>`).join(' · ')}</p>` : ''}
      <div class="actions" style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">${qtyInput(1)}
        <button class="btn primary" data-act="add-product" data-id="${p.id}">Додати до заявки</button>
        ${heartBtn('READY_PRODUCT', p.id, favs.has('p' + p.id))}
        <button class="btn ghost" id="tocol">+ До колекції</button>
        ${isAdmin() ? `<a class="btn admin-btn" href="/admin/products/${p.id}">✎ Редагувати</a>` : ''}</div>
      <p class="small muted" style="margin-top:14px">Готові вироби та моделі для друку можна поєднати в одній заявці.</p>
    </div></div>`;
  $$('.thumbs img').forEach((t) => t.addEventListener('click', () => { $('#mainimg').src = t.src; $$('.thumbs img').forEach((x) => x.classList.toggle('on', x === t)); }));
  $('#tocol').addEventListener('click', () => collectionPicker({ item_type: 'READY_PRODUCT', product_id: p.id }));
});

// ───────────── pages: model explorer ─────────────
const PROVIDER_ROUTES = ['makerworld', 'printables', 'thingiverse', 'cults3d', 'myminifactory', 'own', 'other'];

async function explorer(provider, qs) {
  const cat = qs.get('category') || '', q = qs.get('q') || '', sort = qs.get('sort') || 'new';
  const flags = ['commercial_only', 'has_price', 'has_print_data'].filter((f) => qs.get(f) === '1');
  const params = new URLSearchParams({ sort }); if (provider) params.set('provider', provider); if (cat) params.set('category', cat); if (q) params.set('q', q);
  flags.forEach((f) => params.set(f, 'true'));
  const [res, favs] = await Promise.all([GET('/models?' + params), favoriteIds()]);
  const prov = S.providers.find((p) => p.id === provider);
  const base = provider ? `/models/${provider}` : '/models';
  const browse = (q && prov?.search_url_template) ? prov.search_url_template.replace('{q}', encodeURIComponent(q)) : prov?.base_url;
  const crumbs = [['/', 'Головна'], ['/models', 'Моделі для друку']];
  if (prov) crumbs.push([base, prov.name]);
  if (cat) crumbs.push([q ? `${base}?category=${encodeURIComponent(cat)}` : null, S.catName[cat] || cat]);
  if (q) crumbs.push([null, `Пошук: «${q}»`]);
  app().innerHTML = `
    ${provider || cat || q ? backNav({ fallback: '/models', label: 'Назад до всіх моделей', crumbs }) : ''}
    <section class="hero"><div><h1>${prov ? esc(prov.name) : '3D Model Explorer'}</h1>
      <p>Моделі для друку на замовлення: обирайте, додавайте в обране, рахуйте вартість і формуйте одну заявку разом із готовими виробами.</p></div>${switcher('models')}</section>
    <div class="notice">Live API зовнішніх платформ <b>не підключено</b>. Тут показано моделі, які власник додав вручну, і посилання, імпортовані користувачами.
      Щоб знайти нову модель, відкрийте каталог платформи та поверніться з посиланням: <a href="/models/import">Імпортувати посилання →</a></div>
    <form class="toolbar" id="ms">
      <div class="search"><input name="q" placeholder="Пошук моделей: дракон, органайзер, STEM…" value="${esc(q)}"></div>
      <select name="provider" aria-label="Джерело"><option value="">Усі джерела</option>
        ${S.providers.map((p) => `<option value="${p.id}" ${p.id === provider ? 'selected' : ''}>${esc(p.name)} (${p.models_count})</option>`).join('')}</select>
      <select name="sort" aria-label="Сортування">${[['new', 'Нові'], ['popular', 'Популярні'], ['title', 'За назвою'], ['price', 'За ціною']].map(([k, l]) => `<option value="${k}" ${k === sort ? 'selected' : ''}>${l}</option>`).join('')}</select>
      <button class="btn">Знайти</button>
      ${browse ? `<a class="btn ghost" href="${esc(safeUrl(browse))}" target="_blank" rel="noopener noreferrer">Відкрити ${esc(prov.name)} ↗</a>` : ''}
      <a class="btn primary" href="/models/import">+ Посилання на модель</a>
    </form>
    ${chipsHTML(cat, base)}
    <div class="filters">
      ${[['commercial_only', 'Лише з комерційною ліцензією'], ['has_price', 'Зі встановленою ціною'], ['has_print_data', 'З даними друку']].map(([k, l]) =>
        `<label class="check"><input type="checkbox" data-flag="${k}" ${flags.includes(k) ? 'checked' : ''}> ${l}</label>`).join('')}
    </div>
    <p class="small muted">${res.total} моделей</p>
    ${res.items.length ? `${gridHTML(res.items.map((m) => modelCard(m, favs)).join(''), 'grid')}<div class="sentinel" id="sent">${res.has_more ? 'Завантаження…' : ''}</div>`
      : `<div class="empty"><b>🧊</b>${provider && provider !== 'own' ? `Ще немає імпортованих моделей з ${esc(prov?.name || provider)}.<br>Відкрийте каталог платформи та вставте посилання на модель.` : 'Нічого не знайдено'}<br><br><a class="btn primary" href="/models/import">Імпортувати посилання</a></div>`}`;
  $('#ms').addEventListener('submit', (e) => {
    e.preventDefault();
    const f = new FormData(e.target); const u = new URLSearchParams(location.search);
    for (const k of ['q', 'sort']) { const v = (f.get(k) || '').trim(); v ? u.set(k, v) : u.delete(k); }
    u.delete('page');
    const pv = f.get('provider');
    go((pv ? `/models/${pv}` : '/models') + '?' + u);
  });
  $$('[data-flag]').forEach((cb) => cb.addEventListener('change', () => {
    const u = new URLSearchParams(location.search); cb.checked ? u.set(cb.dataset.flag, '1') : u.delete(cb.dataset.flag); go(base + '?' + u);
  }));
  $('#ms [name=sort]').addEventListener('change', () => $('#ms').requestSubmit());
  if (res.has_more) await infinite($('#grid'), $('#sent'), (page) => GET('/models?' + new URLSearchParams({ ...Object.fromEntries(params), page })), (m) => modelCard(m, favs));
}

// ───────────── PRINT DROP / «Актуальне» ─────────────
// Ukrainian plural: plural(2, 'колір', 'кольори', 'кольорів') → 'кольори'
const plural = (n, one, few, many) => { const m10 = n % 10, m100 = n % 100;
  return m10 === 1 && m100 !== 11 ? one : m10 >= 2 && m10 <= 4 && (m100 < 12 || m100 > 14) ? few : many; };
const fmtDay = (s) => s ? new Date(s + 'T12:00:00').toLocaleDateString('uk-UA', { day: 'numeric', month: 'long' }) : '';
const dropStatusBadge = (d) => `<span class="badge ${d.accepting ? 'ok' : d.status === 'CANCELLED' ? 'bad' : ''}">${esc(d.accepting ? 'Приймає замовлення' : d.status_label)}</span>`;
const dropDates = (d) => [d.order_deadline && `замовлення до <b>${fmtDay(d.order_deadline)}</b>`, d.production_date && `друк ${fmtDay(d.production_date)}`,
  d.ready_date && `готовність ${fmtDay(d.ready_date)}`].filter(Boolean).join(' · ');

route('/drops', async () => {
  const list = await GET('/drops');
  app().innerHTML = `${backNav({ fallback: '/', label: 'Назад до каталогу', crumbs: [['/', 'Головна'], [null, 'Актуальне']] })}
    <section class="hero"><div><h1>Актуальне: виробничі партії</h1>
      <p>Ми друкуємо партіями. Оберіть модель і кольори з поточної партії — ваше замовлення увійде у виробничий план, щойно менеджер його підтвердить.</p></div></section>
    ${list.length ? gridHTML(list.map((d) => ProductCard({
      key: 'd' + d.number, href: `/drops/${d.number}`, img: d.cover, noimg: '<b>🗓️</b>', title: `${d.label}: ${d.title}`,
      status: dropStatusBadge(d), meta: `${d.items_count} ${plural(d.items_count, 'модель', 'моделі', 'моделей')}`,
      middle: `<div class="small muted" style="min-height:2.6em">${dropDates(d) || '&nbsp;'}</div>`,
      foot: `<a class="btn ${d.accepting ? 'primary' : ''} sm" href="/drops/${d.number}">${d.accepting ? 'Обрати моделі та кольори' : 'Переглянути партію'}</a>`,
    })).join(''))
    : '<div class="empty"><b>🗓️</b>Зараз немає відкритих партій. Загляньте пізніше або оберіть <a href="/">готові вироби</a>.</div>'}`;
});

route('/drops/:num/:itemId', async ({ num, itemId }) => {
  const d = await GET('/drops/' + encodeURIComponent(num));
  const it = d.items.find((x) => String(x.id) === String(itemId));
  if (!it) { app().innerHTML = '<div class="empty"><b>404</b>Модель не входить до цієї партії. <a href="/drops">Актуальне</a></div>'; return; }
  const dropHref = `/drops/${d.number}`;
  const imgs = it.images || [];
  app().innerHTML = `${backNav({ fallback: dropHref, label: 'Назад до актуальної партії',
      crumbs: [['/', 'Головна'], ['/drops', 'Актуальне'], [dropHref, d.label], [null, it.title]] })}
    <div class="detail">
      <div class="gallery"><div class="main">${imgs[0] ? `<img id="mainimg" src="${esc(safeUrl(imgs[0]))}" alt="${esc(it.title)}" referrerpolicy="no-referrer">` : '<div class="noimg"><b>🧊</b></div>'}</div>
        ${imgs.length > 1 ? `<div class="thumbs">${imgs.map((u, i) => `<img src="${esc(safeUrl(u))}" class="${i ? '' : 'on'}" alt="" referrerpolicy="no-referrer">`).join('')}</div>` : ''}
        ${it.description ? `<div class="panel" style="margin-top:16px"><p style="margin:0">${esc(it.description)}</p></div>` : ''}</div>
      <div class="panel sticky">
        <div class="badges"><span class="badge accent">${esc(d.label)}</span>${dropStatusBadge(d)}</div>
        <h1 style="margin-top:10px">${esc(it.title)}</h1>
        <p class="small muted">${dropDates(d)}${it.ordered_qty ? ` · уже замовлено ${it.ordered_qty} шт.` : ''}</p>
        <div style="font-size:28px;font-weight:800;margin:6px 0">${it.price_retail_kop != null ? uah(it.price_retail_kop) : 'Ціна після прорахунку'}</div>
        ${it.price_wholesale_kop != null ? `<p class="small">Опт: від ${it.wholesale_min_qty} шт. — <b>${uah(it.price_wholesale_kop)}</b> / шт</p>` : ''}
        ${d.accepting ? `<form id="dcfg" data-persist>${paletteFields(it.colors)}
          <div class="field"><label>Тип замовлення</label><select name="coop"><option value="RETAIL">Роздріб</option><option value="WHOLESALE">Опт</option></select></div>
          <div style="display:flex;gap:8px;flex-wrap:wrap"><button class="btn dark" type="submit">Прорахувати</button>
            <button class="btn primary" type="button" id="addcart">Додати до заявки</button>
            ${heartBtn('EXTERNAL_MODEL', it.model_id, it.is_favorite)}<span class="small muted" style="align-self:center">♥ ${it.likes}</span></div></form>
          <div id="res"></div>
          <p class="small muted" style="margin-top:12px">Ваше замовлення увійде у виробничий план після підтвердження менеджером. Магазини, що працюють під реалізацію, отримують товар від нас напряму — оформлювати заявку не потрібно.</p>`
        : `<div class="notice warn">${esc(d.accepting_reason || 'Прийом замовлень закрито')}.</div>${heartBtn('EXTERNAL_MODEL', it.model_id, it.is_favorite)} <span class="small muted">♥ ${it.likes}</span>`}
      </div></div>`;
  $$('.thumbs img').forEach((t) => t.addEventListener('click', () => { $('#mainimg').src = t.src; $$('.thumbs img').forEach((x) => x.classList.toggle('on', x === t)); }));
  const form = $('#dcfg');
  if (!form) return;
  const lines = () => $$('[data-pc]', form).map((r) => ({ id: +r.dataset.pc, name: r.dataset.name, qty: Math.max(0, parseInt($('input', r).value, 10) || 0) })).filter((x) => x.qty > 0);
  const opts = (c) => ({ color_id: c.id, drop_item_id: it.id });
  form.addEventListener('change', () => { $('#res').innerHTML = ''; });
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const ls = lines(); if (!ls.length) return toast('Вкажіть кількість хоча б для одного кольору', true);
    $('#res').innerHTML = '<p class="muted">Рахуємо…</p>';
    const res = [];
    for (const l of ls) res.push({ l, r: await POST('/estimates', { item_type: 'EXTERNAL_MODEL', model_id: it.model_id, qty: l.qty, options: opts(l), cooperation_type: form.coop.value }) });
    const known = res.every((x) => x.r.unit_price_kop != null);
    $('#res').innerHTML = `${res.map(({ l, r }) => `<h3 style="margin:14px 0 0">${esc(l.name)} × ${l.qty}</h3>${estimateView(r, { showBreakdown: false })}`).join('')}
      ${known ? `<div class="sum total"><span>Разом за ${res.reduce((a, x) => a + x.l.qty, 0)} шт.</span><span>${uah(res.reduce((a, x) => a + x.r.total_price_kop, 0))}</span></div>` : ''}`;
    $$('[data-ask-manual]').forEach((b) => b.addEventListener('click', () => requestModal(ls.map((l) => ({ item_type: 'EXTERNAL_MODEL', model_id: it.model_id, qty: l.qty, options: opts(l) })))));
  });
  $('#addcart').addEventListener('click', async () => {
    const ls = lines(); if (!ls.length) return toast('Вкажіть кількість хоча б для одного кольору', true);
    for (const l of ls) await POST('/cart/items', { item_type: 'EXTERNAL_MODEL', model_id: it.model_id, qty: l.qty, options: opts(l) });
    toast(`Додано до заявки: ${ls.map((l) => `${l.name} × ${l.qty}`).join(', ')}`); refreshMe();
  });
});

route('/drops/:num', async ({ num }) => {
  const [d, favs] = await Promise.all([GET('/drops/' + encodeURIComponent(num)), favoriteIds()]);
  const href = (it) => `/drops/${d.number}/${it.id}`;
  app().innerHTML = `${backNav({ fallback: '/drops', label: 'Назад до актуального', crumbs: [['/', 'Головна'], ['/drops', 'Актуальне'], [null, d.label]] })}
    <section class="hero"><div><div class="badges"><span class="badge accent">${esc(d.label)}</span>${dropStatusBadge(d)}</div>
      <h1 style="margin-top:10px">${esc(d.title)}</h1><p>${dropDates(d)}</p>${d.description ? `<p>${esc(d.description)}</p>` : ''}</div></section>
    ${d.accepting ? '' : `<div class="notice warn">${esc(d.accepting_reason)}. Перегляд доступний, нові замовлення не приймаються.</div>`}
    ${d.items.length ? gridHTML(d.items.map((it) => ProductCard({
      key: 'di' + it.id, href: href(it), img: (it.images || [])[0], external: true, noimg: '<b>🧊</b>', title: it.title,
      status: `<span class="badge">${it.colors.length} ${plural(it.colors.length, 'колір', 'кольори', 'кольорів')}</span>`,
      fav: heartBtn('EXTERNAL_MODEL', it.model_id, favs.has('m' + it.model_id)),
      meta: it.ordered_qty ? `Уже замовлено: ${it.ordered_qty} шт.` : `♥ ${it.likes}`,
      middle: `<div class="swatches">${it.colors.slice(0, 10).map((c) => swatch(c)).join('')}</div>
        <div class="row"><span class="price">${it.price_retail_kop != null ? uah(it.price_retail_kop) : 'Ціна після прорахунку'}</span>
        ${it.price_wholesale_kop != null ? `<span class="small muted">опт від ${it.wholesale_min_qty} шт. — ${uah(it.price_wholesale_kop)}</span>` : ''}</div>`,
      foot: `<a class="btn ${d.accepting ? 'primary' : ''} sm" href="${href(it)}">${d.accepting ? 'Обрати кольори' : 'Переглянути'}</a>`,
    })).join('')) : '<div class="empty">У партії ще немає моделей.</div>'}`;
});

route('/models', (_, qs) => explorer(null, qs));

// import & upload must be registered before /models/:provider
route('/models/import', async (_, qs) => {
  const isAdmin = S.me.user.role === 'admin';
  app().innerHTML = `${backNav({ fallback: '/models', label: 'Назад до моделей', crumbs: [['/', 'Головна'], ['/models', 'Моделі для друку'], [null, 'Імпорт за посиланням']] })}
    <div class="cols"><div>
    <h1>Імпорт моделі за посиланням</h1>
    <div class="notice">Вставте посилання на сторінку моделі (MakerWorld, Printables, Thingiverse, Cults3D, MyMiniFactory або інше джерело).
      Сервер <b>не завантажує</b> сторінку автоматично — розпізнаються лише платформа та ID моделі. Назву, фото та характеристики вкажіть вручну${isAdmin ? '' : ' — менеджер перевірить їх та ліцензію'}.</div>
    <form class="panel" id="det"><label>Посилання на модель</label>
      <div class="toolbar" style="margin:0"><div class="search" style="flex:1"><input name="url" required placeholder="https://makerworld.com/en/models/123456" value="${esc(qs.get('url') || '')}"></div>
      <button class="btn dark">Розпізнати</button></div></form>
    <div id="impform"></div></div>
    <aside class="panel"><h3>Знайти модель на платформі</h3><p class="small muted">Відкрийте каталог у новій вкладці, скопіюйте посилання на модель і поверніться сюди.</p>
      <div style="display:flex;flex-direction:column;gap:8px">${S.providers.filter((p) => p.base_url).map((p) => `<a class="btn" href="${esc(safeUrl(p.base_url))}" target="_blank" rel="noopener noreferrer">${esc(p.name)} ↗</a>`).join('')}</div></aside></div>`;
  const detect = async (url) => {
    const d = await POST('/models/detect', { url });
    if (d.existing_model_id) {
      const m = await GET('/models/' + d.existing_model_id);
      $('#impform').innerHTML = `<div class="notice ok">Ця модель вже є в PrinterOk. <a href="/models/${esc(m.provider_id)}/${encodeURIComponent(m.external_id)}">Відкрити «${esc(m.title)}» →</a></div>`;
      return;
    }
    $('#impform').innerHTML = `<form class="panel" id="imp" style="margin-top:16px">
      <div class="badges"><span class="badge info">${esc(d.provider_name)}</span><span class="badge">ID: ${esc(d.external_id)}</span><span class="badge warn">Метадані вручну</span></div>
      <p class="small muted" style="margin-top:8px">${esc(d.note)}</p>
      <input type="hidden" name="url" value="${esc(d.canonical_url)}">
      <div class="grid2">
        <div class="field"><label>Назва *</label><input name="title" required maxlength="200" value="${esc(d.suggested_title || '')}"></div>
        <div class="field"><label>Автор</label><input name="author" maxlength="120"></div>
        <div class="field"><label>Категорія PrinterOk</label><select name="category">${S.cats.map((c) => `<option value="${c.slug}">${esc(c.name)}</option>`).join('')}</select></div>
        <div class="field"><label>Категорія на платформі</label><input name="external_category" maxlength="120" list="extcats"><datalist id="extcats">${d.category_mappings.map((m) => `<option value="${esc(m.external_category)}">`).join('')}</datalist></div>
        <div class="field"><label>Посилання на зображення (https)</label><input name="image_url" maxlength="1000" placeholder="https://…"></div>
        ${isAdmin ? `<div class="field"><label>Дозвіл на використання фото</label><select name="image_permission"><option value="UNKNOWN">Не перевірено (приховати)</option><option value="ALLOWED">Дозволено (підтверджено)</option><option value="NOT_ALLOWED">Заборонено</option></select></div>` : ''}
        <div class="field"><label>Ліцензія (як вказано на сторінці)</label><input name="license_type" maxlength="80" placeholder="напр. Standard Digital File License"></div>
        ${isAdmin ? `<div class="field"><label>Вага, г (з картки джерела)</label><input name="weight_g"></div>
          <div class="field"><label>Час друку, год</label><input name="print_time_hours"></div>
          <div class="field"><label>Матеріал профілю</label><input name="material" value="PLA"></div>` : ''}
      </div>
      <div class="field"><label>Опис / нотатки</label><textarea name="description" maxlength="4000"></textarea></div>
      ${isAdmin ? '<div class="field"><label class="check"><input type="checkbox" name="publish"> Опублікувати в каталозі одразу</label></div>' : '<p class="small muted">Модель буде видимою лише вам, доки менеджер її не перевірить. Ви вже можете додати її до заявки.</p>'}
      <button class="btn primary">Зберегти модель</button></form>`;
    $('#imp').addEventListener('submit', async (e) => {
      e.preventDefault();
      const f = Object.fromEntries(new FormData(e.target));
      const body = { url: f.url, title: f.title, author: f.author || null, description: f.description || null, categories: [f.category],
        external_category: f.external_category || null, image_url: f.image_url || null, image_permission: f.image_permission || 'UNKNOWN',
        license_type: f.license_type || null, weight_g: f.weight_g || null, print_time_hours: f.print_time_hours || null,
        material: f.material || null, publish: !!f.publish };
      const r = await POST('/models/import', body);
      toast(r.duplicate ? 'Модель вже існує' : 'Модель збережено');
      go(`/models/${r.model.provider_id}/${encodeURIComponent(r.model.external_id)}`);
    });
  };
  $('#det').addEventListener('submit', (e) => { e.preventDefault(); detect(e.target.url.value.trim()); });
  if (qs.get('url')) detect(qs.get('url'));
});

route('/models/upload', async () => {
  let files = [];
  app().innerHTML = `${backNav({ fallback: '/models', label: 'Назад до моделей', crumbs: [['/', 'Головна'], ['/models', 'Моделі для друку'], [null, 'Власна модель']] })}
    <section class="hero"><div><h1>Завантажити власну модель</h1><p>STL, 3MF, OBJ, STEP — або фото, ескіз чи технічне завдання для індивідуального проєктування. Файли зберігаються приватно.</p></div>${switcher('upload')}</section>
    <div class="cols"><div>
      <div class="panel"><div class="tabs"><button class="chip on" data-tab="file">У мене є 3D-файл</button><button class="chip" data-tab="custom">Потрібна розробка моделі</button></div>
        <label class="dropzone" id="dz"><input type="file" id="fi" multiple hidden accept=".stl,.3mf,.obj,.step,.stp,.jpg,.jpeg,.png,.webp,.pdf,.txt">
          <div style="font-size:30px">📤</div><b>Перетягніть файли сюди</b> або натисніть, щоб вибрати<div class="small muted">до ${10} файлів, кожен до 100 МБ</div></label>
        <ul class="files" id="fl"></ul>
        <label class="check" style="margin-top:12px"><input type="checkbox" id="rights"> Я маю право використовувати ці файли для виготовлення (автор або є дозвіл)</label>
      </div>
      <form class="panel" id="uf" data-persist>
        <div id="custom-only" class="hidden"><div class="field"><label>Що потрібно виготовити? *</label><textarea name="description" maxlength="2000" placeholder="Опишіть виріб, розміри, призначення, кріплення…"></textarea></div></div>
        <div class="field"><label>Назва</label><input name="title" maxlength="200" placeholder="напр. Кронштейн для полиці"></div>
        ${configFields({})}
        <div class="field"><label>Коментар</label><textarea name="comment" maxlength="2000"></textarea></div>
        <button class="btn primary" type="submit">Додати до заявки</button>
      </form></div>
    <aside class="panel sticky"><h3>Як це працює</h3><ol class="small" style="padding-left:18px">
      <li>Завантажте файл — ми перевіримо формат і безпечність.</li><li>Менеджер прорахує файл у слайсері (Bambu Studio).</li>
      <li>Ціна з'явиться у вашому кабінеті зі статусом точності.</li><li>Погоджуєте пропозицію — і ми друкуємо.</li></ol>
      <p class="small muted">Ваші файли бачать лише ви, менеджер і призначений постачальник.</p></aside></div>`;
  let mode = 'file';
  $$('[data-tab]').forEach((t) => t.addEventListener('click', () => {
    mode = t.dataset.tab; $$('[data-tab]').forEach((x) => x.classList.toggle('on', x === t)); $('#custom-only').classList.toggle('hidden', mode !== 'custom');
  }));
  const dz = $('#dz'), fi = $('#fi');
  const add = (list) => { files = [...files, ...list].slice(0, 10); $('#fl').innerHTML = files.map((f, i) => `<li><span>${esc(f.name)} <span class="muted">${(f.size / 1048576).toFixed(1)} МБ</span></span><button type="button" class="btn ghost sm" data-rm="${i}">✕</button></li>`).join(''); };
  fi.addEventListener('change', () => add([...fi.files]));
  dz.addEventListener('dragover', (e) => { e.preventDefault(); dz.classList.add('over'); });
  dz.addEventListener('dragleave', () => dz.classList.remove('over'));
  dz.addEventListener('drop', (e) => { e.preventDefault(); dz.classList.remove('over'); add([...e.dataTransfer.files]); });
  $('#fl').addEventListener('click', (e) => { const b = e.target.closest('[data-rm]'); if (b) { files.splice(+b.dataset.rm, 1); add([]); } });
  $('#uf').addEventListener('submit', async (e) => {
    e.preventDefault();
    const f = new FormData(e.target);
    const desc = (f.get('description') || '').trim();
    if (mode === 'file' && !files.length) return toast('Додайте файл моделі', true);
    if (mode === 'custom' && !desc && !files.length) return toast('Опишіть, що потрібно виготовити', true);
    if (files.length && !$('#rights').checked && mode === 'file') return toast('Підтвердіть права на використання файлів', true);
    let ids = [];
    if (files.length) {
      const fd = new FormData(); files.forEach((x) => fd.append('files', x)); fd.append('rights_declared', $('#rights').checked ? 'true' : 'false');
      ids = (await api('POST', '/models/upload', fd)).uploads.map((u) => u.id);
    }
    await POST('/cart/items', { item_type: mode === 'file' ? 'CUSTOMER_UPLOADED_MODEL' : 'CUSTOM_MODEL', upload_ids: ids,
      title: f.get('title') || (mode === 'file' ? files[0]?.name : 'Індивідуальне замовлення'), qty: qtyOf(e.target), options: readOptions(e.target),
      comment: [desc, f.get('comment')].filter(Boolean).join('\n\n') || null });
    toast('Додано до заявки'); await refreshMe(); go('/print-request');
  });
});

route('/models/:provider', async ({ provider }, qs) => {
  if (!PROVIDER_ROUTES.includes(provider)) { app().innerHTML = '<div class="empty"><b>404</b>Невідоме джерело</div>'; return; }
  await explorer(provider, qs);
});

route('/models/:provider/:externalId', async ({ provider, externalId }) => {
  const m = await GET(`/models/by-ref/${encodeURIComponent(provider)}/${encodeURIComponent(externalId)}`);
  const imgs = m.images || [];
  const pp = m.print_profile;
  const l = m.license;
  const provHref = `/models/${encodeURIComponent(m.provider_id)}`;
  const c0 = (m.categories || [])[0];
  app().innerHTML = `${backNav({ fallback: provHref, label: `Назад до моделей ${m.provider_name}`,
      crumbs: [['/', 'Головна'], ['/models', 'Моделі для друку'], [provHref, m.provider_name],
        ...(c0 ? [[`${provHref}?category=${encodeURIComponent(c0)}`, S.catName[c0] || c0]] : []), [null, m.title]] })}
  <div class="detail">
    <div>
      <div class="gallery"><div class="main">${imgs[0] ? `<img id="mainimg" src="${esc(safeUrl(imgs[0]))}" alt="${esc(m.title)}" referrerpolicy="no-referrer">`
        : `<div class="noimg"><div><b>🧊</b>${m.images_hidden ? 'Фото приховано: дозвіл на використання не підтверджено.' : 'Немає дозволеного прев\'ю.'}<br>Перегляньте модель на сайті джерела.</div></div>`}</div>
        ${imgs.length > 1 ? `<div class="thumbs">${imgs.map((u, i) => `<img src="${esc(safeUrl(u))}" class="${i ? '' : 'on'}" alt="" referrerpolicy="no-referrer">`).join('')}</div>` : ''}</div>
      <div class="panel" style="margin-top:16px"><h3>Характеристики</h3><dl class="kv">
        <dt>Джерело</dt><dd>${esc(m.provider_name)}${m.source_url ? ` · <a href="${esc(safeUrl(m.source_url))}" target="_blank" rel="noopener noreferrer">Оригінальна сторінка ↗</a>` : ''}</dd>
        <dt>Автор</dt><dd>${esc(m.author || '—')}</dd>
        <dt>Категорії</dt><dd>${esc((m.categories || []).map((c) => S.catName[c] || c).join(', '))}</dd>
        <dt>Формати</dt><dd>${esc((m.file_formats || []).join(', ') || '—')}</dd>
        <dt>Розміри</dt><dd>${m.dim_x_mm ? `${esc(m.dim_x_mm)} × ${esc(m.dim_y_mm)} × ${esc(m.dim_z_mm)} мм` : '—'}</dd>
        <dt>Дані друку</dt><dd>${pp ? `${esc(pp.weight_g)} г${+pp.support_weight_g ? ` + ${esc(pp.support_weight_g)} г підтримок` : ''} · ${hours(pp.print_time_seconds)} · ${esc(pp.material)}${pp.plates_per_unit > 1 ? ` · ${pp.plates_per_unit} столи` : ''}${pp.colors_count > 1 ? ` · ${pp.colors_count} кольори` : ''}<br><span class="badge ${pp.source === 'SLICED' ? 'info' : 'warn'}">${pp.source === 'SLICED' ? 'Дані слайсингу' : pp.source === 'PROVIDER_PROFILE' ? 'Профіль джерела' : 'Ручна оцінка'}</span>` : '<span class="badge">Невідомі — прорахунок вручну</span>'}</dd>
        <dt>Метадані</dt><dd>${esc(m.metadata_source)}${m.last_synced_at ? ' · ' + fmtDate(m.last_synced_at) : ''}</dd>
      </dl>${m.description ? `<p style="margin-top:12px">${esc(m.description)}</p>` : ''}</div>
      <div class="panel"><h3>Ліцензія</h3><div class="badges">${licBadge(l.status)}${l.license_type ? `<span class="badge">${esc(l.license_type)}</span>` : ''}</div>
        <dl class="kv" style="margin-top:10px"><dt>Право на друк</dt><dd>${rightBadge(l.print_right)}</dd><dt>Продаж фізичних копій</dt><dd>${rightBadge(l.sale_right)}</dd>
          <dt>Використання фото</dt><dd>${rightBadge(l.image_right)}</dd>${l.verified_at ? `<dt>Перевірено</dt><dd>${fmtDate(l.verified_at)}</dd>` : ''}${l.expires_at ? `<dt>Діє до</dt><dd>${esc(l.expires_at)}</dd>` : ''}</dl>
        <p class="small muted" style="margin-top:8px">Для виробництва на продаж потрібна підтверджена комерційна ліцензія. Менеджер перевіряє її перед запуском у виробництво.</p></div>
    </div>
    <div class="panel sticky">
      <div class="badges"><span class="badge">${esc(m.provider_name)}</span>${m.is_published ? '' : '<span class="badge warn">Приватна — на перевірці</span>'}</div>
      <h1 style="margin-top:10px">${esc(m.title)}</h1>
      ${m.fixed_price_kop != null ? `<p>Встановлена ціна (базова конфігурація): <b>${uah(m.fixed_price_kop)}</b></p>` : ''}
      ${m.wholesale?.length ? `<p class="small">Опт: ${m.wholesale.map((w) => `від ${w.min_qty} шт. — <b>${uah(w.unit_price_kop)}</b>`).join(' · ')}</p>` : ''}
      <form id="cfg" data-persist>${m.has_palette ? paletteFields(m.palette) : ''}${configFields({ material: pp?.material || m.material || 'PLA', quality: pp?.quality || 'STANDARD', colors_count: pp?.colors_count || 1 })}
        <div class="field"><label>Коментар</label><textarea name="comment" maxlength="2000" placeholder="Побажання до виготовлення"></textarea></div>
        <div style="display:flex;gap:8px;flex-wrap:wrap"><button class="btn dark" type="submit">Прорахувати вартість</button>
          <button class="btn primary" type="button" id="addcart">Додати до заявки</button>
          ${heartBtn('EXTERNAL_MODEL', m.id, m.is_favorite)}<button class="btn ghost" type="button" id="tocol">+ До колекції</button></div>
      </form>
      <div id="res"></div>
    </div></div>`;
  $$('.thumbs img').forEach((t) => t.addEventListener('click', () => { $('#mainimg').src = t.src; $$('.thumbs img').forEach((x) => x.classList.toggle('on', x === t)); }));
  const form = $('#cfg');
  let last = null;
  if (m.has_palette) { // colour (and so the material) comes from the owner's palette; quantity is set per colour
    ['material', 'color', 'qty'].forEach((n) => { const f = form.querySelector(`[name="${n}"]`)?.closest('.field'); if (f) f.classList.add('hidden'); });
  }
  const colorLines = () => $$('[data-pc]', form).map((r) => ({ id: +r.dataset.pc, name: r.dataset.name, qty: Math.max(0, parseInt($('input', r).value, 10) || 0) }))
    .filter((x) => x.qty > 0);
  const linesToSend = () => m.has_palette
    ? colorLines().map((c) => ({ qty: c.qty, options: { ...readOptions(form), color_id: c.id }, colorName: c.name }))
    : [{ qty: qtyOf(form), options: readOptions(form) }];
  const invalidate = () => { if (last) { last = null; $('#res').innerHTML = '<p class="small muted" style="margin-top:10px">Параметри змінено — попередній прорахунок недійсний. Натисніть «Прорахувати вартість».</p>'; } };
  form.addEventListener('input', (e) => { if (!['comment', 'personalization_text', 'desired_date', 'color', 'size_note'].includes(e.target.name)) invalidate(); });
  form.addEventListener('change', (e) => { if (!['comment', 'personalization_text', 'desired_date', 'color', 'size_note'].includes(e.target.name)) invalidate(); });
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const ls = linesToSend();
    if (!ls.length) return toast(m.palette.length ? 'Вкажіть кількість хоча б для одного кольору' : 'Зараз немає доступних кольорів', true);
    $('#res').innerHTML = '<p class="muted">Рахуємо…</p>';
    const res = [];
    for (const l of ls) res.push({ l, r: await POST('/estimates', { item_type: 'EXTERNAL_MODEL', model_id: m.id, qty: l.qty, options: l.options }) });
    last = res;
    const asks = () => requestModal(ls.map((l) => ({ item_type: 'EXTERNAL_MODEL', model_id: m.id, qty: l.qty, options: l.options, comment: form.comment.value || null })));
    if (res.length === 1 && !m.has_palette) { $('#res').innerHTML = estimateView(res[0].r); }
    else {
      const known = res.every((x) => x.r.unit_price_kop != null);
      $('#res').innerHTML = `${res.map(({ l, r }) => `<h3 style="margin:14px 0 0">${esc(l.colorName)} × ${l.qty}</h3>${estimateView(r, { showBreakdown: false })}`).join('')}
        ${known ? `<div class="sum total"><span>Разом за ${res.reduce((a, x) => a + x.l.qty, 0)} шт.</span><span>${uah(res.reduce((a, x) => a + x.r.total_price_kop, 0))}</span></div>` : ''}`;
    }
    $$('[data-ask-manual]').forEach((b) => b.addEventListener('click', asks));
  });
  $('#addcart').addEventListener('click', async () => {
    const ls = linesToSend();
    if (!ls.length) return toast(m.palette.length ? 'Вкажіть кількість хоча б для одного кольору' : 'Зараз немає доступних кольорів', true);
    for (const l of ls) await POST('/cart/items', { item_type: 'EXTERNAL_MODEL', model_id: m.id, qty: l.qty, options: l.options, comment: form.comment.value || null });
    toast(m.has_palette ? `Додано до заявки: ${ls.map((l) => `${l.colorName} × ${l.qty}`).join(', ')}` : 'Додано до заявки'); refreshMe();
  });
  $('#tocol').addEventListener('click', () => collectionPicker({ item_type: 'EXTERNAL_MODEL', model_id: m.id }));
});

// ───────────── calculator ─────────────
route('/print-calculator', async (_, qs) => {
  const models = await GET('/models?has_print_data=true&sort=title');
  app().innerHTML = `${backNav({ fallback: '/', label: 'Назад до каталогу', crumbs: [['/', 'Головна'], [null, 'Калькулятор']] })}<h1>Калькулятор вартості друку</h1>
    <p class="muted">Розрахунок виконує сервер за тарифами власника (матеріали, обладнання, робота, пакування). Ціна має статус точності.</p>
    <div class="cols"><form class="panel" id="calc" data-persist>
      <div class="tabs"><button type="button" class="chip on" data-src="model">Модель з бібліотеки</button><button type="button" class="chip" data-src="manual">Свої дані (вага й час)</button></div>
      <div id="src-model" class="field"><label>Модель з даними друку</label><select name="model_id">${models.items.map((m) => `<option value="${m.id}" ${String(m.id) === qs.get('model') ? 'selected' : ''}>${esc(m.title)} — ${esc(m.provider_name)}</option>`).join('') || '<option value="">Немає моделей з даними друку</option>'}</select></div>
      <div id="src-manual" class="hidden"><div class="notice warn">Дані, введені вручну, дають лише <b>приблизну оцінку</b>. Візьміть вагу та час зі слайсера (наприклад, Bambu Studio → «Загальний»).</div>
        <div class="grid2"><div class="field"><label>Вага моделі, г</label><input name="weight_g" inputmode="decimal" placeholder="138.62"></div>
        <div class="field"><label>Час друку, год</label><input name="print_time_hours" inputmode="decimal" placeholder="4.58"></div>
        <div class="field"><label>Кількість столів</label><input name="plates" type="number" min="1" value="1"></div></div></div>
      ${configFields({})}
      ${coopFields()}
      <button class="btn dark">Прорахувати</button>
    </form><div id="res" class="sticky"><div class="panel muted">Оберіть параметри і натисніть «Прорахувати».</div></div></div>`;
  let src = 'model';
  $$('[data-src]').forEach((b) => b.addEventListener('click', () => {
    src = b.dataset.src; $$('[data-src]').forEach((x) => x.classList.toggle('on', x === b));
    $('#src-model').classList.toggle('hidden', src !== 'model'); $('#src-manual').classList.toggle('hidden', src !== 'manual'); $('#res').innerHTML = '';
  }));
  const form = $('#calc');
  form.addEventListener('change', () => { $('#res').innerHTML = '<div class="panel muted small">Параметри змінено — перерахуйте.</div>'; });
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const f = new FormData(form);
    const body = { qty: qtyOf(form), options: readOptions(form), purpose: f.get('purpose'), cooperation_type: f.get('cooperation_type') };
    if (src === 'model') { if (!f.get('model_id')) return toast('Немає моделі', true); Object.assign(body, { item_type: 'EXTERNAL_MODEL', model_id: +f.get('model_id') }); }
    else Object.assign(body, { item_type: 'CUSTOMER_UPLOADED_MODEL', manual: { weight_g: f.get('weight_g'), print_time_hours: f.get('print_time_hours'), plates: f.get('plates'), material: body.options.material, colors_count: body.options.colors_count } });
    const r = await POST('/estimates', body);
    $('#res').innerHTML = `<div class="panel">${estimateView(r)}${src === 'model' && r.unit_price_kop != null ? '<button class="btn primary" id="addc" style="margin-top:10px">Додати до заявки</button>' : ''}
      ${src === 'manual' ? '<p class="small muted" style="margin-top:8px">Щоб отримати точну ціну, <a href="/models/upload">завантажте файл</a> — менеджер прорахує його у слайсері.</p>' : ''}</div>`;
    $('#addc')?.addEventListener('click', async () => { await POST('/cart/items', { item_type: 'EXTERNAL_MODEL', model_id: body.model_id, qty: body.qty, options: body.options }); toast('Додано до заявки'); refreshMe(); });
    $('[data-ask-manual]')?.addEventListener('click', () => go('/models/upload'));
  });
});

// ───────────── unified request (cart + my requests) ─────────────
route('/print-request', async (_, qs) => {
  const coop = { cooperation_type: qs.get('coop') || 'RETAIL', purpose: qs.get('purpose') || 'PERSONAL' };
  const [cart, mine] = await Promise.all([GET(`/cart?cooperation_type=${coop.cooperation_type}&purpose=${coop.purpose}`), GET('/print-requests')]);
  if (S.me.unread) POST('/notifications/read').then(refreshMe);
  const sent = qs.get('sent');
  const lineHTML = (it) => {
    const ref = it.ref || {};
    const img = ref.image;
    const e = it.estimate || {};
    const isModel = it.item_type !== 'READY_PRODUCT';
    const o = it.options || {};
    return `<div class="line" data-line="${it.id}">
      ${img ? `<img src="${esc(safeUrl(img))}" alt="" referrerpolicy="no-referrer">` : `<div class="ph">${it.item_type === 'READY_PRODUCT' ? '📦' : it.item_type === 'EXTERNAL_MODEL' ? '🧊' : '📄'}</div>`}
      <div><div class="badges"><span class="badge">${TYPE[it.item_type]}</span>${it.drop_label ? `<span class="badge accent">${esc(it.drop_label)}</span>` : ''}${ref.provider ? `<span class="badge">${esc(ref.provider)}</span>` : ''}${it.item_type === 'EXTERNAL_MODEL' ? licBadge(ref.license) : ''}</div>
        <div style="font-weight:700;margin-top:4px">${ref.link ? `<a href="${esc(ref.link)}">${esc(ref.title)}</a>` : esc(it.title || ref.title || 'Позиція')}
          ${ref.source_url ? ` <a class="small" href="${esc(safeUrl(ref.source_url))}" target="_blank" rel="noopener noreferrer">оригінал ↗</a>` : ''}</div>
        ${it.files?.length ? `<div class="small muted">Файли: ${it.files.map((f) => esc(f.original_name)).join(', ')}</div>` : ''}
        ${isModel ? `<div class="opts">
          ${it.palette?.length || o.color_id ? `<select data-opt="color_id" aria-label="Колір">${(it.palette || []).some((c) => c.id === o.color_id) ? '' : `<option value="${esc(o.color_id ?? '')}" selected>${esc(o.color || 'Оберіть колір')} — недоступний</option>`}
            ${(it.palette || []).map((c) => `<option value="${c.id}" ${c.id === o.color_id ? 'selected' : ''}>${esc(c.name)}${c.surcharge_kop ? ` (+${uah(c.surcharge_kop)})` : ''}</option>`).join('')}</select>`
          : `<select data-opt="material">${S.opts.materials.filter((m) => m.available).map((m) => `<option ${m.code === o.material ? 'selected' : ''}>${esc(m.code)}</option>`).join('')}</select>`}
          <select data-opt="quality">${Object.entries(S.opts.quality).map(([k, v]) => `<option value="${k}" ${k === o.quality ? 'selected' : ''}>${esc(v.label)}</option>`).join('')}</select>
          ${it.palette?.length || o.color_id ? '' : `<input data-opt="color" placeholder="Колір" value="${esc(o.color || '')}">`}
          <input data-opt="scale" type="number" step="0.05" min="0.2" max="5" title="Масштаб" value="${esc(o.scale || 1)}">
        </div><div class="small muted" style="margin-top:4px">${optsSummary(o)}</div>` : ''}
        <input class="small" data-comment placeholder="Коментар до позиції" value="${esc(it.comment || '')}" style="margin-top:6px">
      </div>
      <div class="right">${qtyInput(it.qty)}
        <div>${e.unit_price_kop != null ? `<b>${uah(e.total_price_kop)}</b><div class="small muted">${uah(e.unit_price_kop)} / шт</div>` : '<b class="small">Потребує прорахунку</b>'}</div>
        ${accBadge(e.accuracy, e.mode)}
        <button class="btn ghost sm danger" data-del>Видалити</button></div></div>`;
  };
  const reqHTML = (r) => `<div class="panel" id="req-${r.id}">
    <div class="section-title"><h3 style="margin:0">Заявка №${esc(r.number)} ${statusBadge(r.status, r.status_label)}</h3><span class="small muted">${fmtDate(r.created_at)}</span></div>
    <div class="table-wrap"><table class="t"><thead><tr><th>Позиція</th><th class="num">К-сть</th><th class="num">Попередня</th><th class="num">Підтверджена</th><th>Точність</th></tr></thead><tbody>
      ${r.items.map((i) => `<tr><td><b>${esc(i.title)}</b><div class="small muted">${TYPE[i.item_type]} · ${itemOpts(i)}</div>${i.source_url ? `<a class="small" href="${esc(safeUrl(i.source_url))}" target="_blank" rel="noopener noreferrer">оригінал ↗</a>` : ''}</td>
        <td class="num">${i.qty}</td><td class="num">${i.preliminary_total_kop != null ? uah(i.preliminary_total_kop) : '<span class="muted">—</span>'}</td>
        <td class="num">${i.confirmed_total_kop != null ? `<b>${uah(i.confirmed_total_kop)}</b>` : '<span class="muted">—</span>'}</td><td>${accBadge(i.accuracy)}</td></tr>`).join('')}
    </tbody></table></div>
    <div class="sum"><span>Сума відомих попередніх цін</span><b>${uah(r.known_total_kop)}</b></div>
    ${r.unpriced_count && r.confirmed_total_kop == null ? `<div class="sum"><span>Позицій, що потребують прорахунку</span><b>${r.unpriced_count}</b></div>` : ''}
    ${r.confirmed_total_kop != null ? `<div class="sum total"><span>Підтверджена сума</span><span>${uah(r.confirmed_total_kop)}</span></div>` : ''}
    <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:10px">
      ${r.status === 'PRICED' ? `<button class="btn primary" data-accept="${r.id}">Погодити пропозицію ${uah(r.confirmed_total_kop)}</button>` : ''}
      ${['NEW', 'ACCEPTED', 'PRICING', 'NEEDS_CLARIFICATION', 'PRICED'].includes(r.status) ? `<button class="btn ghost danger" data-cancel="${r.id}">Скасувати заявку</button>` : ''}</div>
    ${r.status === 'NEEDS_CLARIFICATION' ? '<div class="notice warn" style="margin-top:10px">Менеджер потребує уточнення — очікуйте на зв\'язок за вказаними контактами.</div>' : ''}
  </div>`;
  app().innerHTML = `${backNav({ fallback: '/', label: 'Назад до каталогу', crumbs: [['/', 'Головна'], [null, 'Заявка']] })}
    ${sent ? `<div class="notice ok">Заявку надіслано! Менеджер отримав сповіщення. Статус і ціни відображаються нижче.</div>` : ''}
    <h1>Заявка</h1>
    ${cart.items.length ? `<div class="cols"><div class="panel" id="lines">${cart.items.map(lineHTML).join('')}</div>
      <form class="panel sticky" id="submit"><h3>Підсумок</h3>
        <div class="sum"><span>Позицій</span><b>${cart.items.length}</b></div>
        <div class="sum"><span>Сума відомих цін</span><b>${uah(cart.known_total_kop)}</b></div>
        ${cart.unpriced_count ? `<div class="sum"><span>Потребують прорахунку</span><b>${cart.unpriced_count}</b></div><p class="small muted">Позиції без ціни не включено в суму (не прирівнюються до нуля). Менеджер прорахує їх.</p>` : ''}
        ${cart.known_total_kop && cart.known_total_kop < cart.min_order_kop ? `<p class="small" style="color:var(--warn)">Мінімальна сума замовлення — ${uah(cart.min_order_kop)}.</p>` : ''}
        <p class="small muted">Попередні ціни остаточно підтверджує менеджер.</p>
        <div class="field"><label>Ім'я *</label><input name="contact_name" required maxlength="120" value="${esc(S.me.user.is_guest ? '' : S.me.user.name || '')}"></div>
        <div class="field"><label>Телефон</label><input name="contact_phone" maxlength="40" value="${esc(S.me.user.phone || '')}"></div>
        <div class="field"><label>Telegram</label><input name="contact_telegram" maxlength="60" placeholder="@username" value="${esc(S.me.user.telegram || '')}"></div>
        <div class="field"><label>E-mail</label><input name="contact_email" type="email" maxlength="120" value="${esc(S.me.user.email || '')}"></div>
        ${coopFields(coop).replace('class="grid3"', '')}
        <div class="field"><label>Бажаний термін</label><input type="date" name="desired_date"></div>
        <div class="field"><label>Коментар до заявки</label><textarea name="comment" maxlength="2000"></textarea></div>
        <button class="btn primary" style="width:100%">Надіслати заявку</button>
      </form></div>`
      : `<div class="empty"><b>🧺</b>Заявка порожня. Додайте <a href="/">готові вироби</a>, <a href="/models">моделі для друку</a> або <a href="/models/upload">свій файл</a>.</div>`}
    ${mine.length ? `<h2 style="margin-top:30px">Мої заявки</h2>${mine.map(reqHTML).join('')}` : ''}`;
  const lines = $('#lines');
  if (lines) {
    const patch = async (el, body) => { await PATCH('/cart/items/' + el.dataset.line, body); render(); };
    lines.addEventListener('change', (e) => {
      const line = e.target.closest('[data-line]'); if (!line) return;
      if (e.target.matches('.qty input')) return patch(line, { qty: qtyOf(line) });
      if (e.target.matches('[data-comment]')) return PATCH('/cart/items/' + line.dataset.line, { comment: e.target.value });
      if (e.target.matches('[data-opt]')) {
        const it = cart.items.find((x) => String(x.id) === line.dataset.line);
        const o = { ...(it.options || {}) }; $$('[data-opt]', line).forEach((i) => { o[i.dataset.opt] = i.value; });
        return patch(line, { options: o });
      }
    });
    lines.addEventListener('click', async (e) => { const d = e.target.closest('[data-del]'); if (d) { await DEL('/cart/items/' + d.closest('[data-line]').dataset.line); await refreshMe(); render(); } });
    const sf = $('#submit');
    ['cooperation_type', 'purpose'].forEach((n) => sf[n].addEventListener('change', () => {
      const u = new URLSearchParams(location.search); u.set('coop', sf.cooperation_type.value); u.set('purpose', sf.purpose.value); go('/print-request?' + u, true);
    }));
    sf.addEventListener('submit', async (e) => {
      e.preventDefault();
      const r = await POST('/print-requests', Object.fromEntries(new FormData(sf)));
      toast(`Заявку №${r.number} надіслано`); await refreshMe(); go('/print-request?sent=' + r.id);
    });
  }
  app().onclick = async (e) => {
    const a = e.target.closest('[data-accept]'), c = e.target.closest('[data-cancel]');
    if (!a && !c) return;
    if (c && !confirm('Скасувати заявку?')) return;
    await POST(`/print-requests/${(a || c).dataset[a ? 'accept' : 'cancel']}/${a ? 'accept' : 'cancel'}`);
    toast(a ? 'Пропозицію погоджено — ціну зафіксовано' : 'Заявку скасовано');
    render();
  };
});

// ───────────── favorites & collections ─────────────
const PRESETS = ['Для дітей', 'Для магазину', 'Для подарунків', 'Для оптового замовлення', 'Моя колекція'];

async function collectionPicker(ref) {
  const cols = await GET('/collections');
  modal('Додати до колекції', `
    <div style="display:flex;flex-direction:column;gap:8px">${cols.map((c) => `<button class="btn" data-col="${c.id}">${esc(c.name)} <span class="muted">(${c.items.length})</span></button>`).join('') || '<p class="muted">Ще немає колекцій</p>'}</div>
    <form id="nc" style="margin-top:14px"><label>Нова колекція</label><div class="toolbar" style="margin:0"><input name="name" maxlength="80" required placeholder="Назва" list="presets"><button class="btn dark">Створити й додати</button></div>
      <datalist id="presets">${PRESETS.map((p) => `<option value="${p}">`).join('')}</datalist></form>`, (m, close) => {
    m.addEventListener('click', async (e) => {
      const b = e.target.closest('[data-col]'); if (!b) return;
      await POST(`/collections/${b.dataset.col}/items`, { ...ref, qty: 1 }); toast('Додано до колекції'); close();
    });
    $('#nc', m).addEventListener('submit', async (e) => {
      e.preventDefault(); const c = await POST('/collections', { name: e.target.name.value });
      await POST(`/collections/${c.id}/items`, { ...ref, qty: 1 }); toast(`Додано до «${c.name}»`); close();
    });
  });
}

route('/my-collections', async (_, qs) => {
  const tab = qs.get('tab') || 'fav';
  const [favs, cols] = await Promise.all([GET('/favorites'), GET('/collections')]);
  const itemCard = (it, foot, key) => {
    const r = it.ref || {};
    return ProductCard({
      key, href: safeInternal(r.link) || '#', img: r.image, external: !it.product_id, title: r.title || '—', noimg: it.product_id ? '<b>📦</b>' : '<b>🧊</b>',
      status: `<span class="badge">${it.product_id ? 'Готовий виріб' : esc(r.provider || 'Модель')}</span>`,
      meta: it.product_id ? (S.catName[r.category] || '') : (r.provider || ''),
      middle: `<div class="row">${r.price_kop != null ? `<span class="price">${uah(r.price_kop)}</span>` : '<span class="badge">Ціна після прорахунку</span>'}${it.model_id ? licBadge(r.license) : ''}</div>`,
      foot,
    });
  };
  const favType = (f) => f.product_id ? 'READY_PRODUCT' : 'EXTERNAL_MODEL';
  app().innerHTML = `${backNav({ fallback: '/', label: 'Назад до каталогу', crumbs: [['/', 'Головна'], [null, tab === 'col' ? 'Колекції' : 'Обране']] })}
    <h1>Обране та колекції</h1>
    <div class="tabs"><a class="chip ${tab === 'fav' ? 'on' : ''}" href="/my-collections">♥ Обране (${favs.length})</a><a class="chip ${tab === 'col' ? 'on' : ''}" href="/my-collections?tab=col">Колекції (${cols.length})</a></div>
    ${tab === 'fav' ? (favs.length ? `<p class="muted">Готові вироби та моделі для друку — в одному списку.</p>${gridHTML(favs.map((f) => itemCard(f, `
        <div class="actions">${qtyInput(1)}<button class="btn primary sm" data-act="${f.product_id ? 'add-product' : 'add-model'}" data-id="${f.product_id || f.model_id}">До заявки</button></div>
        <div class="actions"><button class="btn ghost sm" data-tocol='${esc(JSON.stringify(f.product_id ? { item_type: 'READY_PRODUCT', product_id: f.product_id } : { item_type: 'EXTERNAL_MODEL', model_id: f.model_id }))}'>+ До колекції</button>
          <span style="flex:0 0 auto">${heartBtn(favType(f), f.product_id || f.model_id, true)}</span></div>`, (f.product_id ? 'p' : 'm') + (f.product_id || f.model_id))).join(''))}`
      : '<div class="empty"><b>♡</b>Тут з’являться вироби та моделі, які ви вподобаєте.</div>')
    : `<form class="panel" id="newcol"><label>Створити колекцію</label><div class="toolbar" style="margin:0"><input name="name" required maxlength="80" placeholder="Назва колекції"><button class="btn dark">Створити</button></div>
        <div class="chips" style="margin:10px 0 0">${PRESETS.map((p) => `<button type="button" class="chip" data-preset="${p}">+ ${p}</button>`).join('')}</div></form>
      ${cols.map((c) => `<div class="panel" data-colid="${c.id}"><div class="section-title"><h3 style="margin:0">${esc(c.name)} <span class="muted small">${c.items.length} поз.</span></h3>
        <div style="display:flex;gap:6px;flex-wrap:wrap"><button class="btn primary sm" data-colcart="${c.id}" ${c.items.length ? '' : 'disabled'}>Додати всю колекцію до заявки</button>
        <button class="btn ghost sm" data-colren="${c.id}">Перейменувати</button><button class="btn ghost sm danger" data-coldel="${c.id}">Видалити</button></div></div>
        ${c.items.length ? gridHTML(c.items.map((it) => itemCard(it, `<div data-ci="${it.id}" style="display:flex;flex-direction:column;gap:6px">
            <input class="cmt" data-cicomment placeholder="Особистий коментар" value="${esc(it.comment || '')}" aria-label="Коментар">
            <div class="actions">${qtyInput(it.qty)}<button class="btn ghost sm danger" data-cidel>Прибрати</button></div></div>`, `c${c.id}-${it.id}`)).join(''))
        : '<p class="muted small">Порожня. Додавайте позиції кнопкою «+ До колекції».</p>'}</div>`).join('')}`}`;
  app().onclick = async (e) => {
    const t = e.target;
    const tc = t.closest('[data-tocol]'); if (tc) return collectionPicker(JSON.parse(tc.dataset.tocol));
    const pr = t.closest('[data-preset]'); if (pr) { await POST('/collections', { name: pr.dataset.preset }); return render(); }
    const cc = t.closest('[data-colcart]'); if (cc) { const r = await POST(`/collections/${cc.dataset.colcart}/to-cart`); toast(`Додано до заявки: ${r.added} поз.`); await refreshMe(); return; }
    const cd = t.closest('[data-coldel]'); if (cd && confirm('Видалити колекцію?')) { await DEL('/collections/' + cd.dataset.coldel); return render(); }
    const cr = t.closest('[data-colren]'); if (cr) { const n = prompt('Нова назва'); if (n) { await PATCH('/collections/' + cr.dataset.colren, { name: n }); render(); } return; }
    const del = t.closest('[data-cidel]'); if (del) { const row = del.closest('[data-ci]'); await DEL(`/collections/${row.closest('[data-colid]').dataset.colid}/items/${row.dataset.ci}`); return render(); }
  };
  app().onchange = async (e) => {
    const row = e.target.closest('[data-ci]'); if (!row) return;
    const cid = row.closest('[data-colid]').dataset.colid;
    if (e.target.matches('.qty input')) await PATCH(`/collections/${cid}/items/${row.dataset.ci}`, { qty: qtyOf(row) });
    if (e.target.matches('[data-cicomment]')) await PATCH(`/collections/${cid}/items/${row.dataset.ci}`, { comment: e.target.value });
  };
  $('#newcol')?.addEventListener('submit', async (e) => { e.preventDefault(); await POST('/collections', { name: e.target.name.value }); render(); });
});

// ───────────── auth ─────────────
route('/login', async (_, qs) => {
  const next = safeInternal(qs.get('next')) || '/';
  app().innerHTML = `${backNav({ fallback: '/', label: 'Назад до каталогу', crumbs: [['/', 'Головна'], [null, 'Вхід']] })}<div class="grid2" style="max-width:860px;margin:0 auto;gap:20px">
    <form class="panel" id="lf"><h2>Вхід</h2><div class="field"><label>E-mail</label><input name="email" type="email" required autocomplete="username"></div>
      <div class="field"><label>Пароль</label><input name="password" type="password" required autocomplete="current-password"></div><button class="btn primary">Увійти</button></form>
    <form class="panel" id="rf"><h2>Реєстрація</h2><p class="small muted">Обране, колекції та заявки, створені як гість, збережуться.</p>
      <div class="field"><label>Ім'я</label><input name="name" required maxlength="120"></div><div class="field"><label>E-mail</label><input name="email" type="email" required></div>
      <div class="field"><label>Телефон</label><input name="phone" maxlength="40"></div><div class="field"><label>Пароль (від 8 символів)</label><input name="password" type="password" minlength="8" required autocomplete="new-password"></div>
      <button class="btn dark">Зареєструватися</button></form></div>`;
  $('#lf').addEventListener('submit', async (e) => {
    e.preventDefault(); await POST('/auth/login', Object.fromEntries(new FormData(e.target))); await refreshMe();
    if (S.me.user.role === 'admin') toast('Ви увійшли як адміністратор. Адмінпанель — кнопка ⚙ у шапці сайту.');
    go(next, true);
  });
  $('#rf').addEventListener('submit', async (e) => { e.preventDefault(); await POST('/auth/register', Object.fromEntries(new FormData(e.target))); await refreshMe(); toast('Обліковий запис створено'); go(next, true); });
});

// ───────────── boot ─────────────
async function boot() {
  try {
    const [me, opts, cats, provs] = await Promise.all([GET('/me'), GET('/pricing/options'), GET('/categories'), GET('/model-providers')]);
    Object.assign(S, { me, opts, cats, providers: provs, catName: Object.fromEntries(cats.map((c) => [c.slug, c.name])) });
  } catch (e) {
    app().innerHTML = `<div class="empty"><b>⚠️</b>Не вдалося підключитися до сервера: ${esc(e.message)}</div>`;
    return;
  }
  render();
}
window.HUB = { $, $$, esc, safeUrl, uah, hours, fmtDate, api, GET, POST, PATCH, DEL, toast, modal, route, go, render, refreshMe, S,
  backNav, crumbsHTML, safeInternal, guardPage, markSaved, ProductCard, gridHTML,
  swatch, swatchBg, accBadge, licBadge, rightBadge, statusBadge, optsSummary, itemOpts, qtyInput, qtyOf, TYPE, MODE, ACC, LIC, app };
document.addEventListener('DOMContentLoaded', boot);
