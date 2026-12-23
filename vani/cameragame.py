"""Camera games for Deep 0.18.0: opening Windows Camera starts a local Rock-Paper-Scissors game.

Gesture recognition is local OpenCV heuristics (skin mask → contour → radial finger peaks + solidity): no frame
leaves the PC and no AI call is made. The PySide6 game window shows the live camera preview with a 3-2-1
countdown, plays Best of 5 against Deep and speaks Hinglish commentary through the app's voice.
"""
from __future__ import annotations

import os
import random
import threading
import time

GESTURES = ("rock", "paper", "scissors")
BEATS = {"rock": "scissors", "scissors": "paper", "paper": "rock"}
HINDI = {"rock": "Rock (muthi)", "paper": "Paper (khuli hatheli)", "scissors": "Scissors (do ungliyan)"}
ROUNDS = 5
WIN_TARGET = 3
CAMERA_PROCESSES = ("windowscamera.exe", "windows camera.exe")

_COMMENTARY = {
    "you": ("Arre wah! Aapka {p} mere {d} ko hara gaya — ye round aapka!", "Kya baat hai! {p} > {d} — aap jeete!"),
    "deep": ("Maine {d} chuna, aapka {p} haar gaya — ye round mera!", "Deep jeeti! {d} ne {p} ko dhak diya."),
    "tie": ("Dono ne {p} — tie ho gaya, phir se!", "Same choice {p} — barabar, koi nahi jeeta."),
}


def camera_app_running(processes=None) -> bool:
    """True when the Windows Camera app process is running (auto-trigger for the camera game)."""
    if processes is None:
        try:
            import psutil
            processes = [(p.info.get("name") or "") for p in psutil.process_iter(["name"])]
        except Exception:
            return False
    names = [str(n or "").strip().lower() for n in processes]
    return any(n in CAMERA_PROCESSES or "windowscamera" in n for n in names)


def classify_hand_mask(mask) -> dict:
    """Classify a binary hand mask (255 = hand) as rock / paper / scissors.

    Returns {'gesture', 'confidence', 'peaks', 'solidity'} or gesture None when the mask is too small."""
    import cv2
    import numpy as np

    m = np.asarray(mask)
    if m.ndim == 3:
        m = m[:, :, 0]
    u8 = (m > 0).astype(np.uint8) * 255
    contours, _ = cv2.findContours(u8, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return {"gesture": None, "confidence": 0.0, "peaks": 0, "solidity": 0.0}
    c = max(contours, key=cv2.contourArea)
    area = float(cv2.contourArea(c))
    h, w = u8.shape[:2]
    if area < 0.004 * h * w or area < 400:
        return {"gesture": None, "confidence": 0.0, "peaks": 0, "solidity": 0.0}
    hull = cv2.convexHull(c)
    hull_area = float(cv2.contourArea(hull)) or 1.0
    solidity = area / hull_area
    pts = c.reshape(-1, 2).astype(np.float32)
    cx, cy = pts.mean(axis=0)
    ang = np.arctan2(pts[:, 1] - cy, pts[:, 0] - cx)
    dist = np.hypot(pts[:, 0] - cx, pts[:, 1] - cy)
    # resample radial profile into 72 angular bins (max radius per bin)
    nb = 72
    prof = np.zeros(nb, dtype=np.float32)
    bins = ((ang + np.pi) / (2 * np.pi) * nb).astype(int) % nb
    for b, d in zip(bins, dist):
        if d > prof[b]:
            prof[b] = d
    if prof.max() <= 0:
        return {"gesture": None, "confidence": 0.0, "peaks": 0, "solidity": round(solidity, 3)}
    # Convexity defects: fingers make narrow V-shaped valleys between them.
    # stone = fist (no valleys) · scissors = 1–2 valleys · paper = 3+ valleys between open fingers.
    narrow = deep = 0
    diag = float(np.sqrt(area))
    try:
        hull_idx = cv2.convexHull(c, returnPoints=False)
        defects = cv2.convexityDefects(c, hull_idx) if len(hull_idx) > 3 else None
        if defects is not None:
            for row in defects.reshape(-1, 4):
                si, ei, fi, dep = [int(x) for x in row]
                depth = dep / 256.0
                if depth < max(4.0, 0.09 * diag):
                    continue
                p1, p2, pf = c[si][0], c[ei][0], c[fi][0]
                v1, v2 = p1 - pf, p2 - pf
                n1, n2 = float(np.linalg.norm(v1)), float(np.linalg.norm(v2))
                if n1 < 1e-3 or n2 < 1e-3:
                    continue
                ang = float(np.degrees(np.arccos(np.clip(float(np.dot(v1, v2)) / (n1 * n2), -1.0, 1.0))))
                deep += 1
                if ang < 100.0:
                    narrow += 1
    except Exception:
        pass
    peaks = min(narrow, 6)
    if narrow >= 3:
        gesture, conf = "paper", min(1.0, 0.65 + 0.08 * narrow)
    elif narrow in (1, 2):
        gesture, conf = "scissors", (0.85 if narrow == 1 else 0.72)
    else:
        if solidity < 0.70:
            gesture, conf = "paper", 0.6
        else:
            gesture, conf = "rock", min(1.0, 0.65 + solidity * 0.35)
    if solidity >= 0.93 and narrow == 0:
        gesture, conf = "rock", min(1.0, 0.7 + solidity * 0.3)
    return {"gesture": gesture, "confidence": round(float(conf), 2), "peaks": int(peaks),
            "defects": int(deep), "solidity": round(float(solidity), 3)}


def classify_frame(frame_bgr) -> dict:
    """Skin-mask + contour heuristics on a webcam frame (BGR). Returns the same dict as classify_hand_mask."""
    import cv2
    import numpy as np
    if frame_bgr is None or getattr(frame_bgr, "size", 0) == 0:
        return {"gesture": None, "confidence": 0.0, "peaks": 0, "solidity": 0.0}
    f = frame_bgr
    h, w = f.shape[:2]
    scale = 320.0 / max(h, w)
    if scale < 1:
        f = cv2.resize(f, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
    f = cv2.GaussianBlur(f, (7, 7), 0)
    ycrcb = cv2.cvtColor(f, cv2.COLOR_BGR2YCrCb)
    lo = np.array([0, 133, 77], dtype=np.uint8)
    hi = np.array([255, 180, 135], dtype=np.uint8)
    mask = cv2.inRange(ycrcb, lo, hi)
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, k)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, k)
    return classify_hand_mask(mask)


def majority_gesture(samples, min_conf: float = 0.6, min_votes: int = 3) -> str | None:
    """Confident dominant gesture among sampled frames (≥3 agreeing samples; needs a clear lead).

    Low-confidence samples are ignored and a tie (e.g. 3 rock / 3 paper) returns None so the game asks to try again
    instead of guessing."""
    counts: dict[str, int] = {}
    weights: dict[str, float] = {}
    for s in samples or []:
        if isinstance(s, dict):
            g = s.get("gesture")
            c = float(s.get("confidence", 0.0) or 0.0)
        else:
            g, c = s, 1.0
        if g in BEATS and c >= min_conf:
            counts[g] = counts.get(g, 0) + 1
            weights[g] = weights.get(g, 0.0) + c
    if not counts:
        return None
    best = max(counts, key=lambda g: (counts[g], weights[g]))
    if counts[best] < min_votes:
        return None
    second = max((n for g, n in counts.items() if g != best), default=0)
    total_w = sum(weights.values()) or 1.0
    if counts[best] > second or weights[best] / total_w >= 0.6:
        return best
    return None


class RPSGame:
    """Best-of-5 Rock-Paper-Scissors state: score, history, Hinglish commentary lines."""

    def __init__(self, rounds: int = ROUNDS, rng: random.Random | None = None, on_say=None):
        self.rounds = max(1, int(rounds))
        self.win_target = self.rounds // 2 + 1
        self.scores = {"you": 0, "deep": 0}
        self.round = 0
        self.history: list[dict] = []
        self.rng = rng or random.Random()
        self.on_say = on_say

    @property
    def done(self) -> bool:
        return (max(self.scores.values()) >= self.win_target or self.round >= self.rounds)

    def winner(self) -> str | None:
        if not self.done:
            return None
        if self.scores["you"] == self.scores["deep"]:
            return "tie"
        return "you" if self.scores["you"] > self.scores["deep"] else "deep"

    def play_round(self, player: str, deep: str | None = None) -> dict:
        if player not in BEATS:
            raise ValueError("player must be rock, paper or scissors")
        if self.done:
            return {"done": True, "already_over": True, "line": self.result_text()}
        deep = deep if deep in BEATS else self.rng.choice(GESTURES)
        if player == deep:
            winner = "tie"
        elif BEATS[player] == deep:
            winner = "you"
        else:
            winner = "deep"
        self.round += 1
        if winner in self.scores:
            self.scores[winner] += 1
        line = self.rng.choice(_COMMENTARY[winner]).format(p=HINDI[player], d=HINDI[deep])
        row = {"round": self.round, "player": player, "deep": deep, "winner": winner,
               "scores": dict(self.scores), "line": line, "done": self.done}
        self.history.append(row)
        if self.done:
            row["line"] = line + " " + self.result_text()
            row["winner_game"] = self.winner()
        if self.on_say:
            try:
                self.on_say(row["line"])
            except Exception:
                pass
        return row

    def result_text(self) -> str:
        w = self.winner()
        s = self.scores
        if w == "you":
            return f"Aap jeet gaye! Final score — Aap {s['you']}, Deep {s['deep']}. Zabardast!"
        if w == "deep":
            return f"Ye round mera! Final score — Deep {s['deep']}, Aap {s['you']}. Phir se khelo!"
        return f"Tie ho gaya — Aap {s['you']}, Deep {s['deep']}. Ek aur game?"

    def to_dict(self) -> dict:
        return {"round": self.round, "rounds": self.rounds, "scores": dict(self.scores), "done": self.done,
                "winner": self.winner(), "history": list(self.history)}


def _camera_index() -> int:
    try:
        return int(os.environ.get("VANI_CAMERA_INDEX", "0"))
    except ValueError:
        return 0


def open_window(on_say=None, on_close=None):
    """Create (but don't show) the Deep Camera Game window. Needs PySide6 + a camera at show time."""
    try:
        from PySide6.QtCore import Qt, QTimer
        from PySide6.QtGui import QImage, QPixmap
        from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget
    except Exception as e:  # pragma: no cover - GUI stack missing
        raise RuntimeError(f"Camera game window needs PySide6: {e}")

    class CameraGameWindow(QWidget):
        def __init__(self):
            super().__init__()
            self.setWindowTitle("Deep Camera Game — Rock · Paper · Scissors")
            self.resize(720, 620)
            self.setStyleSheet("background:#070b14;color:#e5e7eb;font:14px 'Segoe UI';")
            lay = QVBoxLayout(self)
            self.title = QLabel("Deep — Rock · Paper · Scissors  ✊✋✌️")
            self.title.setStyleSheet("font-size:20px;font-weight:700;color:#e8c56b;")
            self.preview = QLabel("Camera on ho raha hai…")
            self.preview.setAlignment(Qt.AlignCenter)
            self.preview.setMinimumSize(640, 430)
            self.preview.setStyleSheet("background:#0f1729;border:1px solid #22314f;border-radius:14px;")
            self.status = QLabel("Camera kholte hi game shuru — Rock, Paper ya Scissors dikhao!")
            self.status.setStyleSheet("font-size:16px;padding:6px;")
            self.score = QLabel("Aap 0  ·  Deep 0   |   Round 0/5")
            self.score.setStyleSheet("font-size:15px;color:#9fb0c9;")
            for w in (self.title, self.preview, self.status, self.score):
                lay.addWidget(w)
            btn_row = QHBoxLayout()
            self.play_btn = QPushButton("Phir se khelo (R)")
            self.close_btn = QPushButton("Band karo (Esc)")
            self.play_btn.clicked.connect(self.restart)
            self.close_btn.clicked.connect(self.close)
            for b in (self.play_btn, self.close_btn):
                b.setStyleSheet("padding:8px 16px;border-radius:9px;border:0;color:#fff;font-weight:650;"
                                "background:" + ("#4f46e5" if b is self.play_btn else "#26344d") + ";")
                b.setVisible(False)
                b.setFocusPolicy(Qt.NoFocus)
                btn_row.addWidget(b)
            btn_row.addStretch(1)
            lay.addLayout(btn_row)
            self.on_say = on_say
            self.on_close = on_close
            self.cap = None
            self.game = RPSGame(ROUNDS, on_say=self._say)
            self.state = "starting"
            self.state_until = time.time() + 1.2
            self.samples: list[dict] = []
            self.last_frame = None
            self.last_result: dict | None = None
            self._last_sample = 0.0
            self._bad_reads = 0
            self.retry_at = 0.0
            self.mx = QTimer(self)
            self.mx.timeout.connect(self._tick)
            self.mx.start(40)
            if not self._open_camera():
                self.state = "waiting"
                self.state_until = 0.0

        def _open_camera(self) -> bool:
            try:
                import cv2
                cap = cv2.VideoCapture(_camera_index(), cv2.CAP_DSHOW)
                if not cap.isOpened():
                    try:
                        cap.release()
                    except Exception:
                        pass
                    self.cap = None
                    self.status.setText("Camera busy hai — Windows Camera app band karo (ya camera permission do); "
                                        "Deep har 1.5 s me khud retry kar raha hai…")
                    self.retry_at = time.time() + 1.5
                    return False
                self.cap, self._bad_reads, self.retry_at = cap, 0, 0.0
                return True
            except Exception as e:
                self.cap = None
                self.retry_at = time.time() + 1.5
                self.status.setText("Camera nahi khul paya — permission check karo; retry ho raha hai… "
                                    f"({type(e).__name__})")
                return False

        def _say(self, text: str):
            self.status.setText(text)
            if self.on_say:
                try:
                    self.on_say(text)
                except Exception:
                    pass

        def _show_frame(self, frame):
            try:
                from PySide6.QtGui import QImage, QPixmap
                import cv2
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                h, w, ch = rgb.shape
                img = QImage(rgb.data, w, h, ch * w, QImage.Format_RGB888).copy()
                pix = QPixmap.fromImage(img).scaled(self.preview.width(), self.preview.height(),
                                                    Qt.KeepAspectRatio, Qt.SmoothTransformation)
                self.preview.setPixmap(pix)
            except Exception:
                pass

        def _tick(self):
            import cv2
            now = time.time()
            if self.cap is None and now >= self.retry_at:
                if self._open_camera():
                    self.state, self.state_until = "starting", now + 1.2
                    self.status.setText("Camera mil gayi — game shuru ho raha hai!")
                else:
                    self.retry_at = now + 1.5
            frame = None
            if self.cap is not None:
                ok, frame = self.cap.read()
                if ok and frame is not None:
                    self._bad_reads = 0
                    frame = cv2.flip(frame, 1)  # selfie view (mirror) — preview + gesture both see the same frame
                    self.last_frame = frame
                    self._show_frame(frame)
                else:
                    self._bad_reads += 1
                    if self._bad_reads > 30:  # camera unplugged / taken by another app → release and retry
                        try:
                            self.cap.release()
                        except Exception:
                            pass
                        self.cap = None
                        self.state, self.state_until = "waiting", 0.0
                        self.retry_at = now + 1.0
                        self.status.setText("Camera disconnect ho gayi — reconnect ka wait ho raha hai…")
            if self.cap is None:
                return  # timer retries opening; countdown pauses until the camera is available
            if self.game.done and self.state == "over":
                return  # stay open with "Phir se khelo" / "Band karo" buttons (no auto close)
            if self.state == "starting" and now >= self.state_until:
                self.state, self.state_until = "countdown", now + 3.0
            if self.state == "countdown":
                left = max(1, int(self.state_until - now + 0.999))
                self.status.setText(f"Taiyaar ho jao… {left}  (Rock / Paper / Scissors dikhao)")
                self.score.setText(f"Aap {self.game.scores['you']}  ·  Deep {self.game.scores['deep']}   |   "
                                   f"Round {self.game.round + 1}/{self.game.rounds}")
                if now >= self.state_until:
                    self.state, self.state_until, self.samples, self._last_sample = "capture", now + 1.1, [], 0.0
            elif self.state == "capture":
                self.status.setText("Ab! Haath steady rakho…")
                if frame is not None and now - self._last_sample >= 0.07:
                    self._last_sample = now
                    self.samples.append(classify_frame(frame))
                if now >= self.state_until:
                    player = majority_gesture(self.samples)
                    if not player:
                        self._say("Haath frame me poora dikhao, light achhi rakho — phir se try karte hain!")
                        self.state, self.state_until = "countdown", now + 2.0
                    else:
                        self.last_result = self.game.play_round(player)
                        self.state, self.state_until = "reveal", now + 2.2
            elif self.state == "reveal":
                r = self.last_result or {}
                self.score.setText(f"Aap {self.game.scores['you']}  ·  Deep {self.game.scores['deep']}   |   "
                                   f"Round {self.game.round}/{self.game.rounds}")
                if now >= self.state_until:
                    if self.game.done:
                        self.state, self.state_until = "over", now
                        # play_round's commentary line already includes the final result — don't speak it twice
                        self.status.setText(self.game.result_text())
                        self.play_btn.setVisible(True)
                        self.close_btn.setVisible(True)
                    else:
                        self.state, self.state_until = "countdown", now + 2.4
            elif self.state == "over":
                pass

        def restart(self):
            """Reset scores and start a fresh Best-of-5 in the same window (R key / button)."""
            self.game = RPSGame(ROUNDS, on_say=self._say)
            self.samples, self.last_result = [], None
            self.play_btn.setVisible(False)
            self.close_btn.setVisible(False)
            self.score.setText("Aap 0  ·  Deep 0   |   Round 0/5")
            if self.cap is None:
                self.state, self.state_until = "waiting", 0.0
                self.status.setText("Camera ka wait ho raha hai…")
                return
            self.state, self.state_until = "countdown", time.time() + 2.0
            self.status.setText("Phir se! Taiyaar ho jao…")

        def keyPressEvent(self, ev):
            if ev.key() == Qt.Key_R and self.state == "over":
                self.restart()
                return
            if ev.key() == Qt.Key_Escape:
                self.close()
                return
            super().keyPressEvent(ev)

        def closeEvent(self, ev):
            try:
                if self.mx:
                    self.mx.stop()
                if self.cap is not None:
                    self.cap.release()
            except Exception:
                pass
            if self.on_close:
                try:
                    self.on_close()
                except Exception:
                    pass
            super().closeEvent(ev)

    return CameraGameWindow()
