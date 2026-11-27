"""PRINT DROP / «Актуальне» (TASK 6; acceptance checks 11, 39, 40)."""
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app import config, db, drops
from app.main import app

H = {"X-Hub-Client": "1"}
A = "/api/v1/admin"


@pytest.fixture(scope="module")
def admin():
    with TestClient(app) as c:
        c.post("/api/v1/auth/login", json={"email": config.ADMIN_EMAIL, "password": config.ADMIN_PASSWORD}, headers=H).raise_for_status()
        yield c


def _customer():
    c = TestClient(app)
    c.get("/api/v1/me")
    return c


@pytest.fixture(scope="module")
def setup(admin):
    pasta = next(m for m in TestClient(app).get("/api/v1/models?provider=own").json()["items"] if m["external_id"] == "pasta-maker")
    col = lambda name, hexv: admin.post(f"{A}/material-receipts", json={"material_code": "PLA", "manufacturer": "Drop", "color_name": name,  # noqa: E731
                                                                        "hex": hexv, "spool_count": 2, "net_weight_g": "1000"}, headers=H).json()["color"]
    green, red, blue = col("Drop зелений", "#22aa44"), col("Drop червоний", "#cc2222"), col("Drop синій", "#2244cc")
    admin.put(f"{A}/models/{pasta['id']}/palette", json={"entries": [{"color_id": green["id"]}, {"color_id": red["id"]}]}, headers=H).raise_for_status()
    deadline = (date.today() + timedelta(days=7)).isoformat()
    d = admin.post(f"{A}/drops", json={"title": "Кухонні іграшки", "order_deadline": deadline, "description": "Тестова партія"}, headers=H).json()
    return {"pasta": pasta, "green": green, "red": red, "blue": blue, "drop": d}


def _plan(admin, did):
    v = admin.get(f"{A}/drops/{did}").json()
    return v, {c["name"]: c for it in v["items"] for c in it["colors"]}


def test_admin_only(admin):
    c = _customer()
    assert c.get(f"{A}/drops").status_code == 403
    assert c.post(f"{A}/drops", json={"title": "x"}, headers=H).status_code == 403


def test_full_drop_flow(admin, setup):
    s = setup
    did, num, mid = s["drop"]["id"], s["drop"]["number"], s["pasta"]["id"]
    pub = _customer()
    assert pub.get(f"/api/v1/drops/{num}").status_code == 404                                    # draft is not public
    r = admin.patch(f"{A}/drops/{did}", json={"status": "PUBLISHED"}, headers=H)
    assert r.status_code == 400 and "Додайте" in r.json()["detail"]                              # nothing to publish yet

    # owner: model with colours copied from its palette, own quantities and prices
    it = admin.post(f"{A}/drops/{did}/items", json={"model_id": mid, "colors_from": "palette"}, headers=H).json()
    iid = it["id"]
    assert admin.post(f"{A}/drops/{did}/items", json={"model_id": mid}, headers=H).status_code == 400   # no duplicate model
    r = admin.patch(f"{A}/drop-items/{iid}", json={
        "price_retail_uah": "350", "price_wholesale_uah": "230", "wholesale_min_qty": 10,
        "colors": [{"color_id": s["green"]["id"], "stock_qty": 10, "consignment_qty": 5, "reserve_qty": 2},
                   {"color_id": s["red"]["id"], "stock_qty": 0, "consignment_qty": 0, "reserve_qty": 1}]}, headers=H)
    assert r.status_code == 200, r.text
    assert admin.patch(f"{A}/drops/{did}", json={"status": "DONE"}, headers=H).status_code == 400  # invalid transition
    admin.patch(f"{A}/drops/{did}", json={"status": "PUBLISHED"}, headers=H).raise_for_status()

    # 11: public page
    lst = pub.get("/api/v1/drops").json()
    assert any(x["number"] == num and x["accepting"] for x in lst)
    d = pub.get(f"/api/v1/drops/{num}").json()
    item = d["items"][0]
    assert d["label"] == f"Партія №{num:03d}" and item["price_retail_kop"] == 35000
    assert {c["name"] for c in item["colors"]} == {"Drop зелений", "Drop червоний"}

    # prices: drop retail / wholesale from 10 pcs; colour gate
    est = lambda c, qty, opts, coop="RETAIL": c.post("/api/v1/estimates", json={"item_type": "EXTERNAL_MODEL", "model_id": mid, "qty": qty,  # noqa: E731
                                                                                 "options": opts, "cooperation_type": coop}, headers=H)
    o_green = {"drop_item_id": iid, "color_id": s["green"]["id"]}
    assert est(pub, 1, o_green).json()["unit_price_kop"] == 35000
    assert est(pub, 10, o_green).json()["unit_price_kop"] == 23000
    assert est(pub, 1, {"drop_item_id": iid, "color_id": s["blue"]["id"]}).status_code == 400    # colour not in the drop
    r = est(pub, 1, o_green, "CONSIGNMENT")
    assert r.status_code == 400 and "реалізацію" in r.json()["detail"]                           # shops don't order
    add = lambda c, opts, qty: c.post("/api/v1/cart/items", json={"item_type": "EXTERNAL_MODEL", "model_id": mid, "qty": qty, "options": opts},  # noqa: E731
                                      headers=H)
    assert add(pub, {"drop_item_id": iid}, 1).status_code == 400                                 # colour required
    assert add(pub, {"drop_item_id": 999999, "color_id": s["green"]["id"]}, 1).status_code == 400

    # customer joins: 20 green + 30 red
    assert add(pub, o_green, 20).status_code == 200
    assert add(pub, {"drop_item_id": iid, "color_id": s["red"]["id"]}, 30).status_code == 200
    cart = pub.get("/api/v1/cart").json()
    assert all(i.get("drop_label") == f"Партія №{num:03d}" and i["palette"] for i in cart["items"])
    req = pub.post("/api/v1/print-requests", json={"contact_name": "Ірина", "contact_phone": "+380001112233"}, headers=H)
    assert req.status_code == 200, req.text
    rid = req.json()["id"]
    _, p = _plan(admin, did)
    assert p["Drop зелений"]["pending_qty"] == 20 and p["Drop зелений"]["confirmed_retail_qty"] == 0
    assert p["Drop зелений"]["total_print_qty"] == 10 + 5 + 2                                    # pending not yet in the plan

    # 39: owner confirms → plan grows automatically
    admin.post(f"{A}/requests/{rid}/status", json={"status": "ACCEPTED"}, headers=H).raise_for_status()
    v, p = _plan(admin, did)
    assert p["Drop зелений"]["confirmed_retail_qty"] == 20 and p["Drop зелений"]["total_print_qty"] == 10 + 5 + 20 + 2
    assert p["Drop червоний"]["total_print_qty"] == 30 + 1
    assert v["totals"]["total_print_qty"] == 37 + 31

    # 40: repeated confirmation / re-sync never duplicates
    admin.post(f"{A}/requests/{rid}/status", json={"status": "PRICING"}, headers=H).raise_for_status()
    admin.post(f"{A}/requests/{rid}/status", json={"status": "ACCEPTED"}, headers=H).raise_for_status()
    admin.post(f"{A}/drops/{did}/sync", headers=H).raise_for_status()
    admin.post(f"{A}/drops/{did}/sync", headers=H).raise_for_status()
    assert db.q1("SELECT COUNT(*) c FROM drop_orders WHERE request_id=?", (rid,))["c"] == 2
    _, p = _plan(admin, did)
    assert p["Drop зелений"]["confirmed_retail_qty"] == 20

    # wholesale customer: counted as CONFIRMED_WHOLESALE
    wc = _customer()
    add(wc, o_green, 15).raise_for_status()
    rq2 = wc.post("/api/v1/print-requests", json={"contact_name": "Магазин", "contact_phone": "+380009998877", "cooperation_type": "WHOLESALE",
                                                  "customer_type": "WHOLESALE"}, headers=H).json()
    assert rq2["items"][0]["preliminary_unit_kop"] == 23000
    admin.post(f"{A}/requests/{rq2['id']}/status", json={"status": "ACCEPTED"}, headers=H).raise_for_status()
    _, p = _plan(admin, did)
    assert p["Drop зелений"]["confirmed_wholesale_qty"] == 15
    assert p["Drop зелений"]["total_print_qty"] == 10 + 5 + 15 + 20 + 2                          # the TASK 6 formula

    # a consignment request with a drop line is refused
    sc = _customer()
    add(sc, o_green, 5).raise_for_status()
    r = sc.post("/api/v1/print-requests", json={"contact_name": "Магазин", "contact_phone": "+380001", "cooperation_type": "CONSIGNMENT"}, headers=H)
    assert r.status_code == 400 and "реалізацію" in r.json()["detail"]

    # cancelling removes the demand from the plan
    admin.post(f"{A}/requests/{rq2['id']}/status", json={"status": "CANCELLED"}, headers=H).raise_for_status()
    v, p = _plan(admin, did)
    assert p["Drop зелений"]["confirmed_wholesale_qty"] == 0
    # material need = plan × grams per unit (Bambu Studio data of the model)
    need = next(n for n in v["material_need"] if n["name"] == "Drop зелений")
    assert need["need_g"] == round((10 + 5 + 20 + 2) * (326.80 + 4.95), 1) and need["stock"]["spools"] == 2
    assert {o["request_number"] for o in v["orders"]} >= {req.json()["number"]}

    # closing the drop stops new orders, but the plan stays
    admin.patch(f"{A}/drops/{did}", json={"status": "CLOSED"}, headers=H).raise_for_status()
    assert est(pub, 1, o_green).status_code == 400
    assert pub.get(f"/api/v1/drops/{num}").json()["accepting"] is False
    _, p = _plan(admin, did)
    assert p["Drop зелений"]["confirmed_retail_qty"] == 20


def test_deadline_passed(admin, setup):
    s = setup
    d = admin.post(f"{A}/drops", json={"title": "Минула"}, headers=H).json()
    iid = admin.post(f"{A}/drops/{d['id']}/items", json={"model_id": s["pasta"]["id"], "colors_from": "palette"}, headers=H).json()["id"]
    admin.patch(f"{A}/drops/{d['id']}", json={"status": "PUBLISHED"}, headers=H).raise_for_status()
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    db.ex("UPDATE drops SET order_deadline=? WHERE id=?", (yesterday, d["id"]))
    r = _customer().post("/api/v1/estimates", json={"item_type": "EXTERNAL_MODEL", "model_id": s["pasta"]["id"], "qty": 1,
                                                    "options": {"drop_item_id": iid, "color_id": s["green"]["id"]}}, headers=H)
    assert r.status_code == 400 and "минув" in r.json()["detail"]


def test_copy_drop_and_previous_colours(admin, setup):
    s = setup
    src = s["drop"]
    new = admin.post(f"{A}/drops/{src['id']}/copy", json={"title": "Кухонні іграшки — повтор"}, headers=H).json()
    assert new["status"] == "DRAFT" and new["number"] > src["number"]
    v, p = _plan(admin, new["id"])
    assert p["Drop зелений"]["stock_qty"] == 10 and p["Drop зелений"]["confirmed_retail_qty"] == 0   # orders are not copied
    assert v["items"][0]["price_retail_kop"] == 35000
    # «copy palette of the previous drop» when adding the same model to another drop
    d3 = admin.post(f"{A}/drops", json={"title": "Третя"}, headers=H).json()
    admin.post(f"{A}/drops/{d3['id']}/items", json={"model_id": s["pasta"]["id"], "colors_from": "previous"}, headers=H).raise_for_status()
    _, p3 = _plan(admin, d3["id"])
    assert set(p3) == {"Drop зелений", "Drop червоний"}


def test_service_plan_color_for_telegram(admin, setup):
    """The function a Telegram command («заплануй 20 червоних») will call."""
    s = setup
    d = admin.post(f"{A}/drops", json={"title": "Сервіс"}, headers=H).json()
    iid = admin.post(f"{A}/drops/{d['id']}/items", json={"model_id": s["pasta"]["id"], "colors_from": "none"}, headers=H).json()["id"]
    row = drops.plan_color(None, iid, s["red"]["id"], stock_qty=20, source="telegram")
    assert row["stock_qty"] == 20 and row["total_print_qty"] == 20
    assert db.q1("SELECT source FROM audit_log WHERE action='drop.item.colors' ORDER BY id DESC LIMIT 1")["source"] == "telegram"

def test_add_model_with_selected_library_colors(admin, setup):
    did = admin.post(f"{A}/drops", json={"title": "Ручний вибір кольорів"}, headers=H).json()["id"]
    url = f"{A}/drops/{did}/items"
    fields = {"model_id": setup["pasta"]["id"], "colors_from": "manual"}
    for ids in ([], [999999]):
        assert admin.post(url, json={**fields, "color_ids": ids}, headers=H).status_code == 400
        assert not admin.get(f"{A}/drops/{did}").json()["items"]
    blue = setup["blue"]["id"]
    admin.post(url, json={**fields, "color_ids": [blue]}, headers=H).raise_for_status()
    item, = admin.get(f"{A}/drops/{did}").json()["items"]
    assert [color["color_id"] for color in item["colors"]] == [blue]
