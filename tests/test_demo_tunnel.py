"""Tests for the free public-demo tunnel helpers."""

import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _env_with_fake_cloudflared(tmp_path: Path) -> dict:
    fake = tmp_path / "cloudflared"
    fake.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake.chmod(0o755)
    env = os.environ.copy()
    env["CLOUDFLARED_BIN"] = str(fake)
    return env


def test_demo_env_is_synthetic_and_safe():
    values = {}
    for line in (ROOT / ".env.demo.example").read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            values[key] = value

    assert values["ENV"] == "dev"
    assert values["LLM_MOCK_MODE"] == "1"
    assert values["CONSOLE_BASIC_AUTH"]
    assert int(values["RATE_LIMIT_PER_MINUTE"]) > 0
    assert values["GROQ_API_KEY"] == ""
    assert values["OPENROUTER_API_KEY"] == ""
    assert "demo" in values["SUBMITTER_API_KEY"]
    assert values["AUDIT_WORM_ENABLED"] == "false"


def test_tunnel_dry_run_demo_target(tmp_path):
    result = subprocess.run(
        ["bash", "scripts/tunnel_up.sh", "--mode", "demo", "--dry-run", "--no-start"],
        cwd=ROOT,
        env=_env_with_fake_cloudflared(tmp_path),
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "target=http://127.0.0.1:8010" in result.stdout
    assert "tunnel --url http://127.0.0.1:8010" in result.stdout


def test_tunnel_dry_run_prod_sim_skips_local_tls_verify(tmp_path):
    result = subprocess.run(
        ["bash", "scripts/tunnel_up.sh", "--mode", "prod-sim", "--dry-run", "--no-start"],
        cwd=ROOT,
        env=_env_with_fake_cloudflared(tmp_path),
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "target=https://localhost:18443" in result.stdout
    assert "--no-tls-verify" in result.stdout


def test_demo_tunnel_scripts_are_executable_and_syntax_valid():
    for name in ("demo_public_up.sh", "demo_public_down.sh", "tunnel_up.sh"):
        path = ROOT / "scripts" / name
        assert os.access(path, os.X_OK), f"{name} is not executable"
        result = subprocess.run(
            ["bash", "-n", str(path)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stderr
