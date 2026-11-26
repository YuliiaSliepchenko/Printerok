"""Materials, spools, the central colour library and per-model palettes (TASK 7).

Shared by the web admin API and the future Telegram AI Admin (every write takes `source`).

Key rules
- A material receipt adds its colour to the central library automatically …
- … but a colour becomes orderable for a model ONLY when the owner puts it into that model's palette (model_colors).
- A customer may order only a colour that is: in the model's palette and active there, active in the library, allowed for the
  order's cooperation mode, compatible with the model's material, and available (spools in stock, or "allow without stock").
  The server enforces this for every estimate, cart line and request (see resolve_order_color) — not only the UI.
- Unknown spool weight / price stay NULL. Nothing is invented.
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from . import db
from .pricing import PricingError

EFFECTS = {"NONE": "Звичайний", "MATTE": "Матовий", "SILK": "Шовковий (Silk)", "METALLIC": "Металік", "GLITTER": "З блискітками",
           "MARBLE": "Мармур", "WOOD": "Під дерево", "GLOW": "Світиться в темряві", "TRANSPARENT": "Прозорий",
           "GRADIENT": "Градієнт", "DUAL": "Двоколірний", "TRI": "Трикольоровий", "RAINBOW": "Веселка"}
MODES = ("RETAIL", "WHOLESALE", "CONSIGNMENT", "PARTNER")
MODE_LABELS = {"RETAIL": "Роздріб", "WHOLESALE": "Опт", "CONSIGNMENT": "Реалізація", "PARTNER": "Партнер"}
MOVE_REASONS = {"RECEIPT": "Надходження", "CONSUMPTION": "Витрата на друк", "WRITE_OFF": "Списання / брак",
                "INVENTORY": "Інвентаризація (фактичний залишок)", "EMPTY": "Котушка закінчилась"}
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


class ColorError(PricingError):
    """Raised for invalid colour data or a colour that may not be ordered. Subclass of PricingError on purpose:
    the pricing pipeline turns it into a refused estimate / refused request."""


# ───────────── helpers ─────────────
def _dec(v, name: str, *, positive=False) -> Decimal | None:
    if v in (None, ""):
        return None
    try:
        d = Decimal(str(v).replace(",", "."))
    except InvalidOperation as exc:
        raise ColorError(f"{name}: некоректне число") from exc
    if d < 0 or (positive and d == 0) or d > Decimal("100000"):
        raise ColorError(f"{name}: некоректне значення")
    return d


def _g(d: Decimal) -> str:
    """Plain decimal string for grams: 750, 812.5 (never 7.5E+2)."""
    t = format(d.normalize(), "f")
    return t


def family(material_code: str | None) -> str:
    """PLA, PLA+ and 'PLA Silk' are one family; PETG, ABS… are different. Used for compatibility checks."""
    return re.split(r"[\s+\-_/]", (material_code or "").strip().upper())[0]


def compatible(color_material: str | None, model_material: str | None) -> bool:
    return not model_material or family(color_material) == family(model_material)


def material_codes() -> dict[str, dict]:
    return {r["code"].upper(): db.row(r) for r in db.q("SELECT code, name, available FROM material_rates WHERE is_current=1")}


def model_material(model_id: int) -> str | None:
    p = db.q1("SELECT material FROM model_print_profiles WHERE model_id=? AND is_default=1 ORDER BY id DESC LIMIT 1", (model_id,))
    if p and p["material"]:
        return p["material"].upper()
    m = db.q1("SELECT material FROM external_models WHERE id=?", (model_id,))
    return (m["material"] or "").upper() or None if m else None


def _color(cid: int) -> dict:
    c = db.row(db.q1("SELECT * FROM colors WHERE id=?", (cid,)))
    if not c:
        raise ColorError("Колір не знайдено")
    return c


def stock(color_id: int) -> dict:
    r = db.q1("""SELECT COUNT(*) spools, SUM(CASE WHEN remaining_g IS NULL THEN 1 ELSE 0 END) unknown,
                        COALESCE(SUM(CAST(remaining_g AS REAL)), 0) grams
                 FROM spools WHERE color_id=? AND status='ACTIVE'""", (color_id,))
    return {"spools": r["spools"], "unknown_weight_spools": r["unknown"] or 0, "remaining_g": round(r["grams"] or 0, 1)}


def availability(c: dict, mats: dict | None = None) -> tuple[bool, str]:
    mats = mats if mats is not None else material_codes()
    if not c["is_active"]:
        return False, "колір деактивовано"
    m = mats.get(c["material_code"].upper())
    if not m:
        return False, f"матеріал {c['material_code']} відсутній у тарифах"
    if not m["available"]:
        return False, f"матеріал {c['material_code']} недоступний"
    if not c["allow_without_stock"] and stock(c["id"])["spools"] == 0:
        return False, "немає в наявності"
    return True, ""


def public_color(c: dict) -> dict:
    return {k: c.get(k) for k in ("id", "name", "material_code", "manufacturer", "hex", "gradient", "effect")} | \
           {"effect_label": EFFECTS.get(c.get("effect"), c.get("effect"))}


def library(include_inactive: bool = True) -> list[dict]:
    mats = material_codes()
    usage = {r["color_id"]: r["n"] for r in db.q("SELECT color_id, COUNT(*) n FROM model_colors WHERE is_active=1 GROUP BY color_id")}
    out = []
    for c in db.rows(db.q(f"SELECT * FROM colors {'' if include_inactive else 'WHERE is_active=1'} ORDER BY material_code, name")):
        ok, why = availability(c, mats)
        out.append({**c, "stock": stock(c["id"]), "available": ok, "unavailable_reason": why, "models_count": usage.get(c["id"], 0),
                    "effect_label": EFFECTS.get(c["effect"], c["effect"])})
    return out


# ───────────── colours ─────────────
def _clean_color(fields: dict, partial: bool) -> dict:
    out = {}
    if "name" in fields or not partial:
        name = (fields.get("name") or "").strip()
        if not name:
            raise ColorError("Назва кольору обов'язкова")
        out["name"] = name[:80]
    if "material_code" in fields or not partial:
        code = (fields.get("material_code") or "").strip().upper()
        if code not in material_codes():
            raise ColorError(f"Тип матеріалу «{code or '?'}» відсутній. Спершу додайте його в «Філамент і тарифи».")
        out["material_code"] = code
    for k, ln in (("manufacturer", 80), ("sku", 80), ("note", 500)):
        if k in fields:
            out[k] = (str(fields[k]).strip()[:ln] or None) if fields[k] is not None else None
    if "hex" in fields:
        h = (fields["hex"] or "").strip()
        if h and not _HEX.match(h):
            raise ColorError("Колір має бути у форматі #RRGGBB")
        out["hex"] = h.lower() or None
    if "gradient" in fields:
        g = [x.strip().lower() for x in (fields["gradient"] or []) if str(x).strip()]
        if len(g) > 6 or any(not _HEX.match(x) for x in g):
            raise ColorError("Градієнт: до 6 кольорів у форматі #RRGGBB")
        out["gradient_json"] = db.j(g)
    if "effect" in fields:
        e = (fields["effect"] or "NONE").upper()
        if e not in EFFECTS:
            raise ColorError("Невідомий ефект")
        out["effect"] = e
    if "surcharge_kop" in fields:
        s = int(fields["surcharge_kop"] or 0)
        if not 0 <= s <= 10_000_000:
            raise ColorError("Доплата за колір має бути ≥ 0")
        out["surcharge_kop"] = s
    if "price_coef" in fields:
        c = _dec(fields["price_coef"] or "1", "Коефіцієнт ціни", positive=True)
        if not Decimal("0.1") <= c <= Decimal("10"):
            raise ColorError("Коефіцієнт ціни має бути від 0.1 до 10")
        out["price_coef"] = _g(c)
    for k in ("is_active", "allow_without_stock"):
        if k in fields:
            out[k] = int(bool(fields[k]))
    if "photo_url" in fields:
        from .catalog import validate_images
        out["photo_url"] = validate_images([fields["photo_url"]])[0] if fields["photo_url"] else None
    return out


def _find_same(material_code: str, manufacturer: str | None, name: str, exclude_id: int | None = None):
    """Case-insensitive duplicate check in Python (SQLite LOWER() does not fold Cyrillic)."""
    key = ((manufacturer or "").strip().casefold(), name.strip().casefold())
    for r in db.q("SELECT * FROM colors WHERE material_code=?", (material_code,)):
        if r["id"] != exclude_id and ((r["manufacturer"] or "").strip().casefold(), r["name"].strip().casefold()) == key:
            return r
    return None


def create_color(user_id: int | None, fields: dict, source="web") -> dict:
    d = _clean_color(fields, partial=False)
    if _find_same(d["material_code"], d.get("manufacturer"), d["name"]):
        raise ColorError("Такий колір уже є в бібліотеці (той самий матеріал, виробник і назва)")
    now = db.now()
    with db.tx():
        cols = list(d) + ["created_by", "created_at", "updated_at"]
        cid = db.ex(f"INSERT INTO colors({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", [*d.values(), user_id, now, now])
        db.audit(user_id, "color.create", "colors", cid, {k: v for k, v in d.items() if k != "note"}, source)
    return _color(cid)


def update_color(user_id: int | None, cid: int, fields: dict, source="web") -> dict:
    c = _color(cid)
    d = _clean_color(fields, partial=True)
    if {"name", "material_code", "manufacturer"} & d.keys():
        if _find_same(d.get("material_code", c["material_code"]), d.get("manufacturer", c["manufacturer"]), d.get("name", c["name"]), cid):
            raise ColorError("Такий колір уже є в бібліотеці")
    if not d:
        return c
    with db.tx():
        db.ex(f"UPDATE colors SET {', '.join(f'{k}=?' for k in d)}, updated_at=? WHERE id=?", [*d.values(), db.now(), cid])
        db.audit(user_id, "color.update", "colors", cid, d, source)
    return _color(cid)


# ───────────── receipts & spools ─────────────
def register_receipt(user_id: int | None, data: dict, source="web") -> dict:
    """Register spools arriving. Finds the colour in the library (by id, or by material+manufacturer+name) or creates it.
    data: color_id? | material_code, manufacturer, color_name, hex?, gradient?, effect?, sku?;
          spool_count, net_weight_g?, price_per_spool_kop?, supplier?, document?, note?, photo_url?, label_text?"""
    count = int(data.get("spool_count") or 0)
    if not 1 <= count <= 500:
        raise ColorError("Кількість котушок: від 1 до 500")
    weight = _dec(data.get("net_weight_g"), "Вага котушки", positive=True)
    price = data.get("price_per_spool_kop")
    if price is not None and int(price) <= 0:
        raise ColorError("Ціна котушки має бути > 0")
    with db.tx():
        created = False
        if data.get("color_id"):
            color = _color(int(data["color_id"]))
        else:
            fields = {"name": data.get("color_name"), "material_code": data.get("material_code"), "manufacturer": data.get("manufacturer"),
                      "sku": data.get("sku"), "hex": data.get("hex"), "gradient": data.get("gradient"), "effect": data.get("effect"),
                      "photo_url": data.get("photo_url")}
            d = _clean_color({k: v for k, v in fields.items() if v is not None or k in ("name", "material_code")}, partial=False)
            same = _find_same(d["material_code"], d.get("manufacturer"), d["name"])
            if same:
                color = db.row(same)
            else:
                color = create_color(user_id, {k: v for k, v in fields.items() if v is not None}, source)
                created = True
        now = db.now()
        rid = db.ex("INSERT INTO material_receipts(supplier, document, note, user_id, source, created_at) VALUES (?,?,?,?,?,?)",
                    ((data.get("supplier") or None), (data.get("document") or None), (data.get("note") or None), user_id, source, now))
        photo = None
        if data.get("photo_url"):
            from .catalog import validate_images
            photo = validate_images([data["photo_url"]])[0]
        spool_ids = []
        for _ in range(count):
            sid = db.ex("""INSERT INTO spools(color_id, receipt_id, net_weight_g, remaining_g, purchase_price_kop, photo_url, label_text,
                           status, created_at, updated_at) VALUES (?,?,?,?,?,?,?,'ACTIVE',?,?)""",
                        (color["id"], rid, _g(weight) if weight else None, _g(weight) if weight else None,
                         int(price) if price is not None else None, photo, (data.get("label_text") or None), now, now))
            db.ex("INSERT INTO material_movements(spool_id, color_id, delta_g, reason, note, user_id, source, created_at) VALUES (?,?,?,?,?,?,?,?)",
                  (sid, color["id"], _g(weight) if weight else None, "RECEIPT", f"надходження #{rid}", user_id, source, now))
            spool_ids.append(sid)
        db.audit(user_id, "material.receipt", "material_receipts", rid,
                 {"color_id": color["id"], "created_color": created, "spools": count, "net_weight_g": _g(weight) if weight else None,
                  "price_per_spool_kop": price}, source)
    return {"receipt_id": rid, "color": _color(color["id"]), "created_color": created, "spool_ids": spool_ids,
            "missing": [k for k, v in (("вага котушки", weight), ("ціна котушки", price)) if v is None]}


def move_spool(user_id: int | None, spool_id: int, reason: str, *, grams=None, note: str | None = None, source="web") -> dict:
    """CONSUMPTION / WRITE_OFF: subtract grams. INVENTORY: set the actual remaining grams. EMPTY: spool finished."""
    if reason not in ("CONSUMPTION", "WRITE_OFF", "INVENTORY", "EMPTY"):
        raise ColorError("Невідома операція")
    with db.tx():
        s = db.row(db.q1("SELECT * FROM spools WHERE id=?", (spool_id,)))
        if not s:
            raise ColorError("Котушку не знайдено")
        if s["status"] != "ACTIVE":
            raise ColorError("Котушка вже не активна")
        g = _dec(grams, "Грами")
        cur = Decimal(s["remaining_g"]) if s["remaining_g"] is not None else None
        status, delta = "ACTIVE", None
        if reason == "EMPTY":
            new, status = Decimal(0), "EMPTY"
            delta = -cur if cur is not None else None
        elif reason == "INVENTORY":
            if g is None:
                raise ColorError("Вкажіть фактичний залишок у грамах")
            new = g
            delta = (g - cur) if cur is not None else None
        else:
            if g is None or g == 0:
                raise ColorError("Вкажіть кількість грамів")
            if cur is None:
                raise ColorError("Вага цієї котушки невідома — спершу проведіть інвентаризацію (фактичний залишок)")
            if g > cur:
                raise ColorError(f"На котушці лише {_g(cur)} г")
            new, delta = cur - g, -g
            if reason == "WRITE_OFF" and new == 0:
                status = "WRITTEN_OFF"
        if new == 0 and status == "ACTIVE":
            status = "EMPTY"
        db.ex("UPDATE spools SET remaining_g=?, status=?, updated_at=? WHERE id=?", (_g(new), status, db.now(), spool_id))
        db.ex("INSERT INTO material_movements(spool_id, color_id, delta_g, reason, note, user_id, source, created_at) VALUES (?,?,?,?,?,?,?,?)",
              (spool_id, s["color_id"], _g(delta) if delta is not None else None, reason, note, user_id, source, db.now()))
        db.audit(user_id, "material.move", "spools", spool_id, {"reason": reason, "grams": str(g) if g is not None else None}, source)
    return db.row(db.q1("SELECT * FROM spools WHERE id=?", (spool_id,)))


def color_detail(cid: int) -> dict:
    c = _color(cid)
    ok, why = availability(c)
    c.update(stock=stock(cid), available=ok, unavailable_reason=why, effect_label=EFFECTS.get(c["effect"], c["effect"]))
    c["spools"] = db.rows(db.q("SELECT * FROM spools WHERE color_id=? ORDER BY status='ACTIVE' DESC, id DESC LIMIT 200", (cid,)))
    c["movements"] = db.rows(db.q("""SELECT mm.*, u.name user_name FROM material_movements mm LEFT JOIN users u ON u.id=mm.user_id
                                     WHERE mm.color_id=? ORDER BY mm.id DESC LIMIT 100""", (cid,)))
    c["models"] = db.rows(db.q("""SELECT m.id, m.title, m.provider_id, m.external_id, mc.is_active FROM model_colors mc
                                  JOIN external_models m ON m.id=mc.model_id WHERE mc.color_id=? ORDER BY m.title""", (cid,)))
    return c


# ───────────── palettes ─────────────
def _model(mid: int) -> dict:
    m = db.row(db.q1("SELECT id, title, material FROM external_models WHERE id=?", (mid,)))
    if not m:
        raise ColorError("Модель не знайдено")
    return m


def palette(model_id: int) -> list[dict]:
    """Owner view: every palette entry with availability and compatibility."""
    mats = material_codes()
    mm = model_material(model_id)
    out = []
    for r in db.rows(db.q("""SELECT mc.*, c.name, c.material_code, c.manufacturer, c.hex, c.gradient_json, c.effect, c.is_active color_active,
                                    c.allow_without_stock, c.surcharge_kop color_surcharge_kop, c.price_coef
                             FROM model_colors mc JOIN colors c ON c.id=mc.color_id WHERE mc.model_id=? ORDER BY mc.sort, mc.id""", (model_id,))):
        c = {"id": r["color_id"], "is_active": r["color_active"], "material_code": r["material_code"], "allow_without_stock": r["allow_without_stock"]}
        ok, why = availability(c, mats)
        r["available"], r["unavailable_reason"] = ok, why
        r["compatible"] = compatible(r["material_code"], mm)
        r["effective_surcharge_kop"] = r["surcharge_kop"] if r["surcharge_kop"] is not None else r["color_surcharge_kop"]
        r["effect_label"] = EFFECTS.get(r["effect"], r["effect"])
        out.append(r)
    return out


def has_palette(model_id: int) -> bool:
    return bool(db.q1("SELECT 1 FROM model_colors WHERE model_id=? AND is_active=1", (model_id,)))


def customer_palette(model_id: int, cooperation_type: str | None = None) -> list[dict]:
    """Only what the customer may actually order now (optionally for one cooperation mode)."""
    out = []
    for e in palette(model_id):
        if not (e["is_active"] and e["available"] and e["compatible"]):
            continue
        if cooperation_type and cooperation_type not in (e["modes"] or []):
            continue
        out.append({"id": e["color_id"], "name": e["name"], "material_code": e["material_code"], "manufacturer": e["manufacturer"],
                    "hex": e["hex"], "gradient": e["gradient"], "effect": e["effect"], "effect_label": e["effect_label"],
                    "surcharge_kop": e["effective_surcharge_kop"], "modes": e["modes"]})
    return out


def resolve_order_color(model_id: int, color_id, cooperation_type: str | None) -> dict:
    """The server-side gate. Returns {id, name, material_code, surcharge_kop, price_coef} or raises ColorError."""
    try:
        cid = int(color_id)
    except (TypeError, ValueError) as exc:
        raise ColorError("Некоректний колір") from exc
    e = next((x for x in palette(model_id) if x["color_id"] == cid), None)
    if not e or not e["is_active"]:
        raise ColorError("Цей колір недоступний для цієї моделі")
    if not e["compatible"]:
        raise ColorError("Колір несумісний з матеріалом моделі")
    if not e["available"]:
        raise ColorError(f"Колір «{e['name']}» зараз недоступний: {e['unavailable_reason']}")
    if cooperation_type and cooperation_type not in (e["modes"] or []):
        raise ColorError(f"Колір «{e['name']}» недоступний для режиму «{MODE_LABELS.get(cooperation_type, cooperation_type)}»")
    return {"id": cid, "name": e["name"], "material_code": e["material_code"], "surcharge_kop": int(e["effective_surcharge_kop"] or 0),
            "price_coef": e["price_coef"] or "1"}


def _check_assign(color: dict, model_id: int, allow_incompatible: bool) -> None:
    mm = model_material(model_id)
    if not allow_incompatible and not compatible(color["material_code"], mm):
        raise ColorError(f"Колір «{color['name']}» ({color['material_code']}) несумісний з матеріалом моделі ({mm}). "
                         "Підтвердьте призначення явно, якщо це свідомо.")


def _clean_modes(modes) -> list[str]:
    modes = [m for m in (modes or MODES) if m in MODES]
    if not modes:
        raise ColorError("Оберіть хоча б один режим замовлення")
    return modes


def set_palette(user_id: int | None, model_id: int, entries: list[dict], *, allow_incompatible=False, source="web") -> list[dict]:
    """Replace the model's palette. entries: [{color_id, surcharge_kop?(None = colour default), modes?, is_active?}].
    Colours left out are deactivated (kept for history), never deleted."""
    _model(model_id)
    seen = set()
    with db.tx():
        now = db.now()
        for i, e in enumerate(entries):
            c = _color(int(e["color_id"]))
            if c["id"] in seen:
                continue
            seen.add(c["id"])
            _check_assign(c, model_id, allow_incompatible)
            sur = e.get("surcharge_kop")
            if sur is not None and int(sur) < 0:
                raise ColorError("Доплата не може бути від'ємною")
            modes = _clean_modes(e.get("modes"))
            active = int(e.get("is_active", True))
            if db.q1("SELECT 1 FROM model_colors WHERE model_id=? AND color_id=?", (model_id, c["id"])):
                db.ex("""UPDATE model_colors SET surcharge_kop=?, modes_json=?, is_active=?, sort=?, updated_at=? WHERE model_id=? AND color_id=?""",
                      (sur, db.j(modes), active, i, now, model_id, c["id"]))
            else:
                db.ex("""INSERT INTO model_colors(model_id, color_id, surcharge_kop, modes_json, is_active, sort, created_by, created_at, updated_at)
                         VALUES (?,?,?,?,?,?,?,?,?)""", (model_id, c["id"], sur, db.j(modes), active, i, user_id, now, now))
        if seen:
            db.ex(f"UPDATE model_colors SET is_active=0, updated_at=? WHERE model_id=? AND color_id NOT IN ({','.join('?' * len(seen))})",
                  (now, model_id, *seen))
        else:
            db.ex("UPDATE model_colors SET is_active=0, updated_at=? WHERE model_id=?", (now, model_id))
        db.audit(user_id, "palette.set", "external_models", model_id, {"colors": sorted(seen)}, source)
    return palette(model_id)


def assign_colors(user_id: int | None, model_ids: list[int], color_ids: list[int], *, surcharge_kop=None, allow_incompatible=False,
                  source="web") -> dict:
    """Mass assignment: add (or re-activate) colours in several models' palettes. Other palette entries are untouched."""
    if not model_ids or not color_ids:
        raise ColorError("Оберіть моделі та кольори")
    added = 0
    with db.tx():
        now = db.now()
        for mid in model_ids:
            _model(mid)
            for cid in color_ids:
                c = _color(cid)
                _check_assign(c, mid, allow_incompatible)
                if db.q1("SELECT 1 FROM model_colors WHERE model_id=? AND color_id=?", (mid, cid)):
                    db.ex("UPDATE model_colors SET is_active=1, updated_at=?" + (", surcharge_kop=?" if surcharge_kop is not None else "")
                          + " WHERE model_id=? AND color_id=?", (now, *([surcharge_kop] if surcharge_kop is not None else []), mid, cid))
                else:
                    srt = db.q1("SELECT COALESCE(MAX(sort),0)+1 s FROM model_colors WHERE model_id=?", (mid,))["s"]
                    db.ex("""INSERT INTO model_colors(model_id, color_id, surcharge_kop, modes_json, is_active, sort, created_by, created_at, updated_at)
                             VALUES (?,?,?,?,1,?,?,?,?)""", (mid, cid, surcharge_kop, db.j(list(MODES)), srt, user_id, now, now))
                added += 1
        db.audit(user_id, "palette.assign", "external_models", None, {"models": model_ids, "colors": color_ids}, source)
    return {"assigned": added}


def remove_color(user_id: int | None, model_id: int, color_id: int, source="web") -> None:
    with db.tx():
        n = db.ex("UPDATE model_colors SET is_active=0, updated_at=? WHERE model_id=? AND color_id=?", (db.now(), model_id, color_id))
        db.audit(user_id, "palette.remove", "external_models", model_id, {"color_id": color_id}, source)
    return n


def copy_palette(user_id: int | None, from_model_id: int, to_model_ids: list[int], *, replace=True, allow_incompatible=False,
                 source="web") -> dict:
    src = [e for e in palette(from_model_id) if e["is_active"]]
    if not src:
        raise ColorError("У моделі-джерела немає активних кольорів")
    entries = [{"color_id": e["color_id"], "surcharge_kop": e["surcharge_kop"], "modes": e["modes"]} for e in src]
    for mid in to_model_ids:
        if mid == from_model_id:
            continue
        if replace:
            set_palette(user_id, mid, entries, allow_incompatible=allow_incompatible, source=source)
        else:
            cur = [{"color_id": e["color_id"], "surcharge_kop": e["surcharge_kop"], "modes": e["modes"]} for e in palette(mid) if e["is_active"]]
            have = {e["color_id"] for e in cur}
            set_palette(user_id, mid, cur + [e for e in entries if e["color_id"] not in have], allow_incompatible=allow_incompatible, source=source)
    return {"copied_to": [m for m in to_model_ids if m != from_model_id], "colors": len(entries)}
