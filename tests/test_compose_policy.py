"""Policy tests for compose.yaml and the Dockerfiles (plan WP0; LFD 2.2 and 6.7).

The privacy claims rest on these: loopback-only port, egress only from worker
and scanner, render with no network, hardened non-root containers, no docker
socket, base images pinned by digest.
"""
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
COMPOSE = ROOT / "compose.yaml"
DOCKERFILES = [ROOT / "Dockerfile", ROOT / "scanner" / "Dockerfile", ROOT / "render" / "Dockerfile"]
SERVICES = {"init", "api", "worker", "scanner", "render"}
LONG_RUNNING = SERVICES - {"init"}
DIGEST_FROM = re.compile(r"^FROM\s+\S+@sha256:[0-9a-f]{64}(\s+AS\s+\S+)?\s*$", re.IGNORECASE)
IMAGE_PREFIX = "ghcr.io/404-dev-notfound/job-hunt-pipeline-"
# Contract A1 env names: paths, URLs and switches only (secret values never go in env vars).
A1_ENV_NAMES = {
    "JHP_DATA_DIR", "JHP_SECRETS_DIR", "JHP_MASTER_KEY_FILE", "JHP_SCANNER_TOKEN_FILE", "JHP_SPOOL_DIR",
    "JHP_WORKSPACE_DIR", "JHP_PUBLIC_ORIGIN", "JHP_SCANNER_URL", "JHP_OLLAMA_URL", "JHP_EXTENSION_ID",
    "JHP_LOG_LEVEL", "JHP_ENV",
}


@pytest.fixture(scope="module")
def compose():
    return yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def services(compose):
    return compose["services"]


def _networks(service):
    networks = service.get("networks") or []
    return set(networks) if isinstance(networks, (list, dict)) else set()


def _volume_specs(service):
    specs = []
    for volume in service.get("volumes") or []:
        if isinstance(volume, str):
            parts = volume.split(":")
            specs.append({"source": parts[0], "target": parts[1], "read_only": parts[2:] == ["ro"], "raw": volume})
        else:
            specs.append({**volume, "read_only": bool(volume.get("read_only")), "raw": str(volume)})
    return specs


def test_compose_defines_exactly_the_planned_services(services):
    assert set(services) == SERVICES


def test_only_loopback_port_published(services):
    for name, service in services.items():
        ports = service.get("ports") or []
        if name != "api":
            assert not ports, f"{name} must not publish ports"
            assert not service.get("expose"), f"{name} must not expose ports"
    assert services["api"]["ports"] == ["127.0.0.1:8765:8765"]


def test_render_has_no_network(services):
    render = services["render"]
    assert render.get("network_mode") == "none"
    assert "networks" not in render
    assert [v["source"] for v in _volume_specs(render)] == ["jhp_spool"]


def test_init_has_no_network_and_only_secret_volumes(services):
    init = services["init"]
    assert init.get("network_mode") == "none"
    assert {v["source"] for v in _volume_specs(init)} == {"jhp_secrets"}
    assert init.get("restart") == "no"


def test_only_worker_and_scanner_on_egress(compose, services):
    on_egress = {name for name, s in services.items() if "egress" in _networks(s)}
    assert on_egress == {"worker", "scanner"}
    assert _networks(services["api"]) == {"front"}
    assert compose["networks"]["core"].get("internal") is True
    assert compose["networks"]["front"].get("internal") is not True


def test_scanner_and_api_share_no_network(services):
    assert not (_networks(services["api"]) & _networks(services["scanner"]))
    assert not (_networks(services["api"]) & _networks(services["worker"]))


def test_core_is_worker_and_scanner_only(services):
    assert {name for name, s in services.items() if "core" in _networks(s)} == {"worker", "scanner"}


def test_every_service_hardened(services):
    for name, service in services.items():
        assert service.get("user") == "10001:10001", name
        assert service.get("read_only") is True, name
        assert service.get("cap_drop") == ["ALL"], name
        assert "no-new-privileges:true" in (service.get("security_opt") or []), name
        assert any(str(t).startswith("/tmp") for t in service.get("tmpfs") or []), name
        for key in ("pids_limit", "mem_limit", "cpus"):
            assert service.get(key), f"{name} has no {key}"
        for forbidden in ("privileged", "cap_add", "devices", "pid", "ipc", "userns_mode"):
            assert forbidden not in service, f"{name} sets {forbidden}"
        assert service.get("network_mode") in (None, "none"), f"{name} network_mode"


def test_restart_policy(services):
    for name in LONG_RUNNING:
        assert services[name].get("restart") == "unless-stopped", name


def test_no_docker_socket_mounts(services):
    for name, service in services.items():
        for volume in _volume_specs(service):
            raw = volume["raw"]
            assert "docker.sock" not in raw and "/var/run" not in raw, f"{name} mounts {raw}"
            assert not str(volume["source"]).startswith("/"), f"{name} bind-mounts an absolute host path"


def test_secrets_mounts_are_least_privilege(services):
    worker = [v for v in _volume_specs(services["worker"]) if v["source"] == "jhp_secrets"]
    assert worker and all(v["read_only"] for v in worker), "worker must mount jhp_secrets read-only"
    api = [v for v in _volume_specs(services["api"]) if v["source"] == "jhp_secrets"]
    assert len(api) == 1 and api[0]["read_only"], "api must mount exactly one read-only secret"
    assert api[0]["volume"]["subpath"] == "master.key"
    assert api[0]["target"] == "/run/jhp-secrets/master.key"
    scanner = _volume_specs(services["scanner"])
    assert len(scanner) == 1
    assert scanner[0]["source"] == "jhp_secrets" and scanner[0]["read_only"]
    assert scanner[0]["volume"]["subpath"] == "scanner.token"
    assert scanner[0]["target"] == "/run/jhp-secrets/scanner.token"


def test_workspace_read_only_for_api_and_writable_for_worker(services):
    api = {v["target"]: v for v in _volume_specs(services["api"])}
    worker = {v["target"]: v for v in _volume_specs(services["worker"])}
    assert api["/workspace"]["source"] == "./workspace" and api["/workspace"]["read_only"]
    assert worker["/workspace"]["source"] == "./workspace" and not worker["/workspace"]["read_only"]


def test_named_volumes(compose):
    assert set(compose["volumes"]) == {"jhp_data", "jhp_secrets", "jhp_spool"}


def test_no_secret_values_in_environment(services):
    for name, service in services.items():
        env = service.get("environment") or {}
        items = env.items() if isinstance(env, dict) else (e.split("=", 1) for e in env)
        for key, value in items:
            assert key in A1_ENV_NAMES, f"{name} sets {key}, which is not in the A1 registry (contracts/env.md)"
            assert not re.search(r"sk-|AIza|ya29\.|Bearer", str(value)), f"{name} env {key} holds a credential"


def test_images_use_ghcr_names_with_build_fallback(services):
    for name, service in services.items():
        assert service["image"].startswith(IMAGE_PREFIX), name
        assert service["image"].endswith(":${JHP_VERSION:-latest}"), name
        assert "build" in service, name


def test_dependencies_wait_for_init(services):
    for name in ("api", "worker", "scanner"):
        assert services[name]["depends_on"]["init"]["condition"] == "service_completed_successfully", name


def test_long_running_services_have_healthchecks(services):
    for name in LONG_RUNNING:
        assert services[name].get("healthcheck", {}).get("test"), name


@pytest.mark.parametrize("dockerfile", DOCKERFILES, ids=lambda p: str(p.relative_to(ROOT)))
def test_images_pinned_by_digest(dockerfile):
    froms = [line for line in dockerfile.read_text(encoding="utf-8").splitlines() if line.upper().startswith("FROM ")]
    assert froms, f"{dockerfile} has no FROM"
    for line in froms:
        assert DIGEST_FROM.match(line), f"base image not pinned by digest: {line}"


@pytest.mark.parametrize("dockerfile", DOCKERFILES, ids=lambda p: str(p.relative_to(ROOT)))
def test_dockerfiles_run_as_non_root(dockerfile):
    users = [line.split()[1] for line in dockerfile.read_text(encoding="utf-8").splitlines() if line.startswith("USER ")]
    assert users and users[-1] == "10001:10001", f"{dockerfile} must end as USER 10001:10001"


def test_app_image_installs_only_hash_locked_requirements():
    text = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "--require-hashes" in text and "requirements-lock.txt" in text
