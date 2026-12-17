"""Bounded artwork downloads from recognition CDNs, with pinned TLS connections."""

from contextlib import closing
import http.client
import ipaddress
import socket
import ssl
from urllib.parse import urlsplit


def fetch_artwork(url):
    parsed = urlsplit(url)
    host = parsed.hostname or ''
    if (parsed.scheme != 'https' or parsed.username or parsed.password or parsed.port not in (None, 443)
            or not any(host.endswith(suffix) for suffix in ('.mzstatic.com', '.shazam.com'))):
        raise ValueError('Unapproved artwork source')
    addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    if not addresses or any(not ipaddress.ip_address(item[4][0]).is_global for item in addresses):
        raise ValueError('Artwork must resolve to a public address')
    address = addresses[0][4][0]

    class Connection(http.client.HTTPSConnection):
        def connect(self):
            connection = socket.create_connection((address, 443), timeout=3)
            try:
                self.sock = self._context.wrap_socket(connection, server_hostname=host)
            except Exception:
                connection.close()
                raise

    with closing(Connection(host, timeout=3, context=ssl.create_default_context())) as connection:
        connection.request('GET', parsed.path + ('?' + parsed.query if parsed.query else ''),
                           headers={'User-Agent': 'VinylPi/0.2', 'Accept': 'image/jpeg,image/png'})
        response = connection.getresponse()
        if response.status != 200:  # Deliberately never follow redirects.
            raise ValueError('Artwork unavailable')
        data = response.read(1024 * 1024 + 1)
    if len(data) > 1024 * 1024 or not data.startswith((b'\xff\xd8\xff', b'\x89PNG\r\n\x1a\n')):
        raise ValueError('Unsupported artwork')
    return data
