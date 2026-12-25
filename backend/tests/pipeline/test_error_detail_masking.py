"""Nothing the process knows as a secret reaches run_steps.error_detail or runs.notes, whatever its shape."""
from datetime import datetime, timezone

import pytest

from jhp.core.redaction import forget_all_secrets, register_secret
from jhp.pipeline.redact import MAX_DETAIL, error_detail
from jhp.pipeline.store import RunStore

T0 = datetime(2026, 12, 9, 6, 0, tzinfo=timezone.utc)
SHAPELESS = "apollo-key-without-any-prefix-5512"


@pytest.fixture(autouse=True)
def registry():
    forget_all_secrets()
    register_secret(SHAPELESS, pinned=True)
    yield
    forget_all_secrets()


@pytest.mark.parametrize("secret", [SHAPELESS, "ya29." + "a" * 30, "1//" + "0g" * 15, "jhp_at_" + "b" * 43])
def test_error_detail_masks_registered_values_and_google_and_access_tokens(secret):
    text = error_detail(RuntimeError(f"upstream refused {secret} today"))
    assert secret not in text and text.startswith("RuntimeError: upstream refused") and text.endswith("today")


def test_a_registered_value_across_the_cut_leaves_nothing_behind():
    text = error_detail(RuntimeError("x" * (MAX_DETAIL - 24) + SHAPELESS))
    assert "apollo" not in text and len(text) <= MAX_DETAIL


def test_the_store_masks_even_when_a_caller_did_not(engine):
    store = RunStore(engine)
    run_id = store.create_run("manual", dry_run=False, now=T0)
    step = store.begin_step(run_id, "scan", "", "stage", T0)
    store.finish_step(step.id, "failed", T0, error_code="X", error_detail="y" * 490 + SHAPELESS)
    store.finish_run(run_id, "failed", T0, notes=f"failed with {SHAPELESS}")
    detail = store.steps_for_run(run_id)[0].error_detail
    assert "apollo" not in detail and len(detail) <= 500
    assert store.get_run(run_id).notes == "failed with [REDACTED]"
