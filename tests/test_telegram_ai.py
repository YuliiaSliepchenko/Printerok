"""Telegram AI Admin (TASK 8–9; acceptance checks 41–44).

The language model is replaced by a scripted fake client: these tests check OUR side — access control, that every tool goes
through the shared services, the confirmation flow, and that changes made in Telegram show up on the site and vice versa.
A live Claude / Telegram round trip needs real keys and is NOT covered here (reported as blocked, see PROGRESS.md).
"""
import itertools
import re
import struct
import zlib
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import ai_admin, config, db, drops, telegram
from app.main import app

H = {"X-Hub-Client": "1"}
A = "/api/v1/admin"
OWNER = 5001
_ids = itertools.count(1000)


def _png() -> bytes:
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00")) + chunk(b"IEND", b""))


class FakeLLM:
    """Stands in for anthropic.Anthropic(): client.beta.messages.create(**kw) returns scripted responses."""

    def __init__(self, script):
        self.script, self.calls = list(script), []
        self.beta = self.messages = self

    def create(self, **kw):
        self.calls.append(kw)
        step = self.script.pop(0)
        return step(kw) if callable(step) else step


def use(name, args, i="t1"):
    return {"stop_reason": "tool_use", "content": [{"type": "tool_use", "id": i, "name": name, "input": args}]}


def say(text):
    return {"stop_reason": "end_turn", "content": [{"type": "text", "text": text}]}


def pm(text=None, uid=OWNER, **extra):
    return {"update_id": next(_ids), "message": {"message_id": 1, "from": {"id": uid}, "chat": {"id": uid, "type": "private"},
                                                 **({"text": text} if text is not None else {}), **extra}}


def press(aid, ok=True, uid=OWNER):
    return telegram.handle_update({"update_id": next(_ids), "callback_query": {"id": "c", "from": {"id": uid}, "data": f"ai:{aid}:{'ok' if ok else 'no'}"}})["answer"]


@pytest.fixture(scope="module")
def admin():
    with TestClient(app) as c:
        c.post("/api/v1/auth/login", json={"email": config.ADMIN_EMAIL, "password": config.ADMIN_PASSWORD}, headers=H).raise_for_status()
        config.TELEGRAM_OWNER_IDS.add(OWNER)
        db.ex("UPDATE users SET telegram_user_id=? WHERE email=?", (OWNER, config.ADMIN_EMAIL))
        yield c


@pytest.fixture(autouse=True)
def _no_llm(monkeypatch):
    monkeypatch.setattr(config, "OPENAI_API_KEY", "")
    monkeypatch.setattr(config, "OPENROUTER_API_KEY", "")
    ai_admin.CLIENT_FACTORY = None
    yield
    ai_admin.CLIENT_FACTORY = None


def with_llm(script) -> FakeLLM:
    fake = FakeLLM(script)
    ai_admin.CLIENT_FACTORY = lambda: fake
    return fake


@pytest.fixture(scope="module")
def setup(admin):
    pasta = next(m for m in TestClient(app).get("/api/v1/models?provider=own").json()["items"] if m["external_id"] == "pasta-maker")
    col = lambda name, hexv: admin.post(f"{A}/material-receipts", json={"material_code": "PLA", "manufacturer": "TG", "color_name": name,  # noqa: E731
                                                                        "hex": hexv, "spool_count": 1, "net_weight_g": "1000"}, headers=H).json()["color"]
    green, red, blue = col("TG зелений", "#22aa44"), col("TG червоний", "#cc2222"), col("TG синій", "#2244cc")
    admin.put(f"{A}/models/{pasta['id']}/palette", json={"entries": [{"color_id": green["id"]}, {"color_id": red["id"]}]}, headers=H).raise_for_status()
    d = admin.post(f"{A}/drops", json={"title": "Телеграм-партія", "order_deadline": (date.today() + timedelta(days=5)).isoformat()}, headers=H).json()
    admin.post(f"{A}/drops/{d['id']}/items", json={"model_id": pasta["id"], "colors_from": "palette"}, headers=H).raise_for_status()
    admin.patch(f"{A}/drops/{d['id']}", json={"status": "PUBLISHED"}, headers=H).raise_for_status()
    return {"pasta": pasta, "green": green, "red": red, "blue": blue, "drop": d}


def _plan(admin, did):
    v = admin.get(f"{A}/drops/{did}").json()
    return {c["name"]: c for it in v["items"] for c in it["colors"]}


# ───────────── 42: rights are checked ─────────────
def test_42_only_linked_whitelisted_owner(admin):
    r = telegram.handle_update(pm("/drops", uid=9999))
    assert "лише власнику" in r["answer"]
    assert "9999" in telegram.handle_update(pm("/whoami", uid=9999))["answer"]               # anyone may learn their own ID
    config.TELEGRAM_OWNER_IDS.add(5002)                                                      # whitelisted, not linked → nobody
    assert "лише власнику" in telegram.handle_update(pm("/drops", uid=5002))["answer"]
    db.ex("UPDATE users SET telegram_user_id=5003 WHERE role='customer' AND id=(SELECT MIN(id) FROM users WHERE role='customer')")
    config.TELEGRAM_OWNER_IDS.add(5003)                                                      # linked to a customer → nobody
    assert "лише власнику" in telegram.handle_update(pm("/drops", uid=5003))["answer"]
    assert "лише власнику" not in telegram.handle_update(pm("/drops"))["answer"]


def test_duplicate_update_processed_once(admin):
    u = pm("/help")
    assert "PrinterOk" in telegram.handle_update(u)["answer"]
    assert telegram.handle_update(u)["answer"] == "duplicate"


def test_webhook_needs_secret(admin):
    assert TestClient(app).post("/api/v1/telegram/webhook", json=pm("/help")).status_code == 403


# ───────────── 44: without AI the bot says so, and does nothing ─────────────
def test_44_without_ai_no_fake_answers(admin):
    before = db.q1("SELECT COUNT(*) c FROM ai_actions")["c"]
    r = telegram.handle_update(pm("Заплануй 20 червоних драконів"))
    assert "не підключено" in r["answer"] and "ANTHROPIC_API_KEY" in r["answer"]
    assert db.q1("SELECT COUNT(*) c FROM ai_actions")["c"] == before
    assert "AI: не підключено" in telegram.handle_update(pm("/help"))["answer"]
    assert "Розпізнавання голосу ще не налаштовано" in telegram.handle_update(pm(voice={"file_id": "v"}))["answer"]
    assert "Excel" in telegram.handle_update(pm(document={"file_id": "d", "mime_type": "application/vnd.ms-excel"}))["answer"]


def test_model_link_works_without_ai_with_confirmation(admin):
    r = telegram.handle_update(pm("https://makerworld.com/en/models/424242-tiny-octopus"))
    msg = r["messages"][0]
    assert "Додати модель" in msg["text"] and msg["buttons"][0][0][1].endswith(":ok")
    aid = int(msg["buttons"][0][0][1].split(":")[1])
    assert not db.q1("SELECT 1 FROM external_models WHERE external_id='424242'")                # nothing before the button
    assert "Немає прав" in press(aid, uid=9999)
    assert press(aid).startswith("✅")
    m = db.q1("SELECT * FROM external_models WHERE external_id='424242'")
    assert m and m["is_published"] == 0
    assert db.q1("SELECT source FROM audit_log WHERE action='model.import' ORDER BY id DESC LIMIT 1")["source"] == "telegram"
    assert "виконано" in press(aid)                                                           # pressing again does nothing
    assert db.q1("SELECT COUNT(*) c FROM external_models WHERE external_id='424242'")["c"] == 1
    assert any(x["id"] == m["id"] for x in admin.get(f"{A}/models?q=octopus").json()["items"])        # admin panel sees it


# ───────────── 41 + 43: AI → shared services → site ─────────────
def test_41_43_plan_red_dragons_via_ai(admin, setup):
    s = setup
    fake = with_llm([use("find_models", {"query": "pasta"}),
                     use("drop_plan_color", {"model_id": s["pasta"]["id"], "color_id": s["red"]["id"], "stock_qty": 20}, "t2"),
                     say("Підготував: 20 червоних у поточній партії — підтвердіть.")])
    r = telegram.handle_update(pm("Заплануй 20 червоних"))
    texts = [m["text"] for m in r["messages"]]
    assert "Підготував" in texts[0] and "Склад: 0 → 20" in texts[1]
    found = fake.calls[1]["messages"][-1]["content"][0]
    assert found["type"] == "tool_result" and s["pasta"]["title"].split()[0] in found["content"]       # read tool ran for real
    assert fake.calls[0]["tools"] and all("input_schema" in t for t in fake.calls[0]["tools"])
    did = s["drop"]["id"]
    assert _plan(admin, did)["TG червоний"]["stock_qty"] == 0                                 # not before confirmation
    aid = int(r["messages"][1]["buttons"][0][0][1].split(":")[1])
    assert press(aid).startswith("✅")
    plan = _plan(admin, did)                                                                 # admin panel sees it (43)
    assert plan["TG червоний"]["stock_qty"] == 20 and plan["TG червоний"]["total_print_qty"] == 20
    assert db.q1("SELECT source FROM audit_log WHERE action='drop.item.colors' ORDER BY id DESC LIMIT 1")["source"] == "telegram"  # 41
    press(aid)
    assert _plan(admin, did)["TG червоний"]["stock_qty"] == 20                                # no double execution
    pub = TestClient(app).get(f"/api/v1/drops/{s['drop']['number']}").json()                 # public site still consistent
    assert "TG червоний" in {c["name"] for c in pub["items"][0]["colors"]}


def test_cancel_and_expiry(admin, setup):
    s = setup
    mk = lambda: ai_admin.prepare(db.row(db.q1("SELECT * FROM users WHERE email=?", (config.ADMIN_EMAIL,))), OWNER, OWNER,  # noqa: E731
                                  "drop_plan_color", {"model_id": s["pasta"]["id"], "color_id": s["green"]["id"], "reserve_qty": 99})
    a = mk()
    assert "скасовано" in press(a["id"], ok=False)
    b = mk()
    db.ex("UPDATE ai_actions SET created_at=? WHERE id=?", ("2000-01-01T00:00:00+00:00", b["id"]))
    assert "прострочена" in press(b["id"])
    assert _plan(admin, s["drop"]["id"])["TG зелений"]["reserve_qty"] == 0
    c = mk()
    config.TELEGRAM_OWNER_IDS.add(5004)
    db.ex("UPDATE users SET telegram_user_id=5004 WHERE role='supplier'")
    assert "Немає прав" in press(c["id"], uid=5004)                                          # a supplier can't confirm owner actions
    assert "Скасовано непідтверджених дій: 1" in telegram.handle_update(pm("/cancel"))["answer"]


def test_incompatible_or_unknown_rejected_before_confirmation(admin, setup):
    s = setup
    fake = with_llm([use("drop_plan_color", {"model_id": s["pasta"]["id"], "color_id": 999999, "stock_qty": 5}), say("Такого кольору немає.")])
    before = db.q1("SELECT COUNT(*) c FROM ai_actions")["c"]
    r = telegram.handle_update(pm("Заплануй 5 фіолетових"))
    err = fake.calls[1]["messages"][-1]["content"][0]
    assert err["is_error"] is True and "не знайдено" in err["content"]
    assert db.q1("SELECT COUNT(*) c FROM ai_actions")["c"] == before and len(r["messages"]) == 1


def test_photo_to_product_reaches_public_site(admin):
    def create(kw):
        content = kw["messages"][-1]["content"]
        assert content[0]["type"] == "image" and content[0]["source"]["type"] == "base64"
        url = re.search(r"/media/uploads/[0-9a-f]{32}\.png", content[-1]["text"]).group(0)
        return use("create_product", {"title": "Дракончик TG", "retail_price_uah": 350, "wholesale_price_uah": 230, "wholesale_min_qty": 10,
                                      "consignment_price_uah": 260, "stock_qty": 30, "publish": True, "images": [url]})
    with_llm([create, say("Готую картку товару — підтвердіть.")])
    out = ai_admin.handle_message(pm(caption="Додай цю іграшку. Роздріб 350, опт 230 від 10, реалізація 260. Є 30 штук",
                                     photo=[{"file_id": "s", "width": 90}, {"file_id": "b", "width": 1280}])["message"],
                                  download=lambda fid: (f"{fid}.png", _png()), album_wait=0)
    prev = out[1]["text"]
    assert "Роздріб: 350" in prev and "Опт: від 10 шт." in prev and "Реалізація: 260" in prev
    assert "Залишок: 30 шт." in prev and "Фото: 1" in prev
    aid = int(out[1]["buttons"][0][0][1].split(":")[1])
    res = press(aid)
    pid = int(re.search(r"Товар #(\d+)", res).group(1))
    pub = TestClient(app).get(f"/api/v1/products/{pid}").json()
    pub = pub.get("product", pub)
    assert pub["price_kop"] == 35000 and pub["stock"] == 30 and pub["images"][0].startswith("/media/uploads/")
    assert "consignment_price_kop" not in pub                                                 # internal prices never leak
    adm = admin.get(f"{A}/products/{pid}").json()
    assert adm["consignment_price_kop"] == 26000 and adm["wholesale"][0]["unit_price_kop"] == 23000
    assert adm["movements"][0]["reason"] == "RECEIPT" and adm["movements"][0]["source"] == "telegram"
    assert db.q1("SELECT used FROM tg_media ORDER BY id DESC LIMIT 1")["used"] == 1


def test_receipt_never_invents_weight_and_new_colour_is_not_assigned(admin):
    with_llm([use("register_material_receipt", {"material_code": "PLA", "manufacturer": "Esun", "color_name": "TG бірюзовий"}),
              use("register_material_receipt", {"material_code": "PLA", "manufacturer": "Esun", "color_name": "TG бірюзовий", "spool_count": 3}, "t2"),
              say("Надходження підготовлено.")])
    r = telegram.handle_update(pm("Прийшли котушки Esun бірюзовий PLA, 3 штуки"))
    prev = r["messages"][1]["text"]
    assert "Вага котушки: невідомо" in prev and "Ціна котушки: невідомо" in prev and "НОВИЙ колір" in prev
    assert press(int(r["messages"][1]["buttons"][0][0][1].split(":")[1])).startswith("✅")
    c = db.q1("SELECT * FROM colors WHERE name='TG бірюзовий'")
    assert db.q1("SELECT COUNT(*) n, SUM(net_weight_g IS NULL) unknown FROM spools WHERE color_id=?", (c["id"],))["unknown"] == 3
    assert not db.q1("SELECT 1 FROM model_colors WHERE color_id=?", (c["id"],))              # not orderable anywhere yet
    assert any(x["id"] == c["id"] for x in admin.get(f"{A}/color-library").json()["colors"])           # in the central library


# ───────────── 43 (other direction): web admin changes are visible to the Telegram admin ─────────────
def test_web_changes_visible_in_telegram(admin, setup):
    s = setup
    admin.put(f"{A}/models/{s['pasta']['id']}/palette", json={"entries": [{"color_id": s["blue"]["id"]}]}, headers=H).raise_for_status()
    owner = ai_admin.owner_for(OWNER)
    m = next(x for x in ai_admin.run_read(owner, "find_models", {"query": "pasta"})["models"] if x["id"] == s["pasta"]["id"])
    assert [p["name"] for p in m["palette"] if p["active"]] == ["TG синій"]
    assert "TG синій" in telegram.handle_update(pm("/colors TG"))["answer"]


# ───────────── 41: no business writes outside the shared services ─────────────
def test_41_ai_admin_has_no_direct_business_writes():
    src = Path(ai_admin.__file__).read_text(encoding="utf-8")
    writes = set(re.findall(r"(?:INSERT INTO|UPDATE)\s+(\w+)", src))
    assert writes <= {"ai_actions", "ai_chat", "tg_media"}, writes


def test_real_sdk_request_shape(admin, setup):
    """The real `anthropic` client, with the network replaced by a mock transport: checks that our request parameters
    are accepted by the SDK and serialised as the Messages API expects, and that typed response objects are parsed."""
    anthropic = pytest.importorskip("anthropic")
    import json as _json
    httpx2 = pytest.importorskip("httpx2")
    sent = []
    replies = [
        {"id": "m1", "type": "message", "role": "assistant", "model": config.AI_MODEL, "stop_reason": "tool_use", "stop_sequence": None,
         "usage": {"input_tokens": 1, "output_tokens": 1},
         "content": [{"type": "tool_use", "id": "tu1", "name": "get_drop", "input": {}}]},
        {"id": "m2", "type": "message", "role": "assistant", "model": config.AI_MODEL, "stop_reason": "end_turn", "stop_sequence": None,
         "usage": {"input_tokens": 1, "output_tokens": 1}, "content": [{"type": "text", "text": "У партії одна модель."}]},
    ]

    def handler(request):
        sent.append({"url": str(request.url), "headers": dict(request.headers), "body": _json.loads(request.content)})
        return httpx2.Response(200, json=replies[len(sent) - 1])

    ai_admin.CLIENT_FACTORY = lambda: anthropic.Anthropic(api_key="test-key", max_retries=0,
                                                          http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler)))
    r = telegram.handle_update(pm("Що в актуальній партії?"))
    assert r["answer"] == "У партії одна модель."
    body = sent[0]["body"]
    assert sent[0]["url"].endswith("/v1/messages?beta=true") or "/v1/messages" in sent[0]["url"]
    assert body["model"] == config.AI_MODEL and body["output_config"] == {"effort": config.AI_EFFORT} and body["fallbacks"] == "default"
    assert "server-side-fallback-2026-07-01" in sent[0]["headers"].get("anthropic-beta", "")
    assert {t["name"] for t in body["tools"]} == set(ai_admin.TOOLS)
    tool_result = sent[1]["body"]["messages"][-1]["content"][0]
    assert tool_result["type"] == "tool_result" and tool_result["tool_use_id"] == "tu1" and "Телеграм-партія" in tool_result["content"]

def test_product_commands_without_ai(admin):
    path = "/api/v1/products"
    add = telegram.handle_update(pm("/product_add Каталожний тест | 25,50"))
    action = int(add["messages"][0]["buttons"][0][0][1].split(":")[1])
    result = press(action)
    sku = re.search(r"PO-\d{6,}", result).group()
    assert admin.get(path, params={"q": sku}).json()["total"] == 0

    found = telegram.handle_update(pm(f"/products {sku.lower()}"))
    assert sku in found["answer"] and "Каталожний тест" in found["answer"]
    for field, value in (("назва", "Оновлений товар"), ("публікація", "так")):
        edit = telegram.handle_update(pm(f"/product_edit {sku} {field} {value}"))
        action = int(edit["messages"][0]["buttons"][0][0][1].split(":")[1])
        assert press(action).startswith("✅")
    items = admin.get(path, params={"q": sku}).json()["items"]
    assert [(p["sku"], p["title"], p["price_kop"]) for p in items] == [(sku, "Оновлений товар", 2550)]

def test_deleted_product_keeps_stock_history_and_disappears(admin):
    path = f"{A}/products"
    response = admin.post(path, json={"title": "Product to delete", "is_active": True}, headers=H)
    response.raise_for_status()
    pid = response.json()["id"]
    admin.post(f"{path}/{pid}/stock", json={"delta": 2, "reason": "RECEIPT"}, headers=H).raise_for_status()
    sku = admin.get(f"{path}/{pid}").json()["sku"]
    with TestClient(app) as guest:
        assert guest.delete(f"{path}/{pid}", headers=H).status_code == 403

    admin.delete(f"{path}/{pid}", headers=H).raise_for_status()
    assert admin.get(f"/api/v1/products/{pid}").status_code == 404
    assert admin.get(f"/api/v1/products?q={sku}").json()["total"] == 0
    assert all(product["id"] != pid for product in admin.get(path).json())
    assert sku not in telegram.handle_update(pm(f"/products {sku}"))["answer"]
    assert admin.patch(f"{path}/{pid}", json={"is_active": True}, headers=H).is_error
    assert db.q1("SELECT deleted_at, stock FROM products WHERE id=?", (pid,))["stock"] == 2
    assert db.q1("SELECT 1 FROM stock_movements WHERE product_id=?", (pid,))

def test_manual_product_form_saves_complete_card(admin):
    import json

    path = f"{A}/products/manual"
    payload = {"title": "Hand-entered product", "category_slug": "other", "description": "Entered by an administrator",
               "stock_qty": 12, "price_uah": "150,50", "consignment_uah": "135",
               "wholesale": [{"min_qty": 10, "unit_uah": "120"}], "is_active": True}
    photo = {"files": ("product.png", _png(), "image/png")}
    invalid = {**payload, "title": "Invalid manual product", "wholesale": [{"min_qty": 1, "unit_uah": "120"}]}
    assert admin.post(path, data={"payload": json.dumps(invalid)}, files=photo, headers=H).status_code == 400
    assert admin.get("/api/v1/products", params={"q": invalid["title"]}).json()["total"] == 0

    response = admin.post(path, data={"payload": json.dumps(payload)}, files=photo, headers=H)
    response.raise_for_status()
    pid = response.json()["id"]
    card = admin.get(f"{A}/products/{pid}").json()
    assert card["description"] == payload["description"]
    assert card["sku"] == f"PO-{pid:06d}"
    assert (card["price_kop"], card["consignment_price_kop"], card["stock"]) == (15050, 13500, 12)
    assert card["wholesale"] == [{"min_qty": 10, "unit_price_kop": 12000}]
    assert card["movements"][0]["reason"] == "RECEIPT"
    assert admin.get(card["images"][0]).content == _png()
    assert admin.get(f"/api/v1/products/{pid}").status_code == 200

    draft = admin.post(path, data={"payload": json.dumps({"title": "Manual draft"})}, headers=H)
    draft.raise_for_status()
    assert admin.get(f"/api/v1/products/{draft.json()['id']}").status_code == 404

def test_openrouter_prepares_product_for_confirmation(admin, monkeypatch):
    import io
    import json

    monkeypatch.setattr(config, "OPENROUTER_API_KEY", "test-key")
    calls = []

    def respond(request, timeout):
        assert request.full_url == "https://openrouter.ai/api/v1/messages"
        payload = json.loads(request.data)
        assert payload["model"] == "openrouter/free" and payload["tools"]
        calls.append(payload)
        result = use("create_product", {"title": "OpenRouter draft", "retail_price_uah": 150}) if len(calls) == 1 else say("Чернетка чекає підтвердження.")
        return io.BytesIO(json.dumps({"type": "message", **result}).encode())

    monkeypatch.setattr(ai_admin.urllib.request, "urlopen", respond)
    out = ai_admin.handle_message(pm("Створи тестову чернетку за 150 грн")["message"])
    assert calls[-1]["messages"][-1]["content"][0]["type"] == "tool_result"
    assert not db.q1("SELECT id FROM products WHERE title=?", ("OpenRouter draft",))
    action = int(out[1]["buttons"][0][0][1].split(":")[1])
    assert press(action).startswith("✅")
    assert db.q1("SELECT price_kop, is_active FROM products WHERE title=?", ("OpenRouter draft",))["is_active"] == 0

def menu_callback(data, uid=OWNER):
    return telegram.handle_update({"update_id": next(_ids), "callback_query": {"id": "menu", "data": data,
        "from": {"id": uid}, "message": {"chat": {"id": uid, "type": "private"}}}})


def test_telegram_menu_photo_and_category(admin):
    result = admin.post(f"{A}/products", json={"title": "Menu photo product", "category_slug": "other"}, headers=H)
    result.raise_for_status()
    pid = result.json()["id"]
    sku = f"PO-{pid:06d}"
    menu = telegram.handle_update(pm("/menu"))["messages"][0]["buttons"]
    assert any(data == "tm:categories:0" for row in menu for _, data in row)
    category = db.q1("SELECT rowid FROM categories WHERE slug='other'")["rowid"]
    callback = f"tm:category:{category}:0"
    assert sku in menu_callback(callback)["answer"]
    assert menu_callback(callback, OWNER + 1)["messages"] == []

    msg = pm(caption=f"/product_photo {sku}", photo=[{"file_id": "png", "width": 100}])["message"]
    out = ai_admin.handle_message(msg, download=lambda _: ("photo.png", _png()), album_wait=0)
    assert not admin.get(f"{A}/products/{pid}").json()["images"]
    action = int(out[0]["buttons"][0][0][1].split(":")[1])
    assert press(action).startswith("✅")
    image, = admin.get(f"{A}/products/{pid}").json()["images"]
    assert admin.get(image).content == _png()


def test_telegram_menu_drop_color_requires_confirmation(admin):
    model = admin.get(f"{A}/models").json()["items"][0]
    drop = admin.post(f"{A}/drops", json={"title": "Telegram color menu"}, headers=H).json()
    item = admin.post(f"{A}/drops/{drop['id']}/items", json={"model_id": model["id"], "colors_from": "none"}, headers=H).json()
    color = next(c for c in admin.get(f"{A}/color-library").json()["colors"] if c["material_code"] == "PLA")
    data = f"tm:pick:{drop['number']}:{model['id']}:{color['id']}"
    choices = menu_callback(f"tm:colors:{drop['number']}:{model['id']}:0")["messages"][0]["buttons"]
    assert any(value == data for row in choices for _, value in row)
    preview = menu_callback(data)["messages"][0]
    assert not drops.item_plan(item["id"])
    action = int(preview["buttons"][0][0][1].split(":")[1])
    assert press(action).startswith("✅")
    assert drops.item_plan(item["id"])[0]["color_id"] == color["id"]

def test_voice_prepares_product_removal(admin, monkeypatch):
    import io
    import json

    product = admin.post(f"{A}/products", json={"title": "Voice draft"}, headers=H).json()
    pid = product["id"]
    monkeypatch.setattr(config, "OPENROUTER_API_KEY", "fake")
    monkeypatch.setattr(config, "OPENROUTER_TRANSCRIPTION_MODEL", "openai/whisper-large-v3")
    transcript = f"Видали з каталогу PO-{pid:06d}"
    voice = {"file_id": "voice-file", "duration": 3, "file_size": 10}
    with_llm([use("delete_product", {"product_id": pid}), say("Перевірте підтвердження.")])

    def response(request, timeout):
        assert request.full_url == "https://openrouter.ai/api/v1/audio/transcriptions"
        payload = json.loads(request.data)
        assert payload["language"] == "uk" and payload["input_audio"]["format"] == "ogg"
        return io.BytesIO(json.dumps({"text": transcript}, ensure_ascii=False).encode())

    monkeypatch.setattr(ai_admin.urllib.request, "urlopen", response)
    messages = ai_admin.handle_message(pm(voice=voice)["message"], download_voice=lambda _: b"OggS test")
    assert transcript in messages[0]["text"]
    assert not db.q1("SELECT deleted_at FROM products WHERE id=?", (pid,))["deleted_at"]
    action = int(messages[-1]["buttons"][0][0][1].split(":")[1])
    assert press(action).startswith("✅")
    assert db.q1("SELECT deleted_at FROM products WHERE id=?", (pid,))["deleted_at"]

def test_openai_key_enables_voice_transcription(admin, monkeypatch):
    import io

    monkeypatch.setattr(config, "OPENAI_API_KEY", "fake-openai")
    with_llm([say("Знайдено.")])

    def respond(request, timeout):
        assert request.full_url == "https://api.openai.com/v1/audio/transcriptions"
        assert request.get_header("Authorization") == "Bearer fake-openai"
        assert request.get_header("Content-type").startswith("multipart/form-data; boundary=")
        assert b"gpt-transcribe" in request.data and b"filename=\"voice.ogg\"" in request.data
        assert b"OggS example" in request.data
        return io.BytesIO(b'{"text": "test voice"}')

    monkeypatch.setattr(ai_admin.urllib.request, "urlopen", respond)
    voice = {"file_id": "voice", "duration": 2}
    messages = ai_admin.handle_message(pm(voice=voice)["message"], download_voice=lambda _: b"OggS example")
    assert "test voice" in messages[0]["text"]
    assert messages[1]["text"] == "Знайдено."

def test_product_search_by_approximate_name_and_color(admin):
    ids = []
    for title, description in (
        ("Брелок «Собачка»", "Сірий відтінок"),
        ("Брелок «Собачка»", "Білий відтінок"),
    ):
        response = admin.post(f"{A}/products", json={"title": title, "description": description}, headers=H)
        response.raise_for_status()
        ids.append(response.json()["id"])

    hits = ai_admin.run_read({}, "find_products", {"query": "сірого брелока собачку"})["products"]
    assert hits[0]["product_id"] == ids[0]
    assert hits[0]["matched_words"] == hits[0]["query_words"] == 3
    alternate = next(p for p in hits if p["product_id"] == ids[1])
    assert alternate["matched_words"] == 2

def test_telegram_start_shows_owner_keyboard(admin, monkeypatch):
    sent = []
    monkeypatch.setattr(config, "telegram_bot_ready", lambda: True)
    monkeypatch.setattr(telegram, "_call", lambda method, payload: sent.append((method, payload)))

    telegram.handle_update(pm("/start"))
    method, payload = sent[-1]
    assert method == "sendMessage"
    markup = payload["reply_markup"]
    assert markup["is_persistent"] and markup["resize_keyboard"]
    assert [[item["text"] for item in row] for row in markup["keyboard"]] == [
        ["🏬 Магазини"], ["📥 Надходження", "📤 Витрата"]
    ]
    result = telegram.handle_update(pm("📤 Витрата"))
    assert "Оберіть магазин" in result["answer"]
    assert "inline_keyboard" in sent[-1][1]["reply_markup"]

    telegram.handle_update(pm("/start", uid=OWNER + 1))
    assert "reply_markup" not in sent[-1][1]

def test_shop_sale_by_voice_matches_only_selected_store(admin, monkeypatch):
    from app import partner_shops

    seller = OWNER + 44
    stores = {s["name"]: s["id"] for s in admin.get(f"{A}/partner-shops").json()}
    galaxy, trend = stores["Галактика"], stores["Тренд"]
    for store in (galaxy, trend):
        admin.post(f"{A}/partner-shops/{store}/members", json={"telegram_user_id": seller}, headers=H).raise_for_status()
    pid = admin.post(f"{A}/products", json={"title": "Брелок Собачка"}, headers=H).json()["id"]
    for store, variant, qty in ((galaxy, "сірий", 3), (galaxy, "білий", 4), (trend, "сірий", 7)):
        admin.post(f"{A}/partner-shops/{store}/movements", json={"product_id": pid, "variant": variant, "delta": qty},
                   headers=H).raise_for_status()

    welcome = telegram.handle_update(pm("/start", uid=seller))
    assert welcome["messages"][0]["keyboard"] == partner_shops.PARTNER_BUTTONS
    store_buttons = telegram.handle_update(pm("🏬 Магазини", uid=seller))["messages"][0]["buttons"]
    assert {row[0][0] for row in store_buttons} == {"Галактика", "Тренд"}
    store_menu = menu_callback(f"ps:menu:{galaxy}", seller)["messages"][0]
    assert store_menu["buttons"] == [[("📥 Надходження", f"ps:shop:in:{galaxy}"),
                                      ("📤 Витрата", f"ps:shop:out:{galaxy}")]]
    assert "Немає доступу" in menu_callback(f"ps:menu:{stores['Приколи']}", seller)["answer"]
    options = telegram.handle_update(pm("📤 Витрата", uid=seller))["messages"][0]["buttons"]
    assert {row[0][0] for row in options} == {"Галактика", "Тренд"}
    assert "Немає доступу" in menu_callback(f"ps:shop:out:{stores['Приколи']}", seller)["answer"]
    assert "Галактика" in menu_callback(f"ps:shop:out:{galaxy}", seller)["answer"]

    monkeypatch.setattr(config, "OPENAI_API_KEY", "fake")
    monkeypatch.setattr(config, "telegram_bot_ready", lambda: True)
    monkeypatch.setattr(telegram, "_call", lambda *a, **kw: {})
    monkeypatch.setattr(telegram, "_download_voice", lambda f: b"OggS")
    monkeypatch.setattr(ai_admin, "_transcribe_voice", lambda voice: "сера собака продана")
    sale = pm(uid=seller, voice={"file_id": "voice", "duration": 3}, message_id=101)
    choices = telegram.handle_update(sale)["messages"][0]["buttons"]
    assert len(choices) == 1 and "сірий" in choices[0][0][0]
    assert {p["variant"]: p["quantity"] for p in partner_shops.detail(galaxy)["products"]} == {"сірий": 3, "білий": 4}
    assert "-1" in menu_callback(choices[0][0][1], seller)["answer"]
    assert telegram.handle_update(sale)["answer"] == "duplicate"
    assert {p["variant"]: p["quantity"] for p in partner_shops.detail(galaxy)["products"]} == {"сірий": 2, "білий": 4}
    assert partner_shops.detail(trend)["products"][0]["quantity"] == 7

    ambiguous = telegram.handle_update(pm("собачка продана", uid=seller, message_id=102))
    assert len(ambiguous["messages"][0]["buttons"]) == 2
    assert {p["variant"]: p["quantity"] for p in partner_shops.detail(galaxy)["products"]} == {"сірий": 2, "білий": 4}

def test_shop_web_dictation_uses_selected_direction(admin, monkeypatch):
    shop_id = admin.get(f"{A}/partner-shops").json()[0]["id"]
    product_id = admin.post(f"{A}/products", json={"title": "Іграшка Жирафа"}, headers=H).json()["id"]
    base = f"{A}/partner-shops/{shop_id}"
    admin.post(base + "/movements", json={"product_id": product_id, "variant": "жовта", "delta": 2}, headers=H).raise_for_status()

    monkeypatch.setattr(config, "OPENAI_API_KEY", "fake")
    def transcribe(recording, *, browser_recording=False):
        assert browser_recording and recording == b"web-recording"
        return "Жовта жирафа продана 3 шт."
    monkeypatch.setattr(ai_admin, "_transcribe_voice", transcribe)
    incoming = admin.post(base + "/dictate/in", files={"audio": ("voice.webm", b"web-recording", "audio/webm")}, headers=H)
    incoming.raise_for_status()
    assert incoming.json()["delta"] == 3 and incoming.json()["result"]["quantity"] == 5

    outgoing = admin.post(base + "/dictate/out", data={"text": "Жовта жирафа отримала 1 шт."}, headers=H)
    outgoing.raise_for_status()
    plan = outgoing.json()
    assert plan["delta"] == -1 and len(plan["candidates"]) == 1
    row = next(p for p in admin.get(base).json()["products"] if p["product_id"] == product_id)
    assert row["quantity"] == 5
    selected = admin.post(base + "/movements", json={"stock_id": plan["candidates"][0]["id"], "delta": plan["delta"]}, headers=H)
    selected.raise_for_status()
    row = next(p for p in admin.get(base).json()["products"] if p["product_id"] == product_id)
    assert (row["received"], row["spent"], row["quantity"]) == (5, 1, 4)
