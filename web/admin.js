/* PrinterOk — admin panel & supplier cabinet */
'use strict';
(() => {
  const { $, $$, esc, safeUrl, uah, hours, fmtDate, GET, POST, PATCH, DEL, api, toast, modal, route, go, render, S,
    accBadge, licBadge, rightBadge, statusBadge, itemOpts, TYPE, MODE, LIC, app, backNav, guardPage, markSaved } = window.HUB;

  const PUT_ = (path, body) => api('PUT', path, body);
  const toUah = (k) => k == null ? '' : String(+(k / 100).toFixed(2));
  // Sidebar. [href, label] = working page; [null, label, tag] = module not built yet (shown, not clickable — no fake buttons).
  const SOON = 'скоро';
  const NAV = [
    ['Огляд', [['/admin', 'Dashboard']]],
    ['Каталог', [['/admin/products', 'Готові товари'], ['/admin/model-library', 'Зовнішні 3D-моделі'], ['/admin/palettes', 'Палітри моделей'], ['/admin/categories', 'Категорії'],
      [null, 'Вікові категорії', SOON], [null, 'Фотографії', 'у картці товару'], [null, 'Колекції', SOON],
      ['/admin/model-providers', 'Провайдери моделей'], ['/admin/licenses', 'Ліцензії']]],
    ['Продажі', [['/admin/model-quotes', 'Заявки'], [null, 'Замовлення', SOON], [null, 'Клієнти', SOON],
      [null, 'Комерційні пропозиції', 'у заявках'], ['/admin/pricing-engine', 'Ціноутворення і знижки'],
      [null, 'Роздріб / опт / реалізація', 'у картці товару']]],
    ['Виробництво', [['/admin/drops', 'Актуальне / PRINT DROP'], [null, 'Виробничі партії', 'у PRINT DROP'], [null, 'Планування', 'план у партії'],
      [null, 'Постачальники', SOON], ['/admin/printer-rates', 'Принтери і тарифи'], ['/admin/slicing-jobs', 'Слайсинг'],
      [null, 'Контроль якості', SOON], [null, 'Брак', SOON]]],
    ['Матеріали', [['/admin/material-receipts', 'Надходження матеріалів'], ['/admin/colors', 'Бібліотека кольорів'],
      [null, 'Залишки матеріалів', 'у бібліотеці'], ['/admin/material-rates', 'Тарифи матеріалів'], [null, 'Резервування', 'потреба в партії']]],
    ['Партнерські магазини', [['/admin/partner-shops', 'Магазини'], [null, 'Товари під реалізацію', SOON], [null, 'Передачі товарів', SOON],
      [null, 'Продажі', SOON], [null, 'Повернення', SOON], [null, 'Взаєморозрахунки', SOON], [null, 'Заборгованість', SOON]]],
    ['Управління бізнесом', [[null, 'Склад', 'у картці товару'], [null, 'Фінанси', SOON], [null, 'Аналітика', SOON], [null, 'Excel', SOON],
      [null, 'Документи', SOON], ['/admin/audit', 'Telegram і аудит'], ['/admin/telegram-ai', 'Telegram AI Admin'], [null, 'Автоматизації', SOON],
      [null, 'Налаштування сайту', SOON]]],
  ];
  const TITLES = Object.fromEntries(NAV.flatMap(([, items]) => items.filter(([h]) => h).map(([h, l]) => [h, l])));
  TITLES['/admin'] = 'Адмінпанель';
  Object.assign(S.pageTitles, TITLES);
  const H = ['/', 'Головна'], A = ['/admin', 'Адмінпанель'];

  // shell(html, { crumbs, fallback, label }) — every admin page gets "← Назад" + breadcrumbs above the panel.
  const shell = (html, nav = {}) => {
    const p = location.pathname;
    const isRoot = p === '/admin';
    const crumbs = nav.crumbs || (isRoot ? [H, [null, 'Адмінпанель']] : [H, A, [null, TITLES[p] || 'Розділ']]);
    const back = backNav({ fallback: nav.fallback || (isRoot ? '/' : '/admin'), label: nav.label || (isRoot ? 'Назад до магазину' : 'Назад до адмінпанелі'), crumbs });
    const isActive = (h) => p === h || (h !== '/admin' && p.startsWith(h + '/'));
    const menu = NAV.map(([g, items]) => `<div class="grp">${esc(g)}</div>${items.map(([h, l, tag]) => h
      ? `<a href="${h}" class="${isActive(h) ? 'active' : ''}" ${isActive(h) ? 'aria-current="page"' : ''}>${esc(l)}</a>`
      : `<span class="soon" title="${tag === SOON ? 'Модуль ще не реалізовано' : 'Керується в іншому розділі'}">${esc(l)}<i>${esc(tag)}</i></span>`).join('')}`).join('');
    app().innerHTML = `${back}<div class="admin"><details class="side" ${window.innerWidth > 900 ? 'open' : ''}>
      <summary class="btn" style="width:100%;justify-content:space-between">☰ Меню адмінпанелі <span class="muted small">${esc(TITLES[p] || '')}</span></summary>
      <nav aria-label="Розділи адмінпанелі">${menu}</nav></details><div id="adm">${html}</div></div>`;
    return $('#adm');
  };
  const STATUSES = { NEW: 'Нова', ACCEPTED: 'Прийнята', PRICING: 'На прорахунку', NEEDS_CLARIFICATION: 'Потрібне уточнення', PRICED: 'Пропозицію надіслано',
    AGREED: 'Погоджено клієнтом', IN_PRODUCTION: 'У виробництві', READY: 'Готово', CANCELLED: 'Скасовано' };
  const COOP = { RETAIL: 'Роздріб', WHOLESALE: 'Опт', CONSIGNMENT: 'Реалізація', PARTNER: 'Партнер' };
  const opt = (pairs, v) => pairs.map(([k, l]) => `<option value="${esc(k)}" ${String(k) === String(v) ? 'selected' : ''}>${esc(l)}</option>`).join('');
  const formObj = (f) => Object.fromEntries(new FormData(f));

  // ═════════ dashboard ═════════
  route('/admin', async () => {
    const d = await GET('/admin/dashboard');
    const t = await GET('/admin/tools');
    shell(`<h1>Огляд</h1>
      ${d.weak_password_accounts?.length ? `<div class="notice bad"><b>Небезпечні паролі.</b> Облікові записи ${d.weak_password_accounts.map((e) => `<b>${esc(e)}</b>`).join(', ')}
        досі використовують стандартний пароль із старої документації. Змініть пароль: <code>python -m app.manage set-password --email …</code>
        або зніміть права: <code>python -m app.manage demote --email …</code></div>` : ''}
      ${d.telegram_configured ? '' : '<div class="notice warn">Telegram не налаштовано: задайте TELEGRAM_BOT_TOKEN і TELEGRAM_CHAT_ID у файлі .env. Заявки зберігаються в базі, а сповіщення записуються в журнал зі статусом NOT_CONFIGURED.</div>'}
      <div class="stats">
        <a class="stat" href="/admin/model-quotes?status=NEW" style="text-decoration:none"><b>${d.requests_new}</b><span>Нових заявок</span></a>
        <a class="stat" href="/admin/model-quotes" style="text-decoration:none"><b>${d.requests_pricing}</b><span>Очікують прорахунку</span></a>
        <div class="stat"><b>${d.requests_total}</b><span>Усього заявок</span></div>
        <a class="stat" href="/admin/model-library" style="text-decoration:none"><b>${d.models}</b><span>Моделей (${d.models_unpublished} приватних)</span></a>
        <a class="stat" href="/admin/licenses?status=UNKNOWN" style="text-decoration:none"><b>${d.licenses_unknown}</b><span>Ліцензій не перевірено</span></a>
        <div class="stat"><b>v${d.pricing_version}</b><span>Версія тарифів</span></div>
        <div class="stat"><b>${d.telegram_failed}</b><span>Помилок Telegram</span></div>
      </div>
      <div class="grid2" style="gap:16px">
        <div class="panel"><h3>Найчастіше лайкають</h3>${d.top_liked.length ? `<ol>${d.top_liked.map((m) => `<li>${esc(m.title)} <span class="muted">— ${m.likes} ♥</span></li>`).join('')}</ol>` : '<p class="muted">Ще немає даних</p>'}</div>
        <div class="panel"><h3>Очікують прорахунку</h3>${t.pending.length ? t.pending.map((r) => `<div><a href="/admin/model-quotes?id=${r.id}">№${esc(r.number)}</a> · ${statusBadge(r.status, STATUSES[r.status])} · без ціни: ${r.unpriced_count}</div>`).join('') : '<p class="muted">Немає</p>'}</div>
      </div>
      <div class="panel"><h3>AI-керування (контрольовані інструменти)</h3><p class="small muted">Майбутній AI-бот виконуватиме лише ці backend-інструменти; усі суми рахує Pricing Engine, а кожна дія потрапляє в аудит.</p>
        <ul class="small">${Object.entries(t.tools).map(([k, v]) => `<li><code>${esc(k)}</code> — ${esc(v)}</li>`).join('')}</ul></div>`);
  }, { role: 'admin' });

  // ═════════ requests ═════════
  route('/admin/model-quotes', async (_, qs) => {
    if (qs.get('id')) return requestDetail(+qs.get('id'));
    const st = qs.get('status') || '';
    const list = await GET('/admin/requests' + (st ? '?status=' + st : ''));
    const el = shell(`<div class="section-title"><h1>Заявки</h1></div>
      <div class="chips"><a class="chip ${!st ? 'on' : ''}" href="/admin/model-quotes">Усі</a>${Object.entries(STATUSES).map(([k, l]) => `<a class="chip ${st === k ? 'on' : ''}" href="/admin/model-quotes?status=${k}">${l}</a>`).join('')}</div>
      ${list.length ? `<div class="table-wrap"><table class="t"><thead><tr><th>№</th><th>Дата</th><th>Клієнт</th><th>Співпраця</th><th>Статус</th><th class="num">Позицій</th><th class="num">Відомі ціни</th><th class="num">Без ціни</th></tr></thead><tbody>
        ${list.map((r) => `<tr class="clickable" data-id="${r.id}"><td><b>${esc(r.number)}</b></td><td>${fmtDate(r.created_at)}</td><td>${esc(r.contact_name)}<div class="small muted">${esc(r.contact_phone || r.contact_telegram || r.contact_email || '')}</div></td>
          <td>${COOP[r.cooperation_type] || r.cooperation_type}${r.purpose === 'RESALE' ? ' · <span class="badge warn">продаж</span>' : ''}</td><td>${statusBadge(r.status, r.status_label)}</td>
          <td class="num">${r.items_count}</td><td class="num">${uah(r.known_total_kop)}</td><td class="num">${r.unpriced_count ? `<span class="badge bad">${r.unpriced_count}</span>` : '0'}</td></tr>`).join('')}
      </tbody></table></div>` : '<div class="empty"><b>📭</b>Заявок немає</div>'}`);
    el.onclick = (e) => { const tr = e.target.closest('tr[data-id]'); if (tr) go('/admin/model-quotes?id=' + tr.dataset.id); };
  }, { role: 'admin' });

  async function requestDetail(id) {
    const r = await GET('/admin/requests/' + id);
    const sum = r.items.reduce((a, i) => a + (i.supplier_cost_kop != null ? i.supplier_cost_kop * i.qty : 0), 0);
    const btns = [['ACCEPTED', 'Прийняти'], ['PRICING', 'Взяти на прорахунок'], ['NEEDS_CLARIFICATION', 'Потрібне уточнення'], ['IN_PRODUCTION', 'У виробництві'], ['READY', 'Готово'], ['CANCELLED', 'Скасувати']];
    const el = shell(`<div class="section-title"><h1>Заявка №${esc(r.number)} ${statusBadge(r.status, r.status_label)}</h1><span class="muted small">${fmtDate(r.created_at)}</span></div>
      <div class="grid2" style="gap:16px">
        <div class="panel"><h3>Клієнт</h3><dl class="kv"><dt>Ім'я</dt><dd>${esc(r.contact_name)}</dd><dt>Телефон</dt><dd>${esc(r.contact_phone || '—')}</dd>
          <dt>Telegram</dt><dd>${esc(r.contact_telegram || '—')}</dd><dt>E-mail</dt><dd>${esc(r.contact_email || '—')}</dd>
          <dt>Тип / співпраця</dt><dd>${esc(r.customer_type)} · ${COOP[r.cooperation_type] || ''} · ${r.purpose === 'RESALE' ? '<b>для продажу</b>' : 'особисте'}</dd>
          <dt>Термін</dt><dd>${esc(r.desired_date || '—')}</dd><dt>Коментар</dt><dd>${esc(r.comment || '—')}</dd></dl></div>
        <div class="panel"><h3>Керування</h3>
          <div style="display:flex;gap:6px;flex-wrap:wrap">${btns.map(([s, l]) => `<button class="btn sm ${s === 'CANCELLED' ? 'danger' : ''}" data-st="${s}" ${r.status === s ? 'disabled' : ''}>${l}</button>`).join('')}</div>
          <div class="field" style="margin-top:12px"><label>Постачальник</label><select id="sup"><option value="">— не призначено —</option>${opt(r.suppliers.map((s) => [s.id, s.name + ' · ' + s.email]), r.assigned_supplier_id)}</select></div>
          ${r.production_blockers.length ? `<div class="notice bad small"><b>Виробництво заблоковано:</b><ul style="margin:4px 0 0;padding-left:18px">${r.production_blockers.map((p) => `<li>${esc(p)}</li>`).join('')}</ul></div>` : '<div class="notice ok small">Перевірку ліцензій і цін для виробництва пройдено.</div>'}
          <button class="btn ghost sm" id="reest">Перерахувати за поточними тарифами</button> <button class="btn ghost sm" id="tgre">Надіслати в Telegram ще раз</button>
          <div id="reest-out"></div></div>
      </div>
      <div class="panel"><div class="section-title"><h3 style="margin:0">Позиції</h3><span class="small muted">Сума відомих попередніх цін: <b>${uah(r.known_total_kop)}</b> · без ціни: <b>${r.unpriced_count}</b>${sum ? ` · собівартість постачальника: <b>${uah(sum)}</b>` : ''}</span></div>
        <div class="table-wrap"><table class="t"><thead><tr><th>#</th><th>Позиція</th><th class="num">К-сть</th><th>Попередня ціна</th><th class="num">Собівартість пост.</th><th>Кінцева ціна / шт, грн</th></tr></thead><tbody>
        ${r.items.map((i) => `<tr data-item="${i.id}"><td>${i.position}</td>
          <td style="min-width:260px">${i.image_url ? `<img src="${esc(safeUrl(i.image_url))}" alt="" style="width:56px;height:56px;object-fit:cover;border-radius:8px;float:left;margin-right:10px" referrerpolicy="no-referrer">` : ''}
            <b>${esc(i.title)}</b><div class="small muted">${TYPE[i.item_type]}${i.provider_id ? ' · ' + esc(i.provider_id) : ''}</div>
            <div class="small">${itemOpts(i)}</div>${i.comment ? `<div class="small">💬 ${esc(i.comment)}</div>` : ''}
            <div class="badges" style="margin-top:4px">${licBadge(i.license_status)}${i.source_url ? `<a class="badge" href="${esc(safeUrl(i.source_url))}" target="_blank" rel="noopener noreferrer">оригінал ↗</a>` : ''}
              ${i.model_id ? `<a class="badge" href="/admin/model-library?q=${encodeURIComponent(i.title)}">у бібліотеці</a>` : ''}</div>
            ${i.files?.length ? `<div class="small">Файли: ${i.files.map((f) => `<a href="/api/v1/uploads/${f.id}/download" download>${esc(f.original_name)}</a> ${f.rights_declared ? '' : '<span class="badge warn">права не заявлені</span>'}`).join(', ')}</div>
              <label class="check small"><input type="checkbox" data-rights ${i.rights_verified ? 'checked' : ''}> Права на продаж підтверджено менеджером</label>` : ''}
            ${(i.model_id || i.files?.length) ? `<button class="btn ghost sm" data-slice="${i.model_id || ''}" data-upload="${i.files?.[0]?.id || ''}">→ Слайсинг</button>` : ''}</td>
          <td class="num">${i.qty}</td>
          <td>${i.preliminary_unit_kop != null ? `<b>${uah(i.preliminary_unit_kop)}</b> / шт<div class="small">${uah(i.preliminary_total_kop)}</div>` : '<span class="badge bad">немає</span>'}
            <div>${accBadge(i.preliminary_accuracy, i.pricing_mode)}</div><div class="small muted">${esc(MODE[i.pricing_mode] || '')}${i.pricing_version_id ? ` · тариф #${i.pricing_version_id}` : ''}</div>
            ${i.estimate ? `<details><summary class="small">Розрахунок</summary><table class="breakdown">${i.estimate.lines.map((l) => `<tr><td>${esc(l.label)}<div class="muted">${esc(l.detail || '')}</div></td><td>${uah(l.amount_kop)}</td></tr>`).join('')}</table>
              ${i.estimate.manual_reasons?.length ? `<div class="small" style="color:var(--bad)">${esc(i.estimate.manual_reasons.join('; '))}</div>` : ''}
              ${i.estimate.is_stale ? `<div class="small" style="color:var(--warn)">⚠ Застарів: ${esc(i.estimate.stale_reasons.join(', '))}</div>` : ''}</details>` : ''}</td>
          <td class="num">${i.supplier_cost_kop != null ? uah(i.supplier_cost_kop) : '—'}</td>
          <td style="min-width:170px">${i.confirmed_unit_kop != null ? `<div><b>${uah(i.confirmed_unit_kop)}</b> ${accBadge(i.accuracy)}</div>` : ''}
            ${['AGREED', 'IN_PRODUCTION', 'READY', 'CANCELLED'].includes(r.status) ? '' : `<input data-price inputmode="decimal" placeholder="${toUah(i.confirmed_unit_kop ?? i.preliminary_unit_kop) || 'грн'}" value="${toUah(i.confirmed_unit_kop)}">`}</td></tr>`).join('')}
        </tbody></table></div>
        ${['AGREED', 'IN_PRODUCTION', 'READY', 'CANCELLED'].includes(r.status) ? '<p class="small muted" style="margin-top:10px">Ціни зафіксовано погодженою пропозицією — зміни тарифів на них не впливають.</p>' : `
        <div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-top:12px">
          <button class="btn primary" id="confirm">Погодити ціни та надіслати пропозицію клієнту</button>
          <label class="check small"><input type="checkbox" id="belowmin"> Дозволити ціну нижче мінімальної</label>
          <span class="small muted">Порожнє поле = використати попередню ціну.</span></div>`}
      </div>
      <div class="grid2" style="gap:16px">
        <div class="panel"><h3>Комерційні пропозиції</h3>${r.quote_versions.length ? r.quote_versions.map((v) => `<div class="sum"><span>v${v.version} · ${fmtDate(v.created_at)} · <span class="badge ${v.status === 'ACCEPTED' ? 'ok' : v.status === 'OFFERED' ? 'info' : ''}">${v.status}</span></span><b>${uah(v.total_kop)}</b></div>`).join('') : '<p class="muted small">Ще не надсилались</p>'}
          <h3 style="margin-top:14px">Оцінки постачальника</h3>${r.supplier_quotes.length ? r.supplier_quotes.map((q) => `<div class="small">Поз. ${r.items.find((i) => i.id === q.item_id)?.position}: ${uah(q.unit_cost_kop)} / шт${q.material_g ? ` · ${esc(q.material_g)} г` : ''}${q.print_time_seconds ? ` · ${hours(q.print_time_seconds)}` : ''}${q.lead_days != null ? ` · ${q.lead_days} дн.` : ''}${q.comment ? ` · ${esc(q.comment)}` : ''} <span class="muted">(${esc(q.source)}, ${fmtDate(q.created_at)})</span></div>`).join('') : '<p class="muted small">Немає</p>'}</div>
        <div class="panel"><h3>Історія</h3><ul class="timeline">${r.history.map((h) => `<li>${fmtDate(h.created_at)} — ${esc(STATUSES[h.to_status] || h.to_status)} <span class="muted">(${esc(h.actor_label || '')} · ${esc(h.source)})</span>${h.note ? ` — ${esc(h.note)}` : ''}</li>`).join('')}</ul>
          <h3 style="margin-top:14px">Telegram</h3>${r.telegram_log.map((n) => `<div class="small">${fmtDate(n.created_at)} · <span class="badge ${n.status === 'SENT' ? 'ok' : n.status === 'FAILED' ? 'bad' : 'warn'}">${n.status}</span> ${esc(n.error || '')}</div>`).join('') || '<p class="muted small">Немає записів</p>'}</div>
      </div>`, { fallback: '/admin/model-quotes', label: 'Назад до заявок',
      crumbs: [H, A, ['/admin/model-quotes', 'Заявки'], [null, `Заявка №${r.number}`]] });
    el.onclick = async (e) => {
      const st = e.target.closest('[data-st]');
      if (st) { await POST(`/admin/requests/${id}/status`, { status: st.dataset.st }); toast('Статус змінено'); return render(); }
      if (e.target.id === 'confirm') {
        const prices = {};
        $$('tr[data-item]', el).forEach((tr) => { const v = $('[data-price]', tr)?.value.trim(); if (v) prices[tr.dataset.item] = v; });
        await POST('/admin/confirm-quote', { request_id: id, prices_uah: prices, allow_below_min: $('#belowmin').checked });
        toast('Пропозицію надіслано клієнту'); return render();
      }
      if (e.target.id === 'reest') {
        const x = await GET(`/admin/requests/${id}/re-estimate`);
        $('#reest-out').innerHTML = `<div class="small" style="margin-top:8px">${x.items.map((i) => `${i.position}. ${esc(i.title)}: ${i.unit_kop != null ? uah(i.unit_kop) + ' / шт' : 'потребує ручного прорахунку'} ${accBadge(i.accuracy)}`).join('<br>')}</div>`;
        return;
      }
      if (e.target.id === 'tgre') { const x = await POST(`/admin/requests/${id}/telegram-resend`); toast(x.configured ? 'Надсилаємо…' : 'Telegram не налаштовано — запис додано в журнал'); return; }
      const sl = e.target.closest('[data-slice]');
      if (sl) {
        const tr = sl.closest('tr[data-item]');
        await POST('/admin/slicing-jobs', { slicer: 'manual', model_id: sl.dataset.slice ? +sl.dataset.slice : null, upload_id: sl.dataset.upload ? +sl.dataset.upload : null, request_item_id: +tr.dataset.item });
        toast('Завдання слайсингу створено'); go('/admin/slicing-jobs');
      }
    };
    el.onchange = async (e) => {
      if (e.target.id === 'sup') { await POST(`/admin/requests/${id}/assign`, { supplier_id: e.target.value ? +e.target.value : null }); toast('Постачальника призначено'); }
      if (e.target.matches('[data-rights]')) { await POST(`/admin/requests/${id}/items/${e.target.closest('tr').dataset.item}/rights`, { verified: e.target.checked }); render(); }
    };
  }

  // ═════════ model library ═════════
  route('/admin/model-library', async (_, qs) => {
    const q = qs.get('q') || '', prov = qs.get('provider') || '';
    const res = await GET('/admin/models?' + new URLSearchParams({ q, provider: prov }));
    const el = shell(`<div class="section-title"><h1>Бібліотека моделей</h1><a class="btn primary" href="/models/import">+ Імпорт / ручне додавання</a></div>
      <form class="toolbar" id="f"><div class="search"><input name="q" value="${esc(q)}" placeholder="Пошук"></div>
        <select name="provider"><option value="">Усі джерела</option>${opt(S.providers.map((p) => [p.id, p.name]), prov)}</select><button class="btn">Знайти</button></form>
      <div class="panel" style="margin-bottom:12px"><div class="toolbar" style="margin:0"><b class="small">Масові дії з вибраними (<span id="selcnt">0</span>):</b>
        <button class="btn sm" id="bulkprice">Встановити ціну / коефіцієнт</button><button class="btn sm" id="bulklock">Заблокувати авторозрахунок</button><button class="btn sm" id="bulkunlock">Розблокувати</button></div>
        <form class="toolbar" id="bump" style="margin:10px 0 0"><span class="small">Змінити ціни категорії:</span><select name="category">${opt(S.cats.map((c) => [c.slug, c.name]))}</select>
          <input name="percent" style="width:90px" placeholder="+10" required><span class="small">%</span><button class="btn sm dark">Застосувати</button>
          <span class="small muted">Фіксовані ціни моделей категорії та коефіцієнт для авторозрахунку. Погоджені заявки не змінюються.</span></form></div>
      <div class="table-wrap"><table class="t"><thead><tr><th><input type="checkbox" id="all"></th><th></th><th>Модель</th><th>Ліцензія</th><th>Дані друку</th><th>Ціна</th><th>Дії</th></tr></thead><tbody>
      ${res.items.map((m) => `<tr data-id="${m.id}"><td><input type="checkbox" data-sel></td>
        <td>${m.all_images[0] ? `<img src="${esc(safeUrl(m.all_images[0].url))}" style="width:56px;height:56px;object-fit:cover;border-radius:8px" alt="" referrerpolicy="no-referrer">` : '🧊'}</td>
        <td><a href="/models/${esc(m.provider_id)}/${encodeURIComponent(m.external_id)}"><b>${esc(m.title)}</b></a><div class="small muted">${esc(m.provider_name)} · ${esc((m.categories || []).map((c) => S.catName[c] || c).join(', '))}</div>
          <div class="badges">${m.is_published ? '<span class="badge ok">опубліковано</span>' : '<span class="badge warn">приватна</span>'}<span class="badge ${m.image_usage_permission === 'ALLOWED' ? 'ok' : ''}">фото: ${esc(m.image_usage_permission)}</span><span class="badge">♥ ${m.likes_count}</span></div></td>
        <td>${licBadge(m.commercial_license_status)}</td>
        <td class="small">${m.profile ? `${esc(m.profile.weight_g)} г · ${hours(m.profile.print_time_seconds)}<br><span class="badge ${m.profile.source === 'SLICED' ? 'info' : 'warn'}">${esc(m.profile.source)}</span>` : '<span class="badge bad">немає</span>'}</td>
        <td class="small">${m.override?.retail_price_kop != null ? `<b>${uah(m.override.retail_price_kop)}</b>` : '<span class="muted">авто/ручна</span>'}
          ${m.override?.custom_coef ? `<br>коеф. ×${esc(m.override.custom_coef)}` : ''}${m.override?.auto_locked ? '<br><span class="badge warn">авто заблоковано</span>' : ''}
          ${m.wholesale_tiers.length ? `<br>опт: ${m.wholesale_tiers.map((w) => `${w.min_qty}+ → ${uah(w.unit_price_kop)}`).join(', ')}` : ''}</td>
        <td><div style="display:flex;gap:4px;flex-wrap:wrap"><button class="btn sm" data-a="edit">Редагувати</button><button class="btn sm" data-a="price">Ціна</button>
          <button class="btn sm" data-a="profile">Дані друку</button><a class="btn sm" href="/admin/palettes/${m.id}">Палітра</a><button class="btn sm" data-a="pub">${m.is_published ? 'Сховати' : 'Опублікувати'}</button>
          <a class="btn sm" href="/admin/licenses?model=${m.id}">Ліцензія</a><button class="btn sm" data-a="product">→ Товар</button><button class="btn ghost sm danger" data-a="del">✕</button></div></td></tr>`).join('')}
      </tbody></table></div>`);
    const byId = Object.fromEntries(res.items.map((m) => [m.id, m]));
    const sel = () => $$('[data-sel]:checked', el).map((c) => +c.closest('tr').dataset.id);
    $('#f', el).addEventListener('submit', (e) => { e.preventDefault(); go('/admin/model-library?' + new URLSearchParams(formObj(e.target))); });
    $('#bump', el).addEventListener('submit', async (e) => { e.preventDefault(); const r = await POST('/admin/category-bump', formObj(e.target)); toast(`Змінено фіксованих цін: ${r.fixed_prices_changed}; коефіцієнт категорії ×${r.category_coef}`); render(); });
    el.onchange = (e) => { if (e.target.id === 'all') $$('[data-sel]', el).forEach((c) => { c.checked = e.target.checked; }); $('#selcnt').textContent = sel().length; };
    el.onclick = async (e) => {
      if (e.target.id === 'bulkprice') return sel().length ? priceModal(sel()) : toast('Виберіть моделі', true);
      if (e.target.id === 'bulklock' || e.target.id === 'bulkunlock') { if (!sel().length) return toast('Виберіть моделі', true); await POST('/admin/model-prices', { model_ids: sel(), auto_locked: e.target.id === 'bulklock' }); toast('Збережено'); return render(); }
      const b = e.target.closest('[data-a]'); if (!b) return;
      const m = byId[+b.closest('tr').dataset.id];
      if (b.dataset.a === 'edit') return editModel(m);
      if (b.dataset.a === 'price') return priceModal([m.id], m);
      if (b.dataset.a === 'profile') return profileModal(m);
      if (b.dataset.a === 'pub') { await PATCH('/admin/models/' + m.id, { is_published: !m.is_published }); return render(); }
      if (b.dataset.a === 'del') { if (confirm('Видалити модель?')) { const r = await DEL('/admin/models/' + m.id); toast(r.note || 'Видалено'); render(); } return; }
      if (b.dataset.a === 'product') {
        const p = prompt('Роздрібна ціна постійного товару, грн', toUah(m.override?.retail_price_kop)); if (!p) return;
        const r = await POST(`/admin/models/${m.id}/to-product`, { price_uah: p, stock: 0 }); toast('Створено товар #' + r.product_id);
      }
    };
  }, { role: 'admin' });

  function editModel(m) {
    modal('Редагувати модель', `<form id="em">
      <div class="field"><label>Назва</label><input name="title" value="${esc(m.title)}" maxlength="200"></div>
      <div class="grid2"><div class="field"><label>Автор</label><input name="author" value="${esc(m.author || '')}"></div>
        <div class="field"><label>Матеріал</label><input name="material" value="${esc(m.material || '')}"></div></div>
      <div class="field"><label>Категорії (Ctrl+клік — кілька)</label><select name="categories" multiple size="6">${S.cats.map((c) => `<option value="${c.slug}" ${(m.categories || []).includes(c.slug) ? 'selected' : ''}>${esc(c.name)}</option>`).join('')}</select></div>
      <div class="field"><label>Теги (через кому)</label><input name="tags" value="${esc((m.tags || []).join(', '))}"></div>
      <div class="grid3"><div class="field"><label>X, мм</label><input name="dim_x_mm" value="${esc(m.dim_x_mm || '')}"></div><div class="field"><label>Y, мм</label><input name="dim_y_mm" value="${esc(m.dim_y_mm || '')}"></div><div class="field"><label>Z, мм</label><input name="dim_z_mm" value="${esc(m.dim_z_mm || '')}"></div></div>
      <div class="field"><label>Формати файлів (через кому)</label><input name="file_formats" value="${esc((m.file_formats || []).join(', '))}"></div>
      <div class="field"><label>Опис</label><textarea name="description">${esc(m.description || '')}</textarea></div>
      <h3>Зображення</h3>${m.all_images.map((i) => `<div class="sum small"><span style="overflow-wrap:anywhere">${esc(i.url)} <span class="badge">${esc(i.usage_permission)}</span></span><button type="button" class="btn ghost sm danger" data-rmimg="${i.id}">✕</button></div>`).join('')}
      <div class="grid2"><div class="field"><label>Додати зображення (https)</label><input name="add_image_url"></div>
        <div class="field"><label>Дозвіл на використання фото</label><select name="image_permission">${opt([['UNKNOWN', 'Не перевірено — приховано'], ['ALLOWED', 'Дозволено'], ['NOT_ALLOWED', 'Заборонено']], m.image_usage_permission)}</select></div></div>
      <button class="btn primary">Зберегти</button></form>`, (el, close) => {
      el.addEventListener('click', async (e) => { const b = e.target.closest('[data-rmimg]'); if (b) { await PATCH('/admin/models/' + m.id, { remove_image_id: +b.dataset.rmimg }); b.closest('.sum').remove(); } });
      $('#em', el).addEventListener('submit', async (e) => {
        e.preventDefault(); const f = e.target;
        await PATCH('/admin/models/' + m.id, { title: f.title.value, author: f.author.value, material: f.material.value, description: f.description.value,
          categories: [...f.categories.selectedOptions].map((o) => o.value), tags: f.tags.value.split(',').map((s) => s.trim()).filter(Boolean),
          dim_x_mm: f.dim_x_mm.value, dim_y_mm: f.dim_y_mm.value, dim_z_mm: f.dim_z_mm.value,
          file_formats: f.file_formats.value.split(',').map((s) => s.trim()).filter(Boolean), add_image_url: f.add_image_url.value || null, image_permission: f.image_permission.value });
        toast('Збережено'); close(); render();
      });
    });
  }

  function priceModal(ids, m) {
    const o = m?.override || {};
    const tiers = m?.wholesale_tiers || [];
    modal(ids.length > 1 ? `Ціна для ${ids.length} моделей` : 'Ціна моделі', `<form id="pm">
      <p class="small muted">Зміни діють лише на нові розрахунки. Погоджені заявки зберігають свою ціну.</p>
      <div class="grid2"><div class="field"><label>Роздрібна ціна, грн (фіксована)</label><input name="retail_uah" value="${toUah(o.retail_price_kop)}"></div>
        <div class="field"><label>Ціна під реалізацію, грн</label><input name="consignment_uah" value="${toUah(o.consignment_price_kop)}"></div>
        <div class="field"><label>Мінімальна ціна, грн</label><input name="min_uah" value="${toUah(o.min_price_kop)}"></div>
        <div class="field"><label>Індивідуальний коефіцієнт</label><input name="custom_coef" value="${esc(o.custom_coef || '')}" placeholder="напр. 1.15"></div></div>
      <label class="check"><input type="checkbox" name="auto_locked" ${o.auto_locked ? 'checked' : ''}> Заблокувати автоматичний розрахунок (лише ручна ціна)</label>
      <h3 style="margin-top:12px">Оптові ціни</h3><div id="tiers">${(tiers.length ? tiers : [{}]).map((t) => `<div class="grid2 tier"><div class="field"><label>Від, шт</label><input data-q value="${t.min_qty || ''}"></div><div class="field"><label>Ціна / шт, грн</label><input data-p value="${toUah(t.unit_price_kop)}"></div></div>`).join('')}</div>
      <button type="button" class="btn sm" id="addtier">+ рівень</button>
      <div style="margin-top:12px"><label class="check"><input type="checkbox" name="allow_below_min"> Дозволити ціну нижче мінімальної (явне підтвердження)</label></div>
      <div style="display:flex;gap:8px;margin-top:12px"><button class="btn primary">Зберегти</button><button type="button" class="btn ghost danger" id="clr">Скинути ціну</button></div></form>`, (el, close) => {
      $('#delete-product', el).addEventListener('click', async (e) => {
      const button = e.currentTarget;
      if (!confirm(`Видалити товар «${p.title}» (${p.sku}) з каталогу? Історія заявок і складських операцій збережеться.`)) return;
      button.disabled = true;
      try {
        await DEL('/admin/products/' + p.id);
        markSaved();
        toast('Товар видалено');
        go('/admin/products', true);
      } finally {
        button.disabled = false;
      }
    });
    $('#addtier', el).addEventListener('click', () => $('#tiers', el).insertAdjacentHTML('beforeend', '<div class="grid2 tier"><div class="field"><label>Від, шт</label><input data-q></div><div class="field"><label>Ціна / шт, грн</label><input data-p></div></div>'));
      $('#clr', el).addEventListener('click', async () => { await POST('/admin/model-prices', { model_ids: ids, clear: true, wholesale: [] }); toast('Скинуто'); close(); render(); });
      $('#pm', el).addEventListener('submit', async (e) => {
        e.preventDefault(); const f = e.target;
        const wholesale = $$('.tier', el).map((t) => ({ min_qty: +$('[data-q]', t).value, unit_uah: $('[data-p]', t).value })).filter((t) => t.min_qty && t.unit_uah);
        await POST('/admin/model-prices', { model_ids: ids, retail_uah: f.retail_uah.value || null, consignment_uah: f.consignment_uah.value || null,
          min_uah: f.min_uah.value || null, custom_coef: f.custom_coef.value || null, auto_locked: f.auto_locked.checked, wholesale, allow_below_min: f.allow_below_min.checked });
        toast('Ціну збережено'); close(); render();
      });
    });
  }

  function profileModal(m) {
    const p = m.profile || {};
    modal('Виробничі дані (профіль друку)', `<form id="pf">
      <p class="small muted">Внесіть дані зі слайсера (напр., Bambu Studio → вкладка «Загальний»). Без цих даних вартість прораховується вручну.</p>
      <div class="grid2"><div class="field"><label>Джерело</label><select name="source">${opt([['SLICED', 'Слайсинг (Bambu Studio тощо)'], ['PROVIDER_PROFILE', 'Профіль з картки джерела'], ['MANUAL_ESTIMATE', 'Ручна оцінка (приблизно)']], p.source || 'SLICED')}</select></div>
        <div class="field"><label>Назва</label><input name="name" value="${esc(p.name || 'Bambu Studio')}"></div>
        <div class="field"><label>Матеріал</label><select name="material">${opt(S.opts.materials.map((x) => [x.code, x.code]), p.material || 'PLA')}</select></div>
        <div class="field"><label>Якість</label><select name="quality">${opt(Object.entries(S.opts.quality).map(([k, v]) => [k, v.label]), p.quality || 'STANDARD')}</select></div>
        <div class="field"><label>Вага моделі, г *</label><input name="weight_g" required value="${esc(p.weight_g || '')}"></div>
        <div class="field"><label>Вага підтримок, г</label><input name="support_weight_g" value="${esc(p.support_weight_g || '0')}"></div>
        <div class="field"><label>Час друку, год *</label><input name="print_time_hours" required value="${p.print_time_seconds ? +(p.print_time_seconds / 3600).toFixed(3) : ''}"></div>
        <div class="field"><label>Столів на 1 виріб</label><input name="plates_per_unit" type="number" min="1" value="${p.plates_per_unit || 1}"></div>
        <div class="field"><label>Виробів на 1 столі</label><input name="units_per_plate" type="number" min="1" value="${p.units_per_plate || ''}" placeholder="авто за розмірами"></div>
        <div class="field"><label>Кольорів</label><input name="colors_count" type="number" min="1" max="16" value="${p.colors_count || 1}"></div></div>
      <button class="btn primary">Зберегти профіль</button></form>`, (el, close) => {
      $('#pf', el).addEventListener('submit', async (e) => {
        e.preventDefault(); const f = formObj(e.target);
        await POST(`/admin/models/${m.id}/profiles`, { ...f, plates_per_unit: +f.plates_per_unit || 1, units_per_plate: f.units_per_plate ? +f.units_per_plate : null, colors_count: +f.colors_count || 1 });
        toast('Профіль збережено — нові розрахунки використовуватимуть ці дані'); close(); render();
      });
    });
  }

  // ═════════ providers ═════════
  route('/admin/model-providers', async () => {
    const provs = await GET('/admin/providers');
    const el = shell(`<h1>Провайдери моделей</h1>
      <div class="notice">Жоден зовнішній провайдер не працює в режимі LIVE_API: офіційні API та умови використання потребують окремої перевірки й ключів доступу.
        Доступні режими: LINK_IMPORT, MANUAL_IMPORT, EXTERNAL_BROWSE. Сервер не скрапить сторінки й не обходить CAPTCHA чи авторизацію.</div>
      ${provs.map((p) => `<div class="panel" data-p="${p.id}"><div class="section-title"><h3 style="margin:0">${esc(p.name)} <span class="muted small">${p.models_count} моделей · ${p.import_jobs} імпортів</span></h3>
        <div style="display:flex;gap:6px;align-items:center"><span class="badge ${p.live_api ? 'ok' : ''}">${p.live_api ? 'LIVE (власна БД)' : 'Без live API'}</span>
        <label class="check small"><input type="checkbox" data-en ${p.enabled ? 'checked' : ''}> Увімкнено</label><button class="btn sm" data-check>Перевірити статус</button></div></div>
        <p class="small">${esc(p.notes || '')}</p><div class="badges">${(p.active_modes || []).map((m) => `<span class="badge info">${esc(m)}</span>`).join('')}</div>
        <p class="small muted" data-status>${esc(p.check?.detail || '')}</p>
        <details><summary class="small">Можливості адаптера (ModelProvider)</summary><table class="breakdown">${p.capabilities.map((c) => `<tr><td><code>${esc(c.capability)}</code><div class="muted">${esc(c.note || '')}</div></td><td>${c.supported ? '<span class="badge ok">так</span>' : '<span class="badge">ні</span>'} ${c.verified ? '' : '<span class="badge warn">не перевірено</span>'}</td></tr>`).join('')}</table></details>
        ${p.id !== 'own' ? `<details><summary class="small">Зіставлення категорій (${p.mappings.length})</summary>${p.mappings.map((m) => `<div class="sum small"><span>${esc(m.external_category)} → <b>${esc(S.catName[m.category_slug] || m.category_slug)}</b></span><button class="btn ghost sm danger" data-rmmap="${m.id}">✕</button></div>`).join('')}
          <form class="toolbar" data-map style="margin-top:6px"><input name="external_category" placeholder="Категорія на платформі" required style="flex:1"><select name="category_slug">${opt(S.cats.map((c) => [c.slug, c.name]))}</select><button class="btn sm">Додати</button></form></details>` : ''}
      </div>`).join('')}`);
    el.onclick = async (e) => {
      const card = e.target.closest('[data-p]'); if (!card) return;
      if (e.target.closest('[data-check]')) { const st = await POST(`/admin/providers/${card.dataset.p}/check`); $('[data-status]', card).textContent = `${st.status}: ${st.detail}`; }
      const rm = e.target.closest('[data-rmmap]'); if (rm) { await PATCH('/admin/providers/' + card.dataset.p, { remove_mapping_id: +rm.dataset.rmmap }); render(); }
    };
    el.onchange = async (e) => { if (e.target.matches('[data-en]')) { await PATCH('/admin/providers/' + e.target.closest('[data-p]').dataset.p, { enabled: e.target.checked }); toast('Збережено'); } };
    $$('[data-map]', el).forEach((f) => f.addEventListener('submit', async (e) => { e.preventDefault(); await PATCH('/admin/providers/' + f.closest('[data-p]').dataset.p, { add_mapping: formObj(f) }); render(); }));
  }, { role: 'admin' });

  // ═════════ pricing engine ═════════
  const FEES = [['file_preparation', 'Підготовка файлу (на позицію)'], ['slicing', 'Слайсинг (на позицію, якщо немає даних слайсингу)'], ['design_hourly', 'Проєктування, за годину'],
    ['labor_hourly', 'Робота оператора, за год (якщо не задано в принтері)'], ['support_removal_per_unit', 'Видалення підтримок, за од.'], ['post_basic_per_unit', 'Базова постобробка, за од.'],
    ['painting_per_unit', 'Фарбування, за од.'], ['assembly_per_unit', 'Складання, за од.'], ['packaging_standard_per_unit', 'Пакування стандартне, за од.'],
    ['packaging_gift_per_unit', 'Пакування подарункове, за од.'], ['personalization_per_unit', 'Персоналізація, за од.'], ['commercial_license_per_line', 'Комерційна ліцензія (на позицію, для продажу)']];
  const MODE_DESC = { CUSTOMER_SPECIFIC_PRICE: 'Індивідуальна ціна клієнта', CONSIGNMENT_PRICE: 'Ціна під реалізацію', WHOLESALE_PRICE: 'Явна оптова ціна моделі/товару',
    FIXED_PRICE: 'Фіксована роздрібна ціна', CATEGORY_RATE: 'Фіксований тариф категорії', AUTOMATIC_ESTIMATE: 'Автоматичний розрахунок за собівартістю', MANUAL_QUOTE: 'Ручний прорахунок (завжди останній)' };

  route('/admin/pricing-engine', async () => {
    const d = await GET('/admin/pricing');
    const s = d.current.settings;
    let prio = [...s.mode_priority];
    const el = shell(`<div class="section-title"><h1>Pricing Engine</h1><span class="badge info">Поточна версія тарифів: v${d.current.version}</span></div>
      <div class="notice">Усі розрахунки виконує сервер у цілих копійках (Decimal), без AI. Кожне збереження створює <b>нову версію</b>; старі прорахунки та погоджені заявки посилаються на свою версію й не змінюються.</div>
      <form id="pe">
      <div class="panel"><h3>Стратегія ціни</h3>
        <label class="check"><input type="radio" name="strategy" value="MARKUP" ${s.strategy === 'MARKUP' ? 'checked' : ''}> Націнка: Ціна = Собівартість × (1 + націнка)</label>
        <label class="check"><input type="radio" name="strategy" value="MARGIN" ${s.strategy === 'MARGIN' ? 'checked' : ''}> Цільова маржа: Ціна = Собівартість / (1 − маржа)</label>
        <p class="small muted">Націнка та маржа — різні параметри; використовується лише вибраний.</p>
        <div class="grid3"><div class="field"><label>Націнка, %</label><input name="markup_pct" value="${+(s.markup_rate * 100).toFixed(4)}"></div>
          <div class="field"><label>Цільова маржа, % (&lt; 100)</label><input name="margin_pct" value="${+(s.margin_rate * 100).toFixed(4)}"></div></div></div>
      <div class="panel"><h3>Пріоритет режимів ціноутворення</h3><p class="small muted">Застосовується перший режим, для якого є дані. Ручний прорахунок завжди останній.</p><div id="prio"></div></div>
      <div class="panel"><h3>Додаткові тарифи, грн</h3><div class="grid2">${FEES.map(([k, l]) => `<div class="field"><label>${l}</label><input data-fee="${k}" value="${toUah(s.fees_kop[k])}"></div>`).join('')}</div></div>
      <div class="panel"><h3>Виробничі параметри</h3><div class="grid3">
        <div class="field"><label>Налаштування столу, хв</label><input name="plate_setup_minutes" value="${esc(s.plate_setup_minutes)}"></div>
        <div class="field"><label>Обробка 1 виробу, хв</label><input name="unit_handling_minutes" value="${esc(s.unit_handling_minutes)}"></div>
        <div class="field"><label>Відходи на зміну кольору, г/од. за додатковий колір</label><input name="multicolor_purge_g_per_extra_color" value="${esc(s.multicolor_purge_g_per_extra_color)}"></div>
        <div class="field"><label>Резерв на брак, %</label><input name="defect_pct" value="${+(s.defect_reserve_pct * 100).toFixed(4)}"></div>
        <div class="field"><label>Коефіцієнт часу партії (≤1)</label><input name="batch_time_factor" value="${esc(s.batch_time_factor)}"></div>
        <div class="field"><label>Відступ між виробами на столі, мм</label><input name="plate_gap_mm" value="${esc(s.plate_gap_mm)}"></div>
        <div class="field"><label>Мінімальна сума замовлення, грн</label><input name="min_order" value="${toUah(s.min_order_kop)}"></div>
        <div class="field"><label>Мінімальна ціна одиниці, грн</label><input name="min_unit" value="${toUah(s.min_unit_kop)}"></div>
        <div class="field"><label>Округлення ціни вгору до, грн</label><input name="round_to" value="${toUah(s.round_unit_to_kop)}"></div></div></div>
      <div class="panel"><h3>Профілі якості</h3><div class="table-wrap"><table class="t"><thead><tr><th>Профіль</th><th>Шар, мм</th><th>Заповнення, %</th><th>Коеф. часу</th><th>Коеф. матеріалу</th></tr></thead><tbody>
        ${Object.entries(s.quality_profiles).map(([k, q]) => `<tr data-q="${k}"><td><b>${esc(q.label)}</b></td><td><input data-k="layer_height" value="${esc(q.layer_height)}"></td><td><input data-k="infill_pct" value="${esc(q.infill_pct)}"></td><td><input data-k="time_coef" value="${esc(q.time_coef)}"></td><td><input data-k="material_coef" value="${esc(q.material_coef)}"></td></tr>`).join('')}
        ${Object.entries(s.strength_profiles).map(([k, q]) => `<tr data-st="${k}"><td><b>Міцність: ${esc(q.label)}</b></td><td></td><td></td><td><input data-k="time_coef" value="${esc(q.time_coef)}"></td><td><input data-k="material_coef" value="${esc(q.material_coef)}"></td></tr>`).join('')}
      </tbody></table></div><p class="small muted">Коефіцієнти відносні до профілю, за яким отримано дані друку моделі. Зміна якості клієнтом робить оцінку «приблизною».</p></div>
      <div class="panel"><div class="field"><label>Примітка до версії</label><input name="note" maxlength="300" placeholder="Що змінено"></div><button class="btn primary">Зберегти як нову версію</button></div>
      </form>
      <div class="grid2" style="gap:16px;margin-top:16px">
        <div class="panel"><h3>Глобальні оптові знижки</h3><div id="gw">${d.global_wholesale.map((t) => `<div class="grid2 gwt"><div class="field"><label>Від, шт</label><input data-q value="${t.min_qty}"></div><div class="field"><label>Знижка, %</label><input data-p value="${esc(t.discount_pct)}"></div></div>`).join('')}</div>
          <button class="btn sm" id="gwadd">+ рівень</button> <button class="btn sm dark" id="gwsave">Зберегти</button>
          <p class="small muted">Застосовуються до фіксованих, категорійних і автоматичних цін, але не нижче мінімальної ціни та собівартості.</p></div>
        <div class="panel"><h3>Правила категорій</h3>${d.category_rules.map((c) => `<div class="sum small"><span>${esc(S.catName[c.category_slug] || c.category_slug)} — ${c.rule_type === 'COEF' ? 'коефіцієнт ×' + esc(c.coef) : 'тариф ' + uah(c.unit_price_kop)}</span><button class="btn ghost sm danger" data-rmcr='${esc(JSON.stringify({ category_slug: c.category_slug, rule_type: c.rule_type, remove: true }))}'>✕</button></div>`).join('') || '<p class="muted small">Немає</p>'}
          <form id="cr" class="toolbar" style="margin-top:8px"><select name="category_slug">${opt(S.cats.map((c) => [c.slug, c.name]))}</select><select name="rule_type"><option value="COEF">Коефіцієнт</option><option value="FIXED_UNIT">Тариф за од., грн</option></select>
            <input name="value" placeholder="1.1 або 250" required style="width:110px"><button class="btn sm">Додати</button></form></div>
      </div>
      <div class="panel"><h3>Історія версій</h3><div class="table-wrap"><table class="t"><tbody>${d.versions.map((v) => `<tr><td>v${v.version}</td><td>${fmtDate(v.created_at)}</td><td>${esc(v.note || '')}</td><td>${v.is_current ? '<span class="badge ok">поточна</span>' : ''}</td><td><button class="btn ghost sm" data-ver="${v.id}">JSON</button></td></tr>`).join('')}</tbody></table></div></div>`);
    const drawPrio = () => {
      $('#prio', el).innerHTML = prio.map((m, i) => `<div class="sum" data-mode="${m}"><span><b>${i + 1}.</b> ${esc(MODE_DESC[m])} <code class="small muted">${m}</code></span><span>
        ${m !== 'MANUAL_QUOTE' ? `<label class="check small" style="display:inline-flex"><input type="checkbox" data-dis="${m}" ${s.disabled_modes.includes(m) ? '' : 'checked'}> увімкнено</label>
        <button type="button" class="btn ghost sm" data-up="${i}" ${i === 0 ? 'disabled' : ''}>↑</button><button type="button" class="btn ghost sm" data-down="${i}" ${i >= prio.length - 2 ? 'disabled' : ''}>↓</button>` : '<span class="badge">завжди останній</span>'}</span></div>`).join('');
    };
    drawPrio();
    el.onclick = async (e) => {
      const up = e.target.closest('[data-up]'), dn = e.target.closest('[data-down]');
      if (up || dn) { const i = +(up || dn).dataset[up ? 'up' : 'down']; const j = up ? i - 1 : i + 1; [prio[i], prio[j]] = [prio[j], prio[i]]; return drawPrio(); }
      if (e.target.id === 'gwadd') return $('#gw', el).insertAdjacentHTML('beforeend', '<div class="grid2 gwt"><div class="field"><label>Від, шт</label><input data-q></div><div class="field"><label>Знижка, %</label><input data-p></div></div>');
      if (e.target.id === 'gwsave') { await POST('/admin/wholesale/global', { tiers: $$('.gwt', el).map((t) => ({ min_qty: +$('[data-q]', t).value, discount_pct: $('[data-p]', t).value })).filter((t) => t.min_qty && t.discount_pct) }); toast('Збережено'); return render(); }
      const rm = e.target.closest('[data-rmcr]'); if (rm) { await POST('/admin/category-rules', JSON.parse(rm.dataset.rmcr)); return render(); }
      const ver = e.target.closest('[data-ver]'); if (ver) { const v = await GET('/admin/pricing/versions/' + ver.dataset.ver); modal('Версія v' + v.version, `<pre style="white-space:pre-wrap;font-size:12px">${esc(JSON.stringify(JSON.parse(v.settings_json), null, 2))}</pre>`); }
    };
    $('#cr', el).addEventListener('submit', async (e) => {
      e.preventDefault(); const f = formObj(e.target);
      await POST('/admin/category-rules', { category_slug: f.category_slug, rule_type: f.rule_type, coef: f.rule_type === 'COEF' ? f.value : null, unit_price_uah: f.rule_type === 'FIXED_UNIT' ? f.value : null });
      toast('Правило додано'); render();
    });
    const savePricing = async () => {
      const f = $('#pe', el);
      const pct = (v) => String(+(parseFloat(String(v).replace(',', '.')) / 100).toFixed(6));
      const kop = (v) => Math.round(parseFloat(String(v || '0').replace(',', '.')) * 100);
      const ns = JSON.parse(JSON.stringify(s));
      ns.strategy = f.strategy.value; ns.markup_rate = pct(f.markup_pct.value); ns.margin_rate = pct(f.margin_pct.value);
      ns.mode_priority = prio; ns.disabled_modes = $$('[data-dis]', el).filter((c) => !c.checked).map((c) => c.dataset.dis);
      $$('[data-fee]', el).forEach((i) => { ns.fees_kop[i.dataset.fee] = kop(i.value); });
      for (const k of ['plate_setup_minutes', 'unit_handling_minutes', 'multicolor_purge_g_per_extra_color', 'batch_time_factor', 'plate_gap_mm']) ns[k] = f[k].value.replace(',', '.');
      ns.defect_reserve_pct = pct(f.defect_pct.value); ns.min_order_kop = kop(f.min_order.value); ns.min_unit_kop = kop(f.min_unit.value); ns.round_unit_to_kop = kop(f.round_to.value);
      $$('tr[data-q]', el).forEach((tr) => $$('[data-k]', tr).forEach((i) => { ns.quality_profiles[tr.dataset.q][i.dataset.k] = i.value.replace(',', '.'); }));
      $$('tr[data-st]', el).forEach((tr) => $$('[data-k]', tr).forEach((i) => { ns.strength_profiles[tr.dataset.st][i.dataset.k] = i.value.replace(',', '.'); }));
      const v = await PATCH('/admin/pricing', { settings: ns, note: f.note.value || null });
      markSaved(); toast('Збережено версію v' + v.version);
    };
    $('#pe', el).addEventListener('submit', async (e) => { e.preventDefault(); await savePricing(); render(); });
    guardPage($('#pe', el), savePricing);
  }, { role: 'admin' });

  // ═════════ material rates ═════════
  route('/admin/material-rates', async () => {
    const d = await GET('/admin/pricing');
    const cols = [['code', 'Код'], ['name', 'Назва'], ['purchase_price_per_kg_uah', 'Закупівля, грн/кг'], ['rate_per_g_uah', 'Тариф, грн/г (опц.)'], ['density_g_cm3', 'Густина'],
      ['color', 'Колір'], ['manufacturer', 'Виробник'], ['complexity_coef', 'Коеф. складності'], ['multicolor_coef', 'Коеф. багатоколір.'], ['min_cost_uah', 'Мін. вартість, грн'],
      ['extra_cost_uah', 'Дод. витрати, грн'], ['effective_from', 'Діє з']];
    const val = (m, k) => ({ purchase_price_per_kg_uah: toUah(m.purchase_price_per_kg_kop), rate_per_g_uah: m.rate_per_g_kop ? String(+(m.rate_per_g_kop / 100).toFixed(6)) : '',
      min_cost_uah: toUah(m.min_cost_kop), extra_cost_uah: toUah(m.extra_cost_kop) }[k] ?? m[k] ?? '');
    const rowHTML = (m) => `<tr data-row><td><input type="checkbox" data-sel></td>${cols.map(([k]) => `<td><input data-k="${k}" value="${esc(val(m, k))}" ${k === 'code' && m.code ? 'readonly' : ''} style="min-width:${k === 'name' || k === 'manufacturer' ? 120 : 80}px" ${k === 'effective_from' ? 'type="date"' : ''}></td>`).join('')}
      <td><input type="checkbox" data-k="available" ${m.available !== 0 ? 'checked' : ''}></td><td>${m.code ? `<button class="btn ghost sm" data-hist="${esc(m.code)}">Історія</button>` : ''}</td></tr>`;
    const el = shell(`<div class="section-title"><h1>Тарифи матеріалів</h1><div style="display:flex;gap:6px"><button class="btn" id="add">+ Матеріал</button><button class="btn primary" id="save">Зберегти змінені</button></div></div>
      <div class="notice">Кожна зміна створює нову версію тарифу з датою набуття чинності. Якщо «тариф за грам» порожній, використовується закупівельна ціна / 1000.</div>
      <div class="table-wrap"><table class="t"><thead><tr><th></th>${cols.map(([, l]) => `<th>${l}</th>`).join('')}<th>Доступний</th><th></th></tr></thead><tbody id="rows">${d.materials.map(rowHTML).join('')}</tbody></table></div>
      <form class="panel toolbar" id="bulk" style="margin-top:12px"><b class="small">Масова зміна закупівельної ціни вибраних:</b><input name="percent" required placeholder="+5" style="width:90px"> %<button class="btn sm dark">Застосувати</button></form>`);
    const changed = new Set();
    el.addEventListener('input', (e) => { const tr = e.target.closest('[data-row]'); if (tr && !e.target.matches('[data-sel]')) changed.add(tr); });
    el.addEventListener('change', (e) => { const tr = e.target.closest('[data-row]'); if (tr && !e.target.matches('[data-sel]')) changed.add(tr); });
    const saveMaterials = async () => { const r = await POST('/admin/materials/bulk', { items: [...changed].map(rowData) }); changed.clear(); markSaved(); toast(`Оновлено: ${r.updated}`); };
    guardPage($('#rows', el), saveMaterials);
    const rowData = (tr) => { const o = {}; $$('[data-k]', tr).forEach((i) => { o[i.dataset.k] = i.type === 'checkbox' ? i.checked : (i.value.trim() || null); }); if (o.rate_per_g_uah === null) o.rate_per_g_uah = ''; return o; };
    el.onclick = async (e) => {
      if (e.target.id === 'add') { $('#rows', el).insertAdjacentHTML('beforeend', rowHTML({ available: 1 })); return; }
      if (e.target.id === 'save') { if (!changed.size) return toast('Немає змін'); await saveMaterials(); return render(); }
      const h = e.target.closest('[data-hist]');
      if (h) { const rows = await GET('/admin/materials/history/' + encodeURIComponent(h.dataset.hist)); modal('Історія ' + h.dataset.hist, `<table class="t"><thead><tr><th>Діє з</th><th>грн/кг</th><th>Створено</th><th></th></tr></thead><tbody>${rows.map((r) => `<tr><td>${esc(r.effective_from)}</td><td>${toUah(r.purchase_price_per_kg_kop)}</td><td>${fmtDate(r.created_at)}</td><td>${r.is_current ? '<span class="badge ok">поточна</span>' : ''}</td></tr>`).join('')}</tbody></table>`); }
    };
    $('#bulk', el).addEventListener('submit', async (e) => {
      e.preventDefault(); const codes = $$('[data-sel]:checked', el).map((c) => $('[data-k="code"]', c.closest('tr')).value).filter(Boolean);
      if (!codes.length) return toast('Виберіть матеріали', true);
      const r = await POST('/admin/materials/bulk', { percent: e.target.percent.value, codes }); toast(`Оновлено: ${r.updated}`); render();
    });
  }, { role: 'admin' });

  // ═════════ printer rates ═════════
  route('/admin/printer-rates', async () => {
    const d = await GET('/admin/pricing');
    const form = (p = {}) => `<form class="panel" data-printer>
      <div class="grid3"><div class="field"><label>ID принтера</label><input name="printer_id" required value="${esc(p.printer_id || '')}" ${p.printer_id ? 'readonly' : ''}></div>
        <div class="field"><label>Модель</label><input name="printer_model" required value="${esc(p.printer_model || '')}"></div>
        <div class="field"><label>Технологія</label><input name="technology" value="${esc(p.technology || 'FDM')}"></div></div>
      <label class="check"><input type="radio" name="rate_mode" value="SINGLE_HOURLY" ${p.rate_mode !== 'DETAILED' ? 'checked' : ''}> Єдиний погодинний тариф (включає електроенергію, амортизацію, обслуговування)</label>
      <label class="check"><input type="radio" name="rate_mode" value="DETAILED" ${p.rate_mode === 'DETAILED' ? 'checked' : ''}> Детальний розрахунок (амортизація + обслуговування + електроенергія окремо)</label>
      <div class="grid3" style="margin-top:10px">
        <div class="field"><label>Погодинний тариф, грн/год</label><input name="hourly_rate_uah" value="${toUah(p.hourly_rate_kop)}"></div>
        <div class="field"><label>Сер. потужність, Вт</label><input name="average_power_w" type="number" value="${p.average_power_w ?? ''}"></div>
        <div class="field"><label>Електроенергія, грн/кВт·год</label><input name="electricity_rate_uah" value="${p.electricity_rate_kop ? +(p.electricity_rate_kop / 100).toFixed(4) : ''}"></div>
        <div class="field"><label>Амортизація, грн/год</label><input name="depreciation_rate_uah" value="${toUah(p.depreciation_rate_kop)}"></div>
        <div class="field"><label>Обслуговування, грн/год</label><input name="maintenance_rate_uah" value="${toUah(p.maintenance_rate_kop)}"></div>
        <div class="field"><label>Оператор, грн/год роботи</label><input name="operator_rate_uah" value="${toUah(p.operator_rate_kop)}"></div>
        <div class="field"><label>Стіл X × Y × Z, мм</label><div style="display:flex;gap:4px"><input name="bed_x_mm" value="${p.bed_x_mm ?? ''}"><input name="bed_y_mm" value="${p.bed_y_mm ?? ''}"><input name="bed_z_mm" value="${p.bed_z_mm ?? ''}"></div></div>
        <div class="field"><label>Матеріали (через кому)</label><input name="supported_materials" value="${esc((p.supported_materials || []).join(', '))}"></div></div>
      <label class="check"><input type="checkbox" name="is_default" ${p.is_default ? 'checked' : ''}> Принтер за замовчуванням для розрахунків</label>
      <button class="btn primary" style="margin-top:10px">Зберегти (нова версія)</button></form>`;
    const el = shell(`<div class="section-title"><h1>Тарифи обладнання</h1><button class="btn" id="add">+ Принтер</button></div>
      <div class="notice">Щоб не враховувати витрати двічі: у режимі <b>єдиного тарифу</b> електроенергія та амортизація вже входять у погодинну ставку й окремо не додаються.
        Робота оператора завжди рахується окремо — за час налаштування столів і обробки виробів, а не за весь час друку.</div>
      <div id="list">${d.printers.map(form).join('')}</div>`);
    const bind = () => $$('[data-printer]', el).forEach((f) => { f.onsubmit = async (e) => {
      e.preventDefault(); const o = formObj(f);
      const body = { ...o, is_default: !!f.is_default.checked, supported_materials: (o.supported_materials || '').split(',').map((s) => s.trim()).filter(Boolean) };
      for (const k of ['average_power_w', 'bed_x_mm', 'bed_y_mm', 'bed_z_mm']) body[k] = o[k] ? +o[k] : null;
      for (const k of Object.keys(body)) if (body[k] === '') body[k] = null;
      await POST('/admin/printers', body); dirtyForms.delete(f); if (!dirtyForms.size) markSaved(); toast('Збережено'); render();
    }; });
    const dirtyForms = new Set();
    el.addEventListener('input', (e) => { const f = e.target.closest('[data-printer]'); if (f) dirtyForms.add(f); });
    el.addEventListener('change', (e) => { const f = e.target.closest('[data-printer]'); if (f) dirtyForms.add(f); });
    guardPage($('#list', el), async () => { for (const f of [...dirtyForms]) { const o = formObj(f);
      const body = { ...o, is_default: !!f.is_default.checked, supported_materials: (o.supported_materials || '').split(',').map((x) => x.trim()).filter(Boolean) };
      for (const k of ['average_power_w', 'bed_x_mm', 'bed_y_mm', 'bed_z_mm']) body[k] = o[k] ? +o[k] : null;
      for (const k of Object.keys(body)) if (body[k] === '') body[k] = null;
      await POST('/admin/printers', body); dirtyForms.delete(f); } });
    bind();
    $('#add', el).onclick = () => { $('#list', el).insertAdjacentHTML('afterbegin', form()); bind(); };
  }, { role: 'admin' });

  // ═════════ licenses ═════════
  route('/admin/licenses', async (_, qs) => {
    const st = qs.get('status') || '';
    const list = await GET('/admin/licenses' + (st ? '?status=' + st : ''));
    const el = shell(`<h1>Реєстр ліцензій</h1>
      <div class="notice">Право на друк, право на продаж фізичних копій і право використання фото перевіряються окремо. «Комерційна ліцензія підтверджена» вимагає дозволу на продаж та доказу (посилання на умови або підтвердження автора).</div>
      <div class="chips"><a class="chip ${!st ? 'on' : ''}" href="/admin/licenses">Усі</a>${Object.entries(LIC).filter(([k]) => k !== 'CUSTOMER_DECLARED').map(([k, [l]]) => `<a class="chip ${st === k ? 'on' : ''}" href="/admin/licenses?status=${k}">${l}</a>`).join('')}</div>
      <div class="table-wrap"><table class="t"><thead><tr><th>Модель</th><th>Статус</th><th>Друк</th><th>Продаж</th><th>Фото</th><th>Перевірено</th><th></th></tr></thead><tbody>
      ${list.map((m) => `<tr data-id="${m.id}" ${qs.get('model') == m.id ? 'style="outline:2px solid var(--accent)"' : ''}><td><b>${esc(m.title)}</b><div class="small muted">${esc(m.provider_id)} · ${esc(m.author || '')} ${m.source_url ? `· <a href="${esc(safeUrl(m.source_url))}" target="_blank" rel="noopener noreferrer">джерело ↗</a>` : ''}</div>${m.license_type ? `<div class="small">${esc(m.license_type)}</div>` : ''}</td>
        <td>${licBadge(m.commercial_license_status)}</td><td>${rightBadge(m.print_right)}</td><td>${rightBadge(m.sale_right)}</td><td>${rightBadge(m.image_right)}</td>
        <td class="small">${m.verified_at ? fmtDate(m.verified_at) : '—'}${m.expires_at ? `<br>до ${esc(m.expires_at)}` : ''}</td><td><button class="btn sm" data-edit>Перевірити</button></td></tr>`).join('')}
      </tbody></table></div>`);
    const byId = Object.fromEntries(list.map((m) => [m.id, m]));
    el.onclick = async (e) => {
      if (!e.target.closest('[data-edit]')) return;
      const m = byId[+e.target.closest('tr').dataset.id];
      const hist = await GET(`/admin/licenses/${m.id}/history`);
      const rs = (n, v) => `<select name="${n}">${opt([['UNKNOWN', 'Не перевірено'], ['ALLOWED', 'Дозволено'], ['NOT_ALLOWED', 'Заборонено']], v || 'UNKNOWN')}</select>`;
      modal('Ліцензія: ' + m.title, `<form id="lf">
        <div class="grid2"><div class="field"><label>Статус</label><select name="status">${opt(Object.entries(LIC).filter(([k]) => k !== 'CUSTOMER_DECLARED').map(([k, [l]]) => [k, l]), m.commercial_license_status)}</select></div>
          <div class="field"><label>Тип ліцензії</label><input name="license_type" value="${esc(m.license_type || '')}"></div>
          <div class="field"><label>Право на друк</label>${rs('print_right', m.print_right)}</div><div class="field"><label>Продаж фізичних копій</label>${rs('sale_right', m.sale_right)}</div>
          <div class="field"><label>Використання фото</label>${rs('image_right', m.image_right)}</div><div class="field"><label>Автор</label><input name="author" value="${esc(m.author || '')}"></div>
          <div class="field"><label>Посилання на умови</label><input name="terms_url" value="${esc(m.terms_url || '')}"></div><div class="field"><label>Діє до</label><input type="date" name="expires_at" value="${esc(m.expires_at || '')}"></div>
          <div class="field"><label>Вартість ліцензії за од., грн</label><input name="license_cost_uah" value="${toUah(m.license_cost_kop)}"></div></div>
        <div class="field"><label>Підтвердження (лист автора, номер підписки тощо)</label><textarea name="proof">${esc(m.proof || '')}</textarea></div>
        <div class="field"><label>Примітка до перевірки</label><input name="note"></div>
        <button class="btn primary">Зберегти перевірку</button></form>
        <h3 style="margin-top:14px">Історія перевірок</h3>${hist.map((h) => `<div class="small">${fmtDate(h.created_at)} — ${esc(LIC[h.status]?.[0] || h.status)} ${h.user_name ? '· ' + esc(h.user_name) : ''} ${h.note ? '· ' + esc(h.note) : ''}</div>`).join('') || '<p class="small muted">Немає</p>'}`, (mEl, close) => {
        $('#lf', mEl).addEventListener('submit', async (ev) => {
          ev.preventDefault(); const o = formObj(ev.target); for (const k of Object.keys(o)) if (o[k] === '') o[k] = null;
          await POST('/admin/licenses/' + m.id, o); toast('Ліцензію збережено'); close(); render();
        });
      });
    };
  }, { role: 'admin' });

  // ═════════ slicing ═════════
  route('/admin/slicing-jobs', async () => {
    const [d, models] = await Promise.all([GET('/admin/slicing-jobs'), GET('/admin/models')]);
    const el = shell(`<h1>Слайсинг</h1>
      <div class="notice">Slicer Service — окремий ізольований worker з лімітами часу та ресурсів. Автоматичний запуск CLI <b>вимкнено</b>, доки конкретну версію слайсера не встановлено й не перевірено.
        Робочий шлях зараз — нарізати модель у Bambu Studio та внести вагу, час і кількість столів вручну. Друк на фізичному принтері ніколи не запускається автоматично.</div>
      <div class="table-wrap"><table class="t"><thead><tr><th>Адаптер</th><th>Стан</th></tr></thead><tbody>${d.adapters.map((a) => `<tr><td>${esc(a.name)}</td><td>${a.available ? `<span class="badge ok">доступний ${esc(a.version)}</span>` : `<span class="badge">${esc(a.reason)}</span>`}</td></tr>`).join('')}</tbody></table></div>
      <form class="panel toolbar" id="nj" style="margin-top:14px"><b class="small">Нове завдання:</b><select name="model_id" style="max-width:340px">${opt(models.items.map((m) => [m.id, `${m.title}${m.profile ? '' : ' — без даних'}`]))}</select>
        <select name="slicer"><option value="manual">Ручне внесення (Bambu Studio)</option>${d.adapters.map((a) => `<option value="${a.id}">${esc(a.name)} CLI</option>`).join('')}</select>
        <input name="qty" type="number" min="1" value="1" style="width:80px" title="Скільки виробів на нарізаному наборі столів"><button class="btn sm dark">Створити</button></form>
      <div class="table-wrap" style="margin-top:12px"><table class="t"><thead><tr><th>#</th><th>Об'єкт</th><th>Слайсер</th><th>Статус</th><th>Результат</th><th></th></tr></thead><tbody>
      ${d.jobs.map((j) => `<tr data-j="${j.id}"><td>${j.id}</td><td>${esc(j.model_title || j.upload_name || '—')}${j.request_item_id ? `<div class="small muted">позиція заявки #${j.request_item_id}</div>` : ''}</td><td>${esc(j.slicer)}</td>
        <td><span class="badge ${j.status === 'MANUAL_ENTRY' || j.status === 'DONE' ? 'ok' : j.status === 'UNAVAILABLE' || j.status === 'FAILED' ? 'warn' : 'info'}">${esc(j.status)}</span>${j.error ? `<div class="small muted">${esc(j.error)}</div>` : ''}</td>
        <td class="small">${j.weight_g ? `${esc(j.weight_g)} г + ${esc(j.support_weight_g || 0)} г підтр. · ${hours(j.print_time_seconds)} · ${j.plates} ст.` : '—'}</td>
        <td>${['QUEUED', 'UNAVAILABLE', 'FAILED'].includes(j.status) ? '<button class="btn sm primary" data-res>Внести дані з Bambu Studio</button>' : ''}</td></tr>`).join('')}
      </tbody></table></div>`);
    $('#nj', el).addEventListener('submit', async (e) => { e.preventDefault(); const f = formObj(e.target); await POST('/admin/slicing-jobs', { slicer: f.slicer, model_id: +f.model_id, qty: +f.qty || 1 }); toast('Створено'); render(); });
    el.onclick = (e) => {
      if (!e.target.closest('[data-res]')) return;
      const id = e.target.closest('tr').dataset.j;
      modal('Результат слайсингу #' + id, `<form id="sr"><p class="small muted">Bambu Studio → «Загальний»: вага (Модель + Підтримки), «Оцінка часу → Загальний», кількість столів. Якщо нарізано кілька виробів — дані буде поділено на кількість із завдання.</p>
        <div class="grid2"><div class="field"><label>Вага моделі, г *</label><input name="weight_g" required></div><div class="field"><label>Підтримки, г</label><input name="support_weight_g" value="0"></div>
          <div class="field"><label>Загальний час, год *</label><input name="print_time_hours" required placeholder="16.53"></div><div class="field"><label>Столів</label><input name="plates" type="number" min="1" value="1"></div>
          <div class="field"><label>Матеріал</label><select name="material">${opt(S.opts.materials.map((m) => [m.code, m.code]), 'PLA')}</select></div>
          <div class="field"><label>Якість</label><select name="quality">${opt(Object.entries(S.opts.quality).map(([k, v]) => [k, v.label]), 'STANDARD')}</select></div>
          <div class="field"><label>Кольорів</label><input name="colors_count" type="number" min="1" value="1"></div><div class="field"><label>Висота шару</label><input name="layer_height" placeholder="0.2"></div></div>
        <button class="btn primary">Зберегти — створити профіль SLICED</button></form>`, (mEl, close) => {
        $('#sr', mEl).addEventListener('submit', async (ev) => {
          ev.preventDefault(); const o = formObj(ev.target);
          await POST(`/admin/slicing-jobs/${id}/result`, { ...o, plates: +o.plates || 1, colors_count: +o.colors_count || 1, layer_height: o.layer_height || null });
          toast('Дані слайсингу збережено'); close(); render();
        });
      });
    };
  }, { role: 'admin' });

  // ═════════ products: list ═════════
  route('/admin/products', async (_, qs) => {
    const list = await GET('/admin/products');
    const q = (qs.get('q') || '').toLowerCase(), st = qs.get('st') || '';
    const rows = list.filter((p) => (!q || p.title.toLowerCase().includes(q) || (p.sku || "").toLowerCase().includes(q)) && (!st || (st === 'on' ? p.is_active : !p.is_active)));
    const el = shell(`<div class="section-title"><h1>Готові товари</h1><a class="btn primary" href="/admin/products/new">+ Додати товар вручну</a></div>
      <form class="toolbar" id="pf"><div class="search"><input name="q" value="${esc(qs.get('q') || '')}" placeholder="Пошук за назвою"></div>
        <select name="st"><option value="">Усі (${list.length})</option><option value="on" ${st === 'on' ? 'selected' : ''}>Опубліковані</option><option value="off" ${st === 'off' ? 'selected' : ''}>Приховані</option></select>
        <button class="btn">Знайти</button></form>
      <div class="table-wrap"><table class="t"><thead><tr><th></th><th>Назва</th><th>Категорія</th><th class="num">Роздріб</th><th class="num">Реалізація</th><th class="num">Залишок</th><th>Статус</th><th></th></tr></thead><tbody>
      ${rows.map((p) => `<tr class="clickable" data-id="${p.id}"><td style="width:60px">${p.images?.[0] ? `<img src="${esc(safeUrl(p.images[0]))}" style="width:48px;height:48px;object-fit:contain;background:var(--surface-2);border-radius:8px" alt="">` : '📦'}</td>
        <td><a href="/admin/products/${p.id}"><b>${esc(p.title)}</b></a><div class="small muted">${esc(p.sku)} · ${(p.images || []).length} фото</div></td>
        <td>${esc(S.catName[p.category_slug] || p.category_slug || '')}</td>
        <td class="num">${p.price_kop != null ? uah(p.price_kop) : '<span class="muted">за запитом</span>'}</td>
        <td class="num">${p.consignment_price_kop != null ? uah(p.consignment_price_kop) : '<span class="muted">—</span>'}</td>
        <td class="num">${p.stock}</td>
        <td>${p.is_active ? '<span class="badge ok">Опубліковано</span>' : '<span class="badge">Приховано</span>'}</td>
        <td><a class="btn sm" href="/admin/products/${p.id}">Редагувати</a></td></tr>`).join('') || '<tr><td colspan="8" class="muted">Нічого не знайдено</td></tr>'}
      </tbody></table></div>`);
    $('#pf', el).addEventListener('submit', (e) => { e.preventDefault(); const f = formObj(e.target); const u = new URLSearchParams(); if (f.q) u.set('q', f.q); if (f.st) u.set('st', f.st); go('/admin/products?' + u); });
    el.onclick = (e) => {
      const tr = e.target.closest('tr[data-id]');
      if (tr && !e.target.closest('a,button')) go('/admin/products/' + tr.dataset.id);
    };
  }, { role: 'admin' });

  const tierRow = (t = {}) => `<div class="grid3 tier" style="align-items:end"><div class="field"><label>Від, шт</label><input data-q type="number" min="2" value="${t.min_qty || ''}"></div>
    <div class="field"><label>Ціна / шт, грн</label><input data-p inputmode="decimal" value="${toUah(t.unit_price_kop)}"></div>
    <div class="field"><button type="button" class="btn ghost sm danger" data-rmtier>Прибрати</button></div></div>`;
  const productTiers = (el) => $$('.tier', el).map((t) => ({ min_qty: +$('[data-q]', t).value, unit_uah: $('[data-p]', t).value.trim() }))
    .filter((t) => t.min_qty || t.unit_uah);
  const bindProductTiers = (el, form) => {
    $('#addtier', el).addEventListener('click', () => {
      $('#tiers', el).insertAdjacentHTML('beforeend', tierRow());
      form.dispatchEvent(new Event('change'));
    });
    $('#tiers', el).addEventListener('click', (e) => {
      if (e.target.closest('[data-rmtier]')) {
        e.target.closest('.tier').remove();
        form.dispatchEvent(new Event('change'));
      }
    });
  };

  route('/admin/products/new', () => {
    const el = shell(`<h1>Додати товар вручну</h1>
      <form id="new-product" class="panel">
        <div class="grid2">
          <label class="field">Назва *<input name="title" required maxlength="200"></label>
          <label class="field">Категорія<select name="category_slug">${opt(S.cats.map((c) => [c.slug, c.name]), 'other')}</select></label>
        </div>
        <label class="field">Опис<textarea name="description" maxlength="4000" rows="4"></textarea></label>
        <div class="grid3">
          <label class="field">Роздрібна ціна, грн<input name="price_uah" inputmode="decimal" placeholder="За запитом"></label>
          <label class="field">Ціна під реалізацію, грн<input name="consignment_uah" inputmode="decimal"></label>
          <label class="field">Початковий залишок, шт.<input name="stock_qty" type="number" min="0" max="100000" value="0"></label>
        </div>
        <h3>Оптові ціни</h3>
        <div id="tiers"></div>
        <button type="button" class="btn sm" id="addtier">+ Оптовий рівень</button>
        <h3>Фото</h3>
        <label class="field">Завантажити фото<input id="new-product-files" type="file" accept=".jpg,.jpeg,.png,.webp" multiple></label>
        <label class="field">Посилання на фото<textarea name="image_urls" rows="2" placeholder="Одне HTTPS-посилання на рядок"></textarea></label>
        <p class="small muted">Перше фото стане головним. Артикул буде присвоєно після збереження.</p>
        <label class="check"><input type="checkbox" name="is_active"> Опублікувати на сайті</label>
        <div class="toolbar" style="margin-top:14px"><button class="btn primary" type="submit">Зберегти товар</button>
          <a class="btn ghost" href="/admin/products">Скасувати</a></div>
      </form>`,
    { fallback: '/admin/products', label: 'Назад до товарів', crumbs: [H, A, ['/admin/products', 'Готові товари'], [null, 'Додати товар']] });

    const form = $('#new-product', el);
    const button = $('button[type="submit"]', form);
    bindProductTiers(el, form);
    let saving;
    const save = async () => {
      if (!form.reportValidity()) throw new Error('Перевірте поля товару');
      if (saving) return saving;
      const { image_urls, is_active, ...fields } = formObj(form);
      const body = new FormData();
      body.append('payload', JSON.stringify({ ...fields, stock_qty: Number(fields.stock_qty),
        is_active: Boolean(is_active), images: image_urls.split(/\r?\n/).map((url) => url.trim()).filter(Boolean),
        wholesale: productTiers(el) }));
      for (const file of $('#new-product-files', form).files) body.append('files', file);
      button.disabled = true;
      saving = api('POST', '/admin/products/manual', body);
      try {
        const result = await saving;
        markSaved();
        toast('Товар збережено');
        return result;
      } finally {
        saving = null;
        button.disabled = false;
      }
    };
    guardPage(form, save);
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      if (saving) return;
      try {
        const result = await save();
        go('/admin/products/' + result.id, true);
      } catch {
        // API shows the error and the form retains the entered values.
      }
    });
  }, { role: 'admin' });

  // ═════════ products: editor ═════════
  route('/admin/products/:id', async ({ id }) => {
    let p = await GET('/admin/products/' + encodeURIComponent(id));
    const photosHTML = () => (p.images || []).length ? `<div class="thumbgrid">${p.images.map((u, i) => `<div class="ti ${i ? '' : 'main'}" data-i="${i}">
        <img src="${esc(safeUrl(u))}" alt="">${i ? '' : '<span class="tag badge accent">Головне</span>'}
        <div class="bar">${i ? '<button type="button" class="btn ghost" data-ph="main" title="Зробити головним">★</button><button type="button" class="btn ghost" data-ph="left" title="Лівіше">←</button>' : ''}
          ${i < p.images.length - 1 ? '<button type="button" class="btn ghost" data-ph="right" title="Правіше">→</button>' : ''}
          <button type="button" class="btn ghost danger" data-ph="del" title="Прибрати з товару">✕</button></div></div>`).join('')}</div>`
      : '<p class="muted small">Фото ще немає.</p>';
    const movHTML = () => p.movements.length ? `<div class="table-wrap"><table class="t"><thead><tr><th>Дата</th><th>Операція</th><th class="num">Зміна</th><th class="num">Залишок</th><th>Хто</th><th>Примітка</th></tr></thead><tbody>
      ${p.movements.map((m) => `<tr><td class="small">${fmtDate(m.created_at)}</td><td>${esc(p.stock_reasons[m.reason] || m.reason)}</td><td class="num">${m.delta > 0 ? '+' : ''}${m.delta}</td><td class="num">${m.balance_after}</td>
        <td class="small">${esc(m.user_name || m.source)}</td><td class="small">${esc(m.note || '')}</td></tr>`).join('')}</tbody></table></div>` : '<p class="muted small">Складських операцій ще не було.</p>';
    const el = shell(`<div class="section-title"><div><h1 style="margin:0">${esc(p.title)}</h1><div class="small muted">Артикул ${esc(p.sku)}</div></div>
        <div style="display:flex;gap:6px;flex-wrap:wrap">${p.is_active ? `<a class="btn sm" href="/products/${p.id}">Переглянути на сайті</a>` : '<span class="badge">Приховано — покупці не бачать</span>'}</div></div>
      <form id="pe" class="panel"><h3>Основне</h3>
        <div class="grid2"><div class="field"><label>Назва *</label><input name="title" required maxlength="200" value="${esc(p.title)}"></div>
          <div class="field"><label>Категорія</label><select name="category_slug">${opt(S.cats.map((c) => [c.slug, c.name]), p.category_slug)}</select></div></div>
        <div class="field"><label>Опис</label><textarea name="description" maxlength="4000" rows="4">${esc(p.description || '')}</textarea></div>
        <label class="check"><input type="checkbox" name="is_active" ${p.is_active ? 'checked' : ''}> Опубліковано на сайті</label>
        <h3 style="margin-top:18px">Ціни</h3>
        <div class="grid3"><div class="field"><label>Роздрібна ціна, грн</label><input name="price_uah" inputmode="decimal" value="${toUah(p.price_kop)}" placeholder="порожньо = за запитом"></div>
          <div class="field"><label>Ціна під реалізацію, грн</label><input name="consignment_uah" inputmode="decimal" value="${toUah(p.consignment_price_kop)}" placeholder="не встановлено"></div></div>
        <label>Оптові ціни / кількісні знижки</label>
        <div id="tiers">${p.wholesale.map(tierRow).join('')}</div>
        <button type="button" class="btn sm" id="addtier">+ оптовий рівень</button>
        <p class="small muted" style="margin-top:8px">Ціна під реалізацію застосовується до заявок із типом співпраці «Під реалізацію»; оптовий рівень — від указаної кількості.
          Загальні відсоткові знижки за кількість — у розділі <a href="/admin/pricing-engine">Ціноутворення</a>. Погоджені заявки не змінюються.</p>
        <div style="display:flex;gap:8px;margin-top:14px;flex-wrap:wrap"><button class="btn primary">Зберегти зміни</button><button type="button" class="btn danger" id="delete-product">Видалити товар</button></div>
      </form>
      <div class="panel" data-noguard><div class="section-title"><h3 style="margin:0">Фото</h3><span class="small muted">Перше фото — головне в каталозі. Оригінальні файли не змінюються.</span></div>
        <div id="photos">${photosHTML()}</div>
        <div class="toolbar" style="margin:12px 0 0"><label class="btn dark" style="margin:0;color:var(--bg)">Завантажити фото<input type="file" id="phup" accept=".jpg,.jpeg,.png,.webp" multiple hidden></label>
          <form id="phurl" class="toolbar" style="margin:0;flex:1"><input name="url" placeholder="або посилання https://… / /media/products/…" style="flex:1"><button class="btn sm">Додати</button></form></div>
        <p class="small muted">JPG, PNG, WEBP до 15 МБ. У каталозі фото показується повністю (без обрізання) у квадратній рамці.</p></div>
      <div class="panel" data-noguard><div class="section-title"><h3 style="margin:0">Склад</h3><span>Залишок: <b id="stock">${p.stock}</b> шт.</span></div>
        <form id="mv" class="grid3" style="align-items:end">
          <div class="field"><label>Операція</label><select name="reason">${opt(Object.entries(p.stock_reasons))}</select></div>
          <div class="field"><label>Кількість (− для списання)</label><input name="delta" type="number" required placeholder="+10 або -2"></div>
          <div class="field"><label>Примітка</label><input name="note" maxlength="300"></div>
          <div class="field"><button class="btn dark">Провести операцію</button></div></form>
        <p class="small muted">Залишок змінюється лише складськими операціями — кожна зберігається в історії.</p>
        <div id="movs">${movHTML()}</div></div>`,
    { fallback: '/admin/products', label: 'Назад до товарів', crumbs: [H, A, ['/admin/products', 'Готові товари'], [null, p.title]] });

    const form = $('#pe', el);
    const save = async () => {
      const f = form;
      const wholesale = productTiers(el);
      p = { ...p, ...(await PATCH('/admin/products/' + p.id, { title: f.title.value, category_slug: f.category_slug.value, description: f.description.value,
        is_active: f.is_active.checked, price_uah: f.price_uah.value.trim(), consignment_uah: f.consignment_uah.value.trim(), wholesale })) };
      markSaved(); toast('Товар збережено — зміни вже на сайті');
    };
    guardPage(form, save);
    form.addEventListener('submit', async (e) => { e.preventDefault(); await save(); render(); });
    $('#delete-product', el).addEventListener('click', async (e) => {
      const button = e.currentTarget;
      if (!confirm(`Видалити товар «${p.title}» (${p.sku}) з каталогу? Історія заявок і складських операцій збережеться.`)) return;
      button.disabled = true;
      try {
        await DEL('/admin/products/' + p.id);
        markSaved();
        toast('Товар видалено');
        go('/admin/products', true);
      } finally {
        button.disabled = false;
      }
    });
    bindProductTiers(el, form);

    const setImages = async (imgs) => { p = { ...p, ...(await PATCH('/admin/products/' + p.id, { images: imgs })) }; $('#photos', el).innerHTML = photosHTML(); };
    $('#photos', el).addEventListener('click', async (e) => {
      const b = e.target.closest('[data-ph]'); if (!b) return;
      const i = +b.closest('[data-i]').dataset.i; const imgs = [...p.images];
      if (b.dataset.ph === 'del') { if (!confirm('Прибрати це фото з товару? Сам файл не видаляється.')) return; imgs.splice(i, 1); }
      if (b.dataset.ph === 'main') imgs.unshift(...imgs.splice(i, 1));
      if (b.dataset.ph === 'left') [imgs[i - 1], imgs[i]] = [imgs[i], imgs[i - 1]];
      if (b.dataset.ph === 'right') [imgs[i + 1], imgs[i]] = [imgs[i], imgs[i + 1]];
      await setImages(imgs); toast('Фото оновлено');
    });
    $('#phup', el).addEventListener('change', async (e) => {
      const files = [...e.target.files]; if (!files.length) return;
      const fd = new FormData(); files.forEach((f) => fd.append('files', f));
      toast('Завантажуємо…');
      try { p = { ...p, ...(await api('POST', `/admin/products/${p.id}/images`, fd)) }; } finally { e.target.value = ''; }
      $('#photos', el).innerHTML = photosHTML(); toast(`Додано фото: ${files.length}`);
    });
    $('#phurl', el).addEventListener('submit', async (e) => { e.preventDefault(); const u = e.target.url.value.trim(); if (!u) return; await setImages([...p.images, u]); e.target.reset(); toast('Фото додано'); });
    $('#mv', el).addEventListener('submit', async (e) => {
      e.preventDefault(); const f = formObj(e.target);
      const r = await POST(`/admin/products/${p.id}/stock`, { delta: +f.delta, reason: f.reason, note: f.note || null });
      p = { ...p, ...(await GET('/admin/products/' + p.id)) };
      $('#stock', el).textContent = r.stock; $('#movs', el).innerHTML = movHTML(); e.target.reset(); toast('Операцію проведено');
    });
  }, { role: 'admin' });

  // ═════════ categories ═════════
  route('/admin/categories', async () => {
    const cats = await GET('/admin/categories');
    const el = shell(`<div class="section-title"><h1>Категорії</h1></div>
      <form class="panel toolbar" id="nc" data-noguard><input name="name" required maxlength="80" placeholder="Назва нової категорії" style="flex:1"><button class="btn primary">+ Створити категорію</button></form>
      <div class="table-wrap" style="margin-top:12px"><table class="t"><thead><tr><th>Назва</th><th>Код (URL)</th><th class="num">Порядок</th><th class="num">Товарів</th></tr></thead><tbody id="rows">
      ${cats.map((c) => `<tr data-slug="${esc(c.slug)}"><td><input data-k="name" value="${esc(c.name)}" maxlength="80"></td><td class="small muted"><a href="/?category=${encodeURIComponent(c.slug)}">${esc(c.slug)}</a></td>
        <td class="num"><input data-k="sort" type="number" value="${c.sort}" style="width:80px"></td><td class="num">${c.products_count}</td></tr>`).join('')}
      </tbody></table></div>
      <div style="margin-top:12px"><button class="btn primary" id="save">Зберегти зміни</button></div>`);
    const changed = new Set();
    $('#rows', el).addEventListener('input', (e) => changed.add(e.target.closest('tr')));
    const reloadCats = async () => { S.cats = await GET('/categories'); S.catName = Object.fromEntries(S.cats.map((x) => [x.slug, x.name])); };
    const saveAll = async () => {
      for (const tr of [...changed]) { await PATCH('/admin/categories/' + encodeURIComponent(tr.dataset.slug), { name: $('[data-k=name]', tr).value, sort: +$('[data-k=sort]', tr).value }); changed.delete(tr); }
      markSaved(); await reloadCats(); toast('Категорії збережено');
    };
    guardPage($('#rows', el), saveAll);
    $('#save', el).addEventListener('click', async () => { if (!changed.size) return toast('Немає змін'); await saveAll(); render(); });
    $('#nc', el).addEventListener('submit', async (e) => {
      e.preventDefault(); const c = await POST('/admin/categories', { name: e.target.name.value });
      await reloadCats(); toast(`Категорію «${c.name}» створено`); render();
    });
  }, { role: 'admin' });

  // ═════════ materials & colour library (TASK 7) ═════════
  const ML = { RETAIL: 'Роздріб', WHOLESALE: 'Опт', CONSIGNMENT: 'Реалізація', PARTNER: 'Партнер' };
  const gramsTxt = (st) => `${st.spools} кот.${st.spools > st.unknown_weight_spools ? ` · ${st.remaining_g.toLocaleString('uk-UA')} г` : ''}${st.unknown_weight_spools ? ` · ${st.unknown_weight_spools} без ваги` : ''}`;
  const availBadge = (c) => c.available ? '<span class="badge ok">доступний</span>' : `<span class="badge ${c.is_active === 0 ? '' : 'warn'}">${esc(c.unavailable_reason)}</span>`;
  const colorName = (c) => `<b>${esc(c.name)}</b><div class="small muted">${esc([c.manufacturer, c.sku].filter(Boolean).join(' · '))}</div>`;
  const hexField = (name, v) => `<div style="display:flex;gap:6px;align-items:center"><input type="color" data-pick="${name}" value="${esc(/^#[0-9a-f]{6}$/i.test(v || '') ? v : '#cccccc')}" style="width:46px;height:40px;padding:2px" aria-label="Вибір кольору">
    <input name="${name}" value="${esc(v || '')}" placeholder="#RRGGBB" maxlength="7" pattern="#[0-9a-fA-F]{6}"></div>`;
  const bindPickers = (el) => {
    $$('[data-pick]', el).forEach((p) => {
      const t = $(`[name="${p.dataset.pick}"]`, el);
      p.addEventListener('input', () => { t.value = p.value; t.dispatchEvent(new Event('input', { bubbles: true })); });
      t.addEventListener('input', () => { if (/^#[0-9a-f]{6}$/i.test(t.value)) p.value = t.value; });
    });
  };
  const uploadImage = async (file) => { const fd = new FormData(); fd.append('file', file); return (await api('POST', '/admin/images', fd)).url; };
  const effOpts = (effects, v) => opt(Object.entries(effects), v || 'NONE');
  const matOpts = (mats, v) => opt(mats.map((m) => [m.code, `${m.code}${m.available ? '' : ' (недоступний)'}`]), v);
  const gradList = (s) => String(s || '').split(/[\s,;]+/).map((x) => x.trim()).filter(Boolean);

  route('/admin/colors', async (_, qs) => {
    const d = await GET('/admin/color-library');
    const mat = qs.get('mat') || '', st = qs.get('st') || '', q = (qs.get('q') || '').toLowerCase();
    const rows = d.colors.filter((c) => (!mat || c.material_code === mat)
      && (!st || (st === 'avail' ? c.available : st === 'off' ? !c.is_active : (c.is_active && !c.available)))
      && (!q || `${c.name} ${c.manufacturer || ''} ${c.sku || ''}`.toLowerCase().includes(q)));
    const el = shell(`<div class="section-title"><h1>Бібліотека кольорів</h1>
        <div style="display:flex;gap:6px;flex-wrap:wrap"><a class="btn primary" href="/admin/material-receipts">+ Надходження котушок</a><button class="btn" id="newc">+ Колір вручну</button></div></div>
      <div class="notice">Надходження котушок автоматично додає колір у бібліотеку. <b>Покупцям колір стає доступним лише тоді, коли ви додасте його в палітру конкретної моделі</b> — <a href="/admin/palettes">Палітри моделей</a>.</div>
      <form class="toolbar" id="cf"><div class="search"><input name="q" value="${esc(qs.get('q') || '')}" placeholder="Назва, виробник, артикул"></div>
        <select name="mat"><option value="">Усі матеріали</option>${opt(d.materials.map((m) => [m.code, m.code]), mat)}</select>
        <select name="st"><option value="">Усі (${d.colors.length})</option>${opt([['avail', 'Доступні'], ['na', 'Немає в наявності'], ['off', 'Деактивовані']], st)}</select>
        <button class="btn">Знайти</button></form>
      ${rows.length ? `<div class="table-wrap"><table class="t"><thead><tr><th></th><th>Колір</th><th>Матеріал</th><th>Ефект</th><th>Залишок</th><th class="num">Моделей</th><th class="num">Доплата / коеф.</th><th>Статус</th><th></th></tr></thead><tbody>
        ${rows.map((c) => `<tr class="clickable" data-id="${c.id}"><td style="width:54px">${HUB.swatch(c, 'xl')}</td><td>${colorName(c)}</td><td>${esc(c.material_code)}</td><td class="small">${esc(c.effect_label)}</td>
          <td class="small">${gramsTxt(c.stock)}</td><td class="num">${c.models_count}</td>
          <td class="num small">${c.surcharge_kop ? '+' + uah(c.surcharge_kop) : '—'}${c.price_coef !== '1' ? `<br>× ${esc(c.price_coef)}` : ''}</td>
          <td>${availBadge(c)}</td><td><a class="btn sm" href="/admin/colors/${c.id}">Відкрити</a></td></tr>`).join('')}</tbody></table></div>`
        : `<div class="empty"><b>🎨</b>${d.colors.length ? 'Нічого не знайдено' : 'Бібліотека порожня. Зареєструйте перше надходження котушок.'}</div>`}`);
    $('#cf', el).addEventListener('submit', (e) => { e.preventDefault(); const f = formObj(e.target); const u = new URLSearchParams(); for (const k of ['q', 'mat', 'st']) if (f[k]) u.set(k, f[k]); go('/admin/colors?' + u); });
    el.onclick = (e) => {
      const tr = e.target.closest('tr[data-id]');
      if (tr && !e.target.closest('a,button')) return go('/admin/colors/' + tr.dataset.id);
      if (e.target.id !== 'newc') return;
      modal('Новий колір у бібліотеці', `<form id="nc"><div class="grid2">
          <div class="field"><label>Назва *</label><input name="name" required maxlength="80" placeholder="напр. Золотий Silk"></div>
          <div class="field"><label>Матеріал *</label><select name="material_code">${matOpts(d.materials, 'PLA')}</select></div>
          <div class="field"><label>Виробник</label><input name="manufacturer" maxlength="80"></div>
          <div class="field"><label>Колір</label>${hexField('hex', '')}</div>
          <div class="field"><label>Ефект</label><select name="effect">${effOpts(d.effects)}</select></div>
          <div class="field"><label>Доплата за колір, грн / шт</label><input name="surcharge_uah" inputmode="decimal" placeholder="0"></div></div>
        <label class="check"><input type="checkbox" name="allow_without_stock"> Доступний без котушок на складі (під замовлення пластику)</label>
        <p class="small muted">Без котушок на складі колір вважається недоступним, якщо не позначено пункт вище. Котушки додаються через «Надходження».</p>
        <button class="btn primary">Створити</button></form>`, (m, close) => {
        bindPickers(m);
        $('#nc', m).addEventListener('submit', async (ev) => {
          ev.preventDefault(); const f = formObj(ev.target);
          const c = await POST('/admin/colors', { ...f, hex: f.hex || null, allow_without_stock: !!f.allow_without_stock, surcharge_uah: f.surcharge_uah || '0' });
          close(); toast('Колір додано в бібліотеку'); go('/admin/colors/' + c.id);
        });
      });
    };
  }, { role: 'admin' });

  route('/admin/colors/:id', async ({ id }) => {
    const [c, lib] = await Promise.all([GET('/admin/colors/' + encodeURIComponent(id)), GET('/admin/color-library')]);
    const R = lib.move_reasons;
    const el = shell(`<div class="section-title"><div style="display:flex;gap:12px;align-items:center">${HUB.swatch(c, 'xl')}<h1 style="margin:0">${esc(c.name)}</h1></div>
        <div style="display:flex;gap:6px;flex-wrap:wrap">${availBadge(c)}<a class="btn sm" href="/admin/material-receipts?color=${c.id}">+ Надходження цього кольору</a></div></div>
      <form id="ce" class="panel"><h3>Картка кольору</h3>
        <div class="grid3">
          <div class="field"><label>Назва *</label><input name="name" required maxlength="80" value="${esc(c.name)}"></div>
          <div class="field"><label>Матеріал *</label><select name="material_code">${matOpts(lib.materials, c.material_code)}</select></div>
          <div class="field"><label>Виробник</label><input name="manufacturer" maxlength="80" value="${esc(c.manufacturer || '')}"></div>
          <div class="field"><label>Артикул</label><input name="sku" maxlength="80" value="${esc(c.sku || '')}"></div>
          <div class="field"><label>Основний колір</label>${hexField('hex', c.hex)}</div>
          <div class="field"><label>Градієнт: додаткові кольори</label><input name="gradient" value="${esc((c.gradient || []).join(', '))}" placeholder="#ff0000, #0000ff"></div>
          <div class="field"><label>Ефект</label><select name="effect">${effOpts(lib.effects, c.effect)}</select></div>
          <div class="field"><label>Доплата за колір, грн / шт</label><input name="surcharge_uah" inputmode="decimal" value="${toUah(c.surcharge_kop) || '0'}"></div>
          <div class="field"><label>Коефіцієнт ціни матеріалу</label><input name="price_coef" inputmode="decimal" value="${esc(c.price_coef)}"></div></div>
        <p class="small muted">Доплата додається до ціни одиниці у всіх режимах. Коефіцієнт множить вартість матеріалу в автоматичному прорахунку (напр. 1.5 для дорожчого шовкового пластику). Окрему доплату для конкретної моделі можна задати в її палітрі.</p>
        <label class="check"><input type="checkbox" name="is_active" ${c.is_active ? 'checked' : ''}> Активний (вимкніть, щоб прибрати колір з усіх палітр без видалення)</label>
        <label class="check"><input type="checkbox" name="allow_without_stock" ${c.allow_without_stock ? 'checked' : ''}> Доступний без котушок на складі</label>
        <div class="field" style="margin-top:10px"><label>Примітка</label><input name="note" maxlength="500" value="${esc(c.note || '')}"></div>
        <button class="btn primary">Зберегти</button></form>
      <div class="panel" data-noguard><div class="section-title"><h3 style="margin:0">Фото котушки / зразка</h3>
        <label class="btn sm dark" style="margin:0;color:var(--bg)">Завантажити фото<input type="file" id="cph" accept=".jpg,.jpeg,.png,.webp" hidden></label></div>
        ${c.photo_url ? `<img src="${esc(safeUrl(c.photo_url))}" alt="" style="max-height:220px;border-radius:12px;background:var(--surface-2)">` : '<p class="muted small">Фото немає.</p>'}</div>
      <div class="panel" data-noguard><div class="section-title"><h3 style="margin:0">Котушки на складі</h3><span>${gramsTxt(c.stock)}</span></div>
        ${c.spools.length ? `<div class="table-wrap"><table class="t"><thead><tr><th>#</th><th>Надходження</th><th class="num">Вага нетто</th><th class="num">Залишок</th><th class="num">Ціна</th><th>Статус</th><th>Операція</th></tr></thead><tbody>
          ${c.spools.map((s) => `<tr data-sp="${s.id}"><td>${s.id}</td><td class="small">${s.receipt_id ? '#' + s.receipt_id : '—'} · ${fmtDate(s.created_at)}</td>
            <td class="num">${s.net_weight_g ? esc(s.net_weight_g) + ' г' : '<span class="muted">невідомо</span>'}</td><td class="num">${s.remaining_g != null ? esc(s.remaining_g) + ' г' : '<span class="muted">невідомо</span>'}</td>
            <td class="num">${s.purchase_price_kop != null ? uah(s.purchase_price_kop) : '<span class="muted">—</span>'}</td>
            <td><span class="badge ${s.status === 'ACTIVE' ? 'ok' : ''}">${{ ACTIVE: 'на складі', EMPTY: 'закінчилась', WRITTEN_OFF: 'списана' }[s.status]}</span></td>
            <td>${s.status === 'ACTIVE' ? `<form class="toolbar" data-mv style="margin:0;flex-wrap:nowrap"><select name="reason" style="width:auto">${opt(Object.entries(R).filter(([k]) => k !== 'RECEIPT'))}</select>
              <input name="grams" placeholder="г" inputmode="decimal" style="width:80px"><button class="btn sm">OK</button></form>` : ''}</td></tr>`).join('')}</tbody></table></div>`
        : '<p class="muted small">Котушок немає. <a href="/admin/material-receipts?color=' + c.id + '">Зареєструвати надходження</a></p>'}
        <p class="small muted">«Інвентаризація» — вкажіть фактичний залишок у грамах (також для котушок із невідомою вагою). «Витрата» і «Списання» — скільки грамів зняти.</p></div>
      <div class="grid2" style="gap:16px">
        <div class="panel"><h3>Моделі з цим кольором</h3>${c.models.length ? c.models.map((m) => `<div class="sum small"><a href="/admin/palettes/${m.id}">${esc(m.title)}</a>${m.is_active ? '<span class="badge ok">у палітрі</span>' : '<span class="badge">прибрано</span>'}</div>`).join('') : '<p class="muted small">Колір ще не призначено жодній моделі — покупці його не бачать.</p>'}
          <a class="btn sm" href="/admin/palettes">Призначити моделям</a></div>
        <div class="panel"><h3>Рух матеріалу</h3>${c.movements.length ? `<ul class="timeline">${c.movements.map((x) => `<li>${fmtDate(x.created_at)} — ${esc(R[x.reason] || x.reason)}${x.delta_g != null ? ` <b>${+x.delta_g > 0 ? '+' : ''}${esc(x.delta_g)} г</b>` : ''} · котушка #${x.spool_id || '—'} <span class="muted">${esc(x.user_name || x.source)}${x.note ? ' · ' + esc(x.note) : ''}</span></li>`).join('')}</ul>` : '<p class="muted small">Немає</p>'}</div></div>`,
    { fallback: '/admin/colors', label: 'Назад до бібліотеки кольорів', crumbs: [H, A, ['/admin/colors', 'Бібліотека кольорів'], [null, c.name]] });
    bindPickers(el);
    const form = $('#ce', el);
    const save = async () => {
      const f = formObj(form);
      await PATCH('/admin/colors/' + c.id, { name: f.name, material_code: f.material_code, manufacturer: f.manufacturer, sku: f.sku, hex: f.hex || '',
        gradient: gradList(f.gradient), effect: f.effect, surcharge_uah: f.surcharge_uah || '0', price_coef: f.price_coef || '1',
        is_active: form.is_active.checked, allow_without_stock: form.allow_without_stock.checked, note: f.note });
      markSaved(); toast('Колір збережено');
    };
    guardPage(form, save);
    form.addEventListener('submit', async (e) => { e.preventDefault(); await save(); render(); });
    $('#cph', el).addEventListener('change', async (e) => {
      const file = e.target.files[0]; if (!file) return;
      const url = await uploadImage(file); await PATCH('/admin/colors/' + c.id, { photo_url: url }); toast('Фото збережено'); render();
    });
    $$('[data-mv]', el).forEach((f) => f.addEventListener('submit', async (e) => {
      e.preventDefault(); const o = formObj(f);
      if (o.reason === 'EMPTY' && !confirm('Позначити котушку як використану повністю?')) return;
      await POST(`/admin/spools/${f.closest('[data-sp]').dataset.sp}/move`, { reason: o.reason, grams: o.grams || null }); toast('Операцію проведено'); render();
    }));
  }, { role: 'admin' });

  route('/admin/material-receipts', async (_, qs) => {
    const [lib, recent] = await Promise.all([GET('/admin/color-library'), GET('/admin/material-receipts')]);
    const pre = qs.get('color') || '';
    const el = shell(`<h1>Надходження матеріалів</h1>
      <div class="notice">Реєстрація надходження: оновлює склад котушок і автоматично додає новий колір у центральну бібліотеку.
        Новий колір <b>не</b> з'являється в моделях автоматично — після реєстрації призначте його потрібним моделям.
        Невідомі дані (вага, ціна) залиште порожніми: система їх не вигадує.</div>
      <form id="rf" class="panel">
        <div class="tabs"><label class="chip"><input type="radio" name="kind" value="new" ${pre ? '' : 'checked'} hidden> Новий колір</label>
          <label class="chip"><input type="radio" name="kind" value="existing" ${pre ? 'checked' : ''} hidden> Колір із бібліотеки</label></div>
        <div id="k-existing" class="field"><label>Колір</label><select name="color_id">${lib.colors.map((c) => `<option value="${c.id}" ${String(c.id) === pre ? 'selected' : ''}>${esc(c.material_code)} · ${esc(c.name)}${c.manufacturer ? ' · ' + esc(c.manufacturer) : ''}</option>`).join('')}</select></div>
        <div id="k-new"><div class="grid3">
          <div class="field"><label>Матеріал *</label><select name="material_code">${matOpts(lib.materials, 'PLA')}</select></div>
          <div class="field"><label>Виробник</label><input name="manufacturer" maxlength="80" placeholder="напр. Bambu Lab"></div>
          <div class="field"><label>Назва кольору *</label><input name="color_name" maxlength="80" placeholder="напр. Зелений"></div>
          <div class="field"><label>Колір</label>${hexField('hex', '')}</div>
          <div class="field"><label>Ефект</label><select name="effect">${effOpts(lib.effects)}</select></div>
          <div class="field"><label>Артикул</label><input name="sku" maxlength="80"></div></div></div>
        <h3>Котушки</h3><div class="grid3">
          <div class="field"><label>Кількість котушок *</label><input name="spool_count" type="number" min="1" max="500" value="1" required></div>
          <div class="field"><label>Вага нетто 1 котушки, г</label><input name="net_weight_g" inputmode="decimal" placeholder="невідомо — залиште порожнім"></div>
          <div class="field"><label>Ціна 1 котушки, грн</label><input name="price_per_spool_uah" inputmode="decimal" placeholder="невідомо — залиште порожнім"></div>
          <div class="field"><label>Постачальник</label><input name="supplier" maxlength="120"></div>
          <div class="field"><label>Документ / накладна</label><input name="document" maxlength="120"></div>
          <div class="field"><label>Фото котушки</label><input type="file" id="sph" accept=".jpg,.jpeg,.png,.webp"><input type="hidden" name="photo_url"></div></div>
        <div class="field"><label>Текст з етикетки</label><textarea name="label_text" maxlength="2000" rows="2"></textarea></div>
        <div class="field"><label>Примітка</label><input name="note" maxlength="500"></div>
        <button class="btn primary">Зареєструвати надходження</button></form>
      <div id="rres"></div>
      <div class="panel"><h3>Останні надходження</h3>${recent.length ? `<div class="table-wrap"><table class="t"><thead><tr><th>#</th><th>Дата</th><th>Колір</th><th class="num">Котушок</th><th class="num">Вага</th><th class="num">Ціна / кот.</th><th>Постачальник</th><th>Хто</th></tr></thead><tbody>
        ${recent.map((r) => `<tr><td>${r.id}</td><td class="small">${fmtDate(r.created_at)}</td><td>${r.color_id ? `<a href="/admin/colors/${r.color_id}">${esc(r.material_code)} · ${esc(r.color_name)}</a>` : '—'}<div class="small muted">${esc(r.manufacturer || '')}</div></td>
          <td class="num">${r.spools}</td><td class="num">${r.net_weight_g ? esc(r.net_weight_g) + ' г' : '<span class="muted">—</span>'}</td><td class="num">${r.price_kop != null ? uah(r.price_kop) : '<span class="muted">—</span>'}</td>
          <td class="small">${esc(r.supplier || '')}${r.document ? ' · ' + esc(r.document) : ''}</td><td class="small">${esc(r.user_name || r.source)}</td></tr>`).join('')}</tbody></table></div>` : '<p class="muted small">Ще не було</p>'}</div>`,
    { crumbs: [H, A, [null, 'Надходження матеріалів']] });
    bindPickers(el);
    const form = $('#rf', el);
    const kind = () => form.kind.value;
    const syncKind = () => { $('#k-existing', el).classList.toggle('hidden', kind() !== 'existing'); $('#k-new', el).classList.toggle('hidden', kind() !== 'new');
      $$('.tabs .chip', form).forEach((ch) => ch.classList.toggle('on', $('input', ch).checked)); };
    syncKind(); form.addEventListener('change', (e) => { if (e.target.name === 'kind') syncKind(); });
    if (!lib.colors.length) $('.tabs .chip:last-child', form).classList.add('hidden');
    $('#sph', el).addEventListener('change', async (e) => { const f = e.target.files[0]; if (!f) return; form.photo_url.value = await uploadImage(f); toast('Фото завантажено'); });
    const save = async () => {
      const f = formObj(form);
      const body = { spool_count: +f.spool_count, net_weight_g: f.net_weight_g || null, price_per_spool_uah: f.price_per_spool_uah || null,
        supplier: f.supplier || null, document: f.document || null, note: f.note || null, photo_url: f.photo_url || null, label_text: f.label_text || null };
      if (kind() === 'existing') body.color_id = +f.color_id;
      else Object.assign(body, { material_code: f.material_code, manufacturer: f.manufacturer || null, color_name: f.color_name, hex: f.hex || null, effect: f.effect, sku: f.sku || null });
      const r = await POST('/admin/material-receipts', body);
      markSaved();
      return r;
    };
    guardPage(form, save);
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      const r = await save();
      form.reset(); syncKind();
      $('#rres', el).innerHTML = `<div class="notice ok"><b>Надходження #${r.receipt_id} зареєстровано:</b> ${r.spool_ids.length} кот. «${esc(r.color.name)}» (${esc(r.color.material_code)}).
        ${r.created_color ? `<br>✓ Новий колір додано в бібліотеку. Покупці його <b>не бачать</b>, доки ви не додасте його в палітру моделей. <a href="/admin/palettes?color=${r.color.id}">Призначити моделям →</a>` : `<br>Колір уже був у бібліотеці — склад поповнено. <a href="/admin/colors/${r.color.id}">Відкрити колір →</a>`}</div>
        ${r.missing.length ? `<div class="notice warn">Не вказано: ${r.missing.join(', ')}. Ці дані збережено як невідомі${r.missing.includes('вага котушки') ? '; залишок у грамах з’явиться після інвентаризації' : ''}.</div>` : ''}`;
      toast('Надходження зареєстровано');
    });
  }, { role: 'admin' });

  // ═════════ palettes ═════════
  const palSw = (p) => p.map((e) => `<span title="${esc(e.name)}${e.available ? '' : ' — ' + esc(e.unavailable_reason)}" style="${e.available && e.compatible ? '' : 'opacity:.35'}">${HUB.swatch(e, 'lg')}</span>`).join(' ');

  route('/admin/palettes', async (_, qs) => {
    const [res, lib] = await Promise.all([GET('/admin/models'), GET('/admin/color-library')]);
    const pre = qs.get('color');
    const colors = lib.colors.filter((c) => c.is_active);
    const el = shell(`<div class="section-title"><h1>Палітри моделей</h1><a class="btn" href="/admin/colors">Бібліотека кольорів</a></div>
      <div class="notice">Палітра моделі — це кольори, які покупець може обрати для цієї моделі. Нові кольори з надходжень сюди <b>не</b> потрапляють автоматично.
        Покупець бачить лише активні, сумісні та наявні кольори з палітри; сервер відхиляє будь-який інший колір навіть у прямому запиті.</div>
      <div class="panel"><h3>Масове призначення</h3>
        <p class="small muted">1) позначте моделі в таблиці нижче; 2) оберіть кольори; 3) призначте. Наявні кольори в палітрах не змінюються.</p>
        <div class="chipsel" id="cs">${colors.map((c) => `<label class="${c.available ? '' : 'off'}" title="${esc(c.available ? '' : c.unavailable_reason)}"><input type="checkbox" value="${c.id}" ${String(c.id) === pre ? 'checked' : ''}>${HUB.swatch(c)}${esc(c.name)} <span class="muted">${esc(c.material_code)}</span></label>`).join('') || '<span class="muted small">Бібліотека порожня</span>'}</div>
        <div class="toolbar" style="margin:10px 0 0"><input id="asur" placeholder="Доплата, грн (порожньо — як у кольору)" style="max-width:280px">
          <label class="check small"><input type="checkbox" id="ainc"> Дозволити несумісний матеріал</label>
          <button class="btn primary" id="assign">Призначити вибраним моделям (<span class="selcnt">0</span>)</button></div>
        <hr style="border:0;border-top:1px solid var(--line);margin:14px 0">
        <h3>Копіювати палітру</h3>${res.items.some((m) => m.palette.length) ? `<div class="toolbar" style="margin:0"><select id="csrc" style="max-width:320px">${opt(res.items.filter((m) => m.palette.length).map((m) => [m.id, `${m.title} (${m.palette.length})`]))}</select>
          <select id="cmode" style="width:auto"><option value="replace">замінити палітру</option><option value="merge">додати до наявної</option></select>
          <button class="btn" id="copy">Копіювати у вибрані (<span class="selcnt">0</span>)</button></div>` : '<p class="muted small">Спершу налаштуйте палітру хоча б одній моделі.</p>'}
        <p class="small muted">Копіювання палітри попередньої виробничої партії з'явиться разом із модулем PRINT DROP.</p></div>
      <div class="table-wrap"><table class="t"><thead><tr><th><input type="checkbox" id="all" aria-label="Вибрати всі"></th><th>Модель</th><th>Матеріал</th><th>Палітра</th><th></th></tr></thead><tbody>
        ${res.items.map((m) => `<tr data-id="${m.id}"><td><input type="checkbox" data-sel></td><td><b>${esc(m.title)}</b><div class="small muted">${esc(m.provider_name)}</div></td>
          <td>${esc(m.model_material || '—')}</td><td>${m.palette.length ? palSw(m.palette) : '<span class="muted small">немає — покупець вказує колір текстом</span>'}</td>
          <td><a class="btn sm" href="/admin/palettes/${m.id}">Редагувати</a></td></tr>`).join('')}</tbody></table></div>`, { crumbs: [H, A, [null, 'Палітри моделей']] });
    const sel = () => $$('[data-sel]:checked', el).map((c) => +c.closest('tr').dataset.id);
    const upd = () => $$('.selcnt', el).forEach((s) => { s.textContent = sel().length; });
    el.addEventListener('change', (e) => { if (e.target.id === 'all') $$('[data-sel]', el).forEach((c) => { c.checked = e.target.checked; }); upd(); });
    el.onclick = async (e) => {
      if (e.target.closest('#assign')) {
        const cids = $$('#cs input:checked', el).map((c) => +c.value);
        if (!sel().length || !cids.length) return toast('Позначте моделі та кольори', true);
        const r = await POST('/admin/palettes/assign', { model_ids: sel(), color_ids: cids, surcharge_uah: $('#asur', el).value.trim() || null, allow_incompatible: $('#ainc', el).checked });
        toast(`Призначено: ${r.assigned}`); return render();
      }
      if (e.target.closest('#copy')) {
        if (!sel().length) return toast('Позначте моделі, куди копіювати', true);
        const r = await POST('/admin/palettes/copy', { from_model_id: +$('#csrc', el).value, to_model_ids: sel(), replace: $('#cmode', el).value === 'replace' });
        toast(`Скопійовано ${r.colors} кольорів у ${r.copied_to.length} моделей`); return render();
      }
    };
  }, { role: 'admin' });

  route('/admin/palettes/:id', async ({ id }) => {
    const [d, lib, models] = await Promise.all([GET(`/admin/models/${encodeURIComponent(id)}/palette`), GET('/admin/color-library'), GET('/admin/models')]);
    const mid = d.model.id;
    let rows = d.palette.map((e) => ({ color_id: e.color_id, surcharge: toUah(e.surcharge_kop), modes: e.modes || [], is_active: !!e.is_active }));
    const byId = Object.fromEntries(lib.colors.map((c) => [c.id, c]));
    const fam = (x) => String(x || '').toUpperCase().split(/[\s+\-_/]/)[0];
    const compat = (c) => !d.model_material || fam(c.material_code) === fam(d.model_material);
    const rowHTML = (r, i) => { const c = byId[r.color_id]; return `<tr data-i="${i}">
      <td>${HUB.swatch(c, 'lg')}</td><td>${colorName(c)}<div class="small muted">${esc(c.material_code)} · ${esc(c.effect_label)}</div></td>
      <td>${availBadge(c)}${compat(c) ? '' : ' <span class="badge bad">несумісний</span>'}</td>
      <td><input data-k="surcharge" value="${esc(r.surcharge)}" placeholder="${c.surcharge_kop ? toUah(c.surcharge_kop) + ' (як у кольору)' : '0 (як у кольору)'}" style="width:130px"></td>
      <td><div class="chipsel">${Object.entries(ML).map(([k, l]) => `<label><input type="checkbox" data-mode="${k}" ${r.modes.includes(k) ? 'checked' : ''}>${l}</label>`).join('')}</div></td>
      <td><label class="check"><input type="checkbox" data-k="is_active" ${r.is_active ? 'checked' : ''}> в палітрі</label></td>
      <td><button type="button" class="btn ghost sm danger" data-rm>Прибрати</button></td></tr>`; };
    const el = shell(`<div class="section-title"><h1 style="margin:0">Палітра: ${esc(d.model.title)}</h1>
        <a class="btn sm" href="/models/${esc(d.model.provider_id)}/${encodeURIComponent(d.model.external_id)}">Сторінка моделі</a></div>
      <p class="muted">Матеріал моделі: <b>${esc(d.model_material || 'не вказано')}</b>. Кольори з іншим матеріалом позначено як несумісні.</p>
      <form id="pe">
      <div class="panel"><h3>Кольори моделі</h3><div class="table-wrap"><table class="t"><thead><tr><th></th><th>Колір</th><th>Стан</th><th>Доплата, грн/шт</th><th>Режими замовлення</th><th></th><th></th></tr></thead><tbody id="rows"></tbody></table></div>
        <p class="small muted" id="empty"></p>
        <label class="check small" style="margin-top:10px"><input type="checkbox" name="allow_incompatible"> Дозволити несумісний матеріал (свідомо)</label>
        <div style="display:flex;gap:8px;margin-top:12px;flex-wrap:wrap"><button class="btn primary">Зберегти палітру</button></div></div>
      </form>
      <div class="panel" data-noguard><h3>Додати кольори з бібліотеки</h3><div class="chipsel" id="add"></div>
        <button type="button" class="btn sm" id="addbtn" style="margin-top:10px">Додати вибрані</button></div>
      <div class="panel" data-noguard><h3>Скопіювати з іншої моделі</h3>${models.items.some((m) => m.id !== mid && m.palette.length) ? `<div class="toolbar" style="margin:0">
        <select id="src" style="max-width:340px">${opt(models.items.filter((m) => m.id !== mid && m.palette.length).map((m) => [m.id, `${m.title} (${m.palette.length})`]))}</select>
        <button type="button" class="btn" id="cp">Замінити палітру копією</button></div>` : '<p class="muted small">Інших моделей із палітрою ще немає.</p>'}</div>
      <div class="panel"><h3>Що бачить покупець</h3><div id="preview"></div></div>`,
    { fallback: '/admin/palettes', label: 'Назад до палітр', crumbs: [H, A, ['/admin/palettes', 'Палітри моделей'], [null, d.model.title]] });
    const form = $('#pe', el);
    const read = () => $$('#rows tr', el).forEach((tr) => { const r = rows[+tr.dataset.i]; r.surcharge = $('[data-k=surcharge]', tr).value.trim();
      r.is_active = $('[data-k=is_active]', tr).checked; r.modes = $$('[data-mode]:checked', tr).map((x) => x.dataset.mode); });
    const draw = () => {
      $('#rows', el).innerHTML = rows.map(rowHTML).join('');
      $('#empty', el).textContent = rows.length ? '' : 'Палітра порожня — покупець вказує колір текстом, як раніше.';
      const inPal = new Set(rows.map((r) => r.color_id));
      const activeColors = lib.colors.filter((c) => c.is_active);
      const choices = activeColors.filter((c) => !inPal.has(c.id));
      $('#addbtn', el).disabled = !choices.length;
      $('#add', el).innerHTML = choices.map((c) => `<label class="${c.available && compat(c) ? '' : 'off'}" title="${esc(!compat(c) ? 'несумісний матеріал' : c.unavailable_reason || '')}"><input type="checkbox" value="${c.id}">${HUB.swatch(c)}${esc(c.name)} <span class="muted">${esc(c.material_code)}</span></label>`).join('') || (activeColors.length
        ? '<span class="muted small">Усі активні кольори вже в палітрі</span>'
        : '<span class="muted small">Немає активних кольорів. <a href="/admin/colors">Бібліотека кольорів</a></span>');
      const vis = rows.filter((r) => r.is_active && r.modes.length && byId[r.color_id].available && compat(byId[r.color_id]));
      $('#preview', el).innerHTML = vis.length ? `<div class="chipsel">${vis.map((r) => `<label>${HUB.swatch(byId[r.color_id])}${esc(byId[r.color_id].name)}${(r.surcharge || toUah(byId[r.color_id].surcharge_kop)) && +(r.surcharge || toUah(byId[r.color_id].surcharge_kop)) ? ` <span class="muted">+${esc(r.surcharge || toUah(byId[r.color_id].surcharge_kop))} грн</span>` : ''}</label>`).join('')}</div>`
        : '<p class="muted small">Жодного кольору: покупець побачить «немає доступних кольорів»' + (rows.length ? '' : ' (або вільне поле кольору, якщо палітра порожня)') + '.</p>';
    };
    draw();
    const save = async () => {
      read();
      await PUT_(`/admin/models/${mid}/palette`, { entries: rows.map((r) => ({ color_id: r.color_id, surcharge_uah: r.surcharge || null, modes: r.modes, is_active: r.is_active })),
        allow_incompatible: form.allow_incompatible.checked });
      markSaved(); toast('Палітру збережено — покупці бачать зміни одразу');
    };
    guardPage(form, save);
    form.addEventListener('submit', async (e) => { e.preventDefault(); await save(); render(); });
    form.addEventListener('change', () => { read(); draw(); });
    $('#rows', el).addEventListener('click', (e) => { if (e.target.closest('[data-rm]')) { read(); rows.splice(+e.target.closest('tr').dataset.i, 1); draw(); form.dispatchEvent(new Event('input')); } });
    $('#addbtn', el).addEventListener('click', () => {
      const ids = $$('#add input:checked', el).map((x) => +x.value); if (!ids.length) return toast('Оберіть кольори', true);
      read(); ids.forEach((cid) => rows.push({ color_id: cid, surcharge: '', modes: Object.keys(ML), is_active: true })); draw();
      form.dispatchEvent(new Event('input')); toast('Додано — не забудьте зберегти');
    });
    $('#cp', el)?.addEventListener('click', async () => {
      const src = +$('#src', el).value; if (!src) return toast('Немає моделей з палітрою', true);
      if (!confirm('Замінити палітру цієї моделі копією?')) return;
      await POST('/admin/palettes/copy', { from_model_id: src, to_model_ids: [mid], replace: true }); markSaved(); toast('Палітру скопійовано'); render();
    });
  }, { role: 'admin' });

  // ═════════ PRINT DROP / «Актуальне» ═════════
  const DROP_BADGE = { DRAFT: '', PUBLISHED: 'ok', CLOSED: 'warn', IN_PRODUCTION: 'info', DONE: 'ok', CANCELLED: 'bad' };
  const dropBadge = (d) => `<span class="badge ${DROP_BADGE[d.status] || ''}">${esc(d.status_label)}</span>`;
  const ACTION = { PUBLISHED: 'Опублікувати', CLOSED: 'Закрити прийом замовлень', IN_PRODUCTION: 'Передати у виробництво', DONE: 'Позначити виготовленою',
    CANCELLED: 'Скасувати партію', DRAFT: 'Повернути в чернетку' };
  const num0 = (v) => Math.max(0, parseInt(v, 10) || 0);

  route('/admin/drops', async () => {
    const list = await GET('/admin/drops');
    const el = shell(`<div class="section-title"><h1>Актуальне / PRINT DROP</h1><button class="btn primary" id="nd">+ Нова партія</button></div>
      <div class="notice">Партія — це виробничий план: ви обираєте моделі, кольори, власні кількості та ціни й публікуєте її на сторінці «Актуальне».
        Підтверджені заявки покупців автоматично збільшують план: <b>Друк = Склад + Реалізація + Опт + Роздріб + Резерв</b>.</div>
      ${list.length ? `<div class="table-wrap"><table class="t"><thead><tr><th>Партія</th><th>Статус</th><th>Прийом до</th><th class="num">Моделей</th>
        <th class="num">Замовлено клієнтами</th><th class="num">Очікують підтвердження</th><th class="num">Всього до друку</th><th></th></tr></thead><tbody>
        ${list.map((d) => `<tr class="clickable" data-id="${d.id}"><td><b>${esc(d.label)}</b><div class="small muted">${esc(d.title)}</div></td><td>${dropBadge(d)}</td>
          <td>${esc(d.order_deadline || '—')}</td><td class="num">${d.items_count}</td>
          <td class="num">${d.totals.confirmed_retail_qty + d.totals.confirmed_wholesale_qty}</td><td class="num">${d.totals.pending_qty || '—'}</td>
          <td class="num"><b>${d.totals.total_print_qty}</b></td>
          <td><div style="display:flex;gap:4px"><a class="btn sm" href="/admin/drops/${d.id}">Відкрити</a><button class="btn ghost sm" data-copy="${d.id}">Копія</button></div></td></tr>`).join('')}</tbody></table></div>`
        : '<div class="empty"><b>🗓️</b>Партій ще немає. Створіть першу.</div>'}`, { crumbs: [H, A, [null, 'Актуальне / PRINT DROP']] });
    el.onclick = async (e) => {
      const cp = e.target.closest('[data-copy]');
      if (cp) { const n = await POST(`/admin/drops/${cp.dataset.copy}/copy`, {}); toast(`Створено чернетку партії №${String(n.number).padStart(3, '0')}`); return go('/admin/drops/' + n.id); }
      const tr = e.target.closest('tr[data-id]');
      if (tr && !e.target.closest('a,button')) return go('/admin/drops/' + tr.dataset.id);
      if (e.target.id !== 'nd') return;
      modal('Нова партія', `<form id="ndf"><div class="field"><label>Назва *</label><input name="title" required maxlength="120" placeholder="напр. Дракони до свят"></div>
        <div class="grid3"><div class="field"><label>Прийом замовлень до</label><input type="date" name="order_deadline"></div>
          <div class="field"><label>Дата друку</label><input type="date" name="production_date"></div><div class="field"><label>Готовність</label><input type="date" name="ready_date"></div></div>
        <p class="small muted">Партія створюється чернеткою — покупці її не бачать, доки ви не опублікуєте.</p><button class="btn primary">Створити</button></form>`, (m, close) => {
        $('#ndf', m).addEventListener('submit', async (ev) => {
          ev.preventDefault(); const f = formObj(ev.target); for (const k of Object.keys(f)) if (f[k] === '') f[k] = null;
          const d = await POST('/admin/drops', f); close(); go('/admin/drops/' + d.id);
        });
      });
    };
  }, { role: 'admin' });

  route('/admin/drops/:id', async ({ id }) => {
    const [d, lib, models] = await Promise.all([GET('/admin/drops/' + encodeURIComponent(id)), GET('/admin/color-library'), GET('/admin/models')]);
    const byColor = Object.fromEntries(lib.colors.map((c) => [c.id, c]));
    const state = Object.fromEntries(d.items.map((it) => [it.id, it.colors.map((c) => ({ color_id: c.color_id, stock_qty: c.stock_qty, consignment_qty: c.consignment_qty,
      reserve_qty: c.reserve_qty, surcharge: toUah(c.surcharge_kop), is_active: !!c.is_active, plan: c }))]));
    const T = d.totals;
    const inDrop = new Set(d.items.map((it) => it.model_id));
    const isPublic = ['PUBLISHED', 'CLOSED', 'IN_PRODUCTION', 'DONE'].includes(d.status);
    const colorChoices = (colors) => colors.map((c) => `<label class="${c.available ? '' : 'off'}" title="${esc(c.unavailable_reason || '')}">
      <input type="checkbox" value="${c.id}">${HUB.swatch(c)}${esc(c.name)} <span class="muted">${esc([c.material_code, c.manufacturer].filter(Boolean).join(' · '))}</span></label>`).join('');
    const colorRow = (iid, r, i) => { const c = byColor[r.color_id] || r.plan; const p = r.plan || {};
      const total = r.is_active || p.confirmed_retail_qty || p.confirmed_wholesale_qty
        ? num0(r.stock_qty) + num0(r.consignment_qty) + num0(r.reserve_qty) + (p.confirmed_retail_qty || 0) + (p.confirmed_wholesale_qty || 0) : 0;
      return `<tr data-i="${i}"><td>${HUB.swatch(c, 'lg')}</td><td><b>${esc(c.name)}</b><div class="small muted">${esc(c.material_code)}</div>
          ${c.available === false ? `<span class="badge warn">${esc(c.unavailable_reason || 'недоступний')}</span>` : ''}</td>
        <td><input data-k="stock_qty" type="number" min="0" value="${num0(r.stock_qty)}" style="width:76px"></td>
        <td><input data-k="consignment_qty" type="number" min="0" value="${num0(r.consignment_qty)}" style="width:76px"></td>
        <td class="num">${p.confirmed_wholesale_qty || 0}</td><td class="num">${p.confirmed_retail_qty || 0}</td>
        <td><input data-k="reserve_qty" type="number" min="0" value="${num0(r.reserve_qty)}" style="width:70px"></td>
        <td class="num"><b data-total>${total}</b>${p.pending_qty ? `<div class="small muted">+${p.pending_qty} очікують</div>` : ''}</td>
        <td><input data-k="surcharge" value="${esc(r.surcharge)}" placeholder="${toUah(c.surcharge_kop) || '0'}" style="width:70px"></td>
        <td><label class="check small"><input type="checkbox" data-k="is_active" ${r.is_active ? 'checked' : ''}> активний</label></td>
        <td><button type="button" class="btn ghost sm danger" data-rmc>✕</button></td></tr>`; };
    const itemHTML = (it) => `<form class="panel" data-item="${it.id}">
      <div class="section-title"><h3 style="margin:0">${esc(it.title)}</h3><span class="small muted">матеріал: ${esc(it.model_material || '—')}${it.grams_per_unit ? ` · ${it.grams_per_unit.toFixed(1)} г / шт` : ' · вага невідома'}</span></div>
      <div class="grid3"><div class="field"><label>Роздрібна ціна, грн</label><input name="price_retail_uah" inputmode="decimal" value="${toUah(it.price_retail_kop)}" placeholder="авто (Pricing Engine)"></div>
        <div class="field"><label>Оптова ціна, грн</label><input name="price_wholesale_uah" inputmode="decimal" value="${toUah(it.price_wholesale_kop)}" placeholder="не встановлено"></div>
        <div class="field"><label>Опт від, шт</label><input name="wholesale_min_qty" type="number" min="2" value="${it.wholesale_min_qty || ''}"></div></div>
      <label class="check"><input type="checkbox" name="is_active" ${it.is_active ? 'checked' : ''}> Модель доступна покупцям у партії</label>
      <div class="table-wrap" style="margin-top:10px"><table class="t"><thead><tr><th></th><th>Колір</th><th>Склад</th><th>Реалізація</th><th class="num">Опт (підтв.)</th><th class="num">Роздріб (підтв.)</th><th>Резерв</th><th class="num">До друку</th><th>Доплата, грн</th><th></th><th></th></tr></thead>
        <tbody data-rows></tbody></table></div>
      <h4>Додати кольори філаменту</h4>
      <div class="chipsel" data-add data-noguard></div>
      <div style="display:flex;gap:8px;margin-top:10px;flex-wrap:wrap"><button type="button" class="btn sm" data-addc>+ Додати вибрані кольори</button>
        <button class="btn primary sm">Зберегти модель</button>
        <a class="btn ghost sm" href="/admin/palettes/${it.model_id}">Палітра моделі</a>
        ${isPublic ? `<a class="btn ghost sm" href="/drops/${d.number}/${it.id}">На сайті</a>` : ''}</div></form>`;

    const el = shell(`<div class="section-title"><div><h1 style="margin:0">${esc(d.label)}: ${esc(d.title)}</h1>
        <div class="badges" style="margin-top:6px">${dropBadge(d)}${d.status === 'PUBLISHED' && !d.accepting ? `<span class="badge warn">${esc(d.accepting_reason)}</span>` : ''}</div></div>
        <div style="display:flex;gap:6px;flex-wrap:wrap">${d.transitions.map((t) => `<button class="btn sm ${t === 'PUBLISHED' ? 'primary' : t === 'CANCELLED' ? 'danger' : ''}" data-st="${t}">${t === 'PUBLISHED' && d.status === 'CLOSED' ? 'Відкрити прийом знову' : ACTION[t]}</button>`).join('')}
          ${isPublic ? `<a class="btn sm" href="/drops/${d.number}">Сторінка на сайті</a>` : ''}<button class="btn ghost sm" id="copy">Створити копію</button></div></div>
      <div class="stats" style="margin-top:14px">
        <div class="stat"><b>${T.stock_qty}</b><span>Склад</span></div><div class="stat"><b>${T.consignment_qty}</b><span>Реалізація (магазини)</span></div>
        <div class="stat"><b>${T.confirmed_wholesale_qty}</b><span>Опт — підтверджено</span></div><div class="stat"><b>${T.confirmed_retail_qty}</b><span>Роздріб — підтверджено</span></div>
        <div class="stat"><b>${T.reserve_qty}</b><span>Резерв</span></div><div class="stat" style="border-color:var(--accent)"><b>${T.total_print_qty}</b><span>Всього до друку</span></div>
        <div class="stat"><b>${T.pending_qty}</b><span>Очікують підтвердження (не в плані)</span></div></div>
      <form id="dh" class="panel"><h3>Партія</h3>
        <div class="grid2"><div class="field"><label>Назва *</label><input name="title" required maxlength="120" value="${esc(d.title)}"></div>
          <div class="field"><label>Обкладинка</label><div style="display:flex;gap:8px;align-items:center">${d.cover_url ? `<img src="${esc(safeUrl(d.cover_url))}" style="width:48px;height:48px;object-fit:cover;border-radius:8px" alt="">` : '<span class="small muted">фото першої моделі</span>'}
            <label class="btn sm" data-noguard style="margin:0">Завантажити<input type="file" id="cover" accept=".jpg,.jpeg,.png,.webp" hidden></label></div></div></div>
        <div class="grid3"><div class="field"><label>Прийом замовлень до</label><input type="date" name="order_deadline" value="${esc(d.order_deadline || '')}"></div>
          <div class="field"><label>Дата друку</label><input type="date" name="production_date" value="${esc(d.production_date || '')}"></div>
          <div class="field"><label>Готовність</label><input type="date" name="ready_date" value="${esc(d.ready_date || '')}"></div></div>
        <div class="field"><label>Опис для покупців</label><textarea name="description" maxlength="4000" rows="3">${esc(d.description || '')}</textarea></div>
        <button class="btn primary sm">Зберегти</button></form>
      <div class="panel" data-noguard><h3>Додати модель</h3><div class="toolbar" style="margin:0">
        <select id="am" style="max-width:340px">${opt(models.items.filter((m) => !inDrop.has(m.id)).map((m) => [m.id, `${m.title}${m.palette.length ? ` (палітра: ${m.palette.length})` : ''}`]))}</select>
        <label class="field">Кольори філаменту<select id="af"><option value="manual">Вибрати з бібліотеки</option><option value="palette">З палітри моделі</option><option value="previous">З попередньої партії</option><option value="none">Без кольорів</option></select></label>
        </div><div id="new-drop-colors" style="margin:10px 0"></div>
        <button type="button" class="btn primary" id="addm">Додати модель</button></div>
      <div id="items">${d.items.map(itemHTML).join('') || '<div class="panel muted">У партії ще немає моделей.</div>'}</div>
      <div class="grid2" style="gap:16px">
        <div class="panel"><h3>Потреба в пластику</h3>${d.material_need.length ? `<div class="table-wrap"><table class="t"><thead><tr><th></th><th>Колір</th><th class="num">Потрібно</th><th class="num">На складі</th><th class="num">Не вистачає</th></tr></thead><tbody>
          ${d.material_need.map((n) => `<tr><td>${HUB.swatch(n)}</td><td>${esc(n.name)} <span class="muted small">${esc(n.material_code)}</span>${n.unknown_models.length ? `<div class="small" style="color:var(--warn)">немає ваги для: ${esc(n.unknown_models.join(', '))}</div>` : ''}</td>
            <td class="num">${n.need_g.toLocaleString('uk-UA')} г</td><td class="num">${n.stock.remaining_g.toLocaleString('uk-UA')} г${n.stock.unknown_weight_spools ? `<div class="small muted">+${n.stock.unknown_weight_spools} кот. без ваги</div>` : ''}</td>
            <td class="num">${n.shortage_g == null ? '<span class="muted">?</span>' : n.shortage_g ? `<b style="color:var(--bad)">${n.shortage_g.toLocaleString('uk-UA')} г</b>` : '<span class="badge ok">достатньо</span>'}</td></tr>`).join('')}</tbody></table></div>
          <p class="small muted">Оцінка: кількість до друку × вага моделі з даних слайсингу (вся вага в обраному кольорі). Пластик не блокується — це розрахунок потреби.</p>` : '<p class="muted small">Немає кількостей до друку.</p>'}</div>
        <div class="panel"><h3>Замовлення покупців</h3>${d.orders.length ? `<div class="table-wrap"><table class="t"><tbody>${d.orders.map((o) => `<tr><td><a href="/admin/model-quotes?id=${o.request_id}">№${esc(o.request_number)}</a><div class="small muted">${esc(o.contact_name)}</div></td>
            <td class="small">${esc(o.title)} · ${esc(o.color_name)}</td><td class="num">${o.qty}</td><td><span class="badge">${o.channel === 'WHOLESALE' ? 'опт' : 'роздріб'}</span></td>
            <td><span class="badge ${o.status === 'CONFIRMED' ? 'ok' : o.status === 'CANCELLED' ? '' : 'warn'}">${{ CONFIRMED: 'у плані', PENDING: 'очікує', CANCELLED: 'скасовано' }[o.status]}</span></td></tr>`).join('')}</tbody></table></div>
          <p class="small muted">Заявка потрапляє в план, коли ви її приймаєте (статус «Прийнята» і далі). Скасована заявка автоматично виходить з плану.</p>` : '<p class="muted small">Ще немає.</p>'}</div></div>`,
    { fallback: '/admin/drops', label: 'Назад до партій', crumbs: [H, A, ['/admin/drops', 'Актуальне / PRINT DROP'], [null, d.label]] });

    const drawNewColors = () => {
      const box = $('#new-drop-colors', el);
      const model = models.items.find((m) => m.id === +$('#am', el).value);
      box.hidden = !model || $('#af', el).value !== 'manual';
      if (box.hidden) return;
      const family = (code) => (code || '').trim().toUpperCase().split(/[\s+_\/-]/)[0];
      const colors = lib.colors.filter((c) => c.is_active && (!model.model_material || family(c.material_code) === family(model.model_material)));
      box.innerHTML = colors.length ? `<div class="chipsel">${colorChoices(colors)}</div>`
        : `<p class="small muted">У бібліотеці немає активних кольорів${model.model_material ? ' для ' + esc(model.model_material) : ''}.
          <a href="/admin/colors">Відкрити бібліотеку кольорів</a></p>`;
    };
    $('#am', el).addEventListener('change', drawNewColors);
    $('#af', el).addEventListener('change', drawNewColors);
    drawNewColors();

    const drawItem = (iid) => {
      const f = $(`[data-item="${iid}"]`, el);
      $('[data-rows]', f).innerHTML = state[iid].map((r, i) => colorRow(iid, r, i)).join('') || '<tr><td colspan="11" class="muted small">Додайте кольори нижче</td></tr>';
      const have = new Set(state[iid].map((r) => r.color_id));
      const choices = lib.colors.filter((c) => c.is_active && !have.has(c.id));
      $('[data-add]', f).innerHTML = colorChoices(choices) || '<span class="small muted">Немає інших активних кольорів. <a href="/admin/colors">Бібліотека кольорів</a></span>';
      $('[data-addc]', f).disabled = !choices.length;
    };
    const readItem = (iid) => $$(`[data-item="${iid}"] [data-rows] tr[data-i]`, el).forEach((tr) => {
      const r = state[iid][+tr.dataset.i];
      for (const k of ['stock_qty', 'consignment_qty', 'reserve_qty']) r[k] = num0($(`[data-k=${k}]`, tr).value);
      r.surcharge = $('[data-k=surcharge]', tr).value.trim(); r.is_active = $('[data-k=is_active]', tr).checked;
    });
    d.items.forEach((it) => drawItem(it.id));

    const dirty = new Set();
    el.addEventListener('input', (e) => { const f = e.target.closest('form[data-item], #dh'); if (f && !e.target.closest('[data-noguard]')) dirty.add(f.dataset.item || 'head'); });
    el.addEventListener('change', (e) => {
      const f = e.target.closest('form[data-item]');
      if (f && e.target.closest('[data-rows]')) { const iid = +f.dataset.item; readItem(iid); $$('[data-rows] tr[data-i]', f).forEach((tr) => {
        const r = state[iid][+tr.dataset.i]; const p = r.plan || {};
        $('[data-total]', tr).textContent = r.is_active || p.confirmed_retail_qty || p.confirmed_wholesale_qty ? r.stock_qty + r.consignment_qty + r.reserve_qty + (p.confirmed_retail_qty || 0) + (p.confirmed_wholesale_qty || 0) : 0; }); }
    });
    const saveHead = async () => { const f = formObj($('#dh', el)); for (const k of ['order_deadline', 'production_date', 'ready_date', 'description']) if (f[k] === '') f[k] = null;
      await PATCH('/admin/drops/' + d.id, f); dirty.delete('head'); };
    const saveItem = async (iid) => {
      readItem(iid); const f = $(`[data-item="${iid}"]`, el);
      await PATCH('/admin/drop-items/' + iid, { price_retail_uah: f.price_retail_uah.value.trim(), price_wholesale_uah: f.price_wholesale_uah.value.trim(),
        wholesale_min_qty: f.wholesale_min_qty.value ? +f.wholesale_min_qty.value : null, is_active: f.is_active.checked,
        colors: state[iid].map((r) => ({ color_id: r.color_id, stock_qty: r.stock_qty, consignment_qty: r.consignment_qty, reserve_qty: r.reserve_qty,
          surcharge_uah: r.surcharge || null, is_active: r.is_active })), allow_incompatible: true });
      dirty.delete(String(iid));
    };
    const saveAll = async () => { if (dirty.has('head')) await saveHead(); for (const k of [...dirty]) if (k !== 'head') await saveItem(+k); markSaved(); toast('Партію збережено'); };
    guardPage(el, saveAll);
    $('#dh', el).addEventListener('submit', async (e) => { e.preventDefault(); await saveHead(); if (!dirty.size) markSaved(); toast('Збережено'); render(); });
    $$('form[data-item]', el).forEach((f) => f.addEventListener('submit', async (e) => { e.preventDefault(); await saveItem(+f.dataset.item); if (!dirty.size) markSaved(); toast('Модель збережено — план оновлено'); render(); }));
    $('#cover', el).addEventListener('change', async (e) => { const file = e.target.files[0]; if (!file) return; const fd = new FormData(); fd.append('file', file);
      const { url } = await api('POST', '/admin/images', fd); await PATCH('/admin/drops/' + d.id, { cover_url: url }); toast('Обкладинку збережено'); render(); });
    el.onclick = async (e) => {
      const st = e.target.closest('[data-st]');
      if (st) {
        if (dirty.size) return toast('Спершу збережіть зміни', true);
        if (st.dataset.st === 'CANCELLED' && !confirm('Скасувати партію? Нові замовлення не прийматимуться.')) return;
        await PATCH('/admin/drops/' + d.id, { status: st.dataset.st }); toast('Статус змінено'); return render();
      }
      if (e.target.id === 'copy') { const n = await POST(`/admin/drops/${d.id}/copy`, {}); markSaved(); return go('/admin/drops/' + n.id); }
      if (e.target.id === 'addm') {
        const mid = +$('#am', el).value; if (!mid) return toast('Немає моделей для додавання', true);
        const colors_from = $('#af', el).value;
        const color_ids = colors_from === 'manual' ? $$('#new-drop-colors input:checked', el).map((c) => +c.value) : [];
        if (colors_from === 'manual' && !color_ids.length) return toast('Оберіть кольори філаменту', true);
        e.target.disabled = true;
        try {
          if (dirty.size) await saveAll();
          await POST(`/admin/drops/${d.id}/items`, { model_id: mid, colors_from, color_ids });
          toast('Модель додано');
          return render();
        } finally {
          e.target.disabled = false;
        }
      }
      const f = e.target.closest('form[data-item]'); if (!f) return;
      const iid = +f.dataset.item;
      if (e.target.closest('[data-rmc]')) { readItem(iid); state[iid].splice(+e.target.closest('tr').dataset.i, 1); drawItem(iid); dirty.add(String(iid)); f.dispatchEvent(new Event('input', { bubbles: true })); return; }
      if (e.target.closest('[data-addc]')) {
        const ids = $$('[data-add] input:checked', f).map((x) => +x.value); if (!ids.length) return toast('Оберіть кольори', true);
        readItem(iid); ids.forEach((cid) => state[iid].push({ color_id: cid, stock_qty: 0, consignment_qty: 0, reserve_qty: 0, surcharge: '', is_active: true, plan: null }));
        drawItem(iid); dirty.add(String(iid)); f.dispatchEvent(new Event('input', { bubbles: true }));
      }
    };
  }, { role: 'admin' });

  const shopModeNames = { in: 'Надходження', out: 'Витрата' };

  route('/admin/partner-shops', async (_, qs) => {
    const mode = qs.get('mode');
    if (!Object.hasOwn(shopModeNames, mode)) {
      shell(`<h1>Магазини</h1><div class="toolbar">
        <a class="btn primary" href="/admin/partner-shops?mode=in">Надходження</a>
        <a class="btn primary" href="/admin/partner-shops?mode=out">Витрата</a>
      </div>`);
      return;
    }
    const shops = await GET('/admin/partner-shops');
    shell(`<h1>${shopModeNames[mode]}</h1><div class="toolbar">
      ${shops.map((shop) => `<a class="btn" href="/admin/partner-shops/${shop.id}/${mode}">${esc(shop.name)}</a>`).join('')}
    </div>`, { fallback: '/admin/partner-shops', label: 'До надходження й витрати' });
  }, { role: 'admin' });

  route('/admin/partner-shops/:id/:mode', async ({ id, mode }) => {
    if (!Object.hasOwn(shopModeNames, mode)) return go('/admin/partner-shops', true);
    const base = '/admin/partner-shops/' + encodeURIComponent(id);
    const shop = await GET(base);
    const hint = mode === 'in' ? 'Сіра собачка, 5 штук' : 'Сіра собака продана';
    const el = shell(`<h1>${shopModeNames[mode]} · ${esc(shop.name)}</h1>
      <div class="panel">
        <button type="button" id="shop-voice" class="btn primary">🎙 Надиктувати</button>
        <p class="small muted" style="margin-top:10px">Наприклад: «${hint}».</p>
        <form class="toolbar" id="shop-dictate">
          <input name="text" aria-label="Назва товару та кількість" placeholder="Або введіть текст" maxlength="4000" required>
          <button class="btn">Записати</button>
        </form>
        <p id="shop-dictate-status" role="status" aria-live="polite"></p>
        <div id="shop-dictate-options" class="toolbar"></div>
      </div>
      <div class="panel">
        <h3>Залишки магазину</h3>
        <div class="table-wrap"><table class="t"><thead><tr><th>Товар</th><th>Колір / варіант</th><th>Надходження</th><th>Витрата</th><th>Залишок</th></tr></thead>
          <tbody id="shop-balances"></tbody></table></div>
        <a class="btn ghost sm" href="${base}">Керування залишками й доступом</a>
      </div>`, { fallback: '/admin/partner-shops?mode=' + mode, label: 'До вибору магазину' });
    const voice = $('#shop-voice', el);
    const status = $('#shop-dictate-status', el);
    const choices = $('#shop-dictate-options', el);
    const form = $('#shop-dictate', el);
    const balances = $('#shop-balances', el);
    const draw = (rows) => {
      balances.innerHTML = rows.map((p) => `<tr><td>${esc(p.title)}</td><td>${esc(p.variant || '—')}</td><td>${p.received}</td><td>${p.spent}</td><td>${p.quantity} шт.</td></tr>`).join('')
        || '<tr><td colspan="5">Ще немає надходжень.</td></tr>';
    };
    draw(shop.products);
    let recorder;
    let busy = false;
    const setBusy = (value) => {
      busy = value;
      voice.disabled = value;
      $('button', form).disabled = value;
      $$('button', choices).forEach((button) => { button.disabled = value; });
    };
    const showSaved = async (product, delta) => {
      status.textContent = `${product.title}${product.variant ? ' · ' + product.variant : ''}. ${delta > 0 ? '+' : ''}${delta} шт. Залишок: ${product.quantity} шт.`;
      choices.replaceChildren();
      form.reset();
      draw((await GET(base)).products);
    };
    const submit = async (body) => {
      if (busy) return;
      choices.replaceChildren();
      setBusy(true);
      status.textContent = 'Обробляю…';
      try {
        const reply = await POST(base + '/dictate/' + mode, body);
        if (reply.result) {
          await showSaved(reply.result, reply.delta);
        } else {
          const action = mode === 'out' ? 'Списати' : 'Додати';
          status.textContent = `${action} ${Math.abs(reply.delta)} шт. Який саме товар?`;
          for (const product of reply.candidates) {
            const button = document.createElement('button');
            button.className = 'btn';
            button.textContent = [product.title, product.variant, product.sku].filter(Boolean).join(' · ');
            button.addEventListener('click', async () => {
              if (busy) return;
              setBusy(true);
              try {
                const field = reply.kind === 'product' ? 'product_id' : 'stock_id';
                const result = await POST(base + '/movements', { [field]: product.id, delta: reply.delta });
                await showSaved(result, reply.delta);
              } catch (err) {
                status.textContent = err.message;
              } finally {
                setBusy(false);
              }
            });
            choices.append(button);
          }
        }
      } catch (err) {
        status.textContent = err.message;
      } finally {
        setBusy(false);
      }
    };
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      submit(new FormData(form));
    });
    voice.addEventListener('click', async () => {
      if (recorder?.state === 'recording') {
        recorder.stop();
        return;
      }
      if (busy) return;
      if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) {
        status.textContent = 'Мікрофон недоступний. Можна ввести текст.';
        return;
      }
      setBusy(true);
      let stream;
      try {
        stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        recorder = new MediaRecorder(stream);
        const chunks = [];
        const timer = setTimeout(() => { if (recorder.state === 'recording') recorder.stop(); }, 120000);
        recorder.ondataavailable = (event) => { if (event.data.size) chunks.push(event.data); };
        recorder.onstop = () => {
          clearTimeout(timer);
          stream.getTracks().forEach((track) => track.stop());
          voice.textContent = '🎙 Надиктувати';
          if (!el.isConnected) return;
          const body = new FormData();
          body.append('audio', new Blob(chunks, { type: recorder.mimeType }), 'voice');
          submit(body);
        };
        recorder.onerror = () => {
          clearTimeout(timer);
          stream.getTracks().forEach((track) => track.stop());
          voice.textContent = '🎙 Надиктувати';
          status.textContent = 'Не вдалося записати звук.';
        };
        recorder.start();
        voice.textContent = 'Завершити запис';
        status.textContent = 'Записую…';
      } catch {
        stream?.getTracks().forEach((track) => track.stop());
        status.textContent = 'Не вдалося відкрити мікрофон. Можна ввести текст.';
      } finally {
        setBusy(false);
      }
    });
  }, { role: 'admin' });

  route('/admin/partner-shops/:id', async ({ id }) => {
    const base = '/admin/partner-shops/' + encodeURIComponent(id);
    const [shop, products] = await Promise.all([GET(base), GET('/admin/products')]);
    const el = shell(`<h1>${esc(shop.name)}</h1>
      <form class="panel" id="partner-receipt">
        <h3>Надходження або початковий залишок</h3>
        <div class="grid3">
          <label class="field">Товар<select name="product_id" required><option value="">Оберіть товар</option>${opt(products.map((p) => [p.id, p.title + ' · ' + p.sku]))}</select></label>
          <label class="field">Колір або варіант<input name="variant" maxlength="80" placeholder="Наприклад, сірий"></label>
          <label class="field">Кількість, шт.<input name="quantity" type="number" min="1" max="100000" required></label>
        </div>
        <button class="btn primary">Додати до залишку магазину</button>
      </form>
      <div class="panel"><h3>Залишки</h3>
        <div class="table-wrap"><table class="t"><thead><tr><th>Товар</th><th>Колір / варіант</th><th>Залишок</th><th>Рух, шт.</th></tr></thead>
          <tbody>${shop.products.map((p) => `<tr><td>${esc(p.title)}<div class="small muted">${esc(p.sku)}</div></td><td>${esc(p.variant || '—')}</td>
            <td>${p.quantity} шт.</td><td><form data-stock="${p.id}" class="toolbar" style="margin:0">
              <input aria-label="Зміна залишку" name="delta" type="number" min="-100000" max="100000" required placeholder="+5 або −1">
              <button class="btn sm">Записати</button></form></td></tr>`).join('') || '<tr><td colspan="4">Ще немає надходжень.</td></tr>'}</tbody></table></div>
      </div>
      <div class="panel"><h3>Доступ продавців у Telegram</h3>
        <form class="toolbar" id="partner-member"><input name="telegram_user_id" aria-label="Telegram ID продавця" inputmode="numeric" pattern="[0-9]{1,16}" required placeholder="Telegram ID з /whoami">
          <button class="btn primary">Додати продавця</button></form>
        ${shop.members.map((member) => `<div class="toolbar"><code>${member}</code><button class="btn sm danger" data-revoke="${member}">Відкликати доступ</button></div>`).join('')}
      </div>
      <div class="panel"><h3>Останні рухи</h3>
        <div class="table-wrap"><table class="t"><thead><tr><th>Дата</th><th>Товар</th><th>Зміна</th><th>Після руху</th><th>Хто</th></tr></thead>
          <tbody>${shop.movements.map((m) => `<tr><td>${fmtDate(m.created_at)}</td><td>${esc(m.title)} ${esc(m.variant)}</td>
            <td>${m.delta > 0 ? '+' : ''}${m.delta}</td><td>${m.balance}</td><td>${m.telegram_user_id ? 'Telegram ' + m.telegram_user_id : 'Адмінпанель'}</td></tr>`).join('')
            || '<tr><td colspan="5">Рухів поки немає.</td></tr>'}</tbody></table></div>
      </div>`, { fallback: '/admin/partner-shops', label: 'До магазинів', crumbs: [H, A, ['/admin/partner-shops', 'Партнерські магазини'], [null, shop.name]] });

    el.addEventListener('submit', async (event) => {
      const form = event.target;
      if (!form.matches('#partner-receipt, #partner-member, [data-stock]')) return;
      event.preventDefault();
      const fields = formObj(form);
      const button = $('button', form);
      button.disabled = true;
      try {
        if (form.id === 'partner-member') {
          await POST(base + '/members', { telegram_user_id: Number(fields.telegram_user_id) });
        } else if (form.id === 'partner-receipt') {
          await POST(base + '/movements', { product_id: Number(fields.product_id), variant: fields.variant, delta: Number(fields.quantity) });
        } else {
          await POST(base + '/movements', { stock_id: Number(form.dataset.stock), delta: Number(fields.delta) });
        }
        toast('Збережено');
        render();
      } finally {
        button.disabled = false;
      }
    });
    el.addEventListener('click', async (event) => {
      const button = event.target.closest('[data-revoke]');
      if (!button || !confirm('Відкликати доступ цього продавця до магазину?')) return;
      await POST(base + '/members', { telegram_user_id: Number(button.dataset.revoke), active: false });
      render();
    });
  }, { role: 'admin' });

  // ═════════ audit & telegram ═════════
  route('/admin/audit', async () => {
    const [log, tg] = await Promise.all([GET('/admin/audit'), GET('/admin/notifications')]);
    shell(`<h1>Аудит і Telegram</h1>
      <div class="panel"><h3>Журнал Telegram</h3>${tg.length ? `<div class="table-wrap"><table class="t"><tbody>${tg.map((n) => `<tr><td>${fmtDate(n.created_at)}</td><td>${n.request_id ? `<a href="/admin/model-quotes?id=${n.request_id}">заявка #${n.request_id}</a>` : ''}</td>
        <td><span class="badge ${n.status === 'SENT' ? 'ok' : n.status === 'FAILED' ? 'bad' : 'warn'}">${esc(n.status)}</span></td><td class="small">${esc(n.error || '')}<details><summary>Текст</summary><pre style="white-space:pre-wrap;font-size:12px">${esc(n.payload?.text || '')}</pre></details></td></tr>`).join('')}</tbody></table></div>` : '<p class="muted">Порожньо</p>'}</div>
      <div class="panel"><h3>Аудит дій</h3><div class="table-wrap"><table class="t"><thead><tr><th>Час</th><th>Хто</th><th>Джерело</th><th>Дія</th><th>Об'єкт</th><th>Деталі</th></tr></thead><tbody>
        ${log.map((a) => `<tr><td class="small">${fmtDate(a.created_at)}</td><td>${esc(a.user_name || a.user_id || '—')}</td><td>${esc(a.source)}</td><td><code>${esc(a.action)}</code></td><td class="small">${esc(a.entity || '')} ${esc(a.entity_id || '')}</td>
          <td class="small" style="max-width:360px;overflow-wrap:anywhere">${esc(JSON.stringify(a.details))}</td></tr>`).join('')}</tbody></table></div></div>`);
  }, { role: 'admin' });

  // ═════════ Telegram AI Admin ═════════
  route('/admin/telegram-ai', async () => {
    const d = await GET('/admin/telegram-ai');
    const yes = (v, ok = 'задано', no = 'не задано') => `<span class="badge ${v ? 'ok' : 'warn'}">${v ? ok : no}</span>`;
    const ACT = { PENDING: ['warn', 'очікує підтвердження'], RUNNING: ['warn', 'виконується'], DONE: ['ok', 'виконано'], FAILED: ['bad', 'не вдалося'],
      CANCELLED: ['', 'скасовано'], EXPIRED: ['', 'прострочено'] };
    shell(`<h1>Telegram AI Admin</h1>
      <p class="muted">Керування магазином з особистого чату з ботом: текст, фото, альбоми, посилання на моделі. Бот викликає ті самі серверні функції, що й ця адмінпанель,
        тож зміни одразу видно на сайті. Кожна зміна виконується лише після кнопки «✅ Підтвердити» в Telegram.</p>
      <div class="panel"><h3>Налаштування</h3><div class="table-wrap"><table class="t"><tbody>
        <tr><td>Токен бота (TELEGRAM_BOT_TOKEN)</td><td>${yes(d.bot_token_set)}</td></tr>
        <tr><td>Telegram ID власника (TELEGRAM_OWNER_IDS)</td><td>${d.owners.length ? d.owners.map((o) => `<code>${esc(o.telegram_user_id)}</code> ${o.linked_email
          ? `→ ${esc(o.linked_email)}` : '<span class="badge warn">не прив’язано</span>'}`).join('<br>') : yes(false)}</td></tr>
        <tr><td>AI-помічник</td><td>${yes(d.ai_ready, esc(d.ai_status), esc(d.ai_status))}</td></tr>
        <tr><td>Група для заявок (TELEGRAM_CHAT_ID)</td><td>${yes(d.group_chat_set)}</td></tr>
        <tr><td>Секрет webhook (TELEGRAM_WEBHOOK_SECRET)</td><td>${yes(d.webhook_secret_set, 'задано', 'не задано — потрібен лише для webhook')}</td></tr>
        <tr><td>Спроби доступу від чужих акаунтів</td><td>${d.denied_attempts}</td></tr></tbody></table></div>
        ${d.bot_token_set && d.owners.some((o) => o.linked_email) ? '' : `<div class="notice warn" style="margin-top:12px"><b>Як підключити</b><ol style="margin:6px 0 0 18px">
          <li>Створіть бота в @BotFather і впишіть токен у <code>.env</code>: <code>TELEGRAM_BOT_TOKEN=…</code></li>
          <li>Запустіть <code>python -m app.manage telegram-poll</code>, напишіть боту <code>/whoami</code> — він покаже ваш Telegram ID.</li>
          <li>Додайте ID у <code>.env</code>: <code>TELEGRAM_OWNER_IDS=…</code> і прив'яжіть до свого акаунта:
            <code>python -m app.manage link-telegram --email ваш@email --tg-id …</code>, потім перезапустіть сервер / бота.</li>
          <li>Для розуміння звичайного тексту й фото: <code>OPENROUTER_API_KEY=…</code> для безкоштовного маршруту OpenRouter або <code>ANTHROPIC_API_KEY=…</code> для Claude.</li></ol></div>`}</div>
      <div class="panel"><h3>Журнал дій бота</h3>${d.actions.length ? `<div class="table-wrap"><table class="t"><thead><tr><th>№</th><th>Час</th><th>Дія</th><th>Статус</th><th>Результат</th></tr></thead><tbody>
        ${d.actions.map((a) => `<tr><td>${a.id}</td><td class="small">${fmtDate(a.created_at)}</td><td class="small"><pre style="white-space:pre-wrap;margin:0;font:inherit">${esc(a.summary)}</pre></td>
          <td><span class="badge ${(ACT[a.status] || [''])[0]}">${esc((ACT[a.status] || [a.status, a.status])[1])}</span></td><td class="small" style="max-width:320px;overflow-wrap:anywhere">${esc(a.result || a.error || '')}</td></tr>`).join('')}
        </tbody></table></div>` : '<p class="muted">Бот ще нічого не виконував.</p>'}</div>
      <div class="panel"><h3>Що вміє бот (${d.tools.length})</h3><div class="table-wrap"><table class="t"><tbody>
        ${d.tools.map((t) => `<tr><td><code>${esc(t.name)}</code></td><td class="small">${esc(t.description)}</td><td>${t.write ? '<span class="badge warn">з підтвердженням</span>' : '<span class="badge">читання</span>'}</td></tr>`).join('')}
        </tbody></table></div>
        <p class="small muted">Ще не вміє: голосові повідомлення, Excel і документи, партнерські магазини (передачі, продажі, повернення, оплати), фінансові звіти.</p></div>`);
  }, { role: 'admin' });

  // ═════════ supplier cabinet ═════════
  route('/supplier', async (_, qs) => {
    if (qs.get('id')) return supplierDetail(+qs.get('id'));
    const list = await GET('/supplier/requests');
    app().innerHTML = `${backNav({ fallback: '/', label: 'Назад до магазину', crumbs: [H, [null, 'Кабінет постачальника']] })}<h1>Кабінет постачальника</h1>
      <p class="muted">Призначені вам заявки: моделі, характеристики, терміни. Вносьте собівартість виробництва та статус — роздрібні ціни встановлює власник.</p>
      ${list.length ? `<div class="table-wrap"><table class="t"><thead><tr><th>№</th><th>Дата</th><th>Статус</th><th>Позицій</th><th>Термін</th></tr></thead><tbody>
        ${list.map((r) => `<tr class="clickable" data-id="${r.id}"><td><b>${esc(r.number)}</b></td><td>${fmtDate(r.created_at)}</td><td>${statusBadge(r.status, r.status_label)}</td><td>${r.items.length}</td><td>${esc(r.desired_date || '—')}</td></tr>`).join('')}</tbody></table></div>`
        : '<div class="empty"><b>📭</b>Немає призначених заявок</div>'}`;
    app().onclick = (e) => { const tr = e.target.closest('tr[data-id]'); if (tr) go('/supplier?id=' + tr.dataset.id); };
  }, { role: 'supplier' });

  async function supplierDetail(id) {
    const r = await GET('/supplier/requests/' + id);
    app().innerHTML = `${backNav({ fallback: '/supplier', label: 'Назад до кабінету постачальника', crumbs: [H, ['/supplier', 'Кабінет постачальника'], [null, `Заявка №${r.number}`]] })}
      <div class="section-title"><h1>Заявка №${esc(r.number)} ${statusBadge(r.status, r.status_label)}</h1><span class="small muted">${r.purpose === 'RESALE' ? 'для продажу' : 'особисте'} · термін: ${esc(r.desired_date || '—')}</span></div>
      ${r.comment ? `<div class="notice">💬 ${esc(r.comment)}</div>` : ''}
      <div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:14px">${[['PRICING', 'Беру на прорахунок'], ['NEEDS_CLARIFICATION', 'Потрібне уточнення'], ['IN_PRODUCTION', 'У виробництві'], ['READY', 'Готово']].map(([s, l]) => `<button class="btn sm" data-st="${s}" ${r.status === s ? 'disabled' : ''}>${l}</button>`).join('')}</div>
      ${r.items.map((i) => `<div class="panel" data-item="${i.id}"><div class="grid2" style="gap:16px">
        <div>${i.image_url ? `<img src="${esc(safeUrl(i.image_url))}" alt="" style="max-height:180px;border-radius:12px;margin-bottom:8px" referrerpolicy="no-referrer">` : ''}
          <h3>${i.position}. ${esc(i.title)} × ${i.qty}</h3><div class="badges">${'<span class="badge">' + TYPE[i.item_type] + '</span>'}${licBadge(i.license_status)}</div>
          <p class="small" style="margin-top:6px">${itemOpts(i)}</p>${i.comment ? `<p class="small">💬 ${esc(i.comment)}</p>` : ''}
          ${i.source_url ? `<a class="btn sm" href="${esc(safeUrl(i.source_url))}" target="_blank" rel="noopener noreferrer">Оригінал моделі ↗</a>` : ''}
          ${i.files?.length ? `<div class="small" style="margin-top:6px">Файли: ${i.files.map((f) => `<a href="/api/v1/uploads/${f.id}/download" download>${esc(f.original_name)}</a>`).join(', ')}</div>` : ''}</div>
        <form data-q><div class="grid2">
          <div class="field"><label>Собівартість за од., грн</label><input name="unit_cost_uah" value="${toUah(i.supplier_cost_kop)}"></div>
          <div class="field"><label>Матеріал, г / од.</label><input name="material_g"></div>
          <div class="field"><label>Час друку, год / од.</label><input name="print_time_hours"></div>
          <div class="field"><label>Можливий термін, днів</label><input name="lead_days" type="number" min="0"></div>
          <div class="field"><label>Виробничий статус</label><input name="production_status" placeholder="напр. друкується стіл 2/5"></div></div>
          <div class="field"><label>Технічний коментар</label><textarea name="comment"></textarea></div><button class="btn primary sm">Надіслати оцінку</button></form></div></div>`).join('')}
      ${r.my_quotes.length ? `<div class="panel"><h3>Мої оцінки</h3>${r.my_quotes.map((q) => `<div class="small">${fmtDate(q.created_at)} · поз. ${r.items.find((i) => i.id === q.item_id)?.position}: ${uah(q.unit_cost_kop)}${q.lead_days != null ? ` · ${q.lead_days} дн.` : ''}${q.comment ? ' · ' + esc(q.comment) : ''}</div>`).join('')}</div>` : ''}`;
    app().onclick = async (e) => { const b = e.target.closest('[data-st]'); if (b) { await POST(`/supplier/requests/${id}/status`, { status: b.dataset.st }); toast('Статус оновлено'); render(); } };
    $$('[data-q]').forEach((f) => f.addEventListener('submit', async (e) => {
      e.preventDefault(); const o = formObj(f); for (const k of Object.keys(o)) if (o[k] === '') o[k] = null;
      await POST('/supplier/quotes', { ...o, request_id: id, item_id: +f.closest('[data-item]').dataset.item, lead_days: o.lead_days ? +o.lead_days : null });
      toast('Оцінку надіслано власнику'); render();
    }));
  }
})();
