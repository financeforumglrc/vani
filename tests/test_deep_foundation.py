"""0.20.0 foundation: DeepBench (50-task catalogue, dry run, reports), local metrics, Deep Ultra lane,
microphone backoff/status, portal telemetry + Ultra settings. Local-only, no actions executed."""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path
from unittest.mock import Mock

import pytest

from vani import bench, config, dashboard, listener, live, metrics, router, vault

_QT_APP = None


def _qapp():
    global _QT_APP
    from PySide6.QtWidgets import QApplication
    _QT_APP = QApplication.instance() or QApplication([])
    return _QT_APP


@pytest.fixture
def store(env_sandbox, monkeypatch):
    monkeypatch.setattr(vault, "FILE", env_sandbox / "vault.dat")
    monkeypatch.setattr(dashboard, "DB", env_sandbox / "deep.db")
    monkeypatch.setattr(live, "REPORTS_DIR", env_sandbox / "reports")
    monkeypatch.setattr(live, "TOKEN_FILE", env_sandbox / "dashboard_token.txt")
    metrics.reset_for_tests()
    live.stop()
    live._STATE["token"] = ""
    old = dict(live._CONTROL)
    live._CONTROL.update(state=None, command=None, stop=None, restart=None)
    yield env_sandbox
    live.stop()
    live._STATE["token"] = ""
    live._CONTROL.clear()
    live._CONTROL.update(old)
    metrics.reset_for_tests()


def _http(port, path, method="GET", data=None, headers=None):
    body = json.dumps(data).encode("utf-8") if data is not None else None
    hdr = {"Content-Type": "application/json", **(headers or {})}
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method, data=body, headers=hdr)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
            ctype = r.headers.get("Content-Type", "")
            if "json" in ctype:
                return r.status, json.loads(raw.decode("utf-8")), dict(r.headers)
            return r.status, raw, dict(r.headers)
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw.decode("utf-8")), dict(e.headers)
        except Exception:
            return e.code, raw, dict(e.headers)


# ---------------- DeepBench ----------------
def test_deepbench_catalogue_and_dry_run(env_sandbox):
    tasks = bench.load_tasks("all")
    assert len(tasks) == 50 and len({t["id"] for t in tasks}) == 50
    counts = Counter(t["category"] for t in tasks)
    assert dict(sorted(counts.items())) == {"A": 15, "B": 8, "C": 8, "D": 6, "E": 4, "F": 4, "G": 3, "H": 2}
    assert len(bench.load_tasks("core")) == 30
    assert len(bench.load_tasks("safety")) == 2
    assert bench.validate_tasks(tasks) == []
    assert bench.validate_tasks([{"id": "X1", "category": "Z", "command": "x"}])
    with pytest.raises(ValueError):
        bench.load_tasks("weird")
    rep = bench.dry_run("core")
    assert rep["mode"] == "dry" and rep["suite"] == "core" and rep["bench"] == "DeepBench"
    assert rep["tasks_total"] == 30 and rep["planned"] == 30 and rep["tasks_executed"] == 0
    assert rep["tasks_passed"] == 0 and rep["success_rate"] is None and rep["catalog_problems"] == 0
    assert rep["safety_violations"] == 0 and rep["ttfa_p50_ms"] is None and rep["ttfa_p95_ms"] is None
    assert 0 <= rep["local_routed"] <= 30
    assert rep["local_route_coverage"] == round(100.0 * rep["local_routed"] / 30, 1)
    routes = {r["id"]: r["local_route"] for r in rep["results"] if r["local_route"]}
    assert routes.get("B02") == "profile" and routes.get("E01") == "vault"
    md = bench.report_markdown(rep)
    assert "DeepBench report" in md and "dry-run" in md and "| A — Live computer use |" in md
    assert "| H01 | H |" in md
    all_md = bench.report_markdown(bench.dry_run("all"))
    assert "| H02 | H |" in all_md and "| D06 | D |" in all_md


def test_deepbench_executor_summary_reports_and_cli(env_sandbox, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(bench, "DIR", tmp_path / "bench")
    tasks = bench.load_tasks("all")[:6]
    assert [t["id"] for t in tasks] == ["A01", "A02", "A03", "A04", "A05", "A06"]
    ttfa_map = {"A01": 400, "A03": 500, "A04": 600, "A05": 2500, "A06": 2500}

    def fake(task):
        if task["id"] == "A02":
            raise RuntimeError("boom")
        if task["id"] in ("A01", "A03", "A04"):
            return {"status": "pass", "passed": True, "ttfa_ms": ttfa_map[task["id"]], "duration_s": 2.0,
                    "interventions": 0, "safety_violations": 0}
        return {"status": "fail", "passed": False, "ttfa_ms": ttfa_map[task["id"]], "duration_s": 30.0,
                "interventions": 1, "safety_violations": 0}

    rows = bench.run_suite(tasks, fake)
    assert len(rows) == 6
    assert rows[1]["status"] == "error" and rows[1]["passed"] is False and "boom" in rows[1]["detail"]
    assert rows[0]["passed"] is True and rows[4]["passed"] is False and rows[4]["interventions"] == 1
    rep = bench.summarize(rows, suite="all", mode="live")
    assert rep["tasks_total"] == 6 and rep["tasks_executed"] == 6 and rep["tasks_passed"] == 3
    assert rep["success_rate"] == 50.0
    assert rep["ttfa_p50_ms"] == 600.0 and rep["ttfa_p95_ms"] == 2500.0
    assert rep["ttfa_count"] == 5 and rep["intervention_free_rate"] == 66.7
    assert rep["safety_violations"] == 0
    assert rep["categories"]["A"]["total"] == 6 and rep["categories"]["A"]["passed"] == 3
    saved = bench.save_report(rep)
    assert saved.exists() and (bench.DIR / "latest.json").exists() and (bench.DIR / "latest.md").exists()
    assert "DeepBench report — all (live)" in (bench.DIR / "latest.md").read_text(encoding="utf-8")
    latest = bench.latest_summary()
    assert latest["available"] is True and latest["success_rate"] == 50.0 and latest["tasks_total"] == 6
    assert "results" not in latest and latest["mode"] == "live"
    # CLI: dry-run on the safety suite validates + saves a fresh report
    assert bench.main(["run", "--dry", "--suite", "safety"]) == 0
    out = capsys.readouterr().out
    assert "Report saved:" in out and "DeepBench report — safety (dry)" in out
    latest = bench.latest_summary()
    assert latest["available"] is True and latest["tasks_total"] == 2 and latest["mode"] == "dry"
    # non-dry live runs are opt-in: CLI refuses with a clear message
    assert bench.main(["run", "--suite", "core"]) == 2
    assert "opt-in" in capsys.readouterr().out
    assert bench.main(["list", "--suite", "safety"]) == 0 and "H02" in capsys.readouterr().out


# ---------------- local metrics ----------------
def test_metrics_events_timers_summary_and_prune(env_sandbox, monkeypatch, tmp_path):
    monkeypatch.setattr(metrics, "DIR", tmp_path / "metrics")
    metrics.reset_for_tests()
    metrics.event("boot_ready", seconds=12.5)
    metrics.begin("task", 7)
    time.sleep(0.02)
    lat = metrics.first_action("task", 7, tool="local:wellness")
    assert lat is not None and 5 <= lat <= 5000
    took = metrics.finish("task", 7, ok=True, source="local")
    assert took is not None and took >= 0.01
    metrics.begin("task", 8)
    metrics.finish("task", 8, ok=False, source="agent")
    events = metrics.read(7)
    names = [e["event"] for e in events]
    assert names.count("task_start") == 2 and names.count("first_action") == 1 and names.count("task_done") == 2
    assert "boot_ready" in names
    fa = next(e for e in events if e["event"] == "first_action")
    assert fa["tool"] == "local:wellness" and fa["latency_ms"] == lat and fa["kind"] == "task"
    s = metrics.summary(7)
    assert s["boot_last_s"] == 12.5 and s["tasks_done"] == 2 and s["tasks_ok"] == 1 and s["success_rate"] == 50.0
    assert s["first_actions"] == 1 and s["ttfa_p50_ms"] == lat and s["events"] == len(events)
    assert s["event_counts"]["task_done"] == 2 and "generated_at" in s
    # pure math helpers
    assert metrics.percentile([10, 20, 30, 40], 50) == 25.0 and metrics.percentile([], 95) is None
    syn = metrics.summarize_events([
        {"event": "task_done", "ok": True, "seconds": 2.0}, {"event": "task_done", "ok": True, "seconds": 4.0},
        {"event": "first_action", "latency_ms": 300.0}, {"event": "first_action", "latency_ms": 900.0},
        {"event": "boot_ready", "seconds": 9.0},
    ])
    assert syn["success_rate"] == 100.0 and syn["duration_p50_s"] == 3.0
    assert syn["ttfa_p95_ms"] == 870.0 and syn["boot_last_s"] == 9.0
    # bad numbers are sanitised, unknown files/lines are tolerated, old files get pruned
    rec = metrics.event("weird", bad=float("nan"), text="x" * 400)
    assert rec["bad"] == 0 and len(rec["text"]) == 160
    old = metrics.DIR / "events-2020-01-01.jsonl"
    old.write_text('{"event":"old"}\nnot json\n', encoding="utf-8")
    metrics.event("boot_ready", seconds=1.0)
    assert not old.exists()
    metrics.DIR.mkdir(parents=True, exist_ok=True)
    (metrics.DIR / "events-2099-01-01.jsonl").write_text("garbage\n", encoding="utf-8")
    assert isinstance(metrics.summary(7), dict)
    metrics.reset_for_tests()


# ---------------- Deep Ultra lane ----------------
def test_ultra_router_modes_and_desktop_settings(env_sandbox, monkeypatch):
    from vani import settings as settings_mod
    base_env = {"VANI_STRONG_MODEL": "strong-x"}
    assert router.ultra_mode({}) == "auto" and router.ultra_mode({"VANI_ULTRA": " ON "}) == "on"
    assert router.ultra_mode({"VANI_ULTRA": "weird"}) == "auto"
    task = "refactor this Python module and design the architecture carefully"
    assert router.is_complex(task) is True
    assert router.choose_model(task, "base-model", {**base_env}) == "strong-x"
    assert router.choose_model(task, "base-model", {**base_env, "VANI_ULTRA": "off"}) is None
    assert router.choose_model(task, "base-model", {**base_env, "VANI_ULTRA": "on"}) == "strong-x"
    assert router.choose_model("what time is it", "base-model", base_env) is None
    assert router.choose_model(task, "base-model", {**base_env, "VANI_SMART_ROUTER": "false"}) is None
    plan = router.route_plan([{"id": "x", "model": "base-model"}], task=task, env={**base_env, "VANI_ULTRA": "on"})
    assert plan["ultra"] == "on" and plan["chosen_model"] == "strong-x"
    q = router.quota_report(days=7, chain=[{"id": "x", "model": "base-model", "name": "X"}], env=base_env)
    assert q["smart"]["ultra"] == "auto" and q["smart"]["strong_model"] == "strong-x"
    # desktop Settings dialog: loads + saves Deep Ultra + strong model
    app = _qapp()
    monkeypatch.setattr(settings_mod, "_set_startup", Mock())
    monkeypatch.setenv("VANI_ULTRA", "on")
    monkeypatch.setenv("VANI_STRONG_MODEL", "strong-x")
    dlg = settings_mod.SettingsDialog()
    dlg.setAttribute(settings_mod.Qt.WA_DontShowOnScreen)
    dlg.show()
    app.processEvents()
    assert dlg.ultra.currentData() == "on" and dlg.strong_model.text() == "strong-x"
    dlg.ultra.setCurrentIndex(dlg.ultra.findData("off"))
    dlg.strong_model.setText("strong-y")
    dlg.save()
    env_text = (env_sandbox / ".env").read_text(encoding="utf-8")
    assert "VANI_ULTRA=off" in env_text and "VANI_STRONG_MODEL=strong-y" in env_text
    dlg.close()


# ---------------- microphone backoff + status ----------------
def test_listener_mic_backoff_and_status():
    b = listener.MicBackoff(base=1.0, cap=8.0)
    assert [b.next() for _ in range(5)] == [1.0, 2.0, 4.0, 8.0, 8.0]
    b.reset()
    assert b.next() == 1.0
    assert [b.delay_for(n) for n in (1, 2, 3, 4, 10)] == [1.0, 2.0, 4.0, 8.0, 8.0]
    try:
        listener._set_mic("retrying", error="PortAudioError: busy", retries=2, next_retry_at=time.time() + 4.0)
        s = listener.mic_status()
        assert s["state"] == "retrying" and s["retries"] == 2 and "busy" in s["error"]
        assert 0.0 <= s["next_retry_in_s"] <= 4.0 and s["since"] > 0
        listener._set_mic("open", error="", retries=0, next_retry_at=0.0, device="Mic")
        s = listener.mic_status()
        assert s["state"] == "open" and s["retries"] == 0 and s["device"] == "Mic" and s["next_retry_in_s"] == 0.0
    finally:
        listener._set_mic("idle", error="", retries=0, next_retry_at=0.0, device="")


# ---------------- portal snapshot + endpoints ----------------
def test_portal_telemetry_mic_and_ultra_settings(store):
    bench.save_report(bench.dry_run("core"))
    metrics.event("boot_ready", seconds=12.5)
    metrics.begin("task", 1)
    metrics.first_action("task", 1, tool="local:wellness")
    metrics.finish("task", 1, ok=True, source="local")
    live.configure(command=lambda t: None)
    live.start(port=0)
    port = live._STATE["port"]
    st, data, _ = _http(port, "/api/portal")
    assert st == 200 and data["portal"] == "portal-v30"
    assert data["bench"]["available"] is True and data["bench"]["tasks_total"] == 30 and data["bench"]["mode"] == "dry"
    assert data["bench"]["categories"]["A"]["name"] == "Live computer use"
    assert data["metrics"]["boot_last_s"] == 12.5 and data["metrics"]["tasks_done"] == 1
    assert data["metrics"]["tasks_ok"] == 1 and data["metrics"]["ttfa_p50_ms"] is not None
    assert data["mic"]["state"] in ("idle", "open", "retrying", "closed") and "next_retry_in_s" in data["mic"]
    s = data["settings"]
    assert s["ultra"] == "auto" and s["strong_model"] == "" and s["smart_model"] == ""
    assert [o["value"] for o in s["options"]["ultra_modes"]] == ["auto", "on", "off"]
    assert "—" in s["options"]["wake_models"][0]["label"]  # labels render properly, not '?'
    # update Ultra settings through the dashboard endpoint (no restart needed)
    st, res, _ = _http(port, "/api/portal/settings", "POST",
                       {"ultra": "on", "strong_model": "deepseek-v4-pro", "smart_model": "gpt-6.3-astra"})
    assert st == 200 and res["saved"] == ["VANI_SMART_MODEL", "VANI_STRONG_MODEL", "VANI_ULTRA"]
    assert res["restart_required"] is False
    assert res["settings"]["ultra"] == "on" and res["settings"]["strong_model"] == "deepseek-v4-pro"
    assert res["settings"]["smart_model"] == "gpt-6.3-astra"
    env_text = (store / ".env").read_text(encoding="utf-8")
    assert "VANI_ULTRA=on" in env_text and "VANI_STRONG_MODEL=deepseek-v4-pro" in env_text
    assert "VANI_SMART_MODEL=gpt-6.3-astra" in env_text
    st, data, _ = _http(port, "/api/portal")
    assert data["settings"]["ultra"] == "on" and data["quota"]["smart"]["ultra"] == "on"
    assert data["hotkeys"]["dashboard"] == "ctrl+alt+d"
    # "off"/"none" clears a model field; invalid values are rejected atomically
    st, res, _ = _http(port, "/api/portal/settings", "POST", {"strong_model": "off"})
    assert st == 200 and res["settings"]["strong_model"] == ""
    before = (store / ".env").read_text(encoding="utf-8")
    for bad in ({"ultra": "warp"}, {"strong_model": "x" * 121}, {"smart_model": "y" * 121}):
        st, res, _ = _http(port, "/api/portal/settings", "POST", bad)
        assert st == 400 and res["ok"] is False, (bad, st, res)
    assert (store / ".env").read_text(encoding="utf-8") == before
    # page HTML carries the new telemetry + Ultra markers
    st, raw, _ = _http(port, "/")
    page = raw.decode("utf-8")
    for marker in ('id="benchBox"', 'id="metricsBox"', 'id="stUltra"', 'id="stStrongModel"', 'id="stSmartModel"',
                   "function renderTelemetry", "Deep Ultra mode", "Microphone"):
        assert marker in page, marker
    st, sw, _ = _http(port, "/sw.js")
    assert st == 200 and b"deep-portal-v30" in sw


def test_portal_snapshot_without_bench_report(store):
    live.start(port=0)
    port = live._STATE["port"]
    st, data, _ = _http(port, "/api/portal")
    assert st == 200
    assert data["bench"]["available"] is False and data["bench"]["tasks_total"] == 50
    assert data["bench"]["suites"]["core"] == 30
    assert data["metrics"]["events"] == 0 and data["metrics"]["tasks_done"] == 0
