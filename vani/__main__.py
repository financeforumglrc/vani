"""Run Deep.

  python -m vani                 tray app (hotkey, speak, Deep acts in Chrome)
  python -m vani --text "..."    run one typed command (testing, no microphone)
  python -m vani --check         check Chrome control and the microphone, no AI key needed
  python -m vani --demo          scripted demo of the overlay and Chrome control, no AI key needed
"""
from __future__ import annotations

import argparse
import sys


def _check() -> int:
    from .browser import Browser
    from .voice import Ears, Mouth

    b = Browser()
    b.start()
    print(b.navigate("example.com"))
    print(b.state())
    b.close()
    print("Chrome control: OK\n")
    Mouth().say("Say something after the beep.", block=True)
    ears = Ears()
    ears.load()
    print(f"Speech model on {ears.device_used}. Speak now…")
    print("Heard:", repr(ears.listen(max_seconds=8)))
    return 0


def _text(command: str) -> int:
    from . import harness
    from .agent import Agent
    from .config import load_config, make_browser, resolve_models

    cfg = resolve_models(load_config())
    agent = Agent(make_browser(cfg), cfg.api_key, cfg.model, cfg.base_url, cfg.max_steps,
                  confirm=lambda q: input(f"{q} [y/N] ").strip().lower().startswith("y"),
                  confirm_risky=cfg.confirm_risky, backup=cfg.backup, fallbacks=cfg.fallbacks, smart=cfg.smart,
                  reply_language=getattr(cfg, "reply_language", "auto"))
    print("Deep:", harness.run(agent, command))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(prog="vani")
    ap.add_argument("--text", help="run one typed command instead of the tray app")
    ap.add_argument("--check", action="store_true", help="check Chrome and microphone")
    ap.add_argument("--demo", action="store_true", help="scripted demo of the overlay and Chrome control")
    ap.add_argument("--doctor", action="store_true", help="health check: keys, modules, bridge, mic, camera, disk, plugins")
    ap.add_argument("--live", action="store_true", help="with --doctor: also test webcam and provider model lists")
    ap.add_argument("--benchmark", action="store_true", help="run the offline self-benchmark suite")
    ap.add_argument("--version", action="store_true", help="print Deep's version")
    ap.add_argument("--wait-for-previous", action="store_true", help=argparse.SUPPRESS)  # restart from Settings
    ap.add_argument("--schedule-once", action="store_true",
                    help="run any due Auto Research schedules once and exit (used by Windows Task Scheduler)")
    ap.add_argument("--supervise", action="store_true", help="keep Deep running; restart her if she stops")
    ap.add_argument("--settings", choices=["opencode", "current"], nargs="?", const="current",
                    help="Open Settings before starting the voice listener")
    args = ap.parse_args()
    if args.schedule_once:  # 0.46.0: Task Scheduler entry — same atomic claim_due store, no tray app needed
        try:
            from .config import load_config
            load_config()
        except Exception:
            pass
        from . import taskrunner
        results = taskrunner.run_due_now()
        print(f"[schedule-once] ran {len(results)} schedule(s)")
        for r in results:
            print(f"  #{r.get('id')} {r.get('status')}: {r.get('message')}")
        return 0 if all(r.get("ok") for r in results) else 1
    if args.supervise:
        from .supervisor import main as supervise
        return supervise()
    if args.wait_for_previous:
        import time
        time.sleep(2.5)
    if args.demo:
        from .demo import main as demo_main
        return demo_main()
    if args.check:
        return _check()
    if args.version:
        from . import __version__
        print(__version__)
        return 0
    if args.doctor:
        from . import health
        print(health.doctor_text(live=bool(args.live)))
        return 0
    if args.benchmark:
        from . import features, health
        if not features.on("benchmark"):
            print("Self-benchmark is off in Settings → Features.")
            return 1
        res = health.run_benchmark()
        print(res.get("error") or health.benchmark_text())
        return 0 if not res.get("error") else 1
    if args.text:
        return _text(args.text)
    from .app import main as tray_main
    return tray_main(args.settings)


if __name__ == "__main__":
    sys.exit(main())
