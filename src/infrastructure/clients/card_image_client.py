"""
@module: card image client
"""

from urllib.parse import urljoin

import requests

from infrastructure.clients.safe_url import https_host

# Short: the download runs after the response, but a slow CDN must not hold a
# worker for long.
REQUEST_TIMEOUT_SECONDS = 5
MAX_BYTES = 1024 * 1024
MAX_REDIRECTS = 3
# The image CDN of Scryfall answers 400 to the default User-Agent of requests.
USER_AGENT = "BattleZone/1.0 (battlezone.net.br)"
_CHUNK_BYTES = 64 * 1024


class CardImageRefused(Exception):
    """The address, a redirect or the body was refused before being stored."""


def _require_host(url: str, host: str) -> None:
    """Refuse anything but a safe https address of the expected host.

    The host is read the way requests will connect, not the way `urlsplit`
    reads it: the two disagree on `https://evil.com\\@cards.scryfall.io/`.

    Raises:
        CardImageRefused: another scheme, host or port, or a character that
            makes the parsers disagree
    """
    if https_host(url) != host:
        raise CardImageRefused(f"Refused to download {url!r}: only https://{host} is allowed.")


class CardImageClient:
    """Downloads the picture of a card from the CDN of its game.

    Only from the one host the caller allows, by https, following a redirect
    only while it stays on that host, and never past 1 MB: the address comes
    from a card API, and none of them is trusted with a free fetch from the
    server.
    """

    def download(self, url: str, *, host: str) -> bytes:
        """Download one image

        Args:
            url (str): image address the card API answered
            host (str): the only host the address and its redirects may name
        Returns:
            bytes: the body, 1 MB at most
        Raises:
            CardImageRefused: the address or a redirect leaves the host, too
                many redirects, or the body is over the limit
            requests.RequestException: the CDN is unreachable or failed
        """
        for _ in range(MAX_REDIRECTS + 1):
            _require_host(url, host)

            with requests.get(
                url,
                headers={"User-Agent": USER_AGENT},
                timeout=REQUEST_TIMEOUT_SECONDS,
                allow_redirects=False,
                stream=True,
            ) as response:
                if response.is_redirect:
                    url = urljoin(url, response.headers["location"])
                    continue

                response.raise_for_status()

                return self._read_capped(response)

        raise CardImageRefused(f"Refused to download {url}: too many redirects.")

    @staticmethod
    def _read_capped(response: requests.Response) -> bytes:
        """Read the body, giving up as soon as it passes the limit.

        Raises:
            CardImageRefused: the body is over 1 MB
        """
        if int(response.headers.get("content-length") or 0) > MAX_BYTES:
            raise CardImageRefused("Refused an image over 1 MB.")

        body = bytearray()

        for chunk in response.iter_content(_CHUNK_BYTES):
            body.extend(chunk)

            # Content-Length can lie or be missing: the count is what holds.
            if len(body) > MAX_BYTES:
                raise CardImageRefused("Refused an image over 1 MB.")

        return bytes(body)
