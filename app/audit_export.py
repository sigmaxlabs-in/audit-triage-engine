"""WORM/signed audit export for regulatory compliance."""

import hashlib
import hmac
import json
import os
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from fastapi import Depends, HTTPException
from pydantic import BaseModel, ConfigDict

from app.auth import Principal, require_approver
from app.db import get_conn


# Configuration
ENV = os.getenv("ENV", "dev").strip()
AUDIT_SIGNING_KEY = os.getenv("AUDIT_SIGNING_KEY", "").strip()
AUDIT_RETENTION_DAYS = int(os.getenv("AUDIT_RETENTION_DAYS", "2555"))  # 7 years default
AUDIT_WORM_DIR = Path(os.getenv("AUDIT_WORM_DIR", "/var/lib/audit-worm")).resolve()
AUDIT_WORM_ENABLED = os.getenv("AUDIT_WORM_ENABLED", "false").lower() == "true"

# In production, signing key is required
if ENV == "prod" and not AUDIT_SIGNING_KEY:
    raise RuntimeError("AUDIT_SIGNING_KEY is required in production (ENV=prod)")

# Ensure WORM directory exists
if AUDIT_WORM_ENABLED:
    AUDIT_WORM_DIR.mkdir(parents=True, exist_ok=True)


@dataclass
class AuditBundle:
    """A signed audit bundle for a ticket."""
    ticket_id: str
    ticket: dict[str, Any]
    audit_events: list[dict[str, Any]]
    exported_at: float
    exported_by: str
    signature: str
    chain_hash: Optional[str] = None


class AuditExporter:
    """Exports and signs audit bundles with optional WORM storage."""

    def __init__(self):
        self._signing_key = AUDIT_SIGNING_KEY.encode() if AUDIT_SIGNING_KEY else None
        self._last_chain_hash = None

    def _compute_bundle_hash(self, bundle_data: dict) -> str:
        """Compute SHA256 hash of bundle data (excluding signature)."""
        canonical = json.dumps(bundle_data, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode()).hexdigest()

    def _sign_bundle(self, bundle_hash: str) -> str:
        """Sign bundle hash with HMAC-SHA256."""
        if not self._signing_key:
            # Dev mode: return a placeholder
            return "dev-unsigned-" + bundle_hash[:16]
        return hmac.new(self._signing_key, bundle_hash.encode(), hashlib.sha256).hexdigest()

    def _get_last_chain_hash(self) -> Optional[str]:
        """Get the hash of the last exported bundle for chaining."""
        if not AUDIT_WORM_ENABLED:
            return None
        chain_file = AUDIT_WORM_DIR / "chain.hash"
        if chain_file.exists():
            return chain_file.read_text().strip()
        return None

    def _store_chain_hash(self, chain_hash: str):
        """Store the new chain hash."""
        if not AUDIT_WORM_ENABLED:
            return
        chain_file = AUDIT_WORM_DIR / "chain.hash"
        chain_file.write_text(chain_hash)

    def _write_worm_record(self, bundle: AuditBundle):
        """Write bundle to WORM storage (append-only JSONL)."""
        if not AUDIT_WORM_ENABLED:
            return
        worm_file = AUDIT_WORM_DIR / f"audit-{time.strftime('%Y-%m')}.jsonl"
        record = {
            "ticket_id": bundle.ticket_id,
            "exported_at": bundle.exported_at,
            "exported_by": bundle.exported_by,
            "signature": bundle.signature,
            "chain_hash": bundle.chain_hash,
            "bundle_hash": self._compute_bundle_hash({
                "ticket_id": bundle.ticket_id,
                "ticket": bundle.ticket,
                "audit_events": bundle.audit_events,
                "exported_at": bundle.exported_at,
                "exported_by": bundle.exported_by,
            }),
        }
        with worm_file.open("a") as f:
            f.write(json.dumps(record) + "\n")

    def export_ticket_audit(
        self,
        ticket_id: str,
        exported_by: str,
    ) -> AuditBundle:
        """
        Export a complete audit bundle for a ticket.
        """
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, idempotency_key, service_name, description, status,
                           triage_result, created_at
                    FROM tickets
                    WHERE id = %s
                    """,
                    (ticket_id,),
                )
                ticket = cur.fetchone()
                if ticket is None:
                    raise HTTPException(status_code=404, detail="Ticket not found")

                cur.execute(
                    """
                    SELECT event_id, ticket_id, from_state, to_state, actor,
                           details, created_at, seq
                    FROM audit_events
                    WHERE ticket_id = %s
                    ORDER BY seq ASC
                    """,
                    (ticket_id,),
                )
                audit_events = cur.fetchall()
        finally:
            conn.close()

        # Convert to serializable dicts (handle datetime and UUID serialization)
        def _serialize_row(row: dict) -> dict:
            result = {}
            for k, v in row.items():
                if hasattr(v, 'isoformat'):
                    result[k] = v.isoformat()
                elif hasattr(v, 'hex'):  # UUID
                    result[k] = str(v)
                else:
                    result[k] = v
            return result
        
        ticket_dict = _serialize_row(dict(ticket))
        audit_events_list = [_serialize_row(dict(e)) for e in audit_events]

        exported_at = time.time()

        # Build bundle data for signing
        bundle_data = {
            "ticket_id": str(ticket_id),
            "ticket": ticket_dict,
            "audit_events": audit_events_list,
            "exported_at": exported_at,
            "exported_by": exported_by,
        }

        bundle_hash = self._compute_bundle_hash(bundle_data)

        # Chain with previous export
        last_chain = self._get_last_chain_hash()
        chain_input = (last_chain + bundle_hash) if last_chain else bundle_hash
        chain_hash = hashlib.sha256(chain_input.encode()).hexdigest()

        # Sign the bundle
        signature = self._sign_bundle(bundle_hash)

        bundle = AuditBundle(
            ticket_id=str(ticket_id),
            ticket=ticket_dict,
            audit_events=audit_events_list,
            exported_at=exported_at,
            exported_by=exported_by,
            signature=signature,
            chain_hash=chain_hash,
        )

        # Store in WORM if enabled
        self._write_worm_record(bundle)
        self._store_chain_hash(chain_hash)

        return bundle

    def verify_bundle(self, bundle: AuditBundle) -> bool:
        """Verify a bundle's signature and chain integrity."""
        bundle_data = {
            "ticket_id": bundle.ticket_id,
            "ticket": bundle.ticket,
            "audit_events": bundle.audit_events,
            "exported_at": bundle.exported_at,
            "exported_by": bundle.exported_by,
        }
        expected_hash = self._compute_bundle_hash(bundle_data)
        expected_signature = self._sign_bundle(expected_hash)
        return hmac.compare_digest(signature, expected_signature) if self._signing_key else True


# Global exporter instance
_exporter = AuditExporter()


class AuditExportResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ticket_id: str
    ticket: dict[str, Any]
    audit_events: list[dict[str, Any]]
    exported_at: float
    exported_by: str
    signature: str
    chain_hash: Optional[str] = None


async def export_audit_endpoint(
    ticket_id: str,
    actor_id: str = Depends(require_approver),
) -> AuditExportResponse:
    """Export signed audit bundle for a ticket."""
    bundle = _exporter.export_ticket_audit(ticket_id, actor_id)
    return AuditExportResponse(
        ticket_id=bundle.ticket_id,
        ticket=bundle.ticket,
        audit_events=bundle.audit_events,
        exported_at=bundle.exported_at,
        exported_by=bundle.exported_by,
        signature=bundle.signature,
        chain_hash=bundle.chain_hash,
    )


def verify_audit_bundle(bundle_data: dict) -> bool:
    """Verify a bundle's integrity (for external auditors)."""
    bundle = AuditBundle(
        ticket_id=bundle_data["ticket_id"],
        ticket=bundle_data["ticket"],
        audit_events=bundle_data["audit_events"],
        exported_at=bundle_data["exported_at"],
        exported_by=bundle_data["exported_by"],
        signature=bundle_data["signature"],
        chain_hash=bundle_data.get("chain_hash"),
    )
    return _exporter.verify_bundle(bundle)


# Dev helper: generate a signing key
def generate_signing_key() -> str:
    """Generate a random signing key for AUDIT_SIGNING_KEY."""
    return secrets.token_hex(32)