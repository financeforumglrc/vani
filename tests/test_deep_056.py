"""Natural speech tests use fakes. They never download models or open the speakers."""
import hashlib
import io
import threading
import time
import wave
from types import SimpleNamespace as NS
from unittest.mock import Mock

import numpy as np
import pytest

from vani import app, config, gemini, live, natural_voice as nv, voice


def test_profiles_and_persistence(env_sandbox):
    assert set(nv.PROFILES) == {age + "_" + gender for age in ("young", "adult", "older")
                                for gender in ("male", "female")}
    assert len({v.voice for v in nv.PROFILES.values()}) == 6
    for key in nv.PROFILES:
        live.apply_settings({"voice_profile": key, "voice_engine": "natural"})
        cfg = config.load_config()
        assert cfg.voice_profile == key and cfg.voice_engine == "natural"
        assert live._settings_snapshot()["voice_profile"] == key
    for bad in [{"voice_profile": "../../fake"}, {"voice_engine": "unknown"}]:
        with pytest.raises(ValueError):
            live.apply_settings(bad)
    with pytest.raises(ValueError):
        nv.preview("fake")


def test_select_voice_and_do_not_unmute_remote(env_sandbox):
    worker = app.Worker.__new__(app.Worker)
    worker.cfg = NS(voice_engine="gemini", reply_language="hinglish")
    worker.mouth = Mock(_cache={"Okay.": b"old"})
    worker.bridge = Mock()
    worker.remote_only, worker.speak = True, False
    worker.set_natural_voice("older_male")
    assert worker.mouth.engine == "off" and not worker.mouth._cache
    worker.mouth.say.assert_not_called()
    worker.remote_only, worker.speak = False, True
    worker.set_natural_voice("young_female")
    assert worker.mouth.engine == "natural" and worker.mouth.profile == "young_female"
    worker.mouth.say.assert_called_once_with(nv.PREVIEW)
    assert "आज क्या करें" in worker._greeting_text()
    assert config.load_config().voice_profile == "young_female"


@pytest.mark.parametrize("phrase,key", [
    ("Switch to young female voice!", "young_female"), ("use a middle aged male voice", "adult_male"),
    ("old uncle voice", "older_male"), ("auntie voice", "older_female"),
    ("write about a young male voice", None), ("young female voice and send a message", None),
])
def test_voice_switches(phrase, key):
    assert nv.requested_profile(phrase) == key


def test_hinglish_continuity_and_chunking():
    tokenizer = Mock()
    tokenizer.phonemize.side_effect = lambda word, lang: lang + "_" + word
    ph = nv._phonemes(tokenizer, "YouTube khol diya hai. आज क्या करें?")
    assert "en-us_YouTube" in ph and "hi_खोल दिया है" in ph and "hi_आज क्या करें" in ph
    assert "en-us_This is the main idea" in nv._phonemes(tokenizer, "This is the main idea")
    message = "Here is the first sentence. " + "Wait for 3.14 seconds, then try again. " * 18
    items = list(nv.chunks(message))
    assert items[0] == "Here is the first sentence."
    assert " ".join(items) == message.strip() and all(len(item) <= 128 for item in items)


def test_cached_per_voice_and_wav(monkeypatch, tmp_path):
    monkeypatch.setenv("VANI_FAST_VOICE", "false")
    monkeypatch.setattr(nv, "_folder", lambda: tmp_path)
    model = Mock()
    model.tokenizer.phonemize.side_effect = lambda word, lang: word
    model.get_voice_style.return_value = np.ones((256, 1), np.float32)
    model.create.return_value = np.ones(900, np.float32) * .2, nv.RATE
    monkeypatch.setattr(nv, "_model", lambda: model)
    nv._clip.cache_clear()
    try:
        a = nv.preview("young_male")
        assert nv.preview("young_male") == a and model.create.call_count == 1
        assert nv.preview("older_male") != a and model.create.call_count == 2
        nv._clip.cache_clear()
        assert nv.preview("young_male") == a and model.create.call_count == 2
        nv._static_path("young_male", nv.PREVIEW).write_bytes(b"bad" * 20)
        nv._clip.cache_clear()
        assert nv.preview("young_male") == a and model.create.call_count == 3
        assert nv._static_path("young_male", "What is on my calendar?") is None
        assert nv._static_path("young_male", nv.greeting("someone", "english")) is None
        with wave.open(io.BytesIO(a)) as f:
            assert f.getnchannels() == 1 and f.getframerate() == nv.RATE and f.getsampwidth() == 2
    finally:
        nv._clip.cache_clear()


def test_pack_hash_before_use(monkeypatch, tmp_path):
    import requests
    content = b"demo"
    monkeypatch.setattr(nv, "_FILES", {"sample": (4, hashlib.sha256(content).hexdigest())})
    response = Mock()
    response.__enter__ = lambda s: s
    response.__exit__ = lambda *args: None
    get = Mock(return_value=response)
    monkeypatch.setattr(requests, "get", get)
    response.iter_content.return_value = [b"oops"]
    with pytest.raises(ValueError):
        nv._asset(tmp_path, "sample")
    assert not list(tmp_path.iterdir())
    response.iter_content.return_value = [b"de", b"mo"]
    assert nv._asset(tmp_path, "sample").read_bytes() == content
    assert nv._asset(tmp_path, "sample").read_bytes() == content and get.call_count == 2


def test_playback_cancellable_and_does_not_mute_during_generation(monkeypatch):
    stream, speaking, stop = Mock(), threading.Event(), threading.Event()
    monkeypatch.setattr(voice.sd, "OutputStream", Mock(return_value=stream))

    def render(profile, text):
        assert not speaking.is_set()
        return np.ones(5000, np.float32)

    monkeypatch.setattr(nv, "render", render)
    stream.write.side_effect = lambda block: stop.set()
    nv.play(nv.DEFAULT, "Hi there", stop, speaking)
    assert speaking.is_set() and stream.write.call_count == 1
    stream.close.assert_called_once()
    stream.stop.assert_not_called()


def test_forced_local_greeting_no_sapi_even_if_pack_fails(monkeypatch):
    import win32com.client
    windows = Mock()
    monkeypatch.setattr(win32com.client, "Dispatch", windows)
    monkeypatch.setattr(nv, "play", Mock(side_effect=ValueError("fail")))
    errors = []
    mouth = voice.Mouth(engine="off", on_error=errors.append)
    mouth.greeting_engine = "natural"
    mouth.say("Hi!", block=True, force=True)
    windows.assert_not_called()
    assert errors and not mouth.is_talking()


def test_gemini_lite_cooldown_too(monkeypatch):
    monkeypatch.setattr(gemini, "_TTS_RATE_LIMITED", {})
    res = Mock(status_code=429)
    res.raise_for_status.side_effect = RuntimeError("rate limited")
    post = Mock(return_value=res)
    monkeypatch.setattr(gemini.requests, "post", post)
    gv = gemini.GeminiVoice("test", "gemini-3.8-flash-tts")
    for _ in range(2):
        with pytest.raises(RuntimeError):
            gv.synth("ok")
    assert post.call_count == 2


def test_silence_counted_once_and_unfinished_gets_extra_time():
    w = app.Worker.__new__(app.Worker)
    w.listener = NS(last_silence=.7)
    w._draft_lock, w.busy, w.bridge = threading.Lock(), threading.Event(), Mock()
    w._on_speech(False)
    w._start_draft("search for")
    assert time.time() - w._last_sound >= .69 and app.UNFINISHED.search(w._draft)
    assert w._draft_started - w._last_sound >= .69


def test_greeting_shares_inflight_synthesis(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    ready, release = threading.Event(), threading.Event()

    def create(*args):
        ready.set()
        assert release.wait(3)
        return "audio"

    clip = Mock(side_effect=create)
    monkeypatch.setattr(nv, "_clip", clip)
    with ThreadPoolExecutor(max_workers=2) as scheduler:
        one = scheduler.submit(nv.render, nv.DEFAULT, "first")
        assert ready.wait(3)
        waiting = threading.Event()
        old_result = nv.Future.result

        def observed(job, *a, **kw):
            waiting.set()
            return old_result(job, *a, **kw)

        monkeypatch.setattr(nv.Future, "result", observed)
        two = scheduler.submit(nv.render, nv.DEFAULT, "first")
        assert waiting.wait(2)
        release.set()
        assert one.result() == two.result() == "audio"
    assert clip.call_count == 1 and not nv._pending
