"""PRINT DROP / «Актуальне» — production batches (TASK 6). Shared by the web admin API and the future Telegram AI Admin.

Owner: picks models, colours per model (from the central library), own quantities, prices, dates; publishes the drop.
Customers: order allowed colours of drop models (quantity per colour) while the drop is PUBLISHED and before the deadline.
Confirmed customer requests raise the plan automatically:

    TOTAL_PRINT_QTY = STOCK_QTY + CONSIGNMENT_QTY + CONFIRMED_WHOLESALE_QTY + CONFIRMED_RETAIL_QTY + RESERVE_QTY

- STOCK / CONSIGNMENT / RESERVE are the owner's numbers (drop_item_colors).
- CONFIRMED_* come from drop_orders, one row per request item (UNIQUE) → re-confirming never duplicates.
- Consignment shops do not order: a CONSIGNMENT request can't contain drop items. The owner plans CONSIGNMENT_QTY and later
  distributes the goods himself; handing goods to a shop is not a sale.
"""
from __future__ import annotations

import json
from datetime import date

from . import db, materials
from .materials import ColorError

STATUSES = {"DRAFT": "Чернетка", "PUBLISHED": "Приймає замовлення", "CLOSED": "Прийом закрито", "IN_PRODUCTION": "У виробництві",
            "DONE": "Виготовлено", "CANCELLED": "Скасовано"}
TRANSITIONS = {"DRAFT": {"PUBLISHED", "CANCELLED"}, "PUBLISHED": {"CLOSED", "IN_PRODUCTION", "CANCELLED"},
               "CLOSED": {"PUBLISHED", "IN_PRODUCTION", "CANCELLED"}, "IN_PRODUCTION": {"DONE"}, "DONE": set(), "CANCELLED": {"DRAFT"}}
PUBLIC_STATUSES = ("PUBLISHED", "CLOSED", "IN_PRODUCTION", "DONE")
# request statuses in which the owner has accepted the customer's order → counted in the plan
CONFIRMED_REQUEST_STATUSES = {"ACCEPTED", "PRICING", "PRICED", "AGREED", "IN_PRODUCTION", "READY"}


class DropError(ColorError):
    """Subclass of PricingError (via ColorError): the pricing pipeline refuses the estimate / request."""


def label(d: dict) -> str:
    return f"Партія №{int(d['number']):03d}"


def today() -> str:
    return date.today().isoformat()


def _drop(did: int) -> dict:
    d = db.row(db.q1("SELECT * FROM drops WHERE id=?", (did,)))
    if not d:
        raise DropError("Партію не знайдено")
    return d


def _item(iid: int) -> dict:
    it = db.row(db.q1("SELECT * FROM drop_items WHERE id=?", (iid,)))
    if not it:
        raise DropError("Позицію партії не знайдено")
    return it


def accepting(d: dict) -> tuple[bool, str]:
    if d["status"] != "PUBLISHED":
        return False, f"прийом замовлень закрито ({STATUSES[d['status']].lower()})"
    if d.get("order_deadline") and today() > d["order_deadline"]:
        return False, f"термін прийому замовлень минув {d['order_deadline']}"
    return True, ""


def _valid_date(v, name):
    if v in (None, ""):
        return None
    try:
        return date.fromisoformat(str(v)).isoformat()
    except ValueError as exc:
        raise DropError(f"{name}: дата має бути у форматі РРРР-ММ-ДД") from exc


# ───────────── owner: drops ─────────────
def create_drop(user_id, *, title: str, description=None, order_deadline=None, production_date=None, ready_date=None, source="web") -> dict:
    if not (title or "").strip():
        raise DropError("Назва партії обов'язкова")
    with db.tx():
        n = db.q1("SELECT COALESCE(MAX(number),0)+1 n FROM drops")["n"]
        now = db.now()
        did = db.ex("""INSERT INTO drops(number, title, description, status, order_deadline, production_date, ready_date, created_by, created_at, updated_at)
                       VALUES (?,?,?,'DRAFT',?,?,?,?,?,?)""",
                    (n, title.strip()[:120], description, _valid_date(order_deadline, "Термін прийому"), _valid_date(production_date, "Дата друку"),
                     _valid_date(ready_date, "Дата готовності"), user_id, now, now))
        db.audit(user_id, "drop.create", "drops", did, {"number": n}, source)
    return _drop(did)


def update_drop(user_id, did: int, fields: dict, source="web") -> dict:
    _drop(did)
    sets = {}
    if "title" in fields:
        if not (fields["title"] or "").strip():
            raise DropError("Назва партії обов'язкова")
        sets["title"] = fields["title"].strip()[:120]
    if "description" in fields:
        sets["description"] = (fields["description"] or "")[:4000] or None
    for k, n in (("order_deadline", "Термін прийому"), ("production_date", "Дата друку"), ("ready_date", "Дата готовності")):
        if k in fields:
            sets[k] = _valid_date(fields[k], n)
    if "cover_url" in fields:
        from .catalog import validate_images
        sets["cover_url"] = validate_images([fields["cover_url"]])[0] if fields["cover_url"] else None
    if sets:
        with db.tx():
            db.ex(f"UPDATE drops SET {', '.join(f'{k}=?' for k in sets)}, updated_at=? WHERE id=?", [*sets.values(), db.now(), did])
            db.audit(user_id, "drop.update", "drops", did, sets, source)
    return _drop(did)


def set_status(user_id, did: int, to: str, source="web") -> dict:
    d = _drop(did)
    if to not in STATUSES:
        raise DropError("Невідомий статус")
    if to == d["status"]:
        return d
    if to not in TRANSITIONS[d["status"]]:
        raise DropError(f"Перехід «{STATUSES[d['status']]}» → «{STATUSES[to]}» недоступний")
    if to == "PUBLISHED":
        ready = db.q1("""SELECT COUNT(*) c FROM drop_items i JOIN drop_item_colors c ON c.drop_item_id=i.id
                         WHERE i.drop_id=? AND i.is_active=1 AND c.is_active=1""", (did,))["c"]
        if not ready:
            raise DropError("Додайте хоча б одну модель з кольором перед публікацією")
        if d["order_deadline"] and d["order_deadline"] < today():
            raise DropError("Термін прийому замовлень уже минув — змініть дату")
    with db.tx():
        db.ex("UPDATE drops SET status=?, updated_at=?" + (", published_at=COALESCE(published_at, ?)" if to == "PUBLISHED" else "")
              + " WHERE id=?", (to, db.now(), *([db.now()] if to == "PUBLISHED" else []), did))
        db.audit(user_id, "drop.status", "drops", did, {"from": d["status"], "to": to}, source)
    return _drop(did)


def add_item(user_id, did: int, model_id: int, *, colors_from: str = "palette",
             color_ids: list[int] | None = None, source="web") -> dict:
    """Add the model with manually selected colors, a copied set, or an empty set."""
    if colors_from == "manual" and not color_ids:
        raise DropError("Оберіть хоча б один колір філаменту")
    _drop(did)
    if not db.q1("SELECT 1 FROM external_models WHERE id=?", (model_id,)):
        raise DropError("Модель не знайдено")
    if db.q1("SELECT 1 FROM drop_items WHERE drop_id=? AND model_id=?", (did, model_id)):
        raise DropError("Ця модель уже є в партії")
    with db.tx():
        now = db.now()
        srt = db.q1("SELECT COALESCE(MAX(sort),0)+1 s FROM drop_items WHERE drop_id=?", (did,))["s"]
        prev = db.row(db.q1("""SELECT i.* FROM drop_items i JOIN drops d ON d.id=i.drop_id WHERE i.model_id=? AND i.drop_id<>?
                               AND d.status<>'CANCELLED' ORDER BY d.number DESC LIMIT 1""", (model_id, did)))
        iid = db.ex("""INSERT INTO drop_items(drop_id, model_id, price_retail_kop, price_wholesale_kop, wholesale_min_qty, sort, created_at, updated_at)
                       VALUES (?,?,?,?,?,?,?,?)""",
                    (did, model_id, *((prev["price_retail_kop"], prev["price_wholesale_kop"], prev["wholesale_min_qty"])
                                      if prev and colors_from == "previous" else (None, None, None)), srt, now, now))
        entries = []
        if colors_from == "manual":
            for cid in dict.fromkeys(color_ids or []):
                if not materials._color(cid)["is_active"]:
                    raise DropError("Оберіть активний колір з бібліотеки")
                entries.append({"color_id": cid})
        elif colors_from == "palette":
            entries = [{"color_id": e["color_id"], "surcharge_kop": e["surcharge_kop"]} for e in materials.palette(model_id) if e["is_active"]]
        elif colors_from == "previous":
            if not prev:
                raise DropError("Цієї моделі не було в попередніх партіях")
            entries = [{"color_id": r["color_id"], "surcharge_kop": r["surcharge_kop"], "stock_qty": r["stock_qty"],
                        "consignment_qty": r["consignment_qty"], "reserve_qty": r["reserve_qty"]}
                       for r in db.q("SELECT * FROM drop_item_colors WHERE drop_item_id=? AND is_active=1 ORDER BY sort", (prev["id"],))]
        if entries:
            set_item_colors(user_id, iid, entries, allow_incompatible=colors_from != "manual", source=source)
        db.audit(user_id, "drop.item.add", "drops", did, {"model_id": model_id, "colors_from": colors_from}, source)
    return _item(iid)


def update_item(user_id, iid: int, fields: dict, source="web") -> dict:
    it = _item(iid)
    sets = {}
    for k in ("price_retail_kop", "price_wholesale_kop"):
        if k in fields:
            v = fields[k]
            if v is not None and int(v) <= 0:
                raise DropError("Ціна має бути > 0")
            sets[k] = v
    if "wholesale_min_qty" in fields:
        v = fields["wholesale_min_qty"]
        if v is not None and int(v) < 2:
            raise DropError("Опт — від 2 шт.")
        sets["wholesale_min_qty"] = v
    if "is_active" in fields:
        sets["is_active"] = int(bool(fields["is_active"]))
    merged = {**it, **sets}
    if (merged["price_wholesale_kop"] is None) != (merged["wholesale_min_qty"] is None):
        raise DropError("Для оптової ціни вкажіть і ціну, і мінімальну кількість")
    if sets:
        with db.tx():
            db.ex(f"UPDATE drop_items SET {', '.join(f'{k}=?' for k in sets)}, updated_at=? WHERE id=?", [*sets.values(), db.now(), iid])
            db.audit(user_id, "drop.item.update", "drop_items", iid, sets, source)
    return _item(iid)


def set_item_colors(user_id, iid: int, entries: list[dict], *, allow_incompatible=False, source="web") -> None:
    """Replace the colour list of a drop item. entries: [{color_id, stock_qty, consignment_qty, reserve_qty, surcharge_kop?, is_active?}].
    Colours left out are deactivated (kept: confirmed orders may reference them)."""
    it = _item(iid)
    mm = materials.model_material(it["model_id"])
    seen = []
    with db.tx():
        for i, e in enumerate(entries):
            c = materials._color(int(e["color_id"]))
            if c["id"] in seen:
                continue
            seen.append(c["id"])
            if not allow_incompatible and not materials.compatible(c["material_code"], mm):
                raise DropError(f"Колір «{c['name']}» ({c['material_code']}) несумісний з матеріалом моделі ({mm})")
            q = {k: int(e.get(k) or 0) for k in ("stock_qty", "consignment_qty", "reserve_qty")}
            if any(v < 0 or v > 1_000_000 for v in q.values()):
                raise DropError("Кількість має бути від 0")
            sur = e.get("surcharge_kop")
            if sur is not None and int(sur) < 0:
                raise DropError("Доплата не може бути від'ємною")
            active = int(e.get("is_active", True))
            if db.q1("SELECT 1 FROM drop_item_colors WHERE drop_item_id=? AND color_id=?", (iid, c["id"])):
                db.ex("""UPDATE drop_item_colors SET stock_qty=?, consignment_qty=?, reserve_qty=?, surcharge_kop=?, is_active=?, sort=?
                         WHERE drop_item_id=? AND color_id=?""", (*q.values(), sur, active, i, iid, c["id"]))
            else:
                db.ex("""INSERT INTO drop_item_colors(drop_item_id, color_id, stock_qty, consignment_qty, reserve_qty, surcharge_kop, is_active, sort)
                         VALUES (?,?,?,?,?,?,?,?)""", (iid, c["id"], *q.values(), sur, active, i))
        if seen:
            db.ex(f"UPDATE drop_item_colors SET is_active=0 WHERE drop_item_id=? AND color_id NOT IN ({','.join('?' * len(seen))})", (iid, *seen))
        else:
            db.ex("UPDATE drop_item_colors SET is_active=0 WHERE drop_item_id=?", (iid,))
        db.audit(user_id, "drop.item.colors", "drop_items", iid, {"colors": seen}, source)


def plan_color(user_id, iid: int, color_id: int, *, stock_qty=None, consignment_qty=None, reserve_qty=None, source="web") -> dict:
    """Change the owner's quantities for one colour (adds the colour if needed). For Telegram: «заплануй 20 червоних драконів»."""
    rows = [db.row(r) for r in db.q("SELECT * FROM drop_item_colors WHERE drop_item_id=? AND is_active=1 ORDER BY sort", (iid,))]
    entries = [{k: r[k] for k in ("color_id", "stock_qty", "consignment_qty", "reserve_qty", "surcharge_kop")} for r in rows]
    e = next((x for x in entries if x["color_id"] == color_id), None)
    if not e:
        e = {"color_id": color_id, "stock_qty": 0, "consignment_qty": 0, "reserve_qty": 0, "surcharge_kop": None}
        entries.append(e)
    for k, v in (("stock_qty", stock_qty), ("consignment_qty", consignment_qty), ("reserve_qty", reserve_qty)):
        if v is not None:
            e[k] = int(v)
    set_item_colors(user_id, iid, entries, source=source)
    return next(r for r in item_plan(iid) if r["color_id"] == color_id)


def copy_drop(user_id, src_id: int, *, title: str | None = None, source="web") -> dict:
    """New DRAFT drop with the same models, prices, colours and the owner's quantities (customer orders are not copied)."""
    src = _drop(src_id)
    with db.tx():
        d = create_drop(user_id, title=title or f"{src['title']} (копія)", description=src["description"], source=source)
        db.ex("UPDATE drops SET copied_from_id=?, cover_url=? WHERE id=?", (src_id, src["cover_url"], d["id"]))
        now = db.now()
        for it in db.rows(db.q("SELECT * FROM drop_items WHERE drop_id=? ORDER BY sort", (src_id,))):
            iid = db.ex("""INSERT INTO drop_items(drop_id, model_id, price_retail_kop, price_wholesale_kop, wholesale_min_qty, is_active, sort, created_at, updated_at)
                           VALUES (?,?,?,?,?,?,?,?,?)""", (d["id"], it["model_id"], it["price_retail_kop"], it["price_wholesale_kop"],
                                                         it["wholesale_min_qty"], it["is_active"], it["sort"], now, now))
            db.ex("""INSERT INTO drop_item_colors(drop_item_id, color_id, stock_qty, consignment_qty, reserve_qty, surcharge_kop, is_active, sort)
                     SELECT ?, color_id, stock_qty, consignment_qty, reserve_qty, surcharge_kop, is_active, sort FROM drop_item_colors WHERE drop_item_id=?""",
                  (iid, it["id"]))
        db.audit(user_id, "drop.copy", "drops", d["id"], {"from": src_id}, source)
    return _drop(d["id"])


# ───────────── plan ─────────────
def item_plan(iid: int) -> list[dict]:
    out = []
    for r in db.rows(db.q("""SELECT dc.*, c.name, c.hex, c.gradient_json, c.material_code, c.manufacturer, c.effect, c.surcharge_kop color_surcharge_kop,
                                    c.is_active color_active, c.allow_without_stock
                             FROM drop_item_colors dc JOIN colors c ON c.id=dc.color_id WHERE dc.drop_item_id=? ORDER BY dc.sort, dc.id""", (iid,))):
        agg = {x["k"]: x["q"] for x in db.q("""SELECT channel || ':' || status k, SUM(qty) q FROM drop_orders WHERE drop_item_color_id=?
                                              GROUP BY channel, status""", (r["id"],))}
        r["confirmed_retail_qty"] = agg.get("RETAIL:CONFIRMED", 0)
        r["confirmed_wholesale_qty"] = agg.get("WHOLESALE:CONFIRMED", 0)
        r["pending_qty"] = agg.get("RETAIL:PENDING", 0) + agg.get("WHOLESALE:PENDING", 0)
        r["total_print_qty"] = (r["stock_qty"] + r["consignment_qty"] + r["confirmed_wholesale_qty"] + r["confirmed_retail_qty"]
                                + r["reserve_qty"]) if r["is_active"] or r["confirmed_retail_qty"] or r["confirmed_wholesale_qty"] else 0
        ok, why = materials.availability({"id": r["color_id"], "is_active": r["color_active"], "material_code": r["material_code"],
                                          "allow_without_stock": r["allow_without_stock"]})
        r["available"], r["unavailable_reason"] = ok, why
        r["effective_surcharge_kop"] = r["surcharge_kop"] if r["surcharge_kop"] is not None else r["color_surcharge_kop"]
        r["effect_label"] = materials.EFFECTS.get(r["effect"], r["effect"])
        out.append(r)
    return out


def _grams_per_unit(model_id: int):
    p = db.q1("SELECT weight_g, support_weight_g FROM model_print_profiles WHERE model_id=? AND is_default=1 ORDER BY id DESC LIMIT 1", (model_id,))
    if not p or not p["weight_g"]:
        return None
    return float(p["weight_g"]) + float(p["support_weight_g"] or 0)


def admin_view(did: int) -> dict:
    d = _drop(did)
    d["label"], d["status_label"] = label(d), STATUSES[d["status"]]
    d["accepting"], d["accepting_reason"] = accepting(d)
    d["transitions"] = sorted(TRANSITIONS[d["status"]])
    totals = dict.fromkeys(("stock_qty", "consignment_qty", "confirmed_wholesale_qty", "confirmed_retail_qty", "reserve_qty", "total_print_qty", "pending_qty"), 0)
    need: dict[int, dict] = {}
    items = []
    for it in db.rows(db.q("""SELECT i.*, m.title, m.provider_id, m.external_id FROM drop_items i JOIN external_models m ON m.id=i.model_id
                              WHERE i.drop_id=? ORDER BY i.sort, i.id""", (did,))):
        it["colors"] = item_plan(it["id"])
        it["model_material"] = materials.model_material(it["model_id"])
        gpu = _grams_per_unit(it["model_id"])
        it["grams_per_unit"] = gpu
        for c in it["colors"]:
            for k in totals:
                totals[k] += c[k]
            n = need.setdefault(c["color_id"], {"color_id": c["color_id"], "name": c["name"], "hex": c["hex"], "gradient": c["gradient"],
                                                "material_code": c["material_code"], "need_g": 0.0, "unknown_models": []})
            if c["total_print_qty"]:
                if gpu is None:
                    n["unknown_models"].append(it["title"])
                else:
                    n["need_g"] += gpu * c["total_print_qty"]
        items.append(it)
    for n in need.values():
        st = materials.stock(n["color_id"])
        n["stock"] = st
        n["need_g"] = round(n["need_g"], 1)
        n["shortage_g"] = round(max(0.0, n["need_g"] - st["remaining_g"]), 1) if not st["unknown_weight_spools"] else None
    d["items"], d["totals"] = items, totals
    d["material_need"] = [n for n in need.values() if n["need_g"] or n["unknown_models"]]
    d["orders"] = db.rows(db.q("""SELECT o.*, q.number request_number, q.status request_status, q.contact_name, i.drop_id, c.name color_name, m.title
                                  FROM drop_orders o JOIN drop_item_colors dc ON dc.id=o.drop_item_color_id JOIN drop_items i ON i.id=dc.drop_item_id
                                  JOIN colors c ON c.id=dc.color_id JOIN external_models m ON m.id=i.model_id JOIN quote_requests q ON q.id=o.request_id
                                  WHERE i.drop_id=? ORDER BY o.id DESC""", (did,)))
    return d


def list_admin() -> list[dict]:
    out = []
    for d in db.rows(db.q("SELECT * FROM drops ORDER BY number DESC")):
        v = admin_view(d["id"])
        out.append({k: v[k] for k in ("id", "number", "label", "title", "status", "status_label", "order_deadline", "ready_date", "totals",
                                      "accepting")} | {"items_count": len(v["items"])})
    return out


# ───────────── customers ─────────────
def customer_colors(iid: int, cooperation_type: str | None = None) -> list[dict]:
    it = _item(iid)
    mm = materials.model_material(it["model_id"])
    out = []
    for r in item_plan(iid):
        if r["is_active"] and r["available"] and materials.compatible(r["material_code"], mm):
            out.append({"id": r["color_id"], "name": r["name"], "hex": r["hex"], "gradient": r["gradient"], "material_code": r["material_code"],
                        "manufacturer": r["manufacturer"], "effect": r["effect"], "effect_label": r["effect_label"],
                        "surcharge_kop": r["effective_surcharge_kop"] or 0})
    return out


def public_list() -> list[dict]:
    from . import providers
    out = []
    for d in db.rows(db.q(f"SELECT * FROM drops WHERE status IN ({','.join('?' * len(PUBLIC_STATUSES))}) ORDER BY number DESC", PUBLIC_STATUSES)):
        items = db.rows(db.q("""SELECT i.id, m.* FROM drop_items i JOIN external_models m ON m.id=i.model_id
                                WHERE i.drop_id=? AND i.is_active=1 ORDER BY i.sort, i.id""", (d["id"],)))
        cover = d["cover_url"]
        if not cover:
            cover = next((providers.public_model(m)["images"][0] for m in items if providers.public_model(m)["images"]), None)
        ok, why = accepting(d)
        out.append({"number": d["number"], "label": label(d), "title": d["title"], "description": d["description"], "status": d["status"],
                    "status_label": STATUSES[d["status"]], "order_deadline": d["order_deadline"], "ready_date": d["ready_date"],
                    "cover": cover, "items_count": len(items), "accepting": ok, "accepting_reason": why})
    return out


def public_drop(number: int, user_id: int | None = None) -> dict:
    from . import providers
    d = db.row(db.q1(f"SELECT * FROM drops WHERE number=? AND status IN ({','.join('?' * len(PUBLIC_STATUSES))})", (number, *PUBLIC_STATUSES)))
    if not d:
        raise DropError("Партію не знайдено")
    ok, why = accepting(d)
    items = []
    for it in db.rows(db.q("SELECT * FROM drop_items WHERE drop_id=? AND is_active=1 ORDER BY sort, id", (d["id"],))):
        m = db.row(db.q1("SELECT * FROM external_models WHERE id=?", (it["model_id"],)))
        pm = providers.public_model(m)
        ordered = db.q1("""SELECT COALESCE(SUM(o.qty),0) q FROM drop_orders o JOIN drop_item_colors dc ON dc.id=o.drop_item_color_id
                           WHERE dc.drop_item_id=? AND o.status='CONFIRMED'""", (it["id"],))["q"]
        items.append({"id": it["id"], "model_id": m["id"], "title": m["title"], "description": m["description"], "images": pm["images"],
                      "provider_id": m["provider_id"], "external_id": m["external_id"], "categories": pm.get("categories"),
                      "price_retail_kop": it["price_retail_kop"], "price_wholesale_kop": it["price_wholesale_kop"],
                      "wholesale_min_qty": it["wholesale_min_qty"], "colors": customer_colors(it["id"]), "ordered_qty": ordered,
                      "likes": db.q1("SELECT COUNT(*) c FROM favorites WHERE model_id=?", (m["id"],))["c"],
                      "is_favorite": bool(user_id and db.q1("SELECT 1 FROM favorites WHERE user_id=? AND model_id=?", (user_id, m["id"])))})
    return {"number": d["number"], "label": label(d), "title": d["title"], "description": d["description"], "status": d["status"],
            "status_label": STATUSES[d["status"]], "order_deadline": d["order_deadline"], "production_date": d["production_date"],
            "ready_date": d["ready_date"], "cover": d["cover_url"], "accepting": ok, "accepting_reason": why, "items": items}


def resolve_order(drop_item_id, model_id: int, color_id, cooperation_type: str | None, *, strict: bool) -> dict:
    """Server gate for ordering from a drop (every estimate, cart line and request).
    Returns {"item", "drop", "color"(resolved or None)} or raises DropError."""
    try:
        it = _item(int(drop_item_id))
    except (TypeError, ValueError) as exc:
        raise DropError("Некоректна позиція партії") from exc
    if it["model_id"] != model_id or not it["is_active"]:
        raise DropError("Ця модель не входить до партії")
    d = _drop(it["drop_id"])
    if d["status"] not in PUBLIC_STATUSES:
        raise DropError("Партію не знайдено")
    ok, why = accepting(d)
    if not ok:
        raise DropError(f"{label(d)}: {why}")
    if cooperation_type == "CONSIGNMENT":
        raise DropError("Магазини під реалізацію не оформлюють замовлення в партії — товар розподіляє власник")
    if color_id in (None, ""):
        if strict:
            raise DropError("Оберіть колір для позиції партії")
        return {"item": it, "drop": d, "color": None}
    try:
        cid = int(color_id)
    except (TypeError, ValueError) as exc:
        raise DropError("Некоректний колір") from exc
    r = next((x for x in item_plan(it["id"]) if x["color_id"] == cid), None)
    if not r or not r["is_active"]:
        raise DropError("Цей колір недоступний для моделі в партії")
    if not materials.compatible(r["material_code"], materials.model_material(model_id)):
        raise DropError("Колір несумісний з матеріалом моделі")
    if not r["available"]:
        raise DropError(f"Колір «{r['name']}» зараз недоступний: {r['unavailable_reason']}")
    color = {"id": cid, "name": r["name"], "material_code": r["material_code"], "surcharge_kop": int(r["effective_surcharge_kop"] or 0),
             "price_coef": db.q1("SELECT price_coef FROM colors WHERE id=?", (cid,))["price_coef"] or "1"}
    return {"item": it, "drop": d, "color": color}


def sync_request(rid: int) -> None:
    """Idempotent: mirror a request's drop items into drop_orders according to the request status.
    Called on every request status change (and safe to call any number of times)."""
    q = db.q1("SELECT id, status, cooperation_type FROM quote_requests WHERE id=?", (rid,))
    if not q:
        return
    status = "CONFIRMED" if q["status"] in CONFIRMED_REQUEST_STATUSES else "CANCELLED" if q["status"] == "CANCELLED" else "PENDING"
    channel = "WHOLESALE" if q["cooperation_type"] in ("WHOLESALE", "PARTNER") else "RETAIL"
    now = db.now()
    for it in db.q("SELECT id, qty, options_json FROM quote_request_items WHERE request_id=?", (rid,)):
        o = json.loads(it["options_json"] or "{}")
        if not o.get("drop_item_id") or not o.get("color_id"):
            continue
        dc = db.q1("SELECT id FROM drop_item_colors WHERE drop_item_id=? AND color_id=?", (o["drop_item_id"], o["color_id"]))
        if not dc:
            continue
        db.ex("""INSERT INTO drop_orders(drop_item_color_id, request_id, request_item_id, channel, qty, status, created_at, updated_at)
                 VALUES (?,?,?,?,?,?,?,?)
                 ON CONFLICT(request_item_id) DO UPDATE SET qty=excluded.qty, status=excluded.status, channel=excluded.channel,
                   drop_item_color_id=excluded.drop_item_color_id, updated_at=excluded.updated_at""",
              (dc["id"], rid, it["id"], channel, it["qty"], status, now, now))


def sync_all(did: int | None = None) -> int:
    rids = [r["id"] for r in db.q("SELECT id FROM quote_requests")]
    with db.tx():
        for rid in rids:
            sync_request(rid)
    return len(rids)
