import http.client
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from vinylpi.airplay import AirPlaySession
from vinylpi.casting import Device
from vinylpi.player_artwork import fetch_artwork


class ArtworkTests(unittest.TestCase):
    def test_arbitrary_origins_are_rejected_before_network_access(self):
        for url in ('http://is1-ssl.mzstatic.com/a.jpg', 'https://127.0.0.1/a.jpg',
                    'https://evil.example/a.jpg', 'https://is1-ssl.mzstatic.com.evil.example/a.jpg',
                    'https://user@is1-ssl.mzstatic.com/a.jpg'):
            with self.subTest(url=url), patch('socket.getaddrinfo') as lookup, self.assertRaises(ValueError):
                fetch_artwork(url)
            lookup.assert_not_called()

    def test_private_resolution_is_rejected(self):
        with patch('socket.getaddrinfo', return_value=[(None, None, None, None, ('192.168.1.1', 443))]), \
                patch('socket.create_connection') as connect, self.assertRaises(ValueError):
            fetch_artwork('https://is1-ssl.mzstatic.com/cover.jpg')
        connect.assert_not_called()

    def test_image_is_bounded_and_redirects_are_not_followed(self):
        for status, data in ((302, b''), (200, b'not an image'), (200, b'\xff\xd8\xff' + b'x' * 1048576)):
            response = MagicMock(status=status)
            response.read.return_value = data
            with self.subTest(status=status, size=len(data)), \
                    patch('socket.getaddrinfo', return_value=[(None, None, None, None, ('1.1.1.1', 443))]), \
                    patch.object(http.client.HTTPSConnection, 'request'), \
                    patch.object(http.client.HTTPSConnection, 'getresponse', return_value=response), \
                    self.assertRaises(ValueError):
                fetch_artwork('https://is1-ssl.mzstatic.com/cover.jpg')

    def test_download_failure_uses_local_logo_and_metadata_never_reloads_audio(self):
        with tempfile.TemporaryDirectory() as directory:
            fallback = Path(directory) / 'logo.jpg'
            fallback.write_bytes(b'logo')
            session = AirPlaySession('sender', 'decoder', Device('airplay:tv', 'airplay', 'TV', '192.168.1.20'),
                                     {}, 'AB' * 8, fallback_artwork=fallback)
            session.folder = MagicMock(name=directory)
            session.folder.name = directory
            session._send = MagicMock()
            with patch('vinylpi.player_artwork.fetch_artwork', side_effect=OSError('offline')):
                session.update_metadata(dict(title='Artist - Song', artwork='https://is1-ssl.mzstatic.com/a.jpg'))
            command = session._send.call_args.args[0]
            self.assertIn(f'ARTWORKFILE={fallback}\n', command)
            self.assertIn('TITLE=Song\n', command)
            self.assertNotIn('ACTION=START', command)
            self.assertNotIn('ACTION=FLUSH', command)


if __name__ == '__main__':
    unittest.main()
