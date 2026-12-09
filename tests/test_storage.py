"""Tests for the SQLite persistence layer."""
import pytest
import pytest_asyncio
import tempfile
from pathlib import Path
from datetime import datetime, timezone

from agent.core.models import Application, ApplicationStatus, JobOffer, Platform, RunReport
from agent.storage.database import Database


@pytest_asyncio.fixture
async def db():
    with tempfile.TemporaryDirectory() as tmpdir:
        db = Database(Path(tmpdir) / "test.db")
        await db.connect()
        yield db
        await db.close()


@pytest.mark.asyncio
async def test_save_and_exists(db: Database):
    offer = JobOffer(
        source=Platform.LINKEDIN,
        external_id="test001",
        title="Python Dev",
        company="Corp",
        url="https://example.com/1",
    )
    inserted = await db.save_offer(offer)
    assert inserted is True
    # Duplicate must return False
    inserted2 = await db.save_offer(offer)
    assert inserted2 is False


@pytest.mark.asyncio
async def test_offer_exists(db: Database):
    offer = JobOffer(
        source=Platform.INDEED,
        external_id="test002",
        title="Backend Dev",
        company="Startup",
        url="https://example.com/2",
    )
    assert not await db.offer_exists(offer.fingerprint)
    await db.save_offer(offer)
    assert await db.offer_exists(offer.fingerprint)


@pytest.mark.asyncio
async def test_was_applied_false_by_default(db: Database):
    offer = JobOffer(
        source=Platform.COMPUTRABAJO,
        external_id="test003",
        title="Dev",
        company="Co",
        url="https://example.com/3",
    )
    await db.save_offer(offer)
    assert not await db.was_applied(offer.id)


@pytest.mark.asyncio
async def test_save_and_retrieve_application(db: Database):
    offer = JobOffer(
        source=Platform.LINKEDIN,
        external_id="test004",
        title="Engineer",
        company="Corp",
        url="https://example.com/4",
    )
    await db.save_offer(offer)

    app = Application(
        job_offer_id=offer.id,
        platform=Platform.LINKEDIN,
        status=ApplicationStatus.SUBMITTED,
        submitted_at=datetime.now(timezone.utc),
    )
    await db.save_application(app)

    apps = await db.list_applications()
    assert len(apps) == 1
    assert apps[0].status == ApplicationStatus.SUBMITTED

    # was_applied should now be True
    assert await db.was_applied(offer.id)


@pytest.mark.asyncio
async def test_save_report(db: Database):
    report = RunReport()
    report.total_found = 10
    report.total_submitted = 3
    report.errors = ["error1"]
    report.finished_at = datetime.now(timezone.utc)
    await db.save_report(report)

    reports = await db.list_reports()
    assert len(reports) == 1
    assert reports[0]["total_found"] == 10
    assert reports[0]["total_submitted"] == 3
    assert "error1" in reports[0]["errors"]


@pytest.mark.asyncio
async def test_list_applications_by_status(db: Database):
    offer1 = JobOffer(source=Platform.LINKEDIN, external_id="a1", title="T1", company="C1", url="u1")
    offer2 = JobOffer(source=Platform.LINKEDIN, external_id="a2", title="T2", company="C2", url="u2")
    await db.save_offer(offer1)
    await db.save_offer(offer2)

    app1 = Application(job_offer_id=offer1.id, platform=Platform.LINKEDIN, status=ApplicationStatus.SUBMITTED)
    app2 = Application(job_offer_id=offer2.id, platform=Platform.LINKEDIN, status=ApplicationStatus.FAILED)
    await db.save_application(app1)
    await db.save_application(app2)

    submitted = await db.list_applications(status="submitted")
    assert len(submitted) == 1

    failed = await db.list_applications(status="failed")
    assert len(failed) == 1

    all_apps = await db.list_applications()
    assert len(all_apps) == 2
