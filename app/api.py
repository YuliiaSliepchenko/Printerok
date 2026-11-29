"""REST API v1 for 3D HUB AI OS — shop, model explorer, pricing, unified requests, admin, supplier, Telegram."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, ValidationError

from . import catalog, config, db, drops, licenses, materials, partner_shops, pricing_service, providers, requests_service as rs, slicer, telegram, tools, uploads
from .money import dec, uah_to_kop
from .pricing import ITEM_TYPES, PricingError
from .security import (check_rate, client_ip, create_session, current_user, hash_password, public_user, rate,
                       require_admin, require_supplier, verify_password, COOKIE)

router = APIRouter(prefix="/api/v1")


def bad(msg: str, code: int = 400):
    raise HTTPException(code, msg)


def _kop_or_none(v) -> int | None:
    if v in (None, ""):
        return None
    try:
        return uah_to_kop(str(v).replace(",", "."))
    except ValueError as exc:
        bad(f"Некоректна сума: {v}")
        raise exc


# ═══════════════ auth / me ═══════════════
class LoginIn(BaseModel):
    email: str = Field(min_length=3, max_length=120)
    password: str = Field(min_length=1, max_length=200)


class RegisterIn(LoginIn):
    name: str = Field(min_length=1, max_length=120)
    phone: str | None = Field(default=None, max_length=40)
    password: str = Field(min_length=8, max_length=200)


@router.get("/me")
def me(user=Depends(current_user)):
    cart = db.q1("SELECT COUNT(*) c FROM cart_items ci JOIN carts c ON c.id=ci.cart_id WHERE c.user_id=?", (user["id"],))["c"]
    fav = db.q1("SELECT COUNT(*) c FROM favorites WHERE user_id=?", (user["id"],))["c"]
    unread = db.q1("SELECT COUNT(*) c FROM notifications WHERE channel='site' AND user_id=? AND status='UNREAD'", (user["id"],))["c"]
    return {"user": public_user(user), "cart_count": cart, "favorites_count": fav, "unread": unread,
            "telegram_configured": config.telegram_configured()}


@router.post("/auth/login", dependencies=[Depends(rate("auth"))])
def login(body: LoginIn, request: Request):
    from fastapi.responses import JSONResponse
    u = db.row(db.q1("SELECT * FROM users WHERE email=? COLLATE NOCASE", (body.email.strip(),)))
    if not u or not verify_password(body.password, u["password_hash"]):
        bad("Невірний e-mail або пароль", 401)
    resp = JSONResponse({"user": public_user(u)})
    create_session(u["id"], resp)
    db.audit(u["id"], "auth.login", "users", u["id"], {"ip": client_ip(request)})
    return resp


@router.post("/auth/register", dependencies=[Depends(rate("auth"))])
def register(body: RegisterIn, user=Depends(current_user)):
    if db.q1("SELECT 1 FROM users WHERE email=? COLLATE NOCASE", (body.email.strip(),)):
        bad("Такий e-mail вже зареєстровано")
    if not user["is_guest"]:
        bad("Ви вже увійшли")
    # Upgrade the guest account in place → favourites, cart and requests are kept.
    db.ex("UPDATE users SET email=?, name=?, phone=?, password_hash=?, is_guest=0 WHERE id=?",
          (body.email.strip(), body.name.strip(), body.phone, hash_password(body.password), user["id"]))
    return {"user": public_user(db.row(db.q1("SELECT * FROM users WHERE id=?", (user["id"],))))}


@router.post("/auth/logout")
def logout(request: Request):
    from fastapi.responses import JSONResponse
    tok = request.cookies.get(COOKIE)
    if tok:
        db.ex("DELETE FROM sessions WHERE token=?", (tok,))
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(COOKIE, path="/")
    return resp


@router.get("/notifications")
def my_notifications(user=Depends(current_user)):
    return db.rows(db.q("SELECT id, request_id, kind, payload_json, status, created_at FROM notifications WHERE channel='site' AND user_id=? ORDER BY id DESC LIMIT 50", (user["id"],)))


@router.post("/notifications/read")
def read_notifications(user=Depends(current_user)):
    db.ex("UPDATE notifications SET status='READ' WHERE channel='site' AND user_id=? AND status='UNREAD'", (user["id"],))
    return {"ok": True}


# ═══════════════ configurator options (public, no internal costs) ═══════════════
@router.get("/pricing/options")
def pricing_options():
    s = pricing_service.current_version()["settings"]
    mats = db.rows(db.q("SELECT code, name, color, available FROM material_rates WHERE is_current=1 ORDER BY code"))
    return {"materials": mats,
            "quality": {k: {"label": v["label"], "layer_height": v.get("layer_height"), "infill_pct": v.get("infill_pct")}
                        for k, v in s["quality_profiles"].items()},
            "strength": {k: v["label"] for k, v in s["strength_profiles"].items()},
            "min_order_kop": s["min_order_kop"], "min_unit_kop": s["min_unit_kop"]}


# ═══════════════ catalog: ready products ═══════════════
@router.get("/categories")
def categories():
    return db.rows(db.q("SELECT * FROM categories ORDER BY sort"))


@router.get("/products")
def products(category: str | None = None, q: str | None = None, page: int = 1, per_page: int = 48):
    where, params = ["is_active=1"], []
    if category:
        where.append("category_slug=?")
        params.append(category)
    if q:
        where.append("(title LIKE ? OR description LIKE ? OR sku LIKE ?)")
        params += [f"%{q}%"] * 3
    per_page = max(1, min(per_page, 96))
    total = db.q1(f"SELECT COUNT(*) c FROM products WHERE {' AND '.join(where)}", params)["c"]
    items = [catalog.public_product(r) for r in db.rows(db.q(f"SELECT * FROM products WHERE {' AND '.join(where)} ORDER BY id LIMIT ? OFFSET ?",
                                                             params + [per_page, (max(page, 1) - 1) * per_page]))]
    return {"items": items, "total": total, "page": page, "has_more": page * per_page < total}


@router.get("/products/{pid}")
def product(pid: int):
    p = db.row(db.q1("SELECT * FROM products WHERE id=? AND is_active=1", (pid,)))
    if not p:
        bad("Товар не знайдено", 404)
    p = catalog.public_product(p)
    p["wholesale"] = db.rows(db.q("SELECT min_qty, unit_price_kop FROM wholesale_tiers WHERE scope='PRODUCT' AND product_id=? AND is_current=1 ORDER BY min_qty", (pid,)))
    return p


# ═══════════════ model explorer ═══════════════
_provider_cache: dict[str, Any] = {}


@router.get("/model-providers")
def model_providers():
    rows_ = db.rows(db.q("SELECT * FROM model_providers ORDER BY sort"))
    caps = db.rows(db.q("SELECT * FROM provider_capabilities"))
    counts = {r["provider_id"]: r["c"] for r in db.q("SELECT provider_id, COUNT(*) c FROM external_models WHERE is_published=1 GROUP BY provider_id")}
    for p in rows_:
        p["capabilities"] = [c for c in caps if c["provider_id"] == p["id"]]
        p["models_count"] = counts.get(p["id"], 0)
        adapter = providers.REGISTRY.get(p["id"])
        p["live_api"] = bool(adapter and "LIVE_API" in adapter.modes)
    return rows_


def _search(request: Request, user, provider=None, q="", category=None, sort="new", page=1, commercial_only=False,
            has_price=False, has_print_data=False):
    if provider and provider not in providers.REGISTRY:
        bad("Невідоме джерело", 404)
    res = providers.search_local(provider_id=provider, query=(q or "")[:100], category=category, page=page, sort=sort,
                                 viewer_id=user["id"], viewer_is_admin=user["role"] == "admin",
                                 commercial_only=commercial_only, has_price=has_price, has_print_data=has_print_data)
    for m in res.get("items", []):  # palette models are ordered by colour on the model page
        m["has_palette"] = materials.has_palette(m["id"])
        m["palette_preview"] = [{"name": c["name"], "hex": c["hex"], "gradient": c["gradient"]}
                                for c in materials.customer_palette(m["id"])[:8]] if m["has_palette"] else []
    return res


@router.get("/models")
def list_models(request: Request, provider: str | None = None, q: str | None = None, category: str | None = None,
                sort: str = "new", page: int = 1, commercial_only: bool = False, has_price: bool = False,
                has_print_data: bool = False, user=Depends(current_user)):
    return _search(request, user, provider, q, category, sort, page, commercial_only, has_price, has_print_data)


@router.get("/models/search")
def search_models(request: Request, q: str = "", provider: str | None = None, category: str | None = None,
                  sort: str = "new", page: int = 1, user=Depends(current_user)):
    res = _search(request, user, provider, q, category, sort, page)
    res["external_browse"] = [{"provider": p.id, "name": p.name, "url": p.browse_url(q)} for p in providers.REGISTRY.values()
                              if p.search_url_template]
    res["note"] = "Пошук виконується серед моделей, імпортованих у PrinterOk. Live API зовнішніх платформ не підключено."
    return res


def _model_detail(m: dict, user: dict) -> dict:
    if not m["is_published"] and user["role"] != "admin" and m.get("created_by") != user["id"]:
        bad("Модель не знайдено", 404)
    out = providers.public_model(m)
    prof = pricing_service.model_profile(model_id=m["id"])
    out["print_profile"] = ({k: prof.get(k) for k in ("name", "source", "material", "quality", "weight_g", "support_weight_g",
                                                      "print_time_seconds", "plates_per_unit", "colors_count", "layer_height", "infill")}
                            if prof else None)
    lic = licenses.effective(pricing_service.current_license(m["id"]))
    out["license"] = {k: lic.get(k) for k in ("status", "license_type", "print_right", "sale_right", "image_right", "terms_url",
                                              "verified_at", "expires_at")}
    out["license"]["label"] = licenses.STATUS_LABELS.get(lic["status"], lic["status"])
    ov = db.row(db.q1("SELECT retail_price_kop, auto_locked FROM model_price_overrides WHERE model_id=? AND is_current=1 ORDER BY id DESC LIMIT 1", (m["id"],)))
    out["fixed_price_kop"] = ov["retail_price_kop"] if ov else None
    out["auto_locked"] = bool(ov and ov["auto_locked"])
    out["wholesale"] = db.rows(db.q("SELECT min_qty, unit_price_kop FROM wholesale_tiers WHERE scope='MODEL' AND model_id=? AND is_current=1 ORDER BY min_qty", (m["id"],)))
    adapter = providers.REGISTRY.get(m["provider_id"])
    out["provider_browse_url"] = adapter.base_url if adapter else None
    out["is_favorite"] = bool(db.q1("SELECT 1 FROM favorites WHERE user_id=? AND model_id=?", (user["id"], m["id"])))
    out["has_palette"] = materials.has_palette(m["id"])
    out["palette"] = materials.customer_palette(m["id"])   # only allowed + available colours
    return out


@router.get("/drops")
def public_drops():
    return drops.public_list()


@router.get("/drops/{number}")
def public_drop(number: int, user=Depends(current_user)):
    try:
        return drops.public_drop(number, user["id"])
    except PricingError as exc:
        bad(str(exc), 404)


@router.get("/models/{mid}/colors")
def model_colors(mid: int, cooperation_type: str | None = None):
    m = db.q1("SELECT is_published FROM external_models WHERE id=?", (mid,))
    if not m or not m["is_published"]:
        bad("Модель не знайдено", 404)
    return {"has_palette": materials.has_palette(mid), "colors": materials.customer_palette(mid, cooperation_type)}


@router.get("/models/by-ref/{provider}/{external_id:path}")
def model_by_ref(provider: str, external_id: str, user=Depends(current_user)):
    m = db.row(db.q1("SELECT * FROM external_models WHERE provider_id=? AND external_id=?", (provider, external_id)))
    if not m:
        bad("Модель не знайдено", 404)
    return _model_detail(m, user)


@router.get("/models/{mid}")
def model_detail(mid: int, user=Depends(current_user)):
    m = db.row(db.q1("SELECT * FROM external_models WHERE id=?", (mid,)))
    if not m:
        bad("Модель не знайдено", 404)
    return _model_detail(m, user)


class DetectIn(BaseModel):
    url: str = Field(max_length=2000)


@router.post("/models/detect")
def detect_link(body: DetectIn, user=Depends(current_user)):
    """Local URL parsing only — the server never requests the URL (no SSRF)."""
    try:
        p, parsed = providers.detect(body.url)
    except ValueError as exc:
        bad(str(exc))
    existing = db.q1("SELECT id FROM external_models WHERE provider_id=? AND external_id=?", (p.id, parsed.external_id))
    mapping = db.rows(db.q("SELECT external_category, category_slug FROM category_mappings WHERE provider_id=?", (p.id,)))
    return {"provider_id": p.id, "provider_name": p.name, "external_id": parsed.external_id, "canonical_url": parsed.canonical_url,
            "suggested_title": parsed.slug_title, "existing_model_id": existing["id"] if existing else None,
            "category_mappings": mapping, "live_metadata": False,
            "note": "Метадані не завантажуються автоматично — live API не підключено. Заповніть дані вручну."}


class ImportIn(BaseModel):
    url: str = Field(max_length=2000)
    title: str | None = Field(default=None, max_length=200)
    author: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=4000)
    categories: list[str] = []
    external_category: str | None = Field(default=None, max_length=120)
    tags: list[str] = []
    image_url: str | None = Field(default=None, max_length=1000)
    image_permission: str = "UNKNOWN"
    license_type: str | None = Field(default=None, max_length=80)
    weight_g: str | None = None
    print_time_hours: str | None = None
    material: str | None = None
    dims_mm: list[str | None] | None = None
    publish: bool = False


@router.post("/models/import", dependencies=[Depends(rate("write"))])
def import_model(body: ImportIn, user=Depends(current_user)):
    try:
        return providers.import_model(user, body.model_dump(), source="web")
    except ValueError as exc:
        bad(str(exc))


@router.post("/models/upload", dependencies=[Depends(rate("upload"))])
async def upload_model(files: list[UploadFile] = File(...), rights_declared: bool = Form(False), user=Depends(current_user)):
    if len(files) > config.MAX_FILES_PER_UPLOAD:
        bad(f"Не більше {config.MAX_FILES_PER_UPLOAD} файлів за раз")
    out = []
    for f in files:
        data = await f.read(config.MAX_UPLOAD_BYTES + 1)
        try:
            out.append(uploads.store(user["id"], f.filename or "file", data, rights_declared))
        except uploads.UploadError as exc:
            bad(f"{f.filename}: {exc}")
    db.audit(user["id"], "upload.create", "customer_uploads", ",".join(str(u["id"]) for u in out))
    return {"uploads": out}


@router.get("/uploads")
def my_uploads(user=Depends(current_user)):
    return [uploads.public_upload(u) for u in db.rows(db.q("SELECT * FROM customer_uploads WHERE user_id=? ORDER BY id DESC", (user["id"],)))]


@router.get("/uploads/{uid}/download")
def download_upload(uid: int, user=Depends(current_user)):
    u = db.row(db.q1("SELECT * FROM customer_uploads WHERE id=?", (uid,)))
    if not u or not uploads.can_access(u, user):
        bad("Файл не знайдено", 404)
    db.audit(user["id"], "upload.download", "customer_uploads", uid)
    return FileResponse(uploads.path_of(u), filename=u["original_name"], media_type="application/octet-stream",
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"})


# ═══════════════ favorites & collections ═══════════════
class RefIn(BaseModel):
    item_type: str
    product_id: int | None = None
    model_id: int | None = None


def _check_ref(body) -> tuple[int | None, int | None]:
    if body.item_type == "READY_PRODUCT" and body.product_id and db.q1("SELECT 1 FROM products WHERE id=? AND deleted_at IS NULL", (body.product_id,)):
        return body.product_id, None
    if body.item_type == "EXTERNAL_MODEL" and body.model_id and db.q1("SELECT 1 FROM external_models WHERE id=?", (body.model_id,)):
        return None, body.model_id
    bad("Некоректна позиція")


def _hydrate(items: list[dict]) -> list[dict]:
    for it in items:
        if it.get("product_id"):
            p = db.row(db.q1("SELECT id, title, price_kop, images_json, category_slug FROM products WHERE id=? AND deleted_at IS NULL", (it["product_id"],)))
            it["ref"] = p and {"id": p["id"], "title": p["title"], "price_kop": p["price_kop"], "image": (p["images"] or [None])[0],
                               "category": p["category_slug"], "link": f"/products/{p['id']}"}
        elif it.get("model_id"):
            m = db.row(db.q1("SELECT * FROM external_models WHERE id=?", (it["model_id"],)))
            if m:
                pm = providers.public_model(m)
                it["ref"] = {"id": m["id"], "title": m["title"], "price_kop": pm.get("price_kop"),
                             "image": (pm["images"] or [None])[0], "provider": pm["provider_name"], "source_url": m["source_url"],
                             "license": m["commercial_license_status"], "link": f"/models/{m['provider_id']}/{m['external_id']}"}
    return items


@router.get("/favorites")
def favorites(user=Depends(current_user)):
    return _hydrate(db.rows(db.q("SELECT * FROM favorites WHERE user_id=? ORDER BY id DESC", (user["id"],))))


@router.post("/favorites", dependencies=[Depends(rate("write"))])
def toggle_favorite(body: RefIn, user=Depends(current_user)):
    pid, mid = _check_ref(body)
    ex = db.q1("SELECT id FROM favorites WHERE user_id=? AND product_id IS ? AND model_id IS ?", (user["id"], pid, mid))
    with db.tx():
        if ex:
            db.ex("DELETE FROM favorites WHERE id=?", (ex["id"],))
            if mid:
                db.ex("UPDATE external_models SET likes_count=MAX(0, likes_count-1) WHERE id=?", (mid,))
            return {"favorite": False}
        db.ex("INSERT INTO favorites(user_id, item_type, product_id, model_id, created_at) VALUES (?,?,?,?,?)",
              (user["id"], body.item_type, pid, mid, db.now()))
        if mid:
            db.ex("UPDATE external_models SET likes_count=likes_count+1 WHERE id=?", (mid,))
    return {"favorite": True}


class CollectionIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)


def _own_collection(cid: int, user) -> dict:
    c = db.row(db.q1("SELECT * FROM model_collections WHERE id=?", (cid,)))
    if not c or c["user_id"] != user["id"]:
        bad("Колекцію не знайдено", 404)
    return c


@router.get("/collections")
def collections(user=Depends(current_user)):
    cs = db.rows(db.q("SELECT * FROM model_collections WHERE user_id=? ORDER BY id", (user["id"],)))
    for c in cs:
        c["items"] = _hydrate(db.rows(db.q("SELECT * FROM model_collection_items WHERE collection_id=? ORDER BY id", (c["id"],))))
    return cs


@router.post("/collections", dependencies=[Depends(rate("write"))])
def create_collection(body: CollectionIn, user=Depends(current_user)):
    if db.q1("SELECT COUNT(*) c FROM model_collections WHERE user_id=?", (user["id"],))["c"] >= 50:
        bad("Забагато колекцій")
    cid = db.ex("INSERT INTO model_collections(user_id, name, created_at) VALUES (?,?,?)", (user["id"], body.name.strip(), db.now()))
    return {"id": cid, "name": body.name.strip(), "items": []}


@router.patch("/collections/{cid}")
def rename_collection(cid: int, body: CollectionIn, user=Depends(current_user)):
    _own_collection(cid, user)
    db.ex("UPDATE model_collections SET name=? WHERE id=?", (body.name.strip(), cid))
    return {"ok": True}


@router.delete("/collections/{cid}")
def delete_collection(cid: int, user=Depends(current_user)):
    _own_collection(cid, user)
    db.ex("DELETE FROM model_collections WHERE id=?", (cid,))
    return {"ok": True}


class CollectionItemIn(RefIn):
    qty: int = Field(default=1, ge=1, le=100000)
    comment: str | None = Field(default=None, max_length=500)


@router.post("/collections/{cid}/items", dependencies=[Depends(rate("write"))])
def add_collection_item(cid: int, body: CollectionItemIn, user=Depends(current_user)):
    _own_collection(cid, user)
    pid, mid = _check_ref(body)
    db.ex("""INSERT INTO model_collection_items(collection_id, item_type, product_id, model_id, qty, comment, created_at) VALUES (?,?,?,?,?,?,?)
             ON CONFLICT(collection_id, product_id, model_id) DO UPDATE SET qty=excluded.qty, comment=excluded.comment""",
          (cid, body.item_type, pid, mid, body.qty, body.comment, db.now()))
    return {"ok": True}


class CollectionItemPatch(BaseModel):
    qty: int | None = Field(default=None, ge=1, le=100000)
    comment: str | None = Field(default=None, max_length=500)


@router.patch("/collections/{cid}/items/{iid}")
def patch_collection_item(cid: int, iid: int, body: CollectionItemPatch, user=Depends(current_user)):
    _own_collection(cid, user)
    if body.qty is not None:
        db.ex("UPDATE model_collection_items SET qty=? WHERE id=? AND collection_id=?", (body.qty, iid, cid))
    if body.comment is not None:
        db.ex("UPDATE model_collection_items SET comment=? WHERE id=? AND collection_id=?", (body.comment, iid, cid))
    return {"ok": True}


@router.delete("/collections/{cid}/items/{iid}")
def delete_collection_item(cid: int, iid: int, user=Depends(current_user)):
    _own_collection(cid, user)
    db.ex("DELETE FROM model_collection_items WHERE id=? AND collection_id=?", (iid, cid))
    return {"ok": True}


@router.post("/collections/{cid}/to-cart")
def collection_to_cart(cid: int, user=Depends(current_user)):
    _own_collection(cid, user)
    items = db.rows(db.q("SELECT * FROM model_collection_items WHERE collection_id=?", (cid,)))
    cart_id = _cart_id(user)
    with db.tx():
        for it in items:
            db.ex("""INSERT INTO cart_items(cart_id, item_type, product_id, model_id, qty, options_json, comment, created_at)
                     VALUES (?,?,?,?,?,?,?,?)""", (cart_id, it["item_type"], it["product_id"], it["model_id"], it["qty"], "{}", it["comment"], db.now()))
    return {"added": len(items)}


# ═══════════════ cart (draft request) ═══════════════
def _cart_id(user) -> int:
    c = db.q1("SELECT id FROM carts WHERE user_id=?", (user["id"],))
    if c:
        return c["id"]
    return db.ex("INSERT INTO carts(user_id, updated_at) VALUES (?,?)", (user["id"], db.now()))


class CartItemIn(BaseModel):
    item_type: str
    product_id: int | None = None
    model_id: int | None = None
    upload_ids: list[int] = []
    title: str | None = Field(default=None, max_length=200)
    qty: int = Field(default=1, ge=1, le=100000)
    options: dict = {}
    comment: str | None = Field(default=None, max_length=2000)


def _validate_cart_item(body: CartItemIn, user) -> None:
    if body.item_type not in ITEM_TYPES:
        bad("Невідомий тип позиції")
    if body.item_type == "READY_PRODUCT" and not db.q1("SELECT 1 FROM products WHERE id=? AND is_active=1", (body.product_id,)):
        bad("Товар не знайдено")
    if body.item_type == "EXTERNAL_MODEL":
        m = db.q1("SELECT is_published, created_by FROM external_models WHERE id=?", (body.model_id,))
        if not m or (not m["is_published"] and m["created_by"] != user["id"] and user["role"] != "admin"):
            bad("Модель не знайдено")
    if body.item_type == "CUSTOMER_UPLOADED_MODEL":
        if not body.upload_ids:
            bad("Додайте хоча б один файл")
        for uid in body.upload_ids:
            u = db.q1("SELECT user_id FROM customer_uploads WHERE id=?", (uid,))
            if not u or u["user_id"] != user["id"]:
                bad("Файл не знайдено")
    if body.item_type == "CUSTOM_MODEL" and not (body.comment or body.upload_ids):
        bad("Опишіть індивідуальне замовлення")
    for uid in body.upload_ids:  # attachments to custom requests must also be the customer's own
        u = db.q1("SELECT user_id FROM customer_uploads WHERE id=?", (uid,))
        if not u or u["user_id"] != user["id"]:
            bad("Файл не знайдено")
    try:
        from .pricing import normalize_options
        opts = normalize_options(body.options)
    except (PricingError, ValueError) as exc:
        bad(str(exc))
    _check_color(body.item_type, body.model_id, opts)


def _check_color(item_type: str, model_id: int | None, opts: dict) -> None:
    """Server gate: palette models accept only a colour from their palette; other items accept no palette colour."""
    if item_type != "EXTERNAL_MODEL":
        if opts.get("color_id") is not None or opts.get("drop_item_id") is not None:
            bad("Колір і партію можна обрати лише для моделі")
        return
    if opts.get("drop_item_id") is not None:
        try:
            drops.resolve_order(opts["drop_item_id"], model_id, opts.get("color_id"), None, strict=True)
        except PricingError as exc:
            bad(str(exc))
        return
    if opts.get("color_id") is not None:
        try:
            materials.resolve_order_color(model_id, opts["color_id"], None)
        except PricingError as exc:
            bad(str(exc))
    elif materials.has_palette(model_id):
        bad("Оберіть колір із доступних для цієї моделі")


def _line_estimate(it: dict, user) -> dict:
    try:
        return pricing_service.run_estimate(persist=False, item_type=it["item_type"], qty=it["qty"], options=it.get("options") or {},
                                            user_id=user["id"], model_id=it.get("model_id"), product_id=it.get("product_id"),
                                            upload_ids=it.get("upload_ids") or [],
                                            cooperation_type=it.get("cooperation_type", "RETAIL"), purpose=it.get("purpose", "PERSONAL"))
    except PricingError as exc:
        return {"unit_price_kop": None, "total_price_kop": None, "accuracy": "UNKNOWN", "mode": "MANUAL_QUOTE",
                "manual_reasons": [str(exc)], "warnings": [], "options": it.get("options") or {}}


@router.get("/cart")
def get_cart(cooperation_type: str = "RETAIL", purpose: str = "PERSONAL", user=Depends(current_user)):
    cid = _cart_id(user)
    items = _hydrate(db.rows(db.q("SELECT * FROM cart_items WHERE cart_id=? ORDER BY id", (cid,))))
    known, unpriced = 0, 0
    for it in items:
        it["cooperation_type"], it["purpose"] = cooperation_type, purpose
        e = _line_estimate(it, user)
        it["estimate"] = {k: e.get(k) for k in ("unit_price_kop", "total_price_kop", "accuracy", "mode", "manual_reasons", "warnings",
                                                "pricing_version")}
        it["options"] = e.get("options") or it.get("options")
        if it["item_type"] == "EXTERNAL_MODEL" and it.get("model_id"):
            did = (it.get("options") or {}).get("drop_item_id")
            if did:
                try:
                    it["palette"] = drops.customer_colors(int(did))
                    di = db.q1("SELECT d.number FROM drop_items i JOIN drops d ON d.id=i.drop_id WHERE i.id=?", (int(did),))
                    it["drop_label"] = f"Партія №{di['number']:03d}" if di else None
                except PricingError:
                    it["palette"] = []
            else:
                it["palette"] = materials.customer_palette(it["model_id"], cooperation_type)
        if it["item_type"] in ("CUSTOMER_UPLOADED_MODEL", "CUSTOM_MODEL"):
            it["files"] = [uploads.public_upload(db.row(u)) for u in
                           db.q(f"SELECT * FROM customer_uploads WHERE id IN ({','.join('?' * len(it['upload_ids']))})", it["upload_ids"])] \
                if it.get("upload_ids") else []
        if e.get("total_price_kop") is None:
            unpriced += 1
        else:
            known += e["total_price_kop"]
    s = pricing_service.current_version()["settings"]
    return {"items": items, "known_total_kop": known, "unpriced_count": unpriced, "min_order_kop": s["min_order_kop"]}


@router.post("/cart/items", dependencies=[Depends(rate("write"))])
def add_cart_item(body: CartItemIn, user=Depends(current_user)):
    _validate_cart_item(body, user)
    cid = _cart_id(user)
    if db.q1("SELECT COUNT(*) c FROM cart_items WHERE cart_id=?", (cid,))["c"] >= 200:
        bad("Забагато позицій у заявці")
    iid = db.ex("""INSERT INTO cart_items(cart_id, item_type, product_id, model_id, upload_ids_json, title, qty, options_json, comment, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (cid, body.item_type, body.product_id if body.item_type == "READY_PRODUCT" else None,
                 body.model_id if body.item_type == "EXTERNAL_MODEL" else None, db.j(body.upload_ids), body.title, body.qty,
                 db.j(body.options), body.comment, db.now()))
    return {"id": iid}


class CartItemPatch(BaseModel):
    qty: int | None = Field(default=None, ge=1, le=100000)
    options: dict | None = None
    comment: str | None = Field(default=None, max_length=2000)


@router.patch("/cart/items/{iid}")
def patch_cart_item(iid: int, body: CartItemPatch, user=Depends(current_user)):
    cid = _cart_id(user)
    it = db.row(db.q1("SELECT * FROM cart_items WHERE id=? AND cart_id=?", (iid, cid)))
    if not it:
        bad("Позицію не знайдено", 404)
    if body.options is not None:
        try:
            from .pricing import normalize_options
            opts = normalize_options(body.options)
        except (PricingError, ValueError) as exc:
            bad(str(exc))
        _check_color(it["item_type"], it.get("model_id"), opts)
        # options changed → any stored estimate for this line is invalid
        db.ex("UPDATE cart_items SET options_json=?, estimate_id=NULL WHERE id=?", (db.j(body.options), iid))
    if body.qty is not None:
        db.ex("UPDATE cart_items SET qty=?, estimate_id=NULL WHERE id=?", (body.qty, iid))
    if body.comment is not None:
        db.ex("UPDATE cart_items SET comment=? WHERE id=?", (body.comment, iid))
    return {"ok": True}


@router.delete("/cart/items/{iid}")
def delete_cart_item(iid: int, user=Depends(current_user)):
    db.ex("DELETE FROM cart_items WHERE id=? AND cart_id=?", (iid, _cart_id(user)))
    return {"ok": True}


# ═══════════════ estimates ═══════════════
class EstimateIn(BaseModel):
    item_type: str
    product_id: int | None = None
    model_id: int | None = None
    upload_ids: list[int] = []
    qty: int = Field(default=1, ge=1, le=100000)
    options: dict = {}
    purpose: str = "PERSONAL"
    cooperation_type: str = "RETAIL"
    manual: dict | None = None   # calculator: {"weight_g": "120", "print_time_hours": "5.5", "material": "PLA", "colors_count": 1}


@router.post("/estimates", dependencies=[Depends(rate("estimate"))])
def create_estimate(body: EstimateIn, user=Depends(current_user)):
    if body.item_type not in ITEM_TYPES:
        bad("Невідомий тип позиції")
    adhoc = None
    if body.manual:
        try:
            w = dec(str(body.manual.get("weight_g", "")).replace(",", "."))
            h = dec(str(body.manual.get("print_time_hours", "")).replace(",", "."))
        except ValueError:
            bad("Вкажіть вагу (г) та час друку (год)")
        if not (0 < w <= 50000 and 0 < h <= 2000):
            bad("Вага 0–50 000 г, час 0–2000 год")
        adhoc = {"weight_g": str(w), "support_weight_g": "0", "print_time_seconds": int(h * 3600),
                 "material": str(body.manual.get("material") or body.options.get("material") or "PLA").upper(),
                 "quality": "STANDARD", "colors_count": int(body.manual.get("colors_count") or 1),
                 "plates_per_unit": int(body.manual.get("plates") or 1)}
    if body.item_type == "EXTERNAL_MODEL":
        m = db.q1("SELECT is_published, created_by FROM external_models WHERE id=?", (body.model_id,))
        if not m or (not m["is_published"] and m["created_by"] != user["id"] and user["role"] != "admin"):
            bad("Модель не знайдено", 404)
    if body.upload_ids:
        for uid in body.upload_ids:
            u = db.q1("SELECT user_id FROM customer_uploads WHERE id=?", (uid,))
            if not u or (u["user_id"] != user["id"] and user["role"] != "admin"):
                bad("Файл не знайдено", 404)
    try:
        res = pricing_service.run_estimate(item_type=body.item_type, qty=body.qty, options=body.options, user_id=user["id"],
                                           model_id=body.model_id, product_id=body.product_id, upload_ids=body.upload_ids,
                                           purpose=body.purpose, cooperation_type=body.cooperation_type, adhoc_profile=adhoc)
    except PricingError as exc:
        bad(str(exc))
    return _estimate_public(res, user)


def _estimate_public(res: dict, user) -> dict:
    """Customers see price, accuracy and a cost breakdown of their own estimate; admins additionally see raw cost."""
    if user["role"] != "admin":
        res = {k: v for k, v in res.items() if k not in ("cost_kop", "material_rate_id", "printer_rate_id", "override_id")}
        res["lines"] = [ln for ln in res.get("lines", []) if ln["code"] not in ("cost_total", "markup", "margin")]
    return res


@router.get("/estimates/{eid}")
def get_estimate(eid: int, user=Depends(current_user)):
    e = db.row(db.q1("SELECT * FROM print_estimates WHERE id=?", (eid,)))
    if not e or (e["user_id"] != user["id"] and user["role"] != "admin"):
        bad("Прорахунок не знайдено", 404)
    stale, reasons = pricing_service.is_stale(e)
    snap = e.get("snapshot") or {}
    out = {**snap, "estimate_id": e["id"], "created_at": e["created_at"], "is_stale": stale, "stale_reasons": reasons}
    return _estimate_public(out, user)


# ═══════════════ unified print requests ═══════════════
class RequestIn(BaseModel):
    contact_name: str = Field(max_length=120)
    contact_phone: str | None = Field(default=None, max_length=40)
    contact_email: str | None = Field(default=None, max_length=120)
    contact_telegram: str | None = Field(default=None, max_length=60)
    customer_type: str = "RETAIL"
    cooperation_type: str = "RETAIL"
    purpose: str | None = None
    desired_date: str | None = Field(default=None, max_length=20)
    comment: str | None = Field(default=None, max_length=2000)
    items: list[CartItemIn] | None = None   # optional explicit items (e.g. one model → manual quote)


@router.post("/print-requests", dependencies=[Depends(rate("write"))])
def create_request(body: RequestIn, user=Depends(current_user)):
    explicit = None
    if body.items is not None:
        if not body.items or len(body.items) > 50:
            bad("Від 1 до 50 позицій")
        explicit = []
        for it in body.items:
            _validate_cart_item(it, user)
            explicit.append({"item_type": it.item_type, "product_id": it.product_id if it.item_type == "READY_PRODUCT" else None,
                             "model_id": it.model_id if it.item_type == "EXTERNAL_MODEL" else None, "upload_ids": it.upload_ids,
                             "title": it.title, "qty": it.qty, "options": it.options, "comment": it.comment})
    try:
        r = rs.submit(user, body.model_dump(exclude={"items"}), explicit_items=explicit)
    except rs.RequestError as exc:
        bad(str(exc))
    telegram.notify_async(r["id"])
    return rs.for_customer(r)


@router.get("/print-requests")
def my_requests(user=Depends(current_user)):
    out = []
    for r in db.q("SELECT id FROM quote_requests WHERE user_id=? ORDER BY id DESC", (user["id"],)):
        out.append(rs.for_customer(rs.get_request(r["id"])))
    return out


def _my_request(rid: int, user) -> dict:
    try:
        r = rs.get_request(rid)
    except rs.RequestError:
        bad("Заявку не знайдено", 404)
    if r["user_id"] != user["id"] and user["role"] != "admin":
        bad("Заявку не знайдено", 404)
    return r


@router.get("/print-requests/{rid}")
def my_request(rid: int, user=Depends(current_user)):
    return rs.for_customer(_my_request(rid, user))


@router.post("/print-requests/{rid}/accept")
def accept_request(rid: int, user=Depends(current_user)):
    _my_request(rid, user)
    try:
        return rs.for_customer(rs.accept_quote(rid, user))
    except rs.RequestError as exc:
        bad(str(exc))


@router.post("/print-requests/{rid}/cancel")
def cancel_request(rid: int, user=Depends(current_user)):
    _my_request(rid, user)
    try:
        return rs.for_customer(rs.change_status(rid, "CANCELLED", actor=user, actor_label="client", role="customer", source="web"))
    except rs.RequestError as exc:
        bad(str(exc))


# ═══════════════ admin ═══════════════
admin = APIRouter(prefix="/api/v1/admin", dependencies=[Depends(require_admin), Depends(rate("write"))])


_weak_cache: dict[str, bool] = {}


def weak_password_accounts() -> list[str]:
    """Staff accounts still using a password that was published in old docs (cached per hash: PBKDF2 is slow on purpose)."""
    out = []
    for u in db.q("SELECT email, password_hash FROM users WHERE role IN ('admin','supplier') AND password_hash IS NOT NULL"):
        h = u["password_hash"]
        if h not in _weak_cache:
            _weak_cache[h] = any(verify_password(pw, h) for pw in config.KNOWN_DEFAULT_PASSWORDS)
        if _weak_cache[h]:
            out.append(u["email"])
    return out


@admin.get("/dashboard")
def dashboard():
    c = lambda sql, p=(): db.q1(sql, p)["c"]  # noqa: E731
    return {
        "requests_new": c("SELECT COUNT(*) c FROM quote_requests WHERE status='NEW'"),
        "requests_pricing": c("SELECT COUNT(*) c FROM quote_requests WHERE status IN ('NEW','ACCEPTED','PRICING','NEEDS_CLARIFICATION') AND unpriced_count>0"),
        "requests_total": c("SELECT COUNT(*) c FROM quote_requests"),
        "models": c("SELECT COUNT(*) c FROM external_models"),
        "models_unpublished": c("SELECT COUNT(*) c FROM external_models WHERE is_published=0"),
        "licenses_unknown": c("SELECT COUNT(*) c FROM external_models WHERE commercial_license_status='UNKNOWN'"),
        "products": c("SELECT COUNT(*) c FROM products WHERE deleted_at IS NULL"),
        "telegram_configured": config.telegram_configured(),
        "telegram_failed": c("SELECT COUNT(*) c FROM notifications WHERE channel='telegram' AND status='FAILED'"),
        "top_liked": tools.top_liked_models(5),
        "pricing_version": pricing_service.current_version()["version"],
        "weak_password_accounts": weak_password_accounts(),
        "admins": [u["email"] for u in db.q("SELECT email FROM users WHERE role='admin' ORDER BY id")],
    }


@admin.get("/pricing")
def admin_pricing():
    cur = pricing_service.current_version()
    return {
        "current": cur,
        "versions": db.rows(db.q("SELECT id, version, note, created_at, created_by, is_current FROM pricing_rule_versions ORDER BY version DESC LIMIT 50")),
        "rules": db.rows(db.q("SELECT * FROM pricing_rules ORDER BY priority")),
        "materials": db.rows(db.q("SELECT * FROM material_rates WHERE is_current=1 ORDER BY code")),
        "printers": db.rows(db.q("SELECT * FROM printer_rates WHERE is_current=1 ORDER BY is_default DESC, printer_id")),
        "category_rules": db.rows(db.q("SELECT * FROM category_pricing_rules WHERE is_current=1 ORDER BY category_slug, rule_type")),
        "global_wholesale": db.rows(db.q("SELECT * FROM wholesale_tiers WHERE scope='GLOBAL' AND is_current=1 ORDER BY min_qty")),
    }


class PricingPatch(BaseModel):
    settings: dict
    note: str | None = Field(default=None, max_length=300)


@admin.patch("/pricing")
def patch_pricing(body: PricingPatch, user=Depends(require_admin)):
    try:
        return pricing_service.save_settings(body.settings, user["id"], body.note)
    except (PricingError, ValueError, KeyError, TypeError) as exc:
        bad(f"Помилка налаштувань: {exc}")


@admin.get("/pricing/versions/{vid}")
def pricing_version(vid: int):
    return db.row(db.q1("SELECT * FROM pricing_rule_versions WHERE id=?", (vid,)))


@admin.get("/materials/history/{code}")
def material_history(code: str):
    return db.rows(db.q("SELECT * FROM material_rates WHERE code=? ORDER BY id DESC", (code.upper(),)))


class MaterialIn(BaseModel):
    code: str = Field(min_length=1, max_length=20)
    name: str | None = None
    purchase_price_per_kg_uah: str | None = None
    rate_per_g_uah: str | None = None
    density_g_cm3: str | None = None
    color: str | None = None
    manufacturer: str | None = None
    complexity_coef: str | None = None
    multicolor_coef: str | None = None
    min_cost_uah: str | None = None
    extra_cost_uah: str | None = None
    available: bool | None = None
    effective_from: str | None = None


def _material_payload(m: MaterialIn) -> dict:
    d: dict[str, Any] = {k: v for k, v in m.model_dump().items() if v is not None and k not in ("code",)}
    for src, dst in (("purchase_price_per_kg_uah", "purchase_price_per_kg_kop"), ("min_cost_uah", "min_cost_kop"),
                     ("extra_cost_uah", "extra_cost_kop")):
        if src in d:
            d[dst] = _kop_or_none(d.pop(src))
    if "rate_per_g_uah" in d:
        v = d.pop("rate_per_g_uah")
        d["rate_per_g_kop"] = str(dec(v.replace(",", ".")) * 100) if v not in ("",) else ""
    return d


@admin.post("/materials")
def upsert_material(body: MaterialIn, user=Depends(require_admin)):
    try:
        return tools.upsert_material(body.code, _material_payload(body), user["id"])
    except ValueError as exc:
        bad(str(exc))


class MaterialBulkIn(BaseModel):
    items: list[MaterialIn] = []
    percent: str | None = None          # bulk change of purchase price for codes
    codes: list[str] = []


@admin.post("/materials/bulk")
def bulk_materials(body: MaterialBulkIn, user=Depends(require_admin)):
    out = []
    try:
        with db.tx():
            for m in body.items:
                out.append(tools.upsert_material(m.code, _material_payload(m), user["id"]))
            if body.percent:
                f = 1 + dec(body.percent) / 100
                for code in body.codes:
                    cur = pricing_service.material(code)
                    if cur:
                        from .money import kop
                        out.append(tools.upsert_material(code, {"purchase_price_per_kg_kop": kop(dec(cur["purchase_price_per_kg_kop"]) * f)}, user["id"]))
    except ValueError as exc:
        bad(str(exc))
    return {"updated": len(out)}


class PrinterIn(BaseModel):
    printer_id: str = Field(min_length=1, max_length=40)
    printer_model: str = Field(min_length=1, max_length=120)
    technology: str = "FDM"
    rate_mode: str = "SINGLE_HOURLY"
    hourly_rate_uah: str | None = None
    average_power_w: int | None = Field(default=None, ge=0, le=10000)
    electricity_rate_uah: str | None = None
    depreciation_rate_uah: str | None = None
    maintenance_rate_uah: str | None = None
    operator_rate_uah: str | None = None
    supported_materials: list[str] = []
    bed_x_mm: int | None = Field(default=None, ge=1, le=2000)
    bed_y_mm: int | None = Field(default=None, ge=1, le=2000)
    bed_z_mm: int | None = Field(default=None, ge=1, le=2000)
    is_default: bool = False


@admin.post("/printers")
def upsert_printer(body: PrinterIn, user=Depends(require_admin)):
    if body.rate_mode not in ("SINGLE_HOURLY", "DETAILED"):
        bad("rate_mode: SINGLE_HOURLY або DETAILED")
    hourly = _kop_or_none(body.hourly_rate_uah)
    if body.rate_mode == "SINGLE_HOURLY" and not hourly:
        bad("Для єдиного тарифу вкажіть погодинну ставку")
    if body.rate_mode == "DETAILED" and (body.average_power_w is None or not body.electricity_rate_uah):
        bad("Для детального розрахунку вкажіть потужність і тариф електроенергії")
    elec = str(dec(body.electricity_rate_uah.replace(",", ".")) * 100) if body.electricity_rate_uah else None
    with db.tx():
        db.ex("UPDATE printer_rates SET is_current=0 WHERE printer_id=? AND is_current=1", (body.printer_id,))
        if body.is_default:
            db.ex("UPDATE printer_rates SET is_default=0 WHERE is_current=1")
        pid = db.ex("""INSERT INTO printer_rates(printer_id, printer_model, technology, rate_mode, hourly_rate_kop, average_power_w,
                       electricity_rate_kop, depreciation_rate_kop, maintenance_rate_kop, operator_rate_kop, supported_materials_json,
                       bed_x_mm, bed_y_mm, bed_z_mm, is_default, is_current, effective_from, created_by, created_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1,?,?,?)""",
                    (body.printer_id, body.printer_model, body.technology, body.rate_mode,
                     hourly if body.rate_mode == "SINGLE_HOURLY" else None, body.average_power_w, elec,
                     _kop_or_none(body.depreciation_rate_uah) if body.rate_mode == "DETAILED" else None,
                     _kop_or_none(body.maintenance_rate_uah) if body.rate_mode == "DETAILED" else None,
                     _kop_or_none(body.operator_rate_uah), db.j([m.upper() for m in body.supported_materials]),
                     body.bed_x_mm, body.bed_y_mm, body.bed_z_mm, int(body.is_default), db.now()[:10], user["id"], db.now()))
        if not db.q1("SELECT 1 FROM printer_rates WHERE is_current=1 AND is_default=1"):
            db.ex("UPDATE printer_rates SET is_default=1 WHERE id=?", (pid,))
        db.audit(user["id"], "printer.upsert", "printer_rates", pid, {"printer_id": body.printer_id, "mode": body.rate_mode})
    return db.row(db.q1("SELECT * FROM printer_rates WHERE id=?", (pid,)))


class CategoryRuleIn(BaseModel):
    category_slug: str
    rule_type: str
    unit_price_uah: str | None = None
    coef: str | None = None
    remove: bool = False


@admin.post("/category-rules")
def category_rule(body: CategoryRuleIn, user=Depends(require_admin)):
    if body.rule_type not in ("FIXED_UNIT", "COEF") or not db.q1("SELECT 1 FROM categories WHERE slug=?", (body.category_slug,)):
        bad("Некоректне правило")
    with db.tx():
        db.ex("UPDATE category_pricing_rules SET is_current=0 WHERE category_slug=? AND rule_type=? AND is_current=1",
              (body.category_slug, body.rule_type))
        if not body.remove:
            price = _kop_or_none(body.unit_price_uah) if body.rule_type == "FIXED_UNIT" else None
            coef = str(dec(body.coef)) if body.rule_type == "COEF" and body.coef else None
            if (body.rule_type == "FIXED_UNIT" and not price) or (body.rule_type == "COEF" and (not coef or dec(coef) <= 0)):
                bad("Вкажіть ціну або коефіцієнт > 0")
            db.ex("INSERT INTO category_pricing_rules(category_slug, rule_type, unit_price_kop, coef, is_current, created_by, created_at) VALUES (?,?,?,?,1,?,?)",
                  (body.category_slug, body.rule_type, price, coef, user["id"], db.now()))
        db.audit(user["id"], "category_rule.set", "categories", body.category_slug, body.model_dump())
    return {"ok": True}


class BumpIn(BaseModel):
    category: str
    percent: str


@admin.post("/category-bump")
def category_bump(body: BumpIn, user=Depends(require_admin)):
    try:
        return tools.bump_category_prices(body.category, body.percent, user["id"])
    except ValueError as exc:
        bad(str(exc))


class GlobalWholesaleIn(BaseModel):
    tiers: list[dict]


@admin.post("/wholesale/global")
def global_wholesale(body: GlobalWholesaleIn, user=Depends(require_admin)):
    try:
        return tools.set_global_wholesale(body.tiers, user["id"])
    except (ValueError, KeyError) as exc:
        bad(str(exc))


class ModelPriceIn(BaseModel):
    model_ids: list[int] = Field(min_length=1, max_length=500)
    retail_uah: str | None = None
    consignment_uah: str | None = None
    min_uah: str | None = None
    custom_coef: str | None = None
    auto_locked: bool | None = None
    wholesale: list[dict] | None = None      # [{"min_qty": 20, "unit_uah": "180"}]
    clear: bool = False
    allow_below_min: bool = False
    note: str | None = None


@admin.post("/model-prices")
def model_prices(body: ModelPriceIn, user=Depends(require_admin)):
    """Single or bulk: applies to new estimates only — accepted quotes are frozen in quote_versions."""
    try:
        with db.tx():
            for mid in body.model_ids:
                if body.clear:
                    tools.clear_model_price(mid, user["id"])
                    continue
                tools.set_model_price(mid, user["id"], retail_kop=_kop_or_none(body.retail_uah),
                                      consignment_kop=_kop_or_none(body.consignment_uah), min_price_kop=_kop_or_none(body.min_uah),
                                      custom_coef=body.custom_coef, auto_locked=body.auto_locked, note=body.note,
                                      allow_below_min=body.allow_below_min)
                if body.wholesale is not None:
                    tools.set_item_wholesale("MODEL", mid, [{"min_qty": t["min_qty"], "unit_price_kop": _kop_or_none(t["unit_uah"]),
                                                             "allow_below_min": body.allow_below_min} for t in body.wholesale], user["id"])
    except (ValueError, KeyError) as exc:
        bad(str(exc))
    return {"updated": len(body.model_ids)}


class CustomerPriceIn(BaseModel):
    user_id: int
    model_id: int | None = None
    product_id: int | None = None
    unit_uah: str | None = None


@admin.post("/customer-prices")
def customer_price(body: CustomerPriceIn, user=Depends(require_admin)):
    if not (body.model_id or body.product_id):
        bad("model_id або product_id")
    col, ref = ("model_id", body.model_id) if body.model_id else ("product_id", body.product_id)
    with db.tx():
        db.ex(f"UPDATE customer_prices SET is_current=0 WHERE user_id=? AND {col}=?", (body.user_id, ref))
        if body.unit_uah:
            db.ex(f"INSERT INTO customer_prices(user_id, {col}, unit_price_kop, is_current, created_by, created_at) VALUES (?,?,?,1,?,?)",
                  (body.user_id, ref, _kop_or_none(body.unit_uah), user["id"], db.now()))
        db.audit(user["id"], "customer_price.set", col, ref, body.model_dump())
    return {"ok": True}


@admin.get("/models")
def admin_models(q: str | None = None, provider: str | None = None, page: int = 1, user=Depends(require_admin)):
    res = providers.search_local(provider_id=provider, query=q or "", page=page, per_page=60, viewer_is_admin=True)
    for m in res["items"]:
        ov = db.row(db.q1("SELECT * FROM model_price_overrides WHERE model_id=? AND is_current=1 ORDER BY id DESC LIMIT 1", (m["id"],)))
        m["override"] = ov
        prof = pricing_service.model_profile(model_id=m["id"])
        m["profile"] = prof
        m["all_images"] = db.rows(db.q("SELECT * FROM external_model_images WHERE model_id=? ORDER BY sort, id", (m["id"],)))
        m["wholesale_tiers"] = db.rows(db.q("SELECT min_qty, unit_price_kop FROM wholesale_tiers WHERE scope='MODEL' AND model_id=? AND is_current=1 ORDER BY min_qty", (m["id"],)))
        m["model_material"] = materials.model_material(m["id"])
        m["palette"] = [{k: e[k] for k in ("color_id", "name", "hex", "gradient", "material_code", "available", "compatible",
                                           "effective_surcharge_kop", "unavailable_reason")}
                        for e in materials.palette(m["id"]) if e["is_active"]]
    return res


class ModelPatch(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    author: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=4000)
    categories: list[str] | None = None
    tags: list[str] | None = None
    is_published: bool | None = None
    material: str | None = None
    nozzle_size: str | None = None
    layer_height: str | None = None
    infill: str | None = None
    dim_x_mm: str | None = None
    dim_y_mm: str | None = None
    dim_z_mm: str | None = None
    file_formats: list[str] | None = None
    add_image_url: str | None = Field(default=None, max_length=1000)
    image_permission: str | None = None
    remove_image_id: int | None = None


@admin.patch("/models/{mid}")
def patch_model(mid: int, body: ModelPatch, user=Depends(require_admin)):
    if not db.q1("SELECT 1 FROM external_models WHERE id=?", (mid,)):
        bad("Модель не знайдено", 404)
    d = body.model_dump(exclude_none=True)
    with db.tx():
        sets, params = [], []
        for k in ("title", "author", "description", "material", "nozzle_size", "layer_height", "infill", "dim_x_mm", "dim_y_mm", "dim_z_mm"):
            if k in d:
                if k.startswith("dim_") and d[k] != "":
                    try:
                        if dec(d[k]) <= 0:
                            raise ValueError
                    except ValueError:
                        bad("Розмір має бути додатним числом (мм)")
                sets.append(f"{k}=?")
                params.append(d[k] or None)
        if "categories" in d:
            cats = [c for c in d["categories"] if db.q1("SELECT 1 FROM categories WHERE slug=?", (c,))]
            sets.append("categories_json=?")
            params.append(db.j(cats or ["other"]))
        if "tags" in d:
            sets.append("tags_json=?")
            params.append(db.j(d["tags"][:30]))
        if "file_formats" in d:
            sets.append("file_formats_json=?")
            params.append(db.j([f.upper() for f in d["file_formats"]][:10]))
        if "is_published" in d:
            sets.append("is_published=?")
            params.append(int(d["is_published"]))
        if "image_permission" in d and d["image_permission"] in ("ALLOWED", "NOT_ALLOWED", "UNKNOWN"):
            sets.append("image_usage_permission=?")
            params.append(d["image_permission"])
            db.ex("UPDATE external_model_images SET usage_permission=? WHERE model_id=?", (d["image_permission"], mid))
        if sets:
            db.ex(f"UPDATE external_models SET {', '.join(sets)}, updated_at=? WHERE id=?", params + [db.now(), mid])
        if d.get("add_image_url"):
            if not d["add_image_url"].startswith(("https://", "/media/")):
                bad("Зображення — лише https-посилання")
            db.ex("INSERT INTO external_model_images(model_id, url, usage_permission, sort) VALUES (?,?,?,?)",
                  (mid, d["add_image_url"], d.get("image_permission") or "UNKNOWN", 99))
        if d.get("remove_image_id"):
            db.ex("DELETE FROM external_model_images WHERE id=? AND model_id=?", (d["remove_image_id"], mid))
        db.audit(user["id"], "model.update", "external_models", mid, d)
    return {"ok": True}


@admin.delete("/models/{mid}")
def delete_model(mid: int, user=Depends(require_admin)):
    if db.q1("SELECT 1 FROM quote_request_items WHERE model_id=?", (mid,)):
        db.ex("UPDATE external_models SET is_published=0 WHERE id=?", (mid,))
        return {"ok": True, "note": "Модель використовується в заявках — її приховано, а не видалено"}
    with db.tx():
        db.ex("DELETE FROM favorites WHERE model_id=?", (mid,))
        db.ex("DELETE FROM cart_items WHERE model_id=?", (mid,))
        db.ex("DELETE FROM print_estimates WHERE model_id=?", (mid,))
        db.ex("DELETE FROM slicing_jobs WHERE model_id=?", (mid,))
        db.ex("DELETE FROM license_verifications WHERE model_id=?", (mid,))
        db.ex("DELETE FROM model_import_jobs WHERE result_model_id=?", (mid,))
        db.ex("DELETE FROM external_models WHERE id=?", (mid,))
        db.audit(user["id"], "model.delete", "external_models", mid)
    return {"ok": True}


class ProfileIn(BaseModel):
    name: str = Field(default="Ручні дані", max_length=120)
    source: str = "SLICED"        # SLICED (from Bambu Studio etc.) / PROVIDER_PROFILE / MANUAL_ESTIMATE
    material: str = "PLA"
    quality: str = "STANDARD"
    weight_g: str
    support_weight_g: str | None = "0"
    print_time_hours: str
    plates_per_unit: int | None = Field(default=1, ge=1, le=100)
    units_per_plate: int | None = Field(default=None, ge=1, le=1000)
    colors_count: int = Field(default=1, ge=1, le=16)
    layer_height: str | None = None
    infill: str | None = None
    nozzle_size: str | None = None


@admin.post("/models/{mid}/profiles")
def add_profile(mid: int, body: ProfileIn, user=Depends(require_admin)):
    if body.source not in ("SLICED", "PROVIDER_PROFILE", "MANUAL_ESTIMATE"):
        bad("Некоректне джерело даних")
    try:
        w, s, h = dec(body.weight_g.replace(",", ".")), dec((body.support_weight_g or "0").replace(",", ".")), dec(body.print_time_hours.replace(",", "."))
    except ValueError:
        bad("Вага та час — числа")
    if w <= 0 or h <= 0 or s < 0:
        bad("Вага та час мають бути > 0")
    with db.tx():
        db.ex("UPDATE model_print_profiles SET is_default=0 WHERE model_id=?", (mid,))
        pid = db.ex("""INSERT INTO model_print_profiles(model_id, name, source, slicer, material, quality, nozzle_size, layer_height, infill,
                       weight_g, support_weight_g, print_time_seconds, plates_per_unit, units_per_plate, colors_count, is_default, created_by, created_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1,?,?)""",
                    (mid, body.name, body.source, "Bambu Studio (вручну)" if body.source == "SLICED" else None, body.material.upper(),
                     body.quality.upper(), body.nozzle_size, body.layer_height, body.infill, str(w), str(s), int(h * 3600),
                     body.plates_per_unit, body.units_per_plate, body.colors_count, user["id"], db.now()))
        db.ex("UPDATE external_models SET estimated_weight_g=?, estimated_print_time_seconds=?, updated_at=? WHERE id=?",
              (str(w), int(h * 3600), db.now(), mid))
        db.audit(user["id"], "model.profile.add", "external_models", mid, {"profile_id": pid, "source": body.source})
    return db.row(db.q1("SELECT * FROM model_print_profiles WHERE id=?", (pid,)))


class ToProductIn(BaseModel):
    price_uah: str
    stock: int = Field(default=0, ge=0)


@admin.post("/models/{mid}/to-product")
def model_to_product(mid: int, body: ToProductIn, user=Depends(require_admin)):
    m = db.row(db.q1("SELECT * FROM external_models WHERE id=?", (mid,)))
    if not m:
        bad("Модель не знайдено", 404)
    lic = licenses.effective(pricing_service.current_license(mid))
    if m["provider_id"] != "own" and (lic["status"] != "VERIFIED_COMMERCIAL" or lic["sale_right"] != "ALLOWED"):
        bad("Зберегти як постійний товар можна лише з підтвердженою комерційною ліцензією")
    imgs = providers.public_model(m)["images"]
    pid = db.ex("""INSERT INTO products(title, description, category_slug, price_kop, stock, images_json, source_model_id, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?)""", (m["title"], m["description"], (m["categories"] or ["other"])[0],
                                                   _kop_or_none(body.price_uah), body.stock, db.j(imgs), mid, db.now(), db.now()))
    db.audit(user["id"], "model.to_product", "products", pid, {"model_id": mid})
    return {"product_id": pid}


@admin.get("/providers")
def admin_providers():
    rows_ = model_providers()
    for p in rows_:
        adapter = providers.REGISTRY.get(p["id"])
        p["check"] = adapter.check_provider_status() if adapter else None
        p["import_jobs"] = db.q1("SELECT COUNT(*) c FROM model_import_jobs WHERE provider_id=?", (p["id"],))["c"]
        p["mappings"] = db.rows(db.q("SELECT * FROM category_mappings WHERE provider_id=? ORDER BY external_category", (p["id"],)))
    return rows_


class ProviderPatch(BaseModel):
    enabled: bool | None = None
    add_mapping: dict | None = None     # {"external_category": "...", "category_slug": "..."}
    remove_mapping_id: int | None = None


@admin.patch("/providers/{pid}")
def patch_provider(pid: str, body: ProviderPatch, user=Depends(require_admin)):
    if pid not in providers.REGISTRY:
        bad("Невідомий провайдер", 404)
    if body.enabled is not None:
        db.ex("UPDATE model_providers SET enabled=? WHERE id=?", (int(body.enabled), pid))
    if body.add_mapping:
        slug = body.add_mapping.get("category_slug")
        ext = (body.add_mapping.get("external_category") or "").strip()[:120]
        if not ext or not db.q1("SELECT 1 FROM categories WHERE slug=?", (slug,)):
            bad("Некоректне зіставлення")
        db.ex("INSERT OR REPLACE INTO category_mappings(provider_id, external_category, category_slug) VALUES (?,?,?)", (pid, ext, slug))
    if body.remove_mapping_id:
        db.ex("DELETE FROM category_mappings WHERE id=? AND provider_id=?", (body.remove_mapping_id, pid))
    db.audit(user["id"], "provider.update", "model_providers", pid, body.model_dump())
    return {"ok": True}


@admin.post("/providers/{pid}/check")
def check_provider(pid: str):
    adapter = providers.REGISTRY.get(pid)
    if not adapter:
        bad("Невідомий провайдер", 404)
    st = adapter.check_provider_status()
    db.ex("UPDATE model_providers SET status=?, status_checked_at=? WHERE id=?", (st["status"], db.now(), pid))
    return st


@admin.get("/licenses")
def admin_licenses(status: str | None = None):
    where = "WHERE m.commercial_license_status=?" if status else ""
    rs_ = db.q(f"""SELECT m.id, m.title, m.provider_id, m.source_url, m.author, m.commercial_license_status, m.license_type,
                   m.image_usage_permission, l.print_right, l.sale_right, l.image_right, l.terms_url, l.proof, l.verified_at,
                   l.expires_at, l.license_cost_kop
                   FROM external_models m LEFT JOIN external_model_licenses l ON l.model_id=m.id AND l.is_current=1 {where}
                   ORDER BY m.id DESC""", (status,) if status else ())
    return db.rows(rs_)


@admin.get("/licenses/{mid}/history")
def license_history(mid: int):
    return db.rows(db.q("SELECT v.*, u.name user_name FROM license_verifications v LEFT JOIN users u ON u.id=v.user_id WHERE v.model_id=? ORDER BY v.id DESC", (mid,)))


class LicenseIn(BaseModel):
    status: str
    license_type: str | None = Field(default=None, max_length=80)
    print_right: str = "UNKNOWN"
    sale_right: str = "UNKNOWN"
    image_right: str = "UNKNOWN"
    author: str | None = Field(default=None, max_length=120)
    terms_url: str | None = Field(default=None, max_length=1000)
    proof: str | None = Field(default=None, max_length=2000)
    license_cost_uah: str | None = None
    expires_at: str | None = Field(default=None, max_length=10)
    note: str | None = Field(default=None, max_length=500)


@admin.post("/licenses/{mid}")
def set_license(mid: int, body: LicenseIn, user=Depends(require_admin)):
    if not db.q1("SELECT 1 FROM external_models WHERE id=?", (mid,)):
        bad("Модель не знайдено", 404)
    data = body.model_dump()
    data["license_cost_kop"] = _kop_or_none(data.pop("license_cost_uah"))
    try:
        return licenses.set_license(mid, data, user["id"])
    except ValueError as exc:
        bad(str(exc))


@admin.get("/slicing-jobs")
def slicing_jobs():
    return {"adapters": [a.status() for a in slicer.ADAPTERS.values()],
            "jobs": db.rows(db.q("""SELECT j.*, m.title model_title, u.original_name upload_name FROM slicing_jobs j
                                    LEFT JOIN external_models m ON m.id=j.model_id LEFT JOIN customer_uploads u ON u.id=j.upload_id
                                    ORDER BY j.id DESC LIMIT 200"""))}


class SlicingJobIn(BaseModel):
    slicer: str = "manual"
    model_id: int | None = None
    upload_id: int | None = None
    request_item_id: int | None = None
    material: str | None = "PLA"
    qty: int = Field(default=1, ge=1, le=1000)
    options: dict = {}


@admin.post("/slicing-jobs")
def create_slicing_job(body: SlicingJobIn, user=Depends(require_admin)):
    try:
        return slicer.create_job(slicer=body.slicer, model_id=body.model_id, upload_id=body.upload_id, request_item_id=body.request_item_id,
                                 material=body.material, options=body.options, qty=body.qty, user_id=user["id"])
    except ValueError as exc:
        bad(str(exc))


class SlicingResultIn(BaseModel):
    weight_g: str
    support_weight_g: str | None = "0"
    print_time_hours: str
    plates: int = Field(default=1, ge=1, le=200)
    material: str | None = None
    quality: str | None = "STANDARD"
    colors_count: int = Field(default=1, ge=1, le=16)
    layer_height: str | None = None
    infill: str | None = None
    name: str | None = None


@admin.post("/slicing-jobs/{jid}/result")
def slicing_result(jid: int, body: SlicingResultIn, user=Depends(require_admin)):
    d = body.model_dump()
    try:
        d["print_time_seconds"] = int(dec(d.pop("print_time_hours").replace(",", ".")) * 3600)
        d["weight_g"] = d["weight_g"].replace(",", ".")
        d["support_weight_g"] = (d["support_weight_g"] or "0").replace(",", ".")
        return slicer.record_manual_result(jid, d, user["id"])
    except ValueError as exc:
        bad(str(exc))


@admin.get("/requests")
def admin_requests(status: str | None = None):
    where = "WHERE status=?" if status else ""
    rs_ = db.rows(db.q(f"SELECT * FROM quote_requests {where} ORDER BY id DESC LIMIT 300", (status,) if status else ()))
    for r in rs_:
        r["status_label"] = rs.STATUSES.get(r["status"], r["status"])
        r["items_count"] = db.q1("SELECT COUNT(*) c FROM quote_request_items WHERE request_id=?", (r["id"],))["c"]
    return rs_


@admin.get("/requests/{rid}")
def admin_request(rid: int):
    try:
        r = rs.get_request(rid)
    except rs.RequestError:
        bad("Заявку не знайдено", 404)
    for it in r["items"]:
        if it["estimate_id"]:
            e = db.row(db.q1("SELECT * FROM print_estimates WHERE id=?", (it["estimate_id"],)))
            it["estimate"] = {"lines": db.rows(db.q("SELECT code, label, amount_kop, detail FROM estimate_items WHERE estimate_id=?", (e["id"],))),
                              "cost_kop": e["cost_kop"], "warnings": e["warnings"], "manual_reasons": (e.get("snapshot") or {}).get("manual_reasons"),
                              "production": (e.get("snapshot") or {}).get("production")}
            it["estimate"]["is_stale"], it["estimate"]["stale_reasons"] = pricing_service.is_stale(e)
        if it.get("upload_ids"):
            it["files"] = [uploads.public_upload(db.row(u)) for u in
                           db.q(f"SELECT * FROM customer_uploads WHERE id IN ({','.join('?' * len(it['upload_ids']))})", it["upload_ids"])]
    r["production_blockers"] = licenses.production_check(rid)
    r["telegram_log"] = db.rows(db.q("SELECT id, status, error, created_at, kind FROM notifications WHERE channel='telegram' AND request_id=? ORDER BY id DESC", (rid,)))
    r["suppliers"] = db.rows(db.q("SELECT id, name, email FROM users WHERE role='supplier'"))
    r["customer"] = public_user(db.row(db.q1("SELECT * FROM users WHERE id=?", (r["user_id"],))))
    return r


class StatusIn(BaseModel):
    status: str
    note: str | None = Field(default=None, max_length=500)


@admin.post("/requests/{rid}/status")
def admin_status(rid: int, body: StatusIn, user=Depends(require_admin)):
    try:
        return rs.change_status(rid, body.status, actor=user, actor_label=user.get("name") or "owner", role="admin", source="web", note=body.note)
    except rs.RequestError as exc:
        bad(str(exc))


class AssignIn(BaseModel):
    supplier_id: int | None


@admin.post("/requests/{rid}/assign")
def assign_supplier(rid: int, body: AssignIn, user=Depends(require_admin)):
    if body.supplier_id and not db.q1("SELECT 1 FROM users WHERE id=? AND role='supplier'", (body.supplier_id,)):
        bad("Постачальника не знайдено")
    db.ex("UPDATE quote_requests SET assigned_supplier_id=?, updated_at=? WHERE id=?", (body.supplier_id, db.now(), rid))
    db.audit(user["id"], "request.assign", "quote_requests", rid, {"supplier_id": body.supplier_id})
    return {"ok": True}


class ItemPriceIn(BaseModel):
    unit_uah: str
    allow_below_min: bool = False


@admin.post("/requests/{rid}/items/{iid}/price")
def item_price(rid: int, iid: int, body: ItemPriceIn, user=Depends(require_admin)):
    try:
        return rs.set_item_price(rid, iid, _kop_or_none(body.unit_uah), user, body.allow_below_min)
    except rs.RequestError as exc:
        bad(str(exc))


class RightsIn(BaseModel):
    verified: bool


@admin.post("/requests/{rid}/items/{iid}/rights")
def item_rights(rid: int, iid: int, body: RightsIn, user=Depends(require_admin)):
    db.ex("UPDATE quote_request_items SET rights_verified=? WHERE id=? AND request_id=?", (int(body.verified), iid, rid))
    db.audit(user["id"], "request.item_rights", "quote_request_items", iid, {"verified": body.verified})
    return {"ok": True}


class ConfirmIn(BaseModel):
    request_id: int
    prices_uah: dict[str, str] = {}
    allow_below_min: bool = False


@admin.post("/confirm-quote")
def confirm_quote(body: ConfirmIn, user=Depends(require_admin)):
    prices = {int(k): _kop_or_none(v) for k, v in body.prices_uah.items() if v not in (None, "")}
    try:
        return rs.confirm_quote(body.request_id, user, prices, body.allow_below_min)
    except rs.RequestError as exc:
        bad(str(exc))


@admin.post("/requests/{rid}/telegram-resend")
def telegram_resend(rid: int, background: BackgroundTasks):
    background.add_task(telegram.resend, rid)
    return {"queued": True, "configured": config.telegram_configured()}


@admin.get("/products")
def admin_products():
    rows_ = db.rows(db.q("SELECT * FROM products WHERE deleted_at IS NULL ORDER BY id DESC"))
    cons = {r["product_id"]: r["consignment_price_kop"] for r in db.q(
        "SELECT product_id, consignment_price_kop FROM model_price_overrides WHERE product_id IS NOT NULL AND is_current=1")}
    for r in rows_:
        r["consignment_price_kop"] = cons.get(r["id"])
    return rows_


def _cat(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except (catalog.CatalogError, uploads.UploadError) as exc:
        bad(str(exc))


@admin.get("/products/{pid}")
def admin_product(pid: int):
    p = _cat(catalog.admin_product, pid)
    p["stock_reasons"] = catalog.STOCK_REASONS
    return p


class ProductIn(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    category_slug: str | None = None
    price_uah: str | None = None            # "" = price on request
    is_active: bool | None = None
    images: list[str] | None = None
    consignment_uah: str | None = None      # "" = clear
    wholesale: list[dict] | None = None     # [{"min_qty": 10, "unit_uah": "180"}]


@admin.post("/products")
def create_product(body: ProductIn, user=Depends(require_admin)):
    pid = _cat(catalog.create_product, user["id"], title=body.title or "", category_slug=body.category_slug,
               description=body.description, price_kop=_kop_or_none(body.price_uah), images=body.images or [],
               is_active=bool(body.is_active))
    return {"id": pid}


class ManualProductIn(ProductIn):
    stock_qty: int = Field(default=0, ge=0, le=100000)


def _product_wholesale(tiers: list[dict] | None) -> list[dict] | None:
    if tiers is None:
        return None
    try:
        result = [{"min_qty": int(t.get("min_qty") or 0), "unit_price_kop": _kop_or_none(t.get("unit_uah"))} for t in tiers]
    except (ValueError, TypeError, OverflowError):
        bad("Вкажіть цілу кількість для кожного оптового рівня")
    if any(t["unit_price_kop"] is None for t in result):
        bad("Вкажіть ціну для кожного оптового рівня")
    return result


@admin.post("/products/manual", dependencies=[Depends(rate("upload"))])
async def create_manual_product(payload: str = Form(...), files: list[UploadFile] = File(default=[]), user=Depends(require_admin)):
    try:
        body = ManualProductIn.model_validate_json(payload)
    except ValidationError:
        bad("Перевірте назву, опис і початковий залишок товару", 422)
    if len(files) > 10:
        bad("Не більше 10 фото за раз")
    retail = _kop_or_none(body.price_uah)
    if retail is not None and retail <= 0:
        bad("Ціна має бути більшою за 0")
    consignment = _kop_or_none(body.consignment_uah)
    wholesale = _product_wholesale(body.wholesale)
    images = _cat(catalog.validate_images, body.images or [])
    uploaded = []
    try:
        for file in files:
            uploaded.append(_cat(catalog.save_image, file.filename or "", await file.read(config.MAX_IMAGE_BYTES + 1)))
        with db.tx():
            pid = _cat(catalog.create_product, user["id"], title=body.title or "", category_slug=body.category_slug,
                       description=body.description, price_kop=retail, images=uploaded + images, is_active=bool(body.is_active))
            if consignment is not None or wholesale:
                _cat(catalog.set_product_trade_prices, pid, user["id"], consignment_kop=consignment, wholesale=wholesale)
            if body.stock_qty:
                _cat(catalog.adjust_stock, pid, user["id"], delta=body.stock_qty, reason="RECEIPT", note="Початковий залишок")
    except Exception:
        for url in uploaded:
            (config.MEDIA_DIR / "uploads" / url.rsplit("/", 1)[-1]).unlink(missing_ok=True)
        raise
    return {"id": pid}


@admin.patch("/products/{pid}")
def patch_product(pid: int, body: ProductIn, user=Depends(require_admin)):
    d = body.model_dump(exclude_unset=True)
    fields = {k: d[k] for k in ("title", "description", "category_slug", "is_active", "images") if k in d and d[k] is not None}
    if "price_uah" in d:
        fields["price_kop"] = _kop_or_none(d["price_uah"])
    with db.tx():
        _cat(catalog.update_product, pid, user["id"], fields)
        if "consignment_uah" in d or "wholesale" in d:
            wh = _product_wholesale(d.get("wholesale"))
            c = d.get("consignment_uah")
            _cat(catalog.set_product_trade_prices, pid, user["id"], consignment_kop=_kop_or_none(c),
                 clear_consignment=("consignment_uah" in d and c in (None, "")), wholesale=wh)
    return _cat(catalog.admin_product, pid)


@admin.delete("/products/{pid}")
def delete_product(pid: int, user=Depends(require_admin)):
    _cat(catalog.delete_product, pid, user["id"])
    return {"ok": True}


@admin.post("/products/{pid}/images", dependencies=[Depends(rate("upload"))])
async def upload_product_images(pid: int, files: list[UploadFile] = File(...), user=Depends(require_admin)):
    if len(files) > 10:
        bad("Не більше 10 фото за раз")
    data = []
    for f in files:
        blob = await f.read(config.MAX_IMAGE_BYTES + 1)
        data.append((f.filename or "", blob))
    return _cat(catalog.add_product_images, pid, user["id"], data)


class StockIn(BaseModel):
    delta: int = Field(ge=-100000, le=100000)
    reason: str
    note: str | None = Field(default=None, max_length=300)


@admin.post("/products/{pid}/stock")
def product_stock(pid: int, body: StockIn, user=Depends(require_admin)):
    return _cat(catalog.adjust_stock, pid, user["id"], delta=body.delta, reason=body.reason, note=body.note)


class CategoryIn(BaseModel):
    name: str | None = Field(default=None, max_length=80)
    slug: str | None = Field(default=None, max_length=60)
    sort: int | None = None


@admin.get("/categories")
def admin_categories():
    counts = {r["category_slug"]: r["c"] for r in db.q("SELECT category_slug, COUNT(*) c FROM products WHERE deleted_at IS NULL GROUP BY category_slug")}
    return [{**c, "products_count": counts.get(c["slug"], 0)} for c in db.rows(db.q("SELECT * FROM categories ORDER BY sort"))]


@admin.post("/categories")
def create_category(body: CategoryIn, user=Depends(require_admin)):
    return _cat(catalog.create_category, user["id"], body.name or "", body.slug)


@admin.patch("/categories/{slug}")
def patch_category(slug: str, body: CategoryIn, user=Depends(require_admin)):
    _cat(catalog.update_category, user["id"], slug, name=body.name, sort=body.sort)
    return {"ok": True}


# ───────────── materials, spools, colour library, palettes (shared services: app/materials.py) ─────────────
def _mat(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except (PricingError, catalog.CatalogError, uploads.UploadError) as exc:
        bad(str(exc))


@admin.post("/images", dependencies=[Depends(rate("upload"))])
async def upload_image(file: UploadFile = File(...)):
    """Generic public image upload (spool / colour photos). Returns the URL to store."""
    blob = await file.read(config.MAX_IMAGE_BYTES + 1)
    return {"url": _mat(catalog.save_image, file.filename or "", blob)}


@admin.get("/color-library")
def color_library():
    return {"colors": materials.library(), "effects": materials.EFFECTS, "modes": materials.MODE_LABELS,
            "materials": [{"code": k, **v} for k, v in sorted(materials.material_codes().items())],
            "move_reasons": materials.MOVE_REASONS}


class ColorIn(BaseModel):
    name: str | None = Field(default=None, max_length=80)
    material_code: str | None = Field(default=None, max_length=20)
    manufacturer: str | None = Field(default=None, max_length=80)
    sku: str | None = Field(default=None, max_length=80)
    hex: str | None = Field(default=None, max_length=7)
    gradient: list[str] | None = None
    effect: str | None = None
    surcharge_uah: str | None = None
    price_coef: str | None = Field(default=None, max_length=10)
    is_active: bool | None = None
    allow_without_stock: bool | None = None
    photo_url: str | None = Field(default=None, max_length=1000)
    note: str | None = Field(default=None, max_length=500)


def _color_fields(body: ColorIn) -> dict:
    d = body.model_dump(exclude_unset=True)
    if "surcharge_uah" in d:
        d["surcharge_kop"] = _kop_or_none(d.pop("surcharge_uah")) or 0
    return d


@admin.post("/colors")
def create_color(body: ColorIn, user=Depends(require_admin)):
    return _mat(materials.create_color, user["id"], _color_fields(body))


@admin.get("/colors/{cid}")
def color_detail(cid: int):
    return _mat(materials.color_detail, cid)


@admin.patch("/colors/{cid}")
def patch_color(cid: int, body: ColorIn, user=Depends(require_admin)):
    return _mat(materials.update_color, user["id"], cid, _color_fields(body))


class ReceiptIn(BaseModel):
    color_id: int | None = None
    material_code: str | None = Field(default=None, max_length=20)
    manufacturer: str | None = Field(default=None, max_length=80)
    color_name: str | None = Field(default=None, max_length=80)
    hex: str | None = Field(default=None, max_length=7)
    gradient: list[str] | None = None
    effect: str | None = None
    sku: str | None = Field(default=None, max_length=80)
    spool_count: int = Field(ge=1, le=500)
    net_weight_g: str | None = Field(default=None, max_length=12)
    price_per_spool_uah: str | None = None
    supplier: str | None = Field(default=None, max_length=120)
    document: str | None = Field(default=None, max_length=120)
    note: str | None = Field(default=None, max_length=500)
    photo_url: str | None = Field(default=None, max_length=1000)
    label_text: str | None = Field(default=None, max_length=2000)


@admin.post("/material-receipts")
def material_receipt(body: ReceiptIn, user=Depends(require_admin)):
    d = body.model_dump()
    d["price_per_spool_kop"] = _kop_or_none(d.pop("price_per_spool_uah"))
    return _mat(materials.register_receipt, user["id"], d)


@admin.get("/material-receipts")
def material_receipts():
    return db.rows(db.q("""SELECT r.*, u.name user_name, COUNT(s.id) spools, MIN(c.id) color_id, MIN(c.name) color_name,
                                  MIN(c.material_code) material_code, MIN(c.manufacturer) manufacturer, MIN(s.net_weight_g) net_weight_g,
                                  MIN(s.purchase_price_kop) price_kop
                           FROM material_receipts r LEFT JOIN users u ON u.id=r.user_id LEFT JOIN spools s ON s.receipt_id=r.id
                           LEFT JOIN colors c ON c.id=s.color_id GROUP BY r.id ORDER BY r.id DESC LIMIT 100"""))


class SpoolMoveIn(BaseModel):
    reason: str
    grams: str | None = Field(default=None, max_length=12)
    note: str | None = Field(default=None, max_length=300)


@admin.post("/spools/{sid}/move")
def spool_move(sid: int, body: SpoolMoveIn, user=Depends(require_admin)):
    return _mat(materials.move_spool, user["id"], sid, body.reason, grams=body.grams, note=body.note)


@admin.get("/models/{mid}/palette")
def get_palette(mid: int):
    m = db.row(db.q1("SELECT id, title, provider_id, external_id FROM external_models WHERE id=?", (mid,)))
    if not m:
        bad("Модель не знайдено", 404)
    return {"model": m, "model_material": materials.model_material(mid), "palette": materials.palette(mid)}


class PaletteIn(BaseModel):
    entries: list[dict]                      # [{color_id, surcharge_uah?: "30" | "" (= colour default), modes?, is_active?}]
    allow_incompatible: bool = False


@admin.put("/models/{mid}/palette")
def put_palette(mid: int, body: PaletteIn, user=Depends(require_admin)):
    entries = []
    for e in body.entries:
        try:
            entries.append({"color_id": int(e["color_id"]), "modes": e.get("modes"), "is_active": bool(e.get("is_active", True)),
                            "surcharge_kop": _kop_or_none(e.get("surcharge_uah"))})
        except (KeyError, TypeError, ValueError):
            bad("Некоректний запис палітри")
    return _mat(materials.set_palette, user["id"], mid, entries, allow_incompatible=body.allow_incompatible)


class PaletteAssignIn(BaseModel):
    model_ids: list[int]
    color_ids: list[int]
    surcharge_uah: str | None = None
    allow_incompatible: bool = False


@admin.post("/palettes/assign")
def palettes_assign(body: PaletteAssignIn, user=Depends(require_admin)):
    return _mat(materials.assign_colors, user["id"], body.model_ids, body.color_ids, surcharge_kop=_kop_or_none(body.surcharge_uah),
                allow_incompatible=body.allow_incompatible)


class CopyPaletteIn(BaseModel):
    from_model_id: int
    to_model_ids: list[int]
    replace: bool = True
    allow_incompatible: bool = False


@admin.post("/palettes/copy")
def palettes_copy(body: CopyPaletteIn, user=Depends(require_admin)):
    return _mat(materials.copy_palette, user["id"], body.from_model_id, body.to_model_ids, replace=body.replace,
                allow_incompatible=body.allow_incompatible)


# ───────────── PRINT DROP / «Актуальне» (shared services: app/drops.py) ─────────────
def _drp(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except (PricingError, catalog.CatalogError) as exc:
        bad(str(exc))


@admin.get("/drops")
def admin_drops():
    return drops.list_admin()


class DropIn(BaseModel):
    title: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=4000)
    order_deadline: str | None = None
    production_date: str | None = None
    ready_date: str | None = None
    cover_url: str | None = Field(default=None, max_length=1000)
    status: str | None = None


@admin.post("/drops")
def admin_create_drop(body: DropIn, user=Depends(require_admin)):
    return _drp(drops.create_drop, user["id"], title=body.title or "", description=body.description, order_deadline=body.order_deadline,
                production_date=body.production_date, ready_date=body.ready_date)


@admin.get("/drops/{did}")
def admin_drop(did: int):
    d = _drp(drops.admin_view, did)
    d["statuses"] = drops.STATUSES
    return d


@admin.patch("/drops/{did}")
def admin_patch_drop(did: int, body: DropIn, user=Depends(require_admin)):
    d = body.model_dump(exclude_unset=True)
    status = d.pop("status", None)
    with db.tx():
        if d:
            _drp(drops.update_drop, user["id"], did, d)
        if status:
            _drp(drops.set_status, user["id"], did, status)
    return admin_drop(did)


class DropCopyIn(BaseModel):
    title: str | None = Field(default=None, max_length=120)


@admin.post("/drops/{did}/copy")
def admin_copy_drop(did: int, body: DropCopyIn, user=Depends(require_admin)):
    return _drp(drops.copy_drop, user["id"], did, title=body.title)


@admin.post("/drops/{did}/sync")
def admin_sync_drop(did: int):
    return {"requests_checked": drops.sync_all(did)}


class DropItemIn(BaseModel):
    model_id: int
    colors_from: str = "palette"
    color_ids: list[int] = Field(default_factory=list)


@admin.post("/drops/{did}/items")
def admin_add_drop_item(did: int, body: DropItemIn, user=Depends(require_admin)):
    if body.colors_from not in ("manual", "palette", "previous", "none"):
        bad("colors_from: manual | palette | previous | none")
    return _drp(drops.add_item, user["id"], did, body.model_id, colors_from=body.colors_from, color_ids=body.color_ids)


class DropItemPatch(BaseModel):
    price_retail_uah: str | None = None
    price_wholesale_uah: str | None = None
    wholesale_min_qty: int | None = None
    is_active: bool | None = None
    colors: list[dict] | None = None        # [{color_id, stock_qty, consignment_qty, reserve_qty, surcharge_uah?, is_active?}]
    allow_incompatible: bool = False


@admin.patch("/drop-items/{iid}")
def admin_patch_drop_item(iid: int, body: DropItemPatch, user=Depends(require_admin)):
    d = body.model_dump(exclude_unset=True)
    fields = {}
    if "price_retail_uah" in d:
        fields["price_retail_kop"] = _kop_or_none(d["price_retail_uah"])
    if "price_wholesale_uah" in d:
        fields["price_wholesale_kop"] = _kop_or_none(d["price_wholesale_uah"])
    if "wholesale_min_qty" in d:
        fields["wholesale_min_qty"] = d["wholesale_min_qty"] or None
    if "is_active" in d:
        fields["is_active"] = d["is_active"]
    with db.tx():
        it = _drp(drops.update_item, user["id"], iid, fields)
        if body.colors is not None:
            entries = []
            for e in body.colors:
                try:
                    entries.append({"color_id": int(e["color_id"]), "stock_qty": int(e.get("stock_qty") or 0),
                                    "consignment_qty": int(e.get("consignment_qty") or 0), "reserve_qty": int(e.get("reserve_qty") or 0),
                                    "surcharge_kop": _kop_or_none(e.get("surcharge_uah")), "is_active": bool(e.get("is_active", True))})
                except (KeyError, TypeError, ValueError):
                    bad("Некоректний рядок кольору")
            _drp(drops.set_item_colors, user["id"], iid, entries, allow_incompatible=body.allow_incompatible)
    return {"item": it, "colors": drops.item_plan(iid)}


@admin.get("/users")
def admin_users(role: str | None = None):
    where = "WHERE role=?" if role else "WHERE is_guest=0 OR id IN (SELECT user_id FROM quote_requests)"
    return [public_user(db.row(u)) for u in db.q(f"SELECT * FROM users {where} ORDER BY id DESC LIMIT 300", (role,) if role else ())]


@admin.get("/notifications")
def admin_notifications():
    return db.rows(db.q("SELECT * FROM notifications WHERE channel='telegram' ORDER BY id DESC LIMIT 100"))


@admin.get("/audit")
def audit_log():
    return db.rows(db.q("SELECT a.*, u.name user_name FROM audit_log a LEFT JOIN users u ON u.id=a.user_id ORDER BY a.id DESC LIMIT 300"))


def _shop_call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except partner_shops.ShopError as exc:
        bad(str(exc))


@admin.get("/partner-shops")
def admin_partner_shops():
    return partner_shops.shops()


@admin.get("/partner-shops/{shop_id}")
def admin_partner_shop(shop_id: int):
    return _shop_call(partner_shops.detail, shop_id)


class PartnerStockIn(BaseModel):
    stock_id: int | None = None
    product_id: int | None = None
    variant: str = Field(default="", max_length=80)
    delta: int = Field(ge=-100000, le=100000)


@admin.post("/partner-shops/{shop_id}/movements")
def admin_partner_stock(shop_id: int, body: PartnerStockIn, user=Depends(require_admin)):
    return _shop_call(partner_shops.move, shop_id, **body.model_dump(), user_id=user["id"])


@admin.post("/partner-shops/{shop_id}/dictate/{mode}")
async def admin_partner_dictation(shop_id: int, mode: str, text: str = Form(default="", max_length=4000),
                                  audio: UploadFile | None = File(default=None), user=Depends(require_admin)):
    from . import ai_admin

    if mode not in ("in", "out"):
        bad("Оберіть надходження або витрату")
    _shop_call(partner_shops.shop, shop_id)
    if audio is not None:
        if not config.OPENAI_API_KEY:
            bad("Розпізнавання голосу на сайті потребує OPENAI_API_KEY")
        from starlette.concurrency import run_in_threadpool

        try:
            recording = await audio.read(config.MAX_VOICE_BYTES + 1)
            text = await run_in_threadpool(ai_admin._transcribe_voice, recording, browser_recording=True)
        except (OSError, ValueError):
            bad("Не вдалося розпізнати голос. Повторіть запис або введіть текст.")
    if not text.strip():
        bad("Надиктуйте або введіть назву товару")
    plan = _shop_call(partner_shops.plan_operation, shop_id, mode, text)
    if plan["unique"]:
        item_key = "product_id" if plan["kind"] == "product" else "stock_id"
        result = _shop_call(partner_shops.move, shop_id, plan["delta"], user_id=user["id"],
                            **{item_key: plan["candidates"][0]["id"]})
        return {"transcript": text, "delta": plan["delta"], "result": result}
    candidates = [{k: row[k] for k in ("id", "title", "sku", "variant")} for row in plan["candidates"]]
    return {"transcript": text, "delta": plan["delta"], "kind": plan["kind"], "candidates": candidates}


class PartnerMemberIn(BaseModel):
    telegram_user_id: int
    active: bool = True


@admin.post("/partner-shops/{shop_id}/members")
def admin_partner_member(shop_id: int, body: PartnerMemberIn, user=Depends(require_admin)):
    _shop_call(partner_shops.set_member, shop_id, body.telegram_user_id, active=body.active, user_id=user["id"])
    return {"ok": True}


@admin.get("/telegram-ai")
def telegram_ai_status():
    """Telegram AI Admin: what is configured (secrets are never returned — only whether they are set) and the action log."""
    from . import ai_admin
    owners = [{"telegram_user_id": t, "linked_email": (u or {}).get("email")} for t in sorted(config.TELEGRAM_OWNER_IDS)
              for u in [ai_admin.owner_for(t)]]
    linked = db.rows(db.q("SELECT email, role, telegram_user_id FROM users WHERE telegram_user_id IS NOT NULL AND role IN ('admin','supplier')"))
    return {"bot_token_set": bool(config.TELEGRAM_BOT_TOKEN), "group_chat_set": bool(config.TELEGRAM_CHAT_ID),
            "webhook_secret_set": bool(config.TELEGRAM_WEBHOOK_SECRET), "owners": owners, "linked_accounts": linked,
            "ai_ready": ai_admin.llm_ready(), "ai_status": ai_admin.llm_status(), "ai_model": ai_admin.llm_model(),
            "tools": [{"name": t["name"], "description": t["description"], "write": t["write"]} for t in ai_admin.TOOLS.values()],
            "actions": db.rows(db.q("""SELECT a.id, a.tool, a.summary, a.status, a.result, a.error, a.created_at, a.decided_at, u.email
                                       FROM ai_actions a LEFT JOIN users u ON u.id=a.user_id ORDER BY a.id DESC LIMIT 100""")),
            "denied_attempts": db.q1("SELECT COUNT(*) c FROM audit_log WHERE action='telegram.denied'")["c"]}


@admin.get("/tools")
def ai_tools():
    return {"tools": tools.TOOLS, "pending": tools.pending_pricing_requests(), "top_liked": tools.top_liked_models(10)}


@admin.get("/requests/{rid}/re-estimate")
def re_estimate(rid: int):
    try:
        return tools.estimate_request(rid)
    except rs.RequestError as exc:
        bad(str(exc))


# ═══════════════ supplier cabinet ═══════════════
supplier = APIRouter(prefix="/api/v1/supplier", dependencies=[Depends(require_supplier), Depends(rate("write"))])


@supplier.get("/requests")
def supplier_requests(user=Depends(require_supplier)):
    q_ = "SELECT id FROM quote_requests WHERE assigned_supplier_id=? AND status!='CANCELLED' ORDER BY id DESC"
    return [rs.for_supplier(rs.get_request(r["id"])) for r in db.q(q_, (user["id"],))]


def _supplier_request(rid: int, user) -> dict:
    try:
        r = rs.get_request(rid)
    except rs.RequestError:
        bad("Заявку не знайдено", 404)
    if user["role"] == "supplier" and r["assigned_supplier_id"] != user["id"]:
        bad("Заявку не знайдено", 404)
    return r


@supplier.get("/requests/{rid}")
def supplier_request(rid: int, user=Depends(require_supplier)):
    r = _supplier_request(rid, user)
    out = rs.for_supplier(r)
    out["my_quotes"] = [q for q in r["supplier_quotes"] if q["supplier_id"] == user["id"]]
    for it in out["items"]:
        if it.get("upload_ids"):
            it["files"] = [uploads.public_upload(db.row(u)) for u in
                           db.q(f"SELECT * FROM customer_uploads WHERE id IN ({','.join('?' * len(it['upload_ids']))})", it["upload_ids"])]
    return out


class SupplierQuoteIn(BaseModel):
    request_id: int
    item_id: int
    unit_cost_uah: str | None = None
    material_g: str | None = None
    print_time_hours: str | None = None
    lead_days: int | None = Field(default=None, ge=0, le=365)
    comment: str | None = Field(default=None, max_length=1000)
    production_status: str | None = Field(default=None, max_length=40)


@supplier.post("/quotes")
def supplier_quote(body: SupplierQuoteIn, user=Depends(require_supplier)):
    _supplier_request(body.request_id, user)
    data = {"unit_cost_kop": _kop_or_none(body.unit_cost_uah), "material_g": body.material_g,
            "print_time_seconds": int(dec(body.print_time_hours.replace(",", ".")) * 3600) if body.print_time_hours else None,
            "lead_days": body.lead_days, "comment": body.comment, "production_status": body.production_status}
    try:
        r = rs.supplier_quote(body.request_id, body.item_id, user, data)
    except rs.RequestError as exc:
        bad(str(exc))
    return rs.for_supplier(r)


@supplier.post("/requests/{rid}/status")
def supplier_status(rid: int, body: StatusIn, user=Depends(require_supplier)):
    _supplier_request(rid, user)
    try:
        return rs.for_supplier(rs.change_status(rid, body.status, actor=user, actor_label=user.get("name") or "supplier",
                                                role=user["role"], source="web", note=body.note))
    except rs.RequestError as exc:
        bad(str(exc))


# ═══════════════ telegram webhook ═══════════════
tg_router = APIRouter(prefix="/api/v1/telegram")


@tg_router.post("/webhook")
async def telegram_webhook(request: Request):
    check_rate(client_ip(request), "telegram")
    if not config.TELEGRAM_WEBHOOK_SECRET or request.headers.get("x-telegram-bot-api-secret-token") != config.TELEGRAM_WEBHOOK_SECRET:
        raise HTTPException(403, "forbidden")
    update = await request.json()
    telegram.handle_update_async(update)
    return {"ok": True}
