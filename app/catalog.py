"""Catalog management services: ready products, prices, photos, stock movements, categories.

Shared by the web admin API and (later) the Telegram AI Admin — one implementation of the business rules,
one database. Every write is audited with its source ('web', 'telegram', 'ai', 'cli').
"""
from __future__ import annotations

import re
import secrets
from pathlib import Path

from . import config, db, tools
from .uploads import UploadError, _check

STOCK_REASONS = {"RECEIPT": "Надходження", "SALE": "Продаж", "RETURN": "Повернення", "WRITE_OFF": "Списання / брак",
                 "ADJUSTMENT": "Коригування", "INVENTORY": "Інвентаризація"}
IMAGE_EXT = {"jpg": "jpeg", "jpeg": "jpeg", "png": "png", "webp": "webp"}
# Image references a product may hold: original photos, admin uploads, or an https URL.
_IMG_OK = re.compile(r"^(/media/products/[\w.\-]+|/media/uploads/[0-9a-f]{32}\.(jpg|jpeg|png|webp)|https://[^\s\"'<>]+)$")
PUBLIC_PRODUCT_FIELDS = ("id", "sku", "title", "description", "category_slug", "price_kop", "stock", "images", "is_active", "updated_at")


class CatalogError(ValueError):
    pass


def _product(pid: int) -> dict:
    p = db.row(db.q1("SELECT * FROM products WHERE id=? AND deleted_at IS NULL", (pid,)))
    if not p:
        raise CatalogError("Товар не знайдено")
    return p


def public_product(p: dict) -> dict:
    """What a customer may see. Consignment / internal fields never leave the admin API."""
    return {k: p.get(k) for k in PUBLIC_PRODUCT_FIELDS}


def product_override(pid: int) -> dict:
    return db.row(db.q1("SELECT * FROM model_price_overrides WHERE product_id=? AND is_current=1 ORDER BY id DESC LIMIT 1", (pid,))) or {}


def admin_product(pid: int) -> dict:
    p = _product(pid)
    o = product_override(pid)
    p["consignment_price_kop"] = o.get("consignment_price_kop")
    p["min_price_kop"] = o.get("min_price_kop")
    p["wholesale"] = db.rows(db.q("SELECT min_qty, unit_price_kop FROM wholesale_tiers WHERE scope='PRODUCT' AND product_id=? AND is_current=1 ORDER BY min_qty", (pid,)))
    p["movements"] = db.rows(db.q("""SELECT m.*, u.name user_name FROM stock_movements m LEFT JOIN users u ON u.id=m.user_id
                                     WHERE m.product_id=? ORDER BY m.id DESC LIMIT 50""", (pid,)))
    return p


def validate_images(images: list[str]) -> list[str]:
    out = []
    for u in images:
        u = str(u).strip()
        if not _IMG_OK.match(u):
            raise CatalogError(f"Недопустиме посилання на фото: {u[:80]}")
        if u not in out:
            out.append(u)
    if len(out) > 30:
        raise CatalogError("Не більше 30 фото на товар")
    return out


def create_product(user_id: int | None, *, title: str, category_slug: str | None = None, description: str | None = None,
                   price_kop: int | None = None, images: list[str] | None = None, is_active: bool = False, source="web") -> int:
    if not (title or "").strip():
        raise CatalogError("Назва обов'язкова")
    cat = category_slug or "other"
    if not db.q1("SELECT 1 FROM categories WHERE slug=?", (cat,)):
        raise CatalogError("Невідома категорія")
    with db.tx():
        pid = db.ex("""INSERT INTO products(title, description, category_slug, price_kop, stock, images_json, is_active, created_at, updated_at)
                       VALUES (?,?,?,?,0,?,?,?,?)""", (title.strip(), description, cat, price_kop, db.j(validate_images(images or [])),
                                                     int(is_active), db.now(), db.now()))
        db.audit(user_id, "product.create", "products", pid, {"title": title}, source)
    return pid


def update_product(pid: int, user_id: int | None, fields: dict, source="web") -> dict:
    """fields: title, description, category_slug, price_kop (None = on request), is_active, images (ordered; first = main)."""
    sets, params = [], []
    if "title" in fields:
        if not (fields["title"] or "").strip():
            raise CatalogError("Назва обов'язкова")
        sets.append("title=?"); params.append(fields["title"].strip())
    if "description" in fields:
        sets.append("description=?"); params.append(fields["description"])
    if "category_slug" in fields:
        if not db.q1("SELECT 1 FROM categories WHERE slug=?", (fields["category_slug"],)):
            raise CatalogError("Невідома категорія")
        sets.append("category_slug=?"); params.append(fields["category_slug"])
    if "price_kop" in fields:
        v = fields["price_kop"]
        if v is not None and int(v) <= 0:
            raise CatalogError("Ціна має бути більшою за 0")
        sets.append("price_kop=?"); params.append(v)
    if "is_active" in fields:
        sets.append("is_active=?"); params.append(int(bool(fields["is_active"])))
    if "images" in fields:
        sets.append("images_json=?"); params.append(db.j(validate_images(fields["images"] or [])))
    with db.tx():
        _product(pid)
        if sets:
            db.ex(f"UPDATE products SET {', '.join(sets)}, updated_at=? WHERE id=?", params + [db.now(), pid])
        db.audit(user_id, "product.update", "products", pid, {k: v for k, v in fields.items() if k != "description"}, source)
        return admin_product(pid)


def delete_product(pid: int, user_id: int | None, source="web") -> None:
    """Remove a product from the catalog while retaining its references and history."""
    with db.tx():
        product = _product(pid)
        now = db.now()
        db.ex("UPDATE products SET deleted_at=?, updated_at=?, is_active=0 WHERE id=?", (now, now, pid))
        db.audit(user_id, "product.delete", "products", pid, {"sku": product["sku"], "title": product["title"]}, source)


def set_product_trade_prices(pid: int, user_id: int | None, *, consignment_kop=None, clear_consignment=False,
                             wholesale: list[dict] | None = None, source="web") -> None:
    """Consignment price (partner shops) + explicit wholesale tiers [{'min_qty', 'unit_price_kop'}].
    Uses the same override / tier tables the Pricing Engine reads, so estimates pick the prices up immediately."""
    with db.tx():
        _product(pid)
        if consignment_kop is not None or clear_consignment:
            prev = product_override(pid)
            if consignment_kop is not None and int(consignment_kop) <= 0:
                raise CatalogError("Ціна під реалізацію має бути > 0")
            db.ex("UPDATE model_price_overrides SET is_current=0 WHERE product_id=? AND is_current=1", (pid,))
            db.ex("""INSERT INTO model_price_overrides(product_id, retail_price_kop, consignment_price_kop, min_price_kop, custom_coef,
                     auto_locked, note, is_current, created_by, created_at) VALUES (?,NULL,?,?,NULL,0,?,1,?,?)""",
                  (pid, None if clear_consignment else consignment_kop, prev.get("min_price_kop"), "product trade prices", user_id, db.now()))
            db.audit(user_id, "product.consignment_price", "products", pid, {"consignment_kop": None if clear_consignment else consignment_kop}, source)
        if wholesale is not None:
            try:
                tools.set_item_wholesale("PRODUCT", pid, wholesale, user_id, source)
            except (ValueError, KeyError, TypeError) as exc:
                raise CatalogError(str(exc)) from exc


def adjust_stock(pid: int, user_id: int | None, *, delta: int, reason: str, note: str | None = None, source="web") -> dict:
    """The only way stock changes: a recorded movement. Stock can't go below zero."""
    if reason not in STOCK_REASONS:
        raise CatalogError("Невідомий тип складської операції")
    delta = int(delta)
    if delta == 0:
        raise CatalogError("Кількість не може бути 0")
    with db.tx():
        p = _product(pid)
        new = int(p["stock"]) + delta
        if new < 0:
            raise CatalogError(f"Недостатньо залишку: є {p['stock']}, списується {-delta}")
        db.ex("UPDATE products SET stock=?, updated_at=? WHERE id=?", (new, db.now(), pid))
        db.ex("""INSERT INTO stock_movements(product_id, delta, balance_after, reason, note, user_id, source, created_at)
                 VALUES (?,?,?,?,?,?,?,?)""", (pid, delta, new, reason, note, user_id, source, db.now()))
        db.audit(user_id, "stock.move", "products", pid, {"delta": delta, "reason": reason, "balance": new}, source)
    return {"stock": new}


def save_image(filename: str, data: bytes) -> str:
    """Validate (extension + magic bytes + size) and store a public product image. Returns its URL."""
    ext = Path(filename or "").suffix.lower().lstrip(".")
    if ext not in IMAGE_EXT:
        raise UploadError("Дозволені фото: JPG, PNG, WEBP")
    if not data:
        raise UploadError("Порожній файл")
    if len(data) > config.MAX_IMAGE_BYTES:
        raise UploadError(f"Фото більше за {config.MAX_IMAGE_BYTES // 1024 // 1024} МБ")
    _check(IMAGE_EXT[ext], data[:64], data, len(data))
    d = config.MEDIA_DIR / "uploads"
    d.mkdir(parents=True, exist_ok=True)
    name = f"{secrets.token_hex(16)}.{ext}"
    (d / name).write_bytes(data)
    return f"/media/uploads/{name}"


def add_product_images(pid: int, user_id: int | None, files: list[tuple[str, bytes]], source="web") -> dict:
    p = _product(pid)
    urls = [save_image(n, d) for n, d in files]
    return update_product(pid, user_id, {"images": (p.get("images") or []) + urls}, source)


# ───────────── categories ─────────────
_TR = dict(zip("абвгґдеєжзиіїйклмнопрстуфхцчшщьюя", ["a", "b", "v", "h", "g", "d", "e", "ie", "zh", "z", "y", "i", "i", "i", "k", "l", "m",
                                                    "n", "o", "p", "r", "s", "t", "u", "f", "kh", "ts", "ch", "sh", "shch", "", "iu", "ia"]))


def slugify(name: str) -> str:
    s = "".join(_TR.get(c, c) for c in name.lower())
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s[:60] or "category"


def create_category(user_id: int | None, name: str, slug: str | None = None, source="web") -> dict:
    name = (name or "").strip()
    if not name:
        raise CatalogError("Назва категорії обов'язкова")
    slug = slugify(slug or name)
    base, n = slug, 2
    while db.q1("SELECT 1 FROM categories WHERE slug=?", (slug,)):
        slug, n = f"{base}-{n}", n + 1
    sort = (db.q1("SELECT COALESCE(MAX(sort),0)+1 s FROM categories")["s"])
    with db.tx():
        db.ex("INSERT INTO categories(slug, name, sort) VALUES (?,?,?)", (slug, name, sort))
        db.audit(user_id, "category.create", "categories", slug, {"name": name}, source)
    return {"slug": slug, "name": name, "sort": sort}


def update_category(user_id: int | None, slug: str, *, name: str | None = None, sort: int | None = None, source="web") -> None:
    if not db.q1("SELECT 1 FROM categories WHERE slug=?", (slug,)):
        raise CatalogError("Категорію не знайдено")
    with db.tx():
        if name is not None:
            if not name.strip():
                raise CatalogError("Назва категорії обов'язкова")
            db.ex("UPDATE categories SET name=? WHERE slug=?", (name.strip(), slug))
        if sort is not None:
            db.ex("UPDATE categories SET sort=? WHERE slug=?", (int(sort), slug))
        db.audit(user_id, "category.update", "categories", slug, {"name": name, "sort": sort}, source)
