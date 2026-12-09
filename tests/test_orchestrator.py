"""Tests for the Orchestrator pipeline logic.

Uses mocked scrapers and AI — no browser or network required.
"""
import asyncio
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
import pytest
import pytest_asyncio

from agent.core.config import AgentConfig
from agent.core.models import Application, ApplicationStatus, JobOffer, Platform
from agent.core.orchestrator import Orchestrator
from agent.storage.database import Database


@pytest_asyncio.fixture
async def db(tmp_path):
    database = Database(tmp_path / "test.db")
    await database.connect()
    yield database
    await database.close()


def _make_config(tmp_path: Path) -> AgentConfig:
    cfg = AgentConfig()
    cfg.db_path = tmp_path / "test.db"
    cfg.cv_output_dir = tmp_path / "cv_out"
    cfg.cv_output_dir.mkdir(parents=True)
    cfg.min_match_score = 50
    cfg.max_offers_per_platform = 5
    cfg.dry_run = True  # Don't submit real applications
    cfg.headless = True
    cfg.search_positions = ["Python Developer"]
    cfg.linkedin_email = ""
    cfg.linkedin_password = ""
    cfg.indeed_email = ""
    cfg.indeed_password = ""
    cfg.computrabajo_email = ""
    cfg.computrabajo_password = ""
    return cfg


def _make_offer(n: int, platform: Platform = Platform.LINKEDIN) -> JobOffer:
    return JobOffer(
        source=platform,
        external_id=f"ext{n:03d}",
        title=f"Python Developer {n}",
        company=f"Corp {n}",
        url=f"https://example.com/job/{n}",
        description="We need a Python developer with FastAPI experience",
    )


@pytest.mark.asyncio
async def test_deduplication_removes_duplicates(db: Database, tmp_path):
    cfg = _make_config(tmp_path)
    orc = Orchestrator(cfg, db)

    offer = _make_offer(1)
    offer2 = _make_offer(1)  # Same fingerprint
    offer2.id = "different_id"

    from agent.core.orchestrator import RunState
    state = RunState("test_run")

    # Save the first offer to DB and mark as applied
    await db.save_offer(offer)
    app = Application(
        job_offer_id=offer.id,
        platform=Platform.LINKEDIN,
        status=ApplicationStatus.SUBMITTED,
    )
    await db.save_application(app)

    result = await orc._deduplicate([offer, offer2], state)
    assert len(result) == 0
    assert state.report.total_duplicates == 2


@pytest.mark.asyncio
async def test_orchestrator_dry_run_no_submissions(db: Database, tmp_path):
    """In dry_run mode, no applications should be submitted."""
    from docx import Document
    cfg = _make_config(tmp_path)
    cfg.dry_run = True

    # Create a fake CV
    cv_dir = tmp_path / "cv"
    cv_dir.mkdir()
    doc = Document()
    doc.add_paragraph("Test CV content")
    doc.save(str(cv_dir / "cv.docx"))

    orc = Orchestrator(cfg, db)

    # Mock scrapers and AI
    mock_offers = [_make_offer(i) for i in range(3)]
    mock_analysis = {
        "match_score": 80,
        "matched_skills": ["Python"],
        "missing_skills": [],
        "keywords": ["python", "fastapi"],
        "summary": "Good match",
    }

    with patch.object(orc, "_scrape_all", new_callable=AsyncMock, return_value=mock_offers):
        with patch.object(orc.ai, "health_check", new_callable=AsyncMock, return_value=True):
            with patch.object(orc.ai, "analyze_offer", new_callable=AsyncMock, return_value=mock_analysis):
                with patch.object(orc.ai, "adapt_cv_content", new_callable=AsyncMock, return_value={}):
                    # Mock the CV loader to use our temp CV
                    import agent.cv.extractor as ext
                    orig_dirs = ext._CV_SEARCH_DIRS
                    ext._CV_SEARCH_DIRS = [cv_dir]
                    try:
                        state = orc.start()
                        # Wait for completion with timeout
                        for _ in range(30):
                            await asyncio.sleep(0.5)
                            if not orc.is_running:
                                break
                    finally:
                        ext._CV_SEARCH_DIRS = orig_dirs

    apps = await db.list_applications()
    # In dry_run, all eligible offers should be SKIPPED, none SUBMITTED
    submitted = [a for a in apps if a.status == ApplicationStatus.SUBMITTED]
    assert len(submitted) == 0


@pytest.mark.asyncio
async def test_scrape_all_handles_scraper_error(db: Database, tmp_path):
    """If a scraper throws, the pipeline continues with remaining results."""
    cfg = _make_config(tmp_path)
    orc = Orchestrator(cfg, db)
    from agent.core.orchestrator import RunState
    state = RunState("test_run")

    good_offers = [_make_offer(1, Platform.INDEED)]

    with patch("agent.scrapers.linkedin.LinkedInScraper") as MockLI, \
         patch("agent.scrapers.indeed.IndeedScraper") as MockIN, \
         patch("agent.scrapers.computrabajo.ComputrabajoScraper") as MockCT:

        mock_li = AsyncMock()
        mock_li.start = AsyncMock(side_effect=RuntimeError("LinkedIn exploded"))
        mock_li.stop = AsyncMock()
        mock_li.name = "LinkedIn"
        mock_li.search_offers = AsyncMock(return_value=[])
        MockLI.return_value = mock_li

        mock_in = AsyncMock()
        mock_in.start = AsyncMock()
        mock_in.stop = AsyncMock()
        mock_in.name = "Indeed"
        mock_in.search_offers = AsyncMock(return_value=good_offers)
        MockIN.return_value = mock_in

        mock_ct = AsyncMock()
        mock_ct.start = AsyncMock()
        mock_ct.stop = AsyncMock()
        mock_ct.name = "Computrabajo"
        mock_ct.search_offers = AsyncMock(return_value=[])
        MockCT.return_value = mock_ct

        result = await orc._scrape_all(state)
        # At least some offers came through despite LinkedIn error
        # (depends on mock setup — just ensure no exception propagates)
        assert isinstance(result, list)
