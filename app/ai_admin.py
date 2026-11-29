"""Telegram AI Admin (TASK 8–9): the owner manages the shop from a private Telegram chat.

How it works
- Access: the sender's Telegram ID must be in TELEGRAM_OWNER_IDS **and** linked to an admin account
  (`python -m app.manage link-telegram --email … --tg-id …`). Checked on every message and again on every confirmation.
- Tools: every operation below calls the same service functions as the web admin (catalog, materials, drops, requests_service,
  tools, providers) with source='telegram'. There is no second copy of the business rules and no separate database,
  so a change made here is immediately visible on the site and in the admin panel, and vice versa (TASK 9).
- Writes are never executed straight from the model's output. A write tool validates its arguments, builds a preview from
  the real database state and stores a PENDING row in `ai_actions`; it runs only when the owner presses «✅ Підтвердити»
  (same Telegram user, within ACTION_TTL_MIN, exactly once).
- Language model (OpenRouter or Claude, optional): turns free text / photos into tool calls. Without a provider key the bot still works
  with commands (/drops, /requests, /colors …) and model links, and says plainly that AI is not connected.
"""
from __future__ import annotations

import base64
import json
import re
import secrets
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

from . import catalog, config, db, drops, materials, providers, requests_service as rs, tools
from .money import fmt_uah, uah_to_kop

ACTION_TTL_MIN = 30
HISTORY_TURNS = 10
MEDIA_TTL_MIN = 15
MAX_LLM_STEPS = 8
STATUS_UA = {"PENDING": "очікує підтвердження", "RUNNING": "виконується", "DONE": "виконано", "FAILED": "не вдалося",
             "CANCELLED": "скасовано", "EXPIRED": "прострочено"}
CLIENT_FACTORY = None  # tests inject a fake Anthropic client here


class AIError(ValueError):
    pass


# ═════════════ access ═════════════
def owner_for(tg_user_id) -> dict | None:
    """Admin account linked to this Telegram ID, only if the ID is also whitelisted in TELEGRAM_OWNER_IDS."""
    try:
        tid = int(tg_user_id)
    except (TypeError, ValueError):
        return None
    if tid not in config.TELEGRAM_OWNER_IDS:
        return None
    return db.row(db.q1("SELECT * FROM users WHERE role='admin' AND telegram_user_id=?", (tid,)))


# ═════════════ helpers ═════════════
def _kop(v, name: str) -> int | None:
    if v is None or v == "":
        return None
    try:
        k = uah_to_kop(str(v).replace(",", ".").replace(" ", ""))
    except ValueError as exc:
        raise AIError(f"{name}: некоректна сума «{v}»") from exc
    if k <= 0:
        raise AIError(f"{name} має бути більшою за 0")
    return k


def _int(v, name: str, lo: int | None = None) -> int | None:
    if v is None or v == "":
        return None
    try:
        n = int(v)
    except (TypeError, ValueError) as exc:
        raise AIError(f"{name}: потрібне ціле число") from exc
    if lo is not None and n < lo:
        raise AIError(f"{name}: не менше {lo}")
    return n


def _uah(k) -> str:
    return fmt_uah(k) if k is not None else "—"


def _words(q: str) -> list[str]:
    return [w for w in re.split(r"[\s,.;:!?«»\"'()]+", (q or "").casefold()) if w]


def _search(items: list[dict], query: str, text) -> list[dict]:
    """Case-insensitive word match in Python (SQLite LOWER() doesn't fold Cyrillic); falls back to word stems
    so «драконів» finds «Дракон»."""
    words = _words(query)
    if not words:
        return items
    hay = [(it, " ".join(str(x or "") for x in text(it)).casefold()) for it in items]
    hits = [it for it, h in hay if all(w in h for w in words)]
    if not hits:
        stems = [w[:max(3, len(w) - 3)] for w in words]
        hits = [it for it, h in hay if all(s in h for s in stems)]
    return hits


def _model(mid) -> dict:
    m = db.row(db.q1("SELECT id, title, material, provider_id, external_id, is_published FROM external_models WHERE id=?", (_int(mid, "model_id"),)))
    if not m:
        raise AIError(f"Модель #{mid} не знайдено")
    return m


def _color(cid) -> dict:
    c = db.row(db.q1("SELECT * FROM colors WHERE id=?", (_int(cid, "color_id"),)))
    if not c:
        raise AIError(f"Колір #{cid} не знайдено в бібліотеці")
    return c


def _product(pid) -> dict:
    p = db.row(db.q1("SELECT * FROM products WHERE id=? AND deleted_at IS NULL", (_int(pid, "product_id"),)))
    if not p:
        raise AIError(f"Товар #{pid} не знайдено")
    return p


def current_drop() -> dict | None:
    """«Актуальна партія»: the latest drop accepting orders, otherwise the latest draft / closed one."""
    for sts in (("PUBLISHED",), ("DRAFT", "CLOSED", "IN_PRODUCTION")):
        r = db.q1(f"SELECT * FROM drops WHERE status IN ({','.join('?' * len(sts))}) ORDER BY number DESC LIMIT 1", sts)
        if r:
            return db.row(r)
    return None


def _drop(number) -> dict:
    if number in (None, "", 0):
        d = current_drop()
        if not d:
            raise AIError("Немає актуальної партії. Створіть партію або вкажіть її номер.")
        return d
    d = db.row(db.q1("SELECT * FROM drops WHERE number=?", (_int(number, "drop_number"),)))
    if not d:
        raise AIError(f"Партію №{number} не знайдено")
    return d


def _drop_item(d: dict, model_id) -> dict:
    m = _model(model_id)
    it = db.row(db.q1("SELECT * FROM drop_items WHERE drop_id=? AND model_id=?", (d["id"], m["id"])))
    if not it:
        raise AIError(f"Моделі «{m['title']}» немає в {drops.label(d)}. Спершу додайте її в партію.")
    it["title"] = m["title"]
    return it


def _request(number) -> dict:
    try:
        return rs.by_number_or_id(str(number))
    except rs.RequestError as exc:
        raise AIError(str(exc)) from exc


# ═════════════ tool registry ═════════════
TOOLS: dict[str, dict] = {}
S, I, N, B = {"type": "string"}, {"type": "integer"}, {"type": "number"}, {"type": "boolean"}
IDS = {"type": "array", "items": I}
TIERS = {"type": "array", "items": {"type": "object", "properties": {"min_qty": I, "price_uah": N}, "required": ["min_qty", "price_uah"]}}


def tool(name: str, description: str, props: dict | None = None, required: tuple = (), write: bool = False):
    def deco(fn):
        TOOLS[name] = {"name": name, "description": description, "props": props or {}, "required": list(required), "write": write, "fn": fn}
        return fn
    return deco


def tool_specs() -> list[dict]:
    """Deterministic order → stable prompt-cache prefix."""
    return [{"name": t["name"], "description": t["description"] + (" ЗАПИС: лише готує дію, власник підтверджує кнопкою." if t["write"] else ""),
             "input_schema": {"type": "object", "properties": t["props"], "required": t["required"]}} for t in TOOLS.values()]


# ───────────── read tools (run immediately) ─────────────
@tool("find_models", "Знайти 3D-моделі за назвою (слово в називному відмінку, напр. «дракон»). Повертає id, назву, матеріал і палітру.",
      {"query": S})
def _find_models(user, a):
    rows = db.rows(db.q("SELECT id, title, material, provider_id, external_id, is_published FROM external_models ORDER BY id"))
    out = []
    for m in _search(rows, a.get("query", ""), lambda r: (r["title"], r["external_id"]))[:15]:
        m["palette"] = [{"color_id": e["color_id"], "name": e["name"], "material": e["material_code"], "active": bool(e["is_active"]),
                         "surcharge_uah": (e["effective_surcharge_kop"] or 0) / 100} for e in materials.palette(m["id"])]
        out.append(m)
    return {"models": out, "total_found": len(out)}


@tool("find_colors", "Знайти кольори в центральній бібліотеці (назва, виробник або матеріал). Порожній запит — усі кольори.", {"query": S})
def _find_colors(user, a):
    out = []
    for c in _search(materials.library(), a.get("query", ""), lambda c: (c["name"], c["manufacturer"], c["material_code"], c["effect_label"]))[:30]:
        out.append({"color_id": c["id"], "name": c["name"], "material": c["material_code"], "manufacturer": c["manufacturer"], "hex": c["hex"],
                    "effect": c["effect"], "active": bool(c["is_active"]), "surcharge_uah": (c["surcharge_kop"] or 0) / 100,
                    "spools": c["stock"]["spools"], "remaining_g": c["stock"]["remaining_g"],
                    "unknown_weight_spools": c["stock"]["unknown_weight_spools"], "available": c["available"],
                    "unavailable_reason": c["unavailable_reason"] or None, "models_count": c["models_count"]})
    return {"colors": out}


@tool("find_products", "Пошук готового товару за приблизною назвою, описом, кольором або артикулом. "
      "Передавай ключові слова без «знайди», «продала» тощо. Порожній запит — останні товари.",
      {"query": S})
def _find_products(user, a):
    rows = db.rows(db.q("""SELECT id, sku, title, description, category_slug, price_kop, stock, is_active
                         FROM products WHERE deleted_at IS NULL ORDER BY id DESC"""))
    query = (a.get("query") or "").strip()
    words = _words(query)
    if re.fullmatch(r"PO-\d+", query, flags=re.IGNORECASE):
        hits = [p for p in rows if p["sku"].casefold() == query.casefold()]
    elif words:
        scored = []
        for p in rows:
            titles = re.findall(r"\w+", p["title"].casefold())
            description = re.findall(r"\w+", (p["description"] or "").casefold())
            points = []
            for word in words:
                stem = word[:max(3, len(word) - 3)]
                if word in titles:
                    points.append(4)
                elif len(word) >= 4 and any(t.startswith(stem) for t in titles):
                    points.append(3)
                elif word in description or (len(word) >= 4 and any(t.startswith(stem) for t in description)):
                    points.append(1)
            if points:
                scored.append(((len(points), sum(points)), p))
        scored.sort(key=lambda hit: hit[0], reverse=True)
        hits = [{**p, "matched_words": score[0], "query_words": len(words)} for score, p in scored[:20]]
    else:
        hits = rows
    return {"products": [{"product_id": p["id"], "sku": p["sku"], "title": p["title"], "category": p["category_slug"], "retail_uah": (p["price_kop"] or 0) / 100 or None,
                          "stock": p["stock"], "published": bool(p["is_active"]),
                          **{k: p[k] for k in ("matched_words", "query_words") if k in p}} for p in hits[:20]]}


@tool("list_categories", "Категорії каталогу (slug і назва).")
def _list_categories(user, a):
    return {"categories": db.rows(db.q("SELECT slug, name FROM categories ORDER BY sort, name"))}


@tool("list_drops", "Список виробничих партій (PRINT DROP) з планом друку.")
def _list_drops(user, a):
    cur = current_drop()
    return {"current_drop_number": cur["number"] if cur else None,
            "drops": [{"number": d["number"], "label": d["label"], "title": d["title"], "status": d["status_label"],
                       "order_deadline": d["order_deadline"], "models": d["items_count"], "total_print_qty": d["totals"]["total_print_qty"],
                       "pending_qty": d["totals"]["pending_qty"]} for d in drops.list_admin()]}


@tool("get_drop", "Склад партії: моделі, кольори, кількості плану (склад, реалізація, підтверджений опт і роздріб, резерв), потреба в пластику. "
      "Без номера — актуальна партія.", {"drop_number": I})
def _get_drop(user, a):
    v = drops.admin_view(_drop(a.get("drop_number"))["id"])
    return {"number": v["number"], "label": v["label"], "title": v["title"], "status": v["status_label"], "accepting": v["accepting"],
            "order_deadline": v["order_deadline"], "ready_date": v["ready_date"], "totals": v["totals"],
            "items": [{"model_id": it["model_id"], "title": it["title"], "retail_uah": (it["price_retail_kop"] or 0) / 100 or None,
                       "wholesale_uah": (it["price_wholesale_kop"] or 0) / 100 or None, "wholesale_min_qty": it["wholesale_min_qty"],
                       "colors": [{k: c[k] for k in ("color_id", "name", "stock_qty", "consignment_qty", "confirmed_wholesale_qty",
                                                     "confirmed_retail_qty", "reserve_qty", "total_print_qty", "pending_qty")} for c in it["colors"]]}
                      for it in v["items"]],
            "material_need": [{"color": n["name"], "need_g": n["need_g"], "remaining_g": n["stock"]["remaining_g"], "shortage_g": n["shortage_g"],
                               "models_without_weight": n["unknown_models"]} for n in v["material_need"]]}


@tool("list_requests", "Заявки клієнтів. Без статусу — ті, що чекають дій власника (нові, на прорахунку, уточнення).", {"status": S})
def _list_requests(user, a):
    st = (a.get("status") or "").upper()
    if st:
        if st not in rs.STATUSES:
            raise AIError("Невідомий статус. Можливі: " + ", ".join(rs.STATUSES))
        rows = db.rows(db.q("SELECT id, number, status, known_total_kop, unpriced_count, created_at FROM quote_requests WHERE status=? ORDER BY id DESC LIMIT 30", (st,)))
    else:
        rows = tools.pending_pricing_requests()[-30:]
    return {"requests": [{"number": r["number"], "status": rs.STATUSES.get(r["status"], r["status"]), "known_total_uah": (r["known_total_kop"] or 0) / 100,
                          "unpriced_items": r["unpriced_count"], "created_at": r["created_at"]} for r in rows]}


@tool("get_request", "Деталі заявки за номером: позиції, кількості, ціни, статус.", {"request_number": S}, ("request_number",))
def _get_request(user, a):
    r = _request(a["request_number"])
    return {"number": r["number"], "status": r["status_label"] if "status_label" in r else rs.STATUSES[r["status"]],
            "cooperation": rs.COOPERATION.get(r["cooperation_type"]), "contact_name": r.get("contact_name"),
            "allowed_next_status": sorted(rs.TRANSITIONS.get(r["status"], ())),
            "items": [{"position": i["position"], "title": i["title"], "qty": i["qty"], "color": (i.get("options") or {}).get("color"),
                       "preliminary_unit_uah": (i["preliminary_unit_kop"] / 100) if i["preliminary_unit_kop"] is not None else None,
                       "confirmed_unit_uah": (i["confirmed_unit_kop"] / 100) if i.get("confirmed_unit_kop") is not None else None}
                      for i in r["items"]]}


@tool("top_liked_models", "Моделі, які найчастіше додають в обране.", {"limit": I})
def _top_liked(user, a):
    return {"models": tools.top_liked_models(_int(a.get("limit"), "limit", 1) or 10)}


# ───────────── write tools (prepare → owner confirms → run) ─────────────
# Each takes (user, args, run). run=False: validate against the real data and return the preview text. run=True: perform it.
@tool("create_product", "Створити готовий товар каталогу. Фото — лише URL з прикріплених власником фото. Невідомі поля не заповнюй.",
      {"title": S, "category_slug": S, "description": S, "retail_price_uah": N, "wholesale_price_uah": N, "wholesale_min_qty": I,
       "consignment_price_uah": N, "stock_qty": I, "publish": B, "images": {"type": "array", "items": S}}, ("title",), write=True)
def _create_product(user, a, run):
    title = (a.get("title") or "").strip()
    if not title:
        raise AIError("Потрібна назва товару")
    cat = a.get("category_slug") or "other"
    catrow = db.q1("SELECT name FROM categories WHERE slug=?", (cat,))
    if not catrow:
        raise AIError(f"Невідома категорія «{cat}» — подивіться list_categories")
    retail, whole, cons = _kop(a.get("retail_price_uah"), "Роздрібна ціна"), _kop(a.get("wholesale_price_uah"), "Оптова ціна"), \
        _kop(a.get("consignment_price_uah"), "Ціна під реалізацію")
    wmin = _int(a.get("wholesale_min_qty"), "Опт від", 2)
    if (whole is None) != (wmin is None):
        raise AIError("Для оптової ціни потрібні і ціна, і мінімальна кількість («опт від N шт.»)")
    qty = _int(a.get("stock_qty"), "Кількість", 0) or 0
    try:
        images = catalog.validate_images(a.get("images") or [])
    except catalog.CatalogError as exc:
        raise AIError(str(exc)) from exc
    publish = bool(a.get("publish"))
    if not run:
        return "\n".join([f"🆕 Створити товар «{title}»", f"Категорія: {catrow['name']}",
                          f"Роздріб: {_uah(retail) if retail else 'ціна за запитом'}",
                          f"Опт: від {wmin} шт. — {_uah(whole)}" if whole else "Опт: не задано",
                          f"Реалізація: {_uah(cons)}" if cons else "Реалізація: не задано",
                          f"Залишок: {qty} шт." + (" (надходження на склад)" if qty else ""), f"Фото: {len(images)}",
                          "Публікація: одразу на сайті" if publish else "Публікація: чернетка (не видно покупцям)"])
    with db.tx():
        pid = catalog.create_product(user["id"], title=title, category_slug=cat, description=a.get("description"), price_kop=retail,
                                     images=images, is_active=publish, source="telegram")
        if cons or whole:
            catalog.set_product_trade_prices(pid, user["id"], consignment_kop=cons,
                                             wholesale=[{"min_qty": wmin, "unit_price_kop": whole}] if whole else None, source="telegram")
        if qty:
            catalog.adjust_stock(pid, user["id"], delta=qty, reason="RECEIPT", note="Telegram AI Admin", source="telegram")
    sku = _product(pid)["sku"]
    return f"Товар #{pid} «{title}» створено. Артикул: {sku}. Адмінка: {config.PUBLIC_BASE_URL}/admin/products/{pid}"


@tool("update_product", "Змінити товар: назву, опис, категорію, роздрібну ціну, публікацію.",
      {"product_id": I, "title": S, "description": S, "category_slug": S, "retail_price_uah": N, "publish": B}, ("product_id",), write=True)
def _update_product(user, a, run):
    p = _product(a["product_id"])
    f, lines = {}, []
    if a.get("title"):
        f["title"] = a["title"].strip(); lines.append(f"Назва: «{p['title']}» → «{f['title']}»")
    if a.get("description") is not None:
        f["description"] = a["description"]; lines.append("Опис: оновити")
    if a.get("category_slug"):
        if not db.q1("SELECT 1 FROM categories WHERE slug=?", (a["category_slug"],)):
            raise AIError("Невідома категорія")
        f["category_slug"] = a["category_slug"]; lines.append(f"Категорія: {p['category_slug']} → {a['category_slug']}")
    if a.get("retail_price_uah") is not None:
        f["price_kop"] = _kop(a["retail_price_uah"], "Роздрібна ціна"); lines.append(f"Роздріб: {_uah(p['price_kop'])} → {_uah(f['price_kop'])}")
    if a.get("publish") is not None:
        f["is_active"] = bool(a["publish"]); lines.append("Публікація: " + ("показати на сайті" if f["is_active"] else "сховати з сайту"))
    if not f:
        raise AIError("Немає що змінювати")
    if not run:
        return f"✏️ Товар {p['sku']} «{p['title']}»\n" + "\n".join(lines)
    try:
        catalog.update_product(p["id"], user["id"], f, source="telegram")
    except catalog.CatalogError as exc:
        raise AIError(str(exc)) from exc
    return f"Товар {p['sku']} оновлено."


@tool("delete_product", "Видалити товар із каталогу зі збереженням історії. Для списання одиниць використовуй складську операцію.",
      {"product_id": I}, ("product_id",), write=True)
def _delete_product(user, a, run):
    product = _product(a["product_id"])
    if not run:
        return f"Видалити з каталогу «{product['title']}» ({product['sku']})? Історія заявок і складських операцій збережеться."
    catalog.delete_product(product["id"], user["id"], source="telegram")
    return f"Товар {product['sku']} видалено з каталогу."


@tool("add_product_photo", "Додати прикріплене фото до наявного товару. Використовуй URL фото власника.",
      {"product_id": I, "image_url": S}, ("product_id", "image_url"), write=True)
def _add_product_photo(user, a, run):
    with db.tx():
        p = _product(a["product_id"])
        images = catalog.validate_images([*p["images"], a["image_url"]])
        if not run:
            return f"📷 Додати фото до «{p['title']}» ({p['sku']})"
        catalog.update_product(p["id"], user["id"], {"images": images}, source="telegram")
    return f"Фото додано до товару {p['sku']}."


@tool("set_product_trade_prices", "Ціна під реалізацію та оптові ціни товару від N шт.",
      {"product_id": I, "consignment_price_uah": N, "wholesale": TIERS}, ("product_id",), write=True)
def _product_trade(user, a, run):
    p = _product(a["product_id"])
    cons = _kop(a.get("consignment_price_uah"), "Ціна під реалізацію")
    tiers = None
    if a.get("wholesale") is not None:
        tiers = [{"min_qty": _int(t.get("min_qty"), "Опт від", 2), "unit_price_kop": _kop(t.get("price_uah"), "Оптова ціна")} for t in a["wholesale"]]
    if cons is None and tiers is None:
        raise AIError("Вкажіть ціну під реалізацію або оптові ціни")
    if not run:
        return "\n".join([f"💰 Ціни товару #{p['id']} «{p['title']}»"] + ([f"Реалізація: {_uah(cons)}"] if cons else [])
                         + [f"Опт від {t['min_qty']} шт.: {_uah(t['unit_price_kop'])}" for t in tiers or []]
                         + (["Оптові ціни: прибрати"] if tiers == [] else []))
    try:
        catalog.set_product_trade_prices(p["id"], user["id"], consignment_kop=cons, wholesale=tiers, source="telegram")
    except catalog.CatalogError as exc:
        raise AIError(str(exc)) from exc
    return f"Ціни товару #{p['id']} оновлено."


@tool("adjust_product_stock", "Складська операція з готовим товаром: delta > 0 надходження/повернення, < 0 продаж/списання. "
      "reason: RECEIPT, SALE, RETURN, WRITE_OFF, ADJUSTMENT, INVENTORY.", {"product_id": I, "delta": I, "reason": S, "note": S},
      ("product_id", "delta", "reason"), write=True)
def _adjust_stock(user, a, run):
    p = _product(a["product_id"])
    delta, reason = _int(a["delta"], "Кількість"), (a.get("reason") or "").upper()
    if reason not in catalog.STOCK_REASONS:
        raise AIError("Невідомий тип операції")
    if not delta:
        raise AIError("Кількість не може бути 0")
    new = int(p["stock"]) + delta
    if new < 0:
        raise AIError(f"Недостатньо залишку: є {p['stock']}, списується {-delta}")
    if not run:
        return f"📦 {catalog.STOCK_REASONS[reason]}: «{p['title']}» {delta:+d} шт.\nЗалишок: {p['stock']} → {new} шт."
    r = catalog.adjust_stock(p["id"], user["id"], delta=delta, reason=reason, note=a.get("note") or "Telegram AI Admin", source="telegram")
    return f"Залишок «{p['title']}»: {r['stock']} шт."


@tool("register_material_receipt", "Надходження котушок пластику. Колір шукається в бібліотеці (матеріал+виробник+назва) або створюється. "
      "Вагу, ціну, кількість бери ЛИШЕ з етикетки чи слів власника; невідоме — не передавай. spool_count обов'язковий: якщо невідомо — спитай.",
      {"material_code": S, "manufacturer": S, "color_name": S, "color_id": I, "hex": S, "effect": S, "sku": S, "spool_count": I,
       "net_weight_g": N, "price_per_spool_uah": N, "supplier": S, "document": S, "label_text": S, "photo_url": S},
      ("spool_count",), write=True)
def _receipt(user, a, run):
    count = _int(a.get("spool_count"), "Кількість котушок", 1)
    if not count:
        raise AIError("Скільки котушок надійшло? Кількість не вигадую.")
    data = {k: a.get(k) for k in ("material_code", "manufacturer", "color_name", "color_id", "hex", "effect", "sku", "supplier", "document",
                                  "label_text", "photo_url") if a.get(k) not in (None, "")}
    data["spool_count"] = count
    if a.get("net_weight_g") not in (None, ""):
        data["net_weight_g"] = str(a["net_weight_g"])
    data["price_per_spool_kop"] = _kop(a.get("price_per_spool_uah"), "Ціна котушки")
    if data.get("material_code"):
        data["material_code"] = data["material_code"].upper()
    if data.get("color_id"):
        c = _color(data["color_id"])
        what = f"наявний колір #{c['id']} «{c['name']}» ({c['material_code']}, {c['manufacturer'] or 'виробник не вказаний'})"
    else:
        if not (data.get("material_code") and data.get("color_name")):
            raise AIError("Потрібні матеріал і назва кольору (або color_id наявного кольору)")
        if data["material_code"] not in materials.material_codes():
            raise AIError(f"Матеріалу «{data['material_code']}» немає в тарифах. Можливі: " + ", ".join(materials.material_codes()))
        same = materials._find_same(data["material_code"], data.get("manufacturer"), data["color_name"])
        what = (f"наявний колір #{same['id']} «{same['name']}»" if same else
                f"НОВИЙ колір у бібліотеці: «{data['color_name']}» ({data['material_code']}, {data.get('manufacturer') or 'виробник не вказаний'})")
    if not run:
        return "\n".join([f"🧵 Надходження: {count} котуш.", f"Колір: {what}",
                          f"Вага котушки: {data['net_weight_g']} г" if data.get("net_weight_g") else "Вага котушки: невідомо",
                          f"Ціна котушки: {_uah(data['price_per_spool_kop'])}" if data["price_per_spool_kop"] else "Ціна котушки: невідомо",
                          f"Постачальник: {data['supplier']}" if data.get("supplier") else "",
                          "Новий колір не призначається моделям автоматично." if "НОВИЙ" in what else ""]).replace("\n\n", "\n").strip()
    try:
        r = materials.register_receipt(user["id"], data, source="telegram")
    except (materials.ColorError, ValueError) as exc:
        raise AIError(str(exc)) from exc
    miss = f" Невідомо: {', '.join(r['missing'])}." if r["missing"] else ""
    return (f"Надходження #{r['receipt_id']}: {count} котуш. «{r['color']['name']}»"
            + (" (новий колір у бібліотеці)" if r["created_color"] else "") + "." + miss)


@tool("list_color_spools", "Активні котушки певного кольору та їхні залишки. Спершу знайди color_id через find_colors.",
      {"color_id": I}, ("color_id",))
def _list_color_spools(user, a):
    color = materials.color_detail(_color(a["color_id"])["id"])
    return {"color": color["name"], "spools": [
        {"spool_id": spool["id"], "remaining_g": spool["remaining_g"]}
        for spool in color["spools"] if spool["status"] == "ACTIVE"
    ][:50]}


@tool("remove_filament_stock", "Списати грами філаменту або позначити котушку порожньою. Спершу визнач точну котушку через list_color_spools. "
      "reason: WRITE_OFF з grams або EMPTY, якщо власник сказав, що котушка порожня.",
      {"spool_id": I, "reason": S, "grams": N}, ("spool_id", "reason"), write=True)
def _remove_filament_stock(user, a, run):
    spool_id = _int(a["spool_id"], "spool_id", 1)
    reason = a["reason"]
    if reason not in ("WRITE_OFF", "EMPTY"):
        raise AIError("Оберіть списання грамів або порожню котушку")
    spool = db.q1("""SELECT s.remaining_g, c.name FROM spools s JOIN colors c ON c.id=s.color_id
                      WHERE s.id=? AND s.status='ACTIVE'""", (spool_id,))
    if not spool:
        raise AIError("Активну котушку не знайдено")
    grams = None
    if reason == "WRITE_OFF":
        grams = materials._dec(a.get("grams"), "Грами", positive=True)
        if grams is None or spool["remaining_g"] is None:
            raise AIError("Для списання потрібні вага в грамах і відомий залишок котушки")
        if grams > materials._dec(spool["remaining_g"], "Залишок"):
            raise AIError(f"На котушці лише {spool['remaining_g']} г")
    if not run:
        operation = f"Списати {materials._g(grams)} г" if grams is not None else "Позначити порожньою"
        return f"{operation}: котушка #{spool_id}, «{spool['name']}»."
    result = materials.move_spool(user["id"], spool_id, reason, grams=grams, source="telegram")
    return f"Котушка #{spool_id}: залишок {result['remaining_g']} г."


@tool("update_color", "Змінити колір у бібліотеці: назву, #hex, ефект, доплату за колір (для всіх моделей), коефіцієнт ціни, активність, "
      "«доступний без залишку».", {"color_id": I, "name": S, "hex": S, "effect": S, "surcharge_uah": N, "price_coef": N,
                                   "is_active": B, "allow_without_stock": B}, ("color_id",), write=True)
def _update_color(user, a, run):
    c = _color(a["color_id"])
    f, lines = {}, []
    for k, lbl in (("name", "Назва"), ("hex", "Колір"), ("effect", "Ефект")):
        if a.get(k):
            f[k] = a[k]; lines.append(f"{lbl}: {c[k] or '—'} → {a[k]}")
    if a.get("surcharge_uah") is not None:
        f["surcharge_kop"] = uah_to_kop(str(a["surcharge_uah"])); lines.append(f"Доплата за колір: {_uah(c['surcharge_kop'] or 0)} → {_uah(f['surcharge_kop'])}")
    if a.get("price_coef") is not None:
        f["price_coef"] = str(a["price_coef"]); lines.append(f"Коефіцієнт ціни матеріалу: {c['price_coef']} → {a['price_coef']}")
    for k, on, off in (("is_active", "активний", "вимкнений"), ("allow_without_stock", "доступний без залишку", "лише за наявності")):
        if a.get(k) is not None:
            f[k] = bool(a[k]); lines.append(f"Стан: {on if a[k] else off}")
    if not f:
        raise AIError("Немає що змінювати")
    if not run:
        return f"🎨 Колір #{c['id']} «{c['name']}» ({c['material_code']})\n" + "\n".join(lines)
    try:
        materials.update_color(user["id"], c["id"], f, source="telegram")
    except materials.ColorError as exc:
        raise AIError(str(exc)) from exc
    return f"Колір «{c['name']}» оновлено."


@tool("set_model_palette", "Замінити палітру моделі: лише ці кольори доступні покупцям («восьминогів друкуємо тільки рожевих і білих»). "
      "Інші кольори моделі вимикаються (не видаляються).", {"model_id": I, "color_ids": IDS}, ("model_id", "color_ids"), write=True)
def _set_palette(user, a, run):
    m = _model(a["model_id"])
    cols = [_color(c) for c in a.get("color_ids") or []]
    if not cols:
        raise AIError("Вкажіть хоча б один колір")
    cur = {e["color_id"]: e for e in materials.palette(m["id"])}
    off = [e["name"] for cid, e in cur.items() if e["is_active"] and cid not in {c["id"] for c in cols}]
    for c in cols:
        materials._check_assign(c, m["id"], False)
    if not run:
        return (f"🎨 Палітра «{m['title']}»: лише {', '.join(c['name'] for c in cols)}" + (f"\nВимкнути: {', '.join(off)}" if off else ""))
    entries = [{"color_id": c["id"], "surcharge_kop": cur.get(c["id"], {}).get("surcharge_kop"), "modes": cur.get(c["id"], {}).get("modes")}
               for c in cols]
    materials.set_palette(user["id"], m["id"], entries, source="telegram")
    return f"Палітру «{m['title']}» оновлено: {len(cols)} кол."


@tool("add_colors_to_models", "Додати кольори в палітру моделей (інші кольори не змінюються). surcharge_uah — доплата саме для цих моделей.",
      {"model_ids": IDS, "color_ids": IDS, "surcharge_uah": N}, ("model_ids", "color_ids"), write=True)
def _add_colors(user, a, run):
    ms, cs = [_model(m) for m in a.get("model_ids") or []], [_color(c) for c in a.get("color_ids") or []]
    if not ms or not cs:
        raise AIError("Вкажіть моделі та кольори")
    for c in cs:
        for m in ms:
            materials._check_assign(c, m["id"], False)
    sur = uah_to_kop(str(a["surcharge_uah"])) if a.get("surcharge_uah") is not None else None
    if not run:
        return (f"🎨 Додати {', '.join(c['name'] for c in cs)} → {', '.join(m['title'] for m in ms)}"
                + (f"\nДоплата для цих моделей: {_uah(sur)}" if sur is not None else ""))
    materials.assign_colors(user["id"], [m["id"] for m in ms], [c["id"] for c in cs], surcharge_kop=sur, source="telegram")
    return f"Кольори додано в палітру {len(ms)} мод."


@tool("remove_color_from_model", "Прибрати колір із палітри моделі (вимикається, історія зберігається).", {"model_id": I, "color_id": I},
      ("model_id", "color_id"), write=True)
def _remove_color(user, a, run):
    m, c = _model(a["model_id"]), _color(a["color_id"])
    if not any(e["color_id"] == c["id"] and e["is_active"] for e in materials.palette(m["id"])):
        raise AIError(f"Кольору «{c['name']}» немає в активній палітрі «{m['title']}»")
    if not run:
        return f"🎨 Прибрати «{c['name']}» з палітри «{m['title']}»"
    materials.remove_color(user["id"], m["id"], c["id"], source="telegram")
    return f"«{c['name']}» прибрано з «{m['title']}»."


@tool("set_model_price", "Ціни 3D-моделі: фіксована роздрібна, під реалізацію, оптові від N шт.",
      {"model_id": I, "retail_price_uah": N, "consignment_price_uah": N, "wholesale": TIERS}, ("model_id",), write=True)
def _model_price(user, a, run):
    m = _model(a["model_id"])
    retail, cons = _kop(a.get("retail_price_uah"), "Роздрібна ціна"), _kop(a.get("consignment_price_uah"), "Ціна під реалізацію")
    tiers = None
    if a.get("wholesale") is not None:
        tiers = [{"min_qty": _int(t.get("min_qty"), "Опт від", 2), "unit_price_kop": _kop(t.get("price_uah"), "Оптова ціна")} for t in a["wholesale"]]
    if retail is None and cons is None and tiers is None:
        raise AIError("Вкажіть хоча б одну ціну")
    if not run:
        return "\n".join([f"💰 Ціни моделі «{m['title']}»"] + ([f"Роздріб: {_uah(retail)}"] if retail else [])
                         + ([f"Реалізація: {_uah(cons)}"] if cons else []) + [f"Опт від {t['min_qty']} шт.: {_uah(t['unit_price_kop'])}" for t in tiers or []])
    try:
        if retail is not None or cons is not None:
            tools.set_model_price(m["id"], user["id"], retail_kop=retail, consignment_kop=cons, note="Telegram AI Admin", source="telegram")
        if tiers is not None:
            tools.set_item_wholesale("MODEL", m["id"], tiers, user["id"], source="telegram")
    except ValueError as exc:
        raise AIError(str(exc)) from exc
    return f"Ціни «{m['title']}» оновлено."


@tool("import_model_link", "Додати 3D-модель за посиланням (MakerWorld, Printables, Thingiverse …). Модель додається приватною (до перевірки).",
      {"url": S, "title": S, "material": S}, ("url",), write=True)
def _import_link(user, a, run):
    try:
        p, parsed = providers.detect(a.get("url") or "")
    except ValueError as exc:
        raise AIError(str(exc)) from exc
    ex = db.q1("SELECT id, title FROM external_models WHERE provider_id=? AND external_id=?", (p.id, parsed.external_id))
    title = a.get("title") or parsed.slug_title or f"{p.name} #{parsed.external_id}"
    if not run:
        if ex:
            return f"🔗 Ця модель уже є: #{ex['id']} «{ex['title']}» — повторно не додається."
        return f"🔗 Додати модель з {p.name}: «{title}»\n{parsed.canonical_url}\nСтатус: приватна, до перевірки ліцензії"
    r = providers.import_model(user, {"url": a["url"], "title": a.get("title"), "material": a.get("material")}, source="telegram")
    mid = r["model"]["id"]
    return (f"Модель уже була: #{mid}." if r["duplicate"] else f"Модель #{mid} «{r['model']['title']}» додано (приватна).") + \
        f" Палітра: {config.PUBLIC_BASE_URL}/admin/palettes/{mid}"


@tool("create_drop", "Створити нову партію PRINT DROP (чернетка). Дати — YYYY-MM-DD.",
      {"title": S, "description": S, "order_deadline": S, "production_date": S, "ready_date": S}, ("title",), write=True)
def _create_drop(user, a, run):
    if not (a.get("title") or "").strip():
        raise AIError("Потрібна назва партії")
    for k in ("order_deadline", "production_date", "ready_date"):
        if a.get(k):
            drops._valid_date(a[k], k)
    if not run:
        return f"🗂 Нова партія (чернетка): «{a['title']}»\nПрийом замовлень до: {a.get('order_deadline') or 'не задано'}\nГотовність: {a.get('ready_date') or 'не задано'}"
    d = drops.create_drop(user["id"], title=a["title"], description=a.get("description"), order_deadline=a.get("order_deadline"),
                          production_date=a.get("production_date"), ready_date=a.get("ready_date"), source="telegram")
    return f"{drops.label(d)} «{d['title']}» створено. {config.PUBLIC_BASE_URL}/admin/drops/{d['id']}"


@tool("drop_set_status", "Статус партії: PUBLISHED (приймає замовлення), CLOSED (прийом закрито), IN_PRODUCTION, DONE, CANCELLED, DRAFT.",
      {"drop_number": I, "status": S}, ("status",), write=True)
def _drop_status(user, a, run):
    d, to = _drop(a.get("drop_number")), (a.get("status") or "").upper()
    if to not in drops.STATUSES:
        raise AIError("Невідомий статус партії")
    if to not in drops.TRANSITIONS[d["status"]]:
        raise AIError(f"Перехід «{drops.STATUSES[d['status']]}» → «{drops.STATUSES[to]}» недоступний")
    if not run:
        return f"🗂 {drops.label(d)} «{d['title']}»: {drops.STATUSES[d['status']]} → {drops.STATUSES[to]}"
    drops.set_status(user["id"], d["id"], to, source="telegram")
    return f"{drops.label(d)}: {drops.STATUSES[to]}."


@tool("drop_add_model", "Додати модель у партію. colors_from: palette (кольори з палітри моделі), previous (з попередньої партії), none.",
      {"drop_number": I, "model_id": I, "colors_from": S}, ("model_id",), write=True)
def _drop_add(user, a, run):
    d, m = _drop(a.get("drop_number")), _model(a["model_id"])
    src = a.get("colors_from") or "palette"
    if src not in ("palette", "previous", "none"):
        raise AIError("colors_from: palette, previous або none")
    if db.q1("SELECT 1 FROM drop_items WHERE drop_id=? AND model_id=?", (d["id"], m["id"])):
        raise AIError(f"«{m['title']}» уже є в {drops.label(d)}")
    if not run:
        return f"🗂 Додати «{m['title']}» у {drops.label(d)}\nКольори: " + {"palette": "з палітри моделі", "previous": "з попередньої партії", "none": "без кольорів"}[src]
    drops.add_item(user["id"], d["id"], m["id"], colors_from=src, source="telegram")
    return f"«{m['title']}» додано в {drops.label(d)}."


@tool("drop_set_model_prices", "Ціни моделі в партії: роздріб і опт від N шт.",
      {"drop_number": I, "model_id": I, "retail_price_uah": N, "wholesale_price_uah": N, "wholesale_min_qty": I}, ("model_id",), write=True)
def _drop_prices(user, a, run):
    d = _drop(a.get("drop_number"))
    it = _drop_item(d, a["model_id"])
    f = {}
    if a.get("retail_price_uah") is not None:
        f["price_retail_kop"] = _kop(a["retail_price_uah"], "Роздрібна ціна")
    if a.get("wholesale_price_uah") is not None:
        f["price_wholesale_kop"] = _kop(a["wholesale_price_uah"], "Оптова ціна")
    if a.get("wholesale_min_qty") is not None:
        f["wholesale_min_qty"] = _int(a["wholesale_min_qty"], "Опт від", 2)
    if not f:
        raise AIError("Вкажіть ціну")
    merged = {**it, **f}
    if (merged["price_wholesale_kop"] is None) != (merged["wholesale_min_qty"] is None):
        raise AIError("Для оптової ціни потрібні і ціна, і мінімальна кількість")
    if not run:
        return (f"💰 {drops.label(d)} · «{it['title']}»\nРоздріб: {_uah(it['price_retail_kop'])} → {_uah(merged['price_retail_kop'])}\n"
                f"Опт: {_uah(merged['price_wholesale_kop'])}" + (f" від {merged['wholesale_min_qty']} шт." if merged["wholesale_min_qty"] else ""))
    drops.update_item(user["id"], it["id"], f, source="telegram")
    return f"Ціни «{it['title']}» у {drops.label(d)} оновлено."


@tool("drop_plan_color", "Колір моделі в партії та власні кількості власника: stock_qty (на склад/продаж — «заплануй 20 червоних»), "
      "consignment_qty (для магазинів під реалізацію), reserve_qty (резерв). Не передані кількості не змінюються. "
      "Без кількостей — просто додає колір у партію («додай зелений до драконів»).",
      {"drop_number": I, "model_id": I, "color_id": I, "stock_qty": I, "consignment_qty": I, "reserve_qty": I}, ("model_id", "color_id"), write=True)
def _drop_plan(user, a, run):
    d = _drop(a.get("drop_number"))
    it, c = _drop_item(d, a["model_id"]), _color(a["color_id"])
    if not materials.compatible(c["material_code"], materials.model_material(it["model_id"])):
        raise AIError(f"Колір «{c['name']}» ({c['material_code']}) несумісний з матеріалом моделі")
    q = {k: _int(a.get(k), k, 0) for k in ("stock_qty", "consignment_qty", "reserve_qty")}
    cur = next((r for r in drops.item_plan(it["id"]) if r["color_id"] == c["id"] and r["is_active"]), None)
    if not run:
        if cur is None:
            head = f"➕ Додати «{c['name']}» до «{it['title']}» у {drops.label(d)}"
        else:
            head = f"🧮 {drops.label(d)} · «{it['title']}» · {c['name']}"
        lbl = {"stock_qty": "Склад", "consignment_qty": "Реалізація", "reserve_qty": "Резерв"}
        lines = [f"{lbl[k]}: {(cur or {}).get(k, 0)} → {v}" for k, v in q.items() if v is not None]
        if cur:
            lines.append(f"Підтверджені замовлення: {cur['confirmed_wholesale_qty'] + cur['confirmed_retail_qty']} шт. (не змінюються)")
        return head + ("\n" + "\n".join(lines) if lines else "")
    row = drops.plan_color(user["id"], it["id"], c["id"], source="telegram", **q)
    return f"{drops.label(d)} · «{it['title']}» · {c['name']}: всього до друку {row['total_print_qty']} шт."


@tool("drop_remove_color", "Прибрати колір моделі з партії.", {"drop_number": I, "model_id": I, "color_id": I}, ("model_id", "color_id"), write=True)
def _drop_remove(user, a, run):
    d = _drop(a.get("drop_number"))
    it, c = _drop_item(d, a["model_id"]), _color(a["color_id"])
    rows = [r for r in drops.item_plan(it["id"]) if r["is_active"]]
    gone = next((r for r in rows if r["color_id"] == c["id"]), None)
    if not gone:
        raise AIError(f"Кольору «{c['name']}» немає в «{it['title']}» ({drops.label(d)})")
    orders = gone["confirmed_wholesale_qty"] + gone["confirmed_retail_qty"] + gone["pending_qty"]
    if not run:
        return f"➖ Прибрати «{c['name']}» з «{it['title']}» у {drops.label(d)}" + (f"\n⚠️ На цей колір уже є замовлення: {orders} шт." if orders else "")
    drops.set_item_colors(user["id"], it["id"], [{k: r[k] for k in ("color_id", "stock_qty", "consignment_qty", "reserve_qty", "surcharge_kop")}
                                                 for r in rows if r["color_id"] != c["id"]], allow_incompatible=True, source="telegram")
    return f"«{c['name']}» прибрано з «{it['title']}»."


@tool("request_set_status", "Змінити статус заявки: ACCEPTED (прийняти — підтверджені позиції партії йдуть у план), PRICING, NEEDS_CLARIFICATION, "
      "IN_PRODUCTION, READY, CANCELLED.", {"request_number": S, "status": S}, ("request_number", "status"), write=True)
def _req_status(user, a, run):
    r, to = _request(a["request_number"]), (a.get("status") or "").upper()
    if to not in rs.STATUSES:
        raise AIError("Невідомий статус заявки")
    if to not in rs.TRANSITIONS.get(r["status"], set()):
        raise AIError(f"Перехід «{rs.STATUSES[r['status']]}» → «{rs.STATUSES[to]}» недоступний")
    if not run:
        return f"📋 Заявка №{r['number']}: {rs.STATUSES[r['status']]} → {rs.STATUSES[to]}\nПозицій: {len(r['items'])}, клієнт: {r.get('contact_name') or '—'}"
    try:
        rs.change_status(r["id"], to, actor=user, actor_label=f"tg:{user.get('name') or user['email']}", role="admin", source="telegram")
    except rs.RequestError as exc:
        raise AIError(str(exc)) from exc
    return f"Заявка №{r['number']}: {rs.STATUSES[to]}."


@tool("request_set_item_price", "Встановити ціну за одиницю для позиції заявки (у грн).", {"request_number": S, "position": I, "unit_price_uah": N},
      ("request_number", "position", "unit_price_uah"), write=True)
def _req_price(user, a, run):
    r = _request(a["request_number"])
    item = next((i for i in r["items"] if i["position"] == _int(a["position"], "Позиція")), None)
    if not item:
        raise AIError("Позицію не знайдено")
    k = _kop(a["unit_price_uah"], "Ціна")
    if not run:
        return f"💰 Заявка №{r['number']}, поз. {item['position']} «{item['title']}»: {_uah(k)} × {item['qty']} = {_uah(k * item['qty'])}"
    try:
        rs.set_item_price(r["id"], item["id"], k, user, source="telegram")
    except rs.RequestError as exc:
        raise AIError(str(exc)) from exc
    return f"Ціну позиції {item['position']} заявки №{r['number']} встановлено. Щоб надіслати клієнту — «надішли пропозицію»."


@tool("request_send_offer", "Погодити ціни заявки й надіслати пропозицію клієнту (усі позиції мають мати ціну).", {"request_number": S},
      ("request_number",), write=True)
def _req_offer(user, a, run):
    r = _request(a["request_number"])
    if not run:
        priced = [i for i in r["items"] if (i.get("confirmed_unit_kop") if i.get("confirmed_unit_kop") is not None else i.get("preliminary_unit_kop")) is not None]
        return f"📨 Надіслати клієнту пропозицію по заявці №{r['number']}\nПозицій з ціною: {len(priced)} з {len(r['items'])}"
    try:
        out = rs.confirm_quote(r["id"], user, source="telegram")
    except rs.RequestError as exc:
        raise AIError(str(exc)) from exc
    return f"Пропозицію надіслано: {fmt_uah(sum(i['confirmed_total_kop'] for i in out['items']))}."


# ═════════════ actions: prepare → confirm → run ═════════════
def prepare(user: dict, chat_id, tg_user_id, name: str, args: dict) -> dict:
    t = TOOLS.get(name)
    if not t or not t["write"]:
        raise AIError("Невідома дія")
    preview = t["fn"](user, args, False)
    aid = db.ex("""INSERT INTO ai_actions(chat_id, tg_user_id, user_id, tool, args_json, summary, status, source, created_at)
                   VALUES (?,?,?,?,?,?, 'PENDING', 'telegram', ?)""", (chat_id, tg_user_id, user["id"], name, db.j(args), preview, db.now()))
    return {"id": aid, "preview": preview}


def run_read(user: dict, name: str, args: dict) -> dict:
    t = TOOLS.get(name)
    if not t or t["write"]:
        raise AIError("Невідомий інструмент")
    return t["fn"](user, args)


def _expired(created_at: str) -> bool:
    return datetime.now(timezone.utc) - datetime.fromisoformat(created_at) > timedelta(minutes=ACTION_TTL_MIN)


def decide(action_id: int, tg_user_id, approve: bool) -> str:
    """Owner pressed a button. Re-checks the rights, runs the action once (atomic PENDING → RUNNING claim)."""
    user = owner_for(tg_user_id)
    if not user:
        return "⛔ Немає прав керувати магазином"
    a = db.row(db.q1("SELECT * FROM ai_actions WHERE id=?", (action_id,)))
    if not a:
        return "Дію не знайдено"
    if a["tg_user_id"] != int(tg_user_id):
        return "⛔ Підтвердити дію може лише той, хто її створив"
    if a["status"] != "PENDING":
        return f"Дія №{action_id} — {STATUS_UA[a['status']]}"
    if approve and _expired(a["created_at"]):
        db.ex("UPDATE ai_actions SET status='EXPIRED', decided_at=? WHERE id=? AND status='PENDING'", (db.now(), action_id))
        return f"⌛ Дія №{action_id} прострочена (понад {ACTION_TTL_MIN} хв). Повторіть команду, щоб побачити актуальні дані."
    claimed = db.get_conn().execute("UPDATE ai_actions SET status=?, decided_at=? WHERE id=? AND status='PENDING'",
                                    ("RUNNING" if approve else "CANCELLED", db.now(), action_id)).rowcount
    if not claimed:
        return f"Дія №{action_id} уже оброблена"
    if not approve:
        return f"✖ Дію №{action_id} скасовано"
    try:
        result = TOOLS[a["tool"]]["fn"](user, a["args"], True)
    except (AIError, ValueError, KeyError, TypeError) as exc:  # service errors are ValueError subclasses
        db.ex("UPDATE ai_actions SET status='FAILED', error=? WHERE id=?", (str(exc)[:500], action_id))
        return f"⚠️ Не виконано: {exc}"
    db.ex("UPDATE ai_actions SET status='DONE', result=? WHERE id=?", (result[:2000], action_id))
    return f"✅ {result}"


def cancel_pending(chat_id) -> int:
    return db.get_conn().execute("UPDATE ai_actions SET status='CANCELLED', decided_at=? WHERE chat_id=? AND status='PENDING'",
                                 (db.now(), chat_id)).rowcount


def action_buttons(aid: int) -> list[list[tuple[str, str]]]:
    return [[("✅ Підтвердити", f"ai:{aid}:ok"), ("✖ Скасувати", f"ai:{aid}:no")]]


# ═════════════ commands without AI ═════════════
HELP = """<b>PrinterOk · керування магазином</b>
Пишіть звичайними словами, наприклад:
• «Заплануй 20 червоних і 30 зелених драконів»
• «Восьминогів друкуємо тільки рожевих і білих»
• «Золотий колір коштує на 30 грн дорожче»
• фото іграшки + «Додай цей товар, роздріб 350, опт 230 від 10 шт., є 30 штук»
• фото котушки + «прийшло 5 котушок»
• посилання на модель MakerWorld / Printables
Кожна зміна виконується лише після кнопки «✅ Підтвердити».

Товари:
• /products [назва або артикул]
• /product_add Назва [| ціна в грн] — створити чернетку, можна надіслати як підпис до фото
• /product_photo Артикул — підпис до фото для наявного товару
• /product_edit Артикул поле значення — поля: назва, опис, ціна, категорія (slug), публікація (так/ні)

Команди: /menu — кнопки · /categories — категорії · /drop_colors — додати колір у поточну партію · /drops — партії · /drop N — склад партії · /requests — заявки · /colors [пошук] — кольори й залишки · /cancel — скасувати непідтверджені дії · /whoami — ваш Telegram ID"""

_URL = re.compile(r"https?://\S+")


MENU_BUTTONS = [
    [("📦 Товари", "tm:products"), ("🗂 Категорії", "tm:categories:0")],
    [("🎨 Колір в Актуальне", "tm:drop"), ("📋 Заявки", "tm:requests")],
    [("➕ Новий товар", "tm:add"), ("📷 Додати фото", "tm:photo")],
    [("✏️ Редагувати товар", "tm:edit"), ("ℹ️ Допомога", "tm:help")],
]


KEYBOARD_LABELS = {label: callback for row in MENU_BUTTONS for label, callback in row}


def _product_lines(products):
    return "\n".join(f"<code>{p['sku']}</code> {_esc(p['title'][:90])}" for p in products) or "Товарів не знайдено."


def _menu_choices(rows, prefix, page=0):
    size = 12
    if page < 0 or page * size >= len(rows):
        page = 0
    buttons = [[(label[:60], data)] for label, data in rows[page * size:(page + 1) * size]]
    nav = []
    if page:
        nav.append(("← Назад", f"{prefix}:{page - 1}"))
    if (page + 1) * size < len(rows):
        nav.append(("Далі →", f"{prefix}:{page + 1}"))
    if nav:
        buttons.append(nav)
    return buttons + [[("⌂ Меню", "tm:menu")]]


def handle_menu(user, chat_id, tg_id, data):
    _, command, *args = data.split(":")
    try:
        if command == "menu":
            return {"text": "<b>PrinterOk · керування магазином</b>", "buttons": MENU_BUTTONS}
        if command == "help":
            return {"text": HELP + f"\n\nAI: {llm_status()}", "buttons": MENU_BUTTONS}
        if command == "products":
            return {"text": _product_lines(_find_products(user, {})["products"]), "buttons": MENU_BUTTONS}
        if command == "requests":
            return {"text": _fmt_requests(user)[:3800], "buttons": MENU_BUTTONS}
        if command == "add":
            return {"text": "Надішліть <code>/product_add Назва | 150</code>. Можна вказати цю команду в підписі до фото."}
        if command == "photo":
            return {"text": "Надішліть фото з підписом <code>/product_photo PO-000001</code>. Підставте артикул свого товару."}
        if command == "edit":
            return {"text": "Наприклад, <code>/product_edit PO-000001 ціна 150</code>. Команди та поля — /help."}
        if command == "categories":
            rows = [(c["name"], f"tm:category:{c['rowid']}:0") for c in db.q("SELECT rowid, name FROM categories ORDER BY sort, name")]
            return {"text": "Оберіть категорію каталогу.", "buttons": _menu_choices(rows, "tm:categories", int(args[0]))}
        if command == "category":
            cid, page = map(int, args)
            category = db.q1("SELECT slug, name FROM categories WHERE rowid=?", (cid,))
            if not category or page < 0:
                raise AIError("Категорію не знайдено")
            products = db.q("SELECT sku, title FROM products WHERE category_slug=? AND deleted_at IS NULL ORDER BY id DESC LIMIT 13 OFFSET ?",
                            (category["slug"], page * 12))
            buttons = [[("Усі категорії", "tm:categories:0")]]
            nav = []
            if page:
                nav.append(("← Назад", f"tm:category:{cid}:{page - 1}"))
            if len(products) > 12:
                nav.append(("Далі →", f"tm:category:{cid}:{page + 1}"))
            if nav:
                buttons.insert(0, nav)
            return {"text": f"<b>{_esc(category['name'])}</b>\nКод: <code>{_esc(category['slug'])}</code>\n\n{_product_lines(products[:12])}", "buttons": buttons}
        if command == "drop":
            d = _drop(None)
            return handle_menu(user, chat_id, tg_id, f"tm:models:{d['number']}:0")
        if command == "models":
            number, page = map(int, args)
            d = _drop(number)
            rows = [(r["title"], f"tm:colors:{number}:{r['model_id']}:0") for r in db.q(
                "SELECT i.model_id, m.title FROM drop_items i JOIN external_models m ON m.id=i.model_id WHERE i.drop_id=? ORDER BY i.sort, i.id", (d["id"],))]
            return {"text": f"<b>{drops.label(d)} · {_esc(d['title'])}</b>\n" + ("Оберіть модель." if rows else "Спершу додайте модель до партії в адмінці."),
                    "buttons": _menu_choices(rows, f"tm:models:{number}", page)}
        if command == "colors":
            number, model_id, page = map(int, args)
            item = _drop_item(_drop(number), model_id)
            active = {c["color_id"] for c in drops.item_plan(item["id"]) if c["is_active"]}
            material = materials.model_material(model_id)
            rows = [(f"{c['name']} · {c['material_code']}", f"tm:pick:{number}:{model_id}:{c['id']}")
                    for c in materials.library(include_inactive=False) if c["id"] not in active and materials.compatible(c["material_code"], material)]
            buttons = _menu_choices(rows, f"tm:colors:{number}:{model_id}", page)
            buttons.insert(-1, [("← До моделей", f"tm:models:{number}:0")])
            return {"text": (f"Оберіть колір для «{_esc(item['title'])}»." if rows else "Немає інших сумісних кольорів у бібліотеці."), "buttons": buttons}
        if command == "pick":
            number, model_id, color_id = map(int, args)
            if not _color(color_id)["is_active"]:
                raise AIError("Цей колір вимкнено в бібліотеці")
            action = prepare(user, chat_id, tg_id, "drop_plan_color", {"drop_number": number, "model_id": model_id, "color_id": color_id})
            return {"text": _esc(action["preview"]), "buttons": action_buttons(action["id"])}
    except (ValueError, TypeError, IndexError) as exc:
        return {"text": f"⚠️ {_esc(exc) if isinstance(exc, AIError) else 'Некоректна команда меню'}", "buttons": MENU_BUTTONS}
    return {"text": "Невідома команда меню.", "buttons": MENU_BUTTONS}


def _product_command(user, chat_id, tg_id, cmd, rest, image_url):
    if cmd == "/products":
        products = _find_products(user, {"query": rest.strip()})["products"]
        return {"text": _product_lines(products)}
    if cmd == "/product_photo":
        if not image_url:
            raise AIError("Надішліть фото з підписом /product_photo Артикул")
        product = db.q1("SELECT id FROM products WHERE sku=? AND deleted_at IS NULL", (rest.strip().upper(),))
        if not product:
            raise AIError("Товар із цим артикулом не знайдено")
        action = prepare(user, chat_id, tg_id, "add_product_photo", {"product_id": product["id"], "image_url": image_url})
        return {"text": _esc(action["preview"]), "buttons": action_buttons(action["id"])}
    if cmd == "/product_add":
        title, separator, price = rest.partition("|")
        args = {"title": title.strip()}
        if separator:
            args["retail_price_uah"] = price.strip().replace(",", ".")
        if image_url:
            args["images"] = [image_url]
        action = prepare(user, chat_id, tg_id, "create_product", args)
    else:
        parts = rest.split(maxsplit=2)
        fields = {"назва": "title", "опис": "description", "ціна": "retail_price_uah",
                  "категорія": "category_slug", "публікація": "publish"}
        if len(parts) != 3 or parts[1].casefold() not in fields:
            raise AIError("Формат: /product_edit Артикул поле значення. Поля — /help.")
        sku, label, value = parts
        product = db.q1("SELECT id FROM products WHERE sku=? AND deleted_at IS NULL", (sku.upper(),))
        if not product:
            raise AIError("Товар із цим артикулом не знайдено")
        field = fields[label.casefold()]
        if field == "publish":
            if value.casefold() not in ("так", "ні"):
                raise AIError("Для публікації вкажіть «так» або «ні»")
            value = value.casefold() == "так"
        elif field == "retail_price_uah":
            value = value.replace(",", ".")
        action = prepare(user, chat_id, tg_id, "update_product", {"product_id": product["id"], field: value})
    return {"text": _esc(action["preview"]), "buttons": action_buttons(action["id"])}


def _fmt_drops(user) -> str:
    d = _list_drops(user, {})
    if not d["drops"]:
        return "Партій ще немає."
    return "\n".join(f"{x['label']} «{_esc(x['title'])}» — {x['status']}, моделей {x['models']}, до друку {x['total_print_qty']} шт."
                     + (f", очікують підтвердження {x['pending_qty']}" if x["pending_qty"] else "") for x in d["drops"][:15])


def _fmt_drop(user, number) -> str:
    v = _get_drop(user, {"drop_number": number})
    lines = [f"<b>{v['label']} «{_esc(v['title'])}»</b> — {v['status']}", f"Прийом до: {v['order_deadline'] or '—'} · всього до друку: {v['totals']['total_print_qty']} шт."]
    for it in v["items"]:
        lines.append(f"\n<b>{_esc(it['title'])}</b>")
        lines += [f"  {_esc(c['name'])}: {c['total_print_qty']} (склад {c['stock_qty']}, реаліз. {c['consignment_qty']}, опт {c['confirmed_wholesale_qty']}, "
                  f"роздріб {c['confirmed_retail_qty']}, резерв {c['reserve_qty']})" for c in it["colors"]] or ["  кольорів немає"]
    return "\n".join(lines)


def _fmt_requests(user) -> str:
    r = _list_requests(user, {})["requests"]
    return "\n".join(f"№{x['number']} — {x['status']}, відомо {x['known_total_uah']:.2f} грн" + (f", без ціни {x['unpriced_items']}" if x["unpriced_items"] else "")
                     for x in r) or "Заявок, що чекають дій, немає."


def _fmt_colors(user, q) -> str:
    cs = _find_colors(user, {"query": q})["colors"]
    return "\n".join(f"#{c['color_id']} {_esc(c['name'])} ({c['material']}, {_esc(c['manufacturer'] or '—')}): {c['spools']} котуш."
                     + (f", {c['remaining_g']:g} г" if c["spools"] > c["unknown_weight_spools"] else "")
                     + ("" if c["active"] else " · вимкнений") for c in cs) or "Кольорів не знайдено."


def _esc(s) -> str:
    return str(s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def llm_ready() -> bool:
    if CLIENT_FACTORY is not None or config.OPENROUTER_API_KEY:
        return True
    if not config.ANTHROPIC_API_KEY:
        return False
    try:
        import anthropic  # noqa: F401
    except ImportError:
        return False
    return True


def llm_model() -> str:
    if config.OPENROUTER_API_KEY and CLIENT_FACTORY is None:
        return config.OPENROUTER_MODEL
    return config.AI_MODEL


def llm_status() -> str:
    if llm_ready():
        return f"підключено ({llm_model()})"
    if not config.ANTHROPIC_API_KEY:
        return "не підключено: додайте OPENROUTER_API_KEY або ANTHROPIC_API_KEY"
    return "не підключено: не встановлено пакет anthropic (pip install -r requirements.txt)"


# ═════════════ message entry point ═════════════
def handle_message(msg: dict, *, download=None, download_voice=None, album_wait: float = 2.0) -> list[dict]:
    """A private-chat message. Returns outgoing messages [{text, buttons?}] for the transport to send.
    `download(file_id) -> (filename, bytes)` fetches a Telegram file (injected by telegram.py)."""
    frm = msg.get("from") or {}
    tg_id, chat_id = frm.get("id"), (msg.get("chat") or {}).get("id")
    text = (msg.get("text") or msg.get("caption") or "").strip()
    if text.split("@")[0] in ("/whoami", "/id"):
        u = owner_for(tg_id)
        return [{"text": f"Ваш Telegram ID: <code>{tg_id}</code>\n" + (f"Прив'язано до адміністратора {_esc(u['email'])}." if u else
                 "Не прив'язано. Власник прив'язує ID на сервері:\n<code>python -m app.manage link-telegram --email … --tg-id "
                 f"{tg_id}</code>\nі додає його в TELEGRAM_OWNER_IDS у .env.")}]
    user = owner_for(tg_id)
    if not user:
        db.audit(None, "telegram.denied", "telegram", tg_id, {"chat": chat_id}, "telegram")
        return [{"text": "⛔ Цей бот керує магазином PrinterOk і відповідає лише власнику. Ваш Telegram ID можна дізнатися командою /whoami."}]

    voice = msg.get("voice")
    transcript = None
    if voice:
        if not download_voice or not (config.OPENAI_API_KEY or
                                      (config.OPENROUTER_API_KEY and config.OPENROUTER_TRANSCRIPTION_MODEL)):
            return [{"text": "🎙 Розпізнавання голосу ще не налаштовано. Напишіть команду текстом."}]
        if voice.get("duration", 0) > config.MAX_VOICE_SECONDS or voice.get("file_size", 0) > config.MAX_VOICE_BYTES:
            return [{"text": "🎙 Надішліть голосове до 2 хвилин і 4 МБ."}]
        try:
            transcript = _transcribe_voice(download_voice(voice["file_id"]))
        except (AIError, KeyError, ValueError, OSError):
            return [{"text": "⚠️ Не вдалося розпізнати голосове. Повторіть повідомлення або напишіть текстом."}]
    elif msg.get("audio") or msg.get("video_note"):
        return [{"text": "🎙 Запишіть звичайне голосове повідомлення в Telegram або напишіть текстом."}]
    doc = msg.get("document")
    photo_id = None
    if msg.get("photo"):
        sizes = sorted(msg["photo"], key=lambda p: p.get("width", 0))
        photo_id = next((p["file_id"] for p in reversed(sizes) if p.get("width", 0) <= 1600), sizes[-1]["file_id"])
    elif doc and (doc.get("mime_type") or "").startswith("image/"):
        photo_id = doc["file_id"]
    elif doc:
        return [{"text": "📄 Документи й Excel поки не обробляються (модуль імпорту ще не реалізовано). Надішліть дані текстом або фото."}]

    image_url = None
    if photo_id:
        if download is None:
            return [{"text": "Не вдалося отримати фото: бот не налаштований (немає TELEGRAM_BOT_TOKEN)."}]
        try:
            name, data = download(photo_id)
            image_url = catalog.save_image(name, data)
        except Exception as exc:  # noqa: BLE001 — network / validation; report, never crash the webhook
            return [{"text": f"⚠️ Фото не збережено: {_esc(exc)}"}]
        db.ex("INSERT INTO tg_media(chat_id, media_group_id, url, created_at) VALUES (?,?,?,?)", (chat_id, msg.get("media_group_id"), image_url, db.now()))
        if not text:
            return [] if msg.get("media_group_id") else [{"text": "📷 Фото збережено. Напишіть, що з ним зробити — наприклад «додай цей товар, роздріб 350 грн» або «прийшло 5 таких котушок»."}]
        if msg.get("media_group_id") and album_wait:
            time.sleep(album_wait)  # the other photos of the album arrive as separate updates

    cmd, _, rest = text.partition(" ")
    cmd = cmd.split("@")[0]
    if text == "/start" or (cmd == "/start" and not rest):
        return [{"text": "Оберіть дію в меню PrinterOk.", "keyboard": [[label for label, _ in row] for row in MENU_BUTTONS]}]
    if text in KEYBOARD_LABELS:
        return [handle_menu(user, chat_id, tg_id, KEYBOARD_LABELS[text])]
    menu = {"/start": "menu", "/menu": "menu", "/help": "help", "/categories": "categories:0", "/drop_colors": "drop"}
    if cmd in menu:
        return [handle_menu(user, chat_id, tg_id, "tm:" + menu[cmd])]
    if cmd in ("product_add", "product_edit", "product_photo"):
        cmd = "/" + cmd
    if cmd in ("/products", "/product_add", "/product_edit", "/product_photo"):
        try:
            result = _product_command(user, chat_id, tg_id, cmd, rest, image_url)
            if image_url and cmd in ("/product_add", "/product_photo"):
                db.ex("UPDATE tg_media SET used=1 WHERE chat_id=? AND url=?", (chat_id, image_url))
            return [result]
        except (AIError, catalog.CatalogError) as exc:
            return [{"text": f"⚠️ {_esc(exc)}"}]
    if cmd == "/drops":
        return [{"text": _fmt_drops(user)}]
    if cmd == "/drop":
        try:
            return [{"text": _fmt_drop(user, rest.strip() or None)}]
        except AIError as exc:
            return [{"text": f"⚠️ {_esc(exc)}"}]
    if cmd == "/requests":
        return [{"text": _fmt_requests(user)}]
    if cmd == "/colors":
        return [{"text": _fmt_colors(user, rest)}]
    if cmd == "/cancel":
        return [{"text": f"Скасовано непідтверджених дій: {cancel_pending(chat_id)}"}]
    if cmd.startswith("/"):
        return [{"text": "Невідома команда. /help — що вмію."}]

    since = (datetime.now(timezone.utc) - timedelta(minutes=MEDIA_TTL_MIN)).replace(microsecond=0).isoformat()
    media = db.rows(db.q("SELECT * FROM tg_media WHERE chat_id=? AND used=0 AND created_at>=? ORDER BY id", (chat_id, since)))

    if not llm_ready():
        url = _URL.search(text)
        if url:  # a model link works without AI: the same import service, with confirmation
            try:
                act = prepare(user, chat_id, tg_id, "import_model_link", {"url": url.group(0)})
            except AIError as exc:
                return [{"text": f"⚠️ {_esc(exc)}"}]
            return [{"text": _esc(act["preview"]), "buttons": action_buttons(act["id"])}]
        return [{"text": f"🤖 AI-помічник {llm_status()}, тому звичайний текст{' і фото' if media else ''} я поки не розумію. "
                         "Доступні команди — /help. Посилання на модель можна надіслати й зараз."}]

    out = converse(user, chat_id, tg_id, transcript or text, media)
    if transcript:
        out.insert(0, {"text": f"🎙 Розпізнано: {_esc(transcript[:600])}"})
    if media:
        db.ex(f"UPDATE tg_media SET used=1 WHERE id IN ({','.join('?' * len(media))})", [m["id"] for m in media])
    return out


# ═════════════ the language model loop ═════════════
SYSTEM = """You are the shop-management assistant of PrinterOk, a Ukrainian 3D-printing shop, talking to its owner in a private Telegram chat.
Always answer in Ukrainian, briefly (Telegram message, no Markdown tables; plain text, short lines).

Rules:
- You can change the shop ONLY through the provided tools. Never claim something was changed unless a tool result says so.
- Write tools do not execute: they prepare an action and the owner confirms it with a button shown under your reply.
  After preparing, say in one line what is waiting for confirmation. Never say "done" for a prepared action.
- Resolve names first: use find_models / find_colors / find_products / get_drop to get ids. Search words in the nominative case
  ("дракон", not "драконів"). If several items match and it is unclear which one is meant, ask instead of guessing.
- For approximate product searches, a partial match (matched_words < query_words) is a suggestion.
  Ask the owner to identify the product before proposing any change if the match is partial or there are plausible alternatives.
- Never invent weights, prices, quantities, SKUs or dates. Take them only from the owner's words or from a photo label. If a required
  value is unknown, ask for it; optional unknown values are simply left out.
- "Актуальна партія" = the current drop (drop tools without drop_number use it).
- "Заплануй 20 червоних драконів" = drop_plan_color with stock_qty=20 in the current drop (unless the owner says consignment/reserve).
- Prices are in UAH (гривні). A colour surcharge for one model = add_colors_to_models with surcharge_uah; for every model = update_color.
- Photos the owner attached are listed with their URLs; use those exact URLs for product images or as photo_url of a receipt.
  Read spool labels carefully (material, manufacturer, colour name, article, net weight) and report what you could not read.
- You cannot do yet: Excel/documents, partner shops, sales/returns/payments for shops, finance reports. Say so plainly."""


def _client():
    if CLIENT_FACTORY is not None:
        return CLIENT_FACTORY()
    import anthropic
    return anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY, timeout=120.0)


def _transcribe_voice(audio: bytes, *, browser_recording: bool = False) -> str:
    audio_format = "ogg" if audio.startswith(b"OggS") else None
    if browser_recording and config.OPENAI_API_KEY:
        if audio.startswith(b"\x1a\x45\xdf\xa3"):
            audio_format = "webm"
        elif audio[4:8] == b"ftyp":
            audio_format = "mp4"
    if len(audio) > config.MAX_VOICE_BYTES or not audio_format:
        raise AIError("Непідтримуваний формат або розмір голосового запису")
    if config.OPENAI_API_KEY:
        boundary = secrets.token_hex(24)
        separator = f"--{boundary}\r\n".encode()
        fields = separator + b'Content-Disposition: form-data; name="model"\r\n\r\ngpt-transcribe\r\n'
        file_header = separator + (f'Content-Disposition: form-data; name="file"; filename="voice.{audio_format}"\r\n'
                                   f'Content-Type: audio/{audio_format}\r\n\r\n').encode()
        request = urllib.request.Request(
            "https://api.openai.com/v1/audio/transcriptions",
            data=fields + file_header + audio + f"\r\n--{boundary}--\r\n".encode(),
            headers={"Authorization": f"Bearer {config.OPENAI_API_KEY}",
                     "Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST",
        )
    else:
        request = urllib.request.Request(
            "https://openrouter.ai/api/v1/audio/transcriptions",
            data=json.dumps({"model": config.OPENROUTER_TRANSCRIPTION_MODEL, "language": "uk",
                             "input_audio": {"data": base64.b64encode(audio).decode("ascii"), "format": "ogg"}}).encode(),
            headers={"Authorization": f"Bearer {config.OPENROUTER_API_KEY}", "Content-Type": "application/json"},
            method="POST",
        )
    with urllib.request.urlopen(request, timeout=45) as response:
        result = json.load(response)
    text = result.get("text") if isinstance(result, dict) else None
    if not isinstance(text, str) or not text.strip():
        raise AIError("Порожня транскрипція")
    return text.strip()[:4000]


def shop_product_phrase(text: str) -> str | None:
    """Extract product words for suggestions only. The response cannot write stock."""
    try:
        response = _openrouter_message([{"role": "user", "content": text[:300]}],
            system="Return only product search words in Ukrainian, including its color if stated. Omit quantities and action words. Do not invent details.",
            tools_enabled=False)
        return next((block["text"].strip()[:160] for block in response.get("content", [])
                     if block.get("type") == "text" and block.get("text")), None)
    except (AIError, OSError, ValueError, KeyError):
        return None


def _openrouter_message(messages: list[dict], *, system: str = SYSTEM, tools_enabled: bool = True) -> dict:
    request = urllib.request.Request(
        "https://openrouter.ai/api/v1/messages",
        data=json.dumps({"model": config.OPENROUTER_MODEL, "max_tokens": 4096 if tools_enabled else 256,
                         "system": system, "messages": messages, **({"tools": tool_specs()} if tools_enabled else {})}).encode(),
        headers={"Authorization": f"Bearer {config.OPENROUTER_API_KEY}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=90) as response:
        message = json.load(response)
    if not isinstance(message, dict) or message.get("type") != "message":
        raise AIError("OpenRouter не повернув повідомлення")
    return message


def _history(chat_id) -> list[dict]:
    since = (datetime.now(timezone.utc) - timedelta(hours=12)).replace(microsecond=0).isoformat()
    rows = db.q("SELECT role, text FROM ai_chat WHERE chat_id=? AND created_at>=? ORDER BY id DESC LIMIT ?", (chat_id, since, HISTORY_TURNS * 2))
    msgs = [{"role": r["role"], "content": r["text"]} for r in reversed(rows)]
    while msgs and msgs[0]["role"] != "user":
        msgs.pop(0)
    return msgs


def _image_block(url: str) -> dict | None:
    if not url.startswith("/media/uploads/"):
        return None
    path = config.MEDIA_DIR / "uploads" / url.rsplit("/", 1)[1]
    if not path.is_file():
        return None
    ext = path.suffix.lower().lstrip(".")
    return {"type": "image", "source": {"type": "base64", "media_type": f"image/{catalog.IMAGE_EXT.get(ext, 'jpeg')}",
                                        "data": base64.standard_b64encode(path.read_bytes()).decode()}}


def _block_get(b, k):
    return b.get(k) if isinstance(b, dict) else getattr(b, k, None)


def converse(user: dict, chat_id, tg_id, text: str, media: list[dict]) -> list[dict]:
    content = [blk for m in media for blk in [_image_block(m["url"])] if blk]
    note = f"\n\n[Прикріплені фото: {', '.join(m['url'] for m in media)}]" if media else ""
    content.append({"type": "text", "text": f"[Сьогодні {datetime.now().date().isoformat()}]\n{text or '(без тексту)'}{note}"})
    messages = _history(chat_id) + [{"role": "user", "content": content}]
    actions: list[dict] = []
    final = ""
    try:
        use_openrouter = bool(config.OPENROUTER_API_KEY) and CLIENT_FACTORY is None
        client = None if use_openrouter else _client()
        for _ in range(MAX_LLM_STEPS):
            if use_openrouter:
                resp = _openrouter_message(messages)
            else:
                resp = client.beta.messages.create(
                    model=config.AI_MODEL, max_tokens=16000, system=SYSTEM, tools=tool_specs(), messages=messages,
                    output_config={"effort": config.AI_EFFORT}, cache_control={"type": "ephemeral"},
                    betas=["server-side-fallback-2026-07-01"], fallbacks="default")
            stop = _block_get(resp, "stop_reason")
            blocks = _block_get(resp, "content") or []
            if stop == "refusal":
                final = "AI відмовився обробляти цей запит. Спробуйте сформулювати інакше або скористайтеся адмінпанеллю."
                break
            if stop == "pause_turn":
                messages.append({"role": "assistant", "content": blocks})
                continue
            texts = [_block_get(b, "text") for b in blocks if _block_get(b, "type") == "text"]
            uses = [b for b in blocks if _block_get(b, "type") == "tool_use"]
            if stop != "tool_use" or not uses:
                final = "\n".join(t for t in texts if t).strip()
                if stop == "max_tokens":
                    final += "\n(відповідь обрізано)"
                break
            messages.append({"role": "assistant", "content": blocks})
            results = []
            for u in uses:
                name, args, uid = _block_get(u, "name"), _block_get(u, "input") or {}, _block_get(u, "id")
                try:
                    if not isinstance(args, dict):
                        raise AIError("некоректні аргументи")
                    if name in TOOLS and TOOLS[name]["write"]:
                        act = prepare(user, chat_id, tg_id, name, args)
                        actions.append(act)
                        out = {"status": "awaiting_owner_confirmation", "action_id": act["id"], "preview": act["preview"]}
                    else:
                        out = run_read(user, name, args)
                    results.append({"type": "tool_result", "tool_use_id": uid, "content": json.dumps(out, ensure_ascii=False, default=str)[:12000]})
                except (AIError, ValueError, KeyError, TypeError) as exc:
                    results.append({"type": "tool_result", "tool_use_id": uid, "content": f"Помилка: {exc}", "is_error": True})
            messages.append({"role": "user", "content": results})
        else:
            final = final or "Не вдалося завершити за кілька кроків — уточніть, будь ласка, запит."
    except Exception as exc:  # noqa: BLE001 — API/network failure must not lose the owner's message silently
        db.audit(user["id"], "telegram.ai_error", "telegram", chat_id, {"error": str(exc)[:300]}, "telegram")
        return [{"text": f"⚠️ AI-помічник зараз недоступний ({type(exc).__name__}). Команди /help працюють без нього."}] + \
            [{"text": _esc(a["preview"]), "buttons": action_buttons(a["id"])} for a in actions]
    final = final or ("Підготував дії — підтвердіть кнопками нижче." if actions else "Готово.")
    now = db.now()
    db.ex("INSERT INTO ai_chat(chat_id, role, text, created_at) VALUES (?,?,?,?)", (chat_id, "user", (text or "(фото)") + note, now))
    db.ex("INSERT INTO ai_chat(chat_id, role, text, created_at) VALUES (?,?,?,?)",
          (chat_id, "assistant", final + "".join(f"\n[дія №{a['id']}: {a['preview'].splitlines()[0]}]" for a in actions), now))
    return [{"text": _esc(final)}] + [{"text": _esc(a["preview"]), "buttons": action_buttons(a["id"])} for a in actions]
