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


def test_double_bracket_nit_client_secret():
    assert redact("client_secret: GOCSPX-abcdefghijklmnop") == "client_secret: [REDACTED]"
    assert redact('{"client_secret": "GOCSPX-abcdefghijklmnop"}').count("]") == 1


def test_registered_plaintext_without_a_prefix_is_masked_everywhere():
    from jhp.core.redaction import register_secret
    assert "plainsecret12345" in redact("apollo said plainsecret12345 is bad")  # not known yet
    register_secret("plainsecret12345")
    for line in ("apollo said plainsecret12345 is bad", '{"value": "plainsecret12345"}', "x=plainsecret12345;"):
        assert "plainsecret12345" not in redact(line)
    assert redact("nothing to hide") == "nothing to hide"


def test_short_values_are_not_tracked_and_the_set_is_bounded():
    from jhp.core import redaction
    redaction.register_secret("short")
    assert redact("a short word") == "a short word"
    for index in range(redaction.MAX_KNOWN_SECRETS + 50):
        redaction.register_secret(f"secret-value-{index:05d}")
    assert len(redaction._known_secrets) == redaction.MAX_KNOWN_SECRETS
    assert "secret-value-00000" in redact("secret-value-00000")  # the oldest was evicted
    assert "secret-value-00300" not in redact("secret-value-00300")


def test_forget_clears_the_registry():
    from jhp.core.redaction import forget_all_secrets, register_secret
    register_secret("plainsecret12345")
    forget_all_secrets()
    assert redact("plainsecret12345") == "plainsecret12345"


def test_log_lines_with_a_registered_secret_are_masked(caplog):
    import logging
    from jhp.core.redaction import configure_logging, register_secret
    configure_logging("info")
    register_secret("apollo-key-without-prefix-9988")
    handler = logging.StreamHandler(stream := __import__("io").StringIO())
    handler.setFormatter(logging.Formatter("%(message)s"))
    logger = logging.getLogger("jhp.test.registered")
    logger.addHandler(handler)
    logger.warning("request failed for key %s", "apollo-key-without-prefix-9988")
    logger.removeHandler(handler)
    assert "9988" not in stream.getvalue() and "REDACTED" in stream.getvalue()


def test_pinned_secrets_are_never_evicted_by_a_flood_of_other_values():
    from jhp.core import redaction
    redaction.register_secret("pinned-secret-value-1", pinned=True)
    for index in range(redaction.MAX_KNOWN_SECRETS * 3):
        redaction.register_secret(f"flood-value-{index:06d}")
    assert "pinned-secret-value-1" not in redaction.redact("pinned-secret-value-1")
    assert sum(1 for pinned in redaction._known_secrets.values() if not pinned) == redaction.MAX_KNOWN_SECRETS
    assert "flood-value-000000" in redaction.redact("flood-value-000000")  # the oldest unpinned one was evicted


def test_registering_a_value_again_as_pinned_upgrades_it():
    from jhp.core import redaction
    redaction.register_secret("upgrade-me-12345")
    redaction.register_secret("upgrade-me-12345", pinned=True)
    for index in range(redaction.MAX_KNOWN_SECRETS + 5):
        redaction.register_secret(f"flood-value-{index:06d}")
    assert "upgrade-me-12345" not in redaction.redact("upgrade-me-12345")


def test_redacting_formatter_wraps_the_worker_json_formatter():
    import io
    import json
    import logging

    from jhp.core.redaction import RedactingFormatter, register_secret
    from jhp.worker.logsetup import JsonFormatter
    register_secret("worker-plain-secret-4321", pinned=True)
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    logger = logging.getLogger("jhp.test.json")
    logger.propagate = False
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    try:
        handler.setFormatter(JsonFormatter())
        logger.info("provider echoed worker-plain-secret-4321", extra={"detail": "again worker-plain-secret-4321"})
        unwrapped = stream.getvalue()
        stream.truncate(0)
        stream.seek(0)
        handler.setFormatter(RedactingFormatter(JsonFormatter()))
        logger.info("provider echoed worker-plain-secret-4321", extra={"detail": "again worker-plain-secret-4321"})
    finally:
        logger.removeHandler(handler)
    assert "worker-plain-secret-4321" not in unwrapped  # each field is masked before it is cut, the line once more after
    wrapped = stream.getvalue()
    assert "worker-plain-secret-4321" not in wrapped and json.loads(wrapped)["msg"] == "provider echoed [REDACTED]"


def test_the_registry_survives_concurrent_registration_logging_and_wipes():
    """Registering while another thread logs or wipes used to raise 'dictionary changed size during iteration'."""
    import sys
    import threading

    from jhp.core import redaction
    errors, stop = [], threading.Event()

    def guarded(work):
        def loop():
            index = 0
            while not stop.is_set() and not errors:
                try:
                    work(index)
                except Exception as exc:
                    errors.append(exc)
                index += 1
        return loop

    jobs = [lambda i: redaction.register_secret(f"thread-a-{i:08d}"), lambda i: redaction.register_secret(f"thread-b-{i:08d}"),
            lambda i: redaction.redact("nothing secret here"), lambda i: redaction.forget_all_secrets() if i % 50 == 0 else None]
    interval = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)
    threads = [threading.Thread(target=guarded(job)) for job in jobs * 2]
    try:
        for thread in threads:
            thread.start()
        stop.wait(1.5)
    finally:
        stop.set()
        for thread in threads:
            thread.join()
        sys.setswitchinterval(interval)
    assert errors == []
    assert len(redaction._known_secrets) <= redaction.MAX_KNOWN_SECRETS


def test_registry_changes_wait_for_the_lock():
    import threading

    from jhp.core import redaction
    for change in (lambda: redaction.register_secret("waits-for-the-lock"), redaction.forget_all_secrets):
        thread = threading.Thread(target=change)
        with redaction._registry_lock:
            thread.start()
            thread.join(0.2)
            assert thread.is_alive()
        thread.join(5)
        assert not thread.is_alive()


@pytest.mark.parametrize("secret", ['pa"ss"word-with-quotes', "back\\slash\\secret", "tab\tand\nnewline-secret", "geheim-schlüssel-ñ"])
def test_a_registered_secret_is_masked_in_its_json_escaped_form_too(secret):
    import json

    from jhp.core.redaction import register_secret
    register_secret(secret)
    for ascii_only in (True, False):
        line = json.dumps({"note": f"provider echoed {secret} back"}, ensure_ascii=ascii_only)
        assert json.loads(redact(line)) == {"note": f"provider echoed {MASK} back"}
    assert redact(f"plain {secret} text") == f"plain {MASK} text"


def test_token_counts_stay_readable_but_only_plain_numbers_under_the_exact_names():
    line = "llm spend provider=gemini tokens_in=1200 tokens_out=88 usd=0.000100"
    assert redact(line) == line
    assert redact('{"input_tokens": 12, "output_tokens": 7}') == '{"input_tokens": 12, "output_tokens": 7}'
    for leaked in ("tokens_in=abc123secret", "tokens_out=12ab34", "token=123456789", "access_token=123456789", "my_tokens_in=5551234",
                   "tokens_in=1234567890123456"):
        assert leaked.split("=")[1] not in redact(leaked), leaked
