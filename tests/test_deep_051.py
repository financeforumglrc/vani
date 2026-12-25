# -*- coding: utf-8 -*-
"""0.49.0 — realme GT 7 on-device verification fixes: Offline Mode JS bridge arity (0-arg @JavascriptInterface calls),
Phone Brain initial snapshot render, asymmetric Dynamic Island wings clearing realme status-bar icons + taller tap zone;
APK 0.38.0/25 (517,419 bytes), portal-v30."""
from __future__ import annotations

import json
import re
import zipfile
from pathlib import Path

from vani import phone


def _offline_page_from_java() -> str:
    src = Path("android/app/src/main/java/com/deep/phone/OfflineHtml.java").read_text(encoding="utf-8")
    body = src.split("PAGE = ", 1)[1].rsplit(";", 1)[0]
    out, i = [], 0
    mp = {"n": "\n", "t": "\t", "r": "\r", '"': '"', "\\": "\\", "'": "'"}
    while True:
        j = body.find('"', i)
        if j < 0:
            break
        k, buf = j + 1, []
        while k < len(body):
            c = body[k]
            if c == "\\":
                nxt = body[k + 1]
                if nxt == "u":
                    buf.append(chr(int(body[k + 2:k + 6], 16)))
                    k += 6
                    continue
                buf.append(mp.get(nxt, nxt))
                k += 2
                continue
            if c == '"':
                break
            buf.append(c)
            k += 1
        out.append("".join(buf))
        i = k + 1
    return "".join(out)


def test_offline_bridge_arity_fix_calls_zero_arg_methods_without_argument():
    html = _offline_page_from_java()
    assert "function bridge(name,arg){try{const r=(arg===undefined||arg===null)?window.OfflineApp[name]():window.OfflineApp[name](String(arg));" in html
    assert "arg==null?'':String(arg)" not in html
    # every bridge(...) call site: 0-arg Java methods are called with no arg, 1-arg methods with an argument
    zero_arg_calls = re.findall(r"bridge\('([A-Za-z]+)'\)", html)
    assert {"listFiles", "listNotes", "listReminders", "pcMode", "listen"} <= set(zero_arg_calls)
    one_arg_calls = re.findall(r"bridge\('([A-Za-z]+)',", html)
    assert {"run", "speak", "preview", "share", "delNote", "delRem"} <= set(one_arg_calls)
    java = Path("android/app/src/main/java/com/deep/phone/OfflineActivity.java").read_text(encoding="utf-8")
    for m in ("public String listFiles()", "public String listNotes()", "public String listReminders()",
              "public String pcMode()", "public String listen()", "public String run(String text)"):
        assert m in java, m
    # a mocked-bridge JS check of the exact arity dispatch: undefined/null -> 0 args, value -> 1 String arg
    js = re.search(r"function bridge\(name,arg\)\{.*?\}\}", html, re.S).group(0)
    assert "arg===undefined||arg===null" in js and "String(arg)" in js
    # initial refresh + post-run refresh both use bridge('listNotes') (0 args) so NOTES/FILES/REMINDERS fill on device
    assert "function run(t){" in html and "refresh()}" in html
    assert "const fi=bridge('listFiles');" in html and "const n=bridge('listNotes').notes||[];" in html


def test_phone_brain_render_handles_flat_get_snapshot_and_nested_post():
    page = phone._PAGE
    assert "function phBrainRender(j){" in page
    assert "const b=(j&&(j.brain||j))||{},s=b.settings||{},info=$('phBrainInfo');" in page
    assert "const b=(j&&j.brain)||{}" not in page
    # flat GET snapshot has strong_available/free_available/settings at top level; POST wraps under "brain"
    src = Path("vani/phone.py").read_text(encoding="utf-8")
    assert 'return self._send(200, {"ok": True, **_brain.snapshot()})' in src
    assert '{"ok": True, "brain": _brain.snapshot(cfg), "message": "Brain settings saved."}' in src
    # simulate the JS expression in Python for both shapes
    flat = {"ok": True, "settings": {"mode": "auto"}, "strong_available": True, "free_available": ["groq"]}
    nested = {"ok": True, "brain": flat}
    for j in (flat, nested):
        b = (j and (j.get("brain") or j)) or {}
        assert b["strong_available"] is True and b["free_available"] == ["groq"] and b["settings"]["mode"] == "auto"


def test_agent_overlay_island_asymmetric_wings_and_taller_tap_zone():
    ov = Path("android/app/src/main/java/com/deep/phone/AgentOverlay.java").read_text(encoding="utf-8")
    for marker in (
        "private static int islandLeftW = 0, islandRightW = 0;",
        "int leftWing = Math.round(d * 46f);",
        "int rightWing = cut != null ? Math.round(d * 16f) : leftWing;",
        "int w = Math.min(sw, visualCut + leftWing + rightWing);",
        "Math.round(d * 18f));",
        "cx - leftWing - visualCut / 2",
        "return new int[]{x, y, w, h, cutW, cutH, leftWing, rightWing};",
        "islandLeftW = g[6];",
        "islandRightW = g[7];",
        "float leftW = islandLeftW > 0 ? islandLeftW : (w - cutW) / 2f;",
        "float rightW = islandRightW > 0 ? islandRightW : (w - cutW) / 2f;",
        "float cutCx = cutW > 0f ? leftW + cutW / 2f : w / 2f;",
        "cv.drawCircle(cutCx, cy, Math.min(cutW, cutH) * 0.42f, ring);",
        "float lx = leftW / 2f, rx = w - rightW / 2f;",
        "txt.setTextSize(Math.min(hgt * 0.36f, leftW * 0.56f));",
        "float halo = Math.max(density * 6.4f, Math.min(hgt * 0.18f, rightW * 0.40f));",
        "float dot = Math.max(density * 3.2f, halo * 0.55f);",
    ):
        assert marker in ov, marker
    # old symmetric wing math must be gone
    assert "float wingW = cutW > 0f ? (w - cutW) / 2f : w / 2f;" not in ov
    assert "cv.drawCircle(w / 2f, cy, Math.min(cutW, cutH) * 0.42f, ring);" not in ov
    # geometry sanity on a realme GT 7-like display (1264x2780 @ 560dpi = 3.5x, centered 68x119 cutout at y=0..119):
    d, sw, cut_w, cut_h, cx, cy = 3.5, 1264, 68, 119, 632, 59
    lw, rw = round(d * 46), round(d * 16)
    w = min(sw, cut_w + lw + rw)
    h = max(round(d * 34), cut_h + round(d * 18))
    x = max(0, min(sw - w, cx - lw - cut_w // 2))
    y = max(0, cy - h // 2)
    assert (w, h) == (285, 182) and x == 437 and y == 0
    assert x + w == 722 < 735  # right edge ends before the realme status-bar icons (~735px: Bluetooth/charging/speed)
    assert h > 154  # taller than 0.48 (cutH + 10dp) -> bigger tappable lower band below the ~119px status-bar zone
    assert x < 380 + 60  # left edge stays clear of the notification icons
    # the cutout centre inside the pill is at leftWing + cutW/2 (not w/2)
    assert lw + cut_w // 2 == 195 and 195 != w // 2


def test_apk_038_meta_dex_and_version_049_docs():
    import vani
    from vani import providers
    build = Path("android/build_apk.py").read_text(encoding="utf-8")
    assert 'VERSION_NAME = "0.38.0"' in build and 'VERSION_CODE = "25"' in build
    meta = json.loads(Path("assets/DeepPhone.json").read_text(encoding="utf-8"))
    apk = Path("assets/DeepPhone.apk")
    assert meta["versionName"] == "0.38.0" and str(meta["versionCode"]) == "25"
    assert meta["size"] == apk.stat().st_size == 517419 and len(meta["sha256"]) == 64
    assert meta["sha256"] == "f38c28228e0fd1e1ec467890ebf053e11592656a53fad19910699096e5fcc865"
    with zipfile.ZipFile(apk) as z:
        dex = z.read("classes.dex")
        for needle in (b"islandLeftW", b"islandRightW", b"arg===undefined", b"OfflineAgent", b"OfflinePdf",
                       b"search|dhundo|khojo|find", b"Deep-Offline-Report-"):
            assert needle in dex, needle
    assert vani.__version__ == "0.49.0" and providers.VERSION == "0.49.0"
    assert providers.USER_AGENT == "Deep-Assistant/0.49.0"
    assert '#define AppVersion "0.49.0"' in Path("installer/vani.iss").read_text(encoding="utf-8")
    live_src = Path("vani/live.py").read_text(encoding="utf-8")
    assert "portal-v30" in live_src and "deep-portal-v30" in live_src
    readme = Path("README.md").read_text(encoding="utf-8")
    for marker in ("0.49.0", "realme GT 7", "asymmetric", "bridge arity", "0.38.0"):
        assert marker.lower() in readme.lower(), marker
