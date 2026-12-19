"""OIDC/SSO/MFA/e-signature integration points for production auth."""

import os
from dataclasses import dataclass
from typing import Optional

from fastapi import Depends, HTTPException, Header
from jose import jwt, JWTError

from app.auth import Principal, get_current_principal, parse_approver_tokens, validate_api_keys


# Configuration (set via environment variables)
OIDC_ISSUER = os.getenv("OIDC_ISSUER", "").strip()
OIDC_AUDIENCE = os.getenv("OIDC_AUDIENCE", "").strip()
OIDC_JWKS_URL = os.getenv("OIDC_JWKS_URL", "").strip()
MFA_REQUIRED_ROLES = set(
    role.strip() for role in os.getenv("MFA_REQUIRED_ROLES", "approver,admin").split(",") if role.strip()
)
E_SIGNATURE_PROVIDER = os.getenv("E_SIGNATURE_PROVIDER", "").strip()  # e.g., "docusign", "adobesign"
ENV = os.getenv("ENV", "dev").strip()  # "dev" or "prod"


@dataclass
class OIDCClaims:
    """Parsed OIDC token claims."""
    sub: str
    email: Optional[str] = None
    name: Optional[str] = None
    roles: Optional[list[str]] = None
    mfa_verified: bool = False


class OIDCValidator:
    """Validates OIDC tokens using JWKS."""

    def __init__(self):
        self._jwks_cache = None
        self._jwks_fetched_at = 0

    async def get_jwks(self):
        """Fetch and cache JWKS from the configured URL."""
        import time
        import httpx

        if self._jwks_cache and time.time() - self._jwks_fetched_at < 3600:
            return self._jwks_cache

        if not OIDC_JWKS_URL:
            return {}

        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(OIDC_JWKS_URL)
            resp.raise_for_status()
            self._jwks_cache = resp.json()
            self._jwks_fetched_at = time.time()
            return self._jwks_cache

    async def validate_token(self, token: str) -> Optional[OIDCClaims]:
        """Validate an OIDC token and return claims."""
        if not OIDC_ISSUER or not OIDC_AUDIENCE:
            return None

        try:
            jwks = await self.get_jwks()
            if not jwks:
                return None

            # Find matching key
            header = jwt.get_unverified_header(token)
            kid = header.get("kid")
            key = next((k for k in jwks.get("keys", []) if k.get("kid") == kid), None)
            if not key:
                return None

            # Validate token
            claims = jwt.decode(
                token,
                key,
                algorithms=["RS256"],
                audience=OIDC_AUDIENCE,
                issuer=OIDC_ISSUER,
            )

            return OIDCClaims(
                sub=claims.get("sub", ""),
                email=claims.get("email"),
                name=claims.get("name"),
                roles=claims.get("roles", claims.get("groups", [])),
                mfa_verified=claims.get("mfa_verified", False) or claims.get("amr", []) == ["mfa"],
            )
        except JWTError:
            return None
        except Exception:
            return None


# Global validator instance
_oidc_validator = OIDCValidator()


async def resolve_oidc_claims(token: str) -> Optional[OIDCClaims]:
    """
    Resolve OIDC claims from a bearer token.
    Returns None if OIDC not configured or token invalid.
    """
    if ENV == "dev" and not OIDC_ISSUER:
        return None
    return await _oidc_validator.validate_token(token)


def require_mfa(principal: Principal = Depends(get_current_principal)) -> Principal:
    """
    Dependency that enforces MFA for required roles.
    In dev mode, this is a no-op.
    In production, requires principal.mfa_verified to be True
    (set from OIDC claims when hybrid auth is used).
    """
    if ENV == "dev":
        return principal

    if principal.role in MFA_REQUIRED_ROLES and not principal.mfa_verified:
        raise HTTPException(
            status_code=403,
            detail="MFA verification required for this role",
        )
    return principal


def e_signature_verifier(payload: dict) -> bool:
    """
    Verify an e-signature payload from a configured provider.
    Returns True if valid, False otherwise.
    In dev mode, this is a no-op.
    """
    if ENV == "dev" or not E_SIGNATURE_PROVIDER:
        return True

    # Placeholder for provider-specific verification
    # Example: DocuSign webhook verification, Adobe Sign callback validation
    return False


async def get_current_principal_hybrid(
    x_api_key: Optional[str] = Header(None, alias="X-API-Key"),
) -> Principal:
    """
    Hybrid authentication: tries OIDC first (if configured), falls back to API keys.
    """
    # Try OIDC token (Authorization: Bearer <token>)
    # Note: In production, you'd use a proper OAuth2 scheme
    if x_api_key and x_api_key.startswith("oidc:"):
        token = x_api_key[5:]
        claims = await resolve_oidc_claims(token)
        if claims:
            role = "approver" if "approver" in (claims.roles or []) else "submitter"
            return Principal(
                role,
                claims.sub,
                mfa_verified=bool(claims.mfa_verified),
            )

    # Fall back to API key authentication
    return get_current_principal(x_api_key)


def require_approver_hybrid(principal: Principal = Depends(get_current_principal_hybrid)) -> str:
    """
    Require approver role, supporting both API keys and OIDC.
    """
    if principal.role != "approver":
        raise HTTPException(status_code=403, detail="Approver role required")
    return principal.identity


# Dev-only helper: create a mock OIDC token for testing
def create_mock_oidc_token(
    sub: str = "test-user",
    email: str = "test@example.com",
    name: str = "Test User",
    roles: list[str] = None,
    mfa_verified: bool = True,
) -> str:
    """
    Create a mock OIDC token for development testing.
    Only works when ENV=dev.
    """
    if ENV != "dev":
        raise RuntimeError("Mock tokens only available in dev mode")

    import time
    claims = {
        "sub": sub,
        "email": email,
        "name": name,
        "roles": roles or ["approver"],
        "mfa_verified": mfa_verified,
        "iss": "mock-issuer",
        "aud": "mock-audience",
        "iat": int(time.time()),
        "exp": int(time.time()) + 3600,
    }
    # Use a simple symmetric key for dev
    return jwt.encode(claims, "dev-secret", algorithm="HS256")