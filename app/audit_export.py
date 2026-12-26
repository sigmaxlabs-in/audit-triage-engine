"""WORM/signed audit export for regulatory compliance.

Chain appends are serialized with an in-process lock plus an exclusive file
lock (``fcntl.flock``) on the WORM directory so concurrent exports cannot fork
the chain. Each bundle signature binds both the bundle hash and its chain hash,
and verification paths check signatures plus chain continuity.

Production requirement: the local JSONL WORM log is not externally immutable.
For ``ENV=prod``/``production`` either set ``AUDIT_CHAIN_HEAD_ANCHOR`` to an
append-only file path outside the WORM directory (each append records the
chain head and count there; verification fails on missing/mismatched anchor or
empty log) or upload bundles to an S3/GCS bucket configured with object
lock/retention; the verifier must also be given the signing key
(``AUDIT_SIGNING_KEY``) to authenticate signatures.
"""

import base64
import contextlib
import datetime
import fcntl
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import httpx
from fastapi import Depends, HTTPException
from pydantic import BaseModel, ConfigDict

from app.auth import Principal, require_approver
from app.db import get_conn


# Configuration
ENV = os.getenv("ENV", "dev").strip().lower()
_IS_PROD = ENV in {"prod", "production"}
AUDIT_SIGNING_KEY = os.getenv("AUDIT_SIGNING_KEY", "").strip()
AUDIT_RETENTION_DAYS = int(os.getenv("AUDIT_RETENTION_DAYS", "2555"))  # 7 years default
AUDIT_WORM_DIR = Path(os.getenv("AUDIT_WORM_DIR", "/var/lib/audit-worm")).resolve()
AUDIT_WORM_ENABLED = os.getenv("AUDIT_WORM_ENABLED", "false").lower() == "true"
AUDIT_CHAIN_HEAD_ANCHOR = os.getenv("AUDIT_CHAIN_HEAD_ANCHOR", "").strip()

# External immutable export sink (optional)
AUDIT_EXPORT_PROVIDER = os.getenv("AUDIT_EXPORT_PROVIDER", "local").strip().lower()
AUDIT_EXPORT_BUCKET = os.getenv("AUDIT_EXPORT_BUCKET", "").strip()
AUDIT_EXPORT_ENDPOINT = os.getenv("AUDIT_EXPORT_ENDPOINT", "").strip()
AUDIT_EXPORT_REGION = os.getenv("AUDIT_EXPORT_REGION", "us-east-1").strip()
VALID_EXPORT_PROVIDERS = ("local", "s3", "gcs")

# In production, signing key is required
if _IS_PROD and not AUDIT_SIGNING_KEY:
    raise RuntimeError("AUDIT_SIGNING_KEY is required in production (ENV=prod)")

if AUDIT_EXPORT_PROVIDER not in VALID_EXPORT_PROVIDERS:
    raise RuntimeError(
        f"AUDIT_EXPORT_PROVIDER={AUDIT_EXPORT_PROVIDER!r} must be one of {VALID_EXPORT_PROVIDERS}"
    )

if _IS_PROD and AUDIT_EXPORT_PROVIDER in ("s3", "gcs") and not AUDIT_EXPORT_BUCKET:
    raise RuntimeError(
        f"AUDIT_EXPORT_BUCKET is required when AUDIT_EXPORT_PROVIDER={AUDIT_EXPORT_PROVIDER}"
    )

# In production local WORM must be paired with external chain-head anchoring;
# S3/GCS sinks must use a bucket with object lock/retention enabled.
if _IS_PROD and AUDIT_WORM_ENABLED and AUDIT_EXPORT_PROVIDER == "local" and not AUDIT_CHAIN_HEAD_ANCHOR:
    raise RuntimeError(
        "AUDIT_CHAIN_HEAD_ANCHOR is required in production with local WORM "
        "(or use an object-locked S3/GCS export sink)"
    )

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
    cloud_url: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ticket_id": self.ticket_id,
            "ticket": self.ticket,
            "audit_events": self.audit_events,
            "exported_at": self.exported_at,
            "exported_by": self.exported_by,
            "signature": self.signature,
            "chain_hash": self.chain_hash,
            "cloud_url": self.cloud_url,
        }


def _object_key(ticket_id: str, exported_at: float) -> str:
    """Object key: audit-exports/YYYY/MM/DD/ticket-{id}-{ts}.json (UTC)."""
    dt = datetime.datetime.fromtimestamp(exported_at, tz=datetime.timezone.utc)
    date_prefix = dt.strftime("%Y/%m/%d")
    return f"audit-exports/{date_prefix}/ticket-{ticket_id}-{int(exported_at)}.json"


class S3AuditSink:
    """Uploads signed audit bundles to S3-compatible storage (AWS S3, MinIO, etc.).

    Uses httpx (already a dependency) with a minimal AWS SigV4 PUT — no boto3.
    """

    def __init__(
        self,
        bucket: str,
        endpoint: Optional[str] = None,
        region: str = "us-east-1",
        access_key: Optional[str] = None,
        secret_key: Optional[str] = None,
    ):
        self.bucket = bucket
        self.endpoint = endpoint
        self.region = region
        self.access_key = access_key if access_key is not None else os.getenv("AWS_ACCESS_KEY_ID", "")
        self.secret_key = secret_key if secret_key is not None else os.getenv("AWS_SECRET_ACCESS_KEY", "")

    def _bucket_url(self, key: str) -> str:
        if self.endpoint:
            return f"{self.endpoint.rstrip('/')}/{self.bucket}/{key}"
        return f"https://{self.bucket}.s3.{self.region}.amazonaws.com/{key}"

    def _auth_headers(self, method: str, url: str, payload: bytes, now: Optional[datetime.datetime] = None) -> dict[str, str]:
        """Build SigV4 headers for an S3 request."""
        parsed = urllib.parse.urlsplit(url)
        now = now or datetime.datetime.now(datetime.timezone.utc)
        amz_date = now.strftime("%Y%m%dT%H%M%SZ")
        date_stamp = now.strftime("%Y%m%d")
        payload_hash = hashlib.sha256(payload).hexdigest()
        canonical_uri = urllib.parse.quote(parsed.path or "/", safe="/-_.~")
        canonical_querystring = parsed.query
        canonical_headers = (
            f"host:{parsed.netloc}\n"
            f"x-amz-content-sha256:{payload_hash}\n"
            f"x-amz-date:{amz_date}\n"
        )
        signed_headers = "host;x-amz-content-sha256;x-amz-date"
        canonical_request = "\n".join(
            [method, canonical_uri, canonical_querystring, canonical_headers, signed_headers, payload_hash]
        )
        algorithm = "AWS4-HMAC-SHA256"
        credential_scope = f"{date_stamp}/{self.region}/s3/aws4_request"
        string_to_sign = "\n".join(
            [
                algorithm,
                amz_date,
                credential_scope,
                hashlib.sha256(canonical_request.encode()).hexdigest(),
            ]
        )

        def _sign(key: bytes, msg: str) -> bytes:
            return hmac.new(key, msg.encode(), hashlib.sha256).digest()

        k_date = _sign(("AWS4" + self.secret_key).encode(), date_stamp)
        k_region = _sign(k_date, self.region)
        k_service = _sign(k_region, "s3")
        k_signing = _sign(k_service, "aws4_request")
        signature = hmac.new(k_signing, string_to_sign.encode(), hashlib.sha256).hexdigest()

        return {
            "Authorization": (
                f"{algorithm} Credential={self.access_key}/{credential_scope}, "
                f"SignedHeaders={signed_headers}, Signature={signature}"
            ),
            "X-Amz-Date": amz_date,
            "X-Amz-Content-Sha256": payload_hash,
        }

    def upload(self, bundle: AuditBundle, payload: bytes) -> str:
        """Upload the signed bundle payload. Returns an ``s3://`` URI."""
        if not self.access_key or not self.secret_key:
            raise RuntimeError("AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY are required for S3 export")
        key = _object_key(bundle.ticket_id, bundle.exported_at)
        url = self._bucket_url(key)
        headers = self._auth_headers("PUT", url, payload)
        headers["Content-Type"] = "application/json"
        # S3 Object Lock requires a checksum header for retained uploads.
        headers["Content-MD5"] = base64.b64encode(
            hashlib.md5(payload, usedforsecurity=False).digest()
        ).decode()
        resp = httpx.put(url, content=payload, headers=headers, timeout=30.0)
        if resp.status_code not in (200, 201, 204):
            raise RuntimeError(f"S3 upload failed: HTTP {resp.status_code}: {resp.text[:200]}")
        return f"s3://{self.bucket}/{key}"


class GcsAuditSink:
    """Uploads signed audit bundles via the GCS JSON API (media upload).

    Requires a short-lived OAuth2 access token in ``GCS_ACCESS_TOKEN``.
    """

    API_BASE = "https://storage.googleapis.com"

    def __init__(
        self,
        bucket: str,
        access_token: Optional[str] = None,
        endpoint: Optional[str] = None,
    ):
        self.bucket = bucket
        self.access_token = access_token if access_token is not None else os.getenv("GCS_ACCESS_TOKEN", "")
        self.endpoint = (endpoint or self.API_BASE).rstrip("/")

    def upload(self, bundle: AuditBundle, payload: bytes) -> str:
        """Upload the signed bundle payload. Returns a ``gs://`` URI."""
        if not self.access_token:
            raise RuntimeError("GCS_ACCESS_TOKEN is required for GCS export")
        key = _object_key(bundle.ticket_id, bundle.exported_at)
        name = urllib.parse.quote(key, safe="")
        url = f"{self.endpoint}/upload/storage/v1/b/{self.bucket}/o?uploadType=media&name={name}"
        headers = {
            "Authorization": f"Bearer {self.access_token}",
            "Content-Type": "application/json",
        }
        resp = httpx.post(url, content=payload, headers=headers, timeout=30.0)
        if resp.status_code not in (200, 201):
            raise RuntimeError(f"GCS upload failed: HTTP {resp.status_code}: {resp.text[:200]}")
        return f"gs://{self.bucket}/{key}"


def build_audit_sink(
    provider: str,
    bucket: str = "",
    endpoint: str = "",
    region: str = "us-east-1",
) -> Optional[Any]:
    """Build the configured external sink; returns None for local-only export."""
    provider = (provider or "local").strip().lower()
    if provider == "local":
        return None
    if not bucket:
        raise ValueError(f"AUDIT_EXPORT_BUCKET is required for provider {provider!r}")
    if provider == "s3":
        return S3AuditSink(bucket=bucket, endpoint=endpoint or None, region=region or "us-east-1")
    if provider == "gcs":
        return GcsAuditSink(bucket=bucket, endpoint=endpoint or None)
    raise ValueError(f"Unsupported audit export provider: {provider!r}")


def load_worm_records(worm_dir: Path) -> list[dict[str, Any]]:
    """Read all WORM JSONL records in chronological order, validating JSON."""
    records: list[dict[str, Any]] = []
    for path in sorted(Path(worm_dir).glob("audit-*.jsonl")):
        for line_no, line in enumerate(path.read_text().splitlines(), start=1):
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Malformed WORM record {path.name}:{line_no}: {exc}") from exc
            if not isinstance(record, dict):
                raise ValueError(f"Malformed WORM record {path.name}:{line_no}: not an object")
            missing = {"ticket_id", "bundle_hash", "chain_hash"} - record.keys()
            if missing:
                raise ValueError(
                    f"Malformed WORM record {path.name}:{line_no}: missing {sorted(missing)}"
                )
            records.append(record)
    return records


def _resolve_signing_key(signing_key: Any = None) -> Optional[bytes]:
    if isinstance(signing_key, bytes):
        return signing_key or None
    if signing_key:
        return str(signing_key).encode()
    key = AUDIT_SIGNING_KEY or os.getenv("AUDIT_SIGNING_KEY", "").strip()
    return key.encode() if key else None


def _record_metadata(ticket_id: Any, exported_at: Any, exported_by: Any) -> str:
    return json.dumps(
        {
            "ticket_id": ticket_id,
            "exported_at": exported_at,
            "exported_by": exported_by,
        },
        sort_keys=True,
        separators=(",", ":"),
    )


def _signature_message(
    bundle_hash: str, chain_hash: Optional[str], metadata: Optional[str] = None
) -> str:
    message = f"{bundle_hash}:{chain_hash}" if chain_hash else bundle_hash
    return f"{message}:{metadata}" if metadata is not None else message


def _sign_hash(
    key: bytes,
    bundle_hash: str,
    chain_hash: Optional[str],
    metadata: Optional[str] = None,
) -> str:
    return hmac.new(
        key,
        _signature_message(bundle_hash, chain_hash, metadata).encode(),
        hashlib.sha256,
    ).hexdigest()


def _chain_hash(previous_chain_hash: Optional[str], bundle_hash: str) -> str:
    chain_input = (previous_chain_hash + bundle_hash) if previous_chain_hash else bundle_hash
    return hashlib.sha256(chain_input.encode()).hexdigest()


def _is_hex_digest(value: Any) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(ch in "0123456789abcdef" for ch in value)
    )


def _anchor_path() -> Optional[Path]:
    return Path(AUDIT_CHAIN_HEAD_ANCHOR) if AUDIT_CHAIN_HEAD_ANCHOR else None


def _append_anchor_record(anchor_path: Path, chain_hash: str, count: int) -> None:
    anchor_path.parent.mkdir(parents=True, exist_ok=True)
    record = {"chain_hash": chain_hash, "count": count}
    with anchor_path.open("a") as handle:
        handle.write(json.dumps(record, sort_keys=True) + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def _read_last_anchor(anchor_path: Path) -> tuple[Optional[dict[str, Any]], Optional[str]]:
    try:
        lines = [
            line.strip()
            for line in anchor_path.read_text().splitlines()
            if line.strip()
        ]
    except OSError as exc:
        return None, f"Chain head anchor unreadable: {exc}"
    if not lines:
        return None, f"Chain head anchor is empty: {anchor_path}"
    try:
        record = json.loads(lines[-1])
    except json.JSONDecodeError as exc:
        return None, f"Malformed chain head anchor record: {exc}"
    if (
        not isinstance(record, dict)
        or not _is_hex_digest(record.get("chain_hash"))
        or isinstance(record.get("count"), bool)
        or not isinstance(record.get("count"), int)
        or record["count"] < 0
    ):
        return None, "Malformed chain head anchor record"
    return record, None


def _candidate_signing_keys(signing_key: Any = None) -> list[bytes]:
    key = _resolve_signing_key(signing_key)
    return [key] if key is not None else []


def _unsigned_verify_allowed(explicit: Optional[bool] = None) -> bool:
    if explicit is not None:
        return explicit
    if os.getenv("AUDIT_ALLOW_UNSIGNED_VERIFY", "").strip().lower() in {"1", "true", "yes"}:
        return True
    return os.getenv("ENV", "dev").strip().lower() == "test"


def verify_worm_chain(
    exports: list[dict[str, Any]],
    signing_key: Any = None,
    allow_unsigned: Optional[bool] = None,
) -> tuple[bool, Optional[str]]:
    """Verify a sequence of WORM export records chains correctly and is signed.

    Each record's ``chain_hash`` must equal
    ``sha256(prev_chain_hash + bundle_hash)`` (or ``sha256(bundle_hash)`` for
    the first record). Each record's ``signature`` must be a valid HMAC over
    the bundle, chain, and record metadata hashes; unsigned dev placeholders are
    rejected unless explicit test mode is enabled. If no signing key is supplied
    or configured, verification fails closed.
    """
    candidate_keys = _candidate_signing_keys(signing_key)
    allow_unsigned = _unsigned_verify_allowed(allow_unsigned)
    prev_hash: Optional[str] = None
    for idx, export in enumerate(exports):
        bundle_hash = export.get("bundle_hash")
        chain_hash = export.get("chain_hash")
        signature = export.get("signature")
        if not isinstance(bundle_hash, str) or not isinstance(chain_hash, str):
            return False, f"Record at index {idx} is missing bundle_hash/chain_hash"
        expected = _chain_hash(prev_hash, bundle_hash)
        if chain_hash != expected:
            return False, f"Chain hash mismatch at index {idx}: expected {expected}, got {chain_hash}"
        if not isinstance(signature, str) or not signature:
            return False, f"Record at index {idx} is missing signature"
        if signature.startswith("dev-unsigned-"):
            if not allow_unsigned:
                return False, f"Unsigned WORM record at index {idx}"
        elif candidate_keys:
            metadata = None
            if all(
                field in export
                for field in ("ticket_id", "exported_at", "exported_by")
            ):
                metadata = _record_metadata(
                    export.get("ticket_id"),
                    export.get("exported_at"),
                    export.get("exported_by"),
                )
            if not any(
                hmac.compare_digest(
                    signature, _sign_hash(key, bundle_hash, chain_hash, metadata)
                )
                or (
                    metadata is not None
                    and hmac.compare_digest(
                        signature, _sign_hash(key, bundle_hash, chain_hash)
                    )
                )
                for key in candidate_keys
            ):
                return False, f"Signature mismatch at index {idx}"
        else:
            return False, f"Signing key required to verify WORM record at index {idx}"
        prev_hash = chain_hash
    return True, None


def verify_worm_log(
    worm_dir: Path,
    signing_key: Any = None,
    allow_unsigned: Optional[bool] = None,
) -> tuple[bool, Optional[str], int]:
    """Load and verify the on-disk WORM audit log. Returns (valid, error, count).

    Verifies both chain continuity and record signatures. Local logs still need
    an externally anchored chain head or object-locked sink in production to
    prevent an actor with file access from rewriting the whole chain.
    """
    try:
        records = load_worm_records(worm_dir)
    except ValueError as exc:
        return False, str(exc), 0
    valid, error = verify_worm_chain(
        records, signing_key=signing_key, allow_unsigned=allow_unsigned
    )
    if not valid:
        return valid, error, len(records)
    anchor_path = _anchor_path()
    if anchor_path is not None:
        anchor, anchor_error = _read_last_anchor(anchor_path)
        if anchor_error is not None:
            return False, anchor_error, len(records)
        if not records:
            return False, "WORM log is empty but a chain head anchor exists", 0
        last_chain = records[-1].get("chain_hash")
        if anchor["count"] != len(records) or anchor["chain_hash"] != last_chain:
            return (
                False,
                "Chain head anchor mismatch: "
                f"anchor count {anchor['count']} / {anchor['chain_hash']}, "
                f"log count {len(records)} / {last_chain}",
                len(records),
            )
    return valid, error, len(records)


_WORM_THREAD_LOCK = threading.Lock()


@contextlib.contextmanager
def _worm_lock(worm_dir: Path):
    """Serialize chain read-compute-append across threads and processes."""
    worm_dir.mkdir(parents=True, exist_ok=True)
    lock_path = worm_dir / ".audit-worm.lock"
    with _WORM_THREAD_LOCK:
        with lock_path.open("a+") as lock_file:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


class AuditExporter:
    """Exports and signs audit bundles with optional WORM storage and external sink."""

    def __init__(
        self,
        signing_key: Optional[str] = None,
        sink: Optional[Any] = None,
        worm_enabled: Optional[bool] = None,
        worm_dir: Optional[Path] = None,
        allow_unsigned_verify: Optional[bool] = None,
    ):
        key = signing_key if signing_key is not None else AUDIT_SIGNING_KEY
        self._signing_key = key.encode() if key else None
        self._worm_enabled_override = worm_enabled
        self._worm_dir_override = Path(worm_dir).resolve() if worm_dir is not None else None
        self._allow_unsigned_verify = allow_unsigned_verify
        if sink is not None:
            self._sink = sink
        else:
            self._sink = build_audit_sink(
                AUDIT_EXPORT_PROVIDER,
                AUDIT_EXPORT_BUCKET,
                AUDIT_EXPORT_ENDPOINT,
                AUDIT_EXPORT_REGION,
            )

    def _worm_enabled(self) -> bool:
        if self._worm_enabled_override is not None:
            return self._worm_enabled_override
        return AUDIT_WORM_ENABLED

    def _worm_dir(self) -> Path:
        return self._worm_dir_override if self._worm_dir_override is not None else AUDIT_WORM_DIR

    def _compute_bundle_hash(self, bundle_data: dict) -> str:
        """Compute SHA256 hash of bundle data (excluding signature)."""
        canonical = json.dumps(bundle_data, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode()).hexdigest()

    def _sign_bundle(
        self,
        bundle_hash: str,
        chain_hash: Optional[str] = None,
        metadata: Optional[str] = None,
    ) -> str:
        """Sign bundle, chain, and metadata hashes with HMAC-SHA256 (dev placeholder without key)."""
        if not self._signing_key:
            return "dev-unsigned-" + bundle_hash[:16]
        return _sign_hash(self._signing_key, bundle_hash, chain_hash, metadata)

    def _worm_state(self) -> tuple[Optional[str], int]:
        """Return the last persisted chain hash and record count."""
        records = load_worm_records(self._worm_dir())
        if not records:
            return None, 0
        last = records[-1].get("chain_hash")
        if not isinstance(last, str):
            raise ValueError("Last WORM record is missing chain_hash")
        return last, len(records)

    def _write_worm_record(self, bundle: AuditBundle, bundle_hash: str) -> None:
        """Append a tamper-evident record to the WORM JSONL log."""
        worm_dir = self._worm_dir()
        worm_dir.mkdir(parents=True, exist_ok=True)
        month = time.strftime("%Y-%m", time.gmtime(bundle.exported_at))
        worm_file = worm_dir / f"audit-{month}.jsonl"
        record = {
            "ticket_id": bundle.ticket_id,
            "exported_at": bundle.exported_at,
            "exported_by": bundle.exported_by,
            "signature": bundle.signature,
            "chain_hash": bundle.chain_hash,
            "bundle_hash": bundle_hash,
        }
        with worm_file.open("a") as f:
            f.write(json.dumps(record, sort_keys=True) + "\n")
            f.flush()
            os.fsync(f.fileno())

    def _sign_and_publish(self, bundle_data: dict[str, Any]) -> AuditBundle:
        """Hash, chain, sign, and persist a bundle payload."""
        bundle_hash = self._compute_bundle_hash(bundle_data)
        metadata = _record_metadata(
            bundle_data["ticket_id"],
            bundle_data["exported_at"],
            bundle_data["exported_by"],
        )
        if self._worm_enabled():
            # Hold the lock across reading the chain head, signing, and append.
            with _worm_lock(self._worm_dir()):
                last_chain, prior_count = self._worm_state()
                chain_hash = _chain_hash(last_chain, bundle_hash)
                signature = self._sign_bundle(bundle_hash, chain_hash, metadata)
                bundle = AuditBundle(
                    ticket_id=bundle_data["ticket_id"],
                    ticket=bundle_data["ticket"],
                    audit_events=bundle_data["audit_events"],
                    exported_at=bundle_data["exported_at"],
                    exported_by=bundle_data["exported_by"],
                    signature=signature,
                    chain_hash=chain_hash,
                )
                self._write_worm_record(bundle, bundle_hash)
                anchor_path = _anchor_path()
                if anchor_path is not None:
                    _append_anchor_record(anchor_path, chain_hash, prior_count + 1)
        else:
            chain_hash = _chain_hash(None, bundle_hash)
            signature = self._sign_bundle(bundle_hash, chain_hash, metadata)
            bundle = AuditBundle(
                ticket_id=bundle_data["ticket_id"],
                ticket=bundle_data["ticket"],
                audit_events=bundle_data["audit_events"],
                exported_at=bundle_data["exported_at"],
                exported_by=bundle_data["exported_by"],
                signature=signature,
                chain_hash=chain_hash,
            )

        if self._sink is not None:
            payload = json.dumps(bundle.to_dict(), sort_keys=True).encode("utf-8")
            bundle.cloud_url = self._sink.upload(bundle, payload)

        return bundle

    def export_ticket_audit(
        self,
        ticket_id: str,
        exported_by: str,
    ) -> AuditBundle:
        """Export a complete signed audit bundle for a ticket."""
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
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

        def _serialize_row(row: dict) -> dict:
            result = {}
            for k, v in row.items():
                if hasattr(v, "isoformat"):
                    result[k] = v.isoformat()
                elif hasattr(v, "hex"):  # UUID
                    result[k] = str(v)
                else:
                    result[k] = v
            return result

        bundle_data = {
            "ticket_id": str(ticket_id),
            "ticket": _serialize_row(dict(ticket)),
            "audit_events": [_serialize_row(dict(e)) for e in audit_events],
            "exported_at": time.time(),
            "exported_by": exported_by,
        }
        return self._sign_and_publish(bundle_data)

    def verify_bundle(
        self,
        bundle: AuditBundle,
        previous_chain_hash: Optional[str] = None,
    ) -> bool:
        """Verify a bundle's HMAC signature and chain continuity.

        Signatures bind both the bundle hash and chain hash. Without a configured
        signing key, unsigned dev bundles fail verification unless explicit test
        mode (``allow_unsigned_verify=True`` or ``AUDIT_ALLOW_UNSIGNED_VERIFY``)
        is enabled. Chain continuity is checked against ``previous_chain_hash``
        when supplied, otherwise against the first-record link or the persisted
        WORM log when WORM is enabled.
        """
        bundle_data = {
            "ticket_id": bundle.ticket_id,
            "ticket": bundle.ticket,
            "audit_events": bundle.audit_events,
            "exported_at": bundle.exported_at,
            "exported_by": bundle.exported_by,
        }
        bundle_hash = self._compute_bundle_hash(bundle_data)
        chain_hash = bundle.chain_hash
        if not _is_hex_digest(chain_hash):
            return False
        if not isinstance(bundle.signature, str) or not bundle.signature:
            return False
        if self._signing_key is None:
            if not _unsigned_verify_allowed(self._allow_unsigned_verify):
                return False
        elif bundle.signature.startswith("dev-unsigned-"):
            return False
        metadata = _record_metadata(
            bundle.ticket_id, bundle.exported_at, bundle.exported_by
        )
        expected_signature = self._sign_bundle(bundle_hash, chain_hash, metadata)
        legacy_signature = self._sign_bundle(bundle_hash, chain_hash)
        if not (
            hmac.compare_digest(bundle.signature, expected_signature)
            or hmac.compare_digest(bundle.signature, legacy_signature)
        ):
            return False
        if previous_chain_hash is not None:
            return chain_hash == _chain_hash(previous_chain_hash, bundle_hash)
        if chain_hash == _chain_hash(None, bundle_hash):
            return True
        if not self._worm_enabled():
            return False
        try:
            records = load_worm_records(self._worm_dir())
        except (OSError, ValueError):
            return False
        for idx, record in enumerate(records):
            if record.get("bundle_hash") == bundle_hash and record.get("chain_hash") == chain_hash:
                previous = records[idx - 1].get("chain_hash") if idx > 0 else None
                if chain_hash != _chain_hash(previous if isinstance(previous, str) else None, bundle_hash):
                    return False
                valid, _ = verify_worm_chain(records, signing_key=self._signing_key)
                return valid
        return False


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
    cloud_url: Optional[str] = None


async def export_audit_endpoint(
    ticket_id: str,
    actor_id: str = Depends(require_approver),
) -> AuditExportResponse:
    """Export signed audit bundle for a ticket."""
    bundle = _exporter.export_ticket_audit(ticket_id, actor_id)
    return AuditExportResponse(**bundle.to_dict())


def verify_audit_bundle(
    bundle_data: dict,
    previous_chain_hash: Optional[str] = None,
) -> bool:
    """Verify a bundle's integrity and chain link (for external auditors)."""
    bundle = AuditBundle(
        ticket_id=bundle_data["ticket_id"],
        ticket=bundle_data["ticket"],
        audit_events=bundle_data["audit_events"],
        exported_at=bundle_data["exported_at"],
        exported_by=bundle_data["exported_by"],
        signature=bundle_data["signature"],
        chain_hash=bundle_data.get("chain_hash"),
        cloud_url=bundle_data.get("cloud_url"),
    )
    return _exporter.verify_bundle(bundle, previous_chain_hash=previous_chain_hash)


# Dev helper: generate a signing key
def generate_signing_key() -> str:
    """Generate a random signing key for AUDIT_SIGNING_KEY."""
    return secrets.token_hex(32)
