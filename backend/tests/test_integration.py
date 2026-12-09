"""Integration tests for Job Hunter AI backend."""

from fastapi.testclient import TestClient

from app.main import app


def test_health_endpoint():
    """Test the health endpoint returns ok status."""
    with TestClient(app) as client:
        resp = client.get("/api/health")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "ok"
        assert "version" in data


def test_root_endpoint():
    """Test the root endpoint."""
    with TestClient(app) as client:
        resp = client.get("/")
        assert resp.status_code == 200
        data = resp.json()
        assert data["name"] == "Job Hunter AI"


def test_job_offer_crud():
    """Test job offer create and list."""
    with TestClient(app) as client:
        # Create
        resp = client.post("/api/job-offers", json={
            "source": "linkedin",
            "external_id": "ext123",
            "title": "Software Engineer",
            "company": "Tech Corp",
            "url": "https://linkedin.com/jobs/ext123",
            "location": "Remote",
            "description": "Python developer role",
        })
        assert resp.status_code == 201
        offer = resp.json()
        assert offer["title"] == "Software Engineer"
        assert offer["id"] is not None

        # List
        resp = client.get("/api/job-offers")
        assert resp.status_code == 200
        offers = resp.json()
        assert len(offers) >= 1

        # Get by ID
        resp = client.get(f"/api/job-offers/{offer['id']}")
        assert resp.status_code == 200
        assert resp.json()["id"] == offer["id"]


def test_candidate_profile_crud():
    """Test candidate profile create and list."""
    with TestClient(app) as client:
        resp = client.post("/api/candidate-profiles", json={
            "name": "Juan Pérez",
            "skills": ["Python", "SQL", "Docker"],
            "min_salary": 50000,
            "remote_only": True,
        })
        assert resp.status_code == 201
        profile = resp.json()
        assert profile["name"] == "Juan Pérez"
        assert len(profile["skills"]) == 3

        resp = client.get("/api/candidate-profiles")
        assert resp.status_code == 200
        profiles = resp.json()
        assert len(profiles) >= 1


def test_application_flow():
    """Test full application lifecycle: create, approve, submit."""
    with TestClient(app) as client:
        # Create dependencies
        offer = client.post("/api/job-offers", json={
            "source": "linkedin",
            "external_id": "app_test_001",
            "title": "Dev Role",
            "company": "Test Co",
            "url": "https://example.com/job/1",
        }).json()

        profile = client.post("/api/candidate-profiles", json={
            "name": "Test User",
            "skills": ["Python"],
        }).json()

        # Create application
        resp = client.post("/api/applications", json={
            "job_offer_id": offer["id"],
            "candidate_profile_id": profile["id"],
            "platform": "linkedin",
        })
        assert resp.status_code == 201
        app_data = resp.json()
        assert app_data["status"] == "pending_review"

        # Approve
        resp = client.post(f"/api/applications/{app_data['id']}/approve", json={
            "reviewer": "human_reviewer",
        })
        assert resp.status_code == 200
        assert resp.json()["status"] == "ready_to_submit"

        # Submit
        resp = client.post(f"/api/applications/{app_data['id']}/submit")
        assert resp.status_code == 200
        assert resp.json()["status"] == "submitted"


def test_cv_analysis():
    """Test CV analysis endpoint."""
    with TestClient(app) as client:
        offer = client.post("/api/job-offers", json={
            "source": "linkedin",
            "external_id": "cv_test_001",
            "title": "Python Developer",
            "company": "Test Co",
            "url": "https://example.com/job/2",
        }).json()

        resp = client.post(f"/api/cv-analysis?job_offer_id={offer['id']}")
        assert resp.status_code == 201
        analysis = resp.json()
        assert analysis["job_offer_id"] == offer["id"]
        assert 0 <= analysis["match_score"] <= 100


def test_docs_endpoint():
    """Test that API docs are available."""
    with TestClient(app) as client:
        resp = client.get("/docs")
        assert resp.status_code == 200
