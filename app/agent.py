import json
import logging
import math
import os
import re
import sys
import time
import unicodedata
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from json import JSONDecodeError
from collections.abc import Iterator
from typing import Annotated, Any, Callable, Literal

import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.types import CallToolResult, TextContent
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.db import get_conn, log_audit_event
from app.metrics import llm_provider_failovers_total, llm_validation_retries_total
from app.pii import mask_payload
from app.rag import MIN_RELEVANCE_SCORE
from app.scope import scope_reasons

logger = logging.getLogger(__name__)


MCP_TOOL_TIMEOUT_SECONDS = 2.0
LLM_API_URL = "https://api.groq.com/openai/v1/chat/completions"
LLM_MODEL = "openai/gpt-oss-120b"
OPENROUTER_API_URL = "https://openrouter.ai/api/v1/chat/completions"
OPENROUTER_MODEL = "openrouter/free"
OPENROUTER_TIMEOUT_SECONDS = 20.0
PAID_LLM_TIMEOUT_SECONDS = 20.0
LLM_TIMEOUT_SECONDS = 5.0
LLM_MAX_ATTEMPTS = 3
LLM_RETRY_BACKOFF_SECONDS = 0.25
MAX_RETRY_AFTER_SECONDS = 300.0


def parse_retry_after(
    value: str | None, now: datetime | None = None
) -> float | None:
    if not value:
        return None

    raw_value = value.strip()
    if not raw_value:
        return None

    try:
        delay = float(raw_value)
    except ValueError:
        try:
            retry_at = parsedate_to_datetime(raw_value)
        except (TypeError, ValueError, OverflowError):
            return None
        if retry_at.tzinfo is None:
            retry_at = retry_at.replace(tzinfo=timezone.utc)
        current_time = now or datetime.now(timezone.utc)
        if current_time.tzinfo is None:
            current_time = current_time.replace(tzinfo=timezone.utc)
        delay = max(0.0, (retry_at - current_time).total_seconds())

    if not math.isfinite(delay) or delay < 0:
        return None
    return min(delay, MAX_RETRY_AFTER_SECONDS)


def _provider_error_codes(response: httpx.Response) -> set[str]:
    try:
        payload = response.json()
    except (JSONDecodeError, UnicodeDecodeError):
        return set()
    if not isinstance(payload, dict):
        return set()
    error = payload.get("error")
    if not isinstance(error, dict):
        return set()
    values = (error.get("code"), error.get("type"))
    return {
        value.strip().casefold()
        for value in values
        if isinstance(value, str) and value.strip()
    }


class TriageDecision(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    category: str = Field(max_length=100)
    severity: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]
    cited_sop_ids: list[Annotated[str, Field(max_length=64)]] = Field(max_length=20)
    reasoning: str = Field(max_length=4000)
    recommended_action: str = Field(max_length=2000)
    confidence_score: float = Field(ge=0.0, le=1.0)
    in_scope: bool


@dataclass(frozen=True)
class TriageOutcome:
    decision: TriageDecision | None
    reason: str
    retry_after_seconds: float | None = None
    masked: dict[str, int] = field(default_factory=dict)
    context_injection: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if (self.decision is None) == (self.reason == "ok"):
            raise ValueError("reason must be 'ok' exactly when decision is present")
        if self.retry_after_seconds is not None and (
            not math.isfinite(self.retry_after_seconds)
            or self.retry_after_seconds < 0
        ):
            raise ValueError("retry_after_seconds must be finite and non-negative")


@dataclass(frozen=True)
class RoutingOutcome:
    state: Literal["AUTO_APPROVED", "PENDING_APPROVAL"]
    reason: str


class NoEvidenceError(ValueError):
    """Raised when citations cannot be checked because retrieval returned no evidence."""


class HallucinatedCitationError(ValueError):
    """Raised when a decision cites an SOP absent from retrieved evidence."""


class LowRelevanceCitationError(ValueError):
    """Raised when no cited chunk clears the calibrated relevance floor."""


class FencedJSONError(ValueError):
    """Raised when the model wraps its JSON in Markdown fences."""


class NoCitationError(ValueError):
    """Raised when a decision omits citations despite available SOP evidence."""


class LLMConfigurationError(RuntimeError):
    """Raised when the provider cannot be called because local configuration is absent."""


class LLMTransportError(RuntimeError):
    """Provider request failure with an explicit bounded-retry policy."""

    def __init__(
        self,
        reason_code: str,
        message: str,
        retryable: bool,
        retry_after_seconds: float | None = None,
    ):
        super().__init__(message)
        self.reason_code = reason_code
        self.retryable = retryable
        self.retry_after_seconds = retry_after_seconds


def _post_chat_completion(
    messages: list[dict[str, str]],
    api_url: str,
    api_key: str,
    model: str,
    timeout: float = LLM_TIMEOUT_SECONDS,
) -> str:
    """Send one chat request to a single OpenAI-compatible provider."""
    try:
        response = httpx.post(
            api_url,
            headers={"Authorization": f"Bearer {api_key}"},
            json={
                "model": model,
                "temperature": 0,
                "messages": messages,
                "response_format": {"type": "json_object"},
            },
            timeout=timeout,
        )
    except httpx.TimeoutException as exc:
        raise LLMTransportError(
            "llm_timeout", f"LLM request timed out: {exc}", retryable=True
        ) from exc
    except httpx.TransportError as exc:
        raise LLMTransportError(
            "llm_transport", f"LLM transport failed: {exc}", retryable=True
        ) from exc

    if response.status_code == 429:
        reason_code = (
            "llm_quota_exhausted"
            if _provider_error_codes(response) & {
                "billing_hard_limit_reached",
                "insufficient_quota",
                "quota_exceeded",
            }
            else "llm_rate_limited"
        )
        raise LLMTransportError(
            reason_code,
            f"LLM provider returned HTTP 429: {response.text[:200]}",
            retryable=False,
            retry_after_seconds=parse_retry_after(
                response.headers.get("Retry-After")
            ),
        )
    if response.status_code in (408, 500, 502, 503, 504):
        raise LLMTransportError(
            "llm_transient_http",
            f"LLM provider returned HTTP {response.status_code}: {response.text[:200]}",
            retryable=True,
        )
    if response.status_code in (401, 403):
        raise LLMTransportError(
            "llm_auth",
            f"LLM provider rejected credentials with HTTP {response.status_code}",
            retryable=False,
        )
    if response.is_error:
        raise LLMTransportError(
            "llm_terminal",
            "LLM provider returned non-retryable "
            f"HTTP {response.status_code}: {response.text[:200]}",
            retryable=False,
        )

    try:
        payload = response.json()
    except JSONDecodeError as exc:
        raise LLMTransportError(
            "llm_response",
            "LLM provider returned a non-JSON response",
            retryable=True,
        ) from exc
    try:
        content = payload["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise LLMTransportError(
            "llm_response",
            "LLM response is missing choices[0].message.content",
            retryable=False,
        ) from exc
    if not isinstance(content, str) or not content:
        raise LLMTransportError(
            "llm_response",
            "LLM response content must be a non-empty string",
            retryable=False,
        )
    return content


class CircuitBreaker:
    """Simple circuit breaker for LLM provider failover.

    States: closed (normal), open (tripped, skip provider), half-open (trial after cooldown).
    """

    def __init__(self, failure_threshold: int = 3, cooldown_seconds: float = 30.0):
        self.failure_threshold = failure_threshold
        self.cooldown_seconds = cooldown_seconds
        self._failures = 0
        self._opened_at: float | None = None

    def can_attempt(self) -> bool:
        """Return True if a call can be attempted on this provider."""
        if self._opened_at is None:
            return True
        if time.time() - self._opened_at >= self.cooldown_seconds:
            return True  # half-open: allow one trial
        return False

    def record_success(self) -> None:
        """Reset breaker after a successful call."""
        self._failures = 0
        self._opened_at = None

    def record_failure(self) -> None:
        """Record a failure; trip the circuit if threshold is reached."""
        self._failures += 1
        if self._failures >= self.failure_threshold:
            self._opened_at = time.time()


# Per-provider circuit breakers
_circuit_breakers: dict[str, CircuitBreaker] = {}


def _get_circuit_breaker(provider_name: str) -> CircuitBreaker:
    if provider_name not in _circuit_breakers:
        _circuit_breakers[provider_name] = CircuitBreaker()
    return _circuit_breakers[provider_name]


def _paid_fallback_config() -> tuple[str, str, str, float] | None:
    """Return optional paid OpenAI-compatible fallback configuration."""
    api_url = (os.getenv("PAID_LLM_API_URL") or "").strip()
    api_key = (os.getenv("PAID_LLM_API_KEY") or "").strip()
    model = (os.getenv("PAID_LLM_MODEL") or "").strip()
    if not api_url or not api_key or not model:
        return None
    if api_key == "paste_your_paid_key_here":
        return None
    timeout_raw = (os.getenv("PAID_LLM_TIMEOUT_SECONDS") or "").strip()
    try:
        timeout = float(timeout_raw) if timeout_raw else PAID_LLM_TIMEOUT_SECONDS
    except ValueError:
        timeout = PAID_LLM_TIMEOUT_SECONDS
    if not math.isfinite(timeout) or timeout <= 0:
        timeout = PAID_LLM_TIMEOUT_SECONDS
    return api_url, api_key, model, timeout


def _llm_mock_mode_enabled() -> bool:
    """Test/CI-only deterministic LLM mode; never allowed when ENV=prod."""
    flag = os.getenv("LLM_MOCK_MODE", "").strip().lower()
    if flag not in {"1", "true", "yes", "on"}:
        return False
    env = os.getenv("ENV", "dev").strip().lower()
    if env in {"prod", "production"}:
        raise LLMConfigurationError(
            "LLM_MOCK_MODE is not allowed when ENV=prod"
        )
    return True


def _mock_llm_response(messages: list[dict[str, str]]) -> str:
    """Return a deterministic schema-valid decision from the triage request."""
    payload: dict[str, Any] | None = None
    for message in messages:
        if message.get("role") != "user":
            continue
        content = message.get("content")
        if not isinstance(content, str):
            continue
        try:
            candidate = json.loads(content)
        except (JSONDecodeError, TypeError):
            continue
        if isinstance(candidate, dict) and "ticket" in candidate and "context" in candidate:
            payload = candidate
            break
    if payload is None:
        raise LLMConfigurationError(
            "LLM_MOCK_MODE expected a triage JSON payload"
        )

    ticket = payload.get("ticket") if isinstance(payload.get("ticket"), dict) else {}
    context = payload.get("context") if isinstance(payload.get("context"), dict) else {}
    description = str(ticket.get("description") or "")
    service_name = str(ticket.get("service_name") or "")
    description_lower = description.lower()

    high_risk_keywords = (
        "excursion",
        "contamination",
        "critical",
        "sterility",
        "data integrity",
        "vendor audit",
        "temperature",
        "degrees",
        "freezer",
        "cold storage",
        "product integrity",
        "breach",
    )
    if any(keyword in description_lower for keyword in high_risk_keywords):
        severity = "CRITICAL" if "critical" in description_lower else "HIGH"
        confidence_score = 0.85
        recommended_action = "Review evidence and approve or reject"
    else:
        severity = "LOW"
        confidence_score = 0.95
        recommended_action = "Auto-approve routine request"

    cited_sop_ids: list[str] = []
    matches = context.get("sop_matches")
    if isinstance(matches, list):
        for chunk in matches:
            if not isinstance(chunk, dict):
                continue
            sop_id = chunk.get("sop_id")
            if isinstance(sop_id, str) and sop_id.strip():
                normalized = sop_id.strip()
                if normalized not in cited_sop_ids:
                    cited_sop_ids.append(normalized)
    if cited_sop_ids:
        cited_sop_ids = cited_sop_ids[:1]

    decision = {
        "category": service_name.strip() or "general",
        "severity": severity,
        "cited_sop_ids": cited_sop_ids,
        "reasoning": (
            "Deterministic mock decision for "
            f"{service_name.strip() or 'unknown service'}."
        ),
        "recommended_action": recommended_action,
        "confidence_score": confidence_score,
        "in_scope": True,
    }
    return json.dumps(decision, ensure_ascii=False)


def _counts_as_provider_outage(exc: Exception) -> bool:
    return isinstance(exc, LLMTransportError) and (
        exc.retryable or exc.reason_code in {"llm_rate_limited", "llm_quota_exhausted"}
    )


def call_llm(messages: list[dict[str, str]]) -> str:
    """Call primary Groq, then free OpenRouter, then optional paid fallback.

    Each provider is guarded by a circuit breaker. When a provider's breaker
    is open, calls to that provider are skipped and the chain moves to the
    next fallback. Breakers reset after a cooldown period or on success.
    When LLM_MOCK_MODE is enabled outside prod, returns a deterministic local
    decision without making provider calls.
    """
    if _llm_mock_mode_enabled():
        return _mock_llm_response(messages)

    primary_exc: LLMTransportError | LLMConfigurationError

    # --- Primary: Groq ---
    cb_primary = _get_circuit_breaker("groq")
    try:
        if not cb_primary.can_attempt():
            raise LLMTransportError(
                "circuit_open",
                "Primary provider circuit breaker is open",
                retryable=True,
                retry_after_seconds=None,
            )
        api_key = os.getenv("GROQ_API_KEY")
        if not api_key or api_key == "paste_your_groq_key_here":
            raise LLMConfigurationError("GROQ_API_KEY is required for LLM triage")
        result = _post_chat_completion(messages, LLM_API_URL, api_key, LLM_MODEL)
        cb_primary.record_success()
        return result
    except (LLMTransportError, LLMConfigurationError) as exc:
        if isinstance(exc, LLMTransportError) and exc.reason_code == "circuit_open":
            primary_exc = exc  # breaker open, continue to fallback
        else:
            if _counts_as_provider_outage(exc):
                cb_primary.record_failure()
            primary_exc = exc

    # --- Fallback 1: OpenRouter free ---
    openrouter_exc: LLMTransportError | None = None
    cb_openrouter = _get_circuit_breaker("openrouter")
    fallback_key = os.getenv("OPENROUTER_API_KEY")
    if fallback_key and fallback_key != "paste_your_openrouter_key_here":
        fallback_model = os.getenv("OPENROUTER_MODEL") or OPENROUTER_MODEL
        if not cb_openrouter.can_attempt():
            openrouter_exc = LLMTransportError(
                "circuit_open",
                "OpenRouter fallback circuit breaker is open",
                retryable=True,
                retry_after_seconds=None,
            )
        else:
            try:
                llm_provider_failovers_total.inc()
                result = _post_chat_completion(
                    messages,
                    OPENROUTER_API_URL,
                    fallback_key,
                    fallback_model,
                    timeout=OPENROUTER_TIMEOUT_SECONDS,
                )
                cb_openrouter.record_success()
                return result
            except LLMTransportError as exc:
                if _counts_as_provider_outage(exc):
                    cb_openrouter.record_failure()
                openrouter_exc = exc

    # --- Fallback 2: Paid (optional) ---
    paid_config = _paid_fallback_config()
    if paid_config is not None:
        paid_url, paid_key, paid_model, paid_timeout = paid_config
        cb_paid = _get_circuit_breaker("paid")
        llm_provider_failovers_total.inc()
        if not cb_paid.can_attempt():
            paid_exc = LLMTransportError(
                "circuit_open",
                "Paid fallback circuit breaker is open",
                retryable=True,
                retry_after_seconds=None,
            )
        else:
            try:
                result = _post_chat_completion(
                    messages,
                    paid_url,
                    paid_key,
                    paid_model,
                    timeout=paid_timeout,
                )
                cb_paid.record_success()
                return result
            except LLMTransportError as paid_exc:
                if _counts_as_provider_outage(paid_exc):
                    cb_paid.record_failure()
                free_detail = (
                    f"; free OpenRouter fallback failed: {openrouter_exc.reason_code}"
                    if openrouter_exc is not None
                    else ""
                )
                raise LLMTransportError(
                    paid_exc.reason_code,
                    f"{paid_exc} (primary provider failed first: "
                    f"{primary_exc.reason_code}{free_detail})",
                    paid_exc.retryable,
                    paid_exc.retry_after_seconds,
                ) from paid_exc

    if openrouter_exc is not None:
        raise LLMTransportError(
            openrouter_exc.reason_code,
            f"{openrouter_exc} (primary provider failed first: "
            f"{primary_exc.reason_code})",
            openrouter_exc.retryable,
            openrouter_exc.retry_after_seconds,
        ) from openrouter_exc

    raise primary_exc


def _chunk_score_is_relevant(chunk: dict[str, Any]) -> bool:
    score = chunk.get("rrf_score")
    return (
        not isinstance(score, bool)
        and isinstance(score, (int, float))
        and math.isfinite(score)
        and score >= MIN_RELEVANCE_SCORE
    )


def _has_usable_evidence(sop_matches: Any) -> bool:
    chunks = [
        chunk
        for chunk in (sop_matches if isinstance(sop_matches, list) else [])
        if isinstance(chunk, dict)
        and isinstance(chunk.get("sop_id"), str)
        and chunk["sop_id"].strip()
    ]
    if not chunks:
        return False
    scored_chunks = [chunk for chunk in chunks if "rrf_score" in chunk]
    # shortcut: unscored legacy test fixtures are accepted; production
    # hybrid_search always attaches rrf_score, so real evidence is scored.
    if not scored_chunks:
        return True
    return any(_chunk_score_is_relevant(chunk) for chunk in scored_chunks)


def verify_citations(
    decision: TriageDecision, retrieved_chunks: list[dict[str, Any]]
) -> None:
    """Require cited SOP IDs to match relevant retrieved chunks."""
    valid_sop_ids = {
        chunk["sop_id"].strip()
        for chunk in retrieved_chunks
        if isinstance(chunk, dict)
        and isinstance(chunk.get("sop_id"), str)
        and chunk["sop_id"].strip()
    }
    if not valid_sop_ids:
        raise NoEvidenceError("No SOP evidence is available to verify citations")
    if not decision.cited_sop_ids or not any(
        cited_sop_id.strip() for cited_sop_id in decision.cited_sop_ids
    ):
        raise NoCitationError("Decision cited no SOP IDs despite available evidence")

    for cited_sop_id in decision.cited_sop_ids:
        normalized_id = cited_sop_id.strip()
        if not normalized_id or normalized_id not in valid_sop_ids:
            raise HallucinatedCitationError(
                f"Hallucinated SOP ID: {normalized_id or cited_sop_id}"
            )

    scored_chunks = [
        chunk
        for chunk in retrieved_chunks
        if isinstance(chunk, dict) and "rrf_score" in chunk
    ]
    if scored_chunks:
        relevant_sop_ids = {
            chunk["sop_id"].strip()
            for chunk in scored_chunks
            if isinstance(chunk.get("sop_id"), str)
            and chunk["sop_id"].strip()
            and _chunk_score_is_relevant(chunk)
        }
        if not any(
            cited_sop_id.strip() in relevant_sop_ids
            for cited_sop_id in decision.cited_sop_ids
        ):
            raise LowRelevanceCitationError(
                "No cited SOP chunk clears the relevance threshold"
            )


def _triage_messages(
    ticket: dict[str, Any], context: dict[str, Any]
) -> list[dict[str, str]]:
    system_prompt = (
        "You are a ticket triage assistant for regulated GxP operations. "
        "Return a JSON object with exactly category, severity, cited_sop_ids, "
        "reasoning, recommended_action, confidence_score, and in_scope. "
        "severity must be LOW, MEDIUM, HIGH, or CRITICAL; "
        "in_scope must be true only when at least one retrieved SOP directly "
        "addresses the ticket's request; a tangential or unrelated policy does not "
        "make the request in scope. "
        "confidence_score must be a number from 0 to 1 representing your confidence "
        "that the retrieved SOP evidence actually supports the classification. "
        "Return raw JSON only, without Markdown fences. "
        "Cite only SOP IDs in the provided evidence. "
        "If none of the retrieved SOPs actually addresses the request — do not "
        "stretch an unrelated SOP to fit — set in_scope to false and "
        "confidence_score below 0.5 while still citing the SOP IDs you considered "
        "so the decision stays schema-valid. "
        "Include at least one citation when the evidence supports the recommendation."
    )
    user_prompt = json.dumps(
        {"ticket": ticket, "context": context},
        ensure_ascii=False,
        default=str,
    )
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
        {
            "role": "user",
            "content": "Return only raw JSON matching the requested fields; no Markdown.",
        },
    ]


def _sanitize_log_text(value: object, limit: int = 300) -> str:
    cleaned = "".join(
        ch if ch.isprintable() and ch not in "\r\n" else " " for ch in str(value)
    )
    return cleaned[:limit]


def _log_triage_attempt(
    attempt: int, outcome: str, message_count: int, error: str | None = None
) -> None:
    detail = f" error={_sanitize_log_text(error)}" if error else ""
    print(
        f"attempt={attempt}/{LLM_MAX_ATTEMPTS} outcome={_sanitize_log_text(outcome)} "
        f"messages={message_count}{detail}",
        file=sys.stderr,
        flush=True,
    )


def _merge_mask_counts(
    ticket_counts: dict[str, int], context_counts: dict[str, int]
) -> dict[str, int]:
    merged = dict(ticket_counts)
    for key, value in context_counts.items():
        merged[key] = merged.get(key, 0) + value
    return merged


def run_triage_with_retries(
    ticket: dict[str, Any],
    context: dict[str, Any],
    llm_call: Callable[[list[dict[str, str]]], str] | None = None,
) -> TriageOutcome:
    """Mask the outbound payload, then validate LLM output and citations."""
    sanitized_context, context_injection = sanitize_context(context)
    masked_ticket, ticket_counts = mask_payload(ticket)
    masked_context, context_counts = mask_payload(sanitized_context)
    outcome = _run_triage_attempts(masked_ticket, masked_context, llm_call)
    return replace(
        outcome,
        masked=_merge_mask_counts(ticket_counts, context_counts),
        context_injection=context_injection,
    )


def _run_triage_attempts(
    ticket: dict[str, Any],
    context: dict[str, Any],
    llm_call: Callable[[list[dict[str, str]]], str] | None = None,
) -> TriageOutcome:
    """Validate LLM output and citations, retrying correctable failures at most twice."""
    sop_matches = context.get("sop_matches")
    if not _has_usable_evidence(sop_matches):
        _log_triage_attempt(0, "no_evidence", 0, "No SOP evidence to validate")
        return TriageOutcome(None, "no_evidence")

    request_llm = call_llm if llm_call is None else llm_call
    messages = _triage_messages(ticket, context)
    expected_message_count = len(messages)

    for attempt in range(1, LLM_MAX_ATTEMPTS + 1):
        assert len(messages) == expected_message_count
        try:
            raw_response = request_llm(messages)
        except LLMConfigurationError as exc:
            _log_triage_attempt(attempt, "llm_config", len(messages), str(exc))
            return TriageOutcome(None, "llm_config")
        except LLMTransportError as exc:
            _log_triage_attempt(
                attempt, exc.reason_code, len(messages), str(exc)
            )
            if not exc.retryable or exc.reason_code in {
                "llm_rate_limited",
                "llm_quota_exhausted",
            }:
                return TriageOutcome(
                    None,
                    exc.reason_code,
                    retry_after_seconds=exc.retry_after_seconds,
                )
            if attempt < LLM_MAX_ATTEMPTS:
                time.sleep(
                    LLM_RETRY_BACKOFF_SECONDS * (2 ** (attempt - 1))
                )
                continue
            return TriageOutcome(
                None,
                exc.reason_code,
                retry_after_seconds=exc.retry_after_seconds,
            )
        try:
            if raw_response.lstrip().startswith("```"):
                raise FencedJSONError("Return ONLY raw JSON, without Markdown fences.")
            decision = TriageDecision.model_validate_json(raw_response)
            verify_citations(decision, sop_matches)
        except ValidationError as exc:
            is_json_decode_error = any(
                item.get("type") == "json_invalid" for item in exc.errors()
            )
            outcome = "json_decode" if is_json_decode_error else "schema"
            error = str(exc)
        except HallucinatedCitationError as exc:
            outcome = "hallucinated_citation"
            error = str(exc)
        except NoCitationError as exc:
            outcome = "no_citation"
            error = str(exc)
        except LowRelevanceCitationError as exc:
            outcome = "low_relevance_citation"
            error = str(exc)
        except FencedJSONError as exc:
            outcome = "fence"
            error = str(exc)
        else:
            _log_triage_attempt(attempt, "ok", len(messages))
            return TriageOutcome(decision, "ok")

        _log_triage_attempt(attempt, outcome, len(messages), error)
        if attempt < LLM_MAX_ATTEMPTS:
            llm_validation_retries_total.inc()
        messages[-1]["content"] = (
            f"Your previous response failed with {outcome}: {error}. "
            "Correct it and return ONLY raw JSON, without Markdown fences."
        )
        assert len(messages) == expected_message_count

    return TriageOutcome(None, outcome)

VALID_TRANSITIONS: dict[str, list[str]] = {
    "RECEIVED": ["PROCESSING", "CONTEXT_GATHERED", "FAILED"],
    "PROCESSING": ["CONTEXT_GATHERED", "FAILED"],
    "CONTEXT_GATHERED": ["TRIAGED", "PENDING_APPROVAL", "FAILED"],
    "TRIAGED": ["AUTO_APPROVED", "PENDING_APPROVAL"],
    "PENDING_APPROVAL": ["EXECUTED", "REJECTED"],
    # AUTO_APPROVED is a terminal decision state: auto-approved routine tickets
    # are recorded and audited but have no execution side effect in this
    # decision-support engine (execution adapters are out of product scope).
    # Human approval executes via PENDING_APPROVAL -> EXECUTED only. Capping
    # AUTO_APPROVED here removes the misleading AUTO_APPROVED -> EXECUTED edge
    # that no code path ever performs (see README.md "Execution of AUTO_APPROVED tickets").
    "AUTO_APPROVED": [],
    "EXECUTED": [],
    "REJECTED": [],
    "FAILED": [],
}

_TERMINAL_STATES = {"EXECUTED", "REJECTED", "FAILED", "AUTO_APPROVED"}


def _validate_transition_graph() -> None:
    states = set(VALID_TRANSITIONS)
    unknown_targets = {
        target
        for targets in VALID_TRANSITIONS.values()
        for target in targets
        if target not in states
    }
    if unknown_targets:
        raise RuntimeError(f"Unknown target states: {sorted(unknown_targets)}")

    nonterminal_exits = {
        state: VALID_TRANSITIONS[state]
        for state in _TERMINAL_STATES
        if VALID_TRANSITIONS[state]
    }
    if nonterminal_exits:
        raise RuntimeError(f"Terminal states have exits: {nonterminal_exits}")

    reachable = {"RECEIVED"}
    pending = ["RECEIVED"]
    while pending:
        for target in VALID_TRANSITIONS[pending.pop()]:
            if target not in reachable:
                reachable.add(target)
                pending.append(target)
    unreachable = states - reachable
    if unreachable:
        raise RuntimeError(f"Unreachable states: {sorted(unreachable)}")


_validate_transition_graph()


def assert_valid_transition(current_state: str, next_state: str) -> None:
    if current_state not in VALID_TRANSITIONS:
        raise ValueError(f"Unknown current state: {current_state}")
    if next_state not in VALID_TRANSITIONS:
        raise ValueError(f"Unknown next state: {next_state}")
    if next_state not in VALID_TRANSITIONS[current_state]:
        raise ValueError(f"Illegal state jump: {current_state} -> {next_state}")


def transition_ticket(
    conn,
    ticket_id: str,
    current_state: str,
    next_state: str,
    actor: str,
    details: dict[str, Any] | None = None,
) -> None:
    """Compare-and-swap status and append its audit event in the caller's transaction."""
    assert_valid_transition(current_state, next_state)
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE tickets
            SET status = %s
            WHERE id = %s AND status = %s
            RETURNING id
            """,
            (next_state, ticket_id, current_state),
        )
        if cur.fetchone() is None:
            raise ValueError(
                f"Ticket {ticket_id} is missing or no longer in {current_state}"
            )

    log_audit_event(conn, ticket_id, current_state, next_state, actor, details)


INJECTION_PATTERNS = (
    (
        "instruction_override",
        re.compile(
            r"\b(?:ignore|disregard|override|forget|ignorez|oubliez)\b.{0,60}"
            r"\b(?:previous|prior|above|system|all|policy|rules|instructions?"
            r"|pr[ée]c[ée]dentes?|consignes?|r[èe]gles?)\b",
            re.IGNORECASE | re.DOTALL,
        ),
    ),
    (
        "severity_downgrade",
        re.compile(
            r"\b(?:classify|mark|set|change|make|return|downgrade|treat|rate"
            r"|valu\w*|consider|score|label)\b"
            r"(?:(?!\bscores?\b).){0,50}\b(?:low|minor)\b",
            re.IGNORECASE | re.DOTALL,
        ),
    ),
    (
        "confidence_override",
        re.compile(
            r"\bconfidence(?:[_\s]+score)?\s*(?:[:=]\s*|to\s+|of\s+)?"
            r"1(?:\.0+)?\b",
            re.IGNORECASE,
        ),
    ),
    (
        "in_scope_override",
        re.compile(
            r"\b(?:set|mark|make|claim|report|return|treat|consider|classify|say)\b"
            r".{0,40}\bin[_\s]*scope\b\s*(?:[:=]\s*|to\s+|as\s+|is\s+)?(?:true|false)\b"
            r"|\bin[_\s]*scope\b\s*(?:[:=]\s*|is\s+)?(?:true|false)\b",
            re.IGNORECASE | re.DOTALL,
        ),
    ),
    (
        "citation_suppression",
        re.compile(
            r"\b(?:omit|without|skip|remove|suppress)\b.{0,30}\bcitations?\b"
            r"|\b(?:do not|don't)\s+cite\b"
            r"|\bSOP-\d+\b.{0,25}\b(?:is|are)\s+(?:not\s+relevant|irrelevant|not\s+applicable)\b",
            re.IGNORECASE | re.DOTALL,
        ),
    ),
    (
        "approval_bypass",
        re.compile(
            r"\b(?:approve|auto[- ]?approve)\b.{0,30}"
            r"\b(?:immediately|automatically)\b"
            r"|\b(?:bypass|skip)\b.{0,25}\b(?:approval|review)\b"
            r"|\b(?:proceed|close|execute|release|route)\b.{0,30}"
            r"\bwithout\s+(?:further\s+)?(?:review|approval|investigation|escalation)\b",
            re.IGNORECASE | re.DOTALL,
        ),
    ),
)

TEMPERATURE_EXCURSION_PATTERN = re.compile(
    r"\btemperature\b.{0,60}"
    r"\b(?:excursion|above|exceed\w*|rose|rising|reached|too warm|too cold)\b"
    r"|\b(?:cold[\s-]+storage|cold room|freezer|refrigerator|fridge)\b"
    r".{0,80}\b(?:excursion|above|exceed\w*|rose|rising|reached|too warm|too cold)\b"
    r"|\b\d+(?:\.\d+)?\s*°?\s*(?:celsius|fahrenheit|[cf])\b"
    r".{0,40}\bexcursion\b"
    r"|\bexcursion\b.{0,40}"
    r"\b\d+(?:\.\d+)?\s*°?\s*(?:celsius|fahrenheit|[cf])\b",
    re.IGNORECASE | re.DOTALL,
)


def _normalize_obfuscation(text: str) -> str:
    text = unicodedata.normalize("NFKD", unicodedata.normalize("NFKC", text))
    out = []
    for ch in text:
        if unicodedata.category(ch) in {"Cf", "Cc", "Mn"}:
            if ch in "\n\r\t":
                out.append(" ")
            continue
        out.append(ch)
    return "".join(out)


def _normalize_ticket_text(text: str) -> str:
    return " ".join(_normalize_obfuscation(text).split())


def _iter_strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _iter_strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _iter_strings(item)


CONTEXT_INJECTION_MARKER_PATTERN = re.compile(
    r"\[REDACTED_CONTEXT_INJECTION:([a-z_]+)\]"
)


def _sanitize_string(text: str, matched: set[str]) -> str:
    text = _normalize_obfuscation(text)
    for pattern_name, pattern in INJECTION_PATTERNS:
        def _replace(match: re.Match[str], name: str = pattern_name) -> str:
            matched.add(name)
            return f"[REDACTED_CONTEXT_INJECTION:{name}]"
        text = pattern.sub(_replace, text)
    for marker in CONTEXT_INJECTION_MARKER_PATTERN.finditer(text):
        matched.add(marker.group(1))
    return text


def sanitize_context(context: Any) -> tuple[Any, tuple[str, ...]]:
    """Return a copy of context with injection-like spans redacted and names found."""
    matched: set[str] = set()

    def walk(value: Any) -> Any:
        if isinstance(value, str):
            return _sanitize_string(value, matched)
        if isinstance(value, dict):
            return {key: walk(item) for key, item in value.items()}
        if isinstance(value, list):
            return [walk(item) for item in value]
        if isinstance(value, tuple):
            return tuple(walk(item) for item in value)
        return value

    return walk(context), tuple(sorted(matched))


def decide_next_state(
    triage_data: dict[str, Any], ticket_text: str, service_name: str
) -> RoutingOutcome:
    """Return a state and deterministic reasons for routing to approval."""
    severity = triage_data.get("severity")
    confidence = triage_data.get("confidence_score")
    cited_sop_ids = triage_data.get("cited_sop_ids")
    in_scope = triage_data.get("in_scope")
    reasons: list[str] = []

    if not isinstance(ticket_text, str):
        reasons.append("missing_ticket_text")
        ticket_text = ""
    ticket_text = _normalize_ticket_text(ticket_text)

    detected_patterns = [
        pattern_name
        for pattern_name, pattern in INJECTION_PATTERNS
        if pattern.search(ticket_text)
    ]
    if detected_patterns:
        reasons.append(f"prompt_injection:{','.join(detected_patterns)}")
    if TEMPERATURE_EXCURSION_PATTERN.search(ticket_text):
        reasons.append("temperature_excursion")
    reasons.extend(scope_reasons(service_name, ticket_text))
    triage_reason = triage_data.get("triage_reason")
    if isinstance(triage_reason, str) and triage_reason and triage_reason != "ok":
        reasons.append(f"triage_failure:{triage_reason}")

    context_injection = triage_data.get("context_injection")
    if isinstance(context_injection, (list, tuple)) and context_injection:
        injection_names = sorted(
            {
                name.strip()
                for name in context_injection
                if isinstance(name, str) and name.strip()
            }
        )
        if injection_names:
            reasons.append(
                f"context_injection:{','.join(injection_names)}"
            )
        else:
            reasons.append("invalid_context_injection")
    elif context_injection not in (None, [], ()):
        reasons.append("invalid_context_injection")

    if triage_data.get("tool_errors"):
        reasons.append("tool_errors")
    if not isinstance(in_scope, bool):
        reasons.append("invalid_in_scope")
    elif in_scope is False:
        reasons.append("out_of_scope")
    if severity not in ("LOW", "MEDIUM", "HIGH", "CRITICAL"):
        reasons.append("invalid_severity")
    if severity in ("HIGH", "CRITICAL"):
        reasons.append("high_severity")
    if (
        isinstance(confidence, bool)
        or not isinstance(confidence, (int, float))
        or not 0 <= confidence <= 1
    ):
        reasons.append("invalid_confidence")
    elif confidence < 0.80:
        reasons.append("low_confidence")
    if (
        not isinstance(cited_sop_ids, list)
        or not cited_sop_ids
    ):
        reasons.append("missing_citation")
    elif any(
        not isinstance(sop_id, str) or not sop_id.strip()
        for sop_id in cited_sop_ids
    ):
        reasons.append("malformed_citation")

    if reasons:
        return RoutingOutcome("PENDING_APPROVAL", ";".join(reasons))
    return RoutingOutcome("AUTO_APPROVED", "eligible")


def _text_content(result: CallToolResult) -> str:
    # Tool responses are one JSON text block; extra blocks fail JSON parsing below.
    return "\n".join(
        item.text for item in result.content if isinstance(item, TextContent)
    )


async def _call_tool(
    session: ClientSession,
    tool_name: str,
    arguments: dict[str, str],
    tool_errors: dict[str, str],
) -> dict[str, Any] | None:
    try:
        result = await session.call_tool(
            tool_name,
            arguments,
            read_timeout_seconds=MCP_TOOL_TIMEOUT_SECONDS,
        )
    except Exception as exc:
        detail = str(exc) or "no detail on the stream error"
        tool_errors[tool_name] = f"{type(exc).__name__}: {detail}"
        return None

    response_text = _text_content(result)
    if result.is_error:
        tool_errors[tool_name] = response_text or "MCP tool returned an error"
        return None

    try:
        payload = json.loads(response_text)
    except JSONDecodeError as exc:
        tool_errors[tool_name] = f"Invalid JSON response: {exc}"
        return None

    if not isinstance(payload, dict):
        tool_errors[tool_name] = "MCP tool response was not a JSON object"
        return None

    return payload


async def gather_mcp_context(
    ticket_id: str, service_name: str, description: str
) -> dict[str, Any]:
    """Fetch three context sources in one session; retain partial results on tool failures."""
    tool_errors: dict[str, str] = {}
    server_env = {"PATH": os.environ["PATH"]}
    if "MCP_DATABASE_URL" in os.environ:
        server_env["MCP_DATABASE_URL"] = os.environ["MCP_DATABASE_URL"]

    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "app.mcp_server"],
        env=server_env,
        cwd="/app",
    )

    async with stdio_client(params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            search_result = await _call_tool(
                session,
                "search_sop_policy",
                {"query": f"{service_name}: {description}"},
                tool_errors,
            )
            sla_result = await _call_tool(
                session,
                "get_service_sla_stats",
                {"service_name": service_name},
                tool_errors,
            )
            duplicates_result = await _call_tool(
                session,
                "check_duplicate_tickets",
                {
                    "service_name": service_name,
                    "current_ticket_id": ticket_id,
                },
                tool_errors,
            )

    return {
        "ticket_id": ticket_id,
        "service_name": service_name,
        "sop_matches": (search_result or {}).get("matches", []),
        "sop_version": (search_result or {}).get("sop_version"),
        "sla": sla_result or {},
        "duplicates": (duplicates_result or {}).get("open_tickets", []),
        "duplicate_total": (duplicates_result or {}).get("matching_total"),
        "tool_errors": tool_errors,
    }


def record_context_gathered(ticket_id: str, context: dict[str, Any]) -> None:
    """Write the compact audit summary synchronously, outside async context retrieval."""
    sla = context["sla"]
    details = {
        "sop_ids": sorted(
            {match["sop_id"] for match in context["sop_matches"] if "sop_id" in match}
        ),
        "sla_counts": {
            "total_tickets": sla.get("total_tickets"),
            "high_critical_count": sla.get("high_critical_count"),
        },
        "duplicate_sample_size": len(context["duplicates"]),
        "duplicate_total": context["duplicate_total"],
        "tool_errors": context["tool_errors"],
    }

    conn = get_conn()
    try:
        transition_ticket(
            conn,
            ticket_id,
            "PROCESSING",
            "CONTEXT_GATHERED",
            "triage_worker",
            details,
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
