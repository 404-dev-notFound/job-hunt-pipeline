"""Runtime hardening check of a RUNNING compose project (CI smoke step; review S4).

Reads `docker inspect` of every container of the project and asserts what the
compose policy promises actually reached the engine: read-only root, CAP_DROP ALL,
uid 10001, no-new-privileges, not privileged, port published only by edge and only
on 127.0.0.1, no network for render/init, scanner mounts only its token, api mounts
only master.key of the secrets. Then probes from inside the api container that the
internet and the host gateway are unreachable.

Usage: python scripts/check_runtime.py PROJECT_NAME     exit 0 clean, 1 on any violation
"""
from __future__ import annotations

import json
import subprocess
import sys
from typing import Any

SERVICE_LABEL = "com.docker.compose.service"
USER = "10001:10001"
NO_NETWORK = {"render", "init"}
PUBLISHER = "edge"
ONLY_MOUNTS = {
    "scanner": {"/run/jhp-secrets/scanner.token"},
    "edge": set(),
    "render": {"/var/spool/jhp"},
}
API_SECRET_MOUNTS = {"/run/jhp-secrets/master.key"}
EGRESS_PROBE = """
import socket, sys
failures = []
for host, port in (("1.1.1.1", 443), ("8.8.8.8", 53), ("host.docker.internal", 8765), ("192.168.65.254", 8765)):
    try:
        socket.create_connection((host, port), timeout=3).close()
        failures.append(f"{host}:{port}")
    except OSError:
        pass
print(" ".join(failures))
sys.exit(1 if failures else 0)
"""


def container_violations(info: dict[str, Any]) -> list[str]:
    """Violations for one `docker inspect` record."""
    service = info.get("Config", {}).get("Labels", {}).get(SERVICE_LABEL, info.get("Name", "?"))
    host = info.get("HostConfig", {})
    problems = []
    if host.get("ReadonlyRootfs") is not True:
        problems.append("root filesystem is writable")
    if host.get("CapDrop") != ["ALL"]:
        problems.append(f"CapDrop is {host.get('CapDrop')}")
    if host.get("CapAdd"):
        problems.append(f"CapAdd is {host.get('CapAdd')}")
    if host.get("Privileged"):
        problems.append("privileged")
    if host.get("SecurityOpt") != ["no-new-privileges:true"]:
        problems.append(f"SecurityOpt is {host.get('SecurityOpt')}")
    if info.get("Config", {}).get("User") != USER:
        problems.append(f"user is {info.get('Config', {}).get('User')!r}")
    bindings = host.get("PortBindings") or {}
    if service != PUBLISHER and bindings:
        problems.append(f"publishes ports {sorted(bindings)}")
    for port, binds in bindings.items():
        for bind in binds or []:
            if bind.get("HostIp") != "127.0.0.1":
                problems.append(f"port {port} bound to {bind.get('HostIp')!r}")
    if service in NO_NETWORK and host.get("NetworkMode") != "none":
        problems.append(f"NetworkMode is {host.get('NetworkMode')}")
    mounts = {m.get("Destination") for m in info.get("Mounts") or []}
    if service in ONLY_MOUNTS and mounts != ONLY_MOUNTS[service]:
        problems.append(f"mounts {sorted(mounts)}")
    if service == "api" and {m for m in mounts if m.startswith("/run/jhp-secrets")} != API_SECRET_MOUNTS:
        problems.append(f"secret mounts {sorted(m for m in mounts if m.startswith('/run/jhp-secrets'))}")
    if any("docker.sock" in str(m) for m in mounts):
        problems.append("docker socket mounted")
    return [f"{service}: {p}" for p in problems]


def _docker(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["docker", *args], capture_output=True, text=True, check=False)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        sys.stderr.write("usage: check_runtime.py PROJECT_NAME\n")
        return 2
    project = args[0]
    ids = _docker("compose", "-p", project, "ps", "--all", "--quiet").stdout.split()
    if not ids:
        sys.stderr.write(f"runtime: no containers for project {project}\n")
        return 1
    problems: list[str] = []
    services = set()
    for info in json.loads(_docker("inspect", *ids).stdout):
        services.add(info["Config"]["Labels"].get(SERVICE_LABEL))
        problems += container_violations(info)
    if not {"init", "edge", "api", "worker", "scanner", "render"} <= services:
        problems.append(f"missing services: {sorted({'init', 'edge', 'api', 'worker', 'scanner', 'render'} - services)}")
    probe = _docker("compose", "-p", project, "exec", "-T", "api", "python", "-c", EGRESS_PROBE)
    if probe.returncode != 0:
        problems.append(f"api: reached {probe.stdout.strip() or probe.stderr.strip()[:200]}")
    for line in problems:
        sys.stderr.write(f"runtime: {line}\n")
    if not problems:
        sys.stdout.write(f"runtime: {len(ids)} containers hardened; api has no route out\n")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
