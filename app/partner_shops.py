"""Inventory and seller access for partner shops."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from html import escape

from . import db

DEFAULT_SHOPS = ("Галактика", "Тренд", "Приколи", "Тахіон", "19")


class ShopError(ValueError):
    pass


def seed() -> None:
    with db.tx():
        for name in DEFAULT_SHOPS:
            db.ex("INSERT OR IGNORE INTO partner_shops(name) VALUES (?)", (name,))


def shops(telegram_id: int | None = None) -> list[dict]:
    if telegram_id is None:
        return db.rows(db.q("SELECT * FROM partner_shops ORDER BY id"))
    return db.rows(db.q("""SELECT s.* FROM partner_shops s JOIN partner_shop_members m ON m.shop_id=s.id
                            WHERE m.telegram_user_id=? ORDER BY s.id""", (telegram_id,)))


def shop(shop_id: int) -> dict:
    result = db.row(db.q1("SELECT * FROM partner_shops WHERE id=?", (shop_id,)))
    if not result:
        raise ShopError("Магазин не знайдено")
    return result


def detail(shop_id: int) -> dict:
    result = shop(shop_id)
    result["products"] = db.rows(db.q("""SELECT s.*, p.title, p.sku, p.description, p.deleted_at,
        COALESCE(t.received, 0) received, COALESCE(t.spent, 0) spent
        FROM partner_shop_stock s JOIN products p ON p.id=s.product_id
        LEFT JOIN (
            SELECT m.stock_id, SUM(MAX(m.delta, 0)) received, SUM(MAX(-m.delta, 0)) spent
            FROM partner_shop_movements m JOIN partner_shop_stock own ON own.id=m.stock_id
            WHERE own.shop_id=? GROUP BY m.stock_id
        ) t ON t.stock_id=s.id WHERE s.shop_id=?
        ORDER BY p.title, s.variant, s.id""", (shop_id, shop_id)))
    result["members"] = [r["telegram_user_id"] for r in db.q(
        "SELECT telegram_user_id FROM partner_shop_members WHERE shop_id=? ORDER BY telegram_user_id", (shop_id,))]
    result["movements"] = db.rows(db.q("""SELECT m.*, s.variant, p.title, p.sku FROM partner_shop_movements m
        JOIN partner_shop_stock s ON s.id=m.stock_id JOIN products p ON p.id=s.product_id
        WHERE s.shop_id=? ORDER BY m.id DESC LIMIT 50""", (shop_id,)))
    return result


def set_member(shop_id: int, telegram_id: int, *, active: bool, user_id: int) -> None:
    if not 0 < telegram_id < 2**52:
        raise ShopError("Некоректний Telegram ID")
    with db.tx():
        shop(shop_id)
        if active:
            db.ex("INSERT OR IGNORE INTO partner_shop_members(shop_id, telegram_user_id) VALUES (?,?)", (shop_id, telegram_id))
        else:
            db.ex("DELETE FROM partner_shop_members WHERE shop_id=? AND telegram_user_id=?", (shop_id, telegram_id))
            db.ex("DELETE FROM partner_shop_chat WHERE shop_id=? AND telegram_user_id=?", (shop_id, telegram_id))
        db.audit(user_id, "partner_shop.member", "partner_shops", shop_id, {"telegram_user_id": telegram_id, "active": active}, "web")


def move(shop_id: int, delta: int, *, stock_id: int | None = None, product_id: int | None = None, variant: str = "",
         user_id: int | None = None, telegram_id: int | None = None, message_id: int | None = None) -> dict:
    if not delta or abs(delta) > 100000:
        raise ShopError("Вкажіть кількість від 1 до 100 000")
    with db.tx():
        shop(shop_id)
        if user_id is None and (telegram_id is None or not db.q1(
            "SELECT 1 FROM partner_shop_members WHERE shop_id=? AND telegram_user_id=?", (shop_id, telegram_id)
        )):
            raise ShopError("Немає доступу до цього магазину")
        if telegram_id is not None and message_id is not None and db.q1(
            "SELECT 1 FROM partner_shop_movements WHERE telegram_user_id=? AND telegram_message_id=?", (telegram_id, message_id)
        ):
            raise ShopError("Це повідомлення вже враховано")
        if stock_id is None:
            if delta < 0 or not db.q1("SELECT 1 FROM products WHERE id=? AND deleted_at IS NULL", (product_id,)):
                raise ShopError("Оберіть товар з каталогу для надходження")
            variant = " ".join(variant.split())[:80]
            key = variant.casefold()
            db.ex("""INSERT OR IGNORE INTO partner_shop_stock(shop_id, product_id, variant, variant_key)
                     VALUES (?,?,?,?)""", (shop_id, product_id, variant, key))
            row = db.q1("SELECT * FROM partner_shop_stock WHERE shop_id=? AND product_id=? AND variant_key=?", (shop_id, product_id, key))
        else:
            row = db.q1("SELECT * FROM partner_shop_stock WHERE id=? AND shop_id=?", (stock_id, shop_id))
        if not row:
            raise ShopError("Товару немає в цьому магазині")
        balance = row["quantity"] + delta
        if balance < 0:
            raise ShopError(f"Недостатньо товару. Залишок: {row['quantity']} шт.")
        db.ex("UPDATE partner_shop_stock SET quantity=? WHERE id=?", (balance, row["id"]))
        db.ex("""INSERT INTO partner_shop_movements(stock_id, delta, balance, user_id, telegram_user_id, telegram_message_id, created_at)
                 VALUES (?,?,?,?,?,?,?)""", (row["id"], delta, balance, user_id, telegram_id, message_id, db.now()))
        product = db.q1("SELECT sku, title FROM products WHERE id=?", (row["product_id"],))
        return {**dict(row), **dict(product), "quantity": balance}

SHOPS_BUTTON = "🏬 Магазини"
PARTNER_BUTTONS = [[SHOPS_BUTTON], ["📥 Надходження", "📤 Витрата"]]
PARTNER_MODES = {"📥 Надходження": "in", "📥 Прихід": "in", "📤 Витрата": "out"}
_STOP = {"продала", "продав", "продано", "продана", "проданий", "продали", "отримала", "отримав",
         "отримали", "прибуло", "надходження", "прихід", "приход", "витрата", "расход", "додай", "спиши", "знайди",
         "шт", "штук", "одиниць", "одиниця", "одну", "один", "одна", "товар", "будь", "ласка"}
_COUNTED_WORDS = {"дві": 2, "два": 2, "три": 3, "чотири": 4, "п’ять": 5, "п'ять": 5,
                  "шість": 6, "сім": 7, "вісім": 8, "дев’ять": 9, "дев'ять": 9, "десять": 10}
_COLOR_FORMS = {"сера": "сіра", "серую": "сіра", "серый": "сірий", "собака": "собачка", "собаку": "собачка"}
_CAT_NAMES = {"кіт", "кота", "котик", "котика", "кішка", "кішку", "кішечка", "кішечку"}


def match_stock(rows: list[dict], phrase: str) -> tuple[list[dict], bool]:
    """Search within a single shop. Partial matches always require an explicit selection."""
    raw = re.findall(r"[^\W\d_]+", phrase.casefold())
    words = [_COLOR_FORMS.get(word, word) for word in raw if word not in _STOP and word not in _COUNTED_WORDS and len(word) > 2]
    sku = re.search(r"\bPO-\d+\b", phrase, re.IGNORECASE)
    if sku:
        words = [word for word in words if word != "po"]
        rows = [r for r in rows if r["sku"].casefold() == sku.group().casefold()]
    if not words:
        return (rows[:8], len(rows) == 1) if sku else ([], False)
    ranked = []
    for row in rows:
        terms = re.findall(r"[^\W\d_]+", (row["title"] + " " + row["variant"]).casefold())
        score = 0
        alias_match = False
        for word in words:
            if any(word == term or (len(word) >= 4 and term.startswith(word[:max(3, len(word) - 3)]))
                   for term in terms):
                score += 1
            elif word in _CAT_NAMES and _CAT_NAMES.intersection(terms):
                score += 1
                alias_match = True
        if score:
            ranked.append((score, row, alias_match))
    ranked.sort(key=lambda item: item[0], reverse=True)
    full = [(row, alias_match) for score, row, alias_match in ranked if score == len(words)]
    if full:
        return [row for row, _ in full[:8]], len(full) == 1 and not full[0][1]
    return [row for _, row, _ in ranked[:8]], False


def plan_operation(shop_id: int, mode: str, text: str, *, interpret=None) -> dict:
    if mode not in ("in", "out"):
        raise ShopError("Оберіть надходження або витрату")
    text = text.strip()
    shop(shop_id)
    rows = [p for p in detail(shop_id)["products"] if p["quantity"] > 0 or mode == "in"]
    direction = 1 if mode == "in" else -1
    if "?" in text or re.search(r"(?<!\w)(не|повернення|скасуй|скасувати|скільки)(?!\w)", text.casefold()):
        raise ShopError("Рух не записано. Надішліть назву товару для нового надходження або витрати.")
    candidates, unique = match_stock(rows, text)
    # The model may extract a cleaner search phrase. Partial or model-assisted matches still need a tap.
    if not unique and interpret:
        description = interpret(text)
        if description:
            assisted, _ = match_stock(rows, description)
            candidates = assisted or candidates
    quantity_tokens = re.findall(r"(?<![\w-])\d{1,7}(?!\w)", text)
    quantities = [int(token) for token in quantity_tokens]
    quantities += [count for word, count in _COUNTED_WORDS.items() if re.search(rf"(?<!\w){re.escape(word)}(?!\w)", text.casefold())]
    if len(quantities) > 1 or any(n < 1 or n > 100000 for n in quantities):
        raise ShopError("Вкажіть одну кількість цифрами, наприклад «собачка 2 шт.».")
    if direction > 0 and not quantities:
        raise ShopError("Для надходження вкажіть кількість, наприклад «собачка 5 шт.».")
    quantity = quantities[0] if quantities else 1
    if not candidates and direction > 0:
        catalogue = db.rows(db.q("SELECT id, sku, title, '' variant FROM products WHERE deleted_at IS NULL ORDER BY id DESC"))
        candidates, unique = match_stock(catalogue, text)
        choice_kind = "product"
    else:
        choice_kind = "stock"
    if not candidates:
        if direction < 0 and not rows:
            raise ShopError("У цьому магазині немає товарів із додатним залишком. Спочатку зареєструйте надходження.")
        raise ShopError("Товар не знайдено в залишках магазину. Уточніть назву або колір.")
    return {"delta": direction * quantity, "kind": choice_kind, "candidates": candidates,
            "unique": unique and direction > 0}


def _operation_result(result: dict, delta: int, name: str) -> str:
    title = escape(result["title"])
    variant = f" · {escape(result['variant'])}" if result["variant"] else ""
    return f"✅ {escape(name)} · {title}{variant}\n{delta:+d} шт. · Залишок {result['quantity']} шт."


def _telegram_options(telegram_id: int, user_id: int | None) -> list[dict]:
    return shops(None if user_id is not None else telegram_id)


def telegram_message(msg: dict, *, user_id: int | None, transcribe=None, interpret=None) -> list[dict] | None:
    telegram_id = (msg.get("from") or {}).get("id")
    options = _telegram_options(telegram_id, user_id) if telegram_id else []
    if not options:
        return None
    text = (msg.get("text") or msg.get("caption") or "").strip()
    if text in PARTNER_MODES:
        mode = PARTNER_MODES[text]
        db.ex("DELETE FROM partner_shop_chat WHERE telegram_user_id=?", (telegram_id,))
        return [{"text": "Оберіть магазин.", "buttons": [[(s["name"], f"ps:shop:{mode}:{s['id']}")] for s in options]}]
    command = text.split("@", 1)[0]
    if command == "/shops" or text in (SHOPS_BUTTON, "Магазини"):
        db.ex("DELETE FROM partner_shop_chat WHERE telegram_user_id=?", (telegram_id,))
        return [{"text": "Оберіть магазин.", "buttons": [[(s["name"], f"ps:menu:{s['id']}")] for s in options]}]
    if command == "/start":
        db.ex("DELETE FROM partner_shop_chat WHERE telegram_user_id=?", (telegram_id,))
        return [{"text": "Оберіть магазини, надходження або витрату.", "keyboard": PARTNER_BUTTONS}]
    if command == "/cancel":
        removed = db.get_conn().execute("DELETE FROM partner_shop_chat WHERE telegram_user_id=?", (telegram_id,)).rowcount
        return [{"text": "Дію скасовано.", "keyboard": PARTNER_BUTTONS}] if removed else None
    if text.startswith("/"):
        return None
    state = db.row(db.q1("SELECT * FROM partner_shop_chat WHERE telegram_user_id=?", (telegram_id,)))
    if not state or state["shop_id"] not in {s["id"] for s in options}:
        return [{"text": "Оберіть надходження або витрату.", "keyboard": PARTNER_BUTTONS}] if user_id is None else None
    if datetime.fromisoformat(state["updated_at"]) < datetime.now(timezone.utc) - timedelta(minutes=30):
        return [{"text": "Вибір магазину застарів. Оберіть надходження або витрату знову.", "keyboard": PARTNER_BUTTONS}]
    if msg.get("voice"):
        if not transcribe:
            return [{"text": "Голос зараз недоступний. Напишіть назву товару текстом."}]
        try:
            text = transcribe(msg["voice"])
        except (ValueError, OSError, KeyError):
            return [{"text": "Не вдалося розпізнати голосове. Спробуйте текстом."}]
    photo = bool(msg.get("photo"))
    if not text:
        return [{"text": "Підпишіть фото назвою товару й кількістю або напишіть їх наступним повідомленням."}]
    s = shop(state["shop_id"])
    plan = plan_operation(s["id"], state["mode"], text, interpret=interpret)
    candidates = plan["candidates"]
    choice_kind = plan["kind"]
    unique = plan["unique"]
    message_id = msg["message_id"]
    delta = plan["delta"]
    if unique and not photo:
        selected = {"product_id" if choice_kind == "product" else "stock_id": candidates[0]["id"]}
        result = move(s["id"], delta, user_id=user_id, telegram_id=telegram_id, message_id=message_id, **selected)
        return [{"text": _operation_result(result, delta, s["name"])}]
    pending = {"message_id": message_id, "delta": delta, "kind": choice_kind, "ids": [p["id"] for p in candidates]}
    db.ex("UPDATE partner_shop_chat SET pending_json=?, updated_at=? WHERE telegram_user_id=? AND shop_id=? AND mode=?",
          (db.j(pending), db.now(), telegram_id, s["id"], state["mode"]))
    buttons = [[((" · ".join(filter(None, (p["title"], p["variant"], p["sku"]))))[:60],
                 f"ps:pick:{s['id']}:{message_id}:{p['id']}")] for p in candidates]
    return [{"text": f"{escape(s['name'])} · {delta:+d} шт.\nЯкий саме товар?", "buttons": buttons}]


def telegram_callback(data: str, telegram_id: int, user_id: int | None) -> dict:
    _, action, *args = data.split(":")
    options = {s["id"]: s for s in _telegram_options(telegram_id, user_id)}
    with db.tx():
        if action == "menu":
            raw_id, = args
            shop_id = int(raw_id)
            if shop_id not in options:
                raise ShopError("Немає доступу до цього магазину")
            return {"text": f"{escape(options[shop_id]['name'])}. Оберіть дію.",
                    "buttons": [[("📥 Надходження", f"ps:shop:in:{shop_id}"),
                                 ("📤 Витрата", f"ps:shop:out:{shop_id}")]]}
        if action == "shop":
            mode, raw_id = args
            shop_id = int(raw_id)
            if shop_id not in options or mode not in ("in", "out"):
                raise ShopError("Немає доступу до цього магазину")
            db.ex("""INSERT INTO partner_shop_chat(telegram_user_id, shop_id, mode, updated_at) VALUES (?,?,?,?)
                     ON CONFLICT(telegram_user_id) DO UPDATE SET shop_id=excluded.shop_id, mode=excluded.mode,
                     pending_json=NULL, updated_at=excluded.updated_at""", (telegram_id, shop_id, mode, db.now()))
            sample = "сіра собачка 5 шт." if mode == "in" else "сіра собака продана"
            return {"text": f"{escape(options[shop_id]['name'])}. Скажіть або напишіть, наприклад «{sample}».",
                    "keyboard": PARTNER_BUTTONS}
        if action != "pick":
            raise ShopError("Невідома дія")
        shop_id, message_id, item_id = map(int, args)
        if shop_id not in options:
            raise ShopError("Немає доступу до цього магазину")
        state = db.row(db.q1("SELECT * FROM partner_shop_chat WHERE telegram_user_id=? AND shop_id=?", (telegram_id, shop_id)))
        pending = (state or {}).get("pending")
        if not pending or datetime.fromisoformat(state["updated_at"]) < datetime.now(timezone.utc) - timedelta(minutes=30) or pending["message_id"] != message_id or item_id not in pending["ids"]:
            raise ShopError("Вибір застарів. Надішліть нове повідомлення.")
        item = {"product_id" if pending["kind"] == "product" else "stock_id": item_id}
        result = move(shop_id, pending["delta"], user_id=user_id, telegram_id=telegram_id, message_id=message_id, **item)
        db.ex("UPDATE partner_shop_chat SET pending_json=NULL, updated_at=? WHERE telegram_user_id=?", (db.now(), telegram_id))
        return {"text": _operation_result(result, pending["delta"], options[shop_id]["name"])}
