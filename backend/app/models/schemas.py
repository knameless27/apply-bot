"""Job Hunter AI data models (Pydantic schemas)."""

from datetime import datetime, timezone
from typing import Any, Optional
from uuid import uuid4
from pydantic import BaseModel, ConfigDict, Field


def new_id() -> str:
    return uuid4().hex[:12]


class JobOffer(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str = Field(default_factory=new_id)
    source: str
    external_id: str
    title: str
    company: str
    url: str
    location: str = ""
    description: str = ""
    salary_min: Optional[int] = None
    salary_max: Optional[int] = None
    is_remote: bool = False
    posted_at: Optional[datetime] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    fingerprint: Optional[str] = None


class CandidateProfile(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str = Field(default_factory=new_id)
    name: str
    skills: list[str] = Field(default_factory=list)
    min_salary: int = 0
    remote_only: bool = False
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class Application(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str = Field(default_factory=new_id)
    job_offer_id: str
    candidate_profile_id: str
    status: str = "pending_review"  # pending_review, ready_to_submit, submitted, rejected
    platform: str = "linkedin"
    applied_at: Optional[datetime] = None
    reviewer: Optional[str] = None
    approved_at: Optional[datetime] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class CVAnalysis(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str = Field(default_factory=new_id)
    job_offer_id: str
    match_score: int = Field(ge=0, le=100)
    matched_skills: list[str] = Field(default_factory=list)
    missing_skills: list[str] = Field(default_factory=list)
    suggestions: str = ""
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


# Request/Response schemas

class JobOfferCreate(BaseModel):
    source: str
    external_id: str
    title: str
    company: str
    url: str
    location: str = ""
    description: str = ""
    salary_min: Optional[int] = None
    salary_max: Optional[int] = None
    is_remote: bool = False


class CandidateProfileCreate(BaseModel):
    name: str
    skills: list[str] = Field(default_factory=list)
    min_salary: int = 0
    remote_only: bool = False


class ApplicationCreate(BaseModel):
    job_offer_id: str
    candidate_profile_id: str
    platform: str = "linkedin"


class ApplicationApprove(BaseModel):
    reviewer: str = "human"


class HealthResponse(BaseModel):
    status: str
    orchestrator_connected: bool = False
    version: str
