"""Model Provider Adapters.

Honesty rules baked in:
  * No adapter claims LIVE_API until an official API/partner agreement is verified and credentials are configured.
  * Link import parses the URL locally against an allowlist of hosts. The server never fetches user-supplied URLs
    (no SSRF surface); metadata comes from the owner/customer or from an approved API in the future.
  * No scraping, no CAPTCHA/auth bypass, no bulk catalogue copying.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import quote_plus, urlsplit

from . import db

CAPABILITIES = ["search_models", "get_categories", "get_model_details", "get_model_images", "get_model_license",
                "get_print_profiles", "get_available_files", "import_model_reference", "download_authorized_file",
                "check_provider_status"]

INTEGRATION_MODES = ["LIVE_API", "APPROVED_IMPORT", "LINK_IMPORT", "MANUAL_IMPORT", "EXTERNAL_BROWSE"]


class ProviderUnavailable(Exception):
    """Raised when a capability is not available for this provider (never silently faked)."""


@dataclass
class ParsedLink:
    provider_id: str
    external_id: str
    canonical_url: str
    slug_title: str | None = None


class ModelProvider:
    id: str = ""
    name: str = ""
    base_url: str = ""
    hosts: tuple[str, ...] = ()
    search_url_template: str | None = None
    # capability -> (supported, verified, note)
    capabilities: dict[str, tuple[bool, bool, str]] = {}
    modes: list[str] = ["LINK_IMPORT", "MANUAL_IMPORT", "EXTERNAL_BROWSE"]
    notes: str = ""

    # ── URL handling (local, no network) ──
    def matches_host(self, host: str) -> bool:
        host = host.lower().removeprefix("www.")
        return any(host == h or host.endswith("." + h) for h in self.hosts)

    def parse_url(self, url: str) -> ParsedLink | None:  # pragma: no cover - overridden
        return None

    def browse_url(self, query: str | None = None) -> str:
        if query and self.search_url_template:
            return self.search_url_template.format(q=quote_plus(query))
        return self.base_url

    # ── Unified interface ──
    def _unavailable(self, cap: str):
        raise ProviderUnavailable(f"{self.name}: '{cap}' недоступний — live API не підключено")

    def search_models(self, query: str = "", category: str | None = None, page: int = 1):
        """Searches only references already imported into 3D HUB for this provider."""
        return search_local(provider_id=self.id, query=query, category=category, page=page)

    def get_categories(self):
        return self._unavailable("get_categories")

    def get_model_details(self, external_id: str):
        r = db.q1("SELECT * FROM external_models WHERE provider_id=? AND external_id=?", (self.id, external_id))
        if r is None:
            self._unavailable("get_model_details")
        return db.row(r)

    def get_model_images(self, external_id: str):
        return self._unavailable("get_model_images")

    def get_model_license(self, external_id: str):
        return self._unavailable("get_model_license")

    def get_print_profiles(self, external_id: str):
        return self._unavailable("get_print_profiles")

    def get_available_files(self, external_id: str):
        return self._unavailable("get_available_files")

    def import_model_reference(self, url: str) -> ParsedLink:
        parsed = self.parse_url(url)
        if parsed is None:
            raise ValueError(f"Посилання не схоже на сторінку моделі {self.name}")
        return parsed

    def download_authorized_file(self, external_id: str, file_id: str):
        return self._unavailable("download_authorized_file")

    def check_provider_status(self) -> dict:
        live = "LIVE_API" in self.modes
        return {"provider": self.id, "status": "LIVE" if live else "LINK_ONLY",
                "live_api": live, "detail": "Live API не підключено. Доступні: " + ", ".join(self.modes)}


def _slug_title(slug: str | None) -> str | None:
    if not slug:
        return None
    s = re.sub(r"[-_]+", " ", slug).strip()
    return s[:1].upper() + s[1:] if s else None


_LINK_ONLY_CAPS = {
    "search_models": (True, True, "Пошук лише серед імпортованих у PrinterOk посилань"),
    "get_categories": (False, False, "Потрібен офіційний API"),
    "get_model_details": (True, True, "З локальної бази (дані внесені вручну)"),
    "get_model_images": (False, False, "Зображення додаються вручну з підтвердженим дозволом"),
    "get_model_license": (False, False, "Ліцензія перевіряється вручну"),
    "get_print_profiles": (False, False, "Профілі вносяться вручну / зі слайсера"),
    "get_available_files": (False, False, "Файли лише з дозволом автора"),
    "import_model_reference": (True, True, "Розбір URL локально, без запитів до платформи"),
    "download_authorized_file": (False, False, "Не реалізовано без погодженої інтеграції"),
    "check_provider_status": (True, True, "Локальна перевірка конфігурації"),
}


class MakerWorld(ModelProvider):
    id, name, base_url = "makerworld", "MakerWorld (Bambu Lab)", "https://makerworld.com/"
    hosts = ("makerworld.com",)
    search_url_template = "https://makerworld.com/en/search/models?keyword={q}"
    capabilities = _LINK_ONLY_CAPS
    notes = "Публічний API для каталогу не підтверджено. Інтеграція лише через посилання/ручний імпорт до перевірки умов."

    def parse_url(self, url):
        m = re.search(r"/models/(\d+)(?:[-/]([\w-]+))?", urlsplit(url).path)
        if not m:
            return None
        return ParsedLink(self.id, m.group(1), f"https://makerworld.com/en/models/{m.group(1)}", _slug_title(m.group(2)))


class Printables(ModelProvider):
    id, name, base_url = "printables", "Printables (Prusa)", "https://www.printables.com/"
    hosts = ("printables.com",)
    search_url_template = "https://www.printables.com/search/models?q={q}"
    capabilities = _LINK_ONLY_CAPS
    notes = "Офіційний публічний API не підтверджено. Лише посилання/ручний імпорт."

    def parse_url(self, url):
        m = re.search(r"/model/(\d+)(?:-([\w-]+))?", urlsplit(url).path)
        if not m:
            return None
        return ParsedLink(self.id, m.group(1), f"https://www.printables.com/model/{m.group(1)}", _slug_title(m.group(2)))


class Thingiverse(ModelProvider):
    id, name, base_url = "thingiverse", "Thingiverse", "https://www.thingiverse.com/"
    hosts = ("thingiverse.com",)
    search_url_template = "https://www.thingiverse.com/search?q={q}&type=things"
    capabilities = _LINK_ONLY_CAPS
    notes = "Має developer API (потрібен токен застосунку та перевірка умов). Не підключено — LIVE_API вимкнено."

    def parse_url(self, url):
        m = re.search(r"/thing:(\d+)", urlsplit(url).path)
        if not m:
            return None
        return ParsedLink(self.id, m.group(1), f"https://www.thingiverse.com/thing:{m.group(1)}")


class Cults3D(ModelProvider):
    id, name, base_url = "cults3d", "Cults3D", "https://cults3d.com/"
    hosts = ("cults3d.com",)
    search_url_template = "https://cults3d.com/en/search?q={q}"
    capabilities = _LINK_ONLY_CAPS
    notes = "Має API для партнерів (потрібні ключі та погодження). Не підключено."

    def parse_url(self, url):
        m = re.search(r"/3d-model/([\w-]+)/([\w-]+)", urlsplit(url).path)
        if not m:
            return None
        return ParsedLink(self.id, f"{m.group(1)}/{m.group(2)}", f"https://cults3d.com/en/3d-model/{m.group(1)}/{m.group(2)}",
                          _slug_title(m.group(2)))


class MyMiniFactory(ModelProvider):
    id, name, base_url = "myminifactory", "MyMiniFactory", "https://www.myminifactory.com/"
    hosts = ("myminifactory.com",)
    search_url_template = "https://www.myminifactory.com/search/?query={q}"
    capabilities = _LINK_ONLY_CAPS
    notes = "Має API (потрібна реєстрація застосунку та перевірка умов). Не підключено."

    def parse_url(self, url):
        m = re.search(r"/object/(?:3d-print-)?([\w-]*?)-?(\d+)/?$", urlsplit(url).path)
        if not m:
            return None
        return ParsedLink(self.id, m.group(2), f"https://www.myminifactory.com/object/3d-print-{m.group(1)}-{m.group(2)}"
                          if m.group(1) else url, _slug_title(m.group(1)))


class OtherLibrary(ModelProvider):
    id, name, base_url = "other", "Інші бібліотеки", ""
    capabilities = {**_LINK_ONLY_CAPS, "import_model_reference": (True, True, "Будь-який https URL зберігається як посилання")}
    modes = ["LINK_IMPORT", "MANUAL_IMPORT"]
    notes = "Довільні джерела: лише посилання та ручні дані."

    def matches_host(self, host):
        return False

    def parse_url(self, url):
        parts = urlsplit(url)
        if parts.scheme not in ("https", "http") or not parts.hostname:
            return None
        import hashlib
        return ParsedLink(self.id, hashlib.sha1(url.encode()).hexdigest()[:16], url)


class OwnLibrary(ModelProvider):
    id, name, base_url = "own", "Бібліотека PrinterOk", ""
    capabilities = {c: (True, True, "Власні дані PrinterOk") for c in CAPABILITIES}
    capabilities["download_authorized_file"] = (True, True, "Лише для адміністратора/постачальника")
    modes = ["LIVE_API", "MANUAL_IMPORT"]  # 'live' here = our own database, which is genuinely live
    notes = "Власні моделі PrinterOk з виробничими даними."

    def matches_host(self, host):
        return False

    def parse_url(self, url):
        return None

    def get_categories(self):
        return db.rows(db.q("SELECT * FROM categories ORDER BY sort"))

    def get_print_profiles(self, external_id):
        m = self.get_model_details(external_id)
        return db.rows(db.q("SELECT * FROM model_print_profiles WHERE model_id=?", (m["id"],)))

    def check_provider_status(self):
        n = db.q1("SELECT COUNT(*) c FROM external_models WHERE provider_id='own'")["c"]
        return {"provider": self.id, "status": "LIVE", "live_api": True, "detail": f"Власна база: {n} моделей"}


REGISTRY: dict[str, ModelProvider] = {p.id: p for p in
                                       (MakerWorld(), Printables(), Thingiverse(), Cults3D(), MyMiniFactory(), OtherLibrary(), OwnLibrary())}


def detect(url: str) -> tuple[ModelProvider, ParsedLink]:
    url = (url or "").strip()
    if len(url) > 2000:
        raise ValueError("URL занадто довгий")
    parts = urlsplit(url)
    if parts.scheme not in ("https", "http") or not parts.hostname:
        raise ValueError("Потрібне повне посилання https://…")
    if parts.username or parts.password:
        raise ValueError("Посилання з обліковими даними не приймаються")
    for p in REGISTRY.values():
        if p.matches_host(parts.hostname):
            parsed = p.parse_url(url)
            if parsed is None:
                raise ValueError(f"Посилання {p.name} не вказує на сторінку конкретної моделі")
            return p, parsed
    other = REGISTRY["other"]
    return other, other.parse_url(url)


def search_local(provider_id: str | None = None, query: str = "", category: str | None = None, page: int = 1,
                 per_page: int = 24, sort: str = "new", viewer_id: int | None = None, viewer_is_admin: bool = False,
                 commercial_only: bool = False, has_price: bool = False, has_print_data: bool = False) -> dict:
    where, params = [], []
    if viewer_is_admin:
        pass
    elif viewer_id:
        where.append("(m.is_published=1 OR m.created_by=?)")
        params.append(viewer_id)
    else:
        where.append("m.is_published=1")
    if provider_id:
        where.append("m.provider_id=?")
        params.append(provider_id)
    if query:
        where.append("(m.title LIKE ? OR m.author LIKE ? OR m.tags_json LIKE ? OR m.description LIKE ?)")
        params += [f"%{query}%"] * 4
    if category:
        where.append("m.categories_json LIKE ?")
        params.append(f'%"{category}"%')
    if commercial_only:
        where.append("m.commercial_license_status='VERIFIED_COMMERCIAL'")
    if has_price:
        where.append("EXISTS (SELECT 1 FROM model_price_overrides o WHERE o.model_id=m.id AND o.is_current=1 AND o.retail_price_kop IS NOT NULL)")
    if has_print_data:
        where.append("EXISTS (SELECT 1 FROM model_print_profiles pp WHERE pp.model_id=m.id AND pp.weight_g IS NOT NULL AND pp.print_time_seconds IS NOT NULL)")
    order = {"new": "m.created_at DESC, m.id DESC", "popular": "m.likes_count DESC, m.id DESC",
             "title": "m.title COLLATE NOCASE ASC", "price": "price_kop IS NULL, price_kop ASC"}.get(sort, "m.id DESC")
    w = ("WHERE " + " AND ".join(where)) if where else ""
    total = db.q1(f"SELECT COUNT(*) c FROM external_models m {w}", params)["c"]
    per_page = max(1, min(per_page, 60))
    offset = (max(1, page) - 1) * per_page
    rs = db.q(f"""SELECT m.*, (SELECT o.retail_price_kop FROM model_price_overrides o WHERE o.model_id=m.id AND o.is_current=1
                    ORDER BY o.id DESC LIMIT 1) AS price_kop,
                  (SELECT COUNT(*) FROM model_print_profiles pp WHERE pp.model_id=m.id AND pp.weight_g IS NOT NULL
                    AND pp.print_time_seconds IS NOT NULL) AS profiles_count
                  FROM external_models m {w} ORDER BY {order} LIMIT ? OFFSET ?""", params + [per_page, offset])
    return {"items": [public_model(db.row(r)) for r in rs], "total": total, "page": page, "per_page": per_page,
            "has_more": offset + per_page < total}


def public_model(m: dict, with_images: bool = True) -> dict:
    """Hide images whose usage isn't confirmed; never expose internal-only fields."""
    out = {k: m.get(k) for k in ("id", "item_type", "provider_id", "external_id", "source_url", "title", "author", "author_url",
                                  "description", "categories", "tags", "image_usage_permission", "license_type",
                                  "commercial_license_status", "license_verified_at", "file_formats", "estimated_weight_g",
                                  "estimated_print_time_seconds", "material", "nozzle_size", "layer_height", "infill",
                                  "dim_x_mm", "dim_y_mm", "dim_z_mm", "metadata_source", "last_synced_at", "is_published",
                                  "likes_count", "created_at", "price_kop", "profiles_count")}
    prov = REGISTRY.get(m["provider_id"])
    out["provider_name"] = prov.name if prov else m["provider_id"]
    if with_images:
        imgs = db.q("SELECT url, usage_permission FROM external_model_images WHERE model_id=? ORDER BY sort, id", (m["id"],))
        allowed = m.get("image_usage_permission") == "ALLOWED"
        out["images"] = [r["url"] for r in imgs if allowed and r["usage_permission"] in ("ALLOWED", "UNKNOWN")] if allowed else []
        out["images_hidden"] = 0 if allowed else len(imgs)
    return out


def sync_registry() -> None:
    """Persist adapter declarations into model_providers / provider_capabilities (keeps admin 'enabled' flag)."""
    with db.tx():
        for i, p in enumerate(REGISTRY.values()):
            exists = db.q1("SELECT id FROM model_providers WHERE id=?", (p.id,))
            if exists:
                db.ex("UPDATE model_providers SET name=?, base_url=?, browse_url=?, search_url_template=?, active_modes_json=?, notes=?, sort=? WHERE id=?",
                      (p.name, p.base_url, p.base_url, p.search_url_template, db.j(p.modes), p.notes, i, p.id))
            else:
                db.ex("INSERT INTO model_providers(id,name,base_url,browse_url,search_url_template,enabled,active_modes_json,status,notes,sort) VALUES (?,?,?,?,?,?,?,?,?,?)",
                      (p.id, p.name, p.base_url, p.base_url, p.search_url_template, 1, db.j(p.modes), "UNKNOWN", p.notes, i))
            for cap in CAPABILITIES:
                sup, ver, note = p.capabilities.get(cap, (False, False, ""))
                db.ex("INSERT INTO provider_capabilities(provider_id,capability,supported,verified,note) VALUES (?,?,?,?,?) "
                      "ON CONFLICT(provider_id,capability) DO UPDATE SET supported=excluded.supported, verified=excluded.verified, note=excluded.note",
                      (p.id, cap, int(sup), int(ver), note))


def import_model(user: dict, data: dict, source: str = "web") -> dict:
    """Add a model by its link (local URL parsing only, no request to the provider). Shared by the web and Telegram admin.
    data: url, title?, author?, description?, categories?, external_category?, tags?, image_url?, image_permission?,
          license_type?, weight_g?, print_time_hours?, material?, dims_mm?, publish?"""
    from .money import dec
    p, parsed = detect(data["url"])
    is_admin = user["role"] == "admin"
    existing = db.row(db.q1("SELECT * FROM external_models WHERE provider_id=? AND external_id=?", (p.id, parsed.external_id)))
    job = db.ex("INSERT INTO model_import_jobs(mode, provider_id, input_url, status, user_id, created_at) VALUES (?,?,?,?,?,?)",
                ("LINK_IMPORT" if not is_admin else "MANUAL_IMPORT", p.id, data["url"], "RUNNING", user["id"], db.now()))
    if existing:
        db.ex("UPDATE model_import_jobs SET status='DUPLICATE', result_model_id=? WHERE id=?", (existing["id"], job))
        return {"model": public_model(existing), "duplicate": True}
    cats = [c for c in (data.get("categories") or []) if db.q1("SELECT 1 FROM categories WHERE slug=?", (c,))]
    if not cats and data.get("external_category"):
        mp = db.q1("SELECT category_slug FROM category_mappings WHERE provider_id=? AND external_category=? COLLATE NOCASE",
                   (p.id, data.get("external_category")))
        cats = [mp["category_slug"]] if mp else []
    cats = cats or ["other"]
    title = (data.get("title") or parsed.slug_title or f"{p.name} #{parsed.external_id}").strip()[:200]
    img_perm = data.get("image_permission") if (is_admin and data.get("image_permission") in ("ALLOWED", "NOT_ALLOWED", "UNKNOWN")) else "UNKNOWN"
    if data.get("image_url") and not data.get("image_url").startswith("https://"):
        raise ValueError("Зображення приймається лише за https-посиланням")
    now = db.now()
    with db.tx():
        mid = db.ex("""INSERT INTO external_models(item_type, provider_id, external_id, source_url, title, author, description, categories_json,
                       tags_json, image_usage_permission, license_type, commercial_license_status, material, metadata_source, is_published,
                       created_by, created_at, updated_at, dim_x_mm, dim_y_mm, dim_z_mm) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    ("EXTERNAL_MODEL", p.id, parsed.external_id, parsed.canonical_url, title, data.get("author"), data.get("description"),
                     db.j(cats), db.j((data.get("tags") or [])[:20]), img_perm, data.get("license_type"), "UNKNOWN", (data.get("material") or "").upper() or None,
                     "MANUAL_IMPORT" if is_admin else "LINK_IMPORT", int(bool(is_admin and data.get("publish"))), user["id"], now, now,
                     *((data.get("dims_mm") or [None, None, None]) + [None, None, None])[:3]))
        if data.get("image_url"):
            db.ex("INSERT INTO external_model_images(model_id, url, usage_permission, sort) VALUES (?,?,?,0)", (mid, data.get("image_url"), img_perm))
        db.ex("""INSERT INTO external_model_licenses(model_id, license_type, status, is_current, created_at) VALUES (?,?,?,1,?)""",
              (mid, data.get("license_type"), "UNKNOWN", now))
        if is_admin and data.get("weight_g") and data.get("print_time_hours"):
            secs = int(dec(data.get("print_time_hours").replace(",", ".")) * 3600)
            db.ex("""INSERT INTO model_print_profiles(model_id, name, source, material, quality, weight_g, print_time_seconds, is_default,
                     created_by, created_at) VALUES (?,?,?,?,?,?,?,1,?,?)""",
                  (mid, "Дані з картки джерела", "PROVIDER_PROFILE", (data.get("material") or "PLA").upper(), "STANDARD",
                   str(dec(data.get("weight_g").replace(",", "."))), secs, user["id"], now))
        db.ex("UPDATE model_import_jobs SET status='DONE', result_model_id=? WHERE id=?", (mid, job))
        db.audit(user["id"], "model.import", "external_models", mid, {"provider": p.id, "url": parsed.canonical_url}, source)
    m = db.row(db.q1("SELECT * FROM external_models WHERE id=?", (mid,)))
    return {"model": public_model(m), "duplicate": False,
            "visibility": "published" if m["is_published"] else "private (до перевірки адміністратором)"}


