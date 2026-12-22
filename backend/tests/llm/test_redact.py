import logging

from jhp.llm.redact import REDACTED, harden_sdk_logging, redact

CANARY = "sk-ant-api03-CANARYCANARYCANARY0123456789"


def test_masks_anthropic_gemini_and_bearer():
    text = f"key {CANARY} g AIzaSyA1234567890123456789012345 Authorization: Bearer abcdef0123456789"
    out = redact(text)
    assert "CANARY" not in out and "AIzaSy" not in out and "abcdef0123456789" not in out
    assert REDACTED in out


def test_masks_header_style_values_and_known_secrets():
    assert "supersecretvalue" not in redact("x-api-key: supersecretvalue99")
    assert "plainsecret" not in redact("oops plainsecret leaked", known_secrets=("plainsecret",))


def test_sdk_loggers_are_pinned_to_warning(caplog):
    harden_sdk_logging()
    with caplog.at_level(logging.DEBUG):
        logging.getLogger("anthropic._base_client").debug("Request options: %s", CANARY)
        logging.getLogger("httpx").debug("headers %s", CANARY)
    assert CANARY not in caplog.text
