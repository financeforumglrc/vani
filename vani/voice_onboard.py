"""Guided 2-sample voice enrollment (0.46.0 — Tier 2 voice onboarding).

Wraps the existing voiceprint module with an explicit two-sample flow (checks that both samples are usable)
and plain-Hinglish guidance. Capture function is injectable so tests never touch the microphone.
"""
from __future__ import annotations


def status() -> dict:
    try:
        from . import voiceprint
        return {"enrolled": bool(voiceprint.enrolled()), "detail": voiceprint.status()}
    except Exception as e:
        return {"enrolled": False, "error": f"{type(e).__name__}: {str(e)[:100]}"}


def enroll_with(capture, announce=None, samples: int = 2, seconds: float = 3.5) -> dict:
    """capture(seconds) -> np.ndarray | None. Collects `samples` clips then calls voiceprint.enroll([...])."""
    say = announce or (lambda _m: None)
    clips = []
    for i in range(int(samples)):
        say(f"Sample {i + 1}/{samples}: ab {seconds:.0f} second natural bolo — jaise 'Hey Deep, mera naam ... hai'.")
        try:
            a = capture(float(seconds))
        except Exception as e:
            return {"ok": False, "error": f"Sample {i + 1} capture fail: {type(e).__name__}: {str(e)[:80]}",
                    "samples": len(clips)}
        if a is None or len(a) == 0:
            return {"ok": False, "error": f"Sample {i + 1} me aawaz nahi mili — mic check karke dobara bolo.", "samples": len(clips)}
        clips.append(a)
    try:
        from . import voiceprint
        res = voiceprint.enroll(clips)
    except Exception as e:
        return {"ok": False, "error": f"Enroll fail: {type(e).__name__}: {str(e)[:100]}", "samples": len(clips)}
    say("Aawaz enroll ho gayi — ab Owner lock me 'sirf meri aawaz' wala voice gate use kar sakte ho.")
    return {"ok": True, "samples": len(clips), "detail": res,
            "message": "Voice onboarding complete — 2 samples se aawaz enroll ho gayi."}


def enroll_guided(samples: int = 2, seconds: float = 3.5) -> dict:
    """Real microphone flow (used by the quick command 'apni aawaz sikhao')."""
    def cap(sec):
        from . import voiceprint
        return voiceprint.capture(sec)
    return enroll_with(cap, announce=print, samples=samples, seconds=seconds)
