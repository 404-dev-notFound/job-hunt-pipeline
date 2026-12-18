"""Every dangerous compose edit from the PR #14 review must be rejected by scripts/check_compose.py.

Each mutation edits a copy of compose.yaml in a temporary directory. It must produce
policy violations in the raw-YAML view AND, when docker is available, in Docker's own
rendering (a render error counts as rejected: Docker would refuse to run it as well).
"""
from pathlib import Path

import pytest

import check_compose

ROOT = Path(__file__).resolve().parent.parent
SOURCE = (ROOT / "compose.yaml").read_text(encoding="utf-8")
DOCKER = check_compose.docker_available()

WORKER_CMD = '    command: ["python", "-m", "jhp.worker.main"]\n'
API_CMD = '    command: ["uvicorn", "jhp.api.app:app", "--host", "0.0.0.0", "--port", "8765", "--no-server-header"]\n'
WORKER_WORKSPACE = "      - ./workspace:/workspace\n"
SCANNER_NETS = "      dockerfile: Dockerfile\n    networks: [core, egress]\n    mem_limit: 384m\n"

MUTATIONS = {
    "B1-seccomp-unconfined": (WORKER_CMD, WORKER_CMD + '    security_opt: ["no-new-privileges:true", "seccomp:unconfined"]\n'),
    "B1-apparmor-unconfined": (WORKER_CMD, WORKER_CMD + '    security_opt: ["no-new-privileges:true", "apparmor:unconfined"]\n'),
    "B2-drive-root-bind": (WORKER_WORKSPACE, WORKER_WORKSPACE + "      - C:/:/host\n"),
    "B2-parent-bind": (WORKER_WORKSPACE, WORKER_WORKSPACE + "      - ..:/host\n"),
    "B3-volume-driver-opts-bind-root": (
        "volumes:\n  jhp_data:\n",
        "volumes:\n  jhp_data:\n    driver_opts: {type: none, o: bind, device: /}\n",
    ),
    "B5-scanner-on-front": (SCANNER_NETS, SCANNER_NETS.replace("[core, egress]", "[core, egress, front]")),
    "B6-uts-host": (WORKER_CMD, WORKER_CMD + "    uts: host\n"),
    "B6-sysctls": (WORKER_CMD, WORKER_CMD + "    sysctls: {net.ipv4.ip_forward: 1}\n"),
    "B7-volumes-from": (SCANNER_NETS, SCANNER_NETS + "    volumes_from: [worker]\n"),
    "B8-tmpfs-big-exec": (API_CMD, API_CMD + '    tmpfs: ["/tmp:size=100g,exec"]\n'),
    "B10-cgroup-host": (API_CMD, API_CMD + "    cgroup: host\n"),
    "B11-mem-1000g": ("    mem_limit: 256m\n", "    mem_limit: 1000g\n"),
    "B11-pids-unlimited": (API_CMD, API_CMD + "    pids_limit: -1\n"),
    "privileged": (API_CMD, API_CMD + "    privileged: true\n"),
    "cap-add": (API_CMD, API_CMD + "    cap_add: [NET_ADMIN]\n"),
    "port-all-interfaces": ('      - "127.0.0.1:8765:8765"\n', '      - "0.0.0.0:8765:8765"\n'),
    "extra-port": ('      - "127.0.0.1:8765:8765"\n', '      - "127.0.0.1:8765:8765"\n      - "127.0.0.1:2375:2375"\n'),
    "docker-socket": (WORKER_WORKSPACE, WORKER_WORKSPACE + "      - /var/run/docker.sock:/var/run/docker.sock\n"),
    "core-not-internal": ("  core:\n    internal: true\n", "  core:\n    internal: false\n"),
    "network-driver-host": ("  egress: {}\n", "  egress:\n    driver: host\n"),
    "extra-hosts-on-api": (API_CMD, API_CMD + '    extra_hosts: ["host.docker.internal:host-gateway"]\n'),
    "root-user": (API_CMD, API_CMD + '    user: "0:0"\n'),
    "writable-root": (API_CMD, API_CMD + "    read_only: false\n"),
    "workspace-writable-for-api": ("      - ./workspace:/workspace:ro\n", "      - ./workspace:/workspace\n"),
    "logging-driver": (API_CMD, API_CMD + "    logging: {driver: syslog}\n"),
    "api-on-front": ("    networks: [apinet]\n", "    networks: [apinet, front]\n"),
    "swap-allowed": ("    memswap_limit: 256m\n", "    memswap_limit: 2g\n"),
    "logging-unrotated": ("  logging:\n    driver: local\n", "  logging:\n    driver: json-file\n"),
    "api-publishes-port": ("    networks: [apinet]\n", '    networks: [apinet]\n    ports: ["127.0.0.1:8766:8765"]\n'),
    "apinet-not-internal": ("  apinet:\n    internal: true\n", "  apinet:\n    internal: false\n"),
    "edge-gets-a-volume": ("    networks: [front, apinet]\n", "    networks: [front, apinet]\n    volumes: [jhp_data:/data]\n"),
}


def _project_dir(tmp_path: Path, text: str) -> Path:
    (tmp_path / "compose.yaml").write_text(text, encoding="utf-8")
    return tmp_path


def _rejected_by_docker(project_dir: Path, explicit_file: bool = True) -> bool:
    try:
        rendered = check_compose.render_docker(project_dir, explicit_file=explicit_file)
    except check_compose.RenderError:
        return True
    return bool(check_compose.violations(rendered, project_dir))


def test_unmutated_copy_is_clean(tmp_path):
    project_dir = _project_dir(tmp_path, SOURCE)
    assert check_compose.violations(check_compose.load_project(project_dir, use_docker=False), project_dir) == []
    if DOCKER:
        assert check_compose.violations(check_compose.render_docker(project_dir), project_dir) == []


@pytest.mark.parametrize("name", sorted(MUTATIONS))
def test_mutation_is_rejected(tmp_path, name):
    old, new = MUTATIONS[name]
    assert SOURCE.count(old) == 1, f"mutation anchor for {name} is not unique"
    project_dir = _project_dir(tmp_path, SOURCE.replace(old, new))
    yaml_view = check_compose.load_project(project_dir, use_docker=False)
    assert check_compose.violations(yaml_view, project_dir), f"{name} passed the YAML policy"
    if DOCKER:
        assert _rejected_by_docker(project_dir), f"{name} passed the rendered policy"


OVERRIDE = 'services:\n  api:\n    ports: !override\n      - "0.0.0.0:8765:8765"\n'


def test_O1_stray_override_is_detected(tmp_path):
    project_dir = _project_dir(tmp_path, SOURCE)
    (project_dir / "compose.override.yaml").write_text(OVERRIDE, encoding="utf-8")
    assert check_compose.override_files(project_dir) == ["compose.override.yaml"]
    assert check_compose.main([str(project_dir)]) == 1
    if DOCKER:
        # What a plain `docker compose up` would run: Docker's discovery picks the override up.
        assert _rejected_by_docker(project_dir, explicit_file=False)
