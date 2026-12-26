import hashlib
import os
import secrets
import sys
import redis
from dataclasses import dataclass
from typing import Optional

from fastapi import Depends, Header, HTTPException


MIN_APPROVER_TOKEN_LENGTH = 16

# Redis key for revoked approver tokens (hashed token digests)
REVOKED_TOKENS_KEY = "auth:revoked_approver_tokens"


def _token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _effective_env() -> str:
    env = os.getenv("ENV", "dev").strip().lower()
    oidc_mod = sys.modules.get("app.auth_oidc")
    module_env = str(getattr(oidc_mod, "ENV", "")).strip().lower()
    if env == "prod" or module_env == "prod":
        return "prod"
    return env or module_env or "dev"


def _static_approvers_allowed() -> bool:
    return _effective_env() in {"dev", "test"}


def _get_redis() -> Optional[redis.Redis]:
    """Best-effort Redis client for token revocation checks. Returns None if unavailable."""
    try:
        r = redis.Redis.from_url(
            os.getenv("REDIS_URL", "redis://redis:6379/0"),
            decode_responses=True,
            socket_connect_timeout=2,
            socket_timeout=2,
        )
        r.ping()
        return r
    except Exception:
        return None


def is_token_revoked(token: str) -> bool:
    """Check if an approver token has been revoked. Fail closed on Redis errors."""
    r = _get_redis()
    if r is None:
        return True
    try:
        # Check digest first, then raw token for revocations stored before hashing.
        return bool(
            r.sismember(REVOKED_TOKENS_KEY, _token_digest(token))
            or r.sismember(REVOKED_TOKENS_KEY, token)
        )
    except Exception:
        return True


def revoke_approver_token(token: str) -> bool:
    """Revoke an approver token (store its digest). Returns True on success."""
    r = _get_redis()
    if r is None:
        return False
    try:
        r.sadd(REVOKED_TOKENS_KEY, _token_digest(token))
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
    static_approvers_allowed = _static_approvers_allowed()

    if not submitter_key and static_approvers_allowed:
        raise RuntimeError("SUBMITTER_API_KEY must be configured")
    if not approvers and static_approvers_allowed:
        raise RuntimeError(
            "APPROVER_TOKENS must configure at least one Name:token approver"
        )

    tokens = list(approvers.values())
    if len(set(tokens)) != len(tokens):
        raise RuntimeError("Approver tokens in APPROVER_TOKENS must be distinct")
    if submitter_key and any(
        secrets.compare_digest(submitter_key.encode(), token.encode())
        for token in tokens
    ):
        raise RuntimeError("SUBMITTER_API_KEY must be distinct from approver tokens")


def get_current_principal(
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> Principal:
    if not isinstance(x_api_key, str) or not x_api_key:
        raise HTTPException(
            status_code=401,
            detail="Invalid or missing X-API-Key",
            headers={"WWW-Authenticate": "X-API-Key"},
        )

    submitter_key = os.getenv("SUBMITTER_API_KEY")
    if submitter_key and secrets.compare_digest(
        x_api_key.encode(), submitter_key.encode()
    ):
        if not _static_approvers_allowed():
            raise HTTPException(
                status_code=401,
                detail="Static API-key submitter authentication is disabled in production",
                headers={"WWW-Authenticate": "X-API-Key"},
            )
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
        if not _static_approvers_allowed():
            raise HTTPException(
                status_code=401,
                detail="Static API-key approver authentication is disabled in production",
                headers={"WWW-Authenticate": "X-API-Key"},
            )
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
