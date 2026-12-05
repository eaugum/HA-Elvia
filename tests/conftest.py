"""Fixtures for Elvia tests."""

import pytest


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Load custom_components/elvia in every test."""
    yield
