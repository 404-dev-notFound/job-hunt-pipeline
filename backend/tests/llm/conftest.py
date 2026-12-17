import pytest

from tests.llm.helpers import CANARY_KEY, FakeSecrets, RecordingEgress


@pytest.fixture
def secrets():
    return FakeSecrets({"ai:anthropic": CANARY_KEY})


@pytest.fixture
def egress():
    return RecordingEgress()


@pytest.fixture
def engine(tmp_path):
    from contracts import tables

    eng = tables.create_test_engine(tmp_path / "app.sqlite")
    yield eng
    eng.dispose()
