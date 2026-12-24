"""0.39.0 — Phone voice & mic overhaul:
* natural phone voice = Deep's own Gemini voice from the PC (/api/phone/tts, cached) with a high-quality local TTS fallback;
* no repeated "Theek hai..." spoken acknowledgement on every task (final answer spoken once);
* compact in-app voice card using SpeechRecognizer (no Google voice full-screen dialog) for the bubble, quick panel,
  notification and phone-page Bol buttons; RECORD_AUDIO runtime permission; partial text shown live.
APK 0.32.3 (code 15)."""
from __future__ import annotations

import io
import json
import urllib.error
import urllib.request
import wave
import zipfile
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

import vani
from vani import phone, providers

JAVA = Path("android/app/src/main/java/com/deep/phone")


def _http(base, path, token=None, timeout=15):
    req = urllib.request.Request(base + path, headers={"X-Deep-Token": token or ""})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)


def _wav(frames: int = 2400, rate: int = 24000, sample: int = 0) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(np.full(frames, sample, dtype=np.int16).tobytes())
    return buf.getvalue()


@pytest.fixture
def iso(env_sandbox, monkeypatch):
    monkeypatch.delenv("VANI_PHONE_TOKEN", raising=False)
    monkeypatch.setattr(phone, "TOKEN_FILE", env_sandbox / "phone_token.txt")
    monkeypatch.setattr(phone, "FILES_DIR", env_sandbox / "PhoneFiles")
    phone.stop()
    phone._STATE["token"] = ""
    phone._STATE["pending"].clear()
    phone._screen_reset()
    with phone._LOCK:
        phone._UPDATE.update(push_until=0.0, last_version="", last_code=0, last_seen=0.0, last_device="")
    yield env_sandbox
    phone.stop()
    phone._screen_reset()


def test_version_0350_and_apk_0310_metadata():
    assert vani.__version__ == "0.39.0" and providers.VERSION == "0.39.0"
    assert providers.USER_AGENT == "Deep-Assistant/0.39.0"
    assert '#define AppVersion "0.39.0"' in Path("installer/vani.iss").read_text(encoding="utf-8")
    apk = Path("assets/DeepPhone.apk")
    meta = json.loads(Path("assets/DeepPhone.json").read_text(encoding="utf-8"))
    assert meta["versionName"] == "0.32.3" and meta["versionCode"] == "19"
    assert meta["size"] == apk.stat().st_size == 484651 and len(meta["sha256"]) == 64
    assert phone.apk_meta()["versionName"] == "0.32.3" and phone.apk_meta()["versionCode"] == "19"
    with zipfile.ZipFile(apk) as z:
        dex = z.read("classes.dex")
        man = z.read("AndroidManifest.xml")
        for needle in (b"SpeechRecognizer", b"RecognitionListener", b"AgentVoiceActivity",
                       b"return_to_caller", b"/api/phone/tts", b"AudioTrack", b"Deep sun raha hai",
                       b"Theek hai. "):
            if needle == b"Theek hai. ":
                assert needle not in dex  # 0.39.0: no spoken "Theek hai. <goal>" start acknowledgement
            else:
                assert needle in dex, needle
    assert (b"RECORD_AUDIO" in man) or ("RECORD_AUDIO".encode("utf-16le") in man)
    build = Path("android/build_apk.py").read_text(encoding="utf-8")
    assert 'VERSION_NAME = "0.32.3"' in build and 'VERSION_CODE = "19"' in build


def test_voice_overlay_source_no_google_fullscreen():
    av = (JAVA / "AgentVoiceActivity.java").read_text(encoding="utf-8")
    for marker in ("implements RecognitionListener", "SpeechRecognizer.createSpeechRecognizer(this)",
                   "sr.setRecognitionListener(this)", "sr.startListening(i)", "EXTRA_PARTIAL_RESULTS, true",
                   "Manifest.permission.RECORD_AUDIO", "requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}",
                   'EXTRA_RETURN = "return_to_caller"', 'EXTRA_TEXT = "text"', 'EXTRA_ERROR = "error"',
                   "Deep sun raha hai...", "Rukne par apne aap bhej dega", "onPartialResults",
                   "AgentRunner.onVoiceCommand(getApplicationContext(), t)", "ERROR_NO_MATCH", "ERROR_SPEECH_TIMEOUT",
                   "ERROR_INSUFFICIENT_PERMISSIONS", "setResult(RESULT_OK, out)"):
        assert marker in av, marker
    # The old full-screen Google Recognizer activity must not be launched from the voice card
    assert "startActivityForResult(" not in av and "startActivity(" not in av
    ma = (JAVA / "MainActivity.java").read_text(encoding="utf-8")
    for marker in ("new Intent(MainActivity.this, AgentVoiceActivity.class)",
                   "i.putExtra(AgentVoiceActivity.EXTRA_RETURN, true)",
                   "startActivityForResult(i, REQ_VOICE)", "data.getStringExtra(AgentVoiceActivity.EXTRA_ERROR)",
                   "window.__voiceResult("):
        assert marker in ma, marker
    # MainActivity no longer launches the system Recognizer UI (only reads legacy EXTRA_RESULTS fallback)
    assert "ACTION_RECOGNIZE_SPEECH" not in ma
    man = Path("android/app/src/main/AndroidManifest.xml").read_text(encoding="utf-8")
    assert '<uses-permission android:name="android.permission.RECORD_AUDIO" />' in man
    assert 'android:launchMode="singleTop"' in man and 'android:taskAffinity=""' not in man
    page = Path("vani/phone.py").read_text(encoding="utf-8")
    assert "window.__voiceResult=function(text,err)" in page and "Voice cancel ho gaya" in page


def test_agent_runner_no_theek_hai_and_pc_voice_with_local_fallback():
    ar = (JAVA / "AgentRunner.java").read_text(encoding="utf-8")
    # 0.39.0: no repeated spoken acknowledgement at task start
    assert '"Theek hai. " + useGoal' not in ar and '"Theek hai, shuru karta hoon."' not in ar
    for marker in ("fetchPcTts(ctx, t)", '"/api/phone/tts?text="', 'c.setRequestProperty("X-Deep-Token", tok)',
                   "playPcmWav(wav, seq)", "new AudioTrack(AudioManager.STREAM_MUSIC, rate, mask",
                   "AudioFormat.ENCODING_PCM_16BIT", "speakLocal(ctx, t, seq)", "t.getVoices()",
                   "nm.contains(\"network\")", "TextToSpeech.QUEUE_FLUSH", "stopSpeaking()"):
        assert marker in ar, marker
    assert "private static void setTtsLang(" not in ar  # replaced by better voice selection (applyTtsVoice)
    ag = Path("vani/android_agent.py").read_text(encoding="utf-8")
    assert "Never start \"say\" with filler like" in ag and '"Theek hai", "Okay" or "Ho gaya"' in ag


def test_tts_wav_helper_uses_gemini_voice_and_caches(monkeypatch):
    phone._TTS_CACHE.clear()
    calls = []

    class FakeGeminiVoice:
        def __init__(self, key, model, voice, style):
            calls.append(("init", key, model, voice, style))

        def synth(self, text):
            calls.append(("synth", text))
            return np.zeros(2400, dtype=np.int16)

    cfg = SimpleNamespace(gemini_key="test-key-123456", gemini_tts_model="gemini-test-tts",
                          gemini_voice="Kore", voice_style="warm Indian English")
    monkeypatch.setattr("vani.config.load_config", lambda: cfg)
    monkeypatch.setattr("vani.gemini.GeminiVoice", FakeGeminiVoice)
    try:
        wav = phone.tts_wav("**Namaste** https://example.com Theek hai")
        with wave.open(io.BytesIO(wav), "rb") as w:
            assert w.getnchannels() == 1 and w.getsampwidth() == 2 and w.getframerate() == 24000
            assert w.getnframes() == 2400
        assert wav[:4] == b"RIFF" and wav[8:12] == b"WAVE"
        assert calls[0] == ("init", "test-key-123456", "gemini-test-tts", "Kore", "warm Indian English")
        # markdown stripped, URL replaced with "link" before synthesis; identical text is cached (no second TTS call)
        assert calls[1] == ("synth", "Namaste link Theek hai")
        again = phone.tts_wav("**Namaste** https://example.com Theek hai")
        assert again == wav and len(calls) == 2
        # no key -> clear error; empty text -> ValueError
        cfg2 = SimpleNamespace(gemini_key="", gemini_tts_model="auto", gemini_voice="Kore", voice_style="")
        monkeypatch.setattr("vani.config.load_config", lambda: cfg2)
        with pytest.raises(RuntimeError):
            phone.tts_wav("Namaste")
        with pytest.raises(ValueError):
            phone.tts_wav("   ")
        # auto model resolves through pick_latest (cached for a while)
        monkeypatch.setattr("vani.gemini.list_models", lambda key: ["gemini-2.5-flash-preview-tts", "gemini-3.8-flash-tts"])
        monkeypatch.setattr("vani.gemini.pick_latest", lambda names, kind: "gemini-3.8-flash-tts")
        cfg3 = SimpleNamespace(gemini_key="test-key-123456", gemini_tts_model="auto", gemini_voice="Kore", voice_style="")
        monkeypatch.setattr("vani.config.load_config", lambda: cfg3)
        phone._TTS_MODEL.update(model="", at=0.0, key="")
        assert len(phone.tts_wav("Dusra message")) == len(wav)
        assert calls[-2][2] == "gemini-3.8-flash-tts"
    finally:
        phone._TTS_CACHE.clear()
        phone._TTS_MODEL.update(model="", at=0.0, key="")


def test_phone_tts_endpoint_flow(iso, monkeypatch):
    info = phone.start(host="127.0.0.1", port=0, state=lambda: {"tasks": []}, on_command=lambda t: "ok")
    base = f"http://127.0.0.1:{info['port']}"
    tok = phone.token()
    sample = _wav(480)
    seen = []

    def fake_tts(text):
        seen.append(text)
        return sample

    monkeypatch.setattr(phone, "tts_wav", fake_tts)
    try:
        assert _http(base, "/api/phone/tts?text=hello")[0] == 401
        assert _http(base, "/api/phone/tts?text=hello", token="wrong")[0] == 401
        st, raw, _ = _http(base, "/api/phone/tts?text=", token=tok)
        assert st == 400 and json.loads(raw)["ok"] is False
        # header token (Android AgentRunner) + URL-encoded Hinglish text
        st, raw, hdr = _http(base, "/api/phone/tts?text=Namaste%20Deep%20bhai", token=tok)
        assert st == 200 and raw == sample and hdr.get("Content-Type") == "audio/wav"
        assert hdr.get("X-Deep-Voice") == "gemini" and seen == ["Namaste Deep bhai"]
        # query token works too (browser / page fallback)
        st, raw, _ = _http(base, "/api/phone/tts?text=Dusra&token=" + tok)
        assert st == 200 and raw == sample and seen[-1] == "Dusra"

        def fail_tts(text):
            raise RuntimeError("GEMINI_API_KEY set nahi hai")

        monkeypatch.setattr(phone, "tts_wav", fail_tts)
        st, raw, _ = _http(base, "/api/phone/tts?text=Namaste", token=tok)
        j = json.loads(raw)
        assert st == 503 and j["ok"] is False and "PC voice abhi available nahi" in j["error"]
        assert tok not in json.dumps(j)
        assert _http(base, "/api/phone/tts?text=foo")[0] == 401
    finally:
        phone.stop()
