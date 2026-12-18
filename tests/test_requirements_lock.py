"""backend/requirements-lock.txt: fully hash-pinned, and consistent with backend/requirements.txt."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCK = ROOT / "backend" / "requirements-lock.txt"
REQUIREMENTS = ROOT / "backend" / "requirements.txt"
TEST_TOOLS = {"pytest", "pytest-cov"}  # provided by requirements-dev.txt, kept out of the app image
ENTRY = re.compile(r"^([A-Za-z0-9_.-]+)==([0-9][0-9A-Za-z.]*)")


def _canonical(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _version(text: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", text))


def _lock_entries() -> dict[str, tuple[str, list[str]]]:
    entries: dict[str, tuple[str, list[str]]] = {}
    current = None
    for line in LOCK.read_text(encoding="utf-8").splitlines():
        match = ENTRY.match(line)
        if match:
            current = _canonical(match.group(1))
            entries[current] = (match.group(2), [])
        elif line.strip().startswith("--hash=sha256:") and current:
            entries[current][1].append(line.strip())
    return entries


def test_every_locked_package_is_exact_and_hashed():
    entries = _lock_entries()
    assert len(entries) > 10
    for name, (version, hashes) in entries.items():
        assert version, name
        assert hashes, f"{name} has no --hash"
        for item in hashes:
            assert re.fullmatch(r"--hash=sha256:[0-9a-f]{64}( \\)?", item), item


def test_lock_has_no_test_tools():
    assert not (set(_lock_entries()) & TEST_TOOLS)


def test_lock_satisfies_backend_requirements():
    entries = _lock_entries()
    for raw in REQUIREMENTS.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        match = re.match(r"([A-Za-z0-9_.-]+)\s*(==|>=)\s*([0-9.]+)", line)
        assert match, f"unsupported requirement line: {line}"
        name, op, wanted = _canonical(match.group(1)), match.group(2), match.group(3)
        if name in TEST_TOOLS:
            continue
        assert name in entries, f"{name} is in requirements.txt but not in the lock"
        locked = entries[name][0]
        if op == "==":
            assert locked == wanted, f"{name}: lock has {locked}, requirements.txt pins {wanted}"
        else:
            assert _version(locked) >= _version(wanted), f"{name}: lock {locked} is below floor {wanted}"
