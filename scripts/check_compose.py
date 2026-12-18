"""Compose hardening policy (LFD 2.2 / 6.7), checked on the RENDERED project.

The project is rendered with `docker compose -f compose.yaml config --format json`
so anchors, merges and interpolation are resolved exactly as Docker will run them.
Without docker, compose.yaml is parsed and normalised to the same shape.
Everything not explicitly allowed fails: unknown service keys, extra volumes,
networks, ports, security options, drivers, oversized limits.

Usage: python scripts/check_compose.py [PROJECT_DIR]     exit 0 clean, 1 on any violation
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import yaml

COMPOSE_FILE = "compose.yaml"
OVERRIDE_NAMES = (
    "compose.override.yaml", "compose.override.yml", "docker-compose.override.yaml",
    "docker-compose.override.yml", "docker-compose.yaml", "docker-compose.yml",
)
MiB = 1024 * 1024
MAX_MEM_BYTES = 1024 * MiB
MAX_PIDS = 256
MAX_CPUS = 2.0
MAX_TMPFS_BYTES = 128 * MiB
TMPFS_REQUIRED = {"noexec", "nosuid", "nodev"}
SERVICE_USER = "10001:10001"
SECURITY_OPT = ["no-new-privileges:true"]
WORKER_EXTRA_HOSTS = ["host.docker.internal:host-gateway"]

ALLOWED_SERVICE_KEYS = frozenset({
    "image", "build", "command", "entrypoint", "user", "read_only", "cap_drop", "security_opt", "tmpfs",
    "pids_limit", "mem_limit", "memswap_limit", "cpus", "environment", "networks", "network_mode", "ports",
    "volumes", "depends_on", "healthcheck", "restart", "init", "logging", "extra_hosts", "stop_grace_period",
})
ALLOWED_LOGGING_DRIVERS = {"local"}

# Per service: networks, network_mode, restart, ports, volumes (type, source, target, read_only, subpath),
# extra_hosts. Bind sources are relative to the project directory.
SERVICES: dict[str, dict[str, Any]] = {
    "init": {
        "networks": set(), "network_mode": "none", "restart": "no", "ports": [], "extra_hosts": [],
        "volumes": {("volume", "jhp_secrets", "/run/jhp-secrets", False, None)},
    },
    "edge": {
        "networks": {"front", "apinet"}, "network_mode": None, "restart": "unless-stopped", "extra_hosts": [],
        "ports": [("127.0.0.1", "8765", 8765)], "volumes": set(),
    },
    "api": {
        "networks": {"apinet"}, "network_mode": None, "restart": "unless-stopped", "extra_hosts": [],
        "ports": [],
        "volumes": {
            ("volume", "jhp_data", "/var/lib/jhp", False, None),
            ("volume", "jhp_secrets", "/run/jhp-secrets/master.key", True, "master.key"),
            ("bind", "workspace", "/workspace", True, None),
        },
    },
    "worker": {
        "networks": {"core", "egress"}, "network_mode": None, "restart": "unless-stopped", "ports": [],
        "extra_hosts": WORKER_EXTRA_HOSTS,
        "volumes": {
            ("volume", "jhp_data", "/var/lib/jhp", False, None),
            ("volume", "jhp_secrets", "/run/jhp-secrets", True, None),
            ("volume", "jhp_spool", "/var/spool/jhp", False, None),
            ("bind", "workspace", "/workspace", False, None),
        },
    },
    "scanner": {
        "networks": {"core", "egress"}, "network_mode": None, "restart": "unless-stopped", "ports": [],
        "extra_hosts": [],
        "volumes": {("volume", "jhp_secrets", "/run/jhp-secrets/scanner.token", True, "scanner.token")},
    },
    "render": {
        "networks": set(), "network_mode": "none", "restart": "unless-stopped", "ports": [], "extra_hosts": [],
        "volumes": {("volume", "jhp_spool", "/var/spool/jhp", False, None)},
    },
}
NETWORKS: dict[str, bool] = {"front": False, "apinet": True, "core": True, "egress": False}  # name -> internal
VOLUMES = {"jhp_data", "jhp_secrets", "jhp_spool"}


class RenderError(RuntimeError):
    """docker compose refused the project (counts as rejected: Docker would not run it either)."""


# --------------------------------------------------------------------------- rendering

def docker_available() -> bool:
    if shutil.which("docker") is None:
        return False
    probe = subprocess.run(["docker", "compose", "version"], capture_output=True, text=True, check=False)
    return probe.returncode == 0


def _clean_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if not k.startswith(("COMPOSE_", "JHP_", "DOCKER_HOST"))}


def render_docker(project_dir: Path, explicit_file: bool = True) -> dict[str, Any]:
    """Render with docker. explicit_file=False uses Docker's own file discovery (picks up overrides)."""
    cmd = ["docker", "compose"] + (["-f", COMPOSE_FILE] if explicit_file else []) + ["config", "--format", "json"]
    result = subprocess.run(cmd, cwd=project_dir, capture_output=True, text=True, env=_clean_env(), check=False)
    if result.returncode != 0:
        raise RenderError(result.stderr.strip()[:500])
    return json.loads(result.stdout)


_SIZE = re.compile(r"^(\d+(?:\.\d+)?)([bkmg]?)b?$", re.IGNORECASE)
_UNITS = {"": 1, "b": 1, "k": 1024, "m": MiB, "g": 1024 * MiB}


def parse_bytes(value: Any) -> int:
    if isinstance(value, (int, float)):
        return int(value)
    match = _SIZE.match(str(value).strip())
    if not match:
        raise ValueError(f"unparseable size {value!r}")
    return int(float(match.group(1)) * _UNITS[match.group(2).lower()])


_SHORT_VOLUME = re.compile(r"^(?P<src>(?:[A-Za-z]:)?[^:]*):(?P<tgt>(?:[A-Za-z]:)?[^:]+)(?::(?P<mode>[^:]+))?$")


def _short_volume(spec: str, project_dir: Path) -> dict[str, Any]:
    match = _SHORT_VOLUME.match(spec)
    if not match:
        return {"type": "unparseable", "source": spec, "target": spec}
    src, tgt, mode = match.group("src"), match.group("tgt"), match.group("mode") or ""
    is_bind = src.startswith((".", "/", "~", "\\")) or bool(re.match(r"^[A-Za-z]:", src))
    source = str((project_dir / src).resolve()) if is_bind and src.startswith(".") else src
    return {"type": "bind" if is_bind else "volume", "source": source, "target": tgt,
            "read_only": "ro" in mode.split(",")}


def _short_port(spec: str) -> dict[str, Any]:
    parts = str(spec).split(":")
    host_ip = parts[0] if len(parts) == 3 else ""
    published = parts[-2] if len(parts) >= 2 else ""
    return {"host_ip": host_ip, "published": published, "target": int(parts[-1].split("/")[0])}


def normalise_yaml(raw: dict[str, Any], project_dir: Path) -> dict[str, Any]:
    """Bring a parsed compose.yaml into the shape of `docker compose config --format json`."""
    project = {k: v for k, v in raw.items() if not str(k).startswith("x-")}
    services = {}
    for name, service in (raw.get("services") or {}).items():
        svc = dict(service)
        nets = svc.get("networks")
        if isinstance(nets, list):
            svc["networks"] = {n: None for n in nets}
        svc["ports"] = [p if isinstance(p, dict) else _short_port(p) for p in svc.get("ports") or []] or None
        if svc["ports"] is None:
            svc.pop("ports")
        vols = []
        for vol in svc.get("volumes") or []:
            vols.append(_short_volume(vol, project_dir) if isinstance(vol, str) else dict(vol))
        if vols:
            svc["volumes"] = vols
        if "mem_limit" in svc:
            svc["mem_limit"] = parse_bytes(svc["mem_limit"])
        services[name] = svc
    project["services"] = services
    project["volumes"] = {k: (v or {}) for k, v in (raw.get("volumes") or {}).items()}
    project["networks"] = {k: (v or {}) for k, v in (raw.get("networks") or {}).items()}
    return project


def load_project(project_dir: Path, use_docker: bool | None = None) -> dict[str, Any]:
    if use_docker is None:
        use_docker = docker_available()
    if use_docker:
        return render_docker(project_dir)
    raw = yaml.safe_load((project_dir / COMPOSE_FILE).read_text(encoding="utf-8"))
    return normalise_yaml(raw, project_dir)


# --------------------------------------------------------------------------- policy

def _relative_bind(source: str, project_dir: Path) -> str:
    try:
        rel = os.path.relpath(source, project_dir)
    except ValueError:  # different drive on Windows
        return source
    return Path(rel).as_posix()


def _volume_key(vol: dict[str, Any], project_dir: Path) -> tuple:
    source = vol.get("source")
    if vol.get("type") == "bind":
        source = _relative_bind(str(source), project_dir)
    subpath = (vol.get("volume") or {}).get("subpath")
    return (vol.get("type"), source, vol.get("target"), bool(vol.get("read_only")), subpath)


def _volume_extras(vol: dict[str, Any]) -> list[str]:
    """Options beyond the plain mount (propagation, nocopy, tmpfs size...) are not allowed."""
    problems = []
    for key in ("bind", "volume", "tmpfs"):
        opts = dict(vol.get(key) or {})
        opts.pop("subpath", None)
        if opts:
            problems.append(f"{key} options {sorted(opts)}")
    unknown = set(vol) - {"type", "source", "target", "read_only", "bind", "volume", "tmpfs"}
    if unknown:
        problems.append(f"keys {sorted(unknown)}")
    return problems


def _tmpfs_problems(entries: Any) -> list[str]:
    entries = [entries] if isinstance(entries, str) else list(entries or [])
    if not entries:
        return ["no tmpfs /tmp"]
    problems = []
    for entry in entries:
        path, _, opts = str(entry).partition(":")
        options = [o.strip() for o in opts.split(",") if o.strip()]
        if path != "/tmp":
            problems.append(f"tmpfs {path} not allowed")
        if "exec" in options or not TMPFS_REQUIRED <= set(options):
            problems.append(f"tmpfs {path} must be {sorted(TMPFS_REQUIRED)} and never exec")
        sizes = [o.split("=", 1)[1] for o in options if o.startswith("size=")]
        if not sizes or parse_bytes(sizes[0]) > MAX_TMPFS_BYTES:
            problems.append(f"tmpfs {path} needs size <= {MAX_TMPFS_BYTES // MiB}m")
    return problems


def _hardening(name: str, svc: dict[str, Any]) -> list[str]:
    problems = []
    unknown = set(svc) - ALLOWED_SERVICE_KEYS
    if unknown:
        problems.append(f"unknown or forbidden keys {sorted(unknown)}")
    if svc.get("user") != SERVICE_USER:
        problems.append(f"user must be {SERVICE_USER}")
    if svc.get("read_only") is not True:
        problems.append("read_only must be true")
    if svc.get("cap_drop") != ["ALL"]:
        problems.append("cap_drop must be [ALL]")
    if svc.get("security_opt") != SECURITY_OPT:
        problems.append(f"security_opt must be exactly {SECURITY_OPT}")
    problems += _tmpfs_problems(svc.get("tmpfs"))
    pids = svc.get("pids_limit")
    if not isinstance(pids, int) or not 1 <= pids <= MAX_PIDS:
        problems.append(f"pids_limit must be 1..{MAX_PIDS}")
    mem = svc.get("mem_limit")
    if mem is None or not 0 < parse_bytes(mem) <= MAX_MEM_BYTES:
        problems.append(f"mem_limit must be set and <= {MAX_MEM_BYTES // MiB}m")
    if "memswap_limit" not in svc or parse_bytes(svc["memswap_limit"]) != parse_bytes(mem or 0):
        problems.append("memswap_limit must be set and equal mem_limit (no swap)")
    cpus = svc.get("cpus")
    if cpus is None or not 0 < float(cpus) <= MAX_CPUS:
        problems.append(f"cpus must be set and <= {MAX_CPUS}")
    logging = svc.get("logging") or {}
    if logging.get("driver") not in ALLOWED_LOGGING_DRIVERS or set(logging) - {"driver"}:
        problems.append(f"logging must be exactly driver {sorted(ALLOWED_LOGGING_DRIVERS)} (rotated, local)")
    return [f"{name}: {p}" for p in problems]


def _topology(name: str, svc: dict[str, Any], rule: dict[str, Any], project_dir: Path) -> list[str]:
    problems = []
    if set(svc.get("networks") or {}) != rule["networks"]:
        problems.append(f"networks must be {sorted(rule['networks'])}, got {sorted(svc.get('networks') or {})}")
    if svc.get("network_mode") != rule["network_mode"]:
        problems.append(f"network_mode must be {rule['network_mode']!r}")
    if svc.get("restart") != rule["restart"]:
        problems.append(f"restart must be {rule['restart']!r}")
    ports = [(p.get("host_ip", ""), str(p.get("published", "")), int(p.get("target", 0))) for p in svc.get("ports") or []]
    if ports != rule["ports"]:
        problems.append(f"ports must be {rule['ports']}, got {ports}")
    hosts = [h if "=" in h else h.replace(":", "=", 1) for h in svc.get("extra_hosts") or []]
    if hosts != [h.replace(":", "=", 1) for h in rule["extra_hosts"]]:
        problems.append(f"extra_hosts must be {rule['extra_hosts']}")
    mounts = [_volume_key(v, project_dir) for v in svc.get("volumes") or []]
    if set(mounts) != rule["volumes"] or len(mounts) != len(rule["volumes"]):
        problems.append(f"volumes must be exactly {sorted(rule['volumes'], key=str)}, got {sorted(mounts, key=str)}")
    for vol in svc.get("volumes") or []:
        problems += [f"volume {vol.get('target')}: {p}" for p in _volume_extras(vol)]
    return [f"{name}: {p}" for p in problems]


def _top_level(project: dict[str, Any]) -> list[str]:
    problems = []
    if set(project.get("volumes") or {}) != VOLUMES:
        problems.append(f"top-level volumes must be {sorted(VOLUMES)}")
    for name, spec in (project.get("volumes") or {}).items():
        extra = set(spec or {}) - {"name"}
        if extra:
            problems.append(f"volume {name}: keys {sorted(extra)} not allowed (no driver, driver_opts, external)")
    if set(project.get("networks") or {}) != set(NETWORKS):
        problems.append(f"top-level networks must be {sorted(NETWORKS)}")
    for name, spec in (project.get("networks") or {}).items():
        spec = spec or {}
        extra = set(spec) - {"name", "internal", "driver", "ipam"}
        if extra:
            problems.append(f"network {name}: keys {sorted(extra)} not allowed")
        if spec.get("driver", "bridge") != "bridge" or spec.get("ipam", {}) != {}:
            problems.append(f"network {name}: only the default bridge driver without ipam")
        if bool(spec.get("internal")) != NETWORKS.get(name, False):
            problems.append(f"network {name}: internal must be {NETWORKS.get(name, False)}")
    return problems


def violations(project: dict[str, Any], project_dir: Path) -> list[str]:
    services = project.get("services") or {}
    problems = _top_level(project)
    if set(services) != set(SERVICES):
        problems.append(f"services must be exactly {sorted(SERVICES)}, got {sorted(services)}")
    for name, svc in services.items():
        if name in SERVICES:
            problems += _hardening(name, svc)
            problems += _topology(name, svc, SERVICES[name], project_dir)
    return problems


def override_files(project_dir: Path) -> list[str]:
    return [name for name in OVERRIDE_NAMES if (Path(project_dir) / name).exists()]


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    project_dir = Path(args[0] if args else ".").resolve()
    problems = [f"override file present: {name}" for name in override_files(project_dir)]
    try:
        problems += violations(load_project(project_dir), project_dir)
    except RenderError as exc:
        problems.append(f"docker compose config failed: {exc}")
    for line in problems:
        sys.stderr.write(f"compose: {line}\n")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
