"""Indeed scraper using Playwright (headless, isolated context).

Indeed aggressively anti-scrapes. This implementation:
- Uses the public HTML search pages (no API).
- Avoids rapid requests (randomised delays).
- Stops and reports if CAPTCHA is detected.
- Attempts Indeed's "Apply on site" / "Apply now" flows.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import random
import re
from typing import Optional
from urllib.parse import quote

from playwright.async_api import Page

from agent.core.models import JobOffer, Platform
from agent.scrapers.base import BaseScraper

log = logging.getLogger(__name__)

INDEED_BASE = "https://co.indeed.com"   # Colombia. Change to .com or .es as needed.


class IndeedScraper(BaseScraper):
    platform = Platform.INDEED
    name = "Indeed"

    def __init__(self, headless: bool = True) -> None:
        super().__init__(headless=headless)
        self._is_logged_in = False

    async def verify_session(self) -> bool:
        """Check if a restored session is still authenticated."""
        page = await self.new_page()
        try:
            await page.goto(f"{INDEED_BASE}/myjobs", wait_until="domcontentloaded")
            await asyncio.sleep(2)
            if "login" in page.url or "signin" in page.url or "account/login" in page.url:
                log.info("Indeed: session expired")
                return False
            self._is_logged_in = True
            log.info("Indeed: session valid")
            return True
        except Exception as exc:
            log.warning("Indeed session verify error: %s", exc)
            return False
        finally:
            await page.close()

    async def login(self, email: str, password: str) -> bool:
        """Indeed login is optional for search; required for applying."""
        if not email or not password:
            log.info("Indeed: no credentials configured, running in search-only mode")
            return False
        page = await self.new_page()
        try:
            await page.goto(f"{INDEED_BASE}/account/login", wait_until="domcontentloaded")
            await asyncio.sleep(2)
            content = await page.content()
            if self._detect_captcha(content):
                log.warning("Indeed: CAPTCHA at login page")
                await page.close()
                return False

            # Indeed's login flow can vary — try email/pass form
            email_input = await page.query_selector('input[type="email"], input[name="__email"]')
            if email_input:
                await email_input.fill(email)
                await asyncio.sleep(0.5)
                await page.keyboard.press("Enter")
                await asyncio.sleep(1.5)

            pwd_input = await page.query_selector('input[type="password"], input[name="__password"]')
            if pwd_input:
                await pwd_input.fill(password)
                await asyncio.sleep(0.5)
                await page.keyboard.press("Enter")
                await asyncio.sleep(3)

            content = await page.content()
            if self._detect_captcha(content) or self._detect_mfa(page.url, content):
                log.warning("Indeed: CAPTCHA/MFA after login")
                await page.close()
                return False

            if "dashboard" in page.url or "myjobs" in page.url or "myapplications" in page.url:
                self._is_logged_in = True
                log.info("Indeed: login successful")
                await page.close()
                return True

            log.warning("Indeed: login result unclear, url=%s", page.url)
            await page.close()
            return False
        except Exception as exc:
            log.error("Indeed login error: %s", exc)
            await page.close()
            return False

    async def search_offers(
        self, position: str, location: str = "", max_results: int = 20
    ) -> list[JobOffer]:
        page = await self.new_page()
        offers: list[JobOffer] = []
        try:
            url = f"{INDEED_BASE}/jobs?q={quote(position)}"
            if location:
                url += f"&l={quote(location)}"
            await page.goto(url, wait_until="domcontentloaded")
            await asyncio.sleep(random.uniform(2, 4))

            content = await page.content()
            if self._detect_captcha(content):
                log.warning("Indeed: CAPTCHA on search page")
                return []

            # Collect job cards
            page_offset = 0
            seen_ids: set[str] = set()
            while len(offers) < max_results:
                job_cards = await page.query_selector_all(
                    '[data-testid="slider_item"], [data-jk], .job_seen_beacon, .tapItem'
                )
                for card in job_cards:
                    if len(offers) >= max_results:
                        break
                    offer = await self._parse_card(card)
                    if offer and offer.external_id not in seen_ids:
                        offers.append(offer)
                        seen_ids.add(offer.external_id)

                # Pagination
                next_btn = await page.query_selector('a[data-testid="pagination-page-next"], [aria-label="Next Page"]')
                if not next_btn or len(offers) >= max_results:
                    break
                await next_btn.click()
                await asyncio.sleep(random.uniform(2, 4))

            log.info("Indeed: found %d offers for '%s'", len(offers), position)
        except Exception as exc:
            log.error("Indeed search error: %s", exc)
        finally:
            await page.close()
        return offers

    async def _parse_card(self, card) -> Optional[JobOffer]:
        try:
            job_id = await card.get_attribute("data-jk") or ""
            job_link = await card.query_selector('a[data-jk], a[href*="jk="]')
            if not job_id and job_link:
                job_id = await job_link.get_attribute("data-jk") or ""
            if not job_id:
                link = job_link or await card.query_selector('a[href*="jk="]')
                if link:
                    href = await link.get_attribute("href") or ""
                    m = re.search(r"(?:[?&])jk=([^&]+)", href)
                    job_id = m.group(1) if m else ""

            title_el = await card.query_selector(
                '[data-testid="jobTitle"], span[id^="jobTitle-"], '
                '.jobTitle, h2.jobTitle, a[data-jk] span[title]'
            )
            company_el = await card.query_selector('[data-testid="company-name"], .companyName')
            location_el = await card.query_selector('[data-testid="text-location"], .companyLocation')

            title = (await title_el.inner_text()).strip() if title_el else ""
            if not title and job_link:
                title = (await job_link.get_attribute("aria-label") or "").strip()
                title = re.sub(r"^(?:detalles completos de|full details of)\s+", "", title, flags=re.I)
            company = (await company_el.inner_text()).strip() if company_el else ""
            location = (await location_el.inner_text()).strip() if location_el else ""

            if not job_id or not title:
                return None

            url = f"{INDEED_BASE}/viewjob?jk={job_id}"
            fp = hashlib.md5(f"indeed:{company.lower()}:{title.lower()}".encode()).hexdigest()

            return JobOffer(
                source=Platform.INDEED,
                external_id=job_id,
                title=title,
                company=company,
                url=url,
                location=location,
                fingerprint=fp,
            )
        except Exception as exc:
            log.debug("Indeed card parse error: %s", exc)
            return None

    async def fetch_description(self, offer: JobOffer, page: Page) -> str:
        try:
            await page.goto(offer.url, wait_until="domcontentloaded")
            await asyncio.sleep(random.uniform(1.5, 3))
            content = await page.content()
            if self._detect_captcha(content):
                log.warning("Indeed: CAPTCHA on job page %s", offer.url)
                return ""
            desc_el = await page.query_selector(
                '#jobDescriptionText, [id="jobDescriptionText"], .jobsearch-JobComponent-description'
            )
            if desc_el:
                return (await desc_el.inner_text()).strip()
        except Exception as exc:
            log.warning("Indeed fetch description error: %s", exc)
        return ""

    async def apply(self, offer: JobOffer, cv_path: str, page: Page) -> dict:
        """Attempt to apply via Indeed's apply flow."""
        result = {"success": False, "message": "", "needs_manual": False}
        try:
            await page.goto(offer.url, wait_until="domcontentloaded")
            await asyncio.sleep(2)

            content = await page.content()
            if self._detect_captcha(content) or self._detect_mfa(page.url, content):
                result["needs_manual"] = True
                result["message"] = "CAPTCHA or verification required"
                return result

            for selector in (
                '[data-testid*="already-applied"]',
                'button:has-text("You applied")',
                'button:has-text("Ya postulaste")',
                ':text-is("Applied")',
                ':text-is("You applied")',
                ':text-is("Ya postulaste")',
            ):
                applied_state = await page.query_selector(selector)
                if applied_state and await applied_state.is_visible():
                    result["already_applied"] = True
                    result["message"] = "Indeed indicates this offer was already applied to"
                    return result

            # Find the apply button
            apply_btn = await page.query_selector(
                'button[id="indeedApplyButton"], '
                'a[id="indeedApplyButton"], '
                'button[data-testid="indeedApplyButton"], '
                '.ia-IndeedApplyButton'
            )
            if not apply_btn:
                # Check if it's an external application
                ext = await page.query_selector('a[href*="clk?jk"]')
                if ext:
                    result["message"] = "Indeed: external application link (not supported)"
                    return result
                result["message"] = "Indeed: no apply button found"
                return result

            await apply_btn.click()
            await asyncio.sleep(2)

            # Handle resume upload step
            for _ in range(8):
                content = await page.content()
                if self._detect_captcha(content):
                    result["needs_manual"] = True
                    result["message"] = "CAPTCHA during application"
                    return result

                # Resume file input
                file_input = await page.query_selector('input[type="file"]')
                if file_input:
                    await file_input.set_input_files(cv_path)
                    await asyncio.sleep(1)

                # Check for confirmation of submission
                if any(phrase in content.lower() for phrase in [
                    "application submitted", "aplicación enviada",
                    "you applied", "ya aplicaste",
                ]):
                    result["success"] = True
                    result["message"] = "Application submitted on Indeed"
                    return result

                # Continue / Next / Submit
                for selector in [
                    'button[data-testid="submit-button"]',
                    'button[type="submit"]',
                    'button:has-text("Continue")',
                    'button:has-text("Next")',
                    'button:has-text("Submit")',
                    'button:has-text("Continuar")',
                    'button:has-text("Enviar")',
                ]:
                    btn = await page.query_selector(selector)
                    if btn:
                        await btn.click()
                        await asyncio.sleep(1.5)
                        break
                else:
                    result["message"] = "Could not advance Indeed form"
                    return result

            result["message"] = "Reached max steps without confirmation"
        except Exception as exc:
            result["message"] = str(exc)
            log.error("Indeed apply error: %s", exc)
        return result
