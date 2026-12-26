"""Tests for audit export signing and WORM chain integrity."""

import base64
import copy
import hashlib
import json
import multiprocessing
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

import app.audit_export as audit_export
from app.audit_export import (
    AuditExporter,
    generate_signing_key,
    load_worm_records,
    verify_worm_chain,
    verify_worm_log,
)


def _bundle_data(ticket_id: str, description: str, exported_at: float = 1700000000.0) -> dict:
    return {
        "ticket_id": ticket_id,
        "ticket": {"id": ticket_id, "description": description},
        "audit_events": [],
        "exported_at": exported_at,
        "exported_by": "auditor",
    }


def _process_exporter(worm_dir: str, signing_key: str, index: int, barrier) -> None:
    exporter = AuditExporter(signing_key=signing_key, worm_enabled=True, worm_dir=worm_dir)
    barrier.wait()
    exporter._sign_and_publish(_bundle_data(f"proc-{index}", f"process {index}"))


def test_concurrent_threaded_exports_do_not_fork_chain(tmp_path):
    signing_key = generate_signing_key()
    count = 24

    def export(index: int) -> str:
        exporter = AuditExporter(
            signing_key=signing_key, worm_enabled=True, worm_dir=tmp_path
        )
        bundle = exporter._sign_and_publish(
            _bundle_data(f"thread-{index}", f"thread {index}")
        )
        return bundle.chain_hash

    with ThreadPoolExecutor(max_workers=8) as pool:
        chain_hashes = list(pool.map(export, range(count)))

    records = load_worm_records(tmp_path)
    assert len(records) == count
    assert len(set(chain_hashes)) == count
    valid, error = verify_worm_chain(records, signing_key=signing_key)
    assert valid and error is None, error
    valid, error, verified_count = verify_worm_log(tmp_path, signing_key=signing_key)
    assert valid and error is None and verified_count == count


def test_concurrent_process_exports_do_not_fork_chain(tmp_path):
    signing_key = generate_signing_key()
    process_count = 6
    ctx = multiprocessing.get_context("fork")
    barrier = ctx.Barrier(process_count)
    processes = [
        ctx.Process(
            target=_process_exporter,
            args=(str(tmp_path), signing_key, index, barrier),
        )
        for index in range(process_count)
    ]
    for process in processes:
        process.start()
    for process in processes:
        process.join(timeout=30)
        assert process.exitcode == 0

    records = load_worm_records(tmp_path)
    assert len(records) == process_count
    valid, error = verify_worm_chain(records, signing_key=signing_key)
    assert valid and error is None, error
    valid, error, verified_count = verify_worm_log(tmp_path, signing_key=signing_key)
    assert valid and error is None and verified_count == process_count


def test_worm_log_detects_chain_and_signature_tampering(tmp_path):
    signing_key = generate_signing_key()
    exporter = AuditExporter(
        signing_key=signing_key, worm_enabled=True, worm_dir=tmp_path
    )
    exporter._sign_and_publish(_bundle_data("1", "first"))
    exporter._sign_and_publish(_bundle_data("2", "second"))
    records = load_worm_records(tmp_path)
    assert verify_worm_chain(records, signing_key=signing_key) == (True, None)

    tampered_chain = copy.deepcopy(records)
    tampered_chain[0]["bundle_hash"] = "0" * 64
    valid, error = verify_worm_chain(tampered_chain, signing_key=signing_key)
    assert not valid and "Chain hash mismatch" in error

    tampered_signature = copy.deepcopy(records)
    tampered_signature[1]["signature"] = "0" * 64
    valid, error = verify_worm_chain(tampered_signature, signing_key=signing_key)
    assert not valid and "Signature mismatch" in error

    worm_file = next(tmp_path.glob("audit-*.jsonl"))
    lines = worm_file.read_text().splitlines()
    record = json.loads(lines[1])
    record["signature"] = "f" * 64
    lines[1] = json.dumps(record, sort_keys=True)
    worm_file.write_text("\n".join(lines) + "\n")
    valid, error, _ = verify_worm_log(tmp_path, signing_key=signing_key)
    assert not valid and "Signature mismatch" in error

    deleted = copy.deepcopy(records[1:])
    valid, error = verify_worm_chain(deleted, signing_key=signing_key)
    assert not valid and "Chain hash mismatch" in error


def test_s3_upload_sends_object_lock_checksum_header(monkeypatch):
    sink = audit_export.S3AuditSink(
        bucket="audit-bucket",
        access_key="AKIA_TEST",
        secret_key="secret",
    )
    bundle = audit_export.AuditBundle(
        ticket_id="t1",
        ticket={},
        audit_events=[],
        exported_at=1700000000.0,
        exported_by="auditor",
        signature="sig",
        chain_hash="chain",
    )
    payload = b'{"ticket_id": "t1"}'
    captured = {}

    class Resp:
        status_code = 200
        text = ""

    def put(url, content, headers, timeout):
        captured.update(url=url, content=content, headers=headers, timeout=timeout)
        return Resp()

    monkeypatch.setattr(audit_export.httpx, "put", put)
    sink.upload(bundle, payload)

    expected = base64.b64encode(
        hashlib.md5(payload, usedforsecurity=False).digest()
    ).decode()
    assert captured["headers"]["Content-MD5"] == expected


def test_legacy_bundle_signature_still_verifies():
    signing_key = generate_signing_key()
    exporter = AuditExporter(signing_key=signing_key, worm_enabled=False)
    data = _bundle_data("1", "legacy")
    bundle_hash = exporter._compute_bundle_hash(data)
    chain_hash = audit_export._chain_hash(None, bundle_hash)
    legacy_signature = audit_export._sign_hash(
        signing_key.encode(), bundle_hash, chain_hash
    )
    bundle = audit_export.AuditBundle(
        ticket_id=data["ticket_id"],
        ticket=data["ticket"],
        audit_events=[],
        exported_at=data["exported_at"],
        exported_by=data["exported_by"],
        signature=legacy_signature,
        chain_hash=chain_hash,
    )
    assert exporter.verify_bundle(bundle) is True


def test_worm_record_metadata_is_signature_bound(tmp_path):
    signing_key = generate_signing_key()
    exporter = AuditExporter(
        signing_key=signing_key, worm_enabled=True, worm_dir=tmp_path
    )
    exporter._sign_and_publish(_bundle_data("1", "first"))
    records = load_worm_records(tmp_path)

    tampered = copy.deepcopy(records)
    tampered[0]["exported_by"] = "someone-else"
    valid, error = verify_worm_chain(tampered, signing_key=signing_key)
    assert not valid and "Signature mismatch" in error


def test_verify_worm_chain_fails_closed_without_configured_key(tmp_path, monkeypatch):
    monkeypatch.setattr(audit_export, "AUDIT_SIGNING_KEY", "")
    monkeypatch.delenv("AUDIT_SIGNING_KEY", raising=False)
    signing_key = generate_signing_key()
    exporter = AuditExporter(
        signing_key=signing_key, worm_enabled=True, worm_dir=tmp_path
    )
    exporter._sign_and_publish(_bundle_data("1", "first"))
    records = load_worm_records(tmp_path)

    valid, error = verify_worm_chain(records)
    assert not valid and "Signing key required" in error


def test_unsigned_dev_bundle_does_not_verify_except_explicit_test_mode(monkeypatch):
    exporter = AuditExporter(signing_key="", worm_enabled=False)
    bundle = exporter._sign_and_publish(_bundle_data("1", "unsigned"))
    assert bundle.signature.startswith("dev-unsigned-")

    monkeypatch.delenv("AUDIT_ALLOW_UNSIGNED_VERIFY", raising=False)
    monkeypatch.setenv("ENV", "dev")
    assert exporter.verify_bundle(bundle) is False

    explicit = AuditExporter(
        signing_key="", worm_enabled=False, allow_unsigned_verify=True
    )
    assert explicit.verify_bundle(bundle) is True

    monkeypatch.setenv("AUDIT_ALLOW_UNSIGNED_VERIFY", "true")
    assert exporter.verify_bundle(bundle) is True


def test_unsigned_worm_records_do_not_verify_except_explicit_test_mode(tmp_path, monkeypatch):
    monkeypatch.delenv("AUDIT_ALLOW_UNSIGNED_VERIFY", raising=False)
    monkeypatch.setenv("ENV", "dev")
    exporter = AuditExporter(signing_key="", worm_enabled=True, worm_dir=tmp_path)
    exporter._sign_and_publish(_bundle_data("1", "unsigned"))

    valid, error, count = verify_worm_log(tmp_path)
    assert not valid and "Unsigned" in error and count == 1
    valid, error, count = verify_worm_log(tmp_path, allow_unsigned=True)
    assert valid and error is None and count == 1


def test_bundle_signature_and_chain_continuity_failures(tmp_path):
    signing_key = generate_signing_key()
    exporter = AuditExporter(
        signing_key=signing_key, worm_enabled=True, worm_dir=tmp_path
    )
    first = exporter._sign_and_publish(_bundle_data("1", "first"))
    second = exporter._sign_and_publish(_bundle_data("2", "second"))

    assert exporter.verify_bundle(first) is True
    assert exporter.verify_bundle(second) is True
    assert exporter.verify_bundle(second, previous_chain_hash=first.chain_hash) is True
    assert exporter.verify_bundle(second, previous_chain_hash="0" * 64) is False

    wrong_key = AuditExporter(
        signing_key=generate_signing_key(), worm_enabled=True, worm_dir=tmp_path
    )
    assert wrong_key.verify_bundle(first) is False

    tampered_content = copy.deepcopy(second)
    tampered_content.ticket["description"] = "tampered"
    assert exporter.verify_bundle(tampered_content) is False

    tampered_chain = copy.deepcopy(second)
    tampered_chain.chain_hash = "0" * 64
    assert exporter.verify_bundle(tampered_chain) is False

    records = load_worm_records(tmp_path)
    valid, error = verify_worm_chain(records, signing_key=generate_signing_key())
    assert not valid and "Signature mismatch" in error


def test_chain_head_anchor_detects_truncation_and_deletion(tmp_path, monkeypatch):
    signing_key = generate_signing_key()
    anchor = tmp_path / "anchor" / "head.jsonl"
    worm = tmp_path / "worm"
    monkeypatch.setattr(audit_export, "AUDIT_CHAIN_HEAD_ANCHOR", str(anchor))
    exporter = AuditExporter(signing_key=signing_key, worm_enabled=True, worm_dir=worm)
    exporter._sign_and_publish(_bundle_data("1", "first"))
    second = exporter._sign_and_publish(_bundle_data("2", "second"))

    valid, error, count = verify_worm_log(worm, signing_key=signing_key)
    assert valid and error is None and count == 2
    assert json.loads(anchor.read_text().splitlines()[-1]) == {
        "chain_hash": second.chain_hash,
        "count": 2,
    }

    worm_file = next(worm.glob("audit-*.jsonl"))
    lines = worm_file.read_text().splitlines()
    worm_file.write_text("\n".join(lines[:-1]) + "\n")
    valid, error, count = verify_worm_log(worm, signing_key=signing_key)
    assert not valid and "anchor mismatch" in error.lower() and count == 1

    worm_file.unlink()
    valid, error, count = verify_worm_log(worm, signing_key=signing_key)
    assert not valid and "empty" in error.lower() and count == 0

    anchor.unlink()
    valid, error, _ = verify_worm_log(worm, signing_key=signing_key)
    assert not valid and "unreadable" in error.lower()


def test_anchor_write_failure_fails_closed(tmp_path, monkeypatch):
    monkeypatch.setattr(
        audit_export, "AUDIT_CHAIN_HEAD_ANCHOR", str(tmp_path / "anchor.jsonl")
    )

    def fail_anchor(*_args, **_kwargs):
        raise OSError("anchor unavailable")

    monkeypatch.setattr(audit_export, "_append_anchor_record", fail_anchor)
    exporter = AuditExporter(
        signing_key=generate_signing_key(), worm_enabled=True, worm_dir=tmp_path / "worm"
    )
    with pytest.raises(OSError, match="anchor unavailable"):
        exporter._sign_and_publish(_bundle_data("1", "first"))


@pytest.mark.parametrize("mode", ["production", "Prod"])
def test_audit_export_prod_env_aliases_enforce_guards(mode):
    root = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    env.update(
        {
            "ENV": mode,
            "AUDIT_SIGNING_KEY": "",
            "AUDIT_EXPORT_PROVIDER": "local",
            "AUDIT_EXPORT_BUCKET": "",
            "AUDIT_WORM_ENABLED": "false",
            "AUDIT_CHAIN_HEAD_ANCHOR": "",
        }
    )
    proc = subprocess.run(
        [sys.executable, "-c", "import app.audit_export"],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode != 0 and "AUDIT_SIGNING_KEY" in proc.stderr


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
