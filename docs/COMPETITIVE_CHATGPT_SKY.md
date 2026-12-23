# Deep vs ChatGPT + Sky / Skydive — Feature Matrix (22 Dec 2026)

**Baseline:** Deep **0.19.0** (commit `6b5b14c`) + planned **0.20.0** (this release: DeepBench, local metrics, Deep Ultra lane, mic backoff, parallel model load, portal-v6 telemetry).
**Competitor:** ChatGPT desktop + **Sky/Skydive** as of 22 Dec 2026 (Sky acquired by OpenAI Oct 2025; Skydive launched 14 Dec 2026, macOS-only, Pro $100–$500/mo or Business Premium). Sources at the bottom.

**Legend:** ✅ lead/parity · 🟡 partial or depth gap · ❌ gap · Phase = release where Deep closes/extends it (`0.20` foundation, `0.21` live computer use, `0.22` autonomy/connectors/mobile/creation, `0.23` memory/polish/signing, `1.0` final 10/10). "Moat" = deliberate Deep advantage, keep investing.

**Scoring context:** weighted personal-Windows-assistant scorecard = Deep **8.3/10** vs ChatGPT + Sky/Skydive **9.0/10** (0.19.0 baseline). Target 1.0: **≥ 9.6/10** and a Windows head-to-head DeepBench win. See `docs/PLAN_10_OF_10.md`.

---

## 1. Models, reasoning & answer quality

| # | Capability | ChatGPT + Sky/Skydive | Deep 0.19.0 → 0.20.0 | Status | Plan |
|---|---|---|---|---|---|
| 1.1 | Frontier reasoning model | GPT-6.3 Astra, 6.2 Sol, 6.1 Terra/Terra | User-supplied keys through 16 providers; free/cheap default chain | ❌ | 0.20 Ultra lane; 0.21 benchmark + auto-escalation |
| 1.2 | Coding-specialised model | Codex tuned models + Sol/Luna tiers | `codepair.py`, `project_brain.py`, smart router (when configured) | 🟡 | 0.21 strong-model benchmark |
| 1.3 | Audio/video file understanding | GPT-6.3 Astra analyses audio and video directly | System audio → meeting notes; no arbitrary video-file understanding | ❌ | 0.22 media analysis via provider |
| 1.4 | Automatic model choice | Instant → higher reasoning automatically in one chat | `router.py` smart routing (complex → VANI_STRONG_MODEL) + fallback chain | 🟡 | 0.20 VANI_ULTRA + dashboard controls |
| 1.5 | Provider fallback on failure | OpenAI multi-model routing | 16-provider chain, circuit breaker (`router.py`), retries | ✅ Moat | Keep |
| 1.6 | Free / BYOK use | Limited free tier; paid tiers for heavy use | Free tiers (SenseNova, OpenRouter :free) + any provider key; budgets + cost log | ✅ Moat | Keep |
| 1.7 | Context window for long work | Very large cloud context via Work/Codex | Per-task context + Second Brain retrieval; no huge raw window | 🟡 | 0.22 memory/Projects |
| 1.8 | Web-grounded answers | Built-in search + citations in Chat/Work | Chrome agent browses signed-in pages; research agent gets citations | 🟡 | 0.22 Deep Research with citations |
| 1.9 | Model usage meter & pause | Allowance notices + pause at 50% (Skydive) | Daily/hourly budgets, cost log, usage stats; no mid-task pause prompt yet | 🟡 | 0.23 live usage meter + pause |
| 1.10 | Image generation / editing | Native image generation & editing | `storygen.py` local meme/storybook only | ❌ | 0.22 `imagegen.py` via provider |
| 1.11 | Voice/music generation | Native voice/audio capabilities | Gemini Live TTS + Windows SAPI voices | 🟡 | 0.21 voice hardening |
| 1.12 | Video generation | Sora-class video (OpenAI consumer stack) | ❌ none | ❌ | Not core; defer / link out |

## 2. Voice, wake word & language

| # | Capability | ChatGPT + Sky/Skydive | Deep 0.19.0 → 0.20.0 | Status | Plan |
|---|---|---|---|---|---|
| 2.1 | Always-on wake word | No custom wake word (push-to-talk / open session) | "Hey Deep / Deep ki Vani / Hey Vani / Deepu" local wake (Whisper tiny) | ✅ Moat | Keep |
| 2.2 | Barge-in (interrupt while speaking) | Interrupt / steer in Voice & Skydive | True barge-in (`barge_in` feature, `listener.py`) | ✅ | 0.21 latency |
| 2.3 | Natural voice quality / latency | GPT-Live (latest), full-duplex, full-duplex video | Gemini Live + Gemini TTS / SAPI; ~1–2 s replies | 🟡 | 0.21 TTS pre-buffer, echo cancel |
| 2.4 | Hinglish / Hindi conversation | Good multilingual, English-first product | Hinglish replies, Hindi/Hinglish/English reply setting, Devanagari TTS | ✅ Moat | Keep |
| 2.5 | Regional language STT (Bhojpuri etc.) | Multilingual ASR | Gemini Live + local Whisper; Hinglish hotwords | 🟡 | 0.21 hotword/normalisation |
| 2.6 | Owner voice print | Account login, no voice biometrics | `voiceprint.py`: wake only for owner voice | ✅ Moat | Keep |
| 2.7 | Voice + text in one session | Skydive Cmd+D switch; typing panel | Typing bar (Ctrl+Alt+T) steers open Live session | ✅ | Keep |
| 2.8 | Voice with files / projects | Voice supports uploads & Projects | Screen/PDF/OCR context; no voice file picker yet | 🟡 | 0.22 |
| 2.9 | Wake-word false positives / mic health | n/a (no always-on wake) | Shipped: exponential mic backoff, status on dashboard (0.20) | ✅ Moat | 0.21 wake stats |
| 2.10 | Voice across devices | Desktop, web, iOS, Android, Apple Watch | Windows desktop only (phone companion is text/PWA) | ❌ | 0.22 mobile voice |

## 3. Live screen, Sky/Skydive-style computer use

| # | Capability | ChatGPT + Sky/Skydive | Deep 0.19.0 → 0.20.0 | Status | Plan |
|---|---|---|---|---|---|
| 3.1 | Live screen awareness | Skydive: continuous live video of whole desktop | `screen_stream.py`: JPEG frame every 1.5 s, unchanged skipped, heartbeat 12 s, idle pause 45 s | 🟡 | 0.21 adaptive 2–8 fps dirty-tile vision |
| 3.2 | Act while user is still speaking | Skydive starts clicking/typing while you talk | Waits for completed sentence (`end_silence`), then plans/acts | ❌ | 0.21 speculative action loop |
| 3.3 | Speed of perception→action | Skydive claims 17–26× faster, ~2 min vs 11 min OSWorld 2.1 (vendor) | Screenshot/UIA step loop, no published benchmark until 0.20 | ❌ | 0.20 DeepBench TTFA; 0.21 target ≤1.5 s p50 |
| 3.4 | Computer use on Windows | Skydive is macOS-only; ChatGPT desktop has Windows Codex computer use / Appshots / Pets | Windows-native UIA + Chrome bridge + screen OCR; available today | ✅ Moat (today) | 0.21 vision-first control |
| 3.5 | On-screen teaching (point/draw/notes) | Skydive pointer, drawings, notes overlay | `guide.py`: OCR finds control, draws arrow/circle/box/highlight/pointer + bubble; `artoverlay.py` persistent notes; screen drawing | ✅ | 0.21 multi-step walkthrough v2 |
| 3.6 | Own cursor + user takeover | Skydive cursor; moving mouse pauses | Virtual mouse/keyboard (SendInput) + double-Esc stop; no visible agent-cursor ownership overlay yet | 🟡 | 0.21 cursor overlay + mouse pause |
| 3.7 | Drag / scroll / canvas apps | Skydive handles arbitrary apps | UIA actions + mouse/keyboard + `vision.py` click-by-text | 🟡 | 0.21 `vision_control.py` drag/scroll |
| 3.8 | Vision fallback on unseen apps | Native vision model drives any app | OCR click-by-text, screenshot tools; no Set-of-Mark vision loop | 🟡 | 0.21 Set-of-Mark + verify/retry |
| 3.9 | Action speed modes | Deliberate / Balanced / Fast | `action_speed` setting (deliberate/balanced/fast) | ✅ | Keep |
| 3.10 | Mid-task steering | Speak/type to redirect while it works | Task inbox: routing (`add N`/`new`/`stop N`) + Live steering | ✅ | 0.21 faster re-plan |
| 3.11 | Appshots / look at this window | Appshots: Alt+Alt (Windows) sends frontmost app screenshot+text | Screen context via `context.py`/live screen; no single dedicated window-share hotkey | 🟡 | 0.21 Ctrl+Alt+S `appshots.py` |
| 3.12 | Camera / live "look at this" | Video calls / GPT-Live video | Camera Reader OCR (`camera_ar.py`), camera gestures/games | ✅ Moat | 0.21 optional camera frame input |
| 3.13 | Screenshot privacy controls | Skydive says video/audio not stored; may keep summary if flagged | Frames in memory only, pause after 45 s idle, screen watch off switch | ✅ Moat | 0.21 privacy zones |
| 3.14 | Teaching vs doing | Skydive can show how or do it | `guide.py` annotate + normal agents act | ✅ | 0.21 walkthrough steps |

## 4. Windows desktop control & apps

| # | Capability | ChatGPT + Sky/Skydive | Deep 0.19.0 → 0.20.0 | Status | Plan |
|---|---|---|---|---|---|
| 4.1 | Open/close/switch Windows apps | Codex computer use (Windows foreground), not general voice | `launch.py`, `desktop.py`, `commands.py` (open/close/minimize/maximize) | ✅ Moat | Keep |
| 4.2 | UI Automation tree actions | Behind Codex computer-use plugin | `uia.py`: dedicated COM thread, Invoke/Value/patterns, list windows | ✅ Moat | 0.21 hybrid verify |
| 4.3 | Click by description/OCR | Vision model | `vision.py` find text + click; `guide.py` OCR locator | ✅ | 0.21 vision control |
| 4.4 | Type / paste dictated text | Yes (computer use) | Fast paste, exact dictation, typing bar | ✅ | Keep |
| 4.5 | Settings toggles (Wi-Fi, BT, brightness, volume) | Through UI/computer use | Volume, brightness, Wi-Fi, media keys, alerts | ✅ Moat | Keep |
| 4.6 | Screen drawing / notes on top | Skydive overlay | `screenart.py`, `artoverlay.py`: draw/write/annotate anywhere | ✅ Moat | Keep |
| 4.7 | File operations with undo | Codex edits files; no universal undo | `undo.py` backup+undo for move/rename/copy/delete; organize Downloads | ✅ Moat | 0.21 action journal |
| 4.8 | Window/app memory | Computer History (macOS) | `app_memory.py`, workspaces, history | 🟡 | 0.23 Computer History |
| 4.9 | Multi-monitor awareness | Skydive whole desktop | Primary screen focus; multi-monitor not first-class yet | 🟡 | 0.21 multi-monitor capture |
| 4.10 | Locked-screen / background operation | Source mentions computer-use "locked use" on macOS | Requires unlocked desktop | ❌ | 0.22 note; Windows limits |

## 5. Browser, research & web

| # | Capability | ChatGPT + Sky/Skydive | Deep 0.19.0 → 0.20.0 | Status | Plan |
|---|---|---|---|---|---|
| 5.1 | Use your signed-in Chrome | Chrome extension (Chrome/Edge/Brave/Opera/Vivaldi), built-in browser | Deep Bridge Chrome extension + EverydayChrome, parallel tabs | ✅ Moat | Keep |
| 5.2 | Parallel multi-tab work | Chrome extension works across tabs, built-in browser | Multiple agents each in own tab | ✅ | Keep |
| 5.3 | Built-in browser | Yes (desktop) | Uses user's Chrome; no separate browser | ✅ Moat | Keep |
| 5.4 | Deep Research reports with citations | Deep Research in ChatGPT Work | Browser agent research; no dedicated cited report pipeline | ❌ | 0.22 `research.py` |
| 5.5 | Site tools (WebMCP) | WebMCP actions in built-in browser | DOM/CDP + extension bridge | 🟡 | 0.22 explore |
| 5.6 | Page watchers & changes | Scheduled/event tasks on websites | `watchers.py` background page checks + notify | ✅ Moat | Keep |
| 5.7 | Developer mode console/network | CDP in built-in browser with approval | Deep Bridge CDP context tools; no full debugger UI | 🟡 | Keep |
| 5.8 | Cloud browser login flows | ChatGPT cloud browser sign-in | Local Chrome already signed in — simpler | ✅ Moat | Keep |
| 5.9 | Form autofill | Not a focus; browser autofill | `profile.py`/autofill: multi-page Google Forms, safe field rules, never submits | ✅ Moat | Keep |
| 5.10 | Reading Gmail/Cal/Drive/Slack | Plugins + scheduled tasks | Gmail via Chrome bridge; no OAuth connectors yet | 🟡 | 0.22 MCP/connectors |

## 6. Memory, personal context & data

| # | Capability | ChatGPT + Sky/Skydive | Deep 0.19.0 → 0.20.0 | Status | Plan |
|---|---|---|---|---|---|
| 6.1 | Persistent memory | Memory auto-learn across chats | `vault.py` DPAPI facts + `app_memory.py` + conversation digest | 🟡 | 0.23 auto-memory |
| 6.2 | Projects with scoped instructions/files | Projects (shared, scoped) | Memories + sources; no project isolation | 🟡 | 0.23 `projects.py` |
| 6.3 | Personal profile memory | Basic memory + custom instructions | Owner bootstrap from CV/website, profile fields, form mappings | ✅ Moat | Keep |
| 6.4 | Second Brain / document RAG | Projects + uploaded files + cloud search | `second_brain.py`: 117 local docs (web, PDF, GitHub, notes), local FTS | ✅ Moat | Keep |
| 6.5 | PDF upload & OCR | Native file understanding | Local PDF OCR (winocr) + DPAPI-encrypted uploads | ✅ Moat | Keep |
| 6.6 | Computer History timeline | Computer History (macOS, Pro/Business/Enterprise) | Activity log/audit; no searchable screen history yet | ❌ | 0.23 `computer_history.py` |
| 6.7 | Cross-device memory | Cloud sync all devices | Encrypted folder sync (`sync.py`) optional; no cloud | 🟡 | 0.22 relay/mobile |
| 6.8 | Memory controls / delete | Manage memories in settings | Portal memory add/delete + vault | ✅ | Keep |
| 6.9 | Context survives reconnects | Thread persistence in cloud | `Conversation._digest` keeps last 4 exchanges across refresh | ✅ | Keep |
| 6.10 | Shared threads / collaboration | Shared read-only thread links, ChatGPT Space collab | Local single-user; exports/reports only | ❌ | Not core (1.0 optional) |

## 7. Autonomy, scheduling & background agents

| # | Capability | ChatGPT + Sky/Skydive | Deep 0.19.0 → 0.20.0 | Status | Plan |
|---|---|---|---|---|---|
| 7.1 | Proactive background agents | Dots run on cloud computers between chats | Routines/jobs only while PC on and Deep running | ❌ | 0.22 `missions.py` + optional relay |
| 7.2 | Scheduled tasks | Scheduled tasks, cron-like, shared allowance | Routines (daily/weekday/weekend/weekday) in `watchers.py` | 🟡 | 0.22 mission checkpoints |
| 7.3 | Event triggers | Gmail/Slack/GitHub event triggers | `triggers.py`: downloads, battery, app launch, clipboard, page watchers | ✅ Moat (local events) | 0.22 connectors events |
| 7.4 | Hours-long Work sessions | ChatGPT Work runs for hours, checkpoints | Agents per task with 25-step budget; no multi-hour mission | 🟡 | 0.22 missions |
| 7.5 | Works while laptop off | Dots/Work cloud continues | Nothing runs when PC is off | ❌ | 0.22 optional Deep Relay |
| 7.6 | Progress notifications | In-app + mobile | Phone companion + Telegram/WhatsApp + tray | ✅ | 0.22 richer cards |
| 7.7 | Recurring briefings | Scheduled tasks can summarise | `briefing.py` morning briefing + routines | ✅ Moat | Keep |
| 7.8 | Durable task queue | Cloud-managed | In-memory queue; lost on restart | 🟡 | 0.22 SQLite missions |
| 7.9 | Job-search / follow-ups | Via Work/connectors | `career.py` job tracker + follow-up reminders | ✅ Moat | Keep |
| 7.10 | Team/shared agents | Workspace agents, team tasks | Single user (owner lock for protection) | ❌ | Not core |

## 8. Coding & developer workflows

| # | Capability | ChatGPT + Sky/Skydive | Deep 0.19.0 → 0.20.0 | Status | Plan |
|---|---|---|---|---|---|
| 8.1 | Coding agent | Codex app integrated, cloud + local, worktrees | `codepair.py` tools + `project_brain.py` + `coding.py` | 🟡 | 0.21 benchmark on coding tasks |
| 8.2 | Run tests / explain error | Codex terminal/tests | `run tests`, `explain this error`, `summary profile` | ✅ local helper | Keep |
| 8.3 | Diff review / project state | Inline PR review, multi-repo | `project_brain.py` diff review, PROJECT_STATE.md | 🟡 | Keep |
| 8.4 | Apply patch + test + rollback | Codex can edit/test | `codepair.apply_patch_and_test` with auto-revert | ✅ Moat | Keep |
| 8.5 | Parallel coding chats | Multiple Codex threads + worktrees | 4 parallel worker agents, tasks in tabs | ✅ | Keep |
| 8.6 | IDE/CLI integration | Codex CLI/IDE extension/cloud | Voice/portal/local terminal tools; no IDE extension | ❌ | Optional later |
| 8.7 | Security scanning | Codex Security Cloud | Deep Doctor (`health.py`) self-checks | 🟡 | Keep |
| 8.8 | GitHub integration | Native GitHub/GitLab plugins | README/source index + GitHub token (DPAPI) + source refresh | 🟡 | 0.22 connector |

## 9. Documents, creation & media

| # | Capability | ChatGPT + Sky/Skydive | Deep 0.19.0 → 0.20.0 | Status | Plan |
|---|---|---|---|---|---|
| 9.1 | Word documents | Work creates docs | `office.py`: docx read/write | ✅ (local) | Template polish 0.22 |
| 9.2 | Excel spreadsheets | Work creates sheets with analysis | `office.py`: xlsx read/write | 🟡 | 0.22 `analysis.py` charts |
| 9.3 | PowerPoint slides | Work generates decks from templates | `office.py`: pptx create; no template cloning | 🟡 | 0.22 deck templates |
| 9.4 | PDF creation/merge | Work can produce PDFs | `office.py` PDF create/read, merge | ✅ Moat | Keep |
| 9.5 | Hosted Sites / web apps | Sites: create/deploy hosted apps | Local portal only; no hosted site publishing | ❌ | 0.22 local "publish" export |
| 9.6 | Meme / story / scrapbook | Image generation | `storygen.py` with Devanagari font support | ✅ Moat | 0.22 image generation |
| 9.7 | Data analysis | ChatGPT Work/Codex analysis | No pandas sandbox yet | ❌ | 0.22 `analysis.py` |
| 9.8 | Screen drawing / annotated guides | Skydive overlay | `screenart.py` + `guide.py` annotations | ✅ Moat | Keep |
| 9.9 | Meeting notes & diarization | Meeting plugins (via connectors); phone/cloud transcription | `meeting2.py`: system audio loopback + diarization + mock interview — local | ✅ Moat | Keep |
| 9.10 | Resume / cover letter / job tailoring | Work can write documents | `career.py` resume tailoring + cover letters + job tracker | ✅ Moat | Keep |
| 9.11 | Voice narration of answers | Yes | Gemini TTS / SAPI; Hinglish-friendly | ✅ | 0.21 quality |
| 9.12 | Audio/video editing | Some via Work/Sora ecosystem | Not built | ❌ | Defer |

## 10. Phone, mobile, remote & sync

| # | Capability | ChatGPT + Sky/Skydive | Deep 0.19.0 → 0.20.0 | Status | Plan |
|---|---|---|---|---|---|
| 10.1 | Native mobile app | iOS + Android apps, iPad, widgets | PWA portal + Phone Companion web page (LAN) | 🟡 | 0.22 Android wrapper (TWA/Capacitor) |
| 10.2 | Remote control of PC | Remote on iOS to Mac/Windows, Codex remote | Phone Companion commands/approvals (LAN + token) | ✅ Moat (local) | 0.22 secure tunnel + relay |
| 10.3 | QR pairing | n/a (account login) | QR code + link pairing in portal | ✅ Moat | Keep |
| 10.4 | Messaging entry points | iMessage/RCS, email, Slack, Teams | Telegram bot (two-way), WhatsApp outgoing notifications | 🟡 | 0.22 Telegram 2.0, internet relay |
| 10.5 | Push notifications | Native push | Custom phone page notes; Telegram/WhatsApp push if configured | 🟡 | 0.22 WebPush/FCM |
| 10.6 | Voice from phone | Voice on iOS/Android in Work | Telegram text/commands only | ❌ | 0.22 voice notes → commands |
| 10.7 | Cross-device handoff | Start on desktop, continue web/mobile | Encrypted folder sync for vault/settings/shortcuts | 🟡 | 0.22 relay |
| 10.8 | Apple Watch | Dots on watch | No | ❌ | Not core (Windows-first) |
| 10.9 | Phone approvals | Approvals in ChatGPT UI / remote | Portal/Telegram approvals, `remote_approvals` feature | ✅ Moat | 0.22 inline buttons |
| 10.10 | LAN-only privacy | Cloud round-trip | LAN-only by default; no cloud account needed | ✅ Moat | Keep |

## 11. Privacy, safety, security & trust

| # | Capability | ChatGPT + Sky/Skydive | Deep 0.19.0 → 0.20.0 | Status | Plan |
|---|---|---|---|---|---|
| 11.1 | Local-first processing | Cloud-first; Skydive streams screen/audio to cloud | Local commands, local wake, local OCR/Whisper, local Second Brain | ✅ Moat | Keep |
| 11.2 | Secret storage | OpenAI account/cloud | DPAPI vault, write-only API keys/tokens, encrypted PDFs/GitHub token | ✅ Moat | 0.23 signing |
| 11.3 | Owner lock | Account/2FA | `ownerlock.py` face/voice/PIN before sensitive actions | ✅ Moat | Keep |
| 11.4 | Privacy redaction before cloud AI | Enterprise controls; not user-level redaction | `privacy.py` categories → `[hidden]` before cloud prompts | ✅ Moat | Keep |
| 11.5 | Action confirmation for send/delete | Skydive asks for sends/deletes, auto-review monitor | Trust Center rules, risky confirm option, double-Esc stop; no universal pre-action review yet | 🟡 | 0.21 `safety_review.py` + journal |
| 11.6 | Prompt-injection hardening | Safeguard model evaluates actions | Planner policies + trust rules; formal untrusted-content tags planned | 🟡 | 0.21 tags + regression tests |
| 11.7 | Audit log | Action record in chat/task | 300-entry local audit DB visible in portal + CSV/JSON export | ✅ Moat | 0.21 journal |
| 11.8 | Compliance / enterprise | SOC 2, SSO, admin console, Compliance API | None (personal tool) | ❌ | Not core |
| 11.9 | Plugin sandbox | Cloud agent safeguards & approvals | `plugin_sandbox` feature + local plugin store | 🟡 | 0.22 manifest permissions |
| 11.10 | Data retention controls | Retention policies, temporary chats | Local files you control; audit/in-memory frames | ✅ Moat | 0.23 Computer History controls |
| 11.11 | Network exposure | Managed cloud | Localhost default; token-protected LAN opt-in; same-origin POST + body-drain fix | ✅ Moat | Keep |

## 12. Dashboard, control, platform & cost

| # | Capability | ChatGPT + Sky/Skydive | Deep 0.19.0 → 0.20.0 | Status | Plan |
|---|---|---|---|---|---|
| 12.1 | Unified control centre | Settings + usage/admin; no local A–Z index | 18-tab portal (A–Z index, Settings, Features A–Z, Phone & sync, workflows, analytics, audit) | ✅ Moat | 0.20 telemetry cards |
| 12.2 | Global shortcut coverage | Ctrl+Space Skydive; Win+Alt+P Pets; Alt+Alt Appshots | 6 hotkeys: listen, stop, type, orb, dashboard, quit | ✅ | 0.21 Ctrl+Alt+S appshot |
| 12.3 | Feature switches | Plan/workspace settings | 45 toggles in Settings + dashboard Features A–Z | ✅ Moat | Keep |
| 12.4 | Benchmark transparency | Vendor-reported Skydive speed claims | `bench.py` DeepBench 50 tasks + local metrics (0.20) + published reports | ✅ Moat | 0.21 live benchmark suite |
| 12.5 | Observability | Usage dashboard, audit, admin | Cost log, provider health, quota table, voice stats, local metrics JSONL | ✅ Moat | Keep |
| 12.6 | Cost model | $0 free tier limited; Skydive needs Pro $100–$500/mo | ₹0 default with free provider pools; BYOK optional; budgets | ✅ Moat | Keep |
| 12.7 | Installer / updates | Managed app stores | Inno Setup installer, auto-update check; unsigned | 🟡 | 0.23 signed installer + signed updates |
| 12.8 | Onboarding | Polished consumer onboarding | `onboarding.py` wizard; screen-reader/visual polish pending | 🟡 | 0.23 Hub polish |
| 12.9 | Test suite depth | Internal at OpenAI scale | 663 offline tests, 41 UI smoke, 46 E2E (0.19) → grow by release | ✅ | Keep |
| 12.10 | Cross-platform | Mac, Windows, web, Linux preview, iOS, Android | Windows 10/11 only | 🟡 | Windows-first deliberate |
| 12.11 | Multilingual UI | Many UI languages | English + Hindi/Hinglish UI labels | 🟡 | Keep |
| 12.12 | Business / team model | Free/Go/Plus/Pro/Business/Enterprise seats | Personal, free/open-compatible | ✅ Moat | Keep personal |

---

## Summary counts (Deep 0.19.0 baseline → target 1.0)

| Status | 0.19.0 rows (of 129) | What it means |
|---|---|---|
| ✅ lead / parity | 66 | Keep investing (wake word, owner lock, privacy, dashboard, local office, meeting, phone companion, price) |
| 🟡 partial | 42 | Close depth gaps (voice latency, live vision speed, safety review, autonomy durability, connectors, mobile push/packaging, memory OS) |
| ❌ gap | 21 | Planned: Ultra lane/model quality, autonomous cloud agents/missions, native mobile voice, research pipeline, image generation, data analysis, hosted Sites, computer history, Computer Use on arbitrary apps at frontier quality, enterprise compliance (deliberately not building) |

**Where Deep wins today (moat):** Windows-native + available now vs Skydive Mac-only; price (free vs $100–$500/mo); local-first privacy + owner lock/voiceprint; Hinglish/Hindi; always-on wake + barge-in; 18-tab local dashboard; 45 features; local office/meeting/diarisation/OCR/phone companion/sync; BYOK multi-provider fallback.

**Where ChatGPT + Sky/Skydive wins today:** frontier model IQ (GPT-6.3 Astra), live video speed/continuous screen feed (Skydive), native autonomous cloud agents (Dots/Work/Codex), mobile/remote ecosystem, plugins/MCP scale, research/citations, image/data/Sites creation, enterprise compliance.

**Next release focus:** `0.23.0` — Memory OS/Trust/Polish (Computer History, Projects, Hub, code signing) and the remaining `0.22.0` ecosystem items (MCP/connectors, Deep Relay, mobile 2.0). Shipped in `0.22.0`: Missions/Deep Dots, Deep Research with citations, Image Studio, spreadsheet analysis. `0.22.1`/`0.22.2`: AI mode shortcut in Settings with 2 explicit options — Option 1 free chain (SenseNova → NVIDIA Nemotron → DeepSeek V4.1 → remaining keys), Option 2 only DeepSeek V4.1 via OpenCode — live hot-swap. `0.22.3`: Phone app (LAN-bound phone server, installable PWA 2.0 with PNG icons/SW/share target, native Android APK with QR scan + paste-link pairing + share-to-Deep, token reset, QR diagnostics, portal-v11). `0.23.0`: Remote Everywhere — Cloudflare Quick Tunnel public HTTPS link/QR (anywhere access), AnyDesk-style Remote Desktop (live screen + touch/mouse/keyboard/typing), phone voice commands, 47 features, portal-v12; fixed dashboard hotkey/tray browser-open NameError. `0.24.0`: Phone app 2.0 — remote-only mode (normal Quit hides Deep UI, phone control/commands keep running; tray Show Deep / Quit completely), tabbed UI, trackpad precision mode, clipboard sync, Lock PC, key combos, file transfer, in-app APK update check, portal-v13. `0.25.0`: full-screen remote display on the phone (edge-to-edge laptop screen + floating toolbar/keyboard bar, Android immersive full-screen bridge, APK 0.25.0). `0.26.0`: Android Agent Core — Deep controls the Android phone itself: on-device AccessibilityService (UI tree + Android 11+ screenshots, gestures, typing, global keys), rule + vision-LLM planner over the phone server/tunnel, floating bubble + notification + Hinglish TTS, confirmation (“haan” or repeat command twice) and hard-blocked banking/UPI/password apps, dashboard Android-agent card, 48 features, portal-v14, APK 0.26.0 (7). `0.27.0`: Android agent smart flows — compound multi-step commands, deep links via `open_url` (YouTube/Play Store/Maps/Google/websites), Reels Autopilot policies (like/save/skip ads/slow-fast dwell via `pause_ms`), Agent tab quick chips + persisted recent-task history, bubble drag position memory, APK 0.27.0 (8). `0.28.0`: Always-On Background Agent — Deep's PC brain runs as an independent background process (no OpenCode/terminal needed), Startup shortcut repair + detached WMI launch, dashboard always-on card + `/api/portal/always-on`, portal-v15, tests 726, E2E 78. `0.29.0`: Reliability + Integrations — tunnel public-URL health probe + auto-retry + named-tunnel token mode, local Computer History timeline (collector + dashboard card + search), Deep MCP server (stdio tools), 50 features, portal-v16. `0.30.0`: Vision Reliability + MCP Client — multi-monitor live vision (all displays composite), click-and-verify with OCR retry, MCP client for external stdio servers (mcp_servers.json), 51 features, portal-v17. `0.31.0`: MCP everywhere + connectors — Deep MCP server proxy tools for external MCP servers and token connectors (Slack/Notion/GitHub/Telegram), verified vision clicks (vision_click verify=true + OCR retry), named-tunnel wizard in dashboard, 52 features, portal-v18. `0.32.0`: Fast Local Mode — phone-local instant commands (no PC round-trip), fast reels, rapid game taps/swipes/combos, faster PC-path timings + smaller screenshots, APK 0.28.0 (9). `0.33.0`: Game Loops + Bubble 2.0 + Quick Features — loop/time-limited game macros (`loop N times: …`, `for 60 minutes`, `jab tak main na rokun`), reels by duration, game app aliases (COC, Clash Royale, BGMI, Free Fire…), tap picker macro recorder, notification quick-features panel, iPhone-style punch-hole bubble drag + edge/Dynamic-Island dock, APK 0.29.0 (10). `0.34.0`: Phone Live Watch — “phone ki screen dekhta raho” par phone apni screen PC ko live stream karta hai (ScreenStreamer, ~1 fps, memory only, Android 11+), dashboard Phone tab par live viewer card (portal-v19), phone Agent tab/quick panel/voice controls, APK 0.30.0 (11). `0.34.1`: openApp multi-launcher fix (launches the matched launcher activity via explicit ComponentName), APK 0.30.1 (12), agent play-verified on COC-style and Clash-Royale-style test battles (5 wins/58 s each, repeat loop until stop, live watch frames while playing); real COC 19.32.21 / Clash Royale 17.456.261206 APKs crash on the x86_64 Google-APIs emulator so real-game play still needs the user's phone. `0.34.2`: no step-by-step chatter (silent intermediate LLM steps, PC-loop speaks only final line, quiet goals like “badbada mat” suppress routine speech), instant PC rule for game intents, local game auto-play (“game khelo / Clash Royale khelo 1 ghanta” → saved tap-picker macro loops silently on-device), APK 0.30.2 (13). `0.34.3`: phone self-update / PC-pushed APK — idle poll reports app version, PC serves newer APK info (+ push endpoint), SelfUpdater downloads /app.apk with SHA-256 check, PackageInstaller session, DeepAgentService auto-confirms the system installer dialog (isAccessibilityTool), phone page Update now, APK 0.30.3 (14); emulator verified 14→15 auto-update twice without manual taps. Full plan: `docs/PLAN_10_OF_10.md`.

---

### Sources
- OpenAI — *OpenAI acquires Software Applications Incorporated, maker of Sky* (23 Oct 2025): https://openai.com/index/openai-acquires-software-applications-incorporated
- OpenAI — *ChatGPT is now a partner for your most ambitious work* (9 Jul 2026, updated 14 Dec 2026): https://openai.com/index/chatgpt-for-your-most-ambitious-work
- ChatGPT Learn — *What's new* (Skydive 14 Dec 2026; GPT-6.3 Astra 11 Dec 2026; GPT-Live voice; plugins; Sites; Dots; etc.): https://learn.chatgpt.com/docs/whats-new
- DataCamp — *What Is OpenAI Skydive? How ChatGPT's Mac Agent Works* (15 Dec 2026): https://www.datacamp.com/blog/openai-skydive
- Deep repo evidence: `vani/features.py`, `vani/live.py`, `vani/guide.py`, `vani/screen_stream.py`, `vani/harness.py`, `vani/plugins.py`, `vani/undo.py`, `vani/triggers.py`, `vani/bench.py`, `vani/metrics.py`, `vani/router.py`, `README.md`, `DEV_NOTES.md`.
