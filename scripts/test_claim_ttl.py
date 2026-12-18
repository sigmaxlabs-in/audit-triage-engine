#!/usr/bin/env python3
"""Integration test for claim TTL auto-release with real Redis."""

import os
import sys
import time
import uuid
from pathlib import Path

import redis

# Add project root to path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.queue import (
    claim_ticket,
    release_claim,
    get_claim,
    extend_claim,
    ClaimInfo,
    SLAConfig,
    SLAConfig,
    CLAIM_TTL_SECONDS,
)


def test_claim_ttl_integration():
    """Test claim TTL auto-release with real Redis."""
    redis_url = os.getenv("REDIS_URL", "redis://redis:6379/0")
    r = redis.Redis.from_url(redis_url, decode_responses=True)
    
    # Clean up any existing test keys
    for key in r.scan_iter("ticket:claim:*"):
        r.delete(key)
    for key in r.scan_iter("ticket:sla:*"):
        r.delete(key)
    
    ticket_id = f"test-claim-{uuid.uuid4().hex[:8]}"
    approver = "Priya"
    
    print(f"Testing claim TTL for ticket {ticket_id}...")
    
    # Test 1: Claim a ticket
    print("1. Claiming ticket...")
    claim = claim_ticket(r, ticket_id, approver, SLAConfig(sla_seconds=3600))
    assert claim.claimed_by == approver
    assert claim.ticket_id == ticket_id
    assert claim.sla_status == "ok"
    print(f"   ✓ Claimed by {claim.claimed_by}, expires at {claim.expires_at:.0f}")
    
    # Test 2: Verify claim is stored
    print("2. Verifying claim stored...")
    stored = get_claim(r, ticket_id)
    assert stored is not None
    assert stored.claimed_by == approver
    print(f"   ✓ Claim retrieved: {stored.claimed_by}")
    
    # Test 3: Second claim fails (race prevention)
    print("3. Testing race prevention...")
    try:
        claim_ticket(r, ticket_id, "Sam")
        assert False, "Second claim should have raised ValueError"
    except ValueError as e:
        assert "already claimed by Priya" in str(e)
        print(f"   ✓ Race prevented: {e}")
    
    # Test 4: Release claim (only claimant can release)
    print("4. Testing claim release...")
    assert release_claim(r, ticket_id, "Sam") is False  # Non-claimant
    assert release_claim(r, ticket_id, "Priya") is True  # Claimant
    assert get_claim(r, ticket_id) is None
    print(f"   ✓ Claim released by claimant only")
    
    # Test 5: TTL auto-release (use short TTL for test)
    print("5. Testing TTL auto-release...")
    # Claim with 1 second TTL (we'll monkey-patch the constant)
    original_ttl = CLAIM_TTL_SECONDS
    try:
        # Create a custom claim function with short TTL
        from app.queue import claim_ticket as original_claim
        import app.queue as queue_module
        
        # Monkey-patch TTL for test
        queue_module.CLAIM_TTL_SECONDS = 1
        
        ticket_id2 = f"test-ttl-{uuid.uuid4().hex[:8]}"
        claim2 = claim_ticket(r, ticket_id2, "Priya")
        assert claim2.claimed_by == "Priya"
        print(f"   ✓ Claimed with 1s TTL")
        
        # Wait for TTL to expire
        time.sleep(1.5)
        
        # Verify claim auto-expired
        expired = get_claim(r, ticket_id2)
        assert expired is None, f"Claim should have expired but got: {expired}"
        print(f"   ✓ Claim auto-expired after 1 second")
        
    finally:
        queue_module.CLAIM_TTL_SECONDS = original_ttl
    
    # Test 6: Extend claim (heartbeat)
    print("6. Testing claim extension...")
    ticket_id3 = f"test-extend-{uuid.uuid4().hex[:8]}"
    claim3 = claim_ticket(r, ticket_id3, "Priya")
    original_expires = claim3.expires_at
    time.sleep(0.5)
    extended = extend_claim(r, ticket_id3, "Priya")
    assert extended is not None
    assert extended.expires_at > original_expires
    print(f"   ✓ Claim extended from {original_expires:.1f} to {extended.expires_at:.1f}")
    
    # Test 7: SLA status computation
    print("7. Testing SLA status...")
    from app.queue import get_sla_status
    ticket_id4 = f"test-sla-{uuid.uuid4().hex[:8]}"
    sla_config = SLAConfig(sla_seconds=10)
    claim_ticket(r, ticket_id4, "Priya", sla_config)
    time.sleep(0.1)
    status = get_sla_status(r, ticket_id4, sla_config)
    assert status == "ok"
    print(f"   ✓ SLA status: {status}")
    
    # Cleanup
    for key in r.scan_iter("ticket:claim:*"):
        r.delete(key)
    for key in r.scan_iter("ticket:sla:*"):
        r.delete(key)
    
    print("\n✅ Claim TTL integration test passed!")
    return True


if __name__ == "__main__":
    try:
        test_claim_ttl_integration()
        print("\n✅ Claim TTL integration test passed!")
        sys.exit(0)
    except Exception as e:
        print(f"\n❌ Claim TTL integration test failed: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)