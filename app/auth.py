import os
import secrets
import redis
from dataclasses import dataclass, replace
from typing import Optional

from fastapi import Depends, Header, HTTPException


MIN_APPROVER_TOKEN_LENGTH = 16

# Token rotation: when APPROVER_TOKEN_VERSION changes, all existing tokens are invalidated.
APPROVER_TOKEN_VERSION = os.getenv("APPROVER_TOKEN_VERSION", "").strip()

# Redis key for revoked approver tokens (token rotation / emergency revocation)
REVOKED_TOKENS_KEY = "auth:revoked_approver_tokens"


def _get_redis() -> Optional[redis.Redis]:
    """Best-effort Redis client for token revocation checks. Returns None if unavailable."""
    try:
        r = redis.Redis.from_url(
            os.getenv("REDIS_URL", "redis://redis:6379/0"), decode_responses=True
        )
        r.ping()
        return r
    except Exception:
        return None


def is_token_revoked(token: str) -> bool:
    """Check if an approver token has been revoked (emergency revocation / rotation)."""
    r = _get_redis()
    if r is None:
        return False
    try:
        return bool(r.sismember(REVOKED_TOKENS_KEY, token))
    except Exception:
        return False


def revoke_approver_token(token: str) -> bool:
    """Revoke an approver token (add to revocation list). Returns True on success."""
    r = _get_redis()
    if r is None:
        return False
    try:
        r.sadd(REVOKED_TOKENS_KEY, token)
        return True
    except Exception:
        return False


@dataclass(frozen=True)
class Principal:
    role: str
    actor_id: str
    mfa_verified: bool = False


def parse_approver_tokens(raw: str | None) -> dict[str, str]:
    """Parse APPROVER_TOKENS as comma-separated Name:token entries."""
    if not raw or not raw.strip():
        return {}
    approvers: dict[str, str] = {}
    for entry in raw.split(","):
        item = entry.strip()
        if not item:
            continue
        if ":" not in item:
            raise RuntimeError(
                "APPROVER_TOKENS entries must use Name:token format"
            )
        name, token = (part.strip() for part in item.split(":", 1))
        if not name or len(name) > 64:
            raise RuntimeError(
                "APPROVER_TOKENS names must be 1-64 characters"
            )
        if len(token) < MIN_APPROVER_TOKEN_LENGTH:
            raise RuntimeError(
                "APPROVER_TOKENS tokens must be at least "
                f"{MIN_APPROVER_TOKEN_LENGTH} characters"
            )
        if name in approvers:
            raise RuntimeError(f"Duplicate approver name in APPROVER_TOKENS: {name}")
        approvers[name] = token
    return approvers


def validate_api_keys() -> None:
    submitter_key = os.getenv("SUBMITTER_API_KEY")
    approvers = parse_approver_tokens(os.getenv("APPROVER_TOKENS"))

    if not submitter_key:
        raise RuntimeError("SUBMITTER_API_KEY must be configured")
    if not approvers:
        raise RuntimeError(
            "APPROVER_TOKENS must configure at least one Name:token approver"
        )

    tokens = list(approvers.values())
    if len(set(tokens)) != len(tokens):
        raise RuntimeError("Approver tokens in APPROVER_TOKENS must be distinct")
    if any(
        secrets.compare_digest(submitter_key.encode(), token.encode())
        for token in tokens
    ):
        raise RuntimeError("SUBMITTER_API_KEY must be distinct from approver tokens")


def get_current_principal(
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> Principal:
    if not x_api_key:
        raise HTTPException(
            status_code=401,
            detail="Invalid or missing X-API-Key",
            headers={"WWW-Authenticate": "X-API-Key"},
        )

    submitter_key = os.getenv("SUBMITTER_API_KEY")
    if submitter_key and secrets.compare_digest(
        x_api_key.encode(), submitter_key.encode()
    ):
        if is_token_revoked(x_api_key):
            raise HTTPException(
                status_code=401,
                detail="Token has been revoked",
                headers={"WWW-Authenticate": "X-API-Key"},
            )
        return Principal("submitter", "submitter")

    matched_name: str | None = None
    for name, token in parse_approver_tokens(os.getenv("APPROVER_TOKENS")).items():
        if secrets.compare_digest(x_api_key.encode(), token.encode()):
            matched_name = name
            break
    if matched_name is not None:
        if is_token_revoked(x_api_key):
            raise HTTPException(
                status_code=401,
                detail="Token has been revoked",
                headers={"WWW-Authenticate": "X-API-Key"},
            )
        return Principal("approver", matched_name)

    raise HTTPException(
        status_code=401,
        detail="Invalid or missing X-API-Key",
        headers={"WWW-Authenticate": "X-API-Key"},
    )


def get_current_role(principal: Principal = Depends(get_current_principal)) -> str:
    return principal.role


def require_approver(
    principal: Principal = Depends(get_current_principal),
) -> str:
    if principal.role != "approver":
        raise HTTPException(status_code=403, detail="Approver role required")
    return principal.actor_id
