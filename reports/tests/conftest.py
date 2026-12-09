"""Pytest configuration ensuring deterministic tests do not make live Gemini network calls."""

import pytest


@pytest.fixture(autouse=True)
def _disable_live_gemini_in_tests(settings):
    """Disable live external Gemini calls by default; AI tests opt in with override_settings + mocks."""
    settings.GEMINI_ENABLED = False
    settings.GEMINI_API_KEY = ""
