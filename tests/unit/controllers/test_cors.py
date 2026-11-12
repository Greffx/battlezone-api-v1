"""
@module: test_cors
"""

import os
from unittest import TestCase
from unittest.mock import patch

from tests.unit.unit_support import ApiTestCase
from utils.config import ApiConfig


class TestCors(ApiTestCase):
    """The browser may call the API only from the front's own addresses"""

    def _preflight(self, origin):
        return self.client.options(
            "/openapi.json",
            headers={"Origin": origin, "Access-Control-Request-Method": "GET"},
        )

    def test_the_own_domain_is_allowed(self):
        """battlezone.net.br and www get the header"""
        for origin in ("https://battlezone.net.br", "https://www.battlezone.net.br"):
            with self.subTest(origin=origin):
                response = self._preflight(origin)
                self.assertEqual(response.headers.get("access-control-allow-origin"), origin)

    def test_another_site_is_not_allowed(self):
        """Neither a stranger, the API host itself nor the old Vercel link is a front"""
        for origin in (
            "https://evil.example.com",
            "https://api.battlezone.net.br",
            "https://battlezone-bay.vercel.app",
        ):
            with self.subTest(origin=origin):
                response = self._preflight(origin)
                self.assertIsNone(response.headers.get("access-control-allow-origin"))


class TestCorsOrigins(TestCase):
    """CORS_ORIGINS picks the fronts; production leaves it unset"""

    def test_without_the_variable_only_the_own_domain(self):
        """The default is production: battlezone.net.br and www"""
        with patch.dict(os.environ, clear=True):
            self.assertEqual(
                ApiConfig.cors_origins(),
                ["https://battlezone.net.br", "https://www.battlezone.net.br"],
            )

    def test_the_homologation_sets_its_own_front(self):
        """Comma separated, blanks and trailing slashes ignored"""
        with patch.dict(os.environ, {"CORS_ORIGINS": " https://battlezone-bay.vercel.app/ ,"}):
            self.assertEqual(ApiConfig.cors_origins(), ["https://battlezone-bay.vercel.app"])
