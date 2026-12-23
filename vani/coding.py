"""Coding Companion: drive a roadmap of phases in OpenCode (or any coding window) hands-free, with safety.

How it works
  - A roadmap (roadmap.md) lists phases: ## Phase 1: Backend ... plus optional 'Tests:' commands.
  - Start it with "start coding companion in <project folder>" (or 'start coding companion' in the active
    project). Deep types phase 1's prompt into the coding window (only when Auto-write / Auto-continue are on).
  - Screen watching (Settings → Features) reads the coding window text; when it looks finished ('done',
    'all tests passed', prompt returned...), Deep runs the phase's tests/lint/build commands in the project.
  - Tests pass -> next phase; tests fail -> one fix prompt, pause after max_retries failures; dangerous prompts
    (rm -rf, force push, deploy, drop database...), a used-up AI budget or Trust Center Pause always stop it.
  - Live preview (phase, elapsed time, latest error, test status) is shown on the pill, live dashboard, phone.

Every switch is in Settings → Features: Coding Companion, Screen watching, Auto-write, Auto-continue,
Live Preview. With Auto-write/Auto-continue off, Deep still watches and runs tests but waits for you to say
'send next phase' / 'coding phase done'.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path

from . import features
from .vault import data_dir

STATE_FILE = data_dir() / "coding" / "state.json"
DANGER = re.compile(
    r"(?i)(\brm\s+-[a-z]*r[a-z]*f|\brm\s+-[a-z]*f[a-z]*r\b|rmdir\s+/s|\bdel\s+/[sqf]|\bformat\s+[a-z]:|"
    r"remove-item\b.*(-recurse|-r\b).*(-force|-f\b)|drop\s+(database|table|schema)|\btruncate\s+table|"
    r"git\s+push\b.*(--force|-f\b|--mirror)|git\s+reset\s+--hard\s+origin|git\s+clean\s+-[a-z]*f|"
    r"\bdeploy(?:ing)?\b|\bproduction\b|\bprod\b|kubectl\s+delete|terraform\s+(destroy|apply)|"
    r"\bshutdown\b|\breboot\b|\bdiskpart\b|\bcipher\s+/w|\bbcdedit\b|\breg\s+delete\b|"
    r"curl\b[^|]*\|\s*(ba)?sh|wget\b[^|]*\|\s*(ba)?sh|:\(\)\s*\{|mkfs\.|dd\s+if=|>\s*/dev/sd)"
)
# words that usually mean a phase has finished in a coding agent's output
_DONE = re.compile(r"(?i)\b(all (?:the )?tests? (?:passed|pass|are passing|green)|tests? passed|build succeeded|"
                   r"successfully (?:built|compiled|completed|implemented|finished)|implementation (?:complete|done|finished)|"
                   r"phase (?:complete|done|finished)|\btask (?:complete|done|finished)\b|\ball done\b|\bdone\b|"
                   r"\bfinished\b|\bcompleted\b|✓|✔)")
_ERR_LINE = re.compile(r"(?im)^.*(?:\bFAILED\b|\bERROR\b|\bFAIL\b|AssertionError|Traceback|Error:|"
                       r"\d+ (?:failed|errors?)\b).*$")
_PROMPT_END = re.compile(r"(?m)^\s*(?:PS\s+[^>]*>|[$>#]|❯|opencode>|codex>|claude>)\s*$")


def _clean_root(root: str | Path | None) -> Path:
    if root:
        return Path(root).expanduser().resolve()
    try:
        from . import project_brain
        p = project_brain.active_root()
        if p and p.is_dir():
            return p
    except Exception:
        pass
    return Path.cwd().resolve()


# ---------------- roadmap ----------------
def parse_roadmap(text: str) -> list[dict]:
    """Parse a roadmap markdown into phases [{title, prompt, tests:[cmd], danger:bool}]."""
    lines = (text or "").splitlines()
    phases: list[dict] = []
    cur: dict | None = None
    in_tests = False
    in_code = False
    heading_rx = re.compile(r"^\s*#{2,4}\s*(?:phase\s+)?(\d+[\).:\-–—]?\s*)?(.+?)\s*$", re.I)
    for raw in lines:
        line = raw.rstrip()
        m = heading_rx.match(line)
        is_top_phase = bool(m and re.match(r"^\s*#{2,4}\s*phase\s+\d+", line, re.I)) or \
            bool(m and re.match(r"^\s*#{2,4}\s*\d+[\).:\-–—]", line))
        if is_top_phase and m:
            title = m.group(2).strip()
            title = re.sub(r"^(?:phase\s+\d+\s*[:\-–—]?\s*)", "", title, flags=re.I).strip() or title
            cur = {"title": title, "prompt": [], "tests": [], "danger": False}
            phases.append(cur)
            in_tests, in_code = False, False
            continue
        if cur is None:
            continue
        if line.startswith("```"):
            in_code = not in_code
            continue
        tm = re.match(r"^\s*(?:\*\*)?(tests?|test commands?|verify|checks?|lint|build)(?:\*\*)?\s*:\s*(.*)$", line, re.I)
        if tm:
            in_tests = True
            rest = tm.group(2).strip()
            if rest:
                cur["tests"].append(rest.strip("` "))
            continue
        if in_tests:
            if not line.strip():
                continue
            am = re.match(r"^\s*[-*•]\s+(.+)$", line) or re.match(r"^\s*`([^`]+)`\s*$", line)
            if am:
                cur["tests"].append(am.group(1).strip().strip("`"))
                continue
            if line.startswith((" ", "\t")):
                cur["tests"].append(line.strip().strip("`"))
                continue
            in_tests = False
        cur["prompt"].append(line)
    out = []
    for p in phases:
        prompt = "\n".join(p["prompt"]).strip()
        out.append({"title": p["title"][:120], "prompt": prompt[:4000], "tests": p["tests"][:8],
                    "danger": bool(DANGER.search(prompt) or any(DANGER.search(t) for t in p["tests"]))})
    return out


def default_phases(goal: str) -> list[dict]:
    g = (goal or "the task").strip()[:300]
    return [
        {"title": f"Plan and implement: {g[:60]}", "prompt": f"Implement this goal in small, clean steps: {g}\n"
         "Read the existing code first, follow its patterns, and run the build/type checks when done.", "tests": [],
         "danger": False},
        {"title": "Add and run tests", "prompt": f"Write or update tests for: {g}\nRun the test suite and fix any failures.",
         "tests": [], "danger": False},
        {"title": "Review and finalize", "prompt": f"Review the diff for bugs, edge cases and security issues from: {g}\n"
         "Fix anything risky and make sure tests pass.", "tests": [], "danger": False},
    ]


def default_roadmap(goal: str) -> str:
    lines = [f"# Roadmap — {(goal or 'Coding task')[:80]}", ""]
    for i, p in enumerate(default_phases(goal), 1):
        lines += [f"## Phase {i}: {p['title']}", "", p["prompt"], ""]
        if p["tests"]:
            lines += ["Tests:", *[f"- {t}" for t in p["tests"]], ""]
    return "\n".join(lines).rstrip() + "\n"


def draft_roadmap(goal: str, agent=None, path: str | Path | None = None) -> tuple[Path, list[dict], bool]:
    """Write roadmap.md (AI-planned when the brain is available, else a sensible 3-phase plan)."""
    goal = (goal or "").strip()
    if not goal:
        raise ValueError("Tell me the goal, e.g. 'make a roadmap for adding login'.")
    text, ai_used = "", False
    if agent is not None and getattr(agent, "backends", None) is not None:
        try:
            from . import llm_util
            if not llm_util.blocked():
                text = llm_util.chat(agent, [
                    {"role": "system", "content": "Write a coding roadmap in markdown for an AI coding assistant. Format "
                     "EXACTLY: a # title, then 3-6 phases as '## Phase N: short title', each with a short concrete prompt "
                     "paragraph, then a line 'Tests:' followed by '- <command>' lines ONLY if real test/lint/build "
                     "commands are known (otherwise omit Tests). No other headings. No dangerous commands."},
                    {"role": "user", "content": f"Goal: {goal}"}], max_tokens=700, temperature=0.2).strip()
                if parse_roadmap(text):
                    ai_used = True
        except Exception as e:
            print(f"[coding] AI roadmap failed: {str(e)[:120]}")
            text = ""
    if not ai_used:
        text = default_roadmap(goal)
    phases = parse_roadmap(text) or default_phases(goal)
    p = Path(path) if path else data_dir() / "coding" / f"roadmap-{time.strftime('%Y%m%d-%H%M%S')}.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8")
    return p, phases, ai_used


# ---------------- helpers ----------------
def _fmt_elapsed(seconds: float) -> str:
    s = max(0, int(seconds))
    return f"{s // 60:02d}:{s % 60:02d}" if s < 3600 else f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"


def _default_typer(text: str, press_enter: bool) -> None:
    """Type into the focused coding window: paste via clipboard, then Enter only when asked."""
    from .desktop import _paste_text
    _paste_text(text)
    if press_enter:
        time.sleep(0.15)
        import keyboard
        keyboard.press_and_release("enter")


def _default_test_runner(cmd: str, cwd: str, timeout: float = 120.0) -> dict:
    try:
        r = subprocess.run(cmd, cwd=cwd, shell=True, capture_output=True, text=True, timeout=timeout,
                           encoding="utf-8", errors="replace",
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return {"ok": r.returncode == 0, "code": r.returncode, "out": (r.stdout or "")[-4000:],
                "err": (r.stderr or "")[-4000:]}
    except subprocess.TimeoutExpired:
        return {"ok": False, "code": -1, "out": "", "err": f"test command timed out after {timeout:.0f}s: {cmd[:100]}"}
    except Exception as e:
        return {"ok": False, "code": -1, "out": "", "err": f"{type(e).__name__}: {str(e)[:160]}"}


def _error_from(result: dict) -> str:
    blob = (result.get("out", "") + "\n" + result.get("err", "")).strip()
    hits = [m.group(0).strip() for m in _ERR_LINE.finditer(blob)]
    if hits:
        return "\n".join(hits[:4])[:400]
    return (blob[-400:] or f"exit code {result.get('code')}")[:400]


# ---------------- companion state machine ----------------
class CodingCompanion:
    def __init__(self, root: str | Path | None = None, roadmap_path: str | Path | None = None, typer=None,
                 test_runner=None, max_retries: int = 2, agent=None, state_path: str | Path | None = None):
        self.state_path = Path(state_path) if state_path else STATE_FILE
        self.typer = typer or _default_typer
        self.test_runner = test_runner or _default_test_runner
        self.max_retries = int(max_retries)
        self.agent = agent
        self.data: dict = {}
        if root is not None or roadmap_path is not None:
            self._init(root, roadmap_path)

    # ---- persistence ----
    def _blank(self) -> dict:
        return {"active": False, "root": "", "roadmap": "", "phases": [], "index": 0, "status": "idle",
                "started_at": 0.0, "phase_started_at": 0.0, "attempts": 0, "tests": "not run", "latest_error": "",
                "log": [], "last_sig": "", "fix_prompt": False, "max_retries": self.max_retries}

    def save(self) -> None:
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.state_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, self.state_path)
        except OSError as e:
            print(f"[coding] could not save state: {e}")

    @classmethod
    def load(cls, state_path: str | Path | None = None, **kw) -> "CodingCompanion | None":
        p = Path(state_path) if state_path else STATE_FILE
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return None
        if not isinstance(data, dict) or not data.get("phases"):
            return None
        obj = cls.__new__(cls)
        obj.state_path, obj.typer, obj.test_runner, obj.max_retries, obj.agent, obj.data = p, kw.get("typer") or _default_typer, kw.get("test_runner") or _default_test_runner, kw.get("max_retries", data.get("max_retries", 2)), kw.get("agent"), data
        return obj

    def _init(self, root, roadmap_path):
        self.data = self._blank()
        self.data["root"] = str(_clean_root(root))
        if roadmap_path:
            self._load_phases(Path(roadmap_path))
        elif self.data["root"] and (Path(self.data["root"]) / "roadmap.md").is_file():
            self._load_phases(Path(self.data["root"]) / "roadmap.md")

    def _load_phases(self, path: Path):
        if not path.is_file():
            raise FileNotFoundError(f"roadmap not found: {path}")
        phases = parse_roadmap(path.read_text(encoding="utf-8", errors="replace"))
        if not phases:
            raise ValueError("The roadmap has no phases. Use headings like '## Phase 1: Build backend'.")
        self.data["roadmap"] = str(path)
        self.data["phases"] = phases

    def _log(self, msg: str) -> None:
        self.data.setdefault("log", []).append({"ts": time.strftime("%H:%M:%S"), "msg": msg[:300]})
        self.data["log"] = self.data["log"][-40:]
        print(f"[coding] {msg}")

    # ---- queries ----
    @property
    def active(self) -> bool:
        return bool(self.data.get("active"))

    def phase(self) -> dict | None:
        ph = self.data.get("phases") or []
        i = int(self.data.get("index", 0))
        return ph[i] if 0 <= i < len(ph) else None

    def status(self) -> dict:
        ph = self.phase()
        now = time.time()
        return {"active": self.active, "root": self.data.get("root", ""), "status": self.data.get("status", "idle"),
                "index": int(self.data.get("index", 0)), "phase": int(self.data.get("index", 0)) + 1,
                "total": len(self.data.get("phases") or []), "phase_title": (ph or {}).get("title", ""),
                "next_prompt": (ph or {}).get("prompt", "")[:400], "prompt": (ph or {}).get("prompt", ""),
                "tests": self.data.get("tests", "not run"), "latest_error": self.data.get("latest_error", ""),
                "attempts": int(self.data.get("attempts", 0)), "max_retries": self.max_retries,
                "elapsed_s": round(now - float(self.data.get("started_at") or now), 1) if self.active else 0,
                "phase_elapsed_s": round(now - float(self.data.get("phase_started_at") or now), 1) if self.active else 0,
                "roadmap": self.data.get("roadmap", ""), "log": self.data.get("log", [])[-6:]}

    def preview_text(self) -> str:
        st = self.status()
        if not st["active"] and st["status"] == "idle":
            return "Coding Companion is idle."
        line = (f"Coding {st['phase']}/{st['total']}: {st['phase_title']} — {st['status']} · "
                f"{_fmt_elapsed(st['elapsed_s'])} elapsed · tests: {st['tests']}")
        if st["latest_error"]:
            line += " · error: " + st["latest_error"].splitlines()[0][:80]
        return line

    def summary(self) -> str:
        st = self.status()
        if not st["total"]:
            return "Coding Companion is not running."
        lines = [self.preview_text(), f"Project: {st['root']}", f"Roadmap: {st['roadmap'] or '(none)'}"]
        if st["next_prompt"] and st["status"] not in ("done", "stopped"):
            lines.append(f"Current phase prompt: {st['next_prompt'][:220]}")
        if st["latest_error"]:
            lines.append("Latest error: " + st["latest_error"][:240])
        if st["log"]:
            lines.append("Recent: " + "; ".join(f"{x['ts']} {x['msg']}" for x in st["log"][-3:]))
        return "\n".join(lines)

    # ---- control ----
    def start(self, *, send_first: bool | None = None) -> str:
        if not features.on("coding_companion"):
            return "Coding Companion is off. Turn it on in Settings → Features."
        if not self.data.get("phases"):
            self._init(self.data.get("root") or None, None)
            if not self.data.get("phases"):
                goal = ""
                rp = (Path(self.data.get("root") or ".") / "roadmap.md")
                if rp.is_file():
                    self._load_phases(rp)
        if not self.data.get("phases"):
            return ("No roadmap found. Make one first: 'make a roadmap for <goal>' (saves roadmap.md in your "
                    "project), then 'start coding companion'.")
        self.data.update({"active": True, "index": 0, "status": "running", "started_at": time.time(),
                          "phase_started_at": time.time(), "attempts": 0, "tests": "not run", "latest_error": "",
                          "last_sig": "", "log": [], "fix_prompt": False})
        self._log(f"started phase 1/{len(self.data['phases'])}: {self.phase()['title']}")
        self.save()
        if send_first if send_first is not None else (features.on("auto_write") or features.on("auto_continue")):
            self.send_current()
        return self.summary()

    def send_current(self, text: str | None = None) -> str:
        """Type the current phase prompt (or custom text) into the coding window."""
        if not features.on("coding_companion"):
            return "Coding Companion is off. Turn it on in Settings → Features."
        if not self.active and self.data.get("status") in ("done", "stopped", "idle"):
            return "Coding Companion is not running. Say 'start coding companion' first."
        ph = self.phase() or {}
        prompt = text if text is not None else (ph.get("prompt") or ph.get("title") or "")
        if DANGER.search(prompt or ""):
            return self.pause(f"refused a dangerous prompt: {DANGER.search(prompt).group(0)[:40]}")
        if not prompt.strip():
            return "There is no prompt for this phase."
        press = bool(features.on("auto_continue") and text is None)
        try:
            self.typer(prompt, press)
        except Exception as e:
            err = f"could not type into the coding window: {type(e).__name__}: {str(e)[:120]}"
            self.data["latest_error"] = err
            self.data["status"] = "waiting"
            self._log(err)
            self.save()
            return "I couldn't type the next phase: " + err
        self.data["status"] = "running"
        self.data["last_sig"] = ""
        self._log(f"typed phase {int(self.data.get('index', 0)) + 1} prompt" + (" + Enter" if press else ""))
        self.save()
        return (f"Sent phase {int(self.data['index']) + 1} prompt into the coding window"
                + (". Waiting for it to finish, then I'll run its tests." if not ph.get("tests")
                   else f". I'll run: {', '.join(ph['tests'][:3])} when it finishes."))

    def pause(self, reason: str = "asked") -> str:
        self.data["status"] = "paused"
        self.data["latest_error"] = (reason or "")[:400]
        self._log("paused: " + (reason or "")[:200])
        self.save()
        return f"Coding Companion paused: {reason}"

    def resume(self) -> str:
        if not self.data.get("phases") or self.data.get("status") in ("idle", "done", "stopped"):
            return "There is no paused coding companion to resume."
        self.data["status"] = "running"
        self.data["latest_error"] = ""
        self._log("resumed")
        self.save()
        return "Coding Companion resumed.\n" + self.summary()

    def stop(self) -> str:
        self.data["active"] = False
        self.data["status"] = "stopped"
        self._log("stopped")
        self.save()
        return "Coding Companion stopped."

    def is_done_text(self, text: str) -> bool:
        t = (text or "").strip()
        if len(t) < 6:
            return False
        tail = t[-2500:]
        if _DONE.search(tail):
            return True
        lines = [l for l in t.splitlines() if l.strip()]
        return bool(lines and _PROMPT_END.match(lines[-1]))

    def feed_screen(self, text: str) -> str:
        """The watched coding window changed. Detect finished phases and advance safely."""
        if not features.on("coding_companion"):
            return "off"
        if not self.active or self.data.get("status") != "running":
            return self.data.get("status", "idle")
        t = (text or "").strip()
        if len(t) < 6:
            return "running"
        sig = hashlib.sha1(t[-2000:].encode("utf-8", "replace")).hexdigest()
        if sig == self.data.get("last_sig"):
            return "running"
        if not self.is_done_text(t):
            return "running"
        self.data["last_sig"] = sig
        return self.complete_phase(t) or self.data.get("status", "running")

    def run_phase_tests(self, ph: dict) -> tuple[bool, list[dict]]:
        results = []
        ok_all = True
        for cmd in (ph.get("tests") or []):
            if DANGER.search(cmd):
                self.data["tests"] = "blocked dangerous test command"
                self.data["latest_error"] = f"refused dangerous test command: {cmd[:100]}"
                return False, [{"cmd": cmd, "ok": False, "out": "", "err": "refused: dangerous command"}]
            r = self.test_runner(cmd, self.data.get("root", ""))
            r = dict(r)
            r.setdefault("cmd", cmd)
            results.append(r)
            self.data["log"].append({"ts": time.strftime("%H:%M:%S"), "msg": f"test `{cmd[:60]}` -> {'pass' if r.get('ok') else 'FAIL'}"})
            if not r.get("ok"):
                ok_all = False
        return ok_all, results

    def complete_phase(self, screen_text: str = "", manual: bool = False) -> str:
        """Run the current phase's tests and decide: next phase, fix prompt, or pause."""
        if not features.on("coding_companion"):
            return "Coding Companion is off. Turn it on in Settings → Features."
        if not self.active or not self.phase():
            return "Coding Companion is not running."
        from . import trust, usage
        if trust.paused():
            return self.pause("Deep is paused (Trust Center)")
        over = usage.blocked()
        if over:
            return self.pause(f"AI budget: {over}")
        ph = self.phase()
        if DANGER.search(ph.get("prompt", "")) or ph.get("danger"):
            return self.pause(f"phase {int(self.data['index']) + 1} contains a dangerous instruction; not continuing")
        tests = ph.get("tests") or []
        bad_test = next((t for t in tests if DANGER.search(str(t))), None)
        if bad_test:
            return self.pause(f"refused dangerous test command: {str(bad_test)[:100]}")
        if not tests and manual:
            passed, detail = True, ""
        elif not tests:
            passed, detail = True, ""
        else:
            passed, results = self.run_phase_tests(ph)
            detail = ""
            if not passed:
                detail = "\n".join(_error_from(r) for r in results if not r.get("ok"))[:400] or "tests failed"
        if passed:
            self.data["tests"] = "passed" if tests else "no tests"
            self.data["latest_error"] = ""
            self.data["attempts"] = 0
            self.data["fix_prompt"] = False
            self.data["index"] = int(self.data.get("index", 0)) + 1
            self.data["phase_started_at"] = time.time()
            if self.data["index"] >= len(self.data["phases"]):
                self.data["status"] = "done"
                self.data["active"] = False
                self._log("all phases complete")
                self.save()
                return f"All {len(self.data['phases'])} phase(s) done — tests passed. Coding Companion finished."
            self._log(f"phase {self.data['index']}/{len(self.data['phases'])} done"
                      + (" (tests passed)" if tests else "") + f"; next: {self.phase()['title']}")
            self.save()
            if features.on("auto_write") or features.on("auto_continue"):
                return self.send_current()
            self.data["status"] = "waiting"
            self.save()
            return (f"Phase {self.data['index']} complete" + (" — tests passed" if tests else "") +
                    f". Next: {self.phase()['title']}. Say 'send next phase' to type it into the coding window.")
        # tests failed
        self.data["attempts"] = int(self.data.get("attempts", 0)) + 1
        self.data["tests"] = "failed"
        self.data["latest_error"] = detail
        self._log(f"phase {self.data['index'] + 1} tests failed (attempt {self.data['attempts']}/{self.max_retries}): {detail[:140]}")
        if self.data["attempts"] > self.max_retries:
            self.data["status"] = "paused"
            self.data["latest_error"] = f"tests failed {self.data['attempts']} times: {detail}"[:400]
            self.save()
            return f"Coding Companion paused: tests failed {self.data['attempts']} times. {detail[:180]}"
        if features.on("auto_write") or features.on("auto_continue"):
            fix = (f"Tests failed for phase {self.data['index'] + 1} ({ph['title']}):\n{detail}\n"
                   "Fix the failures without changing the goal, then run the tests again.")
            try:
                self.typer(fix, bool(features.on("auto_continue")))
                self.data["status"] = "running"
                self.data["last_sig"] = ""
                self._log("sent fix prompt to coding window")
                self.save()
                return f"Tests failed; sent a fix prompt to the coding window (attempt {self.data['attempts']}/{self.max_retries}). {detail[:160]}"
            except Exception as e:
                self.data["latest_error"] = f"{detail[:200]} (couldn't type fix: {str(e)[:80]})"
        self.data["status"] = "waiting"
        self.data["last_sig"] = ""
        self.save()
        return (f"Tests failed (attempt {self.data['attempts']}/{self.max_retries}): {detail[:200]}. "
                "Fix it in the coding app and say 'coding phase done', or say 'send next phase' / 'stop coding'.")


# ---------------- module-level control used by commands / app watcher ----------------
def current(**kw) -> CodingCompanion | None:
    return CodingCompanion.load(**kw)


def start_companion(root: str | Path | None = None, roadmap_path: str | Path | None = None, goal: str | None = None,
                    agent=None, typer=None, test_runner=None, max_retries: int = 2) -> CodingCompanion:
    if not features.on("coding_companion"):
        raise RuntimeError("Coding Companion is off. Turn it on in Settings → Features.")
    base = _clean_root(root)
    rp = Path(roadmap_path) if roadmap_path else (base / "roadmap.md")
    shared = data_dir() / "coding" / "roadmap.md"
    if not rp.is_file() and not goal and shared.is_file():
        rp = shared
    if not rp.is_file():
        if (goal or "").strip():
            target = base / "roadmap.md" if root else shared
            target.parent.mkdir(parents=True, exist_ok=True)
            rp, _, _ = draft_roadmap(goal, agent, path=target)
        else:
            raise FileNotFoundError(f"No roadmap.md in {base}. Make one: 'make a roadmap for <goal>'.")
    c = CodingCompanion(root=base, roadmap_path=rp, typer=typer, test_runner=test_runner, max_retries=max_retries,
                        agent=agent)
    c.start()
    return c


def _uia_window_text(title: str) -> str:
    """Read visible text from a window on the shared UIA thread (never touches COM from a watcher thread)."""
    import uiautomation as auto
    parts: list[str] = []
    try:
        root = auto.GetRootControl()
        wins = list(root.GetChildren())
    except Exception:
        return ""
    for w in wins:
        try:
            nm = w.Name or ""
            if title.lower() not in nm.lower():
                continue
            try:
                walker = iter(auto.WalkControl(w, maxDepth=8))
            except Exception:
                continue
            while len(parts) <= 250:
                try:
                    c, _ = next(walker)
                except StopIteration:
                    break
                except Exception:
                    break
                try:
                    if c.ControlTypeName in ("TextControl", "EditControl", "DocumentControl"):
                        t = str(c.Name or "").strip()
                        if t and (not parts or parts[-1] != t):
                            parts.append(t)
                except Exception:
                    continue
            if parts:
                break
        except Exception:
            continue
    return "\n".join(parts)


def read_coding_window(title: str = "OpenCode") -> str:
    """Best-effort text of the coding window: UI Automation (shared thread) first, then OCR fallback."""
    text = ""
    try:
        from .uia import uia_call
        text = uia_call(_uia_window_text, title, timeout=12) or ""
    except Exception as e:
        print(f"[coding] UIA read failed: {str(e)[:100]}")
    if len(text.strip()) >= 30:
        return text
    # OCR fallback: screenshot + OCR (whole screen is acceptable when no window is found)
    try:
        from . import vision
        img = vision.grab_screen()
        ocr = vision.ocr_image(img)
        return ocr.get("text") or text
    except Exception as e:
        print(f"[coding] OCR read failed: {str(e)[:100]}")
        return text


def background_watch(get_text=None, on_status=None, state_path: str | Path | None = None,
                     stop_event: threading.Event | None = None, interval: float = 3.0) -> None:
    """Daemon loop: when a companion is active and Screen watching is on, feed it the coding window text."""
    get_text = get_text or read_coding_window
    stop_event = stop_event or threading.Event()
    last_emit = 0.0
    last_text = ""
    while not stop_event.is_set():
        try:
            c = current(state_path=state_path)
            if c and c.active and features.on("coding_companion"):
                if features.on("screen_watch") and c.data.get("status") == "running":
                    text = str(get_text() or "")
                    if text and text != last_text:
                        last_text = text
                        c.feed_screen(text)
                        if on_status is not None:
                            on_status(c.preview_text())
                elif on_status is not None and features.on("live_preview") and time.time() - last_emit > 8:
                    last_emit = time.time()
                    on_status(c.preview_text())
        except Exception as e:
            print(f"[coding] watcher: {type(e).__name__}: {str(e)[:120]}")
        stop_event.wait(interval)


# ---------------- text command adapter ----------------
def run(action: str, arg: str | None = None, extra: str | None = None, agent=None) -> str:
    if not features.on("coding_companion"):
        return "Coding Companion is off. Turn it on in Settings → Features."
    try:
        if action == "status":
            c = current(agent=agent)
            return c.summary() if c else "Coding Companion is not running. Say 'start coding companion'."
        if action == "roadmap":
            goal = (arg or "").strip()
            try:
                from . import project_brain
                proj = project_brain.active_root()
            except Exception:
                proj = None
            if proj and proj.is_dir():
                target = proj / "roadmap.md"
            else:
                target = data_dir() / "coding" / "roadmap.md"
            p, phases, ai_used = draft_roadmap(goal, agent, path=target)
            lines = [f"Roadmap saved: {p} ({len(phases)} phase(s), {'AI-planned' if ai_used else 'default plan'})."]
            for i, ph in enumerate(phases, 1):
                lines.append(f"{i}. {ph['title']}" + (f" — tests: {', '.join(ph['tests'])}" if ph["tests"] else ""))
            lines.append("Start it: 'start coding companion'.")
            return "\n".join(lines)
        if action == "start":
            root, goal = (arg or "").strip(), (extra or "").strip()
            c = start_companion(root or None, goal=goal or None, agent=agent)
            return "Coding Companion started.\n" + c.summary()
        if action == "send":
            c = current(agent=agent)
            return c.send_current() if c else "Coding Companion is not running."
        if action == "done":
            c = current(agent=agent)
            return c.complete_phase(manual=True) if c else "Coding Companion is not running."
        if action == "pause":
            c = current(agent=agent)
            return c.pause("asked") if c else "Coding Companion is not running."
        if action == "resume":
            c = current(agent=agent)
            return c.resume() if c else "Coding Companion is not running."
        if action == "stop":
            c = current(agent=agent)
            return c.stop() if c else "Coding Companion is not running."
        if action == "preview":
            c = current(agent=agent)
            return c.preview_text() if c else "Coding Companion is not running."
    except Exception as e:
        return f"Coding Companion failed: {type(e).__name__}: {str(e)[:160]}"
    return "I don't know that coding command."
