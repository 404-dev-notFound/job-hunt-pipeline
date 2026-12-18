import pytest

from jhp.pipeline.folders import application_folder, ensure_folder, slug
from jhp.pipeline.redact import error_detail, redact


def test_slug_is_ascii_bounded_and_never_empty():
    assert slug("Acme / Example, Ltd.") == "acme-example-ltd"
    assert slug("../../etc") == "etc"
    assert slug("!!!") == "x"
    assert len(slug("a" * 200)) <= 32


def test_folder_is_relative_and_stable():
    assert application_folder("J-0001", "Acme Example", "ML Engineer") == "applications/J-0001-acme-example-ml-engineer"


def test_ensure_folder_creates_inside_and_refuses_escape(tmp_path):
    made = ensure_folder(tmp_path, "applications/J-0001-x")
    assert made.is_dir() and tmp_path.resolve() in made.parents
    with pytest.raises(ValueError):
        ensure_folder(tmp_path, "../outside")


@pytest.mark.parametrize("secret", [
    "sk-ant-api03-ABCDEFGHIJKLMNOP", "Bearer abcdefghijklmnop1234", "api_key=supersecretvalue",
    "X-Scanner-Token: " + "a" * 64, "jhp_it_" + "A" * 43, "AIza" + "B" * 30])
def test_redact_removes_secret_shapes(secret):
    assert secret.split(":")[-1].strip() not in redact(f"call failed {secret} done")


def test_error_detail_truncates_and_redacts():
    text = error_detail(ValueError("boom sk-ant-api03-ABCDEFGHIJKLMNOP " + "x" * 1000))
    assert text.startswith("ValueError: boom") and "sk-ant" not in text and len(text) <= 300
