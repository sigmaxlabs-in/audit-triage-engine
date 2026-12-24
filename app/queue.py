"""Queue claim/lock/assignment and SLA tracking for pending approvals."""

import time
from dataclasses import dataclass
from typing import Any, Optional

import redis
from redis.lock import Lock


# Redis keys
CLAIM_PREFIX = "ticket:claim:"
SLA_PREFIX = "ticket:sla:"

# Default SLA: 4 business hours = 14400 seconds
DEFAULT_SLA_SECONDS = 4 * 3600
# Claim TTL: 1 hour (auto-release if approver goes idle)
CLAIM_TTL_SECONDS = 3600


@dataclass
class ClaimInfo:
    """Information about a ticket claim."""
    ticket_id: str
    claimed_by: str
    claimed_at: float
    expires_at: float
    sla_deadline: float
    sla_status: str  # "ok", "warning", "breached"


@dataclass
class SLAConfig:
    """SLA configuration."""
    sla_seconds: int = DEFAULT_SLA_SECONDS
    warning_threshold_pct: float = 0.8  # Warn at 80% of SLA


def _claim_key(ticket_id: str) -> str:
    return f"{CLAIM_PREFIX}{ticket_id}"


def _sla_key(ticket_id: str) -> str:
    return f"{SLA_PREFIX}{ticket_id}"


def claim_ticket(
    redis_client: redis.Redis,
    ticket_id: str,
    approver_name: str,
    sla_config: Optional[SLAConfig] = None,
) -> ClaimInfo:
    """
    Claim a pending approval ticket for an approver.
    
    Returns ClaimInfo if successful, raises ValueError if already claimed.
    """
    if sla_config is None:
        sla_config = SLAConfig()
    
    key = _claim_key(ticket_id)
    sla_key = _sla_key(ticket_id)
    
    now = time.time()
    expires_at = now + CLAIM_TTL_SECONDS
    sla_deadline = now + sla_config.sla_seconds
    
    # Try to set claim with NX (only if not exists) and EX (TTL)
    claimed = redis_client.set(
        key,
        approver_name,
        nx=True,
        ex=CLAIM_TTL_SECONDS,
    )
    
    if not claimed:
        # Check who owns it
        current = redis_client.get(key)
        current_approver = current if current else "unknown"
        raise ValueError(f"Ticket {ticket_id} already claimed by {current_approver}")
    
    # Store SLA deadline
    redis_client.set(sla_key, str(sla_deadline), ex=CLAIM_TTL_SECONDS + 300)
    
    return ClaimInfo(
        ticket_id=ticket_id,
        claimed_by=approver_name,
        claimed_at=now,
        expires_at=expires_at,
        sla_deadline=sla_deadline,
        sla_status=_compute_sla_status(now, sla_deadline, sla_config),
    )


def release_claim(
    redis_client: redis.Redis,
    ticket_id: str,
    approver_name: str,
) -> bool:
    """
    Release a claim on a ticket.
    
    Only the claimant can release. Returns True if released, False if not owned.
    """
    key = _claim_key(ticket_id)
    sla_key = _sla_key(ticket_id)
    
    # Use Lua script for atomic check-and-delete
    lua = """
    if redis.call("GET", KEYS[1]) == ARGV[1] then
        redis.call("DEL", KEYS[1], KEYS[2])
        return 1
    else
        return 0
    end
    """
    result = redis_client.eval(lua, 2, key, sla_key, approver_name)
    return result == 1


def clear_claim(redis_client: redis.Redis, ticket_id: str) -> None:
    """Remove claim/SLA keys once a ticket reaches a terminal state."""
    redis_client.delete(_claim_key(ticket_id), _sla_key(ticket_id))


def get_claim(redis_client: redis.Redis, ticket_id: str) -> Optional[ClaimInfo]:
    """Get current claim info for a ticket, or None if not claimed."""
    key = _claim_key(ticket_id)
    sla_key = _sla_key(ticket_id)
    
    claimed_by = redis_client.get(key)
    if not claimed_by:
        return None
    
    approver = claimed_by.decode() if isinstance(claimed_by, bytes) else claimed_by
    
    sla_deadline_raw = redis_client.get(sla_key)
    if sla_deadline_raw:
        sla_deadline = float(sla_deadline_raw.decode() if isinstance(sla_deadline_raw, bytes) else sla_deadline_raw)
    else:
        # Fallback: compute from claim TTL
        ttl = redis_client.ttl(key)
        sla_deadline = time.time() + ttl if ttl > 0 else time.time()
    
    # Get claim TTL for claimed_at
    ttl = redis_client.ttl(key)
    claimed_at = time.time() - (CLAIM_TTL_SECONDS - ttl) if ttl > 0 else time.time()
    expires_at = time.time() + ttl if ttl > 0 else time.time()
    
    return ClaimInfo(
        ticket_id=ticket_id,
        claimed_by=approver,
        claimed_at=claimed_at,
        expires_at=expires_at,
        sla_deadline=sla_deadline,
        sla_status=_compute_sla_status(time.time(), sla_deadline),
    )


def extend_claim(redis_client: redis.Redis, ticket_id: str, approver_name: str) -> Optional[ClaimInfo]:
    """Extend claim TTL for an active claim (e.g., on heartbeat). Returns new ClaimInfo or None if not owned."""
    key = _claim_key(ticket_id)
    sla_key = _sla_key(ticket_id)
    
    # Atomic check-and-extend
    lua = """
    if redis.call("GET", KEYS[1]) == ARGV[1] then
        redis.call("EXPIRE", KEYS[1], ARGV[2])
        redis.call("EXPIRE", KEYS[2], ARGV[2] + 300)
        return 1
    else
        return 0
    end
    """
    result = redis_client.eval(lua, 2, key, sla_key, approver_name, CLAIM_TTL_SECONDS)
    if result == 1:
        return get_claim(redis_client, ticket_id)
    return None


def _compute_sla_status(now: float, sla_deadline: float, sla_config: Optional[SLAConfig] = None) -> str:
    """Compute SLA status: ok, warning, breached."""
    if sla_config is None:
        sla_config = SLAConfig()
    
    if now >= sla_deadline:
        return "breached"
    
    elapsed_pct = (now - (sla_deadline - sla_config.sla_seconds)) / sla_config.sla_seconds
    if elapsed_pct >= sla_config.warning_threshold_pct:
        return "warning"
    
    return "ok"


def get_sla_status(redis_client: redis.Redis, ticket_id: str, sla_config: Optional[SLAConfig] = None) -> str:
    """Get current SLA status for a ticket."""
    sla_key = _sla_key(ticket_id)
    sla_deadline_raw = redis_client.get(sla_key)
    if not sla_deadline_raw:
        return "unknown"
    
    sla_deadline = float(sla_deadline_raw.decode() if isinstance(sla_deadline_raw, bytes) else sla_deadline_raw)
    return _compute_sla_status(time.time(), sla_deadline, sla_config)


def list_claims(redis_client: redis.Redis, pattern: str = "ticket:claim:*") -> list[ClaimInfo]:
    """List all active claims."""
    claims = []
    for key in redis_client.scan_iter(match=pattern):
        ticket_id = key.decode().replace(CLAIM_PREFIX, "")
        claim = get_claim(redis_client, ticket_id)
        if claim:
            claims.append(claim)
    return claims


def auto_release_expired_claims(redis_client: redis.Redis) -> int:
    """Clean up any orphaned claim keys (shouldn't happen with TTL but safety net)."""
    # Redis TTL handles expiration automatically
    # This is a no-op but kept for API completeness
    return 0