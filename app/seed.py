"""Initial data. Tariffs and ready-product prices are DEMO placeholders — the owner must replace them in /admin.
No external-platform models are seeded: nothing is presented as fetched from a third-party API."""
from __future__ import annotations

from . import config, db, materials, partner_shops, pricing_service, providers
from .pricing import DEFAULT_SETTINGS
from .security import hash_password

CATEGORIES = [
    ("toys", "Іграшки"), ("antistress", "Антистреси"), ("dragons", "Дракони"), ("dinosaurs", "Динозаври"),
    ("animals", "Тварини"), ("construction", "Конструктори"), ("puzzles", "Головоломки"), ("stem", "STEM"),
    ("robots", "Роботи"), ("collectible-figures", "Колекційні фігурки"), ("decor", "Декор"), ("home", "Дім і побут"),
    ("kitchen", "Кухня"), ("organizers", "Органайзери"), ("fishing", "Риболовля"), ("tourism", "Туризм"),
    ("garden", "Сад"), ("cars", "Автомобілі"), ("tools", "Інструменти"), ("repair", "Ремонт"),
    ("spare-parts", "Запчастини"), ("electronics", "Електроніка"), ("enclosures", "Корпуси"), ("souvenirs", "Сувеніри"),
    ("personalized-gifts", "Персоналізовані подарунки"), ("other", "Інше"),
]

CATEGORY_MAPPINGS = [
    ("makerworld", "Toys & Games", "toys"), ("makerworld", "Household", "home"), ("makerworld", "Tools", "tools"),
    ("makerworld", "Art", "decor"), ("makerworld", "Fashion", "decor"), ("makerworld", "Education", "stem"),
    ("printables", "Toys & Games", "toys"), ("printables", "Household", "home"), ("printables", "Hobby & Makers", "other"),
    ("printables", "Art & Design", "decor"), ("printables", "Outdoor & Garden", "garden"), ("printables", "Tools", "tools"),
    ("thingiverse", "Toys & Games", "toys"), ("thingiverse", "Household", "home"), ("thingiverse", "Learning", "stem"),
    ("cults3d", "Game", "toys"), ("cults3d", "Home", "home"), ("cults3d", "Gadget", "electronics"),
    ("myminifactory", "Toys", "toys"), ("myminifactory", "Home & Living", "home"),
]

MATERIALS = [  # code, name, UAH/kg (DEMO), density
    ("PLA", "PLA", 650, "1.24"), ("PLA+", "PLA+", 750, "1.24"), ("PETG", "PETG", 700, "1.27"),
    ("TPU", "TPU 95A", 1100, "1.21"), ("ABS", "ABS", 700, "1.04"), ("ASA", "ASA", 900, "1.07"),
]

# (photo indexes, title, category, DEMO price UAH, description)
PRODUCTS = [
    ([17], "Шарнірний дракон «Бірюза»", "dragons", 450, "Рухомий шарнірний дракон з перламутрового пластику."),
    ([18], "Шарнірний дракон «Золото»", "dragons", 450, "Шарнірний дракон золотого кольору."),
    ([19, 20], "Шарнірний дракон «Веселка»", "dragons", 500, "Багатоколірний шарнірний дракон з крилами."),
    ([21], "Крилатий дракон-кажан", "dragons", 550, "Чорний шарнірний дракон з великими крилами."),
    ([10], "Шарнірний скелет-антистрес", "antistress", 150, "Рухомий скелет — антистрес-іграшка."),
    ([11], "Шарнірний песик-антистрес", "antistress", 220, "Гнучкий песик з лусочками."),
    ([12], "Шарнірний котик-антистрес", "antistress", 220, "Гнучкий котик з лусочками."),
    ([6], "Брелок «Котик-скелет»", "souvenirs", 90, "Брелок з кільцем."),
    ([7], "Брелок «Маска привида»", "souvenirs", 80, "Брелок з кільцем."),
    ([8, 9], "Шарнірний брелок-котик", "souvenirs", 120, "Рухомий брелок у кількох кольорах."),
    ([13, 22], "Ведмедик-тигр", "collectible-figures", 280, "Колекційна фігурка ведмедика в костюмі тигра."),
    ([26], "Набір фігурок «Милі монстрики»", "collectible-figures", 600, "Набір із 5 фігурок."),
    ([0], "Шарнірний робот-манекен (3 розміри)", "robots", 450, "Рухомий манекен-робот, набір з трьох."),
    ([5], "Розписна статуетка кота мейн-куна", "decor", 650, "Багатоколірна декоративна статуетка."),
    ([16], "Статуетка чорного мейн-куна", "decor", 550, "Деталізована статуетка кота."),
    ([3, 4], "Фігурка ельфа на книжках", "collectible-figures", 700, "Розфарбована фігурка на стосі книжок."),
    ([2], "Фігурка воїнки на постаменті", "collectible-figures", 1200, "Колекційна фігурка з підставкою."),
    ([27], "Фігурка дівчини-ельфа", "collectible-figures", 700, "Розфарбована колекційна фігурка."),
    ([15], "Статуетка військового", "collectible-figures", 400, "Монохромна статуетка."),
    ([1], "Піксельний світильник на монітор", "decor", 380, "Декоративний світильник на верх монітора."),
    ([28], "Сумочка-кашпо з ланцюжком", "decor", 480, "Кашпо у формі сумочки з декоративним ланцюжком."),
    ([29], "Сумочка-ваза «Ромби»", "decor", 450, "Ваза у формі сумочки з рельєфом."),
    ([30], "Набір кашпо-сумочок", "decor", 380, "Кашпо-сумочки різних кольорів."),
    ([32, 34], "Кашпо-сумочка «Стьобана»", "decor", 520, "Кашпо зі стьобаним рельєфом."),
    ([33], "Ваза-сумка «Хвиля»", "decor", 420, "Ваза з хвилястими стінками."),
    ([31], "Органайзер-сумочка для пензлів", "organizers", 520, "Органайзер для косметичних пензлів."),
    ([25], "Органайзер для прикрас", "organizers", 420, "Підставка для сережок, браслетів і кілець."),
    ([24], "Підставка для окулярів", "organizers", 250, "Підставка на кілька пар окулярів."),
    ([14], "Органайзер «Ребра»", "organizers", 350, "Декоративний органайзер-кошик."),
    ([23], "Підставка для вудки", "fishing", 150, "Тримач вудилища для берега."),
]

# Own-library models (photos are the owner's). Print data for two of them is copied from real Bambu Studio screenshots
# (photo #37 and #41). License is left UNKNOWN on purpose: the owner must confirm the model's origin/rights.
OWN_MODELS = [
    {"ext": "burger-sorter", "title": "Іграшка-сортер «Бургер»", "cats": ["toys", "stem"], "photos": [35, 36, 37],
     "desc": "Розвивальна іграшка: зібрати бургер на стрижнях. 6 кольорів, 7 столів друку.",
     "profile": {"name": "Bambu Studio — PLA, 7 столів", "material": "PLA", "weight_g": "138.62", "support_weight_g": "0",
                 "print_time_seconds": 16496, "plates_per_unit": 7, "colors_count": 6}},
    {"ext": "pasta-maker", "title": "Іграшковий набір «Паста-машинка»", "cats": ["toys", "kitchen"], "photos": [39, 38, 40, 41],
     "desc": "Ігровий набір: машинка для «пасти», миска, виделка. 3 кольори, 5 столів друку.",
     "profile": {"name": "Bambu Studio — PLA, 5 столів", "material": "PLA", "weight_g": "326.80", "support_weight_g": "4.95",
                 "print_time_seconds": 59517, "plates_per_unit": 5, "colors_count": 3}},
    {"ext": "flexi-dragon", "title": "Шарнірний дракон — друк на замовлення", "cats": ["dragons", "antistress"], "photos": [19, 17, 18],
     "desc": "Будь-який колір і розмір. Виробничі дані ще не внесено — ціна за запитом.", "profile": None},
    {"ext": "flexi-dog", "title": "Шарнірний песик — друк на замовлення", "cats": ["antistress", "animals"], "photos": [11],
     "desc": "Гнучка іграшка-антистрес. Виробничі дані ще не внесено.", "profile": None},
]


def _photos() -> list[str]:
    if not config.PRODUCT_PHOTOS_DIR.exists():
        return []
    return sorted(p.name for p in config.PRODUCT_PHOTOS_DIR.iterdir() if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"))


BASIC_PLA_COLORS = (
    ("Червоний", "#e53935"),
    ("Помаранчевий", "#fb8c00"),
    ("Жовтий", "#fdd835"),
    ("Зелений", "#43a047"),
    ("Блакитний", "#29b6f6"),
    ("Синій", "#1e40af"),
    ("Фіолетовий", "#8e24aa"),
    ("Чорний", "#171717"),
    ("Білий", "#ffffff"),
)


def seed_basic_colors() -> int:
    """Initialize an empty library with PLA choices for made-to-order printing."""
    with db.tx():
        if db.q1("SELECT 1 FROM colors") or "PLA" not in materials.material_codes():
            return 0
        for name, hex_code in BASIC_PLA_COLORS:
            materials.create_color(None, {"name": name, "material_code": "PLA", "hex": hex_code,
                                          "allow_without_stock": True}, source="cli")
    return len(BASIC_PLA_COLORS)


def seed() -> None:
    providers.sync_registry()
    now = db.now()
    with db.tx():
        if not db.q1("SELECT 1 FROM categories"):
            for i, (slug, name) in enumerate(CATEGORIES):
                db.ex("INSERT INTO categories(slug, name, sort) VALUES (?,?,?)", (slug, name, i))
        for prov, ext, slug in CATEGORY_MAPPINGS:
            db.ex("INSERT OR IGNORE INTO category_mappings(provider_id, external_category, category_slug) VALUES (?,?,?)", (prov, ext, slug))
        # Seed accounts only from explicit, non-default .env passwords. Otherwise use: python -m app.manage create-admin
        for role, email, pw, name in (("admin", config.ADMIN_EMAIL, config.ADMIN_PASSWORD, "Власник"),
                                      ("supplier", config.SUPPLIER_EMAIL, config.SUPPLIER_PASSWORD, "Постачальник")):
            if (pw and len(pw) >= 8 and pw not in config.KNOWN_DEFAULT_PASSWORDS
                    and not db.q1("SELECT 1 FROM users WHERE role=?", (role,))
                    and not db.q1("SELECT 1 FROM users WHERE email=? COLLATE NOCASE", (email,))):
                db.ex("INSERT INTO users(email, name, password_hash, role, created_at) VALUES (?,?,?,?,?)",
                      (email, name, hash_password(pw), role, now))
        if not db.q1("SELECT 1 FROM material_rates"):
            for code, name, uah, dens in MATERIALS:
                db.ex("""INSERT INTO material_rates(code, name, purchase_price_per_kg_kop, density_g_cm3, multicolor_coef, effective_from,
                         is_current, created_at) VALUES (?,?,?,?,?,?,1,?)""", (code, name, uah * 100, dens, "1.10", now[:10], now))
        if not db.q1("SELECT 1 FROM printer_rates"):
            db.ex("""INSERT INTO printer_rates(printer_id, printer_model, technology, rate_mode, hourly_rate_kop, average_power_w,
                     electricity_rate_kop, depreciation_rate_kop, maintenance_rate_kop, operator_rate_kop, supported_materials_json,
                     bed_x_mm, bed_y_mm, bed_z_mm, is_default, is_current, effective_from, created_at)
                     VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,1,1,?,?)""",
                  ("P1", "FDM-принтер з AMS (демо-тариф)", "FDM", "SINGLE_HOURLY", 2500, 150, "432", 1200, 300, 15000,
                   db.j([m[0] for m in MATERIALS]), 256, 256, 256, now[:10], now))
        if not db.q1("SELECT 1 FROM wholesale_tiers WHERE scope='GLOBAL'"):
            for q, pct in ((10, "5"), (50, "10"), (200, "15")):
                db.ex("INSERT INTO wholesale_tiers(scope, min_qty, discount_pct, is_current, created_at) VALUES ('GLOBAL',?,?,1,?)", (q, pct, now))
    seed_basic_colors()
    partner_shops.seed()
    if not db.q1("SELECT 1 FROM pricing_rule_versions"):
        pricing_service.save_settings(DEFAULT_SETTINGS, None, "Початкові демо-налаштування")

    photos = _photos()

    def url(i: int) -> str | None:
        return f"/media/products/{photos[i]}" if i < len(photos) else None

    with db.tx():
        if not db.q1("SELECT 1 FROM products"):
            for idx, title, cat, uah, desc in PRODUCTS:
                imgs = [u for u in (url(i) for i in idx) if u]
                db.ex("""INSERT INTO products(title, description, category_slug, price_kop, stock, variants_json, images_json, created_at, updated_at)
                         VALUES (?,?,?,?,?,?,?,?,?)""", (title, desc, cat, uah * 100, 3, "[]", db.j(imgs), now, now))
        if not db.q1("SELECT 1 FROM external_models WHERE provider_id='own'"):
            for m in OWN_MODELS:
                mid = db.ex("""INSERT INTO external_models(item_type, provider_id, external_id, title, author, description, categories_json,
                               tags_json, image_usage_permission, commercial_license_status, file_formats_json, material, metadata_source,
                               is_published, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,1,?,?)""",
                            ("EXTERNAL_MODEL", "own", m["ext"], m["title"], "3D HUB", m["desc"], db.j(m["cats"]), "[]", "ALLOWED",
                             "UNKNOWN", db.j(["3MF"]) if m["profile"] else "[]", "PLA", "MANUAL_IMPORT", now, now))
                for s, i in enumerate(m["photos"]):
                    if url(i):
                        db.ex("INSERT INTO external_model_images(model_id, url, usage_permission, sort) VALUES (?,?,?,?)", (mid, url(i), "ALLOWED", s))
                db.ex("""INSERT INTO external_model_licenses(model_id, status, print_right, sale_right, image_right, author, proof, is_current, created_at)
                         VALUES (?,?,?,?,?,?,?,1,?)""", (mid, "UNKNOWN", "UNKNOWN", "UNKNOWN", "ALLOWED", None,
                                                       "Фото власні. Походження моделі та права на продаж — підтвердити.", now))
                p = m["profile"]
                if p:
                    db.ex("""INSERT INTO model_print_profiles(model_id, name, source, slicer, material, quality, weight_g, support_weight_g,
                             print_time_seconds, plates_per_unit, colors_count, is_default, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,1,?)""",
                          (mid, p["name"], "SLICED", "Bambu Studio", p["material"], "STANDARD", p["weight_g"], p["support_weight_g"],
                           p["print_time_seconds"], p["plates_per_unit"], p["colors_count"], now))
                    db.ex("UPDATE external_models SET estimated_weight_g=?, estimated_print_time_seconds=? WHERE id=?",
                          (str(p["weight_g"]), p["print_time_seconds"], mid))
