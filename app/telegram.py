"""Telegram integration. Bot API over HTTPS with a fixed host — no user-controlled URLs.

- Group (owner + supplier): new-request notifications with status buttons, /cost and /price.
- Private chat with the owner: Telegram AI Admin (`ai_admin.py`) — text, photos, albums, model links, confirmation buttons.
Updates come from the webhook (/api/v1/telegram/webhook) or, for local use without public HTTPS, from `python -m app.manage telegram-poll`.
"""
from __future__ import annotations

import html
import json
import threading
import urllib.error
import urllib.request

from . import ai_admin, config, db, partner_shops, requests_service as rs
from .licenses import STATUS_LABELS
from .money import fmt_uah, uah_to_kop
from .pricing import ACCURACY

API = "https://api.telegram.org"

ACCURACY_UA = {"UNKNOWN": "немає даних", "ROUGH_ESTIMATE": "приблизно", "PROFILE_ESTIMATE": "за профілем",
               "SLICED_ESTIMATE": "за слайсингом", "MANUALLY_CONFIRMED": "підтверджено", "ACCEPTED_QUOTE": "погоджено"}
assert set(ACCURACY_UA) == set(ACCURACY)

BUTTONS = [  # (label, action)
    [("✅ Прийняти заявку", "ACCEPTED"), ("🧮 Взяти на прорахунок", "PRICING")],
    [("💰 Встановити ціну", "SETPRICE"), ("❓ Потрібне уточнення", "NEEDS_CLARIFICATION")],
    [("🤝 Погодити", "CONFIRM"), ("🏭 У виробництві", "IN_PRODUCTION"), ("📦 Готово", "READY")],
]


def _call(method: str, payload: dict, timeout: int = 15) -> dict:
    req = urllib.request.Request(f"{API}/bot{config.TELEGRAM_BOT_TOKEN}/{method}", data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 — fixed https host
        return json.loads(resp.read().decode())


def download_file(file_id: str, *, max_bytes: int = config.MAX_IMAGE_BYTES) -> tuple[str, bytes]:
    """Fetch a file the owner sent (photo). Size-capped; the host is fixed."""
    info = _call("getFile", {"file_id": file_id}).get("result") or {}
    path = info.get("file_path") or ""
    if not path or ".." in path:
        raise ValueError("Telegram не повернув файл")
    if int(info.get("file_size") or 0) > max_bytes:
        raise ValueError("Фото завелике")
    with urllib.request.urlopen(f"{API}/file/bot{config.TELEGRAM_BOT_TOKEN}/{path}", timeout=30) as resp:  # noqa: S310
        data = resp.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError("Фото завелике")
    return path.rsplit("/", 1)[-1], data


def send(chat_id, text: str, buttons: list | None = None, reply_to=None, *, keyboard: list[list[str]] | None = None) -> None:
    if not config.telegram_bot_ready():
        return
    payload = {"chat_id": chat_id, "text": text[:4000], "parse_mode": "HTML", "disable_web_page_preview": True}
    if buttons:
        payload["reply_markup"] = {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in row] for row in buttons]}
    elif keyboard:
        payload["reply_markup"] = {"keyboard": [[{"text": label} for label in row] for row in keyboard],
                                   "resize_keyboard": True, "is_persistent": True}
    if reply_to:
        payload["reply_to_message_id"] = reply_to
    try:
        _call("sendMessage", payload)
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        _log(None, "ai_reply", "FAILED", {"chat_id": chat_id}, str(exc)[:500])


def _opt_line(o: dict) -> str:
    parts = [o.get("material"), o.get("quality"), (f"масштаб ×{o['scale']}" if o.get("scale") not in (None, "1") else None),
             o.get("color"), (f"{o['colors_count']} кол." if (o.get("colors_count") or 1) > 1 else None), o.get("size_note")]
    return ", ".join(html.escape(str(p)) for p in parts if p)


def build_message(r: dict) -> str:
    e = html.escape
    lines = [f"<b>🆕 Заявка №{e(r['number'])}</b> — {e(rs.STATUSES[r['status']])}",
             f"Клієнт: {e(rs.CUSTOMER_TYPES.get(r['customer_type'], r['customer_type']))} · "
             f"Співпраця: {e(rs.COOPERATION.get(r['cooperation_type'], r['cooperation_type']))} · "
             f"Мета: {'для продажу' if r['purpose'] == 'RESALE' else 'особисте'}"]
    if r.get("desired_date"):
        lines.append(f"Бажаний термін: {e(r['desired_date'])}")
    lines.append("")
    for i in r["items"]:
        price = fmt_uah(i["preliminary_unit_kop"]) + f" × {i['qty']} = {fmt_uah(i['preliminary_total_kop'])}" \
            if i["preliminary_unit_kop"] is not None else "⚠️ потребує прорахунку"
        lines.append(f"<b>{i['position']}. {e(i['title'])}</b> [{e(i['item_type'])}]")
        opts = i.get("options") or {}
        if i["item_type"] == "READY_PRODUCT":  # no print parameters for ready goods
            opts = {"color": opts.get("color")}
        lines.append(f"   К-сть: {i['qty']} · {_opt_line(opts)}")
        lines.append(f"   Ціна: {price} ({ACCURACY_UA.get(i['accuracy'], i['accuracy'])})")
        if i.get("source_url"):
            lines.append(f"   Джерело: <a href=\"{e(i['source_url'])}\">{e(i['provider_id'] or 'посилання')}</a>")
        if i.get("image_url") and i["image_url"].startswith("http"):
            lines.append(f"   Фото: <a href=\"{e(i['image_url'])}\">переглянути</a>")
        if i.get("license_status"):
            lines.append(f"   Ліцензія: {e(STATUS_LABELS.get(i['license_status'], i['license_status']))}")
        if i.get("comment"):
            lines.append(f"   💬 {e(i['comment'][:300])}")
    lines.append("")
    lines.append(f"Сума відомих цін: <b>{fmt_uah(r['known_total_kop'])}</b>")
    if r["unpriced_count"]:
        lines.append(f"Позицій без ціни: <b>{r['unpriced_count']}</b> (не включені в суму)")
    if r.get("comment"):
        lines.append(f"Коментар: {e(r['comment'][:500])}")
    lines.append(f"\n🔗 <a href=\"{config.PUBLIC_BASE_URL}/admin/model-quotes?id={r['id']}\">Відкрити в адмінці</a>")
    lines.append("Постачальник: <code>/cost {0} &lt;позиція&gt; &lt;грн&gt;</code> · Власник: <code>/price {0} &lt;позиція&gt; &lt;грн&gt;</code>".format(e(r["number"])))
    text = "\n".join(lines)
    return text[:4000]


def _keyboard(rid: int) -> dict:
    return {"inline_keyboard": [[{"text": t, "callback_data": f"qr:{rid}:{a}"} for t, a in row] for row in BUTTONS]}


def _log(rid: int | None, kind: str, status: str, payload: dict, error: str | None = None, msg_id: str | None = None) -> None:
    db.ex("INSERT INTO notifications(channel, request_id, kind, payload_json, status, error, external_message_id, created_at) VALUES (?,?,?,?,?,?,?,?)",
          ("telegram", rid, kind, db.j(payload), status, error, msg_id, db.now()))


def notify_new_request(rid: int) -> None:
    r = rs.get_request(rid)
    text = build_message(r)
    if not config.telegram_configured():
        _log(rid, "new_request", "NOT_CONFIGURED", {"text": text}, "TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID не задані")
        return
    try:
        res = _call("sendMessage", {"chat_id": config.TELEGRAM_CHAT_ID, "text": text, "parse_mode": "HTML",
                                    "disable_web_page_preview": True, "reply_markup": _keyboard(rid)})
        mid = str(res.get("result", {}).get("message_id", ""))
        db.ex("UPDATE quote_requests SET telegram_message_id=? WHERE id=?", (mid, rid))
        _log(rid, "new_request", "SENT", {"text": text}, msg_id=mid)
        photos = [i["image_url"] for i in r["items"] if i.get("image_url", "") and i["image_url"].startswith("https://")][:10]
        if len(photos) >= 2:
            _call("sendMediaGroup", {"chat_id": config.TELEGRAM_CHAT_ID,
                                     "media": [{"type": "photo", "media": p} for p in photos]})
        elif photos:
            _call("sendPhoto", {"chat_id": config.TELEGRAM_CHAT_ID, "photo": photos[0], "caption": f"Заявка №{r['number']}"})
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        _log(rid, "new_request", "FAILED", {"text": text}, str(exc)[:500])


def notify_async(rid: int) -> None:
    def run():
        try:
            notify_new_request(rid)
        finally:
            conn = getattr(db._local, "conn", None)
            if conn is not None:
                conn.close()
                db._local.conn = None
    threading.Thread(target=run, daemon=True).start()


def resend(rid: int) -> None:
    notify_new_request(rid)


def _role_of(tg_user_id: int) -> tuple[str | None, dict | None]:
    """The Telegram ID must be whitelisted in .env AND linked to an account with that role
    (`python -m app.manage link-telegram`). An ID that is only in .env acts as nobody."""
    if tg_user_id in config.TELEGRAM_OWNER_IDS:
        u = ai_admin.owner_for(tg_user_id)
        if u:
            return "admin", u
    if tg_user_id in config.TELEGRAM_SUPPLIER_IDS:
        u = db.row(db.q1("SELECT * FROM users WHERE role='supplier' AND telegram_user_id=?", (tg_user_id,)))
        if u:
            return "supplier", u
    return None, None


def _first_time(update: dict) -> bool:
    uid = update.get("update_id")
    if uid is None:
        return True
    return bool(db.get_conn().execute("INSERT OR IGNORE INTO tg_updates(update_id, created_at) VALUES (?,?)", (int(uid), db.now())).rowcount)


def _download_voice(file_id: str) -> bytes:
    return download_file(file_id, max_bytes=config.MAX_VOICE_BYTES)[1]


def _private_message(msg: dict, album_wait: float) -> dict:
    ready = config.telegram_bot_ready()
    tg_id = (msg.get("from") or {}).get("id")
    owner = ai_admin.owner_for(tg_id)
    user_id = owner["id"] if owner else None

    def transcribe(voice):
        if (voice.get("duration") or 0) > config.MAX_VOICE_SECONDS or (voice.get("file_size") or 0) > config.MAX_VOICE_BYTES:
            raise ValueError("Завелике голосове")
        return ai_admin._transcribe_voice(_download_voice(voice["file_id"]))

    voice_ready = ready and (config.OPENAI_API_KEY or (config.OPENROUTER_API_KEY and config.OPENROUTER_TRANSCRIPTION_MODEL))
    try:
        out = partner_shops.telegram_message(msg, user_id=user_id, transcribe=transcribe if voice_ready else None,
                                             interpret=ai_admin.shop_product_phrase if config.OPENROUTER_API_KEY else None)
    except partner_shops.ShopError as exc:
        out = [{"text": ai_admin._esc(exc)}]
    if out is None:
        out = ai_admin.handle_message(msg, download=download_file if ready else None,
                                      download_voice=_download_voice if ready else None, album_wait=album_wait)
    for m in out:
        send(msg["chat"]["id"], m["text"], m.get("buttons"), reply_to=msg.get("message_id"), keyboard=m.get("keyboard"))
    return {"answer": out[0]["text"] if out else "", "messages": out}


def _ai_callback(cq: dict) -> dict:
    try:
        _, aid, verdict = cq.get("data", "").split(":")
        answer = ai_admin.decide(int(aid), cq.get("from", {}).get("id"), verdict == "ok")
    except ValueError:
        answer = "Некоректна дія"
    if config.telegram_bot_ready():
        try:
            _call("answerCallbackQuery", {"callback_query_id": cq["id"], "text": answer[:190]})
            m = cq.get("message")
            if m:
                _call("editMessageReplyMarkup", {"chat_id": m["chat"]["id"], "message_id": m["message_id"], "reply_markup": {"inline_keyboard": []}})
                send(m["chat"]["id"], ai_admin._esc(answer), reply_to=m["message_id"])
        except (urllib.error.URLError, TimeoutError, ValueError):
            pass
    return {"answer": answer}


def _menu_callback(cq: dict) -> dict:
    message = cq.get("message") or {}
    chat = message.get("chat") or {}
    tg_id = (cq.get("from") or {}).get("id")
    user = ai_admin.owner_for(tg_id) if chat.get("type") == "private" and chat.get("id") == tg_id else None
    out = ai_admin.handle_menu(user, chat["id"], tg_id, cq["data"]) if user else None
    answer = out["text"] if out else "⛔ Немає прав керувати магазином"
    if config.telegram_bot_ready():
        try:
            _call("answerCallbackQuery", {"callback_query_id": cq["id"], **({} if out else {"text": answer})})
        except (urllib.error.URLError, TimeoutError, ValueError):
            pass
        if out:
            send(chat["id"], answer, out.get("buttons"))
    return {"answer": answer, "messages": [out] if out else []}


def _partner_callback(cq: dict) -> dict:
    chat = (cq.get("message") or {}).get("chat") or {}
    tg_id = (cq.get("from") or {}).get("id")
    if chat.get("type") != "private" or not tg_id or chat.get("id") != tg_id:
        return {"answer": "Дія доступна лише в приватному чаті"}
    owner = ai_admin.owner_for(tg_id)
    try:
        out = partner_shops.telegram_callback(cq["data"], tg_id, owner["id"] if owner else None)
    except (ValueError, TypeError, KeyError) as exc:
        out = {"text": ai_admin._esc(exc) if isinstance(exc, partner_shops.ShopError) else "Некоректна дія"}
    if config.telegram_bot_ready():
        try:
            _call("answerCallbackQuery", {"callback_query_id": cq["id"]})
        except (urllib.error.URLError, TimeoutError, ValueError):
            pass
        send(tg_id, out["text"], out.get("buttons"), keyboard=out.get("keyboard"))
    return {"answer": out["text"], "messages": [out]}


def handle_update(update: dict, album_wait: float = 2.0) -> dict:
    """Webhook / polling handler. Returns {'answer': text} for logging/tests."""
    if not _first_time(update):
        return {"answer": "duplicate"}
    cq = update.get("callback_query") or {}
    data = str(cq.get("data", ""))
    if data.startswith("ai:"):
        return _ai_callback(cq)
    if data.startswith("tm:"):
        return _menu_callback(cq)
    if data.startswith("ps:"):
        return _partner_callback(cq)
    msg = update.get("message") or {}
    if (msg.get("chat") or {}).get("type") == "private":
        return _private_message(msg, album_wait)
    if "callback_query" in update:
        cq = update["callback_query"]
        tg_id = cq.get("from", {}).get("id")
        who = cq.get("from", {}).get("username") or cq.get("from", {}).get("first_name") or str(tg_id)
        role, user = _role_of(tg_id)
        answer = _handle_callback(cq.get("data", ""), role, user, who)
        if config.telegram_configured():
            try:
                _call("answerCallbackQuery", {"callback_query_id": cq["id"], "text": answer[:190], "show_alert": len(answer) > 60})
                if cq.get("message") and answer.startswith("✅"):
                    _call("sendMessage", {"chat_id": cq["message"]["chat"]["id"], "text": f"{answer} — {who}",
                                          "reply_to_message_id": cq["message"]["message_id"]})
            except (urllib.error.URLError, TimeoutError):
                pass
        return {"answer": answer}
    text = (msg.get("text") or "").strip()
    if text.startswith(("/cost", "/price")):
        role, user = _role_of(msg.get("from", {}).get("id"))
        answer = _handle_command(text, role, user, msg.get("from", {}).get("username") or "tg")
        if config.telegram_configured():
            try:
                _call("sendMessage", {"chat_id": msg["chat"]["id"], "text": answer, "reply_to_message_id": msg.get("message_id")})
            except (urllib.error.URLError, TimeoutError):
                pass
        return {"answer": answer}
    return {"answer": "ignored"}


def _handle_callback(data: str, role: str | None, user: dict | None, who: str) -> str:
    if role is None:
        return "⛔ У вас немає прав керувати заявками"
    try:
        _, rid, action = data.split(":")
        rid = int(rid)
    except ValueError:
        return "Некоректна дія"
    try:
        if action == "SETPRICE":
            r = rs.get_request(rid)
            return (f"Встановіть ціну в адмінці: {config.PUBLIC_BASE_URL}/admin/model-quotes?id={rid} "
                    f"або командою /price {r['number']} <позиція> <грн>" if role == "admin"
                    else f"Внесіть собівартість: /cost {r['number']} <позиція> <грн>")
        if action == "CONFIRM":
            if role != "admin":
                return "⛔ Погоджує кінцеву ціну лише власник"
            r = rs.confirm_quote(rid, user or {"id": None, "name": who}, source="telegram")
            return f"✅ Пропозицію надіслано клієнту: {fmt_uah(sum(i['confirmed_total_kop'] for i in r['items']))}"
        r = rs.change_status(rid, action, actor=user, actor_label=f"tg:{who}", role=role, source="telegram")
        return f"✅ Статус: {r['status_label']}"
    except rs.RequestError as exc:
        return f"⚠️ {exc}"


def _handle_command(text: str, role: str | None, user: dict | None, who: str) -> str:
    if role is None:
        return "⛔ Немає прав"
    parts = text.split()
    if len(parts) != 4:
        return "Формат: /cost <№ заявки> <позиція> <грн>  або  /price <№ заявки> <позиція> <грн>"
    cmd, number, pos, amount = parts
    try:
        r = rs.by_number_or_id(number)
        item = next((i for i in r["items"] if str(i["position"]) == pos), None)
        if not item:
            return "Позицію не знайдено"
        kop = uah_to_kop(amount.replace(",", "."))
        if cmd.startswith("/cost"):
            rs.supplier_quote(r["id"], item["id"], user or {"id": None, "role": role}, {"unit_cost_kop": kop}, source="telegram")
            return f"Собівартість позиції {pos} заявки №{number}: {fmt_uah(kop)} за од. (бачить лише власник)"
        if role != "admin":
            return "⛔ Роздрібну ціну встановлює власник"
        rs.set_item_price(r["id"], item["id"], kop, user or {"id": None}, source="telegram")
        return f"Ціну позиції {pos} заявки №{number} встановлено: {fmt_uah(kop)} за од. Натисніть «Погодити», щоб надіслати клієнту."
    except (rs.RequestError, ValueError) as exc:
        return f"⚠️ {exc}"


def handle_update_async(update: dict) -> None:
    """Webhook: answer Telegram immediately, process in a thread (the language model can take several seconds)."""
    def run():
        try:
            handle_update(update)
        except Exception as exc:  # noqa: BLE001 — never let one bad update kill the worker silently
            try:
                _log(None, "update", "FAILED", {"update_id": update.get("update_id")}, f"{type(exc).__name__}: {exc}"[:500])
            except Exception:  # noqa: BLE001
                pass
        finally:
            conn = getattr(db._local, "conn", None)
            if conn is not None:
                conn.close()
                db._local.conn = None
    threading.Thread(target=run, daemon=True).start()


def poll_forever(stop=lambda: False) -> None:
    """Long polling (getUpdates) for running the bot without a public HTTPS address. Not together with a webhook."""
    import time
    if not config.telegram_bot_ready():
        raise RuntimeError("TELEGRAM_BOT_TOKEN не задано")
    _call("deleteWebhook", {"drop_pending_updates": False})
    offset = None
    while not stop():
        try:
            res = _call("getUpdates", {"timeout": 50, **({"offset": offset} if offset else {}),
                                       "allowed_updates": ["message", "callback_query"]}, timeout=65)
        except (urllib.error.URLError, TimeoutError, ValueError):
            time.sleep(3)
            continue
        for upd in res.get("result", []):
            offset = upd["update_id"] + 1
            handle_update_async(upd)
