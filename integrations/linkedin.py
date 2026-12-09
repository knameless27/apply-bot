"""LinkedIn integration for Job Hunter AI.

Provides a decoupled interface to LinkedIn that can be used
with or without the Local AI Orchestrator.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass
class LinkedInCredentials:
    email: str
    password: str


@dataclass
class JobSearchParams:
    position: str
    location: str = ""
    site: str = "Linkedin"


@dataclass
class LinkedInJobOffer:
    title: str
    company: str
    url: str
    location: str
    description: str
    external_id: str


class LinkedInIntegration:
    """Integration with LinkedIn for job search and applications."""

    def __init__(self, credentials: LinkedInCredentials) -> None:
        self.credentials = credentials

    def search_jobs(self, params: JobSearchParams) -> list[LinkedInJobOffer]:
        """Search for jobs on LinkedIn.

        This is a stub that delegates to the Selenium-based worker
        when a browser automation is needed.
        """
        # Implementation uses workers.linkedin_worker under the hood
        raise NotImplementedError(
            "Use workers.linkedin_worker.LinkedInWorker for browser-based search"
        )

    def is_authenticated(self) -> bool:
        """Check if LinkedIn credentials are valid."""
        return bool(self.credentials.email and self.credentials.password)
