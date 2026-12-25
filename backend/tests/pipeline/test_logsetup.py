import json
import logging

import pytest

from jhp.worker.logsetup import JsonFormatter


def render(message, **extra):
    record = logging.LogRecord("jhp.test", logging.INFO, __file__, 1, message, (), None)
    for key, value in extra.items():
        setattr(record, key, value)
    return json.loads(JsonFormatter().format(record))


def test_structured_fields_are_kept():
    out = render("run finished", run_id=3, status="succeeded", ok=True)
    assert out["msg"] == "run finished" and out["run_id"] == 3 and out["status"] == "succeeded" and out["level"] == "info"


def test_secrets_in_message_and_fields_are_redacted():
    out = render("failed with sk-ant-api03-ABCDEFGHIJKL", detail="Bearer abcdefghijklmnopqrst", key="x" * 70)
    blob = json.dumps(out)
    assert "sk-ant" not in blob and "abcdefghijklmnopqrst" not in blob


def test_sensitive_field_names_are_dropped_outright():
    out = render("x", api_key="plain", token="t", password="p", cv_text="my cv", description="posting text")
    assert not ({"api_key", "token", "password", "cv_text", "description"} & set(out))


def test_exception_logs_class_only_never_message_or_traceback():
    try:
        raise ValueError("secret=abc123abc123 in the message")
    except ValueError:
        import sys
        record = logging.LogRecord("jhp.test", logging.ERROR, __file__, 1, "boom", (), sys.exc_info())
    out = json.loads(JsonFormatter().format(record))
    assert out["exc"] == "ValueError" and "abc123" not in json.dumps(out)


def test_long_values_are_truncated():
    assert len(render("x" * 5000)["msg"]) <= 500


def test_a_registered_secret_is_masked_in_the_worker_log_line_even_without_a_known_shape(capsys):
    from jhp.core.redaction import forget_all_secrets, register_secret
    from jhp.worker.logsetup import configure_logging

    canary = "plain-value-without-a-prefix-9f3a"
    forget_all_secrets()
    register_secret(canary)
    try:
        configure_logging("info")
        logging.getLogger("jhp.worker").error("provider said %s", canary, extra={"detail": f"echo {canary}"})
        line = capsys.readouterr().err
        assert line.strip() and canary not in line
    finally:
        forget_all_secrets()
        logging.getLogger().handlers = []


@pytest.mark.parametrize("secret", ["plain-value-without-a-prefix-9f3a", 'quoted"value\\with-escapes-77'])
def test_a_secret_across_the_cut_never_leaves_its_first_half_in_the_line(secret, capsys):
    """Masking after the cut cannot recognise half a secret, so every field is masked first and cut last."""
    from jhp.core.redaction import forget_all_secrets, register_secret
    from jhp.worker.logsetup import MAX_FIELD, configure_logging

    forget_all_secrets()
    register_secret(secret)
    try:
        configure_logging("info")
        padding = "x" * (MAX_FIELD - 16) + " "
        logging.getLogger("jhp.worker").error("%s%s", padding, secret, extra={"detail": padding + secret})
        out = json.loads(capsys.readouterr().err)
        assert out["msg"].startswith("xxx") and secret[:8] not in out["msg"] and secret[:8] not in out["detail"]
        assert max(len(out["msg"]), len(out["detail"])) <= MAX_FIELD
    finally:
        forget_all_secrets()
        logging.getLogger().handlers = []


def test_token_counts_are_readable_in_the_worker_log(capsys):
    from jhp.worker.logsetup import configure_logging

    try:
        configure_logging("info")
        logging.getLogger("jhp.llm").info("llm spend tokens_in=%d tokens_out=%d usd=%.6f", 1200, 88, 0.0001)
        assert json.loads(capsys.readouterr().err)["msg"] == "llm spend tokens_in=1200 tokens_out=88 usd=0.000100"
    finally:
        logging.getLogger().handlers = []
