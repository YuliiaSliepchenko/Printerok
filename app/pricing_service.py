"""Loads tariffs from DB, runs the pure Pricing Engine, persists versioned estimates."""
from __future__ import annotations

import json

from . import db, drops, materials
from .pricing import (PricingError, PricingInput, compute, normalize_options, params_hash,
                      validate_settings)


def current_version() -> dict:
    r = db.q1("SELECT * FROM pricing_rule_versions WHERE is_current=1 ORDER BY version DESC LIMIT 1")
    if r is None:
        raise PricingError("pricing settings not initialised")
    return {"id": r["id"], "version": r["version"], "settings": json.loads(r["settings_json"]),
            "created_at": r["created_at"], "note": r["note"]}


def save_settings(new_settings: dict, user_id: int | None, note: str | None, source: str = "web") -> dict:
    """Immutable versioning: every change = new version; old estimates keep their version id."""
    settings = validate_settings(new_settings)
    with db.tx():
        last = db.q1("SELECT COALESCE(MAX(version),0) v FROM pricing_rule_versions")["v"]
        db.ex("UPDATE pricing_rule_versions SET is_current=0 WHERE is_current=1")
        vid = db.ex("INSERT INTO pricing_rule_versions(version, settings_json, note, is_current, created_by, created_at) VALUES (?,?,?,?,?,?)",
                    (last + 1, db.j(settings), note, 1, user_id, db.now()))
        db.ex("DELETE FROM pricing_rules")
        for i, mode in enumerate(settings["mode_priority"]):
            db.ex("INSERT INTO pricing_rules(mode, priority, enabled) VALUES (?,?,?)",
                  (mode, i + 1, 0 if mode in settings["disabled_modes"] else 1))
        db.audit(user_id, "pricing.settings.update", "pricing_rule_versions", vid, {"version": last + 1, "note": note}, source)
    return current_version()


def material(code: str) -> dict | None:
    return db.row(db.q1("SELECT * FROM material_rates WHERE code=? AND is_current=1", (code.upper(),)))


def default_printer() -> dict | None:
    r = db.q1("SELECT * FROM printer_rates WHERE is_current=1 ORDER BY is_default DESC, id LIMIT 1")
    return db.row(r)


def model_profile(model_id: int | None = None, upload_ids: list[int] | None = None) -> dict | None:
    if model_id:
        r = db.q1("""SELECT * FROM model_print_profiles WHERE model_id=?
                     ORDER BY is_default DESC, CASE source WHEN 'SLICED' THEN 0 WHEN 'PROVIDER_PROFILE' THEN 1 ELSE 2 END, id DESC LIMIT 1""",
                  (model_id,))
        return db.row(r)
    if upload_ids:
        marks = ",".join("?" * len(upload_ids))
        r = db.q1(f"SELECT * FROM model_print_profiles WHERE upload_id IN ({marks}) ORDER BY is_default DESC, id DESC LIMIT 1",
                  tuple(upload_ids))
        return db.row(r)
    return None


def current_license(model_id: int) -> dict | None:
    return db.row(db.q1("SELECT * FROM external_model_licenses WHERE model_id=? AND is_current=1 ORDER BY id DESC LIMIT 1",
                        (model_id,)))


def _override(model_id=None, product_id=None):
    if model_id:
        return db.row(db.q1("SELECT * FROM model_price_overrides WHERE model_id=? AND is_current=1 ORDER BY id DESC LIMIT 1", (model_id,)))
    if product_id:
        return db.row(db.q1("SELECT * FROM model_price_overrides WHERE product_id=? AND is_current=1 ORDER BY id DESC LIMIT 1", (product_id,)))
    return None


def build_input(*, item_type: str, qty: int, options: dict | None, user_id: int | None,
                model_id: int | None = None, product_id: int | None = None, upload_ids: list[int] | None = None,
                purpose: str = "PERSONAL", cooperation_type: str = "RETAIL",
                adhoc_profile: dict | None = None, strict_color: bool = False) -> tuple[PricingInput, dict]:
    ver = current_version()
    model = product = None
    if item_type == "READY_PRODUCT":
        product = db.row(db.q1("SELECT * FROM products WHERE id=? AND is_active=1", (product_id,)))
        if product is None:
            raise PricingError("product not found")
    elif item_type == "EXTERNAL_MODEL":
        model = db.row(db.q1("SELECT * FROM external_models WHERE id=?", (model_id,)))
        if model is None:
            raise PricingError("model not found")
    profile = None
    if model:
        profile = model_profile(model_id=model["id"])
    elif upload_ids:
        profile = model_profile(upload_ids=upload_ids)
    if adhoc_profile is not None and model is None and product is None:
        # Calculator: numbers typed by the user (e.g. from their own slicer) → always a rough estimate.
        profile = {"id": None, "source": "MANUAL_ESTIMATE", **adhoc_profile}

    opts = normalize_options(options, defaults={
        "material": (profile or {}).get("material") or (model or {}).get("material"),
        "quality": (profile or {}).get("quality"),
        "colors_count": (profile or {}).get("colors_count"),
    })
    # Colour: only from the model's palette — or, for a PRINT DROP line, from that drop item's colours.
    # Validated on the server for every estimate / cart line / request.
    color = drop_ctx = None
    if opts.get("drop_item_id") is not None:
        if not model:
            raise PricingError("Позиція партії може бути лише моделлю")
        drop_ctx = drops.resolve_order(opts["drop_item_id"], model["id"], opts.get("color_id"), cooperation_type, strict=strict_color)
        color = drop_ctx["color"]
        if color:
            opts["material"] = color["material_code"].upper()
            opts["color"] = color["name"]
        else:
            opts["color"] = None
    elif opts.get("color_id") is not None:
        if not model:
            raise PricingError("Колір із палітри можна обрати лише для моделі")
        color = materials.resolve_order_color(model["id"], opts["color_id"], cooperation_type)
        opts["material"] = color["material_code"].upper()
        opts["color"] = color["name"]
    elif model and materials.has_palette(model["id"]):
        if strict_color:
            raise materials.ColorError("Оберіть колір із доступних для цієї моделі")
        opts["color"] = None  # free-text colours are not accepted for models with a palette
    mat = material(opts["material"])
    prof_mat = material(profile["material"]) if profile and profile.get("material") else None
    category = None
    if model and model.get("categories"):
        category = model["categories"][0]
    elif product:
        category = product.get("category_slug")

    cat_fixed = cat_coef = None
    if category and item_type != "READY_PRODUCT":
        cat_fixed = db.row(db.q1("SELECT * FROM category_pricing_rules WHERE category_slug=? AND rule_type='FIXED_UNIT' AND is_current=1 ORDER BY id DESC LIMIT 1", (category,)))
        cat_coef = db.row(db.q1("SELECT * FROM category_pricing_rules WHERE category_slug=? AND rule_type='COEF' AND is_current=1 ORDER BY id DESC LIMIT 1", (category,)))

    if model:
        item_tiers = db.rows(db.q("SELECT * FROM wholesale_tiers WHERE scope='MODEL' AND model_id=? AND is_current=1", (model["id"],)))
    elif product:
        item_tiers = db.rows(db.q("SELECT * FROM wholesale_tiers WHERE scope='PRODUCT' AND product_id=? AND is_current=1", (product["id"],)))
    else:
        item_tiers = []
    global_tiers = db.rows(db.q("SELECT * FROM wholesale_tiers WHERE scope='GLOBAL' AND is_current=1"))
    override = _override(model["id"] if model else None, product["id"] if product else None)
    if drop_ctx:  # the drop's own prices replace the model's fixed/wholesale prices for this line
        it = drop_ctx["item"]
        if it["price_retail_kop"] is not None:
            override = {**(override or {}), "id": (override or {}).get("id"), "retail_price_kop": it["price_retail_kop"],
                        "consignment_price_kop": None}
        if it["price_wholesale_kop"] is not None:
            item_tiers = [{"min_qty": it["wholesale_min_qty"], "unit_price_kop": it["price_wholesale_kop"]}]

    cust_price = None
    if user_id and (model or product):
        col, ref = ("model_id", model["id"]) if model else ("product_id", product["id"])
        cust_price = db.row(db.q1(f"SELECT * FROM customer_prices WHERE user_id=? AND {col}=? AND is_current=1 ORDER BY id DESC LIMIT 1", (user_id, ref)))

    inp = PricingInput(
        settings=ver["settings"], item_type=item_type, qty=int(qty), options=opts,
        purpose=purpose if purpose in ("PERSONAL", "RESALE") else "PERSONAL",
        cooperation_type=cooperation_type, product=product, model=model, profile=profile,
        material=mat, profile_material=prof_mat, printer=default_printer(),
        override=override,
        item_wholesale=item_tiers, global_wholesale=global_tiers,
        category_rule=cat_fixed, category_coef_rule=cat_coef, customer_price=cust_price,
        license=current_license(model["id"]) if model else None, color=color)
    meta = {"pricing_version_id": ver["id"], "pricing_version": ver["version"],
            "material_rate_id": mat["id"] if mat else None,
            "printer_rate_id": inp.printer["id"] if inp.printer else None,
            "profile_id": profile["id"] if profile else None,
            "override_id": inp.override["id"] if inp.override else None,
            "color_id": color["id"] if color else None,
            "drop_item_id": drop_ctx["item"]["id"] if drop_ctx else None}
    return inp, meta


def _ref(item_type, model_id, product_id, upload_ids):
    return {"READY_PRODUCT": f"p{product_id}", "EXTERNAL_MODEL": f"m{model_id}"}.get(item_type, f"u{sorted(upload_ids or [])}")


def run_estimate(*, persist: bool = True, **kw) -> dict:
    inp, meta = build_input(**kw)
    res = compute(inp)
    h = params_hash(kw["item_type"], _ref(kw["item_type"], kw.get("model_id"), kw.get("product_id"), kw.get("upload_ids")),
                    inp.qty, inp.options, {"purpose": inp.purpose, "coop": inp.cooperation_type,
                                           "adhoc": kw.get("adhoc_profile")})
    out = {"params_hash": h, "options": inp.options, "qty": inp.qty, **meta, **res.as_dict()}
    if persist:
        with db.tx():
            eid = db.ex("""INSERT INTO print_estimates(user_id,item_type,model_id,product_id,upload_ids_json,qty,options_json,params_hash,
                           mode,accuracy,unit_price_kop,total_price_kop,cost_kop,pricing_version_id,material_rate_id,printer_rate_id,
                           profile_id,warnings_json,snapshot_json,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (kw.get("user_id"), kw["item_type"], kw.get("model_id"), kw.get("product_id"), db.j(kw.get("upload_ids") or []),
                         inp.qty, db.j(inp.options), h, res.mode, res.accuracy, res.unit_price_kop, res.total_price_kop, res.cost_kop,
                         meta["pricing_version_id"], meta["material_rate_id"], meta["printer_rate_id"], meta["profile_id"],
                         db.j(res.warnings), db.j({**res.as_dict(), **meta, "purpose": inp.purpose, "cooperation_type": inp.cooperation_type}),
                         db.now()))
            for ln in res.lines:
                db.ex("INSERT INTO estimate_items(estimate_id, code, label, amount_kop, detail) VALUES (?,?,?,?,?)",
                      (eid, ln["code"], ln["label"], ln["amount_kop"], ln.get("detail")))
        out["estimate_id"] = eid
    return out


def is_stale(est: dict) -> tuple[bool, list[str]]:
    """An estimate is stale when any tariff it depended on has a newer version."""
    reasons = []
    cur = current_version()
    if est.get("pricing_version_id") != cur["id"]:
        reasons.append("змінилися правила ціноутворення")
    if est.get("material_rate_id"):
        r = db.q1("SELECT is_current FROM material_rates WHERE id=?", (est["material_rate_id"],))
        if r and not r["is_current"]:
            reasons.append("змінився тариф матеріалу")
    if est.get("printer_rate_id"):
        r = db.q1("SELECT is_current FROM printer_rates WHERE id=?", (est["printer_rate_id"],))
        if r and not r["is_current"]:
            reasons.append("змінився тариф обладнання")
    snap = est.get("snapshot") or {}
    try:
        fresh = run_estimate(persist=False, item_type=est["item_type"], qty=est["qty"], options=est["options"],
                             user_id=est.get("user_id"), model_id=est.get("model_id"), product_id=est.get("product_id"),
                             upload_ids=est.get("upload_ids") or [], purpose=snap.get("purpose", "PERSONAL"),
                             cooperation_type=snap.get("cooperation_type", "RETAIL"))
    except PricingError as exc:
        return True, reasons + [f"прорахунок більше неможливий: {exc}"]
    if fresh["profile_id"] != est.get("profile_id"):
        reasons.append("оновлено виробничі дані моделі")
    if (fresh["unit_price_kop"], fresh["accuracy"], fresh["mode"]) != (est.get("unit_price_kop"), est.get("accuracy"), est.get("mode")):
        reasons.append("змінилась ціна або спосіб розрахунку")
    return bool(reasons), reasons
