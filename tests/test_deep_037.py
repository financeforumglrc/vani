"""0.35.0 — Phone self-update / PC-pushed APK updates: phone reports app_version/app_code in the idle poll, the PC
answers with the newer APK info (+ explicit push), SelfUpdater downloads /app.apk, verifies SHA-256, commits a
PackageInstaller session, UpdateResultReceiver handles the result and DeepAgentService auto-confirms the system
install dialog; phone page "Update now"; APK 0.31.0 (code 14)."""
from __future__ import annotations

import json
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

import pytest

from vani import phone, providers
import vani


def _http(base, path, method="GET", data=None, token=None, timeout=15):
    body = json.dumps(data).encode("utf-8") if data is not None else None
    hdrs = {"Content-Type": "application/json"}
    if token:
        hdrs["X-Deep-Token"] = token
    req = urllib.request.Request(base + path, method=method, data=body, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)


@pytest.fixture
def iso(env_sandbox, monkeypatch):
    monkeypatch.delenv("VANI_PHONE_TOKEN", raising=False)
    monkeypatch.setattr(phone, "TOKEN_FILE", env_sandbox / "phone_token.txt")
    monkeypatch.setattr(phone, "FILES_DIR", env_sandbox / "PhoneFiles")
    phone.stop()
    phone._STATE["token"] = ""
    phone._STATE["pending"].clear()
    phone._screen_reset()
    with phone._LOCK:
        phone._UPDATE.update(push_until=0.0, last_version="", last_code=0, last_seen=0.0, last_device="")
    yield env_sandbox
    phone.stop()
    phone._screen_reset()
    with phone._LOCK:
        phone._UPDATE.update(push_until=0.0, last_version="", last_code=0, last_seen=0.0, last_device="")


def test_version_0343_and_apk_0303_metadata():
    assert vani.__version__ == "0.35.0" and providers.VERSION == "0.35.0"
    assert providers.USER_AGENT == "Deep-Assistant/0.35.0"
    assert '#define AppVersion "0.35.0"' in Path("installer/vani.iss").read_text(encoding="utf-8")
    apk = Path("assets/DeepPhone.apk")
    meta = json.loads(Path("assets/DeepPhone.json").read_text(encoding="utf-8"))
    assert meta["versionName"] == "0.31.0" and meta["versionCode"] == "15"
    assert meta["size"] == apk.stat().st_size == 476459 and len(meta["sha256"]) == 64
    assert phone.apk_meta()["versionName"] == "0.31.0" and phone.apk_meta()["versionCode"] == "15"
    with zipfile.ZipFile(apk) as z:
        dex = z.read("classes.dex")
        man = z.read("AndroidManifest.xml")
        for needle in (b"SelfUpdater", b"UpdateResultReceiver", b"deep-updater", b"INSTALL_RESULT",
                       b"updateInstall", b"updateStatus", b"updateOpenPermission", b"/api/phone/update-info",
                       b"canRequestPackageInstalls", b"Install unknown apps", b"autoConfirmActive",
                       b"deep-install-click", b"packageinstaller", b"app_code", b"app_version",
                       b"openWrite", b"base.apk"):
            assert needle in dex, needle
    assert (b"REQUEST_INSTALL_PACKAGES" in man) or ("REQUEST_INSTALL_PACKAGES".encode("utf-16le") in man)


def test_self_updater_java_and_hooks_source():
    d = Path("android/app/src/main/java/com/deep/phone")
    su = (d / "SelfUpdater.java").read_text(encoding="utf-8")
    for marker in ("final class SelfUpdater", "static void onUpdateInfo(final Context ctx, JSONObject info, boolean autoStart)",
                   "static String refreshAndStart(Context ctx)", "static JSONObject fetchUpdateInfo(Context ctx)",
                   '"/api/phone/update-info"', "static void startInstall(final Context ctx, boolean force)",
                   "private static void downloadAndInstall(Context ctx, String name, String sha, long size)",
                   'replaceAll("/+$", "") + "/app.apk"', 'MessageDigest.getInstance("SHA-256")',
                   "PackageInstaller.SessionParams.MODE_FULL_INSTALL", "USER_ACTION_REQUIRED",
                   'session.openWrite("base.apk", 0, total)', "session.commit(pi.getIntentSender())",
                   "PendingIntent.FLAG_MUTABLE", "STATUS_PENDING_USER_ACTION", "static void onInstallResult(Context ctx, Intent intent)",
                   "static void openInstallPermissionSettings(Context ctx)", "ACTION_MANAGE_UNKNOWN_APP_SOURCES",
                   "canRequestPackageInstalls()", "static void noteAutoConfirmed()", "static boolean autoConfirmActive()",
                   "deep-updater"):
        assert marker in su, marker
    assert "openOutputStream()" not in su  # not in the public SDK stubs — use openWrite
    rc = (d / "UpdateResultReceiver.java").read_text(encoding="utf-8")
    assert "extends BroadcastReceiver" in rc and "SelfUpdater.onInstallResult(context, intent)" in rc
    ss = (d / "ScreenStreamer.java").read_text(encoding="utf-8")
    for marker in ('poll.put("app_code", SelfUpdater.installedCode(ctx))', 'poll.put("app_version", SelfUpdater.installedName(ctx))',
                   'JSONObject upd = res.optJSONObject("update")', "SelfUpdater.onUpdateInfo(ctx, upd, true)",
                   'AgentApi.post(ctx, "/api/phone/screen/poll", poll, 5000)'):
        assert marker in ss, marker
    ma = (d / "MainActivity.java").read_text(encoding="utf-8")
    for marker in ("public String updateStatus()", "public String updateInstall()", "public String updateOpenPermission()",
                   "SelfUpdater.refreshAndStart(getApplicationContext())", 'getBooleanExtra("update_now", false)'):
        assert marker in ma, marker
    ar = (d / "AgentRunner.java").read_text(encoding="utf-8")
    assert 'o.put("update", SelfUpdater.statusJson(ctx));' in ar
    svc = (d / "DeepAgentService.java").read_text(encoding="utf-8")
    for marker in ('ps.contains("packageinstaller")', "SelfUpdater.autoConfirmActive()", "tapInstallDialogButton()",
                   "private AccessibilityNodeInfo findClickableText(", 'String[] want = {"update", "install"',
                   "gestureTap(r.centerX(), r.centerY())", "performAction(AccessibilityNodeInfo.ACTION_CLICK)",
                   "void startInstallWatch()", "SelfUpdater.noteAutoConfirmed()", '"deep-install-click"',
                   "import android.os.SystemClock;"):
        assert marker in svc, marker
    cfg = Path("android/app/src/main/res/xml/accessibility_service_config.xml").read_text(encoding="utf-8")
    assert 'android:isAccessibilityTool="true"' in cfg  # Android 14+ accessibilityDataSensitive installer button
    su_src = su
    for marker in ("startInstallWatch()", "install dialog"):
        assert marker in su_src, marker
    man = Path("android/app/src/main/AndroidManifest.xml").read_text(encoding="utf-8")
    assert "android.permission.REQUEST_INSTALL_PACKAGES" in man and 'android:name=".UpdateResultReceiver"' in man
    build = Path("android/build_apk.py").read_text(encoding="utf-8")
    assert 'VERSION_NAME = "0.31.0"' in build and 'VERSION_CODE = "15"' in build


def test_update_payload_and_status_logic(iso):
    info = phone.latest_apk_info()
    assert info["version_code"] == 15 and info["version_name"] == "0.31.0" and info["url"] == "/app.apk"
    assert len(info["sha256"]) == 64 and info["size"] == 476459
    # older phone gets the update payload; current phone gets nothing; old APKs without app_code need a push
    p = phone.update_payload_for(13, False)
    assert p and p["version_code"] == 15 and p["version_name"] == "0.31.0" and p["auto"] is True and p["push"] is False
    assert phone.update_payload_for(15, False) is None and phone.update_payload_for(15, True) is None
    assert phone.update_payload_for(0, False) is None
    p2 = phone.update_payload_for(0, True)
    assert p2 and p2["push"] is True and p2["version_code"] == 15
    st = phone.update_status()
    assert st["apk_code"] == 15 and st["push_active"] is False
    phone.push_update()
    st = phone.update_status()
    assert st["push_active"] is True and st["push_left_s"] > 500


def test_phone_server_update_endpoints_flow(iso):
    info = phone.start(host="127.0.0.1", port=0, state=lambda: {"tasks": []}, on_command=lambda t: "ok")
    base = f"http://127.0.0.1:{info['port']}"
    tok = phone.token()
    try:
        # update-info is token protected; returns the APK this PC serves
        assert _http(base, "/api/phone/update-info")[0] == 401
        st, raw, _ = _http(base, "/api/phone/update-info", token=tok)
        j = json.loads(raw)
        assert st == 200 and j["ok"] and j["version_code"] == 15 and j["version_name"] == "0.31.0" and j["url"] == "/app.apk"
        # idle poll with an older app_code → update block (auto download+install), phone info recorded
        st, raw, _ = _http(base, "/api/phone/screen/poll", "POST",
                           {"device": "Test Phone", "app_version": "0.30.2", "app_code": 13}, token=tok)
        j = json.loads(raw)
        assert st == 200 and j["ok"] and j["watch"] is False
        assert j["update"]["version_code"] == 15 and j["update"]["auto"] is True and j["update"]["push"] is False
        stt = phone.update_status()
        assert stt["phone_code"] == 13 and stt["phone_version"] == "0.30.2" and stt["update_pending"] is True
        # same poll from the latest app → no update block
        j = json.loads(_http(base, "/api/phone/screen/poll", "POST",
                             {"device": "Test Phone", "app_version": "0.31.0", "app_code": 15}, token=tok)[1])
        assert "update" not in j
        assert phone.update_status()["update_pending"] is False
        # push: an old-APK phone (no app_code) gets the payload with push=true; a current phone clears the push
        assert _http(base, "/api/phone/update/push", "POST", {})[0] == 401
        st, raw, _ = _http(base, "/api/phone/update/push", "POST", {}, token=tok)
        j = json.loads(raw)
        assert st == 200 and j["ok"] and j["push_active"] is True
        assert phone.update_status()["push_active"] is True
        j = json.loads(_http(base, "/api/phone/screen/poll", "POST", {"app_code": 15}, token=tok)[1])
        assert "update" not in j and phone.update_status()["push_active"] is False
        # push again → old phone (app_code 13) receives push=true; /app.apk route serves the APK
        phone.push_update()
        j = json.loads(_http(base, "/api/phone/screen/poll", "POST", {"app_code": 13}, token=tok)[1])
        assert j["update"]["push"] is True and j["update"]["version_code"] == 15
        st, raw, _ = _http(base, "/app.apk")
        assert st == 200 and raw[:2] == b"PK" and len(raw) == 476459
        # old client without app_code: update only when a push is active
        phone.push_update()
        j = json.loads(_http(base, "/api/phone/screen/poll", "POST", {}, token=tok)[1])
        assert j["update"]["push"] is True
        # /api/state exposes update summary
        sw = json.loads(_http(base, "/api/state", token=tok)[1])["update"]
        assert sw["apk_code"] == 15 and "push_active" in sw
    finally:
        phone.stop()
        with phone._LOCK:
            phone._UPDATE.update(push_until=0.0, last_version="", last_code=0, last_seen=0.0, last_device="")


def test_phone_page_update_ui_and_sw_v9():
    html = phone._PAGE
    for marker in ("appUpdateNow", "pollUpdateStatus", "updateNowBtn", "updateStatus", "updateInstall",
                   "PC se naya APK push hote hi phone khud download karke install karega", "Install unknown apps: OFF",
                   "DeepApp.updateInstall", "window.DeepApp.updateStatus"):
        assert marker in html, marker
    assert "const C = 'deep-phone-v9'" in phone._SW


def test_ping_reports_apk_0303(iso):
    info = phone.start(host="127.0.0.1", port=0, state=lambda: {"tasks": []}, on_command=lambda t: "ok")
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{info['port']}/api/ping", timeout=8) as r:
            pj = json.loads(r.read().decode("utf-8"))
        assert pj["apk_version"] == "0.31.0" and pj["apk_code"] == "15" and pj["apk_size"] == 476459
        assert pj["apk_sha256"] == phone.apk_meta()["sha256"][:16]
    finally:
        phone.stop()
