"""Tests for audit export signing and WORM chain integrity."""

import copy
import json
import multiprocessing
from concurrent.futures import ThreadPoolExecutor

import pytest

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


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
