"""Job Hunter AI — command-line interface.

Usage:
  ./run.sh run                   Start a full job hunt cycle
  ./run.sh status                Show status of the running/last cycle
  ./run.sh history               Show recent run history
  ./run.sh applications          Show application history
  ./run.sh cancel                Cancel the current run
  ./run.sh check                 Check environment (AI, CV, DB)
  ./run.sh config                Print active configuration (no secrets)
  ./run.sh login <platform>      Save a browser session for a platform
  ./run.sh login status          Show saved session status
  ./run.sh login clear <platform> Delete a saved session
"""
from __future__ import annotations

import asyncio
import json
import logging
import sys
import time
from pathlib import Path

# ── Logging setup ──────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[logging.StreamHandler()],
)
log = logging.getLogger("agent.cli")

# Add project root to path so we can import agent.*
_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT))

from agent.core.config import config
from agent.core.orchestrator import Orchestrator
from agent.storage.database import Database

# ── Shared state (in-process for single-process mode) ─────────────────────────
_orchestrator: Orchestrator | None = None
_db: Database | None = None


async def _get_db() -> Database:
    global _db
    if _db is None:
        _db = Database(config.db_path)
        await _db.connect()
    return _db


async def cmd_check() -> None:
    """Verify environment: AI endpoint, CV file, database, sessions."""
    print("\n=== Environment Check ===")

    # AI
    from agent.ai.qwen_client import QwenClient
    ai = QwenClient(base_url=config.ai_base_url, model=config.ai_model)
    ai_ok = await ai.health_check()
    _ok("AI (LM Studio / Qwen3.5)", ai_ok, f"endpoint: {config.ai_base_url}, model: {config.ai_model}")

    # CV
    from agent.cv.extractor import find_cv, extract_cv
    cv_path = find_cv()
    cv_ok = cv_path is not None
    _ok("CV file", cv_ok, str(cv_path) if cv_path else "not found — place cv.docx/cv.pdf in cv/")
    if cv_ok:
        try:
            cv = extract_cv(cv_path)
            print(f"   CV format: {cv.format}, sections: {list(cv.sections.keys())}")
            print(f"   CV text length: {len(cv.full_text)} chars")
        except Exception as exc:
            print(f"   CV extraction error: {exc}")

    # DB
    db = await _get_db()
    db_ok = db._db is not None
    _ok("Database", db_ok, str(config.db_path))

    # Sessions
    from agent.storage.sessions import SessionManager, SUPPORTED
    sessions = SessionManager(config.db_path.parent / "sessions")
    print("\nSaved sessions:")
    for info in sessions.all_sessions():
        has = "saved" in info["status"]
        saved_at = info.get("saved_at", "")[:19] if info.get("saved_at") else ""
        detail = f"saved {saved_at}" if has else "not saved — run: ./run.sh login " + info["platform"]
        _ok(info["platform"], has, detail)

    # Credentials summary (no values printed)
    creds = {
        "LinkedIn": bool(config.linkedin_email and config.linkedin_password),
        "Indeed": bool(config.indeed_email and config.indeed_password),
        "Computrabajo": bool(config.computrabajo_email and config.computrabajo_password),
    }
    print("\nEmail/password credentials configured:")
    for platform, has_creds in creds.items():
        _ok(platform, has_creds, "configured" if has_creds else "not set (session login recommended)")

    # Config summary
    print(f"\nSearch positions: {config.search_positions}")
    print(f"Search location:  {config.search_location or '(any)'}")
    print(f"Min match score:  {config.min_match_score}%")
    print(f"Max offers/platform: {config.max_offers_per_platform}")
    print(f"Headless:         {config.headless}")
    print(f"Dry run:          {config.dry_run}")
    print()


async def cmd_run() -> None:
    global _orchestrator
    db = await _get_db()
    _orchestrator = Orchestrator(config, db)
    state = _orchestrator.start()
    print(f"\n▶  Run started — ID: {state.run_id}")
    print("   Press Ctrl+C to cancel.\n")

    tick = 0
    try:
        while _orchestrator.is_running:
            s = state.to_dict()
            spinner = "|/-\\"[tick % 4]
            tick += 1
            activity = f"{spinner} {s['current_action']} ({s['current_action_elapsed']}s)"
            if s["current_offer"]:
                activity += f" · {s['current_offer']}"
            print(
                f"\r  Phase: {s['phase']:20s} | Found: {s['total_found']:3d} | "
                f"Analysed: {s['total_analyzed']:3d} | Submitted: {s['total_submitted']:3d} | "
                f"Failed: {s['total_failed']:3d} | {activity[:100]:100s}",
                end="",
                flush=True,
            )
            await asyncio.sleep(2)
    except (KeyboardInterrupt, asyncio.CancelledError):
        print("\n\nCancelling run…")
        _orchestrator.cancel()
        await asyncio.sleep(2)

    print()
    _print_report(state.report)


async def cmd_status() -> None:
    global _orchestrator
    if not _orchestrator:
        print("No active run. Use 'run' to start.")
        return
    s = _orchestrator.state
    if not s:
        print("No run state available.")
        return
    print(json.dumps(s.to_dict(), indent=2, default=str))


async def cmd_history() -> None:
    db = await _get_db()
    reports = await db.list_reports(limit=10)
    if not reports:
        print("No run history found.")
        return
    print(f"\n{'Run ID':14} {'Started':22} {'Phase':12} Found  OK  Fail")
    print("-" * 70)
    for r in reports:
        finished = r.get("finished_at") or "running"
        if isinstance(finished, str) and len(finished) > 19:
            finished = finished[:19]
        print(
            f"{r['run_id']:14} {r['started_at'][:19]:22} "
            f"{'done':12} {r['total_found']:5} "
            f"{r['total_submitted']:4} {r['total_failed']:4}"
        )
    print()


async def cmd_applications() -> None:
    db = await _get_db()
    apps = await db.list_applications()
    if not apps:
        print("No application history found.")
        return
    from agent.core.models import Application
    print(f"\n{'ID':14} {'Platform':14} {'Status':18} {'Created':22} CV")
    print("-" * 90)
    for app in apps:
        cv_name = Path(app.cv_path).name if app.cv_path else "—"
        print(
            f"{app.id:14} {app.platform.value:14} {app.status.value:18} "
            f"{app.created_at.isoformat()[:19]:22} {cv_name}"
        )
    print()


async def cmd_cancel() -> None:
    global _orchestrator
    if not _orchestrator or not _orchestrator.is_running:
        print("No active run to cancel.")
        return
    _orchestrator.cancel()
    print("Cancellation requested.")


async def cmd_config() -> None:
    print("\n=== Active Configuration ===")
    print(f"AI endpoint:      {config.ai_base_url}")
    print(f"AI model:         {config.ai_model}")
    print(f"Positions:        {config.search_positions}")
    print(f"Location:         {config.search_location or '(any)'}")
    print(f"Min match score:  {config.min_match_score}%")
    print(f"Max offers/pltf:  {config.max_offers_per_platform}")
    pref_keys = ", ".join(config.application_preferences) or "none (AI may infer preference answers)"
    print(f"Screening prefs:  {pref_keys}")
    print(f"Headless:         {config.headless}")
    print(f"Dry run:          {config.dry_run}")
    print(f"Concurrent scpr.: {config.concurrent_scrapers}")
    print(f"CV output:        {config.cv_output_dir}")
    print(f"Database:         {config.db_path}")
    print(f"Log dir:          {config.log_dir}")
    print()


# ── Helpers ────────────────────────────────────────────────────────────────────

def _ok(label: str, success: bool, detail: str = "") -> None:
    icon = "✓" if success else "✗"
    suffix = f"  ({detail})" if detail else ""
    print(f"  {icon} {label}{suffix}")


def _print_report(report) -> None:
    print("\n════════════════════ Run Report ════════════════════")
    print(f"  Run ID:          {report.run_id}")
    print(f"  Started:         {report.started_at.isoformat()[:19]}")
    fin = report.finished_at.isoformat()[:19] if report.finished_at else "—"
    print(f"  Finished:        {fin}")
    print(f"  Offers found:    {report.total_found}")
    print(f"  Offers analysed: {report.total_analyzed}")
    print(f"  Eligible:        {report.total_eligible}")
    print(f"  CVs generated:   {report.total_cv_generated}")
    print(f"  Submitted:       {report.total_submitted}")
    print(f"  Failed:          {report.total_failed}")
    print(f"  Skipped:         {report.total_skipped}")
    print(f"  Duplicates:      {report.total_duplicates}")
    if report.errors:
        print(f"  Errors ({len(report.errors)}):")
        for e in report.errors[-5:]:
            print(f"    • {e}")
    print("════════════════════════════════════════════════════\n")


# ── Entry point ────────────────────────────────────────────────────────────────

COMMANDS = {
    "run": cmd_run,
    "status": cmd_status,
    "history": cmd_history,
    "applications": cmd_applications,
    "cancel": cmd_cancel,
    "check": cmd_check,
    "config": cmd_config,
}


def main() -> None:
    args = sys.argv[1:]
    cmd = args[0] if args else "help"

    # Handle the login subcommand tree
    if cmd == "login":
        from agent.cli.login import cmd_login, cmd_login_status, cmd_login_clear
        sub = args[1] if len(args) > 1 else ""
        if not sub or sub == "help":
            print(__doc__)
        elif sub == "status":
            asyncio.run(cmd_login_status())
        elif sub == "clear":
            platform = args[2] if len(args) > 2 else ""
            if not platform:
                print("Usage: ./run.sh login clear <platform>")
            else:
                asyncio.run(cmd_login_clear(platform))
        else:
            asyncio.run(cmd_login(sub))
        return

    if cmd == "help" or cmd not in COMMANDS:
        print(__doc__)
        return
    asyncio.run(COMMANDS[cmd]())


if __name__ == "__main__":
    main()
