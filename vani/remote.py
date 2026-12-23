"""Phone / remote integrations (0.18.0): QR pairing image, two-way Telegram bot, WhatsApp notifications."""
from __future__ import annotations

import io
import os
import threading
import time

_LOCK = threading.Lock()
_BOT: "TelegramBot | None" = None


def qr_png(data: str) -> bytes:
    """PNG bytes of a QR code for ``data`` (used for phone/portal pairing on the LAN)."""
    try:
        import qrcode
        from qrcode.constants import ERROR_CORRECT_M
    except Exception as e:  # pragma: no cover
        raise RuntimeError("QR codes need the 'qrcode' package (pip install qrcode)") from e
    if not str(data or "").strip():
        raise ValueError("Nothing to encode in the QR code.")
    qr = qrcode.QRCode(version=None, error_correction=ERROR_CORRECT_M, box_size=7, border=2)
    qr.add_data(str(data))
    qr.make(fit=True)
    img = qr.make_image(fill_color="#0f1729", back_color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


# ---------------- Telegram (two-way) ----------------
def _env(env=None):
    return env if callable(env) else (env or os.environ).get


def _base(env=None) -> str:
    return (_env(env)("VANI_TELEGRAM_API_BASE") or "https://api.telegram.org").rstrip("/")


def telegram_allowed(env=None) -> set[str]:
    get = _env(env)
    raw = (get("VANI_TELEGRAM_ALLOWED_CHATS") or get("VANI_TELEGRAM_CHAT") or "").strip()
    return {x.strip() for x in raw.replace(";", ",").split(",") if x.strip()}


def _tg_request(method: str, token: str, params: dict | None = None, timeout: float = 35.0, env=None) -> dict:
    """One Telegram Bot API call (monkeypatched in tests)."""
    import requests
    url = f"{_base(env)}/bot{token}/{method}"
    r = requests.post(url, json=params or {}, timeout=timeout)
    try:
        return r.json() if r.content else {"ok": r.ok}
    except Exception:
        return {"ok": getattr(r, "ok", False)}


def telegram_poll_once(token: str, offset: int = 0, timeout: int = 1, env=None) -> list[dict]:
    res = _tg_request("getUpdates", token, {"offset": offset, "timeout": timeout}, timeout=timeout + 10, env=env)
    out = []
    if not isinstance(res, dict) or not res.get("ok"):
        return out
    for u in res.get("result") or []:
        uid = int(u.get("update_id", 0) or 0)
        msg = u.get("message") or u.get("edited_message") or {}
        text = str(msg.get("text") or "").strip()
        chat_id = str((msg.get("chat") or {}).get("id") or "")
        if text and chat_id:
            out.append({"update_id": uid, "chat_id": chat_id, "text": text})
    return out


def telegram_send(token: str, chat_id: str, text: str, env=None) -> bool:
    res = _tg_request("sendMessage", token, {"chat_id": chat_id, "text": str(text or "")[:3900]}, timeout=10, env=env)
    return bool(isinstance(res, dict) and res.get("ok"))


class TelegramBot(threading.Thread):
    """Long-poll Telegram: whitelisted chats can send commands to Deep and get the queued acknowledgement."""

    def __init__(self, on_command, token: str | None = None, allowed=None, stop_event=None, env=None,
                 poll_timeout: int = 20):
        super().__init__(daemon=True, name="deep-telegram-bot")
        get = _env(env)
        self.token = (token or get("VANI_TELEGRAM_TOKEN") or "").strip()
        self.on_command = on_command
        self.allowed = set(allowed) if allowed is not None else telegram_allowed(get)
        self.stop_event = stop_event or threading.Event()
        self.env = get
        self.poll_timeout = max(0, int(poll_timeout))
        self.offset = 0
        self.handled = 0
        self.last_error = ""

    def run(self) -> None:
        if not self.token:
            return
        while not self.stop_event.is_set():
            try:
                ups = telegram_poll_once(self.token, self.offset, timeout=self.poll_timeout, env=self.env)
                for u in ups:
                    self.offset = max(self.offset, int(u["update_id"]) + 1)
                    chat, text = u["chat_id"], u["text"]
                    if not self.allowed or chat not in self.allowed:  # secure default: empty allowlist = nobody
                        telegram_send(self.token, chat, "Ye chat authorised nahi hai. VANI_TELEGRAM_CHAT / "
                                                          "VANI_TELEGRAM_ALLOWED_CHATS me apni chat id allowlist karo.", env=self.env)
                        continue
                    cmd = text.strip()
                    if cmd.startswith("/start"):
                        telegram_send(self.token, chat, "Deep yahan hai. Command bhejo — jaise 'morning briefing' ya 'open youtube'.", env=self.env)
                        continue
                    telegram_send(self.token, chat, f"⏳ Queued in Deep: {cmd[:200]}", env=self.env)
                    try:
                        self.on_command(cmd)
                        self.handled += 1
                    except Exception as e:
                        self.last_error = f"{type(e).__name__}: {str(e)[:120]}"
                        telegram_send(self.token, chat, f"Deep ne command nahi liya: {self.last_error}", env=self.env)
                self.last_error = ""
            except Exception as e:
                self.last_error = f"{type(e).__name__}: {str(e)[:120]}"
                print(f"[telegram] poll failed: {self.last_error}")
                self.stop_event.wait(5)
                continue
            if not ups and self.poll_timeout <= 0:
                self.stop_event.wait(1.0)


def start_telegram(on_command, stop_event=None, env=None) -> TelegramBot | None:
    global _BOT
    get = _env(env)
    token = (get("VANI_TELEGRAM_TOKEN") or "").strip()
    if not token:
        return None
    with _LOCK:
        if _BOT is not None and _BOT.is_alive():
            return _BOT
        _BOT = TelegramBot(on_command, token=token, stop_event=stop_event, env=get)
        if not _BOT.allowed:
            print("[telegram] warning: no allowed chat id set (VANI_TELEGRAM_CHAT / VANI_TELEGRAM_ALLOWED_CHATS); "
                  "all incoming chats will be rejected")
        _BOT.start()
        return _BOT


def stop_telegram() -> None:
    global _BOT
    with _LOCK:
        b, _BOT = _BOT, None
    if b is not None:
        b.stop_event.set()


def telegram_active() -> bool:
    return bool(_BOT is not None and _BOT.is_alive())


# ---------------- WhatsApp (outgoing notifications; inbound needs a public webhook) ----------------
def whatsapp_send(text: str, env=None) -> bool:
    get = _env(env)
    token, phone_id, to = (get("VANI_WHATSAPP_TOKEN") or "").strip(), (get("VANI_WHATSAPP_PHONE_ID") or "").strip(), (get("VANI_WHATSAPP_TO") or "").strip()
    if not (token and phone_id and to):
        return False
    try:
        import requests
        r = requests.post(f"https://graph.facebook.com/v19.0/{phone_id}/messages",
                          headers={"Authorization": f"Bearer {token}"},
                          json={"messaging_product": "whatsapp", "to": to, "type": "text", "text": {"body": str(text or "")[:3900]}},
                          timeout=8)
        return bool(getattr(r, "ok", False))
    except Exception as e:
        print(f"[remote] whatsapp failed: {type(e).__name__}: {str(e)[:80]}")
        return False


def remote_status(env=None) -> dict:
    get = _env(env)
    tg = {
        "configured": bool((get("VANI_TELEGRAM_TOKEN") or "").strip()),
        "chat_set": bool((get("VANI_TELEGRAM_CHAT") or "").strip()),
        "allowed_chats": len(telegram_allowed(get)),
        "bot_active": telegram_active(),
        "polling": bool(_BOT is not None and _BOT.is_alive()),
    }
    wa = {"configured": bool((get("VANI_WHATSAPP_TOKEN") or "").strip() and (get("VANI_WHATSAPP_PHONE_ID") or "").strip()
                             and (get("VANI_WHATSAPP_TO") or "").strip())}
    qr_ok = True
    try:
        import qrcode  # noqa: F401
    except Exception:
        qr_ok = False
    return {"telegram": tg, "whatsapp": wa, "qr_available": qr_ok}
