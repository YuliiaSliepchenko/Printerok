"""Admin access, CLI role management, catalog editing (TASK 3 / TASK 5 acceptance checks 23–31)."""
import io
import struct
import zlib

import pytest
from fastapi.testclient import TestClient

from app import config, db, manage
from app.main import app

H = {"X-Hub-Client": "1"}


def _png() -> bytes:
    raw = b"\x00\xff\x00\x00"
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


@pytest.fixture(scope="module")
def admin():
    with TestClient(app) as c:
        c.post("/api/v1/auth/login", json={"email": config.ADMIN_EMAIL, "password": config.ADMIN_PASSWORD}, headers=H).raise_for_status()
        yield c


def test_no_default_password_accounts(admin):
    from app.security import verify_password
    for u in db.q("SELECT password_hash FROM users WHERE role IN ('admin','supplier')"):
        assert not any(verify_password(p, u["password_hash"]) for p in config.KNOWN_DEFAULT_PASSWORDS)


def test_customer_has_no_admin_rights():
    with TestClient(app) as c:
        c.post("/api/v1/auth/register", json={"email": "buyer@test.local", "name": "Buyer", "password": "buyer-pass-123"}, headers=H).raise_for_status()
        assert c.get("/api/v1/me").json()["user"]["role"] == "customer"
        assert c.get("/api/v1/admin/dashboard").status_code == 403
        assert c.patch("/api/v1/admin/products/1", json={"price_uah": "1"}, headers=H).status_code == 403
        assert c.post("/api/v1/admin/categories", json={"name": "x"}, headers=H).status_code == 403


def test_cli_promote_existing_account_and_set_password(monkeypatch):
    with TestClient(app) as c:
        c.post("/api/v1/auth/register", json={"email": "owner2@test.local", "name": "Owner", "password": "owner-pass-123"}, headers=H).raise_for_status()
        manage.main(["promote", "--email", "OWNER2@test.local"])          # case-insensitive, same account — no duplicate
        assert db.q1("SELECT COUNT(*) c FROM users WHERE email='owner2@test.local' COLLATE NOCASE")["c"] == 1
        me = c.get("/api/v1/me").json()["user"]                            # existing session picks the role up at once
        assert me["role"] == "admin"
        assert c.get("/api/v1/admin/dashboard").status_code == 200
        monkeypatch.setattr("sys.stdin", io.StringIO("brand-new-pass-42\n"))
        manage.main(["set-password", "--email", "owner2@test.local", "--password-stdin"])
        assert c.get("/api/v1/admin/dashboard").status_code == 403         # sessions dropped after password change
    with TestClient(app) as c2:
        assert c2.post("/api/v1/auth/login", json={"email": "owner2@test.local", "password": "brand-new-pass-42"}, headers=H).status_code == 200
    monkeypatch.setattr("sys.stdin", io.StringIO("admin123\n"))
    with pytest.raises(SystemExit):
        manage.main(["set-password", "--email", "owner2@test.local", "--password-stdin"])
    manage.main(["demote", "--email", "owner2@test.local"])
    assert db.q1("SELECT role FROM users WHERE email='owner2@test.local'")["role"] == "customer"


def test_cli_create_admin_refuses_existing_email(monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO("another-pass-99\n"))
    with pytest.raises(SystemExit):
        manage.main(["create-admin", "--email", config.ADMIN_EMAIL, "--password-stdin"])
    monkeypatch.setattr("sys.stdin", io.StringIO("another-pass-99\n"))
    manage.main(["create-admin", "--email", "second-admin@test.local", "--password-stdin"])
    assert db.q1("SELECT role FROM users WHERE email='second-admin@test.local'")["role"] == "admin"


def test_product_editing_reaches_public_site(admin):
    pub = TestClient(app)
    pid = admin.post("/api/v1/admin/products", json={"title": "Тестовий дракон", "category_slug": "dragons", "is_active": False}, headers=H).json()["id"]
    assert pub.get(f"/api/v1/products/{pid}").status_code == 404                  # hidden until published
    r = admin.patch(f"/api/v1/admin/products/{pid}", json={"title": "Кришталевий дракон", "description": "Опис", "is_active": True,
                                                           "price_uah": "350", "consignment_uah": "260",
                                                           "wholesale": [{"min_qty": 10, "unit_uah": "230"}]}, headers=H)
    assert r.status_code == 200, r.text
    p = pub.get(f"/api/v1/products/{pid}").json()
    assert p["title"] == "Кришталевий дракон" and p["price_kop"] == 35000
    assert p["wholesale"] == [{"min_qty": 10, "unit_price_kop": 23000}]
    assert "consignment_price_kop" not in p                                         # internal price never public
    assert all("consignment_price_kop" not in x for x in pub.get("/api/v1/products?per_page=96").json()["items"])
    # the Pricing Engine uses the same prices immediately
    est = lambda coop, qty: pub.post("/api/v1/estimates", json={"item_type": "READY_PRODUCT", "product_id": pid, "qty": qty,  # noqa: E731
                                                                "cooperation_type": coop}, headers=H).json()
    assert est("RETAIL", 1)["unit_price_kop"] == 35000
    assert est("RETAIL", 10)["unit_price_kop"] == 23000
    assert est("CONSIGNMENT", 1)["unit_price_kop"] == 26000
    # clearing the retail price → "price on request"
    admin.patch(f"/api/v1/admin/products/{pid}", json={"price_uah": ""}, headers=H).raise_for_status()
    assert pub.get(f"/api/v1/products/{pid}").json()["price_kop"] is None
    # changes are persisted in the DB (survive restart)
    assert db.q1("SELECT title FROM products WHERE id=?", (pid,))["title"] == "Кришталевий дракон"


def test_product_photos_upload_and_order(admin):
    pid = admin.post("/api/v1/admin/products", json={"title": "Фото-тест", "category_slug": "toys"}, headers=H).json()["id"]
    r = admin.post(f"/api/v1/admin/products/{pid}/images", files=[("files", ("a.png", _png(), "image/png")), ("files", ("b.png", _png(), "image/png"))], headers=H)
    assert r.status_code == 200, r.text
    imgs = r.json()["images"]
    assert len(imgs) == 2 and all(u.startswith("/media/uploads/") for u in imgs)
    assert admin.get(imgs[0]).status_code == 200                                     # served publicly
    r = admin.patch(f"/api/v1/admin/products/{pid}", json={"images": [imgs[1], imgs[0]]}, headers=H)
    assert r.json()["images"][0] == imgs[1]                                           # main photo changed
    bad = admin.post(f"/api/v1/admin/products/{pid}/images", files=[("files", ("x.png", b"not an image at all", "image/png"))], headers=H)
    assert bad.status_code == 400
    assert admin.patch(f"/api/v1/admin/products/{pid}", json={"images": ["javascript:alert(1)"]}, headers=H).status_code == 400
    assert admin.patch(f"/api/v1/admin/products/{pid}", json={"images": ["/media/uploads/../../app/config.py"]}, headers=H).status_code == 400


def test_stock_changes_only_through_movements(admin):
    pid = admin.post("/api/v1/admin/products", json={"title": "Склад-тест", "category_slug": "toys"}, headers=H).json()["id"]
    assert admin.post(f"/api/v1/admin/products/{pid}/stock", json={"delta": 30, "reason": "RECEIPT", "note": "партія"}, headers=H).json()["stock"] == 30
    assert admin.post(f"/api/v1/admin/products/{pid}/stock", json={"delta": -2, "reason": "WRITE_OFF"}, headers=H).json()["stock"] == 28
    assert admin.post(f"/api/v1/admin/products/{pid}/stock", json={"delta": -100, "reason": "SALE"}, headers=H).status_code == 400
    assert admin.post(f"/api/v1/admin/products/{pid}/stock", json={"delta": 1, "reason": "MAGIC"}, headers=H).status_code == 400
    p = admin.get(f"/api/v1/admin/products/{pid}").json()
    assert p["stock"] == 28 and [m["delta"] for m in p["movements"]] == [-2, 30]


def test_categories(admin):
    c = admin.post("/api/v1/admin/categories", json={"name": "Вікові: 3+"}, headers=H).json()
    assert c["slug"] == "vikovi-3"
    assert any(x["slug"] == "vikovi-3" for x in TestClient(app).get("/api/v1/categories").json())
    admin.patch("/api/v1/admin/categories/vikovi-3", json={"name": "Для дітей 3+"}, headers=H).raise_for_status()
    assert db.q1("SELECT name FROM categories WHERE slug='vikovi-3'")["name"] == "Для дітей 3+"
    assert admin.post("/api/v1/admin/categories", json={"name": "  "}, headers=H).status_code == 400


def test_spa_routes_served():
    c = TestClient(app)
    for path in ("/admin", "/admin/products/1", "/admin/categories", "/products/1", "/models/own/burger-sorter"):
        r = c.get(path)
        assert r.status_code == 200 and "PrinterOk" in r.text
