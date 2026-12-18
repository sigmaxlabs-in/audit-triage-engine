import os
import secrets
from dataclasses import dataclass

from fastapi import Depends, Header, HTTPException


MIN_APPROVER_TOKEN_LENGTH = 16


@dataclass(frozen=True)
class Principal:
    role: str
    actor_id: str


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
        return Principal("submitter", "submitter")

    matched_name: str | None = None
    for name, token in parse_approver_tokens(os.getenv("APPROVER_TOKENS")).items():
        if secrets.compare_digest(x_api_key.encode(), token.encode()):
            matched_name = name
    if matched_name is not None:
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
