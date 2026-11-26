"""PrinterOk admin CLI — run on the server, never exposed over HTTP.

  python -m app.manage create-admin --email owner@example.com [--name "Ім'я"]   # new owner account (password asked twice)
  python -m app.manage promote --email you@example.com                          # make an EXISTING account an admin
  python -m app.manage demote --email someone@example.com                       # admin/supplier → customer
  python -m app.manage set-password --email you@example.com                     # change / recover a password
  python -m app.manage list-admins
  python -m app.manage link-telegram --email you@example.com --tg-id 123456789   # Telegram AI Admin: this Telegram account acts as you
  python -m app.manage unlink-telegram --email you@example.com
  python -m app.manage telegram-status                                          # what is configured for the bot
  python -m app.manage telegram-poll                                            # run the bot without a public HTTPS address

Passwords are read with getpass (not echoed, not stored in shell history). For automation pass --password-stdin.
Changing a password or role ends that account's other sessions.
"""
from __future__ import annotations

import argparse
import getpass
import sys

from . import config, db
from .security import hash_password

ROLES = ("customer", "admin", "supplier")


def _ask_password(stdin: bool) -> str:
    if stdin:
        pw = sys.stdin.readline().rstrip("\r\n")
    else:
        pw = getpass.getpass("Новий пароль (від 10 символів): ")
        if getpass.getpass("Повторіть пароль: ") != pw:
            raise SystemExit("Паролі не збігаються")
    if len(pw) < 10:
        raise SystemExit("Пароль має містити щонайменше 10 символів")
    if pw.lower() in config.KNOWN_DEFAULT_PASSWORDS or pw.lower() in ("password12", "1234567890", "qwerty1234"):
        raise SystemExit("Цей пароль загальновідомий — оберіть інший")
    return pw


def _user(email: str) -> dict:
    u = db.row(db.q1("SELECT * FROM users WHERE email=? COLLATE NOCASE", (email.strip(),)))
    if not u:
        raise SystemExit(f"Користувача {email} не знайдено. Спочатку зареєструйтеся на сайті або використайте create-admin.")
    return u


def _drop_sessions(uid: int) -> None:
    db.ex("DELETE FROM sessions WHERE user_id=?", (uid,))


def create_admin(email: str, name: str, stdin: bool) -> None:
    email = email.strip()
    if "@" not in email:
        raise SystemExit("Некоректний e-mail")
    if db.q1("SELECT 1 FROM users WHERE email=? COLLATE NOCASE", (email,)):
        raise SystemExit(f"{email} вже існує. Щоб надати права наявному акаунту: python -m app.manage promote --email {email}")
    pw = _ask_password(stdin)
    with db.tx():
        uid = db.ex("INSERT INTO users(email, name, password_hash, role, is_guest, created_at) VALUES (?,?,?,?,0,?)",
                    (email, name or "Власник", hash_password(pw), "admin", db.now()))
        db.audit(None, "user.create_admin", "users", uid, {"email": email}, "cli")
    print(f"Адміністратора створено: {email}. Вхід: {config.PUBLIC_BASE_URL}/login, потім {config.PUBLIC_BASE_URL}/admin")


def set_role(email: str, role: str) -> None:
    u = _user(email)
    if u["is_guest"]:
        raise SystemExit("Гостьовий акаунт не може отримати роль")
    if role != "admin" and u["role"] == "admin" and db.q1("SELECT COUNT(*) c FROM users WHERE role='admin'")["c"] <= 1:
        raise SystemExit("Це останній адміністратор — спочатку призначте іншого")
    with db.tx():
        db.ex("UPDATE users SET role=? WHERE id=?", (role, u["id"]))
        db.audit(None, "user.role", "users", u["id"], {"email": u["email"], "from": u["role"], "to": role}, "cli")
    print(f"{u['email']}: роль {u['role']} -> {role}. Оновіть сторінку сайту — кнопка «Адмінпанель» з'явиться в шапці." if role == "admin"
          else f"{u['email']}: роль {u['role']} -> {role}.")


def set_password(email: str, stdin: bool) -> None:
    u = _user(email)
    pw = _ask_password(stdin)
    with db.tx():
        db.ex("UPDATE users SET password_hash=?, is_guest=0 WHERE id=?", (hash_password(pw), u["id"]))
        _drop_sessions(u["id"])
        db.audit(None, "user.set_password", "users", u["id"], {"email": u["email"]}, "cli")
    print(f"Пароль для {u['email']} змінено; інші сесії завершено.")


def list_admins() -> None:
    for u in db.q("SELECT id, email, name, role, telegram_user_id FROM users WHERE role IN ('admin','supplier') ORDER BY role, id"):
        tg = f"  Telegram ID {u['telegram_user_id']}" if u["telegram_user_id"] else ""
        print(f"#{u['id']:<4} {u['role']:<9} {u['email']}  ({u['name'] or ''}){tg}")


def link_telegram(email: str, tg_id: int) -> None:
    u = _user(email)
    if u["role"] not in ("admin", "supplier"):
        raise SystemExit(f"{u['email']} має роль {u['role']}: Telegram прив'язується лише до адміністратора або постачальника")
    with db.tx():
        db.ex("UPDATE users SET telegram_user_id=NULL WHERE telegram_user_id=? AND id<>?", (tg_id, u["id"]))
        db.ex("UPDATE users SET telegram_user_id=? WHERE id=?", (tg_id, u["id"]))
        db.audit(None, "user.link_telegram", "users", u["id"], {"email": u["email"], "telegram_user_id": tg_id}, "cli")
    allowed = config.TELEGRAM_OWNER_IDS if u["role"] == "admin" else config.TELEGRAM_SUPPLIER_IDS
    env = "TELEGRAM_OWNER_IDS" if u["role"] == "admin" else "TELEGRAM_SUPPLIER_IDS"
    print(f"Telegram ID {tg_id} прив'язано до {u['email']} ({u['role']}).")
    if tg_id not in allowed:
        print(f"Увага: додайте {tg_id} у {env} у файлі .env і перезапустіть сервер — без цього бот не відповідатиме.")


def unlink_telegram(email: str) -> None:
    u = _user(email)
    with db.tx():
        db.ex("UPDATE users SET telegram_user_id=NULL WHERE id=?", (u["id"],))
        db.audit(None, "user.unlink_telegram", "users", u["id"], {"email": u["email"]}, "cli")
    print(f"Telegram відв'язано від {u['email']}.")


def telegram_status() -> None:
    from . import ai_admin
    ok = lambda b: "так" if b else "НІ"  # noqa: E731
    print(f"TELEGRAM_BOT_TOKEN задано: {ok(config.TELEGRAM_BOT_TOKEN)}")
    print(f"TELEGRAM_CHAT_ID (група для заявок) задано: {ok(config.TELEGRAM_CHAT_ID)}")
    print(f"TELEGRAM_WEBHOOK_SECRET задано: {ok(config.TELEGRAM_WEBHOOK_SECRET)} (потрібен лише для webhook)")
    print(f"TELEGRAM_OWNER_IDS: {', '.join(map(str, sorted(config.TELEGRAM_OWNER_IDS))) or 'порожньо'}")
    for tid in sorted(config.TELEGRAM_OWNER_IDS):
        u = ai_admin.owner_for(tid)
        print(f"  {tid}: " + (f"прив'язано до {u['email']}" if u else "не прив'язано до адміністратора (link-telegram)"))
    print(f"AI: {ai_admin.llm_status()}")


def telegram_poll() -> None:
    from . import telegram
    if not config.TELEGRAM_BOT_TOKEN:
        raise SystemExit("Задайте TELEGRAM_BOT_TOKEN у .env")
    print("Бот слухає повідомлення (getUpdates). Webhook вимкнено. Зупинка: Ctrl+C.")
    try:
        telegram.poll_forever()
    except KeyboardInterrupt:
        print("Зупинено.")


def main(argv: list[str] | None = None) -> None:
    for stream in (sys.stdout, sys.stderr):  # Windows consoles (cp1251/cp866) must never crash on a symbol
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(prog="python -m app.manage", description="PrinterOk: керування адміністраторами")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create-admin", help="створити новий акаунт адміністратора")
    c.add_argument("--email", required=True)
    c.add_argument("--name", default="Власник")
    c.add_argument("--password-stdin", action="store_true")
    for name, hlp in (("promote", "надати права адміністратора наявному акаунту"), ("demote", "зняти права (роль customer)"),
                      ("make-supplier", "призначити роль постачальника")):
        x = sub.add_parser(name, help=hlp)
        x.add_argument("--email", required=True)
    sp = sub.add_parser("set-password", help="змінити або відновити пароль")
    sp.add_argument("--email", required=True)
    sp.add_argument("--password-stdin", action="store_true")
    sub.add_parser("list-admins", help="показати адміністраторів і постачальників")
    lt = sub.add_parser("link-telegram", help="прив'язати Telegram ID до адміністратора/постачальника")
    lt.add_argument("--email", required=True)
    lt.add_argument("--tg-id", required=True, type=int)
    ut = sub.add_parser("unlink-telegram", help="відв'язати Telegram")
    ut.add_argument("--email", required=True)
    sub.add_parser("telegram-status", help="перевірити налаштування Telegram-бота")
    sub.add_parser("telegram-poll", help="запустити бота без webhook (локально)")
    a = ap.parse_args(argv)
    db.init_db()
    if a.cmd == "create-admin":
        create_admin(a.email, a.name, a.password_stdin)
    elif a.cmd == "promote":
        set_role(a.email, "admin")
    elif a.cmd == "demote":
        set_role(a.email, "customer")
    elif a.cmd == "make-supplier":
        set_role(a.email, "supplier")
    elif a.cmd == "set-password":
        set_password(a.email, a.password_stdin)
    elif a.cmd == "list-admins":
        list_admins()
    elif a.cmd == "link-telegram":
        link_telegram(a.email, a.tg_id)
    elif a.cmd == "unlink-telegram":
        unlink_telegram(a.email)
    elif a.cmd == "telegram-status":
        telegram_status()
    elif a.cmd == "telegram-poll":
        telegram_poll()


if __name__ == "__main__":
    main()
