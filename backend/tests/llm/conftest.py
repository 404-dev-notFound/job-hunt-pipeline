import pytest

from tests.llm.helpers import CANARY_KEY, FakeSecrets, RecordingEgress


@pytest.fixture
def secrets():
    return FakeSecrets({"ai:anthropic": CANARY_KEY})


@pytest.fixture
def egress():
    return RecordingEgress()
