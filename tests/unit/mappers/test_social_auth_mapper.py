"""
@module: test_social_auth_mapper
"""

from unittest import TestCase

from api.mappers import social_auth_mapper
from application.domain.models.social_profile import SocialCallbackResult


class TestSocialAuthMapper(TestCase):
    """The addresses of the web app the callback redirects to"""

    def test_a_trailing_slash_of_the_app_link_does_not_double_up(self):
        """https://app/ and https://app give the same address"""
        result = SocialCallbackResult(error="cancelado")

        self.assertEqual(
            social_auth_mapper.to_front_url(result, "https://app.example.com/"),
            "https://app.example.com/login?erroSocial=cancelado",
        )

    def test_code_and_ticket_are_url_encoded(self):
        """Credentials stay in the fragment and cannot break its parameter"""
        self.assertEqual(
            social_auth_mapper.to_front_url(SocialCallbackResult(code="a&b=c d"), "https://a"),
            "https://a/entrar/social#code=a%26b%3Dc+d",
        )
        self.assertEqual(
            social_auth_mapper.to_front_url(SocialCallbackResult(ticket="x.y/z"), "https://a"),
            "https://a/completar-cadastro#ticket=x.y%2Fz",
        )
