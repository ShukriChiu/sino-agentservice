"""Isolate tests from developer .env."""

import pytest


@pytest.fixture(autouse=True)
def _strip_sensitive_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in (
        "ICAN_TOKEN",
        "SINO_CLIENT_BASIC",
        "SINO_CLIENT_ID",
        "SINO_CLIENT_SECRET",
        "ICAN_USERNAME",
        "ICAN_PASSWORD",
    ):
        monkeypatch.delenv(key, raising=False)
