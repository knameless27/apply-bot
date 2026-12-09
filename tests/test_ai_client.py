"""Tests for the Qwen AI client.

The health_check and real API tests require LM Studio to be running.
They are marked with @pytest.mark.integration and skipped by default.
Unit tests use mocked responses.
"""
import json
import pytest
import pytest_asyncio
from unittest.mock import AsyncMock, MagicMock, patch

from agent.ai.qwen_client import QwenClient, _parse_json


# ── Unit tests (no network) ────────────────────────────────────────────────────

def test_parse_json_clean():
    raw = '{"match_score": 85, "matched_skills": ["Python"], "missing_skills": [], "keywords": [], "summary": "Great"}'
    result = _parse_json(raw, default={})
    assert result["match_score"] == 85
    assert "Python" in result["matched_skills"]


def test_parse_json_with_markdown_fence():
    raw = "```json\n{\"match_score\": 70}\n```"
    result = _parse_json(raw, default={"match_score": 0})
    assert result["match_score"] == 70


def test_parse_json_fallback_on_bad_json():
    result = _parse_json("not json at all", default={"ok": False})
    assert result == {"ok": False}


def test_parse_json_extracts_embedded_object():
    raw = "Here is the analysis: {\"match_score\": 50, \"matched_skills\": [\"SQL\"]} end"
    result = _parse_json(raw, default={})
    assert result["match_score"] == 50


@pytest.mark.asyncio
async def test_chat_strips_think_tags():
    client = QwenClient()
    mock_response = {
        "choices": [{
            "message": {
                "content": "<think>This is reasoning...</think>READY",
                "reasoning_content": None,
            }
        }]
    }

    mock_resp = MagicMock()
    mock_resp.json.return_value = mock_response
    mock_resp.raise_for_status = MagicMock()

    with patch("httpx.AsyncClient") as mock_client_class:
        mock_client = AsyncMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)
        mock_client.post = AsyncMock(return_value=mock_resp)
        mock_client_class.return_value = mock_client

        result = await client._chat([{"role": "user", "content": "test"}])
        assert result == "READY"
        assert "<think>" not in result


@pytest.mark.asyncio
async def test_analyze_offer_returns_dict():
    client = QwenClient()
    analysis_json = json.dumps({
        "match_score": 80,
        "matched_skills": ["Python", "FastAPI"],
        "missing_skills": ["Kubernetes"],
        "keywords": ["backend", "api"],
        "summary": "Good match for backend role.",
    })

    mock_resp = MagicMock()
    mock_resp.json.return_value = {"choices": [{"message": {"content": analysis_json}}]}
    mock_resp.raise_for_status = MagicMock()

    with patch("httpx.AsyncClient") as mock_client_class:
        mock_client = AsyncMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)
        mock_client.post = AsyncMock(return_value=mock_resp)
        mock_client_class.return_value = mock_client

        result = await client.analyze_offer(
            "We need a Python developer with FastAPI and Kubernetes",
            "I am a Python developer with FastAPI experience",
        )
        assert result["match_score"] == 80
        assert "Python" in result["matched_skills"]
        assert "Kubernetes" in result["missing_skills"]


@pytest.mark.asyncio
async def test_answer_question_returns_empty_for_unknown():
    client = QwenClient()
    mock_resp = MagicMock()
    mock_resp.json.return_value = {"choices": [{"message": {"content": "__UNKNOWN__"}}]}
    mock_resp.raise_for_status = MagicMock()

    with patch("httpx.AsyncClient") as mock_client_class:
        mock_client = AsyncMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)
        mock_client.post = AsyncMock(return_value=mock_resp)
        mock_client_class.return_value = mock_client

        result = await client.answer_question(
            "What is your expected salary?",
            cv_text="Andrés González, Software Engineer",
            offer_context="Salary: negotiable",
        )
        assert result == ""


# ── Integration tests (require LM Studio running) ─────────────────────────────

@pytest.mark.integration
@pytest.mark.asyncio
async def test_health_check_live():
    """Requires LM Studio running on 127.0.0.1:1234 with qwen3.5-4b."""
    client = QwenClient()
    result = await client.health_check()
    assert result is True, "LM Studio with qwen3.5-4b must be running"


@pytest.mark.integration
@pytest.mark.asyncio
async def test_live_analyze_offer():
    """Real call to Qwen3.5 4B."""
    client = QwenClient()
    result = await client.analyze_offer(
        offer_description=(
            "We are looking for a Python Backend Developer with experience in FastAPI, "
            "SQLAlchemy, and Docker. Knowledge of AWS is a plus."
        ),
        cv_text=(
            "Software Engineer with 3 years of experience in Python, FastAPI, "
            "PostgreSQL, and Docker. Familiar with REST APIs and microservices."
        ),
    )
    assert isinstance(result.get("match_score"), int)
    assert 0 <= result["match_score"] <= 100
    assert isinstance(result.get("matched_skills"), list)
