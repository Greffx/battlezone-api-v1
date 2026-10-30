"""
@module: test_dependencies

The deploy installs the Pipfile without --dev, so whatever the code imports at
runtime has to be in [packages] and in the "default" section of the lock.
"""

import json
import tomllib
from pathlib import Path
from unittest import TestCase

ROOT = Path(__file__).resolve().parents[3]


class TestRuntimeDependencies(TestCase):
    """httpx is imported by the Turnstile client, so it is not a dev dependency"""

    def test_httpx_is_a_runtime_package_in_the_pipfile(self):
        """In [packages], and nowhere in [dev-packages]"""
        pipfile = tomllib.loads((ROOT / "Pipfile").read_text(encoding="utf-8"))

        self.assertIn("httpx", pipfile["packages"])
        self.assertNotIn("httpx", pipfile["dev-packages"])

    def test_httpx_and_its_dependencies_are_in_the_default_section_of_the_lock(self):
        """A lock with httpx only under develop would still break the install without --dev"""
        lock = json.loads((ROOT / "Pipfile.lock").read_text(encoding="utf-8"))

        for package in ("httpx", "httpcore", "h11", "anyio", "certifi", "idna"):
            self.assertIn(package, lock["default"])
        self.assertNotIn("httpx", lock["develop"])
