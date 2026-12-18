"""Unit tests for scripts/check_runtime.py on synthetic `docker inspect` records."""
import copy

import pytest

import check_runtime


def _record(service, **host_overrides):
    host = {
        "ReadonlyRootfs": True, "CapDrop": ["ALL"], "CapAdd": None, "Privileged": False,
        "SecurityOpt": ["no-new-privileges:true"], "PortBindings": {}, "NetworkMode": "jhp_core",
    }
    host.update(host_overrides)
    return {
        "Name": f"/jhp-{service}-1",
        "Config": {"User": "10001:10001", "Labels": {check_runtime.SERVICE_LABEL: service}},
        "HostConfig": host,
        "Mounts": [],
    }


def test_clean_records_pass():
    edge = _record("edge", PortBindings={"8765/tcp": [{"HostIp": "127.0.0.1", "HostPort": "8765"}]})
    render = _record("render", NetworkMode="none")
    render["Mounts"] = [{"Destination": "/var/spool/jhp"}]
    scanner = _record("scanner")
    scanner["Mounts"] = [{"Destination": "/run/jhp-secrets/scanner.token"}]
    api = _record("api")
    api["Mounts"] = [{"Destination": "/var/lib/jhp"}, {"Destination": "/run/jhp-secrets/master.key"}]
    for info in (edge, render, scanner, api, _record("worker")):
        assert check_runtime.container_violations(info) == []


@pytest.mark.parametrize(
    ("service", "change", "expected"),
    [
        ("worker", {"ReadonlyRootfs": False}, "root filesystem is writable"),
        ("worker", {"CapDrop": None}, "CapDrop"),
        ("worker", {"CapAdd": ["NET_ADMIN"]}, "CapAdd"),
        ("worker", {"Privileged": True}, "privileged"),
        ("worker", {"SecurityOpt": ["no-new-privileges:true", "seccomp=unconfined"]}, "SecurityOpt"),
        ("api", {"PortBindings": {"8765/tcp": [{"HostIp": "127.0.0.1", "HostPort": "8765"}]}}, "publishes ports"),
        ("edge", {"PortBindings": {"8765/tcp": [{"HostIp": "0.0.0.0", "HostPort": "8765"}]}}, "bound to '0.0.0.0'"),
        ("render", {"NetworkMode": "bridge"}, "NetworkMode"),
    ],
)
def test_each_weakening_is_reported(service, change, expected):
    info = _record(service, **change)
    if service == "render":
        info["Mounts"] = [{"Destination": "/var/spool/jhp"}]
    problems = check_runtime.container_violations(info)
    assert any(expected in p for p in problems), problems


def test_root_user_and_extra_mounts_are_reported():
    info = _record("scanner")
    info["Config"]["User"] = ""
    info["Mounts"] = [{"Destination": "/run/jhp-secrets/scanner.token"}, {"Destination": "/run/jhp-secrets"}]
    problems = check_runtime.container_violations(info)
    assert any("user is ''" in p for p in problems)
    assert any("mounts" in p for p in problems)


def test_api_with_whole_secrets_volume_is_reported():
    info = _record("api")
    info["Mounts"] = [{"Destination": "/run/jhp-secrets"}]
    assert any("secret mounts" in p for p in check_runtime.container_violations(copy.deepcopy(info)))


def test_usage_error_without_project():
    assert check_runtime.main([]) == 2
