import json
import logging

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

    secret = "plain-value-without-a-prefix-9f3a"
    forget_all_secrets()
    register_secret(secret)
    try:
        configure_logging("info")
        logging.getLogger("jhp.worker").error("provider said %s", secret, extra={"detail": f"echo {secret}"})
        line = capsys.readouterr().err
        assert line.strip() and secret not in line
    finally:
        forget_all_secrets()
        logging.getLogger().handlers = []
