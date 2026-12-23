"""Token-based connectors (0.31.0): Slack, Notion, GitHub, Telegram — configured with env keys (no OAuth dance).

Each connector exposes a few safe actions (read-first, or send message) via :func:`call`; status only reports
configured/labels (never token values). Tokens are read from the environment passed in (or ``os.environ``):
  SLACK_BOT_TOKEN, NOTION_TOKEN, GITHUB_TOKEN / VANI_GITHUB_TOKEN, VANI_TELEGRAM_TOKEN (+ VANI_TELEGRAM_CHAT).
Feature switch: ``connectors`` (VANI_CONNECTORS=false disables). Exposed to MCP clients through the Deep MCP server
tools ``deep_connector_list`` / ``deep_connector_call``.
"""
from __future__ import annotations

import os
import re

from . import features

FEATURE_ID = "connectors"
CONNECTORS = (
    {"id": "slack", "label": "Slack", "env": ("SLACK_BOT_TOKEN",), "actions": ("list_channels", "post_message")},
    {"id": "notion", "label": "Notion", "env": ("NOTION_TOKEN",), "actions": ("search",)},
    {"id": "github", "label": "GitHub", "env": ("GITHUB_TOKEN", "VANI_GITHUB_TOKEN"), "actions": ("notifications",)},
    {"id": "telegram", "label": "Telegram", "env": ("VANI_TELEGRAM_TOKEN",), "actions": ("send_message",)},
)
_UA = "Deep-Connectors/0.31"


def _env(name: str, env=None) -> str:
    if callable(env):
        return str(env(name) or "").strip()
    if isinstance(env, dict):
        return str(env.get(name) or "").strip()
    return str(os.environ.get(name) or "").strip()


def _on(env=None) -> bool:
    return bool(features.on(FEATURE_ID, env=env if isinstance(env, dict) else None))


def status(env=None) -> list[dict]:
    """Connector list with configured flags/actions only (never tokens)."""
    out = []
    on = _on(env)
    for c in CONNECTORS:
        configured = bool(on and any(_env(n, env) for n in c["env"]))
        out.append({"id": c["id"], "label": c["label"], "configured": configured, "actions": list(c["actions"])})
    return out


def configured(env=None) -> list[str]:
    return [c["id"] for c in status(env) if c["configured"]]


def _scrub(text: str) -> str:
    return re.sub(r"bot\d+:[A-Za-z0-9_-]+", "bot***", str(text or ""))


def _http_json(method: str, url: str, *, token: str = "", payload=None, headers=None, timeout: float = 15):
    import requests
    h = {"User-Agent": _UA}
    if token:
        h["Authorization"] = "Bearer " + token
    h.update(headers or {})
    r = requests.request(method, url, headers=h, json=payload, timeout=timeout)
    try:
        data = r.json()
    except Exception:
        data = {"raw": (r.text or "")[:300]}
    if r.status_code >= 400:
        raise RuntimeError(f"HTTP {r.status_code}: {_scrub(str(data))[:160]}")
    return data


def _notion_title(row: dict) -> str:
    props = row.get("properties") if isinstance(row.get("properties"), dict) else {}
    for val in props.values():
        if isinstance(val, dict) and val.get("type") == "title":
            parts = val.get("title") or []
            txt = "".join(str(p.get("plain_text") or p.get("text", {}).get("content") or "") for p in parts if isinstance(p, dict))
            if txt.strip():
                return txt.strip()[:160]
    for key in ("title",):
        parts = row.get(key) or []
        if isinstance(parts, list):
            txt = "".join(str(p.get("plain_text") or "") for p in parts if isinstance(p, dict))
            if txt.strip():
                return txt.strip()[:160]
    return str(row.get("id") or "Untitled")[:80]


def call(connector: str, action: str, args: dict | None = None, env=None) -> dict:
    """Run a connector action → ``{ok, connector, action, data|error}`` (errors are token-scrubbed)."""
    cid, act = str(connector or "").strip().lower(), str(action or "").strip().lower()
    a = args if isinstance(args, dict) else {}
    out = {"ok": False, "connector": cid, "action": act}
    if not _on(env):
        return {**out, "error": "Connectors feature off hai (VANI_CONNECTORS=false)."}
    try:
        if cid == "slack":
            tok = _env("SLACK_BOT_TOKEN", env)
            if not tok:
                return {**out, "error": "SLACK_BOT_TOKEN set nahi hai."}
            if act in ("list_channels", "channels"):
                data = _http_json("GET", "https://slack.com/api/conversations.list?limit=50&exclude_archived=true", token=tok)
                if not data.get("ok"):
                    raise RuntimeError(str(data.get("error") or "slack error"))
                return {**out, "ok": True, "data": {"channels": [{"id": ch.get("id"), "name": ch.get("name")} for ch in (data.get("channels") or [])][:50]}}
            if act in ("post_message", "post", "send_message"):
                ch, text = str(a.get("channel") or "").strip(), str(a.get("text") or "").strip()[:3000]
                if not ch or not text:
                    raise ValueError("channel aur text dono chahiye.")
                data = _http_json("POST", "https://slack.com/api/chat.postMessage", token=tok,
                                  payload={"channel": ch, "text": text})
                if not data.get("ok"):
                    raise RuntimeError(str(data.get("error") or "slack error"))
                return {**out, "ok": True, "data": {"channel": data.get("channel"), "ts": data.get("ts")}}
            raise ValueError("Slack action: list_channels ya post_message.")
        if cid == "notion":
            tok = _env("NOTION_TOKEN", env)
            if not tok:
                return {**out, "error": "NOTION_TOKEN set nahi hai."}
            if act != "search":
                raise ValueError("Notion action: search.")
            payload = {"page_size": max(1, min(25, int(a.get("limit") or 10)))}
            q = str(a.get("query") or "").strip()
            if q:
                payload["query"] = q[:200]
            data = _http_json("POST", "https://api.notion.com/v1/search", token=tok, payload=payload,
                              headers={"Notion-Version": "2022-06-28"})
            items = [{"id": r.get("id"), "type": r.get("object"), "title": _notion_title(r), "url": r.get("url")}
                     for r in (data.get("results") or []) if isinstance(r, dict)][:20]
            return {**out, "ok": True, "data": {"results": items}}
        if cid == "github":
            tok = _env("GITHUB_TOKEN", env) or _env("VANI_GITHUB_TOKEN", env)
            if not tok:
                return {**out, "error": "GITHUB_TOKEN set nahi hai."}
            if act != "notifications":
                raise ValueError("GitHub action: notifications.")
            data = _http_json("GET", "https://api.github.com/notifications?all=false&per_page=20", token=tok,
                              headers={"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"})
            items = [{"id": n.get("id"), "title": (n.get("subject") or {}).get("title"),
                      "type": (n.get("subject") or {}).get("type"), "repo": (n.get("repository") or {}).get("full_name"),
                      "unread": bool(n.get("unread"))} for n in (data if isinstance(data, list) else []) if isinstance(n, dict)][:20]
            return {**out, "ok": True, "data": {"notifications": items}}
        if cid == "telegram":
            tok = _env("VANI_TELEGRAM_TOKEN", env)
            if not tok:
                return {**out, "error": "VANI_TELEGRAM_TOKEN set nahi hai."}
            if act != "send_message":
                raise ValueError("Telegram action: send_message.")
            chat = str(a.get("chat") or _env("VANI_TELEGRAM_CHAT", env) or _env("VANI_TELEGRAM_ALLOWED_CHATS", env).split(",")[0]).strip()
            text = str(a.get("text") or "").strip()[:3500]
            if not chat or not text:
                raise ValueError("chat aur text dono chahiye (ya VANI_TELEGRAM_CHAT set karo).")
            data = _http_json("POST", f"https://api.telegram.org/bot{tok}/sendMessage", payload={"chat_id": chat, "text": text})
            if not data.get("ok"):
                raise RuntimeError("telegram sendMessage failed")
            return {**out, "ok": True, "data": {"message_id": (data.get("result") or {}).get("message_id")}}
        return {**out, "error": f"Unknown connector {connector!r} (slack, notion, github, telegram)."}
    except Exception as e:
        return {**out, "error": _scrub(f"{type(e).__name__}: {str(e)[:180]}")}
