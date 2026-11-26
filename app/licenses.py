"""License Registry + production gate. Print right, sale right and image right are tracked separately."""
from __future__ import annotations

from datetime import date

from . import db

STATUSES = ["VERIFIED_COMMERCIAL", "COMMERCIAL_LICENSE_REQUIRED", "PERSONAL_USE_ONLY", "UNKNOWN", "EXPIRED", "RESTRICTED"]
RIGHTS = ["ALLOWED", "NOT_ALLOWED", "UNKNOWN"]

STATUS_LABELS = {
    "VERIFIED_COMMERCIAL": "Комерційна ліцензія підтверджена",
    "COMMERCIAL_LICENSE_REQUIRED": "Потрібна комерційна ліцензія",
    "PERSONAL_USE_ONLY": "Лише особисте використання",
    "UNKNOWN": "Ліцензія не перевірена",
    "EXPIRED": "Ліцензія прострочена",
    "RESTRICTED": "Обмежено",
}


def set_license(model_id: int, data: dict, user_id: int | None, source: str = "web") -> dict:
    status = data.get("status", "UNKNOWN")
    if status not in STATUSES:
        raise ValueError("unknown license status")
    rights = {k: data.get(k, "UNKNOWN") for k in ("print_right", "sale_right", "image_right")}
    if any(v not in RIGHTS for v in rights.values()):
        raise ValueError("rights must be ALLOWED / NOT_ALLOWED / UNKNOWN")
    if status == "VERIFIED_COMMERCIAL" and (rights["sale_right"] != "ALLOWED" or not (data.get("proof") or data.get("terms_url"))):
        raise ValueError("VERIFIED_COMMERCIAL вимагає sale_right=ALLOWED та підтвердження (умови або доказ)")
    cost = data.get("license_cost_kop")
    with db.tx():
        db.ex("UPDATE external_model_licenses SET is_current=0 WHERE model_id=? AND is_current=1", (model_id,))
        verified = status != "UNKNOWN"
        lid = db.ex("""INSERT INTO external_model_licenses(model_id,license_type,status,print_right,sale_right,image_right,author,
                       terms_url,proof,license_cost_kop,verified_by,verified_at,expires_at,is_current,created_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,1,?)""",
                    (model_id, data.get("license_type"), status, rights["print_right"], rights["sale_right"], rights["image_right"],
                     data.get("author"), data.get("terms_url"), data.get("proof"), int(cost) if cost not in (None, "") else None,
                     user_id if verified else None, db.now() if verified else None, data.get("expires_at") or None, db.now()))
        db.ex("INSERT INTO license_verifications(license_id, model_id, status, note, user_id, created_at) VALUES (?,?,?,?,?,?)",
              (lid, model_id, status, data.get("note"), user_id, db.now()))
        image_perm = {"ALLOWED": "ALLOWED", "NOT_ALLOWED": "NOT_ALLOWED"}.get(rights["image_right"], "UNKNOWN")
        db.ex("UPDATE external_models SET license_type=?, commercial_license_status=?, license_verified_at=?, image_usage_permission=?, updated_at=? WHERE id=?",
              (data.get("license_type"), status, db.now() if verified else None, image_perm, db.now(), model_id))
        db.audit(user_id, "license.set", "external_models", model_id, {"status": status, **rights}, source)
    return db.row(db.q1("SELECT * FROM external_model_licenses WHERE id=?", (lid,)))


def effective(lic: dict | None) -> dict:
    """Current license with expiry applied."""
    if not lic:
        return {"status": "UNKNOWN", "print_right": "UNKNOWN", "sale_right": "UNKNOWN", "image_right": "UNKNOWN"}
    lic = dict(lic)
    if lic.get("expires_at"):
        try:
            if date.fromisoformat(lic["expires_at"][:10]) < date.today():
                lic["status"] = "EXPIRED"
        except ValueError:
            pass
    return lic


def production_check(request_id: int) -> list[str]:
    """Returns blocking problems; empty list = production allowed. Called before IN_PRODUCTION."""
    req = db.q1("SELECT purpose FROM quote_requests WHERE id=?", (request_id,))
    resale = req and req["purpose"] == "RESALE"
    problems = []
    for it in db.q("SELECT * FROM quote_request_items WHERE request_id=? ORDER BY position", (request_id,)):
        label = f"Позиція {it['position']} «{it['title']}»"
        if it["item_type"] == "READY_PRODUCT":
            continue
        if it["confirmed_unit_kop"] is None:
            problems.append(f"{label}: ціну не підтверджено")
        if it["item_type"] == "EXTERNAL_MODEL":
            lic = effective(db.row(db.q1("SELECT * FROM external_model_licenses WHERE model_id=? AND is_current=1 ORDER BY id DESC LIMIT 1",
                                         (it["model_id"],))))
            st = lic["status"]
            if st in ("EXPIRED", "RESTRICTED"):
                problems.append(f"{label}: ліцензія {STATUS_LABELS[st].lower()}")
            elif resale:
                if st != "VERIFIED_COMMERCIAL" or lic["sale_right"] != "ALLOWED":
                    problems.append(f"{label}: для продажу потрібна підтверджена комерційна ліцензія")
            elif lic["print_right"] != "ALLOWED" and st not in ("VERIFIED_COMMERCIAL", "PERSONAL_USE_ONLY"):
                problems.append(f"{label}: право на друк не підтверджено")
        elif it["item_type"] == "CUSTOMER_UPLOADED_MODEL":
            ids = db.json_list(it["upload_ids_json"])
            if ids:
                marks = ",".join("?" * len(ids))
                undeclared = db.q1(f"SELECT COUNT(*) c FROM customer_uploads WHERE id IN ({marks}) AND rights_declared=0", ids)["c"]
                if undeclared:
                    problems.append(f"{label}: клієнт не підтвердив права на завантажені файли")
            if resale and not it["rights_verified"]:
                problems.append(f"{label}: продаж копій з файлу клієнта потребує підтвердження прав менеджером")
    return problems
