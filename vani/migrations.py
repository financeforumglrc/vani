"""Versioned local data migrations (run automatically when Deep starts; safe to run repeatedly).

Each migration is (version, name, fn). Applied ones are recorded in %LOCALAPPDATA%\\Vani\\migrations.json, so a
migration never runs twice on the same PC. Unknown/newer future markers are kept. Failures are logged and do
not block Deep from starting.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from .vault import data_dir

STATE_FILE = data_dir() / "migrations.json"


def _data_dirs() -> None:
    d = data_dir()
    for sub in ("coding", "meetings", "documents", "career", "reports", "recordings", "projects", "vision",
                "audit", "sync", "plugins", "notes", "projects"):
        (d / sub).mkdir(parents=True, exist_ok=True)


def _second_brain_schema() -> None:
    try:
        from . import second_brain
        con = second_brain._connect()
        try:
            con.execute("CREATE TABLE IF NOT EXISTS migrations_ping (ts REAL)")
            con.commit()
        finally:
            con.close()
    except Exception as e:
        print(f"[migrations] second_brain: {e}")


def _project_brain_schema() -> None:
    try:
        from . import project_brain
        project_brain._connect().close()
    except Exception as e:
        print(f"[migrations] project_brain: {e}")


def _trust_audit_schema() -> None:
    try:
        from . import trust
        if trust.AUDIT.exists():
            trust._connect().close()
    except Exception as e:
        print(f"[migrations] trust audit: {e}")


def _jobs_schema() -> None:
    try:
        from . import career
        career._connect().close()
    except Exception as e:
        print(f"[migrations] jobs: {e}")


def _map_legacy_aliases() -> None:
    """0.10/0.11 had nothing to rename; placeholder keeps the versioned chain extensible."""
    return None


DEFAULT_MIGRATIONS: list[tuple[str, str, callable]] = [
    ("0.12.0", "create data folders for new features", _data_dirs),
    ("0.12.0", "second brain schema check", _second_brain_schema),
    ("0.12.0", "project brain schema", _project_brain_schema),
    ("0.12.0", "trust audit schema", _trust_audit_schema),
    ("0.12.0", "job tracker schema", _jobs_schema),
    ("0.12.0", "legacy alias compatibility pass", _map_legacy_aliases),
]


def load_state(state_file=None) -> dict:
    p = Path(state_file) if state_file else STATE_FILE
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(d, dict) and isinstance(d.get("applied"), list):
            return d
    except Exception:
        pass
    return {"applied": []}


def _save_state(state: dict, state_file=None) -> None:
    p = Path(state_file) if state_file else STATE_FILE
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def run(migrations=None, state_file=None) -> list[str]:
    """Apply pending migrations. Returns names applied in this run (empty when up to date)."""
    items = list(DEFAULT_MIGRATIONS if migrations is None else migrations)
    state = load_state(state_file)
    done = {f"{a.get('version')}:{a.get('name')}" for a in state["applied"] if isinstance(a, dict)}
    applied_now: list[str] = []
    for item in items:
        version, name, fn = item
        key = f"{version}:{name}"
        if key in done:
            continue
        try:
            fn()
            state["applied"].append({"version": version, "name": name, "applied_at": time.strftime("%Y-%m-%d %H:%M:%S")})
            done.add(key)
            applied_now.append(f"{version} {name}")
        except Exception as e:
            print(f"[migrations] {key} failed: {type(e).__name__}: {str(e)[:140]}")
    state["version"] = state["applied"][-1]["version"] if state["applied"] else ""
    try:
        _save_state(state, state_file)
    except OSError as e:
        print(f"[migrations] could not save state: {e}")
    return applied_now


def status_text(state_file=None) -> str:
    st = load_state(state_file)
    applied = st.get("applied") or []
    if not applied:
        return "No data migrations have run yet."
    return f"{len(applied)} migration(s) applied; latest {applied[-1].get('version')} at {applied[-1].get('applied_at')}."
