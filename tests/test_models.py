"""Tests for domain models."""
import hashlib
import pytest
from agent.core.models import Application, ApplicationStatus, JobOffer, Platform, RunReport


def test_job_offer_fingerprint_generated():
    offer = JobOffer(
        source=Platform.LINKEDIN,
        external_id="123",
        title="Software Engineer",
        company="Acme Corp",
        url="https://linkedin.com/jobs/123",
    )
    expected = hashlib.md5("linkedin:acme corp:software engineer".encode()).hexdigest()
    assert offer.fingerprint == expected


def test_job_offer_explicit_fingerprint():
    offer = JobOffer(
        source=Platform.INDEED,
        external_id="abc",
        title="Dev",
        company="X",
        url="https://example.com",
        fingerprint="custom_fp",
    )
    assert offer.fingerprint == "custom_fp"


def test_application_defaults():
    app = Application(job_offer_id="abc123", platform=Platform.LINKEDIN)
    assert app.status == ApplicationStatus.PENDING
    assert app.cv_path is None
    assert app.submitted_at is None


def test_run_report_defaults():
    report = RunReport()
    assert report.total_found == 0
    assert report.total_submitted == 0
    assert report.errors == []
