import os
import secrets

from fastapi import Depends, Header, HTTPException


def validate_api_keys() -> None:
    submitter_key = os.getenv("SUBMITTER_API_KEY")
    approver_key = os.getenv("APPROVER_API_KEY")

    if not submitter_key or not approver_key:
        raise RuntimeError(
            "SUBMITTER_API_KEY and APPROVER_API_KEY must both be configured"
        )
    if secrets.compare_digest(submitter_key.encode(), approver_key.encode()):
        raise RuntimeError("SUBMITTER_API_KEY and APPROVER_API_KEY must be distinct")


def get_current_role(
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> str:
    if not x_api_key:
        raise HTTPException(
            status_code=401,
            detail="Invalid or missing X-API-Key",
            headers={"WWW-Authenticate": "X-API-Key"},
        )

    submitter_key = os.getenv("SUBMITTER_API_KEY")
    approver_key = os.getenv("APPROVER_API_KEY")

    if submitter_key and secrets.compare_digest(
        x_api_key.encode(), submitter_key.encode()
    ):
        return "submitter"
    if approver_key and secrets.compare_digest(
        x_api_key.encode(), approver_key.encode()
    ):
        return "approver"

    raise HTTPException(
        status_code=401,
        detail="Invalid or missing X-API-Key",
        headers={"WWW-Authenticate": "X-API-Key"},
    )


def require_approver(role: str = Depends(get_current_role)) -> str:
    if role != "approver":
        raise HTTPException(status_code=403, detail="Approver role required")
    return role
