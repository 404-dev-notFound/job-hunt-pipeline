import pytest

from jhp.core.redaction import forget_all_secrets


@pytest.fixture(autouse=True)
def _clean_redaction_registry():
    forget_all_secrets()
    yield
    forget_all_secrets()
