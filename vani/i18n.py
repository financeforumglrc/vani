"""Small UI phrasebook for English / हिंदी / Hinglish labels (Settings, Features, Onboarding).

Deep's voice and AI already reply in the language you speak. This translates the Settings window chrome and the
new feature group titles when VANI_UI_LANG=hi or hinglish (or Settings → Features language picker). English is
always the default; missing phrases fall back to English. Switch: Settings → Features → Hindi / Hinglish UI.
"""
from __future__ import annotations

import os

from . import features

_EN = {
    "window_title": "Deep settings", "save": "Save and restart Deep", "cancel": "Cancel", "next": "Next →",
    "back": "← Back", "finish": "Start Deep", "skip": "Skip",
    "ai_title": "AI providers — keys for all providers; fallback tries the next automatically",
    "features_title": "Features — turn any feature on or off",
    "features_hint": "Every switch is saved to .env. New AI tasks use the saved switches; network/voice settings apply after restart.",
    "listen_title": "Listening", "voice_title": "Deep's voice", "chrome_title": "Chrome and Windows",
    "features_group": "Features — turn any feature on or off", "language": "UI language (Settings labels)",
    "saved": "Settings are saved in {path}",
    "welcome_title": "Welcome to Deep",
    "welcome_body": "Deep is your voice + text assistant for Chrome and Windows apps: 16 AI providers with automatic fallback, "
                    "Second Brain, coding companion, documents, meeting help and more. Every feature can be turned on or off "
                    "in Settings → Features. This short setup sets your first AI key, checks Chrome Bridge and tests the mic.",
    "keys_title": "1 · AI keys (paste at least one; more later in Settings)",
    "bridge_title": "2 · Chrome Bridge", "bridge_body": "Deep controls Chrome through the Deep Bridge extension. "
                    "Keep the tray app running and Chrome open with the extension enabled.",
    "mic_title": "3 · Microphone", "mic_body": "Deep hears you with Gemini Live (needs the Gemini key) or local Whisper. "
                    "Speak after clicking Test microphone; you can also set this up later.",
}
_HI = {
    "window_title": "Deep सेटिंग्स", "save": "सेव करें और Deep रीस्टार्ट करें", "cancel": "रद्द करें",
    "next": "आगे →", "back": "← पीछे", "finish": "Deep शुरू करें", "skip": "छोड़ें",
    "ai_title": "AI प्रोवाइडर — सभी प्रोवाइडर की कुंजियाँ; विफल होने पर अगला अपने आप आज़माया जाता है",
    "features_title": "फ़ीचर्स — हर फ़ीचर को ऑन या ऑफ़ करें",
    "features_hint": "हर स्विच .env में सेव होता है। नए AI काम सेव किए गए स्विच मानते हैं; नेटवर्क/आवाज़ सेटिंग रीस्टार्ट के बाद लागू होती हैं।",
    "listen_title": "सुनना", "voice_title": "Deep की आवाज़", "chrome_title": "Chrome और Windows",
    "features_group": "फ़ीचर्स — हर फ़ीचर ऑन/ऑफ़ करें", "language": "UI भाषा (सेटिंग्स लेबल)",
    "saved": "सेटिंग्स {path} में सेव होती हैं",
    "welcome_title": "Deep में स्वागत है",
    "welcome_body": "Deep आपका Chrome और Windows ऐप्स के लिए आवाज़ + टेक्स्ट सहायक है: 16 AI प्रोवाइडर (ऑटोमैटिक फ़ॉलबैक), "
                    "सेकंड ब्रेन, कोडिंग कंपैनियन, दस्तावेज़, मीटिंग मदद और बहुत कुछ। हर फ़ीचर Settings → Features में ऑन/ऑफ़ करें।",
    "keys_title": "1 · AI कुंजियाँ (कम से कम एक भरें; बाकी बाद में सेटिंग्स में)",
    "bridge_title": "2 · Chrome ब्रिज", "bridge_body": "Deep, Deep Bridge एक्सटेंशन से Chrome चलाता है। "
                    "ट्रे ऐप चालू रखें और एक्सटेंशन के साथ Chrome खुला रखें।",
    "mic_title": "3 · माइक्रोफ़ोन", "mic_body": "Deep आपको Gemini Live (Gemini कुंजी चाहिए) या लोकल Whisper से सुनता है। "
                    "'माइक्रोफ़ोन जाँचें' दबाकर बोलें; बाद में भी सेट कर सकते हैं।",
}
_HING = {
    "window_title": "Deep settings", "save": "Save karo aur Deep restart karo", "cancel": "Cancel",
    "next": "Aage →", "back": "← Peeche", "finish": "Deep shuru karo", "skip": "Chhodo",
    "ai_title": "AI providers — sab providers ki keys; fail hone par agla apne aap try hota hai",
    "features_title": "Features — har feature ko on ya off karo",
    "features_hint": "Har switch .env mein save hota hai. Naye AI kaam saved switches use karte hain; network/voice settings restart ke baad lagti hain.",
    "listen_title": "Sunna", "voice_title": "Deep ki awaaz", "chrome_title": "Chrome aur Windows",
    "features_group": "Features — har feature on/off karo", "language": "UI bhasha (Settings labels)",
    "saved": "Settings {path} mein save hoti hain",
    "welcome_title": "Deep mein swagat hai",
    "welcome_body": "Deep aapka Chrome aur Windows apps ke liye voice + text assistant hai: 16 AI providers (automatic fallback), "
                    "Second Brain, coding companion, documents, meeting help aur bahut kuch. Har feature Settings → Features mein on/off karo.",
    "keys_title": "1 · AI keys (kam se kam ek bharo; baaki baad mein Settings mein)",
    "bridge_title": "2 · Chrome Bridge", "bridge_body": "Deep, Deep Bridge extension se Chrome chalata hai. "
                    "Tray app chalte rehne do aur extension ke saath Chrome khula rakho.",
    "mic_title": "3 · Microphone", "mic_body": "Deep aapko Gemini Live (Gemini key chahiye) ya local Whisper se sunta hai. "
                    "'Microphone test karo' dabakar bolo; baad mein bhi set kar sakte ho.",
}
_GROUPS = {
    "Coding Companion & Project Brain": ("कोडिंग कंपैनियन और प्रोजेक्ट ब्रेन", "Coding Companion aur Project Brain"),
    "Screen Vision & OCR": ("स्क्रीन विज़न और OCR", "Screen Vision aur OCR"),
    "Phone Companion & Sync": ("फ़ोन कंपैनियन और सिंक", "Phone Companion aur Sync"),
    "Documents, Office & Career": ("दस्तावेज़, ऑफ़िस और करियर", "Documents, Office aur Career"),
    "Trust Center, Health & Routing": ("ट्रस्ट सेंटर, हेल्थ और राउटिंग", "Trust Center, Health aur Routing"),
    "Live Dashboard": ("लाइव डैशबोर्ड", "Live Dashboard"),
    "Meeting Companion 2.0": ("मीटिंग कंपैनियन 2.0", "Meeting Companion 2.0"),
    "Automation & Recording": ("ऑटोमेशन और रिकॉर्डिंग", "Automation aur Recording"),
    "Updates, Onboarding & More": ("अपडेट, ऑनबोर्डिंग और अधिक", "Updates, Onboarding aur zyada"),
}
LANGS = [("English", "en"), ("हिंदी (Hindi)", "hi"), ("Hinglish", "hinglish")]


def norm_lang(lang: str | None = None) -> str:
    raw = (lang if lang is not None else os.environ.get("VANI_UI_LANG", "en")).strip().lower()
    if raw in ("hi", "hindi", "हिंदी", "हिन्दी"):
        return "hi"
    if raw in ("hinglish", "hing", "hindi-english", "mixed"):
        return "hinglish"
    return "en"


def lang() -> str:
    if not features.on("i18n"):
        return "en"
    return norm_lang(os.environ.get("VANI_UI_LANG", "en"))


def t(key: str, lang_code: str | None = None, **fmt) -> str:
    if not features.on("i18n"):
        code = "en"
    else:
        code = norm_lang(lang_code) if lang_code else lang()
    table = {"hi": _HI, "hinglish": _HING, "en": _EN}.get(code, _EN)
    s = table.get(key) or _EN.get(key) or key
    try:
        return s.format(**fmt) if fmt else s
    except Exception:
        return s


def group_label(group: str, lang_code: str | None = None) -> str:
    code = norm_lang(lang_code) if lang_code else lang()
    if code == "en" or not features.on("i18n"):
        return group
    pair = _GROUPS.get(group)
    if not pair:
        return group
    return pair[0] if code == "hi" else pair[1]
