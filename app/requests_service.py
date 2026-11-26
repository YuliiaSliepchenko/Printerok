"""Unified print/quote requests: cart → request with financial snapshot → pricing → offer → acceptance → production."""
from __future__ import annotations

from . import db, drops, licenses, pricing_service
from .money import fmt_uah
from .pricing import PricingError

STATUSES = {
    "NEW": "Нова",
    "ACCEPTED": "Прийнята",
    "PRICING": "На прорахунку",
    "NEEDS_CLARIFICATION": "Потрібне уточнення",
    "PRICED": "Пропозицію надіслано",
    "AGREED": "Погоджено клієнтом",
    "IN_PRODUCTION": "У виробництві",
    "READY": "Готово",
    "CANCELLED": "Скасовано",
}

TRANSITIONS = {
    "NEW": {"ACCEPTED", "PRICING", "NEEDS_CLARIFICATION", "CANCELLED"},
    "ACCEPTED": {"PRICING", "NEEDS_CLARIFICATION", "CANCELLED"},
    "PRICING": {"NEEDS_CLARIFICATION", "ACCEPTED", "CANCELLED"},
    "NEEDS_CLARIFICATION": {"PRICING", "ACCEPTED", "CANCELLED"},
    "PRICED": {"PRICING", "NEEDS_CLARIFICATION", "CANCELLED"},      # → AGREED only via customer acceptance
    "AGREED": {"IN_PRODUCTION", "CANCELLED"},
    "IN_PRODUCTION": {"READY"},
    "READY": set(),
    "CANCELLED": set(),
}

ROLE_TARGETS = {
    "admin": set(STATUSES),
    "supplier": {"PRICING", "NEEDS_CLARIFICATION", "IN_PRODUCTION", "READY"},
    "customer": {"CANCELLED"},
}

COOPERATION = {"RETAIL": "Роздріб", "WHOLESALE": "Опт", "CONSIGNMENT": "Реалізація", "PARTNER": "Партнер"}
CUSTOMER_TYPES = {"RETAIL": "Приватний клієнт", "BUSINESS": "Бізнес / магазин", "WHOLESALE": "Оптовий клієнт", "PARTNER": "Партнер"}


class RequestError(ValueError):
    pass


def _item_title_image(it: dict) -> tuple[str, str | None, str | None, str | None, str | None]:
    """title, image_url (only permitted), provider_id, source_url, license_status"""
    if it["item_type"] == "READY_PRODUCT":
        p = db.row(db.q1("SELECT * FROM products WHERE id=?", (it["product_id"],)))
        if not p:
            raise RequestError("Товар більше недоступний")
        imgs = p.get("images") or []
        return p["title"], (imgs[0] if imgs else None), "3dhub", None, None
    if it["item_type"] == "EXTERNAL_MODEL":
        m = db.row(db.q1("SELECT * FROM external_models WHERE id=?", (it["model_id"],)))
        if not m:
            raise RequestError("Модель більше недоступна")
        img = None
        if m["image_usage_permission"] == "ALLOWED":
            r = db.q1("SELECT url FROM external_model_images WHERE model_id=? AND usage_permission!='NOT_ALLOWED' ORDER BY sort, id LIMIT 1", (m["id"],))
            img = r["url"] if r else None
        lic = licenses.effective(pricing_service.current_license(m["id"]))
        return m["title"], img, m["provider_id"], m["source_url"], lic["status"]
    if it["item_type"] == "CUSTOMER_UPLOADED_MODEL":
        return it.get("title") or "Власна модель клієнта", None, "upload", None, "CUSTOMER_DECLARED"
    return it.get("title") or "Індивідуальне замовлення", None, "custom", None, None


def submit(user: dict, data: dict, explicit_items: list[dict] | None = None) -> dict:
    """Creates a request from the cart, or from explicit items (e.g. 'request manual quote' for one model)."""
    cart = db.q1("SELECT id FROM carts WHERE user_id=?", (user["id"],))
    if explicit_items is not None:
        items, cart = explicit_items, None
    else:
        items = db.rows(db.q("SELECT * FROM cart_items WHERE cart_id=? ORDER BY id", (cart["id"],))) if cart else []
    if not items:
        raise RequestError("Кошик заявки порожній")
    name = (data.get("contact_name") or user.get("name") or "").strip()[:120]
    phone = (data.get("contact_phone") or "").strip()[:40]
    email = (data.get("contact_email") or "").strip()[:120]
    tg = (data.get("contact_telegram") or "").strip()[:60]
    if not name or name == "Гість":
        raise RequestError("Вкажіть ім'я")
    if not (phone or email or tg):
        raise RequestError("Вкажіть телефон, e-mail або Telegram для зв'язку")
    coop = data.get("cooperation_type") or "RETAIL"
    ctype = data.get("customer_type") or "RETAIL"
    purpose = data.get("purpose") or ("RESALE" if coop in ("WHOLESALE", "CONSIGNMENT", "PARTNER") else "PERSONAL")
    if coop not in COOPERATION or ctype not in CUSTOMER_TYPES or purpose not in ("PERSONAL", "RESALE"):
        raise RequestError("Некоректний тип співпраці / клієнта / мети")

    settings = pricing_service.current_version()["settings"]
    with db.tx():
        now = db.now()
        rid = db.ex("""INSERT INTO quote_requests(number, user_id, contact_name, contact_phone, contact_email, contact_telegram,
                       customer_type, cooperation_type, purpose, desired_date, comment, status, min_order_kop, created_at, updated_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    ("tmp", user["id"], name, phone, email, tg, ctype, coop, purpose, (data.get("desired_date") or None),
                     (data.get("comment") or "")[:2000] or None, "NEW", int(settings["min_order_kop"]), now, now))
        number = str(100 + rid)
        db.ex("UPDATE quote_requests SET number=? WHERE id=?", (number, rid))
        known, unpriced, snap_items = 0, 0, []
        for pos, it in enumerate(items, 1):
            title, image, provider, source_url, lic_status = _item_title_image(it)
            uploads = it.get("upload_ids") or []
            try:
                est = pricing_service.run_estimate(item_type=it["item_type"], qty=it["qty"], options=it.get("options") or {},
                                                   user_id=user["id"], model_id=it.get("model_id"), product_id=it.get("product_id"),
                                                   upload_ids=uploads, purpose=purpose, cooperation_type=coop, strict_color=True)
            except PricingError as exc:
                raise RequestError(f"Позиція {pos}: {exc}") from exc
            unit, total = est["unit_price_kop"], est["total_price_kop"]
            if total is None:
                unpriced += 1
            else:
                known += total
            iid = db.ex("""INSERT INTO quote_request_items(request_id, position, item_type, product_id, model_id, upload_ids_json, title,
                           image_url, provider_id, source_url, qty, options_json, comment, license_status, preliminary_unit_kop,
                           preliminary_total_kop, accuracy, preliminary_accuracy, pricing_mode, pricing_version_id, estimate_id)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (rid, pos, it["item_type"], it.get("product_id"), it.get("model_id"), db.j(uploads), title, image, provider, source_url,
                         it["qty"], db.j(est["options"]), it.get("comment"), lic_status, unit, total, est["accuracy"], est["accuracy"],
                         est["mode"], est["pricing_version_id"], est["estimate_id"]))
            snap_items.append({"item_id": iid, "position": pos, "type": it["item_type"], "title": title, "qty": it["qty"],
                               "product_id": it.get("product_id"), "model_id": it.get("model_id"),
                               "unit_kop": unit, "total_kop": total, "accuracy": est["accuracy"], "mode": est["mode"],
                               "pricing_version": est["pricing_version"], "estimate_id": est["estimate_id"],
                               "options": est["options"], "license_status": lic_status})
        snapshot = {"created_at": now, "pricing_version_id": pricing_service.current_version()["id"], "items": snap_items,
                    "known_total_kop": known, "unpriced_count": unpriced, "min_order_kop": int(settings["min_order_kop"]),
                    "note": "Невідомі ціни не включені в суму і не прирівнюються до нуля"}
        db.ex("UPDATE quote_requests SET known_total_kop=?, unpriced_count=?, snapshot_json=? WHERE id=?",
              (known, unpriced, db.j(snapshot), rid))
        db.ex("INSERT INTO request_status_history(request_id, from_status, to_status, actor_user_id, source, created_at) VALUES (?,?,?,?,?,?)",
              (rid, None, "NEW", user["id"], "web", now))
        if user.get("is_guest") or not user.get("phone"):
            db.ex("UPDATE users SET name=?, phone=COALESCE(NULLIF(?,''), phone), telegram=COALESCE(NULLIF(?,''), telegram) WHERE id=?",
                  (name, phone, tg, user["id"]))
        drops.sync_request(rid)  # drop lines become PENDING demand until the owner confirms the request
        if cart is not None:
            db.ex("DELETE FROM cart_items WHERE cart_id=?", (cart["id"],))
        db.audit(user["id"], "request.submit", "quote_requests", rid, {"number": number, "known_total_kop": known, "unpriced": unpriced})
    return get_request(rid)


def get_request(rid: int) -> dict:
    r = db.row(db.q1("SELECT * FROM quote_requests WHERE id=?", (rid,)))
    if not r:
        raise RequestError("Заявку не знайдено")
    r["items"] = db.rows(db.q("SELECT * FROM quote_request_items WHERE request_id=? ORDER BY position", (rid,)))
    r["status_label"] = STATUSES.get(r["status"], r["status"])
    r["history"] = db.rows(db.q("SELECT * FROM request_status_history WHERE request_id=? ORDER BY id", (rid,)))
    r["quote_versions"] = db.rows(db.q("SELECT * FROM quote_versions WHERE request_id=? ORDER BY version", (rid,)))
    r["supplier_quotes"] = db.rows(db.q("SELECT * FROM supplier_quotes WHERE request_id=? ORDER BY id", (rid,)))
    r["confirmed_total_kop"] = (sum(i["confirmed_total_kop"] for i in r["items"])
                                if r["items"] and all(i["confirmed_total_kop"] is not None for i in r["items"]) else None)
    return r


def by_number_or_id(ref: str | int) -> dict:
    r = db.q1("SELECT id FROM quote_requests WHERE number=? OR id=?", (str(ref), int(ref) if str(ref).isdigit() else -1))
    if not r:
        raise RequestError("Заявку не знайдено")
    return get_request(r["id"])


def for_customer(r: dict) -> dict:
    """Customer view: no supplier cost, no internal estimates breakdown."""
    out = {k: v for k, v in r.items() if k not in ("supplier_quotes", "assigned_supplier_id", "telegram_message_id")}
    out["items"] = [{k: v for k, v in i.items() if k != "supplier_cost_kop"} for i in r["items"]]
    return out


def for_supplier(r: dict) -> dict:
    """Supplier view: production data only — no customer identity, no retail prices, no markup."""
    keep = ("id", "number", "status", "status_label", "desired_date", "comment", "created_at", "cooperation_type", "purpose")
    out = {k: r.get(k) for k in keep}
    out["items"] = [{k: i.get(k) for k in ("id", "position", "item_type", "title", "image_url", "provider_id", "source_url", "qty",
                                            "options", "comment", "license_status", "supplier_cost_kop", "upload_ids", "model_id")}
                    for i in r["items"]]
    out["my_quotes"] = [q for q in r.get("supplier_quotes", [])]
    return out


def change_status(rid: int, to: str, *, actor: dict | None, actor_label: str, role: str, source: str, note: str | None = None) -> dict:
    r = get_request(rid)
    frm = r["status"]
    if to not in STATUSES:
        raise RequestError("Невідомий статус")
    if to not in ROLE_TARGETS.get(role, set()):
        raise RequestError("Недостатньо прав для цієї дії")
    if role == "supplier" and actor and actor.get("id") and r["assigned_supplier_id"] not in (None, actor["id"]):
        raise RequestError("Заявка призначена іншому постачальнику")
    if to == frm:
        return r
    if to not in TRANSITIONS.get(frm, set()):
        raise RequestError(f"Перехід «{STATUSES[frm]}» → «{STATUSES[to]}» недоступний")
    if to == "IN_PRODUCTION":
        problems = licenses.production_check(rid)
        if problems:
            raise RequestError("Виробництво заблоковано: " + "; ".join(problems))
    with db.tx():
        db.ex("UPDATE quote_requests SET status=?, updated_at=? WHERE id=?", (to, db.now(), rid))
        drops.sync_request(rid)
        db.ex("""INSERT INTO request_status_history(request_id, from_status, to_status, actor_user_id, actor_label, source, note, created_at)
                 VALUES (?,?,?,?,?,?,?,?)""", (rid, frm, to, (actor or {}).get("id"), actor_label, source, note, db.now()))
        notify_customer(r, f"Статус заявки №{r['number']}: {STATUSES[to]}")
        db.audit((actor or {}).get("id"), "request.status", "quote_requests", rid, {"from": frm, "to": to, "by": actor_label}, source)
    return get_request(rid)


def notify_customer(r: dict, text: str) -> None:
    db.ex("INSERT INTO notifications(channel, request_id, user_id, kind, payload_json, status, created_at) VALUES (?,?,?,?,?,?,?)",
          ("site", r["id"], r["user_id"], "request_update", db.j({"text": text}), "UNREAD", db.now()))


def set_item_price(rid: int, item_id: int, unit_kop: int, user: dict, allow_below_min: bool = False, source: str = "web") -> dict:
    r = get_request(rid)
    if r["status"] in ("AGREED", "IN_PRODUCTION", "READY", "CANCELLED"):
        raise RequestError("Ціни погодженої/закритої заявки змінювати не можна")
    it = next((i for i in r["items"] if i["id"] == item_id), None)
    if not it:
        raise RequestError("Позицію не знайдено")
    settings = pricing_service.current_version()["settings"]
    if unit_kop < int(settings["min_unit_kop"]) and not allow_below_min:
        raise RequestError(f"Ціна нижча за мінімальну ({fmt_uah(int(settings['min_unit_kop']))}). Підтвердіть явно.")
    with db.tx():
        db.ex("UPDATE quote_request_items SET confirmed_unit_kop=?, confirmed_total_kop=?, accuracy='MANUALLY_CONFIRMED' WHERE id=?",
              (unit_kop, unit_kop * it["qty"], item_id))
        db.audit(user["id"], "request.item_price", "quote_request_items", item_id, {"unit_kop": unit_kop, "below_min": allow_below_min}, source)
    return get_request(rid)


def confirm_quote(rid: int, user: dict, prices: dict | None = None, allow_below_min: bool = False, source: str = "web") -> dict:
    """Owner confirms final prices → frozen quote version offered to customer."""
    r = get_request(rid)
    if r["status"] in ("AGREED", "IN_PRODUCTION", "READY", "CANCELLED"):
        raise RequestError("Заявку вже погоджено або закрито")
    settings = pricing_service.current_version()["settings"]
    prices = {int(k): v for k, v in (prices or {}).items()}
    frozen, total = [], 0
    for it in r["items"]:
        unit = prices.get(it["id"])
        if unit is None:
            unit = it["confirmed_unit_kop"] if it["confirmed_unit_kop"] is not None else it["preliminary_unit_kop"]
        if unit is None:
            raise RequestError(f"Позиція {it['position']} «{it['title']}» без ціни — встановіть ціну перед погодженням")
        unit = int(unit)
        if unit < int(settings["min_unit_kop"]) and not allow_below_min:
            raise RequestError(f"Позиція {it['position']}: ціна нижча за мінімальну. Підтвердіть явно.")
        frozen.append({"item_id": it["id"], "position": it["position"], "title": it["title"], "qty": it["qty"],
                       "unit_kop": unit, "total_kop": unit * it["qty"], "options": it["options"]})
        total += unit * it["qty"]
    if total < int(settings["min_order_kop"]) and not allow_below_min:
        raise RequestError(f"Сума {fmt_uah(total)} нижча за мінімальну суму замовлення {fmt_uah(int(settings['min_order_kop']))}")
    with db.tx():
        for f in frozen:
            db.ex("UPDATE quote_request_items SET confirmed_unit_kop=?, confirmed_total_kop=?, accuracy='MANUALLY_CONFIRMED' WHERE id=?",
                  (f["unit_kop"], f["total_kop"], f["item_id"]))
        db.ex("UPDATE quote_versions SET status='SUPERSEDED' WHERE request_id=? AND status='OFFERED'", (rid,))
        ver = db.q1("SELECT COALESCE(MAX(version),0) v FROM quote_versions WHERE request_id=?", (rid,))["v"] + 1
        db.ex("INSERT INTO quote_versions(request_id, version, items_json, total_kop, status, created_by, created_at) VALUES (?,?,?,?,?,?,?)",
              (rid, ver, db.j(frozen), total, "OFFERED", user["id"], db.now()))
        frm = r["status"]
        db.ex("UPDATE quote_requests SET status='PRICED', updated_at=? WHERE id=?", (db.now(), rid))
        drops.sync_request(rid)
        db.ex("""INSERT INTO request_status_history(request_id, from_status, to_status, actor_user_id, actor_label, source, note, created_at)
                 VALUES (?,?,?,?,?,?,?,?)""", (rid, frm, "PRICED", user["id"], user.get("name") or "owner", source, f"Пропозиція v{ver}", db.now()))
        notify_customer(r, f"Заявка №{r['number']}: ціну підтверджено — {fmt_uah(total)}. Погодьте пропозицію в кабінеті.")
        db.audit(user["id"], "request.confirm_quote", "quote_requests", rid, {"version": ver, "total_kop": total}, source)
    return get_request(rid)


def accept_quote(rid: int, user: dict) -> dict:
    r = get_request(rid)
    if r["user_id"] != user["id"]:
        raise RequestError("Це не ваша заявка")
    qv = db.q1("SELECT * FROM quote_versions WHERE request_id=? AND status='OFFERED' ORDER BY version DESC LIMIT 1", (rid,))
    if not qv or r["status"] != "PRICED":
        raise RequestError("Немає актуальної пропозиції для погодження")
    with db.tx():
        db.ex("UPDATE quote_versions SET status='ACCEPTED', accepted_at=? WHERE id=?", (db.now(), qv["id"]))
        for f in db.json_list(qv["items_json"]):
            db.ex("UPDATE quote_request_items SET confirmed_unit_kop=?, confirmed_total_kop=?, accuracy='ACCEPTED_QUOTE' WHERE id=?",
                  (f["unit_kop"], f["total_kop"], f["item_id"]))
        db.ex("UPDATE quote_requests SET status='AGREED', accepted_quote_version_id=?, updated_at=? WHERE id=?", (qv["id"], db.now(), rid))
        drops.sync_request(rid)
        db.ex("""INSERT INTO request_status_history(request_id, from_status, to_status, actor_user_id, actor_label, source, note, created_at)
                 VALUES (?,?,?,?,?,?,?,?)""", (rid, "PRICED", "AGREED", user["id"], "client", "web", f"Погоджено v{qv['version']}", db.now()))
        db.audit(user["id"], "request.accept_quote", "quote_requests", rid, {"version": qv["version"]})
    return get_request(rid)


def supplier_quote(rid: int, item_id: int, supplier: dict, data: dict, source: str = "web") -> dict:
    r = get_request(rid)
    if supplier["role"] == "supplier" and r["assigned_supplier_id"] not in (None, supplier.get("id")):
        raise RequestError("Заявка призначена іншому постачальнику")
    it = next((i for i in r["items"] if i["id"] == item_id), None)
    if not it:
        raise RequestError("Позицію не знайдено")
    cost = data.get("unit_cost_kop")
    with db.tx():
        db.ex("""INSERT INTO supplier_quotes(request_id, item_id, supplier_id, source, unit_cost_kop, material_g, print_time_seconds, lead_days,
                 comment, production_status, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
              (rid, item_id, supplier.get("id"), source, cost, data.get("material_g"), data.get("print_time_seconds"),
               data.get("lead_days"), (data.get("comment") or "")[:1000] or None, data.get("production_status"), db.now()))
        if cost is not None:
            db.ex("UPDATE quote_request_items SET supplier_cost_kop=? WHERE id=?", (int(cost), item_id))
        db.audit(supplier.get("id"), "supplier.quote", "quote_request_items", item_id, {"unit_cost_kop": cost}, source)
    return get_request(rid)
