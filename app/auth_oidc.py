"""OIDC/SSO/MFA/e-signature integration points for production auth."""

import os
import re
import sys
from dataclasses import dataclass
from typing import Optional

from fastapi import Depends, HTTPException, Header
from jose import jwt, JWTError

from app.auth import Principal, get_current_principal, is_token_revoked


# Configuration (set via environment variables)
OIDC_ISSUER = os.getenv("OIDC_ISSUER", "").strip()
OIDC_AUDIENCE = os.getenv("OIDC_AUDIENCE", "").strip()
OIDC_JWKS_URL = os.getenv("OIDC_JWKS_URL", "").strip()
MFA_REQUIRED_ROLES = set(
    role.strip() for role in os.getenv("MFA_REQUIRED_ROLES", "approver,admin").split(",") if role.strip()
)
E_SIGNATURE_PROVIDER = os.getenv("E_SIGNATURE_PROVIDER", "").strip()  # e.g., "docusign", "adobesign"
ENV = os.getenv("ENV", "dev").strip().lower()  # "dev", "prod", or "production"
_PROD_ENVS = {"prod", "production"}


def _is_prod() -> bool:
    return ENV in _PROD_ENVS or os.getenv("ENV", "").strip().lower() in _PROD_ENVS


def _jwks_cache_seconds() -> float:
    try:
        return max(0.0, float(os.getenv("OIDC_JWKS_CACHE_SECONDS", "0").strip()))
    except ValueError:
        return 0.0


def _cache_control_max_age(header: str | None) -> float | None:
    if not header:
        return None
    match = re.search(r"(?:^|,)\s*max-age=(\d+)", header, re.IGNORECASE)
    return float(match.group(1)) if match else None


def _setting(name: str, module_value: str) -> str:
    value = os.getenv(name)
    if value is not None and value.strip():
        return value.strip()
    return module_value.strip()


def validate_production_auth() -> None:
    """Refuse ENV=prod unless OIDC/MFA and a valid audit signing key are configured."""
    if not _is_prod():
        return

    issuer = _setting("OIDC_ISSUER", OIDC_ISSUER)
    audience = _setting("OIDC_AUDIENCE", OIDC_AUDIENCE)
    jwks_url = _setting("OIDC_JWKS_URL", OIDC_JWKS_URL)
    missing = [
        name
        for name, value in (
            ("OIDC_ISSUER", issuer),
            ("OIDC_AUDIENCE", audience),
            ("OIDC_JWKS_URL", jwks_url),
        )
        if not value
    ]
    if missing:
        raise RuntimeError(
            f"ENV=prod requires OIDC configuration; missing: {', '.join(missing)}"
        )

    raw_roles = os.getenv("MFA_REQUIRED_ROLES")
    if raw_roles is None:
        mfa_roles = MFA_REQUIRED_ROLES
    else:
        mfa_roles = {
            role.strip() for role in raw_roles.split(",") if role.strip()
        }
    if "approver" not in mfa_roles:
        raise RuntimeError(
            "ENV=prod requires MFA_REQUIRED_ROLES to include 'approver'"
        )

    signing_key = os.getenv("AUDIT_SIGNING_KEY", "").strip()
    if not signing_key:
        audit_mod = sys.modules.get("app.audit_export")
        signing_key = str(
            getattr(audit_mod, "AUDIT_SIGNING_KEY", "") if audit_mod else ""
        ).strip()
    if len(signing_key) < 32:
        raise RuntimeError(
            "ENV=prod requires a valid AUDIT_SIGNING_KEY (at least 32 characters)"
        )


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
        self._jwks_fetched_at = 0.0
        self._jwks_cache_expires_at = 0.0

    async def get_jwks(self, force_refresh: bool = False):
        """Fetch JWKS; default is fresh per validation, opt-in cache via env."""
        import time
        import httpx

        if (
            not force_refresh
            and self._jwks_cache
            and time.time() < self._jwks_cache_expires_at
        ):
            return self._jwks_cache

        jwks_url = _setting("OIDC_JWKS_URL", OIDC_JWKS_URL)
        if not jwks_url:
            return {}

        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(jwks_url)
            resp.raise_for_status()
            self._jwks_cache = resp.json()
            self._jwks_fetched_at = time.time()
            ttl = _jwks_cache_seconds()
            max_age = _cache_control_max_age(resp.headers.get("Cache-Control"))
            if max_age is not None:
                ttl = min(ttl, max_age)
            self._jwks_cache_expires_at = self._jwks_fetched_at + ttl
            return self._jwks_cache

    async def validate_token(self, token: str) -> Optional[OIDCClaims]:
        """Validate an OIDC token and return claims."""
        issuer = _setting("OIDC_ISSUER", OIDC_ISSUER)
        audience = _setting("OIDC_AUDIENCE", OIDC_AUDIENCE)
        if not issuer or not audience:
            return None

        try:
            jwks = await self.get_jwks()
            if not jwks:
                return None

            # Find matching key, refreshing once for a rotated key id.
            header = jwt.get_unverified_header(token)
            kid = header.get("kid")
            key = next((k for k in jwks.get("keys", []) if k.get("kid") == kid), None)
            if not key:
                jwks = await self.get_jwks(force_refresh=True)
                key = next((k for k in jwks.get("keys", []) if k.get("kid") == kid), None)
            if not key:
                return None

            # Validate token
            claims = jwt.decode(
                token,
                key,
                algorithms=["RS256"],
                audience=audience,
                issuer=issuer,
                options={
                    "require_aud": True,
                    "require_exp": True,
                    "require_iss": True,
                    "require_sub": True,
                },
            )

            raw_roles = claims.get("roles") or claims.get("groups") or []
            if not raw_roles:
                realm_access = claims.get("realm_access")
                if isinstance(realm_access, dict):
                    raw_roles = realm_access.get("roles", [])
            roles = list(raw_roles) if isinstance(raw_roles, (list, tuple)) else []
            amr = claims.get("amr") or []
            raw_mfa = claims.get("mfa_verified")
            mfa_verified = (
                raw_mfa is True
                or (isinstance(raw_mfa, str) and raw_mfa.strip().lower() == "true")
                or (isinstance(amr, (list, tuple)) and "mfa" in amr)
            )
            return OIDCClaims(
                sub=claims.get("sub", ""),
                email=claims.get("email"),
                name=claims.get("name"),
                roles=roles,
                mfa_verified=mfa_verified,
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
    if not _is_prod() and not _setting("OIDC_ISSUER", OIDC_ISSUER):
        return None
    return await _oidc_validator.validate_token(token)


def require_mfa(principal: Principal = Depends(get_current_principal)) -> Principal:
    """
    Dependency that enforces MFA for required roles.
    In dev/test mode, this is a no-op.
    In production, requires principal.mfa_verified to be True
    (set from OIDC claims when hybrid auth is used).
    """
    if not _is_prod():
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
    authorization: Optional[str] = Header(None, alias="Authorization"),
) -> Principal:
    """
    Hybrid authentication: verifies OIDC tokens, otherwise uses static API keys.
    Static approver API keys are accepted only in dev/test mode.
    """
    api_key = x_api_key if isinstance(x_api_key, str) else None
    auth_header = authorization if isinstance(authorization, str) else None

    token = None
    if api_key and api_key.startswith("oidc:"):
        token = api_key[5:]
    elif auth_header and auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()

    if token:
        claims = await resolve_oidc_claims(token)
        if claims is None or not claims.sub:
            raise HTTPException(
                status_code=401,
                detail="Invalid or missing OIDC token",
                headers={"WWW-Authenticate": "Bearer"},
            )
        if is_token_revoked(token):
            raise HTTPException(
                status_code=401,
                detail="Token has been revoked",
                headers={"WWW-Authenticate": "Bearer"},
            )
        role = "approver" if "approver" in (claims.roles or []) else "submitter"
        principal = Principal(
            role,
            claims.sub,
            mfa_verified=bool(claims.mfa_verified),
        )
        return require_mfa(principal)

    return get_current_principal(api_key)


def get_current_role(
    principal: Principal = Depends(get_current_principal_hybrid),
) -> str:
    return require_mfa(principal).role


def require_approver(
    principal: Principal = Depends(get_current_principal_hybrid),
) -> str:
    """
    Unified approver dependency for dev and prod: requires the approver role
    and, in production, verified MFA claims.
    """
    if principal.role != "approver":
        raise HTTPException(status_code=403, detail="Approver role required")
    require_mfa(principal)
    return principal.actor_id


def require_approver_hybrid(principal: Principal = Depends(get_current_principal_hybrid)) -> str:
    """
    Require approver role, supporting both API keys and OIDC.
    """
    return require_approver(principal)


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
