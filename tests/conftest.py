"""Shared test defaults: deterministic European Portuguese locale and config."""

import pytest

from dashboard import i18n


@pytest.fixture(autouse=True)
def _default_test_language(monkeypatch, tmp_path):
    monkeypatch.setenv("LC_ALL", "pt_PT.UTF-8")
    monkeypatch.setenv("LC_MESSAGES", "pt_PT.UTF-8")
    monkeypatch.setenv("LANGUAGE", "")
    monkeypatch.setenv("LANG", "pt_PT.UTF-8")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    i18n.set_language(i18n.LANGUAGE_PT_PT)
    yield


@pytest.fixture(autouse=True)
def _default_test_market_hours(monkeypatch):
    """Keep service tests independent of the real market clock."""
    from dashboard import service as service_module

    monkeypatch.setattr(service_module, "market_is_open", lambda market, now=None: True)
    yield
