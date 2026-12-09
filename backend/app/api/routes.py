"""Job Hunter AI API routers."""

from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Query
from typing import List, Optional

from app.config import settings
from app.models.schemas import (
    JobOffer, JobOfferCreate,
    CandidateProfile, CandidateProfileCreate,
    Application, ApplicationCreate, ApplicationApprove,
    CVAnalysis, HealthResponse,
)

router = APIRouter()

# In-memory storage (replace with DB in production)
_job_offers: dict[str, JobOffer] = {}
_candidate_profiles: dict[str, CandidateProfile] = {}
_applications: dict[str, Application] = {}
_cv_analyses: dict[str, CVAnalysis] = {}


@router.get("/health", response_model=HealthResponse, tags=["health"])
def health():
    return HealthResponse(
        status="ok",
        orchestrator_connected=bool(settings.orchestrator_api_url),
        version=settings.app_version,
    )


# --- Job Offers ---

@router.post("/job-offers", response_model=JobOffer, status_code=201, tags=["job-offers"])
def create_job_offer(payload: JobOfferCreate):
    offer = JobOffer(**payload.model_dump())
    _job_offers[offer.id] = offer
    return offer


@router.get("/job-offers", response_model=List[JobOffer], tags=["job-offers"])
def list_job_offers(
    source: Optional[str] = Query(default=None),
    company: Optional[str] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=1000),
):
    offers = list(_job_offers.values())
    if source:
        offers = [o for o in offers if o.source == source]
    if company:
        offers = [o for o in offers if company.lower() in o.company.lower()]
    return offers[:limit]


@router.get("/job-offers/{offer_id}", response_model=JobOffer, tags=["job-offers"])
def get_job_offer(offer_id: str):
    offer = _job_offers.get(offer_id)
    if not offer:
        raise HTTPException(status_code=404, detail="Job offer not found")
    return offer


# --- Candidate Profiles ---

@router.post("/candidate-profiles", response_model=CandidateProfile, status_code=201, tags=["candidates"])
def create_candidate_profile(payload: CandidateProfileCreate):
    profile = CandidateProfile(**payload.model_dump())
    _candidate_profiles[profile.id] = profile
    return profile


@router.get("/candidate-profiles", response_model=List[CandidateProfile], tags=["candidates"])
def list_candidate_profiles():
    return list(_candidate_profiles.values())


@router.get("/candidate-profiles/{profile_id}", response_model=CandidateProfile, tags=["candidates"])
def get_candidate_profile(profile_id: str):
    profile = _candidate_profiles.get(profile_id)
    if not profile:
        raise HTTPException(status_code=404, detail="Candidate profile not found")
    return profile


# --- Applications ---

@router.post("/applications", response_model=Application, status_code=201, tags=["applications"])
def create_application(payload: ApplicationCreate):
    if payload.job_offer_id not in _job_offers:
        raise HTTPException(status_code=404, detail="Job offer not found")
    if payload.candidate_profile_id not in _candidate_profiles:
        raise HTTPException(status_code=404, detail="Candidate profile not found")

    app = Application(**payload.model_dump())
    _applications[app.id] = app
    return app


@router.get("/applications", response_model=List[Application], tags=["applications"])
def list_applications(status: Optional[str] = Query(default=None)):
    apps = list(_applications.values())
    if status:
        apps = [a for a in apps if a.status == status]
    return apps


@router.post("/applications/{app_id}/approve", response_model=Application, tags=["applications"])
def approve_application(app_id: str, payload: ApplicationApprove):
    app = _applications.get(app_id)
    if not app:
        raise HTTPException(status_code=404, detail="Application not found")
    if app.status != "pending_review":
        raise HTTPException(status_code=400, detail=f"Application status is '{app.status}', expected 'pending_review'")

    app.status = "ready_to_submit"
    app.reviewer = payload.reviewer
    app.approved_at = datetime.now(timezone.utc)
    return app


@router.post("/applications/{app_id}/submit", response_model=Application, tags=["applications"])
def submit_application(app_id: str):
    app = _applications.get(app_id)
    if not app:
        raise HTTPException(status_code=404, detail="Application not found")
    if app.status != "ready_to_submit":
        raise HTTPException(status_code=400, detail=f"Application status is '{app.status}', expected 'ready_to_submit'")

    app.status = "submitted"
    app.applied_at = datetime.now(timezone.utc)
    return app


# --- CV Analysis ---

@router.post("/cv-analysis", response_model=CVAnalysis, status_code=201, tags=["cv"])
def analyze_cv(job_offer_id: str):
    if job_offer_id not in _job_offers:
        raise HTTPException(status_code=404, detail="Job offer not found")

    analysis = CVAnalysis(
        job_offer_id=job_offer_id,
        match_score=75,
        matched_skills=["Python", "SQL"],
        missing_skills=["AWS", "Docker"],
        suggestions="Tailor your CV to highlight relevant experience.",
    )
    _cv_analyses[analysis.id] = analysis
    return analysis


@router.get("/cv-analysis/{analysis_id}", response_model=CVAnalysis, tags=["cv"])
def get_cv_analysis(analysis_id: str):
    analysis = _cv_analyses.get(analysis_id)
    if not analysis:
        raise HTTPException(status_code=404, detail="CV analysis not found")
    return analysis


__all__ = ["router"]
