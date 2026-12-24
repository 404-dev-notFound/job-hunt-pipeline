"""compose.claude-bridge.yml is an opt-in override: it may add the bridge address to the worker and nothing else.

The base compose.yaml (and its egress policy) is unchanged; the override is not one of the file names Docker picks up
by itself, so a plain `docker compose up` never loads it."""
import json
import os
import subprocess
from pathlib import Path

import check_compose
import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
OVERRIDE = ROOT / "compose.claude-bridge.yml"
ALLOWED_HOSTS = {"127.0.0.1", "localhost", "host.docker.internal", "host-gateway"}


def raw():
    return yaml.safe_load(OVERRIDE.read_text(encoding="utf-8"))


def test_override_touches_only_the_worker_and_only_two_keys():
    data = raw()
    assert set(data) == {"services"}
    assert set(data["services"]) == {"worker"}
    assert set(data["services"]["worker"]) == {"extra_hosts", "environment"}


def test_override_adds_only_the_host_gateway_line_and_the_bridge_url():
    worker = raw()["services"]["worker"]
    assert worker["extra_hosts"] == check_compose.WORKER_EXTRA_HOSTS
    assert set(worker["environment"]) == {"JHP_CLAUDE_BRIDGE_URL"}


def test_default_bridge_url_is_loopback_or_host_gateway_only():
    from urllib.parse import urlsplit
    value = raw()["services"]["worker"]["environment"]["JHP_CLAUDE_BRIDGE_URL"]
    default = value.split(":-", 1)[1].rstrip("}")
    parts = urlsplit(default)
    assert parts.scheme == "http" and parts.hostname in ALLOWED_HOSTS and parts.port == 47821 and parts.path in ("", "/")


def test_override_is_not_a_file_name_docker_loads_by_itself():
    assert OVERRIDE.name not in check_compose.OVERRIDE_NAMES
    assert check_compose.override_files(ROOT) == []


def test_override_holds_no_secret_and_no_published_port():
    text = OVERRIDE.read_text(encoding="utf-8")
    for needle in ("ports:", "volumes:", "networks:", "cap_add", "privileged", "network_mode", "token", "api_key", "docker.sock"):
        assert needle not in text.lower().replace("# ", "").split("services:", 1)[1], needle


def render(files):
    cmd = ["docker", "compose", *sum((["-f", name] for name in files), []), "config", "--format", "json"]
    env = {k: v for k, v in os.environ.items() if not k.startswith(("COMPOSE_", "JHP_", "DOCKER_HOST"))}
    done = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, env=env, check=True)
    return json.loads(done.stdout)


@pytest.mark.skipif(not check_compose.docker_available(), reason="docker compose is not available")
def test_merged_project_differs_from_the_base_only_by_the_worker_bridge_url():
    base = render(["compose.yaml"])
    merged = render(["compose.yaml", "compose.claude-bridge.yml"])
    assert merged["networks"] == base["networks"] and merged["volumes"] == base["volumes"]
    assert set(merged["services"]) == set(base["services"])
    for name, service in base["services"].items():
        if name != "worker":
            assert merged["services"][name] == service, f"{name} must be identical"
    worker_base, worker_merged = base["services"]["worker"], merged["services"]["worker"]
    assert {k for k in worker_merged if worker_merged[k] != worker_base.get(k)} == {"environment"}
    added = {k: v for k, v in worker_merged["environment"].items() if worker_base["environment"].get(k) != v}
    assert added == {"JHP_CLAUDE_BRIDGE_URL": "http://host.docker.internal:47821"}
    assert worker_merged["extra_hosts"] == worker_base["extra_hosts"]


@pytest.mark.skipif(not check_compose.docker_available(), reason="docker compose is not available")
def test_merged_project_still_passes_the_whole_egress_and_hardening_policy():
    merged = render(["compose.yaml", "compose.claude-bridge.yml"])
    assert check_compose.violations(merged, ROOT) == []
