"""Job Hunter AI data models package."""

from app.models.schemas import (
    JobOffer, JobOfferCreate,
    CandidateProfile, CandidateProfileCreate,
    Application, ApplicationCreate, ApplicationApprove,
    CVAnalysis, HealthResponse,
)

__all__ = [
    "JobOffer", "JobOfferCreate",
    "CandidateProfile", "CandidateProfileCreate",
    "Application", "ApplicationCreate", "ApplicationApprove",
    "CVAnalysis", "HealthResponse",
]
