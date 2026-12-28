"""Local read-only speech predictions. No models, network or hardware required."""
import threading
import time
from types import SimpleNamespace as NS
from unittest.mock import Mock

import numpy as np
import pytest

from vani import app, fast_voice as fast, listener, live, natural_voice as nv, voice


@pytest.mark.parametrize("text,expected", [
    ("What is nine times twelve?", "That's 108."),
    ("what is twenty three plus fourteen", "That's 37."),
    ("91 minus 3", "That's 88."),
    ("twenty minus thirty", "That's -10."),
    ("what is nineteen times", None),
    ("calculate one plus one and email it", None),
    ("open youtube", None),
    ("delete 2 + 3", None),
    ("one plus [unk]", None),
    ("Okay proceed now", None),
])
def test_question_whitelist(text, expected):
    assert fast.answer(text) == expected


def test_time_and_date_and_settings(env_sandbox, monkeypatch):
    assert fast.answer("What time is it?").startswith("It's ")
    assert fast.answer("What day is it?").startswith("Today is ")
    assert fast.answer("अभी कितने बजे हैं?").startswith("अभी ")
    assert not fast.enabled()
    assert live.apply_settings({"fast_voice": True})["restart_required"]
    assert fast.enabled() and live._settings_snapshot()["fast_voice"]
    a = nv._static_path("adult_male", nv.PREVIEW)
    monkeypatch.setenv("VANI_FAST_VOICE", "false")
    assert nv._static_path("adult_male", nv.PREVIEW) != a


def test_non_silent_audio_timestamp_and_no_text(monkeypatch):
    monkeypatch.setattr(fast, "_LAST", {})
    stream = Mock(latency=.025)
    monkeypatch.setattr(voice.sd, "OutputStream", Mock(return_value=stream))
    monkeypatch.setattr(nv, "render", lambda *a: np.r_[np.zeros(100), np.ones(860)].astype("float32"))
    t = time.perf_counter()
    nv.play("adult_male", "new sentence", threading.Event(), threading.Event(), timing=(t-.48, t-.09))
    values = fast.timing()
    assert values["recognition_ms"] == 390 and values["first_audio_ms"] >= 509
    assert values["device_ms"] == 25 and "new sentence" not in str(values)
    assert stream.start.called and stream.stop.called


def test_reject_old_or_unverified_wake(monkeypatch):
    from vani import voiceprint
    w = app.Worker.__new__(app.Worker)
    w.remote_only = w._asking = False
    w.plan_token = None
    w.mouth = Mock(is_talking=lambda: False)
    monkeypatch.setattr(voiceprint, "handle_wake", lambda audio: (False, .1))
    w._question("hey deep what time is it", True, np.ones(4000), 1.)
    w._question("what time is it", True, np.ones(4000), 1.)
    w.remote_only = True
    w._question("what time is it", False, None, 1.)
    w.mouth.say.assert_not_called()


class Predict:
    ready = True
    turn = 0
    match = None

    def reset(self):
        self.turn += 1
        self.match = None

    def begin(self, pre, wake):
        self.reset()

    def feed(self, block, final):
        if final and self.turn == 1:
            self.match = self.turn, "what time is it"


def test_continuation_cancels_prediction():
    l = listener.Listener(Mock(), "local", "", "")
    l.predictor = Predict()
    l.on_question = Mock()
    l._deliver = Mock()
    loud = np.full(480, .08, np.float32)
    quiet = np.zeros(480, np.float32)
    for x in [quiet]*17 + [loud]*23 + [quiet]*7 + [loud]*17 + [quiet]*27:
        l._q.put(x)
    l._q.put(None)
    l._loop()
    l.on_question.assert_not_called()
    assert l.predictor.turn >= 2


def test_fast_tts_uses_local_pack_and_preserves_profiles(monkeypatch):
    from unittest.mock import MagicMock
    model = MagicMock()
    model.run.return_value = [np.sin(np.linspace(0, 20, 22050, dtype=np.float32))]
    tok = Mock()
    tok.phonemize.side_effect = lambda w, lang: "abc"
    ids = {k: [i] for i, k in enumerate("^_$abc")}
    session = Mock(return_value=(model, tok, ids, 22050))
    monkeypatch.setattr(fast, "_session", session)
    young = fast.synthesize("young_female", "Can you help me?")
    assert "lessac" in session.call_args.args[0]
    old = fast.synthesize("older_female", "नमस्ते")
    assert "priyamvada" in session.call_args.args[0] and len(old) > len(young)
    assert len({fast._speaker(p, h) for p in nv.PROFILES for h in (False, True)}) == 4
    assert .7 < abs(young).max() < 1. and not young.flags.writeable
