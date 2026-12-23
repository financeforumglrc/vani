"""0.22.4 regression: 'Open live dashboard' (tray / Ctrl+Alt+D) showed
``http://127.0.0.1:47840/  name 'os' is not defined`` because app.py used ``os.startfile`` without importing ``os``.
"""
from __future__ import annotations

import inspect
import os
import webbrowser

from vani import app as app_mod


def test_open_in_browser_uses_os_startfile_and_webbrowser_fallback(monkeypatch):
    calls = []
    monkeypatch.setattr(app_mod.os, "startfile", lambda u: calls.append(u), raising=False)
    assert app_mod.os is os
    assert app_mod.open_in_browser("http://127.0.0.1:47840/") is True
    assert calls == ["http://127.0.0.1:47840/"]
    assert app_mod.open_in_browser("   ") is False
    assert calls == ["http://127.0.0.1:47840/"]
    assert app_mod.open_in_browser(None) is False  # type: ignore[arg-type]

    def boom(_u):
        raise OSError("no handler for url")

    monkeypatch.setattr(app_mod.os, "startfile", boom, raising=False)
    opened = []
    monkeypatch.setattr(webbrowser, "open", lambda u, new=0: (opened.append((u, new)), True)[1])
    assert app_mod.open_in_browser("http://127.0.0.1:47840/") is True
    assert opened == [("http://127.0.0.1:47840/", 2)]

    monkeypatch.setattr(webbrowser, "open", lambda *a, **k: False)
    assert app_mod.open_in_browser("http://127.0.0.1:47840/") is False


def test_dashboard_open_path_no_longer_hits_nameerror(env_sandbox, monkeypatch):
    # module-level import os is present (the root cause of NameError: name 'os' is not defined)
    src = inspect.getsource(app_mod)
    assert "\nimport os\n" in src and app_mod.os is os
    # the tray/hotkey _open_live handler delegates to the helper instead of calling an unimported os.startfile
    main_src = inspect.getsource(app_mod.main)
    assert "if open_in_browser(url):" in main_src and "os.startfile(live.url())" not in main_src
    assert "os.startfile(url)" not in main_src

    # simulate exactly the user's case: live dashboard is already running, handler opens its URL in the browser
    opened = []
    monkeypatch.setattr(app_mod.os, "startfile", lambda u: opened.append(u), raising=False)
    monkeypatch.setattr(app_mod, "show_info", lambda *a, **k: (_ for _ in ()).throw(AssertionError("error dialog shown")),
                        raising=False)
    url = "http://127.0.0.1:47840/"
    assert app_mod.open_in_browser(url) is True and opened == [url]
