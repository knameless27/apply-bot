"""Tests for the session manager."""
import json
import pytest
from pathlib import Path
from agent.storage.sessions import SessionManager, SUPPORTED


@pytest.fixture
def sessions(tmp_path):
    return SessionManager(tmp_path / "sessions")


def test_no_session_by_default(sessions):
    assert not sessions.has_session("linkedin")
    assert sessions.load_storage_state("linkedin") is None


def test_save_and_load_session(sessions):
    state = {"cookies": [{"name": "li_at", "value": "abc123", "domain": ".linkedin.com"}], "origins": []}
    sessions.save_storage_state("linkedin", state)

    assert sessions.has_session("linkedin")
    loaded = sessions.load_storage_state("linkedin")
    assert loaded["cookies"][0]["value"] == "abc123"


def test_session_info_after_save(sessions):
    state = {"cookies": [], "origins": []}
    sessions.save_storage_state("indeed", state)
    info = sessions.session_info("indeed")
    assert info["status"] == "saved"
    assert "saved_at" in info
    assert info["platform"] == "indeed"


def test_session_info_before_save(sessions):
    info = sessions.session_info("computrabajo")
    assert info["status"] == "no session"


def test_delete_session(sessions):
    state = {"cookies": [], "origins": []}
    sessions.save_storage_state("linkedin", state)
    assert sessions.has_session("linkedin")

    deleted = sessions.delete_session("linkedin")
    assert deleted is True
    assert not sessions.has_session("linkedin")


def test_delete_nonexistent_session(sessions):
    deleted = sessions.delete_session("linkedin")
    assert deleted is False


def test_all_sessions_returns_all_platforms(sessions):
    result = sessions.all_sessions()
    platforms = [r["platform"] for r in result]
    for p in SUPPORTED:
        assert p in platforms


def test_session_file_is_valid_json(sessions, tmp_path):
    state = {"cookies": [{"name": "token", "value": "xyz"}], "origins": []}
    sessions.save_storage_state("computrabajo", state)
    raw = sessions.session_path("computrabajo").read_text()
    parsed = json.loads(raw)
    assert parsed["cookies"][0]["name"] == "token"


def test_overwrites_existing_session(sessions):
    sessions.save_storage_state("linkedin", {"cookies": [{"value": "first"}], "origins": []})
    sessions.save_storage_state("linkedin", {"cookies": [{"value": "second"}], "origins": []})
    loaded = sessions.load_storage_state("linkedin")
    assert loaded["cookies"][0]["value"] == "second"


def test_corrupt_session_file_returns_none(sessions):
    sessions.session_path("linkedin").parent.mkdir(parents=True, exist_ok=True)
    sessions.session_path("linkedin").write_text("not valid json {{{{")
    result = sessions.load_storage_state("linkedin")
    assert result is None
