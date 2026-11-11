"""Pytest setup: the paths of src and tests, and the JSON fixtures."""
import sys

import pytest

from helpers import load_directory

sys.path.append("./src")
sys.path.append("./tests")

FIXTURES_PATH = "tests/fixtures"


def register_all_fixtures():
    """Helper function to create a fixture."""

    fixtures = load_directory(FIXTURES_PATH)

    for key in fixtures:
        register_fixture(fixture_name=key, value=fixtures.get(key))


def register_fixture(fixture_name: str, value: dict) -> None:

    @pytest.fixture(scope="class")
    def template_fn(request) -> None:
        setattr(request.cls, fixture_name, value)

    setattr(sys.modules[__name__], fixture_name, template_fn)


register_all_fixtures()
