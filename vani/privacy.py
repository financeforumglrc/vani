"""Cloud privacy controls: which personal categories are withheld from cloud AI prompts.

Everything Deep knows stays local (DPAPI vault + local Second Brain). This module adds a user-controlled extra layer:
before owner memory, vault facts or Second Brain snippets are sent to a cloud AI model, values belonging to blocked
categories are replaced with ``[hidden]`` and Second Brain snippets can be skipped entirely. Local features (form
autofill from the encrypted profile, local search, the portal on this PC) keep using the full data.

Settings live only on this PC in ``%LOCALAPPDATA%\\Vani\\privacy.json`` (category ids only — never the values).
"""
from __future__ import annotations

import json
import os
import re
import threading
import time

from .vault import data_dir

FILE = data_dir() / "privacy.json"
_LOCK = threading.RLock()
_STATS = {"redactions": 0, "blocks": 0}  # since process start
MIN_VALUE_LEN = 5

CATEGORIES: dict[str, dict] = {
    "contact": {"label": "Contact info (email, phone)", "profile": ["email", "phone"]},
    "address": {"label": "Home address (address, city, state, PIN)", "profile": ["address", "address2", "city", "state",
                                                                                  "pincode"]},
    "identity": {"label": "Identity (DOB, age, gender, roll number, resume path)",
                 "profile": ["dob", "age", "gender", "nationality", "roll_number", "resume_path"]},
    "education": {"label": "Education & scores",
                  "profile": ["college", "degree", "branch", "grad_year", "education", "tenth_score", "twelfth_score",
                              "graduation_score", "mba_score", "mcom_score", "bcom_score", "pg_cert_score"]},
    "work": {"label": "Work history, skills & projects",
             "profile": ["current_company", "headline", "summary", "experience", "skills", "certifications",
                         "achievements", "projects", "positions", "extracurricular", "languages",
                         "work_experience_months"]},
    "owner_facts": {"label": "Owner facts stored in the vault", "vault_prefix": "owner."},
    "vault_facts": {"label": "Other remembered vault facts", "vault_other": True},
    "brain_snippets": {"label": "Second Brain snippets (PDFs, CV text, notes, repos)", "context": True},
}


def _load_raw() -> dict:
    try:
        data = json.loads(FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def blocked() -> set[str]:
    """Category ids currently hidden from cloud AI prompts."""
    data = _load_raw()
    return {str(x) for x in (data.get("blocked") or []) if str(x) in CATEGORIES}


def is_blocked(category: str) -> bool:
    return category in blocked()


def save_blocked(categories) -> set[str]:
    b = sorted({str(x) for x in (categories or []) if str(x) in CATEGORIES})
    data = {"blocked": b, "updated": time.strftime("%Y-%m-%d %H:%M:%S")}
    try:
        FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, FILE)
    except OSError as e:
        raise ValueError(f"Could not save privacy settings: {e}") from e
    return set(b)


def set_blocked(categories) -> dict:
    unknown = [str(x) for x in (categories or []) if str(x) not in CATEGORIES]
    if unknown:
        raise ValueError("Unknown privacy categories: " + ", ".join(unknown))
    save_blocked(categories)
    return snapshot()


def _sensitive_values(cats: set[str]) -> list[str]:
    """Exact values that belong to the blocked categories (local only, never returned to callers)."""
    vals: set[str] = set()
    fields: set[str] = set()
    for c in cats:
        fields.update(CATEGORIES[c].get("profile", ()))
    if fields:
        try:
            from . import profile
            prof = profile.get_profile()
            for k in fields:
                v = str(prof.get(k) or "").strip()
                if MIN_VALUE_LEN <= len(v) <= 1500:
                    vals.add(v)
        except Exception:
            pass
    if "owner_facts" in cats:  # also mask the owner identity constants used in system prompts
        try:
            from . import owner
            for v in (getattr(owner, "OWNER_NAME", ""), getattr(owner, "OWNER_WEBSITE", ""),
                      str(getattr(owner, "OWNER_WEBSITE", "") or "").rstrip("/")):
                v = str(v or "").strip()
                if MIN_VALUE_LEN <= len(v) <= 1500:
                    vals.add(v)
        except Exception:
            pass
    try:
        from . import vault
        for k, v in vault.default_vault().list_all(limit=2000):
            v = str(v or "").strip()
            if not (MIN_VALUE_LEN <= len(v) <= 1500):
                continue
            for c in cats:
                meta = CATEGORIES[c]
                if meta.get("vault_prefix") and k.startswith(meta["vault_prefix"]):
                    vals.add(v)
                elif (meta.get("vault_other") and not k.startswith(("owner.", "profile.", "formmap.", "github."))):
                    vals.add(v)
    except Exception:
        pass
    return sorted(vals, key=len, reverse=True)


def redact(text: str) -> str:
    """Replace every value of a blocked category in ``text`` with ``[hidden]`` before cloud AI sees it."""
    if not text or not isinstance(text, str):
        return text or ""
    cats = blocked()
    if not cats:
        return text
    values = _sensitive_values(cats)
    if not values:
        return text
    out, total = text, 0
    for v in values:
        pat = r"(?<![A-Za-z0-9])" + re.escape(v) + r"(?![A-Za-z0-9])"
        try:
            out, n = re.subn(pat, "[hidden]", out, flags=re.I)
        except re.error:
            n = 0
        total += n
    if total:
        with _LOCK:
            _STATS["redactions"] += total
            _STATS["blocks"] += 1
    return out


def brain_snippets_blocked() -> bool:
    """True when Second Brain snippets must not be sent to cloud AI at all."""
    return is_blocked("brain_snippets")


def snapshot() -> dict:
    """Portal view: category toggles, blocked ids, how many local values are covered and redaction counters."""
    cats = blocked()
    out_cats = []
    for cid, meta in CATEGORIES.items():
        is_ctx = bool(meta.get("context"))
        count = 0 if is_ctx or cid not in cats else len(_sensitive_values({cid}))
        out_cats.append({"id": cid, "label": meta["label"], "blocked": cid in cats,
                         "kind": "snippets" if is_ctx else "values", "values": count})
    return {"enabled": bool(cats), "blocked": sorted(cats), "categories": out_cats,
            "redactions": int(_STATS["redactions"]), "blocks": int(_STATS["blocks"])}


def reset_stats() -> None:
    with _LOCK:
        _STATS["redactions"] = 0
        _STATS["blocks"] = 0
