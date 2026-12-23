"""Fix names the speech model mishears ("Clot Academy" -> "Claude Academy").

A word is swapped for a known name only when both sound alike (same consonant skeleton, same
first sound) and the heard word is capitalised, i.e. the speech model itself took it for a name.
Add your own names with VANI_VOCAB="Name1,Name2" in .env.
"""
from __future__ import annotations

import os
import re

DEFAULT = ("Claude", "Deep", "Deepanshu", "Deep ki Vani", "Vani", "Upwork", "Filmora", "Gemini", "Langfuse", "Miro",
           "Excalidraw", "GitHub", "Grafana", "Coursera", "Udemy", "LinkedIn", "Gmail", "YouTube",
           "SenseNova", "OpenCode", "OpenRouter", "Nemotron", "Antakshari", "Shayari",
           "WhatsApp", "Telegram", "Power BI", "Tally")

# domain words given to Whisper/Gemini transcription as hotwords (names, places, apps, finance terms the user uses)
DOMAIN_TERMS = (
    "Deepanshu", "Deepanshu Sharma", "Deep", "Deep ki Vani", "Vani", "Claude", "Claude Code", "Gmail", "YouTube",
    "Google Drive", "SenseNova", "SenseTime", "OpenCode", "OpenRouter", "Nemotron", "Groq", "Gemini", "WhatsApp",
    "Telegram", "Tally", "Power BI", "UPI", "GST", "ROC", "IFC", "ARIMA", "Prophet", "Finance", "FinTech",
    "Antakshari", "Shayari", "Trivia", "Stone Paper Scissors", "Rock Paper Scissors", "Meme", "Workflow",
    "Owner Lock", "Voice Print",
)


def hotwords() -> str:
    """Comma-separated vocabulary for local/Gemini speech recognition (wake names + owner/domain words)."""
    extra = [n.strip() for n in os.environ.get("VANI_VOCAB", "").split(",") if n.strip()]
    return ", ".join(dict.fromkeys([*DOMAIN_TERMS, *extra]))

# everyday words that sound like a known name: never swapped
COMMON = {"cloud", "clouds", "cold", "colt", "cult", "clout", "could", "called", "quilt", "clued", "glide",
          "fan", "fun", "fine", "phone", "van", "vine", "when", "win", "wine", "fen", "fin", "vain", "vein",
          "more", "mere", "mire", "mirror", "mary", "moore", "mira", "mayor", "maori",
          "gimmie", "gym", "game", "gamey", "upward", "upwards", "film", "films", "grafana",
          "you", "youtube", "link", "linked", "mail", "email"}

_MAP = str.maketrans({"c": "k", "q": "k", "d": "t", "b": "p", "z": "s", "v": "f", "w": "f", "j": "g"})


def _sound(word: str) -> str:
    w = word.lower().replace("ph", "f").replace("ck", "k")
    w = re.sub(r"[^a-z]", "", w).translate(_MAP)
    if not w:
        return ""
    first = "a" if w[0] in "aeiouy" else w[0]
    rest = re.sub(r"[aeiouyh]", "", w[1:])
    return re.sub(r"(.)\1+", r"\1", first + rest)


def _names() -> list[str]:
    extra = [n.strip() for n in os.environ.get("VANI_VOCAB", "").split(",") if n.strip()]
    return list(dict.fromkeys(extra + list(DEFAULT)))


def fix_names(text: str) -> str:
    names = {}
    for n in _names():
        names.setdefault(_sound(n), n)

    def swap(m: re.Match) -> str:
        word = m.group(0)
        if not word[0].isupper() or len(word) < 3 or word.lower() in COMMON:
            return word
        known = names.get(_sound(word))
        if not known or known.lower() == word.lower():
            return word
        return known

    return re.sub(r"[A-Za-z]+", swap, text)
