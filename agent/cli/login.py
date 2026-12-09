"""Interactive login flow for job portals.

Opens a real, visible browser window so the user can log in manually
(email/password, Google OAuth, SMS code — anything the site requires).
Once the user confirms, saves the session cookies to disk.
Subsequent runs load those cookies and skip the login entirely.

Usage:
  ./run.sh login linkedin
  ./run.sh login indeed
  ./run.sh login computrabajo
  ./run.sh login status
  ./run.sh login clear linkedin
"""
from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path

log = logging.getLogger("agent.cli.login")

_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT))

from agent.core.config import config
from agent.storage.sessions import SessionManager, SUPPORTED

# Landing pages to navigate to after login so we can verify authentication
_LANDING = {
    "linkedin":    "https://www.linkedin.com/feed/",
    "indeed":      "https://co.indeed.com/myjobs",
    "computrabajo": "https://www.computrabajo.com.co/candidato/",
}

# Login pages to open in the browser
_LOGIN_PAGE = {
    "linkedin":    "https://www.linkedin.com/login",
    "indeed":      "https://co.indeed.com/account/login",
    "computrabajo": "https://www.computrabajo.com.co/login",
}


async def cmd_login(platform: str) -> None:
    platform = platform.lower()
    if platform not in SUPPORTED:
        print(f"Unknown platform '{platform}'. Supported: {', '.join(SUPPORTED)}")
        return

    sessions = SessionManager(config.db_path.parent / "sessions")

    print(f"\n{'─'*55}")
    print(f"  Session login — {platform.upper()}")
    print(f"{'─'*55}")
    print(f"  A browser window will open on the {platform} login page.")
    print("  Log in however you like — email/password, Google,")
    print("  SMS code, or anything else the site asks for.")
    print("  When you're fully logged in and see your dashboard,")
    print("  come back here and press ENTER.")
    print(f"{'─'*55}\n")

    input("  Press ENTER to open the browser… ")

    from playwright.async_api import async_playwright

    async with async_playwright() as pw:
        # Always use a headed browser for manual login
        browser = await pw.chromium.launch(
            headless=False,
            args=["--disable-blink-features=AutomationControlled"],
        )

        # Restore any existing session so the user starts from a known state
        existing = sessions.load_storage_state(platform)
        ctx_kwargs: dict = {
            "viewport": {"width": 1280, "height": 800},
            "user_agent": (
                "Mozilla/5.0 (X11; Linux x86_64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
        }
        if existing:
            ctx_kwargs["storage_state"] = existing
            print("  (Loaded previous session — you may already be logged in.)\n")

        context = await browser.new_context(**ctx_kwargs)
        await context.add_init_script(
            "Object.defineProperty(navigator, 'webdriver', {get: () => undefined})"
        )
        page = await context.new_page()
        await page.goto(_LOGIN_PAGE[platform], wait_until="domcontentloaded")

        print(f"  Browser open → {_LOGIN_PAGE[platform]}")
        print("  Log in now. Press ENTER here when you're done.\n")

        # Wait for the user to finish logging in
        await asyncio.get_event_loop().run_in_executor(None, input, "  Press ENTER when logged in… ")

        # Navigate to the landing page to confirm authentication
        print(f"\n  Verifying session on {_LANDING[platform]} …")
        await page.goto(_LANDING[platform], wait_until="domcontentloaded")
        await asyncio.sleep(2)
        current_url = page.url

        login_indicators = ["login", "signin", "sign-in", "authwall", "acceso", "account/login"]
        still_on_login = any(ind in current_url.lower() for ind in login_indicators)

        if still_on_login:
            print(f"\n  ✗ Looks like you're not logged in yet (URL: {current_url})")
            print("    Session was NOT saved. Try again with ./run.sh login " + platform)
            await browser.close()
            return

        # Save session
        state = await context.storage_state()
        sessions.save_storage_state(platform, state)
        await browser.close()

    info = sessions.session_info(platform)
    saved_at = info.get("saved_at", "")[:19] if info.get("saved_at") else "just now"
    print(f"\n  ✓ Session saved for {platform} ({saved_at})")
    print(f"    File: {sessions.session_path(platform)}")
    print(f"    The agent will use this session automatically.\n")
    print(f"  When this session expires, run:  ./run.sh login {platform}\n")


async def cmd_login_status() -> None:
    sessions = SessionManager(config.db_path.parent / "sessions")
    print("\n  Saved sessions:")
    print(f"  {'Platform':15} {'Status':10} {'Saved at'}")
    print(f"  {'─'*50}")
    for info in sessions.all_sessions():
        platform = info["platform"]
        status = info["status"]
        saved_at = info.get("saved_at", "—")[:19] if info.get("saved_at") else "—"
        icon = "✓" if "saved" in status else "✗"
        print(f"  {icon} {platform:14} {status:20} {saved_at}")
    print()


async def cmd_login_clear(platform: str) -> None:
    platform = platform.lower()
    if platform not in SUPPORTED:
        print(f"Unknown platform '{platform}'. Supported: {', '.join(SUPPORTED)}")
        return
    sessions = SessionManager(config.db_path.parent / "sessions")
    deleted = sessions.delete_session(platform)
    if deleted:
        print(f"  ✓ Session cleared for {platform}")
    else:
        print(f"  No session found for {platform}")
