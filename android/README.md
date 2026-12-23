# Deep Phone — Android app (`assets/DeepPhone.apk`)

A tiny native WebView wrapper around Deep's Phone app server (zero Gradle dependencies; pure
`android.app.Activity` + WebView + ZXing core for QR scanning). Built for `minSdk 24`, `targetSdk 34`,
label **Deep**, same launcher icon as the PWA.

## What it does
- **Pair once:** first launch shows *Pair Deep Phone* — **Scan QR from PC** (camera + ZXing core), **Paste**
  (clipboard) or type the pairing link from the dashboard (`Phone & sync` → QR / Copy pairing link). The base URL
  and pairing token are stored in the app's private SharedPreferences (never hard-coded in the APK).
- **Opens the Deep Phone app** (`http://<PC-IP>:47830/?token=…&app=android`) in a full-screen WebView with
  JavaScript/DOM storage enabled and cleartext HTTP allowed (LAN only). Token is stripped from the URL by the page.
- **Share to Deep:** share text from any app → **Deep** appears in the Android share sheet; the shared text is
  pre-filled in the command box (or saved until you finish pairing, then sent along).
- **Offline page:** if the PC is unreachable, Retry / Change link buttons appear (`DeepApp.reload()` /
  `DeepApp.repair()` JS bridge).
- **Change pairing link** in the page footer calls the native `DeepApp.repair()` (clears the saved pairing).
- **Voice command (0.23.0):** `DeepApp.startVoice()` opens the system speech recognizer (`RecognizerIntent`,
  en-IN); the transcript goes back to the page via `window.__voiceResult(text)` and is sent as a Deep command.
- **Remote desktop (0.23.0):** the phone page (served by Deep) adds live laptop screen view + touch/mouse/keyboard
  control + text typing; the APK just renders it in the WebView (no extra permissions needed).
- **Full-screen remote display (0.25.0):** the phone page's `Full screen` button calls
  `DeepApp.setFullscreen(true)` → `MainActivity.applyImmersive()` hides the status/navigation bars (immersive sticky,
  re-applied on focus); Android Back exits full-screen first (`window.__exitFullscreen`).
- **Deep Android Agent (0.26.0):** native on-device agent — `DeepAgentService` (AccessibilityService: UI tree,
  screenshot on Android 11+, gestures, text, global keys), `AgentRunner` (observe → Deep PC brain
  `POST /api/agent/step` → act loop, guardrails, confirmations, TTS, notification), `AgentOverlay` (draggable
  bubble: tap = voice/stop/confirm, long-press = open Agent tab), `AgentVoiceActivity` (system recognizer),
  `AgentActionReceiver` (notification Stop / Confirm / Cancel), `AgentApi` (LAN/tunnel JSON client).
  Setup once on the phone: **Agent** tab → Accessibility ON (+ Android 13+ *Allow restricted settings* in App
  info if needed) → overlay permission → notifications → **Start bubble**. Banking/UPI/password-manager apps are
  hard-blocked; Send/Post/Delete/Pay actions ask for confirmation ("haan" or say the same command twice).
  Min Android 8 (API 24); screenshots need Android 11+ (API 30) — older phones work text-only via the UI tree.
- **0.28.0 (PC side only, APK unchanged 0.27.0 / code 8):** Deep's PC brain now runs always-on in the background
  (Windows Startup shortcut + detached WMI launch, dashboard “Always-on background agent” card) — the phone agent
  stays connected without OpenCode or any terminal open.
- **Agent 0.27.0 upgrades:** compound flows (2–4 parts joined by aur/phir/then/and — e.g. *Settings kholo aur
  Network & internet tap karo*), deep links via new `open_url` action (YouTube/Play Store/Maps/Google search,
  websites — only http/https/market/geo schemes allowed), Reels Autopilot policies (`like karo`, `save karo`,
  `skip ads`, `slow`/`fast` dwell via `pause_ms`), quick task chips + persisted recent-task history (`agent_history`)
  in the Agent tab, bubble position saved (`agent_bubble_x/y`), MAX_STEPS 40. APK 0.27.0 (versionCode 8).
- **Phone app 2.0 (0.24.0):** tabbed UI (Control / Screen / Files / More), trackpad precision mode, clipboard sync,
  Lock PC, extra key combos (Alt+Tab, Win, Ctrl+A/Z/S), phone → laptop file transfer (`Downloads\DeepPhone`),
  quality presets, latency display, and **in-app update check**: `DeepApp.appVersion()` + `DownloadListener`
  (opens `/app.apk` in the system browser/download manager; install over the existing app keeps pairing/data).
  The build also writes `assets/DeepPhone.json` (`versionName`, `versionCode`, `sha256`, `size`) which `/api/ping`
  and the dashboard use for the current APK version.
- Voice typing works through the phone keyboard's mic button; approvals, pause/resume, report, quick chips,
  notifications and dashboard link all come from the phone page itself.

## Install on the phone
1. PC par Deep chalu karo, phone aur PC same Wi-Fi par rakho.
2. PC dashboard → **Phone & sync** → **Phone se link karne ke steps** follow karo (ya QR scan karo).
3. Phone par APK download karo: dashboard → **Download Android APK** (ya phone page → Download Android APK, ya
   `http://<PC-IP>:47830/app.apk`). Browser me **Install unknown apps** allow karo.
4. App kholo → **Scan QR from PC** (dashboard ka QR) ya **Copy pairing link** → app me **Paste** → **Pair & Connect**.
   Bas — agla launch seedha Deep Phone app kholega.

## Build from source (no Gradle)
Needs once:
- JDK 17 (`JAVA_HOME` or `--jdk`)
- Android SDK with `platforms;android-34` and `build-tools;34.0.0` (`sdkmanager` from command-line tools;
  `--sdk` or `ANDROID_SDK_ROOT`). Licenses: `sdkmanager --licenses`.
- ZXing core 3.5.3 jar: https://repo1.maven.org/maven2/com/google/zxing/core/3.5.3/core-3.5.3.jar
  (save to `android/libs/zxing-core-3.5.3.jar` or pass `--zxing`).

```powershell
python android/build_apk.py --sdk "$env:LOCALAPPDATA\Android\Sdk" --jdk "C:\Program Files\Eclipse Adoptium\jdk-17" `
  --zxing android\libs\zxing-core-3.5.3.jar
```

The script runs `aapt2 compile/link` → `javac` (sources + generated `R.java`, Java 8 bytecode) → `d8`
(app classes + ZXing core) → adds `classes.dex` → `zipalign` → `apksigner sign` (key at
`android/debug.keystore`, auto-generated once, gitignored; reuse it for in-place updates) → writes
`dist/DeepPhone.apk` and copies it to `assets/DeepPhone.apk` (bundled by the installer and served at `/app.apk`).

## Source layout
- `app/src/main/AndroidManifest.xml` — permissions (INTERNET, CAMERA), launcher + share-text intent filter,
  `usesCleartextTraffic=true`, exported MainActivity only; PairActivity / QrScanActivity are internal.
- `app/src/main/java/com/deep/phone/MainActivity.java` — WebView shell, pairing gate, share handling, offline page,
  `DeepApp` bridge (`isNative`, `reload`, `repair`), back-button navigation.
- `app/src/main/java/com/deep/phone/PairActivity.java` — paste link / clipboard / launch QR scanner, validates
  `http(s)://host[:port]/?token=…`, saves prefs, opens MainActivity.
- `app/src/main/java/com/deep/phone/QrScanActivity.java` — Camera preview + ZXing `MultiFormatReader` QR decode.
- `app/src/main/res/` — app name + launcher icons (generated from `assets/pwa-512.png`).
