"""
@module: test_safe_url

The rule of item 36: the host checked is the host requests connects to.
"""

from unittest import TestCase

from infrastructure.clients.safe_url import https_host


class TestHttpsHost(TestCase):
    """Test https_host"""

    def test_a_card_api_address(self):
        """The addresses the card APIs answer are kept, the host in lower case"""
        for url, host in (
            ("https://cards.scryfall.io/normal/front/f/5/f58.jpg?1783903670", "cards.scryfall.io"),
            ("https://images.ygoprodeck.com/images/cards_small/46986414.jpg",
             "images.ygoprodeck.com"),
            ("https://cmsassets.rgpub.io/a.png?accountingTag=RB&w=300&fm=webp",
             "cmsassets.rgpub.io"),
            ("HTTPS://CARDS.Scryfall.io/a.jpg", "cards.scryfall.io"),
            ("https://cards.scryfall.io:443/a.jpg", "cards.scryfall.io"),
        ):
            with self.subTest(url=url):
                self.assertEqual(https_host(url), host)

    def test_the_backslash_of_the_qa_proof(self):
        """urlsplit reads cards.scryfall.io, requests connects to the address
        before the backslash: refused"""
        for url in (
            "https://127.0.0.1:18931\\@cards.scryfall.io/x.jpg",
            "https://evil.com\\@cards.scryfall.io/x.jpg",
            "https://cards.scryfall.io\\x.jpg",
        ):
            with self.subTest(url=url):
                self.assertIsNone(https_host(url))

    def test_an_at_sign_anywhere(self):
        """User info, or an @ in the path, is refused even when the host is right"""
        for url in (
            "https://evil.com@cards.scryfall.io/x.jpg",
            "https://user:pass@cards.scryfall.io/x.jpg",
            "https://cards.scryfall.io/x@y.jpg",
        ):
            with self.subTest(url=url):
                self.assertIsNone(https_host(url))

    def test_spaces_and_control_characters(self):
        """A space, a tab, a line break, a NUL or DEL is refused, even in the path"""
        for char in (" ", "\t", "\n", "\r", "\x00", "\x1f", "\x7f"):
            with self.subTest(char=repr(char)):
                self.assertIsNone(https_host(f"https://cards.scryfall.io/a{char}b.jpg"))

    def test_another_port(self):
        """Only the default port of https"""
        for url in (
            "https://cards.scryfall.io:8443/a.jpg",
            "https://cards.scryfall.io:80/a.jpg",
            "https://cards.scryfall.io:18931/a.jpg",
        ):
            with self.subTest(url=url):
                self.assertIsNone(https_host(url))

    def test_another_scheme_or_no_host(self):
        """http, file, javascript, a bare scheme and garbage are refused"""
        for url in (
            "http://cards.scryfall.io/a.jpg",
            "file:///etc/passwd",
            "javascript:alert(1)",
            "https://",
            "https://[broken",
            "",
            None,
            42,
        ):
            with self.subTest(url=url):
                self.assertIsNone(https_host(url))

    def test_the_host_is_the_one_connected_to(self):
        """Without any forbidden character, the host is read by the parser
        requests uses: the host of another site is that site"""
        self.assertEqual(https_host("https://evil.example/cards.scryfall.io/a.jpg"), "evil.example")
        self.assertEqual(https_host("https://cards.scryfall.io.evil.example/a.jpg"),
                         "cards.scryfall.io.evil.example")
