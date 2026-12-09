"""Qwen3.5 4B client via LM Studio OpenAI-compatible API.

Qwen3.5 is a thinking model — it emits reasoning inside <think> tags (or
reasoning_content field). This client strips thinking output and returns
only the final answer.  All CV information stays in the system prompt;
the model is explicitly instructed never to invent facts.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Optional

import httpx

log = logging.getLogger(__name__)

_SYSTEM_PROMPT = """You are a professional CV tailoring assistant.
Your job is to help adapt a candidate's CV and answer job application questions.

RULES — you must follow these without exception:
1. Only use information explicitly present in the candidate's profile provided to you.
2. Never invent job titles, companies, dates, technologies, certifications, degrees, or achievements.
3. If asked for information not in the profile, respond honestly: say it is not available or leave the field empty.
4. Never exaggerate skills or experience levels.
5. Write in the same language as the job offer description.
6. Be concise and professional.
7. When you output JSON, output ONLY valid JSON — no markdown fences, no commentary outside the JSON.
"""

_SCREENING_SYSTEM_PROMPT = """You help answer job-application screening fields.
Follow the configured preferences whenever they apply. The candidate authorizes you
to choose a plausible answer for preference questions that are not covered by the
configured preferences. This permission applies only to preferences such as
location, commute, relocation, work mode, schedule, and expected compensation.
For factual questions, use only the supplied CV and job context; if the answer is
not supported, leave it blank. Never invent work history, skills, education,
identity, legal work authorization, or contact details. Select only options listed
in the question. Return only the requested JSON.
"""

# Max chars to send to the model per field — keeps prompts manageable for a 4B model
_MAX_CV_CHARS = 1500
_MAX_OFFER_CHARS = 800


class QwenClient:
    """Thin async wrapper around the LM Studio OpenAI-compatible endpoint."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:1234/v1",
        model: str = "qwen3.5-4b",
        timeout: int = 120,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout

    async def _chat(
        self,
        messages: list[dict],
        max_tokens: int = 4096,
        temperature: float = 0.3,
        retries: int = 3,
        force_final: bool = False,
    ) -> str:
        """Send chat request, strip thinking tags, return clean content."""
        payload = {
            "model": self.model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        last_error: Optional[Exception] = None
        for attempt in range(retries):
            try:
                # Use read timeout separately since the model thinks for a long time
                timeout = httpx.Timeout(connect=10.0, read=float(self.timeout), write=30.0, pool=10.0)
                async with httpx.AsyncClient(timeout=timeout) as client:
                    if force_final and "qwen" in self.model.lower():
                        # LM Studio's chat template for Qwen3.5 may ignore the
                        # /no_think soft switch. A raw completion with an
                        # already-closed think block starts generation directly
                        # in the final-answer section.
                        try:
                            raw_resp = await client.post(
                                f"{self.base_url}/completions",
                                json={
                                    "model": self.model,
                                    "prompt": _qwen_final_prompt(messages),
                                    "max_tokens": max_tokens,
                                    "temperature": temperature,
                                    "stop": ["<|im_end|>", "<|im_start|>"],
                                },
                            )
                            raw_resp.raise_for_status()
                            raw_data = raw_resp.json()
                            raw_choice = raw_data.get("choices", [{}])[0]
                            raw_text = raw_choice.get("text") or (
                                (raw_choice.get("message") or {}).get("content", "")
                            )
                            raw_text = _strip_thinking(str(raw_text or ""))
                            if raw_text:
                                return raw_text
                            log.warning("Qwen raw completion returned empty text; falling back to chat")
                        except Exception as exc:
                            log.warning("Qwen raw completion unavailable (%s); falling back to chat", exc)

                    resp = await client.post(
                        f"{self.base_url}/chat/completions",
                        json=payload,
                    )
                    resp.raise_for_status()
                    data = resp.json()
                    choice = data["choices"][0]
                    message = choice.get("message") or {}
                    raw_content = message.get("content") or choice.get("text") or ""
                    if isinstance(raw_content, list):
                        content = "".join(
                            part.get("text", "")
                            for part in raw_content
                            if isinstance(part, dict)
                        )
                    else:
                        content = str(raw_content)
                    # Strip <think>…</think> blocks emitted by the thinking model
                    content = _strip_thinking(content)
                    if content:
                        return content

                    finish_reason = choice.get("finish_reason", "unknown")
                    reasoning = message.get("reasoning_content") or ""
                    last_error = RuntimeError(
                        f"Model returned empty content (finish_reason={finish_reason})"
                    )
                    if finish_reason == "length" and reasoning:
                        log.error(
                            "Model exhausted its output limit in reasoning (%d chars) without a final answer; "
                            "the /no_think switch may not be supported by this model runtime",
                            len(reasoning),
                        )
                        break
                    if attempt + 1 < retries:
                        wait = 2 ** attempt
                        log.warning(
                            "Model returned empty content (finish_reason=%s, reasoning_chars=%d); "
                            "retrying in %ds",
                            finish_reason, len(reasoning), wait,
                        )
                        await asyncio.sleep(wait)
                        continue
                    break
            except Exception as exc:
                last_error = exc
                wait = 2 ** attempt
                log.warning("QwenClient attempt %d/%d failed: %s — retrying in %ds", attempt + 1, retries, exc, wait)
                await asyncio.sleep(wait)
        raise RuntimeError(f"QwenClient failed after {retries} attempts: {last_error}")

    async def health_check(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(connect=5, read=5, write=5, pool=5)) as client:
                resp = await client.get(f"{self.base_url}/models")
                if resp.status_code != 200:
                    return False
                data = resp.json()
                models = [m["id"] for m in data.get("data", [])]
                return self.model in models
        except Exception:
            return False

    # ── Domain methods ────────────────────────────────────────────────────────

    async def analyze_offer(self, offer_description: str, cv_text: str) -> dict:
        """Extract requirements and compute match score against the CV.

        Returns a dict with keys:
          match_score (0-100), matched_skills, missing_skills, keywords, summary
        """
        messages = [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {
                "role": "user",
                "content": (
                    "CANDIDATE PROFILE (CV):\n"
                    f"{cv_text[:_MAX_CV_CHARS]}\n\n"
                    "JOB OFFER:\n"
                    f"{offer_description[:_MAX_OFFER_CHARS]}\n\n"
                    "Analyze the match between the candidate profile and the job offer.\n"
                    "Output ONLY a JSON object with this exact structure:\n"
                    '{"match_score": <0-100>, '
                    '"matched_skills": ["skill1", ...], '
                    '"missing_skills": ["skill1", ...], '
                    '"keywords": ["kw1", ...], '
                    '"summary": "<2-3 sentence summary>"}\n'
                    "/no_think"
                ),
            },
        ]
        raw = await self._chat(messages, max_tokens=2048, force_final=True)
        return _parse_json(raw, default={
            "match_score": 0,
            "matched_skills": [],
            "missing_skills": [],
            "keywords": [],
            "summary": raw[:300],
        })

    async def adapt_cv_content(
        self,
        cv_sections: dict[str, str],
        offer_description: str,
        keywords: list[str],
    ) -> dict[str, str]:
        """Rewrite CV sections to emphasise relevance to this offer.

        Returns a dict with the same keys as cv_sections, with adapted text.
        Only rewrites content already present — never adds invented facts.
        """
        kw_str = ", ".join(keywords[:20]) if keywords else "not specified"
        messages = [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {
                "role": "user",
                "content": (
                    "JOB OFFER:\n"
                    f"{offer_description[:_MAX_OFFER_CHARS]}\n\n"
                    "IMPORTANT KEYWORDS from this offer: " + kw_str + "\n\n"
                    "CURRENT CV SECTIONS:\n"
                    f"{json.dumps(cv_sections, ensure_ascii=False, indent=2)[:_MAX_CV_CHARS]}\n\n"
                    "Rewrite the CV sections to emphasise relevance to this offer.\n"
                    "Rules:\n"
                    "- Only use information already present in the sections.\n"
                    "- Do NOT add skills, jobs, or achievements not in the original.\n"
                    "- Naturally incorporate keywords where they honestly apply.\n"
                    "- Keep the same language as the original sections.\n"
                    "- Output ONLY a JSON object with the same keys as the input.\n"
                    "/no_think"
                ),
            },
        ]
        raw = await self._chat(messages, max_tokens=2048, force_final=True)
        result = _parse_json(raw, default=cv_sections)
        # Preserve the original section if the model returns a nested object,
        # list, or blank value where the DOCX/PDF generator expects text.
        adapted: dict[str, str] = {}
        for key, original in cv_sections.items():
            value = result.get(key, original)
            if isinstance(value, list) and all(isinstance(item, str) for item in value):
                value = "\n".join(value)
            if not isinstance(value, str) or not value.strip():
                log.warning("Qwen returned non-text content for CV section %r; keeping original", key)
                value = original
            adapted[key] = value
        return adapted

    async def answer_question(
        self,
        question: str,
        cv_text: str,
        offer_context: str,
    ) -> str:
        """Generate an honest answer to a job application question.

        If the answer cannot be derived from the CV, returns an empty string
        so the caller can flag it for manual review.
        """
        messages = [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {
                "role": "user",
                "content": (
                    "CANDIDATE PROFILE (CV):\n"
                    f"{cv_text[:_MAX_CV_CHARS]}\n\n"
                    "JOB OFFER CONTEXT:\n"
                    f"{offer_context[:500]}\n\n"
                    f"APPLICATION QUESTION: {question}\n\n"
                    "Write a professional, honest answer using only information from the profile.\n"
                    "If the information is not available, respond with the exact string: __UNKNOWN__\n"
                    "Output only the answer text, no preamble.\n"
                    "/no_think"
                ),
            },
        ]
        raw = await self._chat(messages, max_tokens=1024, force_final=True)
        if "__UNKNOWN__" in raw:
            return ""
        return raw.strip()

    async def answer_application_questions(
        self,
        questions: list[dict],
        preferences: dict[str, object],
        cv_text: str = "",
        offer_context: str = "",
    ) -> list[dict]:
        """Answer application fields using preferences and facts available in the CV."""
        messages = [
            {"role": "system", "content": _SCREENING_SYSTEM_PROMPT},
            {
                "role": "user",
                "content": (
                    "Answer these job-application fields. Treat configured preferences as the "
                    "candidate's truth. The candidate explicitly authorizes you to choose a "
                    "plausible answer when a preference question is not covered by the configured "
                    "preferences; this covers location, commute, relocation, work mode, schedule, "
                    "and expected compensation. This current authorization overrides conflicting "
                    "answering_rules about unspecified preference questions. For factual questions, use only the CV and job "
                    "context. Never invent experience, skills, education, identity, legal work "
                    "authorization, or contact details. If a factual answer is not supported, return "
                    "an empty value/choices list.\n\n"
                    f"CONFIGURED PREFERENCES:\n{json.dumps(preferences, ensure_ascii=False)}\n\n"
                    f"CV CONTEXT:\n{cv_text[:1200]}\n\n"
                    f"JOB CONTEXT:\n{offer_context[:600]}\n\n"
                    f"QUESTIONS AND EXACT AVAILABLE OPTIONS:\n{json.dumps(questions, ensure_ascii=False)}\n\n"
                    "Each question has a preference flag. Only when it is true may you invent a "
                    "plausible preference answer. For radio/select/checkbox questions, choose only "
                    "from the exact listed options. "
                    "For text fields, return a short value. Return exactly this JSON shape: "
                    '{"answers":[{"id":"q1","choices":["exact option"],"value":"text or empty"}]}\n'
                    "Choose one option for radio/select fields. For checkbox fields choose one or "
                    "more only when appropriate. Do not include explanations.\n/no_think"
                ),
            },
        ]
        raw = await self._chat(messages, max_tokens=2048, force_final=True)
        parsed = _parse_json(raw, default={"answers": []})
        answers = parsed.get("answers", [])
        return answers if isinstance(answers, list) else []


# ── Helper ─────────────────────────────────────────────────────────────────────

def _qwen_final_prompt(messages: list[dict]) -> str:
    """Render Qwen chat messages and pre-close its thinking block."""
    rendered = ""
    for message in messages:
        role = message.get("role", "user")
        content = message.get("content", "")
        rendered += f"<|im_start|>{role}\n{content}<|im_end|>\n"
    return rendered + "<|im_start|>assistant\n<think>\n\n</think>\n\n"


def _strip_thinking(text: str) -> str:
    """Remove Qwen reasoning tags and return only the final-answer portion."""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL)
    if "<think>" in text:
        text = text.split("<think>", 1)[0]
    return text.strip()


def _parse_json(text: str, default: dict) -> dict:
    """Try to parse a JSON object from raw LLM output."""
    # Remove possible markdown fences and any stray thinking tags.
    text = re.sub(r"```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"```", "", text)
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL)
    text = text.strip()
    if not text:
        log.debug("Model returned no JSON content")
        return default

    candidates = [text]
    # Extract balanced object candidates without being confused by braces in
    # quoted strings or escaped characters.
    for start, char in enumerate(text):
        if char != "{":
            continue
        depth = 0
        in_string = False
        escaped = False
        for end in range(start, len(text)):
            current = text[end]
            if in_string:
                if escaped:
                    escaped = False
                elif current == "\\":
                    escaped = True
                elif current == '"':
                    in_string = False
                continue
            if current == '"':
                in_string = True
            elif current == "{":
                depth += 1
            elif current == "}":
                depth -= 1
                if depth == 0:
                    candidates.append(text[start:end + 1])
                    break

    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            continue
    log.warning("Could not parse JSON from AI response: %s", text[:200])
    return default
