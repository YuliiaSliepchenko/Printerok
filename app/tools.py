"""Controlled backend tools for the future AI/Telegram assistant (§28).

The LLM only chooses a tool and passes structured arguments; every amount is validated here and every price is
computed by the Pricing Engine. Each tool is audited with source='ai'. Admin API uses the same functions.
"""
from __future__ import annotations

from decimal import Decimal

from . import db, pricing_service, providers, requests_service as rs
from .money import dec, kop, uah_to_kop


def set_model_price(model_id: int, user_id: int | None, *, retail_kop=None, consignment_kop=None, min_price_kop=None,
                    custom_coef=None, auto_locked: bool | None = None, note: str | None = None, source="web",
                    allow_below_min: bool = False) -> dict:
    if not db.q1("SELECT 1 FROM external_models WHERE id=?", (model_id,)):
        raise ValueError("model not found")
    prev = db.row(db.q1("SELECT * FROM model_price_overrides WHERE model_id=? AND is_current=1 ORDER BY id DESC LIMIT 1", (model_id,))) or {}
    settings = pricing_service.current_version()["settings"]
    floor = max(int(settings["min_unit_kop"]), int(min_price_kop if min_price_kop is not None else prev.get("min_price_kop") or 0))
    for label, v in (("роздрібна", retail_kop), ("під реалізацію", consignment_kop)):
        if v is not None and int(v) < floor and not allow_below_min:
            raise ValueError(f"{label} ціна нижча за мінімальну ({floor / 100:.2f} грн) — потрібне явне підтвердження")
    if custom_coef not in (None, "") and dec(custom_coef) <= 0:
        raise ValueError("коефіцієнт має бути > 0")
    merged = {
        "retail_price_kop": retail_kop if retail_kop is not None else prev.get("retail_price_kop"),
        "consignment_price_kop": consignment_kop if consignment_kop is not None else prev.get("consignment_price_kop"),
        "min_price_kop": min_price_kop if min_price_kop is not None else prev.get("min_price_kop"),
        "custom_coef": str(custom_coef) if custom_coef not in (None, "") else prev.get("custom_coef"),
        "auto_locked": int(auto_locked) if auto_locked is not None else int(prev.get("auto_locked") or 0),
    }
    with db.tx():
        db.ex("UPDATE model_price_overrides SET is_current=0 WHERE model_id=? AND is_current=1", (model_id,))
        oid = db.ex("""INSERT INTO model_price_overrides(model_id, retail_price_kop, consignment_price_kop, min_price_kop, custom_coef,
                       auto_locked, note, is_current, created_by, created_at) VALUES (?,?,?,?,?,?,?,1,?,?)""",
                    (model_id, merged["retail_price_kop"], merged["consignment_price_kop"], merged["min_price_kop"],
                     merged["custom_coef"], merged["auto_locked"], note, user_id, db.now()))
        db.audit(user_id, "model.price_override", "external_models", model_id, merged, source)
    return db.row(db.q1("SELECT * FROM model_price_overrides WHERE id=?", (oid,)))


def clear_model_price(model_id: int, user_id: int | None, source="web") -> None:
    with db.tx():
        db.ex("UPDATE model_price_overrides SET is_current=0 WHERE model_id=? AND is_current=1", (model_id,))
        db.audit(user_id, "model.price_override.clear", "external_models", model_id, {}, source)


def set_item_wholesale(scope: str, ref_id: int, tiers: list[dict], user_id: int | None, source="web") -> list[dict]:
    """Replace explicit wholesale tiers for a MODEL or PRODUCT: [{'min_qty': 20, 'unit_price_kop': 18000}]"""
    if scope not in ("MODEL", "PRODUCT"):
        raise ValueError("scope must be MODEL or PRODUCT")
    col = "model_id" if scope == "MODEL" else "product_id"
    floor = int(pricing_service.current_version()["settings"]["min_unit_kop"])
    clean = []
    for t in tiers:
        q, p = int(t["min_qty"]), int(t["unit_price_kop"])
        if q < 2 or p <= 0:
            raise ValueError("оптовий поріг ≥ 2 шт., ціна > 0")
        if p < floor and not t.get("allow_below_min"):
            raise ValueError(f"оптова ціна нижча за мінімальну ({floor / 100:.2f} грн)")
        clean.append((q, p))
    with db.tx():
        db.ex(f"UPDATE wholesale_tiers SET is_current=0 WHERE scope=? AND {col}=? AND is_current=1", (scope, ref_id))
        for q, p in clean:
            db.ex(f"INSERT INTO wholesale_tiers(scope, {col}, min_qty, unit_price_kop, is_current, created_by, created_at) VALUES (?,?,?,?,1,?,?)",
                  (scope, ref_id, q, p, user_id, db.now()))
        db.audit(user_id, "wholesale.set", scope, ref_id, {"tiers": clean}, source)
    return db.rows(db.q(f"SELECT * FROM wholesale_tiers WHERE scope=? AND {col}=? AND is_current=1 ORDER BY min_qty", (scope, ref_id)))


def set_global_wholesale(tiers: list[dict], user_id: int | None, source="web") -> list[dict]:
    clean = []
    for t in tiers:
        q, pct = int(t["min_qty"]), dec(t["discount_pct"])
        if q < 2 or not (Decimal("0") < pct < Decimal("90")):
            raise ValueError("поріг ≥ 2, знижка 0–90%")
        clean.append((q, str(pct)))
    with db.tx():
        db.ex("UPDATE wholesale_tiers SET is_current=0 WHERE scope='GLOBAL' AND is_current=1")
        for q, pct in clean:
            db.ex("INSERT INTO wholesale_tiers(scope, min_qty, discount_pct, is_current, created_by, created_at) VALUES ('GLOBAL',?,?,1,?,?)",
                  (q, pct, user_id, db.now()))
        db.audit(user_id, "wholesale.global", "wholesale_tiers", None, {"tiers": clean}, source)
    return db.rows(db.q("SELECT * FROM wholesale_tiers WHERE scope='GLOBAL' AND is_current=1 ORDER BY min_qty"))


MATERIAL_FIELDS = ("name", "purchase_price_per_kg_kop", "rate_per_g_kop", "density_g_cm3", "color", "manufacturer",
                   "complexity_coef", "multicolor_coef", "min_cost_kop", "extra_cost_kop", "available", "effective_from")


def upsert_material(code: str, data: dict, user_id: int | None, source="web") -> dict:
    """New tariff version; previous version stays referenced by old estimates."""
    code = code.strip().upper()[:20]
    if not code:
        raise ValueError("код матеріалу обов'язковий")
    prev = db.row(db.q1("SELECT * FROM material_rates WHERE code=? AND is_current=1", (code,))) or {}
    v = {f: data.get(f, prev.get(f)) for f in MATERIAL_FIELDS}
    v["name"] = v["name"] or code
    if v["purchase_price_per_kg_kop"] is None or int(v["purchase_price_per_kg_kop"]) <= 0:
        raise ValueError("закупівельна ціна за кг має бути > 0")
    for f in ("density_g_cm3", "complexity_coef", "multicolor_coef"):
        v[f] = str(dec(v[f], Decimal("1.24") if f == "density_g_cm3" else Decimal("1")))
        if dec(v[f]) <= 0:
            raise ValueError(f"{f} має бути > 0")
    if v["rate_per_g_kop"] not in (None, ""):
        v["rate_per_g_kop"] = str(dec(v["rate_per_g_kop"]))
    else:
        v["rate_per_g_kop"] = None
    with db.tx():
        db.ex("UPDATE material_rates SET is_current=0 WHERE code=? AND is_current=1", (code,))
        mid = db.ex("""INSERT INTO material_rates(code, name, purchase_price_per_kg_kop, rate_per_g_kop, density_g_cm3, color, manufacturer,
                       complexity_coef, multicolor_coef, min_cost_kop, extra_cost_kop, available, effective_from, is_current, created_by, created_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,1,?,?)""",
                    (code, v["name"], int(v["purchase_price_per_kg_kop"]), v["rate_per_g_kop"], v["density_g_cm3"], v["color"],
                     v["manufacturer"], v["complexity_coef"], v["multicolor_coef"], int(v["min_cost_kop"] or 0),
                     int(v["extra_cost_kop"] or 0), 1 if v["available"] in (None, True, 1, "1", "true") else 0,
                     v["effective_from"] or db.now()[:10], user_id, db.now()))
        db.audit(user_id, "material.upsert", "material_rates", mid, {"code": code, **{k: v[k] for k in ("purchase_price_per_kg_kop",)}}, source)
    return db.row(db.q1("SELECT * FROM material_rates WHERE id=?", (mid,)))


def bump_category_prices(category: str, percent, user_id: int | None, source="web") -> dict:
    """'Підвищ ціни на всі антистреси на 10%': fixed prices +X%, and category coefficient ×(1+X%) for auto estimates."""
    pct = dec(percent)
    if not (Decimal("-50") <= pct <= Decimal("200")):
        raise ValueError("відсоток має бути в межах -50…200")
    if not db.q1("SELECT 1 FROM categories WHERE slug=?", (category,)):
        raise ValueError("невідома категорія")
    factor = 1 + pct / 100
    changed = 0
    with db.tx():
        for m in db.q("SELECT id FROM external_models WHERE categories_json LIKE ?", (f'%"{category}"%',)):
            o = db.row(db.q1("SELECT * FROM model_price_overrides WHERE model_id=? AND is_current=1 ORDER BY id DESC LIMIT 1", (m["id"],)))
            if o and o.get("retail_price_kop") is not None:
                set_model_price(m["id"], user_id, retail_kop=kop(dec(o["retail_price_kop"]) * factor), source=source, allow_below_min=True,
                                note=f"{category} {pct:+}%")
                changed += 1
        cur = db.row(db.q1("SELECT * FROM category_pricing_rules WHERE category_slug=? AND rule_type='COEF' AND is_current=1", (category,)))
        new_coef = (dec(cur["coef"]) if cur else Decimal("1")) * factor
        db.ex("UPDATE category_pricing_rules SET is_current=0 WHERE category_slug=? AND rule_type='COEF' AND is_current=1", (category,))
        db.ex("INSERT INTO category_pricing_rules(category_slug, rule_type, coef, is_current, created_by, created_at) VALUES (?,?,?,1,?,?)",
              (category, "COEF", str(new_coef.quantize(Decimal("0.0001"))), user_id, db.now()))
        fixed = db.row(db.q1("SELECT * FROM category_pricing_rules WHERE category_slug=? AND rule_type='FIXED_UNIT' AND is_current=1", (category,)))
        if fixed:
            db.ex("UPDATE category_pricing_rules SET is_current=0 WHERE id=?", (fixed["id"],))
            db.ex("INSERT INTO category_pricing_rules(category_slug, rule_type, unit_price_kop, is_current, created_by, created_at) VALUES (?,?,?,1,?,?)",
                  (category, "FIXED_UNIT", kop(dec(fixed["unit_price_kop"]) * factor), user_id, db.now()))
        db.audit(user_id, "category.bump", "categories", category, {"percent": str(pct), "fixed_models": changed}, source)
    return {"category": category, "percent": str(pct), "fixed_prices_changed": changed, "category_coef": str(new_coef.quantize(Decimal("0.0001")))}


def top_liked_models(limit: int = 10) -> list[dict]:
    rs_ = db.q("""SELECT m.id, m.title, m.provider_id, COUNT(f.id) likes FROM external_models m LEFT JOIN favorites f ON f.model_id=m.id
                  GROUP BY m.id ORDER BY likes DESC, m.id LIMIT ?""", (max(1, min(limit, 100)),))
    return db.rows(rs_)


def pending_pricing_requests() -> list[dict]:
    return db.rows(db.q("""SELECT id, number, status, known_total_kop, unpriced_count, created_at FROM quote_requests
                           WHERE status IN ('NEW','ACCEPTED','PRICING','NEEDS_CLARIFICATION') ORDER BY id"""))


def estimate_request(ref) -> dict:
    """'Прорахуй заявку 125' — re-runs the engine for each item with current tariffs (does not change the stored snapshot)."""
    r = rs.by_number_or_id(ref)
    out = []
    for i in r["items"]:
        e = pricing_service.run_estimate(persist=False, item_type=i["item_type"], qty=i["qty"], options=i["options"],
                                         user_id=r["user_id"], model_id=i["model_id"], product_id=i["product_id"],
                                         upload_ids=i.get("upload_ids") or [], purpose=r["purpose"], cooperation_type=r["cooperation_type"])
        out.append({"position": i["position"], "title": i["title"], "unit_kop": e["unit_price_kop"], "total_kop": e["total_price_kop"],
                    "accuracy": e["accuracy"], "mode": e["mode"], "manual_reasons": e["manual_reasons"]})
    return {"number": r["number"], "items": out}


TOOLS = {  # name -> description (for the future LLM tool manifest)
    "import_model_link": "Додати модель за посиланням (MakerWorld/Printables/...)",
    "set_model_price": "Встановити роздрібну/реалізаційну/мінімальну ціну моделі",
    "set_item_wholesale": "Встановити оптові ціни моделі від N шт.",
    "upsert_material": "Змінити тариф матеріалу (нова версія)",
    "bump_category_prices": "Змінити ціни категорії на X%",
    "estimate_request": "Перерахувати заявку за поточними тарифами",
    "top_liked_models": "Моделі, які найчастіше лайкають",
    "pending_pricing_requests": "Заявки, що очікують прорахунку",
}

_ = (uah_to_kop, providers)  # re-exported helpers for tool runners
