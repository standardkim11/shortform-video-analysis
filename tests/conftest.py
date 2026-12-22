import pytest
import requests


@pytest.fixture(autouse=True)
def no_external_requests(monkeypatch):
    """Even when local .env has real credentials, automated tests cannot use them."""
    def reject(*args, **kwargs):
        raise AssertionError('Automated tests must use a fake HTTP session.')
    monkeypatch.setattr(requests.sessions.Session, 'request', reject)
