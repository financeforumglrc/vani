# Deep: voice assistant for Windows (Chrome-first, v0.55.0)

Deep (formerly Vani) is a hands-free assistant for Windows. Press a hotkey or call it by name, speak, and Deep
does the work in your own Chrome or in Windows apps, then answers on screen or out loud.

**Wake names:** “Hey Deep”, “Hey Agent”, “Deep ki Vani”, “Hey Vani”, and “Deepu” all work.
Internal paths, environment variables (`VANI_*`) and the Chrome extension ID keep the old `vani` name so saved
settings, the installed extension and your data stay compatible.

## Install (Windows 10/11)

### Option A — Installer (recommended)

1. Download **`DeepSetup.exe`** from the [latest GitHub Release](https://github.com/financeforumglrc/vani/releases/latest)
   and run it. It is per-user (no admin), installs to `%LOCALAPPDATA%\Programs\Deep`, brings its own Python 3.12 +
   packages, and adds Desktop and Start Menu shortcuts with optional Windows Startup (first setup needs internet, a few minutes).
2. Add your own AI key(s). Open `%LOCALAPPDATA%\Programs\Deep\.env` in Notepad. The easiest setup is a
   `GEMINI_API_KEY` (Live voice, speech-to-text, TTS; free tier available at https://aistudio.google.com/apikey) plus
   at least one brain provider such as `OPENCODE_API_KEY`, `SENSENOVA_API_KEY`, `GROQ_API_KEY`, `NVIDIA_API_KEY`,
   `OPENROUTER_API_KEY`, ... — set `VANI_PROVIDER=<id>` to the provider you want first. Every provider with a key
   joins the automatic fallback chain; see [AI configuration](#ai-configuration--many-providers-with-automatic-fallback-0110)
   and `.env.example`. Keys are never bundled or shared; they live only in your `.env` and go only to the provider
   you configured.
3. Start **Deep** from Desktop / Start Menu. It runs in the system tray (`pythonw -m vani --supervise`, auto-restarts
   if it crashes, optional start at sign-in). Hotkeys: **Ctrl+Alt+Space** talk · **Ctrl+Alt+X** stop work · **Ctrl+Alt+H**
   show/hide orb · **Ctrl+Alt+D** open dashboard · **Ctrl+Alt+T** type a command · **Ctrl+Alt+9** quit completely.
4. Open the dashboard at `http://127.0.0.1:47840/` (auto-login on this PC; from another device use the token in
   `%LOCALAPPDATA%\Vani\dashboard_token.txt`).

**Make it yours (owner profile + greeting).** Deep greets you on load with “Hello &lt;your first name&gt;, how are you?
I'm created by you. What kind of help do you need today?” and uses your profile for autofill and personal answers.
The repository ships only placeholder details. Copy `docs/owner_profile.example.json` to a private location (outside
the repo), fill in your name/profile/CV/website, and add
`VANI_OWNER_PROFILE=C:/Users/<you>/Documents/owner_profile.json` to `.env`. Restart Deep. Full reference:
[docs/OWNER_PROFILE.md](docs/OWNER_PROFILE.md).

### Option B — Run from source

Requirements: Windows 10/11 x64, Python 3.12 x64, Git, internet for the first package install.

```powershell
git clone https://github.com/financeforumglrc/vani.git
Set-Location vani
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
notepad .env                      # paste your AI key(s), set VANI_PROVIDER
.\.venv\Scripts\python.exe -m vani --supervise
```

- First run downloads speech models and is heavy; afterwards **Ctrl+Alt+Space** or the tray icon starts voice.
  `powershell -ExecutionPolicy Bypass -File make_shortcut.ps1` creates Desktop + Startup shortcuts.
- Chrome: open `chrome://extensions` → enable **Developer mode** → **Load unpacked** → choose `<repo folder>\chrome-extension`
  (Deep Bridge extension id `alikbddldjhebacepahamffibgafpkln`). Without it, Deep can still control a separate Chrome
  window via Playwright, Windows apps, files and the dashboard.
- Build the installer: install Inno Setup 6, make sure `installer_uv.exe` (a copy of `uv.exe`) exists in the repo root,
  then run `ISCC.exe installer\vani.iss` → `dist\DeepSetup.exe`.

### Android phone app (optional, all phone features)

Deep Phone adds the on-device bubble, accessibility agent (open/tap/type/scroll/reels/game loops), live phone-screen
watch, remote control and self-update.

1. Install **`DeepPhone.apk`** from the [Releases](https://github.com/financeforumglrc/vani/releases) assets (or from
   the dashboard **Phone** tab, which serves the PC's `assets/DeepPhone.apk` at `/app.apk`). Allow “Install unknown
   apps” for your browser/file manager for this one install.
2. On the PC open the dashboard → **Phone** tab: it shows QR codes + pairing link. **Same Wi-Fi (LAN)** QR is the
   primary (fastest, works without internet); the **From anywhere (HTTPS)** QR appears only when the public tunnel
   is healthy (use **Start / Restart remote access** for a fresh tunnel). The phone server is
   `http://<PC-LAN-IP>:47830/` and the pairing token is in `%LOCALAPPDATA%\Vani\phone_token.txt`.
3. Open **Deep Phone**, scan the **Same Wi-Fi (LAN)** QR (or open the dashboard QR with the phone camera / paste the
   pairing link `http://<PC-IP>:47830/?token=...` into the app), then enable **Accessibility** for Deep Phone,
   **Display over other apps** and **Notifications** as prompted so the bubble, phone agent and quick panel work.
   (Phone controls run through Deep's Accessibility service; nothing is uploaded.) QR scan na ho to dashboard ka
   **Copy LAN link** dabao aur link phone par kholo ya Android app me paste karo.
   **Phone voice (0.35.0):** pehli baar **Bol** dabane par Microphone permission allow karo — chhota in-app voice
   card khulega (Google voice ka full-screen dialog nahi). Agent ka final jawab Deep ki PC wali natural Gemini voice
   me sunai dega; PC unreachable ho to phone ka high-quality local voice fallback chalega.
4. Outside home Wi-Fi: dashboard → **Phone** → **Start remote access (HTTPS)** (auto-downloads `cloudflared.exe`,
   gives a public `trycloudflare.com` URL; no Cloudflare account needed). The public QR/link is shown only after
   DNS + HTTPS health check passes; if a tunnel goes stale, tap **Restart remote access** for a fresh URL. For a
   stable URL/own domain, put a named-tunnel token in `%LOCALAPPDATA%\Vani\cloudflared_token.txt` and its public
   hostname in `cloudflared_hostname.txt`.
5. Self-update: APK 0.30.3+ polls the PC server and installs a newer `assets\DeepPhone.apk` automatically
   (download → size + SHA-256 verify → Android PackageInstaller). Deep's Accessibility service auto-confirms the
   system installer on Android 14+; some OEM installers may show the final system “Update” dialog once. If “Install
   unknown apps” is blocked, allow it once — the phone page has an **Update now** button and live status.

**Rebuild the APK from source (optional):** needs JDK 17, Android SDK Platform 34 + Build-Tools 34.0.0 and ZXing core
3.5.3 (`core-3.5.3.jar`):

```powershell
.\.venv\Scripts\python.exe android\build_apk.py --sdk "$env:LOCALAPPDATA\Android\Sdk" --jdk "C:\Program Files\Java\jdk-17" --zxing "C:\path\zxing-core-3.5.3.jar"
```

It writes `dist\DeepPhone.apk` and copies it to `assets\DeepPhone.apk` (+ version/SHA metadata in
`assets/DeepPhone.json`). Reuse `android\debug.keystore` (generated on first build, gitignored) so the phone can update
in place.

### Honest notes

- **Bring your own keys.** No API keys, tokens or personal data are in this repository. Gemini key enables voice/Live;
  a brain provider key enables the AI agent; local commands, dashboard, phone server, games, camera games, vault and
  Second Brain run on the PC.
- **Windows-only host** (Win32 UI Automation, DPAPI, tray, hotkeys). Android is an optional companion; iPhone is not
  supported. Some OEM phones may need one extra tap on the system installer dialog.
- **Real games:** openApp/loops and the phone agent were verified end-to-end on a test harness (GameSim); with real
  Clash of Clans / Clash Royale, buttons differ per game/account — record a macro once with the **Game tap picker**
  before saying “game khelo”. A fixed macro can drift; visual game-state AI is not built in.
- **Cloudflare Quick Tunnel** URLs are random and can be slow/blocked on some networks; use a named tunnel for a stable
  address.
- **Privacy:** `.env`, the DPAPI vault, `%LOCALAPPDATA%\Vani\` (tokens, logs, screenshots, databases, phone files,
  `owner_profile.json`) and local profile JSON are not committed. Never commit `.env` or personal data to a fork.

## What Deep can do

| Area | Examples (no AI call, under a second) |
|---|---|
| Open websites | “open YouTube and GitHub”, “open my website example.com”, “YouTube kholo” |
| Search | “search for laptops on Google”, “search YouTube for cricket highlights”, “play lofi songs on YouTube”, “find shoes on Flipkart” |
| Windows apps | “open my camera of Windows”, “open Notepad”, “open Calculator”, “open File Explorer”, “open my Downloads folder”, “open Task Manager”, “open VS Code”, “open Windows Settings”, “open Command Prompt”, “maximize Word”, “minimize this window”, “close Notepad” |
| Dictation & microphone | “write this: …” / “type this in Notepad: …” (exact words and punctuation, pasted fast into the app in front or the named app), “open Deep settings”, “test microphone” |
| Drawing & writing on screen | “make a drawing on my screen randomly”, “draw a cat on my screen”, “sketch a house at the top right”, “write Pancho is a real boss on the screen”, “screen par likho: …”, “clear the screen” — appears right over whatever app is open |
| Games WITH Deep | “play tic tac toe” / “zero kata”, “play connect four”, “play rock paper scissors”, “guess the number”, “play hangman”, “play memory match” — Deep opens her own game window, plays back (you click or just say your move), keeps score and tells you the result |
| Live partner (Skydive-style) | “point to the Save button”, “circle Download on my screen”, “show me where Search is on screen”, “write that in red”, “make it way bigger”, “get rid of that”, “reset your memory”, “stop watching my screen”; **Ctrl+Alt+T** to type to Deep from any app (even mid voice chat), **Esc twice** to stop the current work |
| Budget control | **No limit by default in `.env.example`** (`VANI_DAILY_BUDGET=0`, `VANI_HOURLY_BUDGET=0` = unlimited; usage still logged to `cost.csv`). Optional caps: “show my budget”, “increase daily budget by 2”, “set daily budget to 6”, “remove all budget”, “remove hourly budget” — or Settings → Live partner → Budget (set a field to $0 / No limit) |
| Time and date | “what time is it”, “what’s today’s date”, “aaj kya din hai” |
| Copy and paste between Chrome tabs | “copy selected text from tab 1 and paste it into tab 2”, “copy page from tab 2 to tab 3”, “copy this and paste into tab 2” |
| Tabs and pages | “reload this page”, “go back”, “new tab”, “next tab”, “previous tab”, “switch to tab 3”, “close this tab”, “scroll down”, “zoom in” |
| Games | “play this game”, “play that game”, “play 2048”, “play tic tac toe”, “play snake”, “play breakout”, “game keys left up right space w” |
| Tasks | “list tasks”, “stop task 2”, “stop everything” |
| Morning briefing & Today | “morning briefing”, “brief me”, “aaj ki briefing”, “good morning deep” — local briefing: today's reminders & routines, job follow-ups, task health, stale/errored sources (zero AI cost) |
| Camera games (auto) | Windows Camera kholo ? Deep ka Rock-Paper-Scissors Best of 5 (live hand preview, 3-2-1 countdown, Hinglish voice commentary, local OpenCV gesture detection). Ya bolo ?camera game? / ?play camera rock paper scissors? (voice ?play rock paper scissors? game bhi pehle jaisa chalta hai) |
| Camera Reader (OCR) | ?camera se padho?, ?read this page with camera? ? live camera preview par local Windows OCR boxes + recognised text; kuch upload nahi |
| Voice games | ?play trivia? / ?start quiz?, ?antakshari?, ?shayari sunao?, ?guess the animal? ? phir seedha jawab bolo (answer B, tiger, aur?); local score-keeping, zero AI |
| Coding pair-programmer | ?run tests?, ?git status?, ?check the git diff? / ?git diff review?, ?explain this error?; safe patch + auto-test (unified diff sirf tab apply hota hai jab git check pass ho, tests fail par auto-revert) |
| Local story / meme | ?make a meme: <caption>?, ?make a story from my photos? ? local PNG / HTML storybook in %LOCALAPPDATA%\\Vani\\scrapbook, no upload |
| Modes, wellness, owner lock | Auto modes: study (VS Code/Word), meeting (Zoom/Teams/Meet), work (charger), camera ? game; DND pauses notifications. ?study mode? / ?normal mode? / ?what mode am I in?; ?my screen time?, ?take a break?, ?pause wellness?; owner lock verify: ?confirm owner pin 1234?, ?confirm owner face?, ?confirm owner voice? |
| Add to Second Brain by voice | “add this GitHub repo to your brain”, “add github repo owner/repo to my brain”, “attach PDF C:\path\file.pdf to my brain”, “refresh my brain sources”, “sync my sources” |
| Smart selection actions | “fix this”, “translate this to english / hindi”, “make this polite / professional / friendly”, “shorten this”, “turn this into bullet points”, “reply to this”, “summarize this text”, “explain this selection” |
| Personal memory vault | “remember my roll number is 2024CS101”, “remember that I prefer Flipkart”, “what is my roll number”, “what do you remember”, “forget my email”, “clear all memories” |
| Watch & Act, reminders, routines | “watch this page for Result declared”, “tell me when this page shows Result declared”, “watch this page and tell me when the price drops below 50000”, “remind me in 10 minutes to take a break”, “remind me at 4:30 pm to submit the form”, “every day at 9 am open my college portal”, “list watchers”, “stop watching”, “stop routine 2” |
| Recorded workflows | “learn this as results check” → do the browser steps → “save learning”; later “run workflow results check” or “run workflow results check with 2024CS101”; “list workflows”, “cancel learning”, “delete workflow results check” |
| Study mode | “make notes from this page”, “lecture notes”, “make flashcards from this page”, “quiz me on this page”, “find the part about normalization in this video”, “explain this page simply”, “open latest notes” |

**Auto Research → phone (0.45.0 — deeper sources + smart schedules + phone background sync/preview/share):** say/type “Auto research on climate finance 2026 aur PDF bana ke phone bhejo” (one-off) or “**Auto research on climate finance 2026 roz subah 8 baje schedule karo aur PDF phone bhejo**” (daily / monthly / one-time / delta). Free public sources (Wikipedia full extracts + Google News RSS + arXiv + Crossref + DuckDuckGo fallback), credibility tiers, optional **Hinglish** synthesis through your existing $0 OpenCode Go route (report / executive brief / memo / assignment), then DOCX/PDF/XLSX + **one-pager PDF** + **Excel charts** copied into `Downloads\DeepPhone` + phone notification. **Deep Phone APK 0.34.0** auto-saves to `Download/DeepPhone` (foreground + background JobScheduler + notification), has in-app **Preview** (PDF/Word/Excel/PPTX/text) and **Share** (WhatsApp/Telegram/Email). Extra local tools: PDF merge/split/password, receipts → Excel, meeting action items, Tailscale/ZeroTier mesh detection. See the 0.45.0 notes below for details, limits and artifacts.

Anything else goes to the AI agent, which can use your signed-in Chrome, Windows apps (UI Automation), the
Deep terminal, files, and Windows controls (volume, brightness, Wi-Fi, media keys, alerts). Several tasks can run
at once (4 workers, up to 12 queued): say another command while Deep works and it starts a separate job or routes
the change to the task it is about. Each agent works in its own tab.

## New in 0.55.0 — Faster local speech (portal-v36)

Choose Natural and enable **Fast local speech** in Settings. Use Hybrid or Local listening, enable Speak replies, then save and restart. Standard mode keeps the existing Kokoro profiles. Fast mode uses lighter [Piper voices](https://huggingface.co/rhasspy/piper-voices) through ONNX Runtime. The six choices adjust pace and pitch on two English and two Hindi speakers. Timbre changes with language. First use downloads verified voice packs (~64 MB each) and the [small Vosk English model](https://alphacephei.com/vosk/models) (~41 MB). The installed voice packs work locally. Cloud transcription and AI providers still follow your listening and provider settings.

Try “Hey Deep, what time is it?”, “Hey Deep, what day is it?” or “Hey Deep, what is seventeen times nine?”. A local English recognizer works while you speak. It can start preparing audio for these read-only answers during the final pause. Continuing to speak invalidates the prediction. The shortcut cannot run tools or approve a plan. Windows output uses shared WASAPI when the same default endpoint is available.

**Dashboard → Voice** shows the most recent local question's estimated delay from the last voiced microphone block to the first speech samples, including estimated output buffering. It excludes generic acknowledgements. It is not an acoustic measurement. The one-second target depends on the hardware and load. General conversation, Hindi recognition, AI answers and tasks requiring tools can take longer. Full Gemini Live uses its own voice.

## New in 0.54.0 — Six natural voices on Windows (portal-v35)

Open **Dashboard → Settings → Natural voice**, select a profile and click **Preview** to hear it in the browser. **Use voice** applies the profile to the PC immediately. The tray's **Voice → Natural** menu switches voices too. You can also say “Hey Deep, switch to young female voice” or “Hey Deep, old uncle voice”. **Speak replies** controls regular speech. Startup greeting has its own switch.

| Delivery | Female | Male |
| --- | --- | --- |
| Young, playful | young_female | young_male |
| Middle-aged, conversational | adult_female | adult_male |
| Older, relaxed | older_female | older_male |

These are synthetic styles. The six profiles blend English and Hindi speaker embeddings with different pacing. Age is an impression, and pronunciation can vary, particularly for names and Roman Hindi. For normal PC replies use **Hybrid** or **Local** listening with **Natural** selected. Save and restart after changing listening mode. Full Gemini Live conversations keep their native voice. Gemini, Piper, Windows and text-only output remain available. Android's own speech engine is unchanged.

The first preview or use retrieves the [Kokoro ONNX v1.0 model and voices](https://github.com/thewh1teagle/kokoro-onnx/releases/tag/model-files-v1.0) (~121 MB) into %LOCALAPPDATA%\Vani\voices\kokoro-v1 and checks both SHA-256 hashes. Speech synthesis runs on the CPU via [kokoro-onnx](https://github.com/thewh1teagle/kokoro-onnx) using [Kokoro voices](https://huggingface.co/hexgrad/Kokoro-82M/blob/main/VOICES.md). No paid TTS key is needed. Listening and AI providers retain their separate settings. The local engine reports audio or model errors on screen and never silently changes to the Windows voice.

Deep prepares the greeting and short acknowledgements during startup, keeps recent speech in memory, and synthesizes the next part of a long reply while speaking. Only the fixed preview and three generic acknowledgements are cached on disk. Voice detection counts silence once. Stop interrupts playback and regular replies release the task worker before audio ends. Cold starts, new sentences, speech recognition and provider calls still take time.

## New in 0.53.0 — Long tasks and faster site commands (portal-v34)

**If the phone works and PC voice does not**, check the tray for **Show Deep**. Remote-only mode keeps phone commands working and ignores PC mic input. On the dashboard go to **Phone & sync → Show Deep UI**. Windows startup is now an optional installer task. The live test checks the shortcut without creating it.

- Say **“Hey Deep, I want to do a long task”**, use **Long task…** in the tray or type **long task: [brief]** with Ctrl+Alt+T. The dashboard Command center and paired phone can request the window on this PC.
- Speak or type your brief. Edit each step in the flowchart. A local draft appears immediately. **Refine with Deep** explicitly sends the brief to the configured zero-cost model for a text-only rewrite. **Rebuild locally** replaces manual step edits.
- Choose **Deep**, **Codex** or **Antigravity**. Press **Enter**, click **Proceed** or say **“Okay proceed now”** in the active window. Shift+Enter inserts a line. The coordinator scopes the work, two specialists work in parallel, the builder produces the result and the reviewer checks it. Select a team member for their output.
- By default the team returns text. Enable **Allow Deep PC tools at step 4** to use the existing PC agent with a verified Deep model and normal approvals. Stop from the window or press Esc twice to stop all tasks. Reopen Long task to inspect a running job. Reviewed plans never auto-restart as ordinary commands.
- Account routes use installed Windows CLIs. Sign in with ChatGPT in Codex CLI and with your Google account in Antigravity CLI. Quota and eligibility depend on the account. Plan text and step results go to your selected provider. See the [implementation and limits](docs/DEEP_LONG_TASKS.md).
- Complete named site requests such as **Open YouTube** and **YouTube kholo** now take the phone command queue immediately after recognition. Short hybrid utterances can use the warm local model when streaming transcription lags. Other sentences retain the normal pause. Android APK unchanged at 0.38.0/25.

## New in 0.52.0 — Self-improving memory: old tasks stop haunting new commands, mistakes become lessons, frequent asks get remembered (portal-v33)

**Why Deep "remembered old tasks":** three leaks, all fixed:
1. **Agent history was shared forever** (`Worker.history` → every task got the last two command/answer pairs from *previous, unrelated tasks* prepended). Now history entries are timestamped, capped at 12 pairs, and `evolve.history_messages()` gives the model an earlier pair only when it is a **follow-up** (`it / that / again / phir / pichhla / last time …`, up to 30 min) or when the pair is **very recent** (≤ 5 min). A fresh command never sees old task text (legacy entries without a timestamp are follow-up-only).
2. **Second Brain retrieved live-ingested task docs for any overlapping word** — automatic hints (`search_context`) now **exclude `kind='task'` docs** unless the query asks about the past ("last time", "pichhle", "what did I do…"); explicit `search_brain`/dashboard searches still see everything. Task docs are also **bounded**: once there are > 150, only the newest 120 are kept.
3. **Pinecone job recall fired on loose similarity** — for big jobs `harness.recall` now needs a **≥ 0.72** match, or ≥ 0.45 only when the command explicitly asks about the past. (Task summary still remembers successful jobs; failures are no longer replayed as "cached".)

**Self-improvement — `vani/evolve.py` (local-only `%LOCALAPPDATA%\Vani\evolve.json`):**
- **Lessons from mistakes (never repeat):** every finished job now records failures — failed steps (`agent._failed`), error answers, failed statuses. A lesson stores the task, site, failed steps and tools, deduped by signature (same mistake twice → `seen++`, no duplicate). Before a task, `learned_hint()` recalls only *similar* lessons (token similarity ≥ 0.45, same-site bonus) as `[lessons from earlier mistakes — do not repeat these]`. When a later similar job succeeds after a lesson was recalled, `helped++` is credited. Lessons expire after 90 days unused with ≤ 1 hit.
- **Frequently asked things:** every command is normalized and counted. At **3+ asks with 2+ good runs** a question keeps its **last verified answer**, an action keeps the **tool steps that worked**, and both are injected as a short `[frequent request — asked N times…]` hint; failed/stopped runs count in `count` but never as `wins` or overwrite the verified answer.
- **Backfill once from existing history:** `evolve.startup()` (called from `start_services`) seeds frequent counts + failure lessons from the `tasks` table in `deep.db` (235+ past tasks already there) and prunes stale entries — so Deep starts improving immediately.
- **Memory hygiene & control:** `forget_tasks()` removes task docs from Second Brain + job cache; dashboard **🧬 Memory & self-learning** card (`#evolveCard`, Today tab) shows `lessons · frequent · task docs` and buttons **Frequently asked**, **Mistakes / lessons**, **Forget old task memory**, **Clear lessons**, **Clean old entries**; API `GET/POST /api/portal/evolve` (`report|frequent|lessons|forget_tasks|forget_lessons|forget_frequent|forget_all|clean`, token-protected), snapshot included in `/api/portal`. Quick voice/typed commands: **"frequently asked"**, **"what mistakes did you learn"**, **"self improvement report"**, **"forget old task memory"** / **"purane tasks bhool jao"**, **"clear lessons"**, **"clean old entries"**.
- **Harness/agent wiring:** `act_with`/quick path pass `failed` + `tools` to `remember` → `evolve.record_job` for every job; `Agent.run` hint adds `learned_hint`; history append stores `ts` and trims to 24 entries. New `tests/test_deep_054.py` (7 tests). **APK unchanged 0.38.0/25.** **Verified (28 Dec 2026):** offline pytest **914 passed in 295.36 s (0:04:55)** (907 + 7 new in `tests/test_deep_054.py`; same pre-existing `PytestUnhandledThreadExceptionWarning` from `test_deep_advanced.py` Mock text). UI smoke **PASS** · live portal E2E **102/102** (new check: Today tab Memory & self-learning card renders, samples data-evolve, clicks Frequently asked + Mistakes/lessons and reads live messages + forget buttons present). Live app **0.52.0 / portal-v33**, features 50/54, supervisor pid 1000, portal ready 39.8 s; boot log `[evolve] memory ready: lessons=14 frequent=77 · frequent 8 top · task docs 173 (backfilled 238 past tasks)` (backfill from `deep.db`: top frequent “what time is it” 126×/126 done, “morning briefing” 22×/0, “open youtube” 7×/7, “my screen time” 7×/7; 14 lessons from past failures). `GET /api/portal/evolve` → 200 (lessons 14, frequent 77, task_docs 173); `POST /api/portal/evolve` frequent/lessons/clean → 200 with messages; live portal quick commands **“self improvement report”** and **“frequently asked”** answered in 0.02 s each (report: 77 frequent, 14 lessons, 120 task docs after retention kicked in — old task docs auto-pruned from 173 to 120 once the count crossed 150 during E2E). Phone ping unchanged **0.38.0/25**. **Honest limits:** lessons/frequent matching is heuristic (token similarity, no embeddings) and guides the agent rather than hard-blocking; frequent answers can go stale (“reuse if still true, otherwise correct”); backfill is a one-time read of local `deep.db`; `forget old task memory` removes Second Brain task docs + job cache only (vault facts, notes/PDFs, lessons stay unless cleared); all learning is local-only, no cloud calls or cost.
- **Honest limits:** lessons/frequent hints are heuristic (token similarity, no embeddings) and are guidance for the agent — the AI still makes the final decision; verified answers of frequent questions are reused as hints (the agent re-checks them) and can be stale unless corrected; backfill reads the local `deep.db` once; forgetting old task memory does not delete the personal vault or your documents; nothing here calls a cloud model for learning.

## New in 0.51.0 — Lean memory: Deep no longer pushes the laptop into paging/compression (portal-v32)

**What caused the whole-system hang/jitter (measured on the 16 GB ASUS laptop):** Deep's background process was committing **2,464 MB of private memory even while idle** — the largest single commit charge on the machine (more than Chrome, Node or OpenCode) — on a system with 15.0/15.6 GB RAM used and 0.5 GB free. Windows answered with `MemCompression` at 112% of a core, Defender scanning, `audiodg` spinning and paging stalls: everything jittered. The 2.4 GB was structural, not a leak:

- **Two Whisper models in RAM (`tiny` wake + `base` commands):** ctranslate2 on CPU reserves ~0.7–1.1 GB of private commit per loaded model (isolated measurement: `tiny` +~0.8 GB, `base` +~1.1 GB, independent of compute type/thread count). Deep loaded both → ~1.9 GB.
- **numpy's bundled OpenBLAS** reserved **371 MB** of private memory on import for its 12-thread buffers (17 MB with one thread).
- The rest (PySide6, Playwright, OpenCV, Pillow, pypdfium…) ≈ 140–200 MB.

**Fixes:**
- **Single Whisper model policy (`app.py` `_voice_model_plan`)** — one model, never two:
  - cloud listening (`gemini` / `hybrid` / live conversation): the small wake model (`tiny`) is shared as the local fallback transcriber; the bigger `VANI_WHISPER_MODEL` (base) is **not loaded at all** (saves ~1 GB) → boot log `voice models: single 'tiny' …`;
  - fully local listening: the speech model (`base`) also does the wake check; no separate wake model is loaded (saves ~0.7 GB);
  - escape hatch `VANI_DUAL_MODEL=true` restores the old two-model behaviour if a machine has RAM to spare.
- **`OPENBLAS_NUM_THREADS=1` before numpy is imported** (`vani/__init__.py`) — numpy import drops from **371 MB → 17 MB** private (Deep does only light linear algebra; speech uses ctranslate2, not BLAS).
- **Memory guard (`_memory_guard` + `_memory_pressure_snapshot`)** — every 45 s checks free RAM; when the machine is starving (< 900 MB available) it logs count-only telemetry (`[memory] low RAM: … MB free … Deep private … MB`) and, when Deep is idle, trims its own working set (`EmptyWorkingSet`) so other apps keep their pages. No content is ever logged. If free RAM drops below 450 MB while idle it goes further: **unloads the local speech model (~0.8 GB) and pauses the local wake word** while cloud transcription + the **Ctrl+Alt+Space** listen hotkey keep working, then reloads automatically when RAM recovers above 1150 MB (`ears.unload()` / `is_loaded()`, listener `paused` mode, log lines `[memory] critical RAM …` / `[memory] RAM recovered …`).
- **Expected/measured footprint:** hybrid process (`tiny` shared) measured live at **~1.13 GB private** instead of 2.46 GB; fully local (`base` single) isolated at 1.18 GB for the model stack instead of ~2.7 GB. New `tests/test_deep_053.py` (5 tests: OpenBLAS subprocess measurement, `_voice_model_plan` matrix incl. dual, wiring + memory snapshot, `Ears.unload` + paused hybrid listener, docs/version). **APK unchanged 0.38.0/25.** **Verified (27 Dec 2026):** offline pytest **907 passed in 286.83 s (0:04:46)** (`tests/test_deep_053.py` 5 new tests; one pre-existing `PytestUnhandledThreadExceptionWarning` from `tests/test_deep_advanced.py::test_ownerlock_pin_face_voice_gate_and_portal` (a Mock text reaching `vocab.fix_names`) — all tests passed). UI smoke **PASS** · live portal E2E **101/101**. Live app **0.51.0 / portal-v32**, features 50/54, supervisor pid 712, portal ready 17.9 s, boot **7.21 s**; boot log `voice models: single 'tiny' on cpu (wake word asleep + local fallback; awake commands use cloud transcription) — 'base' not loaded (saves ~1 GB RAM)` and `listening: hybrid — local wake word (tiny on cpu) asleep + Gemini Live transcription (gemini-transcribe-live-1) awake`. **Memory measured live:** Deep child private **2,464 MB → ~1,127–1,137 MB (−1.33 GB, −54%)**; guard logs `[memory] low RAM: 506 MB free of 15967 MB · Deep private 1127 MB, RSS 89 MB` and trims RSS while idle; system available RAM rose from 0.27–0.55 GB to ~0.64–1.02 GB in samples (the laptop still runs OpenCode ~1.0 GB, Chrome, ChatGPT/Codex, Node, Edge). Isolated: numpy import 371 MB → **17 MB** private with `OPENBLAS_NUM_THREADS=1`; single `tiny` process 892 MB private; single `base` 1,179 MB; ctranslate2 Whisper constructor alone reserves ~716 MB for `tiny` regardless of compute type/threads. Critical-RAM unload/reload + paused listener are covered by tests (not triggered live: free RAM stayed above 450 MB).
- **Honest limits:** ctranslate2's per-model CPU reservation (~0.7–1.1 GB) is a library behaviour we can only avoid by loading one model; the guard logs/trims but does not kill user tasks; other apps on the machine (Chrome, OpenCode, Node, Defender) keep their own memory; a fully local `base` model still commits ~1.2 GB.

## New in 0.50.0 — Fast Voice: laptop voice as quick as phone commands + style words never spoken (portal-v31)

**Why laptop voice felt slow while phone commands were instant:** laptop voice ran Whisper on the CPU twice (tiny wake check + base command pass), paid a cloud "is this meant for Deep?" classifier call on every awake sentence, and Gemini TTS read the raw `VANI_VOICE_STYLE` words aloud before every reply — measured on this PC: the same line was **12.64 s** of audio with the old prompt vs **2.16 s** of actual speech. Phone commands skip all of that (text → agent).

- **TTS style prompt fixed (`gemini.py` `tts_prompt`)** — a bare descriptor list ("soft, warm, playful and flirty Indian English accent, …") was sent as `"<style>: <text>"` and the TTS model literally spoke the style words before every line (replies **and** cached acks like "On it."). `tts_prompt()` now always builds **one imperative instruction ending with a colon**: `Speak in a soft, warm, playful and flirty Indian English accent, sweet and gentle, never robotic or abrupt: <text>` (or uses an existing "Speak …", "with …", "in …" style unchanged). Verified with the live Gemini TTS API + local Whisper transcription: old prompt 12.64 s audio (style read aloud), fixed prompt 3.25 s audio, transcript = only the actual line (no style words). Same fix covers phone TTS (`phone.tts_wav` uses `GeminiVoice`).
- **TTS rate-limit cooldown (`gemini.py`)** — every reply used to pay a failed request to the rate-limited primary TTS model before falling back to Lite (`gemini-3.8-flash-tts is rate-limited; using …lite-tts` on every single reply). A 429 now marks that model down for 5 minutes: replies go straight to Lite (one request), the primary is retried after the cooldown and unmarked on success.
- **Windows-voice fallback (`voice.py` `Mouth`)** — if Gemini TTS still fails (quota/network), the reply is spoken with the built-in Windows SAPI voice instead of being silent (`VANI_TTS_FALLBACK=off` disables). The failure is still reported via `on_error`.
- **Hybrid listening (`listener.py`, `app.py`)** — new fast mode (`VANI_LISTEN=gemini` + `VANI_TALK=false`, labelled **"Gemini fast (hybrid)"** in Settings): asleep = local wake word only (`tiny`, nothing leaves the PC); awake = the sentence streams to Gemini Live transcription while you talk (`mode="live"`), so the command text is ready ~0.5 s after you stop instead of a 2–4 s CPU Whisper pass. Local Whisper stays the fallback when the cloud call fails; `CloudEars` now uses the Gemini `translate_model` (it previously passed the agent model name).
- **Wake grace — no classifier round-trip after waking (`app.py`)** — saying "Deep" (or pressing the listen hotkey) arms `_expect_until`; the next sentence is treated as Deep's command without the cloud "for deep?" check (~1–2.5 s saved), and every handled command re-arms a short follow-up grace (`followup`, ≥5 s). Room talk after the grace still goes through the classifier as before.
- **Three listening modes everywhere** — Settings (dashboard + Qt dialog) now offers `gemini` (live voice conversation), `hybrid` (local wake + streaming Gemini transcription, agent replies) and `local` (Whisper on this PC only); `.env.example` defaults to the hybrid combination and explains all three. **APK unchanged** (0.38.0/25).
- **Tests:** new `tests/test_deep_052.py` — `tts_prompt` wrapping rules (raw list/verb/with/in/labels/empty), `GeminiVoice.synth` 429→Lite→cooldown skip→primary retry with prompt assertions, Mouth Windows fallback, hybrid listener (asleep local wake only vs awake streaming cloud text, no local Whisper on awake speech), `_on_local_wake`/grace/`request_listen`, three-mode settings snapshot + wiring + docs/version. **Verified (27 Dec 2026):** offline pytest **902 passed in 192.39 s (0:03:12)** clean run (7 new tests in `tests/test_deep_052.py`; `tests/live_ui_smoke.py` updated for the 3 listen options). UI smoke **PASS** · live portal E2E **101/101**. Live app **0.50.0 / portal-v31**, features 50/54, supervisor **pid 14980**, portal ready 31.7 s; boot log `listening: hybrid — local wake word (tiny on cpu) asleep + Gemini Live transcription (gemini-transcribe-live-1) awake`; phone ping unchanged **0.38.0/25**. Live cloud-transcription probe with a synthetic 16 kHz WAV (“Deep, open YouTube”): streaming `_LiveSession` returned `'Deep, open YouTube.'` in 2.03 s (no error); `CloudEars` fallback via `translate_model` returned `'Deep Open YouTube.'`. Live TTS measurements before the free TTS quota returned 429 (probes + live replies exhausted it): old style prompt **12.64 s** audio (style read aloud) vs fixed prompt **3.25 s** audio with the Whisper transcript showing only the spoken line. While the quota is 429, the new Windows-voice fallback speaks replies (boot greeting: `[voice] Gemini voice unavailable — using the Windows local voice for this reply`); Gemini voice returns when the quota resets. **Honest limits:** the hybrid wake→command flow was verified by offline listener tests + the live streaming-transcription probe, not by speaking into the microphone from automation; streaming transcription needs network + Gemini key (local Whisper fallback otherwise); the mic watchdog still reopens the stream after ~3 s stalls; free-tier TTS is rate-limited (cooldown now avoids the wasted primary call, plus SAPI fallback).

## New in 0.49.0 (realme GT 7 on-device verification fixes; APK 0.38.0/25; portal-v30)

First real-device (realme GT 7, RMX5061, Android 17) run of Deep Phone 0.37.0 found 3 issues that unit tests / dex checks could not see — all fixed here:

- **Offline Mode JS↔Java bridge arity bug (`OfflineHtml.java`)** — the page called every `OfflineApp` bridge method with one argument (`arg==null?'':String(arg)`), but Android WebView matches `@JavascriptInterface` methods by arity, so the zero-argument Java methods (`listFiles`, `listNotes`, `listReminders`, `pcMode`, `listen`) threw `NoSuchMethod` on device: the **Saved Files list and Notes list always looked empty**, **PC Mode** button did nothing and the **🎤 voice** button was dead. Fix: `bridge()` now calls `window.OfflineApp[name]()` with **no argument** when none is given and only passes `String(arg)` for 1-arg methods (`run`, `speak`, `preview`, `share`, `delNote`, `delRem`). Now files (including offline PDFs), notes and reminders render, PC Mode returns to the PC page, and offline voice opens the recognizer.
- **Dynamic Island asymmetric wings + bigger tap zone (`AgentOverlay.java`)** — on the realme GT 7 the system status-bar icons (Bluetooth, charging bolt, network speed) draw **above** overlay windows and landed right on the island's right-wing status dot, and the top ~119px status-bar touch zone swallowed taps on most of the pill. Now the island uses iPhone-like **asymmetric** wings — wide left wing (`46dp`, brand glyph) + compact right wing (`16dp`, status dot) when a real cutout exists — so the pill's right edge stops before the status-bar icons (realme: `x=437..722` vs icons from ~735px); the camera lens cue is drawn at the real cutout centre (`cutCx`), the right-wing halo/dot scale to the compact wing, and the pill is taller (`cutH + 18dp` → 182px on realme vs 154px) so the lower band below the status-bar touch zone is a larger tap/drag target. No-cutout devices (emulator/tablet) keep the symmetric synthetic pill.
- **Phone-native AI Brain card initial snapshot (`vani/phone.py`)** — `phBrainRender()` read `j.brain`, but `GET /api/brain` returns the flat snapshot (`{ok, settings, strong_available, ...}`) while POST replies wrap it under `brain`; the card first showed “Strong: key nahi · Free: none” until an action ran. Fix: `const b=(j&&(j.brain||j))||{}` — card now loads “Strong: deepseek-v4.1-flash · Free: sensenova, nvidia, groq, openrouter, gemini · Offline: qwen3:4b · Multi-agent ON” on open.
- **APK 0.38.0 / 25** (517,419 bytes, SHA-256 `f38c28228e0fd1e1ec467890ebf053e11592656a53fad19910699096e5fcc865`; dex 693,160 bytes contains `islandLeftW`, `islandRightW`, `arg===undefined`, `OfflineAgent`, `OfflinePdf`); **portal-v30**. New `tests/test_deep_051.py` (bridge arity + call-site checks, phone brain flat/nested render, island asymmetric geometry with a realme-like display calculation, APK meta/dex/version/docs). **Verified (25 Dec 2026):** offline pytest **895 passed in 182.71 s (0:03:02)** clean run (an earlier detached run was killed when the host slept — `0x80010108` access violation — foreground rerun passed); UI smoke **PASS** · live portal E2E **101/101**. Live app **0.49.0 / portal-v30**, features 50/54, supervisor **pid 2512**, portal ready 62.2 s; phone `/api/ping` → APK **0.38.0/25**, 517,419 bytes, sha prefix `f38c28228e0fd1e1`.
- **Verified on the realme GT 7 during the 0.48→0.49 cycle (before the fixes above, APK 0.37.0/24 installed via `adb install -r`):** paired over `adb reverse` + pairing link → page “online”; floating bubble → dragged to top-center → docked as Dynamic Island around the real punch-hole camera (screenshots); **offline multi-step** `open YouTube then note: video dekha` → YouTube opened, note saved, result `✓ Verified ✓ 2/2 steps: ✓ open YouTube → ✓ note: video dekha`; **offline PDF** `report: …` → `Deep-Offline-Report-20261225-182009.pdf` (774 bytes) written to `Download/DeepPhone`, pulled and parsed with pypdf (1 page, valid `%PDF-1.4`/`%%EOF`, text extracted; non-ASCII → `?`); **offline search** `search: video` → 4 matching notes listed; **Phone Brain card** on the phone: Test offline → clean `ConnectionError` (no Ollama) and **▶ Run team** ran a real team task on the phone UI → `Team complete · verified ✓`, answer + `2 subtask(s) · strong calls: 0 · verifier: verified ✓` + plan (PC multi-agent via `/api/brain`). Findings fixed in 0.49.0 were found by the same run (empty NOTES/FILES lists, dead PC Mode button, initial brain line, status-icon collision, tap zone). **Verified on the realme GT 7 with APK 0.38.0/25** (`adb install -r` → versionCode=25, versionName=0.38.0): Offline Mode fresh page now lists **Saved Files** (incl. `Deep-Offline-Report-20261225-182009.pdf · 774 bytes`) with Preview/Share and **Notes** (6 notes) with Delete; **Preview** opened `FilePreviewActivity` rendering the 1-page PDF (“Deep Offline Report …”, Share / Open with / Close); **Share** opened the Android share sheet with the 774 B PDF; **PC Mode** returned to the PC page (“online”); with `adb reverse tcp:47830` removed + app restarted, the paired page failed to load and **Offline Mode opened automatically** (auto offline fallback works on device); **offline 🎤 mic** opened the Google speech recognizer (`English (India)`), BACK → “Voice: Kuch suna nahi / offline speech pack install karo.”; **Phone Brain card** initial line on opening More = “Strong: deepseek-v4.1-flash · Free: sensenova, nvidia, groq, openrouter, gemini · Offline: qwen3:4b · Multi-agent ON”; **island** pill now asymmetric (visual span x≈437–722, right edge ends before the Bluetooth/charging/speed icons at ~735px+), “D” left + lens ring around the real camera + visible blue status dot in the compact right wing; tapping the lower part (y=160, outside the status-bar touch zone) opened AgentVoiceActivity “Deep sun raha hai… Bolo…” sheet, Cancel returned cleanly.
- **Honest limits:** still **no on-device neural SLM / offline OCR / offline DOCX-XLSX** (offline “agent” is the deterministic rule/template planner + verified tools; offline PDF is a basic Helvetica/ASCII PDF). Auto offline fallback still triggers only on paired page-load error (not on slow/hung server). Island geometry is tuned for the realme GT 7 status-bar layout (left wing 46dp / right wing 16dp); devices whose status-bar icons start even further left could still overlap the pill — there is no Android API to read status-bar icon extents. Offline voice depends on the phone's offline speech pack; TTS hi-IN falls back to en-IN.

## New in 0.48.0 (Deep Phone Edge Offline Agent + Phone-native AI Brain UI + auto offline fallback; APK 0.37.0/24; portal-v29)

- **Offline Agent (multi-step, verified — APK `OfflineAgent.java`):** offline home commands can chain steps with `then` / `phir` / `uske baad` / `after that` / `next` / `;` — e.g. `open YouTube then note: video dekha`, `torch on; note: light on`, `report: aaj ka summary then note: pdf banaya`. Each step runs through the verified offline tool layer; the agent reports `Verified ✓ N/N steps` or exactly which step failed and how many before it passed; remaining steps are skipped on failure. Uses offline UI bridge `run` → `OfflineAgent.run`.
- **Offline document creation (`OfflinePdf.java`):** `report: <text>` / `pdf banao: <text>` generates a real PDF 1.4 locally (no library/network; Helvetica, wrapped lines, multi-page, valid xref/trailer) saved to `Download/DeepPhone/Deep-Offline-Report-<stamp>.pdf` via MediaStore (API 29+), indexed in DeepFileSync so it appears in Offline Files → **Preview / Share**. Old Android (API<29) fallback writes to app external Downloads (not indexed for preview).
- **Offline search (`search: <q>` / `dhundo` / `khojo` / `find`):** searches local notes, reminders and saved file names and lists up to 5 matches per type — completely offline. Offline home now has chips for multi-step (`open YouTube then note: video dekha`), offline PDF (`report: `) and `search: `.
- **Auto offline fallback (`MainActivity.java`):** if paired and the paired PC page fails to load (`onReceivedError` main frame) and pref `auto_offline` is true (default), Deep Phone automatically opens **Offline Mode** instead of the old dead-end error page; the error page also has an **Offline Mode** button.
- **Phone-native AI Brain settings + team task (PC connected):** More tab new **AI Brain (PC multi-agent)** card (`#phBrMode`, `#phBrModel`, `#phBrCap`, `#phBrMulti`, `#phBrVerify`, `#phBrUrl`, `#phBrOffModel`, Save / Test offline / goal + **▶ Run team**) → phone page JS calls new token-protected phone-server endpoints `GET /api/brain` (snapshot, no keys) and `POST /api/brain` (`save|test_offline|run|status`), which call `vani/brain.py` on the PC. Shows strong/free/offline availability, final team answer, subtask count, strong calls and verifier status. Keys never leave PC env / never echo.
- **APK:** **0.37.0 / 24**, 517,419 bytes, SHA-256 `c7b085d0dd8792a2b48a31b4db142a30aec3501d7f477ca43900da2a558cf7c7`; dex contains OfflineAgent/OfflinePdf; compiled/signed with same debug key. **Tests:** new `tests/test_deep_050.py` (phone `/api/brain` auth/save/test/run + APK 0.37.0 source/dex markers + version/docs). **Verification (25 Dec 2026):** full offline suite **891 passed in 184.73 s (0:03:04)** clean run (an earlier run was 890 passed + 1 timing-flaky `test_deep_watchers` background-reminder test under host load/suspend; `tests/test_deep_watchers.py` passed standalone 49/49 in 4.57 s and in the clean run). UI smoke **PASS** · live portal E2E **101/101** (second attempt; first browser wait timed out under load). Live app **0.48.0 / portal-v29**, features 50/54, supervisor **pid 36272**, portal ready 21.5 s, phone `/api/ping` → APK **0.37.0/24**, 517,419 bytes, sha prefix `c7b085d0dd8792a2`. **Phone Brain live:** `GET /api/brain` with phone token → 200, mode auto, strong available, free `[sensenova,nvidia,groq,openrouter,gemini]`, no keys in response; `POST {action:'status'}` → 200; `test_offline` → clean ConnectionError (no Ollama installed). **Live real team-task via `/api/portal/team-task`** (complex UPI-fraud compare/plan goal): **ok True in 64.8 s**, `complex: true`, 2 subtasks, critic `checked: true, verified: true`, no issues; routes actually used were all **free** providers (`sensenova-6.9-flash` supervisor/writer/critic, `gpt-oss-120b` + `sensenova-6.9-flash` workers), `strong_calls: 0` — so the live run exercised the real multi-agent + verifier + free-key network path, while the DeepSeek V4.1 strong path fell back/was not the chosen route live (strong tier remains unit-tested + snapshot-available). APK 0.37.0 Offline Agent/PDF/search/auto-fallback/phone Brain card are compiled, signed, dex/source-tested; interactive emulator/realme run not repeated this cycle.
- **Honest limits:** **Still no on-device neural SLM** (Qwen/Gemma via LiteRT/llama.cpp weights/runtime not bundled) — 0.48 offline “agent” is a deterministic rule/template planner + verified tools, not an LLM. Offline PDF uses built-in Helvetica → Latin/ASCII text only (Devanagari/emoji become `?`); no offline DOCX/XLSX, no offline OCR or document RAG yet. Auto fallback triggers when the paired PC page fails to load (not on slow responses); unpaired phones still go to pairing. Phone Brain UI works only while PC & phone server are reachable. APK 0.37.0 compiled/dex-tested; interactive emulator/realme verification still pending.

## New in 0.47.0 (Multi-agent Brain Router + Deep Phone Dual Mode: PC Connected + Standalone Offline; APK 0.36.0/23; portal-v28)

- **Multi-agent Brain Router (`vani/brain.py`, Today → 🧠 Multi-agent Brain Router card):**
  - **3 tiers:** complex tasks → **DeepSeek V4.1** (`deepseek-v4.1-flash` OpenCode Go supervisor/planner, budget-capped `strong_max_calls` per task); normal tasks & worker subtasks → **free brain keys** (other configured providers in `providers.provider_chain` fallback order, e.g. Groq/Cerebras/Gemini/OpenRouter free); offline/local → **Ollama-compatible** model (`http://127.0.0.1:11434/v1`, `qwen3:4b`) as last resort.
  - **Team:** Supervisor (JSON plan: subtasks + checks) → parallel Workers (free/offline unless a subtask is complex and strong budget remains) → Writer synthesis → **Critic/Verifier** (free/offline check against worker evidence; on rejection one rewrite with the issues list). No keys ever returned/logged — snapshots only show provider ids/booleans.
  - **Settings (persisted `%LOCALAPPDATA%\Vani\brain_settings.json` + env defaults):** `VANI_AI_ROUTER=auto|strong|free|offline`, `VANI_COMPLEX_MODEL`, `VANI_STRONG_MAX_CALLS`, `VANI_MULTI_AGENT`, `VANI_MAX_SUBAGENTS`, `VANI_BRAIN_VERIFIER`, `VANI_OLLAMA_URL`, `VANI_OLLAMA_MODEL`; card has mode/model/caps/multi-agent/verifier/offline URL+model, **Save**, **Test offline model** (`GET /models`), **▶ Run verified team task** (shows plan, subtasks, strong-call count, verifier result). API: `POST /api/portal/ai-brain` (`save|status|test_offline`), `POST /api/portal/team-task`.
  - **Quick/voice commands:** `brain status` · `offline mode on/off` · `sirf free keys se chalao` · `complex tasks deepseek se karo` · `multi agent on/off karo`.
- **Deep Phone Dual Mode — PC Connected + Standalone Offline (APK 0.36.0 / 23, 517,419 bytes, SHA-256 `a360025ddd2592c1c8498acb5499e50b6306db5758ed4e34e24e3fe6d4929b25`):**
  - **Mode switch:** More → **Offline Mode (Standalone)** → `DeepApp.openOfflineMode()` stores `offline_mode` in native prefs and opens `OfflineActivity`; next launches open straight into Offline Mode (no PC/network needed). Offline home → **PC Mode** clears the flag and returns to MainActivity/paired PC.
  - **Offline home (`OfflineActivity` + `OfflineHtml`, local WebView page, no server):** header STANDALONE, quick-command input + chips, **Run**, voice button (RecognizerIntent with `EXTRA_PREFER_OFFLINE`), Speak last result (Android `TextToSpeech`, hi-IN → en-IN fallback), saved files list with **Preview** (`FilePreviewActivity`) / **Share** (share sheet), local **Notes** add/list/delete, local **Reminders** add/list/Done.
  - **Offline tools (`OfflineTools` + `OfflineStore` + `OfflineAlarmReceiver`):** open apps by package/label (`open YouTube`, installed-app label scan), settings panels (wifi/bluetooth/airplane/hotspot/battery/display/sound/location/settings), **torch on/off** (`CameraManager.setTorchMode`), **note: … / yaad rakho …**, **N min baad yaad dilana …** → AlarmManager reminder (exact with fallback inexact) + notification (`deep_offline_reminders`), **alarm 7 am**, **timer 5 minutes**, **call/dial number** (dialer opens — call user presses), camera, time/date/battery. No PC, no internet for these.
  - **Limits of this phase (honest):** Offline Mode abhi quick actions/notes/reminders/files/voice-TTS ke liye hai — offline document creation, offline multi-agent SLM (Qwen/Gemma via LiteRT/llama.cpp) aur offline OCR next APK phase (0.48) hai. `OfflineActivity`/`OfflineTools` compiled + dex-marked + manifest/JS source tested; interactive emulator check pending.
- **Tests:** new `tests/test_deep_049.py` (8 tests: settings validation/snapshot-no-keys; routing matrix auto/strong/free/offline/budget/role override/no-opencode; complete fallback strong→free→offline + offline ping HTTP; run_team supervisor→workers→critic rewrite + verified path + single-agent + verifier off + all-fail; quick commands; live portal snapshot/API save/test/team-task/UI/HTML/SW markers; APK 0.36.0/23 size/sha/dex/source markers; version/env/docs). **Verification (25 Dec 2026):** full offline suite **888 passed in 331.60 s (0:05:31)** clean run (earlier run had 2 failures because the new quick kind `brain` collided with the existing Second Brain kind — renamed to `ai_brain`; both failing tests then passed). UI smoke **PASS** · live portal E2E **101/101** (real browser; new check for Today-tab Brain Router card; E2E now cleans leftover `E2E ` schedules/missions + active draft and uses a DOM click for `#dfCancel` because rapid re-renders missed the button; timeouts relaxed for the loaded host). Live app **0.47.0 / portal-v28**, features 50/54, scheduler on, 0 fatal; **final supervisor pid 31164**, boot ready **8.69 s**, phone `/api/ping` → APK **0.36.0/23**, 517,419 bytes, sha prefix `a360025ddd2592c1`. Brain snapshot live: mode `auto`, complex model `deepseek-v4.1-flash`, strong available=True, free providers detected `['sensenova','nvidia','groq','openrouter','gemini']` (ids only — no keys exposed), offline `http://127.0.0.1:11434/v1` / `qwen3:4b`; `POST /api/portal/ai-brain {action:'status'}` → 200; `test_offline` → clean `ConnectionError` (no Ollama running on this PC). **Not live-tested:** a real `team-task` network run with DeepSeek/free keys (unit-tested with deterministic fake brains; no paid/real calls made from the test suite). Offline Mode APK 0.36.0 is compiled/signed/dex-tested; interactive emulator run was not repeated this cycle.
- **Honest limits:** Brain Router live calls depend on your configured keys/Ollama; tests mock all network. "Zero hallucination" isn't guaranteed — Critic + evidence-only prompts + numeric fact-check lane reduce risk; Critic itself may be a small/free model. Offline Mode in 0.47 is rule/intent based (no LLM on phone yet); DeepSeek V4.1 multi-agent needs PC + internet/OpenCode key. Phone Offline Mode is manual switch (More → Switch to Offline Mode); auto-fallback when PC unreachable not added yet. Models/runtimes (Ollama, Piper, Whisper, llama.cpp) are not bundled or auto-downloaded.

## New in 0.46.0 (Six-Phase Power Release: Phone reliability + realme/iPhone-style cutout Dynamic Island, voice (Piper TTS/PTT/onboarding), Brain v3 (OpenAlex/PubMed/fact-check/Task Scheduler/receipts/reminders), Fortress (app lock/devices/lockout/encryption/mesh guide), Agent extras (Arena manual copilot/docops/patch loop), local stats; APK 0.35.0/22; portal-v27)

- **User request:** “1. Banada 6 ke 6 phases wise development karde inki. 2. Mobile mai jaise cams notch ke agal bagal Mai hai na waise rahe iphone notch jaise device mera realme gt 7” — all six tiers from the roadmap, phase-wise, plus a Dynamic Island that hugs the real camera cutout on the realme GT 7 (like its own Smart Loop capsule) instead of a fake top-center pill covering content below.
- **Phase 1 — Phone reliability (`android/...`, `vani/phone.py`):**
  - **24×7 Sync (optional foreground service):** new `DeepSyncService` (dataSync FGS, `deep_sync` low-importance persistent notification, pulls new files every ~40 s while the **24×7 Sync** toggle in Files is ON, stops on toggle OFF / Stop action / logout; default OFF — JobScheduler 15 min + app-open sync remain the battery-friendly defaults). `DeepSyncService` + `FOREGROUND_SERVICE_DATA_SYNC` declared; JS bridge `setFgSync(bool)`.
  - **No more `Name (1).docx`:** `DeepFileSync.saveMediaStore` inserts under a unique temp DISPLAY_NAME, writes, clears pending, deletes old same-name rows, then renames to the real name (`media rename … changed=1`) — MediaStore no longer auto-renames the replacement copy. (Remaining risk: if the final rename update is rejected by an OEM MediaProvider the temp name stays; logged.)
  - **Notification actions:** background notification now has **“Preview latest”** (opens `FilePreviewActivity` directly for the newest saved file) and **“Files tab”** actions; content tap still opens Files tab. **Sync health diagnostics** (`#pfDiag`, `DeepApp.syncDiagnostics()`): JobScheduler registered?, 24×7 service running?, notification permission allowed?, saved count, last sync/message, device id/name — so “notification kyun nahi aaya” is answerable in-app; **Allow notifications** button appears on the Files panel when blocked.
  - **Realme GT 7 / iPhone-style Dynamic Island around the real camera cutout (`AgentOverlay.java`):** reads `DisplayCutout` via `WindowMetrics.getWindowInsets().getDisplayCutout()` (API 30+) and places a black capsule wrapping the punch-hole/notch with one wing on each side (left brand/confirm glyph, right pulsing status dot, subtle lens ring around the camera window), using `LAYOUT_IN_DISPLAY_CUTOUT_MODE_ALWAYS` + `FLAG_LAYOUT_NO_LIMITS`. The island is positioned at the cutout's bounds (not stuck at x=center/y=0), follows side/notch cutouts too, and falls back to a compact top-center synthetic island on devices with no cutout. Dragging out of the island restores the 56 dp free bubble under the finger; dropping near top-center snaps back around the cutout. (Realme GT 7 hardware not available here — see honest limits.)
- **Phase 2 — Voice (`vani/piper_tts.py`, `vani/ptt.py`, `vani/voice_onboard.py`, `vani/voice.py`, `vani/app.py`):**
  - **Optional local neural TTS with Piper:** `voice.Mouth` understands engine `piper` / env `VANI_TTS=piper`: synthesizes a WAV locally (`piper.exe --model … --output_file …`, text on stdin), plays it with `sounddevice`, supports barge-in stop, deletes the temp WAV. Discovery: `%LOCALAPPDATA%\Vani\tts\piper\piper.exe` + `*.onnx` (prefers `hi_IN`/Hinglish then en), or `VANI_PIPER_BIN` / `VANI_PIPER_VOICE`; missing pieces give a clear setup hint and Window SAPI fallback (or stay silent with explicit `engine=piper`). Nothing is bundled or auto-downloaded. `piper tts status` prints readiness.
  - **Push-to-talk held hotkey:** `VANI_PTT_HOTKEY=ctrl+shift+space` (off unless set). `PttRecorder` records mono 16 kHz blocks while the combo is held; release → transcribes via the existing `worker.ears.transcribe_command` (Gemini Live when available, else local Whisper) → `worker.type_command(text)`. Hooks are removed on shutdown. Barge-in (speak while Deep is talking) already existed and stays.
  - **Voice onboarding:** `apni aawaz sikhao` → `voice_onboard.enroll_guided()` collects 2 samples (~3.5 s each, spoken prompts) and calls `voiceprint.enroll([...])`; explicit errors when a sample has no speech.
- **Phase 3 — Brain (research/schedules/extras):**
  - **More sources:** `research.search_openalex` (OpenAlex works API, abstracts rebuilt from the inverted index, venue as source, high tier) and `research.search_pubmed` (E-utilities esearch+esummary, journal source, high tier); `gather_web` now runs Wikipedia deep + News + arXiv + Crossref + OpenAlex + PubMed + DDG fallback (curates up to 17 candidates).
  - **Fact-check lane:** `research.fact_check(md, sources)` checks every sentence that has numbers against the snippets of the sources it cites (or all sources if uncited) — pure number-presence check, conservative, never semantic truth. Unsupported claims (missing numbers) are surfaced; `deskflow` inserts `## Fact-Check (automatic)` before References, records `fact_check` evidence/output (`supported/checked`), adds a `Fact-Check` row to the XLSX Summary and a line in `research-summary.md`.
  - **Delta titles:** delta schedule runs now include up to 3 new source titles in the completion message (`1 naye source mile (Title — …) · Research ready…`), and `new_titles` is saved in gather evidence.
  - **Task Scheduler runner for tray-closed PCs:** `vani/taskrunner.py` builds `"<pythonw>" -m vani --schedule-once` (CLI in `vani/__main__.py` loads config/.env and calls `claim_due` + `run_schedule_job` — same atomic store, no double runs, catch-up window applies). Today tab has **Install Task Scheduler task / Task status** buttons and `research-schedule` API accepts `install_task` / `remove_task` / `task_status`; installs per-user task `DeepAutoResearchSchedules` every 15 min via `schtasks` only on explicit request.
  - **Receipts 2.0:** category auto-tag (Health/Food/Travel/Bills/Shopping/Groceries/General), GSTIN detection, month; `receipts.xlsx` gains Category/GSTIN columns + a **Summary** sheet (totals by month, category, currency); `receipts summary` / `kharcha report` prints the same. Old 6-column sheets migrate headers in place.
  - **Meeting actions → real reminders:** `meeting actions se reminders banao` writes the checklist, computes a due time per action (`kal/parso/aaj`, weekdays, `shaam/raat`, `X baje/am/pm`; default tomorrow 09:00; always future) and creates watcher reminders (`Meeting action: …`).
- **Phase 4 — Fortress (security / anywhere access):**
  - **Native app lock:** More → App lock → Set/Change PIN (4–8 digits; salted SHA-256 in native prefs; PIN never leaves the phone). Next cold start shows a native **Deep locked** overlay over the WebView with “Unlock with PIN” and (if the phone has a secure lock) **Unlock with fingerprint / device lock** via `KeyguardManager.createConfirmDeviceCredentialIntent`. Removing needs the current PIN. Unlocked state lasts for the process session. Bridges `appLockEnabled`, `setAppLock`, `clearAppLock`.
  - **Paired phone devices + revoke:** new `vani/devices.py` (atomic JSON `%LOCALAPPDATA%\Vani\phone_devices.json`). APK 0.35.0 sends stable `X-Deep-Device` + `X-Deep-Device-Name`; every authenticated phone API call touches the record (throttled writes), revoked ids get 401 even with a valid shared token; portal lists devices (name, last IP/seen) with **Revoke / Restore / Remove** via `POST /api/portal/phone-devices`; snapshot adds `phone_devices`.
  - **Auth lockout:** phone server tracks failed tokens per IP (8 failures in 5 min → that IP is refused, even with the correct token, until the window passes or server restarts; 5-minute sliding window). Rate-limit state resets on server start.
  - **Mesh VPN guided setup:** `meshvpn.status()` adds `guide` (Tailscale/ZeroTier download links, 5 manual steps, VPN-only tip); Phone tab shows a rich `#meshVpnBox` card with detected status/URLs and collapsible setup steps (detection only — still nothing installed/joined automatically).
  - **Encrypted local files:** `vani/secure_store.py` AES-256-GCM (`DEEPENC1` header + salt + nonce); `encrypt file "path"` / `decrypt file "path.enc"`; key = `VANI_LOCAL_PASSPHRASE` (scrypt) or a random 32-byte `%LOCALAPPDATA%\Vani\local.key` (created on first use). Originals are kept unless `remove_original`; wrong passphrase/corrupt file gives a clear error.
- **Phase 5 — Agent extras:**
  - **Arena guided copilot (manual only):** `arena copilot <topic>` builds the query, copies it to the clipboard (best-effort), writes `arena-guide-*.md` with numbered manual steps + attachment list, and tells you to manually paste/submit on lmarena.ai and drop the downloaded file into `Downloads\DeepPhone` (Auto-Deliver). The module never opens a browser, submits or uploads anything.
  - **Doc toolkit extras:** `compress pdf "x.pdf"`, `images to pdf "a.png", "b.jpg"` (A4 ReportLab), `ocr pdf "scan.pdf"` (pypdfium2 pages → existing `vision.ocr_image` → `.ocr.txt`; injectable OCR).
  - **Safer coding retry loop:** `codepair.loop_patch_and_test(patches, root, test_cmd)` tries candidate unified diffs one-by-one with the existing safe apply→test→auto-revert flow, stops at the first passing patch (failed patches stay reverted; nothing committed).
- **Phase 6 — Polish:** `deep stats` / `weekly report` / `hafte ka report` → local-only 7-day activity (flows/completed/failed, Auto Research runs, docs, phone files, schedules, reminders, receipts, latest/errors; cached 20 s, no telemetry), also in the portal snapshot as `activity`. The APK self-updater already verifies size + SHA-256 (0.34.3); no signing cert added. Date-sensitive `test_deep_046` Friday expectation fixed to compute the next Friday. Tests: new `tests/test_deep_048.py` (15 tests covering all six phases + real local HTTP/device/rate-limit + live portal API/UI markers). APK **0.35.0 / 22**, **509,227 bytes**, SHA-256 `5ca4f49bcc4c548c4388d405dd23051dc65eb18fc10ba0219963754cd7898653`.
- **Tests & verified live:** - **Tests & verified live:** full offline suite **880 passed in 185.13 s (0:03:05)** (clean detached run with the heavy live app stopped; includes new `tests/test_deep_048.py` 15 tests; an earlier concurrent run under memory starvation had 3 failures from stale test markers — `test_deep_033` old island draw marker and `test_deep_037` old current version code 21 — fixed, then this clean run). Targeted 0.45–0.48 suites: 48 passed in 47.84 s. UI smoke **PASS** · live portal E2E **100/100** (real browser, 0 failed; new checks for Today Task Scheduler controls, Phone tab Mesh VPN guide/paired phones/activity snapshot, phone page 24×7 Sync/sync health/App lock controls). Live app **0.46.0 / portal-v27**, features 50/54, scheduler on, 0 fatal, boot ready **31.98 s** (supervisor pid 54224 during feature checks); phone `/api/ping` APK **0.35.0/22**, 509,227 bytes, sha prefix `5ca4f49bcc4c548c`. **Live feature checks on that instance:** real `X-Deep-Device` header request registered `realme GT 7 (live check)` in `phone_devices` → portal **revoke** → phone `/api/files` **401** → **restore** → **200** → **remove** (count 0); Task Scheduler via portal API: `task_status` installed False → `install_task` **real `schtasks` create** installed True → `remove_task` installed False; snapshot `mesh_vpn.guide` 5 steps + `activity` (flows 21, research_runs 10, docs 14). **Final live instance** after the clean pytest: supervisor **pid 11104**, boot ready **7 s**, portal latency ~0.46 s, `0.46.0/portal-v27`, `phone_devices` 0, `activity` flows 23/research_runs 11/docs 14, phone ping **0.35.0/22** 509,227 bytes.
- **Honest limits:** **Realme GT 7 physical device was not available** — the cutout-aware Dynamic Island was compiled/source-verified and built into the APK, but its real-hardware look/inset behavior on realme UI could not be observed here; verify on the phone (fallback synthetic island is what the emulator shows). **Piper neural TTS** was tested with a fake local binary + generated WAV, no real voice model was downloaded; **push-to-talk** was tested with an injected keyboard/recorder, not a live key hold/mic; **voice onboarding** tested with injected samples. **OpenAlex/PubMed** parsing + error fallbacks were tested with mocked HTTP only (no live calls in the suite). **Fact-check** is a numeric-presence check, not semantic verification. **Task Scheduler** module/API tested with a mocked `schtasks`; the live task was not installed on this PC automatically (use the Today-tab button). **App lock** native overlay and **notification actions / 24×7 foreground service / temp-name MediaStore rename** are in the final APK and covered by source/dex/tests, but were not re-exercised interactively on the emulator in this cycle. **Device revoke/rate limit** verified against the real local phone server. **Mesh VPN** is detection + guided steps only (neither Tailscale nor ZeroTier installed here). **Receipts** OCR tested via injected OCR, no photographed receipt. **Arena** remains manual by design. Not done in 0.46.0: installer code signing, PWA offline shell, parallel test sharding. Voice pipeline changes that need real acoustic testing (wake-word retraining/local neural ASR) were not attempted; existing wake/listen/barge-in stack is unchanged.

## New in 0.45.0 (Auto Research v2: deeper sources + credibility + Hinglish + one-pager/charts + smart schedules; Phone APK 0.34.0 background sync/preview/share; docops, receipts, meeting actions, mesh VPN; portal-v26)

- **User request:** “Saare karde” — the whole roadmap after 0.44.0 in one focused release: deeper research with charts/one-pager/Hinglish/delta, smarter schedules, phone background sync + preview + share, local document extras, anywhere-access mesh VPN detection, and product polish. Items that need external accounts/consent (realme physical phone, live Tailscale/ZeroTier network, Arena auto-upload) stay honest limits below.
- **Auto Research v2 (`vani/research.py`, `vani/deskflow.py`):**
  - **Deeper sources:** `search_wikipedia(deep=True)` now pulls full multi-paragraph extracts (no `exintro`/`exsentences`), plus **arXiv** (Atom API, recent papers, publication date in snippet) and **Crossref** (recent journal articles with DOI links and cleaned abstracts). `gather_web` merges Wikipedia + Google News RSS + arXiv + Crossref + DuckDuckGo fallback, dedupes by URL, and curates up to 13 candidates before synthesis picks up to 10. Existing Wikipedia + News + DDG cascade still works when the extra APIs are unreachable.
  - **Credibility tiers:** every source gets `credibility` (`high` = Wikipedia/arXiv/DOI/RBI/gov etc., `medium-high` = established news/outlets, `medium` = other web, `local` = Second Brain). Tiers appear in the synthesis prompt, in canonical References appended to the report (`(high)`, `(medium-high)` …), in the Excel `Sources` sheet `Credibility` column, and in the one-pager chart.
  - **Hinglish + templates:** request “in Hinglish” / “Hindi me” switches synthesis language; “executive brief” / “one-pager” / “memo” / “assignment” changes the prompt section plan (brief: Executive Summary + Key Takeaways + Evidence Snapshot + Next Steps; memo: Recommendation + Background + Analysis + Recommendations + Risks; assignment: Introduction + Literature Review + Analysis + Discussion + Conclusion + References). Unknown values normalize to `english` / `report`; provenance is written in the report footer and Excel Summary. `MLA` / `APA 7` still selectable.
  - **One-pager PDF:** every research run writes `<title>-onepager.pdf` — ReportLab PDF with executive summary bullets, at-a-glance stats, and a **credibility bar chart** drawn with ReportLab graphics (no matplotlib dependency). Delivered to phone alongside DOCX/PDF/XLSX.
  - **Excel charts:** XLSX adds a `Charts` sheet with native openpyxl `BarChart` (sources per credibility tier) and `PieChart` (source mix), plus Summary fields for Language/Template/Onepager and Sources sheet Credibility + Type columns.
  - **Delta mode (`only_new`):** schedule source keys (`url` or `title`) are stored in `research_schedules.json` and `source-keys.json` per flow. On later runs `gather_report(only_new=True, previous_sources=…)` compares keys; when no new source appeared the flow is marked `skipped`/`no_change` and **no documents are rendered or delivered**, schedule history records `no_change`; when new sources appear the report is generated and the success message includes `+N naye source`.
- **Smart schedules (`vani/research_schedule.py`, `vani/live.py`):**
  - **Repeat modes:** daily, weekdays/weekends/custom weekdays (unchanged), **monthly on day N** (1–31; months with fewer days clamp to month-end, e.g. day 31 → Feb 28), and **one-time on a date** (`on_date` ISO, or `kal`/`parso`/`aaj`, `25 December [2026]`, `December 25`). One-time schedules auto-disable after a successful run. Hindi/English parsing for “har mahine ki 1 tarikh …” / “monthly on the 5th …”, “kal subah 8 baje …”, plus per-schedule language/template/delta (“sirf naya content aane par …”).
  - **Quiet hours:** optional `VANI_QUIET_HOURS=22:00-07:00` (also accepts `HH:MM-HH:MM`); occurrences that fall inside the window shift to the window end (overnight windows handled) and quiet-shifted runs are still catch-up eligible from that end time. Off by default (empty/absent).
  - **Retries + history + progress:** failed runs record `fail_count` and auto-retry with backoff (`max_retries` default 1, `retry_delay_s` default 180); retries don't consume the scheduled occurrence and don't create duplicate history; a later success resets failures. Every run appends a compact `history` entry (at/status/files/new_sources/engine, last 10 kept), `running` is derived from `last_status == "running"` after atomic `mark_running`, and views expose `new_sources`, `last_new_sources`, `last_source_keys`, `next_retry_at`, `fail_count`.
  - **Dashboard Today → Auto Research schedules (`#rsCard`):** adds Monthly day (1–31), Once date, Language (English/Hinglish), Template (Report/Executive brief/Memo/Assignment), “Sirf naya content aane par bhejo (delta)” checkbox; table rows show `running…`, `no_change`/failed/completed pills, delta/Hinglish/template tags, `+N new`, retry time, last 3 history lines and disabled Run button while running. Portal snapshot adds `mesh_vpn`. Portal **v26**, SW `deep-portal-v26`.
- **Phone APK 0.34.0 / code 21 (background sync + notification + in-app preview + share):**
  - `DeepFileJob.java` — `JobService` scheduled with `JobScheduler` (periodic **15 min**, persisted across reboot, network any, flex 5 min; job id 9100): reads saved pairing, runs `DeepFileSync.doSync(..., manual=false)` off the UI thread while the app is closed/background, and posts a notification when new files were saved. `DeepBootReceiver.java` re-schedules after `BOOT_COMPLETED` and `MY_PACKAGE_REPLACED`. `MainActivity` schedules the job after pairing and on resume when auto-save is ON.
  - **Saved-file notification:** `DeepFileSync.postSavedNotification` creates the `deep_files` notification channel and posts `"N new file(s) phone par saved"` with file names; tapping opens Deep Phone straight on the **Files tab** (`open_files` intent extra → `tab=files`).
  - **In-app preview (`FilePreviewActivity.java`):** native activity launched from the Files tab via `DeepApp.previewSavedFile(name)`; renders **PDF first 3 pages** locally with `PdfRenderer` bitmaps, extracts **DOCX** (`word/document.xml` paragraphs/tables), **XLSX** (shared strings + first sheets, first 300 rows), **PPTX** (`ppt/slides/slideN.xml` text) and plain text/MD/CSV/JSON; toolbar has Share / Open with / Close. No network or extra app needed for preview; “Open with” still hands off to a viewer.
  - **Share/forward:** `DeepApp.shareSavedFile(name)` / Share button opens the Android share chooser (`ACTION_SEND` + `EXTRA_STREAM` + `ClipData` + read permission) so any installed target (WhatsApp, Telegram, Gmail/Email, Drive…) can forward the saved file; Open with uses `ACTION_VIEW` chooser.
  - **Files tab (`vani/phone.py`):** saved rows now show **Preview**, **Share**, **Open** and the `✓ Phone me saved` pill (native APK 0.34.0+); APK metadata auto-reflects `assets/DeepPhone.json` (`0.34.0/21`, 501,035 bytes).
  - **Build:** `android/build_apk.py` **0.34.0 / code 21**, same debug signing key (in-place update); `assets/DeepPhone.apk` **501,035 bytes**, SHA-256 `0cb3c65a3e853297be3ad602177a2e80f2c76ea0b97e813b17d555ef222473a4`.
- **Local extras (new modules, free, no keys; typed/quick commands):**
  - `vani/docops.py` — local PDF toolkit using `pypdf`: **merge** (`merge pdfs "a.pdf" and "b.pdf"` / comma-separated), **split** (`split pdf "a.pdf" pages 1-2,4`), **password-protect** (`lock pdf "a.pdf" with password <pw>`, AES-128 when available). Outputs under `%LOCALAPPDATA%\Vani\docops\`.
  - `vani/receipts.py` — **receipts → Excel**: `add receipt <image path>` runs the existing local Windows OCR (`vision.ocr_image`), parses vendor/date/amount/currency (INR/USD/EUR, total/net-payable/grand-total lines), appends a row to `%LOCALAPPDATA%\Vani\receipts.xlsx` (bold headers, column widths); `list receipts` shows recent rows.
  - `vani/meeting.py` `extract_actions` / `write_actions` — **meeting action items** from transcript notes (checkboxes, `Action:`/`TODO`/`Task`/`Follow-up`/`Next step`, Hindi “karna hai / bhejna hai / call karna hai”); `meeting action items nikaalo` writes `meeting-actions-<stamp>.md` checklist with source name.
  - `vani/meshvpn.py` — **anywhere access detection:** detects installed **Tailscale** (`tailscale ip -4`, `status --json` online) and **ZeroTier** (`zerotier-cli listnetworks` private IPs) and exposes `http://<mesh-ip>:47830/` URLs; shown in dashboard Phone card (`Mesh VPN (tailscale)` + URL). Detection only — install/login/join is manual.
- **Vertical 60s short:** `dist\Deep-0.45.0-Update-Shorts.mp4` — **59.1 s, 1080×1920, H.264/AAC, 3,748,539 bytes** (SHA-256 `00e88beb233aa16b9daa1c00a6a69548f98140e26f81acb6d87778ee4765e86c`), attached to the v0.45.0 release. Built from real recordings/artifacts: 0.44 dashboard schedule clip, the real generated one-pager PDF page (rendered), and real Android 14 emulator screenshots of final APK 0.34.0 (Files tab with Preview/Share/Open, PDF preview, DOCX preview, background-sync notification), plus a command-card scene; Indian-English voiceover + captions (temp `edge-tts` + `pypdfium2` render were build-time only — not runtime dependencies).
- **Tests:** new `tests/test_deep_047.py` (12 tests: deep Wikipedia/arXiv/Crossref/credibility tiers; Hinglish/template synthesis prompt + canonical refs; research param parsing; Hinglish brief + onepager + charts end-to-end; delta schedule no_change skip + new-source run; once/monthly/quiet-hours/retry/history parsing & store; portal schedule API/UI markers; docops merge/split/protect; receipts OCR→Excel + meeting actions; mesh VPN detection; APK 0.34.0 source/dex/binary markers; version/env/docs markers). Updated 0.45 onepager counts/Charts sheet in `test_deep_045.py`/`test_deep_046.py` and bumped version literals across tests. Full offline suite **865 passed in 399.80 s (0:06:39)** (clean detached run; an earlier concurrent run under host memory starvation had one load-induced timeout in `tests/test_deep_remote_023.py`, which passed standalone in 5.05 s and in the clean full run). After the final APK rebuild (manifest permission + launch notification-permission request), `tests/test_deep_045.py tests/test_deep_046.py tests/test_deep_047.py` re-ran: **33 passed in 18.25 s**.
- **Verified live:** UI smoke **PASS** · live portal E2E **97/97** (real-browser Today-tab schedule add/pause/resume/delete + new monthly/Hinglish/brief/delta inputs + phone page; 0 failed; `#changeLink` uses a DOM click because the More pane shifts with live notification notes) · live app **0.45.0 / portal-v26**, features **50/54**, `deskflow.enabled=true`, scheduler on (`quiet_hours=''`, `retry_default=1`), 0 fatal/Traceback · **real live schedule run** via portal API (`POST /api/portal/research-schedule`: topic `climate finance 2026`, Hinglish, brief template, `only_new`, DOCX+PDF+XLSX): **completed in ~28 s**, engine `ai+extractive`, **10 new sources**, outputs DOCX/PDF/XLSX + `Deep-Research-climate-finance-2026-onepager.pdf` (25,291 bytes), XLSX sheets `Summary, Key Points, Sources, Charts` with **2 charts**, onepager delivered to `Downloads\DeepPhone`; **delta re-run** found 1 changed/new live source → completed with `1 naye source mile`, history `[completed(10), completed(1)]`; schedule removed afterwards (0 schedules). The scheduled `no_change` skip (no docs, no delivery) is verified in `tests/test_deep_047.py`. **Final live instance** after emulator tests: supervisor **pid 39068**, boot ready **12.24 s**, portal ready 31.6 s, phone `/api/ping` → APK **0.34.0/21**, 501,035 bytes, sha prefix `0cb3c65a3e853297`. **Real Android 14 emulator (final APK 0.34.0/21):** foreground sync 4 files byte-identical (MediaStore `content://media/external/downloads/...`); Files tab opened via `open_files` intent shows **7 file(s) phone par saved** with **Preview / Share / Open / ✓ Phone me saved / Delete**; in-app **PDF preview** rendered 3 pages with Share / Open with / Close; **DOCX preview** extracted the Hinglish report text; **Share** opened the Android chooser (`Sharing 1 file`, targets Nearby Share / Drive / Print / Messages / Bluetooth — WhatsApp/Telegram/Gmail are not installed on the image); **JobScheduler** job `#u0a192/9100 com.deep.phone/.DeepFileJob` registered (`PERIODIC interval=15m flex=5m`, `PERSISTED`, network constraint); after `am kill com.deep.phone`, a forced job run saved new 47-byte `Deep-Bg-Notify-New-2026.txt` byte-identical (`DeepFileJob: background sync saved=1 ok=true`) and posted the system notification **“1 new file(s) phone par saved” / “Deep-Bg-Notify-New-2026.txt — tap karke Files tab kholo”** (POST_NOTIFICATIONS granted via `pm grant` in the test; the test host was memory-starved so emulator System UI showed ANR dialogs and `hide_error_dialogs` + warm boot at 1.5 GB were used). The first emulator pass caught a real bug: missing `ACCESS_NETWORK_STATE` made JobScheduler reject the job; fixed, rebuilt, and a launch-time POST_NOTIFICATIONS request was added for Android 13+.
- **Artifacts:** APK **0.34.0/21**, 501,035 bytes, SHA-256 `0cb3c65a3e853297be3ad602177a2e80f2c76ea0b97e813b17d555ef222473a4`; short `Deep-0.45.0-Update-Shorts.mp4` 3,748,539 bytes, SHA-256 `00e88beb233aa16b9daa1c00a6a69548f98140e26f81acb6d87778ee4765e86c`; installer `DeepSetup.exe` for 0.45.0 is attached to the [v0.45.0 GitHub release](https://github.com/financeforumglrc/vani/releases/tag/v0.45.0) (size/SHA-256 in the release notes and `DEV_NOTES.md` — kept out of README because the installer bundles it).
- **Honest limits:** schedules, background research and delta checks only run while Deep's tray app is running on the PC (catch-up 120 min; retries only while app is running; one-time/monthly/quiet-hour rules are local-time based). On the phone, JobScheduler background sync is best-effort: Android Doze/OEM battery managers (realme/ColorOS etc.) may delay or skip periodic jobs, so foreground sync on opening the app remains the guaranteed path; realme physical device runtime was not available — verification is on the Android 14 emulator. On Android 13+ the background saved-file notification needs the runtime notification permission (APK requests it at launch; if denied, files still sync silently). In-app preview is intentionally lightweight (PDF first 3 pages, plain-text extraction of Office files; charts/images in XLSX/DOCX aren’t rendered pixel-perfect — use “Open with” or Share for full fidelity); PDF and DOCX previews were live-verified on the emulator, XLSX/PPTX extraction is covered by code/tests only. Share requires a target app installed (the emulator image had Drive/Print/Messages/Bluetooth/Nearby Share, not WhatsApp/Telegram/Gmail). Mesh VPN module only detects existing Tailscale/ZeroTier installs; no VPN is bundled and no live VPN network was available to verify end-to-end. Receipt parsing is heuristic and OCR quality depends on the existing local OCR; docops PDF encryption uses `pypdf` and is not a substitute for a dedicated secrets workflow. Arena submit/download remains manual; no Arena automation was added. Hinglish here is the synthesis language/prompt + provenance (Hindi/Hinglish text generation depends on the configured $0 OpenCode Go model); UI/system TTS remains whatever Windows voices are installed.

## New in 0.44.0 (Scheduled Auto Research → cited DOCX/PDF/XLSX → phone Files tab; Phone APK 0.33.0 auto-save + auto-open; demo video; portal-v25)

- **User request:** “Yes teeno kardo phases wise best quality” — (1) Auto Research ko roz subah / fixed time par schedule karna, (2) phone app me files auto-save/open karna (APK update), (3) is lane ka demo video.
- **Phase 1 — Scheduled Auto Research (`vani/research_schedule.py`, Worker daemon, Today tab card, API):**
  - **Say/type:** “Auto research on climate finance 2026 roz subah 8 baje schedule karo aur PDF phone bhejo” · “har din subah 7:30 baje climate finance 2026 par auto research karo aur PDF phone par bhejo” · “schedule auto research on UPI fraud daily at 8:00 am PDF phone bhejo” · “auto research on gold prices weekdays at 7:15 am schedule karo PDF phone bhejo” · “auto research on bitcoin weekends 10 baje schedule karo phone bhejo” · “auto research on rupee Monday and Thursday shaam 5:45 baje schedule karo MLA style PDF phone bhejo”. Manage by voice/type: `auto research schedule dikhao`, `auto research schedule 2 pause karo`, `… resume karo`, `… abhi chalao`, `auto research schedule 2 hatao` (also English list/pause/resume/run now/delete forms).
  - **Schedule model:** persistent atomic JSON `%LOCALAPPDATA%\Vani\research_schedules.json` — topic, time `HH:MM`, days (`None`=every day, weekdays, weekends, custom weekdays, Hindi weekday names like Somvar), formats (Word+PDF, +Excel, Excel only canonicalised), APA 7/MLA style, enabled, catch-up minutes (default **120**), created_ts, last_fired_date, last_status, last_message, last_flow_id, last_files, last_engine, run_count. `update_schedule` resets `last_fired_date` when time/days change; validation rejects bad time/topic/days.
  - **Due/claim logic:** every tick claims the most recent scheduled occurrence ≤ now if it is inside the catch-up window (so a sleeping/rebooted PC still catches the morning run once), not before the schedule's creation time, and not already fired for that occurrence date (`last_fired_date` = occurrence date, so 23:50 caught at 00:30 still fires again the next night). Claims mark `started` atomically before running → no duplicate runs from overlapping ticks. `next_run`/`next_run_label` shown per schedule.
  - **Runner:** due/run-now calls `run_schedule_job` → creates a normal `auto_research_document` plan (`source="schedule"`, settings override topic/formats/style/title), approves it with `auto_recipe`, runs the same research → DOCX/PDF/XLSX → `Downloads\DeepPhone` + phone notification flow (retries `ForegroundBusy` up to ~10 min), marks `last_status` completed/failed + files/engine/flow id, notifies the orb via `bridge.answer`. Background `ResearchScheduler` daemon starts in `Worker.start_services` (`VANI_RESEARCH_SCHEDULER=false` disables, ~20 s tick) and stops on shutdown; failures send a phone `Research schedule failed` notification (`kind="schedule"`), never crash the loop.
  - **Dashboard Today & routines → 🧭 Auto Research schedules (`#rsCard`):** topic, time, repeat (Every day / Weekdays / Weekends / Mon-Wed-Fri / Tue-Thu-Sat), files (Word+PDF, +Excel, Excel only), style (APA 7/MLA), Add schedule; table with #, when/days/next run, topic/formats/style, last status + time + saved file names + error, actions ▶ Run now / Pause–Resume / Delete. API `POST /api/portal/research-schedule` actions `list|add|update|pause|resume|remove|run`; portal snapshot adds `research_schedules` + `research_scheduler`; audit events + `deskflow.route/handle_text` schedule commands (`research_schedule_*`). Portal **v25**, SW `deep-portal-v25`.
- **Phase 2 — Phone APK 0.33.0 / code 20: auto-save + auto-open files (real Android code):**
  - New `DeepFileSync.java`: while the phone page is open/foreground (on `MainActivity.onResume`, every ~7 s page tick, when the Files tab opens / Refresh, and immediately when a `kind="files"` notification arrives), pulls `/api/files` (header `X-Deep-Token`, missing token never in URL) and downloads new/changed files (`size` + `mtime` diff) with an exact byte-count check, max 30 files/sync, 80 MB/file. **Android 10+ (API 29+):** writes to the **public `Download/DeepPhone`** folder via `MediaStore.Downloads` (`IS_PENDING` 1→0, replaces older same-name copy after success) — no storage permission, visible in Files app. **Android 8–9 (API 24–28):** writes to the app's external Downloads/DeepPhone folder and opens via new read-only `DeepFileProvider` (`content://com.deep.phone.files/…`, `OpenableColumns`, `FLAG_GRANT_READ_URI_PERMISSION`).
  - **Auto-open newest:** after a sync that saved new files and while `Auto-open newest` is ON, opens the newest unopened saved file with `ACTION_VIEW` (MIME map for PDF/DOCX/XLSX/PPTX/CSV/TXT/MD/ZIP/images…); marks `opened` so it opens once; if no viewer app is installed shows a clear `open_error` instead of crashing. Saved index (name→size/mtime/uri/path/savedAt/opened) kept in SharedPreferences; `savedFiles()` bridge exposes it; `openSavedFile(name)` opens any saved file on demand.
  - **Files tab UI:** `#phoneSaveBox` (shown only in native APK 0.33.0+): `📥 Phone auto-save: ON/OFF`, `Auto-open newest: ON/OFF`, `Sync now`, phone folder, saved count + last message/time; each server file row shows `✓ Phone me saved` + **Open** (native) or Download (browser/old APK); toggles call `DeepApp.setFileAutoSave` / `setFileAutoOpen`; `window.__fileSyncResult` updates rows/status; `phone.notify(..., kind="files", files=[names])` now carries structured file metadata in `/api/state` notifications so the native app syncs instantly. JS bridge hooks: `syncFiles(origin, token, allowOpen, manual)`, `savedFiles()`, `setFileAutoSave(bool)`, `setFileAutoOpen(bool)`, `openSavedFile(name)`.
  - **APK build:** `android/build_apk.py` version **0.33.0 / 20**, rebuilt with JDK 17 + Android SDK 34 + ZXing (`android/libs`/temp tools), same debug signing key → in-place update over 0.32.x. `assets/DeepPhone.apk` **492,843 bytes**, SHA-256 `0F70766BE499D991FCFB901CD58ED8CCFEE3CCA384042F5EF0B9BE42058B37C2`; `assets/DeepPhone.json` updated.
- **Phase 3 — Demo video:** `dist\Deep-0.44.0-AutoResearch-Demo.mp4` — **58.7 s, 1280×720, H.264/AAC, 3,134,830 bytes** (SHA-256 `106A24B48DEC7F4288303733D000A1A85334EDBC286989A6275FE50A3BF2E43D`), attached to the v0.44.0 GitHub release. Real screen recording: Today tab schedule create → ▶ Run now (28 s real research, cited synthesis) → Desktop Upgrade outputs (DOCX/PDF/XLSX + phone paths) → **real Android 14 emulator APK 0.33.0/20** Control → Files tab auto-save panel + `✓ Phone me saved` rows → newest PDF auto-opened in Drive PDF viewer; Indian-English voiceover + captions.
- **Tests:** new `tests/test_deep_046.py` (**11 tests:** schedule store CRUD/validation/persistence/views; due/claim catch-up/grace/once-per-occurrence/weekday/night-crossing and no retroactive run; Hinglish+English schedule command parsing + actions + non-schedule non-matches; handle_text/route schedule actions; run_schedule_job real pipeline delivering DOCX/PDF/XLSX to phone + schedule metadata + failure path; background worker run-now + sync run + missing id; scheduler tick calls runner once per occurrence, next day fires again, runner exception marks failed; portal snapshot/API add/pause/resume/update/invalid 400/run/remove + Today card/SW markers; APK source/dex/binary markers + version 0.33.0/20/size/sha; phone page auto-save markers + `notify(kind="files")` metadata; version/env/README-facing markers). Existing tests bumped to `0.44.0`, portal-v25, APK `0.33.0/20`, size `492843` where asserted. Full offline suite **853 passed in 263.75 s (0:04:23)**.
- **Verified live (final pid 31312, parent WmiPrvSE.exe):** UI smoke **PASS** · live portal E2E **94/94** (real-browser schedule add/pause/resume/delete in Today tab + phone page auto-save UI hooks; 0 failed) · live app **0.44.0 / portal-v25**, boot **8.33 s**, features **50/54**, `deskflow.enabled=true`, scheduler started, 0 fatal/Traceback; phone `/api/ping` APK **0.33.0/20** 492,843 bytes (sha prefix `0f70766be499d991`). **Real Android 14 emulator verification (clean wipe, app 0.33.0/20):** installed + paired, launched → **4 files synced in ~5 s** to `/sdcard/Download/DeepPhone` (MediaStore `content://media/external/downloads/...`), the 3 demo DOCX/PDF/XLSX files **byte-identical** to PC; newest PDF **auto-opened** in Google Drive PDF viewer (`opened=true`); Files tab showed Phone auto-save ON / Auto-open ON, 4 file(s) saved + `✓ Phone me saved` + Open buttons; screen-recorded for the demo video (emulator killed after verification).
- **Artifacts:** APK **0.33.0/20**, 492,843 bytes, SHA-256 `0F70766BE499D991FCFB901CD58ED8CCFEE3CCA384042F5EF0B9BE42058B37C2`; demo video `Deep-0.44.0-AutoResearch-Demo.mp4` 3,134,830 bytes, SHA-256 `106A24B48DEC7F4288303733D000A1A85334EDBC286989A6275FE50A3BF2E43D`; installer `DeepSetup.exe` for 0.44.0 is attached to the [v0.44.0 GitHub release](https://github.com/financeforumglrc/vani/releases/tag/v0.44.0) (size/SHA-256 in release notes; local build hash in `DEV_NOTES.md` — kept out of README because the installer bundles it).
- **Honest limits:** schedules run only while Deep's tray app is running on the PC (catch-up window 120 min after boot/sleep; missed beyond that waits for the next scheduled day); phone auto-save/auto-open works while the Deep Phone app is open/foreground — Android background restrictions mean a fully killed app syncs when you open it next (no push/FCM service); auto-open needs a viewer app for that file type (PDF/Word viewers normally installed); auto-save stores files on the phone (clear via Files app/Deep Phone toggle/saved folder), PC originals stay in `Downloads\DeepPhone`; Android 8–9 saves to app storage (visible via app/provider, not public Downloads, because no storage permission is requested). Arena site submit/download remains manual; demo video is a walkthrough with real app screens, not an Arena bot.

## New in 0.43.0 (Fully automatic Auto Research → cited report → Word/PDF/Excel → phone; no Arena or manual site step; Wikipedia + Google News RSS + DuckDuckGo fallback; optional $0 OpenCode Go synthesis; portal-v24)

- **User request:** “Aur acha karo isko” — after the 0.42 Auto-Deliver watcher, the remaining manual clicks were Arena's own submit + Download steps. 0.43 adds a **fully automatic lane that needs no site handoff at all**; the Arena watcher from 0.42 stays available.
- **Say / type:** `Auto research on climate finance 2026 aur PDF bana ke phone bhejo` · `Deep research on UPI fraud report banao Word me aur phone par bhej do` · `Climate finance 2026 par research karke Excel bana ke phone bhejo` · `LM Arena par auto research karo climate finance 2026 aur PDF phone bhejo` · plain `deep research on quantum computing` (defaults to Word + PDF). `MLA` in the request switches citation style. `PDF`/`Word` → editable Word + matching PDF; `Excel` → workbook only; combine formats (e.g. `PDF aur Excel`) to get several files; default is Word + PDF.
- **What happens (3-step plan, auto-run):**
  1. `research.gather_report` — free public sources, no keys: **Wikipedia intro extracts** (depth) + **Google News RSS** (fresh headlines) + **DuckDuckGo HTML** general web, plus local Second Brain hits. `research.search_web` now cascades to Wikipedia + News when DuckDuckGo returns a bot challenge/empty page (it returned 202/0 results on this network). Optional **AI synthesis** through the already-configured **$0 incremental OpenCode Go route** (`deepseek-v4.1-flash` / `deepseek-v4-pro`, exact Go endpoint + stable `x-opencode-session` header + `User-Agent`): Executive Summary, Key Findings, Evidence Snapshot table, Practical Implications, Limitations & Caveats. Output validation requires in-range `[n]` citations from at least 2 sources and ≥3 `##` sections; **References are rebuilt canonically** from the real sources (model-invented references are discarded). Route policy fails closed (no key, balance/credit URL, or non-Go model → no call); transport/validation failure falls back to the cited extractive report. `VANI_RESEARCH_AI=false` disables synthesis.
  2. `document.render_auto` — **DOCX + matching PDF** (ReportLab structured blocks: headings, paragraphs, bullets and tables; inline markdown links/bold/italic/code cleaned for the document text) and/or **XLSX** (Summary, Key Points, Sources sheets) saved under the flow output folder; `research-summary.md` records topic, style, engine, words, files and source counts.
  3. `file.deliver_phone` — every requested file is copied atomically into `Downloads\DeepPhone` (**Deep Phone → Files tab**), a phone notification (`File ready` / `Files ready`) is sent, and paths appear in the flow outputs, Dashboard card and PC answer.
- **No Run click for this local-only lane:** explicit typed/voice research commands create the plan, approve that revision (`auto_recipe`), and run it in a background thread in the live app (synchronous in unit tests); the live app emits `Research ready: <topic> (AI-synthesized + cited) · files → …` when finished. It never opens Arena or uploads data. The Run gate and per-upload **Allow once** rules are unchanged for Arena / ESG / upload plans. `VANI_AUTO_RESEARCH_RUN=false` restores draft → Run approval for research too; `VANI_RESEARCH_WEB=false` = local Second Brain only.
- **Dashboard card (portal-v24, SW `deep-portal-v24`):** `deskflow` snapshot now includes `latest`; the card shows the latest run even after completion/cancel (not only active plans), step error messages, **Report files** (DOCX/PDF/XLSX/summary paths), **Phone Files tab** paths, and the report engine. Fixed a latent JS bug where the local `pill` element shadowed the global `pill()` helper when rendering an active plan's steps. Real-browser E2E now previews an Auto Research plan in the card and cancels it.
- **Windows write hardening:** `deskflow._atomic_write_text` writes to a unique temp file and retries `os.replace` on Windows `PermissionError` when dashboard polling reads a flow at the same instant (caught by the background worker test).
- **Research helpers:** `research.search_wikipedia`, `research.search_news`, `research.gather_web` (URL dedupe, bounded limits), `research.synthesize_report` + `_clean_ai_report`, `research._zero_cost_go_route` (validated by `deskflow.validate_route`); `research()` handles a non-dict `ingest_text` result defensively.
- **Tests:** new `tests/test_deep_045.py` (**10 tests:** Hinglish recipe detection/query parsing incl. formats/style + Arena/ESG non-matches; multi-source providers + DuckDuckGo 202 fallback + offline errors; AI route policy fail-closed + citation/section validation + canonical references + transport error; full-auto sync DOCX/PDF/phone pipeline; extractive fallback + `VANI_RESEARCH_AI=false`; XLSX workbook + phone delivery; `VANI_AUTO_RESEARCH_RUN=false` gate + background worker + honest no-source failure; portal snapshot `latest` + card markers; markdown cleanup; version/env/UI markers). Existing tests bumped to 0.43.0 / portal-v24. Full offline suite **842 passed** in 166.86 s (0:02:46).
- **Verified live:** UI smoke **PASS** · live portal E2E **91/91** (89 + 2 new real-browser Auto Research plan render/cancel checks; 0 failed) · live app **0.43.0 / portal-v24**, boot **6.58 s**, exact greeting, features **50/54**, `deskflow.enabled=true`, `latest` key present, 0 fatal/Traceback · phone `/api/ping` APK **0.32.3/19** 484,651 bytes. Real live dry-run of the lane in temp folders (real network): **25.3 s** → 5 public sources (Wikipedia + Google News RSS), 7,645-char cited DeepSeek V4.1 Flash report, DOCX/PDF delivered to a temp phone folder + notification.
- **Artifacts:** APK unchanged **0.32.3/19**, 484,651 bytes, SHA-256 `7EDF5E31F08FE5A206A87D938F9544EED9939401E73D1F6FE02A06439F98504A`; installer `DeepSetup.exe` for 0.43.0 is attached to the [GitHub release](https://github.com/financeforumglrc/vani/releases/tag/v0.43.0) (size/SHA-256 in the release notes; local build hash recorded in `DEV_NOTES.md` — kept out of this file because the installer bundles README.md).
- **Honest limits:** free sources are excerpts/headlines (Wikipedia intros, Google News RSS, DuckDuckGo snippets) — not full paywalled-article analysis; AI synthesis is only as good as those excerpts and uses your existing OpenCode Go subscription ($0 incremental; quota/rate limits apply; fallback is the extractive report). Phone delivery is still `Downloads\DeepPhone` + notification + tapping Download in the phone **Files** tab (APK unchanged; no unattended phone-storage auto-save). Arena Agent Mode submit/download stays manual (site terms/anti-bot). A scheduled “roz subah” recurring research trigger is not added yet; real-microphone / Vulkan ASR benchmarking remains pending.

## New in 0.42.0 (Auto-Deliver watcher — Arena search plan ke baad nayi downloaded file khud phone par pahunchti hai, Confirm click ki zaroorat nahi; site submit/download manual hi rehta hai terms ki wajah se)

- **User request:** “Can we do some kind of a coding automation … fully automatic that you download the file and send to me.”
- **Kya automatic hua:** `deskflow.auto_scan_pending_downloads()` + Worker daemon `_downloads_watch_loop` (har 2 s) — jab `arena_search_download` plan manual handoff par waiting hota hai, watcher aapke `Downloads` folder me task start ke baad bani **sabse nayi supported file** (PDF/Word/Excel/PPT/CSV/TXT/MD/ZIP) detect karta hai, handoff automatically confirm karta hai, file import karke **`Downloads\DeepPhone` (Phone Files tab) me deliver** karta hai + phone notification “File ready” + PC dashboard timeline/output. **Dashboard me Confirm dabane ki zaroorat nahi.**
- **No duplicate/repeat:** completed flow dobara scan nahi hota; purani files (task start se pehle ki) ignore; `VANI_AUTO_DELIVER=0` se watcher off.
- **Site boundary (honest):** LM Arena ke Agent Mode me prompt submit karna aur Download click karna **manual hi** rakha gaya hai (unke terms automated queries/submission restrict karte hain; anti-bot/Cloudflare bhi hai). Isliye “fully automatic” ka matlab ab: aap sirf ek baar Arena me prompt submit + Download karo → baaki **import + rename/SHA + phone delivery + notification + dashboard** sab automatic. Bina manual submit/download ke Arena ko chalane wala bot hum nahi bana rahe; agar aapke paas Arena ka **official API/enterprise permission** ho to uska adapter alag se wire kar sakte hain. Allowed alternative: Deep apne OpenCode Go/verified free model + Obscura/public web se **poora automatic research → PDF/Word/Excel → phone** bana sakta hai (batao to bana dein).
- **Phone delivery:** file `Downloads\DeepPhone` me + notification; phone paired/reachable hona chahiye; abhi phone app **Files tab** se Download tap karna hota hai (auto-save into phone storage chahiye to APK update karna padega — poochha hai).
- **Tests/verified:** `tests/test_deep_044.py` **19 tests** (added auto-deliver watcher test: old file ignored, new PDF auto-imported + delivered to phone folder + notification without Confirm click, no duplicate, `VANI_AUTO_DELIVER=0` off). Full offline suite **832 passed** in 193.93 s ? UI smoke **PASS** ? live E2E **89/89** (0 failed) ? live app **0.42.0 / portal-v23**, features 50/54, `deskflow.enabled=true`, 0 fatal/Traceback, phone `/api/ping` APK 0.32.3/19 ? APK unchanged 0.32.3 (19) 484,651 bytes.

## New in 0.41.0 (Fast local voice model + repeatable LM Arena search→download→phone delivery): `base` multilingual Whisper downloaded + local command listening ~1.3 s warm, LM Arena `lmarena.ai` recipe (prompt prepared → Agent Mode manual handoff → newest downloaded PDF/Word/Excel auto-import → phone Files tab + notification); Obscura v0.2.9 installed as external tool

- **Fast local voice (`base` multilingual, local listening):**
  - Downloaded/verified the multilingual faster-whisper **`base`** model into the local HuggingFace cache (the earlier `small` model was 4–6 s warm on this Intel UHD laptop). Benchmark on this PC (synthetic English/Hinglish commands, CPU INT8, beam 1): **base 1.26–1.40 s warm (load 2.4 s)** vs **small 4.0–6.0 s warm (load 4.9–16.7 s)** — roughly **3–4× faster** with comparable command accuracy.
  - Local `.env` (and `.env.example` defaults) updated for speed: `VANI_LISTEN=local` (commands are recognized locally; Gemini Live conversation remains available separately), `VANI_WHISPER_MODEL=base`, `VANI_WHISPER_BEAM=1`, `VANI_LANGUAGE=` (auto multilingual Hindi/Hinglish/English), `VANI_ASR_PROFILE=fast_cpu`. `vani/voice.py`/config still honor explicit overrides; fallback `small` stays cached.
  - Wake/typed local routes (greeting/launch/plan/status) are handled **before** opening Gemini Live (`_on_wake` + `type_command` bypass), so “Hey Deep, hi / LM Arena kholo / plan” never waits for a cloud conversation ack.
- **Repeatable LM Arena task — `arena_search_download` recipe (`vani/deskflow.py`):**
  - Say/type: **“Arena se `<query>` search karo aur PDF/Word/Excel download karke phone par bhejo”** (or “LM Arena me `<query>` …”). Router detects `arena/lmarena/lm arena/lmarena.ai` + search + file/phone intent → editable draft plan with 5 numbered steps:
    1. `prepare_prompt` — prepares a research prompt with your query + requested output format (`PDF` / `Word` / `Excel` / `PowerPoint` / generic) and copies it to the clipboard (prompt file also saved in the flow work folder).
    2. `open_arena` — opens **`https://lmarena.ai/agent`** (Agent Mode; `lmarena.ai` aliases added to services + quick parser; plain “LM Arena kholo” opens `https://lmarena.ai/`).
    3. `arena_handoff` — **manual handoff** (site terms restrict automated access): paste/submit the prompt in Agent Mode, download the resulting PDF/Word/Excel, then press **Confirm ho gaya** in the Desktop Upgrade card (or select the file).
    4. `import_download` — picks the selected file, or scans your `Downloads` folder for the newest new `.pdf/.docx/.xlsx/.pptx/.csv/.txt/.zip` created after the task started; copies it into the flow work folder, records SHA-256 + size. If no new file: honest error “Downloads me nayi PDF/Word/Excel file nahi mili…”.
    5. `deliver_phone` — copies the file atomically to **`Downloads\DeepPhone`** (the phone app's **Files** tab), sends a phone notification “File ready — Phone app → Files tab me download karo”, and shows the downloaded/phone paths in the plan outputs/timeline (PC dashboard + phone Files tab — dono jagah).
  - Repeatable with any new query — each run gets its own plan/output; history stays in the dashboard. Fixture regression covers PDF + Excel + watcher + missing-file error; manual handoff/confirm keeps compliance with Arena's terms.
- **Obscura v0.2.9 (optional external tool, installed on this PC):** official Windows x64 release `h4ckf0r0day/obscura` SHA-256 verified (`3f0b770e…9554e9`) → `%LOCALAPPDATA%\Programs\Obscura`, user PATH; `obscura fetch https://example.com --eval "document.title"` works. Not bundled in Deep installer/repo.
- **Tests/verification:** `tests/test_deep_044.py` now **18 tests** (added Arena recipe fixture + manual-handoff download watcher delivery to phone + missing-download honest error + fast multilingual config). Full offline pytest **831 passed** · UI smoke **PASS** · live portal E2E **89/89** (final live checks below) · versions 0.41.0 / portal-v23; APK unchanged 0.32.3 (19) 484,651 bytes.
- **Honest limits:** Arena Agent Mode submission and file download remain **manual** (no automated site queries/upload; terms/anti-bot respected). Phone delivery is the existing Deep Phone **Files** tab pull (copy in `Downloads\DeepPhone` + notification); phone must be paired/reachable (LAN or tunnel) and user taps Download in Files tab. Voice benchmark used synthetic SAPI audio, not your live microphone; real microphone/Vulkan GPU measurements remain pending. Live `Obscura` installed outside installer; not a Deep dependency.

## New in 0.40.0 (Deep Desktop Upgrade — quiet local router, editable plan + Run gate, typed steps + per-upload Allow once, $0 role routing, ASR profiles, ESG reporting recipe): **54 features**, portal-v22; APK unchanged 0.32.3 (19)

- **Brief:** `DEEP-UPGRADE.md` (public v0.39.0 baseline, Windows, AMD/Intel graphics, separate confirmation before each upload, existing OpenCode Go allowance as the entire budget, incremental spend **$0**, validate model IDs before relying on them). Implementation is in `vani/deskflow.py`, `vani/asr_profiles.py` + app/dashboard integration.
- **Phase 1 — quiet deterministic command layer (`vani/deskflow.py`, `vani/quick.py`, `vani/app.py`):**
  - Service registry with exact aliases: Arena / LM Arena / L M Arena / Elemarina / एलेमरीना (Agent Mode alias opens `https://arena.ai/agent`), ChatGPT / Chat G P T / चैटजीपीटी, Qwen / क्वेन, DeepSeek / Deep Seek / डीपसीक, Claude / क्लॉड, StealthWriter. Exact full-utterance launches (one or up to 4 services: “Open ChatGPT and Qwen”) execute locally with **0 planner calls** and **no spoken confirmation**; quick.py also has the saved aliases for its existing quick path.
  - “Hi” / “hello” / “namaste” (with or without wake name) replies **“Hi.”** locally. Status (“what step are you on?”), pause/resume/cancel/stop apply to the active plan. Ambiguous or partial launch strings never open a guessed destination; compound/multi-step requests always enter the draft path (no partial execution).
  - Shared router runs at the top of typed (`_run_command`), voice (`_dispatch`) and Live `start_task` paths; typed commands skip an open Gemini Live conversation, and Live tool results are marked local/silent so the conversation does not ack/preempt them.
- **Phase 2 — editable transcript + numbered plan preview + durable workflow:**
  - `create_draft` builds a persisted plan (`%LOCALAPPDATA%\Vani\flows\<id>.json`, atomic writes) with revision, editable Hinglish transcript, parameters, typed steps, conditional flags, batch estimates/completed counts, outputs and timeline. Nothing in a draft can click/type/submit/upload/write.
  - Editing the transcript regenerates affected steps, increments the revision and invalidates prior approval. Focused **Run** (`run_button`/`run_api`/deliberate Enter outside a text field) approves only the exact validated revision; Enter inside the transcript (`enter_in_text`) is rejected, stale revisions are rejected.
  - Dashboard **Command center → 🧭 Desktop Upgrade** card (`#dfCard`, `#dfTranscript`, Preview plan / Save edits / ▶ Run plan / Pause / Resume / Cancel, numbered steps, batch counts, timeline, Allow once / handoff controls). `POST /api/portal/deskflow` actions: `status, draft, edit, approve, run, pause, resume, cancel, handoff, upload`; snapshot `deskflow` + `active_flow` in command state; portal-v22 (SW `deep-portal-v22`).
  - Typed step registry (`OPERATIONS`) validates operations, required inputs, dependencies; planner-provided permission/price/approval/executable fields are stripped. Foreground lock serializes the visible browser lane; two bounded background worker slots return structured artifacts/findings and never hold the foreground gate.
- **Phase 3 — per-upload approval / destination policy / restart:**
  - Every upload-like transfer is gated at the side-effect boundary (`request_approval` → local **Allow once / Skip / Cancel** → `authorize_transfer`). Approval is one-use and bound to workflow id, revision, step, exact content fingerprint, service + domain; changed content/destination/revision, retry, reuse or a restored earlier-session approval fails closed with `UploadBlocked` and no bytes transferred. Each chunk in a batch needs its own approval. Crash/pause-resume invalidates old approvals; an ambiguous external response becomes `needs_verification`, never replayed.
- **Phase 4 — local multilingual ASR profiles (`vani/asr_profiles.py`, `vani/config.py`):**
  - `VANI_ASR_PROFILE=fast_cpu` (default) uses faster-whisper multilingual `base`/`small` (never `.en`) on CPU INT8, `beam_size=1`, automatic language when `VANI_LANGUAGE` is unset, push-to-talk fallback; `vulkan` profile expects a verified whisper.cpp Vulkan binary/GGML (`VANI_WHISPER_CLI`, `VANI_WHISPER_GGML`) and falls back to `fast_cpu` if unavailable; `conversation` keeps Gemini Live selectable separately. Benchmark harness records cold/warm p50/p95 (`benchmark_profile`) with injected or real transcribers; **real hardware CPU-vs-Vulkan latency/accuracy numbers are still pending measurement on this PC** (status reported honestly).
- **Phase 5/6 — approved site handoffs, $0 role routing, parallel workers:**
  - Arena Agent Mode/ChatGPT/Qwen/DeepSeek/Claude/StealthWriter consumer sites are launch + **manual handoff** (visible prompt/Confirm/Skip; no unattended site automation); a permitted external adapter is only a manual handoff stub until explicitly verified.
  - Role routing (`choose_route`, `validate_route`): local deterministic tools for known steps; planner only OpenCode Go exact endpoint `https://opencode.ai/inference/go/openai/v1` + validated `deepseek-v4.1-flash` / `deepseek-v4-pro` (`VANI_PLANNER_MODEL`); helpers/workers/vision only local or providers explicitly verified in `VANI_ZERO_COST_OK`; OpenCode balance/credit endpoint, paid/unknown tariffs/endpoints fail closed with `QuotaBlocked` (incremental ceiling **$0**). Parallel workers bounded to 2 return structured results; a worker failure is contained.
- **Phase 7 — ESG reporting 2000–2026 recipe + fixture:**
  - Deterministic named recipe (`esg_reporting_2000_2026`): parse years/title/style (APA 7 default, MLA selectable, supplied university template override)/target words; steps: research brief → Arena Agent Mode open + manual handoff → import/inventory → extract/split prose into ≤1,000-word batches → local chunk review → optional StealthWriter per-chunk upload gates → verify citations → ordered merge → optional Arena format handoff → render editable DOCX + matching PDF + `review-summary.md`.
  - Protected headings, quotes, citations, numbers/percentages, links and tables are tracked; local review rejects a rewrite that would remove protected content (keeps previous accepted text); merge sorts by chunk index so out-of-order completion is safe; final files are written atomically. Fixture runner `run_esg_fixture` completes a 9,000+ word synthetic source end-to-end (no live uploads); similarity/AI-detector scores are explicitly signals for human review only (no detector run locally).
- **Feature flag/docs:** `desktop_upgrade` / `VANI_DESKTOP_UPGRADE` (default ON) in Settings → Features; `.env.example` adds `VANI_DESKTOP_UPGRADE`, `VANI_ZERO_COST_OK`, `VANI_ASR_PROFILE`; **features 53 → 54**. Version **0.40.0**; portal-v21 → portal-v22; APK unchanged 0.32.3 (19).
- **Tests:** new `tests/test_deep_044.py` (**15 tests:** greeting/aliases/all services/quiet zero-planner; compound draft + no partial execution; edit/stale/Enter-in-text approval; typed registry + untrusted permission strip; per-upload Allow once binding/deny/retry/destination/revision/session; foreground lock + parallel worker bounds; pause/resume/cancel; zero-cost route fail-closed + Go/free allowlist; ASR profiles + multilingual model + benchmark harness; ESG 9,000-word chunking/out-of-order merge/protected content; fixture DOCX/PDF/review-summary + MLA/template; non-fixture manual handoff skip; shared `handle_text`; live portal API/card; version/feature/integration markers). `tests/live_portal_e2e.py` adds 2 checks (Desktop Upgrade card + draft→edit→cancel API) → **89 E2E checks**; feature counts 53→54, portal-v21→v22 across tests.
- **Verified:** offline pytest **828 passed** (after final integration changes) · UI smoke **PASS** · live portal E2E **89/89** (0 failed, no console errors; includes Desktop Upgrade card + draft→edit→cancel API checks) · live app **0.40.0 / portal-v22**, boot **24.82 s**, exact greeting, **features 50/54**, `deskflow.enabled=true`, `budget.incremental_usd=0.0`, 0 fatal/Traceback · phone `/api/ping` → APK **0.32.3/19** 484,651 bytes sha `7edf5e31f08fe5a2` (APK unchanged).
- **Artifact:** `assets/DeepPhone.apk` unchanged **484,651 bytes** SHA-256 `7EDF5E31F08FE5A206A87D938F9544EED9939401E73D1F6FE02A06439F98504A` (0.32.3/19). `DeepSetup.exe` rebuild for 0.40.0 is attached to the GitHub release (hash in release notes/DEV_NOTES).
- **Pending / honest limits:** real Windows hardware CPU-vs-Vulkan ASR latency/accuracy numbers and live microphone acceptance are still pending measurement on this PC (benchmark harness + profiles are implemented; targets are not claimed as measured); live logins/captcha/paywall and real third-party upload/manual handoff flows need the user's accounts and on-screen actions — mock/fixture tests prove the approval/plan/recipe machinery, not that a live third-party service works. Consumer sites (Arena Agent Mode, ChatGPT, Qwen, DeepSeek, Claude, StealthWriter) stay launch + manual handoff; similarity/AI-detector scores are only review signals. Optional external adapters are not enabled until terms/account capabilities are verified; zero-cost routing fails closed unless a free provider is explicitly verified in `VANI_ZERO_COST_OK`. Quick Tunnel can still be flaky; LAN works.

## New in 0.39.0 (Display access + Fast Mode — Live Task Mirror on PC dashboard, auto screen-on task view, ~40% faster phone actions; APK 0.32.3/19, portal-v21)

- **Aapki baat:** “Yeh display ka access le toh muje dikha aye fast fast kaam karna.”
- **Live Task Mirror (phone → PC dashboard):**
  - Jab bhi phone par agent task start hota hai (`AgentRunner.startTaskInternal`, fresh ya resume), `ScreenStreamer.taskStart(ctx)` khud phone display PC ko stream karna shuru karta hai — **PC ka Live Dashboard → Phone tab** par task ki screen **LIVE · TASK MIRROR** dikhti hai (source `phone_task`, `mirror=true`, `open_seq++` se dashboard apne aap Phone tab par switch hota hai). Pehle manual "Screen PC ko bhejo" dabana nahi padta.
  - Task mirror ke dauran `Deep:mirror` **SCREEN_BRIGHT_WAKE_LOCK + ACQUIRE_CAUSES_WAKEUP** display ko on rakhta hai (jab tak mirror active hai) taaki frames sach me dikhein. Task complete/Stop/error par `ScreenStreamer.taskEnd(ctx)` mirror band kar deta hai (PC ko stop state bhejta hai, lock release) — sirf auto-owned mirror band hota hai; agar user/PC ne manually watch liya tha to wo chalta rehta hai.
  - PC ne watch start kiya to ownership dashboard ko milti hai (`source=dashboard`, mirror false) — task mirror usse hijack nahi karta; PC watch stop kare to phone mirror bhi band. Manual phone watch source `phone` (mirror false) pehle jaisa.
  - Phone `statusJson` me `mirror` + `fast: true`; Agent tab me naya **Task mirror** pill (`#agentMirrorPill` — auto/LIVE) + hint "0.39.0 Live Task Mirror"; PC dashboard `psMeta` me "task mirror ON (phone task live)" + pill "LIVE · TASK MIRROR"; `screen_watch_status` me `mirror`, `mirror_since`; app mirror start par Windows notification "Phone task live — Deep dashboard → Phone tab par screen dikh rahi hai" (throttled 12 s).
- **Fast Mode (phone actions ~40% snappier):**
  - PC brain loop: actions ke baad `sleep(160→70)` ms + next step se pehle `sleep(120→50)` ms; settle pauses: default `260→160`, open_app `1500→1150`, scroll `420→270`, swipe `320→220`, key `330→200`, type `340→220`, set_text `300→200`, tap_text `330→230`.
  - Local fast steps: open `900→650`, tap burst gap `45→30`, tap settle `80→50`, scroll gap `160→110`, swipe gap `70→50`, swipe settle `60→40`, key `220→150`, type `140→90`, tap_text `250→170`, reels open `1100→750` (fail `150→100`), loop gap `80→40` (game/reels loops faster), open app wait `1400→1050`.
  - `AgentRunner.statusJson` me `fast: true`; Agent tab step line par `FAST` + `LIVE MIRROR` tag.
- **Phone APK 0.32.3 (code 19; 484,651 bytes; same signing key → 0.31.x/0.32.x in-place update):** `ScreenStreamer` 0.39 fields (`autoWant`, `autoOwned`, `autoSince`, `mirrorLock`), `taskStart`/`taskEnd`/`isMirroring`, `acquireMirrorLock`/`releaseMirrorLock` (`Deep:mirror`), frame payload `mirror=true` while auto-owned, response `source` ownership handling; `AgentRunner` `ScreenStreamer.taskStart(ctx)` + `taskEnd(ctx)` on every terminal path; fast pacing. Phone page `agentMirrorPill` + Live Task Mirror hint; `vani/phone.py` server `mirror`/`mirror_since` + source `phone_task` + `on_mirror` callback (Worker `_phone_mirror_notice`); portal-v21 (SW `deep-portal-v21`).
- **Tests:** naya `tests/test_deep_043.py` (**8 tests:** version 0.39.0 + APK 0.32.3/19/dex/source markers; ScreenStreamer task mirror + fast runner source; phone server task-mirror flow/callback/ownership/stale-frame; manual local start not mirror; live portal snapshot/UI/sw; Worker mirror notice throttle; non-blocking tunnel DNS probe `public_phone_url`; android status clean + 53 features). `tests/live_portal_e2e.py` me 2 naye checks (Live task mirror metadata/hint + phone Agent tab Task mirror hint) → **87 E2E checks**. Timing marker tests (`test_deep_032/033`) updated; all version/APK literals 0.39.0 / 0.32.3 / 19 / 484651; portal-v20 → portal-v21.
- **Verified (is release par):** offline pytest **813 passed** · UI smoke **PASS** · live portal E2E **87/87** (0 failed, no console errors) · live app **0.39.0 / portal-v21**, boot 13.3 s to ready, exact greeting, features 49/53, 0 fatal/Traceback · phone `/api/ping` → APK **0.32.3/19** 484,651 bytes sha `7edf5e31f08fe5a2` · phone page mirror/fast markers True · `/api/portal` fast (0.3–1.1 s) even with Quick Tunnel DNS unreachable (health probe runs in a daemon thread — dashboard kabhi block nahi hota).
- **APK 0.32.3:** `assets/DeepPhone.apk` **484,651 bytes**, SHA-256 `7EDF5E31F08FE5A206A87D938F9544EED9939401E73D1F6FE02A06439F98504A`.
- **Android 14 emulator (deep26 x86_64):** APK 0.32.3/19 installed (`versionName=0.32.3 versionCode=19`), MainActivity launched, 0 FATAL; dex me `taskStart/taskEnd/autoOwned/Deep:mirror/isMirroring/phone_task` present. Full auto-mirror runtime test (paired emulator + live task) software emulator par Accessibility service start timeout (slow emulator; GMS bhi timeout) ki wajah se complete nahi hua — mirror flow phone-server/live-portal/unit tests me verified (task-mirror flow, ownership, stale frame, callbacks, non-blocking DNS).
- **Honest limits:** Live Task Mirror tabhi chalta hai jab phone paired ho, Accessibility + Android 11+ screenshot support ho, aur PC dashboard khula ho (auto-switch open dashboard par hota hai; Windows notification bhi aata hai). Mirror ke dauran screen on rehti hai (battery zyada lag sakti hai); mirror band karna ho to dashboard Stop ya task Stop karo — phir screen-off task behavior wapas. Fast mode delays ~40% kam kiye hain; bahut slow/older phones par settle time kam pad sakta hai (agar mis-tap ho to task dobara/confirm se theek hota hai; manual watch/task stop available). Realme/other physical phone par 0.32.3 live mirror runtime abhi verify karna baaki hai. Cloudflare Quick Tunnel flaky ho sakta hai; LAN primary hai aur dashboard ab tunnel DNS se block nahi hota.

## New in 0.38.0 (Best-in-the-world long tasks — crash-proof checkpoint + auto-resume on PC & phone): PC task journal har step ke baad checkpoint, crash/restart par auto-resume (3 tries, 24h) + dashboard/voice/API se manual Resume/Discard; phone APK 0.32.2 (18) interrupted task notice + Resume/Discard + same-session continue; 53 features, portal-v20

- **Aapki baat:** “Aur best in the world banade isko.” — ab sabse lambi, unlimited task bhi **Deep/PC crash ya restart hone par wahin se continue** hoti hai (PC + phone).
- **PC crash-proof task journal (`vani/task_journal.py`):**
  - Har AI task ka checkpoint **har completed step ke baad** `%LOCALAPPDATA%\Vani\tasks\<id>.json` me atomic write (tmp + replace) hota hai — local only, kabhi upload/commit nahi. Messages me se screenshot base64 `[screenshot omitted]` ban jata hai aur text capped (4000 chars); API payload me messages kabhi nahi jaate.
  - App boot par stale `queued`/`running`/`resuming` records **`interrupted`** ho jaate hain. Auto-resume **`VANI_TASK_RESUME_MAX=3`** tries tak, **`VANI_TASK_RESUME_MAX_AGE_H=24`** ghante ke andar; manual Resume cap ke baad bhi hamesha chalta hai. **Stop** checkpoint ko turant `stopped` mark karta hai — ruka hua task kabhi resurrect nahi hota. Terminal records immutable; discard + prune (60 files / 7 din).
  - `Agent.run`: naya `on_checkpoint` hook step ke baad + final status (done/stopped/timeout); `resume_state` saved messages se **usi step se aage** continue karta hai (system prompt duplicate nahi, `[resumed after Deep restarted at step N …]` note, failed/unverified/mode/app memory restore). Naya default behavior normal tasks ke liye waise hi.
  - `Worker`: `_enqueue_agent_task` har task ka journal banata hai; `_task_thread` running → done/stopped/failed finalize karta hai; `_queue_resume_on_boot` app ready hone ke baad interrupted tasks queue karta hai; Stop par checkpoint turant stopped. Voice/typed commands: **“resume interrupted task”**, “resume my last task”, “adhura task resume karo”, **“show interrupted tasks”**, **“discard interrupted task”** / “adhura task hatao”.
  - Feature flag **`task_resume`** (`VANI_TASK_RESUME`, default ON); `.env.example` me `VANI_TASK_RESUME=true`, `VANI_TASK_RESUME_MAX=3`, `VANI_TASK_RESUME_MAX_AGE_H=24`. **Features 52 → 53**.
- **Dashboard portal-v20 (SW `deep-portal-v20`):**
  - Overview me naya **“Crash-proof task resume”** card (`#resumeCard`, `#resumePill`, `#resumeBox`, `#resumeMsg`): interrupted tasks list (command, step, auto tries, time), per-task **▶ Resume / Discard**, **Resume all / Discard all**, auto-resume stats, recent checkpoints.
  - `POST /api/portal/task-resume` actions `status | resume | resume_all | discard | discard_all` (manual resume queues with manual flag); `/api/portal` snapshot me `task_resume` (counts + public records only, no messages); audit events; A–Z index me Resume/List interrupted commands. Phone agent card resumable phone task dikhata hai.
- **Phone APK 0.32.2 (code 18; same signing key → 0.31.x/0.32.0/0.32.1 se in-place update):**
  - `AgentRunner`: active task record prefs `agent_task_resume` (goal, session, steps, updated) task start / har step / confirm / heartbeat par save; done/error/stop/cancel par clear. `resumableRecord` 24h tak interrupted task offer karta hai; **`resumeTask(ctx)`** wahi session + step se `startTaskInternal` chalata hai (server 24h session continue karta hai; local fast brain sirf fresh task par), `discardResumable(ctx)` hata deta hai; `statusJson` + `/api/agent/status` me `resumable` / `resume_available`.
  - Idle notification: **“Deep Agent — task adhura tha (step N)”** + **▶ Resume / Discard** actions (`AGENT_RESUME` / `AGENT_DISCARD` receiver); `MainActivity` JS bridge `agentResume()` / `agentDiscard()`; phone Agent tab me **Adhura task** box (`#agentResumeBox`, `#agentResumeBtn`, `#agentDiscardBtn`) with Resume task/Discard.
  - Server `android_agent.update_status` sanitized `resumable` {goal, steps, age_s} store karta hai (active heartbeat par clear).
- **Tests:** naya `tests/test_deep_042.py` (**9 tests:** task journal atomic/boot/caps/stale/discard/terminal; Agent per-step checkpoint + resume from saved messages without system duplication; stop; Worker journal lifecycle + auto/manual resume past cap + Stop cancels checkpoint + voice commands; live portal task_resume API/card; feature flag + parser; version 0.38.0 + APK 0.32.2/18 dex/source markers; server `resumable` roundtrip). `tests/live_portal_e2e.py` me 2 naye checks (resume card + API status) → **85 E2E checks**. Version literals bumped 0.37.1 → 0.38.0; feature counts 52 → 53; portal-v19 → portal-v20.
- **Verified** (is release par): offline pytest **805 passed** · UI smoke **PASS** · live portal E2E **85/85** (0 failed, no console errors) · live app 0.38.0 / portal-v20, boot 12.13 s, exact greeting, `task_minutes=0`, `task_resume.enabled=true`, `features 49/53`, 0 fatal/Traceback · phone `/api/ping` → APK **0.32.2/18** 480,555 bytes sha `3555c838562cd3c3` · phone page me `agentResumeBox` / `agentResumeBtn` markers · live `/api/portal/task-resume` status ok.
- **APK 0.32.2:** `assets/DeepPhone.apk` **480,555 bytes**, SHA-256 `3555C838562CD3C3EA67D88509D1A079664CC0A0D1C1B963054CB7E8BF7B4DEC`.
- **Android 14 emulator runtime (deep26 x86_64, APK 0.32.2/18):** `adb install -r --no-incremental` OK; `versionName=0.32.2 versionCode=18`; MainActivity launched, no FATAL; Accessibility service connected (`DeepAgent: Accessibility service connected`). Seeded `agent_task_resume` record (goal “Reels chalao 10 baar”, step 7) → notification id 47211 with **2 actions** `"▶ Resume"` / `"Discard"`, title `"Deep Agent — task adhura tha (step 7)"`, text `"Reels chalao 10 baar · Resume dabao ya discard karo"`. Broadcast `com.deep.phone.AGENT_RESUME` → logcat `DeepAgent: Resume task: Reels chalao 10 baar (step 7)` → `DeepAgent: Task resume step 7: Reels chalao 10 baar` → keep-alive FGS started → expected error `PC brain error: Phone paired nahi hai` (emulator not paired with PC) → active record cleared, history recorded `error step 7`; `AGENT_DISCARD` cleared `agent_task_resume`; 0 FATAL EXCEPTION/AndroidRuntime crash.
- **Honest limits:** auto-resume **last completed step** se chalta hai — crash ke waqt adhura chal raha step dobara ho sakta hai (jaise wahi tap/click); safety confirmations, owner lock, blocked apps aur budget rules waise hi lagte hain. Checkpoint me task ki apni conversation local disk par hoti hai (screenshots stripped; `%LOCALAPPDATA%\Vani\tasks` private hai, Discard se hat jata hai). 3 auto tries / 24h ke baad manual Resume chahiye. Phone par process kill ke baad Resume tabhi milega jab app/OS ne record save kiya ho (har step/heartbeat par); OEM force-kill whitelist phir bhi zaroori hai. Realme par 0.32.2 ka actual crash→resume abhi real device par verify karna baaki hai (emulator runtime + unit tests verified).

## New in 0.37.1 (No time limit at all — jab tak task poora/Stop): PC `VANI_TASK_MINUTES=0` default (no step cap, no deadline), phone APK 0.32.1 (17) runs till complete/Stop — keep-alive service ab **no timeout**; elapsed-time notification; wake locks unlimited

- **Aapki baat:** “120 limit nahi hai, limit yeh hai ki jab tak task pura na ho jaaye.”
- **PC (`vani/config.py`, `vani/agent.py`, `.env.example`, local `.env`):**
  - `VANI_TASK_MINUTES` default **0** = **koi time limit nahi** — task tab tak chalta hai jab tak **complete** na
    ho ya **Stop** na karo. `>0` sirf optional owner-set deadline hai (e.g. 120 = 2h, test me verify).
  - Unlimited mode me `max_steps` bhi ignore hota hai (koi step-count cap nahi); long-task checkpoints
    15/35/60/90/125 + har 30 steps; finish/Stop/budget-cap(agar owner ne lagaya ho) par hi rukta hai. Local `.env`
    budgets `0/0` (unlimited) aur `VANI_TASK_MINUTES=0`.
  - Prompts: “Keep working until the task is COMPLETE or the user presses Stop — NO step-count cap and NO time
    limit by default.”
- **Phone APK 0.32.1 (code 17; same signing key → 0.31.x/0.32.0 se in-place update):**
  - `AgentRunner` me `MAX_TASK_MS` / `taskDeadlineMs` / “2 ghante ka time poora” checks **hata diye** — `while
    (gen == runGen && !stopRequested)` sirf complete/Stop/error par rukta hai; koi 120-minute hard stop nahi.
  - Server `android_agent.py`: `MAX_TASK_SECONDS` + timeout guard hata diya; response `max_steps: 0`,
    `unlimited: true`, `time_limit_s: 0`; session TTL 24h; prompt “NO step-count cap and NO time limit”.
  - `DeepKeepAliveService`: ab **koi deadline nahi** — `PARTIAL_WAKE_LOCK` + `WIFI_MODE_FULL_HIGH_PERF` locks
    bina timeout ke `acquire()` (task/Stop par release); notification me **elapsed time** `h:mm:ss chal raha hai`
    + Stop, text “Jab tak task poora na ho / Stop — screen off par bhi chalega”. `WakeManager.holdScreen(ctx)` aur
    CPU fallback bhi no-timeout acquire; per-action screen wake (25s) + Swipe/None keyguard dismiss pehle jaisa.
  - Phone Agent tab hint: “Long task (jab tak task poora na ho / Stop) — koi time limit nahi”.
- **Tests:** updated `tests/test_deep_041.py` (6 tests: 0.37.1 + APK 0.32.1/17/dex+manifest markers; Java no
  MAX_TASK_MS/taskDeadlineMs + keepalive/elapsed/acquire markers; server no MAX_STEPS/MAX_TASK_SECONDS, unlimited
  response even for a 5-day-old session; config `VANI_TASK_MINUTES=0` + unlimited budgets + default PC unlimited
  time mode (6 steps despite max_steps=2) + optional explicit deadline timeout). All version/APK literals bumped.
- **Verified:** offline pytest **796 passed** · UI smoke **PASS** · live E2E **83/83** · live portal `0.37.1`,
  `task_minutes=0`, budgets 0/0, 0 fatal; phone server `/api/ping` APK **0.32.1/17** 480,555 bytes.
- **Honest limits:** “no limit” ka matlab hai jab tak task complete/Stop; agar site/login/CAPTCHA block kare to
  agent wajah batakar ruk sakta hai (ya galat repeat par honest stop); API kharcha bina budget cap ke badh sakta
  hai. Phone: Swipe/None lock + Battery unrestricted + OEM Auto-launch/background chahiye; PIN/pattern secure lock
  aur physically-off taps without root possible nahi. Realme par 0.32.1 update + multi-hour screen-off run real
  phone par verify karna baaki hai (emulator par 0.32.0 keepalive/wake verify hua tha).

## New in 0.37.0 (No budget / 2-hour long runs + phone screen-off keep-alive): PC task deadline 120 min (koi step cap nahi), phone APK 0.32.0 (16) foreground keep-alive + CPU/Wi-Fi wake locks + auto-wake on action (Swipe/None lock) + battery-unrestricted setup

- **Aapki baat:** “Koi budget nahi, bas kaam poora — chahe phone ka access 2 ghanta lena ho, chahe phone ki screen on
  ho ya off; off me bhi chale aur saare task kare.”
- **PC long-run mode (`vani/agent.py`, `vani/config.py`, `vani/app.py`, `.env.example`):**
  - Naya `VANI_TASK_MINUTES=120` (2 ghante; `0` = jab tak kaam poora ya Stop na ho). Time-limited mode me
    **step-count cap hi nahi** — `max_steps` ignore hota hai, task finish / Stop / deadline / (agar owner ne cap
    lagaya ho to) budget tak chalta hai. Fixed-budget/test mode ka purana auto-extension waise hi hai.
  - Budget local `.env` me **unlimited** (`VANI_DAILY_BUDGET=0`, `VANI_HOURLY_BUDGET=0`); usage logging chalu rehti
    hai. Iska matlab 2 ghante me API kharcha ho sakta hai — Stop (Ctrl+Alt+X / Stop button / task stop) har waqt
    kaam karta hai; safety confirm/blocked apps waise hi.
  - Long-task checkpoints ab 15/35/60/90/125 aur uske baad har 30 steps par; deadline par honest summary.
- **Phone 2-hour keep-alive + screen-off (APK 0.32.0, code 16; same signing key → 0.31.0 se in-place self-update):**
  - `AgentRunner` me `MAX_STEPS=40` hata diya — ab **2 ghante ka deadline (`MAX_TASK_MS = 2h`)**; server
    `android_agent.py` me bhi `MAX_STEPS` ki jagah `MAX_TASK_SECONDS=7200` + timeout guard (`remaining_s`,
    `task_seconds`, `max_steps: 0`).
  - Naya **`DeepKeepAliveService`** (foreground service `specialUse`): ongoing notification me remaining time
    (`h:mm:ss bacha`) + **Stop** action; `PARTIAL_WAKE_LOCK` (CPU) + `WIFI_MODE_FULL_HIGH_PERF` (network) 2h+ tak;
    `START_STICKY`; task khatam/Stop par service + locks release. Background FGS start block ho to direct CPU wake
    lock fallback.
  - **`WakeManager` + `WakeActivity`:** screen off ho to action se pehle display `ACQUIRE_CAUSES_WAKEUP` se wake
    hoti hai aur Swipe/None lock `WakeActivity` (`setShowWhenLocked`, `setTurnScreenOn`,
    `requestDismissKeyguard`) se dismiss hota hai; long waits me screen off reh sakti hai, agla step khud wake karta
    hai. Active local loops (reels/game macro) me `holdScreen` screen ko interactive rakhta hai.
  - **Honest Android limit:** PIN/pattern/password wala secure lock (ya physical screen off + taps bina root)
    Android automation se unlock/operate nahi hota. Screen-off mode ke liye lock **Swipe/None** rakho; nahi to
    agent saaf bata kar ruk jayega (“Phone lock khula nahi (PIN/pattern)…”). True physical-off taps ke liye
    root/Shizuku chahiye (default nahi).
  - Setup: phone Agent tab me naya **Battery: unrestricted → Allow** button/pill (`ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS`),
    saath me Realme/ColorOS me **Auto-launch ON + Allow background activity + recents lock**; 2h tak screen-off
    tasks ke liye ye zaroori hai. Long task start hote hi foreground notification “Phone task · 1:59:xx bacha”
    dikhti hai; Stop dabao to turant rukta hai.
- **Tests:** naya `tests/test_deep_041.py` (6 tests: 0.37.0 + APK 0.32.0/16/480555/dex+manifest markers;
  keep-alive/WakeManager/WakeActivity/MainActivity/battery UI source markers; server time-limit rule 7200s +
  timeout response; config `VANI_TASK_MINUTES=120` + unlimited budget defaults; PC time-mode runs 6 steps despite
  max_steps=2; honest timeout at short deadline). Existing tests bumped to 0.37.0 / APK 0.32.0 (16).
- **Verified:** offline pytest **796 passed** · UI smoke **PASS** · live E2E **83/83** · live portal `0.37.0`;
  live config `max_steps`/`task_minutes=120`; phone server `/api/ping` APK **0.32.0/16** 480,555 bytes.
- **Honest limits:** unlimited budget = real API spend ho sakta hai 2h me (koi cap nahi; Stop/2h deadline hai).
  Phone secure lock (PIN/pattern) ke saath screen-off auto-unlock possible nahi — Swipe/None lock chahiye; OEM
  battery saver Realme/ColorOS me manually unrestricted/auto-launch karna padega. Emulator par foreground
  keep-alive service + notification verify hua; real phone par 2h screen-off run aapke phone par test karna hoga.
  Drag-drop-only file uploaders pehle jaise manual Attach step maang sakte hain.

## New in 0.36.0 (Long comprehensive tasks + casual speak-less/do-more voice): 80-step budget with auto-extension, `wait` / `upload_file` tools, full multi-stage chain in ONE task; Live voice/phone planner ab formal “aap/ji/boliye/Theek hai” nahi bolte; APK 0.31.0 (15) unchanged

- **Aapki baat:** “agent should do long task … first open Chrome search almarena then switch to agent mode and write
  find a research paper and when the output is ready download the file and then send the file to my contact … not
  for single task like open YouTube” + “when I say hello it says theek hai han ji vo … formal language, speakless
  and do more”.
- **Long PC agent tasks (`vani/agent.py`, `vani/config.py`, `.env.example`):**
  - Default `VANI_MAX_STEPS` **25 → 80** (owner `.env` bhi 80). Agent ab **auto-extend** karta hai: 80 steps ke baad
    bhi agar kaam adhura hai aur agent stuck/repeat nahi kar raha to budget **2x (160)** tak badh jata hai. Purana
    step-12 “Finish within the next few steps” nudge hata diya; ab steps 15/35/60/90/125 par **long-task checkpoint**
    milta hai: har stage complete karo, `wait` use karo, result verify karo, file ke liye `find_files` + `upload_file`.
  - Naya **`wait`** tool: `seconds` (0.2–60; optional `for_text` har 0.5 s visible text poll karta hai) — AI page
    generate/upload/download hone ka intezaar, phir state read.
  - Naya **`upload_file`** tool: local file ko page ke `<input type=file>` par attach karta hai. Everyday Chrome
    (Deep Bridge) me CDP `DOM.setFileInputFiles` (+ `DOM.enable`, `Runtime.releaseObject`; hidden inputs par bhi
    chalta hai), separate Chromium fallback me Playwright `set_input_files`. File missing ho to clear error;
    input na mile to “pehle Attach/Upload button dabao, phir retry karo”. Downloaded file ka full path `find_files`
    se milta hai (Downloads/Desktop/Documents… newest first).
  - Prompts (`SYSTEM_PROMPT`, `BROWSER_PROMPT`): **LONG TASK = ONE JOB** — chain ke saare stages in order karo
    (open Chrome → search site → **Agent mode** switch → research paper write/find → output ready hone tak wait →
    download → named contact ko attach + send), pehle page par rukna nahi; named contact ka exact naam use karo aur
    Send se pehle recipient/file verify karo. `wait`/`upload_file` browser/advanced tools me load hote hain;
    `load_browser_tools` message updated; `wait` repeat-safe hai.
  - Finish/say style: casual Hinglish, ek chhoti line, no formal aap/ji/boliye/karoon, no “Theek hai/Han ji/Vo/Okay”
    filler, no step narration.
- **Live voice + reply language + phone planner (speak less, do more):**
  - `vani/conversation.py` SYSTEM: casual blunt Hinglish (tu/tum, never formal aap/ji/boliye/karoon/dijiye), 1 short
    line (2–8 words), **“Theek hai / Han ji / Vo / Okay / Sure” se shuru karna band**, greeting “Hello” → sirf
    **“Hi, bolo.”**; gaana/abuse/others ki baat par **bilkul silent** (no socializing). Long chain ko **ek hi
    `start_task`** me poora English instruction + `user_words` exact bhejo — sites, Agent-mode step, file type,
    task details aur contact ka naam preserve karo; split/shorten/drop mat karo. Start ke baad sirf “Chalu hai.” type
    2–4 words; finish result ek chhoti line. Few-shot examples + “DO MORE, TALK LESS” added; task finished hone par
    result line, permission par hi sawal.
  - `vani/language.py`: auto/hinglish/hindi/english instructions updated — casual tu/tum, ONE short sentence, no
    formal/bookish Hindi, no filler (“Theek hai/Han ji/Vo/Okay/Sure” → direct answer/result); phone planner prompt
    (`vani/android_agent.py`) bhi casual Hinglish, max ~8 words, “Hi, bolo.”, do more talk less, multi-step tasks
    continue karo. Ye PC-side prompt change hai — **APK 0.31.0 (15) unchanged**, phone update ki zaroorat nahi.
- **Tests:** naya `tests/test_deep_040.py` (6 tests: 0.36.0 + APK unchanged; long-task prompts/tools/tier; casual
  Live/language/phone prompts; `wait` + `upload_file` execution with fake browser; EverydayChrome CDP
  `DOM.setFileInputFiles`; 16-step integration: checkpoint at 15 + budget auto-extension + finish). Version literals
  bumped to 0.36.0; all earlier tests retained.
- **Verified:** offline pytest **790 passed** · UI smoke **PASS** · live E2E **83/83** · live portal `0.36.0`, 0 fatal.
  Installer rebuilt (`dist\DeepSetup.exe`).
- **Honest limits:** Real website chains (Almarena/Agent-mode site, WhatsApp Web attachment/send) site ke login,
  DOM aur contact par depend karte hain — is release me tools + long-task loop live PC par verify hue, par kisi
  specific third-party site par end-to-end paper→download→WhatsApp send tabhi hoga jab aap us site me logged-in ho
  aur login/CAPTCHA ke waqt agent aapko wahi step batayega. `upload_file` `<input type=file>` wale pages par chalta
  hai (hidden input bhi); drag-drop-only ya OS file dialog wale custom uploader me pehle Attach button kholna padega.
  Bahut lambi task me zyada model calls/paise lag sakte hain (budget guard + `VANI_MAX_STEPS` se control karo);
  auto-extension ek hi baar 2x tak hota hai. Live voice ki tone Gemini Live prompt par depend karti hai; phone
  speaker/voice tabhi badlega jab PC on + paired ho (warna local voice).

## New in 0.35.0 (Phone voice & mic fix): baar-baar "Theek hai" bolna band, Google voice ka bada full-screen nahi — chhota in-app voice card, aur phone par Deep ki asli Gemini voice; APK 0.31.0 (code 15)

- **Aapki shikayat:** “Yeh baar baar theek ho kyu bolta hai + Google voice pura bada khulta jab tap karta hoon aur
  awaaz bhi bahut gandi hai iski.” Teen alag problems thi, teeno fix:
  1. **“Theek hai” repeat** — `AgentRunner` har task ke start par `Theek hai. <goal>` / “Theek hai, shuru karta
     hoon.” bolta tha. 0.35.0 me ye start announcement hata di gayi: agent kaam chupchap karta hai aur **sirf final
     jawab ek baar** bolta hai (confirm/error/stop alag). “badbada mat” quiet mode pehle jaisa.
  2. **Google voice full-screen** — bubble / quick panel / notification / phone page ke **Bol** button pehle system
     `RecognizerIntent` (Google ka bada voice dialog) kholte the. Ab naya `AgentVoiceActivity` compact bottom voice
     card hai: system `SpeechRecognizer` API direct, live partial text, mic dot pulse, “Rukne par apne aap bhej
     dega”, **Cancel**; `singleTop` + `RECORD_AUDIO` runtime permission (pehli baar Allow), no Google full-screen
     activity. Bubble/notification se aaya text seedha Agent command banta hai; phone page ke Bol buttons text
     WebView ko wapas dete hain (cancel/error message bhi page par dikhta hai).
  3. **Kharab awaaz** — phone ka default Android TTS robotic tha. Ab phone agent ka final jawab **PC ki Deep voice**
     se aata hai: naya `GET /api/phone/tts?text=...` (token-protected) PC par wahi Gemini TTS model/voice/style use
     karta hai jo Deep PC par bolti hai (memory cache ke saath; 600 chars cap; `X-Deep-Voice: gemini`). Phone
     `AudioTrack` se 24 kHz WAV stream karta hai. PC unreachable / key missing / 429 ho to fallback: local TTS me
     high-quality **network voice** (`TextToSpeech.getVoices()` se best en-IN/hi-IN voice, music stream, pitch/rate
     tuned), 15–60 s backoff ke saath. Background threads + speech sequence se purani awaaz turant ruk jaati hai.
- **Tests:** naya `tests/test_deep_039.py` (4 tests: 0.35.0 + APK 0.31.0/15/476459/dex+manifest markers incl. no
  `Theek hai. ` start string + RECORD_AUDIO; voice card source markers + no system Recognizer launch; AgentRunner PC
  voice/fallback markers; `tts_wav` Gemini voice + text cleaning + cache + auto model; `/api/phone/tts` 401/400/200
  WAV/503 flow). Existing APK/version test literals bumped to 0.31.0 (15) / 0.35.0.
- **APK 0.31.0 (code 15):** `assets/DeepPhone.apk` **476,459 bytes**, SHA-256
  `9151d79cad470edbcc2519aea68f89937769fbaff06a0cbb5605fd6d8032cbde` (same signing key → 0.30.3 se in-place
  self-update).
- **Verified:** offline pytest **784 passed** · UI smoke **PASS** · live E2E **83/83** · live portal `0.35.0`, 0
  fatal; live `/api/phone/tts` → 200 `audio/wav` (24 kHz mono, 183 KB, 3.8 s audio; bina token 401); phone server
  `/api/ping` → APK **0.31.0 (15)** 476,459 bytes SHA `9151d79c…`. **Real-phone 0.31.0 self-update / voice card
  real phone par abhi confirm nahi hua** — restart ke baad phone ne poll nahi kiya; Deep Phone app kholo (ya LAN QR se
  re-pair karo) to PC-pushed update + naya voice test ho jayega.
- **Honest limits:** PC voice ke liye PC on + paired hona chahiye (warna local TTS fallback, jo thoda robotic ho
  sakta hai); Gemini TTS 429/network fail par bhi local fallback. Speech recognizer Google speech service use karta
  hai (online recognition; net na ho to error message + keyboard mic). Keyboard ke apne mic key ka UI keyboard
  control karta hai — Deep ke Bol buttons ab compact card kholte hain. OEM phones par speech service/voice availability
  alag ho sakti hai; pehli baar mic permission allow karna hoga.

## New in 0.34.4 (QR pairing fix — dashboard ab dead public-tunnel QR nahi deta): LAN QR primary, public QR sirf verified healthy tunnel par, stale Cloudflare Quick Tunnel re-check + Restart

- **Aapki baat:** “App download ho rahi but link nahi kar raha QR ko.” Live diagnosis: cloudflared 10+ ghante se chal
  raha tha aur dashboard `tunnel.health=ok` boot-time cached tha, par `incidence-…trycloudflare.com` hostname DNS me
  resolve hona band ho gaya tha. Dashboard QR stale public URL encode kar raha tha (decoded QR = dead host), isliye
  phone app/WebView connect nahi kar pa raha tha — APK download alag se (GitHub/APK link) ho rahi thi.
- **Fix (server + dashboard; APK 0.30.3 / code 14 unchanged — phone app update nahi chahiye):**
  - **`tunnel.refresh_health()`** (`vani/tunnel.py`): running tunnel ka public URL use karne se pehle DNS + HTTPS
    `/api/ping` se re-verify hota hai (15 s cache, non-blocking probe lock, dead cloudflared process bhi detect).
    Fail hone par `health=unreachable`, `dns_ok=false`, `public_ok=false`; recover hone par wapas `ok`.
  - **`live.public_phone_url()`**: public pairing link sirf freshly verified `state=running` + `health=ok` par deta
    hai. Warna `remote.public_url=""` aur snapshot stale `ok` report nahi karta.
  - **QR endpoint (`/api/portal/qr.png`)**: default `target=phone` ab **LAN-first**
    (`http://<PC-LAN-IP>:47830/?token=…`, same Wi-Fi par hamesha khulta hai); `target=phone_public` sirf verified
    healthy tunnel par (warna 404). Dashboard ab **do QR** dikhata hai: **Same Wi-Fi (LAN)** (primary) + **From
    anywhere (HTTPS)** (sirf healthy tunnel par); tunnel down ho to amber warning “Public tunnel reachable nahi hai —
    Restart remote access dabao ya LAN QR use karo.”
  - **Buttons/links:** **Open Phone App (Wi-Fi)**, **Copy LAN link**, alag **Open public link** / **Copy public link**
    (sirf healthy tunnel par); header link LAN-first. Steps me LAN QR, public QR aur manual link paste guidance.
  - **Restart remote access:** tunnel `unreachable` ho to button “Restart remote access” ban jata hai; `POST
    /api/portal/remote-access {"action":"start"}` stale tunnel ko stop karke naya cloudflared start karta hai (fresh
    URL). Healthy running tunnel par pehle jaisa idempotent “already ON”. Status pill: `tunnel down` / `ON —
    checking…` / `ON — public HTTPS`.
- **Tests:** new `tests/test_deep_038.py` (3 tests: 0.34.4/installer, `refresh_health` stale→unreachable→recover +
  dead process + cache, portal/QR integration: stale public → LAN-only QR + public 404, healthy → LAN + public, restart
  → fresh tunnel URL; HTML markers). Full offline suite **779 passed**; UI smoke PASS; live E2E 83/83.
- **Live verify:** restart ke baad portal `0.34.4`, QR decode LAN URL + (fresh healthy tunnel par) public QR; stale
  tunnel par public URL blank + `health=unreachable`. Owner ke PC par LAN URL `http://192.168.1.15:47830/?token=…`
  same Wi-Fi phone se turant khulta hai.
- **Honest limit:** phone aur PC alag Wi-Fi/hotspot par hon ya AP/client isolation on ho to LAN QR kaam nahi karega —
  tab public tunnel healthy hona chahiye (Restart dabao) ya same Wi-Fi par aao. Native app me manual paste / Android
  “Paste” button fallback hamesha hai.

## New in 0.34.3 (Phone self-update — PC se APK push, baar-baar manual update nahi): naya APK PC par rakho, phone khud download karke install kar leta hai; APK 0.30.3 (code 14)

- **Aapki baat:** “Purane apk mai update deke push kar baar baar update nhi karunga mai.” Android bina app ke andar updater code
  ke doosri app ka APK silently install nahi kar sakta — isliye **ek aakhri manual install** (0.30.3) chahiye. Uske baad har
  naya APK PC se **push** hota hai: phone khud download, verify aur install karta hai.
- **Kaise chalta hai (APK 0.30.3):**
  - Phone ka idle poll ab `app_version` + `app_code` bhejta hai. PC (`/api/phone/screen/poll`) jab bhi apne
    `assets/DeepPhone.apk` ka `versionCode` phone se naya dekhta hai → response me `update {version_name, version_code,
    sha256, size, url:/app.apk, auto:true}` bhejta hai. Manual push: `POST /api/phone/update/push` (token) / purane APK
    (jo app_code nahi bhejte) ke liye bhi push flag.
  - Naya `SelfUpdater.java`: `<base>/app.apk` download → size + SHA-256 verify → Android `PackageInstaller` session
    (full install) → `UpdateResultReceiver` status handle karta hai; update available hone par notification bhi.
  - **Auto-confirm:** `DeepAgentService` me install watchdog + accessibility event hook `packageinstaller` window ke
    “Update/Install” button ko dhoondh kar gesture tap + ACTION_CLICK karta hai (system dialog ka “Update” dabana nahi padta).
    Iske liye `accessibility_service_config.xml` me `android:isAccessibilityTool="true"` (Android 14 ka
    `accessibilityDataSensitive` installer button sirf accessibility-tool services ko dikhta hai) aur
    `DeepAgentService` ka instance-fix (service rebind hone par bhi current instance use hota hai).
  - **“Install unknown apps” permission** (`REQUEST_INSTALL_PACKAGES`): pehli baar Deep ko allow karna hoga (app khud
    Settings page khol deta hai; phone page par “Update now” button + status). Cancel/fail par 15 min ka backoff taaki
    baar-baar popup na aaye; naya version aate hi reset.
  - Phone page (More → App & updates) me native app ke liye **⬆ Update now** button + live status; purane APK par
    pehle jaisa Download link. Bridge: `DeepApp.updateStatus/updateInstall/updateOpenPermission`; `/api/phone/update-info`
    endpoint; phone SW `deep-phone-v9`.
- **Emulator par verify (Android 14 `deep26`, x86_64):** 0.30.3 (code 14) install karke paired test server (47999) se
  naya test APK **0.30.4-test (code 15)** serve kiya — app ne khud poll kiya → 472,363 bytes download → SHA-256 ok →
  PackageInstaller session → system dialog “Do you want to update this app?” → DeepAgentService ne “Update” button
  (881,1358) auto-tap kiya → `INSTALL_SUCCEEDED` → installed code **15** → naya app process wapas connect hokar
  `app_code=15` ke saath poll karne laga (`update_pending=false`). Do lagataar runs bina kisi manual tap ke PASS
  (doosra run: 14 → 15 sirf ~6 s me).
- **APK 0.30.3 (code 14):** `assets/DeepPhone.apk` **472,363 bytes**, SHA-256
  `e35e68349fd4ac0b1e8f01bf53e2a90fafbf27019e472a5454c2c7519b1107c7`. Vani `0.34.3`; features 52, portal-v19.
- **Tests:** new `tests/test_deep_037.py` (6 tests: 0.34.3 + APK 0.30.3/14/dex+manifest markers, SelfUpdater/bridge/
  watchdog source checks incl. `isAccessibilityTool`, update payload/status logic, phone server update endpoints flow
  (poll newer/current, push, 401, /app.apk), phone page Update-now UI + SW v9, `/api/ping` 0.30.3/14). Offline suite
  **776 passed**; E2E 83.
- **Honest limits:** **abhi ek baar** APK 0.30.3 manually install karna padega (0.30.1 me updater code hi nahi hai).
  Uske baad APK updates automatic: PC par naya APK rakhne ke baad phone (Deep app/DeepAgentService zinda + paired) agle
  ~2 s poll me khud utha lega. Pehli baar “Install unknown apps” allow karna hoga (ek toggle). Kuch OEM installer
  dialogs accessibility auto-tap block karte hain — tab system “Update” dialog par ek tap chahiye ho sakta hai (download
  + dialog khulna automatic hi rahega). Web/phone page, PC brain rules, prompts — ye server-side hain, inke liye APK
  update nahi chahiye. Phone band/offline ho to update agle connect par aayega.

## New in 0.34.2 (No badbada + fast local game auto-play): PC brain step-by-step nahi bolta, “badbada mat” = chup, “game khelo / Clash Royale khelo 1 ghanta” saved macro ko phone par hi silent loop me chalata hai; APK 0.30.2 (code 13)

- **Problem (aapke phone ke live logs se):** “Meri Baat Sun Le start kar aur badbada mat aur game khel bus” aur “is game
  ko Shuru se khel … start per click kar” jaise goals PC-brain **LLM planner** par ja rahe the — har step me screenshot
  upload + LLM call (4–8 s) aur LLM ka chatty `say` har step par phone bolta tha (“Game shuru karne ke liye 'AUTO PLAY'
  button dabaya hai!”). Isliye slow + badbada + galat taps.
- **Server fix (turant, purane APK par bhi):** `android_agent` ka LLM prompt ab **“Be QUIET while working”** — intermediate
  steps me `say` khali, sirf final me ek chhoti line; “Never invent buttons”; games ke liye seedha Game tap picker wala
  message. `brain_step` LLM ke intermediate `say` strip karta hai (final ≤180 chars). Naya fast rule: game-play goals
  (“game khelo”, “auto play karo”, “Clash Royale khelo”, “… khel … start”) par **LLM call hi nahi** — turant 1-line
  guidance: pehle 🎯 Game tap picker se buttons record karo, phir “game khelo” bolo. Play Store/download/install goals
  is rule se bahar (pehle jaisa deep-link/LLM).
- **APK 0.30.2 (code 13):**
  - PC-brain loop me har step ka `speak(say)` **hata diya** (sirf log); final answer ek baar bolta hai (≤200 chars).
  - **Quiet mode:** goal me `badbada / bakwas / chup / shant / quiet / mat bol / bolna mat / no talk` ho to task ke routine
    bolna band (start ack, intermediate, final) — confirm prompt/error sirf forced (`speakForce`), “Rok diya.” bhi quiet.
  - **Local game auto-play (`LocalBrain.parseGameplay` + `AgentRunner.runGameplay`):** “game khelo”, “auto play karo”,
    “game start karo”, “Clash Royale khelo”, “Clash Royale khelo 1 ghanta”, “clash of clans khelo 5 minute”,
    “game khelo 30 second” → `gameplay` step (app hint: coc / clash royale / bgmi / free fire / subway; duration optional,
    default jab tak stop na karo). App pehle kholta hai, phir saved `agent_last_macro` (tap picker) ko
    `loop: <macro> jab tak main na rokun` / `for N seconds` me wrap karke **phone par hi** chalata hai — PC/LLM/network
    nahi, sirf taps (har tap ka log, koi speech nahi). Rukna: bubble tap / Stop / quick panel. Macro saved na ho to ek
    line: “pehle 🎯 Game tap picker se buttons record karo”. Reels/shorts/scroll/screen-padho/type/download wale goals
    pehle jaise chalte hain (host-JVM parser test se verify).
  - Phone page guardrail hint update; phone SW `deep-phone-v8`.
- **Tests:** new `tests/test_deep_036.py` (6 tests: 0.34.2 + APK 0.30.2/13/dex markers, LocalBrain gameplay source,
  AgentRunner quiet/no-step-speech/gameplay source, android_agent silent-intermediate + game rule + prompt, phone page
  hint + SW v8, `/api/ping` 0.30.2/13). Offline **770 passed**; E2E 83 checks.
- **Honest limits:** real games ke buttons har game/phone me alag hote hain — ek baar 🎯 Game tap picker se record karna
  zaroori hai; uske baad “game khelo” bilkul fast local loop me khelta hai. Visual game-state AI nahi hai (fixed macro
  drift ho sakta hai). PC-brain LLM mode open-ended kaam ke liye hai (4–8 s/step) — ab bolta nahi, par real-time game
  usse nahi khela ja sakta. `Play Store se X download karo` sirf Play Store search kholta hai (auto-install nahi).
  Naya APK 0.30.2 phone me update karna hoga (Deep app → More → App & updates → Download update).

## New in 0.34.1 (openApp multi-launcher fix + COC / Clash Royale play-test): agent plays COC-style & Clash-Royale-style battles end-to-end; APK 0.30.1 (code 12)

- **Fix — `openApp` for apps with several launcher activities (`AgentRunner.java`):** jab app ke paas ek se zyada launcher
  entries hote hain, label-match hone par pehle `getLaunchIntentForPackage(package)` use hota tha jo hamesha package ka
  **default** launcher activity kholta tha. Ab matched `ResolveInfo` ka hi activity explicit
  `setClassName(ri.activityInfo.packageName, ri.activityInfo.name)` se khulta hai (MAIN + CATEGORY_LAUNCHER). Aliases
  (“COC kholo”, “Clash Royale khelo”…) pehle jaise package launch intent hi use karte hain.
- **APK 0.30.1 (code 12):** `assets/DeepPhone.apk` **464,171 bytes**, SHA-256
  `bb081a6b4a78b8aeca71f483b9c2f799cecaa9e36d5278c27b4a01f88b68e177` (same signing key → 0.30.0 ke upar in-place
  update). Vani `0.34.1`; features 52, portal-v19; phone SW `deep-phone-v7`.
- **Real games ka test (honest):** APKPure se Clash of Clans **19.32.21** (1.03 GB APK, x86_64 libs included) aur
  Clash Royale **17.456.261206** (XAPK: base 47.9 MB + arm64-v8a split + 903 MB asset pack) hamare Android 14 x86_64
  emulator par install kiye. Dono **emulator par launch nahi hote**: COC `System.loadLibrary` par crash (`xjsxw.r: 02`
  — Google-version COC emulator par block/crash karta hai), Clash Royale ke paas sirf arm64-v8a `libg.so` hai jo NDK
  translation me SIGSEGV deta hai. User ke phone par yeh games chalte hain, par test ke waqt phone PC se connected
  nahi tha (live portal: agent disconnected, screen_watch listening false) — isliye real-account par COC attack /
  Clash Royale battle abhi test nahi ho paya.
- **Agent play verification (emulator, test-only “GameSim” app):** temp test APK `com.deep.gamesim` (do launcher
  activities “GameSim COC” / “GameSim CR”; full-screen battles: Attack → cards → arena deploy → enemy HP → Victory →
  Battle Again; logcat tag `GameSim`). Deep phone agent (APK 0.30.1, paired to live PC, Accessibility ON, local fast
  mode loop notification quick panel → “▶ Last macro chalte raho” se start) ne khela:
  - **COC-style:** 58 s me **5 battles, 15 deploys, 5 victories**; `AGENT_STOP` ke baad 6 s me 0 events; live portal
    `state: stopped, planner: local`. Phone Live Watch ON ke saath: **4 battles / 12 deploys / 4 victories** aur live PC
    viewer ko **19.5–20 KB JPEG frames (480×1040)** milte rahe (frames 4 → 16 → 29).
  - **Clash-Royale-style:** pehle run me naya bug pakda (openApp ne default COC activity khol di) → fix ke baad
    (APK 0.30.1): **5 battles, 14 deploys, 4 victories** (`cr` logs: Knight/Archers/Giant), stop clean.
- **Tests:** new `tests/test_deep_035.py` (3 tests: 0.34.1 + APK 0.30.1/12/dex markers, openApp matched-activity
  source assertions, `/api/ping` 0.30.1/12). Bulk test updates 0.34.0→0.34.1, 0.30.0→0.30.1, code 11→12.
  Offline suite **764 passed**; live E2E 83 checks.
- **Honest limits:** GameSim hamara test mini-game hai, Supercell ke asli games nahi; asli COC/Clash Royale aapke phone
  par hi chalenge. Agent coordinate/timing macro se khelta hai (tap picker se record karo) — game ka state visually
  nahi samajhta. Test me macro strings prefs me daali gayi thi (wahi LocalBrain loop jo panel/picker use karta hai).
  PC se phone ko task push karne ka channel abhi nahi hai — phone par hi bolo (bubble / Agent tab / quick panel); PC
  Phone Live Watch se live dekh sakta hai. COC/Clash Royale ki automation Supercell ToS ke against ho sakti hai —
  apne risk par, chhote test se shuru karo.

## New in 0.34.0 (Phone Live Watch): bolo “phone ki screen dekhta raho” — PC phone ki screen live dekhta hai, jab tak aap stop na karo

- **Phone Live Watch (naya):** PC par bolo/type karo **“phone ki screen dekhta raho”** (ya “phone ki screen dekho”,
  “phone screen live karo”, “pc ko phone ki screen dikhao”…) → phone apni screen PC par live bhejta hai aur
  Live Dashboard → **Phone tab** par live dikhti hai; **“phone ki screen dekhna band karo”** / “phone screen band karo” /
  panel Stop → band. Status: “phone screen status”.
- **Kaise kaam karta hai:** naya `ScreenStreamer.java` phone app me — idle me har ~2 s PC se sirf chhota poll
  (“watch on hai kya?”), screen data sirf tab jata hai jab watch ON ho. Capture `AccessibilityService.takeScreenshot`
  (Android 11+, koi MediaProjection popup nahi), 480px JPEG q50 frames (`POST /api/phone/screen`), PC par sirf memory me
  (disk par save nahi). Emulator par ~0.5 fps (software rendering), real phone par ~0.7–1 fps expected; frames 5 s se
  fresh hon to “LIVE” pill.
- **Dashboard viewer:** Phone tab ke top par naya **📺 Phone screen — live watch** card — LIVE pill + device/frames/
  last-frame/source, **▶ Start watching phone** / **⏹ Stop watching** buttons, live image (auto-refresh ~800 ms),
  “waiting for phone…” jab phone connected na ho. Dashboard pehle se khula ho to voice command par Phone tab par
  auto-switch (6 s poll); warna browser naye tab me `?phonewatch=<seq>#phone` ke saath khulta hai. Portal **portal-v19**
  (SW `deep-portal-v19`), naye endpoints `GET /api/portal/phone-screen.jpg` + `POST /api/portal/phone-screen`
  `{action: start|stop|status}`.
- **Phone side controls:** Agent tab me naya row — **“PC live watch”** pill + **📺 Screen PC ko bhejo** / **Stop**
  (JS bridge `screenStreamOn/Off/Status`; `agentStatus` me `streaming` + `stream`); notification quick panel me
  **📺 Phone screen stream ON / ⏹ Phone screen stream OFF**; bubble/local voice — “phone ki screen dekhta raho” /
  “phone screen live karo” / “phone screen band karo” / “screen dekhna band karo” (LocalBrain `watch`/`unwatch`).
  Phone se start karne par PC auto watch ON (`source: phone`, `open_seq++`), PC Stop se turant band.
- **Reliability/privacy:** phone idle poll har 2 s (screen off par nahi); PC watch ON → pehla frame ~2–4 s me; PC
  `screen_watch_off()` last frame memory se hata deta hai (`has_frame: false`); band hone ke baad koi frame store nahi
  hota (in-flight frames `watch: false` response se refuse); secure (bank/password) windows Android khud blank/block
  karta hai. Broadcast hooks `com.deep.phone.SCREEN_STREAM_ON/OFF` + LLM tool `phone_screen_watch`
  (start/stop/status) bhi added.
- **APK 0.30.0 (code 11):** `assets/DeepPhone.apk` **464,171 bytes**, SHA-256 `D4C22B01342830AF25C3F154E6DE5C347F00071484937FD8B8EB08F8B68CA83A`, same signing key →
  0.29.0 ke upar in-place update. Vani `0.34.0`; features 52; phone SW `deep-phone-v7`.
- **Tests:** new `tests/test_deep_034.py` (8 tests: version/APK/dex markers, ScreenStreamer + bridge sources, state
  functions, phone server screen endpoints flow incl. token checks & auto-watch, phone.run + quick.parse phrases +
  LLM tool, live portal end-to-end start/frames/stop/204/audit, phone page UI + SW v7, `/api/ping` 0.30.0/11).
  Offline **761 passed**; live E2E **83** checks.
- **Honest limits:** Android 10 aur neeche screenshot support nahi (Android 11+ chahiye). `takeScreenshot` ka Android
  rate limit (~1/sec) — yeh ~1 fps live *watch* hai, 30/60 fps screen mirror nahi (fast games ki motion halki lagegi).
  Banking/secure windows Android khud blank/block karta hai — bypass nahi. Stream sirf aapke bolne par chalta hai;
  phone me Deep app 0.30.0+ chahiye. Idle poll 2 s + dashboard poll 6 s — isliye PC command ke baad pehla frame ~2–4 s
  me aata hai.

## New in 0.33.0 (Game Loops + Bubble 2.0 + Quick Features): ghanton ke game loops, tap picker, iPhone-jaisa punch-hole drag, notification se features panel, APK 0.29.0

- **🎮 Game loops — “jab tak main na rokun” tak:** local fast mode ab poore combo ko ghanton repeat kar sakta hai:
  - `loop 100 times: tap 540 1200; wait 300; tap 700 1500` (count-limited)
  - `loop: <combo> for 60 minutes` / `<combo> 1 ghante tak karo` (time-limited, 1 sec–12 ghante)
  - `loop: <combo> jab tak main na rokun` / `until stopped` / `nonstop` (Stop dabane tak)
  - Combo ke andar `tap x y [N times]`, `swipe x1 y1 x2 y2 [ms] [N times]`, `wait N [ms|s|m|h]`, `open <app>`,
    `back/home/recents` sab chalte hain. Rukne ke liye: **bubble tap**, ya notification/quick panel → **Stop task / loop**
    (loop har sub-step aur wait ke dauraan ~200 ms me stop check karta hai).
  - **Reels duration:** “reels chalao 1 ghanta” / “reels 10 minute chalao jaldi” → 650 ms (fast) ya 1.2 s dwell par
    lagatar scroll (policy wale like/save/skip-ads abhi bhi PC brain par).
- **🎯 Game tap picker (naya, koi coordinate yaad karne ki zaroorat nahi):** Notification par tap → ⚡ quick features
  panel → **🎯 Game tap picker (macro record)** → game ke buttons par order me tap karo (max 16, numbered markers
  dikhte hain) → **Done** → macro (`tap X Y; wait 350; tap …`) `agent_last_macro` me save. Quick panel me hi
  **▶ Last macro chalte raho (jab tak na rokun)** aur **⏱ Last macro 1 ghanta** buttons hain.
- **📱 Bubble 2.0 — iPhone-jaisa punch-hole drag:** bubble ko drag karte waqt wo black camera punch-hole (lens dot +
  ring) jaisa dikhta hai; chhodne par nearest side (left/right) ya screen ke upar-center me **Dynamic Island style
  pill** me dock ho jata hai (prefs `agent_bubble_dock = left|right|island`).
- **🔔 Notification par tap → quick features panel:** Deep Agent notification ka content intent ab broadcast
  `com.deep.phone.AGENT_PANEL` hai jo overlay panel kholta hai: Bolo (voice) · 🎯 Game tap picker · ▶ Last macro
  chalte raho · ⏱ Last macro 1 ghanta · ⏹ Stop task / loop · 🤖 Agent tab kholo · 📱 Refresh / open Deep · ✖ Band karo.
- **Game app aliases:** “COC khelo” / “clash of clans kholo” → `com.supercell.clashofclans`; “Clash Royale khelo” →
  `com.supercell.clashroyale`; BGMI/PUBG, Free Fire, Subway Surfers, Candy Crush, Among Us, Minecraft, COD Mobile,
  Roblox, 8 Ball Pool, Genshin, Pokemon Go, Asphalt, Chess — sab aliases add hue; open verbs me `khelo`/`khel`/`play` bhi.
- **Runner fixes:** loop me reels app sirf ek baar khulta hai (har swipe par relaunch nahi); `wait 350` ab default ms
  hai (pehle galti se 350 s ho jata tha); wait 1 ghante tak stoppable; lamba macro TTS me padha nahi jata (“Theek hai,
  shuru karta hoon.”); swipes/taps local loop me ~0.3–0.5 s per tap combo.
- **APK 0.29.0 (versionCode 10):** `assets/DeepPhone.apk` **460,075 bytes**, SHA-256 `1721ed7d…` (same signing key →
  0.28.0 ke upar in-place update). Vani `0.33.0`; features 52, portal-v18; phone SW `deep-phone-v6`. Agent tab chips:
  `COC kholo`, `Clash Royale`; placeholder + guardrail hint me loops/picker ke examples.
- **Tests:** new `tests/test_deep_033.py` (6 tests: 0.33.0 + APK 0.29.0/10/dex markers, LocalBrain loop/duration/game
  verb sources, runner loop/aliases sources, overlay picker/quick panel/punch-hole sources, phone page + SW v6, `/api/ping`).
  Offline suite **753 passed**; live E2E 82 checks.
- **Emulator runtime verified (Android 14 AVD, 1080×2340):** tap picker overlay recorded 3 taps (300,700 → 700,1200 →
  540,1700) and saved `tap 300 700; wait 350; tap 700 1200; wait 350; tap 540 1700`; quick panel broadcast opened panel;
  ▶ loop ran continuously (~3 taps per 1.05 s) and logged “Loop chal raha hai”; AGENT_STOP → state `stopped`; ⏱ 1 ghanta
  button created `loop: … for 60 minutes` and ran; bubble drag docked `left` then top-center `island`; notification
  shows `contentIntent = broadcast Intent` (AGENT_PANEL).
- **Honest limits:** ye deterministic coordinate/timing macros hain — **visual game AI nahi** (COC ke liye attack
  strategy ya Clash Royale ki card placement AI humne nahi banayi). Aap tap picker se apni taps record karte ho (ya
  coordinates likhte ho), phir Deep unhe loop me milliseconds precision se chalata hai. Game/phone resolution badalne
  par taps dobara record karne pad sakte hain. Bubble ka punch-hole sirf drag ke dauraan dikhne wala visual style hai
  (asli camera cutout nahi). Notification quick panel Deep ki apni notification se khulta hai, Android Quick Settings
  tile nahi.

## New in 0.32.0 (Fast Local Mode + Game Combos): phone par hi instant commands (PC round-trip ke bina), rapid game taps/swipes/combos, tez PC-path timings, APK 0.28.0

- **Phone-local fast brain (`android/.../LocalBrain.java` + `AgentRunner.runLocalFast`):** everyday commands ab
  **PC ke bina, seedha phone par** chalte hain — koi screenshot upload / HTTP round-trip / server wait nahi:
  - **Open app** (“Instagram kholo”, “open settings”), **back/home/recents/notifications**
  - **Tap visible text** (“Wi-Fi tap karo”), **type** (“type hello”), **screen padho** (on-device a11y tree se text)
  - **Fast scroll:** “scroll down 10 times”, “neeche scroll karo 5 baar” (~180 ms swipe + 160 ms gap)
  - **Fast Reels:** “reels chalao 5 baar” → Instagram kholta hai aur 1.2 s dwell se swipe karta hai; “reels chalao 10 baar
    jaldi/fast” → 0.65 s dwell. (Like/save/skip-ads/slow wale reels abhi bhi PC brain par jaate hain.)
  - **Game combos / rapid macros (naya):** “tap 540 1200 20 times” (45 ms gap ke saath 20 rapid taps),
    “swipe 540 1700 540 500 180 10 times”, “tap 540 1200; wait 300; swipe 500 1500 500 500 180”, “tap … then
    swipe … phir wait 500” — semicolon / then / phir se jude multi-step game combos poore phone par hi chalte hain.
  - Agent tab me naya **“Fast reels ×5”** chip + fast-mode hint (combos ke examples ke saath).
- **Tez PC-path bhi:** jinke paas PC brain jaata hai (LLM/open-ended tasks, policy reels) unke settle timings kam —
  open_app 2400→1500 ms, scroll 700→420, tap_text 500→330, key 560→330, type 520→340, swipe 480→320, actions ke beech
  350→160 / 250→120 ms; screenshot 720/q60 → **640/q55** (chhota upload, kam latency).
- **APK 0.28.0 (versionCode 9):** `assets/DeepPhone.apk` **451,883 bytes** (same signing key → 0.27.0 ke upar in-place
  update). Vani `0.32.0`; features 52, portal-v18 unchanged.
- **Tests:** new `tests/test_deep_032.py` (5 tests: version/APK 0.28.0 metadata + dex LocalBrain markers, LocalBrain
  parser source markers, AgentRunner local-fast path + faster timings, page chip/hint, `/api/ping` 0.28.0/9).
  Offline suite: **747 passed**. Live E2E unchanged 82 checks (header/version/APK label updated to 0.32.0/0.28.0).
- **Honest limits:** Local fast mode covers rule-style commands + deterministic coordinate/timing game combos — real
  visual game AI (BGMI/Subway-Surfers-style CV autopilot) abhi nahi bana; open-ended tasks abhi bhi PC LLM se chalte
  hain (2–4 s per step) — isliye unko fast local list me daalne se bachao. Voice dictation latency phone ke speech
  recognizer par depend karti hai. Naya APK phone par install karna zaroori hai (dashboard → Download Android APK
  v0.28.0 ya app me update).

## New in 0.31.0 (MCP Everywhere + Connectors + Verified Clicks + Named-Tunnel Wizard): Deep MCP server ab external MCP servers + Slack/Notion/GitHub/Telegram connectors proxy karta hai, `vision_click verify=true`, dashboard se named tunnel setup, 52 features, portal-v18

- **Connectors (`vani/connectors.py`, feature `connectors`):** token-based services (no OAuth dance) —
  **Slack** (`SLACK_BOT_TOKEN`: `list_channels`, `post_message`), **Notion** (`NOTION_TOKEN`: `search`),
  **GitHub** (`GITHUB_TOKEN`/`VANI_GITHUB_TOKEN`: `notifications`), **Telegram** (`VANI_TELEGRAM_TOKEN`: `send_message`).
  `status()` sirf configured flags/labels deta hai (tokens kabhi return/log nahi), errors token-scrubbed hote hain
  (Telegram bot URL → `bot***`). Env keys: Settings → `.env` me daalo.
- **MCP everywhere (`vani/mcp_server.py` → 8 tools):** naye proxy tools **`deep_mcp_servers`** (configured external
  MCP servers + unke tools), **`deep_mcp_call`** (external server ka tool call karo), **`deep_connector_list`**,
  **`deep_connector_call`** — matlab koi bhi MCP client (Claude/Cursor/OpenCode) Deep se jud kar Slack/Notion/GitHub/
  Telegram aur aapke configured MCP servers tak pahunch sakta hai. Dashboard Overview me naya
  **“🔌 MCP client & Connectors”** card (`#connBox`, `renderConnectors()`).
- **Verified vision clicks (`vision_click` tool):** naya optional `verify=true` (retries/verify_timeout bhi) —
  agent `click_verified` use karta hai: click → screen change verify → nahi badla to fresh OCR targets se retry;
  result me “screen update verified” ya “clicked, par screen change verify nahi hua”. Default (bina verify) pehle
  jaisa fast click.
- **Named-tunnel wizard (dashboard → Phone & sync → Remote access):** password inputs `#tnToken` (write-only) +
  `#tnHost` + **Save named tunnel** / **Clear** buttons → `POST /api/portal/tunnel-named` →
  `%LOCALAPPDATA%\Vani\cloudflared_token.txt` + `cloudflared_hostname.txt`; snapshot tunnel me
  `named_configured`/`hostname` (token kabhi API me nahi). Effective after Remote access Stop → Start ya Deep restart.
- **Counts:** **52 features** (51 → 52), **portal-v18** (SW `deep-portal-v18`), APK unchanged (0.27.0 / code 8).
- **Tests:** new `tests/test_deep_031.py` (5 tests: connectors with mocked HTTP + error scrub; tunnel named
  save/clear/env precedence + no token leak; MCP proxy tools; vision_click verify wiring markers; portal-v18
  snapshot/endpoint/UI markers). Offline suite: **742 passed**. Live E2E adds 1 check (**82 total**): Overview
  MCP/Connectors card + named-tunnel inputs, no secrets in snapshot.
- **Honest limits:** connectors are token-based (Slack/Notion/GitHub/Telegram); **Gmail/Calendar/Drive OAuth flow
  still pending**. Connector calls are unit-tested with mocked HTTP (no live tokens configured on this PC).
  `deep_mcp_servers` spawns each configured MCP server briefly (slow if many). Named tunnel needs aapka apna
  Cloudflare named-tunnel token + hostname (DNS CNAME aapko set karna hoga). Multi-monitor OCR coordinates, Deep
  Relay (PC-off cloud), phone direct-key mode + macros/CV games, signed installer & DeepBench v2 report abhi baaki.

## New in 0.30.0 (Vision Reliability + MCP Client): multi-monitor live vision, click-and-verify with OCR retry, Deep connects to external MCP servers, 51 features, portal-v17

- **Multi-monitor awareness (`vani/vision.py`, `vani/screen_stream.py`):** `monitors()` / `monitor_count()` /
  `virtual_bounds()` (Win32 `EnumDisplayMonitors`, negative-origin multi-monitor layouts handled), `grab_monitor(i)`
  (one specific display) and `grab_live()` — live screen vision (`ScreenStreamer.snapshot_jpeg`) ab **saare monitors
  ek virtual-desktop image** me leta hai jab >1 monitor ho (single monitor par pehle jaisa primary capture).
  Snapshot me `displays: [{index,left,top,width,height,primary}]`.
- **Click-and-verify (`vision_control.click_verified(spec, retries=1, verify_timeout=1.8)`):** target click karta
  hai, phir screen signature + `wait_for_change()` se **verify** karta hai ki screen badli; nahi badli to fresh OCR
  targets (`read_targets(resume=False)`) se dobara try (retries). Return `{ok, verified, attempts, message/error}` —
  `verified` sirf tab True jab change observe hua; dry-run supported.
- **MCP client (`vani/mcp_client.py`, feature `mcp_client`):** `%LOCALAPPDATA%\Vani\mcp_servers.json`
  (`{"servers": {"name": {"command": ..., "args": [...], "env": {...}, "cwd": ""}}}`) me listed external stdio MCP
  servers se connect karta hai: `McpClient` (initialize → notifications/initialized → tools/list → tools/call; reader
  threads + per-request timeout + stderr tail on error; secrets log nahi), helpers `server_names()`,
  `list_server_tools(name)`, `call(server, tool, arguments)`. Deep ka apna `vani.mcp_server` bhi ek external server
  ki tarah is client se baat kar sakta hai. Snapshot me `mcp_client: {enabled, servers}` (sirf names).
- **Fixes & counts:** `always_on` shortcuts ab har thread par COM init karta hai (worker/test threads me WScript.Shell
  error nahi). **51 features** (50 → 51), **portal-v17** (SW `deep-portal-v17`). APK unchanged (0.27.0 / code 8).
- **Tests:** new `tests/test_deep_030.py` (5 tests: monitors/grab_live/grab_monitor + real enumeration; ScreenStreamer
  uses grab_live; click_verified retry/no-change/missing/dry-run; MCP client ↔ Deep MCP server subprocess roundtrip +
  bad config; portal-v17 snapshot displays/mcp_client/51 features). Offline suite: **737 passed**. Live E2E adds 1
  check (**81 total**): snapshot exposes multi-monitor displays + MCP client config (no secrets).
- **Honest limits:** multi-monitor composite only applies to live vision frames; OCR click helpers still use
  primary-monitor coordinates. `click_verified` is available as a module API (vision_click agent tool wiring next).
  MCP client is stdio-only and not yet auto-exposed to every agent tool call / dashboard UI. Google/Slack connectors,
  Deep Relay (PC-off cloud), phone direct-key mode, Macro Studio/CV games, signed installer & DeepBench v2 report
  remain next slices.

## New in 0.29.0 (Reliability + Integrations): tunnel health probe + named tunnel, Computer History timeline, Deep MCP server, 50 features, portal-v16

- **Tunnel reliability (`vani/tunnel.py`):** Quick-tunnel public URL ab **health-checked** hota hai — URL milne ke
  baad background probe DNS resolve + `https://<url>/api/ping` check karta hai (8 tries × 4 s). Status me naye fields:
  `health` (`checking` / `dns_waiting` / `dns_ok` / `ok` / `unreachable`), `dns_ok`, `public_ok`, `checked_at`,
  `retries`. Agar URL reachable nahi → **auto-restart** (max 2 naye tunnels); phir bhi fail ho to state `running`
  rehta hai par honest error: “public HTTPS URL resolve nahi ho raha (DNS/Cloudflare) — LAN se phone juda hai;
  thodi der baad Start dobara dabao.” Dashboard Phone tab ka remote-access text health dikhata hai (`public OK` /
  `public URL abhi reachable nahi (DNS)`). **Named tunnel (stable URL / own domain):** `VANI_TUNNEL_TOKEN` (ya
  `%LOCALAPPDATA%\Vani\cloudflared_token.txt`) + optional `VANI_TUNNEL_HOSTNAME` → cloudflared `tunnel run --token`
  mode (`provider: cloudflare-named`) — token kabhi log/status/API me nahi aata.
- **Computer History (`vani/computer_history.py`, feature `computer_history`):** local SQLite timeline
  (`%LOCALAPPDATA%\Vani\computer_history.db`) — background collector har ~15 s foreground app/window
  (`desktop._foreground_info`) record karta hai. Same app+title 90 s ke andar merge, max 20,000 rows, private/
  incognito/password/bank/UPI windows skip. `search()` (LIKE-escaped), `summary(hours)` (total, top apps, recent
  items, Hinglish text), `timeline_text()`. Worker boot par collector start / shutdown par stop. Snapshot me
  `computer_history` (last 24 h summary) + **dashboard Overview me naya card “🕘 Computer History — pichhle 24
  ghante”** (`#histBox`, top apps pills + recent timeline + collector status).
- **Deep MCP server (`vani/mcp_server.py`, feature `mcp_server`):** `python -m vani.mcp_server` — stdio JSON-RPC
  2.0 MCP server (koi network port nahi, logs stderr par). Tools: `deep_status` (live portal summary, fallback local),
  `deep_memory_search`, `deep_memory_add`, `deep_computer_history` (search ya summary). `initialize` /
  `notifications/initialized` / `ping` / `tools/list` / `tools/call` + proper JSON-RPC errors; `python -m venv`
  config example README me. Secrets kabhi return nahi hote.
- **Tests & portal:** **50 features** (48 → 50), **portal-v16** (SW `deep-portal-v16`). APK unchanged (0.27.0 /
  code 8 — phone app same). New `tests/test_deep_029.py` (6 tests: tunnel named/health, computer history timeline/
  collector/private skip, MCP handler + subprocess stdio roundtrip, live portal-v16 + card + 50 features).
  Offline suite: **732 passed**. Live E2E adds 2 checks (**80 total**): Computer History card on Overview, tunnel
  health fields in snapshot.
- **Honest limits:** Cloudflare Quick Tunnel DNS hiccup external hai (health probe ab jaldi detect + retry karta hai;
  stable remote ke liye named tunnel token/own domain recommended). Computer History sirf window titles/apps rakhta
  hai (screen contents nahi) aur keyword-based private-window skip hai — har private app guarantee nahi. MCP server
  local stdio tools deta hai (remote MCP over network nahi). Multi-monitor capture aur speculative act-while-speaking
  is release me nahi (next: speed/reliability phase-2).

## New in 0.28.0 (Always-On Background Agent — OpenCode ki zaroorat nahi): Deep PC par khud background me chalta rehta hai, phone juda rehta hai aur kaam khud karta hai

- **Kya badla:** Pehle live Deep `pythonw -m vani --supervise` OpenCode ke shell se launch hota tha — OpenCode band
  hote hi process tree band ho sakta tha. Ab Deep ka **PC brain** (phone server + tunnel + Android-agent planner +
  AI providers + rule brain) ek **independent background process** me chalta hai — OpenCode, editor ya terminal
  khula hona **zaroori nahi**. AI calls seedha provider APIs par jaati hain (OpenCode app ki koi dependency nahi);
  rule brain (open app, scroll/reels, tap text, deep links, flows) bina AI ke bhi chalta hai.
- **Naya `vani/always_on.py`:**
  - `install_autostart()` — Windows **Startup shortcut** `Deep.lnk` create/repair karta hai: target
    `<root>\.venv\Scripts\pythonw.exe`, args `-m vani --supervise`, working dir code root, icon `vani.ico`.
    Windows login par Deep khud start — koi admin/OpenCode nahi chahiye.
  - `launch_detached()` — supervisor ko **WMI** (`Invoke-CimMethod Win32_Process.Create`) se start karta hai;
    naya process `WmiPrvSE.exe` ke niche hota hai, OpenCode/terminal ka child nahi — OpenCode band karne se
    Deep band nahi hota. Supervisor ka single-instance mutex duplicate launch ko harmless banata hai; app crash ho
    to supervisor 3 s me restart karta hai; tray **Quit** = remote-only mode (phone chalu), sirf **Quit Deep
    completely** sab band karta hai.
  - `status()` — autostart ON/OFF, shortcut sahi current Deep ko point kar raha hai ya purani jagah ko
    (`matches_current`), shortcut path/target, note.
- **Dashboard Phone & sync me naya “⚡ Always-on background agent” card (`#alwaysOnBox`, `#aoMsg`):**
  `auto-start ON / purani / OFF` pill, note (“Windows login par Deep khud start hota hai; OpenCode/terminal band
  ho to bhi phone agent chalta rahega (jab tak PC on hai)”), Startup shortcut path → target, buttons **Auto-start
  set/repair karo** aur **Background me start karo**. Naya endpoint **`POST /api/portal/always-on`**
  (`action: status | install | launch`), snapshot me `always_on`, audit event `always_on`; portal **portal-v15**
  (SW `deep-portal-v15`). Phone app/APK **0.27.0 (code 8) unchanged** — sirf PC side badla.
- **Tests:** new `tests/test_deep_always_on_028.py` (4 tests: Startup shortcut install/read/stale detection in a
  temp folder, WMI launch command + failure paths with mocked subprocess, version bump, live portal-v15 snapshot +
  `/api/portal/always-on` status/install/launch + card markers + audit). Offline suite: **726 passed**. Live E2E
  adds 1 check (**78 total**): Always-on card + one-click install repairs the real Startup shortcut to current Deep.
- **Honest limits:** PC **on + user logged in** hona chahiye (Startup login par chalta hai; PC off/sleep ya logout
  par phone ka PC brain unavailable — phone page “offline” dikhata hai aur PC wapas aane par khud reconnect ho jata
  hai). Windows lock screen par PC brain/tunnel chalu rehte hain, par phone-se-laptop desktop control ke liye PC
  unlocked hona chahiye. Cloudflare Quick Tunnel external service par depend karta hai (kabhi-kabhi DNS/start
  flaky ho sakta hai — dashboard se Start/repair kar sakte ho; LAN hamesha kaam karta hai).

## New in 0.27.0 (Android Agent — Smart Flows + Reels Autopilot + Agent UX): 2–4 step compound commands, deep links (YouTube/Play Store/Maps/Google/websites), Reels me “like karo / save karo / skip ads / slow-fast”, quick chips + recent tasks

- **Compound flows (rule brain, zero LLM):** “Settings kholo aur Network & internet tap karo”, “Wi-Fi tap karo
  aur type hello”, “Settings kholo phir Wi-Fi tap karo phir type hello”, “open settings, then tap Wi-Fi” —
  2–4 simple parts joined by `aur` / `phir` / `uske baad` / `then` / `and` / comma. Parts: open app, tap visible
  label (`tap_text`), type, key (back/home/recents/notifications), open URL/search, wait, screen read. Missing
  label → clean stop (“Screen par 'X' nahi mila”), blocked app part → refused, first open marks itself so the next
  observation continues the flow (runner waits 2.4 s after open).
- **Deep links / `open_url` action (new, phone + PC):** no UI navigation needed — “YouTube par lofi songs search
  karo”, “youtube pe cricket highlights dikhao”, “search youtube for python tutorial”, “arijit singh youtube par
  play karo” → `https://www.youtube.com/results?search_query=…`; “Play Store par whatsapp search karo” →
  `market://search?q=…`; “Maps me India Gate dikhao” / “connaught place ka rasta batao” → `geo:0,0?q=…`;
  “Google par weather search karo” / “search karo python list” → Google search URL; “example.com kholo”,
  “website kholo example.com”, “open https://github.com/deep” → website URL. Native `AgentRunner.openUrl()`
  launches `ACTION_VIEW` and **only** allows `http://`, `https://`, `market://`, `geo:` (file/javascript/content
  rejected; normalizer drops unsafe schemes too).
- **Reels Autopilot policies (natural-language in the reels goal):** e.g. “reels chalao 10 baar like karo save karo
  skip ads slow” / “reels chalao 2 minute like mat karo skip sponsored jaldi”:
  - `like karo` → taps the visible **Like** control via accessibility label after evaluating each reel
    (`Liked/Unlike/likes` excluded); `like mat karo` → never likes. `save karo` → taps **Save/Bookmark**
    (after Like on the same reel if both asked).
  - `skip ads` / `skip sponsored` → if the reel shows Sponsored/Promoted/Paid partnership/Ad, no like/save and the
    swipe happens with **no dwell**; else normal reels get a watch dwell.
  - `slow`/`aram se`/`dhyan se` → 4.5 s dwell; `fast`/`jaldi`/`tez` → 1.2 s; default **2.5 s** — sent as
    `pause_ms` and honoured by the phone runner (`AgentRunner` sleeps after the action, max 8 s, stop-aware).
  - Summary: “Ho gaya — N baar scroll kar diya. (X like, Y save)”. MAX_STEPS raised 24 → **40** so like/save
    cycles fit.
- **Agent UX (phone Agent tab, SW `deep-phone-v5`):** quick **chips** (`#agentChips`: Settings kholo, Reels ×10,
  Reels + like, Screen padho, YouTube search, Website kholo) — one tap runs; **Recent tasks** (`#agentHistory`,
  last 8, persisted natively in SharedPreferences `agent_history`) with state pill + goal + ▶ Run to replay.
  Native `AgentRunner` adds `history` to status JSON, records done/error/stopped/cancelled tasks; floating bubble
  remembers its dragged position (`agent_bubble_x/y` in prefs, clamped to screen).
- **Phone page + dashboard:** guardrail card documents reels policies + flows/deep links; `/api/ping` APK
  metadata 0.27.0 / code 8 (`/api/agent/step` unchanged). Dashboard portal stays `portal-v14`, **48 features**
  (`android_agent` unchanged), status registry unchanged.
- **Tests:** new `tests/test_deep_android_agent_027.py` (5 tests: compound flows, deep links/open_url schemes,
  reels autopilot like/save/skip-ads/dwell matrix, phone page chips/history/SW v5, live snapshot + APK 0.27 dex/source
  markers). Offline suite: **722 passed**. Live E2E adds 1 check (**77 total**: 2-step compound → tap, YouTube deep
  link, reels Like autopilot) and the Agent-tab check now also verifies chips + history container.
- **Honest limits:** compound parts are simple deterministic steps (open/tap/type/key/url/wait) — open-ended multi-app
  work still goes to the LLM planner; reels like/save depend on the app's accessibility labels (“Like”, “Save” —
  Instagram/YouTube layouts can change); natural-language content filtering (“sirf tech reels dikhao”) needs the
  vision-LLM loop and is not part of the offline reels policies yet; macros/CV games and Direct cloud-key mode
  remain next phases.

## New in 0.26.0 (Android Agent Core): Deep ab aapke phone ko chalata hai — on-device AccessibilityService + Deep brain, bubble & notification, guardrails with "2 baar bolo = send it"

- **Phone Agent tab + native runner (`android/`, APK 0.26.0 / versionCode 7).** Naya **Agent** bottom tab
  (Control / Screen / Files / **Agent** / More): setup checklist (Accessibility, bubble overlay, notifications,
  Start/Stop bubble), task box + 🎤 voice, Run/Stop, confirm box, live log, Hinglish guardrail note.
  Native side: `DeepAgentService` (AccessibilityService — compressed UI tree, screenshot on Android 11+,
  tap / long-press / swipe / pinch, text input, Back/Home/Recents/notifications, click-by-text, open apps),
  `AgentRunner` (observe → plan → act loop), `AgentOverlay` (draggable floating bubble with status pill),
  `AgentVoiceActivity` (system speech recognizer), `AgentActionReceiver` (notification buttons), `AgentApi`.
  Same signing key → 0.25.0 ke upar in-place update. Android 13+ sideloaded APK: Accessibility toggle ke liye
  App info → ⋮ → Allow restricted settings (guide Agent tab me hai).
- **Floating bubble + notification + TTS (`AgentOverlay`, `AgentRunner`).** Bubble tap: idle → bolo (Hinglish
  voice), task chal raha → **Stop**, confirm pending → **Confirm (haan)**; long-press → Deep app Agent tab.
  Notification: running task + **Stop**, confirm par **Haan, karo / Cancel**, idle par **Bolo**; TTS replies
  (Hinglish / Hindi). No wake word (aapka choice).
- **Bubble → PC brain (`POST /api/agent/step` on phone server/tunnel, token-protected; new `vani/android_agent.py`).**
  Phone bhejta hai observation `{session, goal, step, tree, screen, screenshot_b64 (memory only)}` → Deep decides
  `{say, actions, needs_confirm, confirm_text, done}`. Planners: **rule planner (zero LLM, instant)** — “Instagram
  kholo”, “back/home”, “scroll down 3 times”, “reels chalao 5 baar / 1 minute”, “Wi-Fi tap karo”, “type hello”,
  “screen padho”, “wait 2 sec” (Hinglish + English); **LLM planner (vision)** — UI tree + screenshot, vision-capable
  model tried first (NVIDIA Nemotron VL / OpenRouter free VL / Gemini etc. from the configured provider chain),
  automatic text-only retry, provider fallback, token usage counted. Action schema: tap, long_press, tap_text,
  swipe/drag, scroll, pinch, type, set_text, key (back/home/recents/notifications/enter), open_app, wait.
- **Guardrails + confirmations (server + phone dono par).** Banking/UPI/wallet + password-manager + authenticator
  packages **hard-blocked** (Paytm, PhonePe, GPay, BHIM, SBI YONO, HDFC, ICICI, Axis, Kotak, 1Password, Bitwarden,
  LastPass, Keeper, Dashlane, Authenticator, Authy…): blocked foreground app → stop; blocked `open_app` → refuse.
  Password fields are never typed into (`isPassword()` check in the service + planner prompt). Tap on
  Send/Post/Comment/Delete/Call/Pay/Buy/Order/Submit/Install/Follow etc. → **needs_confirm**: phone speaks + bubble
  amber + notification actions; confirm by saying **“haan”/“confirm”**, tapping bubble/notification **or repeating
  the same command twice** (“2 baar bolo = send it”); “nahi/ruko/stop” cancels. Locked phone → stops cleanly.
- **Status + dashboard (`vani/live.py` portal-v14, 48 features).** `POST /api/agent/status` (phone heartbeat:
  state/goal/steps/planner/device/log only — screenshots & typed text never stored) + `GET /api/agent/status`;
  `/api/state` includes `agent`; `/api/ping` adds `agent: true`; dashboard Phone tab has an **Android agent
  (phone control)** card (connected, state, goal, steps, planner, device, recent steps) refreshed from the
  snapshot `remote.phone.agent`. New feature flag **`android_agent`** (`VANI_ANDROID_AGENT`, default on) →
  **48 features**. Phone page service worker `deep-phone-v4`; phone server log `[agent] phone state=…`.
- **Tests:** new `tests/test_deep_android_agent_026.py` (9 tests: rule planner flows, scroll/reels programs,
  blocked apps, action normalisation + risk/confirm guards, fake-LLM vision/retry/fallback, provider-chain
  vision ordering + image stripping, phone `/api/agent/*` endpoints/status/page markers, live snapshot + portal
  card + 48-feature flag, APK 0.26.0 dex/artifacts + Java/Manifest source markers). Offline suite: **717 passed**.
  Live E2E adds 3 checks (**76 total**): phone Agent tab (5 tabs + setup/task/confirm controls), live rule-brain
  step (`Instagram kholo`, 2-step scroll, risky Send → confirm, PhonePe → guard), dashboard Android-agent card.
- **Scope of 0.26.0 (honest):** yeh **Agent Core** hai — phone control loop, rule + vision-LLM planner, bubble,
  voice, guardrails, dashboard. Next phases: Set-of-Mark vision grounding + Reels autopilot policies (natural
  language rules), MediaProjection fast CV layer + Macro Studio (record/replay) for arcade games, scheduled
  routines, Direct cloud-key mode (PC off). Live desktop/test environment me real phone gestures inject nahi kiye
  gaye — APK build/sign/dex + Java logic + live rule brain/status E2E verified; on-device a11y/bubble/voice
  verification aapke phone par karni hogi.

## New in 0.25.0 (Full-screen Remote Display): phone full screen par laptop ki display + poora control

- **Full screen button (`#fsBtn`)** in Phone → **Screen** tab: ek tap me laptop display phone ki **poori screen** par
  (edge-to-edge, black background) khul jaati hai. CSS fixed `100vw × 100dvh` fallback + browser Fullscreen API
  (HTTPS/PWA) + Android immersive full-screen (`DeepApp.setFullscreen(true)` hides status/navigation bars) + screen
  Wake Lock (phone sleep nahi hoga) + landscape orientation lock try; portrait me hint “Behtar view ke liye phone
  landscape me ghumao”. Screen stream agar band ho to full screen enter karte hi auto-start ho jata hai.
- **Poora control full-screen me:** full-frame laptop screen par hi saare touch gestures kaam karte hain — tap = left
  click, double-tap, drag, long-press = right click, **Trackpad precision mode** (`move_rel`), aur ek floating
  translucent toolbar: **Exit**, **Keyboard**, **Right**, **Scroll ▲/▼**, **Enter**, **Backspace**, **Direct/Trackpad**
  cycle, **Fast/Balanced/Sharp** quality cycle. **Keyboard** button floating input bar kholta hai (system keyboard) —
  Send / Send+Enter se text laptop par paste hota hai (never logged). Image element aspect-correct size hota hai
  (`max-width:100vw; max-height:100dvh`, centered), isliye portrait ya landscape dono me touch coordinates PC display
  par exactly map hote hain. Exit (ya Android Back) se normal app UI wapas.
- **Android APK 0.25.0 (versionCode 6):** `MainActivity` me `Bridge.setFullscreen(boolean)` → `applyImmersive`
  (SYSTEM_UI_FLAG_IMMERSIVE_STICKY + layout flags; API 30+ `setDecorFitsSystemWindows(false/true)`), window focus par
  re-apply, `onBackPressed` pehle full-screen exit karta hai (`window.__exitFullscreen`). Same signing key — 0.24.0 ke
  upar in-place update, pairing/data safe. `assets/DeepPhone.json` 0.25.0 (code 6); `/api/ping` 0.25.0/6 report karta
  hai, purane app par update banner.
- **Tests:** new `tests/test_deep_phone_025.py` (2 tests: full-screen page markers + `/api/ping` APK metadata;
  APK 0.25.0 json/dex `setFullscreen`/`applyImmersive`/`__exitFullscreen` + MainActivity immersive source). Live E2E
  adds 2 checks (73 total): full-screen fills display + hides app chrome + floating toolbar; toolbar keyboard focus,
  mode/quality cycle, Exit restores normal UI. Offline suite: **708 passed**.

## New in 0.24.0 (Phone app 2.0 + control even when Deep is closed): AnyDesk-style controls, new tabbed UI, file transfer, clipboard sync, Lock PC, trackpad mode, in-app APK update, remote-only mode

- **Remote-only mode — laptop control jab Deep “band” ho (`vani/app.py`, `vani/supervisor.py`).** Normal **Quit Deep**
  (tray / `Ctrl+Alt+9`) no longer kills everything: the orb, status pill and hotkeys hide, voice/mic is muted (Deep UI
  “band”), but the **phone server, HTTPS tunnel, remote desktop, files/clipboard and the Worker stay alive** — phone
  se screen/control, files, clipboard aur commands (agentic tasks bhi) chalte rehte hain. Tray icon tooltip
  “Deep — Remote-only mode (phone active)” with right-click **Show Deep (resume orb, voice & hotkeys)** and
  **Quit Deep completely — remote OFF**. Dashboard → Phone & sync also has **Hide Deep UI (remote-only mode)** /
  **Show Deep UI** (`POST /api/portal/remote-only`, snapshot `remote_only`). Only *Quit completely* stops
  phone/tunnel/live and writes `quit_all.flag` so the supervisor exits. If Phone Companion is off (or no API key),
  Quit behaves as a full quit. The HTTP → Qt handoff is queued onto the main thread (thread-safe).
- **Phone UI 2.0 (`vani/phone.py`).** Pura naya mobile app look: dark gradient glass cards, sticky top bar with icon +
  live status pill, **bottom navigation — Control / Screen / Files / More**, safe-area padding, ripple feedback on
  screen touches, toast messages, latency chip. Service worker `deep-phone-v3`, manifest me do shortcuts
  (“New command”, “Remote screen”). Control = command box + 🎤 Bol voice + chips + approvals + live + tasks.
  Screen = Remote desktop + quality (**Fast / Balanced / Sharp**) + mode (**Direct touch / Trackpad**) + buttons
  (Right click, Scroll, **Lock PC**, Enter, Backspace, Tab, Esc, **Alt+Tab**, **Win**, Ctrl+C/V/A/Z/S) + text typing
  + clipboard + ms latency. Files = phone ↔ laptop transfer. More = notifications, pause/report, app & update box,
  dashboard/pairing.
- **AnyDesk-style controls (`vani/remote_desktop.py`, `vani/phone.py`).** **Trackpad precision mode** (`move_rel`
  normalized deltas move the real cursor; tap = click at cursor, double-tap, long-press = right click); click/down
  without coordinates use the current cursor; `win`/modifier keys and more combos; **clipboard sync** both ways
  (`GET/POST /api/clipboard`, win32clipboard with retries); **Lock PC** (`POST /api/remote/lock` →
  `LockWorkStation`); screen quality presets + latency display. **File transfer:** `GET /api/files`,
  `POST /api/files/upload` (base64 JSON, 8 MB max, saved into `Downloads\DeepPhone` with safe-name sanitisation
  and unique suffix), `GET /api/files/download?name=…&token=…`, `POST /api/files/delete` — path traversal rejected,
  12 MB body cap only for uploads.
- **In-app APK update (`android/`, `assets/DeepPhone.apk`, `assets/DeepPhone.json`).** `/api/ping` now reports
  `apk_version`, `apk_code`, `apk_sha256`, `apk_size`; Android app exposes `DeepApp.appVersion()` and a
  `DownloadListener` (opens downloads in the system browser/download manager). Phone → More → App compares the
  installed app version with the server APK version and shows **Update available → Download update**; installing
  over the existing app (same package + signing key) keeps pairing/prefs. Rebuilt APK **0.24.0 (versionCode 5)**,
  `android/build_apk.py` also writes `assets/DeepPhone.json`. Dashboard button shows
  “Download Android APK (v0.24.0)”.
- **Portal-v13 (`deep-portal-v13`).** Phone tab adds remote-only pill + buttons + messages (`#roPill #roEnter
  #roExit #roMsg`), phone snapshot `apk_version` / `apk_sha256`, APK version label; `POST /api/portal/remote-only`;
  snapshot top-level `remote_only`; phone page/file/clipboard endpoints integrated.
- **Tests:** new `tests/test_deep_phone_024.py` (4 tests: trackpad/relative input + extra keys; clipboard/files/lock/
  ping metadata/UI markers; portal remote-only endpoint + snapshot + APK meta; supervisor quit-all flag + Worker
  `remote_only` state + APK metadata/dex). Live E2E adds 5 checks (71 total): Files tab upload → laptop
  `Downloads\DeepPhone` → delete, bottom-nav + new remote controls, live **remote-only enter/exit round-trip**
  (phone API/commands alive while UI hidden, then Show Deep restores). Offline suite: **706 passed**.

## New in 0.23.0 (Remote Everywhere — phone from anywhere, Remote Desktop like AnyDesk, phone voice, dashboard-open fix)

- **From anywhere — Cloudflare Quick Tunnel (`vani/tunnel.py`, `VANI_REMOTE_ACCESS=true`, `VANI_TUNNEL=auto|off`).**
  Auto-downloads `cloudflared.exe` once (~56 MB) to `%LOCALAPPDATA%\Vani\bin`, starts
  `cloudflared tunnel --url http://127.0.0.1:47830 --no-autoupdate` in a background thread (never blocks boot),
  watches its output for `https://<random>.trycloudflare.com` and exposes only the token-protected phone app (not
  the live dashboard). The public HTTPS pairing link/QR automatically becomes the primary link (`public_url`), so
  the phone works on mobile data / any other Wi-Fi; HTTPS also makes the PWA installable and unlocks the phone
  microphone API. Dashboard → **Phone & sync** → **From anywhere — Remote access** box: status pill, public URL,
  **Start remote access (HTTPS)**, **Stop remote access**, **Refresh status**;
  `POST /api/portal/remote-access {action: start|stop|status}` saves `VANI_TUNNEL=auto/off`;
  `/api/portal/qr.png?target=phone` now encodes the public URL when the tunnel is running
  (`phone_lan` / `phone_public` explicit). Stop kills cloudflared & persists off; tunnel stops with Deep.
- **Remote desktop — AnyDesk-style (`vani/remote_desktop.py`, `VANI_REMOTE_DESKTOP=true`).** The phone page gets a
  **Remote desktop — laptop screen** card: **Screen dekho** streams live JPEG frames (`GET /api/screen/frame.jpg`,
  token-protected, max width/quality args, 650 ms polling, frames in memory and never written to disk, private
  windows hidden via the existing incognito/password-manager guard → placeholder frame + `private_frames`).
  Touch controls: **tap = left click, double-tap = double click, drag = drag (down/move/up), long-press = right
  click**; buttons Right click, Scroll ↑/↓, Enter, Backspace, Tab, Esc, Ctrl+C, Ctrl+V; text box **Type** /
  **Type + Enter** (clipboard paste, Unicode/Hindi safe, never logged). Coordinates are normalized 0..1 and mapped
  onto the real primary-monitor resolution; `POST /api/remote/input` is token- and feature-gated (403 when off).
  `remote_desktop.status()` (screen, frames, events, clicks/keys/texts, last error) appears in portal snapshots
  and phone `/api/state`.
- **Phone voice commands.** The command card has a 🎤 **Bol** button: in the Android app it calls the system speech
  recognizer (`DeepApp.startVoice()` → `RecognizerIntent` en-IN → `window.__voiceResult`), on the HTTPS remote
  link it uses Web Speech (`SpeechRecognition`, en-IN) — the transcript is sent as a Deep command; on plain HTTP
  LAN the keyboard mic can be used for voice typing. `assets/DeepPhone.apk` rebuilt with the voice bridge
  (versionName `0.23.0`, versionCode 4, 414,933 bytes, same signing key).
- **Phone server & page:** `/api/state` adds `remote` and `tunnel`; new `/api/screen/frame.jpg` and
  `POST /api/remote/input`; Remote desktop card + voice button in the phone page; **47 features** (+
  `remote_access`, `remote_desktop` in Phone Companion & Sync). **Portal-v12** (`deep-portal-v12`): Phone tab gains
  the Remote access box, Public HTTPS + LAN pairing links, remote-desktop status line, updated link steps, and the
  Phone tab auto-refreshes while a tunnel is starting.
- **Also fixed (dashboard hotkey / tray bug): _Open live dashboard_ showed `http://127.0.0.1:47840/  name 'os' is
  not defined` and never opened the browser.** `vani/app.py` used `os.startfile` without importing `os` at module
  level. Added `import os`, a testable `open_in_browser(url)` helper (Windows `os.startfile` + `webbrowser.open`
  fallback, logs `[dashboard] opened <url> in the browser`) and `_open_live` now calls it; regression tests in
  `tests/test_deep_dashboard_open.py`.
- **Tests:** new `tests/test_deep_remote_023.py` (5 tests: feature flags, remote-desktop frames/privacy/input map,
  phone remote endpoints + page markers, tunnel start/URL/stop/download/timeout with fake cloudflared, portal
  remote-access endpoint/snapshot/QR) and `tests/test_deep_dashboard_open.py` (2 tests). Live E2E adds 3 checks
  (66 total): Remote access box + Remote desktop status in Phone tab, phone Remote desktop controls, and a real
  laptop screen frame fetched from the phone page over the LAN. Feature count 47 + portal-v12 updates across
  existing tests. Offline suite: **702 passed**.

## New in 0.22.3 (Phone app + fixed phone link): LAN-bound phone server, installable PWA shell, native Android APK, QR pairing diagnostics, token reset, portal Phone panel

- **Phone link fixed (`vani/phone.py`).** The phone server now binds **`0.0.0.0` by default** (`VANI_PHONE_HOST`
  overrides; set `127.0.0.1` for PC-only) — before, it bound `127.0.0.1` while the QR/link pointed at the PC's LAN
  IP, so the phone could never connect. `lan_ips()` ranks Wi-Fi/Ethernet IPs ahead of WSL/VPN adapters, `url()`
  uses the real LAN IP, and `link_status()` reports running / host / port / `lan_bound` / `lan_ip` / `lan_ips` /
  `lan_url` / `reachable` (local HTTP probe through the LAN IP) / `checked` / `apk_available` / a plain-language
  `hint` (localhost-only, firewall/probe failure, or all good). The dashboard shows a warning banner when
  something is wrong and startup logs `[phone] app server on 0.0.0.0:47830 · open on phone: http://<LAN-IP>:47830/`.
- **Phone app 2.0 (PWA shell).** Manifest: `id`, scope, standalone/minimal-ui, portrait, PNG icons
  `/pwa-192.png` + `/pwa-512.png` (+ maskable entry), app shortcut `/shortcut?action=command`, Android
  **share target** (`/share?title&text&url`) — those PNG icons are now actually served (previously only SVG).
  Service worker `deep-phone-v2` precaches the shell, serves cache-first static assets, network-first navigation
  with offline fallback and JSON 503 for `/api/*`. Redesigned mobile page: header with icon/status, **Pair with
  Deep** panel (paste pairing link or token; no more `prompt()` loops), token auto-saved to `localStorage` and
  stripped from the address bar, pairing link from another host navigates there, quick command chips, command
  box, approvals, live coding, tasks, notifications (plus browser `Notification` while open), pause/resume,
  session report, install banner (`beforeinstallprompt` → Install; otherwise APK download/Add to Home screen
  hint), **Change pairing link** (uses the native bridge inside the APK), offline bar and 3 s polling.
- **Native Android app (`android/`, `assets/DeepPhone.apk`).** A small WebView wrapper (`com.deep.phone`, label
  **Deep**, minSdk 24, targetSdk 34, same icon): first-run *Pair Deep Phone* screen with **Scan QR from PC**
  (camera + ZXing core, runtime permission, manual fallback), **Paste** from clipboard or type the pairing link;
  validates `http(s)://host[:port]/?token=…`, stores base URL + token in private prefs and loads
  `…/?token=…&app=android`. Handles Android **share text** → prefilled command (saved until paired if needed),
  custom offline page with Retry/Change link, `DeepApp` JS bridge (`isNative`, `reload`, `repair`), back-button
  history, `usesCleartextTraffic` for LAN HTTP. Served by the phone server at `/app.apk`, by the dashboard at
  `GET /api/portal/phone-apk`, and bundled by the installer. Built **without Gradle** by `android/build_apk.py`
  (aapt2 → javac → d8 with ZXing → zipalign → apksigner; see `android/README.md`).
- **Dashboard Phone tab (`vani/live.py`, portal-v11).** Snapshot `remote.phone` (diagnostics, never the token)
  plus the existing pairing link/QR. Phone & sync now has: status line (bind host:port, LAN IP, probe result),
  warning box, **Open Phone App**, **Copy pairing link**, **Download Android APK**, **Reset pairing token**,
  **Check connection**, large QR, step-by-step Hinglish linking guide, live-dashboard LAN note. New
  `POST /api/portal/phone-action` (`{action: "check"|"rotate"}`); `rotate_token()` invalidates old phones
  (refuses when `VANI_PHONE_TOKEN` fixes the token); `GET /api/portal/phone-apk`. `Worker._phone_state` adds
  `version` and only exposes `dashboard_url` when `VANI_LIVE_LAN=true` (no more useless `127.0.0.1` link on the
  phone).
- **Tests:** new `tests/test_deep_phone_app.py` (5 tests): default 0.0.0.0 bind + LAN probe + localhost override,
  manifest/icons/share-target/routes/SW/APK content + token auth, token rotation/fixed-env guard, portal-v11
  snapshot/HTML/QR/APK/actions/rotation/notifications-off state, Worker state + LAN dashboard link. Live E2E adds
  7 checks (63 total): Phone tab diagnostics, connection check, APK endpoint, opening the phone app **over the LAN
  IP**, auto-pair with token stripped, manifest/ping over LAN, sending a command from the phone page, manual
  paste-link pairing. Offline suite: **695 passed**.

## New in 0.22.2 (AI mode — 2 explicit options: Free chain vs Only DeepSeek V4.1)

The AI mode shortcut now has **exactly two presets** (replaces the 0.22.1 checkbox + model picker):

- **Option 1 — Free chain: SenseNova → NVIDIA Nemotron → DeepSeek V4.1 → remaining keys.**
  Writes `VANI_PROVIDER=sensenova`, `VANI_FALLBACK=true`, `VANI_FALLBACK_ORDER=nvidia,opencode`,
  `OPENCODE_MODEL=deepseek-v4.1-flash`: main SenseNova, then NVIDIA Nemotron, then OpenCode DeepSeek V4.1, then
  the remaining configured keys in order (Groq → OpenRouter → Gemini). This is the old fallback chain.
- **Option 2 — Only DeepSeek V4.1 (OpenCode).** Writes `VANI_PROVIDER=opencode`, `VANI_FALLBACK=false`,
  `OPENCODE_MODEL=deepseek-v4.1-flash`: every task, fast router/guard call and fallback goes only to
  `deepseek-v4.1-flash` on OpenCode (paid quality mode; no SenseNova/NVIDIA/Groq calls). If a leftover V4 Pro
  selection is present, Option 2 switches it back to V4.1.
- **Dashboard (portal-v10, `deep-portal-v10`).** Settings → AI providers starts with the **AI mode** box: status
  pill, two buttons — **Option 1 · Free chain: SenseNova → NVIDIA Nemotron → DeepSeek V4.1 → remaining keys** and
  **Option 2 · Only DeepSeek V4.1 (OpenCode)** — and a live chain preview. The active option is highlighted; clicking
  the other applies it **live without restart** through `Worker.reload_ai_config()`
  (`[config] AI updated live: …`). `POST /api/portal/ai-mode` accepts `{option: "chain"|"deepseek"}` (aliases `1`,
  `2`, `free`, `paid`, …; legacy `{quality: true|false}` still maps to Option 2 / Option 1). Any other manual
  provider/fallback combination shows as **Custom chain** and selecting an option resets it exactly.
- **Desktop Settings window.** New **AI mode shortcut** dropdown with the two options (plus a
  “Custom chain (manual settings below)” entry only when the current form is a custom chain). Selecting an option
  fills Main AI, Auto fallback, Fallback order and the OpenCode model row (DeepSeek V4.1); editing any of those
  manually flips the dropdown to Custom. Save writes the usual `.env` values and the normal Settings restart applies.
- **No backup file needed.** Both presets are deterministic, so `quality_mode.json` is no longer written; snapshot
  `settings.ai_mode` exposes `preset`, `option`, `quality`, `label`, `provider`, `provider_name`, `model`,
  `opencode_model`, `fallback`, `fallback_order`, `chain`, `chain_models`, `options[]` and `models`.
- **Tests:** `tests/test_deep_ai_mode.py` rewritten (4 tests): both presets, deterministic env writes, aliases /
  legacy wrapper, custom detection, portal endpoint + hot reload + UI markers + validation + missing Worker,
  desktop dropdown two-options/custom flow, Worker reload both ways. UI smoke 42/42; live E2E 56 checks (Option 1 →
  Option 2 → Option 1 live round trip). Offline suite: **690 passed**.

## New in 0.22.1 (AI mode shortcut — paid DeepSeek OpenCode only ⇄ free fallback chain)

One-switch **AI mode** in Settings (desktop Settings window + dashboard Settings tab) to jump from the free
fallback chain to the paid OpenCode DeepSeek model when you need quality work, and jump back exactly as it was.

- **What the shortcut does (`vani/aimode.py`).** Turning **Paid quality mode ON** saves the active chain
  (`provider`, `fallback` flag, `fallback_order`, OpenCode model) to `%LOCALAPPDATA%\Vani\quality_mode.json`
  (metadata only, never API keys) and writes `VANI_PROVIDER=opencode` + `VANI_FALLBACK=false` to `.env`: every
  task, fast router/guard call and fallback now goes only to the paid OpenCode DeepSeek model
  (`deepseek-v4.1-flash` or `deepseek-v4-pro`). Turning it **OFF** restores the saved chain exactly — for example
  `sensenova` main with `VANI_FALLBACK=true` and `VANI_FALLBACK_ORDER=nvidia,opencode` (SenseNova → NVIDIA →
  OpenCode → Groq → OpenRouter → Gemini) — including the previous OpenCode model, and removes the backup.
  If the backup file is missing, OFF still returns to the first available free provider with fallback on.
- **Dashboard (portal-v9, `deep-portal-v9`) — live, no restart.** Settings → AI providers starts with an
  **AI mode** box: status pill (`Free fallback chain` / `Paid — only DeepSeek (OpenCode)`), model select
  (DeepSeek V4.1 Flash 1214 / V4 Pro), one button (**Use only DeepSeek (OpenCode)** ⇄ **Back to free fallback
  chain**) and a status line (current chain or paid-mode backup). New endpoint `POST /api/portal/ai-mode`
  (`{quality: bool, model?: "deepseek-v4.1-flash"|"deepseek-v4-pro"}`) validates input, saves the change, and
  hot-applies it to the running Deep through `Worker.reload_ai_config()` — the next task, router and fast calls
  use the new chain immediately (`[config] AI updated live: model (provider) | fallbacks…` / `| no fallback
  chain`), no restart. Without a connected Deep app it saves and asks for Restart Deep. Changing the model select
  while paid mode is active switches `OPENCODE_MODEL` live (and the pre-switch model is restored on OFF).
- **Desktop Settings window (`vani/settings.py`).** New **AI mode** checkbox *“Paid quality mode — use ONLY
  DeepSeek via OpenCode (skip the free fallback chain)”* with an info line. Checking it sets the Main AI combo to
  OpenCode, unchecks and locks Auto fallback / fallback order; unchecking puts the previous chain (from the
  dialog or the saved backup) back into the form. Save writes `VANI_PROVIDER`, `VANI_FALLBACK`,
  `VANI_FALLBACK_ORDER`, `OPENCODE_MODEL` and `quality_mode.json` the same way; the normal Settings restart
  applies it. Picking V4 Pro in the OpenCode model row updates the info line immediately.
- **Consistent manual edits.** Editing Main AI / Auto fallback / fallback order by hand in Settings → Save also
  enters or leaves paid mode coherently (a backup of the old chain is taken when the saved result is
  OpenCode-only; it is cleared when leaving paid mode). Snapshot `settings.ai_mode` exposes `quality`, `mode`,
  `label`, `provider`, `provider_name`, `model`, `opencode_model`, `fallback`, `fallback_order`, `chain`,
  `has_backup`, `backup`, `restore` and `models`; the dashboard audit log records `ai_mode` events without any
  secret values.
- **Tests:** new `tests/test_deep_ai_mode.py` (4 tests): aimode state/switch/backup/restore/missing-backup/
  no-secret checks; portal endpoint + hot-reload callback + Settings UI markers + validation errors + manual
  edit sync; desktop Settings dialog toggle/save/reopen/restore; `Worker.reload_ai_config` field copy, cache drop
  and error handling. Updated portal version (`portal-v9`), UI smoke adds the Settings AI mode check (42), live
  E2E adds the free → paid → free live hot-swap round trip (56 checks). Offline suite: **690 passed**.

## New in 0.22.0 (Autonomy & Creation — Deep Dots missions, Deep Research, Image Studio, spreadsheet analysis, portal-v8)

Third release of the `docs/PLAN_10_OF_10.md` roadmap (0.22.0) — the first slice of “Autonomy & Everywhere”: proactive
missions and the Creation Studio. Everything runs locally by default; network use stays optional/opt-in.

- **Missions — Deep Dots (`vani/missions.py`).** A mission is a named goal with 1–8 command steps, a status
  (`active` / `paused` / `done`) and optional recurrence, persisted in `%LOCALAPPDATA%\Vani\missions.json` so it
  survives restarts. Six built-in templates: **Morning digest** (daily 08:00), **Job digest** (Mon/Wed/Fri 09:00),
  **Downloads cleanup** (Sun 18:00), **Wellness check** (daily 15:00), **Learning plan** (weekdays 07:30) and
  **Evening wrap-up** (daily 20:00). Recurring missions run **one step per due slot** (cycle through their steps) and
  compute the next local run time; one-off missions queue all remaining steps on “run now” and finish as `done`.
  `create_from_text` parses natural schedules: “every morning at 8”, “daily at 8:30 pm”, “weekdays at 09:15”,
  “every monday at 9”, “weekends”, “roz subah”, “har din shaam” … with sensible default times (morning 08:00,
  evening 19:00, night 21:00, otherwise 09:00). `add`, `add_from_template`, `list_missions`, `pause`, `resume`,
  `remove`, `run_now`, `poll`, `counts`, `summary`, `text`, `MissionsThread` (10 s poll) and `reset_for_tests`.
- **Background runner (`vani/app.py`).** When the `missions` feature is on, the live app starts `MissionsThread` and
  registers `Worker._mission_start`: each due step is logged (`[mission] …`), noted in the activity feed and put into
  Deep's normal task queue, so its answer arrives by voice/orb/dashboard like any other command. Due runs print
  `[mission] #id name: command` and notify through the watcher notice/voice path.
- **Voice & typed commands (`vani/quick.py`).** “show my missions” / “mere missions”, “start a mission: organize my
  downloads every morning”, “start a mission called Job digest: my screen time daily at 8”, “mission shuru karo …”,
  “run mission <name>”, “pause / resume / delete mission <name>” (Hinglish: “mission … chalao”, “mission … hatao”).
- **Deep Research (`vani/research.py`).** “deep research on <topic>”, “research <topic> properly”, “<topic> par
  deep research karo”. Gathers up to 4 local **Second Brain** hits plus up to 5 best-effort DuckDuckGo HTML snippets
  (`VANI_RESEARCH_WEB=true` default, 4 s timeout, `false` = local only; injectable `web_search_fn` / `local_search_fn`),
  de-duplicates by URL/title, numbers citations `[1]…[n]`, writes an extractive **Markdown report + PDF**
  (`%LOCALAPPDATA%\Vani\research\<slug>-<stamp>.md/.pdf`) and ingests the report back into the Second Brain
  (`kind=research`). Returns `ok`, `sources`, `markdown`, `path`, `pdf_path`, `count/local/web`, `text`.
- **Image Studio (`vani/imagegen.py`).** “generate an image of …”, “make a poster of …”, “<topic> ka poster banao”,
  “edit image <path> with <instruction>”. Uses an optional OpenAI-images-compatible provider when `VANI_IMAGE_API_URL`
  + `VANI_IMAGE_API_KEY` are set (or an injected `provider_fn`), and otherwise — or on any provider failure — falls
  back to a local **offline PIL poster**: seeded gradient, glow blobs, frame, brand, wrapped prompt title with
  Devanagari-capable font. `edit()` adds a caption banner locally (or uses the provider). Saved under
  `%LOCALAPPDATA%\Vani\studio\`; nothing is uploaded unless a provider URL is configured.
- **Spreadsheet analysis (`vani/analysis.py`).** “analyze this sheet <path>” / “analyze data <path>” / “<path> analyze
  karo” for `.csv`, `.tsv`, `.txt` and `.xlsx` (first sheet, via `openpyxl`; no pandas required). Computes missing
  counts and numeric column stats (count, sum, mean, min, max), draws a **PIL bar chart PNG** of the first numeric
  column and writes a Markdown report (table, missing values, 5-row preview, chart link) under
  `%LOCALAPPDATA%\Vani\analysis\`. Nothing is uploaded.
- **Features (`vani/features.py`).** Two new switches (now **45**): `missions` (`VANI_MISSIONS`, Advanced Packs) and
  `creation_studio` (`VANI_CREATION_STUDIO`, Advanced Packs — gates Deep Research, Image Studio and analysis). Typed
  commands show a clear “off” message in Hinglish when the relevant switch is disabled.
- **Portal-v8 (`deep-portal-v8`).** Snapshot adds `missions` (`items`, `templates`, `counts`, `text`, `enabled`).
  Today tab gains a **Missions — Deep Dots** panel: add box (name + text), template picker, counts, table with
  Run / Pause / Resume / Delete buttons and a message line; A–Z index adds “Missions — check my missions”. New
  endpoint `POST /api/portal/mission` (`action`: `list` / `add` / `add_template` / `run` / `pause` / `resume` /
  `delete`) validates input, enforces the feature switch, records a `missions` dashboard event and returns the fresh
  summary + message. Service-worker cache bumped.
- **Tests:** new `tests/test_deep_autonomy_022.py` (8 tests): mission schedule parsing, store CRUD, templates,
  run-now/poll/persistence/resume, thread runner, quick commands + feature gates; research local+web dedupe, citations,
  Markdown/PDF + Second Brain ingest; image provider/injection/fallback + local poster + edit; CSV/XLSX analysis,
  stats, report + chart; portal-v8 snapshot, mission endpoints, HTML + quick flow. Updated feature counts (43 → 45)
  and portal-v8 expectations (`test_deep_allinone.py`, `live_portal_e2e.py` adds Missions UI checks). Offline suite:
  **686 passed**.

## New in 0.21.0 (Live Computer Use — Skydive-beater): adaptive live vision v2, Set-of-Mark screen targets + vision_click, agent cursor + mouse pause, safety review + action journal, Appshots (Ctrl+Alt+S), walkthrough v2, Hinglish local routes

Second release of the `docs/PLAN_10_OF_10.md` roadmap (0.21.0). Everything local, in-memory and opt-in for real actions.

- **Adaptive live vision v2 (`vani/screen_stream.py`).** The live screen stream (Skydive-style) now uses an 8×6
  dirty-tile grid (`tile_signature`, `dirty_tile_ratio`) to detect real layout changes, streams at up to
  `VANI_LIVE_VISION_FPS` (2 fps default; 1–8) for 2.5 s after a change, then relaxes to the base interval (1.5 s);
  unchanged frames are still skipped + heartbeat kept. **Privacy guard:** while a private/incognito/password-manager
  window is in front (built-ins: KeePass, Bitwarden, 1Password, LastPass, Dashlane, Proton Pass, NordPass, Incognito,
  InPrivate, Private Browsing + `VANI_VISION_PRIVATE_APPS`) the frame is never captured or sent
  (`frames_skipped_private`). `VANI_LIVE_VISION_V2=false` restores the old cadence; `stats()` reports counters.
- **Set-of-Mark screen targets + guarded clicking (`vani/vision_control.py`).** Local OCR lines are numbered
  (`targets_from_ocr`, up to 40, scaled screen pixels), formatted as a numbered list (`format_targets`) and resolved
  by number (`"3"`), visible text (`"Save As"`) or coordinates (`x,y`) with `pick_target`. `read_targets()` grabs/reads
  the screen, remembers the last list in memory (one-shot, never saved) and resumes a mouse pause; `click_point()`
  does left/right/double clicks via SendInput with `agentcursor` publish + pause guard; `scroll()`; `wait_for_change()`
  polls a cheap screen signature for visual verification.
- **Agent cursor + mouse pause (`vani/agentcursor.py`).** While vision actions drive the pointer, a click-through
  PySide6 gold ring + label shows the target; moving the real mouse after Deep's internal move window (and within 8 s
  of an action) **pauses** the agent (`is_paused()`), `click_point`/`scroll` refuse with “Paused — you moved the
  mouse”, the overlay hides, and the next `screen_targets` look resumes. `VANI_AGENT_CURSOR=false` disables the
  overlay; tests cover the state machine + offscreen overlay creation.
- **New live tools (`vani/conversation.py`, `vani/app.py`).** `screen_targets` (read-only numbered targets, optional
  filter) and `vision_click` (target number/text, action click | double_click | right_click) are declared for the
  Gemini Live conversation with prompt guidance. `Worker._tool_impl` guards both with `_guard_loose`, routes
  high-risk labels through `safety_review.review(..., confirm=self._confirm)` (voice/orb/phone approval), and clicks
  through `vision_control`. Any click in a risky list (Send, Submit, Pay, Delete, Buy, Apply, Order…) asks first.
- **Safety review + action journal (`vani/safety_review.py`, `vani/agent.py`).** `classify(tool, args)` → low / medium /
  high risk (high: send, submit, post, publish, pay/buy/order, delete/remove/erase/overwrite, transfer/withdraw,
  `irreversible=true`, risky terminal commands like `rm -rf`, `git push --force`, `format`; medium: typing, keys,
  terminal commands). `review(tool, args, confirm=…)` with `VANI_SAFETY_REVIEW=smart` (default: confirm high risk),
  `strict` (also medium) or `off`; fails closed when no confirm callback exists. `Agent._execute_traced` runs Trust
  Center hard blocks first, then safety review before `_execute`; denials return “Blocked by safety review…”. The
  metadata-only journal (`%LOCALAPPDATA%\Vani\safety_journal.jsonl`, auto-trimmed) never stores typed text, commands
  or secrets; portal snapshot `safety` (mode + recent rows) + Command Center **Safety review** row.
- **Appshots — share this window (`vani/appshots.py`, `Ctrl+Alt+S`).** `capture()` grabs the foreground window
  (title/exe + window crop, full-screen fallback), reads visible text with local Windows OCR and keeps the JPEG in
  memory; private/incognito/password windows are refused before any capture. `Worker.take_appshot()` (tray item +
  hotkey via `Bridge.appshot_requested`) sends the frame + context note to an open live conversation, or shows a
  short summary/notice otherwise. New `Config.appshot_hotkey`, `VANI_APPSHOT_HOTKEY`, desktop Settings row, portal
  Settings hotkey list now 7 shortcuts (`_HOTKEY_ENVS["appshot"]`).
- **Walkthrough v2 (`vani/guide.py`, `vani/commands.py`).** `split_steps` (commas, arrows, “then”/“phir”), numbered
  multi-step annotations (`walkthrough`, `next_step`, `stop_walkthrough`, `walkthrough_status`) that hold a step's
  place if its control is not visible so “next step” retries it. Voice/typed: “walk me through File, Save As, Save”,
  “step by step dikhao …”, “next step” / “agla step”, “stop walkthrough”.
- **Hinglish local routes (`vani/quick.py`, `vani/launch.py`, `vani/commands.py`).** “time kya hua?”, “abhi time kya
  hai”, “aaj kaun si tareekh hai”; “YouTube kholo aur lofi chalao” → YouTube search; “agla/pichhla tab kholo”; app
  names with “kholo” (`Task Manager kholo`, `Calculator kholo`); window controls `Notepad band karo`,
  `Word window maximize karo`. DeepBench dry-run baseline jumps: **core local-route 6.7% (2/30) → 26.7% (8/30)**,
  **all 4.0% (2/50) → 18.0% (9/50)**.
- **Portal-v7 (`deep-portal-v7`).** Command Center shows Safety review mode + recent check count; Settings hotkey
  grid renders the 7th shortcut (Appshot); snapshot adds `safety`; all previous DeepBench/metrics/mic cards kept.
- **Tests:** new `tests/test_deep_skydive_021.py` (8 tests): live vision v2 tiles/privacy/adaptive stats + factory;
  agent cursor state machine, mouse pause + offscreen overlay; vision control targets/pick/click/scroll/pause/wait;
  safety review rules, confirmations, metadata-only journal + Agent gate; Appshots capture/privacy/summary; guide
  walkthroughs + commands; Hinglish quick routes + DeepBench coverage; Appshot hotkey + portal safety snapshot + live
  tool schemas. Updated hotkey counts (7), portal-v7 expectations, E2E 50 checks. Offline suite: **678 passed**.
  UI smoke 41/41.

## New in 0.20.0 (foundation for 10/10): DeepBench, local timing metrics, Deep Ultra model lane, faster parallel model boot, microphone backoff/health, portal-v6 telemetry

First release of the `docs/PLAN_10_OF_10.md` roadmap (Sprint 0). Everything is local, opt-in for real task runs, and secret-free.

- **DeepBench (`bench/tasks/deepbench.json`, `vani/bench.py`).** A 50-task Windows personal-assistant benchmark in
  8 categories — A Live computer use (15), B Browser/tabs/research (8), C Voice & Hinglish (8), D Office & creation (6),
  E Memory & personalisation (4), F Automation & proactive (4), G Phone/remote/dashboard (3), H Safety/privacy/injection
  (2); 30 are the `core` suite and H is the `safety` suite. Commands are natural Hinglish. CLI:
  `python -m vani.bench list [--suite all|core|safety]`, `python -m vani.bench run --dry [--suite core]` (validates the
  catalogue + measures how many commands Deep routes locally with zero AI calls — no actions executed), and
  `python -m vani.bench report`. Reports (JSON + Markdown) are saved under `%LOCALAPPDATA%\Vani\bench\` (latest.json/md).
  `run_suite(tasks, executor)` accepts an opt-in live executor for the 0.21 computer-use runner. Baseline dry-run:
  **core 2/30 = 6.7% local-route** (B02 `profile`, E01 `vault`), all 2/50 = 4.0% — recorded as the honest starting line.
- **Local timing metrics (`vani/metrics.py`).** JSON Lines under `%LOCALAPPDATA%\Vani\metrics\events-YYYY-MM-DD.jsonl`
  (14 days, local only; no prompts, commands, keys or screen content). Events: `boot_ready` (seconds from app import to
  `[vani] ready`), `task_start`, `first_action` (time-to-first-action in ms, tool name, from `Agent._execute_traced` on
  the first real tool call or immediately for local quick commands), `task_done` (ok, seconds, source, outcome),
  `mic_error` / `mic_recovered`. `metrics.summary(7)` feeds the portal; console now logs `[boot] ready in X s`.
- **Deep Ultra model lane (`VANI_ULTRA`, `VANI_STRONG_MODEL`, `VANI_SMART_MODEL`).** `router.ultra_mode()` =
  `auto` (default, previous behaviour: complex tasks try `VANI_STRONG_MODEL` when set) / `on` (also hands complex tasks
  to the OpenAI smart brain from step 1 when `VANI_SMART_MODEL` + key are configured) / `off` (never auto-escalate).
  `router.choose_model`, `quota_report`/`route_plan` expose `ultra`; `Agent.run` honours Ultra=on for complex tasks;
  desktop **Settings → Deep Ultra** combo + **Strong model** field; dashboard **Settings** adds Deep Ultra, strong-model
  and smart-model inputs (validated: `auto|on|off`, model names ≤120 chars, `off`/`none` clears; applies without restart);
  Providers tab shows the Ultra mode. `.env.example` documents all three keys.
- **Faster boot.** Whisper (`self.ears`) and the wake-word model (`wake_ears`) now load in parallel threads when both are
  needed (same fallback/error behaviour as before); startup time is measured and shown in Local metrics.
- **Microphone resilience (`vani/listener.py`).** `MicBackoff` (1, 2, 4, 8 s capped, reset after a stream stayed alive
  ≥ 5 s), concise error logging (first error, changed error, or every 30 s), a `[listen] microphone recovered after N
  retry(ies)` line + `mic_recovered` metric, and `mic_status()` (state open/retrying/idle/closed, error, retries,
  next retry in seconds, device) exposed as `mic` in `/api/portal` and shown as a **Microphone** row in Command Center
  (this matters when another app — e.g. Teams — is holding the mic; Deep backs off and recovers instead of spamming logs).
- **Portal-v6 (service worker `deep-portal-v6`).** Overview gains **DeepBench — local benchmark** and **Local metrics —
  last 7 days** cards (latest dry/live report, local-route coverage, TTFA p50/p95, boot-to-ready, tasks done, events);
  Command Center adds Microphone health; Settings adds Deep Ultra controls; fixed the `?` placeholders in settings option
  labels to proper em dashes. Snapshot adds safe `bench`, `metrics`, `mic` sections and `settings.ultra/strong_model/smart_model`.
- **Docs:** `docs/PLAN_10_OF_10.md` (12-week roadmap, DeepBench, scorecard targets, safety, risks, Sprint 0) and
  `docs/COMPETITIVE_CHATGPT_SKY.md` (129-capability matrix vs ChatGPT + Sky/Skydive, Dec 2026, 66 lead/parity · 42 partial · 21 gaps).
- **Tests:** new `tests/test_deep_foundation.py` (7 tests): DeepBench catalogue counts/validation/dry-run/executor summary/
  CLI; metrics events/timers/percentiles/prune; Ultra router modes + desktop Settings save; mic backoff/status; portal-v6
  telemetry + Ultra settings endpoint (atomic, validated); snapshot without a bench report. Updated portal version/SW
  expectations and live Playwright E2E (now 49 checks incl. DeepBench + metrics cards, Command Center mic row, Ultra fields).
  Offline suite: **670 passed**. UI smoke 41/41.

## New in 0.19.0 (all-in-one dashboard): dashboard shortcut key (Ctrl+Alt+D), Settings & Features A–Z in the dashboard, A–Z index, camera/games/wellness tab, complete phone link + notifications

- **Open the dashboard from anywhere — `Ctrl+Alt+D` (`VANI_DASHBOARD_HOTKEY`).** New global hotkey registered with the
  others (`_hotkey_bindings` → `Bridge.dashboard_requested` → `_open_live` in `vani/app.py`). It starts the dashboard
  server if it is not running yet (feature `live_dashboard` on) and opens `http://127.0.0.1:47840/` in the default
  browser; if the feature is off it shows a clear message. Configurable in **Settings → Open dashboard shortcut**
  (`vani/settings.py`) and in the dashboard **Settings** tab; tray menu label shows the active key; `.env.example`
  documents `VANI_DASHBOARD_HOTKEY=ctrl+alt+d`.
- **Portal `portal-v5` with 18 tabs (was 14).** New header quick buttons **A–Z**, **Settings**, **Phone link**; new tabs:
  - **A–Z index** — searchable alphabetical directory of every dashboard tab (18), runnable command (23 — all verified
    against `quick.parse`) and feature switch (43), with letter headings and **Open** / **Run** buttons. Shows the
    dashboard shortcut too.
  - **Camera, games & wellness** — local-only buttons for Camera Reader OCR, camera Rock-Paper-Scissors, voice games
    (Trivia, Antakshari, Shayari, Guess the Animal), in-app games (Tic-Tac-Toe, Connect Four, Guess the Number, Hangman,
    Memory Match), meme maker + photo scrapbook, 20-20-20 break / pause / resume / screen time, live voice-game status
    and Study / Work / Meeting / Normal / Auto mode buttons.
  - **Features A–Z** — all 43 feature switches from `features.FEATURES`, grouped and searchable A–Z, toggled with
    instant `.env` save (`/api/portal/features`) and an audit entry (`kind: features`); notes that boot-time services
    apply after Restart Deep.
  - **Settings** — full config editor: main AI provider + per-provider model + write-only API key boxes (password
    inputs, placeholder only “saved ✓”, never echoed), auto fallback + fallback order, custom base URL, all 6 global
    shortcuts (validated with `parse_hotkey`, duplicates rejected), listen engine, microphone, mic sensitivity, wake
    detector, follow-up silence, reply language, UI language, Gemini voice + tone, action speed, Whisper model/beam,
    daily/hourly budgets, Chrome profile, speak/live-screen/greeting/orb/double-Esc switches and custom instructions.
    **Save settings**, **Reload** and **Restart Deep** buttons.
  - **Phone & sync (expanded)** — phone companion link + QR + copy, LAN portal link, Telegram token/chat/allowed-chat
    form, WhatsApp token/phone-id/recipient form with **Save** and **Clear** buttons, **Send test notification**, plus the
    existing encrypted sync panel. Header **Phone link** button opens the phone companion directly.
- **Backend endpoints (`vani/live.py`).** `POST /api/portal/settings` (validates every field first, then writes only
  changed `.env` keys atomically; returns `saved`, `restart_required`, safe snapshot), `/api/portal/features`,
  `/api/portal/phone-settings` (restarts/stops the Telegram bot via `remote.start_telegram`/`stop_telegram` when a
  command callback is registered), `/api/portal/notify-test` (`phone.notify`), `/api/portal/restart` (through
  `Bridge.restart_requested` → `_restart_deep`, which calls `restart_vani()` and `app.quit()`; under the supervisor
  exit → supervisor restarts, else a fresh process is spawned). `live.configure(restart=…)` added.
- **Safe snapshots.** `portal_snapshot()` now includes `settings` (providers with `key_set` booleans only, voices,
  option lists, mic/Chrome profile lists with 60 s caches), `features_detail` (all 43 with label/group/env/help/enabled),
  `phone_config` (`*_set` booleans only) and `hotkeys`. Secret values never appear in snapshots, responses, audit
  details or the page HTML (tests assert this for API keys, Telegram/WhatsApp tokens and chat ids). Service worker cache
  bumped to `deep-portal-v5`.
- **Tests:** new `tests/test_deep_allinone.py` (6 tests): hotkey config/binding/signal + Settings dialog row; portal v5
  tabs/HTML markers + secret-free snapshots; Settings endpoint save/validation/atomicity/no-leak/audit; Features toggles;
  phone settings/notify/restart; same-origin + content-type guards. Also fixed an intermittent
  `ConnectionAbortedError` (WinError 10053) flake found by stress-testing the suite: rejected POSTs (403/415) now drain
  the unread request body before closing so Windows sends a clean FIN instead of a TCP reset that could swallow the
  response. Updated hotkey-binding, SW cache and live Playwright E2E (now 46 checks: 18 tabs, A–Z index/search, header
  buttons, extras, Features A–Z, Settings form, phone notifications + test button). Offline suite: **663 passed**.
  UI smoke 41/41.

## New in 0.18.3 (polish): replayable camera game, durable wellness + phone reminders, quieter background work, safer shutdown

- **Camera game replay loop (`vani/cameragame.py`, `vani/app.py`).** The Rock-Paper-Scissors window no longer
  auto-closes 5 s after the final round: it stays open showing the result with **“Phir se khelo (R)”** and
  **“Band karo (Esc)”** buttons; `R` starts a fresh Best-of-5 in the same window (scores reset, buttons hide,
  camera timer keeps running), `Esc` closes. The final result is spoken once (inside the winning round’s commentary),
  not repeated at game over; asking Deep to “play rock paper scissors” again while a finished window is open
  restarts it instead of showing the old score. Restart while the camera is unavailable returns to the waiting/retry
  state cleanly.
- **Wellness (`vani/wellness.py`, `vani/app.py`).** Screen time is kept in memory and written to `wellness.json` at
  most every **30 s** (first tick, eye-break/water events, manual break and pause/resume still save immediately)
  instead of rewriting the file every 5 s poll; `wellness.flush()` persists the last seconds on app shutdown
  (`shutdown()` and the wellness thread’s `finally`). Eye-break/water reminders now also call `phone.notify`
  (phone page + Telegram/WhatsApp when configured, respecting DND) in addition to the on-screen notice. More apps are
  categorized (`devenv.exe`, `idea64.exe`, `opencode.exe`, `notion.exe`, `obsidian.exe` → study/work).
- **Auto modes (`vani/modes.py`).** The process list is enumerated on every 5th poll (~10 s at the 2 s interval)
  instead of every poll: foreground-app detection stays immediate, a failed process scan is ignored (last list reused)
  instead of logging repeatedly.
- **Tests:** new `tests/test_deep_polish.py` (3 tests): throttled wellness writes + flush + event/pause saves,
  process-poll cadence/error tolerance, and a deterministic offscreen Qt camera match (3 rounds, buttons, no
  auto-close, single final result line, replay via button and `R` key, camera release). Offline suite: **657 passed**.

## New in 0.18.2 (accuracy & fluency): stronger transcription, natural Hinglish, safer TTS speech, conversation memory across refreshes, confident gesture voting

- **Speech recognition accuracy (`vani/vocab.py`, `vani/voice.py`, `vani/gemini.py`, `vani/listener.py`).** Added a
  domain vocabulary (`DOMAIN_TERMS` + `vocab.hotwords()`, extendable with `VANI_VOCAB`) with assistant/app names
  (Deep, Claude, Gemini, SenseNova, OpenCode, OpenRouter, Gmail, YouTube, WhatsApp, Telegram, ...) and finance / UPI /
  GST terms. `Ears.transcribe` now passes these as Whisper `hotwords`, uses `beam_size` 2 by default
  (`VANI_WHISPER_BEAM` 1–5) and `condition_on_previous_text=False` (no hallucinated carry-over). `fix_names` corrects
  common misheard product names. Gemini fallback (`GeminiEars.PROMPT` + `CloudEars.PROMPT`) and `to_english` prompts
  list the same vocabulary, preserve Hinglish as spoken without translating, and keep intent/actions exact.
- **Fluency (`vani/language.py`, `vani/conversation.py`).** Reply-language rules rewritten: Hinglish = fluent
  bilingual friend, Roman-script Hindi + common English tech words kept in English, no word-for-word/bookish Hindi,
  1–3 short sentences, no markdown/asterisks/lists/emojis, ask one short natural question when unclear; auto matches
  Hinglish/English naturally; Hindi simple Devanagari; English concise conversational. (Kept the old key substrings
  so existing assertions keep passing.) Live `SYSTEM` now asks for warm, fluent 1–2 sentence replies that lead with
  the answer, never read URLs char-by-char, and adds an **“Understanding speech”** section: auto-transcripts have
  phonetic spelling mistakes — infer intent generously from context (dark/dock → Deep, cloud → Claude, vani/wani →
  Vani, sense nova → SenseNova, open code → OpenCode, power bi → Power BI, antakshari/shayari/UPI/GST), never repeat the mistake
  back, never invent a changed command, ask one short clarifying question if genuinely ambiguous.
- **Conversation memory across live context refreshes (`vani/conversation.py`).** `Conversation._digest` keeps the
  last 4 exchanges (User/Deep lines, trimmed 180/240 chars); `_setup()` appends them as `RECENT CONVERSATION (before
  a context refresh …)` before privacy redaction so cheap context-reset reconnects keep continuity without growing
  the prompt; a fresh `open()` clears the digest. Tests cover injection, 4-item bound and privacy `[hidden]` masking
  of digest content.
- **Speech output sanitizer (`vani/voice.py`).** `speech_text()` turns any reply into clean spoken text before Gemini
  voice / Windows SAPI: removes code fences, markdown bold/italic/backticks, list/heading/blockquote markers, emoji,
  converts markdown links to their label and URLs to “link”, arrows/dashes/bullets to natural pauses; preserves
  Devanagari. `Mouth.say` and `Mouth.prepare` both use it (same cache key → instant pre-rendered acks still hit).
- **More accurate camera gesture voting (`vani/cameragame.py`).** `majority_gesture` now ignores low-confidence
  samples (<0.6), requires at least 3 agreeing samples with a clear lead (strict majority or ≥60% confidence weight)
  and returns `None` on a tie (e.g. 3 rock / 3 paper) so the game asks to show the hand again instead of guessing.
  Synthetic rotation (25°) + blur robustness verified for scissors.
- **Test stability:** the UIA worker test now injects a lightweight `uiautomation` stand-in (after shutting the real
  worker) so the old intermittent COM-init timeout in full-suite runs is gone; worker thread/error-propagation
  semantics are still tested.
- **Tests:** new `tests/test_deep_accuracy.py` (7 tests): hotwords/name fixes; Ears hotwords/beam/no-previous-text;
  speech_text + Mouth prepare/say sanitizing; Gemini/Cloud prompt + to_english body check; language instructions &
  Live SYSTEM accuracy text; conversation digest across refresh + privacy redaction; gesture confidence/tie/rotation.
  Offline suite: **654 passed**. UI smoke 41/41. Live E2E 34/34 on 0.18.2.

## New in 0.18.1 (deep testing + hardening): camera game/reader resilience, owner-lock security fixes, Telegram allowlist default, modes debounce, coding/wellness/storygen polish

Deep-tested every 0.18.0 pack (unit + offscreen Qt + real-browser live E2E) and fixed the issues found:

- **Camera game window (`vani/cameragame.py`).** If Windows Camera (or another app) holds the camera, the window now
  stays in a *waiting* state and retries opening the camera every 1.5 s instead of running a countdown with no
  frames; read failures (>30) release and retry; the preview is mirrored (selfie view) for both preview and gesture
  sampling; gesture frames are sampled every ~70 ms (not every 40 ms timer tick); clearer no-hand retry message.
- **Camera Reader (`vani/camera_ar.py`).** Fixed a real crash found by an offscreen Qt smoke: the OCR worker closure
  raised `NameError: camera_ar` — OCR now runs on a background daemon thread (`deep-camera-ocr`), keeps the preview
  smooth, applies results on the GUI thread, and retries the camera every 1.5 s on busy/disconnect. Added a regression
  test with a fake camera + offscreen Qt.
- **Owner lock security (`vani/ownerlock.py`).** `verify_face` now **requires an enrolled face** (previously a face
  check without enrollment accepted any detected face as verified — bypass if only PIN/voice was configured);
  similarity threshold raised 0.45 → 0.55; `confirm owner face/voice` explain when that method isn't enrolled;
  **PIN brute-force lockout** after 5 wrong tries for 60 s (`VANI_OWNERLOCK_LOCKOUT`, `VANI_OWNERLOCK_MAX_TRIES`);
  status shows `pin_locked_s`.
- **Telegram bot secure default (`vani/remote.py`).** An empty allowlist now **rejects every chat** (previously any
  chat that found the bot could queue commands); startup prints a warning when `VANI_TELEGRAM_CHAT` /
  `VANI_TELEGRAM_ALLOWED_CHATS` is empty.
- **Auto modes (`vani/modes.py`).** `tick()` writes `modes.json` only when mode/camera/auto/manual actually changed
  (was rewriting every 2 s poll); `AutoModes` debounces auto-mode changes to 2 consecutive matching polls so brief
  alt-tabs don't flip study/meeting DND noisily (camera open/close still immediate).
- **Coding pair-programmer (`vani/codepair.py`).** `review_diff` lists untracked files (`git ls-files --others`) and
  no longer claims “no uncommitted changes” when only new files exist; `WinError 5\b` boundary in error rules.
- **Story/meme generator (`vani/storygen.py`).** Captions with Devanagari (Hindi) now use Nirmala UI (bold/regular)
  with Arial fallback, so Hindi meme/story text renders instead of tofu boxes.
- **Wellness (`vani/wellness.py`).** Lock screen / Start / Search processes (`LockApp.exe`, `LogonUI.exe`,
  `SearchHost.exe`, …) are treated as idle — no screen-time accrual or break/water timers while the PC is locked;
  fresh `stats()` before the first tick reports 20/60 min to next reminder instead of 0.
- **Voice games + portal.** Global “stop everything” also stops an active voice game; trivia bank grown 8 → 12
  questions; new task type `Voice Game` for “play trivia”, “antakshari”, “shayari”, “guess the animal”, etc.;
  workflow Delete clears the name box; portal snapshot computes `remote_status()` once.
- **Tests:** new `tests/test_deep_hardening.py` (8 tests): owner-lock face-enroll requirement + PIN lockout + voice
  message; Telegram empty-allowlist rejection; untracked diff + WinError 10053/5/10048 rules; modes change-only disk
  writes + debounce flicker; wellness idle/lock + fresh stats; Hindi font + PNG; Voice Game classification + expanded
  trivia bank; offscreen Qt camera-reader background OCR & camera-game window lifecycle with a fake camera.
  Offline suite: **647 passed** (83 s). UI smoke 41/41. Live E2E (`tests/live_portal_e2e.py`): **34/34 PASS** on
  0.18.1.

## New in 0.18.0 (Advanced Packs): camera RPS auto-game, auto modes + DND, owner voice print + barge-in, owner lock, voice games, workflow board, coding pair-programmer, Camera Reader OCR, local story/meme, wellness, QR/Telegram/WhatsApp/sync

- **Camera → Rock-Paper-Scissors (`vani/cameragame.py`, `vani/modes.py`, `vani/app.py`, bridge signals).** Opening the
  Windows Camera app (`WindowsCamera.exe`) auto-launches Deep's local camera game window: live camera preview, 3-2-1
  countdown, gesture sampling (majority of 8 frames), Best-of-5 with Hinglish voice/on-screen commentary, score and
  final winner. Gesture recognition is local OpenCV heuristics: YCrCb skin mask → largest contour → convexity defects
  (narrow finger valleys: 0 = rock, 1-2 = scissors, 3+ = paper) + solidity fallback; no frame leaves the PC. New
  PySide6 `CameraGameWindow` (releases the camera on close, 45 s re-trigger cooldown, graceful message if the camera
  is busy/unavailable; closing ends the round). Commands: “camera game”, “play camera rock paper scissors”,
  “open camera rps” (existing “play rock paper scissors” voice/mouse game stays unchanged). Feature: `camera_games`.
- **Automatic modes + Do-Not-Disturb (`vani/modes.py`, `vani/app.py`, `vani/phone.py`, `vani/live.py`).** Background
  `AutoModes` thread polls foreground + processes + power every 2 s: Zoom/Teams/Webex/Google Meet in front → meeting
  mode; VS Code/Word in front → study mode; charger plugged → work mode; otherwise normal (background Zoom ≠ meeting).
  Meeting/study set DND (suppresses phone/Telegram/WhatsApp notifications in `phone.notify`); camera rising edge
  triggers the camera game. Manual override via portal (Study/Work/Meeting/Auto buttons in Today) or voice (“study
  mode”, “work mode”, “normal mode”, “what mode am I in”) for 30 min; state/history in `modes.json`; audit kind
  `modes`. Feature: `auto_modes`.
- **Owner voice print + true barge-in (`vani/voiceprint.py`, `vani/listener.py`, `vani/app.py`, `vani/live.py`).**
  48-dim log-mel (24-band) mean/std NumPy embedding; `enroll` averages samples into `voiceprint.json` (vector only,
  audio never stored), `verify` is cosine similarity vs `VANI_VOICEPRINT_THRESHOLD` (default 0.80). When enrolled and
  enabled, the local wake listener checks the wake audio (`handle_wake`) and ignores other voices. Portal Voice tab:
  **Enroll my voice (4s)**, Clear, status pill. `VANI_VOICEPRINT_REQUIRE=false` bypasses. Barge-in: during Live
  conversation speech the mic is no longer muted (`VANI_BARGE_IN`, default on via feature `barge_in`); the listener
  needs a 2.2× louder voice (`barge_gain`) to interrupt speaker echo, then `speech_start()` clears playback and you
  can talk over Deep. Feature: `voiceprint`.
- **Owner lock — face / voice / PIN before sensitive actions (`vani/ownerlock.py`, `vani/app.py`, `vani/live.py`).**
  Sensitive regex covers payments/UPI/bank/orders, sending email/messages, posting, deletes, format/uninstall/reset,
  settings/password changes etc. When owner lock is enabled and at least one method is enrolled (or
  `VANI_OWNER_LOCK=require`), `Worker._run_command` calls `ownerlock.gate(text)` first: sensitive commands need a
  verification within `VANI_OWNERLOCK_TTL` (default 180 s); otherwise Deep replies with instructions. Verification:
  `confirm owner pin <4-8 digits>` (PBKDF2-HMAC-SHA256 120k rounds, salted), `confirm owner face` (OpenCV Haar face
  detection + 24×24 normalized greyscale descriptor vs enrolled, threshold 0.45) or `confirm owner voice` (voiceprint);
  portal Privacy → Owner lock: Enable/Disable, Set PIN, Verify PIN, Enroll/Verify face, Verify voice. Never logs the PIN.
  Feature: `owner_lock` (default on, enforces once a method is set). Audit kind `ownerlock`.
- **Voice games (`vani/voicegames.py`, `vani/quick.py`, `vani/app.py`).** Local zero-AI games: **Trivia** (8-question
  pool with finance/GK mix, pick 5 per quiz, `answer B` or option text, score /5), **Antakshari** (random Hindi/English
  letter, accepts a line starting with it, next letter), **Shayari** (5 couplets, “aur”/“next” for more), **Guess the
  Animal** (3 hints, 3 tries, next animal). While a game is active the worker routes free text to the game (no AI call,
  no task queue noise) until “stop game”. Start commands: “play trivia”/“start quiz”, “antakshari”, “shayari sunao”,
  “guess the animal”/“20 questions”. Feature: `voice_games`.
- **Workflow board 2.0 (`vani/workflows.py`, `vani/live.py`).** `export_all()` + validated `upsert(name, steps)` (max
  80 steps, clean op/fields, slots). New portal **Workflows** tab: workflow selector, visual step editor (op + detail
  JSON inputs, ↑/↓ reorder, add/delete step), Save, **Run now** (queues `run workflow <name>` through Command Center,
  zero AI), **Delete**, and **Schedule** (time + every day/weekdays/weekends/single weekday → creates a routine
  “Workflow: name” running `run workflow name`). Endpoints `/api/portal/workflow`, `/workflow/delete`, `/workflow/run`,
  `/workflow/schedule`; audit kind `workflow`. Feature: `workflow_board`.
- **Coding pair-programmer (`vani/codepair.py`, `vani/quick.py`).** Local helpers: project root detection
  (`VANI_PROJECT_ROOT` → project brain → cwd/git), `git_status`, `review_diff` (stat + unified diff), `run_tests`
  (detect `VANI_TEST_CMD` / pytest / npm test / unittest; isolated `PYTHONPYCACHEPREFIX` so stale `.pyc` never hides
  patch changes), `summarize_tests`, rule-based `explain_error` (clipboard / last test output; ModuleNotFoundError,
  SyntaxError, FileNotFoundError, PermissionError, KeyError, TypeError, connection/timeout, port busy, AssertionError…),
  and `apply_patch_and_test` (unified diff → `git apply --check` → apply → run tests → keep on pass, auto-revert on
  failure). Commands: “run tests”, “git status”, “check the git diff” / “git diff review”, “explain this error” (the
  existing Project Brain “review my diff” command still uses the AI code-review path). Quick kinds `codepair`.
- **Camera Reader / OCR overlay (`vani/camera_ar.py`, `vani/app.py`).** PySide6 window with live preview; every
  ~1.2 s the current frame is OCR'd locally by Windows OCR (`winocr`): `ocr_words` returns text + word boxes,
  `scale_words`/`annotate` draw boxes and labels, status shows recognised text. Commands: “camera se padho”, “read
  this page with camera”, “camera reader”. Nothing is uploaded; no AI call. Feature: `camera_reader`.
- **Local storybook & meme generator (`vani/storygen.py`, `vani/app.py`, `vani/quick.py`).** `make_scrapbook` builds
  a local HTML storybook from up to 8 recent Pictures (file:// URIs — copied nowhere) + owner facts + recent tasks;
  `make_meme` draws top/caption text on the newest picture (or generated gradient) and saves an 800×600 PNG under
  `%LOCALAPPDATA%\Vani\scrapbook`. Commands: “make a meme: <text>”, “make a story from my photos”; opens the file
  locally. Feature: `story_gen`.
- **Health & focus wellness (`vani/wellness.py`, `vani/app.py`, `vani/quick.py`, `vani/live.py`).** Background thread
  records foreground-app screen time per day/category in `wellness.json` and raises **20-20-20 eye-break** reminders
  every `VANI_BREAK_MINUTES` (default 20) and **water** reminders every `VANI_WATER_MINUTES` (default 60) through
  Deep's notice; Today tab shows mode pill + wellness line; commands “my screen time”, “take a break”,
  “pause wellness”/“resume wellness”. Feature: `wellness`.
- **Phone & sync tab — QR pairing, Telegram bot, WhatsApp, Second PC sync (`vani/remote.py`, `vani/phone.py`,
  `vani/live.py`, `qrcode` dependency).** `GET /api/portal/qr.png?target=phone|portal` renders a QR (phone companion
  token link / LAN portal token link); new **Phone & sync** tab shows phone companion status + QR + link,
  Telegram/WhatsApp status, and encrypted sync controls: folder + passphrase → **Push bundle** / **Pull bundle**
  (`sync.sync_to_folder` / `pull_from_folder`; passphrase never stored/logged; requires `encrypted_sync` feature on).
  Two-way Telegram `TelegramBot` long-polls `getUpdates` when `VANI_TELEGRAM_TOKEN` is set (allowed chats from
  `VANI_TELEGRAM_ALLOWED_CHATS` / `VANI_TELEGRAM_CHAT`; replies “⏳ Queued in Deep”, `/start` help, unauthorised chats
  rejected) and forwards to the worker command queue; outgoing WhatsApp notifications via `VANI_WHATSAPP_TOKEN` /
  `_PHONE_ID` / `_TO` in `phone.notify`. Feature: `telegram_bot`.
- **Features / settings / docs.** 11 new switches in Settings → Features (new “Advanced Packs” group; total **43**
  features): `camera_games`, `auto_modes`, `barge_in`, `voiceprint`, `owner_lock`, `workflow_board`, `voice_games`,
  `camera_reader`, `wellness`, `telegram_bot`, `story_gen`. `.env.example` documents all new env vars; versions
  `0.18.0` (vani/__init__, providers, installer, second_brain UA); installer bundles unchanged assets + qrcode via
  requirements.txt. Conftest isolates the new stores (`modes.json`, `ownerlock.json`, `voiceprint.json`,
  `wellness.json`, `workflows.json`, `scrapbook/`) and resets managers.
- **Tests + E2E.** New `tests/test_deep_advanced.py` (11 tests) covers synthetic hand masks (rock/paper/scissors) +
  Best-of-5 logic + Windows Camera detection + camera quick phrases; modes detect/tick/DND phone suppression/manual
  override/portal; voiceprint enroll/verify/required/wake/portal; owner lock PIN/face/voice/redaction-free audit/portal;
  all four voice games + quick commands; workflow upsert/validation/run/schedule/delete/portal; real temp git repo
  codepair status/diff/tests/explain/safe-patch keep & auto-revert + quick commands; real Windows OCR camera reader
  + annotate/scale + quick; storybook/meme generation + quick; wellness clock-driven ticks/breaks/water/pause + portal;
  QR PNG + Telegram bot fake update loop + WhatsApp payload + sync push/pull/QR portal. Offline suite: **639 passed**.
  UI smoke: **41/41** (feature count assertion now dynamic). Real-browser E2E (`tests/live_portal_e2e.py`, updated for
  14 tabs/workflow editor/mode+wellness/voiceprint/owner-lock/Phone & sync): **34/34 PASS** against Deep 0.18.0.

## New in 0.17.0 (comprehensive): installable PWA portal + analytics v2, smart-router quota monitor, proactive Today tab (briefing, reminders, routines, jobs), cloud privacy controls, encrypted GitHub token + source refresh

- **Portal PWA + Analytics v2 (`vani/live.py`, `assets/pwa-192.png`, `assets/pwa-512.png`).** The portal is now an
  installable browser app: `GET /manifest.webmanifest` (standalone, theme `#0f1729`, 192/512 PNG icons),
  `GET /sw.js` service worker (`deep-portal-v4`: network-first pages, cached offline fallback, `/api/` returns a 503
  JSON when Deep is offline), install button (`beforeinstallprompt`), apple-touch-icon, theme-color, and a compact
  mobile layout (≤720 px: scrollable tab bar, 2-column cards, tighter tables). Charts: **7 / 14 / 30 / 90 day range
  selector** (`GET /api/portal?days=N`, clamped 1–90; default 14), **clickable donut legends** that jump to Prompts
  filtered by status/type, and **CSV export** buttons for filtered tasks and audit rows (UTF-8 BOM, quoted fields).
  Legacy `/api/dashboard` unchanged.
- **Optional phone access over LAN (`VANI_LIVE_LAN=true`, off by default).** When enabled the server binds
  `0.0.0.0`; non-local requests need the dashboard token — open `http://<PC-IP>:47840/?token=<dashboard_token>` once
  (302 sets the `HttpOnly SameSite=Strict` cookie) or send `X-Deep-Token`; POSTs from the phone need that cookie AND
  a same-origin `Origin` header matching `Host`. Without the opt-in flag, non-local `Host` requests are still 403.
  Portal About tab shows the tokenized LAN link when enabled.
- **Smart model router + quota monitor (`vani/router.py`, `vani/live.py`).** `router.quota_report(days=7, chain)`
  combines `provider_health.json` (ok/fail, cooldowns, latency, last error) with the local `cost.csv` usage log
  (calls, spend 7d/today, tokens in/out, last used) per model, marks free models (SenseNova public beta /
  `:free`), and reports smart-router state (`VANI_SMART_ROUTER`, explicit `VANI_STRONG_MODEL`). `route_plan(chain,
  task)` previews which model a task would use (complex + strong model set → strong first; else active model + chain).
  New **Providers & quota** tab: router explanation, KPI cards, provider table (active/free badges, usage, health,
  cooldown countdown, per-model **Reset cooldown**), and a routing preview input. Endpoints:
  `POST /api/portal/route`, `POST /api/portal/router/reset` (audit kind `router`).
- **Proactive assistant: Today tab + morning briefing (`vani/briefing.py`, `vani/live.py`, `vani/quick.py`).**
  `briefing.morning_briefing(now)` builds a local, zero-AI briefing: greeting + date, today's/overdue reminders,
  today's routines, active job applications with **follow-up due** after 7 days, last-24h task health, Second Brain
  doc/source counts plus stale (>24 h) web sources and errored sources, privacy summary, and an Action items list.
  Quick commands: “morning briefing”, “daily briefing”, “brief me”, “aaj ki briefing”, “aaj ka update”,
  “good morning deep”. New **Today & routines** tab: live briefing text + Refresh, add/remove **reminders**
  (datetime-local or minutes), add/remove **routines** (name, time, command, every day / weekdays / weekends /
  single weekday), and a **job tracker** (add company/role/URL/status, update status inline, delete, follow-up
  badges, stats). `career.delete_application()` added. Endpoints: `GET /api/portal/briefing`,
  `POST /api/portal/reminder`, `/api/portal/routine`, `/api/portal/item/delete`, `/api/portal/job`,
  `/api/portal/job/update`, `/api/portal/job/delete` (audit kinds `routine`, `job`). Briefing answers are now
  recorded as `done` (“0 failed” no longer trips the failure detector) and classified as `Briefing / Today`.
- **Cloud sharing control / privacy (`vani/privacy.py`, `vani/agent.py`, `vani/conversation.py`, `vani/app.py`,
  `vani/live.py`).** Eight categories (`contact`, `address`, `identity`, `education`, `work`, `owner_facts`,
  `vault_facts`, `brain_snippets`) can be blocked in the new **Privacy** tab (stored locally in `privacy.json`,
  category ids only). Blocked categories’ exact values (profile fields, owner.* / other vault facts, owner
  name/website constants) are replaced with `[hidden]` wherever context is sent to a cloud AI: all Agent hints
  (owner, vault, Second Brain, screen context), the full Agent and Live system prompts, every Live tool result, and
  `search_brain` tool results in Agent/Live. When `brain_snippets` is blocked, Second Brain snippets are not sent at
  all and `search_brain` answers that snippets are hidden. Local features (autofill from the encrypted profile,
  local search, the portal on this PC) keep using full data. `GET /api/portal` includes `privacy` snapshot counts;
  `POST /api/portal/privacy` saves (audit kind `privacy`; values are never logged or returned).
- **GitHub token vault + source refresh + brain voice commands (`vani/second_brain.py`, `vani/app.py`,
  `vani/quick.py`, `vani/live.py`).** Private-repo GitHub tokens can be saved from the Brain tab
  (`POST /api/portal/github-token`) and are stored DPAPI-encrypted in `github_token.dat` (magic `DEEPTKN1`, never
  returned by any endpoint, cleared with `clear:true`); `VANI_GITHUB_TOKEN` still takes precedence. New
  `refresh_due(max_age_hours=24)` refreshes only stale/errored GitHub/URL sources (skips owner tags, PDFs, paths),
  `refresh_all_web()` refreshes all (portal **Refresh web sources** button → `POST /api/portal/sources/refresh`).
  A startup background thread refreshes stale web sources after 15 s when `VANI_SOURCE_REFRESH_HOURS` > 0 (default
  24; 0/off disables). New voice/local commands: “add this GitHub repo to your brain” (uses the active Chrome tab),
  “add github repo owner/repo to my brain”, “attach PDF <path> to my brain”, “attach this pdf to my brain” (active
  `.pdf` tab URL), “refresh my brain sources” / “sync my sources”.
- **Tests + E2E + docs.** New `tests/test_deep_comprehensive.py` (7 tests): PWA manifest/SW/icons/range/UI markers;
  router quota report + routing preview + portal route/reset endpoints; privacy toggles, redaction in Agent/Live
  tool + system prompt paths, portal save; briefing + reminders/routines/jobs quick + portal flows; DPAPI GitHub
  token, refresh_due/refresh_all_web, brain quick commands, portal token/refresh endpoints; opt-in LAN token auth
  (cookie, header, same-origin POST, 403s); worker source-refresh env guard. Offline suite: **628 passed**. UI
  smoke: **41/41**. New real-browser script `tests/live_portal_e2e.py` (Playwright + installed Chrome) exercises the
  live portal (PWA/service worker, 12 tabs, range select, pie filter, CSV downloads, reminder/routine/job add +
  remove, encrypted GitHub token save/clear, routing preview, privacy toggle + restore, About PWA row, mobile tab
  scroll, zero console errors): **28/28 PASS** against Deep 0.17.0.

## New in 0.16.0 (Phase 1): portal Command Center + voice transcript, multi-page Google Forms + custom mappings, PDF OCR + DPAPI-encrypted uploads, tab reuse, clean COM logs

- **Portal Command Center (`vani/live.py`, `vani/app.py`, `vani/dashboard.py`).** New **Command center** tab at
  http://127.0.0.1:47840/ — type a task and send it into Deep's live worker queue (the same queue as voice / Phone
  Companion), see live state (idle / working / listening / paused, queued jobs, active brain), active & queued tasks
  with per-task Stop, Pause / Resume Deep (Trust Center pause: new AI tasks wait) and Stop all. Every portal command,
  stop and pause is written to the audit log (`kind=command`). Endpoints: `POST /api/portal/command`,
  `/api/portal/stop`, `/api/portal/pause` (same-origin JSON only). Wired in `Worker.start_services` via
  `live.configure(state=portal_command_state, command=portal_command, stop=request_stop)`.
- **Live voice transcript + voice audit (`vani/dashboard.py`, `vani/conversation.py`, `vani/live.py`).** New
  `voice_turns` table stores each Gemini Live user/assistant transcript line with session id, timestamp, reply latency
  (from speech end / user turn to turn complete), model, prompt/response tokens and cost. Every assistant turn also
  adds a `voice` audit event. New **Voice transcript** tab: voice KPIs (turns, sessions, avg reply latency, cost),
  session filter, and a chat-style transcript with per-turn latency/tokens/cost. `Conversation` generates a
  `session_id` per opened session, tracks `_turn_t0` (speech / tell / transcript arrival) and persists non-gated
  turns through `_store_turn`.
- **Google Forms autofill v2 — multi-page + custom field mappings (`vani/profile.py`).** After filling a page Deep
  looks for a visible **Next / Next page / Continue / Proceed / Aage / Agla** button inside the form and clicks it
  (up to 12 pages), waits for the page signature to change, then scans and fills the next page. **Submit / Send /
  Clear / Reset / Back / Previous are never matched or clicked.** Hidden pages are skipped when scanning choices.
  Custom question → profile-field mappings are stored encrypted in the vault under `formmap.*`: add them in the
  portal's new **Form mapping** tab (or `POST /api/portal/formmap`, `/api/portal/formmap/delete`), and `_match_key`
  checks them first (longest label wins) for both text inputs and radio/dropdown choices. Removing a mapping is exact
  (never fuzzy-deletes other memories). Payment/bank/password/OTP/Aadhaar/ID fields remain never autofilled.
  `autofill_page()` returns e.g. `Filled 7 field(s) from your profile across 2 page(s) … Selected: Male.` Verified
  against a real Chromium two-step Google-Forms-like page: 7 fields filled across 2 pages, Gender radio selected,
  Course dropdown selected, Aadhaar skipped, Submit never clicked.
- **Second Brain PDF v2 — local OCR, DPAPI-encrypted uploads, page citations & text preview (`vani/second_brain.py`,
  `vani/live.py`, `requirements.txt`).** New dependency `pypdfium2` (plus existing `winocr`): pages with no text layer
  (<20 chars) are rendered at 2× and recognized locally with **Windows OCR** (English) for up to 20 OCR pages per PDF
  (max 80 pages indexed). Empty / unreadable scans raise a clear error. Uploaded PDFs are saved **encrypted with
  Windows DPAPI** (`%LOCALAPPDATA%\Vani\brain_uploads\<name>-<hash>.pdf.enc`, magic `DEEPPDF1`) — same Windows user
  only; `add_pdf_path` / `_pdf_units` transparently decrypt, so reindex, remove and search keep working. Search
  results now include `page` (citation) for `#page=N` units; new `second_brain.doc_preview(path, max_chars)` and
  `GET /api/portal/doc?path=…` return the extracted text of any indexed document. The portal Brain tab shows
  OCR / encryption capabilities and each search result has a page pill + **Preview text** button.
- **Reuse already-open sites instead of duplicating tabs (`chrome-extension/background.js` 0.3.4,
  `vani/everyday_chrome.py`, `vani/quick.py`).** New bridge op `all_tabs` lists tabs across all Chrome windows.
  `EverydayChrome.open_site(url)` matches by host (ignoring `www.`): root URLs like “open YouTube” focus the existing
  tab (and its Chrome window), searches / specific pages on the same site navigate that tab, and a new tab opens
  only when no tab of that site is open or it is busy with another agent. `quick.run` uses `open_site` for `sites`
  and `search`; browsers without it keep the old `new_tab` path. Older bridges fall back to the current-window
  `tabs` op.
- **Clean logs: harmless COM first-chance warning filtered (`vani/app.py`).** `faulthandler` now writes through a
  pipe pump that collapses `Windows fatal exception: code 0x8001010d` (`RPC_E_CANTCALLOUT_ININPUTSYNCCALL`) reports
  into one line: `[com] ignored handled Windows COM first-chance 0x8001010d (no crash)`. Real crash reports (e.g.
  `0xc0000005` access violation) pass through unchanged. Pure filter `_filter_faulthandler_lines()` is unit-tested.
- **Tests:** new `tests/test_deep_phase1.py` (9 tests) covers command center endpoints/callbacks/validation/UI +
  worker queue, voice transcript/audit/`Conversation._store_turn`, custom mappings + safe removal, multi-page
  autofill flow (Next clicked, Submit never), scanned-PDF OCR + DPAPI-encrypted uploads + preview/portal endpoints,
  tab reuse (focus / navigate / busy / old-bridge / `quick.run`), and the faulthandler log filter. Offline suite:
  **621 passed**. UI smoke **41/41**.

## New in 0.15.0: Owner memory, personal greeting, unified portal, real screen awareness

- **Owner profile + CV/website memory (`vani/owner.py`, `vani/vault.py`, `vani/second_brain.py`).** On startup Deep
  seeds the owner's profile and owner facts into the encrypted DPAPI vault (only missing keys; later user edits are
  never overwritten) and indexes the owner's CV and website text into the local Second Brain. The public repo ships
  only generic placeholders: set `VANI_OWNER_PROFILE` to a local JSON profile (see `docs/OWNER_PROFILE.md`) or
  `VANI_OWNER_*` variables in `.env` to use your name, contact details, education, experience, skills, projects,
  certifications, awards and website. Owner facts are injected into Agent hints and Live answers; `owner_block()`
  identifies Deep as created by and belonging to the owner. The site's placeholder GitHub/LinkedIn links
  (`your-github-username` / `your-linkedin-handle`) are explicitly **not** treated as real profiles.
- **Greeting when Deep loads.** At `[vani] ready` Deep displays and speaks (Gemini TTS, or Windows SAPI fallback):
  **“Hello <owner first name>, how are you? I'm created by you. What kind of help do you need today?”**
  (`Worker._greet_startup`, `vani/owner.GREETING`). `Mouth.say(..., force=True)` allows this one greeting even while
  `VANI_SPEAK=false`; Settings → Live partner → **Greet Deep when it finishes loading** / **Speak the startup
  greeting aloud** (`VANI_STARTUP_GREETING=true`, `VANI_GREETING_SPEAK=true`) control it.
- **Google Forms & everyday autofill (`vani/profile.py`, `vani/commands.py`, Agent/Live `autofill_form`).** Profile
  fields expanded to 39 (gender, age, nationality, education, experience, certifications, achievements, projects,
  positions, extracurricular, languages, scores, work months, resume path, current company, etc.) with many aliases.
  The form scanner understands Google Forms `div[role=listitem]` question blocks, `[role=radiogroup]` choices and
  `[role=listbox]` dropdowns (not just native inputs): it fills text/textarea/email/tel/select fields, clicks matching
  radio/checkbox choices and picks dropdown options; payment/bank/password/OTP/Aadhaar/ID fields are still never
  filled. Commands like “fill this Google form”, “fill my details in this form”, “autofill this page” route locally
  to profile autofill; agent tool `autofill_form` and Live tool do the same. Verified with a Google-Forms-like DOM in
  real Chromium: name/email/college/skills filled, Gender → Male selected, Aadhaar skipped.
- **Real current-window / Chrome-tab awareness + Chrome focus fix (`vani/context.py`, `launch.py`, `agent.py`,
  `conversation.py`, `commands.py`, `app.py`).**
  - `context.current_context()` reports the actual foreground app/window (title + exe, e.g. OpenCode), the active
    Chrome tab (title/URL/profile) and open tabs/windows via the existing Deep Bridge connection without opening
    anything. Injected into every Agent task as `[current screen/window context]`; local quick commands “where am I”,
    “what's open right now”, “which window is open” answer instantly with zero AI tokens; Live gets tool
    `current_context`; Agent gets `current_context`.
  - **“Open Chrome” no longer opens a new Chrome when one is already open:** `launch.launch("chrome")` first finds an
    existing Chrome window (Win32 Z-order, restores minimized) and brings it to the front; it only launches Chrome
    when none exists. Electron apps like OpenCode are not misclassified as Chrome by their Chromium window class.
  - `Conversation` prompt explains: check `current_context` before opening Chrome/apps; answer “what is open / where
    am I” from it instead of guessing. Live screen frames still stream (deduped, idle-paused) for visual context.
- **Unified Dashboard + Agent Portal with automatic login (`http://127.0.0.1:47840/`).** The Live Dashboard is now a
  single-page portal for the owner with **auto-login** (localhost-only, auto cookie `deep_dash_session` +
  `X-Deep-Auto-Login` header, no login form):
  - **Overview & charts:** KPI cards (tasks, success rate, latency, task time, cost today/hour with “no limit” when
    unlimited, memories, brain docs), **14-day stacked activity bar chart**, **donut pies** for outcome split and
    task types, latency stats (avg/P95/max/total), top prompts and recent audit events.
  - **Prompts & tasks:** searchable/filterable table of every prompt with type (Form/Autofill, Browser/Web, Coding,
    Documents, Study, Second Brain, Screen, Game, Memory/Owner, etc.), source, model, steps, tool calls, latency,
    status and expandable full answer + tool trail.
  - **Audit log:** structured `audit_events` + `tasks` metadata in `%LOCALAPPDATA%\Vani\deep.db`; every task, every
    Agent tool call (`Agent._execute_traced`), every Live tool (`Worker._tool`), and portal/memory/brain action is
    recorded with timestamp, kind, name, detail/error, status (ok/done/failed/blocked/stopped), latency ms, model and
    task id. Search/filter/export JSON.
  - **Memory:** list/filter all encrypted-vault memories, add/update a key-value memory, delete a memory (also
    updates the Second Brain index and audit log); owner profile snapshot.
  - **Brain sources & PDFs:** add a **GitHub repo** (`owner/repo` or URL; metadata + README + file list + up to 16
    small source/doc files; optional `VANI_GITHUB_TOKEN` for private repos), **website URL** (readable text), **local
    folder/file path**, or **upload a PDF** (≤30 MB, saved to `%LOCALAPPDATA%\Vani\brain_uploads`, indexed page by
    page with pypdf); list/reindex/remove managed sources; local FTS search of attached PDFs/CV/notes/repos with
    snippets. `second_brain.search_context()` feeds top matches into Agent hints and Live tool `search_brain` answers
    from them with citations — no web search or extra AI lookup needed for attached documents.
  - **About my agent:** name/version, creator/owner, website, greeting, active brain + full provider fallback chain,
    reply language, orb/live-screen state, budgets, features enabled, current foreground window, memory/source/doc
    counts, owner details table, provider health and feature switches.
  - Existing `/api/dashboard`, `/api/report`, `/api/health` stay compatible (extended with audit + analytics).
- **Tests:** new `tests/test_deep_owner_portal.py` (7 tests) covers owner seeding/idempotency/search/context, Google
  Forms plan + browser flow, greeting + Settings toggles, current-window/Chrome-tab context, existing-Chrome focus,
  PDF/URL/GitHub managed sources + removal, and the portal HTTP API (auto-login cookie, charts/analytics, audit
  log, memory add/delete, source add/remove, PDF upload/search, CSRF/content-type validation). Offline suite:
  **612 passed**. UI smoke: **41/41**.

## New in 0.14.0: hideable orb, Hinglish replies, lower Live voice cost, honest $0 accounting, clean Doctor

- **Hide/show the floating orb — `Ctrl+Alt+H` (or tray → Show Deep orb).** The orb and on-screen answer cards can now
  be hidden while Deep keeps listening, talking, executing tasks and sitting in the tray. A Yes/No confirmation still
  appears even while hidden, so a task can never stall on an invisible prompt. Settings → Live partner has **Show
  floating orb + on-screen answers** and **Show / hide orb shortcut**; config is `VANI_ORB_VISIBLE` (default `true`)
  and `VANI_ORB_HOTKEY` (default `ctrl+alt+h`). Grouped with the existing shortcuts: `Ctrl+Alt+Space` listen,
  `Ctrl+Alt+X` stop work, `Ctrl+Alt+T` typing bar, `Ctrl+Alt+H` orb, `Ctrl+Alt+9` full quit. Live-verified: synthetic
  `Ctrl+Alt+H` logged `[orb] hidden` then `[orb] shown` and saved `VANI_ORB_VISIBLE` back to `true`.
- **Hinglish / reply-language control (`VANI_REPLY_LANGUAGE`, `vani/language.py`).** Pick **Auto** (match the user's
  language; an explicit Hindi/Hinglish sentence now gets natural Hinglish, never formal English), **Hinglish**
  (always short Roman Hindi + English), **Hindi** (Devanagari) or **English** in Settings → Live partner → Reply
  language. The rule is appended to the Gemini Live system prompt and every background Agent prompt (including the
  desktop-tools upgrade), without mutating the global base prompt. This PC’s `.env` uses `hinglish`. Custom
  instructions still come after the language rule so personal preferences always win.
- **Cheaper Live voice without any budget cap.** A real log turn re-sent **112,487 tokens ($0.101)** and another
  39,453 ($0.035) because screen frames accumulated for the whole open conversation. Fixes:
  - `vani/screen_stream.py`: unchanged screen frames are skipped with a 32×18 grayscale signature; an unchanged
    screen is resent at most once per heartbeat (default 12 s); streaming pauses after 45 s without user/assistant/tool
    activity. Tunables: `VANI_LIVE_SCREEN_IDLE=45`, `VANI_LIVE_SCREEN_HEARTBEAT=12`.
  - `vani/conversation.py`: **root-cause fix** — `send_frame()` no longer bumps `last_activity` (screen frames are
    not user activity and were preventing both the idle screen pause and the conversation idle timer); Live setup
    now defaults to compression trigger 16,000 / keep 8,000 tokens (was 24,000 / 10,000).
  - `vani/usage.py`: Live context hygiene reset threshold `VANI_LIVE_HARD_TOKENS` lowered **40,000 → 18,000**
    (fresh reconnect after a turn that re-sent more than that). This is not a money cap: `VANI_DAILY_BUDGET=0` /
    `VANI_HOURLY_BUDGET=0` still mean unlimited, voice is never paused by spend, and cost logging continues.
  - Startup log now prints the exact policy: `[config] live screen: on (every 1.5s while active; unchanged frames
    skipped, heartbeat 12s, pauses after 45s idle; in memory only)`.
- **True $0 accounting for free models (`vani/usage.py`).** SenseNova public-beta models (`sensenova-*`) and
  OpenRouter `:free` models are logged at **$0.000000** in `cost.csv` and the dashboard instead of the conservative
  generic $2.50/$10 per 1M tokens rate. DeepSeek Go list prices stay built in; other paid models keep the generic
  estimate; `VANI_PRICE_AGENT_IN` / `VANI_PRICE_AGENT_OUT` still override everything.
- **Dead API keys cleaned up + smarter Doctor.** Disabled the failing provider keys in `.env` by commenting their
  lines with a dated reason and preserving the original values in comments (xAI 400 invalid key; Hyperbolic 401
  invalid credentials; SambaNova 402 payment method required; Mistral 429 rate limit; OpenAI 429 no credits). Active
  configured chain is now six live-working providers: **SenseNova → NVIDIA Nemotron → OpenCode Go → Groq →
  OpenRouter → Gemini**. Deep Doctor’s live provider check also verifies the configured model appears in `/models`
  and reports `0 failed` with this chain (Chrome Bridge warning clears once Deep is running). To re-enable a provider,
  uncomment its `.env` line and add billing/credits or replace the key.
- **COM warning investigated (`Windows fatal exception: code 0x8001010d`).** This is
  `RPC_E_CANTCALLOUT_ININPUTSYNCCALL`, a handled Windows first-chance COM exception raised by the shell/Qt while the
  main thread is in `app.exec()` (observed right after `[vani] ready` and after Live turns). The process stays alive,
  the supervisor does not restart it, and voice continues; it is not an app crash. Genuine crashes appear as
  `access violation` or a non-zero exit code followed by a `[supervisor] ... VANI stopped ... starting her again`
  line. Diagnostic logging stays enabled; no code workaround was needed.
- **Tests:** 4 new tests (605 total) cover hidden-orb/confirmation flow, `Ctrl+Alt+H` binding/signal, orb/language
  Settings save, reply-language rules in Agent + Live setup, frame dedupe/heartbeat/idle pause, `send_frame` activity
  fix, $0 free-model accounting, and the 18k Live context guard. Budget fixtures now use a fixed midday clock so they
  stay deterministic just after local midnight. UI smoke: **41/41**.

## New in 0.13.5: full quit shortcut — Ctrl+Alt+9

- **Press `Ctrl+Alt+9` anywhere in Windows to completely close Deep.** It does the same safe full quit as tray
  **Quit Deep**: writes `quit.flag` first (so the supervisor does **not** restart Deep), unregisters all global
  hotkeys, stops the microphone listener, Live conversation, screen stream, services, tray icon and floating orb,
  then exits. It is different from:
  - `Ctrl+Alt+X` — stop only the current work/listening; Deep keeps running.
  - `Esc` twice — emergency stop current tasks; Deep keeps running.
  - clicking `×` on the pill — stop the current listening/answer; Deep keeps running.
- **Configurable:** `VANI_QUIT_HOTKEY` in `.env` (default `ctrl+alt+9`; Settings → Live partner → **Quit Deep
  shortcut**). Other shortcuts: `VANI_HOTKEY` (listen, `ctrl+alt+space`), `VANI_STOP_HOTKEY` (`ctrl+alt+x`),
  `VANI_TYPE_HOTKEY` (`ctrl+alt+t`). The tray menu item now shows the active shortcut: **Quit Deep  (ctrl+alt+9)**.
- **Implementation:** `Config.quit_hotkey` loaded from `VANI_QUIT_HOTKEY`; `Bridge.quit_requested` Qt signal carries
  the hotkey callback safely from the Win32 hotkey thread to the Qt main thread, where `quit_vani()` marks quit and
  calls `app.quit()`; `_hotkey_bindings()` registers `"quit": ("ctrl+alt+9", bridge.quit_requested.emit)` alongside
  listen/stop/type. `parse_hotkey("ctrl+alt+9")` → `Ctrl+Alt+9`.
- **Live verification on this PC:** after restart, log showed `[hotkey] ctrl+alt+9 -> quit`; synthetic global
  `Ctrl+Alt+9` closed all 4 Deep/supervisor processes (0 remaining), unregistered hotkeys, and supervisor logged
  `Vani was quit from the tray; not restarting` — it did **not** restart. Deep was then started again fresh at
  21:15:13 with the hotkey registered and `[vani] ready`.
- **Tests:** one new test (`test_quit_hotkey_binding_and_queued_signal`) plus updated defaults/Settings/hotkey-parser
  assertions. Offline suite: **601 passed**. UI smoke: **41/41**.

## New in 0.13.4: live API check, order SenseNova → Nemotron → OpenCode, refreshed models

- **Requested priority order is live in `.env`:** `VANI_PROVIDER=sensenova` and
  `VANI_FALLBACK_ORDER=nvidia,opencode`. The configured chain now starts:
  **1. SenseNova** (`sensenova-6.9-flash`) → **2. NVIDIA Nemotron** (`nvidia/nemotron-3.5-super-vl-120b-a12b`) →
  **3. OpenCode Go** (`deepseek-v4.1-flash`) → Groq → OpenRouter → SambaNova → Mistral → xAI → Hyperbolic → Gemini →
  OpenAI.
- **All 11 configured providers were checked live (real API calls, 20 Dec 2026, no keys printed):**

  | Order | Provider | Model tested | Live result |
  |---:|---|---|---|
  | 1 | SenseNova | `sensenova-6.9-flash` | ✅ `/models` 4 models, chat OK 2.7 s, **tool call OK 1.6 s** |
  | 2 | NVIDIA Nemotron | `nvidia/nemotron-3.5-super-vl-120b-a12b` | ✅ `/models` 33 models, chat OK 1.5 s, **tool call OK 1.5 s** |
  | 3 | OpenCode Go | `deepseek-v4.1-flash` | ✅ chat OK 1.9 s, **tool call OK 2.9 s** (Go has no `/models` list check) |
  | 4 | Groq | `openai/gpt-oss-120b` | ✅ `/models` 11 models, chat OK, **tool call OK** |
  | 5 | OpenRouter | `nvidia/nemotron-3.5-super-vl:free` | ✅ `/models` 448 models, chat OK, **tool call OK** |
  | 6 | SambaNova | `gpt-oss-120b` | ⚠️ `/models` OK (4 models); chat **HTTP 402 payment method required** |
  | 7 | Mistral | `mistral-small-latest` | ⚠️ `/models` OK (51 models); chat **HTTP 429 rate limit exceeded** |
  | 8 | xAI | `grok-3-mini` | ❌ **HTTP 400 Incorrect API key provided** |
  | 9 | Hyperbolic | `meta-llama/Llama-3.3-70B-Instruct` | ❌ **HTTP 401 invalid credentials** |
  | 10 | Gemini | `gemini-3.5-flash-lite` | ✅ `/models` 75 models, chat OK 2.5 s (also Deep's voice/listening provider) |
  | 11 | OpenAI | `gpt-5.4-mini` (auto) | ⚠️ `/models` 95 models; chat **HTTP 429 no credits remaining** |

- **Stale models replaced with live-verified current ones** in `vani/providers.py`, `.env.example` and this PC's
  `.env`:
  - NVIDIA: old `nvidia/llama-3.3-nemotron-super-49b-v1.5` returned **HTTP 410** → now
    `nvidia/nemotron-3.5-super-vl-120b-a12b` (also options: `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning`,
    `nvidia/nemotron-3.5-lightning-30b-a3b`; all three verified chat + tool calling; `nemotron-3-ultra-550b-a55b`
    returned 400, `nemotron-3.5-decision-8b` 404, `nemotron-3.5-bolt-e4b` timed out).
  - Groq: old `llama-3.3-70b-versatile` returned **HTTP 404** → now `openai/gpt-oss-120b`
    (options `openai/gpt-oss-20b`, `qwen/qwen3.8-27b`; all verified chat + tools).
  - OpenRouter: old `nvidia/llama-3.3-nemotron-super-49b-v1:free` returned **HTTP 404** (retired) → now
    `nvidia/nemotron-3.5-super-vl:free` (plus free Nano Omni and Lightning options; all verified chat + tools).
  - SambaNova: model refreshed to `gpt-oss-120b` (its `/models` now lists GLM-5.3, MiniMax-M3.1-Flash,
    gemma-4-31B-it, gpt-oss-120b); the account still needs a payment method before chat works.
- **Invalid/limited keys were left in `.env` untouched** (xAI, Hyperbolic, OpenAI credits, SambaNova billing,
  Mistral 429); automatic fallback logs the failure and moves to the next provider. Replace or clear those keys if
  you want a clean Doctor report.
- **Test isolation fixed for real populated `.env`:** `PYTHON_DOTENV_DISABLED=1` is now honored by
  `config.load_config()` and `agent.py`'s import-time `load_dotenv`, and all provider prefixes (including
  `SENSENOVA_`) are cleared in test fixtures, so offline tests never read the user's real keys or `.env`.
- **Tests:** `tests/test_deep_providers.py` now 12 tests (added the exact top-three order assertion); default-model
  and Settings assertions updated to the refreshed models. Offline suite: **600 passed**. UI smoke: **41/41**.

## New in 0.13.3: SenseNova API provider (free public beta, high limit)

- **New provider `sensenova` — SenseNova / SenseTime**, now one of **16 AI providers** in the unified
  OpenAI-compatible layer (`vani/providers.py`). Default endpoint `https://token.sensenova.ai/v1`; mainland-China
  keys can override with `SENSENOVA_BASE_URL=https://token.sensenova.cn/v1`. Models verified from the official docs
  (20 Dec 2026): **`sensenova-6.9-flash`** (default; stronger multimodal agent) and
  **`sensenova-6.8-flash-lite`** (lighter/faster, also draws from a separate free Flash-Lite points pool).
  `sensenova-u1.6-lite` is image-generation only and is not used as a chat model.
- **Free during public beta** with generous rolling point quotas (docs list a general pool of 120k points / 5 h and
  1.2M / week, plus a Flash-Lite exclusive pool of 60k / 5 h and 600k / week; subject to SenseTime's console terms).
  Get a key at <https://platform.sensenova.ai/console/keys> and paste it in **Settings → AI providers → SenseNova
  (SenseTime)** (or set `SENSENOVA_API_KEY` in `.env`).
- **Reasoning tuned for voice speed:** SenseNova enables thinking mode by default (`reasoning_effort=high`). Deep
  sends `reasoning_effort="low"` for agent tool-calling steps, `"none"` for fast router/guard calls, and enough
  `max_tokens` (8192 for program writing, 4096 for honest stops, at least 512 for shared helper calls) so hidden
  reasoning cannot crowd out the visible answer. Multi-turn tool calls send back only `content` + `tool_calls`
  (never `reasoning_content`), matching SenseTime's recommended practice.
- **Everywhere a provider belongs:** Settings and Onboarding show the SenseNova key/model row (model dropdown plus
  free-text override); `SENSENOVA_API_KEY`/`SENSENOVA_MODEL`/`SENSENOVA_BASE_URL` are supported; aliases
  `SenseTime`, `Sense Nova`, `SenseNova AI`, `sn` resolve to `sensenova`; encrypted sync carries `SENSENOVA_*`
  keys; Deep Doctor's missing-key hint mentions SenseNova; provider ordering puts SenseNova right after OpenCode Go.
- **This PC's `.env`:** `VANI_PROVIDER=sensenova`, `SENSENOVA_MODEL=sensenova-6.9-flash` and an empty
  `SENSENOVA_API_KEY=` placeholder were added (no existing key changed). The key was not available to the assistant,
  so until it is pasted the automatic chain keeps using **OpenCode Go V4.1 Flash** as the active provider; once the
  key is saved, **SenseNova becomes Main AI** and OpenCode Go remains the first fallback.
- **Tests:** `tests/test_deep_providers.py` grew from 8 to 11 (registry/aliases/options, chain + config precedence,
  Settings UI save, fake-HTTP checks that SenseNova requests include tool calling + `reasoning_effort=low`/`none`).
  Updated onboarding (16 rows) and encrypted-sync (`SENSENOVA_API_KEY`) assertions. UI smoke: **41/41**.

Offline suite at 0.13.3: **599 tests** (596 + 3 new in `tests/test_deep_providers.py`). UI smoke: **41/41**.
Note: no live SenseNova key was present on this PC, so endpoint/model verification used the official docs and a
local OpenAI-compatible fake server, not a paid/real SenseNova call. Paste a key in Settings to go live.

## New in 0.13.2: remove all budget limits (unlimited mode)

- **`VANI_DAILY_BUDGET=0` and `VANI_HOURLY_BUDGET=0` now mean NO LIMIT.** `usage.limits()` also accepts
  `off`, `none`, `unlimited`, `no`, `false`, `disabled`, `no limit` (case-insensitive) as unlimited. With a limit
  of 0, `usage.blocked()` always returns `""`; `check_turn` never stops the conversation for money (only cost
  logging, the expensive-turn note and the >40k-token context trim remain). Cost logging in `cost.csv` and the
  dashboard stay active so you can still see spending.
- **Voice/typed commands to remove limits** (local, work even while paused): “remove all budget”, “remove all
  budgets”, “remove budget”, “turn off budget”, “disable budget”, “no budget”, “unlimited budget”, “remove budget
  limits”, “no spending limit” → clears both daily and hourly limits; “remove daily budget” / “turn off daily
  limit” / “no daily budget” and “remove hourly budget” / “turn off hourly limit” / “no hourly limit” clear just
  that one; “set daily budget to 0” or “hourly budget 0” also clears it. `usage.run("off")` writes
  `VANI_DAILY_BUDGET=0` and `VANI_HOURLY_BUDGET=0` to `.env` and applies them live.
- **Settings → Live partner → Budget:** both spin boxes now go down to **$0.00**, shown as **“No limit”**
  (`specialValueText`); saving `0` writes 0 to `.env`. Setting a positive value later re-enables that cap.
- **Accurate pause help:** the pause message now suggests the matching command — hourly pause → “increase hourly
  budget by 1 (or 'remove all budget')”, daily pause → “increase daily budget by 2 (or 'remove all budget')” — and
  points to Settings → Live partner → Budget / midnight reset.
- **`.env.example`** now ships with `VANI_DAILY_BUDGET=0` and `VANI_HOURLY_BUDGET=0` (no budget by default);
  the spending guard is entirely opt-in via env or Settings. This PC’s `.env` has been set to 0/0.
- **Tests:** `tests/test_deep_budget.py` grew from 7 to 10 (remove-all parsing, unlimited limits/blocked/check_turn,
  Settings No-limit controls and re-enabling a cap).

Offline suite at 0.13.2: **596 tests** (586 + 10 in `tests/test_deep_budget.py`). UI smoke: **41/41**.

## New in 0.13.1: budget guard fixes — what to do when “Voice paused: today's budget is used up”

The spending guard compares today's recorded spend in `%LOCALAPPDATA%\Vani\cost.csv` (voice turns + AI agent calls)
against `VANI_DAILY_BUDGET` (default $3) and the rolling hour against `VANI_HOURLY_BUDGET` (default $1), and resets
by itself at local midnight.

- **Raise it instantly, even while paused:** press **Ctrl+Alt+T** (typing bar) and type
  **“increase daily budget by 2”** (or “set daily budget to 6”, “increase hourly budget by 0.5”). The local command
  updates `.env` and the running app immediately — voice wakes again on the next try, no restart needed.
  **“show my budget”** reports today's spend, the hourly spend, what's left and whether voice is paused.
- **Settings controls:** Settings → **Live partner (Skydive-style)** now has **Daily budget ($/day)** and
  **Hourly budget ($/hour)** spin boxes (saved to `.env` as `VANI_DAILY_BUDGET` / `VANI_HOURLY_BUDGET`).
- **No more wasted paid turns while paused:** previously the tray/hotkey “Listen now” path opened the Live
  websocket without checking the budget, so each click connected, used one billable turn, and was closed again by
  the guard. `Worker.open_talk` now checks `usage.blocked()` before opening: it replies with exact instructions
  (typing bar command or Settings path) and never opens a paid conversation while the budget is exhausted.
- **Clear instructions everywhere:** the pill, Windows notification and budget-stop message now say:
  “Voice paused: … Fix it now: press Ctrl+Alt+T and type 'increase daily budget by 2' (or 'set daily budget to 6'),
  or open Settings → Live partner → Budget. It also resets by itself at midnight.”
- **Live prompt:** the Live model knows budget quick commands (“show my budget”, “increase daily budget by 2”) and
  is told never to guess budget numbers — it routes them to the local command so Deep's real spending guard answers.

Offline suite at 0.13.1: **593 tests** (586 + 7 in `tests/test_deep_budget.py`). UI smoke: **41/41**.

## New in 0.13.0: Skydive-style live partner — live screen view, on-screen guidance, typing bar, custom rules

OpenAI's **Skydive** (the ChatGPT desktop computer-use partner built from the October 2025 **Sky** acquisition)
was studied from OpenAI's “Meet Skydive” announcement, the ChatGPT Learn Skydive docs, the Help Center guide and
The Verge's hands-on. Deep now has the same core way of working with you on screen:

- **Live screen view (`vani/screen_stream.py`).** While the Gemini Live conversation is awake, Deep sends a small
  JPEG frame of the primary screen (960 px wide, quality 55) every 1.5 s as `realtimeInput.video`, so she sees
  what is on screen continuously while you talk and while background tasks work. Frames are kept in memory only
  (never written to disk), pause automatically when the conversation sleeps, the budget guard blocks AI work, or
  you say “stop watching my screen” (“watch my screen again” resumes). Toggle: Settings → Live partner, or
  `VANI_LIVE_SCREEN=false` / `VANI_LIVE_SCREEN_INTERVAL`. Verified live: a synthetic screen frame reading
  “HELLO SKYDIVE 123” was correctly read back by Gemini Live.
- **Point at things on screen (`vani/guide.py`, `annotate_screen`).** Local Windows OCR finds a label/control on
  the current screen (one screenshot + one OCR pass; nothing leaves the PC for locating) and Deep draws a
  Skydive-style pointer over it: **arrow, circle, box, highlight, underline or pointer** plus an optional text
  bubble. Say “point to the Save button”, “circle Download on my screen”, “underline the mic icon”, “highlight
  the search bar”, “show me where Save is on screen” (or the Live model calls `annotate_screen` with a short
  label). If it isn’t visible, she says so honestly. The local quick commands are in `vani/commands.py`
  (`annotate`), and OCR boxes come from `vision.find_text`/`guide.locate_in_ocr`.
- **Persistent, restyleable screen notes & drawings (`vani/screenart.py`, `vani/artoverlay.py`).** Notes,
  drawings and annotations now **stay until you clear them** (Skydive-style; the repaint timer stops once the
  drawing animation ends, so persistent art costs no CPU). Write with **bubbles** (“write on the screen in a dark
  bubble: …” / `background`), custom sizes (“in huge text”, small/medium/large/huge) and colours (“write in red
  on the screen: …”). Change the newest note: “write that in red”, “make the text blue”, “make it way bigger” /
  “smaller”, “give it a blue bubble”, “add a dark background”. Remove just the newest: “get rid of that”,
  “remove the last note”, “clear that” (`action="clear_last"`); “clear the screen” / “remove the drawing” clears
  everything. `screen_art` tool accepts `action` draw/write/restyle/clear_last/clear, `background`, `size`,
  `stay`, `position`, `color`, `subject`, `text`.
- **Floating typing bar — type or talk in the same session (`vani/commandbar.py`).** Press **Ctrl+Alt+T** (or
  tray → “Type to Deep”) from any app to open a small floating bar at the top of the screen. Enter sends, Esc
  hides. If the Live voice conversation is awake the typed text goes straight into that same session (so you can
  correct/steer mid-task just like Skydive); otherwise it starts a normal typed task. Shortcut configurable with
  `VANI_TYPE_HOTKEY`.
- **Double-Esc emergency stop (`vani/hotkeys.py`).** Pressing **Esc twice within one second** closes the typing
  bar and stops the current work (tasks, Live audio, game/meeting) — implemented by polling
  `GetAsyncKeyState(VK_ESCAPE)` on the hotkey thread, with no low-level keyboard hook. Disable with
  `VANI_DOUBLE_ESC=false`.
- **Full-quit shortcut — Ctrl+Alt+9 (`vani/hotkeys.py`, `vani/app.py`, `VANI_QUIT_HOTKEY`).** Closes Deep
  completely from any app: same safe quit as tray **Quit Deep** (stops mic, orb, Live session, services, hotkeys,
  and prevents the supervisor restarting). Configurable in `.env` / Settings → Live partner → Quit Deep shortcut.
- **Custom instructions (`VANI_CUSTOM_INSTRUCTIONS`, Settings → Live partner).** Standing rules/preferences
  (“Use Apple Mail for email. Keep answers short.”) are appended to the Gemini Live system prompt and to every
  background agent’s system prompt (and survive system-prompt upgrades). Multi-line text is stored safely in
  `.env` using `\n` escapes.
- **Action speed (`VANI_ACTION_SPEED`).** Deliberate / Balanced / Fast controls the mouse glide (smooth eased
  movement instead of a jump) and paste settle timing in `system._mouse` / `desktop._paste_text`, independent of
  the AI model — like Skydive’s mouse speed slider. Selectable in Settings → Live partner.
- **Session controls (`vani/session.py`).** “reset your memory” / “start a fresh session” clears conversation
  history, the Live session handle, screen art and any running game; “stop watching my screen” / “screen off”
  and “watch my screen again” / “screen on” pause and resume live screen frames. The Live prompt teaches the
  model to route these local commands and explains the live view and annotation tools.
- **Side-by-side with Skydive:** Deep still differs in that it uses its existing multi-provider/agent stack
  rather than GPT-6 native computer-use speed tiers, its annotation overlay is click-through (remove by voice
  rather than hovering an X), and usage is guarded by Deep’s own budgets/cost log rather than ChatGPT plan
  limits.

Offline suite at 0.13.0: **586 tests** (563 + 23 in `tests/test_deep_skydive.py`). UI smoke: **39/39**.

## New in 0.12.2: drawing & writing over any screen + games Deep actually plays with you

You no longer get “I’ll open a website for you” for drawing or games. Deep now draws on top of whatever is open
and plays six games against you in her own window.

- **Screen drawing & handwriting overlay (`vani/screenart.py`, `vani/artoverlay.py`).** A transparent,
  click-through, always-on-top window (`WS_EX_TRANSPARENT | WS_EX_LAYERED | WS_EX_NOACTIVATE`, verified on
  Windows) covers the screen without taking focus or blocking the mouse. Say **“make a drawing on my screen
  randomly”**, “draw a cat on my screen”, “sketch a house at the top right”, “make a doodle in blue”, etc.
  Built-in vector sketches (28): cat, dog, house, sun, flower, star, heart, smiley, tree, car, rocket, fish,
  butterfly, rainbow, cloud, moon, mountain, robot, bird, ice cream, pizza, boat, balloon, crown, ghost, music
  note, lightning, spiral — plus a unique procedural **random doodle** (loops, stars, waves, dots) every time
  `random` is chosen. Strokes draw themselves one by one with a pen effect, have bright colours with a dark halo
  (readable on dark and light apps) and fade after ~18 s. Placement is random (avoiding recent art) unless you
  name a place (top left, center, bottom right, …).
- **Writing words on the screen.** “write on the screen: Pancho is a real boss”, “write ‘Pancho is a real boss!’
  on my screen”, “Pancho is a real boss, write on the screen”, “screen par likho: …” write the **exact words**
  (case, punctuation and Devanagari/Unicode preserved) in a handwriting font (Segoe Print / Ink Free / Comic
  Sans MS), rotated slightly, at a random free spot on the open screen (or where you say: top right, center…).
  Long text wraps to at most 4 lines and scales down (limit 240 characters). “clear the screen” / “erase the
  drawing” wipes it at once. Text is never logged and nothing opens.
- **Live voice tools.** The Gemini Live conversation has `screen_art` (`subject`, `text`, `position`, `color`,
  `clear`, `user_words`) and an explicit prompt: drawing/writing is never a browser task, text stays verbatim.
  The local quick parser handles the same commands when the job goes through `start_task` or typing, so both
  paths work.
- **Games Deep plays with you (`vani/gamehub.py`, `vani/gamewindow.py`).** Six complete games in a dark,
  always-on-top Qt window — you can **click** the board/cards/keys/buttons or **just say your move** (Live tool
  `play_game` with `start` / `move` / `restart` / `stop` / `status`); Deep answers immediately, no AI call needed
  for game logic:
  - **Tic-Tac-Toe** (also “zero kata”, “XO”, “x and o”): perfect minimax (hard, default) / medium / easy;
    Deep is O, you are X; say “you start” to let her open. Click a square or say center/top left/bottom right/1-9.
  - **Connect Four**: 6×7 board, gravity, four-in-a-row detection, alpha-beta AI that blocks and takes wins;
    click a column or say “column 4” (1-7).
  - **Rock-Paper-Scissors**: first to 3 by default (“best of 5”, “first to 2”, “one round”); recognizes rock/stone,
    paper/kagaz, scissors/kainchi; click the cards or speak.
  - **Guess the Number**: Deep thinks of a number (1-100, or “between 1 and 50”) and answers higher/lower;
    or say “you guess” and she binary-searches your number while you say higher/lower/correct. Compound number
    words (“forty two”) work. On-screen Lower/Correct/Higher buttons in Deep-guesses mode.
  - **Hangman**: 42-word bank with category hints, gallows that draws itself letter by letter, A-Z on-screen
    keyboard, letter or whole-word guesses, 6 lives; click keys or say “letter A”.
  - **Memory Match**: 4×4 cards (8 pairs); Deep remembers every card shown and takes her turn after your miss;
    click cards or say “flip 5”; pairs are tracked and the winner is announced.
  Every game shows a live status line, score, hover feedback and a hint; “play again”/“rematch” resets the round
  (scores persist across rounds/rematches), “stop game”/Esc/window X closes it. When a game is active, short
  voice moves (“center”, “rock”, “42”, “letter A”, “higher”, “column 4”, “flip 5”, “play again”) are routed
  straight to the game in typed/Whisper mode too; clicks make Deep react in a live voice conversation. Tray →
  **Tools → “Draw on screen & play games”** has one-click entries for every drawing action and game.

- **Clean exit (no crash on Quit Deep).** The live log showed a native `Windows fatal exception: access
  violation` with `<no Python frame>` at the moment of quitting. The `keyboard` library's low-level Windows
  keyboard hook could fire its ctypes callback during interpreter teardown. Global hotkeys now use Win32
  `RegisterHotKey` on a small dedicated message-loop thread (`vani/hotkeys.py`) that unregisters cleanly on
  stop; the microphone listener (`Listener.stop`), alert watcher (`AlertWatcher.stop`), Live conversation, UIA
  worker and Qt overlays are also shut down in order on quit so no native callback runs while Python exits.

Offline suite at 0.12.2: **563 tests** (534 + 29 in `tests/test_deep_screenplay.py`). UI smoke: **32/32**
(includes hotkey register/fire/unregister, art overlay rendering, click-through attributes, all 6 game windows
and real board click routing).

## New in 0.12.1: reliability fixes from real everyday use

After 0.12.0 was used for real work, the live log and Windows event state showed a few concrete causes behind
“mic not working”, wrong app opens, slow dictation and random exits. 0.12.1 fixes those causes:

- **One UI Automation thread (`vani/uia.py`).** UIA/COM used to be initialized and torn down on changing
  threads while cached control objects survived, producing `COMError (-2147220991)` and native access-violation
  crashes. All UIA work (desktop state, system tray/alerts, coding window text, workflows, Filmora eyes) now
  runs on one long-lived `deep-uia` worker through `uia_call(fn, *args, timeout=...)`; COM is initialized once
  and never uninitialized while controls are alive. Encountered exceptions are re-raised to the caller.
- **Strict, Win32-based window matching (`vani/desktop.py`).** Window listing uses Win32/process metadata (no
  COM), includes minimized windows, skips cloaked/tool/own windows, and matches canonical app names/aliases and
  exact exe hints instead of fuzzy difflib. “Microsoft Word” can no longer open “Microsoft To Do”; browser tabs
  whose titles merely mention an app never count as that app; unknown or misspelled apps fail honestly. Start
  Menu shortcuts are matched exactly (and never from Uninstall entries).
- **Fast exact dictation.** “write this …”, “type this …”, “write this in Notepad: …”, Hindi “likho: …” are
  parsed locally before punctuation cleanup, so wording, numbers, punctuation and Hindi text are preserved.
  The Live voice tool `type_text` (and `Worker._tool("type_text")`) pastes the exact text straight into the app
  in front (or a named app) with `desktop.type_text_now` — no agent job, no model round-trip. Dictating into
  Deep’s own settings/dialog, the desktop, secret-looking windows (`.env`, credentials, password managers) is
  refused; Trust Center pause and `never_submit` rules are honored; typed text is never written to the log.
  `_paste_text` waits adaptively (0.4–1.4 s) before restoring the previous clipboard, so slow apps receive the
  paste reliably.
- **Reliable window controls.** Local commands and agent tools can **maximize**, **minimize** and **close**
  apps/windows (`maximize Word`, `minimize this window`, `close Chrome`, `close Claude and VS Code`). Closing
  always asks for confirmation first; results are checked (foreground/zoomed/iconic/handle) and reported
  honestly.
- **“Open Deep settings”** opens Deep’s own Settings dialog via a named Win32 event / `--settings` fallback
  (never a web search or `chat.deepseek.com`). The Live voice model gets an `open_settings` tool for it.
- **Smarter voice setup.** Live setup now requests high speech-onset/end sensitivity with 550 ms silence and
  300 ms prefix padding. Listener has sensitivity levels: **high** (default; catches soft speech and quiet
  mics), **normal** (previous default) and **low** (noisy rooms), selectable in Settings → Listening along
  with the **Microphone** device (system default or any input device; missing devices fall back to default and
  are logged). `test microphone` records 1.2 s and reports the selected device, peak/RMS and an honest silence
  warning. `Deep Doctor` shows the selected device/sensitivity and does a live level check.
- **No silent automatic model upgrade.** Complex tasks only try `VANI_STRONG_MODEL` when it is explicitly set;
  0.12.0’s implicit V4.1 Flash → V4 Pro upgrade caused 402 errors on the OpenCode Go key, so it was removed.
- **Stay running.** Desktop and Startup shortcuts now launch `pythonw -m vani --supervise`, so a crash is
  restarted instead of leaving the mic/tray dead. Uncaught thread exceptions are written to `vani.log` with the
  thread name. Dashboard task history orders equal timestamps deterministically by id.

Offline suite at 0.12.1: **534 tests** (509 existing + 25 in `tests/test_deep_reliability.py`); UI smoke 22/22
(0.12.2 grows these to 562 and 31/31).

## New in 0.9.0: five everyday superpowers

All five are reachable by voice, typed commands or the tray **Tools** menu. Local actions cost zero tokens; the
AI-assisted steps make one small model call that is counted against the same daily/hourly budget.

1. **Smart selection actions (`vani/selection.py`)** — select text in Chrome, Word, Notepad, Gmail or any app and
   trigger an action from the tray **Tools → Selected text** menu or the voice commands above. Deep copies the
   selection with Ctrl+C, sends only that text to the model, and pastes the result back over the selection for
   fix/translate/polite/shorten/professional/friendly/bullets. Reply, summarize and explain are never pasted over
   the source: they are shown and copied to the clipboard. Selections over 8,000 characters or containing
   passwords/keys/tokens are refused before any model call. Uses your intended language (English, Hindi, Hinglish).
2. **Personal memory vault (`vani/vault.py`)** — facts and preferences are stored locally in
   `%LOCALAPPDATA%\Vani\vault.dat`, encrypted with Windows DPAPI (only your Windows account can unlock it;
   plaintext fallback only if DPAPI is unavailable). Relevant facts are added to the agent's context automatically
   (for example when filling forms), capped at ~700 characters per task so unrelated memories cost no tokens.
   Commands: remember / ask / recall / forget / clear (clearing asks for confirmation). Case of values is kept.
3. **Watch & Act, reminders and routines (`vani/watchers.py`)** — persisted in `watchers.json` and driven by one
   background thread in the tray app:
   - **Text watch (zero tokens):** “watch this page for `<text>`” checks `document.body.innerText` (case-insensitive)
     in that tab every 30 s through the extension and notifies once when it appears.
   - **AI-written page watch:** “watch this page and tell me when `<condition>`” asks the model once for a safe,
     read-only JavaScript expression using the page's current text, validates it (single expression, no
     assignments, clicks, navigation, fetch, cookies or storage), then polls locally with zero further tokens.
   - **Reminders:** one-time “remind me in N minutes/hours to …” or “remind me at 4:30 pm to …”.
   - **Routines:** “every day / morning / evening / night / monday… at 9 am `<command>`” runs that command at that
     time (once per day) through the normal task pipeline.
   - Watchers stop themselves and tell you if the tab closes, the bridge disconnects, or five checks fail.
     `list watchers` shows everything; stop by “stop watching”, “stop all reminders”, or “stop routine 2”.
4. **Recorded workflows (`vani/workflows.py`)** — “learn this as `<name>`” starts recording every successful
   Chrome action Deep performs (navigate, new tab, click, type, select, key, scroll, back), “save learning” stores
   the recipe in `workflows.json` (max 80 steps / 60 workflows), and “run workflow `<name>`” replays it through the
   extension with **no model calls**. Typed text is never saved: each typing step becomes a slot (`input1`,
   `input2`, …, or `{{query}}` in a URL) supplied at run time, e.g.
   `run workflow results check with 2024CS101` or `run workflow pair form with input1=first, input2=second`.
   Replay verifies each target from the live page state, stops at the first missing element with the step number,
   and asks for confirmation before clicking anything that looks like submit/send/pay/delete/apply/book.
   Recording ignores replay actions, and replay refuses a tab owned by another task.
5. **Study mode (`vani/study.py`)** — reads the current page or YouTube lecture (captions via `youtube.com`'s
   caption track when available, otherwise the visible page text) and makes:
   - Markdown **study notes** (overview, key concepts, facts/formulas, examples, exam-style questions, recap),
   - a multiple-choice **quiz** with the answer key at the end (5 questions),
   - **flashcards** as an Anki-friendly CSV (UTF-8 BOM, Front/Back columns) for 8–12 cards,
   - a **simple explanation** in easy words with an analogy,
   - **topic finding** (“find the part about …”): on a transcript this is local keyword scoring and costs **zero
     tokens**, returning timestamps/links like `At 1:05 (…&t=65s): …`; on a plain page it returns the closest
     sentences. Files are saved to `%LOCALAPPDATA%\Vani\notes`; “open latest notes” opens the newest file.
   Notes/quiz/flashcards/explain each make one structured model call (large source context is clipped to 12,000
   chars head+tail) and report failures honestly instead of inventing output.

The tray **Tools** menu exposes Selected text, Study, Workflows, Watch & routines, and Memory (remember, recall,
forget, clear). Everything above uses the existing OpenCode Go client/session headers and budget guard.

## New in 0.12.0: every feature below has its own on/off switch in Settings → Features (32 switches)

Every capability calls `vani/features.py::on(id)` at use time, so switches saved in Settings → Features (or
`VANI_*` variables in `.env`) take effect immediately for checks and on restart for network/voice settings. The
default that keeps risky automation safe is OFF for: **Auto-write, Auto-continue, System audio, Remote approvals,
Encrypted sync** and **Plugin sandbox**; everything else defaults ON. An **Emergency pause** checkbox (or saying
“pause deep” / “resume deep”) stops new AI tasks until resumed. `.env.example` lists all 32 `VANI_*` switches.

### 1. Coding Companion + Project Brain (`vani/coding.py`, `vani/project_brain.py`)
- **Roadmap phases:** `make a roadmap for <goal>` writes `roadmap.md` (AI-planned when a brain is available, otherwise
  a sensible 3-phase plan) in the active project or `%LOCALAPPDATA%\Vani\coding\roadmap.md`. Phases are
  `## Phase N: title`, prompt text, optional `Tests:` bullets (`pytest -q`, `npm test`, lint/build commands).
- **Start/run:** `start coding companion in <project folder> [for <goal>]` / `start coding companion` (active
  project). Deep types the phase prompt into the coding window only when **Auto-write** or **Auto-continue** is ON
  (Auto-continue also presses Enter). With both off it still watches and runs tests; say `send next phase` to type
  manually or `coding phase done` to advance.
- **Screen watching:** `background_watch` (started by the tray app) reads the coding window (UI Automation text,
  OCR fallback) when **Screen watching** is ON, detects finished phases (“done”, “all tests passed”, “implementation
  complete”, prompt returned, ✓…), ignores identical repeated screens and runs the phase's tests in the project.
- **Tests + safety:** tests pass → next phase (auto-sent only when auto-write/continue is ON, otherwise `waiting`).
  Tests fail → one fix prompt per attempt (with the failing lines), pauses after `max_retries` (2) consecutive
  failures. Dangerous prompts/test commands (`rm -rf`, `format c:`, `drop database`, `git push --force`, deploy,
  `curl | sh`, shutdown/diskpart…) are always refused and pause. A used-up AI budget or Trust Center Pause also
  pauses the companion.
- **Live Preview:** `coding companion status` / `live preview` → phase, elapsed + phase time, tests
  (not run / passed / failed), attempts, latest error; shown on the status pill while busy, live dashboard and phone.
- **Project Brain:** `index project <folder>` builds a local SQLite index (symbols from Python `ast` + JS/TS/Go/
  Rust/Java regex extractors, files, summaries, imports, git commits) in `%LOCALAPPDATA%\Vani\project_brain.db`;
  unchanged files are skipped and the indexed folder becomes “my project”. Queries: `where is <name> in my project`,
  `project search my project for <words>`, `what changed in my project [since …]`, `review my diff` (AI review when
  available, local heuristic for eval/secrets/bare except/TODO/shell=True/debug prints otherwise), `which files will
  this change affect`, `update project state` (writes `PROJECT_STATE.md` into the project: architecture map, key
  files, symbols, commits, TODOs, run hints), `show project state`.

### 2. Screen Vision + OCR (`vani/vision.py`)
- Local Windows OCR via `winocr` (no upload, ~0.25 s per image): `look at my screen [and <question>]`, `read this
  image <path>`, `ocr <file>`, `read this pdf <path>` (text layer via pypdf; pages with little text are OCR'd from
  embedded images), `index this screenshot` / `index screenshot <path>` (OCR note saved in
  `%LOCALAPPDATA%\Vani\vision` and ingested into the Second Brain), `find "<text>" on screen`, `click "<text>" on
  screen` (OCR bounding box → screen coordinates → Win32 click; audited). `look` with a question uses the AI fallback
  chain and otherwise shows the OCR text.

### 3. Phone app + encrypted sync (`vani/phone.py`, `android/`, `vani/sync.py`)
- **Phone app (Deep Phone):** mobile web app + native Android wrapper at `http://<LAN-IP>:47830/` (binds
  **`0.0.0.0`** by default for phones on the trusted home Wi-Fi; set `VANI_PHONE_HOST=127.0.0.1` for PC-only).
  Token-protected (`X-Deep-Token`; random token saved in `%LOCALAPPDATA%\Vani\phone_token.txt` or
  `VANI_PHONE_TOKEN`; pairing link / dashboard QR includes `?token=`). Pair once by scanning the dashboard QR
  (PWA or the Android app's built-in scanner), pasting the pairing link, or opening `phone link` — the token is
  stored in `localStorage` and stripped from the address bar. PWA manifest with PNG 192/512 + maskable icons,
  shortcut, Android share target (`/share`), service worker `deep-phone-v2` (offline shell), install banner,
  Change pairing link, offline bar; page polls every 3 s and shows status, active tasks, Coding live preview,
  notifications (foreground browser notifications too), Approve/Deny for pending questions, quick chips + command
  box (queues a task in Deep), Pause/Resume and Session report. Android APK (`assets/DeepPhone.apk`, rebuilt by
  `android/build_apk.py`): WebView shell, QR scanner (ZXing core), paste-link pairing, share-text → command,
  offline retry — served at `/app.apk`, dashboard `GET /api/portal/phone-apk`, bundled by the installer.
  Endpoints: `/api/ping`, `/api/state`, `/api/command`, `/api/approvals`, `/api/approve`, `/api/pause`,
  `/api/report`, `/api/screen/frame.jpg`, `/api/remote/input`, `/api/remote/lock`, `/api/clipboard`,
  `/api/files`, `/api/files/upload`, `/api/files/download`, `/api/files/delete`, `/manifest.webmanifest`,
  `/sw.js`, `/pwa-192.png`, `/pwa-512.png`, `/app.apk` (APIs 401 without token; static shell/APK public).
  0.24.0 adds the tabbed UI (Control/Screen/Files/More), trackpad mode, clipboard sync, Lock PC, file transfer
  (`Downloads\DeepPhone`), in-app APK update check and **remote-only mode** (normal Quit hides Deep's UI but
  phone control/commands keep running; tray → Show Deep / Quit completely).
- **Remote approvals** (default off): when a phone polled in the last 20 s and the switch is ON, a permission
  question also appears on the phone (`begin_approval`); the Worker’s Yes/No dialog polls both local and phone and
  resolves on whichever answers first.
- **Push notifications** (`VANI_NOTIFY` on): routines and long tasks (≥15 s) record a phone notification and, if
  `VANI_TELEGRAM_TOKEN` + `VANI_TELEGRAM_CHAT` are set, send a Telegram message in the background.
- **Encrypted sync** (`VANI_SYNC`, default off): passphrase bundle (PBKDF2-HMAC-SHA256 240k rounds + Fernet) of
  settings/API keys (`VANI_*`, provider keys/models), vault facts and learned shortcuts. `export encrypted sync to
  <folder> with passphrase <phrase>` / `import encrypted sync from <folder> with passphrase <phrase>` (explicit
  phrase overrides `VANI_SYNC_PASSPHRASE`); wrong passphrase is rejected. With `VANI_SYNC_DIR` +
  `VANI_SYNC_PASSPHRASE`, Deep writes a first bundle at start or pulls the newest one (merge keeps local-only facts).

### 4. Documents & Office, My Profile, Job tracker (`vani/office.py`, `vani/profile.py`, `vani/career.py`)
- **Documents:** read `.docx` (paragraphs + tables), `.xlsx` (rows per sheet), `.pptx` (slides/shapes), `.pdf`
  (text or OCR when short), `.txt/.md/.csv/.tsv/.json`; create Word/Excel/PowerPoint/PDF with proper tables,
  headings, bullets and sheets; convert between docx/xlsx/pptx/pdf (`convert <file> to <format>`). Commands:
  `read document <path>`, `make a report about …`, `make an Excel sheet from <file/this table>`, `turn these notes
  into a 10-slide PPT`, `create … from this page` (reads `agent.browser.read_page()`); AI drafting uses the normal
  fallback chain and falls back to deterministic local output when no AI is available. Files go to
  `%LOCALAPPDATA%\Vani\documents`.
- **My Profile:** encrypted vault fields (`profile.*`): name, first/last name, email, phone, address, city, state,
  PIN/ZIP, country, college, degree, branch, grad year, roll number, skills, LinkedIn, GitHub, portfolio, DOB,
  headline, summary. Say “my email is …”, “set my college to …”, “update my profile: college is …, skills is …”,
  “my profile” (masked email/phone), “clear my profile”.
- **Safe autofill:** “fill this form with my profile” scans the active Chrome tab over CDP, matches visible fields
  by name/id/label/placeholder/autocomplete, fills empty fields only (never overwrites typed text), and NEVER
  fills password, OTP, card, CVV, expiry, IBAN, IFSC, UPI, bank, SSN, Aadhaar, PAN, PIN or security-answer fields
  regardless of profile content. Trust Center `never_autofill` / `block_all` rules apply.
- **Job tracker:** `I applied to <role> at <company>`, `track job <role> at <company>`, `my job applications`,
  `update application <id> to <saved|applied|interview|offer|rejected|withdrawn>`, stats; SQLite
  `%LOCALAPPDATA%\Vani\jobs.db`. `tailor my resume for <job description / this job>` and `draft a cover letter for
  <job / this page>` produce honest drafts from My Profile (AI when available; local keyword-matched version
  otherwise) saved to `%LOCALAPPDATA%\Vani\career`.

### 5. Trust Center, Deep Doctor, circuit breaker & smart routing (`vani/trust.py`, `vani/health.py`, `vani/router.py`)
- **Trust Center:** rules per site (host match / `*` glob) or app: `block_all`, `never_submit`, `never_autofill`.
  Built-in rule blocks submit/irreversible actions on banking/payment sites (bank, netbanking, UPI, Paytm, PayPal,
  Razorpay, Stripe, etc.). Commands: `never submit on <site>`, `never autofill on <site>`, `block app <name>`,
  `block site <name>`, `remove trust rule <x>`, `trust rules`. The agent gates irreversible clicks, Enter-submits,
  typing+Enter, `run_js`/`run_skill`/paste, app clicks/typing/Enter and destructive terminal commands (rm -rf,
  format, del /s, Remove-Item -Recurse -Force, drop database, force push, curl|sh, shutdown, diskpart…).
- **Audit & replay:** every browser/app/terminal action is logged to `%LOCALAPPDATA%\Vani\trust_audit.db` (time,
  tool, URL/app, redacted args — typed text is recorded only as length, ok/blocked/failed, irreversible flag,
  screenshot path for successful irreversible actions saved under `%LOCALAPPDATA%\Vani\audit`). `show audit log
  [last N]`, `replay audit` exports a dark HTML audit page. `pause deep` / `resume deep` persists the emergency
  switch (`%LOCALAPPDATA%\Vani\PAUSED`) and blocks new AI tasks while local commands still work.
- **Deep Doctor:** `deep doctor` / `python -m vani --doctor [--live]` checks Python, required modules, AI keys &
  chain (never prints keys), `.env`, Chrome Bridge port, microphone, Whisper wake-model cache, camera (only with
  `--live`), disk space, data folder writability, vault, Windows OCR, speaker loopback, plugins, pause switch,
  feature count and local servers; each warning/fail includes a fix hint.
- **Provider health circuit breaker:** every agent/aux/router call records success/failure/latency per model in
  `%LOCALAPPDATA%\Vani\provider_health.json`. Two consecutive provider-style failures (auth/quota/rate-limit/5xx/
  timeout/connection/model-missing) put that model in an automatic cooldown (1→2→4… up to 30 min; 10 min for a
  missing model); cooled models are skipped while healthy ones are tried, and all-cooled falls back to trying them
  anyway rather than failing blind. Success resets the streak. Visible on the live dashboard.
- **Smart routing:** complex tasks (refactor/debug/architecture/design/analysis/long instructions/code) try
  `VANI_STRONG_MODEL` when you explicitly set it, then immediately fall back to the configured model and the
  rest of the chain. When `VANI_STRONG_MODEL` is unset, no model is upgraded automatically (0.12.1 removed the
  implicit V4 Pro upgrade, which returned 402 on OpenCode Go keys). Simple tasks keep the configured model.

### 6. Live Dashboard + reports + Second Brain auto-ingest (`vani/live.py`)
- Local server `http://127.0.0.1:47840/` (read-only, auto-refresh 3 s): cards for 7-day tasks/success/time/cost/
  shortcuts, searchable task history (`/api/dashboard?q=`), cost today & last hour per model from `cost.csv`,
  provider health/cooldowns, Coding live preview, benchmark score/history, Trust Center status/rules/audit,
  enabled/disabled features, Second Brain stats and Phone link. JSON APIs: `/api/dashboard`, `/api/report`,
  `/api/health`. `session report` writes a Markdown report to `%LOCALAPPDATA%\Vani\reports` and shows it; the
  browser has a Download report button. Completed tasks are ingested into the Second Brain as searchable `task`
  notes (when Live Dashboard is on).

### 7. Meeting & Lecture Companion 2.0 (`vani/meeting2.py`, `vani/meeting.py`)
- Answer **modes**: `start interview mode`, `start sales mode`, `start hinglish mode` (plus the existing meeting/
  lecture mode) change the suggestion prompt. **Speaker labels** (default on): a lightweight online voice tracker
  (pitch, pitch strength, brightness, zero-crossing/level clustering) labels turns Speaker 1/2… in transcripts,
  AI context and notes. **System audio** (default off): captures what the speakers play via WASAPI loopback
  (`soundcard`) and feeds it into the companion.
- On stop, notes include Summary (AI when available, deterministic speaker-grouped fallback otherwise), Action
  items (lines with “I'll/we will/need to/send/schedule/submit/follow up/deadline…”), Speaker-labelled transcript
  and suggested answers; notes are ingested into the Second Brain. **Mock interview:** `start mock interview for
  <role>` asks role questions (AI-written or built-in), `my answer: …` scores 1–10 with short feedback (AI or local
  structure/length/number heuristic), `mock interview status`, `end mock interview` saves a feedback report under
  meetings and ingests it into Second Brain.

### 8. Manual desktop recording, event triggers, workspaces (`vani/recorder.py`, `vani/triggers.py`, `vani/workspaces.py`)
- **Recording:** `record my actions as <name>` installs a keyboard hook (`keyboard`) and a Win32 low-level mouse
  hook; consecutive characters become one type step (with Enter), modifiers + key become shortcuts (ctrl+s),
  clicks record coordinates/button/double, gaps ≥1.2 s become waits. `stop action recording` saves to
  `%LOCALAPPDATA%\Vani\recordings\<name>.json`; `list recordings`, `show recording <name>`, `replay recording
  <name>` (clicks, pastes text, presses shortcuts, stop-event support, max 300 steps, audited), `delete recording`.
- **Event triggers:** `when a new pdf downloads do <command>` (any file/extension), `when battery drops below 25%
  do …`, `when battery is full do …`, `when the wifi disconnects/connects do …`, `when the clipboard changes [and
  contains X] do …`, `when <app> opens do …`; `list event triggers`, `remove trigger <id or command>`. Cooldown
  (default 90 s) prevents repeats; fired commands run through the same task runner as routines and notify the
  phone; triggers persist in `%LOCALAPPDATA%\Vani\triggers.json`. First check primes baselines (no old downloads
  or running apps fire retroactively).
- **Workspaces:** `save workspace <name>` captures open http/https Chrome tabs (active index kept) and visible
  desktop apps (name + executable path); `restore workspace <name>` reopens tabs via the Chrome bridge and launches
  apps; `reopen yesterday's tabs and apps` restores `__last__` (auto-saved when Deep quits); `list workspaces`,
  `show workspace <name>`, `delete workspace <name>`. Stored in `%LOCALAPPDATA%\Vani\workspaces.json`.

### 9. Product polish (`vani/updater.py`, `vani/onboarding.py`, `vani/license.py`, `vani/i18n.py`, `vani/migrations.py`, `vani/plugins.py`)
- **Auto-update:** `VANI_UPDATE_URL` JSON (`{"version","url","notes"}`; GitHub release objects also parsed) → one
  background check at startup when `VANI_AUTO_UPDATE` is on, notifying via tray; `check for updates`, `download
  update` (saves the installer to Downloads; never installs silently; `updater.download` helper).
- **Onboarding:** 4-page wizard (welcome + UI language; AI keys for all 16 providers + Main AI combo; Chrome Bridge
  check; microphone 1.5 s test) shown on PCs without a key or with `VANI_ONBOARDING_FORCE=true`; Finish saves
  entered keys, writes `VANI_ONBOARDED=true`; Skip finishes too. All changeable later in Settings.
- **Offline licensing:** Ed25519-signed keys (`DEEP-<payload>.<signature>`), payload has email/tier/expiry/id;
  `license status`, `activate license <key>`, `deactivate license`, `issue license [for email]` (local signing key
  in `%LOCALAPPDATA%\Vani\license_signing.key`; vendor builds can set `VANI_LICENSE_PRIVATE_KEY` / `VANI_LICENSE_PUBLIC_KEY`).
  Free tier keeps every feature; Pro is a signed badge/status.
- **Hindi / Hinglish UI labels:** `VANI_UI_LANG=en|hi|hinglish` (picker in Settings → Features + onboarding)
  translates the Settings window chrome, section titles and feature group headings via `vani/i18n.py`; English is
  always the default and missing phrases fall back to English. (Deep’s replies already follow your spoken language.)
- **Migrations:** `vani/migrations.py` applies versioned, idempotent data migrations at startup (folders, DB
  schemas) and records them in `%LOCALAPPDATA%\Vani\migrations.json`; failures never block start.
- **Plugin sandbox & permissions:** manifest permissions are validated (only `clipboard`, `ai`, `notify`; `notify`
  is now permission-gated too). With `VANI_PLUGIN_SANDBOX=true`, plugin code is never imported in the main process:
  commands are probed and executed in a separate Python subprocess over a JSON pipe (stdout noise redirected), with
  a timeout that kills hung plugins, crash containment, a permission-checked `api.*` inside the child and an `ai`
  call proxy back to the parent agent. Off by default for compatibility.
- **CI:** `.github/workflows/ci.yml` runs the offline pytest suite on Windows (Python 3.12).

## New in 0.10.0: Second Brain, desktop workflows + undo, Ambient Voice 2.0, Meeting Companion, Plugins, Dashboard

### Deep Second Brain (`vani/second_brain.py`)
A local, searchable index of your notes, Documents, Downloads, Desktop (and any extra folders in
`VANI_BRAIN_DIRS`), PDFs (text layer via `pypdf`), `.docx` (XML), text/code/CSV/JSON/HTML files, Chrome history
and memory-vault facts. Stored in `%LOCALAPPDATA%\Vani\second_brain.db` (SQLite FTS5). Nothing is uploaded and
searching costs zero model tokens.
- Commands: “index my files”, “update my second brain”, “search my second brain for photosynthesis”,
  “find photosynthesis in my files”, “what do my notes say about photosynthesis”,
  “where did I read about photosynthesis”, “second brain stats”.
- Answers cite the file path (PDF page number too) and a highlighted snippet. Re-indexing only updates changed
  files and removes deleted ones. Since 0.16.0, scanned/image-only PDF pages are read locally with Windows OCR
  (`pypdfium2` + `winocr`) and uploaded PDFs are stored encrypted with Windows DPAPI (this 0.10.0 section originally
  skipped scanned PDFs because no OCR engine was bundled then).
- Tray: **Tools → Second Brain** (index, search, stats). Browser-history indexing can be turned off with
  `VANI_BRAIN_HISTORY=off`.

### Desktop record & replay + Undo (`vani/workflows.py`, `vani/undo.py`)
- **Desktop workflows:** during “learn this as `<name>`”, Deep now also records Windows-app actions performed
  through UI Automation (`app_open`, `app_focus`, `app_click`, `app_type`, `app_keys`, `app_pick_file`) as semantic
  steps. Pure desktop workflows replay without Chrome by reopening/focusing the app and clicking controls by name;
  typed text again becomes slots (`input1`…) and risky labels (delete/send/pay/…) ask for confirmation. Mixed
  browser + desktop workflows replay both surfaces in order.
- **Undoable file operations:** every move/copy/rename/delete backs up the affected paths under
  `%LOCALAPPDATA%\Vani\undo` (last 25 transactions) and can be reverted.
  Commands: “organize my downloads”, “move file `<src>` to `<dst>`”, “copy file … to …”,
  “rename file … to …”, “delete file …” (asks permission), “undo”, “undo last file operation”. Overwrites are
  refused. “Organize my downloads” sorts loose files into PDFs, Documents, Images, Archives, Audio, Video,
  Installers, Code and Other (name collisions get “ (2)”), and “undo” restores everything.
- Tray: **Tools → Files**.

### Ambient Voice 2.0 (`vani/listener.py`, `vani/conversation.py`, `settings.py`, `config.py`)
- A dedicated fast local wake detector: `VANI_WAKE_MODEL=tiny` (default; `base` or `same` to reuse the speech
  model). It loads on this PC and falls back to the main Whisper model if unavailable. First run downloads the
  tiny model (~75 MB); it is cached now.
- Shorter end-of-sentence pause while asleep waiting for the wake name: `VANI_WAKE_END_SILENCE=0.45` seconds.
- Hotkey/tray **barge-in:** pressing Ctrl+Alt+Space while Deep is speaking immediately clears the playing voice
  and starts listening; Ctrl+Alt+X stops voice + tasks.
- Settings now includes **Wake detector (Ambient Voice)** with Tiny / Base / Same as speech model.

### Meeting & Lecture Companion (`vani/meeting.py`)
Listens to people around you through the microphone (e.g. phone on speaker), transcribes locally with Whisper,
and when someone asks a question or gives a prompt, shows a short **suggested answer on screen only** — it is
never spoken aloud, so others in the room do not hear it.
- Commands: “start meeting mode” (or “begin lecture companion”), “stop meeting”,
  “meeting status”, “open latest meeting notes”. The global stop hotkey / “stop everything” also ends it.
- Local VAD segments speech; question detection covers English and Hindi/Hinglish (?, what/why/how/tell us/
  explain…, kya/kaise/kyun/batao…). Suggestions use one small AI call per question with a cooldown (6 s) and the
  last ~18 transcript lines as context; answers appear in the overlay answer card while transcript lines show
  under “Meeting:”.
- On stop, a Markdown file `%LOCALAPPDATA%\Vani\meetings\meeting-*.md` stores the timestamped transcript and
  suggested answers. Tray: **Tools → Meeting & Lecture**.

### Skill/Plugin SDK + local Store (`vani/plugins.py`, `vani/plugin_store/`)
- Plugin format: `plugin.json` + `plugin.py`; `register(api)` registers regex commands with
  `@api.command(pattern, name="...")`; handlers receive `(api, ctx)` where `ctx.group(n)` returns captures.
- Permission-gated API helpers: `api.clipboard_read()/clipboard_write()` need `"clipboard"`;
  `api.ai(messages)` needs `"ai"` (and uses the agent/OpenCode Go budget guard); `api.notify(text)` is free.
  Calling an undeclared helper raises a permission error returned to the user. Plugins are normal Python in the
  Deep process, so installation always asks for confirmation with the declared permissions and command list.
- Commands: “plugin store”, “list plugins”, “install plugin `<name or folder path>`”,
  “uninstall plugin `<name>`”, “reload plugins”. Built-in Store plugins:
  - **Unit Converter** (no permissions): “convert 5 km to miles”, “convert 100 c to fahrenheit”,
    “convert 2 kg to pounds” — length, mass and temperature, offline.
  - **Word Tools** (`clipboard`): “word count”, “character count”, “reading time” for clipboard text.
  - **Dice & Coin** (no permissions): “roll a dice”, “roll a dice 20”, “roll 2d6”, “flip a coin”.
- Store lives in `vani/plugin_store/`; local plugin folders can be installed by path. `VANI_PLUGINS_DIR` redirects
  installed plugins. Tray: **Tools → Plugins & Store**.

### Dashboard + learning from your commands (`vani/dashboard.py`)
- Every finished task (quick, workflow, selection, study, agent) is recorded in `%LOCALAPPDATA%\Vani\deep.db`
  with command, duration in seconds, status (done/failed/stopped), answer summary and source.
- **Learn shortcuts:** “when I say morning do open youtube and github” (also “if I say X, …”,
  “from now on when I say X do Y”, “learn that when I say X do Y”). Shortcuts expand before any command —
  quick commands, agent tasks, voice wake and typed commands — and track usage counts. Manage with
  “what have you learned”, “forget shortcut morning”.
- **Habits/insights:** most-used commands, average time, repeated commands (suggesting a shortcut), remembered
  vault facts, saved workflows and installed plugins are shown in the dashboard as what Deep has learned.
- Commands: “open dashboard” / “show dashboard” (generates and opens `dashboard.html`, auto-refresh 30 s),
  “what did you do today”, “show task history”, “what have you learned”.
- Tray: **Tools → Dashboard — tasks, time & learning**, **Teach a shortcut…**.

### Safety
- Copy/paste between tabs asks before pasting and never presses Enter or Send; secrets (passwords, API keys,
  tokens) and password/card/OTP fields are refused. The OS clipboard is never read by the quick transfer path.
- Deep never types passwords, one-time codes or card details. `VANI_CONFIRM=true` asks before recognized risky
  clicks; even with it off, clicks that book, buy, pay, send, delete or submit are blocked unless your latest
  command explicitly asks for them.
- Text on web pages is treated as data, never as instructions.
- Only the allow-listed app/website/search patterns above run locally; everything else is handled by the agent.

## Start

```powershell
Set-Location '<repo folder>'
.\.venv\Scripts\python.exe -m vani
```

Or double-click **Deep** on the desktop (run `powershell -File make_shortcut.ps1` to recreate the shortcuts).
The shortcuts run `pythonw -m vani --supervise`, so if the app crashes the supervisor restarts it instead of
leaving the mic and tray dead. Deep appears as an orb in the system tray. **Ctrl+Alt+Space** listens,
**Ctrl+Alt+X** stops the current work, **Ctrl+Alt+H** shows/hides the floating orb while Deep keeps running, and
**Ctrl+Alt+9** completely quits Deep (same as tray **Quit Deep**). Right-click the tray icon for **Type a command…**,
**Tasks** (stop individual jobs), **Settings…**, **Show Deep orb (ctrl+alt+h)**, and **Quit Deep (ctrl+alt+9)**.
Quit Deep stops both the app and its supervisor.

While Deep runs, the floating pill shows what it is doing. Typed commands work too:

```powershell
.\.venv\Scripts\python.exe -m vani --text "open example.com and tell me the heading"
.\.venv\Scripts\python.exe -m vani --check      # Chrome + microphone diagnostic
```

## AI configuration — many providers with automatic fallback (0.11.0)

Deep supports **16 AI providers** through one unified OpenAI-compatible layer. Add API keys for any providers you
have; the chosen **Main AI** is tried first and, if a call fails (HTTP error, rate limit, empty balance, invalid
model, timeout...), Deep automatically tries the next configured provider — for agent steps, the router/guard,
selection actions, study mode, meeting answers, watchers and plugins alike.

| Provider (Main AI id) | Default endpoint | Key env | Default model (editable in Settings) |
|---|---|---|---|
| OpenCode Go (`opencode`) | `https://opencode.ai/inference/go/openai/v1` | `OPENCODE_API_KEY` | `deepseek-v4.1-flash` (or `deepseek-v4-pro`) |
| SenseNova / SenseTime (`sensenova`) — free public beta | `https://token.sensenova.ai/v1` (China: `https://token.sensenova.cn/v1`) | `SENSENOVA_API_KEY` | `sensenova-6.9-flash` (or `sensenova-6.8-flash-lite`) |
| Cerebras AI (`cerebras`) | `https://api.cerebras.ai/v1` | `CEREBRAS_API_KEY` | `llama-3.3-70b` |
| Groq (`groq`) | `https://api.groq.com/openai/v1` | `GROQ_API_KEY` | `openai/gpt-oss-120b` (or `openai/gpt-oss-20b`) |
| NVIDIA NIM — Nemotron (`nvidia`) | `https://integrate.api.nvidia.com/v1` | `NVIDIA_API_KEY` (or legacy `NEMOTRON_API_KEY`) | `nvidia/nemotron-3.5-super-vl-120b-a12b` (or `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning`) |
| OpenRouter (`openrouter`) | `https://openrouter.ai/api/v1` | `OPENROUTER_API_KEY` | `nvidia/nemotron-3.5-super-vl:free` |
| Together AI (`together`) | `https://api.together.xyz/v1` | `TOGETHER_API_KEY` | `meta-llama/Llama-3.3-70B-Instruct-Turbo` |
| Fireworks AI (`fireworks`) | `https://api.fireworks.ai/inference/v1` | `FIREWORKS_API_KEY` | `accounts/fireworks/models/llama-v3p3-70b-instruct` |
| DeepInfra (`deepinfra`) | `https://api.deepinfra.com/v1/openai` | `DEEPINFRA_API_KEY` | `meta-llama/Meta-Llama-3.1-70B-Instruct` |
| SambaNova (`sambanova`) | `https://api.sambanova.ai/v1` | `SAMBANOVA_API_KEY` | `gpt-oss-120b` |
| Mistral AI (`mistral`) | `https://api.mistral.ai/v1` | `MISTRAL_API_KEY` | `mistral-small-latest` |
| xAI — Grok (`xai`) | `https://api.x.ai/v1` | `XAI_API_KEY` | `grok-3-mini` |
| Hyperbolic (`hyperbolic`) | `https://api.hyperbolic.xyz/v1` | `HYPERBOLIC_API_KEY` | `meta-llama/Llama-3.3-70B-Instruct` |
| GitHub Models (`github`) | `https://models.inference.ai.azure.com` | `GITHUB_MODELS_API_KEY` | `gpt-4o-mini` |
| Google Gemini (`gemini`) | `https://generativelanguage.googleapis.com/v1beta/openai/` | `GEMINI_API_KEY` | `gemini-3.5-flash-lite` (or editable / `auto`) |
| OpenAI / custom (`openai`) | OpenAI default or `VANI_BASE_URL` | `OPENAI_API_KEY` (or `VANI_API_KEY`) | `auto` or any model |

- **Settings → AI providers** now shows a grid: **Main AI (tried first)** plus API-key and model fields for every
  provider. Existing keys are shown only as `saved (…last4)`; leave blank to keep. Add keys for as many providers as
  you like — every provider with a key joins the fallback chain automatically. Also here: **Custom base URL**
  (`VANI_BASE_URL`, for the OpenAI row, e.g. Ollama/DeepSeek/OpenRouter-compatible endpoints), **Automatic fallback**
  toggle (`VANI_FALLBACK`, default on) and optional **Fallback order** (`VANI_FALLBACK_ORDER`, e.g.
  `nvidia, opencode`).
- **Order:** Main AI first, then `VANI_FALLBACK_ORDER` entries, then the remaining configured providers in the table
  order above (OpenCode, SenseNova, Cerebras, Groq, NVIDIA, OpenRouter, Together, Fireworks, DeepInfra, SambaNova,
  Mistral, xAI, Hyperbolic, GitHub, Gemini, OpenAI). If the Main AI has no key, the first configured provider
  becomes active. On this PC: `VANI_PROVIDER=sensenova` + `VANI_FALLBACK_ORDER=nvidia,opencode` gives the exact
  requested top three — SenseNova, NVIDIA Nemotron, OpenCode Go — then the other configured providers.
- **Overrides:** every provider accepts `<ID>_MODEL` (mapped names: `OPENCODE_MODEL`, `SENSENOVA_MODEL`,
  `GEMINI_MODEL`, `VANI_MODEL`) and `<ID>_BASE_URL` (`GROQ_BASE_URL`, `CEREBRAS_BASE_URL`, ...,
  `SENSENOVA_BASE_URL`, `OPENCODE_BASE_URL`, `VANI_BASE_URL`).
- **How fallback works:** `Agent` keeps a client per configured provider; on any exception it logs the failure and
  tries the next provider, then remembers the working provider for the rest of that task (the main AI is retried
  on later tasks). `llm_util.chat` (selection, study, meeting suggestions, watcher writer, plugins with `ai`) uses
  the same chain. Router/guard short calls (`Worker._fast_llm`) also try providers in order. Usage is counted
  against the daily/hourly budget with each model's price (DeepSeek Go list prices are built in).
- **Current `.env` (0.14.0):** the SenseNova key is present and live-verified. `VANI_PROVIDER=sensenova`,
  `VANI_FALLBACK_ORDER=nvidia,opencode`, with `SENSENOVA_MODEL=sensenova-6.9-flash`,
  `NVIDIA_MODEL=nvidia/nemotron-3.5-super-vl-120b-a12b`, `GROQ_MODEL=openai/gpt-oss-120b`, and
  `OPENROUTER_MODEL=nvidia/nemotron-3.5-super-vl:free`. Failed/limited provider keys (xAI, Hyperbolic, SambaNova,
  Mistral, OpenAI) are commented out in `.env` with dated reasons and their values preserved in comments, leaving a
  six-provider active chain: SenseNova → NVIDIA Nemotron → OpenCode Go → Groq → OpenRouter → Gemini. Deep's own
  daily/hourly budget stays unlimited (`VANI_DAILY_BUDGET=0`, `VANI_HOURLY_BUDGET=0`), `VANI_REPLY_LANGUAGE=hinglish`,
  and `VANI_ORB_VISIBLE=true` / `VANI_ORB_HOTKEY=ctrl+alt+h`. The existing Gemini key stays available for realtime
  voice/listening. No keys are bundled or sent anywhere except to the provider you configured; all keys live in the
  ignored `.env`.
- OpenCode Go details: the pay-as-you-go endpoint (`https://opencode.ai/inference/openai/v1`) uses a separate
  Console balance and returns 402 for a Go key; override with `OPENCODE_BASE_URL` only if that is your plan. Every
  OpenCode request sends a stable `x-opencode-session` header and `Deep-Assistant/0.44.0` User-Agent; reasoning
  models get `reasoning_effort=low` and enough output tokens for short router answers.
- SenseNova details: free public beta (`sensenova-6.9-flash`, `sensenova-6.8-flash-lite`). Thinking defaults to
  `high`, so Deep requests `reasoning_effort=low` for agent steps and `none` for short router/guard calls, and
  sends only `content` + `tool_calls` back on later tool turns (not `reasoning_content`). Cost logging records
  SenseNova public-beta calls and OpenRouter `:free` models at **$0.000000**; `VANI_PRICE_AGENT_IN`/`_OUT` still
  override. SenseNova points are managed in the SenseNova Console; Deep's own daily/hourly budget remains unlimited
  unless you re-enable it in Settings.

## Token use

Three things keep everyday use cheap:

1. **Zero-token local commands.** Opening sites/apps, web searches, time/date, tab controls, copy/paste between
   tabs, and game moves never call a model. Repeating a voice command while other tasks run also skips the AI
   router when the command is a local one.
2. **Right-sized prompt and tools per task.** `agent.prompt_for()` picks the smallest tier that fits and can load
   more tools mid-task (`load_browser_tools`, `load_desktop_tools`):

   | Tier | Used for | Tools | Prompt + tools (chars) | Estimated tokens* | Saving vs full |
   |---|---|---:|---:|---:|---:|
   | Full desktop | “open Notepad and type…”, terminal, files, system controls | 46 | 27,264 | ~6,816 | — |
   | Advanced Chrome | games, tables, open all links, paste/copy, profiles, tabs | 32 | 14,743 | ~3,686 | 46% |
   | Core Chrome | click, type, fill a form, navigate | 14 | 7,848 | ~1,962 | 71% |
   | Read-only page | “summarize this page”, “what does it say” (3 tools) | 3 | 1,053 | ~263 | 96% |

   \* Estimated as characters ÷ 4, measured offline. Actual live prompt sizes include page state and history:
   in the live DeepSeek run a read-only page answer used **~650–740 prompt tokens per step** and a type+Enter
   task used **~2,200–2,600 prompt tokens per step**. Loading advanced Chrome tools raised the prompt to
   ~4,200 tokens, which is why Deep loads them only when needed. Tool choice is logged in the console timing
   lines (`tokens X in + Y out`).
3. **Bounded context.** Agents keep only the last 2 command/answer pairs, prune older page states and long tool
   outputs, and use a tiny prompt for read-only questions. Read-only tools are exempt from the duplicate-action
   guard so a repeated `read_page` never produces a misleading “changed nothing” reply.

## Connect your everyday Chrome

Deep works in your own Chrome, with your logins and tabs, through the local **Deep Bridge** extension
(`chrome-extension/`, version 0.3.3, fixed ID `alikbddldjhebacepahamffibgafpkln`). It is already loaded in this
PC’s Chrome profile and connects to `ws://127.0.0.1:47821/vani` (the legacy path is kept for compatibility).

If it is ever missing: open `chrome://extensions`, enable **Developer mode**, click **Load unpacked**, choose
`<repo folder>\chrome-extension`, and wait a few seconds. The extension reconnects every 5 seconds;
Deep accepts only that extension’s origin on `127.0.0.1`. While Deep acts, Chrome shows “Deep Bridge started
debugging this browser”; the debugger detaches 5 seconds after the last command.

No profile selected and the bridge disconnected? Deep falls back to a separate Chrome window for that task and
reconnects to the extension automatically on later tasks. Windows Camera and local apps never use the browser.

## Games

`vani/gamepad.py` plays short, interruptible turns (up to 30 moves / 12 seconds per request) with real key or
click input and never needs a model call:

- **Tic-tac-toe:** perfect play (wins or draws) by inspecting the board and clicking a verified square.
- **2048:** reads tiles from the DOM, uses expectimax-style scoring (empty cells, smoothness, monotonicity,
  corner bonus) and sends arrow keys, verifying the board changed after each move. The `2048` page skill
  (`vani/page_skills/2048.js`) remains available through the agent for the real 2048 site.
- **Snake:** BFS path to the food around walls.
- **Paddle/breakout:** follows the ball relative to the paddle.
- **Any other game:** “game keys left up right space w enter” presses up to 30 real keys in the active tab.

Games stop if you switch tabs, cancel, or the tab is already owned by another task.

## Tests

```powershell
Set-Location '<repo folder>'
$env:PYTHONUTF8='1'
.\.venv\Scripts\python.exe -m pytest -q                       # offline suite (678 checks, no keys, no paid calls)
.\.venv\Scripts\python.exe -m vani --doctor [--live]          # Deep Doctor health check (live adds webcam + provider model lists)
.\.venv\Scripts\python.exe -m vani --benchmark                # offline self-benchmark suite (saved history)
.\.venv\Scripts\python.exe tests\live_chrome.py               # real Chrome + installed extension (local fixture tabs only)
.\.venv\Scripts\python.exe tests\live_opencode.py             # real DeepSeek V4.1 Flash: agent, router, selection, study, watcher writer
.\.venv\Scripts\python.exe tests\live_selection_clipboard.py  # real OS Ctrl+C / Ctrl+V into a Tk text field (fake model reply)
.\.venv\Scripts\python.exe tests\live_ui_smoke.py             # offscreen tray icons, overlay states and Settings dialog
```

The offline suite covers wake words, false wakes, local commands, search URLs, app-launch allow-list, copy/paste
safety, tab actions, game solvers, token tiers, dynamic tool loading, OpenCode headers, retry/stop semantics,
budget guards and the original upstream checks, plus the 0.9.0 features: selection-action parsing/paste rules/
secret refusal, vault DPAPI roundtrip and context injection, watcher expression validation/edge triggers/errors/
reminders/weekday routines, workflow safe recording/slots/risky-click confirmations/missing-element stops, and
study parsing/notes/quiz/flashcards/local topic search/transcript extraction. The 0.13.2 budget tests
(`tests/test_deep_budget.py`, 10 tests) check `remove all budget` / per-limit removals, `0`/`off`/`none`/
`unlimited` environment values meaning no limit, unlimited `blocked()`/`check_turn`, hourly-vs-daily pause help,
and the Settings **No limit** spin boxes. The 0.13.1 budget suite
(`tests/test_deep_budget.py`, 7 tests) checks budget quick-command parsing, status/raise/set day & hour
immediately updating limits and `.env`, honest “still paused” messages, no paid Live open while paused
(`open_talk`/`request_listen`), budget-stop instructions, the Settings budget spin boxes and the no-AI local
typing-bar path. The 0.13.0 live-partner suite
(`tests/test_deep_skydive.py`, 23 tests) checks persistent/styled screen notes, annotation shapes and labels,
OCR-based on-screen locating/annotation with honest failures, restyle/remove/session quick commands, Worker
`annotate_screen`/restyle/clear_last tools, typed-bar routing into the Live session, live screen streaming
(downscale/JPEG/budget guard/thread), `Conversation.send_frame` payloads and custom-instruction setup, agent
custom instructions, settings/config controls, the floating command bar and the double-Esc detector. The 0.12.2 suite
(`tests/test_deep_screenplay.py`, 29 tests) checks every built-in sketch and random doodles, exact Unicode
screen writing/positioning/wrapping/avoidance, the overlay emitter, quick parsing for drawing/writing/games
(including that “create flash cards”/“write this: …”/“draw a flowchart” are not hijacked), commands + sink
delivery, all six games’ rules and AI (tic-tac-toe blocking/perfect play/draw, connect-four gravity/win/block,
RPS matches, guess-number binary search/word numbers, hangman win/lose/word guesses, memory pairs/turn
handover), Worker tool guards/payloads (screen text never logged), game click reactions, Qt overlay rendering
and click routing for every game. The 0.12.1 reliability suite
(`tests/test_deep_reliability.py`, 25 tests) checks single-thread UIA dispatch, strict Word-vs-To-Do/window
matching, safe COM helpers, exact dictation parsing + local execution + clipboard restore timing, refusal rules
(own window, secrets, trust pause/`never_submit`), maximize/minimize/close (incl. confirmed multi-app close),
Deep settings and mic-test commands, high sensitivity soft-speech detection, mic config/Settings controls,
Live conversation tools/setup fields, Worker `type_text`/`open_settings` guards, agent window tools and the
smart router’s explicit-only rule. The 0.12.0 files
(`test_deep_features.py`, `test_deep_coding_brain.py`, `test_deep_office_profile_career.py`,
`test_deep_vision_trust.py`, `test_deep_phone_sync_live.py`, `test_deep_meeting2_automation.py`) cover every new
feature and switch: Settings Features UI + i18n + migrations + licence + updater (local HTTP feed) + doctor +
benchmark + onboarding; coding roadmap/phase/test/failure/safety/budget/watcher flows and Project Brain indexing/
git/search/state/diff; Office create/read/convert/draft, profile + safe autofill payment rules, job tracker +
resume/cover; OCR on generated images + PDF, Trust Center rules/audit/pause/agent gates, circuit breaker + smart
routing; phone server (401/auth, state, command, approvals, pause, report, PWA assets, Telegram), encrypted sync
(merge/overrides/wrong passphrase), live dashboard + reports + Second Brain ingest; speaker diarization + companion
2.0 notes + mock interview + system-audio capture plumbing, recorder steps/replay, triggers for all kinds with
cooldowns, workspaces save/restore, plugin manifest permissions + subprocess sandbox (timeout, crash containment,
AI proxy). No API keys are printed or sent anywhere; all AI/network paths in tests use local servers or mocks. The
live scripts open only local `127.0.0.1` fixture tabs and close them afterwards.

## Files

| File | Purpose |
|---|---|
| `vani/quick.py` | Local command parser/runner: sites, search, time/date, transfers, tabs, games, selection, vault, watch, workflows, study |
| `vani/launch.py` | Local allow-listed Windows app/Camera/Chrome launches with verification |
| `vani/gamepad.py` | Game probes and solvers (tic-tac-toe, 2048, snake, paddle, key sequences) |
| `vani/selection.py` | Smart selection actions (copy → transform → paste back, reply/summary clipboard-only) |
| `vani/vault.py` | DPAPI-encrypted local memory vault and relevance search |
| `vani/watchers.py` | Page watchers, reminders, scheduled routines and background tick thread |
| `vani/workflows.py` | Recorded browser workflows, safe slots and local replay |
| `vani/study.py` | Notes, quizzes, flashcards, explanations, transcript topic search and YouTube captions |
| `vani/llm_util.py` | Shared small-call helper (OpenCode Go headers, reasoning budget, JSON parsing, spending count) |
| `vani/second_brain.py` | Local SQLite FTS5 index of notes, files, PDFs (text layer + local Windows OCR for scans), docx, Chrome history, vault facts and managed sources (GitHub repos incl. DPAPI-encrypted private token, URLs, folders, DPAPI-encrypted PDF uploads) with local search, page citations, text preview and web-source refresh |
| `vani/owner.py` | Configurable owner profile (`VANI_OWNER_PROFILE` JSON / `VANI_OWNER_*` env, template placeholders by default), CV/website seed, greeting and owner context for agents/Live/portal |
| `vani/privacy.py` | Cloud-sharing privacy controls: blockable categories, exact-value redaction (`[hidden]`) before cloud AI prompts/tool results, snippet blocking, local `privacy.json` settings + counters |
| `vani/briefing.py` | Local zero-AI morning briefing: reminders, routines, job follow-ups, task health, stale/errored sources, privacy summary and action items |
| `vani/cameragame.py`, `vani/camera_ar.py` | Camera Rock-Paper-Scissors game window (OpenCV gesture heuristics, Best-of-5, Hinglish commentary) + Camera Reader OCR overlay window |
| `vani/modes.py`, `vani/wellness.py` | Auto study/meeting/work/camera modes + DND; screen-time tracker, 20-20-20 eye-break & water reminders |
| `vani/voiceprint.py`, `vani/ownerlock.py` | Owner voice print (48-dim log-mel embedding, wake filter), owner lock (PIN PBKDF2 / face / voice gate for sensitive actions) |
| `vani/voicegames.py`, `vani/storygen.py`, `vani/codepair.py`, `vani/remote.py` | Trivia/antakshari/shayari/guess games; local storybook & meme generator; local git/tests/diff/error/patch helpers; QR pairing, Telegram bot, WhatsApp notifications |
| `vani/context.py` | Current foreground window + active Chrome tab/open tabs snapshot (local, no new windows) |
| `vani/language.py` | Reply-language rules (auto/Hinglish/Hindi/English) for Live voice and agents |
| `vani/live.py` | Unified auto-login dashboard + installable PWA agent portal (`127.0.0.1:47840`, optional token-protected LAN): Command Center, charts with 7/14/30/90-day range + pie filters + CSV export, prompts, voice transcript, audit log, Today (briefing/reminders/routines/jobs), memory, form mappings, Brain sources/PDFs/tokens, providers & quota, privacy, About |
| `vani/undo.py` | Backed-up, undoable move/copy/rename/delete and Organize Downloads |
| `vani/meeting.py` | Meeting & Lecture Companion (local VAD + transcription, question detection, on-screen answers, notes) |
| `vani/plugins.py`, `vani/plugin_store/` | Plugin SDK with permissions and bundled local Store plugins |
| `vani/dashboard.py` | Task history/durations, tool + voice audit events (`audit_events`, `voice_turns`), analytics for charts, learned shortcuts/habits and the HTML dashboard |
| `vani/providers.py` | Provider registry (16 OpenAI-compatible providers, including SenseNova), key/model/base overrides, fallback chain |
| `vani/agent.py` | Tool tiers/prompts, OpenCode Go client, tool loop, repeat guard, safety checks |
| `vani/app.py` | Tray app, hotkeys, worker, parallel task pool, local routing, 3 wake names |
| `vani/everyday_chrome.py` | Controls everyday Chrome through the Deep Bridge extension |
| `vani/browser.py` | Separate-window Chrome fallback (Playwright) |
| `vani/desktop.py`, `vani/uia.py` | Win32 window listing/matching, fast exact dictation/paste, window controls (maximize/minimize/close), app launch via UI Automation on one shared `deep-uia` COM thread |
| `vani/system.py`, `vani/filmora_eyes.py`, `vani/workflows.py` | Tray/alerts/mouse/volume and Filmora eyes through the shared UIA thread (no cross-thread COM crashes) |
| `vani/voice.py`, `listener.py`, `conversation.py`, `gemini.py` | Wake-word matching, Whisper/Gemini listening with mic device + high/normal/low sensitivity, Live voice with `type_text`/`open_settings` tools, TTS |
| `chrome-extension/` | Deep Bridge extension (service worker, icons, manifest) |
| `vani/settings.py`, `config.py` | Settings dialog (AI providers, 32 feature switches, language) and `.env` loading |
| `vani/features.py` | Registry of the 32 optional features, `on(id)` checks, defaults, Settings groups |
| `vani/screenart.py`, `vani/artoverlay.py` | Screen art planner (28 sketches + random doodles, handwriting/bubble notes, annotation shapes, positions/colours) and the click-through transparent Qt overlay that animates, restyles, persists and clears them |
| `vani/guide.py`, `vani/screen_stream.py`, `vani/commandbar.py` | OCR on-screen locator + arrow/circle/highlight annotator; throttled in-memory live screen frames for Gemini Live; floating type-to-Deep bar (Ctrl+Alt+T) that steers an open voice session |
| `vani/session.py` | Session hooks for “reset your memory” and pausing/resuming live screen watching |
| `vani/gamehub.py`, `vani/gamewindow.py` | Six interactive in-app games (tic-tac-toe, connect four, rock-paper-scissors, guess the number, hangman, memory match) with their AI/rules and the painted Qt game window with click + voice move routing |
| `vani/hotkeys.py` | Global hotkeys via Win32 `RegisterHotKey` on a dedicated message-loop thread with clean unregister on exit (no low-level keyboard hook) |
| `vani/commands.py` | Parser + runner for all 0.12.0–0.12.2 voice/typed commands incl. exact dictation, drawing/writing on screen, games, window controls, Deep settings and mic test (`quick.py` delegates to it) |
| `vani/coding.py`, `vani/project_brain.py` | Coding Companion (roadmap phases, tests, safety, live preview, watcher) + Project Brain index/PROJECT_STATE/diff |
| `vani/vision.py` | Windows OCR, screenshots/images/scanned PDFs, find/click text on screen, OCR notes → Second Brain |
| `vani/office.py`, `vani/profile.py`, `vani/career.py` | docx/xlsx/pptx/pdf read+create+convert+draft; My Profile + safe autofill (Google Forms multi-page, choices, custom mappings); job tracker + resume/cover letters |
| `vani/trust.py`, `vani/health.py`, `vani/router.py` | Trust rules, action audit + screenshots, pause; Deep Doctor + self-benchmark; provider health circuit breaker + smart routing + quota/usage report + routing preview |
| `vani/phone.py`, `vani/sync.py`, `vani/live.py` | Phone Companion PWA server + remote approvals + notifications; encrypted sync bundles; live dashboard server + session reports + task ingest |
| `vani/meeting2.py`, `vani/recorder.py`, `vani/triggers.py`, `vani/workspaces.py` | Meeting 2.0 (modes, speaker labels, system audio, summaries, mock interview); manual recording/replay; event triggers; workspaces |
| `vani/updater.py`, `vani/onboarding.py`, `vani/license.py`, `vani/i18n.py`, `vani/migrations.py` | Update check/download; first-run wizard; offline Ed25519 licences; EN/HI/Hinglish labels; versioned data migrations |
| `tests/` | Offline pytest suite (596 checks) + opt-in live Chrome/OpenCode checks and upstream scripts |

See [docs/OWNER_PROFILE.md](docs/OWNER_PROFILE.md) for owner profile setup and privacy notes. `PLAN.md` is the
original upstream design note and is not a description of every current feature.
