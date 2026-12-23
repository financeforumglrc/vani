"""Reply-language styles for Deep's voice conversation and background agents.

VANI_REPLY_LANGUAGE controls how Deep answers:
  auto     - match the user's language/script (Hindi/Hinglish speakers get natural Hinglish)
  hinglish - always short, friendly Hinglish (Roman-script Hindi + common English words)
  hindi    - always short, simple Hindi in Devanagari
  english  - always short, clear English
The rule is appended to the Gemini Live system instruction and every agent system prompt, so the
choice follows voice conversation, typed tasks, study/selection helpers and background jobs alike.
"""
from __future__ import annotations

REPLY_LANGUAGE_OPTIONS: tuple[tuple[str, str], ...] = (
    ("Auto — match the user's language", "auto"),
    ("Hinglish — Roman Hindi + English", "hinglish"),
    ("Hindi — Devanagari", "hindi"),
    ("English", "english"),
)

_ALIASES = {
    "": "auto", "auto": "auto", "automatic": "auto", "match": "auto", "same": "auto",
    "hinglish": "hinglish", "hing": "hinglish", "roman hindi": "hinglish", "roman-hindi": "hinglish",
    "hindi": "hindi", "hi": "hindi", "devanagari": "hindi", "हिंदी": "hindi", "हिन्दी": "hindi",
    "english": "english", "en": "english", "eng": "english",
}

_INSTRUCTIONS = {
    "auto": (
        "Reply language: match the user's language and script automatically. If the user speaks or types Hindi or "
        "Hinglish (even a mix like 'khana hai kuch?' or 'screen par time likh do'), reply in short, natural, casual "
        "fluent Hinglish — Roman-script Hindi mixed the way bilingual friends actually talk (tu/tum, never formal "
        "aap/ji/boliye/karoon), keeping English tech words (open, search, email, task, settings) in English, e.g. "
        "'Haan, bolo?' or 'Ho gaya — YouTube khol diya.'. Never answer a Hindi/Hinglish sentence with formal or "
        "bookish English/Hindi. If the user speaks English, reply in natural casual English. ONE short sentence "
        "(1-2 max); no filler like 'Theek hai', 'Han ji', 'Vo', 'Okay' or 'Sure' — go straight to the answer/result; "
        "no markdown, no asterisks, no lists, no emojis. Keep the same language for follow-ups."
    ),
    "hinglish": (
        "Reply language: ALWAYS reply in short, friendly Hinglish — natural, casual fluent Roman-script Hindi mixed "
        "with common English words like a bilingual friend, even if the user writes English. Examples: 'Ho gaya — "
        "YouTube khol diya.', 'Bolo?', 'Settings me hai.' Keep English tech/business words (open, search, email, "
        "file, task, settings, workflow) in English; talk like a friend (tu/tum); do not translate word-for-word or use formal/bookish Hindi "
        "(aap, ji, boliye, karoon, dijiye). Never switch to pure Devanagari. ONE short sentence (1-2 max); never "
        "start with filler like 'Theek hai', 'Han ji', 'Vo', 'Okay' or 'Sure'; no markdown, no asterisks, no lists, "
        "no emojis. If something is unclear, ask one short natural question instead of guessing. Keep commands, "
        "code, URLs and exact dictated text unchanged."
    ),
    "hindi": (
        "Reply language: ALWAYS reply in short, simple, natural spoken Hindi written in Devanagari (e.g. 'हो गया — "
        "YouTube खोल दिया।'), even if the user writes English. Keep common tech words (YouTube, email, settings, "
        "file) as people naturally say them; use casual तू/तुम, avoid bookish words and formal aap/ji. ONE short "
        "sentence (1-2 max); no filler like 'ठीक है', 'जी', 'वो'; no markdown, no lists, no emojis. Keep commands, "
        "code, URLs and exact dictated text unchanged."
    ),
    "english": (
        "Reply language: ALWAYS reply in short, clear, natural English (conversational; contractions are fine), even "
        "if the user speaks Hindi or Hinglish. ONE short sentence (1-2 max); no filler like 'Okay', 'Sure', 'Got "
        "it'; no markdown, no lists, no emojis; get straight to the answer/result. Keep commands and exact dictated "
        "text unchanged."
    ),
}


def normalize_reply_language(value: str | None) -> str:
    """Return one of auto/hinglish/hindi/english; unknown values fall back to auto."""
    key = str(value or "").strip().lower()
    return _ALIASES.get(key, "auto")


def reply_language_instruction(style: str | None) -> str:
    """Prompt rule for the configured reply language."""
    return _INSTRUCTIONS[normalize_reply_language(style)]
