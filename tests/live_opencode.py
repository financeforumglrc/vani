"""Live end-to-end check of the OpenCode Go path with DeepSeek V4.1 Flash 1214 (uses your saved key).

Not collected by pytest. Run:
    .venv\\Scripts\\python.exe tests\\live_opencode.py
It opens two local 127.0.0.1 fixture tabs in Chrome, runs real agent/selection/study/watcher/router checks,
then closes those tabs. Paid token use is small (well under a cent at DeepSeek Go list prices); the process
sets high budget env defaults so test runs are not blocked by the user's daily/hours spending guard.
"""
from __future__ import annotations

import csv
import json
import os
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

os.environ.setdefault("VANI_HOURLY_BUDGET", "50")
os.environ.setdefault("VANI_DAILY_BUDGET", "50")

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from vani import quick, selection, study, watchers  # noqa: E402
from vani.agent import Agent  # noqa: E402
from vani.app import Worker  # noqa: E402
from vani.config import load_config, resolve_models  # noqa: E402
from vani.everyday_chrome import EverydayChrome  # noqa: E402

HTML = """<!doctype html><html><head><meta charset="utf-8"><title>Deep Live Agent Fixture</title></head>
<body style="margin:24px"><main>
<h1>Deep Live Agent Fixture</h1>
<p>This page has a heading, one text box and a status line.</p>
<input id="name" placeholder="Type here" style="width:260px;padding:6px" />
<div id="status">idle</div>
</main><script>
const n=document.getElementById('name');
n.addEventListener('keydown',e=>{if(e.key==='Enter')document.getElementById('status').textContent='Received: '+n.value;});
</script></body></html>"""

STUDY_HTML = """<!doctype html><html><head><meta charset="utf-8"><title>Photosynthesis - Biology Notes</title></head>
<body style="margin:24px"><main>
<h1>Photosynthesis</h1>
<p>Photosynthesis is the process by which green plants, algae and some bacteria convert light energy into chemical energy stored in glucose. It takes place mainly in the chloroplasts, where the green pigment chlorophyll absorbs sunlight.</p>
<p>The process has two stages. The light-dependent reactions happen in the thylakoid membranes: water molecules are split, oxygen is released as a by-product, and ATP and NADPH are produced.</p>
<p>The light-independent reactions, also called the Calvin cycle, happen in the stroma. They use ATP and NADPH and carbon dioxide to make glucose. The overall equation is 6CO2 + 6H2O + light energy -> C6H12O6 + 6O2.</p>
<p>Limiting factors include light intensity, carbon dioxide concentration and temperature. Increasing each factor raises the rate until another factor becomes limiting.</p>
</main></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        data = (STUDY_HTML if self.path.startswith("/study") else HTML).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


def main() -> int:
    cfg = resolve_models(load_config())
    print(f"Provider endpoint: {cfg.base_url}\nModel: {cfg.model}")
    if "opencode.ai" not in (cfg.base_url or ""):
        print("FAIL: .env is not configured for OpenCode (VANI_PROVIDER=opencode).")
        return 2
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    url = f"{base}/form"
    b = EverydayChrome()
    tabs: list[int] = []
    ok = True

    def check(cond: bool, label: str) -> None:
        nonlocal ok
        if not cond:
            ok = False
            print("FAIL:", label)

    try:
        b.open_link()
        if not b.link.wait_for(lambda c: True, 15):
            print("FAIL: Deep Bridge is not connected in Chrome.")
            return 2
        b.begin_task()
        tid = b._call_raw("new_tab", url=url)["tabId"]
        tabs.append(tid)
        time.sleep(1.0)
        b._call("activate", tabId=tid)  # claim this tab for this thread and make it active
        time.sleep(0.3)

        a = Agent(b, cfg.api_key, cfg.model, cfg.base_url, max_steps=10,
                  on_status=lambda s: print("  status:", s), on_say=lambda s: print("  say:", s),
                  confirm=lambda q: (print("  confirm:", q), True)[1], confirm_risky=False,
                  backup=cfg.backup, smart=cfg.smart, step_timeout=45, on_voice=None)

        print("\n[1] read-only tier task")
        ans = a.run("Summarize this page in one short sentence.")
        print("ANSWER:", ans)
        check(any(k in ans.lower() for k in ("fixture", "text box", "heading", "status")), "answer reflects the page")

        print("\n[2] core browser-action tier task")
        a2 = Agent(b, cfg.api_key, cfg.model, cfg.base_url, max_steps=8,
                   on_status=lambda s: print("  status:", s), on_say=lambda s: print("  say:", s),
                   confirm=lambda q: (print("  confirm:", q), True)[1], confirm_risky=False,
                   backup=cfg.backup, smart=cfg.smart, step_timeout=45, on_voice=None)
        ans2 = a2.run("Type Deep Agent into the text box and press Enter.")
        print("ANSWER:", ans2)
        status = quick._eval(b, tid, "document.getElementById('status').textContent")
        print("PAGE STATUS:", repr(status))
        check(status == "Received: Deep Agent", "page received typed text + Enter")
        check(bool(ans2.strip()), "non-empty final answer after typing")

        print("\n[3] read-only verification of the status line")
        a3 = Agent(b, cfg.api_key, cfg.model, cfg.base_url, max_steps=5,
                   on_status=lambda s: print("  status:", s), on_say=lambda s: print("  say:", s),
                   confirm=lambda q: True, confirm_risky=False,
                   backup=cfg.backup, smart=cfg.smart, step_timeout=45, on_voice=None)
        ans3 = a3.run("Read this page. Tell me exactly what the status line says.")
        print("ANSWER:", ans3)
        check("received" in ans3.lower() and "deep agent" in ans3.lower(), "answer reports the real status line")

        print("\n[4] smart text actions (explicit text; OS clipboard is not touched)")
        fixed = selection.run("fix", a3, text="helo wrld, this are a test.")
        print("FIX:", fixed)
        check(fixed.startswith("Fixed the spelling and grammar") and "hello" in fixed.lower() and "test" in fixed.lower(),
              "fix action corrected text")
        hindi = selection.run("translate_hindi", a3, text="Good morning, how are you?")
        print("HINDI:", hindi)
        check(any("\u0900" <= ch <= "\u097f" for ch in hindi), "translate_hindi returned Devanagari")
        reply = selection.run("reply", a3, text="Can you send me the project report by Friday?")
        print("REPLY:", reply[:300].replace("\n", " | "))
        check(reply.startswith("Drafted a reply:") and len(reply) > 40 and "Not pasted over your text" in reply,
              "reply drafted without pasting over the source")

        print("\n[5] study mode notes from the current fixture page")
        study.NOTES_DIR = Path(tempfile.mkdtemp()) / "notes"
        notes = study.run("notes", None, a3)
        print("NOTES:", notes[:300].replace("\n", " | "))
        note_files = list(study.NOTES_DIR.glob("*-notes-*.md"))
        check(notes.startswith("Study notes ready.") and len(note_files) == 1, "fixture notes generated and saved")
        if note_files:
            body = note_files[0].read_text(encoding="utf-8")
            check("Deep Live Agent Fixture" in body, "fixture notes title/content")

        print("\n[6] full study suite on a real lecture-like page (/study)")
        b.begin_task()
        study_tid = b._call_raw("new_tab", url=base + "/study")["tabId"]
        tabs.append(study_tid)
        time.sleep(1.0)
        b._call("activate", tabId=study_tid)
        time.sleep(0.3)
        src = study.extract_source(b)
        print("SOURCE:", src["title"], "|", len(src["text"]), "chars | transcript:", src["transcript"])
        check(src["title"].startswith("Photosynthesis") and "/study" in src["url"] and "chlorophyll" in src["text"].lower(),
              "extract_source read the claimed /study tab")
        notes2 = study.run("notes", None, a3)
        print("NOTES2:", notes2[:260].replace("\n", " | "))
        nfiles = sorted(study.NOTES_DIR.glob("*-notes-*.md"), key=lambda p: p.stat().st_mtime)
        check(notes2.startswith("Study notes ready.") and len(nfiles) == 2, "lecture notes saved")
        if nfiles:
            nb = nfiles[-1].read_text(encoding="utf-8")
            check("photosynthesis" in nb.lower() and ("chlorophyll" in nb.lower() or "calvin" in nb.lower() or "glucose" in nb.lower()),
                  "lecture notes contain real page facts")
        quiz = study.run("quiz", None, a3)
        print("QUIZ:", quiz[:300].replace("\n", " | "))
        qfiles = list(study.NOTES_DIR.glob("*-quiz-*.md"))
        check(quiz.startswith("Quiz ready (") and len(qfiles) == 1, "quiz generated and saved")
        if qfiles:
            qb = qfiles[0].read_text(encoding="utf-8")
            check("## Answer key" in qb and "Photosynthesis" in qb, "quiz has questions and answer key")
        flash = study.run("flashcards", None, a3)
        print("FLASHCARDS:", flash[:260].replace("\n", " | "))
        cfiles = list(study.NOTES_DIR.glob("*-flashcards-*.csv"))
        check(flash.startswith("Made ") and len(cfiles) == 1, "flashcards generated and saved")
        if cfiles:
            with cfiles[0].open(encoding="utf-8-sig", newline="") as f:
                rows = list(csv.reader(f))
            print("CSV ROWS:", len(rows) - 1)
            check(rows[0] == ["Front", "Back"] and len(rows) >= 5 and all(len(r) == 2 and r[0] and r[1] for r in rows[1:]),
                  "flashcards CSV is Anki-friendly")
        expl = study.run("explain", None, a3)
        print("EXPLAIN:", expl[:260].replace("\n", " | "))
        check(expl.startswith("Simple explanation:") and list(study.NOTES_DIR.glob("*-explain-*.md")),
              "simple explanation generated and saved")
        found = study.run("find", "Calvin cycle", a3)  # local search, zero model tokens
        print("FIND:", found[:260].replace("\n", " | "))
        check("Closest parts on this page" in found and "Calvin cycle" in found, "local find on page text")

        print("\n[7] AI-written page watcher on the real /study tab")
        wm = watchers.WatchManager(store=Path(tempfile.mkdtemp()) / "watchers.json")
        watchers.MANAGER = wm
        plan = quick.parse("watch this page and tell me when the page contains Quiz Completed")
        out = quick.run(plan, a3)
        print("WATCH:", out.replace("\n", " | ")[:300])
        items = wm.items()["watchers"]
        check("Watcher #" in out and len(items) == 1, "AI watcher created")
        if items:
            w = items[0]
            print("WATCH EXPR:", w["expr"])

            def eval_w(item):
                r = b._call_raw("cdp", tabId=item["tab_id"], method="Runtime.evaluate",
                                params={"expression": item["expr"], "returnByValue": True})
                if "exceptionDetails" in r:
                    raise RuntimeError("page script error")
                return r.get("result", {}).get("value")

            before = eval_w(w)
            quick._eval(b, study_tid, "document.body.innerText += ' Quiz Completed'; true")
            after = eval_w(w)
            notes = []
            wm.configure(evaluator=eval_w, notifier=notes.append)
            wm.tick_once()
            print("WATCH EVAL before/after:", bool(before), bool(after), "notes:", notes)
            check(not before and bool(after), "AI watcher expression is false before and true after the page change")
            check(any("triggered" in n for n in notes) and wm.items()["watchers"] == [], "watcher fired once and removed")

        print("\n[8] reasoning router check (short structured output)")
        wk = Worker.__new__(Worker)
        wk.cfg = cfg
        wk._router = None
        wk._llm_session = "deep-live-router-check"
        kind, target = wk._route("scroll down", {1: "read a long article"})
        print("route('scroll down') ->", kind, target)
        kind2, target2 = wk._route("open youtube", {1: "read a long article"})
        print("route('open youtube') ->", kind2, target2)
        check((kind, target) == ("add", 1) and (kind2, target2) == ("new", None), "router outputs parsed")

        print("\nLIVE OPENCODE RESULT:", "PASS" if ok else "FAIL")
        return 0 if ok else 1
    except Exception as e:
        import traceback
        traceback.print_exc()
        print("\nLIVE OPENCODE RESULT: FAIL", e)
        return 1
    finally:
        for t in tabs:
            try:
                b._call_raw("close", tabIds=[t])
            except Exception as exc:
                print(f"cleanup: could not close fixture tab {t}: {exc}")
        try:
            b.end_task()
        except Exception:
            pass
        server.shutdown()


if __name__ == "__main__":
    sys.exit(main())
