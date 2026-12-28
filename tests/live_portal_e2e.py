"""Real-browser E2E check of the Deep portal (0.18.0) against a running Deep on http://127.0.0.1:47840/.

Run:  .venv\\Scripts\\python.exe tests\\live_portal_e2e.py
Uses the installed Chrome via Playwright (headless). Cleans up everything it creates (reminder, routine, job,
privacy setting, GitHub token). No AI calls are made; the only task run is the local "what time is it" if a
routine is added (not triggered unless its time is now)."""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:47840"
PASS, FAIL = [], []


def check(name: str, cond: bool, extra: str = "") -> None:
    (PASS if cond else FAIL).append(name)
    print(("PASS  " if cond else "FAIL  ") + name + (f"  [{extra}]" if extra and not cond else ""))


def main() -> int:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from vani.browser import find_chrome
    errors: list[str] = []
    downloads: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=str(find_chrome()), headless=True)
        ctx = browser.new_context(accept_downloads=True, viewport={"width": 1366, "height": 900})
        page = ctx.new_page()
        page.on("dialog", lambda d: d.accept())
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
        page.goto(f"{BASE}/?e2e={int(time.time())}", wait_until="networkidle")
        page.wait_for_function("() => document.getElementById('sub').textContent.includes('Deep v0.54')", timeout=15000)
        check("portal loaded as Deep v0.54.0", True)
        initial_remote = page.evaluate("() => !!DATA.remote_only")
        check("Command center has a PC long-task draft button", page.locator("#cmdPlan").count() == 1)

        # PWA: manifest + service worker + icons from inside the page
        pwa = page.evaluate("""async () => {
          const man = await (await fetch('/manifest.webmanifest')).json();
          const sw = await (await fetch('/sw.js')).text();
          let swActive = false;
          try { swActive = await Promise.race([navigator.serviceWorker.ready.then(r => !!r.active),
                                               new Promise(res => setTimeout(() => res(false), 5000))]); } catch (e) {}
          return {name: man.short_name, display: man.display, icons: man.icons.length, swOk: sw.includes('deep-portal-v35'),
                  swActive, manifestLink: !!document.querySelector('link[rel="manifest"]'),
                  theme: document.querySelector('meta[name="theme-color"]')?.content || ''};
        }""")
        check("PWA manifest linked + standalone + icons", pwa["manifestLink"] and pwa["name"] == "Deep" and pwa["display"] == "standalone" and pwa["icons"] == 2)
        check("service worker registered and active", pwa["swOk"] and pwa["swActive"], str(pwa))
        check("mobile theme-color meta present", pwa["theme"] == "#0f1729")

        # Overview: 18 tabs, charts, range select, pie filter, CSV export
        tabs = page.locator("#tabs button").all_inner_texts()
        check("18 portal tabs rendered", len(tabs) == 18 and "Today & routines" in tabs and "Privacy" in tabs and "Providers & quota" in tabs and "Workflows" in tabs and "Phone & sync" in tabs and "A–Z index" in tabs and "Settings" in tabs and "Features A–Z" in tabs and "Camera, games & wellness" in tabs, str(tabs))
        check("overview charts rendered", page.locator("#tab-overview svg").count() >= 3)
        page.wait_for_function("() => (document.getElementById('benchBox')?.innerText||'').length > 10 && (document.getElementById('metricsBox')?.innerText||'').toUpperCase().includes('BOOT TO READY')", timeout=15000)
        bench_txt = page.inner_text("#benchBox")
        metrics_txt = page.inner_text("#metricsBox")
        check("overview shows DeepBench + local metrics cards (0.20.0)", ("latest run" in bench_txt.lower() or "no deepbench report" in bench_txt.lower()) and "deepbench" in page.inner_text("#tab-overview").lower() and "time to first action" in metrics_txt.lower() and "events" in metrics_txt.lower(), (bench_txt[:80] + " | " + metrics_txt[:80]))
        hist = page.evaluate("() => ({box: !!document.getElementById('histBox'), txt: (document.getElementById('histBox')||{}).innerText || '', h: DATA.computer_history || {}})")
        check("Overview shows Computer History card (local timeline; collector + MCP tool) with snapshot data",
              hist["box"] and isinstance(hist["h"], dict) and "total" in hist["h"] and "apps" in hist["h"] and "items" in hist["h"]
              and "Local SQLite only" in hist["txt"] and "deep_computer_history" in hist["txt"] and "collector" in hist["txt"], str(hist)[:400])
        sysinfo = page.evaluate("() => ({displays: DATA.displays || [], mcp: DATA.mcp_client || {}})")
        check("Snapshot exposes multi-monitor displays + MCP client config (enabled + server names only)",
              isinstance(sysinfo["displays"], list) and len(sysinfo["displays"]) >= 1
              and all(k in sysinfo["displays"][0] for k in ("index", "width", "height", "primary"))
              and isinstance(sysinfo["mcp"], dict) and "enabled" in sysinfo["mcp"] and isinstance(sysinfo["mcp"].get("servers"), list),
              str(sysinfo)[:300])
        conninfo = page.evaluate("() => ({box: !!document.getElementById('connBox'), txt: (document.getElementById('connBox')||{}).innerText || '', cs: DATA.connectors || [], tn: !!document.getElementById('tnToken') && !!document.getElementById('tnHost') && !!document.getElementById('tnSave') && !!document.getElementById('tnClear')})")
        check("Overview shows MCP client & Connectors card + named-tunnel config inputs (no secrets in snapshot)",
              conninfo["box"] and isinstance(conninfo["cs"], list) and len(conninfo["cs"]) == 4
              and {"slack", "notion", "github", "telegram"} <= {c.get("id") for c in conninfo["cs"]}
              and all("configured" in c and "token" not in str(c).lower() for c in conninfo["cs"])
              and "MCP client" in conninfo["txt"] and "Connectors:" in conninfo["txt"] and "deep_connector_list" in conninfo["txt"]
              and conninfo["tn"], str(conninfo)[:400])
        res_info = page.evaluate("() => ({d: DATA.task_resume || {}, txt: (document.getElementById('resumeBox')||{}).innerText || '', pill: (document.getElementById('resumePill')||{}).innerText || ''})")
        check("Overview shows Crash-proof task resume card (0.38.0) with journal status",
              res_info["d"].get("enabled") is True and "counts" in res_info["d"]
              and "Auto-resume" in res_info["txt"]
              and ("Sab clean" in res_info["txt"] or "Interrupted task" in res_info["txt"] or "Recent checkpoints" in res_info["txt"])
              and (str(res_info["pill"]).lower() in ("clean", "off") or "interrupted" in str(res_info["pill"]).lower()), str(res_info)[:300])
        tr_api = page.evaluate("""async () => { const r = await fetch('/api/portal/task-resume', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({action:'status'})}); let j={}; try{j=await r.json()}catch(e){}; return {status:r.status, j}; }""")
        check("task-resume API responds with journal summary (0.38.0)", tr_api["status"] == 200 and tr_api["j"].get("ok") is True and "task_resume" in tr_api["j"], str(tr_api)[:200])
        page.select_option("#rangeDays", "30")
        page.wait_for_function("() => (window.DATA || {}).range_days === 30 || (DATA && DATA.range_days === 30)", timeout=15000)
        check("range selector switches analytics to 30 days", page.evaluate("() => DATA.range_days === 30 && DATA.analytics.days.length === 30"))
        page.locator("#chartStatus .legend button[data-pie-kind='status']").first.click()
        page.wait_for_function("() => document.querySelector('.tab.active')?.id === 'tab-prompts'", timeout=10000)
        check("pie legend click filters Prompts tab", page.evaluate("() => document.getElementById('taskQ').value.length > 0 || document.getElementById('taskStatus').value.length > 0 || document.getElementById('taskType').value.length > 0"))
        page.click("#tabs button[data-tab='overview']")
        page.select_option("#rangeDays", "14")
        page.wait_for_function("() => DATA.range_days === 14", timeout=15000)
        with page.expect_download(timeout=15000) as dl:
            page.click("#tabs button[data-tab='prompts']")
            page.click("#taskCsv")
        path = dl.value.path()
        csv_text = Path(path).read_text(encoding="utf-8-sig", errors="replace")
        check("tasks CSV export downloads with header", dl.value.suggested_filename == "deep-tasks.csv" and csv_text.startswith("ts,command,task_type"), csv_text[:80])
        page.click("#tabs button[data-tab='audit']")
        with page.expect_download(timeout=15000) as dl2:
            page.click("#auditCsv")
        check("audit CSV export downloads", dl2.value.suggested_filename == "deep-audit-log.csv")

        # Today & routines: briefing, reminder, routine, job add/update/delete
        page.click("#tabs button[data-tab='today']")
        brief = page.inner_text("#briefText")
        check("morning briefing rendered locally", "Here is your briefing" in brief and "Deepanshu Sharma" in brief)
        check("mode pill + wellness box render", "Mode:" in page.inner_text("#modePill") and len(page.inner_text("#wellnessBox")) > 0)
        page.fill("#remText", "E2E test reminder")
        page.fill("#remMin", "45")
        page.click("#remAdd")
        page.wait_for_function("() => document.getElementById('remMsg').innerText.includes('Reminder saved')", timeout=15000)
        page.wait_for_function("() => (DATA.reminders || []).some(r => r.text === 'E2E test reminder')", timeout=15000)
        check("reminder added from Today tab", True)
        page.locator("#remRows tr", has_text="E2E test reminder").locator("button").click()
        page.wait_for_function("() => !(DATA.reminders || []).some(r => r.text === 'E2E test reminder')", timeout=15000)
        check("reminder removed from Today tab", True)

        page.fill("#rtName", "E2E routine")
        page.fill("#rtTime", "06:45")
        page.select_option("#rtDays", "weekends")
        page.fill("#rtCmd", "what time is it")
        page.click("#rtAdd")
        page.wait_for_function("() => document.getElementById('rtMsg').innerText.includes('Routine saved')", timeout=15000)
        page.wait_for_function("() => (DATA.routines || []).some(r => r.name === 'E2E routine')", timeout=15000)
        rt = page.evaluate("() => (DATA.routines || []).find(r => r.name === 'E2E routine')")
        check("routine added with days + time", bool(rt) and rt.get("time") == "06:45" and rt.get("days") == [5, 6], str(rt))
        page.locator("#rtRows tr", has_text="E2E routine").locator("button").click()
        page.wait_for_function("() => !(DATA.routines || []).some(r => r.name === 'E2E routine')", timeout=15000)
        check("routine removed from Today tab", True)

        # 0.52.0: remove leftover E2E schedules from earlier aborted runs (stateful portal), so counts start clean
        page.evaluate("""async () => { for (const s of (DATA.research_schedules || [])) {
            if (String(s.topic || '').startsWith('E2E ')) {
              try { await jfetch('/api/portal/research-schedule', {method: 'POST', headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({action: 'remove', id: s.id})}); } catch (e) {}
            } }
          for (const m of ((DATA.missions || {}).items || [])) {
            if (String(m.name || '').startsWith('E2E ')) {
              try { await jfetch('/api/portal/mission', {method: 'POST', headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({action: 'delete', id: m.id})}); } catch (e) {}
            } }
          try { const df = (DATA.deskflow || {}); if (df.active && df.active.id) {
            await jfetch('/api/portal/deskflow', {method: 'POST', headers: {'Content-Type': 'application/json'},
              body: JSON.stringify({action: 'cancel', id: df.active.id})});
          } } catch (e) {}
        }""")
        page.wait_for_timeout(900)
        # 0.52.0 Auto Research schedules: add from Today tab, pause/resume, delete
        page.fill("#rsTopic", "E2E research topic")
        page.fill("#rsTime", "06:50")
        page.select_option("#rsDays", "weekdays")
        page.select_option("#rsFormats", "docx,pdf,xlsx")
        page.click("#rsAdd")
        page.wait_for_function("() => (DATA.research_schedules || []).some(s => s.topic === 'E2E research topic')", timeout=15000)
        rsc = page.evaluate("() => (DATA.research_schedules || []).find(s => s.topic === 'E2E research topic')")
        check("Auto Research schedule added from Today tab (weekdays + time + formats + next run)",
              bool(rsc) and rsc.get("time") == "06:50" and rsc.get("days") == [0, 1, 2, 3, 4]
              and rsc.get("formats") == ["docx", "pdf", "xlsx"] and rsc.get("formats_label") == "Word + PDF + Excel"
              and bool(rsc.get("next_run_label")), str(rsc)[:300])
        page.locator("#rsRows tr", has_text="E2E research topic").locator("button", has_text="Pause").click()
        page.wait_for_function("() => (DATA.research_schedules || []).some(s => s.topic === 'E2E research topic' && s.enabled === false)", timeout=15000)
        page.locator("#rsRows tr", has_text="E2E research topic").locator("button", has_text="Resume").click()
        page.wait_for_function("() => (DATA.research_schedules || []).some(s => s.topic === 'E2E research topic' && s.enabled === true)", timeout=15000)
        check("Auto Research schedule pause/resume works from Today tab", True)
        # 0.52.0: monthly + Hinglish + brief template + delta toggle from the new Today tab inputs
        page.fill("#rsTopic", "E2E monthly hinglish")
        page.fill("#rsTime", "09:15")
        page.select_option("#rsDays", "monthly")
        page.fill("#rsMonthDay", "5")
        page.select_option("#rsLang", "hinglish")
        page.select_option("#rsTemplate", "brief")
        page.check("#rsOnlyNew")
        page.click("#rsAdd")
        page.wait_for_function("() => (DATA.research_schedules || []).some(s => s.topic === 'E2E monthly hinglish')", timeout=15000)
        rsm = page.evaluate("() => (DATA.research_schedules || []).find(s => s.topic === 'E2E monthly hinglish')")
        check("Auto Research monthly + Hinglish + brief + delta + history/progress fields from Today tab",
              bool(rsm) and rsm.get("time") == "09:15" and rsm.get("month_day") == 5 and rsm.get("days") is None
              and rsm.get("days_label") == "Monthly · day 5" and rsm.get("language") == "hinglish"
              and rsm.get("template") == "brief" and rsm.get("only_new") is True
              and isinstance(rsm.get("history"), list) and "running" in rsm and "next_retry_at" in rsm
              and "delta" in page.locator("#rsRows tr", has_text="E2E monthly hinglish").inner_text().lower(),
              str(rsm)[:320])
        page.wait_for_function("() => document.getElementById('rsPill').innerText.includes('2')", timeout=10000)
        check("Today tab schedule summary pill shows 2 schedules", True)
        page.locator("#rsRows tr", has_text="E2E monthly hinglish").locator("button", has_text="Delete").click()
        page.wait_for_function("() => !(DATA.research_schedules || []).some(s => s.topic === 'E2E monthly hinglish')", timeout=15000)
        check("Monthly schedule removed from Today tab", True)
        check("0.54.0 Today tab exposes Task Scheduler controls for schedules without the tray app",
              page.evaluate("() => !!document.getElementById('rsTaskInstall') && !!document.getElementById('rsTaskStatus') && !!document.getElementById('rsTaskInfo')"))
        b47 = page.evaluate("() => ({card: !!document.getElementById('brainCard'), opts: [...((document.getElementById('brMode')||{}).options||[])].map(o=>o.value), snap: !!(DATA.brain && DATA.brain.settings), strong: DATA.brain ? DATA.brain.strong_available : null})")
        check("0.54.0 Today tab has Multi-agent Brain Router card (auto/strong/free/offline + snapshot)", b47["card"] and b47["opts"] == ["auto", "strong", "free", "offline"] and b47["snap"] and isinstance(b47["strong"], bool), str(b47)[:300])
        ev0 = page.evaluate("() => ({card: !!document.getElementById('evolveCard'), pill: (document.getElementById('evPill')||{}).textContent||'', snap: !!(DATA.evolve && typeof DATA.evolve.lessons === 'number'), btns: !!document.getElementById('evFreq') && !!document.getElementById('evLessons') && !!document.getElementById('evForgetTasks')})")
        page.locator("#evFreq").click()
        page.wait_for_function("() => { const o = document.getElementById('evOut'); return o && o.style.display === 'block' && /[Ff]requent|record nahi|koi command/i.test(o.textContent || ''); }", timeout=15000)
        ev1 = page.locator("#evOut").inner_text()
        page.locator("#evLessons").click()
        page.wait_for_function("() => { const o = document.getElementById('evOut'); return o && /[Ll]esson|mistake/i.test(o.textContent || ''); }", timeout=15000)
        ev2 = page.locator("#evOut").inner_text()
        check("0.54.0 Today tab has Memory & self-learning card (frequent/lessons views + live snapshot + forget buttons)",
              ev0["card"] and ev0["snap"] and ev0["btns"] and len(ev0["pill"]) > 3 and ("frequent" in ev1.lower()) and ("lesson" in ev2.lower() or "mistake" in ev2.lower()),
              str(ev0)[:200] + " | " + ev1[:90].replace("\n", " / "))
        page.locator("#rsRows tr", has_text="E2E research topic").locator("button", has_text="Delete").click()
        page.wait_for_function("() => !(DATA.research_schedules || []).some(s => s.topic === 'E2E research topic')", timeout=15000)

        page.fill("#jobCompany", "E2E Co")
        page.fill("#jobRole", "Finance Analyst")
        page.select_option("#jobStatus", "applied")
        page.click("#jobAdd")
        page.wait_for_function("() => document.getElementById('jobMsg').innerText.includes('Tracked')", timeout=15000)
        page.wait_for_function("() => (DATA.jobs || []).some(j => j.company === 'E2E Co')", timeout=15000)
        job = page.evaluate("() => (DATA.jobs || []).find(j => j.company === 'E2E Co')")
        check("job application tracked from portal", bool(job) and job.get("status") == "applied", str(job))
        page.locator("#jobRows tr", has_text="E2E Co").locator("select").select_option("interview")
        page.wait_for_function("() => (DATA.jobs || []).some(j => j.company === 'E2E Co' && j.status === 'interview')", timeout=15000)
        check("job application status updated", True)
        page.locator("#jobRows tr", has_text="E2E Co").locator("button").click()
        page.wait_for_function("() => !(DATA.jobs || []).some(j => j.company === 'E2E Co')", timeout=15000)
        check("job application removed", True)

        # 0.22.0 Missions (Deep Dots): templates render, add recurring mission, pause and delete
        page.wait_for_function("() => document.querySelectorAll('#msnTemplate option').length >= 7 && document.getElementById('msnRows')", timeout=15000)
        page.fill("#msnName", "E2E mission")
        page.fill("#msnText", "my screen time daily at 6:45 am")
        page.click("#msnAdd")
        page.wait_for_function("() => document.getElementById('msnMsg').innerText.includes('Mission #')", timeout=15000)
        page.wait_for_function("() => (DATA.missions.items||[]).some(m => m.name === 'E2E mission')", timeout=15000)
        msn = page.evaluate("() => (DATA.missions.items||[]).find(m => m.name === 'E2E mission')")
        check("mission added from Today tab (recurring schedule parsed)", bool(msn) and msn.get("recurring") is True and msn.get("time") == "06:45" and msn.get("status") == "active", str(msn))
        page.locator("#msnRows tr", has_text="E2E mission").locator("button", has_text="Pause").click()
        page.wait_for_function("() => (DATA.missions.items||[]).some(m => m.name === 'E2E mission' && m.status === 'paused')", timeout=15000)
        check("mission paused from Today tab", True)
        page.locator("#msnRows tr", has_text="E2E mission").locator("button", has_text="Delete").click()
        page.wait_for_function("() => !(DATA.missions.items||[]).some(m => m.name === 'E2E mission')", timeout=15000)
        check("mission deleted from Today tab", True)

        # Brain: encrypted GitHub token save + clear (never echoed), refresh sources button present
        page.click("#tabs button[data-tab='brain']")
        fake = "ghp_e2e_fake_token_1234567890"
        page.fill("#ghToken", fake)
        page.click("#ghTokenSave")
        page.wait_for_function("() => document.getElementById('ghTokenMsg').innerText.includes('GitHub token saved')", timeout=10000)
        page.wait_for_function("() => (DATA.github_token || {}).configured === true", timeout=10000)
        page.wait_for_function("() => document.getElementById('ghTokenState').innerText.includes('configured')", timeout=10000)
        state1 = page.inner_text("#ghTokenState")
        check("GitHub token saved encrypted, never shown in page", "configured" in state1 and "encrypted" in state1 and fake not in page.content(), state1)
        check("refresh web sources control present", page.locator("#refreshSources").count() == 1)
        page.click("#ghTokenClear")
        page.wait_for_function("() => document.getElementById('ghTokenMsg').innerText.includes('cleared')", timeout=10000)
        page.wait_for_function("() => (DATA.github_token || {}).configured === false && document.getElementById('ghTokenState').innerText.includes('not set')", timeout=10000)
        check("GitHub token cleared", True)

        # Providers & quota
        page.click("#tabs button[data-tab='providers']")
        page.wait_for_function("() => document.querySelectorAll('#quotaRows tr').length >= 1 && document.getElementById('routerInfo').textContent.includes('Smart router')", timeout=15000)
        check("router info + quota table rendered", "Smart router" in (page.text_content("#routerInfo") or "") and "SenseNova" in (page.text_content("#quotaRows") or "") and "active" in (page.text_content("#quotaRows") or ""))
        page.fill("#routeTask", "refactor this Python module and fix the bug in the algorithm")
        page.click("#routeCheck")
        page.wait_for_function("() => document.getElementById('routeResult').innerText.includes('Complexity')", timeout=15000)
        check("routing preview explains chosen model", "complex" in page.inner_text("#routeResult").lower())

        # Privacy: toggle contact on, save, verify server + redaction counter, toggle back off
        page.click("#tabs button[data-tab='privacy']")
        page.locator("input[data-priv-cat='contact']").check()
        page.click("#privacySave")
        page.wait_for_function("() => document.getElementById('privacyMsg').innerText.includes('Saved')", timeout=15000)
        page.wait_for_function("() => (DATA.privacy||{}).enabled === true && (((DATA.privacy||{}).blocked)||[]).includes('contact')", timeout=12000)
        priv = page.evaluate("async () => (await (await fetch('/api/portal')).json()).privacy")
        check("privacy contact category blocked + saved", "contact" in priv["blocked"] and priv["enabled"] is True, str(priv["blocked"]))
        page.locator("input[data-priv-cat='contact']").uncheck()
        page.click("#privacySave")
        page.wait_for_function("() => (DATA.privacy || {}).enabled === false && ((DATA.privacy||{}).blocked||[]).length === 0", timeout=15000)
        check("privacy restored (nothing blocked)", page.evaluate("() => DATA.privacy.enabled === false && DATA.privacy.blocked.length === 0"))

        # About: PWA row
        page.click("#tabs button[data-tab='agent']")
        page.wait_for_function("() => document.getElementById('agentInfo').textContent.includes('App / PWA')", timeout=10000)
        about = page.text_content("#agentInfo") or ""
        check("About tab shows PWA / LAN status", "App / PWA" in about and "manifest" in about)

        # Workflow board UI: create a wait step, save, verify, delete
        page.click("#tabs button[data-tab='workflows']")
        page.fill("#wfName", "e2e test wf")
        page.click("#wfAddStep")
        page.wait_for_function("() => document.querySelectorAll('[data-wf-op]').length === 1", timeout=10000)
        page.click("#wfSave")
        page.wait_for_function("() => (DATA.workflows || []).some(w => w.name === 'e2e test wf')", timeout=10000)
        wf = page.evaluate("() => (DATA.workflows || []).find(w => w.name === 'e2e test wf')")
        check("workflow created from step editor", bool(wf) and len(wf.get("steps", [])) == 1 and wf["steps"][0].get("op") == "wait", str(wf))
        page.click("#wfDelete")
        page.wait_for_function("() => !(DATA.workflows || []).some(w => w.name === 'e2e test wf')", timeout=10000)
        check("workflow deleted from board", True)

        # Voice print / owner lock controls (status only — no enrollment or PIN changes in E2E)
        page.click("#tabs button[data-tab='voice']")
        check("voice print controls render", "Voice print:" in page.inner_text("#vpState") and page.locator("#vpEnroll").count() == 1)
        page.click("#tabs button[data-tab='privacy']")
        check("owner lock controls render", "Owner lock:" in page.inner_text("#olState") and page.locator("#olSetPin").count() == 1)
        page.click("#tabs button[data-tab='phone']")
        page.wait_for_function("() => document.querySelectorAll('#qrBox img').length >= 1 || document.getElementById('phoneInfo').innerText.length > 0", timeout=15000)
        check("Phone & sync tab shows QR + Telegram + sync", 1 <= page.locator("#qrBox img").count() <= 2 and "Telegram" in page.inner_text("#tgInfo") and page.locator("#syncPush").count() == 1)

        # 0.19.0: A-Z index, camera/games/wellness, Features A-Z, Settings tab, expanded phone link controls
        page.click("#tabs button[data-tab='az']")
        page.wait_for_function("() => document.querySelectorAll('#azList [data-az-tab]').length >= 18", timeout=15000)
        az_count = page.evaluate("() => ({tabs: document.querySelectorAll('#azList [data-az-tab]').length, cmds: document.querySelectorAll('#azList [data-az-cmd]').length, feats: document.querySelectorAll('#azList [data-az-feat]').length, letters: [...document.querySelectorAll('#azList > div')].filter(d => /^[A-Z#]$/.test(d.textContent.trim())).length, total: document.getElementById('azCount').textContent, hotkey: document.getElementById('azHotkey').textContent})")
        check("A-Z index lists tabs + commands + features alphabetically", az_count["tabs"] == 18 and az_count["cmds"] >= 20 and az_count["feats"] == 54 and az_count["letters"] >= 15 and az_count["total"].startswith(f"{az_count['tabs'] + az_count['cmds'] + az_count['feats']} of") and az_count["hotkey"].replace(" ", "").upper() == "CTRL+ALT+D", str(az_count))
        page.fill("#azQ", "telegram")
        page.wait_for_function("() => document.querySelectorAll('#azList [data-az-tab]').length < 18", timeout=10000)
        az_q = page.inner_text("#azList")
        check("A-Z search filters entries", "Phone & sync" in az_q and "A–Z index" not in az_q and "Telegram" in az_q, az_q[:120])
        page.fill("#azQ", "")
        page.select_option("#azKind", "tab")
        page.wait_for_function("() => document.querySelectorAll('#azList [data-az-tab]').length === 18", timeout=10000)
        page.select_option("#azKind", "")
        page.wait_for_function("() => document.querySelectorAll('#azList [data-az-cmd]').length >= 20", timeout=10000)

        # header quick buttons
        page.click("#hdrSettings")
        page.wait_for_function("() => document.querySelector('.tab.active')?.id === 'tab-settings'", timeout=10000)
        check("header Settings button opens Settings tab", True)
        page.click("#hdrAz")
        page.wait_for_function("() => document.querySelector('.tab.active')?.id === 'tab-az'", timeout=10000)
        check("header A-Z button opens A-Z tab", True)
        _phref = page.get_attribute("#hdrPhone", "href") or ""
        check("header Phone link button carries the phone link", page.locator("#hdrPhone").is_visible() and "?token=" in _phref
              and (":47830" in _phref or (_phref.startswith("https://") and ".trycloudflare.com/" in _phref)),
              "public HTTPS tunnel link" if _phref.startswith("https://") else "LAN link")

        # Command center: microphone health row (0.20.0)
        page.click("#tabs button[data-tab='command']")
        page.wait_for_function("() => (document.getElementById('cmdStatus').innerText||'').toLowerCase().includes('microphone')", timeout=15000)
        cmd_status = page.inner_text("#cmdStatus")
        check("Command center shows microphone health", "microphone" in cmd_status.lower() and any(w in cmd_status.lower() for w in ("open", "retrying", "idle", "closed")), cmd_status[:160])
        check("Command center shows safety review mode (0.21.0)", "safety review" in cmd_status.lower() and any(w in cmd_status.lower() for w in ("smart", "strict", "off")), cmd_status[:200])
        df_card = page.evaluate("() => ({card: !!document.getElementById('dfCard'), ta: !!document.getElementById('dfTranscript'), run: !!document.getElementById('dfRun'), txt: (document.getElementById('dfCard')||{}).innerText||''})")
        check("Command center shows Desktop Upgrade editable plan card + Run gate (0.40.0)",
              df_card["card"] and df_card["ta"] and df_card["run"]
              and "desktop upgrade" in df_card["txt"].lower() and "run plan" in df_card["txt"].lower()
              and "allow once" in df_card["txt"].lower(), str(df_card)[:240])
        df_api = page.evaluate("""async () => { const post=async(b)=>{const r=await fetch('/api/portal/deskflow',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b)}); return {status:r.status,j:await r.json().catch(()=>({}))}}; const d=await post({action:'draft',text:'Open Arena, go to Agent, and prepare a dissertation on ESG reporting from 2000 to 2026'}); const fid=d.j.deskflow&&d.j.deskflow.active&&d.j.deskflow.active.id; const e=fid?await post({action:'edit',id:fid,text:'prepare ESG reporting 2000 to 2026 MLA style'}):{}; const c=fid?await post({action:'cancel',id:fid}):{}; return {d,e,c}; }""")
        check("Desktop Upgrade API: draft preview -> edit revision -> cancel (nothing auto-run)",
              df_api["d"]["status"] == 200 and df_api["d"]["j"]["deskflow"]["active"]["approved"] is False
              and df_api["d"]["j"]["deskflow"]["active"]["step_count"] >= 9
              and df_api["e"]["j"]["deskflow"]["active"]["revision"] == 2
              and df_api["e"]["j"]["deskflow"]["active"]["approved"] is False
              and df_api["c"]["j"]["deskflow"]["active"] is None, str(df_api)[:300])
        # 0.52.0: real UI flow — Preview plan renders steps/outputs (regression: local pill variable shadowing), Cancel returns clean
        page.fill("#dfTranscript", "Auto research on climate finance 2026 aur PDF bana ke phone bhejo")
        old_df_ids = page.evaluate("() => ((DATA.deskflow||{}).flows||[]).map(f => f.id)")
        page.click("#dfDraft")
        page.wait_for_function("(old) => { const a=((DATA.deskflow||{}).active)||null; return !!(a && !old.includes(a.id) && a.status==='draft' && (a.edited_transcript||'').toLowerCase().includes('climate finance 2026') && (document.getElementById('dfSteps').innerText||'').toLowerCase().includes('auto research with cited sources')); }", arg=old_df_ids, timeout=12000)
        df_ui = page.evaluate("() => ({steps: document.getElementById('dfSteps').innerText, pill: document.getElementById('dfPill').innerText, ta: document.getElementById('dfTranscript').value, card: document.getElementById('dfCard').innerText})")
        check("Desktop Upgrade card renders Auto Research plan steps in UI (no JS errors)",
              "auto research with cited sources" in df_ui["steps"].lower()
              and "render report docx/pdf/xlsx" in df_ui["steps"].lower()
              and "deliver files to phone" in df_ui["steps"].lower()
              and "draft · v1" in df_ui["pill"].lower()
              and "auto research on climate finance 2026" in df_ui["ta"].lower(), str(df_ui)[:300])
        page.evaluate("() => document.getElementById('dfCancel').click()")  # DOM click avoids re-render/layout-shift misses
        page.wait_for_function("() => { const f=(DATA.deskflow&&DATA.deskflow.latest)||{}; return !DATA.deskflow.active && f.status === 'cancelled' && (document.getElementById('dfSteps').innerText||'').includes('latest run'); }", timeout=15000)
        df_ui2 = page.evaluate("() => ({steps: document.getElementById('dfSteps').innerText, pill: document.getElementById('dfPill').innerText})")
        check("Desktop Upgrade card shows last run after Cancel and keeps latest outputs area",
              "cancelled" in df_ui2["pill"].lower() and "latest run" in df_ui2["steps"].lower(), str(df_ui2)[:240])

        # Camera, games & wellness tab
        page.click("#tabs button[data-tab='extras']")
        page.wait_for_function("() => document.querySelectorAll('#tab-extras [data-run-cmd]').length >= 10", timeout=10000)
        check("Camera, games & wellness tab renders runnable actions", page.locator("#tab-extras [data-run-cmd]").count() >= 10 and "Aaj screen time" in page.inner_text("#extrasWellness") and "Mode:" in page.inner_text("#extrasMode"))

        # Features A-Z tab (render + search only; no real feature toggle in live E2E)
        page.click("#tabs button[data-tab='features']")
        page.wait_for_function("() => document.querySelectorAll('#featList [data-feat]').length === 54", timeout=15000)
        feat_txt = page.inner_text("#featCount")
        page.fill("#featQ", "sync")
        page.wait_for_function("() => document.querySelectorAll('#featList [data-feat]').length < 45", timeout=10000)
        feat_q = page.inner_text("#featList")
        check("Features A-Z lists all 54 switches with search", "/54 enabled" in feat_txt and "Encrypted sync" in feat_q and page.locator("#featList [data-feat]").count() >= 1, feat_txt + " | " + feat_q[:120])
        page.fill("#featQ", "")
        page.wait_for_function("() => document.querySelectorAll('#featList [data-feat]').length === 54", timeout=10000)

        # Settings tab (read-only checks: values rendered, keys are password fields and never shown)
        page.click("#tabs button[data-tab='settings']")
        page.wait_for_function("() => document.querySelectorAll('#stHotkeys input').length === 7", timeout=15000)
        st = page.evaluate("() => ({provider: document.getElementById('stProvider').value, hk: document.getElementById('stHk-dashboard').value, provRows: document.querySelectorAll('#stProvRows tr').length, keyInputs: document.querySelectorAll('[data-st-key]').length, keyTypes: [...document.querySelectorAll('[data-st-key]')].every(i => i.type === 'password' && i.value === ''), voices: document.querySelectorAll('#stVoice option').length, agentProvider: (DATA.agent||{}).provider, saved: (DATA.settings||{}).provider, listen: document.getElementById('stListen').value, lang: document.getElementById('stReplyLang').value, ultra: document.getElementById('stUltra').value, ultraOpts: document.querySelectorAll('#stUltra option').length, strong: document.getElementById('stStrongModel').value, smart: document.getElementById('stSmartModel').value, savedStrong: (DATA.settings||{}).strong_model, savedSmart: (DATA.settings||{}).smart_model})")
        check("Settings tab renders AI, 6 hotkeys, voice & provider keys hidden", st["provRows"] == st["keyInputs"] and st["provRows"] >= 8 and st["hk"] == "ctrl+alt+d" and st["keyTypes"] and st["voices"] >= 20 and st["provider"] == st["agentProvider"] == st["saved"] and len(st["listen"]) > 0 and len(st["lang"]) > 0, str(st))
        check("Six natural reply profiles, preview and live selection",
              page.locator("#stVoiceProfile option").count() == 6 and page.locator("#stVoicePreview").count() == 1
              and page.locator("#stVoiceUse").count() == 1 and page.locator("#stVoiceEngine option").count() >= 4)
        check("Settings tab shows Deep Ultra mode + strong/smart model fields", st["ultra"] in ("auto", "on", "off") and st["ultraOpts"] == 3 and st["strong"] == st["savedStrong"] and st["smart"] == st["savedSmart"], str(st))
        check("Settings tab shows Save, Reload and Restart Deep controls", page.locator("#stSave").count() == 1 and page.locator("#stRestart").count() == 1 and page.locator("#stReload").count() == 1)

        # 0.22.2 AI mode: 2 explicit options — Option 1 free chain, Option 2 only DeepSeek V4.1 (live hot-apply)
        _mode_js = """() => ({preset: ((DATA.settings||{}).ai_mode||{}).preset || '', q: !!((DATA.settings||{}).ai_mode||{}).quality,
          provider: (DATA.agent||{}).provider, model: (DATA.agent||{}).model, chain: ((DATA.agent||{}).chain||[]).map(c => c.id),
          fallback: (DATA.settings||{}).fallback, order: (DATA.settings||{}).fallback_order || '',
          savedProvider: (DATA.settings||{}).provider, ocModel: ((DATA.settings||{}).ai_mode||{}).opencode_model || '',
          hasOpts: !!document.getElementById('stModeChain') && !!document.getElementById('stModeDeepseek'),
          pill: (document.getElementById('stModePill')||{}).innerText || '',
          chainBtn: (document.getElementById('stModeChain')||{}).className || '',
          deepBtn: (document.getElementById('stModeDeepseek')||{}).className || '',
          msg: (document.getElementById('modeMsg')||{}).innerText || ''})"""
        mode0 = page.evaluate(_mode_js)
        if mode0["preset"] != "chain":  # a previous run left Option 2 on: go back to Option 1 first
            page.click("#stModeChain")
            page.wait_for_function("() => ((DATA.settings||{}).ai_mode||{}).preset === 'chain'", timeout=12000)
            page.wait_for_function("() => document.getElementById('modeMsg').innerText.includes('Option 1')", timeout=15000)
            mode0 = page.evaluate(_mode_js)
        check("Settings shows 2 AI mode options with Option 1 active (SenseNova → Nemotron → DeepSeek V4.1 → remaining)",
              mode0["hasOpts"] and mode0["preset"] == "chain" and mode0["provider"] == "sensenova"
              and mode0["savedProvider"] == "sensenova" and "Option 1" in mode0["pill"]
              and mode0["chain"][:3] == ["sensenova", "nvidia", "opencode"] and len(mode0["chain"]) >= 4
              and mode0["fallback"] is True and mode0["order"] == "nvidia,opencode"
              and mode0["ocModel"] == "deepseek-v4.1-flash"
              and "gray" not in mode0["chainBtn"] and "gray" in mode0["deepBtn"], str(mode0))
        try:
            page.click("#stModeDeepseek")
            page.wait_for_function("() => (((DATA.settings||{}).ai_mode||{}).preset === 'deepseek' && (DATA.agent||{}).provider === 'opencode' && (((DATA.agent||{}).chain||[]).length === 1) && document.getElementById('modeMsg').innerText.includes('Option 2'))", timeout=15000)
            mode1 = page.evaluate(_mode_js)
            check("Option 2 → only DeepSeek V4.1 via OpenCode (no fallback), hot-applied without restart",
                  mode1["preset"] == "deepseek" and mode1["q"] is True and mode1["provider"] == "opencode"
                  and mode1["savedProvider"] == "opencode" and mode1["chain"] == ["opencode"]
                  and mode1["model"] == "deepseek-v4.1-flash" and mode1["ocModel"] == "deepseek-v4.1-flash"
                  and mode1["fallback"] is False and "Option 2" in mode1["pill"]
                  and "Turant apply ho gaya" in mode1["msg"] and "Restart Deep dabao" not in mode1["msg"]
                  and "gray" not in mode1["deepBtn"] and "gray" in mode1["chainBtn"]
                  and "disconnected" not in page.inner_text("#sub").lower(), str(mode1))
        finally:
            if page.evaluate("() => ((DATA.settings||{}).ai_mode||{}).preset !== 'chain'"):
                page.click("#stModeChain")
                page.wait_for_function("() => ((DATA.settings||{}).ai_mode||{}).preset === 'chain'", timeout=12000)
        page.wait_for_function("() => document.getElementById('modeMsg').innerText.includes('Option 1') && ((DATA.settings||{}).ai_mode||{}).preset === 'chain' && ((DATA.settings||{}).ai_mode||{}).quality === false && (DATA.agent||{}).provider === 'sensenova' && ((DATA.agent||{}).chain||[]).length >= 4", timeout=15000)
        mode2 = page.evaluate(_mode_js)
        check("Option 1 → old free fallback chain restored + hot-applied (SenseNova → Nemotron → DeepSeek V4.1 → remaining)",
              mode2["preset"] == "chain" and mode2["q"] is False and mode2["provider"] == "sensenova"
              and mode2["savedProvider"] == "sensenova" and mode2["chain"] == mode0["chain"]
              and mode2["chain"][:3] == ["sensenova", "nvidia", "opencode"] and mode2["fallback"] is True
              and mode2["order"] == "nvidia,opencode" and mode2["ocModel"] == "deepseek-v4.1-flash"
              and "Option 1" in mode2["pill"] and "Turant apply ho gaya" in mode2["msg"]
              and mode2["model"] == mode0["model"], str(mode2))

        # Phone tab expanded: notifications config forms + test button
        page.click("#tabs button[data-tab='phone']")
        page.wait_for_function("() => document.getElementById('hdrPhone').style.display !== 'none'", timeout=10000)
        check("Phone tab has Telegram/WhatsApp config + test notification", page.locator("#tgSave").count() == 1 and page.locator("#waSave").count() == 1 and page.locator("#notifyTest").count() == 1 and page.locator("#lanLink").count() == 1)
        phone_pw = page.evaluate("() => [...document.querySelectorAll('#tgToken,#waToken')].every(i => i.type === 'password' && i.value === '')")
        check("Phone tab token inputs are password fields and empty", phone_pw)
        page.click("#notifyTest")
        page.wait_for_function("() => document.getElementById('phoneMsg').innerText.includes('Test notification')", timeout=15000)
        check("Send test notification button works", "Test notification" in page.inner_text("#phoneMsg"))

        # 0.22.3 Phone app: LAN-bound server, diagnostics, APK, real LAN page load + pairing + command
        page.click("#tabs button[data-tab='phone']")
        ph = page.evaluate("""() => { const r=DATA.remote||{}, p=r.phone||{}; return {
          running: !!r.phone_running, url: r.phone_url||'', host: p.host||'', port: p.port||0, lan_bound: !!p.lan_bound,
          lan_ip: p.lan_ip||'', reachable: !!p.reachable, checked: !!p.checked, apk: !!p.apk_available, hint: p.hint||'',
          warn: getComputedStyle(document.getElementById('phoneWarn')).display, qr: document.querySelectorAll('#qrBox img').length,
          apkBtn: getComputedStyle(document.getElementById('phoneApk')).display, rotateBtn: !!document.getElementById('phoneRotate'),
          checkBtn: !!document.getElementById('phoneCheck'), info: document.getElementById('phoneInfo').innerText } }""")
        check("Phone tab shows LAN-bound phone app server + pairing QR + APK",
              ph["running"] and ph["lan_bound"] and ph["host"] == "0.0.0.0" and ph["port"] == 47830 and ph["lan_ip"]
              and not ph["lan_ip"].startswith("127.") and ph["checked"] and ph["reachable"] and ph["qr"] >= 1 and ph["apk"]
              and ph["apkBtn"] != "none" and ph["rotateBtn"] and ph["checkBtn"] and ph["warn"] == "none"
              and "LAN reachable" in ph["info"] and ":47830/?token=" in ph["url"] and "127.0.0.1" not in ph["url"], str(ph)[:400])
        rdi = page.evaluate("""() => { const r=DATA.remote||{}, t=r.tunnel||{}, rd=r.remote_desktop||{}; return {
          raBox: !!document.getElementById('raBox'), pill: (document.getElementById('raPill')||{}).innerText || '',
          start: !!document.getElementById('raStart'), stop: !!document.getElementById('raStop'), check: !!document.getElementById('raCheck'),
          roEnter: !!document.getElementById('roEnter'), roExit: !!document.getElementById('roExit'),
          roPill: (document.getElementById('roPill')||{}).innerText || '', apkTxt: (document.getElementById('phoneApk')||{}).innerText || '',
          agBox: (document.getElementById('androidAgentBox')||{}).innerText || '',
          tstate: t.state||'', provider: t.provider||'', tunHealth: t.health||'', tunKeys: Object.keys(t||{}),
          rd: rd, info: (document.getElementById('remoteDeskInfo')||{}).innerText || '' } }""")
        check("Remote access exposes tunnel public-URL health fields (health/dns_ok/public_ok/checked_at)",
              all(k in rdi["tunKeys"] for k in ("health", "dns_ok", "public_ok", "checked_at", "retries"))
              and rdi["tunHealth"] in ("", "unchecked", "checking", "dns_waiting", "dns_ok", "ok", "unreachable"), str(rdi["tunKeys"]))
        check("Phone tab shows Remote access + Remote desktop + Remote-only toggle + APK v0.38.0",
              rdi["raBox"] and rdi["start"] and rdi["stop"] and rdi["check"] and bool(rdi["pill"])
              and rdi["tstate"] in ("off", "starting", "running", "error") and rdi["provider"] == "cloudflare-quick"
              and rdi["rd"].get("enabled") is True and "Remote desktop (phone):" in rdi["info"]
              and "screen" in rdi["info"] and "input events" in rdi["info"]
              and rdi["roEnter"] and rdi["roExit"] and "Deep UI:" in rdi["roPill"] and "0.38.0" in rdi["apkTxt"]
              and "Android agent (phone control)" in rdi["agBox"], str(rdi)[:400])

        m46 = page.evaluate("""() => { const mv=DATA.mesh_vpn||{}, g=mv.guide||{}, pd=DATA.phone_devices||{};
          return {pd: typeof pd.count === 'number', act: !!(DATA.activity && 'flows' in DATA.activity),
                  guideSteps: (g.steps||[]).length, links: g.links||{}, meshTxt: (document.getElementById('meshVpnBox')||{}).innerText||'',
                  devTxt: (document.getElementById('phoneDevicesBox')||{}).innerText||''} }""")
        check("0.54.0 Phone tab shows Mesh VPN guided setup + paired phones + activity snapshot",
              m46["pd"] and m46["act"] and m46["guideSteps"] >= 5 and m46["links"].get("tailscale", "").startswith("https://")
              and "Tailscale" in m46["meshTxt"] and "Setup steps" in m46["meshTxt"] and "Paired phones" in m46["devTxt"], str(m46)[:420])
        # Read the real startup state. Shortcut creation/repair is exercised only in an isolated directory.
        ao_before = page.evaluate("() => DATA.always_on || {}")
        ao_after = page.evaluate("""async () => {
          const j=await jfetch('/api/portal/always-on',{method:'POST',headers:{'Content-Type':'application/json'},
            body:JSON.stringify({action:'status'})});
          const box=document.getElementById('alwaysOnBox');
          return {txt:box.innerText, ao:j.always_on, repair:!!box.querySelector('button[onclick*="install"]')};
        }""")
        state = "OFF" if not ao_before["autostart"] else ("ON" if ao_before["matches_current"] else "purana")
        check("Always-on card shows the current Windows startup state without changing the shortcut",
              "Always-on background agent" in ao_after["txt"] and "auto-start " + state in ao_after["txt"]
              and ao_after["repair"] and ao_after["ao"]["autostart"] is ao_before["autostart"]
              and ao_after["ao"]["shortcut"].lower().endswith("deep.lnk"))
        page.click("#phoneCheck")
        page.wait_for_function("() => { const m=document.getElementById('phoneActionMsg').innerText.toLowerCase(); return m.includes('reachable') || m.includes('probe') || m.includes('bind'); }", timeout=15000)
        check("Phone connection check reports LAN reachability", "reachable" in page.inner_text("#phoneActionMsg").lower(), page.inner_text("#phoneActionMsg")[:120])
        apk_info = page.evaluate("""async () => { const r = await fetch('/api/portal/phone-apk'); const b = await r.arrayBuffer();
          return {status: r.status, type: r.headers.get('Content-Type')||'', size: b.byteLength, head: String.fromCharCode(...new Uint8Array(b.slice(0,2)))} }""")
        check("Android APK download endpoint serves the signed package",
              apk_info["status"] == 200 and "android.package-archive" in apk_info["type"] and apk_info["size"] > 100000 and apk_info["head"] == "PK", str(apk_info))

        # 0.52.0: Phone live screen watch card + portal frame endpoint
        ps = page.evaluate("""async () => {
          const r=DATA.remote||{}, ph=r.phone||{}, sw=ph.screen_watch||{};
          const fr=await fetch('/api/portal/phone-screen.jpg?t='+Date.now());
          return {has: !!ph.screen_watch && ('watch' in sw), watch: !!sw.watch, card: !!document.getElementById('psCard'),
            live: !!document.getElementById('psLive'), start: !!document.getElementById('psStart'), stop: !!document.getElementById('psStop'),
            pill: (document.getElementById('psPill')||{}).innerText||'', txt: (document.getElementById('psCard')||{}).innerText||'',
            sw: sw, mirrorHint: (document.documentElement.innerHTML||'').includes('Live task mirror'),
            fr: fr.status, ctype: fr.headers.get('Content-Type')||''};
        }""")
        check("Phone tab shows live screen watch card (start/stop, live image) + frame endpoint",
              ps["has"] and ps["card"] and ps["live"] and ps["start"] and ps["stop"]
              and "Phone screen" in ps["txt"] and "live" in ps["txt"].lower()
              and ps["fr"] in (200, 204) and ("json" in ps["ctype"] or "image" in ps["ctype"]), str(ps)[:300])
        check("Phone tab exposes Live task mirror metadata + hint (0.39.0)",
              isinstance(ps.get("sw"), dict) and "mirror" in ps["sw"] and "mirror_since" in ps["sw"]
              and ps["sw"]["mirror"] in (True, False) and ps["mirrorHint"] is True, str(ps)[:300])

        phone_base = ph["url"].split("?")[0].rstrip("/")
        phone_page = ctx.new_page()
        phone_page.on("dialog", lambda d: d.accept())
        phone_page.on("console", lambda m: errors.append("phone: " + m.text) if m.type == "error" else None)
        phone_page.on("pageerror", lambda e: errors.append(f"phone pageerror: {e}"))
        phone_page.goto(ph["url"], wait_until="domcontentloaded")
        phone_page.wait_for_function("() => document.getElementById('pairSec') && getComputedStyle(document.getElementById('appMain')).display !== 'none' && ['online','paused'].includes(document.getElementById('status').innerText.trim())", timeout=15000)
        pstate = phone_page.evaluate("""() => ({title: document.title, href: location.href, token: localStorage.getItem('deepToken')||'',
          app: getComputedStyle(document.getElementById('appMain')).display, pair: getComputedStyle(document.getElementById('pairSec')).display,
          status: document.getElementById('status').innerText.trim(), chips: document.querySelectorAll('.chip').length,
          info: document.getElementById('appinfo').innerText, manifest: !!document.querySelector('link[rel=manifest]')})""")
        check("Phone app opens over the LAN URL and auto-pairs (token stored, stripped from URL)",
              pstate["title"] == "Deep Phone" and pstate["app"] != "none" and pstate["pair"] == "none"
              and pstate["status"] in ("online", "paused") and len(pstate["token"]) >= 16 and "token=" not in pstate["href"]
              and pstate["href"].startswith(phone_base) and ":47830" in pstate["href"] and not pstate["href"].startswith("http://127.")
              and pstate["chips"] >= 4 and "Phone 2.0" in pstate["info"] and pstate["manifest"], str(pstate)[:400])
        pman = phone_page.evaluate("""async () => { const m = await (await fetch('/manifest.webmanifest')).json(); const ping = await (await fetch('/api/ping')).json();
          const ic = await fetch('/pwa-512.png'); return {display: m.display, icons: (m.icons||[]).map(i=>i.sizes+':'+i.type+':'+i.purpose).join(','),
          share: (m.share_target||{}).action||'', ping: !!ping.ok, ver: ping.version||'', apk: !!ping.apk, iconStatus: ic.status, iconType: ic.headers.get('Content-Type')||''} }""")
        check("Phone app manifest has PNG icons + share target and ping works over LAN",
              pman["display"] == "standalone" and "192x192:image/png:any" in pman["icons"] and "512x512:image/png:any" in pman["icons"]
              and "maskable" in pman["icons"] and pman["share"] == "/share" and pman["ping"] and pman["ver"] == "2.0"
              and pman["apk"] and pman["iconStatus"] == 200 and "image/png" in pman["iconType"], str(pman))
        premote = phone_page.evaluate("""() => ({sec: !!document.getElementById('remoteSec'), disp: getComputedStyle(document.getElementById('remoteSec')).display,
          toggle: !!document.getElementById('screenToggle'), img: !!document.getElementById('remoteScreen'), text: !!document.getElementById('remoteText'),
          rright: !!document.getElementById('rRight'), voice: !!document.getElementById('voiceBtn'), state: (document.getElementById('remoteState')||{}).innerText || ''})""")
        check("Phone page shows Remote desktop controls (screen view + touch/keyboard + voice slot)",
              premote["sec"] and premote["disp"] != "none" and premote["toggle"] and premote["img"] and premote["text"]
              and premote["rright"] and premote["voice"] and premote["state"].startswith("Screen ") and "frames" in premote["state"], str(premote)[:300])
        frame_res = phone_page.evaluate("""async () => { const r = await fetch('/api/screen/frame.jpg?w=480&q=35&t=' + Date.now(), {headers:{'X-Deep-Token': localStorage.getItem('deepToken')}});
          const b = await r.arrayBuffer(); const h = r.headers.get('X-Deep-Screen')||''; let meta=null; try{meta=h?JSON.parse(h):null}catch(e){}
          return {status: r.status, type: r.headers.get('Content-Type')||'', size: b.byteLength, meta: meta}; }""")
        check("Phone app fetches a live laptop screen frame (JPEG over LAN)",
              frame_res["status"] == 200 and frame_res["type"].startswith("image/jpeg") and frame_res["size"] > 500
              and frame_res["meta"] and frame_res["meta"].get("ok") and frame_res["meta"].get("full_width", 0) > 0, str(frame_res)[:300])
        phone_page.fill("#cmd", "what time is it")
        phone_page.click("#send")
        phone_page.wait_for_function("() => document.getElementById('cmdmsg').innerText.includes('Queued')", timeout=15000)
        check("Command sent from phone app reaches Deep queue", "Queued" in phone_page.inner_text("#cmdmsg") and phone_page.input_value("#cmd") == "")
        phone_page.click("#bottomNav [data-tab='more']")
        phone_page.wait_for_function("() => document.getElementById('pane-more').classList.contains('active')", timeout=10000)
        phone_page.eval_on_selector("#changeLink", "el => el.click()")  # 0.54.0: DOM click avoids layout-shift instability from live notification notes in the More pane
        phone_page.wait_for_function("() => getComputedStyle(document.getElementById('pairSec')).display !== 'none'", timeout=10000)
        phone_page.fill("#pairInput", ph["url"])
        phone_page.click("#pairBtn")
        phone_page.wait_for_function("() => getComputedStyle(document.getElementById('appMain')).display !== 'none' && ['online','paused'].includes(document.getElementById('status').innerText.trim())", timeout=10000)
        check("Phone page manual pairing (paste pairing link) works",
              phone_page.evaluate("() => getComputedStyle(document.getElementById('pairSec')).display === 'none' && (localStorage.getItem('deepToken')||'').length >= 16"))
        phone_page.click("#bottomNav [data-tab='control']")
        phone_page.wait_for_function("() => document.getElementById('pane-control').classList.contains('active')", timeout=10000)

        # 0.24.0 phone UI: bottom tabs + Files transfer (upload from phone -> laptop Downloads\DeepPhone, delete)
        phone_page.click("#bottomNav [data-tab='files']")
        phone_page.wait_for_function("() => document.getElementById('pane-files').classList.contains('active')", timeout=10000)
        pf_ui = phone_page.evaluate("() => ({box: !!document.getElementById('phoneSaveBox'), sync: !!document.getElementById('pfSyncNow'), toggle: !!document.getElementById('pfToggleOpen'), fn: typeof window.__fileSyncResult === 'function', hiddenForBrowser: getComputedStyle(document.getElementById('phoneSaveBox')).display === 'none'})")
        check("Phone page Files tab has Auto-save/Auto-open UI hooks (APK 0.38.0; hidden in plain browser, active in native app)",
              pf_ui["box"] and pf_ui["sync"] and pf_ui["toggle"] and pf_ui["fn"] and pf_ui["hiddenForBrowser"]
              and "Phone auto-save" in phone_page.content() and "window.DeepApp.syncFiles" in phone_page.content(), str(pf_ui))
        pf046 = phone_page.evaluate("() => ({fg: !!document.getElementById('pfFgBtn'), diag: !!document.getElementById('pfDiag'), notif: !!document.getElementById('pfNotifBtn'), lock: !!document.getElementById('lockPin') && !!document.getElementById('lockSet') && !!document.getElementById('lockClear')})")
        check("0.54.0 phone page exposes 24x7 Sync + sync health + App lock PIN controls",
              pf046["fg"] and pf046["diag"] and pf046["notif"] and pf046["lock"], str(pf046)[:300])
        e2e_file = Path(os.environ.get("TEMP", ".")) / "deep-phone-e2e.txt"
        e2e_file.write_text("hello from phone e2e\n", encoding="utf-8")
        e2e_dst = Path(os.environ.get("USERPROFILE", ".")) / "Downloads" / "DeepPhone" / "deep-phone-e2e.txt"
        try:
            if e2e_dst.exists():
                e2e_dst.unlink()
        except OSError:
            pass
        phone_page.set_input_files("#fileInput", str(e2e_file))
        phone_page.click("#fileUpload")
        phone_page.wait_for_function("() => document.getElementById('fileMsg').innerText.includes('Saved:')", timeout=10000)
        phone_page.wait_for_function("() => (document.getElementById('fileList').innerText||'').includes('deep-phone-e2e.txt')", timeout=15000)
        check("Phone app Files tab: upload from phone reaches laptop Downloads\\DeepPhone",
              e2e_dst.is_file() and "hello from phone e2e" in e2e_dst.read_text(encoding="utf-8")
              and "deep-phone-e2e.txt" in phone_page.inner_text("#fileList"))
        phone_page.locator("#fileList .frow", has_text="deep-phone-e2e.txt").locator("button", has_text="Delete").click()
        phone_page.wait_for_function("() => !(document.getElementById('fileList').innerText||'').includes('deep-phone-e2e.txt')", timeout=15000)
        check("Phone app Files tab: delete removes the file from laptop", not e2e_dst.exists())
        try:
            e2e_file.unlink()
        except OSError:
            pass
        phone_page.click("#bottomNav [data-tab='screen']")
        phone_page.wait_for_function("() => document.getElementById('pane-screen').classList.contains('active')", timeout=10000)
        check("Phone app bottom navigation switches Control/Screen/Files/More tabs with new remote controls",
              phone_page.locator("#remoteQuality option").count() == 3 and phone_page.locator("#remoteMode option").count() == 2
              and phone_page.locator("#rAltTab").count() == 1 and phone_page.locator("#rLock").count() == 1
              and phone_page.locator("#clipGet").count() == 1 and phone_page.locator("#clipSend").count() == 1
              and phone_page.locator("#bottomNav .navbtn").count() == 5)
        phone_page.click("#fsBtn")
        phone_page.wait_for_function("() => document.body.classList.contains('fs-mode') && document.getElementById('remoteSec').classList.contains('fs')", timeout=15000)
        phone_page.wait_for_timeout(400)
        fs_state = phone_page.evaluate("""() => { const r=document.getElementById('remoteSec').getBoundingClientRect(), s=document.getElementById('remoteScreen').getBoundingClientRect();
          return {cls: document.body.classList.contains('fs-mode'), pos: getComputedStyle(document.getElementById('remoteSec')).position,
                  w: r.width, h: r.height, iw: innerWidth, ih: innerHeight, bar: getComputedStyle(document.getElementById('fsBar')).display,
                  nav: getComputedStyle(document.getElementById('bottomNav')).display, top: getComputedStyle(document.querySelector('.topbar')).display,
                  imgW: s.width, imgH: s.height, view: !!document.getElementById('remoteScreen').getAttribute('src')}; }""")
        check("Phone Full-screen mode fills display with laptop screen + floating toolbar",
              fs_state["cls"] and fs_state["pos"] == "fixed" and fs_state["w"] >= fs_state["iw"] - 2
              and fs_state["h"] >= fs_state["ih"] - 2 and fs_state["bar"] == "flex" and fs_state["nav"] == "none"
              and fs_state["top"] == "none" and fs_state["imgW"] > 40 and fs_state["imgH"] > 40 and fs_state["view"], str(fs_state)[:340])
        phone_page.click("#fsKb")
        phone_page.wait_for_function("() => getComputedStyle(document.getElementById('fsKbBar')).display === 'flex'", timeout=4000)
        phone_page.wait_for_timeout(200)
        kfocus = phone_page.evaluate("() => document.activeElement ? document.activeElement.id : ''")
        q0 = phone_page.input_value("#remoteQuality")
        m0 = phone_page.input_value("#remoteMode")
        phone_page.click("#fsMode")
        phone_page.click("#fsQuality")
        cyc = phone_page.evaluate("() => ({q: document.getElementById('remoteQuality').value, m: document.getElementById('remoteMode').value, modeBtn: document.getElementById('fsMode').innerText, qBtn: document.getElementById('fsQuality').innerText})")
        phone_page.click("#fsExit")
        phone_page.wait_for_function("() => !document.body.classList.contains('fs-mode') && getComputedStyle(document.getElementById('bottomNav')).display !== 'none'", timeout=15000)
        fs_after = phone_page.evaluate("() => ({cls: document.body.classList.contains('fs-mode'), pos: getComputedStyle(document.getElementById('remoteSec')).position, bar: document.getElementById('fsBar').style.display, view: document.getElementById('remoteBox').style.display})")
        check("Full-screen toolbar: keyboard bar, quality/mode cycle, Exit restores app UI",
              kfocus == "fsKbInput" and cyc["q"] != q0 and cyc["m"] != m0 and not fs_after["cls"]
              and fs_after["pos"] != "fixed" and fs_after["bar"] == "none" and fs_after["view"] != "none",
              f"{kfocus} | {cyc} | {fs_after}")
        phone_page.click("#bottomNav [data-tab='control']")

        # 0.24.0 remote-only mode: hide Deep UI on the PC, phone keeps control + commands; Show Deep restores
        try:
            try:
                if not initial_remote:
                    page.click("#roEnter", timeout=10000)
            except Exception:
                # The click itself triggers remote-only mode, which hides #roEnter on the next refresh; if
                # Playwright's post-click checks race with that re-render, verify the state below instead.
                pass
            page.wait_for_function("() => DATA.remote_only === true", timeout=20000)
            ro_phone = phone_page.evaluate("""async () => { const t = localStorage.getItem('deepToken')||'';
              const s = await (await fetch('/api/state', {headers: {'X-Deep-Token': t}})).json();
              const p = await (await fetch('/api/ping', {cache: 'no-store'})).json();
              return {remote_only: !!s.remote_only, paused: !!s.paused, ping: !!p.ok, version: s.version||''}; }""")
            phone_page.fill("#cmd", "what time is it")
            phone_page.click("#send")
            phone_page.wait_for_function("() => document.getElementById('cmdmsg').innerText.includes('Queued')", timeout=10000)
            check("Remote-only mode: Deep UI hidden on PC but phone screen/control API + commands stay alive",
                  ro_phone["remote_only"] is True and ro_phone["ping"] is True and ro_phone["version"] == "0.54.0"
                  and "Queued" in phone_page.inner_text("#cmdmsg"), str(ro_phone))
        finally:
            if not initial_remote and page.evaluate("() => DATA.remote_only === true"):
                try:
                    page.click("#roExit", timeout=10000)
                except Exception:
                    pass  # the click hides #roExit; the state check below is authoritative
                page.wait_for_function("() => DATA.remote_only === false", timeout=20000)
        page.wait_for_function("initial => DATA.remote_only === initial", arg=initial_remote, timeout=10000)
        ro_after = phone_page.evaluate("""async () => { const s = await (await fetch('/api/state', {headers: {'X-Deep-Token': localStorage.getItem('deepToken')||''}})).json(); return !!s.remote_only; }""")
        check("PC and phone preserve the initial remote-only setting", ro_after is initial_remote)

        # 0.26.0 Android agent core: Agent tab in the phone app + live rule brain + status → dashboard card
        phone_page.click("#bottomNav [data-tab='agent']")
        phone_page.wait_for_function("() => document.getElementById('pane-agent').classList.contains('active')", timeout=10000)
        agent_tab = phone_page.evaluate("""() => ({tabs: document.querySelectorAll('#bottomNav .navbtn').length,
          need: getComputedStyle(document.getElementById('agentNeedApp')).display, native: !!(window.DeepApp && window.DeepApp.agentStatus),
          pills: !!document.getElementById('agentA11yPill') && !!document.getElementById('agentOverlayPill') && !!document.getElementById('agentNotifPill'),
          btns: !!document.getElementById('agentBubbleOn') && !!document.getElementById('agentBubbleOff') && !!document.getElementById('agentRun') && !!document.getElementById('agentStop'),
          task: !!document.getElementById('agentGoal') && !!document.getElementById('agentVoice') && !!document.getElementById('agentConfirmBox'),
          chips: document.querySelectorAll('#agentChips button[data-goal]').length, history: !!document.getElementById('agentHistory'),
          mirrorPill: !!document.getElementById('agentMirrorPill'), mirrorText: (document.getElementById('pane-agent').innerHTML||''),
          text: (document.getElementById('pane-agent').innerText||'').slice(0, 400)})""")
        check("Phone app Agent tab: 5-tab nav + setup checklist + task/confirm controls (+ native-app notice in browser)",
              agent_tab["tabs"] == 5 and agent_tab["need"] != "none" and not agent_tab["native"] and agent_tab["pills"]
              and agent_tab["btns"] and agent_tab["task"] and agent_tab["chips"] >= 5 and agent_tab["history"]
              and "Phone agent" in agent_tab["text"], str(agent_tab)[:400])
        check("Phone app Agent tab shows Task mirror + fast-mode hint (0.39.0)",
              agent_tab["mirrorPill"] and "Task mirror: auto" in agent_tab["mirrorText"]
              and "0.39.0 Live Task Mirror" in agent_tab["mirrorText"] and "fast mode" in agent_tab["mirrorText"],
              str(agent_tab.get("mirrorText", ""))[:200])
        step_res = phone_page.evaluate("""async () => { const t = localStorage.getItem('deepToken')||'';
          const post = async (b) => (await fetch('/api/agent/step', {method:'POST', headers:{'Content-Type':'application/json','X-Deep-Token':t}, body: JSON.stringify(b)})).json();
          const r1 = await post({session:'e2e-agent-1', goal:'Instagram kholo', step:0, screen:[1080,2400], tree:{pkg:'com.android.settings', title:'Settings', nodes:[{t:'Wi-Fi', d:'Wi-Fi', b:[0,100,1080,240], cl:true}]}});
          const r2 = await post({session:'e2e-agent-2', goal:'scroll down 2 times', step:0, screen:[1080,2400], tree:{pkg:'com.instagram.android', nodes:[]}});
          const r3 = await post({session:'e2e-agent-2', goal:'scroll down 2 times', step:1, screen:[1080,2400], tree:{pkg:'com.instagram.android', nodes:[]}});
          const c1 = await post({session:'e2e-agent-3', goal:'tap Send', step:0, screen:[1080,2400], tree:{pkg:'com.whatsapp', nodes:[{t:'Send', b:[800,2200,1060,2320], cl:true}]}});
          const g1 = await post({session:'e2e-agent-4', goal:'send money', step:0, screen:[1080,2400], tree:{pkg:'com.phonepe.app', nodes:[]}});
          return {r1: r1, r2: r2, r3: r3, c1: c1, g1: g1}; }""")
        check("Live phone agent rule brain (no AI call): open app, 2-step scroll program, risky Send → confirm, PhonePe → blocked",
              step_res["r1"].get("planner") == "rule" and step_res["r1"].get("actions") == [{"type": "open_app", "app": "instagram"}] and step_res["r1"].get("done") is True
              and step_res["r2"].get("planner") == "rule" and step_res["r2"].get("actions") == [{"type": "scroll", "dir": "down"}] and step_res["r2"].get("done") is False
              and step_res["r3"].get("done") is True and "Ho gaya" in step_res["r3"].get("say", "")
              and step_res["c1"].get("needs_confirm") is True and "Send" in step_res["c1"].get("confirm_text", "")
              and step_res["g1"].get("planner") == "guard" and step_res["g1"].get("done") is True and not step_res["g1"].get("actions"),
              str(step_res)[:600])
        smart = phone_page.evaluate("""async () => { const t = localStorage.getItem('deepToken')||'';
          const post = async (b) => (await fetch('/api/agent/step', {method:'POST', headers:{'Content-Type':'application/json','X-Deep-Token':t}, body: JSON.stringify(b)})).json();
          const g1 = 'Settings kholo aur Network & internet tap karo';
          const f0 = await post({session:'e2e-smart-1', goal:g1, step:0, screen:[1080,2400], tree:{pkg:'com.deep.phone', nodes:[]}});
          const f1 = await post({session:'e2e-smart-1', goal:g1, step:1, screen:[1080,2400], tree:{pkg:'com.android.settings', nodes:[{t:'Network & internet', d:'Network & internet', b:[0,300,1080,460], cl:true}]}});
          const u1 = await post({session:'e2e-smart-2', goal:'YouTube par lofi songs search karo', step:0, screen:[1080,2400], tree:{pkg:'com.instagram.android', nodes:[]}});
          const ig = {pkg:'com.instagram.android', nodes:[{t:'Tech reel', id:'caption'}, {t:'', d:'Like', id:'like', cl:true}]};
          const r0 = await post({session:'e2e-smart-3', goal:'reels chalao 2 baar like karo', step:0, screen:[1080,2400], tree:ig});
          return {f0:f0, f1:f1, u1:u1, r0:r0}; }""")
        check("Live phone agent smart flows: 2-step compound (open app → tap text), YouTube search deep link, reels like autopilot",
              smart["f0"].get("actions") == [{"type": "open_app", "app": "settings"}] and smart["f0"].get("done") is False
              and smart["f1"].get("actions") == [{"type": "tap_text", "text": "Network & internet"}] and smart["f1"].get("done") is True
              and smart["u1"].get("actions") == [{"type": "open_url", "url": "https://www.youtube.com/results?search_query=lofi+songs"}]
              and smart["u1"].get("done") is True and smart["r0"].get("actions") == [{"type": "tap_text", "text": "Like"}]
              and smart["r0"].get("done") is False and smart["r0"].get("pause_ms") == 350, str(smart)[:600])
        phone_page.evaluate("""async () => { const t = localStorage.getItem('deepToken')||'';
          await fetch('/api/agent/status', {method:'POST', headers:{'Content-Type':'application/json','X-Deep-Token':t}, body: JSON.stringify({state:'acting', goal:'reels chalao 2 baar', steps:1, session:'e2e-agent-2', planner:'rule', device:{model:'E2E Phone', android:'15', app_version:'0.38.0'}, log:[{ts:'e2e', text:'✓ scroll down'}]})}); }""")
        page.evaluate("() => refresh()")
        page.wait_for_function("() => { const el=document.getElementById('androidAgentBox'); return el && el.innerText.includes('E2E Phone') && el.innerText.includes('reels chalao 2 baar'); }", timeout=12000)
        agent_box = page.evaluate("""() => ({txt: document.getElementById('androidAgentBox').innerText, ag: ((DATA.remote||{}).phone||{}).agent||{}})""")
        check("Dashboard Phone tab Android agent card shows live phone status (connected, state, goal, device, recent)",
              "phone connected" in agent_box["txt"] and "acting" in agent_box["txt"] and "reels chalao 2 baar" in agent_box["txt"]
              and "E2E Phone" in agent_box["txt"] and "✓ scroll down" in agent_box["txt"]
              and agent_box["ag"].get("state") == "acting" and agent_box["ag"].get("connected") is True
              and len(agent_box["ag"].get("activity") or []) >= 2, str(agent_box)[:500])
        phone_page.evaluate("""async () => { const t = localStorage.getItem('deepToken')||'';
          await fetch('/api/agent/status', {method:'POST', headers:{'Content-Type':'application/json','X-Deep-Token':t}, body: JSON.stringify({state:'idle', goal:'', steps:0, planner:'', session:'', device:{model:'', android:'', app_version:''}, log:[{ts:'e2e', text:'E2E cleanup — agent idle'}]})}); }""")
        page.evaluate("() => refresh()")
        phone_page.close()

        # Mobile viewport smoke (no horizontal overflow of the header)
        page.set_viewport_size({"width": 390, "height": 800})
        page.wait_for_timeout(300)
        nav_scroll = page.evaluate("() => { const n = document.getElementById('tabs'); return n.scrollWidth > n.clientWidth && getComputedStyle(n).overflowX === 'auto'; }")
        page.set_viewport_size({"width": 1366, "height": 900})
        check("mobile layout scrolls tabs horizontally", bool(nav_scroll))

        # Console errors (ignore network aborts caused by deleting the fake token / closing)
        real_errors = [e for e in errors if "Failed to load resource" not in e]
        check("no console errors during E2E", not real_errors, "; ".join(real_errors[:3]))
        browser.close()

    print(f"\nE2E RESULT: {'PASS' if not FAIL else 'FAIL'} ({len(PASS)} passed, {len(FAIL)} failed)")
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
