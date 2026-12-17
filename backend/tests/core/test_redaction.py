import logging

import pytest

from jhp.core.redaction import MASK, RedactingFilter, configure_logging, redact


@pytest.mark.parametrize("secret", [
    "sk-ant-api03-abcdefghijklmnop",
    "sk-abcdefghijklmnopqrstuvwx",
    "AIzaSyA1234567890abcdefghijklmnop",
    "ya29.a0AfH6SMBabcdefghij",
    "1//0gAbcdefghijklmnopqrstuvwxyz",
    "jhp_it_" + "A" * 43,
    "jhp_at_" + "b" * 43,
    "GOCSPX-abcdefghijklmnop",
])
def test_masks_known_key_shapes(secret):
    out = redact(f"calling provider with {secret} now")
    assert secret not in out and MASK in out


def test_masks_sk_ant():
    assert "sk-ant-zzzzzzzzzz" not in redact("key sk-ant-zzzzzzzzzz leaked")


def test_masks_bearer_and_cookies():
    assert "abcdef123456" not in redact("Authorization: Bearer abcdef123456")
    assert "abcdef123456" not in redact("Bearer abcdef123456")
    assert "sessionvalue" not in redact("Cookie: jhp_access=sessionvalue; other=1")
    assert "sessionvalue" not in redact("Set-Cookie: jhp_access=sessionvalue; HttpOnly")


def test_masks_refresh_token_and_key_value_pairs():
    assert "r3fr35h" not in redact('{"refresh_token": "r3fr35h-value"}')
    assert "hunter2" not in redact("password=hunter2 user=bob")
    assert "xyz789" not in redact("api_key=xyz789")
    assert "user=bob" in redact("password=hunter2 user=bob")


def test_harmless_text_unchanged():
    assert redact("job J-0001 moved to Applied") == "job J-0001 moved to Applied"


def test_filter_redacts_message_args_and_exception(caplog):
    logger = logging.getLogger("jhp.test.redaction")
    handler = logging.Handler()
    records = []
    handler.emit = records.append
    handler.addFilter(RedactingFilter())
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    try:
        raise RuntimeError("boom sk-ant-exceptionsecret1234")
    except RuntimeError:
        logger.info("key %s", "sk-ant-argsecretvalue1234", exc_info=True)
    record = records[0]
    assert "argsecretvalue" not in record.msg
    assert "exceptionsecret" not in record.exc_text
    logger.removeHandler(handler)


def test_configure_logging_is_idempotent():
    configure_logging("info")
    configure_logging("info")
    for handler in logging.getLogger().handlers:
        assert sum(isinstance(f, RedactingFilter) for f in handler.filters) <= 1
