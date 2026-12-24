#!/usr/bin/env python3
"""Mock OIDC server for testing auth_oidc.py without a real IdP."""

import base64
import json
import time
from dataclasses import dataclass
from typing import Any

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from jose import jwt
from pydantic import BaseModel


# Generate RSA key pair for signing
_private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_public_key = _private_key.public_key()

# PEM-encoded keys
_PRIVATE_PEM = _private_key.private_bytes(
    encoding=serialization.Encoding.PEM,
    format=serialization.PrivateFormat.PKCS8,
    encryption_algorithm=serialization.NoEncryption(),
).decode()
_PUBLIC_PEM = _public_key.public_bytes(
    encoding=serialization.Encoding.PEM,
    format=serialization.PublicFormat.SubjectPublicKeyInfo,
).decode()

def _b64url_int(value: int) -> str:
    raw = value.to_bytes((value.bit_length() + 7) // 8, "big")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


# JWKS (standard base64url encoding, as served by a real OIDC provider)
_JWKS = {
    "keys": [
        {
            "kty": "RSA",
            "kid": "mock-key-1",
            "use": "sig",
            "alg": "RS256",
            "n": _b64url_int(_public_key.public_numbers().n),
            "e": _b64url_int(_public_key.public_numbers().e),
        }
    ]
}

# In-memory token store (for introspection if needed)
_token_store = {}


@dataclass
class MockUser:
    sub: str
    email: str
    name: str
    roles: list[str]
    mfa_verified: bool


# Default test user
DEFAULT_USER = MockUser(
    sub="test-user-123",
    email="test@example.com",
    name="Test User",
    roles=["approver"],
    mfa_verified=True,
)

app = FastAPI(title="Mock OIDC Server")


class TokenRequest(BaseModel):
    grant_type: str = "client_credentials"
    scope: str = "openid email profile"


def _create_token(user: MockUser, audience: str = "mock-audience", issuer: str = "http://localhost:8080") -> str:
    now = int(time.time())
    claims = {
        "sub": user.sub,
        "email": user.email,
        "name": user.name,
        "roles": user.roles,
        "mfa_verified": user.mfa_verified,
        "iss": issuer,
        "aud": audience,
        "iat": now,
        "exp": now + 3600,
    }
    token = jwt.encode(claims, _PRIVATE_PEM, algorithm="RS256", headers={"kid": "mock-key-1"})
    _token_store[token] = {"user": user, "exp": claims["exp"]}
    return token


@app.get("/.well-known/openid-configuration")
async def openid_config():
    return {
        "issuer": "http://localhost:8080",
        "authorization_endpoint": "http://localhost:8080/authorize",
        "token_endpoint": "http://localhost:8080/token",
        "jwks_uri": "http://localhost:8080/.well-known/jwks.json",
        "userinfo_endpoint": "http://localhost:8080/userinfo",
        "scopes_supported": ["openid", "email", "profile"],
        "response_types_supported": ["code", "token", "id_token"],
        "subject_types_supported": ["public"],
        "id_token_signing_alg_values_supported": ["RS256"],
    }


@app.get("/.well-known/jwks.json")
async def jwks():
    return _JWKS


@app.post("/token")
async def token_endpoint(request: TokenRequest, authorization: str | None = Header(None)):
    if request.grant_type != "client_credentials":
        raise HTTPException(status_code=400, detail="unsupported_grant_type")
    # In real OIDC, you'd validate client_id/client_secret here
    token = _create_token(DEFAULT_USER)
    return {"access_token": token, "token_type": "Bearer", "expires_in": 3600}


@app.get("/userinfo")
async def userinfo(authorization: str | None = Header(None)):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing bearer token")
    token = authorization[7:]
    try:
        claims = jwt.decode(token, _PUBLIC_PEM, algorithms=["RS256"], audience="mock-audience", issuer="http://localhost:8080")
    except jwt.JWTError:
        raise HTTPException(status_code=401, detail="Invalid token")
    return {
        "sub": claims["sub"],
        "email": claims.get("email"),
        "name": claims.get("name"),
        "roles": claims.get("roles", []),
        "mfa_verified": claims.get("mfa_verified", False),
    }


@app.get("/health")
async def health():
    return {"status": "ok"}


def create_mock_oidc_token(
    sub: str = "test-user-123",
    email: str = "test@example.com",
    name: str = "Test User",
    roles: list[str] = None,
    mfa_verified: bool = True,
    audience: str = "mock-audience",
    issuer: str = "http://localhost:8080",
) -> str:
    """Create a mock OIDC token for testing (compatible with auth_oidc.create_mock_oidc_token)."""
    user = MockUser(
        sub=sub,
        email=email,
        name=name,
        roles=roles or ["approver"],
        mfa_verified=mfa_verified,
    )
    return _create_token(user, audience=audience, issuer=issuer)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8080)