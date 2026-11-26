"""Auth (guest sessions + accounts), role checks, CSRF header guard, in-memory rate limiting."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone

from fastapi import Depends, HTTPException, Request, Response

from . import config, db

COOKIE = "hub_session"


def hash_password(pw: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 200_000)
    return f"pbkdf2${salt}${dk.hex()}"


def verify_password(pw: str, stored: str | None) -> bool:
    if not stored or not stored.startswith("pbkdf2$"):
        return False
    _, salt, digest = stored.split("$")
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 200_000)
    return hmac.compare_digest(dk.hex(), digest)


def create_session(user_id: int, response: Response) -> str:
    token = secrets.token_urlsafe(32)
    exp = datetime.now(timezone.utc) + timedelta(days=config.SESSION_DAYS)
    db.ex("INSERT INTO sessions(token,user_id,created_at,expires_at) VALUES (?,?,?,?)", (token, user_id, db.now(), exp.isoformat()))
    response.set_cookie(COOKIE, token, max_age=config.SESSION_DAYS * 86400, httponly=True, samesite="lax",
                        secure=config.COOKIE_SECURE, path="/")
    return token


def _user_from_token(token: str | None) -> dict | None:
    if not token:
        return None
    r = db.q1("""SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token=? AND s.expires_at > ?""",
              (token, db.now()))
    return db.row(r)


def current_user(request: Request, response: Response) -> dict:
    """Every visitor gets a guest customer account so favourites/cart work without registration."""
    user = _user_from_token(request.cookies.get(COOKIE))
    if user:
        return user
    if request.method not in ("GET", "HEAD") and not request.headers.get("x-hub-client"):
        raise HTTPException(403, "missing client header")
    uid = db.ex("INSERT INTO users(name, role, is_guest, created_at) VALUES (?,?,?,?)", ("Гість", "customer", 1, db.now()))
    create_session(uid, response)
    return db.row(db.q1("SELECT * FROM users WHERE id=?", (uid,)))


def optional_user(request: Request) -> dict | None:
    return _user_from_token(request.cookies.get(COOKIE))


def require_admin(user: dict = Depends(current_user)) -> dict:
    if user["role"] != "admin":
        raise HTTPException(403, "Потрібні права адміністратора")
    return user


def require_supplier(user: dict = Depends(current_user)) -> dict:
    if user["role"] not in ("supplier", "admin"):
        raise HTTPException(403, "Потрібні права постачальника")
    return user


def public_user(u: dict) -> dict:
    return {k: u.get(k) for k in ("id", "email", "name", "phone", "telegram", "role", "is_guest", "customer_type")}


# ── rate limiting ──
_buckets: dict[str, deque] = defaultdict(deque)
_lock = threading.Lock()

LIMITS = {  # group: (max requests, window seconds)
    "auth": (10, 60),
    "upload": (20, 600),
    "write": (120, 60),
    "estimate": (60, 60),
    "telegram": (300, 60),
}


def check_rate(key: str, group: str) -> None:
    limit, window = LIMITS[group]
    now = time.monotonic()
    with _lock:
        dq = _buckets[f"{group}:{key}"]
        while dq and now - dq[0] > window:
            dq.popleft()
        if len(dq) >= limit:
            raise HTTPException(429, "Забагато запитів, спробуйте пізніше")
        dq.append(now)


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def rate(group: str):
    def dep(request: Request):
        check_rate(client_ip(request), group)
    return dep
