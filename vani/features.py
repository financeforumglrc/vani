"""Every optional Deep feature, each with one on/off switch saved in .env (Settings -> Features).

Feature modules call :func:`on` at use time, so a switch saved from Settings (or changed in .env) takes
effect immediately for checks that run in the running app, and always after a restart. Missing env vars use
the default below. Booleans: 1/true/yes/on enable, 0/false/no/off disable.
"""
from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Feature:
    id: str
    env: str
    label: str
    group: str
    default: bool
    help: str = ""


FEATURES: tuple[Feature, ...] = (
    # ---- Coding Companion + Project Brain ----
    Feature("coding_companion", "VANI_CODING_COMPANION", "Coding Companion (roadmap phases, tests, safety pause)",
            "Coding Companion & Project Brain", True,
            "Master switch for the coding companion: roadmap phases, running tests/lint and stopping on failures."),
    Feature("screen_watch", "VANI_SCREEN_WATCH", "Screen watching (detect when the coding window finishes a phase)",
            "Coding Companion & Project Brain", True,
            "Watch the coding app window for finished phases ('done', prompt returned, test results)."),
    Feature("auto_write", "VANI_AUTO_WRITE", "Auto-write the next phase prompt into the coding window",
            "Coding Companion & Project Brain", False,
            "Type the next roadmap phase prompt into the coding app automatically."),
    Feature("auto_continue", "VANI_AUTO_CONTINUE", "Auto-continue (press Enter / start the next phase automatically)",
            "Coding Companion & Project Brain", False,
            "Send the prompt / press Enter without asking. Risky or blocked phases always stop for you."),
    Feature("live_preview", "VANI_LIVE_PREVIEW", "Live Preview card (phase, elapsed time, latest error, test status)",
            "Coding Companion & Project Brain", True,
            "Show the coding live preview on the status pill, dashboard and phone."),
    Feature("project_brain", "VANI_PROJECT_BRAIN", "Project Brain (codebase index, PROJECT_STATE.md, diff review)",
            "Coding Companion & Project Brain", True,
            "Local index of your repo, architecture notes and 'what changed / review my diff' answers."),
    # ---- Screen Vision + OCR ----
    Feature("screen_vision", "VANI_VISION", "Screen Vision + OCR (read the screen/PDFs, click by text)",
            "Screen Vision & OCR", True,
            "Windows OCR for screenshots, scanned PDFs and images; look at the screen and click by description."),
    # ---- Phone Companion + sync ----
    Feature("phone_companion", "VANI_PHONE", "Phone Companion (local web app: status, commands, approvals)",
            "Phone Companion & Sync", True,
            "Serve a phone-friendly page from this PC on your local network (token protected)."),
    Feature("remote_access", "VANI_REMOTE_ACCESS",
            "Remote access from anywhere (HTTPS tunnel: phone works outside home Wi-Fi)",
            "Phone Companion & Sync", True,
            "Starts a Cloudflare Quick Tunnel (cloudflared auto-downloaded) to the token-protected phone app — "
            "public HTTPS URL for QR pairing, PWA install, phone mic voice commands. VANI_TUNNEL=off disables."),
    Feature("remote_desktop", "VANI_REMOTE_DESKTOP",
            "Remote desktop (see PC screen + control mouse/keyboard from phone, AnyDesk-style)",
            "Phone Companion & Sync", True,
            "Phone app Remote tab: live screen frames (memory only, private windows hidden) + touch/mouse/keyboard "
            "control. VANI_REMOTE_DESKTOP=false disables."),
    Feature("android_agent", "VANI_ANDROID_AGENT",
            "Android agent (Deep controls your phone: apps, taps, scroll, reels, screen reading)",
            "Phone Companion & Sync", True,
            "Phone app Agent tab + floating bubble: on-device AccessibilityService with Deep AI brain (PC or rule "
            "planner), visual confirmations, banking/password apps blocked. VANI_ANDROID_AGENT=false disables."),
    Feature("computer_history", "VANI_COMPUTER_HISTORY",
            "Computer History (local timeline of apps/windows + search)", "Phone Companion & Sync", True,
            "Samples the foreground app/window every ~15 s into a local SQLite timeline (private/incognito/password "
            "windows skipped; never uploaded). Dashboard Overview card + MCP tool deep_computer_history."),
    Feature("mcp_server", "VANI_MCP_SERVER",
            "MCP server (expose Deep tools to any MCP client over stdio)", "Automation & Recording", True,
            "Run `python -m vani.mcp_server`: tools deep_status, deep_memory_search, deep_memory_add, "
            "deep_computer_history for Claude Desktop / Cursor / OpenCode / any MCP client. Stdio only, no network port."),
    Feature("mcp_client", "VANI_MCP_CLIENT",
            "MCP client (connect Deep to external MCP servers from mcp_servers.json)", "Automation & Recording", True,
            "Spawns stdio MCP servers listed in %LOCALAPPDATA%\\Vani\\mcp_servers.json, lists their tools and calls "
            "them (vani.mcp_client.list_server_tools / call). VANI_MCP_CLIENT=false disables."),
    Feature("connectors", "VANI_CONNECTORS",
            "Connectors (Slack, Notion, GitHub notifications, Telegram) via env tokens", "Automation & Recording", True,
            "Token-based connector actions (no OAuth): Slack list_channels/post_message, Notion search, GitHub "
            "notifications, Telegram send_message. MCP tools deep_connector_list / deep_connector_call."),
    Feature("remote_approvals", "VANI_REMOTE_APPROVALS", "Approve risky actions from my phone",
            "Phone Companion & Sync", False,
            "When a task needs permission, also ask from the phone page."),
    Feature("push_notifications", "VANI_NOTIFY", "Push notifications when tasks finish (Telegram if configured)",
            "Phone Companion & Sync", True,
            "Notify the phone page / Telegram when a task or routine finishes."),
    Feature("encrypted_sync", "VANI_SYNC", "Encrypted sync of vault, shortcuts and settings across PCs",
            "Phone Companion & Sync", False,
            "Passphrase-encrypted bundle written to a folder you choose (e.g. OneDrive)."),
    # ---- Documents & Office ----
    Feature("documents", "VANI_DOCUMENTS", "Documents & Office (Word, Excel, PowerPoint, PDF)",
            "Documents, Office & Career", True,
            "Read and create .docx, .xlsx, .pptx and .pdf locally."),
    Feature("profile_autofill", "VANI_PROFILE_AUTOFILL", "My Profile + safe form autofill",
            "Documents, Office & Career", True,
            "Fill name/email/phone/college/skills into forms from your saved profile; never payment fields."),
    Feature("job_tracker", "VANI_JOB_TRACKER", "Job tracker + resume tailoring / cover letters",
            "Documents, Office & Career", True,
            "Track applications and draft tailored resumes and cover letters with your profile."),
    # ---- Trust Center, Health & Routing ----
    Feature("trust_center", "VANI_TRUST_CENTER", "Trust Center (site/app rules, audit log, replay, pause all)",
            "Trust Center, Health & Routing", True,
            "Never-submit / never-autofill rules per site, a full action audit log and the emergency pause."),
    Feature("doctor", "VANI_DOCTOR", "Deep Doctor (self health check of keys, bridge, mic, camera, disk, plugins)",
            "Trust Center, Health & Routing", True,
            "Built-in diagnostics; run 'deep doctor' or Settings to see what is wrong."),
    Feature("circuit_breaker", "VANI_CIRCUIT_BREAKER", "Provider health circuit breaker (skip failing providers)",
            "Trust Center, Health & Routing", True,
            "Temporarily skip a provider that just failed repeatedly; it returns automatically later."),
    Feature("smart_router", "VANI_SMART_ROUTER", "Automatic model selection (cheap model for simple, strong for hard)",
            "Trust Center, Health & Routing", True,
            "Complex coding/analysis tasks try the stronger model first; simple ones stay on the fast model."),
    Feature("benchmark", "VANI_BENCHMARK", "Self-benchmark (offline task suite + history)",
            "Trust Center, Health & Routing", True,
            "Run a quick local benchmark and keep its score history."),
    # ---- Live dashboard ----
    Feature("live_dashboard", "VANI_LIVE_DASHBOARD", "Live dashboard (auto-updating tasks, cost, provider health, reports)",
            "Live Dashboard", True,
            "Local live web dashboard with search, session reports, and auto-ingest into Second Brain."),
    # ---- Meeting & Lecture Companion 2.0 ----
    Feature("meeting2", "VANI_MEETING2", "Meeting & Lecture Companion 2.0 (modes, summaries, action items)",
            "Meeting Companion 2.0", True,
            "Answer modes, automatic summary and action items saved to notes and Second Brain."),
    Feature("system_audio", "VANI_SYSTEM_AUDIO", "Hear computer audio too (Zoom/Meet/Teams/YouTube via loopback)",
            "Meeting Companion 2.0", False,
            "Capture what your speakers play (WASAPI loopback) in addition to the microphone."),
    Feature("diarization", "VANI_DIARIZATION", "Speaker labels (who said what)",
            "Meeting Companion 2.0", True,
            "Label turns as Speaker 1, Speaker 2... in the transcript and notes."),
    Feature("mock_interview", "VANI_MOCK_INTERVIEW", "Mock interview practice (questions + scores)",
            "Meeting Companion 2.0", True,
            "Deep asks interview questions for a role and scores your answers."),
    # ---- Automation ----
    Feature("desktop_recording", "VANI_DESKTOP_RECORDING", "Manual desktop recording (record my own clicks & keys)",
            "Automation & Recording", True,
            "Record a sequence of your clicks and typing, then replay it as a workflow."),
    Feature("event_triggers", "VANI_EVENT_TRIGGERS", "Event triggers (new download, battery, app launch, clipboard change)",
            "Automation & Recording", True,
            "Start a command automatically when a selected event happens."),
    Feature("workspaces", "VANI_WORKSPACES", "Workspaces (save/reopen yesterday's tabs and apps)",
            "Automation & Recording", True,
            "Save the open Chrome tabs and apps as a named workspace and restore them later."),
    Feature("task_resume", "VANI_TASK_RESUME", "Crash-proof task resume (auto-continue interrupted long tasks)",
            "Automation & Recording", True,
            "Every AI task checkpoints after each step in %LOCALAPPDATA%\\Vani\\tasks; if Deep/PC restarts "
            "mid-task it resumes automatically (up to 3 tries, 24 h) or manually from the dashboard."),
    Feature("desktop_upgrade", "VANI_DESKTOP_UPGRADE",
            "Deep Desktop Upgrade (quiet local launches, editable plan + Run gate, typed steps, per-upload approval, $0 routing)",
            "Automation & Recording", True,
            "Routes typed/voice commands through the shared local router: exact site launches (Arena/ChatGPT/Qwen/"
            "DeepSeek/Claude) and 'Hi' run silently with zero planner calls; compound requests open an editable "
            "Hinglish transcript + numbered plan and wait for Run/deliberate Enter; uploads need a fresh Allow once "
            "per transfer; role routing allows only local/OpenCode-Go/verified-free providers ($0 extra spend)."),
    # ---- Product polish ----
    Feature("auto_update", "VANI_AUTO_UPDATE", "Automatic update check",
            "Updates, Onboarding & More", True,
            "Check VANI_UPDATE_URL for a newer Deep release and notify you."),
    Feature("onboarding", "VANI_ONBOARDING", "First-run onboarding wizard",
            "Updates, Onboarding & More", True,
            "Welcome tour on first start: AI keys, Chrome extension and microphone test."),
    Feature("licensing", "VANI_LICENSE", "Licensing / Pro activation",
            "Updates, Onboarding & More", True,
            "Offline signed licence keys; the free tier keeps all existing features."),
    Feature("i18n", "VANI_I18N", "Hindi / Hinglish UI labels",
            "Updates, Onboarding & More", True,
            "Show Settings and new-feature messages in English, Hindi or Hinglish."),
    Feature("plugin_sandbox", "VANI_PLUGIN_SANDBOX", "Plugin sandbox (run plugin commands in a separate process)",
            "Updates, Onboarding & More", False,
            "Stronger isolation for untrusted plugins: separate process, timeout, crashes contained."),
    # ---- Advanced packs (0.18.0) ----
    Feature("camera_games", "VANI_CAMERA_GAMES", "Camera games (opening Windows Camera starts Rock-Paper-Scissors)",
            "Advanced Packs", True,
            "Local gesture recognition, Best-of-5 game window with Hinglish voice commentary; no frame leaves the PC."),
    Feature("auto_modes", "VANI_AUTO_MODES", "Auto modes (study / meeting / work + Do-Not-Disturb)",
            "Advanced Packs", True,
            "VS Code/Word → study mode, Zoom/Meet/Teams → meeting mode, charger plugged → work mode; DND pauses alerts."),
    Feature("barge_in", "VANI_BARGE_IN", "True barge-in (interrupt Deep by speaking while she talks)",
            "Advanced Packs", True,
            "Microphone stays active while Live voice replies play and interrupts playback when you speak louder."),
    Feature("voiceprint", "VANI_VOICEPRINT", "Owner voice print (only wake Deep with your own voice)",
            "Advanced Packs", True,
            "After enrolling your voice in the portal, the wake word is accepted only from a matching voice."),
    Feature("owner_lock", "VANI_OWNER_LOCK", "Owner lock (face / voice / PIN before sensitive actions)",
            "Advanced Packs", True,
            "Payments, sending messages, deletes and settings changes need a recent owner verification once a method is set."),
    Feature("workflow_board", "VANI_WORKFLOW_BOARD", "Workflow board (visual step editor, run & schedule workflows)",
            "Advanced Packs", True,
            "Edit recorded workflow steps in the portal, run them now, or schedule them on weekdays/weekends."),
    Feature("voice_games", "VANI_VOICE_GAMES", "Voice games (trivia quiz, antakshari, shayari, guess the animal)",
            "Advanced Packs", True,
            "Local zero-AI games played by voice/text with score keeping."),
    Feature("camera_reader", "VANI_CAMERA_READER", "Camera Reader (live local OCR overlay on the camera feed)",
            "Advanced Packs", True,
            "Point the camera at a page/board: Windows OCR boxes words live on the preview, nothing uploaded."),
    Feature("wellness", "VANI_WELLNESS", "Health & focus (screen time, 20-20-20 eye breaks, water reminders)",
            "Advanced Packs", True,
            "Local screen-time tracking with eye-break and hydration reminders; spoken/notified when due."),
    Feature("telegram_bot", "VANI_TELEGRAM_BOT", "Telegram bot (send tasks and get replies from chat)",
            "Advanced Packs", True,
            "Two-way long-polling bot when VANI_TELEGRAM_TOKEN is set; WhatsApp notifications when configured."),
    Feature("story_gen", "VANI_STORY_GEN", "Local storybook & meme generator",
            "Advanced Packs", True,
            "Builds a local HTML storybook from Pictures + memories, or a captioned meme PNG; nothing is uploaded."),
    # ---- 0.22.0 Autonomy & Creation ----
    Feature("missions", "VANI_MISSIONS", "Missions — Deep Dots (durable scheduled goals)",
            "Advanced Packs", True,
            "Named missions with 1-8 steps stored in missions.json; recurring schedules run one step per slot, one-off "
            "missions finish all steps; survives restarts."),
    Feature("creation_studio", "VANI_CREATION_STUDIO", "Creation Studio (Deep Research, poster/image edit, sheet analysis)",
            "Advanced Packs", True,
            "Local-first research reports with citations, offline poster/image-caption studio, and CSV/XLSX analysis "
            "with charts."),
)

BY_ID: dict[str, Feature] = {f.id: f for f in FEATURES}
_FALSE = ("0", "false", "no", "off", "disable", "disabled")


def parse_bool(value: str | None, default: bool) -> bool:
    if value is None or str(value).strip() == "":
        return default
    return str(value).strip().lower() not in _FALSE


def on(fid: str, env=None) -> bool:
    """True when feature `fid` is enabled (env var override, else its default)."""
    f = BY_ID.get(fid)
    if f is None:
        raise KeyError(f"unknown feature: {fid}")
    get = env if callable(env) else (env if env is not None else os.environ).get
    return parse_bool(get(f.env), f.default)


def any_on(prefix_or_group: str) -> bool:
    return any(on(f.id) for f in FEATURES if f.group == prefix_or_group or f.id.startswith(prefix_or_group))


def groups() -> list[tuple[str, list[Feature]]]:
    out: list[tuple[str, list[Feature]]] = []
    for f in FEATURES:
        if not out or out[-1][0] != f.group:
            out.append((f.group, []))
        out[-1][1].append(f)
    return out


def set_feature(fid: str, enabled: bool) -> None:
    """Persist one switch to .env (re-reads happen at runtime through on(); secrets unchanged)."""
    from .config import save_setting
    save_setting(BY_ID[fid].env, "true" if enabled else "false")


def snapshot() -> dict[str, bool]:
    return {f.id: on(f.id) for f in FEATURES}


def summary_text() -> str:
    lines = ["Features:"]
    for group, items in groups():
        lines.append(f" {group}")
        for f in items:
            lines.append(f"  - {f.label}: {'ON' if on(f.id) else 'OFF'}")
    return "\n".join(lines)
