"""Static checks for hardened deployment defaults (audit V-H4)."""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def _env_dict(env):
    if isinstance(env, dict):
        return {str(k): "" if v is None else str(v) for k, v in env.items()}
    result = {}
    for item in env or []:
        key, _, value = str(item).partition("=")
        result[key] = value
    return result


def test_dockerfile_multistage_pinned_non_root_and_no_reload():
    text = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    froms = re.findall(r"(?mi)^FROM\s+(\S+)", text)
    assert len(froms) >= 2, "Dockerfile must be multi-stage"
    for image in froms:
        assert not image.endswith(":latest"), image
        assert "@sha256:" in image or re.search(r"python:3\.12\.\d+-slim", image), image
    assert re.search(r"(?m)^USER\s+(?!root\b)\S+", text), "container must run as non-root"
    assert "--reload" not in text, "production start command must not use --reload"


def test_compose_images_pinned_and_ports_and_mounts_hardened():
    raw = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert ":latest" not in raw
    compose = yaml.safe_load(raw)
    services = compose["services"]
    for svc in services.values():
        image = svc.get("image", "")
        assert not image.endswith(":latest"), image
    for name in ("api", "worker"):
        volumes = [str(v) for v in services[name].get("volumes", [])]
        assert not any(v.startswith(".:") or v.startswith("./:") for v in volumes), name
    for name, svc in services.items():
        for port in svc.get("ports", []):
            assert str(port).startswith("127.0.0.1:"), f"{name} port not bound to localhost: {port}"


def test_compose_has_interpolated_db_credentials_and_redis_auth():
    raw = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "postgres:postgres" not in raw
    compose = yaml.safe_load(raw)
    db_env = _env_dict(compose["services"]["db"]["environment"])
    password = db_env["POSTGRES_PASSWORD"]
    assert password.startswith("${POSTGRES_PASSWORD"), password
    assert password not in ("postgres", "changeme")
    redis = compose["services"]["redis"]
    command = redis.get("command", "")
    command_text = " ".join(command) if isinstance(command, list) else str(command)
    assert "requirepass" in command_text
    assert "REDIS_PASSWORD" in command_text
    assert "REDIS_PASSWORD" in _env_dict(redis.get("environment", {}))


def test_requirements_pinned_and_include_pytest():
    lines = [
        line.strip()
        for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    assert lines
    for line in lines:
        assert re.match(r"^[A-Za-z0-9_.-]+(\[[^\]]+\])?==[^=\s]+$", line), line
    names = {re.match(r"^([A-Za-z0-9_.-]+)", line).group(1).lower().replace("_", "-") for line in lines}
    assert "pytest" in names


def test_alertmanager_has_no_placeholder_credentials():
    raw = (ROOT / "alertmanager.yml").read_text(encoding="utf-8")
    assert "changeme" not in raw.lower()
    config = yaml.safe_load(raw)
    names = [receiver["name"] for receiver in config["receivers"]]
    assert config["route"]["receiver"] in names
    for receiver in config["receivers"]:
        for webhook in receiver.get("webhook_configs", []):
            basic_auth = webhook.get("http_config", {}).get("basic_auth", {})
            assert "password" not in basic_auth
            assert "username" not in basic_auth
