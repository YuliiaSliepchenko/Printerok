"""Materials, colour library and model palettes (TASK 7 / acceptance checks 32–38)."""
import json

import pytest
from fastapi.testclient import TestClient

from app import config, db
from app.main import app

H = {"X-Hub-Client": "1"}
A = "/api/v1/admin"


@pytest.fixture(scope="module")
def admin():
    with TestClient(app) as c:
        c.post("/api/v1/auth/login", json={"email": config.ADMIN_EMAIL, "password": config.ADMIN_PASSWORD}, headers=H).raise_for_status()
        yield c


@pytest.fixture(scope="module")
def customer():
    with TestClient(app) as c:
        c.get("/api/v1/me")
        yield c


def _model(c, ext):
    return next(m for m in c.get("/api/v1/models?provider=own").json()["items"] if m["external_id"] == ext)


def _receipt(admin, **kw):
    body = {"material_code": "PLA", "manufacturer": "Bambu Lab", "color_name": "Зелений", "hex": "#2e9e44", "spool_count": 2,
            "net_weight_g": "1000", "price_per_spool_uah": "650", **kw}
    r = admin.post(f"{A}/material-receipts", json=body, headers=H)
    assert r.status_code == 200, r.text
    return r.json()


def _est(c, mid, opts, qty=1, coop="RETAIL"):
    return c.post("/api/v1/estimates", json={"item_type": "EXTERNAL_MODEL", "model_id": mid, "qty": qty, "options": opts,
                                             "cooperation_type": coop}, headers=H)


def test_admin_only(customer):
    assert customer.post(f"{A}/colors", json={"name": "x", "material_code": "PLA"}, headers=H).status_code == 403
    assert customer.post(f"{A}/material-receipts", json={"spool_count": 1}, headers=H).status_code == 403
    assert customer.put(f"{A}/models/1/palette", json={"entries": []}, headers=H).status_code == 403


def test_receipt_fills_library_but_not_palettes(admin, customer):
    r = _receipt(admin)                                                     # 32/33/34
    assert r["created_color"] and r["color"]["name"] == "Зелений" and len(r["spool_ids"]) == 2 and r["missing"] == []
    lib = admin.get(f"{A}/color-library").json()["colors"]
    green = next(c for c in lib if c["id"] == r["color"]["id"])
    assert green["available"] and green["stock"] == {"spools": 2, "unknown_weight_spools": 0, "remaining_g": 2000.0}
    # the same colour again → no duplicate, stock grows
    r2 = _receipt(admin, color_name="зелений", spool_count=1)
    assert not r2["created_color"] and r2["color"]["id"] == r["color"]["id"]
    # 35: not auto-activated for any model
    burger = _model(customer, "burger-sorter")
    assert db.q1("SELECT COUNT(*) c FROM model_colors WHERE color_id=?", (r["color"]["id"],))["c"] == 0
    assert customer.get(f"/api/v1/models/{burger['id']}/colors").json() == {"has_palette": False, "colors": []}


def test_unknown_weight_and_price_are_not_invented(admin):
    r = _receipt(admin, color_name="Невідома вага", net_weight_g=None, price_per_spool_uah=None, spool_count=1)
    assert set(r["missing"]) == {"вага котушки", "ціна котушки"}
    s = db.q1("SELECT net_weight_g, remaining_g, purchase_price_kop FROM spools WHERE id=?", (r["spool_ids"][0],))
    assert s["net_weight_g"] is None and s["remaining_g"] is None and s["purchase_price_kop"] is None
    # consumption impossible until an inventory count sets the real weight
    assert admin.post(f"{A}/spools/{r['spool_ids'][0]}/move", json={"reason": "CONSUMPTION", "grams": "10"}, headers=H).status_code == 400
    assert admin.post(f"{A}/spools/{r['spool_ids'][0]}/move", json={"reason": "INVENTORY", "grams": "812"}, headers=H).json()["remaining_g"] == "812"


def test_unknown_material_type_rejected(admin):
    r = admin.post(f"{A}/material-receipts", json={"material_code": "NYLON-X", "color_name": "Сірий", "spool_count": 1}, headers=H)
    assert r.status_code == 400 and "Філамент" in r.json()["detail"]


def test_spool_movements(admin):
    sid = _receipt(admin, color_name="Рух котушки", spool_count=1)["spool_ids"][0]
    mv = lambda **b: admin.post(f"{A}/spools/{sid}/move", json=b, headers=H)  # noqa: E731
    assert mv(reason="CONSUMPTION", grams="250").json()["remaining_g"] == "750"
    assert mv(reason="CONSUMPTION", grams="900").status_code == 400            # can't go below zero
    assert mv(reason="WRITE_OFF", grams="750").json()["status"] == "WRITTEN_OFF"
    assert mv(reason="CONSUMPTION", grams="1").status_code == 400             # inactive spool


def test_palette_assignment_and_customer_order(admin, customer):
    burger = _model(customer, "burger-sorter")
    mid = burger["id"]
    green = _receipt(admin, color_name="Зелений-П", spool_count=1)["color"]
    pink = _receipt(admin, color_name="Рожевий", hex="#ff7eb6", spool_count=1)["color"]
    gold = _receipt(admin, color_name="Золотий Silk", hex="#d4af37", effect="SILK", spool_count=1)["color"]
    admin.patch(f"{A}/colors/{gold['id']}", json={"surcharge_uah": "30", "price_coef": "1.5"}, headers=H).raise_for_status()
    petg = _receipt(admin, material_code="PETG", color_name="Синій PETG", spool_count=1)["color"]
    blue_not_in_palette = _receipt(admin, color_name="Блакитний", spool_count=1)["color"]

    # compatibility check: PETG colour on a PLA model needs explicit confirmation
    r = admin.put(f"{A}/models/{mid}/palette", json={"entries": [{"color_id": petg["id"]}]}, headers=H)
    assert r.status_code == 400 and "несумісний" in r.json()["detail"]

    # 36: owner assigns exactly these colours to this model
    r = admin.put(f"{A}/models/{mid}/palette", json={"entries": [{"color_id": green["id"]}, {"color_id": pink["id"]},
                                                                 {"color_id": gold["id"], "modes": ["RETAIL"]}]}, headers=H)
    assert r.status_code == 200, r.text
    # 37: customer sees only allowed + available colours
    pal = customer.get(f"/api/v1/models/{mid}/colors").json()
    assert pal["has_palette"] and {c["name"] for c in pal["colors"]} == {"Зелений-П", "Рожевий", "Золотий Silk"}
    assert {c["name"] for c in customer.get(f"/api/v1/models/{mid}/colors?cooperation_type=WHOLESALE").json()["colors"]} == {"Зелений-П", "Рожевий"}

    # price per colour: +30 grn surcharge and ×1.5 material coefficient for gold
    base = _est(customer, mid, {"color_id": green["id"]}).json()
    g = _est(customer, mid, {"color_id": gold["id"]}).json()
    assert base["unit_price_kop"] and g["unit_price_kop"] > base["unit_price_kop"] + 3000 - 1
    assert any(l["code"] == "color_surcharge" and l["amount_kop"] == 3000 for l in g["lines"])
    assert g["options"]["color"] == "Золотий Silk" and g["options"]["material"] == "PLA"

    # direct API attempts with a forbidden colour are refused everywhere
    assert _est(customer, mid, {"color_id": blue_not_in_palette["id"]}).status_code == 400
    assert _est(customer, mid, {"color_id": gold["id"]}, coop="WHOLESALE").status_code == 400
    add = lambda opts, qty=1: customer.post("/api/v1/cart/items", json={"item_type": "EXTERNAL_MODEL", "model_id": mid, "qty": qty,  # noqa: E731
                                                                         "options": opts}, headers=H)
    assert add({"color_id": blue_not_in_palette["id"]}).status_code == 400
    assert add({"color": "фіолетовий"}).status_code == 400                    # free text not accepted for palette models
    assert add({}).status_code == 400
    # 38: quantity per colour = one line per colour
    assert add({"color_id": green["id"]}, 20).status_code == 200
    assert add({"color_id": pink["id"]}, 30).status_code == 200
    cart = customer.get("/api/v1/cart").json()
    lines = [i for i in cart["items"] if i.get("model_id") == mid]
    assert sorted((i["options"]["color"], i["qty"]) for i in lines) == [("Зелений-П", 20), ("Рожевий", 30)]
    assert all(i["palette"] for i in lines)
    # changing a line to a forbidden colour is refused
    assert customer.patch(f"/api/v1/cart/items/{lines[0]['id']}", json={"options": {"color_id": blue_not_in_palette["id"]}}, headers=H).status_code == 400
    r = customer.post("/api/v1/print-requests", json={"contact_name": "Олена", "contact_phone": "+380000000000"}, headers=H)
    assert r.status_code == 200, r.text
    items = db.q("SELECT options_json, qty FROM quote_request_items WHERE request_id=?", (r.json()["id"],))
    assert sorted((json.loads(i["options_json"])["color"], i["qty"]) for i in items) == [("Зелений-П", 20), ("Рожевий", 30)]

    # removing a colour from the model / deactivating it in the library hides it and blocks orders
    admin.put(f"{A}/models/{mid}/palette", json={"entries": [{"color_id": green["id"]}, {"color_id": gold["id"]}]}, headers=H).raise_for_status()
    assert _est(customer, mid, {"color_id": pink["id"]}).status_code == 400
    admin.patch(f"{A}/colors/{green['id']}", json={"is_active": False}, headers=H).raise_for_status()
    assert {c["name"] for c in customer.get(f"/api/v1/models/{mid}/colors").json()["colors"]} == {"Золотий Silk"}
    assert _est(customer, mid, {"color_id": green["id"]}).status_code == 400
    # a request with a now-forbidden colour can't be submitted
    customer.post("/api/v1/cart/items", json={"item_type": "EXTERNAL_MODEL", "model_id": mid, "qty": 1, "options": {"color_id": gold["id"]}},
                  headers=H).raise_for_status()
    admin.patch(f"{A}/colors/{gold['id']}", json={"is_active": False}, headers=H).raise_for_status()
    r = customer.post("/api/v1/print-requests", json={"contact_name": "Олена", "contact_phone": "+380000000000"}, headers=H)
    assert r.status_code == 400 and "недоступний" in r.json()["detail"]


def test_out_of_stock_colour_is_unavailable(admin, customer):
    mid = _model(customer, "pasta-maker")["id"]
    c = admin.post(f"{A}/colors", json={"name": "Білий без котушок", "material_code": "PLA", "hex": "#ffffff"}, headers=H).json()
    admin.put(f"{A}/models/{mid}/palette", json={"entries": [{"color_id": c["id"]}]}, headers=H).raise_for_status()
    assert customer.get(f"/api/v1/models/{mid}/colors").json()["colors"] == []        # no spools → not offered
    assert _est(customer, mid, {"color_id": c["id"]}).status_code == 400
    admin.patch(f"{A}/colors/{c['id']}", json={"allow_without_stock": True}, headers=H).raise_for_status()
    assert [x["name"] for x in customer.get(f"/api/v1/models/{mid}/colors").json()["colors"]] == ["Білий без котушок"]


def test_bulk_assign_and_copy(admin, customer):
    dragon = _model(customer, "flexi-dragon")["id"]
    dog = _model(customer, "flexi-dog")["id"]
    red = _receipt(admin, color_name="Червоний", hex="#d62828", spool_count=1)["color"]
    white = _receipt(admin, color_name="Білий", hex="#f5f5f5", spool_count=1)["color"]
    r = admin.post(f"{A}/palettes/assign", json={"model_ids": [dragon], "color_ids": [red["id"], white["id"]], "surcharge_uah": "10"}, headers=H)
    assert r.json()["assigned"] == 2
    assert admin.post(f"{A}/palettes/copy", json={"from_model_id": dragon, "to_model_ids": [dog]}, headers=H).status_code == 200
    pal = admin.get(f"{A}/models/{dog}/palette").json()["palette"]
    assert {(e["name"], e["effective_surcharge_kop"]) for e in pal if e["is_active"]} == {("Червоний", 1000), ("Білий", 1000)}
    # ready products and uploads can't carry a palette colour
    r = customer.post("/api/v1/cart/items", json={"item_type": "READY_PRODUCT", "product_id": 1, "qty": 1, "options": {"color_id": red["id"]}}, headers=H)
    assert r.status_code == 400


def test_validation(admin):
    bad = lambda **b: admin.post(f"{A}/colors", json={"name": "Т", "material_code": "PLA", **b}, headers=H).status_code  # noqa: E731
    assert bad(hex="red") == 400
    assert bad(effect="LASER") == 400
    assert bad(price_coef="0") == 400
    assert bad(gradient=["#000000", "nope"]) == 400
    assert bad(photo_url="javascript:alert(1)") == 400
    assert bad(name="Валідний", hex="#123456", gradient=["#000000", "#ffffff"], effect="GRADIENT") == 200
    assert bad(name="валідний", hex="#123456") == 400                                     # duplicate (case-insensitive)
