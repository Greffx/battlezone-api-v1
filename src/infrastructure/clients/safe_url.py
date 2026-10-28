"""
@module: safe url

The one rule for an image address the server reads or downloads: https, on
the default port, with the host checked by the very parser requests connects
with.
"""

from typing import Any, Optional

import requests
from urllib3.util import parse_url

# Characters that make two URL parsers disagree on the host: `urlsplit` reads
# `https://evil.com\@cards.scryfall.io/` as cards.scryfall.io, requests
# connects to evil.com. None of them is in an address a card API answers.
_FORBIDDEN = frozenset("\\@ ")


def https_host(url: Any) -> Optional[str]:
    """The host requests would connect to, when the address is a safe https one.

    Args:
        url (Any): address as it came
    Returns:
        Optional[str]: host in lower case; None for anything that is not a str,
            carries `\\`, `@`, a space or a control character, is not https,
            names a port other than 443, or has no host
    """
    if not isinstance(url, str) or any(
        char in _FORBIDDEN or ord(char) < 32 or ord(char) == 127 for char in url
    ):
        return None

    try:
        # The URL requests itself will send, read by the parser of urllib3,
        # which is the one that opens the connection.
        parsed = parse_url(requests.Request("GET", url).prepare().url)
    except (requests.RequestException, ValueError):
        return None

    if parsed.scheme != "https" or not parsed.host or parsed.port not in (None, 443):
        return None

    return parsed.host.lower()
