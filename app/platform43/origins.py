"""Allow the deployed portal and one explicitly configured private lab origin."""

from ipaddress import ip_address
from os import getenv
from urllib.parse import urlsplit


def browser_origins():
    origins = ["https://jack28-08.github.io", "http://localhost:5500"]
    origin = getenv("NODE01_LAB_ORIGIN", "")
    try:
        url = urlsplit(origin)
        host = ip_address(url.hostname or "")
        canonical = f"{url.scheme}://{url.netloc}"
        if origin == canonical and url.port and url.username is None and host.version == 4 and (
                (host.is_loopback and url.scheme in {"http", "https"}) or
                (host.is_private and url.scheme == "https")):
            origins.append(origin)
    except ValueError:
        pass
    return origins
