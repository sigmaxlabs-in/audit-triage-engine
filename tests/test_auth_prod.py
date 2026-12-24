"""Unit tests for production auth, approval MFA, and token lifecycle."""

import asyncio
import hashlib

import pytest
from fastapi import HTTPException

import app.auth as auth
import app.auth_oidc as oidc
from app.auth import Principal


class FakeRedis:
    def __init__(self):
        self.sets = {}

    def sismember(self, key, member):
        return member in self.sets.get(key, set())

    def sadd(self, key, member):
        self.sets.setdefault(key, set()).add(member)
        return 1


@pytest.fixture
def fake_redis(monkeypatch):
    redis = FakeRedis()
    monkeypatch.setattr(auth, "_get_redis", lambda: redis)
    return redis


@pytest.fixture(autouse=True)
def default_roles(monkeypatch):
    monkeypatch.setattr(oidc, "MFA_REQUIRED_ROLES", {"approver", "admin"})


def set_mode(monkeypatch, mode):
    monkeypatch.setenv("ENV", mode)
    monkeypatch.setattr(oidc, "ENV", mode)


def configure_static_keys(monkeypatch):
    monkeypatch.setenv("SUBMITTER_API_KEY", "submitter-key-123")
    monkeypatch.setenv("APPROVER_TOKENS", "Priya:approver-token-priya-123")


def test_dev_static_approver_token_accepted(monkeypatch, fake_redis):
    set_mode(monkeypatch, "dev")
    configure_static_keys(monkeypatch)

    assert auth.get_current_principal("approver-token-priya-123") == Principal(
        "approver", "Priya"
    )
    hybrid = asyncio.run(
        oidc.get_current_principal_hybrid(x_api_key="approver-token-priya-123")
    )
    assert oidc.require_approver(hybrid) == "Priya"


def test_prod_static_submitter_token_rejected(monkeypatch, fake_redis):
    set_mode(monkeypatch, "prod")
    configure_static_keys(monkeypatch)

    with pytest.raises(HTTPException) as exc:
        auth.get_current_principal("submitter-key-123")
    assert exc.value.status_code == 401


def test_prod_static_approver_token_rejected(monkeypatch, fake_redis):
    set_mode(monkeypatch, "prod")
    configure_static_keys(monkeypatch)

    with pytest.raises(HTTPException) as exc:
        auth.get_current_principal("approver-token-priya-123")
    assert exc.value.status_code == 401

    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            oidc.get_current_principal_hybrid(x_api_key="approver-token-priya-123")
        )
    assert exc.value.status_code == 401


def test_oidc_jwks_cache_defaults_to_always_refresh(monkeypatch):
    monkeypatch.delenv("OIDC_JWKS_CACHE_SECONDS", raising=False)
    assert oidc._jwks_cache_seconds() == 0.0
    monkeypatch.setenv("OIDC_JWKS_CACHE_SECONDS", "30")
    assert oidc._jwks_cache_seconds() == 30.0
    assert oidc._cache_control_max_age("public, max-age=120") == 120.0


def test_prod_oidc_mfa_success(monkeypatch):
    set_mode(monkeypatch, "prod")

    async def resolve(_token):
        return oidc.OIDCClaims(
            sub="alice",
            roles=["approver"],
            mfa_verified=True,
        )

    monkeypatch.setattr(oidc, "resolve_oidc_claims", resolve)
    monkeypatch.setattr(oidc, "is_token_revoked", lambda _token: False)
    principal = asyncio.run(
        oidc.get_current_principal_hybrid(x_api_key="oidc:valid-token")
    )
    assert principal == Principal("approver", "alice", mfa_verified=True)
    assert oidc.require_approver(principal) == "alice"
    assert oidc.get_current_role(principal) == "approver"


def test_prod_oidc_mfa_failure_rejected(monkeypatch):
    set_mode(monkeypatch, "prod")

    async def resolve(_token):
        return oidc.OIDCClaims(
            sub="alice",
            roles=["approver"],
            mfa_verified=False,
        )

    monkeypatch.setattr(oidc, "resolve_oidc_claims", resolve)
    monkeypatch.setattr(oidc, "is_token_revoked", lambda _token: False)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(oidc.get_current_principal_hybrid(x_api_key="oidc:valid-token"))
    assert exc.value.status_code == 403
    with pytest.raises(HTTPException) as exc:
        oidc.get_current_role(Principal("approver", "alice", mfa_verified=False))
    assert exc.value.status_code == 403


def test_prod_oidc_revoked_token_rejected(monkeypatch):
    set_mode(monkeypatch, "prod")

    async def resolve(_token):
        return oidc.OIDCClaims(sub="alice", roles=["approver"], mfa_verified=True)

    monkeypatch.setattr(oidc, "resolve_oidc_claims", resolve)
    monkeypatch.setattr(oidc, "is_token_revoked", lambda _token: True)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(oidc.get_current_principal_hybrid(x_api_key="oidc:revoked"))
    assert exc.value.status_code == 401


def test_oidc_validator_requires_aud_exp_iss_sub(monkeypatch):
    import time
    from jose import jwt as jose_jwt
    from scripts import mock_oidc

    monkeypatch.setattr(oidc, "OIDC_ISSUER", "http://localhost:8080")
    monkeypatch.setattr(oidc, "OIDC_AUDIENCE", "mock-audience")
    monkeypatch.delenv("OIDC_ISSUER", raising=False)
    monkeypatch.delenv("OIDC_AUDIENCE", raising=False)
    validator = oidc.OIDCValidator()

    async def fake_get_jwks(force_refresh=False):
        return mock_oidc._JWKS

    monkeypatch.setattr(validator, "get_jwks", fake_get_jwks)
    monkeypatch.setattr(oidc, "is_token_revoked", lambda _token: False)
    claims = {
        "sub": "alice",
        "roles": ["approver"],
        "mfa_verified": True,
        "iss": "http://localhost:8080",
        "aud": "mock-audience",
        "exp": int(time.time()) + 300,
    }

    def token_for(payload):
        return jose_jwt.encode(
            payload,
            mock_oidc._PRIVATE_PEM,
            algorithm="RS256",
            headers={"kid": "mock-key-1"},
        )

    assert asyncio.run(validator.validate_token(token_for(claims))).sub == "alice"
    for missing in ("aud", "exp", "iss", "sub"):
        payload = dict(claims)
        payload.pop(missing)
        assert asyncio.run(validator.validate_token(token_for(payload))) is None


def test_actor_id_mapping(monkeypatch):
    set_mode(monkeypatch, "dev")
    principal = Principal("approver", "Priya", mfa_verified=True)
    assert oidc.require_approver_hybrid(principal) == "Priya"
    assert oidc.require_approver(principal) == "Priya"


def test_revocation_fail_closed_when_redis_unavailable(monkeypatch):
    monkeypatch.setattr(auth, "_get_redis", lambda: None)
    assert auth.is_token_revoked("approver-token-priya-123") is True


def test_revocation_fail_closed_when_redis_errors(monkeypatch):
    class BrokenRedis:
        def sismember(self, _key, _member):
            raise RuntimeError("redis unavailable")

    monkeypatch.setattr(auth, "_get_redis", lambda: BrokenRedis())
    assert auth.is_token_revoked("approver-token-priya-123") is True


def test_static_auth_rejects_when_revocation_check_unavailable(monkeypatch):
    set_mode(monkeypatch, "dev")
    configure_static_keys(monkeypatch)
    monkeypatch.setattr(auth, "_get_redis", lambda: None)

    with pytest.raises(HTTPException) as exc:
        auth.get_current_principal("approver-token-priya-123")
    assert exc.value.status_code == 401


def test_revoked_tokens_stored_hashed(monkeypatch, fake_redis):
    token = "approver-token-priya-123"
    assert auth.revoke_approver_token(token) is True

    members = fake_redis.sets[auth.REVOKED_TOKENS_KEY]
    digest = hashlib.sha256(token.encode()).hexdigest()
    assert digest in members
    assert token not in members
    assert auth.is_token_revoked(token) is True


def test_legacy_raw_revoked_token_still_rejected(fake_redis):
    token = "approver-token-priya-123"
    fake_redis.sadd(auth.REVOKED_TOKENS_KEY, token)

    assert auth.is_token_revoked(token) is True
    assert auth.is_token_revoked("other-token-123456") is False


@pytest.mark.parametrize("mode", ["production", "Prod"])
def test_production_env_aliases_enforce_mfa_and_startup_guards(monkeypatch, mode):
    set_mode(monkeypatch, mode)
    monkeypatch.setenv("OIDC_ISSUER", "")
    monkeypatch.setenv("OIDC_AUDIENCE", "")
    monkeypatch.setenv("OIDC_JWKS_URL", "")
    monkeypatch.setenv("AUDIT_SIGNING_KEY", "")

    with pytest.raises(RuntimeError, match="OIDC"):
        oidc.validate_production_auth()

    with pytest.raises(HTTPException) as exc:
        oidc.require_mfa(Principal("approver", "alice", mfa_verified=False))
    assert exc.value.status_code == 403


def test_validate_production_auth_rejects_missing_oidc(monkeypatch):
    set_mode(monkeypatch, "prod")
    monkeypatch.setattr(oidc, "OIDC_ISSUER", "")
    monkeypatch.setattr(oidc, "OIDC_AUDIENCE", "")
    monkeypatch.setattr(oidc, "OIDC_JWKS_URL", "")
    monkeypatch.setenv("OIDC_ISSUER", "")
    monkeypatch.setenv("OIDC_AUDIENCE", "")
    monkeypatch.setenv("OIDC_JWKS_URL", "")
    monkeypatch.setenv("MFA_REQUIRED_ROLES", "approver,admin")
    monkeypatch.setenv("AUDIT_SIGNING_KEY", "x" * 64)

    with pytest.raises(RuntimeError, match="OIDC"):
        oidc.validate_production_auth()


def test_validate_production_auth_rejects_missing_signing_key(monkeypatch):
    set_mode(monkeypatch, "prod")
    monkeypatch.setattr(oidc, "OIDC_ISSUER", "https://idp.example")
    monkeypatch.setattr(oidc, "OIDC_AUDIENCE", "triage")
    monkeypatch.setattr(oidc, "OIDC_JWKS_URL", "https://idp.example/jwks")
    monkeypatch.setenv("OIDC_ISSUER", "https://idp.example")
    monkeypatch.setenv("OIDC_AUDIENCE", "triage")
    monkeypatch.setenv("OIDC_JWKS_URL", "https://idp.example/jwks")
    monkeypatch.setenv("MFA_REQUIRED_ROLES", "approver,admin")
    monkeypatch.setenv("AUDIT_SIGNING_KEY", "")

    with pytest.raises(RuntimeError, match="AUDIT_SIGNING_KEY"):
        oidc.validate_production_auth()


def test_validate_production_auth_accepts_complete_config(monkeypatch):
    set_mode(monkeypatch, "prod")
    monkeypatch.setenv("OIDC_ISSUER", "https://idp.example")
    monkeypatch.setenv("OIDC_AUDIENCE", "triage")
    monkeypatch.setenv("OIDC_JWKS_URL", "https://idp.example/jwks")
    monkeypatch.setenv("MFA_REQUIRED_ROLES", "approver,admin")
    monkeypatch.setenv("AUDIT_SIGNING_KEY", "x" * 64)

    oidc.validate_production_auth()


def test_validate_production_auth_noop_in_dev(monkeypatch):
    set_mode(monkeypatch, "dev")
    monkeypatch.setenv("OIDC_ISSUER", "")
    monkeypatch.setenv("AUDIT_SIGNING_KEY", "")

    oidc.validate_production_auth()


def test_self_requester_cannot_approve_own_ticket():
    import app.main as main

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

        def execute(self, _sql, _params):
            return None

        def fetchone(self):
            return {"requester": "Priya"}

    class Conn:
        def cursor(self):
            return Cursor()

    with pytest.raises(HTTPException) as exc:
        main._ensure_not_requester(Conn(), object(), "Priya")
    assert exc.value.status_code == 403
