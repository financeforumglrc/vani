"""Live screen awareness for the voice conversation (Skydive-style), private and cost-aware.

While the Gemini Live conversation is active, Deep sends a small JPEG frame of the primary screen as realtime
video input, so the model can see what is on screen, point at controls and notice changes while it works. Frames
live only in memory (never written to disk), are downscaled to at most ``max_width`` pixels and stop immediately
when the conversation sleeps, screen sharing is paused, or the cost guard blocks new AI work.

0.14.0 cost controls (kept):
- unchanged frames are skipped using a tiny 32x18 grayscale signature (no token cost for a static screen);
- an unchanged screen is resent at most once per ``heartbeat`` seconds while active;
- frames pause after ``active_window`` seconds without user/assistant/tool activity.

0.21.0 adaptive live vision v2 (on by default, ``VANI_LIVE_VISION_V2=false`` disables):
- dirty-tile change detection: the screen is split into an 8x6 grid (48 tiles); only when at least
  ``tile_change_min`` of tiles changed (or the signature diff crosses ``change_threshold``) is a frame sent;
- adaptive cadence: after a real change Deep streams at up to ``vision_fps`` (2 fps default, 1–8 via
  ``VANI_LIVE_VISION_FPS``) for ``burst_s`` seconds, then falls back to the base ``interval`` (1.5 s default);
- privacy guard: while a private/incognito/password-manager window is in the foreground the frame is NOT captured
  or sent at all (``frames_skipped_private`` increments). Extra keywords: ``VANI_VISION_PRIVATE_APPS``.
"""
from __future__ import annotations

import io
import os
import threading
import time

DEFAULT_PRIVATE_APPS = ("keepass", "bitwarden", "1password", "lastpass", "dashlane", "proton pass", "nordpass",
                        "password manager", "incognito", "inprivate", "private browsing")


def screen_signature(img) -> bytes:
    """Cheap perceptual signature: 32x18 grayscale, robust to JPEG noise and blinking cursors."""
    from PIL import Image
    return img.convert("L").resize((32, 18), Image.BILINEAR).tobytes()


def tile_signature(img):
    """Small grayscale numpy array (128x72) used for dirty-tile change ratios."""
    import numpy as np
    from PIL import Image
    return np.asarray(img.convert("L").resize((128, 72), Image.BILINEAR), dtype=np.int16)


def dirty_tile_ratio(prev, cur, cols: int = 8, rows: int = 6, threshold: float = 12.0) -> float:
    """Fraction of grid tiles that visibly changed between two 128x72 tile signatures (0.0..1.0)."""
    try:
        import numpy as np
        a, b = np.asarray(prev, dtype=np.int16), np.asarray(cur, dtype=np.int16)
        if a.shape != b.shape or a.size == 0:
            return 1.0
        h, w = a.shape
        rows, cols = max(1, min(int(rows), h)), max(1, min(int(cols), w))
        ys = np.linspace(0, h, rows + 1).astype(int)
        xs = np.linspace(0, w, cols + 1).astype(int)
        dirty = 0
        for r in range(rows):
            for c in range(cols):
                cell = np.abs(b[ys[r]:ys[r + 1], xs[c]:xs[c + 1]] - a[ys[r]:ys[r + 1], xs[c]:xs[c + 1]])
                if float(cell.mean()) >= float(threshold):
                    dirty += 1
        return dirty / float(rows * cols)
    except Exception:
        return 1.0


def is_private_foreground(env=None) -> bool:
    """True when the foreground app/window is a private/incognito/password-manager window (never captured)."""
    try:
        get = (env if env is not None else os.environ).get
        extra = [k.strip().lower() for k in str(get("VANI_VISION_PRIVATE_APPS") or "").split(",") if k.strip()]
        words = list(DEFAULT_PRIVATE_APPS) + extra
        from . import context
        fg = context.foreground() or {}
        if not fg or fg.get("own"):
            return False
        hay = f"{fg.get('title') or ''} {fg.get('exe') or ''} {fg.get('cls') or ''}".lower()
        return any(w in hay for w in words)
    except Exception:
        return False


class ScreenStreamer(threading.Thread):
    def __init__(self, get_talk, interval: float = 1.5, max_width: int = 960, quality: int = 55,
                 enabled: bool = True, get_size=None, active_window: float = 45.0, heartbeat: float = 12.0,
                 change_threshold: float = 4.0, fast_interval: float | None = None, vision_fps: float = 2.0,
                 adaptive: bool = True, burst_s: float = 2.5, privacy_fn=None, tile_threshold: float = 12.0,
                 tile_change_min: float = 0.02):
        super().__init__(daemon=True, name="deep-screen-stream")
        self._get_talk = get_talk
        self.interval = max(0.5, min(30.0, float(interval or 1.5)))
        self.max_width = int(max_width)
        self.quality = int(quality)
        self.enabled = bool(enabled)
        self.active_window = max(0.0, min(600.0, float(active_window if active_window is not None else 45.0)))
        self.heartbeat = max(1.0, min(120.0, float(heartbeat if heartbeat is not None else 12.0)))
        self.change_threshold = max(0.0, float(change_threshold))
        self.vision_fps = max(1.0, min(8.0, float(vision_fps or 2.0)))
        self.adaptive = bool(adaptive)
        self.burst_s = max(0.5, min(15.0, float(burst_s or 2.5)))
        self.fast_interval = max(0.125, min(self.interval, float(fast_interval) if fast_interval
                                            else 1.0 / self.vision_fps))
        self.privacy_fn = privacy_fn
        self.tile_threshold = max(1.0, float(tile_threshold))
        self.tile_change_min = max(0.0, min(1.0, float(tile_change_min)))
        self._stop_ev = threading.Event()
        self.frames_sent = 0
        self.frames_captured = 0
        self.frames_skipped_same = 0
        self.frames_skipped_idle = 0
        self.frames_skipped_private = 0
        self.frames_skipped_budget = 0
        self.last_error = ""
        self.last_size: tuple[int, int] = (0, 0)
        self.last_sent_at = 0.0
        self._last_sig: bytes | None = None
        self._encoded_sig: bytes | None = None
        self._last_tiles = None
        self.last_tile_ratio: float = 0.0
        self._last_change_at: float = 0.0
        self._last_step_changed: bool = False

    def stop(self) -> None:
        self._stop_ev.set()

    @staticmethod
    def _signature(img) -> bytes:
        return screen_signature(img)

    @staticmethod
    def _sig_diff(a: bytes, b: bytes) -> float:
        if not a or not b or len(a) != len(b):
            return 255.0
        return sum(abs(x - y) for x, y in zip(a, b)) / float(len(a))

    def snapshot_jpeg(self, image=None) -> bytes | None:
        """Capture (or take) one screen image, downscale and encode as JPEG bytes in memory."""
        from PIL import Image
        from . import vision
        if image is not None:
            img = image
        else:
            _gl = getattr(vision, "grab_live", None)
            img = _gl() if callable(_gl) else vision.grab_screen()
        if img is None:
            self._encoded_sig = None
            return None
        if img.mode != "RGB":
            img = img.convert("RGB")
        self._encoded_sig = self._signature(img)
        try:  # dirty-tile ratio vs the previous captured image (in memory only)
            tiles = tile_signature(img)
            prev = self._last_tiles
            self.last_tile_ratio = dirty_tile_ratio(prev, tiles, threshold=self.tile_threshold) if prev is not None else 0.0
            self._last_tiles = tiles
        except Exception:
            self.last_tile_ratio = 0.0
        w, h = img.size
        if self.max_width and w > self.max_width:
            nh = max(1, int(round(h * self.max_width / float(w))))
            img = img.resize((self.max_width, nh), Image.BILINEAR)
        self.last_size = img.size
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=self.quality)
        return buf.getvalue()

    def step(self, talk=None, image=None, now: float | None = None) -> bool:
        """One streaming tick (also used by tests): capture and hand the frame to the live conversation."""
        self._last_step_changed = False
        if not self.enabled or self._stop_ev.is_set():
            return False
        talk = talk if talk is not None else (self._get_talk() if callable(self._get_talk) else None)
        if talk is None or not getattr(talk, "is_open", False):
            return False
        try:
            from . import usage
            if usage.blocked():
                self.frames_skipped_budget += 1
                return False
        except Exception:
            pass
        now = time.time() if now is None else float(now)
        last_active = getattr(talk, "last_activity", None)
        if (self.active_window > 0 and isinstance(last_active, (int, float)) and last_active > 0
                and now - last_active > self.active_window):
            self.frames_skipped_idle += 1
            return False
        if callable(self.privacy_fn):
            try:
                if self.privacy_fn():
                    self.frames_skipped_private += 1
                    self.last_error = ""
                    return False
            except Exception:
                pass
        try:
            self._encoded_sig = None
            jpeg = self.snapshot_jpeg(image)
            if not jpeg:
                return False
            self.frames_captured += 1
            sig = self._encoded_sig
            prev_sig = self._last_sig
            sig_changed = bool(sig is not None and prev_sig is not None
                               and self._sig_diff(sig, prev_sig) >= self.change_threshold)
            changed = bool(sig_changed or self.last_tile_ratio >= self.tile_change_min or prev_sig is None)
            unchanged = bool(
                sig is not None and prev_sig is not None and self.last_sent_at > 0
                and self._sig_diff(sig, prev_sig) < self.change_threshold
                and self.last_tile_ratio < self.tile_change_min
                and now - self.last_sent_at < self.heartbeat
            )
            if unchanged:
                self.frames_skipped_same += 1
                self.last_error = ""
                return False
            ok = bool(talk.send_frame(jpeg))
            if ok:
                self.frames_sent += 1
                self.last_sent_at = now
                self._last_step_changed = changed
                if changed:
                    self._last_change_at = now
                if sig is not None:
                    self._last_sig = sig
            self.last_error = ""
            return ok
        except Exception as e:
            self.last_error = f"{type(e).__name__}: {str(e)[:120]}"
            return False

    def stats(self) -> dict:
        return {"enabled": self.enabled, "adaptive": self.adaptive, "interval": self.interval,
                "fast_interval": self.fast_interval, "vision_fps": round(1.0 / self.fast_interval, 2),
                "frames_sent": self.frames_sent, "frames_captured": self.frames_captured,
                "frames_skipped_same": self.frames_skipped_same, "frames_skipped_idle": self.frames_skipped_idle,
                "frames_skipped_private": self.frames_skipped_private,
                "frames_skipped_budget": self.frames_skipped_budget,
                "last_tile_ratio": round(float(self.last_tile_ratio), 3), "last_error": self.last_error[:160]}

    def run(self) -> None:
        delay = self.interval
        while not self._stop_ev.wait(delay):
            if not self.enabled:
                delay = self.interval
                continue
            self.step()
            if self.adaptive and time.time() - self._last_change_at <= self.burst_s:
                delay = self.fast_interval
            else:
                delay = self.interval
        # loop exits on stop


def make_streamer(get_talk, cfg):
    """Build a streamer from Config fields (defaults keep older Config objects working)."""
    interval = float(getattr(cfg, "live_screen_interval", 1.5) or 1.5)
    enabled = bool(getattr(cfg, "live_screen", True))
    active_window = getattr(cfg, "live_screen_idle_s", 45.0)
    heartbeat = getattr(cfg, "live_screen_heartbeat_s", 12.0)
    try:
        fps = float(os.environ.get("VANI_LIVE_VISION_FPS") or 2.0)
    except ValueError:
        fps = 2.0
    adaptive = str(os.environ.get("VANI_LIVE_VISION_V2", "true")).strip().lower() not in ("0", "false", "no", "off")
    return ScreenStreamer(get_talk, interval=interval, enabled=enabled, active_window=active_window,
                          heartbeat=heartbeat, vision_fps=fps, adaptive=adaptive,
                          privacy_fn=is_private_foreground)
