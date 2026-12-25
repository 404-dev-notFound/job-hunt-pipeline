"""No code path may call a provider without the Spender: the parameter is mandatory, and only the composition root and the
factory may name a provider at all."""
import ast
import dataclasses
import inspect
from pathlib import Path

import pytest

import jhp
from jhp.llm.keytest import run_key_test
from jhp.worker.handlers.ai import AiHandlerDeps

ROOT = Path(jhp.__file__).parent
PROVIDER_NAMES = {"build_provider", "default_factory", "AnthropicProvider", "GeminiProvider", "OllamaProvider", "ClaudeCliProvider"}
MAY_NAME_PROVIDERS = {"wiring.py", "llm/factory.py"}
MAY_CALL_PROVIDERS = {"llm/router.py", "llm/keytest.py"}  # both hand the call to Spender.run


def test_the_key_test_cannot_be_called_or_wired_without_a_spender():
    assert inspect.signature(run_key_test).parameters["spender"].default is inspect.Parameter.empty
    field = next(f for f in dataclasses.fields(AiHandlerDeps) if f.name == "spender")
    assert field.default is dataclasses.MISSING and field.default_factory is dataclasses.MISSING


def modules():
    for path in sorted(ROOT.rglob("*.py")):
        name = path.relative_to(ROOT).as_posix()
        if not name.startswith("llm/providers/"):
            yield name, ast.parse(path.read_text(encoding="utf-8"))


def test_only_the_composition_root_and_the_factory_name_a_provider():
    found = {name for name, tree in modules() for node in ast.walk(tree)
             if (isinstance(node, ast.alias) and node.name in PROVIDER_NAMES)
             or (isinstance(node, ast.Attribute) and node.attr in PROVIDER_NAMES)}
    assert found <= MAY_NAME_PROVIDERS and "wiring.py" in found


@pytest.mark.parametrize("name", sorted(MAY_CALL_PROVIDERS))
def test_the_modules_that_hold_a_provider_call_it_only_through_the_spender(name):
    tree = ast.parse((ROOT / name).read_text(encoding="utf-8"))
    inside = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "run":
            for keyword in node.keywords:
                if keyword.arg != "call":
                    continue
                inside.update(ast.walk(keyword.value))
                if isinstance(keyword.value, ast.Name):  # a local function handed over by name
                    inside.update(n for f in ast.walk(tree) if isinstance(f, ast.FunctionDef) and f.name == keyword.value.id
                                  for n in ast.walk(f))
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "complete"]
    assert calls and all(call in inside for call in calls)
