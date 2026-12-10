"""Computrabajo scraper using Playwright (headless, isolated context).

Computrabajo (computrabajo.com.co / computrabajo.com) has a relatively
straightforward HTML structure. This scraper:
- Searches without authentication (public listings).
- Attempts to apply via the platform's own form when available.
- Stops if CAPTCHA or login wall is detected.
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

CT_BASE = "https://www.computrabajo.com.co"


class ComputrabajoScraper(BaseScraper):
    platform = Platform.COMPUTRABAJO
    name = "Computrabajo"

    def __init__(self, headless: bool = True) -> None:
        super().__init__(headless=headless)
        self._is_logged_in = False

    async def verify_session(self) -> bool:
        """Check if a restored session is still authenticated."""
        page = await self.new_page()
        try:
            await page.goto(f"{CT_BASE}/candidato/", wait_until="domcontentloaded")
            await asyncio.sleep(2)
            if "login" in page.url or "acceso" in page.url:
                log.info("Computrabajo: session expired")
                return False
            self._is_logged_in = True
            log.info("Computrabajo: session valid")
            return True
        except Exception as exc:
            log.warning("Computrabajo session verify error: %s", exc)
            return False
        finally:
            await page.close()

    async def login(self, email: str, password: str) -> bool:
        if not email or not password:
            log.info("Computrabajo: no credentials configured")
            return False
        page = await self.new_page()
        try:
            await page.goto(f"{CT_BASE}/login", wait_until="domcontentloaded")
            await asyncio.sleep(2)
            content = await page.content()
            if self._detect_captcha(content):
                log.warning("Computrabajo: CAPTCHA at login")
                await page.close()
                return False

            email_input = await page.query_selector('input[name="email"], input[type="email"]')
            pwd_input = await page.query_selector('input[name="password"], input[type="password"]')
            if not email_input or not pwd_input:
                log.warning("Computrabajo: login form not found")
                await page.close()
                return False

            await email_input.fill(email)
            await asyncio.sleep(0.5)
            await pwd_input.fill(password)
            await asyncio.sleep(0.5)
            await page.keyboard.press("Enter")
            await asyncio.sleep(3)

            if self._detect_mfa(page.url, await page.content()):
                log.warning("Computrabajo: post-login verification required")
                await page.close()
                return False

            if "dashboard" in page.url or "cuenta" in page.url or page.url == CT_BASE + "/":
                self._is_logged_in = True
                log.info("Computrabajo: login successful")
                await page.close()
                return True

            log.warning("Computrabajo: login result unclear, url=%s", page.url)
            await page.close()
            return False
        except Exception as exc:
            log.error("Computrabajo login error: %s", exc)
            await page.close()
            return False

    async def search_offers(
        self, position: str, location: str = "", max_results: int = 20
    ) -> list[JobOffer]:
        page = await self.new_page()
        offers: list[JobOffer] = []
        try:
            # Computrabajo uses path-based search
            encoded_pos = position.lower().replace(" ", "-")
            url = f"{CT_BASE}/empleos-de-{quote(encoded_pos)}"
            if location:
                encoded_loc = location.lower().replace(" ", "-")
                url = f"{CT_BASE}/empleos-en-{quote(encoded_loc)}-de-{quote(encoded_pos)}"

            await page.goto(url, wait_until="domcontentloaded")
            await asyncio.sleep(random.uniform(2, 3.5))

            content = await page.content()
            if self._detect_captcha(content):
                log.warning("Computrabajo: CAPTCHA on search page")
                return []

            page_num = 0
            while len(offers) < max_results:
                cards = await page.query_selector_all(
                    'article.box_offer, article[data-id], .box_list_offer, [data-id]'
                )
                if not cards:
                    # Fallback to link-based detection
                    cards = await page.query_selector_all(
                        'a[href*="/ofertas-de-trabajo/"], a[href*="/empleos/"]'
                    )

                for card in cards:
                    if len(offers) >= max_results:
                        break
                    offer = await self._parse_card(card)
                    if offer:
                        offers.append(offer)

                next_btn = await page.query_selector('a[rel="next"], .pagination .next, [aria-label="Siguiente"]')
                if not next_btn or len(offers) >= max_results:
                    break
                await next_btn.click()
                await asyncio.sleep(random.uniform(2, 3.5))
                page_num += 1
                if page_num > 5:
                    break

            log.info("Computrabajo: found %d offers for '%s'", len(offers), position)
        except Exception as exc:
            log.error("Computrabajo search error: %s", exc)
        finally:
            await page.close()
        return offers

    async def _parse_card(self, card) -> Optional[JobOffer]:
        try:
            # Try article data attributes first
            job_id = await card.get_attribute("data-id") or ""

            title_el = await card.query_selector(
                'h2 a.js-o-link, h2, .title_offer, .job-title, [class*="title"]'
            )
            company_el = await card.query_selector(
                '[offer-grid-article-company-url], .name_company, '
                '[class*="company"], [class*="empresa"]'
            )
            location_el = await card.query_selector(
                '[class*="location"], [class*="ciudad"], [class*="city"], '
                'p.fs16.fc_base.mt5:not(.dFlex) > span.mr10'
            )
            link_el = await card.query_selector(
                'a[href*="/ofertas-de-trabajo/"], a[href*="/empleos/"]'
            )

            title = (await title_el.inner_text()).strip() if title_el else ""
            company = (await company_el.inner_text()).strip() if company_el else ""
            location = (await location_el.inner_text()).strip() if location_el else ""

            url = ""
            if link_el:
                href = await link_el.get_attribute("href") or ""
                url = href if href.startswith("http") else CT_BASE + href
                if not job_id:
                    m = re.search(r"/empleos/([^/?#]+)", href)
                    job_id = m.group(1) if m else ""

            salary_el = await card.query_selector('[class*="salary"], .i_salary')
            salary = (await salary_el.evaluate("el => el.parentElement.innerText")).strip() if salary_el else ""

            if not title:
                # If the card itself is a link
                href = await card.get_attribute("href") or ""
                if href and "/empleos/" in href:
                    url = href if href.startswith("http") else CT_BASE + href
                    m = re.search(r"/empleos/([^/?#]+)", href)
                    job_id = m.group(1) if m else ""
                    title = job_id.replace("-", " ").title()

            if not title or not url:
                return None

            if not job_id:
                job_id = hashlib.md5(url.encode()).hexdigest()[:12]

            fp = hashlib.md5(f"computrabajo:{company.lower()}:{title.lower()}".encode()).hexdigest()
            return JobOffer(
                source=Platform.COMPUTRABAJO,
                external_id=job_id,
                title=title,
                company=company,
                url=url,
                location=location,
                salary=salary,
                fingerprint=fp,
            )
        except Exception as exc:
            log.debug("Computrabajo card parse error: %s", exc)
            return None

    async def fetch_description(self, offer: JobOffer, page: Page) -> str:
        try:
            await page.goto(offer.url, wait_until="domcontentloaded")
            await asyncio.sleep(random.uniform(1.5, 2.5))
            content = await page.content()
            if self._detect_captcha(content):
                log.warning("Computrabajo: CAPTCHA on job page %s", offer.url)
                return ""
            desc_el = await page.query_selector(
                '#jobDescription, .description_offer, [class*="description"], .job_description'
            )
            if desc_el:
                return (await desc_el.inner_text()).strip()
        except Exception as exc:
            log.warning("Computrabajo fetch description error: %s", exc)
        return ""

    async def apply(self, offer: JobOffer, cv_path: str, page: Page) -> dict:
        result = {"success": False, "message": "", "needs_manual": False}
        try:
            await page.goto(offer.url, wait_until="domcontentloaded")
            await asyncio.sleep(2)

            content = await page.content()
            if self._detect_captcha(content) or self._detect_mfa(page.url, content):
                result["needs_manual"] = True
                result["message"] = "CAPTCHA or verification required"
                return result

            applied_tag = await page.query_selector(
                '[applied-offer-tag], [data-testid*="already-applied"]'
            )
            if applied_tag and await applied_tag.is_visible():
                result["already_applied"] = True
                result["message"] = "Computrabajo indicates this offer was already applied to"
                return result

            apply_btn = await self._first_visible(page, [
                'span[shortcut-apply-ac][data-href-offer-apply]',
                'a.btn_apply, button.btn_apply',
                'a:has-text("Aplicar"), button:has-text("Aplicar")',
                'a:has-text("Postularme"), button:has-text("Postularme")',
                '[class*="apply"], [id*="apply"]',
            ])
            if not apply_btn:
                result["message"] = "Computrabajo: no apply button found"
                return result

            await apply_btn.click(timeout=8000)
            await asyncio.sleep(2)

            # Advance only visible controls. The portal may open a modal or render
            # a multi-step form without changing the URL.
            for step in range(8):
                content = await page.content()
                if self._detect_captcha(content):
                    result["needs_manual"] = True
                    result["message"] = "CAPTCHA during application"
                    return result

                lower = content.lower()
                if any(phrase in lower for phrase in [
                    "postulación enviada", "postulacion enviada",
                    "aplicación enviada", "aplicacion enviada",
                    "ya te postulaste", "ya aplicaste", "application sent",
                ]) or await self._is_visible(page, [
                    '[data-testid*="application-success"]',
                    '[class*="application-success"]',
                    '[class*="postulation-success"]',
                ]):
                    result["success"] = True
                    result["message"] = "Application submitted on Computrabajo"
                    return result

                file_input = await page.query_selector('input[type="file"]')
                if file_input:
                    await file_input.set_input_files(cv_path)
                    await asyncio.sleep(1)

                # Login wall — if site asks to sign in mid-apply
                login_wall = await page.query_selector('input[name="email"]')
                if login_wall and not self._is_logged_in:
                    result["message"] = "Computrabajo requires login to apply"
                    result["needs_manual"] = True
                    return result

                btn = await self._first_visible(page, [
                    'button:has-text("Enviar")', 'button:has-text("Postularme")',
                    'button:has-text("Continuar")', 'button:has-text("Siguiente")',
                    'button:has-text("Confirmar")', 'button[type="submit"]',
                    'input[type="submit"]',
                ])
                if not btn:
                    result["message"] = (
                        "Could not advance Computrabajo form "
                        f"(step {step + 1}: no visible submit/continue control)"
                    )
                    return result
                await btn.click(timeout=8000)
                try:
                    await page.wait_for_load_state("domcontentloaded", timeout=2500)
                except Exception:
                    pass
                await asyncio.sleep(1)

            result["message"] = "Reached 8 visible form steps without submission confirmation"
        except Exception as exc:
            result["message"] = str(exc)
            log.error("Computrabajo apply error: %s", exc)
        return result

    @staticmethod
    async def _first_visible(page: Page, selectors: list[str]):
        for selector in selectors:
            elements = await page.query_selector_all(selector)
            for element in elements:
                try:
                    if await element.is_visible() and await element.is_enabled():
                        return element
                except Exception:
                    continue
        return None

    @staticmethod
    async def _is_visible(page: Page, selectors: list[str]) -> bool:
        for selector in selectors:
            elements = await page.query_selector_all(selector)
            for element in elements:
                try:
                    if await element.is_visible():
                        return True
                except Exception:
                    continue
        return False
