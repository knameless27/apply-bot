"""Base scraper interface and shared browser utilities using Playwright."""
from __future__ import annotations

import asyncio
import logging
from abc import ABC, abstractmethod
from typing import Optional

from playwright.async_api import Browser, BrowserContext, Page, Playwright, async_playwright

from agent.core.models import JobOffer, Platform

log = logging.getLogger(__name__)


class BaseScraper(ABC):
    """Abstract base for all job portal scrapers.

    Each scraper gets its own isolated browser context so scrapers run
    concurrently without interfering with each other or the user's desktop.

    If a storage_state dict is provided (loaded from a saved session file),
    the browser context starts already authenticated — no login step needed.
    """

    platform: Platform
    name: str

    def __init__(self, headless: bool = True) -> None:
        self.headless = headless
        self._playwright: Optional[Playwright] = None
        self._browser: Optional[Browser] = None
        self._context: Optional[BrowserContext] = None

    async def start(self, storage_state: Optional[dict] = None) -> None:
        """Launch browser. Pass storage_state to restore a saved session."""
        self._playwright = await async_playwright().start()
        self._browser = await self._playwright.chromium.launch(
            headless=self.headless,
            args=[
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--disable-blink-features=AutomationControlled",
            ],
        )

        context_kwargs: dict = {
            "user_agent": (
                "Mozilla/5.0 (X11; Linux x86_64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
            "viewport": {"width": 1280, "height": 800},
            "locale": "es-CO",
        }
        if storage_state:
            context_kwargs["storage_state"] = storage_state

        self._context = await self._browser.new_context(**context_kwargs)
        await self._context.add_init_script(
            "Object.defineProperty(navigator, 'webdriver', {get: () => undefined})"
        )

    async def stop(self) -> None:
        if self._context:
            await self._context.close()
        if self._browser:
            await self._browser.close()
        if self._playwright:
            await self._playwright.stop()

    async def save_session(self) -> dict:
        """Dump current cookies + localStorage to a dict for persistence."""
        assert self._context, "Scraper not started"
        return await self._context.storage_state()

    async def new_page(self) -> Page:
        assert self._context, "Call start() first"
        return await self._context.new_page()

    @abstractmethod
    async def login(self, email: str, password: str) -> bool:
        """Authenticate with email/password. Returns True on success."""

    async def verify_session(self) -> bool:
        """Check whether a restored session is still valid.

        Default implementation just returns True (subclasses override).
        """
        return True

    @abstractmethod
    async def search_offers(
        self, position: str, location: str = "", max_results: int = 20
    ) -> list[JobOffer]:
        """Search job offers and return raw offers without descriptions."""

    @abstractmethod
    async def fetch_description(self, offer: JobOffer, page: Page) -> str:
        """Fetch and return the full job description for an offer."""

    @abstractmethod
    async def apply(self, offer: JobOffer, cv_path: str, page: Page) -> dict:
        """
        Attempt to apply to a job offer.

        Returns a dict:
          {"success": bool, "message": str, "needs_manual": bool}

        If a CAPTCHA, MFA, or identity check is detected, return
        needs_manual=True and do NOT attempt to bypass it.
        """

    # ── Shared helpers ─────────────────────────────────────────────────────────

    async def _safe_click(self, page: Page, selector: str, timeout: int = 5000) -> bool:
        try:
            await page.wait_for_selector(selector, timeout=timeout)
            await page.click(selector)
            return True
        except Exception:
            return False

    async def _safe_fill(self, page: Page, selector: str, value: str, timeout: int = 5000) -> bool:
        try:
            await page.wait_for_selector(selector, timeout=timeout)
            await page.fill(selector, value)
            return True
        except Exception:
            return False

    def _detect_captcha(self, content: str) -> bool:
        """Detect a real CAPTCHA challenge — not just the word in page source.

        LinkedIn (and others) embed reCAPTCHA v3 config in every page's JS bundle.
        That is not a challenge — it's silent. We only flag actual visible challenges:
        dedicated challenge pages, hCaptcha iframes, or Cloudflare interstitials.
        """
        lower = content.lower()

        # Cloudflare / generic challenge pages (usually very short HTML)
        if len(content) < 15_000:
            if "checking your browser" in lower:
                return True
            if "enable javascript and cookies" in lower:
                return True

        # hCaptcha iframe present (always a visible challenge)
        if 'src="https://newassets.hcaptcha.com' in lower:
            return True
        if "hcaptcha.com/captcha" in lower:
            return True

        # LinkedIn-specific challenge page (not the jobs page)
        if "www.linkedin.com/checkpoint/challenge" in lower:
            return True

        # Explicit "prove you're human" UI text — not buried in JS
        if "<title" in lower:
            title_start = lower.find("<title")
            title_end = lower.find("</title>", title_start)
            title = lower[title_start:title_end]
            if any(p in title for p in ["captcha", "are you a robot", "security check", "verificación"]):
                return True

        return False

    def _detect_mfa(self, url: str, content: str) -> bool:
        """Detect a post-login verification checkpoint (SMS, email code, etc.)."""
        url_lower = url.lower()
        # Only flag actual checkpoint/challenge URLs, not regular pages
        # that happen to contain the word "verify" in their content
        mfa_url_patterns = [
            "checkpoint/challenge",
            "checkpoint/lg",
            "auth/challenge",
            "/challenge/",
            "account/login/verification",
            "signin/challenge",
        ]
        return any(p in url_lower for p in mfa_url_patterns)
