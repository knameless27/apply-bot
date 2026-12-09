"""SQLite persistence layer using raw aiosqlite.

Stores job offers, applications and run reports across executions.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import aiosqlite

from agent.core.models import Application, ApplicationStatus, JobOffer, Platform, RunReport

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS job_offers (
    id          TEXT PRIMARY KEY,
    source      TEXT NOT NULL,
    external_id TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    title       TEXT NOT NULL,
    company     TEXT NOT NULL,
    url         TEXT NOT NULL,
    location    TEXT DEFAULT '',
    description TEXT DEFAULT '',
    salary      TEXT DEFAULT '',
    is_easy_apply INTEGER DEFAULT 0,
    found_at    TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_offers_fingerprint ON job_offers(fingerprint);
CREATE UNIQUE INDEX IF NOT EXISTS idx_offers_source_ext ON job_offers(source, external_id);

CREATE TABLE IF NOT EXISTS applications (
    id           TEXT PRIMARY KEY,
    job_offer_id TEXT NOT NULL,
    platform     TEXT NOT NULL,
    status       TEXT NOT NULL,
    cv_path      TEXT,
    error_message TEXT,
    created_at   TEXT NOT NULL,
    submitted_at TEXT,
    FOREIGN KEY (job_offer_id) REFERENCES job_offers(id)
);

CREATE INDEX IF NOT EXISTS idx_apps_offer ON applications(job_offer_id);

CREATE TABLE IF NOT EXISTS run_reports (
    run_id       TEXT PRIMARY KEY,
    started_at   TEXT NOT NULL,
    finished_at  TEXT,
    total_found  INTEGER DEFAULT 0,
    total_analyzed INTEGER DEFAULT 0,
    total_eligible INTEGER DEFAULT 0,
    total_cv_generated INTEGER DEFAULT 0,
    total_submitted INTEGER DEFAULT 0,
    total_failed  INTEGER DEFAULT 0,
    total_skipped INTEGER DEFAULT 0,
    total_duplicates INTEGER DEFAULT 0,
    errors       TEXT DEFAULT '[]'
);
"""


class Database:
    def __init__(self, db_path: Path) -> None:
        self.path = db_path
        self._db: Optional[aiosqlite.Connection] = None

    async def connect(self) -> None:
        self._db = await aiosqlite.connect(str(self.path))
        self._db.row_factory = aiosqlite.Row
        await self._db.executescript(SCHEMA)
        await self._db.commit()
        log.debug("Database connected: %s", self.path)

    async def close(self) -> None:
        if self._db:
            await self._db.close()

    # ── Offers ────────────────────────────────────────────────────────────────

    async def offer_exists(self, fingerprint: str) -> bool:
        assert self._db
        async with self._db.execute(
            "SELECT 1 FROM job_offers WHERE fingerprint=?", (fingerprint,)
        ) as cur:
            return await cur.fetchone() is not None

    async def save_offer(self, offer: JobOffer) -> bool:
        """Returns True if newly inserted, False if already existed."""
        assert self._db
        try:
            await self._db.execute(
                """INSERT INTO job_offers
                   (id,source,external_id,fingerprint,title,company,url,
                    location,description,salary,is_easy_apply,found_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    offer.id, offer.source.value, offer.external_id,
                    offer.fingerprint, offer.title, offer.company, offer.url,
                    offer.location, offer.description, offer.salary,
                    int(offer.is_easy_apply),
                    offer.found_at.isoformat(),
                ),
            )
            await self._db.commit()
            return True
        except aiosqlite.IntegrityError:
            return False

    async def get_offer(self, offer_id: str) -> Optional[JobOffer]:
        assert self._db
        async with self._db.execute(
            "SELECT * FROM job_offers WHERE id=?", (offer_id,)
        ) as cur:
            row = await cur.fetchone()
            return _row_to_offer(row) if row else None

    async def was_applied(self, offer_id: str) -> bool:
        """Check if a submitted application already exists for this offer."""
        assert self._db
        async with self._db.execute(
            "SELECT 1 FROM applications WHERE job_offer_id=? AND status=?",
            (offer_id, ApplicationStatus.SUBMITTED.value),
        ) as cur:
            return await cur.fetchone() is not None

    # ── Applications ──────────────────────────────────────────────────────────

    async def save_application(self, app: Application) -> None:
        assert self._db
        await self._db.execute(
            """INSERT OR REPLACE INTO applications
               (id,job_offer_id,platform,status,cv_path,error_message,created_at,submitted_at)
               VALUES (?,?,?,?,?,?,?,?)""",
            (
                app.id, app.job_offer_id, app.platform.value,
                app.status.value, app.cv_path, app.error_message,
                app.created_at.isoformat(),
                app.submitted_at.isoformat() if app.submitted_at else None,
            ),
        )
        await self._db.commit()

    async def list_applications(self, status: Optional[str] = None) -> list[Application]:
        assert self._db
        if status:
            async with self._db.execute(
                "SELECT * FROM applications WHERE status=? ORDER BY created_at DESC",
                (status,),
            ) as cur:
                rows = await cur.fetchall()
        else:
            async with self._db.execute(
                "SELECT * FROM applications ORDER BY created_at DESC"
            ) as cur:
                rows = await cur.fetchall()
        return [_row_to_app(r) for r in rows]

    # ── Run reports ───────────────────────────────────────────────────────────

    async def save_report(self, report: RunReport) -> None:
        assert self._db
        await self._db.execute(
            """INSERT OR REPLACE INTO run_reports
               (run_id,started_at,finished_at,total_found,total_analyzed,
                total_eligible,total_cv_generated,total_submitted,
                total_failed,total_skipped,total_duplicates,errors)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                report.run_id,
                report.started_at.isoformat(),
                report.finished_at.isoformat() if report.finished_at else None,
                report.total_found, report.total_analyzed, report.total_eligible,
                report.total_cv_generated, report.total_submitted,
                report.total_failed, report.total_skipped, report.total_duplicates,
                json.dumps(report.errors),
            ),
        )
        await self._db.commit()

    async def list_reports(self, limit: int = 10) -> list[dict]:
        assert self._db
        async with self._db.execute(
            "SELECT * FROM run_reports ORDER BY started_at DESC LIMIT ?", (limit,)
        ) as cur:
            rows = await cur.fetchall()
        result = []
        for r in rows:
            d = dict(r)
            d["errors"] = json.loads(d.get("errors", "[]"))
            result.append(d)
        return result


# ── Row converters ─────────────────────────────────────────────────────────────

def _row_to_offer(row: aiosqlite.Row) -> JobOffer:
    d = dict(row)
    return JobOffer(
        id=d["id"],
        source=Platform(d["source"]),
        external_id=d["external_id"],
        fingerprint=d["fingerprint"],
        title=d["title"],
        company=d["company"],
        url=d["url"],
        location=d.get("location", ""),
        description=d.get("description", ""),
        salary=d.get("salary", ""),
        is_easy_apply=bool(d.get("is_easy_apply", 0)),
        found_at=datetime.fromisoformat(d["found_at"]),
    )


def _row_to_app(row: aiosqlite.Row) -> Application:
    d = dict(row)
    return Application(
        id=d["id"],
        job_offer_id=d["job_offer_id"],
        platform=Platform(d["platform"]),
        status=ApplicationStatus(d["status"]),
        cv_path=d.get("cv_path"),
        error_message=d.get("error_message"),
        created_at=datetime.fromisoformat(d["created_at"]),
        submitted_at=(
            datetime.fromisoformat(d["submitted_at"]) if d.get("submitted_at") else None
        ),
    )
