"""Policy tests for compose.yaml and the Dockerfiles (plan WP0; LFD 2.2 and 6.7).

The privacy claims rest on these: loopback-only port, egress only from worker
and scanner, render with no network, hardened non-root containers, no docker
socket, base images pinned by digest. Assertions run on the project as Docker
renders it (`docker compose -f compose.yaml config --format json`, see
scripts/check_compose.py); the raw-YAML fallback is used only without docker.
Mutations that must be rejected live in tests/test_compose_mutations.py.
"""
import base64
import hashlib
import re
import subprocess
from pathlib import Path

import pytest

import check_compose

ROOT = Path(__file__).resolve().parent.parent
DOCKERFILES = [ROOT / "Dockerfile", ROOT / "scanner" / "Dockerfile", ROOT / "render" / "Dockerfile", ROOT / "edge" / "Dockerfile"]
LONG_RUNNING = set(check_compose.SERVICES) - {"init"}
DIGEST_FROM = re.compile(r"^FROM\s+(\S+@sha256:[0-9a-f]{64}(\s+AS\s+\S+)?|scratch)\s*$", re.IGNORECASE)
IMAGE_PREFIX = "ghcr.io/404-dev-notfound/job-hunt-pipeline-"
# Contract A1 env names: paths, URLs and switches only (secret values never go in env vars).
A1_ENV_NAMES = {
    "JHP_DATA_DIR", "JHP_SECRETS_DIR", "JHP_MASTER_KEY_FILE", "JHP_SCANNER_TOKEN_FILE", "JHP_SPOOL_DIR",
    "JHP_WORKSPACE_DIR", "JHP_PUBLIC_ORIGIN", "JHP_SCANNER_URL", "JHP_OLLAMA_URL", "JHP_EXTENSION_ID",
    "JHP_LOG_LEVEL", "JHP_ENV",
}


@pytest.fixture(scope="module")
def project():
    return check_compose.load_project(ROOT)


@pytest.fixture(scope="module")
def services(project):
    return project["services"]


def test_rendered_project_has_no_policy_violations(project):
    assert check_compose.violations(project, ROOT) == []


def test_yaml_fallback_agrees_with_docker_rendering():
    yaml_view = check_compose.load_project(ROOT, use_docker=False)
    assert check_compose.violations(yaml_view, ROOT) == []
    if check_compose.docker_available():
        rendered = check_compose.render_docker(ROOT)
        assert set(rendered["services"]) == set(yaml_view["services"])


def test_compose_defines_exactly_the_planned_services(services):
    assert set(services) == set(check_compose.SERVICES)


def test_only_loopback_port_published(services):
    for name, service in services.items():
        if name != "edge":
            assert not service.get("ports"), f"{name} must not publish ports"
            assert not service.get("expose"), f"{name} must not expose ports"
    ports = services["edge"]["ports"]
    assert len(ports) == 1 and ports[0]["host_ip"] == "127.0.0.1" and str(ports[0]["published"]) == "8765"


def test_render_has_no_network(services):
    render = services["render"]
    assert render.get("network_mode") == "none"
    assert not render.get("networks")
    assert [v["source"] for v in render["volumes"]] == ["jhp_spool"]


def test_init_has_no_network_and_only_secret_volumes(services):
    init = services["init"]
    assert init.get("network_mode") == "none"
    assert {v["source"] for v in init["volumes"]} == {"jhp_secrets"}
    assert init.get("restart") == "no"


def test_only_worker_and_scanner_on_egress(project, services):
    on_egress = {name for name, s in services.items() if "egress" in (s.get("networks") or {})}
    assert on_egress == {"worker", "scanner"}
    assert project["networks"]["core"].get("internal") is True


def test_api_is_reachable_only_through_edge_on_an_internal_network(project, services):
    assert set(services["api"]["networks"]) == {"apinet"}
    assert project["networks"]["apinet"].get("internal") is True
    sharing = {name for name, s in services.items() if "apinet" in (s.get("networks") or {})}
    assert sharing == {"api", "edge"}
    assert not services["edge"].get("volumes"), "edge holds no data or secrets"


def test_scanner_and_api_share_no_network(services):
    api = set(services["api"].get("networks") or {})
    assert not api & set(services["scanner"].get("networks") or {})
    assert not api & set(services["worker"].get("networks") or {})


def test_every_service_hardened(project):
    for name, service in project["services"].items():
        assert check_compose._hardening(name, service) == [], name


def test_restart_policy(services):
    for name in LONG_RUNNING:
        assert services[name].get("restart") == "unless-stopped", name


def test_no_docker_socket_mounts(services):
    for name, service in services.items():
        for volume in service.get("volumes") or []:
            text = str(volume)
            assert "docker.sock" not in text and "/var/run" not in text, f"{name} mounts {text}"


def test_secrets_mounts_are_least_privilege(services):
    api = [v for v in services["api"]["volumes"] if v["source"] == "jhp_secrets"]
    assert len(api) == 1 and api[0].get("read_only") and api[0]["volume"]["subpath"] == "master.key"
    scanner = services["scanner"]["volumes"]
    assert len(scanner) == 1 and scanner[0].get("read_only") and scanner[0]["volume"]["subpath"] == "scanner.token"
    worker = [v for v in services["worker"]["volumes"] if v["source"] == "jhp_secrets"]
    assert worker and all(v.get("read_only") for v in worker)


def test_no_secret_values_in_environment(services):
    for name, service in services.items():
        env = service.get("environment") or {}
        for key, value in env.items():
            assert key in A1_ENV_NAMES, f"{name} sets {key}, which is not in the A1 registry (contracts/env.md)"
            assert not re.search(r"sk-|AIza|ya29\.|Bearer", str(value)), f"{name} env {key} holds a credential"
        assert env.get("JHP_ENV") == "prod", f"{name}: JHP_ENV is fixed to prod in compose"


def _extension_id_from_public_key() -> str:
    """Chromium's id for the committed public key (same derivation as extension/tools/extension-id.mjs)."""
    pem = (ROOT / "extension" / "public-key.pem").read_text(encoding="utf-8")
    der = base64.b64decode(re.sub(r"-----(BEGIN|END) PUBLIC KEY-----|\s+", "", pem))
    return "".join(chr(ord("a") + int(c, 16)) for c in hashlib.sha256(der).hexdigest()[:32])


def test_compose_defaults_jhp_extension_id_to_the_committed_extension_key():
    text = (ROOT / "compose.yaml").read_text(encoding="utf-8")
    defaults = re.findall(r"^\s*JHP_EXTENSION_ID:\s*\$\{JHP_EXTENSION_ID-([^}]*)\}\s*$", text, flags=re.MULTILINE)
    assert defaults == [_extension_id_from_public_key()], "the api service must default JHP_EXTENSION_ID to the shipped extension id"
    assert re.fullmatch(r"[a-p]{32}", defaults[0])
    assert "${JHP_EXTENSION_ID:-" not in text, "`:-` would also replace an EMPTY value and defeat the off switch"


def _rendered_extension_id(**env) -> str | None:
    command = ["docker", "compose", "-f", check_compose.COMPOSE_FILE, "config", "--format", "json"]
    result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=False,
                            env={**check_compose._clean_env(), **env})
    assert result.returncode == 0, result.stderr[:300]
    import json
    return json.loads(result.stdout)["services"]["api"]["environment"].get("JHP_EXTENSION_ID")


@pytest.mark.skipif(not check_compose.docker_available(), reason="docker compose is not available")
def test_rendered_extension_id_is_the_shipped_id_when_unset_empty_when_empty_and_the_value_when_set():
    shipped = _extension_id_from_public_key()
    assert _rendered_extension_id() == shipped
    assert _rendered_extension_id(JHP_EXTENSION_ID="") in ("", None)  # the documented off switch stays off
    custom = "abcdefghijklmnopabcdefghijklmnop"
    assert _rendered_extension_id(JHP_EXTENSION_ID=custom) == custom


def test_only_the_api_service_receives_the_extension_id(services):
    holders = [name for name, service in services.items() if "JHP_EXTENSION_ID" in (service.get("environment") or {})]
    assert holders == ["api"]


def test_images_use_ghcr_names_with_build_fallback(services):
    for name, service in services.items():
        assert service["image"].startswith(IMAGE_PREFIX), name
        assert service["image"].endswith((":latest", ":${JHP_VERSION:-latest}")), name
        assert "build" in service, name


def test_dependencies_wait_for_init(services):
    for name in ("api", "worker", "scanner"):
        assert services[name]["depends_on"]["init"]["condition"] == "service_completed_successfully", name
    assert services["edge"]["depends_on"]["api"]["condition"] == "service_healthy"


def test_long_running_services_have_healthchecks(services):
    for name in LONG_RUNNING:
        assert services[name].get("healthcheck", {}).get("test"), name


def test_worker_healthcheck_is_the_light_probe(services):
    """`jhp.worker.main` imports the whole app: 2 to 3 s idle, over the timeout on a busy machine. `-S`: no site hooks
    (the e2e stack has a sitecustomize that imports the app in every python process)."""
    healthcheck = services["worker"]["healthcheck"]
    assert healthcheck["test"] == ["CMD", "python", "-S", "-m", "jhp.worker.heartbeat"]
    assert healthcheck["timeout"] == "5s"


def test_no_override_files_in_the_repository():
    assert check_compose.override_files(ROOT) == []
    tracked = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=False).stdout
    for name in check_compose.OVERRIDE_NAMES:
        assert name not in tracked.splitlines(), f"{name} is tracked"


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


def test_app_build_context_is_an_allow_list():
    lines = [ln.strip() for ln in (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()]
    rules = [ln for ln in lines if ln and not ln.startswith("#")]
    assert rules[0] == "*"
    assert {r for r in rules if r.startswith("!")} == {
        "!backend/jhp/", "!backend/contracts/", "!backend/requirements-lock.txt", "!frontend/", "!seeds/",
        "!LICENSE", "!NOTICE", "!third_party/",
    }
    for pattern in ("**/.env*", "**/*.sqlite", "**/*.db", "**/*.xlsx", "**/*.pdf"):
        assert pattern in rules
    copies = [ln for ln in (ROOT / "Dockerfile").read_text(encoding="utf-8").splitlines() if ln.startswith("COPY ")]
    assert not any(" backend/ " in ln for ln in copies), "copy only jhp/ and contracts/, never the whole backend/"


def test_app_image_installs_only_hash_locked_requirements():
    text = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "--require-hashes" in text and "requirements-lock.txt" in text


def test_short_volume_parser_handles_windows_drives_and_parents(tmp_path):
    assert check_compose._short_volume("C:/:/host", tmp_path)["source"] == "C:/"
    assert check_compose._short_volume("C:/:/host", tmp_path)["target"] == "/host"
    parent = check_compose._short_volume("..:/host", tmp_path)
    assert parent["type"] == "bind" and Path(parent["source"]) == tmp_path.parent.resolve()
    assert check_compose._short_volume("jhp_data:/var/lib/jhp:ro", tmp_path)["read_only"] is True
