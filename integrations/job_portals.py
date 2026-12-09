"""Generic job portal integrations for Job Hunter AI.

Provides interfaces to multiple job portals beyond LinkedIn.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass
class JobPortalOffer:
    source: str
    external_id: str
    title: str
    company: str
    url: str
    location: str = ""
    description: str = ""


class JobPortalIntegration:
    """Base integration for job portals (Indeed, etc.)."""

    def __init__(self, source_name: str) -> None:
        self.source_name = source_name

    def search(self, position: str, location: str = "") -> list[JobPortalOffer]:
        """Search for jobs on the portal."""
        raise NotImplementedError
