"""Live OS clipboard check for smart selection actions (real Ctrl+C / Ctrl+V into a real Tk text field).

Not collected by pytest. Uses a fake model reply so it is instant and costs no tokens; the real model path
is covered by tests/live_opencode.py. It refuses to run unless the foreground window is its own test window,
so keystrokes can never land in another app. The previous clipboard text is restored afterwards.
"""
from __future__ import annotations

import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

TITLE = "Deep Selection Clipboard Test"
SOURCE = "helo wrld, this are a test."
FIXED = "Hello world, this is a test."


def _clip_read():
    import win32clipboard as cb
    try:
        cb.OpenClipboard()
        try:
            return cb.GetClipboardData(cb.CF_UNICODETEXT) or ""
        except Exception:
            return ""
        finally:
            cb.CloseClipboard()
    except Exception:
        return ""


def _clip_write(text):
    import win32clipboard as cb
    cb.OpenClipboard()
    try:
        cb.EmptyClipboard()
        if text:
            cb.SetClipboardData(cb.CF_UNICODETEXT, text)
    finally:
        cb.CloseClipboard()


def _force_foreground(root, hwnd) -> bool:
    """Bring our own Tk window to the foreground (Windows blocks plain SetForegroundWindow from background apps)."""
    import win32api
    import win32con
    import win32gui
    import win32process
    fg = win32gui.GetForegroundWindow()
    tf = win32process.GetWindowThreadProcessId(fg)[0]
    me = win32api.GetCurrentThreadId()
    attached = False
    try:
        if tf and tf != me:
            win32process.AttachThreadInput(me, tf, True)
            attached = True
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        win32gui.BringWindowToTop(hwnd)
        win32gui.SetForegroundWindow(hwnd)
        try:
            win32gui.SetFocus(hwnd)
        except Exception:
            pass
    except Exception:
        pass
    finally:
        if attached:
            win32process.AttachThreadInput(me, tf, False)
    root.update()
    return TITLE in win32gui.GetWindowText(win32gui.GetForegroundWindow())


def main() -> int:
    import win32gui
    try:
        import tkinter as tk
    except Exception as e:
        print(f"SKIP: tkinter is unavailable ({e})")
        return 3
    old_clip = _clip_read()
    root = None
    old_fg = win32gui.GetForegroundWindow()
    try:
        root = tk.Tk()
        root.title(TITLE)
        root.geometry("560x150+120+120")
        root.attributes("-topmost", True)
        box = tk.Text(root, font=("Segoe UI", 12), height=4)
        box.pack(fill="both", expand=True, padx=8, pady=8)
        box.insert("1.0", SOURCE)
        box.tag_add("sel", "1.0", "end-1c")
        box.mark_set("insert", "1.0")
        root.update()
        root.focus_force()
        box.focus_set()
        root.lift()
        root.update()

        # Safety: only proceed when our own window is really in the foreground.
        top_hwnd = win32gui.GetAncestor(int(root.winfo_id()), 2)
        fg_ok = False
        for _ in range(4):
            if _force_foreground(root, top_hwnd):
                fg_ok = True
                break
            time.sleep(0.15)
        if not fg_ok:
            print("SKIP: could not bring the Tk test window to the foreground; no keys were sent.")
            return 3
        print("PASS  test window is foreground; sending real Ctrl+C and Ctrl+V")

        from vani import selection

        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **kw: SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=FIXED))], usage=None))))
        agent = SimpleNamespace(backends=[(client, "deepseek-v4.1-flash")])
        result = {}

        def work():
            try:
                result["out"] = selection.run("fix", agent)
            except Exception as exc:  # pragma: no cover - reported below
                result["err"] = repr(exc)

        t = threading.Thread(target=work, daemon=True)
        t.start()
        end = time.time() + 8
        while t.is_alive() and time.time() < end:
            root.update()
            time.sleep(0.01)
        t.join(timeout=1)
        root.update()
        time.sleep(0.2)
        root.update()
        text_now = box.get("1.0", "end-1c").strip()
        clip_now = _clip_read()
        print("RESULT:", result)
        print("TEXT NOW:", repr(text_now))
        print("CLIPBOARD NOW:", repr(clip_now))
        if result.get("err"):
            print("FAIL:", result["err"])
            return 1
        if text_now != FIXED:
            print("FAIL: Ctrl+V did not replace the selected text with the corrected result")
            return 1
        if clip_now != FIXED:
            print("FAIL: clipboard does not hold the corrected result")
            return 1
        if "Fixed the spelling and grammar" not in result.get("out", ""):
            print("FAIL: unexpected result message")
            return 1
        print("PASS  selected text was copied, transformed and pasted back over the selection")
        print("LIVE SELECTION CLIPBOARD RESULT: PASS")
        return 0
    finally:
        if root is not None:
            try:
                root.update()
                root.destroy()
            except Exception:
                pass
        try:
            _clip_write(old_clip)
        except Exception:
            pass
        try:
            import win32gui
            if old_fg and win32gui.IsWindow(old_fg) and win32gui.GetForegroundWindow() != old_fg:
                win32gui.ShowWindow(old_fg, 9)
                win32gui.SetForegroundWindow(old_fg)
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(main())
