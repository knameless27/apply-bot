"""Job Hunter AI Orchestrator.

Coordinates the full pipeline:
  search → deduplicate → analyse → generate CV → apply → persist → report

Designed to run as a background asyncio task. The caller (CLI or API)
starts it and can query status or cancel it at any time.
"""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from agent.ai.qwen_client import QwenClient
from agent.core.config import AgentConfig
from agent.core.models import Application, ApplicationStatus, JobOffer, Platform, RunReport
from agent.cv.extractor import CVDocument, extract_cv, find_cv
from agent.cv.generator import generate_tailored_cv
from agent.scrapers.base import BaseScraper
from agent.scrapers.computrabajo import ComputrabajoScraper
from agent.scrapers.indeed import IndeedScraper
from agent.scrapers.linkedin import LinkedInScraper
from agent.storage.database import Database
from agent.storage.sessions import SessionManager

log = logging.getLogger(__name__)


class RunState:
    """Live state readable by the status monitor."""

    def __init__(self, run_id: str) -> None:
        self.run_id = run_id
        self.started_at = datetime.now(timezone.utc)
        self.phase = "initialising"
        self.current_offer: Optional[str] = None
        self.current_action = "Iniciando"
        self.current_action_started = time.monotonic()
        self.report = RunReport(run_id=run_id, started_at=self.started_at)
        self.cancelled = False
        self._lock = asyncio.Lock()

    def set_action(self, action: str, offer: Optional[str] = None) -> None:
        self.current_action = action
        self.current_action_started = time.monotonic()
        if offer is not None:
            self.current_offer = offer

    def to_dict(self) -> dict:
        r = self.report
        return {
            "run_id": self.run_id,
            "phase": self.phase,
            "current_offer": self.current_offer,
            "current_action": self.current_action,
            "current_action_elapsed": int(time.monotonic() - self.current_action_started),
            "started_at": self.started_at.isoformat(),
            "total_found": r.total_found,
            "total_analyzed": r.total_analyzed,
            "total_eligible": r.total_eligible,
            "total_cv_generated": r.total_cv_generated,
            "total_submitted": r.total_submitted,
            "total_failed": r.total_failed,
            "total_skipped": r.total_skipped,
            "total_duplicates": r.total_duplicates,
            "errors": r.errors[-10:],
        }


class Orchestrator:
    def __init__(self, config: AgentConfig, db: Database) -> None:
        self.config = config
        self.db = db
        self.sessions = SessionManager(config.db_path.parent / "sessions")
        self.ai = QwenClient(
            base_url=config.ai_base_url,
            model=config.ai_model,
            timeout=config.ai_timeout,
        )
        self._state: Optional[RunState] = None
        self._task: Optional[asyncio.Task] = None
        self._apply_auth_state: dict[Platform, bool] = {}

    # ── Public control surface ─────────────────────────────────────────────────

    def start(self) -> RunState:
        """Launch a new run. Returns the live state object."""
        if self._task and not self._task.done():
            raise RuntimeError("A run is already in progress")
        from agent.core.models import RunReport
        import uuid
        run_id = uuid.uuid4().hex[:12]
        self._state = RunState(run_id)
        self._task = asyncio.create_task(self._run(self._state))
        log.info("Run %s started", run_id)
        return self._state

    def cancel(self) -> None:
        """Request cancellation of the current run."""
        if self._state:
            self._state.cancelled = True
        if self._task and not self._task.done():
            self._task.cancel()

    @property
    def state(self) -> Optional[RunState]:
        return self._state

    @property
    def is_running(self) -> bool:
        return bool(self._task and not self._task.done())

    # ── Pipeline ───────────────────────────────────────────────────────────────

    async def _run(self, state: RunState) -> None:
        scraper_map = self._make_scrapers()
        self._apply_auth_state = {}
        try:
            # 1. Validate AI
            state.phase = "checking_ai"
            state.set_action(f"Comprobando conexión con {self.config.ai_model}")
            ai_ok = await self.ai.health_check()
            if not ai_ok:
                log.warning("AI health check failed — continuing without AI analysis")
                state.set_action("IA no disponible; continuaré con puntaje predeterminado")
            else:
                state.set_action("IA lista")

            # 2. Load CV
            state.phase = "loading_cv"
            state.set_action("Buscando y leyendo el CV")
            cv_doc = self._load_cv()
            if not cv_doc:
                state.report.errors.append("CV file not found")
                log.error("No CV file found — aborting")
                state.phase = "failed"
                return

            # 3. Scrape all platforms concurrently
            state.phase = "scraping"
            state.set_action("Iniciando búsqueda en plataformas")
            all_offers = await self._scrape_all(state, scraper_map)
            state.report.total_found = len(all_offers)
            log.info("Total offers collected: %d", len(all_offers))
            state.set_action(f"Búsqueda completa: {len(all_offers)} ofertas")

            if not all_offers:
                state.phase = "done"
                state.report.finished_at = datetime.now(timezone.utc)
                await self.db.save_report(state.report)
                return

            # 4. Deduplicate and filter already-applied
            state.phase = "deduplicating"
            state.set_action("Eliminando ofertas duplicadas")
            new_offers = await self._deduplicate(all_offers, state)
            log.info("New offers after dedup: %d", len(new_offers))

            # 5. Fetch descriptions and analyse
            state.phase = "analysing/applying"
            state.set_action("Preparando ofertas para analizar")
            eligible = await self._analyse_all(new_offers, cv_doc, ai_ok, state, scraper_map)
            state.report.total_eligible = len(eligible)
            log.info("Eligible offers: %d", len(eligible))

        except asyncio.CancelledError:
            log.info("Run %s cancelled by user", state.run_id)
            state.phase = "cancelled"
        except Exception as exc:
            log.exception("Run failed: %s", exc)
            state.report.errors.append(str(exc))
            state.phase = "failed"
        finally:
            state.set_action("Cerrando navegadores y guardando el reporte")
            await asyncio.gather(
                *(scraper.stop() for scraper in scraper_map.values()),
                return_exceptions=True,
            )
            state.report.finished_at = datetime.now(timezone.utc)
            await self.db.save_report(state.report)
            if state.phase not in ("failed", "cancelled"):
                state.phase = "done"
                state.set_action("Ejecución terminada")
            elif state.phase == "cancelled":
                state.set_action("Ejecución cancelada")
            else:
                state.set_action("La ejecución terminó con error")

    # ── Step: load CV ──────────────────────────────────────────────────────────

    def _load_cv(self) -> Optional[CVDocument]:
        cv_path = find_cv()
        if not cv_path:
            return None
        try:
            return extract_cv(cv_path)
        except Exception as exc:
            log.error("CV extraction failed: %s", exc)
            return None

    # ── Step: scrape ───────────────────────────────────────────────────────────

    def _make_scrapers(self) -> dict[Platform, BaseScraper]:
        return {
            Platform.LINKEDIN: LinkedInScraper(headless=self.config.headless),
            Platform.INDEED: IndeedScraper(headless=self.config.headless),
            Platform.COMPUTRABAJO: ComputrabajoScraper(headless=self.config.headless),
        }

    async def _scrape_all(
        self, state: RunState, scraper_map: dict[Platform, BaseScraper]
    ) -> list[JobOffer]:
        scraper_credentials = {
            Platform.LINKEDIN: (self.config.linkedin_email, self.config.linkedin_password),
            Platform.INDEED: (self.config.indeed_email, self.config.indeed_password),
            Platform.COMPUTRABAJO: (self.config.computrabajo_email, self.config.computrabajo_password),
        }

        sem = asyncio.Semaphore(self.config.concurrent_scrapers)

        async def scrape_one(scraper: BaseScraper) -> list[JobOffer]:
            if state.cancelled:
                return []
            async with sem:
                result: list[JobOffer] = []
                platform_name = scraper.platform.value
                email, pwd = scraper_credentials[scraper.platform]
                storage_state = self.sessions.load_storage_state(platform_name)
                try:
                    state.set_action(f"Abriendo navegador de {scraper.name}")
                    await scraper.start(storage_state=storage_state)

                    # If we have a saved session, verify it's still valid
                    if storage_state:
                        state.set_action(f"Verificando sesión de {scraper.name}")
                        session_ok = await scraper.verify_session()
                        if not session_ok:
                            log.warning(
                                "%s: saved session expired — run './run.sh login %s' to renew",
                                scraper.name, platform_name,
                            )
                            # Fall through to email/password login as fallback
                            if email:
                                state.set_action(f"Iniciando sesión en {scraper.name}")
                                await scraper.login(email, pwd)
                    elif email:
                        state.set_action(f"Iniciando sesión en {scraper.name}")
                        await scraper.login(email, pwd)

                    for position in self.config.search_positions:
                        if state.cancelled:
                            break
                        state.set_action(
                            f"Buscando {position} en {scraper.name}"
                        )
                        offers = await scraper.search_offers(
                            position,
                            self.config.search_location,
                            self.config.max_offers_per_platform,
                        )
                        result.extend(offers)
                        state.set_action(
                            f"{scraper.name}: {len(offers)} ofertas para {position}"
                        )
                except Exception as exc:
                    msg = f"{scraper.name} scrape error: {exc}"
                    log.error(msg)
                    state.report.errors.append(msg)
                return result

        tasks = [scrape_one(scraper) for scraper in scraper_map.values()]
        results = await asyncio.gather(*tasks, return_exceptions=False)
        combined: list[JobOffer] = []
        for r in results:
            combined.extend(r)
        return combined

    # ── Step: deduplicate ──────────────────────────────────────────────────────

    async def _deduplicate(self, offers: list[JobOffer], state: RunState) -> list[JobOffer]:
        new_offers: list[JobOffer] = []
        seen_fps: set[str] = set()
        for offer in offers:
            state.set_action(
                "Comprobando duplicados",
                f"{offer.title} @ {offer.company}",
            )
            if offer.fingerprint in seen_fps:
                state.report.total_duplicates += 1
                continue
            seen_fps.add(offer.fingerprint)
            if await self.db.offer_exists(offer.fingerprint):
                # Check if already applied
                if await self.db.was_applied(offer.id):
                    state.report.total_duplicates += 1
                    continue
                # Offer known but not yet applied — still eligible
            else:
                await self.db.save_offer(offer)
            new_offers.append(offer)
        return new_offers

    # ── Step: analyse ──────────────────────────────────────────────────────────

    async def _analyse_all(
        self,
        offers: list[JobOffer],
        cv_doc: CVDocument,
        ai_ok: bool,
        state: RunState,
        scraper_map: dict[Platform, BaseScraper],
    ) -> list[tuple[JobOffer, dict]]:
        """Returns list of (offer, analysis_dict) for eligible offers."""
        eligible: list[tuple[JobOffer, dict]] = []

        # We need descriptions — start scrapers again per platform
        for offer in offers:
            if state.cancelled:
                break
            offer_label = f"{offer.title} @ {offer.company}"
            state.set_action("Preparando análisis", offer_label)
            state.report.total_analyzed += 1

            # Get description
            description = offer.description
            if not description:
                state.set_action(f"Cargando descripción ({offer.source.value})", offer_label)
                scraper = scraper_map[offer.source]
                if scraper._context is None:
                    try:
                        storage_state = self.sessions.load_storage_state(offer.source.value)
                        await scraper.start(storage_state=storage_state)
                    except Exception as exc:
                        log.error("Could not start scraper for desc fetch: %s", exc)
                try:
                    page = await scraper.new_page()
                    description = await scraper.fetch_description(offer, page)
                    await page.close()
                    offer.description = description
                except Exception as exc:
                    log.warning("Could not fetch description for %s: %s", offer.url, exc)

            # Analyse with AI
            if ai_ok and description:
                state.set_action("Esperando análisis de Qwen", offer_label)
                try:
                    analysis = await self.ai.analyze_offer(description, cv_doc.full_text)
                except Exception as exc:
                    log.warning("AI analysis failed for %s: %s", offer.title, exc)
                    analysis = {
                        "match_score": 70,
                        "matched_skills": [],
                        "missing_skills": [],
                        "keywords": [],
                        "summary": "AI analysis unavailable",
                    }
            else:
                # No AI: include everything with a default score
                state.set_action("Sin descripción; usando puntaje predeterminado", offer_label)
                analysis = {
                    "match_score": 70,
                    "matched_skills": [],
                    "missing_skills": [],
                    "keywords": [],
                    "summary": "AI analysis not performed",
                }

            if analysis["match_score"] >= self.config.min_match_score:
                eligible.append((offer, analysis))
                # Submit each qualifying offer immediately, then continue analysis.
                state.set_action(
                    f"Compatibilidad {analysis['match_score']}%; preparando postulación",
                    offer_label,
                )
                await self._apply_all([(offer, analysis)], cv_doc, ai_ok, state, scraper_map)
            else:
                log.info(
                    "Skipping %s @ %s — score %d < %d",
                    offer.title, offer.company,
                    analysis["match_score"], self.config.min_match_score,
                )
                state.report.total_skipped += 1
                app = Application(
                    job_offer_id=offer.id,
                    platform=offer.source,
                    status=ApplicationStatus.SKIPPED,
                )
                await self.db.save_application(app)

        return eligible

    # ── Step: apply ────────────────────────────────────────────────────────────

    async def _apply_all(
        self,
        eligible: list[tuple[JobOffer, dict]],
        cv_doc: CVDocument,
        ai_ok: bool,
        state: RunState,
        scraper_map: dict[Platform, BaseScraper],
    ) -> None:
        # Group by platform for efficient browser reuse
        by_platform: dict[Platform, list[tuple[JobOffer, dict]]] = {}
        for offer, analysis in eligible:
            by_platform.setdefault(offer.source, []).append((offer, analysis))

        credential_map = {
            Platform.LINKEDIN: (self.config.linkedin_email, self.config.linkedin_password),
            Platform.INDEED: (self.config.indeed_email, self.config.indeed_password),
            Platform.COMPUTRABAJO: (self.config.computrabajo_email, self.config.computrabajo_password),
        }

        async def apply_platform(platform: Platform, items: list[tuple[JobOffer, dict]]) -> None:
            scraper = scraper_map[platform]
            email, pwd = credential_map[platform]
            storage_state = self.sessions.load_storage_state(platform.value)
            first_offer = items[0][0]
            state.set_action(
                f"Verificando sesión de {platform.value}",
                f"{first_offer.title} @ {first_offer.company}",
            )
            try:
                if scraper._context is None:
                    await scraper.start(storage_state=storage_state)

                # Verify or establish session
                if platform in self._apply_auth_state:
                    authenticated = self._apply_auth_state[platform]
                else:
                    authenticated = False
                    if storage_state:
                        authenticated = await scraper.verify_session()
                        if not authenticated:
                            log.warning(
                                "%s: saved session expired — run './run.sh login %s' to renew",
                                platform.value, platform.value,
                            )
                    if not authenticated and email:
                        authenticated = await scraper.login(email, pwd)
                    self._apply_auth_state[platform] = authenticated

                if not authenticated:
                    log.warning("%s: not authenticated — skipping %d offers", platform.value, len(items))
                    for offer, _ in items:
                        app = Application(
                            job_offer_id=offer.id,
                            platform=platform,
                            status=ApplicationStatus.FAILED,
                            error_message="Not authenticated (no session and login failed)",
                        )
                        await self.db.save_application(app)
                        state.report.total_failed += 1
                    return

                for offer, analysis in items:
                    if state.cancelled:
                        break
                    state.set_action("Preparando postulación", f"{offer.title} @ {offer.company}")
                    await self._apply_single(offer, analysis, cv_doc, ai_ok, scraper, state)
            except Exception as exc:
                log.error("Platform %s apply loop error: %s", platform.value, exc)
                state.report.errors.append(f"{platform.value}: {exc}")

        tasks = [apply_platform(p, items) for p, items in by_platform.items()]
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _apply_single(
        self,
        offer: JobOffer,
        analysis: dict,
        cv_doc: CVDocument,
        ai_ok: bool,
        scraper: BaseScraper,
        state: RunState,
    ) -> None:
        app = Application(job_offer_id=offer.id, platform=offer.source)
        cv_path: Optional[Path] = None
        try:
            # Generate tailored CV
            if ai_ok:
                state.set_action("Adaptando el CV con Qwen", f"{offer.title} @ {offer.company}")
                try:
                    adapted = await self.ai.adapt_cv_content(
                        cv_doc.sections,
                        offer.description,
                        analysis.get("keywords", []),
                    )
                except Exception as exc:
                    log.warning("CV adaptation failed: %s — using original sections", exc)
                    adapted = cv_doc.sections
            else:
                adapted = cv_doc.sections

            state.set_action("Generando archivo de CV", f"{offer.title} @ {offer.company}")
            cv_path = generate_tailored_cv(
                cv_doc,
                adapted,
                self.config.cv_output_dir,
                offer.id,
                offer.company,
            )
            app.cv_path = str(cv_path)
            app.status = ApplicationStatus.CV_GENERATED
            state.report.total_cv_generated += 1

            if self.config.dry_run:
                log.info("[DRY RUN] Would apply to %s @ %s", offer.title, offer.company)
                app.status = ApplicationStatus.SKIPPED
                await self.db.save_application(app)
                return

            # Submit
            state.set_action(f"Enviando postulación a {offer.source.value}", f"{offer.title} @ {offer.company}")
            if isinstance(scraper, LinkedInScraper):
                scraper.configure_application_assistant(
                    self.ai,
                    self.config.application_preferences,
                    cv_doc.full_text,
                    offer.description,
                )
            page = await scraper.new_page()
            try:
                result = await scraper.apply(offer, str(cv_path), page)
            finally:
                await page.close()

            if result.get("already_applied"):
                app.status = ApplicationStatus.SKIPPED
                app.error_message = result.get("message", "Already applied on platform")
                state.report.total_skipped += 1
                log.info("Skipping already-applied offer %s @ %s", offer.title, offer.company)
            elif result.get("unsupported"):
                app.status = ApplicationStatus.SKIPPED
                app.error_message = result.get("message", "Application flow not supported")
                state.report.total_skipped += 1
                log.info("Skipping unsupported application for %s: %s", offer.title, app.error_message)
            elif result.get("needs_manual"):
                app.status = ApplicationStatus.CAPTCHA
                app.error_message = result.get("message", "")
                state.report.total_failed += 1
                log.warning("Manual intervention needed for %s: %s", offer.url, result.get("message"))
            elif result.get("success"):
                app.status = ApplicationStatus.SUBMITTED
                app.submitted_at = datetime.now(timezone.utc)
                state.report.total_submitted += 1
                log.info("✓ Applied to %s @ %s", offer.title, offer.company)
            else:
                app.status = ApplicationStatus.FAILED
                app.error_message = result.get("message", "unknown error")
                state.report.total_failed += 1
                log.warning("✗ Failed to apply to %s: %s", offer.title, result.get("message"))
                state.set_action(f"Falló postulación: {app.error_message}", f"{offer.title} @ {offer.company}")

        except Exception as exc:
            app.status = ApplicationStatus.FAILED
            app.error_message = str(exc)
            state.report.total_failed += 1
            log.error("Error processing offer %s: %s", offer.url, exc)
            state.set_action(f"Falló postulación: {app.error_message}", f"{offer.title} @ {offer.company}")
        finally:
            if app.status in (ApplicationStatus.FAILED, ApplicationStatus.CAPTCHA) and cv_path:
                try:
                    cv_path.unlink(missing_ok=True)
                    app.cv_path = None
                    log.info("Removed generated CV after failed application: %s", cv_path)
                except OSError as exc:
                    log.warning("Could not remove generated CV %s: %s", cv_path, exc)
                    state.report.errors.append(f"Could not remove generated CV for {offer.title}: {exc}")
            await self.db.save_application(app)
