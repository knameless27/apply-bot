"""LinkedIn scraper using Playwright (headless, isolated context).

Uses Easy Apply when available. Never bypasses CAPTCHA or MFA.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import unicodedata
from pathlib import Path
from typing import Optional

from playwright.async_api import Page, TimeoutError as PWTimeout

from agent.core.models import JobOffer, Platform
from agent.scrapers.base import BaseScraper

log = logging.getLogger(__name__)

LI_BASE = "https://www.linkedin.com"
LI_JOBS = "https://www.linkedin.com/jobs/search/"


class LinkedInScraper(BaseScraper):
    platform = Platform.LINKEDIN
    name = "LinkedIn"

    def __init__(self, headless: bool = True) -> None:
        super().__init__(headless=headless)
        self._is_logged_in = False
        self._application_assistant = None
        self._application_preferences: dict[str, object] = {}
        self._application_cv_text = ""
        self._application_context = ""

    def configure_application_assistant(
        self,
        assistant,
        preferences: dict[str, object],
        cv_text: str,
        offer_context: str,
    ) -> None:
        self._application_assistant = assistant
        self._application_preferences = preferences
        self._application_cv_text = cv_text
        self._application_context = offer_context

    async def verify_session(self) -> bool:
        """Check if a restored session is still authenticated."""
        page = await self.new_page()
        try:
            await page.goto(f"{LI_BASE}/feed/", wait_until="domcontentloaded")
            await asyncio.sleep(2)
            # If we're redirected to login, the session expired
            if "login" in page.url or "authwall" in page.url:
                log.info("LinkedIn: session expired")
                return False
            self._is_logged_in = True
            log.info("LinkedIn: session valid")
            return True
        except Exception as exc:
            log.warning("LinkedIn session verify error: %s", exc)
            return False
        finally:
            await page.close()

    async def login(self, email: str, password: str) -> bool:
        if not email or not password:
            log.warning("LinkedIn credentials not configured")
            return False
        page = await self.new_page()
        try:
            await page.goto(f"{LI_BASE}/login", wait_until="domcontentloaded")
            await asyncio.sleep(1.5)

            content = await page.content()
            if self._detect_captcha(content) or self._detect_mfa(page.url, content):
                log.warning("LinkedIn: CAPTCHA/MFA detected at login — manual intervention required")
                return False

            await page.fill("#username", email)
            await asyncio.sleep(0.5)
            await page.fill("#password", password)
            await asyncio.sleep(0.5)
            await page.click('[data-litms-control-urn="login-submit"]')
            await asyncio.sleep(3)

            # Check for verification checkpoint
            content = await page.content()
            if self._detect_mfa(page.url, content) or self._detect_captcha(content):
                log.warning("LinkedIn: post-login checkpoint detected — needs manual intervention")
                await page.close()
                return False

            # Check if we landed on the feed
            if "feed" in page.url or "mynetwork" in page.url or "jobs" in page.url:
                self._is_logged_in = True
                log.info("LinkedIn: login successful")
                await page.close()
                return True

            # Sometimes it redirects to home
            if page.url.startswith(LI_BASE) and "login" not in page.url:
                self._is_logged_in = True
                log.info("LinkedIn: login successful (home redirect)")
                await page.close()
                return True

            log.warning("LinkedIn: login result unclear, url=%s", page.url)
            await page.close()
            return False
        except Exception as exc:
            log.error("LinkedIn login error: %s", exc)
            await page.close()
            return False

    async def search_offers(
        self, position: str, location: str = "", max_results: int = 20
    ) -> list[JobOffer]:
        page = await self.new_page()
        offers: list[JobOffer] = []
        try:
            # Build search URL
            params = f"keywords={_encode(position)}"
            if location:
                params += f"&location={_encode(location)}"
            # f_AL=true filters for Easy Apply
            url = f"{LI_JOBS}?{params}&f_AL=true&sortBy=DD"
            await page.goto(url, wait_until="domcontentloaded")
            # LinkedIn now renders the result list asynchronously. Its CSS class
            # names are generated, so wait for the stable component marker/role.
            try:
                await page.wait_for_selector(
                    '.job-card-container, [data-job-id], '
                    'div[role="button"][componentkey^="job-card-component-ref-"]',
                    timeout=10_000,
                )
            except PWTimeout:
                pass

            content = await page.content()
            if self._detect_captcha(content):
                log.warning("LinkedIn search: CAPTCHA detected")
                return []

            # Collect job cards
            page_num = 0
            while len(offers) < max_results:
                cards = await page.query_selector_all(
                    '.job-card-container, [data-job-id], '
                    'div[role="button"][componentkey^="job-card-component-ref-"]'
                )

                for card in cards:
                    if len(offers) >= max_results:
                        break
                    offer = await self._parse_card(card, page)
                    if offer:
                        offers.append(offer)

                # Try pagination
                next_btn = await page.query_selector('button[aria-label="View next page"]')
                if not next_btn or len(offers) >= max_results:
                    break
                await next_btn.click()
                await asyncio.sleep(2)
                page_num += 1
                if page_num > 5:
                    break

            log.info("LinkedIn: found %d offers for '%s'", len(offers), position)
        except Exception as exc:
            log.error("LinkedIn search error: %s", exc)
        finally:
            await page.close()
        return offers

    async def _parse_card(self, card, page: Page) -> Optional[JobOffer]:
        try:
            title_el = await card.query_selector(
                ".job-card-list__title, .job-card-container__link, "
                '[componentkey^="job-card-component-ref-"] p span:not([aria-hidden="true"])'
            )
            company_el = await card.query_selector(
                ".job-card-container__primary-description, .artdeco-entity-lockup__subtitle"
            )
            location_el = await card.query_selector(
                ".job-card-container__metadata-wrapper li, .artdeco-entity-lockup__caption"
            )

            title = (await title_el.inner_text()).strip() if title_el else ""
            company = (await company_el.inner_text()).strip() if company_el else ""
            location = (await location_el.inner_text()).strip() if location_el else ""

            # Current LinkedIn cards use generated classes, but expose the job
            # card component key and a stable DOM order for title/company/location.
            paragraphs = await card.query_selector_all("p")
            values = [(await item.inner_text()).strip() for item in paragraphs]
            values = [value.splitlines()[0].strip() for value in values if value.strip()]
            if not title and values:
                title = values[0]
            if not company and len(values) > 1:
                company = values[1]
            if not location and len(values) > 2:
                location = values[2]

            # Try to get job ID from data attribute
            job_id = await card.get_attribute("data-job-id") or ""
            component_key = await card.get_attribute("componentkey") or ""
            if not job_id:
                match = re.search(r"job-card-component-ref-(\d+)", component_key)
                job_id = match.group(1) if match else ""
            if not job_id:
                link_el = await card.query_selector("a[href*='/jobs/view/']")
                if link_el:
                    href = await link_el.get_attribute("href") or ""
                    m = re.search(r"/jobs/view/(\d+)", href)
                    job_id = m.group(1) if m else ""

            if not job_id or not title:
                return None

            url = f"{LI_BASE}/jobs/view/{job_id}/"
            fp = hashlib.md5(f"linkedin:{company.lower()}:{title.lower()}".encode()).hexdigest()

            card_text = (await card.inner_text()).lower()
            return JobOffer(
                source=Platform.LINKEDIN,
                external_id=job_id,
                title=title,
                company=company,
                url=url,
                location=location,
                is_easy_apply="easy apply" in card_text,
                fingerprint=fp,
            )
        except Exception as exc:
            log.debug("LinkedIn card parse error: %s", exc)
            return None

    async def fetch_description(self, offer: JobOffer, page: Page) -> str:
        try:
            await page.goto(offer.url, wait_until="domcontentloaded")
            await asyncio.sleep(2)
            # Expand description if "see more" button exists
            see_more = await page.query_selector(".jobs-description__content button")
            if see_more:
                await see_more.click()
                await asyncio.sleep(0.5)
            desc_el = await page.query_selector(".jobs-description__content, .description__text")
            if desc_el:
                return (await desc_el.inner_text()).strip()
        except Exception as exc:
            log.warning("LinkedIn fetch description error for %s: %s", offer.url, exc)
        return ""

    async def apply(self, offer: JobOffer, cv_path: str, page: Page) -> dict:
        """Attempt Easy Apply flow on LinkedIn."""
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
                'button[aria-label*="Applied"]',
                'button:has-text("Applied")',
                'button:has-text("Solicitada")',
                'button:has-text("Ya postulaste")',
                ':text-is("Applied")',
                ':text-is("Solicitada")',
                ':text-is("Ya postulaste")',
            ):
                applied_state = await page.query_selector(selector)
                if applied_state and await applied_state.is_visible():
                    result["already_applied"] = True
                    result["message"] = "LinkedIn indicates this offer was already applied to"
                    return result

            # Look for Easy Apply button
            easy_apply_selectors = (
                'button[aria-label*="Easy Apply" i]:not([disabled])',
                'button[aria-label*="Solicitud sencilla" i]:not([disabled])',
                'button.jobs-apply-button:not([disabled])',
                'button:has-text("Easy Apply"):not([disabled])',
            )
            try:
                await page.wait_for_selector(
                    ', '.join(easy_apply_selectors),
                    state="visible",
                    timeout=8_000,
                )
            except PWTimeout:
                pass
            easy_apply = await _first_visible(page, easy_apply_selectors)
            if not easy_apply:
                result["unsupported"] = True
                result["message"] = "No Easy Apply action on this offer (external apply is not automated)"
                return result

            await easy_apply.click()
            await asyncio.sleep(2)

            # Walk through the multi-step form
            max_steps = 60
            for step in range(max_steps):
                content = await page.content()
                if self._detect_captcha(content):
                    result["needs_manual"] = True
                    result["message"] = "CAPTCHA appeared during application"
                    return result

                # Upload CV if file input is present
                file_input = await page.query_selector('input[type="file"]')
                if file_input:
                    # Always attach the per-offer file passed by the orchestrator,
                    # rather than relying on LinkedIn's previously saved resume.
                    await file_input.set_input_files(str(Path(cv_path).resolve()))
                    await asyncio.sleep(1)

                # The dialog keeps semantic roles, while LinkedIn frequently
                # renames its generated CSS classes and localizes button text.
                form = await _easy_apply_form(page)

                await self._answer_screening_fields(form)

                # The modal sometimes reports completion as body text instead
                # of exposing a separate confirmation button.
                form_text = (await _root_inner_text(form)).lower()
                if any(phrase in form_text for phrase in (
                    "application submitted", "your application was sent",
                    "application was sent", "postulación enviada",
                    "solicitud enviada", "se envió tu solicitud",
                )):
                    result["success"] = True
                    result["message"] = "LinkedIn confirmed the application was submitted"
                    return result

                # Check for submit button
                submit_btn = await _button_for_action(form, "submit") or await _first_visible(
                    form,
                    (
                        'button[aria-label*="Submit"]',
                        'button[aria-label*="Enviar solicitud"]',
                        'button:has-text("Submit")',
                        'button:has-text("Submit application")',
                        'button:has-text("Enviar solicitud")',
                        'button:text-is("Enviar")',
                    ),
                )
                if submit_btn:
                    await submit_btn.click()
                    await asyncio.sleep(2)
                    # Confirm submission dialog
                    done_btn = await _first_visible(
                        page,
                        (
                            'button[aria-label="Done"]',
                            'button[aria-label="Dismiss"]',
                            'button:has-text("Listo")',
                            'button:has-text("Hecho")',
                        ),
                    )
                    if done_btn:
                        await done_btn.click()
                    result["success"] = True
                    result["message"] = "Application submitted via Easy Apply"
                    return result

                # Click Next / Continue / Review
                next_btn = await _button_for_action(form, "next") or await _first_visible(
                    form,
                    (
                        'button[aria-label*="Continue"]',
                        'button[aria-label*="Next"]',
                        'button[aria-label*="Review"]',
                        'button[aria-label*="Continuar"]',
                        'button[aria-label*="Siguiente"]',
                        'button[aria-label*="Revisar"]',
                        'button:has-text("Continue")',
                        'button:has-text("Next")',
                        'button:has-text("Review")',
                        'button:has-text("Continuar")',
                        'button:has-text("Siguiente")',
                        'button:has-text("Revisar")',
                    ),
                )
                if next_btn:
                    await next_btn.click()
                    # Review is LinkedIn's final continuation step before submit.
                    await asyncio.sleep(2.5)
                else:
                    # Some LinkedIn layouts expose Review outside the form root.
                    # Treat it as a continuation when no Next/Continue control exists.
                    review_btn = await _first_visible(
                        page,
                        (
                            'button[aria-label*="Review" i]',
                            'button[aria-label*="Revisar" i]',
                            'button:has-text("Review")',
                            'button:has-text("Revisar")',
                        ),
                    )
                    if review_btn:
                        await review_btn.click()
                        await asyncio.sleep(2.5)
                        continue

                    # Fallback to an accessible primary button in the dialog.
                    primary = await _first_visible(
                        form,
                        (
                            '.artdeco-button--primary',
                            'button[type="submit"]',
                            'button[aria-label]',
                        ),
                    )
                    if primary:
                        label = await primary.get_attribute("aria-label") or ""
                        txt = await primary.inner_text() or ""
                        action_text = (label + " " + txt).lower()
                        # Only advance on a recognizable action; never click
                        # dismiss, discard, or cancel controls as a fallback.
                        if any(w in action_text for w in ("discard", "close", "cancel", "cerrar", "descartar")):
                            result["message"] = f"Unexpected button: {label or txt}"
                            return result
                        if any(w in action_text for w in (
                            "continue", "next", "review", "submit", "send",
                            "continuar", "siguiente", "revisar", "enviar",
                        )):
                            await primary.click()
                            await asyncio.sleep(1.5)
                        else:
                            result["message"] = f"Unrecognised form action: {label or txt}"
                            return result
                    else:
                        visible_buttons = []
                        for button in await form.query_selector_all("button"):
                            if await button.is_visible():
                                label = await button.get_attribute("aria-label") or ""
                                text = (await button.inner_text()).strip()
                                description = label or text
                                if description:
                                    visible_buttons.append(description)
                        button_summary = ", ".join(visible_buttons[:8]) or "none"
                        result["message"] = (
                            "Could not advance form — no recognisable button; "
                            f"visible buttons: {button_summary}"
                        )
                        return result

            result["message"] = "Reached max form steps without submitting"
            form = await _easy_apply_form(page)
            if not isinstance(form, Page):
                buttons = await _visible_button_labels(form)
                errors = await _visible_form_errors(form)
                if buttons:
                    result["message"] += f"; visible buttons: {', '.join(buttons[:8])}"
                if errors:
                    result["message"] += f"; validation: {errors}"
        except Exception as exc:
            result["message"] = str(exc)
            log.error("LinkedIn apply error for %s: %s", offer.url, exc)
        return result

    async def _answer_screening_fields(self, form) -> None:
        """Answer labeled screening fields from preferences and CV information."""
        if not self._application_assistant or isinstance(form, Page):
            return

        groups: dict[str, dict] = {}
        controls = await form.query_selector_all(
            'input[type="radio"], input[type="checkbox"], select, '
            'textarea, input:not([type]), input[type="text"], input[type="number"], '
            'input[type="email"], input[type="tel"], input[type="url"], '
            'input[type="date"], input[type="search"], [role="radio"], '
            '[role="checkbox"], [role="textbox"]'
        )
        for index, control in enumerate(controls):
            if not await control.is_visible() or not await control.is_enabled():
                continue
            metadata = await control.evaluate(
                """el => {
                    const labelText = el.labels
                      ? Array.from(el.labels).map(label => label.innerText.trim()).filter(Boolean).join(' ')
                      : '';
                    const container = el.closest('fieldset,[role="group"],[role="radiogroup"],'
                      + '[data-testid*="question"],[data-test*="question"]')
                      || el.parentElement?.parentElement?.parentElement;
                    const role = el.getAttribute('role') || '';
                    const legend = container?.querySelector('legend');
                    const labelledBy = container?.getAttribute('aria-labelledby');
                    const named = labelledBy
                      ? Array.from(labelledBy.split(/\\s+/)).map(id => document.getElementById(id)?.innerText || '').join(' ')
                      : '';
                    const optionLabel = el.tagName === 'SELECT'
                      ? ''
                      : (labelText || el.getAttribute('aria-label') || el.value || el.innerText || '');
                    const type = el.tagName === 'TEXTAREA' ? 'text' : (el.type || role || '');
                    return {
                      kind: el.tagName === 'SELECT' ? 'select' : type,
                      name: el.name || '',
                      group: container?.id || container?.getAttribute('data-control-name')
                        || container?.getAttribute('aria-label') || '',
                      question: (legend?.innerText || named || container?.innerText || labelText || '').trim(),
                      option: optionLabel,
                      checked: Boolean(el.checked) || el.getAttribute('aria-checked') === 'true',
                      value: el.value || '',
                      options: el.tagName === 'SELECT'
                        ? Array.from(el.options).filter(option => !option.disabled && option.value)
                            .map(option => ({label: option.text.trim(), value: option.value}))
                        : []
                    };
                }"""
            )
            kind = metadata.get("kind", "")
            if kind not in ("radio", "checkbox", "select", "text", "number", "email", "tel", "url", "date", "search", "textbox"):
                continue
            key = (
                f"select:{index}" if kind == "select"
                else f"text:{metadata.get('name') or metadata.get('group') or index}"
                if kind in ("text", "number", "email", "tel", "url", "date", "search", "textbox")
                else f"{kind}:{metadata.get('name') or metadata.get('group') or index}"
            )
            group = groups.setdefault(key, {
                "kind": kind,
                "question": metadata.get("question", ""),
                "options": [],
                "controls": [],
                "selected": False,
            })
            group["selected"] = group["selected"] or metadata.get("checked", False)
            if kind == "select":
                selected_value = metadata.get("value", "")
                group["selected"] = group["selected"] or bool(selected_value)
                for option in metadata.get("options", []):
                    label = option.get("label", "").strip()
                    if label:
                        group["options"].append({"label": label, "value": option.get("value", "")})
                group["controls"].append(control)
            elif kind in ("text", "number", "email", "tel", "url", "date", "search", "textbox"):
                group["selected"] = group["selected"] or bool(metadata.get("value", "").strip())
                group["options"] = []
                group["controls"] = [control]
            else:
                label = metadata.get("option", "").strip()
                if label:
                    group["options"].append({"label": label, "control": control})
                group["controls"].append(control)

        questions = []
        question_groups = {}
        for index, (key, group) in enumerate(groups.items()):
            if group["selected"]:
                continue
            question = " ".join(group["question"].split())
            if not question:
                continue
            options = group["options"]
            is_text_field = group["kind"] in (
                "text", "number", "email", "tel", "url", "date", "search", "textbox"
            )
            if not options and not is_text_field:
                continue
            question_id = f"q{index}"
            question_groups[question_id] = group
            questions.append({
                "id": question_id,
                "question": question,
                "type": group["kind"],
                "preference": _is_preference_question(question),
                "options": [option["label"] for option in options],
            })

        if not questions:
            return
        try:
            log.info("LinkedIn: asking AI to answer %d screening fields", len(questions))
            answers = await self._application_assistant.answer_application_questions(
                questions=questions,
                preferences=self._application_preferences,
                cv_text=self._application_cv_text,
                offer_context=self._application_context,
            )
        except Exception as exc:
            log.warning("LinkedIn screening field answering failed: %s", exc)
            return

        for answer in answers:
            if not isinstance(answer, dict):
                continue
            question_id = answer.get("id")
            group = question_groups.get(question_id)
            if not group:
                continue
            if group["kind"] in (
                "text", "number", "email", "tel", "url", "date", "search", "textbox"
            ):
                value = answer.get("value", "")
                if isinstance(value, str) and value.strip():
                    try:
                        await group["controls"][0].fill(value.strip())
                    except Exception as exc:
                        log.warning("Could not fill LinkedIn screening field %r: %s", group["question"], exc)
                continue
            choices = answer.get("choices", [])
            if isinstance(choices, str):
                choices = [choices]
            if not isinstance(choices, list):
                continue
            for choice in choices:
                if not isinstance(choice, str):
                    continue
                option = next(
                    (item for item in group["options"]
                     if item["label"].casefold() == choice.strip().casefold()),
                    None,
                )
                if not option:
                    continue
                try:
                    if group["kind"] == "select":
                        await group["controls"][0].select_option(value=option["value"])
                    elif group["kind"] == "radio":
                        if await option["control"].get_attribute("type") == "radio":
                            try:
                                await option["control"].check()
                            except Exception:
                                await option["control"].check(force=True)
                        else:
                            await option["control"].click()
                        break
                    else:
                        if await option["control"].get_attribute("type") == "checkbox":
                            try:
                                await option["control"].check()
                            except Exception:
                                await option["control"].check(force=True)
                        else:
                            await option["control"].click()
                except Exception as exc:
                    log.warning("Could not select LinkedIn preference option %r: %s", choice, exc)


def _encode(text: str) -> str:
    from urllib.parse import quote
    return quote(text)


def _is_preference_question(question: str) -> bool:
    normalized = unicodedata.normalize("NFKD", question.casefold())
    normalized = "".join(char for char in normalized if not unicodedata.combining(char))
    preference_terms = (
        "location", "city", "live in", "live at", "where do you live", "current city",
        "reside", "based in", "based out", "commute",
        "relocat", "move to", "remote", "work from home", "hybrid", "on-site", "onsite",
        "work arrangement", "work mode", "work in office", "in-office", "schedule",
        "expected salary", "salary expectation", "desired salary", "expected compensation",
        "compensation expectation", "expectativa salarial", "salario esperado", "ubicacion", "ciudad", "vives",
        "vivo en", "resides", "residencia", "traslad", "mudarte", "remoto", "teletrabajo",
        "hibrido", "presencial", "modalidad", "horario",
    )
    return any(term in normalized for term in preference_terms)


async def _first_visible(root, selectors: tuple[str, ...]):
    """Return the first visible, enabled element matching the selectors."""
    for selector in selectors:
        for element in await root.query_selector_all(selector):
            if await element.is_visible() and await element.is_enabled():
                return element
    return None


async def _easy_apply_form(page: Page):
    """Locate LinkedIn's Easy Apply panel even when it omits dialog roles."""
    for selector in (
        '[role="dialog"]',
        '.jobs-easy-apply-modal',
        '[class*="easy-apply-modal"]',
        '[class*="EasyApply"]',
        '.artdeco-modal',
    ):
        for element in await page.query_selector_all(selector):
            if await element.is_visible():
                return element

    review_button = await _first_visible(
        page,
        (
            'button[aria-label*="Review" i]',
            'button[aria-label*="Revisar" i]',
            'button:has-text("Review")',
            'button:has-text("Revisar")',
        ),
    )
    if review_button:
        handle = await review_button.evaluate_handle(
            """button => {
                let node = button.parentElement;
                while (node && node !== document.body) {
                    const labels = Array.from(node.querySelectorAll('button')).map(b =>
                        (b.getAttribute('aria-label') || b.innerText || '').toLowerCase()
                    );
                    const hasDismiss = labels.some(label => label.includes('dismiss') || label.includes('close'));
                    const hasBack = labels.some(label => label.includes('back') || label.includes('volver'));
                    const hasReview = labels.some(label => label.includes('review') || label.includes('revisar'));
                    if (hasReview && (hasDismiss || hasBack)) return node;
                    node = node.parentElement;
                }
                return null;
            }"""
        )
        form = handle.as_element()
        if form and await form.is_visible():
            return form
    return page


async def _button_for_action(root, action: str):
    """Find a visible button by its accessible label or rendered text."""
    if action == "submit":
        terms = ("submit", "send application", "enviar", "postular", "solicitar")
    else:
        terms = ("continue", "next", "review", "continuar", "siguiente", "revisar", "avanzar")

    for button in await root.query_selector_all("button"):
        if not await button.is_visible() or not await button.is_enabled():
            continue
        label = await button.get_attribute("aria-label") or ""
        text = await button.inner_text() or ""
        accessible_text = f"{label} {text}".strip().lower()
        if any(term in accessible_text for term in terms):
            return button
    return None


async def _visible_button_labels(root) -> list[str]:
    labels = []
    for button in await root.query_selector_all("button"):
        if not await button.is_visible():
            continue
        label = await button.get_attribute("aria-label") or ""
        text = (await button.inner_text()).strip()
        description = " ".join((label or text).split())
        if description and description not in labels:
            labels.append(description)
    return labels


async def _visible_form_errors(root) -> str:
    messages = []
    for element in await root.query_selector_all(
        '[aria-invalid="true"], [role="alert"], '
        '.artdeco-inline-feedback--error, [data-test*="error"]'
    ):
        if await element.is_visible():
            text = " ".join((await element.inner_text()).split())
            if text and text not in messages:
                messages.append(text)
    return "; ".join(messages[:4])




async def _root_inner_text(root) -> str:
    """Read text from either a Playwright Page or an element handle."""
    if isinstance(root, Page):
        return await root.locator("body").inner_text()
    return await root.inner_text()
