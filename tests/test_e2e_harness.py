"""The end-to-end harness stays a harness: it never leaks into what ships, and it cannot weaken the stack it checks."""
import importlib.util
import re
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
OVERLAY = ROOT / "tests" / "e2e" / "compose.e2e.yaml"
SHIPPED = [ROOT / "compose.yaml", ROOT / "Dockerfile", ROOT / "scanner" / "Dockerfile", ROOT / ".dockerignore"]
HARNESS_NAMES = ("JHP_E2E_FAKES", "fake_llm", "ScriptedProvider", "fake_scanner", "sitecustomize", "tests/e2e")
FORBIDDEN_KEYS = {"networks", "network_mode", "cap_add", "cap_drop", "privileged", "user", "read_only", "security_opt",
                  "image", "build", "devices", "pid", "ipc"}


def test_nothing_shipped_mentions_the_harness():
    shipped = list(SHIPPED) + sorted((ROOT / "backend" / "jhp").rglob("*.py")) + sorted((ROOT / "scanner").glob("*.mjs"))
    offenders = [(p.name, n) for p in shipped for n in HARNESS_NAMES if n in p.read_text(encoding="utf-8")]
    assert offenders == []


def test_the_overlay_only_adds_fakes_and_a_port_and_touches_no_hardening():
    services = yaml.safe_load(OVERLAY.read_text(encoding="utf-8").replace("!override", ""))["services"]
    assert set(services) == {"worker", "scanner", "edge"}
    for name, definition in services.items():
        assert not FORBIDDEN_KEYS & set(definition), (name, FORBIDDEN_KEYS & set(definition))
    for volume in services["worker"]["volumes"] + services["scanner"]["volumes"]:
        assert volume.endswith(":ro"), volume  # fakes and fixtures are read-only mounts
    assert services["worker"]["environment"]["JHP_E2E_FAKES"] == "1"
    assert all(re.fullmatch(r"127\.0\.0\.1:.*:8765", p) for p in services["edge"]["ports"])  # still loopback only


def load_runner():
    spec = importlib.util.spec_from_file_location("run_e2e", ROOT / "tests" / "e2e" / "run_e2e.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_docker_output_is_read_as_utf8_on_every_system(monkeypatch):
    """Windows' default code page cannot decode it: the output was lost, and the checks on the logs passed on nothing."""
    module = load_runner()
    code = "import sys; sys.stdout.buffer.write(b'secret \\xe2\\x9c\\x93 \\x81 end')"
    monkeypatch.setattr(module, "COMPOSE", [sys.executable, "-c", code])
    assert module.compose().startswith("secret \u2713") and module.compose().endswith("end")


def test_the_leak_check_fails_when_the_logs_could_not_be_read(monkeypatch):
    module = load_runner()
    monkeypatch.setattr(module, "compose", lambda *args, **kw: "")
    with pytest.raises(module.Failure):
        module.assert_no_leaks("token-that-is-not-there")


def test_the_runner_is_importable_and_parses_its_arguments(capsys):
    module = load_runner()
    with pytest.raises(SystemExit) as stop:
        module.main(["--help"])
    assert stop.value.code == 0
    assert module.KEY_CANARY.startswith("sk-ant-api03-E2ECANARY")
    # Own project and image tag: a run never touches the volumes or the `latest` images of the real stack.
    assert module.PROJECT != yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))["name"]
    assert module.COMPOSE_ENV["JHP_VERSION"] == "e2e"
