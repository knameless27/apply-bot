"""Domain models for the Job Hunter AI Agent."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Optional
import uuid


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _uid() -> str:
    return uuid.uuid4().hex[:12]


class ApplicationStatus(str, Enum):
    PENDING = "pending"
    CV_GENERATED = "cv_generated"
    SUBMITTED = "submitted"
    FAILED = "failed"
    SKIPPED = "skipped"
    DUPLICATE = "duplicate"
    CAPTCHA = "captcha_required"


class Platform(str, Enum):
    LINKEDIN = "linkedin"
    INDEED = "indeed"
    COMPUTRABAJO = "computrabajo"


@dataclass
class JobOffer:
    source: Platform
    external_id: str
    title: str
    company: str
    url: str
    description: str = ""
    location: str = ""
    salary: str = ""
    is_easy_apply: bool = False
    fingerprint: str = ""
    id: str = field(default_factory=_uid)
    found_at: datetime = field(default_factory=_now)

    def __post_init__(self) -> None:
        if not self.fingerprint:
            import hashlib
            raw = f"{self.source.value}:{self.company.lower()}:{self.title.lower()}"
            self.fingerprint = hashlib.md5(raw.encode()).hexdigest()


@dataclass
class CVAnalysis:
    job_offer_id: str
    match_score: int  # 0-100
    matched_skills: list[str] = field(default_factory=list)
    missing_skills: list[str] = field(default_factory=list)
    keywords: list[str] = field(default_factory=list)
    summary: str = ""
    id: str = field(default_factory=_uid)
    created_at: datetime = field(default_factory=_now)


@dataclass
class Application:
    job_offer_id: str
    platform: Platform
    status: ApplicationStatus = ApplicationStatus.PENDING
    cv_path: Optional[str] = None
    error_message: Optional[str] = None
    id: str = field(default_factory=_uid)
    created_at: datetime = field(default_factory=_now)
    submitted_at: Optional[datetime] = None


@dataclass
class RunReport:
    run_id: str = field(default_factory=_uid)
    started_at: datetime = field(default_factory=_now)
    finished_at: Optional[datetime] = None
    total_found: int = 0
    total_analyzed: int = 0
    total_eligible: int = 0
    total_cv_generated: int = 0
    total_submitted: int = 0
    total_failed: int = 0
    total_skipped: int = 0
    total_duplicates: int = 0
    errors: list[str] = field(default_factory=list)
