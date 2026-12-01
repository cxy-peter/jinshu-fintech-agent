import pytest

from core import provider


@pytest.fixture(autouse=True)
def fast_backoff(monkeypatch):
    # Keep the retry logic, shorten the waits.
    monkeypatch.setattr(provider, 'BACKOFF_SECONDS', 0.001)
