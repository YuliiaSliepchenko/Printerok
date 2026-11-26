"""Private customer uploads: extension + magic-byte validation, size limits, random storage names, no public URLs."""
from __future__ import annotations

import hashlib
import io
import secrets
import zipfile
from pathlib import Path

from . import config, db

FORMATS = {
    # ext: (kind, validator-name)
    "stl": ("MODEL", "stl"), "3mf": ("MODEL", "3mf"), "obj": ("MODEL", "obj"),
    "step": ("MODEL", "step"), "stp": ("MODEL", "step"),
    "jpg": ("IMAGE", "jpeg"), "jpeg": ("IMAGE", "jpeg"), "png": ("IMAGE", "png"), "webp": ("IMAGE", "webp"),
    "pdf": ("DOCUMENT", "pdf"), "txt": ("DOCUMENT", "text"),
}


class UploadError(ValueError):
    pass


def _check(kind: str, head: bytes, data: bytes, size: int) -> None:
    if kind == "stl":
        if head[:5].lower() == b"solid" and b"facet" in data[:4096].lower():
            return
        if size >= 84:
            n = int.from_bytes(data[80:84], "little")
            if 84 + n * 50 == size:
                return
        raise UploadError("Файл не схожий на коректний STL")
    if kind == "3mf":
        if head[:4] != b"PK\x03\x04":
            raise UploadError("3MF має бути zip-архівом")
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                names = z.namelist()
                if len(names) > 2000:
                    raise UploadError("3MF містить забагато файлів")
                total = sum(i.file_size for i in z.infolist())
                if total > 20 * config.MAX_UPLOAD_BYTES:  # zip-bomb guard
                    raise UploadError("3MF має підозріло великий розпакований розмір")
                if not any(n.lower().endswith(".model") for n in names):
                    raise UploadError("3MF не містить 3D/3dmodel.model")
                if any(n.startswith("/") or ".." in n for n in names):
                    raise UploadError("3MF містить небезпечні шляхи")
        except zipfile.BadZipFile as exc:
            raise UploadError("Пошкоджений 3MF") from exc
        return
    if kind == "obj":
        try:
            txt = data[:65536].decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            raise UploadError("OBJ має бути текстовим файлом") from exc
        if "\nv " not in "\n" + txt and not txt.startswith("v "):
            raise UploadError("OBJ не містить вершин")
        return
    if kind == "step":
        if not head.lstrip().startswith(b"ISO-10303-21"):
            raise UploadError("STEP має починатися з ISO-10303-21")
        return
    if kind == "jpeg" and head[:3] == b"\xff\xd8\xff":
        return
    if kind == "png" and head[:8] == b"\x89PNG\r\n\x1a\n":
        return
    if kind == "webp" and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return
    if kind == "pdf" and head[:5] == b"%PDF-":
        return
    if kind == "text":
        try:
            data[:65536].decode("utf-8")
            return
        except UnicodeDecodeError as exc:
            raise UploadError("Текстовий файл має бути в UTF-8") from exc
    raise UploadError("Вміст файлу не відповідає розширенню")


def store(user_id: int, filename: str, data: bytes, rights_declared: bool) -> dict:
    name = Path(filename or "file").name[:150]
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext not in FORMATS:
        raise UploadError(f"Формат .{ext or '?'} не підтримується. Дозволено: {', '.join(sorted(FORMATS))}")
    size = len(data)
    if size == 0:
        raise UploadError("Порожній файл")
    if size > config.MAX_UPLOAD_BYTES:
        raise UploadError(f"Файл більший за {config.MAX_UPLOAD_BYTES // 1024 // 1024} МБ")
    kind, validator = FORMATS[ext]
    _check(validator, data[:64], data, size)
    config.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    stored = f"{secrets.token_hex(16)}.{ext}"
    (config.UPLOAD_DIR / stored).write_bytes(data)
    uid = db.ex("""INSERT INTO customer_uploads(user_id, original_name, stored_name, kind, format, size_bytes, sha256, rights_declared, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (user_id, name, stored, kind, ext.upper(), size, hashlib.sha256(data).hexdigest(), int(rights_declared), db.now()))
    return public_upload(db.row(db.q1("SELECT * FROM customer_uploads WHERE id=?", (uid,))))


def public_upload(u: dict) -> dict:
    return {k: u[k] for k in ("id", "original_name", "kind", "format", "size_bytes", "rights_declared", "created_at")}


def can_access(upload: dict, user: dict) -> bool:
    if user["role"] == "admin" or upload["user_id"] == user["id"]:
        return True
    if user["role"] == "supplier":  # only files attached to requests assigned to this supplier
        r = db.q1("""SELECT 1 FROM quote_request_items i JOIN quote_requests q ON q.id=i.request_id
                     WHERE q.assigned_supplier_id=? AND i.upload_ids_json LIKE ?""", (user["id"], f"%{upload['id']}%"))
        if r:
            ids = [x for row in db.q("""SELECT i.upload_ids_json FROM quote_request_items i JOIN quote_requests q ON q.id=i.request_id
                                       WHERE q.assigned_supplier_id=?""", (user["id"],)) for x in db.json_list(row[0])]
            return upload["id"] in ids
    return False


def path_of(upload: dict) -> Path:
    p = (config.UPLOAD_DIR / upload["stored_name"]).resolve()
    if config.UPLOAD_DIR.resolve() not in p.parents:
        raise UploadError("invalid path")
    return p
