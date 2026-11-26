"""End-to-end acceptance scenario (§30) through the HTTP API."""
import time

import pytest
from fastapi.testclient import TestClient

from app import config, db, telegram
from app.main import app

H = {"X-Hub-Client": "1"}


@pytest.fixture(scope="module")
def clients():
    with TestClient(app) as customer, TestClient(app) as admin, TestClient(app) as supplier, TestClient(app) as other:
        admin.post("/api/v1/auth/login", json={"email": config.ADMIN_EMAIL, "password": config.ADMIN_PASSWORD}, headers=H).raise_for_status()
        supplier.post("/api/v1/auth/login", json={"email": config.SUPPLIER_EMAIL, "password": config.SUPPLIER_PASSWORD}, headers=H).raise_for_status()
        customer.get("/api/v1/me")
        other.get("/api/v1/me")
        yield customer, admin, supplier, other


def _model(c, ext):
    return next(m for m in c.get("/api/v1/models?provider=own").json()["items"] if m["external_id"] == ext)


def test_csrf_header_required(clients):
    customer, *_ = clients
    assert customer.post("/api/v1/favorites", json={}).status_code == 403


def test_acceptance_flow(clients):
    customer, admin, supplier, other = clients

    # 18. no external API → site works; LINK_IMPORT detects provider locally
    assert customer.get("/api/v1/models/search?q=дракон").status_code == 200
    d = customer.post("/api/v1/models/detect", json={"url": "https://makerworld.com/en/models/1234567-flexi-dragon"}, headers=H).json()
    assert d["provider_id"] == "makerworld" and d["external_id"] == "1234567" and d["live_metadata"] is False
    assert customer.post("/api/v1/models/detect", json={"url": "file:///etc/passwd"}, headers=H).status_code == 400

    # customer imports a link with an image of unknown permission → stays private, image hidden
    imp = customer.post("/api/v1/models/import", json={"url": "https://www.printables.com/model/99999-cable-clip", "title": "Кліпса",
                                                      "image_url": "https://example.com/a.jpg", "categories": ["home"]}, headers=H).json()
    m_ext = imp["model"]
    assert m_ext["is_published"] == 0 and m_ext["images"] == [] and m_ext["images_hidden"] == 1      # 1. only permitted photos
    assert m_ext["source_url"] == "https://www.printables.com/model/99999"                         # 2. link to original
    assert other.get(f"/api/v1/models/{m_ext['id']}").status_code == 404                           # private to importer

    burger = _model(customer, "burger-sorter")
    dragon = _model(customer, "flexi-dragon")
    assert burger["images"]                                                                         # 1. allowed photos shown

    # 3. favourites (product + model in one list)
    product = customer.get("/api/v1/products").json()["items"][0]
    assert customer.post("/api/v1/favorites", json={"item_type": "EXTERNAL_MODEL", "model_id": burger["id"]}, headers=H).json()["favorite"]
    customer.post("/api/v1/favorites", json={"item_type": "READY_PRODUCT", "product_id": product["id"]}, headers=H)
    assert len(customer.get("/api/v1/favorites").json()) == 2

    # collections → whole collection to cart
    col = customer.post("/api/v1/collections", json={"name": "Для дітей"}, headers=H).json()
    customer.post(f"/api/v1/collections/{col['id']}/items", json={"item_type": "READY_PRODUCT", "product_id": product["id"], "qty": 2}, headers=H)
    assert customer.post(f"/api/v1/collections/{col['id']}/to-cart", headers=H).json()["added"] == 1

    # 4-7. qty + options + calculate
    e = customer.post("/api/v1/estimates", json={"item_type": "EXTERNAL_MODEL", "model_id": burger["id"], "qty": 3,
                                                 "options": {"material": "PLA", "quality": "STANDARD"}}, headers=H).json()
    assert e["accuracy"] == "SLICED_ESTIMATE" and e["unit_price_kop"] > 0 and e["total_price_kop"] == e["unit_price_kop"] * 3
    assert "cost_kop" not in e and all(l["code"] != "markup" for l in e["lines"])      # internal margin hidden from customer
    customer.post("/api/v1/cart/items", json={"item_type": "EXTERNAL_MODEL", "model_id": burger["id"], "qty": 3,
                                              "options": {"material": "PLA", "color": "як на фото"}}, headers=H)

    # 8. insufficient data → manual quote, no invented price
    e2 = customer.post("/api/v1/estimates", json={"item_type": "EXTERNAL_MODEL", "model_id": dragon["id"], "qty": 2}, headers=H).json()
    assert e2["mode"] == "MANUAL_QUOTE" and e2["unit_price_kop"] is None
    customer.post("/api/v1/cart/items", json={"item_type": "EXTERNAL_MODEL", "model_id": dragon["id"], "qty": 2}, headers=H)

    # customer upload (private) in the same request
    stl = b"solid t\nfacet normal 0 0 1\nouter loop\nvertex 0 0 0\nvertex 1 0 0\nvertex 0 1 0\nendloop\nendfacet\nendsolid t\n"
    up = customer.post("/api/v1/models/upload", files=[("files", ("part.stl", stl, "model/stl"))], data={"rights_declared": "true"}, headers=H).json()["uploads"][0]
    assert customer.post("/api/v1/models/upload", files=[("files", ("x.exe", b"MZ", "application/octet-stream"))], headers=H).status_code == 400
    assert customer.post("/api/v1/models/upload", files=[("files", ("fake.stl", b"hello world", "model/stl"))], headers=H).status_code == 400
    assert other.get(f"/api/v1/uploads/{up['id']}/download").status_code == 404
    customer.post("/api/v1/cart/items", json={"item_type": "CUSTOMER_UPLOADED_MODEL", "upload_ids": [up["id"]], "qty": 1, "title": "Кронштейн"}, headers=H)

    cart = customer.get("/api/v1/cart").json()
    assert cart["unpriced_count"] == 2 and cart["known_total_kop"] > 0

    # 11-12. one mixed request saved with financial snapshot; unknown ≠ 0
    r = customer.post("/api/v1/print-requests", json={"contact_name": "Олена", "contact_phone": "+380000000000",
                                                     "cooperation_type": "WHOLESALE", "purpose": "RESALE"}, headers=H).json()
    types = {i["item_type"] for i in r["items"]}
    assert types == {"READY_PRODUCT", "EXTERNAL_MODEL", "CUSTOMER_UPLOADED_MODEL"}
    assert r["unpriced_count"] == 2 and r["snapshot"]["items"][1]["unit_kop"] is not None
    assert all(i["preliminary_unit_kop"] is None for i in r["items"] if i["accuracy"] == "UNKNOWN")
    rid = r["id"]
    assert customer.get("/api/v1/cart").json()["items"] == []

    # 13. Telegram: without config the message is stored as NOT_CONFIGURED (site keeps working)
    for _ in range(50):
        if db.q1("SELECT 1 FROM notifications WHERE channel='telegram' AND request_id=?", (rid,)):
            break
        time.sleep(0.05)
    assert db.q1("SELECT status FROM notifications WHERE channel='telegram' AND request_id=?", (rid,))["status"] == "NOT_CONFIGURED"
    msg = telegram.build_message(__import__("app.requests_service", fromlist=["x"]).get_request(rid))
    assert "потребує прорахунку" in msg and "Позицій без ціни" in msg

    # Telegram buttons: unknown user refused; owner allowed
    assert "немає прав" in telegram.handle_update({"callback_query": {"id": "1", "from": {"id": 42}, "data": f"qr:{rid}:ACCEPTED"}})["answer"]
    config.TELEGRAM_OWNER_IDS.add(777)  # whitelisted but not linked to an account → still nobody
    assert "немає прав" in telegram.handle_update({"callback_query": {"id": "3", "from": {"id": 777}, "data": f"qr:{rid}:ACCEPTED"}})["answer"]
    db.ex("UPDATE users SET telegram_user_id=777 WHERE email=?", (config.ADMIN_EMAIL,))
    assert "✅" in telegram.handle_update({"callback_query": {"id": "2", "from": {"id": 777}, "data": f"qr:{rid}:ACCEPTED"}})["answer"]

    # 14. supplier: assigned request only, no retail prices / customer identity
    assert supplier.get(f"/api/v1/supplier/requests/{rid}").status_code == 404
    sup_id = db.q1("SELECT id FROM users WHERE role='supplier'")["id"]
    admin.post(f"/api/v1/admin/requests/{rid}/assign", json={"supplier_id": sup_id}, headers=H).raise_for_status()
    sv = supplier.get(f"/api/v1/supplier/requests/{rid}").json()
    assert "contact_phone" not in sv and all("preliminary_unit_kop" not in i for i in sv["items"])
    dragon_item = next(i for i in sv["items"] if i["model_id"] == dragon["id"])
    supplier.post("/api/v1/supplier/quotes", json={"request_id": rid, "item_id": dragon_item["id"], "unit_cost_uah": "120", "lead_days": 3}, headers=H).raise_for_status()
    assert supplier.get(f"/api/v1/supplier/requests/{rid}").json()["items"][[i["id"] for i in sv["items"]].index(dragon_item["id"])]["supplier_cost_kop"] == 12000
    # supplier upload access only via assigned request
    assert supplier.get(f"/api/v1/uploads/{up['id']}/download").status_code == 200

    # confirming without prices for unpriced items must fail
    assert admin.post("/api/v1/admin/confirm-quote", json={"request_id": rid}, headers=H).status_code == 400

    # 9-10. admin changes tariffs → new estimates differ, old estimate flagged stale
    est_before = customer.post("/api/v1/estimates", json={"item_type": "EXTERNAL_MODEL", "model_id": burger["id"], "qty": 1}, headers=H).json()
    admin.post("/api/v1/admin/materials", json={"code": "PLA", "purchase_price_per_kg_uah": "1300"}, headers=H).raise_for_status()
    est_after = customer.post("/api/v1/estimates", json={"item_type": "EXTERNAL_MODEL", "model_id": burger["id"], "qty": 1}, headers=H).json()
    assert est_after["unit_price_kop"] > est_before["unit_price_kop"]
    assert customer.get(f"/api/v1/estimates/{est_before['estimate_id']}").json()["is_stale"] is True
    # admin sets a fixed price for the dragon → client sees it
    admin.post("/api/v1/admin/model-prices", json={"model_ids": [dragon["id"]], "retail_uah": "250",
                                                   "wholesale": [{"min_qty": 20, "unit_uah": "180"}]}, headers=H).raise_for_status()
    e3 = customer.post("/api/v1/estimates", json={"item_type": "EXTERNAL_MODEL", "model_id": dragon["id"], "qty": 2}, headers=H).json()
    assert e3["mode"] == "FIXED_PRICE" and e3["unit_price_kop"] == 25000
    e4 = customer.post("/api/v1/estimates", json={"item_type": "EXTERNAL_MODEL", "model_id": dragon["id"], "qty": 25}, headers=H).json()
    assert e4["mode"] == "WHOLESALE_PRICE" and e4["unit_price_kop"] == 18000
    assert admin.post("/api/v1/admin/model-prices", json={"model_ids": [dragon["id"]], "retail_uah": "5"}, headers=H).status_code == 400

    # 15. owner confirms final prices (upload line priced manually) → offer
    full = admin.get(f"/api/v1/admin/requests/{rid}").json()
    prices = {str(i["id"]): "300" for i in full["items"] if i["preliminary_unit_kop"] is None}
    offered = admin.post("/api/v1/admin/confirm-quote", json={"request_id": rid, "prices_uah": prices}, headers=H).json()
    assert offered["status"] == "PRICED"
    mine = customer.get(f"/api/v1/print-requests/{rid}").json()
    assert all(i["confirmed_unit_kop"] is not None for i in mine["items"])
    assert "supplier_quotes" not in mine and all("supplier_cost_kop" not in i for i in mine["items"])

    # 16. accepted price is frozen against later tariff changes
    accepted = customer.post(f"/api/v1/print-requests/{rid}/accept", headers=H).json()
    assert accepted["status"] == "AGREED" and all(i["accuracy"] == "ACCEPTED_QUOTE" for i in accepted["items"])
    frozen = [i["confirmed_total_kop"] for i in accepted["items"]]
    admin.post("/api/v1/admin/materials", json={"code": "PLA", "purchase_price_per_kg_uah": "2000"}, headers=H).raise_for_status()
    admin.post("/api/v1/admin/model-prices", json={"model_ids": [dragon["id"]], "retail_uah": "999"}, headers=H).raise_for_status()
    assert [i["confirmed_total_kop"] for i in customer.get(f"/api/v1/print-requests/{rid}").json()["items"]] == frozen

    # 17. production for resale blocked until commercial licenses verified
    resp = admin.post(f"/api/v1/admin/requests/{rid}/status", json={"status": "IN_PRODUCTION"}, headers=H)
    assert resp.status_code == 400 and "ліцензі" in resp.json()["detail"]
    assert admin.post(f"/api/v1/admin/licenses/{burger['id']}", json={"status": "VERIFIED_COMMERCIAL", "sale_right": "ALLOWED"}, headers=H).status_code == 400
    for mid in (burger["id"], dragon["id"]):
        admin.post(f"/api/v1/admin/licenses/{mid}", json={"status": "VERIFIED_COMMERCIAL", "print_right": "ALLOWED", "sale_right": "ALLOWED",
                                                          "image_right": "ALLOWED", "proof": "Комерційна підписка автора"}, headers=H).raise_for_status()
    up_item = next(i for i in full["items"] if i["item_type"] == "CUSTOMER_UPLOADED_MODEL")
    assert admin.post(f"/api/v1/admin/requests/{rid}/status", json={"status": "IN_PRODUCTION"}, headers=H).status_code == 400
    admin.post(f"/api/v1/admin/requests/{rid}/items/{up_item['id']}/rights", json={"verified": True}, headers=H).raise_for_status()
    assert admin.post(f"/api/v1/admin/requests/{rid}/status", json={"status": "IN_PRODUCTION"}, headers=H).json()["status"] == "IN_PRODUCTION"
    assert supplier.post(f"/api/v1/supplier/requests/{rid}/status", json={"status": "READY"}, headers=H).json()["status"] == "READY"

    # customers cannot reach admin API; audit recorded
    assert customer.get("/api/v1/admin/pricing").status_code == 403
    assert db.q1("SELECT COUNT(*) c FROM audit_log WHERE action='request.confirm_quote'")["c"] == 1


def test_pricing_versioning_and_slicing(clients):
    _, admin, *_ = clients
    cur = admin.get("/api/v1/admin/pricing").json()["current"]
    s = cur["settings"]
    s["strategy"] = "MARGIN"
    v = admin.patch("/api/v1/admin/pricing", json={"settings": s, "note": "test"}, headers=H).json()
    assert v["version"] == cur["version"] + 1
    s["margin_rate"] = "1.2"
    assert admin.patch("/api/v1/admin/pricing", json={"settings": s}, headers=H).status_code == 400

    flexi = next(m for m in admin.get("/api/v1/models?provider=own").json()["items"] if m["external_id"] == "flexi-dog")
    job = admin.post("/api/v1/admin/slicing-jobs", json={"slicer": "bambu_studio", "model_id": flexi["id"]}, headers=H).json()
    assert job["status"] == "UNAVAILABLE"          # CLI not verified → never pretends to slice
    admin.post(f"/api/v1/admin/slicing-jobs/{job['id']}/result", json={"weight_g": "42.5", "print_time_hours": "2.5", "plates": 1}, headers=H).raise_for_status()
    e = admin.post("/api/v1/estimates", json={"item_type": "EXTERNAL_MODEL", "model_id": flexi["id"], "qty": 1}, headers=H).json()
    assert e["accuracy"] == "SLICED_ESTIMATE" and "cost_kop" in e
