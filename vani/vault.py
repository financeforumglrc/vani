"""Deep's personal memory vault: facts and preferences stored only on this PC.

Encrypted with Windows DPAPI (the logged-in Windows user can unlock it; copying the file to another
account or PC does not reveal its contents). If DPAPI is unavailable the vault falls back to plain JSON.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path


def data_dir() -> Path:
    base = os.environ.get("VANI_DATA_DIR")
    return Path(base) if base else Path(os.environ.get("LOCALAPPDATA", ".")) / "Vani"


FILE = data_dir() / "vault.dat"
LOCK = threading.RLock()
_MAGIC = b"DEEPVLT1\n"
_STOP = {
    "my", "the", "a", "an", "is", "are", "was", "were", "what", "whats", "about", "me", "do", "does", "you",
    "know", "remember", "tell", "please", "of", "for", "and", "to", "in", "on", "it", "that", "this", "from",
    "have", "has", "with", "kya", "hai", "mera", "meri", "mujhe", "batao", "yaad", "rakho", "ka", "ki", "ke",
}
_FORM_WORDS = re.compile(r"\b(fill|form|details?|about me|my info|profile|apply|application|register|sign ?up|"
                         r"booking|checkout|resume|address|email|phone|contact)\b", re.I)


def _dpapi():
    try:
        import win32crypt
        return win32crypt
    except Exception:
        return None


def normalize_key(key: str) -> str:
    k = re.sub(r"\s+", " ", (key or "").strip().lower())
    k = re.sub(r"^(?:remember|that|my|our|the|mera|meri)\s+", "", k)
    k = re.sub(r"\s+(?:is|are|was|hai|hain|kya)$", "", k).strip(" ?.!,:;-")
    return k


def _tokens(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9@._+-]{2,}", (text or "").lower()) if w not in _STOP}


class Vault:
    def __init__(self, path: str | Path | None = None, encrypt: bool = True):
        self.path = Path(path) if path else FILE
        self.encrypt = encrypt
        self.data = self._load()

    # ---------- storage ----------
    def _load(self) -> dict:
        try:
            raw = self.path.read_bytes()
        except OSError:
            return {"facts": {}}
        if raw.startswith(_MAGIC):
            api = _dpapi()
            if api is None:
                raise RuntimeError("this vault is encrypted with Windows DPAPI, which is not available")
            try:
                text = api.CryptUnprotectData(raw[len(_MAGIC):], None, None, None, 0)[1].decode("utf-8")
            except Exception as e:
                raise RuntimeError(f"could not unlock the vault ({type(e).__name__})") from e
        else:
            text = raw.decode("utf-8", errors="replace")
        try:
            data = json.loads(text)
            if isinstance(data, dict) and isinstance(data.get("facts"), dict):
                return data
        except Exception:
            pass
        return {"facts": {}}

    def _save(self) -> None:
        payload = json.dumps(self.data, ensure_ascii=False, indent=1).encode("utf-8")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        api = _dpapi() if self.encrypt else None
        blob = _MAGIC + api.CryptProtectData(payload, "Deep memory vault", None, None, None, 0) if api is not None else payload
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_bytes(blob)
        os.replace(tmp, self.path)

    # ---------- write ----------
    def remember(self, key: str, value: str) -> str:
        k = normalize_key(key)
        v = re.sub(r"\s+", " ", (value or "").strip())
        if not k or len(k) > 80:
            raise ValueError("Give the fact a short name, like: remember my roll number is 2024CS101.")
        if not v or len(v) > 1000:
            raise ValueError("The value must be between 1 and 1000 characters.")
        self.data["facts"][k] = {"value": v, "updated": time.strftime("%Y-%m-%d %H:%M:%S")}
        self._save()
        return k

    def remember_auto(self, text: str) -> tuple[str, str]:
        """'my X is Y' becomes key X; anything else is stored as a searchable note."""
        t = re.sub(r"\s+", " ", (text or "").strip()).rstrip(" .")
        if not t:
            raise ValueError("Nothing to remember.")
        m = re.match(r"^(?:(?:that|ki)\s+)?(?:my\s+|mera\s+|meri\s+)?(.{1,60}?)\s+(?:is|are|was|=|:|hai)\s+(.+)$", t, re.I)
        if m:
            k = normalize_key(m.group(1))
            if k and _tokens(k) and len(k) <= 60 and len(m.group(2).strip()) >= 1:
                return self.remember(k, m.group(2)), m.group(2).strip()
        words = [w for w in re.findall(r"[A-Za-z0-9@._+-]+", t) if w.lower() not in _STOP]
        base = normalize_key(" ".join(words[:5])) or "note"
        base = base[:50]
        k, n = base, 2
        while k in self.data["facts"]:
            k = f"{base} {n}"
            n += 1
        self.data["facts"][k] = {"value": t[:1000], "updated": time.strftime("%Y-%m-%d %H:%M:%S")}
        self._save()
        return k, t[:1000]

    def forget(self, key: str) -> str:
        q = normalize_key(key)
        facts = self.data["facts"]
        if q in facts:
            del facts[q]
            self._save()
            return q
        hits = self.search(q, limit=1)
        if hits and hits[0][2] >= 2:
            del facts[hits[0][0]]
            self._save()
            return hits[0][0]
        return ""

    def clear(self) -> int:
        n = len(self.data["facts"])
        self.data = {"facts": {}}
        if self.path.exists():
            self._save()
        return n

    # ---------- read ----------
    def get(self, key: str) -> tuple[str, str] | None:
        q = normalize_key(key)
        facts = self.data["facts"]
        if q in facts:
            return q, facts[q]["value"]
        hits = [(k, d["value"]) for k, d in facts.items() if q and (q in k or k in q)]
        return hits[0] if hits else None

    def search(self, query: str, limit: int = 5) -> list[tuple[str, str, int]]:
        qt = _tokens(query)
        out = []
        for k, d in self.data["facts"].items():
            kt, vt = _tokens(k), _tokens(d.get("value", ""))
            score = 3 * len(qt & kt) + len(qt & vt)
            if query and query.strip().lower() in (k + " " + d.get("value", "")).lower():
                score += 1
            out.append((k, d.get("value", ""), score, d.get("updated", "")))
        out.sort(key=lambda x: (x[2], x[3]), reverse=True)
        if not qt:  # no search words: show the most recently updated facts
            return [(k, v, 0) for k, v, _, _ in out[:limit]]
        return [(k, v, s) for k, v, s, _ in out if s > 0][:limit]

    def list_all(self, limit: int = 40) -> list[tuple[str, str]]:
        rows = sorted(self.data["facts"].items(), key=lambda kv: kv[1].get("updated", ""), reverse=True)
        return [(k, d["value"]) for k, d in rows[:limit]]

    def __len__(self) -> int:
        return len(self.data["facts"])

    def context_for(self, query: str, max_items: int = 6, max_chars: int = 700) -> str:
        """A compact block of facts worth showing the agent for this command ('' when nothing fits)."""
        if not self.data["facts"]:
            return ""
        if _FORM_WORDS.search(query or ""):
            rows = self.list_all(max_items)
        else:
            rows = [(k, v) for k, v, _ in self.search(query, limit=max_items) if _tokens(query) & (_tokens(k) | _tokens(v))]
        lines, total = [], 0
        for k, v in rows:
            line = f"- {k}: {v[:180]}"
            if total + len(line) > max_chars:
                break
            lines.append(line)
            total += len(line) + 1
        return "\n".join(lines)


def default_vault() -> Vault:
    return Vault()
