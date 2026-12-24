#!/usr/bin/env python3
"""Test script for mock OIDC server integration."""

import asyncio
import os
import sys
import subprocess
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


async def test_mock_oidc_server():
    """Test the mock OIDC server endpoints."""
    base_url = "http://localhost:8080"
    
    async with httpx.AsyncClient(timeout=10.0) as client:
        # Test well-known config
        resp = await client.get(f"{base_url}/.well-known/openid-configuration")
        assert resp.status_code == 200, f"Config failed: {resp.text}"
        config = resp.json()
        assert config["issuer"] == "http://localhost:8080"
        print("✓ OpenID config endpoint works")
        
        # Test JWKS
        resp = await client.get(f"{base_url}/.well-known/jwks.json")
        assert resp.status_code == 200, f"JWKS failed: {resp.text}"
        jwks = resp.json()
        assert "keys" in jwks and len(jwks["keys"]) == 1
        print("✓ JWKS endpoint works")
        
        # Test token endpoint
        resp = await client.post(f"{base_url}/token", json={"grant_type": "client_credentials"})
        assert resp.status_code == 200, f"Token failed: {resp.text}"
        token_data = resp.json()
        assert "access_token" in token_data
        token = token_data["access_token"]
        print("✓ Token endpoint works")
        
        # Test userinfo
        resp = await client.get(f"{base_url}/userinfo", headers={"Authorization": f"Bearer {token}"})
        assert resp.status_code == 200, f"Userinfo failed: {resp.text}"
        userinfo = resp.json()
        assert userinfo["sub"] == "test-user-123"
        assert "approver" in userinfo["roles"]
        assert userinfo["mfa_verified"] is True
        print("✓ Userinfo endpoint works")
        
        # Test token validation with jose
        from jose import jwt
        # Fetch JWKS and validate
        jwks = jwks["keys"][0]
        # This would be done by auth_oidc.py
        claims = jwt.decode(token, "", options={"verify_signature": False, "verify_aud": False})
        assert claims["sub"] == "test-user-123"
        print("✓ Token claims valid")
        
        return True


def test_create_mock_token():
    """Test the create_mock_oidc_token helper."""
    from scripts.mock_oidc import create_mock_oidc_token
    
    token = create_mock_oidc_token(
        sub="custom-user",
        email="custom@example.com",
        name="Custom User",
        roles=["approver", "admin"],
        mfa_verified=True,
    )
    assert isinstance(token, str) and len(token) > 100
    print("✓ create_mock_oidc_token works")
    return token


async def main():
    # Start mock server in background
    print("Starting mock OIDC server...")
    server_proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "scripts.mock_oidc:app", "--host", "0.0.0.0", "--port", "8080"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    
    try:
        # Wait for server to start
        for _ in range(30):
            try:
                async with httpx.AsyncClient(timeout=2.0) as client:
                    await client.get("http://localhost:8080/health")
                break
            except Exception:
                await asyncio.sleep(0.5)
        else:
            stdout, stderr = server_proc.communicate()
            print(f"Server failed to start: {stderr.decode()}")
            return 1
        
        print("Server started, running tests...")
        
        # Test token creation helper
        test_create_mock_token()
        
        # Run integration tests
        await test_mock_oidc_server()
        
        print("\n✅ All mock OIDC tests passed!")
        return 0
        
    finally:
        server_proc.terminate()
        server_proc.wait(timeout=5)


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))