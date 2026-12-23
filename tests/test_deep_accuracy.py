"""0.18.2: accuracy & fluency — transcription hotwords/beam, name fixing, fluent Hinglish instructions,
speech sanitizing for TTS, conversation digest across context refresh, confidence-weighted gesture voting."""
from __future__ import annotations

import json
from types import SimpleNamespace

import numpy as np
import pytest

from vani import cameragame, conversation, gemini, language, listener, vocab, voice


def test_vocab_hotwords_and_name_fixes(env_sandbox):
    hw = vocab.hotwords()
    for term in ("Deepanshu", "Power BI", "SenseNova", "OpenCode", "Antakshari", "UPI",
                 "GST", "Rock Paper Scissors"):
        assert term in hw, term
    assert "Claude" in hw and "Deep" in hw
    import os
    os.environ["VANI_VOCAB"] = "MyCustomApp,AnotherTerm"
    assert "MyCustomApp" in vocab.hotwords() and "AnotherTerm" in vocab.hotwords()
    assert vocab.fix_names("Clot is good, ask Clot.") == "Claude is good, ask Claude."
    assert vocab.fix_names("open cloud console") == "open cloud console"  # everyday word never swapped
    assert vocab.fix_names("Deepanshu Sharma") == "Deepanshu Sharma"
    assert vocab.fix_names("OpenCode and Antakshari") == "OpenCode and Antakshari"


def test_ears_transcribe_uses_hotwords_beam_and_no_previous_text(env_sandbox, monkeypatch):
    ear = voice.Ears("tiny", language="en")
    seen = {}

    def fake_transcribe(audio, **kw):
        seen.update(kw)
        return [SimpleNamespace(text="  Deepanshu, open YouTube ")], None

    ear.load = lambda: None
    ear._model = SimpleNamespace(transcribe=fake_transcribe)
    out = ear.transcribe(np.zeros(1600, dtype=np.float32))
    assert out == "Deepanshu, open YouTube"
    assert seen["language"] == "en" and seen["beam_size"] == 2 and seen["vad_filter"] is True
    assert seen["condition_on_previous_text"] is False
    assert "Deepanshu" in seen["hotwords"] and "UPI" in seen["hotwords"] and "Shayari" in seen["hotwords"]
    monkeypatch.setenv("VANI_WHISPER_BEAM", "4")
    ear.transcribe(np.zeros(1600, dtype=np.float32))
    assert seen["beam_size"] == 4
    monkeypatch.setenv("VANI_WHISPER_BEAM", "oops")
    ear.transcribe(np.zeros(1600, dtype=np.float32))
    assert seen["beam_size"] == 2


def test_speech_text_sanitizes_markdown_links_emoji_for_tts(env_sandbox):
    raw = ("**Ho gaya!** [Gmail](https://mail.google.com) khol diya 🔥\n"
           "- Pehla kaam\n- Doosra kaam\n```shell\nls -la\n```\n`code` → done — bas!")
    out = voice.speech_text(raw)
    for bad in ("**", "[Gmail]", "https://", "🔥", "```", "`", "- Pehla"):
        assert bad not in out, (bad, out)
    for good in ("Ho gaya!", "Gmail", "khol diya", "Pehla kaam", "Doosra kaam", "code to done", "bas!"):
        assert good in out, (good, out)
    assert voice.speech_text("   ") == "" and voice.speech_text(None) == ""
    # Devanagari text is preserved
    assert voice.speech_text("नमस्ते दोस्त, **हो गया**") == "नमस्ते दोस्त, हो गया"
    # Mouth.prepare and Mouth.say use the same sanitized text (cache key = spoken text)
    class FakeGM:
        def __init__(self): self.calls = []

        def synth(self, text):
            self.calls.append(text)
            return [0.0]

    m = voice.Mouth.__new__(voice.Mouth)
    import queue
    m._q, m._cache, m.gemini = queue.Queue(), {}, FakeGM()
    m.prepare(["**Hello** there 😊"])
    assert "Hello there" in m._cache and m.gemini.calls == ["Hello there"]
    m.say("**Hi** Deepanshu 👋")
    item = m._q.get_nowait()
    assert item[0] == "Hi Deepanshu" and len(item) == 3


def test_gemini_and_cloud_prompts_and_translation_prompt(env_sandbox, monkeypatch):
    assert "Deepanshu" in listener.CloudEars.PROMPT and "UPI" in listener.CloudEars.PROMPT
    assert "Hinglish" in listener.CloudEars.PROMPT and "without translating" in listener.CloudEars.PROMPT
    assert "Deepanshu" in gemini.GeminiEars.PROMPT and "UPI" in gemini.GeminiEars.PROMPT
    captured = {}

    class FakeResp:
        def raise_for_status(self): pass

        def json(self):
            return {"candidates": [{"content": {"parts": [{"text": "Please send the email."}]}}]}

    def fake_post(url, json=None, headers=None, timeout=None):
        captured["body"] = json
        return FakeResp()

    monkeypatch.setattr(gemini.requests, "post", fake_post)
    out = gemini.to_english("key", "model", "मुझे ईमेल भेज दो")
    assert out == "Please send the email."
    sys_prompt = captured["body"]["systemInstruction"]["parts"][0]["text"]
    assert "Deepanshu" in sys_prompt and "Hinglish" in sys_prompt and "numbers exactly" in sys_prompt
    assert captured["body"]["generationConfig"]["temperature"] == 0


def test_language_instructions_are_fluent_and_short(env_sandbox):
    assert language.normalize_reply_language("Hinglish") == "hinglish"
    for key in ("auto", "hinglish", "hindi", "english"):
        s = language.reply_language_instruction(key)
        assert "```" not in s and "no markdown" in s.lower(), key
        assert "1-3" in s or "1-2" in s or "short" in s.lower(), key
    h = language.reply_language_instruction("hinglish")
    assert "fluent" in h and "bilingual" in h and "tech" in h.lower() and "word-for-word" in h
    a = language.reply_language_instruction("auto")
    assert "Hinglish" in a and "formal" in a
    hi = language.reply_language_instruction("hindi")
    assert "Devanagari" in hi and "bookish" in hi
    en = language.reply_language_instruction("english")
    assert "conversational" in en and "contractions" in en
    # Live system prompt carries the accuracy/fluency guidance too
    assert "fluent bilingual friend" in conversation.SYSTEM
    assert "Understanding speech" in conversation.SYSTEM and "Never repeat a transcription mistake" in conversation.SYSTEM
    assert "clarifying question" in conversation.SYSTEM


def test_conversation_digest_survives_context_refresh_and_is_bounded(env_sandbox, monkeypatch, tmp_path):
    from vani import vault
    monkeypatch.setattr(vault, "FILE", tmp_path / "vault.dat")
    conv = conversation.Conversation("test-key", "gemini-4-live", "Puck", lambda n, args: {})
    conv.session_id = "voice-digest-1"
    conv._store_turn("open youtube", "Ho gaya — YouTube khol diya.", None, 0.0, latency_ms=100)
    conv._store_turn("search for laptops", "Laptop search results khol diye.", None, 0.0, latency_ms=120)
    assert len(conv._digest) == 2 and "open youtube" in conv._digest[0]
    sys_txt = conv._setup()["setup"]["systemInstruction"]["parts"][0]["text"]
    assert "RECENT CONVERSATION" in sys_txt and "search for laptops" in sys_txt and "Laptop search results" in sys_txt
    # Only the last 4 exchanges are kept (prompt stays small)
    for i in range(5):
        conv._store_turn(f"question {i}", f"answer {i}", None, 0.0, latency_ms=50)
    assert len(conv._digest) == 4 and "question 4" in conv._digest[-1] and "open youtube" not in " ".join(conv._digest)
    sys2 = conv._setup()["setup"]["systemInstruction"]["parts"][0]["text"]
    assert "question 4" in sys2 and "question 0" not in sys2
    # Privacy redaction still applies to the digest (contact blocked → email hidden)
    conv._store_turn("email me at secret.person@example.test", "sent", None, 0.0, latency_ms=50)
    from vani import privacy, profile
    profile.set_value("email", "secret.person@example.test")
    privacy.set_blocked(["contact"])
    sys3 = conv._setup()["setup"]["systemInstruction"]["parts"][0]["text"]
    assert "secret.person@example.test" not in sys3 and "[hidden]" in sys3


def test_majority_gesture_confidence_weighting_and_ties(env_sandbox):
    rock = {"gesture": "rock", "confidence": 0.95}
    paper = {"gesture": "paper", "confidence": 0.9}
    assert cameragame.majority_gesture([{"gesture": "rock", "confidence": 0.4}] * 5) is None  # low confidence ignored
    assert cameragame.majority_gesture([rock] * 3 + [paper] * 3) is None  # tie → ask again, don't guess
    assert cameragame.majority_gesture([rock] * 3 + [paper] * 1) == "rock"
    assert cameragame.majority_gesture([rock] * 2 + [paper] * 1) is None  # needs >= 3 agreeing samples
    assert cameragame.majority_gesture([rock] * 4 + [paper] * 2) == "rock"
    assert cameragame.majority_gesture([]) is None
    # Rotation/blur/noise robustness of the hand-mask classifier
    import cv2
    H = W = 240
    m = np.zeros((H, W), np.uint8)
    cv2.circle(m, (120, 170), 55, 255, -1)
    cv2.line(m, (110, 150), (70, 30), 255, 24)
    cv2.line(m, (130, 150), (170, 30), 255, 24)
    cv2.circle(m, (70, 30), 12, 255, -1)
    cv2.circle(m, (170, 30), 12, 255, -1)
    mat = cv2.getRotationMatrix2D((120, 150), 25, 0.9)
    rot = cv2.warpAffine(m, mat, (W, H))
    rot = cv2.GaussianBlur(rot, (5, 5), 0)
    assert cameragame.classify_hand_mask(rot)["gesture"] == "scissors"
