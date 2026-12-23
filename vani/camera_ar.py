"""Camera Reader / AR learning overlay (0.18.0): live camera preview with local OCR boxes + recognised text.

Voice command "camera se padho" / "read this page with camera" opens a small window: every ~1.2 s the current frame
is read locally with Windows OCR (winocr) and words are boxed on the preview. Nothing leaves the PC and no AI call
is made. Helpers (``ocr_words``, ``annotate``) are pure and unit-testable without a camera."""
from __future__ import annotations

import os
import threading
import time


def ocr_words(pil_image) -> dict:
    """Run local OCR on a PIL image: returns {text, words:[{text,x,y,w,h}], width, height}."""
    import winocr
    res = winocr.recognize_pil_sync(pil_image, "en")
    text = str((res or {}).get("text") or "").strip() if isinstance(res, dict) else ""
    words = []
    for line in (res.get("lines") or []) if isinstance(res, dict) else []:
        for w in (line.get("words") or []) if isinstance(line, dict) else []:
            t = str(w.get("text") or "").strip()
            br = w.get("bounding_rect") or {}
            if not t:
                continue
            try:
                x, y = float(br.get("x", 0)), float(br.get("y", 0))
                ww, hh = float(br.get("width", 0)), float(br.get("height", 0))
            except Exception:
                continue
            if ww > 1 and hh > 1:
                words.append({"text": t, "x": x, "y": y, "w": ww, "h": hh})
    return {"text": text, "words": words, "width": int(getattr(pil_image, "width", 0) or 0),
            "height": int(getattr(pil_image, "height", 0) or 0)}


def scale_words(words: list[dict], from_w: float, from_h: float, to_w: float, to_h: float) -> list[dict]:
    sx = float(to_w) / max(1.0, float(from_w))
    sy = float(to_h) / max(1.0, float(from_h))
    return [{**w, "x": w["x"] * sx, "y": w["y"] * sy, "w": w["w"] * sx, "h": w["h"] * sy} for w in words or []]


def annotate(frame_bgr, words: list[dict], color=(52, 211, 153), show_text: bool = True):
    """Draw OCR boxes (and labels) on a copy of a BGR frame."""
    import cv2
    out = frame_bgr.copy()
    for w in words or []:
        x, y, ww, hh = int(w["x"]), int(w["y"]), max(1, int(w["w"])), max(1, int(w["h"]))
        cv2.rectangle(out, (x, y), (x + ww, y + hh), color, 2)
        if show_text:
            label = str(w.get("text") or "")[:24]
            yy = max(14, y - 6)
            cv2.rectangle(out, (x, yy - 13), (x + max(30, 9 * len(label)), yy + 3), (7, 11, 20), -1)
            cv2.putText(out, label, (x + 3, yy), cv2.FONT_HERSHEY_SIMPLEX, 0.42, color, 1, cv2.LINE_AA)
    return out


def ocr_frame_bgr(frame_bgr, max_side: int = 720) -> dict:
    """OCR one BGR frame (resized for speed). Returns ocr_words dict with the resized dimensions it used."""
    import cv2
    from PIL import Image
    h, w = frame_bgr.shape[:2]
    scale = min(1.0, float(max_side) / max(1, h, w))
    f = cv2.resize(frame_bgr, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA) if scale < 1 else frame_bgr
    rgb = cv2.cvtColor(f, cv2.COLOR_BGR2RGB)
    res = ocr_words(Image.fromarray(rgb))
    res["frame_w"], res["frame_h"] = w, h
    return res


def open_window(on_close=None):
    """Create (but don't show) the Camera Reader window. Needs PySide6 + camera at show time."""
    try:
        from PySide6.QtCore import Qt, QTimer
        from PySide6.QtGui import QImage, QPixmap
        from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget
    except Exception as e:  # pragma: no cover
        raise RuntimeError(f"Camera Reader needs PySide6: {e}")

    class CameraReaderWindow(QWidget):
        def __init__(self):
            super().__init__()
            self.setWindowTitle("Deep Camera Reader — local OCR")
            self.resize(760, 640)
            self.setStyleSheet("background:#070b14;color:#e5e7eb;font:14px 'Segoe UI';")
            lay = QVBoxLayout(self)
            self.title = QLabel("Deep Camera Reader — camera ke saamne page/board dikhao (local OCR, koi upload nahi)")
            self.title.setStyleSheet("font-size:17px;font-weight:700;color:#e8c56b;")
            self.preview = QLabel("Camera on ho raha hai…")
            self.preview.setAlignment(Qt.AlignCenter)
            self.preview.setMinimumSize(680, 430)
            self.preview.setStyleSheet("background:#0f1729;border:1px solid #22314f;border-radius:14px;")
            self.status = QLabel("OCR shuru hone wala hai…")
            self.status.setWordWrap(True)
            self.status.setStyleSheet("color:#9fb0c9;")
            for w in (self.title, self.preview, self.status):
                lay.addWidget(w)
            self.on_close = on_close
            self.cap = None
            self.last_frame = None
            self.last_ocr = {"text": "", "words": [], "width": 0, "height": 0, "frame_w": 1, "frame_h": 1}
            self.last_ocr_at = 0.0
            self._ocr_running = False
            self._latest_ocr = None
            self._ocr_lock = threading.Lock()
            self.retry_at = time.time() + 1.5
            self._bad_reads = 0
            self._open_camera()
            self.timer = QTimer(self)
            self.timer.timeout.connect(self._tick)
            self.timer.start(40)

        def _open_camera(self) -> bool:
            try:
                import cv2
                cap = cv2.VideoCapture(int(os.environ.get("VANI_CAMERA_INDEX", "0")), cv2.CAP_DSHOW)
                if not cap.isOpened():
                    try:
                        cap.release()
                    except Exception:
                        pass
                    self.cap = None
                    self.retry_at = time.time() + 1.5
                    self.status.setText("Camera busy/nahi mili — Windows Camera band karo ya permission do; retry ho raha hai…")
                    return False
                self.cap, self._bad_reads, self.retry_at = cap, 0, 0.0
                return True
            except Exception as e:
                self.cap = None
                self.retry_at = time.time() + 1.5
                self.status.setText("Camera nahi khul paya — retry ho raha hai… "
                                    f"({type(e).__name__})")
                return False

        def _start_ocr(self, frame):
            if self._ocr_running:
                return
            self._ocr_running = True
            snap = frame.copy()

            def work():
                try:
                    from . import camera_ar as _ca
                    res = _ca.ocr_frame_bgr(snap)
                except Exception as e:
                    res = {"text": "", "words": [], "width": 1, "height": 1, "frame_w": 1, "frame_h": 1,
                           "error": f"{type(e).__name__}: {str(e)[:100]}"}
                with self._ocr_lock:
                    self._latest_ocr = res
                self._ocr_running = False

            threading.Thread(target=work, daemon=True, name="deep-camera-ocr").start()

        def _tick(self):
            import cv2
            from . import camera_ar
            now = time.time()
            if self.cap is None and now >= self.retry_at:
                self._open_camera()
            if self.cap is not None:
                ok, frame = self.cap.read()
                if ok and frame is not None:
                    self._bad_reads = 0
                    self.last_frame = frame
                else:
                    self._bad_reads += 1
                    if self._bad_reads > 30:
                        try:
                            self.cap.release()
                        except Exception:
                            pass
                        self.cap = None
                        self.retry_at = now + 1.2
                        self.status.setText("Camera disconnect ho gayi — reconnect ka wait ho raha hai…")
            frame = self.last_frame
            if self.cap is None or frame is None:
                return
            # OCR runs on a worker thread (keeps the preview smooth); results are picked up on the GUI thread
            with self._ocr_lock:
                res = self._latest_ocr
                self._latest_ocr = None
            if res is not None:
                self.last_ocr = res
                self.last_ocr_at = time.time()
                if res.get("error"):
                    self.status.setText(f"OCR error: {res['error']}")
                else:
                    self.status.setText((res.get("text") or "(koi text nahi mila — page paas aur roshni me rakho)")[:400])
            if not self._ocr_running and time.time() - self.last_ocr_at >= 1.2:
                self._start_ocr(frame)
            fh, fw = frame.shape[:2]
            ocr = self.last_ocr
            words = camera_ar.scale_words(ocr.get("words", []), ocr.get("width", 1) or 1, ocr.get("height", 1) or 1, fw, fh)
            vis = camera_ar.annotate(frame, words)
            try:
                rgb = cv2.cvtColor(vis, cv2.COLOR_BGR2RGB)
                h, w, ch = rgb.shape
                img = QImage(rgb.data, w, h, ch * w, QImage.Format_RGB888).copy()
                self.preview.setPixmap(QPixmap.fromImage(img).scaled(self.preview.width(), self.preview.height(),
                                                                    Qt.KeepAspectRatio, Qt.SmoothTransformation))
            except Exception:
                pass

        def closeEvent(self, ev):
            try:
                self.timer.stop()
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

    return CameraReaderWindow()
