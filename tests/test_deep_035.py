"""0.36.0 — openApp fix for apps with multiple launcher activities (launch the MATCHED activity via explicit
ComponentName instead of the package default launcher intent); APK 0.31.0 (code 12)."""
from __future__ import annotations

import json
import urllib.request
import zipfile
from pathlib import Path

from vani import phone, providers
import vani


def test_version_0341_and_apk_0301_metadata():
    assert vani.__version__ == "0.36.0" and providers.VERSION == "0.36.0"
    assert providers.USER_AGENT == "Deep-Assistant/0.36.0"
    assert '#define AppVersion "0.36.0"' in Path("installer/vani.iss").read_text(encoding="utf-8")
    apk = Path("assets/DeepPhone.apk")
    meta = json.loads(Path("assets/DeepPhone.json").read_text(encoding="utf-8"))
    assert meta["versionName"] == "0.31.0" and meta["versionCode"] == "15"
    assert meta["size"] == apk.stat().st_size and len(meta["sha256"]) == 64
    assert phone.apk_meta()["versionName"] == "0.31.0" and phone.apk_meta()["versionCode"] == "15"
    with zipfile.ZipFile(apk) as z:
        dex = z.read("classes.dex")
        for needle in (b"setClassName", b"android.intent.category.LAUNCHER", b"ScreenStreamer",
                       b"DeepAgentService", b"com.supercell.clashofclans", b"com.supercell.clashroyale"):
            assert needle in dex, needle


def test_open_app_launches_matched_launcher_activity():
    src = Path("android/app/src/main/java/com/deep/phone/AgentRunner.java").read_text(encoding="utf-8")
    a = src.index("// resolve by app label among launcher apps")
    block = src[a:a + 1500]
    # the matched ResolveInfo's own package+activity is launched explicitly (not the package default launcher intent)
    assert "li.setClassName(ri.activityInfo.packageName, ri.activityInfo.name);" in block
    assert "Intent.ACTION_MAIN" in block and "Intent.CATEGORY_LAUNCHER" in block
    assert "getLaunchIntentForPackage(ri.activityInfo.packageName)" not in block
    assert "0.30.1: launch the MATCHED launcher activity" in block
    # alias path still uses the package launch intent
    alias = src.index("String[] aliases = aliasPackages(name);")
    assert "pm.getLaunchIntentForPackage(p)" in src[alias:alias + 700]


def test_ping_reports_apk_0301(env_sandbox, monkeypatch):
    monkeypatch.delenv("VANI_PHONE_TOKEN", raising=False)
    monkeypatch.setattr(phone, "TOKEN_FILE", env_sandbox / "phone_token.txt")
    monkeypatch.setattr(phone, "FILES_DIR", env_sandbox / "PhoneFiles")
    phone.stop()
    phone._STATE["token"] = ""
    info = phone.start(host="127.0.0.1", port=0, state=lambda: {"tasks": []}, on_command=lambda t: "ok")
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{info['port']}/api/ping", timeout=8) as r:
            pj = json.loads(r.read().decode("utf-8"))
        assert pj["apk_version"] == "0.31.0" and pj["apk_code"] == "15"
        assert pj["apk_size"] == phone.apk_meta()["size"]
        assert pj["apk_sha256"] == phone.apk_meta()["sha256"][:16]
    finally:
        phone.stop()
