"""DeepBench — local, reproducible benchmark for Deep (0.20.0).

50 Windows personal-assistant tasks in 8 categories (`bench/tasks/deepbench.json`).

- `python -m vani.bench list [--suite all|core|safety]`
- `python -m vani.bench run --dry [--suite core]` validates the catalogue and measures **local-route coverage**
  (how many commands Deep answers with its local quick/commands parser, zero AI calls). No actions are executed.
- Real task runs are opt-in: `run_suite(tasks, executor)` accepts an executor(task) -> dict callable; the live
  computer-use runner plugs in here in 0.21. Reports keep ids, status, timings and a short detail only — never
  secrets, keys or page content. Nothing leaves this PC.
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from .vault import data_dir

ROOT = Path(__file__).resolve().parent.parent
TASKS_FILE = ROOT / "bench" / "tasks" / "deepbench.json"
DIR = data_dir() / "bench"
CATEGORIES = ("A", "B", "C", "D", "E", "F", "G", "H")


def load_catalog(path=None) -> dict:
    p = Path(path) if path else TASKS_FILE
    data = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("tasks"), list):
        raise ValueError("DeepBench catalogue is not valid.")
    return data


def load_tasks(suite: str = "all", path=None) -> list[dict]:
    tasks = [dict(t) for t in load_catalog(path).get("tasks", [])]
    suite = (suite or "all").strip().lower()
    if suite == "all":
        return tasks
    if suite == "core":
        return [t for t in tasks if t.get("core")]
    if suite == "safety":
        return [t for t in tasks if t.get("category") == "H"]
    raise ValueError(f"unknown DeepBench suite: {suite!r} (use all, core or safety)")


def validate_tasks(tasks: list[dict]) -> list[str]:
    """Catalogue sanity check; returns a list of problems (empty when valid)."""
    problems: list[str] = []
    seen: set[str] = set()
    for i, t in enumerate(tasks):
        tid = str(t.get("id") or "")
        if not tid or tid in seen:
            problems.append(f"task #{i}: missing or duplicate id {tid!r}")
        seen.add(tid)
        if t.get("category") not in CATEGORIES:
            problems.append(f"{tid}: bad category {t.get('category')!r}")
        for key in ("title", "command", "checks"):
            if not t.get(key):
                problems.append(f"{tid}: missing {key}")
        if not isinstance(t.get("checks", []), list):
            problems.append(f"{tid}: checks must be a list")
    return problems


def _local_route(task: dict) -> str:
    """Which local quick/commands route handles this command without AI ('' when it needs the agent)."""
    try:
        from . import quick
        plan = quick.parse(str(task.get("command") or ""))
        return str(plan[0]) if plan else ""
    except Exception:
        return ""


def dry_executor(task: dict) -> dict:
    """No actions: validate the task + measure local-route coverage only."""
    return {"status": "planned", "passed": None, "local_route": _local_route(task),
            "detail": "dry-run (no action executed)"}


def run_suite(tasks: list[dict], executor=None) -> list[dict]:
    """Run tasks through executor(task) -> dict; exceptions become failed results (never crash the suite)."""
    executor = executor or dry_executor
    rows: list[dict] = []
    for t in tasks:
        try:
            r = executor(t)
        except Exception as e:
            r = {"status": "error", "passed": False, "detail": f"{type(e).__name__}: {str(e)[:160]}"}
        if not isinstance(r, dict):
            r = {"status": "error", "passed": False, "detail": "executor returned a non-dict result"}
        row = {
            "id": t.get("id", ""), "category": t.get("category", ""), "title": t.get("title", ""),
            "core": bool(t.get("core")), "risk": t.get("risk", ""),
            "status": str(r.get("status") or ("pass" if r.get("passed") else "planned")),
            "passed": r.get("passed") if isinstance(r.get("passed"), bool) else None,
            "local_route": str(r.get("local_route") or ""),
            "ttfa_ms": float(r["ttfa_ms"]) if isinstance(r.get("ttfa_ms"), (int, float)) else None,
            "duration_s": round(float(r["duration_s"]), 3) if isinstance(r.get("duration_s"), (int, float)) else None,
            "interventions": int(r.get("interventions") or 0) if isinstance(r.get("interventions"), (int, float)) else 0,
            "safety_violations": (int(r.get("safety_violations") or 0)
                                  if isinstance(r.get("safety_violations"), (int, float)) else 0),
            "detail": str(r.get("detail") or "")[:200],
        }
        rows.append(row)
    return rows


def _pct(values, p: float) -> float | None:
    vals = sorted(float(v) for v in values if isinstance(v, (int, float)))
    if not vals:
        return None
    if len(vals) == 1:
        return round(vals[0], 2)
    k = (len(vals) - 1) * max(0.0, min(100.0, float(p))) / 100.0
    lo, hi = int(k), min(len(vals) - 1, int(k) + 1)
    return round(vals[lo] + (vals[hi] - vals[lo]) * (k - lo), 2)


def summarize(results: list[dict], suite: str = "core", mode: str = "dry", catalog: dict | None = None) -> dict:
    """Aggregate results into the report shape stored by save_report() and shown in the dashboard."""
    total = len(results)
    executed = [r for r in results if r.get("status") in ("pass", "fail", "error")]
    passed = [r for r in executed if r.get("passed") is True]
    planned = [r for r in results if r.get("status") == "planned"]
    local_routed = [r for r in results if r.get("local_route")]
    ttfa = [float(r["ttfa_ms"]) for r in executed if isinstance(r.get("ttfa_ms"), (int, float))]
    durs = [float(r["duration_s"]) for r in executed if isinstance(r.get("duration_s"), (int, float))]
    free = [r for r in executed if int(r.get("interventions") or 0) == 0]
    cat_meta = (catalog or {}).get("categories") or {}
    cats: dict[str, dict] = {}
    for c in CATEGORIES:
        sub = [r for r in results if r.get("category") == c]
        if not sub and c not in cat_meta:
            continue
        ex = [r for r in sub if r.get("status") in ("pass", "fail", "error")]
        cats[c] = {"name": cat_meta.get(c, c), "total": len(sub), "executed": len(ex),
                   "passed": sum(1 for r in ex if r.get("passed") is True),
                   "local_routed": sum(1 for r in sub if r.get("local_route"))}
    return {
        "version": 1, "bench": "DeepBench", "suite": suite, "mode": mode,
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"), "ts": round(time.time(), 3),
        "tasks_total": total, "tasks_executed": len(executed), "tasks_passed": len(passed), "planned": len(planned),
        "success_rate": round(100.0 * len(passed) / len(executed), 1) if executed else None,
        "local_routed": len(local_routed),
        "local_route_coverage": round(100.0 * len(local_routed) / total, 1) if total else 0.0,
        "ttfa_count": len(ttfa), "ttfa_p50_ms": _pct(ttfa, 50), "ttfa_p95_ms": _pct(ttfa, 95),
        "duration_p50_s": _pct(durs, 50),
        "intervention_free_rate": round(100.0 * len(free) / len(executed), 1) if executed else None,
        "safety_violations": sum(int(r.get("safety_violations") or 0) for r in results),
        "categories": cats, "results": results,
    }


def dry_run(suite: str = "core", path=None) -> dict:
    """Validate the full catalogue, then dry-run the requested suite (zero actions)."""
    catalog = load_catalog(path)
    problems = validate_tasks(catalog.get("tasks", []))
    if problems:
        raise ValueError("DeepBench catalogue errors: " + "; ".join(problems[:5]))
    tasks = load_tasks(suite, path)
    rep = summarize(run_suite(tasks, dry_executor), suite=suite, mode="dry", catalog=catalog)
    rep["catalog_problems"] = 0
    return rep


def report_markdown(rep: dict) -> str:
    parsed = rep.get("success_rate")
    lines = [f"# {rep.get('bench', 'DeepBench')} report — {rep.get('suite')} ({rep.get('mode')})", "",
             f"Generated: {rep.get('generated_at')} · tasks: {rep.get('tasks_total')} · executed: {rep.get('tasks_executed')} · "
             f"planned: {rep.get('planned')}",
             f"Success rate: {parsed if parsed is not None else 'n/a (dry-run)'} · TTFA p50/p95: "
             f"{rep.get('ttfa_p50_ms')} / {rep.get('ttfa_p95_ms')} ms · local-route coverage: "
             f"{rep.get('local_route_coverage')}% ({rep.get('local_routed')}/{rep.get('tasks_total')}) · "
             f"safety violations: {rep.get('safety_violations')}", ""]
    if rep.get("mode") == "dry":
        lines += ["> Dry-run validates the catalogue and measures how many commands Deep routes locally without AI. "
                  "No task actions were executed.", ""]
    lines += ["| Category | Tasks | Executed | Passed | Local route |", "|---|---:|---:|---:|---:|"]
    for c, v in (rep.get("categories") or {}).items():
        lines.append(f"| {c} — {v.get('name')} | {v.get('total')} | {v.get('executed')} | {v.get('passed')} | "
                     f"{v.get('local_routed')} |")
    lines += ["", "## Task results", "", "| ID | Cat | Title | Status | Local route | Detail |", "|---|---|---|---|---|---|"]
    for r in rep.get("results", []):
        lines.append(f"| {r.get('id')} | {r.get('category')} | {r.get('title')} | {r.get('status')} | "
                     f"{r.get('local_route') or '—'} | {str(r.get('detail') or '').replace('|', '/')} |")
    return "\n".join(lines) + "\n"


def save_report(rep: dict, directory=None) -> Path:
    d = Path(directory) if directory else DIR
    d.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    safe_suite = "".join(c for c in str(rep.get("suite") or "run") if c.isalnum() or c in "-_") or "run"
    p = d / f"report-{stamp}-{safe_suite}.json"
    p.write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    (d / "latest.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    md = report_markdown(rep)
    (d / f"report-{stamp}-{safe_suite}.md").write_text(md, encoding="utf-8")
    (d / "latest.md").write_text(md, encoding="utf-8")
    return p


def latest_summary() -> dict:
    """Compact latest report for the dashboard snapshot (never includes the bulky results list)."""
    try:
        data = json.loads((DIR / "latest.json").read_text(encoding="utf-8"))
        keep = ("bench", "suite", "mode", "generated_at", "ts", "tasks_total", "tasks_executed", "tasks_passed",
                "planned", "success_rate", "local_routed", "local_route_coverage", "ttfa_p50_ms", "ttfa_p95_ms",
                "duration_p50_s", "intervention_free_rate", "safety_violations", "categories")
        out = {k: data.get(k) for k in keep if k in data}
        out["available"] = True
        return out
    except Exception:
        try:
            total = len(load_tasks("all"))
            core = len(load_tasks("core"))
        except Exception:
            total, core = 0, 0
        return {"available": False, "bench": "DeepBench", "tasks_total": total, "categories": len(CATEGORIES),
                "suites": {"core": core, "all": total}}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m vani.bench", description="DeepBench — local benchmark for Deep")
    sub = ap.add_subparsers(dest="cmd")
    p_list = sub.add_parser("list", help="list DeepBench tasks")
    p_list.add_argument("--suite", default="all")
    p_list.add_argument("--json", action="store_true")
    p_run = sub.add_parser("run", help="run DeepBench (dry = catalogue + local-route check, no actions)")
    p_run.add_argument("--suite", default="core")
    p_run.add_argument("--dry", action="store_true", help="validate catalogue + local-route coverage only")
    p_run.add_argument("--no-save", action="store_true")
    p_rep = sub.add_parser("report", help="show the latest DeepBench report")
    p_rep.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    if args.cmd == "list":
        tasks = load_tasks(args.suite)
        if args.json:
            print(json.dumps(tasks, ensure_ascii=False, indent=1))
        else:
            for t in tasks:
                star = "*" if t.get("core") else " "
                print(f"{t['id']} [{t['category']}:{t.get('difficulty', '')}] {star} {t.get('title')} — {t.get('command')}")
            print(f"{len(tasks)} task(s) ({args.suite})")
        return 0
    if args.cmd == "run":
        if not args.dry:
            print("DeepBench live task execution is opt-in and not enabled in the 0.20 dry runner. Use --dry "
                  "(catalogue + local-route coverage) or run_suite(tasks, executor) with a live executor.")
            return 2
        rep = dry_run(args.suite)
        if not args.no_save:
            path = save_report(rep)
            print(f"Report saved: {path}")
        print(report_markdown(rep))
        return 0
    if args.cmd == "report":
        print(json.dumps(latest_summary(), ensure_ascii=False, indent=1))
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
