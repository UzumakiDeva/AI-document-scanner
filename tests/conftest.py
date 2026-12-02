import pytest


@pytest.fixture(autouse=True)
def _no_field_discovery(monkeypatch):
    """Finding new labelled values costs a model reading per file; only the tests about it switch it on."""
    monkeypatch.setenv("PRECHECK_DISCOVER_FIELDS", "off")
