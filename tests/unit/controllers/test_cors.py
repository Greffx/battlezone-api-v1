"""
@module: test_cors
"""

from tests.unit.unit_support import ApiTestCase


class TestCors(ApiTestCase):
    """The browser may call the API only from the front's own addresses"""

    def _preflight(self, origin):
        return self.client.options(
            "/openapi.json",
            headers={"Origin": origin, "Access-Control-Request-Method": "GET"},
        )

    def test_the_own_domain_and_the_vercel_link_are_allowed(self):
        """battlezone.net.br, www and the Vercel link (kept during BP-79) get the header"""
        for origin in (
            "https://battlezone.net.br",
            "https://www.battlezone.net.br",
            "https://battlezone-bay.vercel.app",
        ):
            with self.subTest(origin=origin):
                response = self._preflight(origin)
                self.assertEqual(response.headers.get("access-control-allow-origin"), origin)

    def test_another_site_is_not_allowed(self):
        """Neither a stranger nor the API host itself is a front"""
        for origin in ("https://evil.example.com", "https://api.battlezone.net.br"):
            with self.subTest(origin=origin):
                response = self._preflight(origin)
                self.assertIsNone(response.headers.get("access-control-allow-origin"))
