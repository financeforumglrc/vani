"""Live integration check against the real installed Deep Bridge extension in Chrome.

Not collected by pytest (needs Chrome running with the extension connected). Run:
    .venv\\Scripts\\python.exe tests\\live_chrome.py

It only opens local 127.0.0.1 test pages in new tabs and closes those same tabs afterwards.
"""
from __future__ import annotations

import re
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from vani import gamepad, quick, watchers, workflows  # noqa: E402
from vani.everyday_chrome import EverydayChrome  # noqa: E402


def page(title, body, script=""):
    return (f"<!doctype html><html><head><meta charset='utf-8'><title>{title}</title></head>"
            f"<body style='margin:24px'><main>{body}</main><script>{script}</script></body></html>")


PAGES = {
    "/form": page("Deep Live Fixture", """
<h1>Deep Live Fixture</h1><p id="note">Initial page text</p>
<input id="name" placeholder="Type here" style="width:260px;padding:6px" />
<button id="go" style="padding:6px 12px" onclick="document.getElementById('status').textContent='clicked'">Click me</button>
<div id="status">idle</div>""", """
const n=document.getElementById('name');n.addEventListener('keydown',e=>{if(e.key==='Enter')document.getElementById('status').textContent='enter:'+n.value;});"""),
    "/transfer-src": page("Transfer source", """
<p id="sel">Selected from Deep</p><p>Page body text for whole page copy.</p>"""),
    "/transfer-dst": page("Transfer destination", """
<textarea id="out" autofocus style="width:420px;height:160px"></textarea>""", """
const o=document.getElementById('out');o.focus();o.setSelectionRange(0,0);"""),
    "/tic": page("Tic Tac Toe", '<div data-game="tic tac toe" id="board"></div>', """
const board=document.getElementById('board');const s=Array(9).fill('');
for(let i=0;i<9;i++){const b=document.createElement('button');b.className='square';b.textContent=' ';b.style.cssText='width:44px;height:44px;margin:2px';
 b.onclick=()=>{if(s[i]||s.filter(x=>x==='X').length!==s.filter(x=>x==='O').length)return;s[i]='X';b.textContent='X';
  if(!s.includes(''))return;const k=s.findIndex(x=>!x);s[k]='O';board.children[k].textContent='O';};
 board.appendChild(b);}"""),
    "/g2048": page("2048", '<div data-game="2048" id="g2048"></div>', """
let b=[[2,2,0,0],[0,0,0,0],[0,0,2,0],[0,0,0,0]];const root=document.getElementById('g2048');
for(let i=0;i<16;i++){const c=document.createElement('div');c.className='cell';c.setAttribute('data-cell','');c.style.cssText='display:inline-block;width:42px;height:42px;line-height:42px;text-align:center;border:1px solid #ccc';root.appendChild(c);}
function render(){for(let r=0;r<4;r++)for(let c=0;c<4;c++){const el=root.children[r*4+c];const v=b[r][c];el.dataset.value=v?v:'';el.textContent=v?v:'';}}
function slide(row){const a=row.filter(v=>v),out=[];for(let i=0;i<a.length;i++){if(i+1<a.length&&a[i]===a[i+1]){out.push(a[i]*2);i++;}else out.push(a[i]);}while(out.length<4)out.push(0);return out;}
function move(d){const old=JSON.stringify(b);let nb;if(d===2){nb=b.map(slide);}else if(d===3){nb=b.map(r=>slide(r.slice().reverse()).reverse());}
 else{const t=[0,1,2,3].map(c=>b.map(r=>r[c]));const nt=(d===0)?t.map(slide):t.map(r=>slide(r.slice().reverse()).reverse());nb=[0,1,2,3].map(r=>[0,1,2,3].map(c=>nt[c][r]));}
 b=nb;if(JSON.stringify(b)!==old){outer:for(let r=0;r<4;r++)for(let c=0;c<4;c++)if(!b[r][c]){b[r][c]=2;break outer;}render();}}
document.addEventListener('keydown',e=>{const m={ArrowUp:0,ArrowDown:1,ArrowLeft:2,ArrowRight:3};if(m[e.key]!==undefined){e.preventDefault();move(m[e.key]);}});render();"""),
    "/keys": page("Key Catcher", '<h1>Key catcher</h1><div data-game="manual" id="game" style="width:220px;height:90px;border:1px solid #999">Keys go here</div>', """
window.moves=[];document.addEventListener('keydown',e=>{window.moves.push(e.code);});"""),
}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = PAGES.get(self.path.split("?")[0])
        if body is None:
            self.send_response(404); self.end_headers(); return
        data = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


def main() -> int:
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    b = EverydayChrome()
    ids: list[int] = []
    passed: list[str] = []

    def check(name, cond, detail=""):
        if not cond:
            raise AssertionError(f"{name}: {detail}")
        passed.append(name)
        print(f"PASS  {name}" + (f"  ({detail})" if detail else ""))

    def open_tab(path):
        info = b._call_raw("new_tab", url=base + path)
        tid = info["tabId"]
        ids.append(tid)
        time.sleep(0.9)
        return tid

    def activate(tid):
        b._call_raw("activate", tabId=tid)
        time.sleep(0.35)

    def org_agent():
        return SimpleNamespace(browser=b, stop_event=threading.Event(), confirm=lambda q: True)

    def num_of(tid):
        info = b._call_raw("tabs")
        tab = next(t for t in info["tabs"] if t["id"] == tid)
        return tab["index"] + 1

    def run_quick(text, agent=None):
        plan = quick.parse(text)
        assert plan is not None, text
        return quick.run(plan, agent or org_agent())

    def run_game(text, tab):
        """Activate our fixture game tab right before starting; retry if the user switched Chrome windows at that instant."""
        out = ""
        for _ in range(4):
            activate(tab)
            out = run_quick(text)
            if "idle Chrome tab" not in out:
                return out
            time.sleep(0.25)
        return out

    try:
        b.open_link()
        conn = b.link.wait_for(lambda c: True, 15)
        if not conn:
            print("FAIL: Deep Bridge is not connected. Open Chrome with the extension installed.")
            return 2
        print(f"Connected to Deep Bridge in Chrome (profile key: {conn.key[:30]})")
        b.begin_task()

        # 1. navigation, state, read, type, click through the extension
        form1 = open_tab("/form")
        activate(form1)
        state = b.state()
        check("state lists page", "Deep Live Fixture" in state and "/form" in state, f"{len(state)} chars")
        check("read_page returns content", "Initial page text" in b.read_page())
        m_in = re.search(r'\[(\d+)\] \w+ "Type here"', state)
        m_btn = re.search(r'\[(\d+)\] button "Click me"', state)
        check("snapshot finds textbox and button", bool(m_in and m_btn), state.splitlines()[-4:])
        check("type_text writes real text", b.type_text(int(m_in.group(1)), "Deep live test", press_enter=False) == "Typed.")
        check("typed value verified", b._eval("document.getElementById('name').value") == "Deep live test")
        check("click works", b.click(int(m_btn.group(1))) == "Clicked.")
        check("clicked button ran page script", b._eval("document.getElementById('status').textContent") == "clicked")
        activate(form1)
        state = b.state()
        m_in = re.search(r'\[(\d+)\] \w+ "Type here"', state)
        check("type + Enter works", b.type_text(int(m_in.group(1)), "Entered", press_enter=True) == "Typed. Pressed Enter.")
        check("Enter handler saw text", b._eval("document.getElementById('status').textContent") == "enter:Entered")

        # 1b. recorded workflow: learn -> perform -> save -> replay with a slot value; typed text is never stored
        workflows._ACTIVE, workflows._REPLAYING = None, False
        workflows.STORE = Path(tempfile.mkdtemp()) / "workflows.json"
        wf_agent = org_agent()
        out = run_quick("learn this as live form check", wf_agent)
        check("workflow learning starts", out.startswith("Learning 'live form check'"), out)
        b.navigate(base + "/form")
        time.sleep(0.4)
        st = b.state()
        wm_in = re.search(r'\[(\d+)\] \w+ "Type here"', st)
        wm_btn = re.search(r'\[(\d+)\] button "Click me"', st)
        b.type_text(int(wm_in.group(1)), "Workflow Secret 42", press_enter=False)
        b.click(int(wm_btn.group(1)))
        out = run_quick("save learning", wf_agent)
        check("workflow saved", "Saved workflow 'live form check' with 3 step(s)" in out, out)
        wf = workflows.get("live form check")
        check("workflow steps captured", [s["op"] for s in wf["steps"]] == ["navigate", "type_text", "click"],
              [s["op"] for s in wf["steps"]])
        raw = workflows.STORE.read_text(encoding="utf-8")
        check("typed text not saved in workflow", "Workflow Secret 42" not in raw and "{{input1}}" in raw)
        b.navigate(base + "/form")
        time.sleep(0.4)
        check("form reset before replay", quick._eval(b, form1, "document.getElementById('status').textContent") == "idle")
        out = run_quick("run workflow live form check with Replay Value", wf_agent)
        val = quick._eval(b, form1, "document.getElementById('name').value")
        status = quick._eval(b, form1, "document.getElementById('status').textContent")
        check("workflow replayed with slot value",
              out == "Ran workflow 'live form check': 3 step(s) done." and val == "Replay Value" and status == "clicked",
              f"{out} | {val} | {status}")

        # 1c. page watcher: real local JavaScript check fires when the page text changes
        wm = watchers.WatchManager(store=Path(tempfile.mkdtemp()) / "watchers.json")
        notifications = []
        def _w_eval(item):
            r = b._call_raw("cdp", tabId=item["tab_id"], method="Runtime.evaluate",
                            params={"expression": item["expr"], "returnByValue": True})
            return r.get("result", {}).get("value")
        wm.configure(evaluator=_w_eval, notifier=notifications.append, runner=lambda c: None)
        watchers.MANAGER = wm
        quick._eval(b, form1, "document.getElementById('note').textContent='Waiting for result'; true")
        out = run_quick("watch this page for text Ready set go", wf_agent)
        check("text watcher added", "Watcher #1 is on" in out and "no AI tokens" in out, out)
        wm.tick_once()
        before = list(notifications)
        quick._eval(b, form1, "document.getElementById('note').textContent='Ready set go - result out'; true")
        wm.tick_once(datetime.now() + timedelta(seconds=31))
        check("page watcher fires on real page change", not before and any("triggered" in n for n in notifications), notifications)
        check("watcher removed after firing", wm.items()["watchers"] == [])
        b.begin_task()
        activate(form1)

        # 2. copy/paste between tabs
        src = open_tab("/transfer-src")
        dst = open_tab("/transfer-dst")
        # select text in the source tab via its own CDP session
        selected = quick._eval(b, src, "(()=>{const p=document.getElementById('sel');const r=document.createRange();r.selectNodeContents(p);const s=getSelection();s.removeAllRanges();s.addRange(r);return s.toString();})()")
        check("source text selected", selected == "Selected from Deep", selected)
        focused = quick._eval(b, dst, "(()=>{const o=document.getElementById('out');o.value='';o.focus();o.setSelectionRange(0,0);return document.activeElement.id;})()")
        check("destination textarea focused", focused == "out", focused)
        a = org_agent()
        asks = []
        a.confirm = lambda q: (asks.append(q), True)[1]
        out = quick.run(quick.parse(f"copy selected text from tab {num_of(src)} and paste it into tab {num_of(dst)}"), a)
        check("selected text pasted", out == f"Pasted 18 characters into tab {num_of(dst)}. I didn't press Send.", out)
        check("destination value verified", quick._eval(b, dst, "document.getElementById('out').value") == "Selected from Deep")
        check("paste asked permission", len(asks) == 1 and "autosave" in asks[0].lower())
        quick._eval(b, dst, "(()=>{const o=document.getElementById('out');o.value='';o.focus();o.setSelectionRange(0,0);return true;})()")
        out = quick.run(quick.parse(f"copy page from tab {num_of(src)} to tab {num_of(dst)}"), a)
        val = quick._eval(b, dst, "document.getElementById('out').value")
        check("whole page text pasted", out.startswith(f"Pasted {len(val)} characters into tab {num_of(dst)}") and "Page body text for whole page copy." in val, out)
        quick._eval(b, dst, "(()=>{const o=document.getElementById('out');o.value='keep';o.focus();o.setSelectionRange(0,0);return true;})()")
        a.confirm = lambda q: False
        out = quick.run(quick.parse(f"copy page from tab {num_of(src)} to tab {num_of(dst)}"), a)
        check("declined paste leaves target untouched", out == "Cancelled. Nothing was pasted." and quick._eval(b, dst, "document.getElementById('out').value") == "keep")

        # 3. tic-tac-toe
        tic = open_tab("/tic")
        out = run_game("play this game", tic)
        check("tic-tac-toe move", bool(re.fullmatch(r"Played X in square [1-9]\.", out)), out)
        marks = quick._eval(b, tic, "[...document.querySelectorAll('#board button')].map(b=>b.textContent.trim()||'.').join('')")
        check("tic-tac-toe board updated", marks.count("X") == 1 and marks.count("O") == 1, marks)

        # 4. 2048 (plays a turn on its own)
        g = open_tab("/g2048")
        before = quick._eval(b, g, gamepad.PROBE)
        check("2048 board detected", bool(before and before.get("kind") == "2048"), before)
        out = run_game("play 2048", g)
        m = re.search(r"Sent (\d+) game moves", out)
        after = quick._eval(b, g, gamepad.PROBE)
        check("2048 played multiple moves", bool(m and int(m.group(1)) >= 3), out)
        check("2048 board changed", bool(after and after.get("board") != before.get("board")))

        # 5. explicit multi-key game controls
        keys = open_tab("/keys")
        out = run_game("game keys left up right space w enter", keys)
        moves = quick._eval(b, keys, "window.moves.join(',')")
        check("explicit game keys", out == "Sent 6 game moves." and moves == "ArrowLeft,ArrowUp,ArrowRight,Space,KeyW,Enter", f"{out} | {moves}")

        # 6. local tab controls (fresh task state, like a new Worker task)
        b.begin_task()
        activate(form1)
        quick._eval(b, form1, "document.title='changed-title'; true")
        out = run_quick("reload this page")
        time.sleep(0.6)
        title = b._call_raw("tab_info", tabId=form1).get("title")
        check("reload restores the page", out == "Reloaded this page." and title == "Deep Live Fixture", f"{out} | {title}")
        out = run_quick(f"switch to tab {num_of(tic)}")
        active = b._call_raw("tabs")["active"]
        check("switch to tab N", out == f"Switched to tab {num_of(tic)}." and active == tic, f"{out} | active={active}")

        # 7. next / previous stay inside our fixture tabs when they are adjacent at the end
        info = b._call_raw("tabs")
        fixture_indices = sorted(next(t["index"] for t in info["tabs"] if t["id"] == tid) for tid in ids)
        adjacent = all(b2 - a2 == 1 for a2, b2 in zip(fixture_indices, fixture_indices[1:]))
        if adjacent and len(fixture_indices) >= 2:
            second_last = next(tid for tid in ids if next(t["index"] for t in info["tabs"] if t["id"] == tid) == fixture_indices[-2])
            last = next(tid for tid in ids if next(t["index"] for t in info["tabs"] if t["id"] == tid) == fixture_indices[-1])
            run_quick(f"switch to tab {fixture_indices[-2] + 1}")
            out = run_quick("next tab")
            now = b._call_raw("tabs")["active"]
            check("next tab", now == last and out == f"Switched to tab {fixture_indices[-1] + 1}.", f"{out} | {now}")
            out = run_quick("previous tab")
            now = b._call_raw("tabs")["active"]
            check("previous tab", now == second_last and out == f"Switched to tab {fixture_indices[-2] + 1}.", f"{out} | {now}")
        else:
            print("SKIP  next/previous tab (fixture tabs not adjacent)")

        # 8. new tab and close this tab
        before_ids = {t["id"] for t in b._call_raw("tabs")["tabs"]}
        out = run_quick("new tab")
        time.sleep(0.5)
        after_tabs = b._call_raw("tabs")
        new_ids = [t["id"] for t in after_tabs["tabs"] if t["id"] not in before_ids]
        new_tab = new_ids[0]
        ids.append(new_tab)
        check("new tab opens", out == "Opened a new tab." and len(new_ids) == 1, out)
        new_num = num_of(new_tab)
        out = run_quick("close this tab")
        time.sleep(0.4)
        remaining = {t["id"] for t in b._call_raw("tabs")["tabs"]}
        ids.remove(new_tab)
        check("close this tab closes only that tab", out == f"Closed tab {new_num}." and new_tab not in remaining and before_ids <= remaining, out)

        # 9. go back on our own tab
        info = b._call_raw("tabs")
        target = keys
        run_quick(f"switch to tab {num_of(target)}")
        b._call("navigate", url=base + "/form")
        time.sleep(1.0)
        here = b._call_raw("tab_info").get("url", "")
        out = run_quick("go back")
        time.sleep(0.8)
        back = b._call_raw("tab_info").get("url", "")
        check("go back returns to previous page", "/form" in here and out == "Went back." and back.endswith("/keys"), f"{here} -> {back}")

        print(f"\nALL {len(passed)} LIVE CHROME CHECKS PASSED")
        return 0
    except Exception as e:
        import traceback
        traceback.print_exc()
        print(f"\nLIVE CHECK FAILED after {len(passed)} passes: {e}")
        return 1
    finally:
        for tid in list(ids):
            try:
                b._call_raw("close", tabIds=[tid])
            except Exception as exc:
                print(f"cleanup: could not close tab {tid}: {exc}")
        try:
            b.end_task()
        except Exception:
            pass
        server.shutdown()


if __name__ == "__main__":
    sys.exit(main())
