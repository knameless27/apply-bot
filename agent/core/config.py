"""Central configuration for the Job Hunter AI Agent.

Reads from .env at the project root. All secrets stay out of code.
"""
from __future__ import annotations

import os
import json
import logging
from pathlib import Path
from dataclasses import dataclass, field

ROOT = Path(__file__).resolve().parents[2]
log = logging.getLogger(__name__)


def _application_preferences() -> dict[str, object]:
    raw = os.environ.get("APPLICATION_PREFERENCES_JSON", "{}").strip()
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in ("'", '"'):
        raw = raw[1:-1]
    try:
        values = json.loads(raw or "{}")
    except json.JSONDecodeError as exc:
        log.warning("Invalid APPLICATION_PREFERENCES_JSON: %s", exc)
        return {}
    if not isinstance(values, dict):
        log.warning("APPLICATION_PREFERENCES_JSON must be a JSON object")
        return {}
    return {str(key): value for key, value in values.items() if value not in (None, "", [], {})}

# ──────────────────────────────────────────────
# .env loader (no pydantic-settings dependency here)
# ──────────────────────────────────────────────
def _load_env() -> None:
    env_file = ROOT / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        os.environ.setdefault(key.strip(), val.strip())


_load_env()


@dataclass
class AgentConfig:
    # LM Studio / Qwen
    ai_base_url: str = field(
        default_factory=lambda: os.environ.get("AI_BASE_URL", "http://127.0.0.1:1234/v1")
    )
    ai_model: str = field(
        default_factory=lambda: os.environ.get("AI_MODEL", "qwen3.5-4b")
    )
    ai_timeout: int = field(
        default_factory=lambda: int(os.environ.get("AI_TIMEOUT", "120"))
    )

    # Credentials — read from env, never hard-coded
    linkedin_email: str = field(
        default_factory=lambda: os.environ.get("LINKEDIN_EMAIL", "")
    )
    linkedin_password: str = field(
        default_factory=lambda: os.environ.get("LINKEDIN_PASSWORD", "")
    )
    indeed_email: str = field(
        default_factory=lambda: os.environ.get("INDEED_EMAIL", "")
    )
    indeed_password: str = field(
        default_factory=lambda: os.environ.get("INDEED_PASSWORD", "")
    )
    computrabajo_email: str = field(
        default_factory=lambda: os.environ.get("COMPUTRABAJO_EMAIL", "")
    )
    computrabajo_password: str = field(
        default_factory=lambda: os.environ.get("COMPUTRABAJO_PASSWORD", "")
    )

    # Search settings
    search_positions: list[str] = field(
        default_factory=lambda: [
            p.strip()
            for p in os.environ.get(
                "SEARCH_POSITIONS", "Software Engineer,Backend Developer"
            ).split(",")
            if p.strip()
        ]
    )
    search_location: str = field(
        default_factory=lambda: os.environ.get("SEARCH_LOCATION", "")
    )
    max_offers_per_platform: int = field(
        default_factory=lambda: int(os.environ.get("MAX_OFFERS_PER_PLATFORM", "20"))
    )
    min_match_score: int = field(
        default_factory=lambda: int(os.environ.get("MIN_MATCH_SCORE", "60"))
    )
    # Preferences for preference-style application screening questions.
    application_preferences: dict[str, object] = field(default_factory=_application_preferences)

    # Paths
    cv_output_dir: Path = field(
        default_factory=lambda: ROOT / "data" / "cv_output"
    )
    db_path: Path = field(
        default_factory=lambda: ROOT / "data" / "job_hunter.db"
    )
    log_dir: Path = field(
        default_factory=lambda: ROOT / "data" / "logs"
    )

    # Behaviour
    headless: bool = field(
        default_factory=lambda: os.environ.get("HEADLESS", "true").lower() != "false"
    )
    dry_run: bool = field(
        default_factory=lambda: os.environ.get("DRY_RUN", "false").lower() == "true"
    )
    concurrent_scrapers: int = field(
        default_factory=lambda: int(os.environ.get("CONCURRENT_SCRAPERS", "2"))
    )

    def ensure_dirs(self) -> None:
        self.cv_output_dir.mkdir(parents=True, exist_ok=True)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.log_dir.mkdir(parents=True, exist_ok=True)


config = AgentConfig()
config.ensure_dirs()
