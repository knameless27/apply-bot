"""Persistent browser session manager.

Saves and loads Playwright storage states (cookies + localStorage) per platform.
Sessions are stored as JSON files in data/sessions/.

A session file contains everything Playwright needs to resume a logged-in
browser context — no password is ever stored here, only the session tokens
that the site itself issued.
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

log = logging.getLogger(__name__)

# Platforms with session support
SUPPORTED = ("linkedin", "indeed", "computrabajo")


class SessionManager:
    def __init__(self, sessions_dir: Path) -> None:
        self.dir = sessions_dir
        self.dir.mkdir(parents=True, exist_ok=True)
        try:
            self.dir.chmod(0o700)
        except OSError:
            log.warning("Could not restrict permissions on session directory")

    @staticmethod
    def _validate_platform(platform: str) -> str:
        if platform not in SUPPORTED:
            raise ValueError(f"Unsupported session platform: {platform}")
        return platform

    def session_path(self, platform: str) -> Path:
        self._validate_platform(platform)
        return self.dir / f"{platform}.json"

    def meta_path(self, platform: str) -> Path:
        self._validate_platform(platform)
        return self.dir / f"{platform}.meta.json"

    # ── Read ──────────────────────────────────────────────────────────────────

    def has_session(self, platform: str) -> bool:
        return self.session_path(platform).exists()

    def load_storage_state(self, platform: str) -> Optional[dict]:
        """Return the storage state dict for Playwright, or None if not saved."""
        p = self.session_path(platform)
        if not p.exists():
            return None
        try:
            return json.loads(p.read_text())
        except Exception as exc:
            log.warning("Could not read session for %s: %s", platform, exc)
            return None

    def session_info(self, platform: str) -> dict:
        """Return human-readable metadata about a saved session."""
        if not self.has_session(platform):
            return {"platform": platform, "status": "no session"}
        meta_p = self.meta_path(platform)
        if meta_p.exists():
            try:
                return json.loads(meta_p.read_text())
            except Exception:
                pass
        return {"platform": platform, "status": "saved (no metadata)"}

    # ── Write ─────────────────────────────────────────────────────────────────

    def save_storage_state(self, platform: str, state: dict) -> None:
        """Persist a Playwright storage state dict to disk."""
        target = self.session_path(platform)
        fd, temp_name = tempfile.mkstemp(prefix=f".{platform}-", dir=self.dir)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as temp_file:
                json.dump(state, temp_file, indent=2)
                temp_file.flush()
                os.fsync(temp_file.fileno())
            os.replace(temp_name, target)
            target.chmod(0o600)
        finally:
            if os.path.exists(temp_name):
                os.unlink(temp_name)
        meta = {
            "platform": platform,
            "status": "saved",
            "saved_at": datetime.now(timezone.utc).isoformat(),
        }
        meta_path = self.meta_path(platform)
        meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
        try:
            meta_path.chmod(0o600)
        except OSError:
            log.warning("Could not restrict permissions on session metadata")
        log.info("Session saved for %s", platform)

    def delete_session(self, platform: str) -> bool:
        deleted = False
        for p in (self.session_path(platform), self.meta_path(platform)):
            if p.exists():
                p.unlink()
                deleted = True
        return deleted

    # ── Summary ───────────────────────────────────────────────────────────────

    def all_sessions(self) -> list[dict]:
        return [self.session_info(p) for p in SUPPORTED]
