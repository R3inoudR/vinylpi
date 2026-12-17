"""Local HTTP integration only: fake audio, no Pi or external service."""
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from vinylpi.config import Config
from vinylpi.metadata import META_INTERVAL, save_metadata
from vinylpi.proxy import ProxyServer


class FakeIcecast(BaseHTTPRequestHandler):
    requests = []

    def log_message(self, *_args):
        pass

    def do_GET(self):
        self.requests.append(self.headers.get("Icy-MetaData"))
        self.send_response(200)
        self.send_header("Content-Type", "audio/mpeg")
        self.end_headers()
        self.wfile.write(b"a" * META_INTERVAL + b"b" * META_INTERVAL + b"tail")


class ProxyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.path = Path(cls.temp.name) / "metadata.json"
        cls.upstream = ThreadingHTTPServer(("127.0.0.1", 0), FakeIcecast)
        # Config production ports remain validated separately; ephemeral ports are test fixtures.
        config = Config(icecast_port=cls.upstream.server_port, bitrate=256)
        cls.proxy = ProxyServer(("127.0.0.1", 0), config, cls.path)
        cls.url = f"http://127.0.0.1:{cls.proxy.server_port}"
        cls.threads = []
        for server in (cls.upstream, cls.proxy):
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            cls.threads.append(thread)

    @classmethod
    def tearDownClass(cls):
        for server in (cls.proxy, cls.upstream):
            server.shutdown()
            server.server_close()
        for thread in cls.threads:
            thread.join(timeout=5)
        cls.temp.cleanup()

    def test_metadata_and_head(self):
        save_metadata("Artist - Song", "https://example.org/cover", self.path)
        with urllib.request.urlopen(self.url + "/metadata", timeout=5) as response:
            self.assertEqual(json.load(response)["title"], "Artist - Song")
        req = urllib.request.Request(self.url + "/metadata", method="HEAD")
        with urllib.request.urlopen(req, timeout=5) as response:
            self.assertEqual(response.read(), b"")
            self.assertGreater(int(response.headers["Content-Length"]), 0)
        with self.assertRaises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(self.url + "/unknown", timeout=5)
        self.assertEqual(error.exception.code, 404)

    def test_stream_without_icy_is_byte_identical(self):
        with urllib.request.urlopen(self.url + "/vinyl.mp3", timeout=5) as response:
            self.assertEqual(response.headers.get("icy-br"), "256")
            self.assertIsNone(response.headers.get("icy-metaint"))
            self.assertEqual(response.read(), b"a" * META_INTERVAL + b"b" * META_INTERVAL + b"tail")

    def test_icy_title_and_artwork_exact_offsets(self):
        save_metadata("Live song", "https://example.org/art.jpg", self.path)
        req = urllib.request.Request(self.url + "/vinyl.mp3", headers={"Icy-MetaData": "1"})
        with urllib.request.urlopen(req, timeout=5) as response:
            self.assertEqual(int(response.headers["icy-metaint"]), META_INTERVAL)
            for byte in (b"a", b"b"):
                self.assertEqual(response.read(META_INTERVAL), byte * META_INTERVAL)
                size = response.read(1)[0] * 16
                payload = response.read(size)
                self.assertIn(b"StreamTitle='Live song';", payload)
                self.assertIn(b"StreamUrl='https://example.org/art.jpg';", payload)
            self.assertEqual(response.read(), b"tail")
        self.assertEqual(FakeIcecast.requests[-1], "0")

    def test_stale_metadata_and_upstream_down(self):
        save_metadata("Old title", path=self.path, now=1)
        with urllib.request.urlopen(self.url + "/metadata", timeout=5) as response:
            self.assertEqual(json.load(response), {"title": "Turntable", "artwork": ""})
        from unittest.mock import patch
        # Patch only upstream open; use http.client for the listener request.
        import http.client
        with patch("vinylpi.proxy.urllib.request.urlopen", side_effect=OSError("offline")):
            client = http.client.HTTPConnection("127.0.0.1", self.proxy.server_port, timeout=5)
            client.request("GET", "/vinyl.mp3")
            self.assertEqual(client.getresponse().status, 502)
            client.close()


if __name__ == "__main__":
    unittest.main()
