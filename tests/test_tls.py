import http.client
import json
import os
import shutil
import ssl
import datetime
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from vinylpi.web_config import DEFAULTS, validate_settings
from vinylpi.web_server import BrowserSessions, WebServer
from vinylpi.web_tls import ensure_certificate, validate_pair

OPENSSL = shutil.which("openssl") or (
    "C:/Program Files/Git/usr/bin/openssl.exe"
    if Path("C:/Program Files/Git/usr/bin/openssl.exe").exists()
    else None
)


class ListenerSettingsTests(unittest.TestCase):
    def test_independent_listeners_and_ports(self):
        for http_enabled, https_enabled in [(True, False), (False, True), (True, True)]:
            self.assertEqual(
                validate_settings({**DEFAULTS, "http_enabled": http_enabled, "https_enabled": https_enabled})[
                    "https_enabled"
                ],
                https_enabled,
            )
        for changes in (
            {"http_enabled": False, "https_enabled": False},
            {"http_enabled": 1},
            {"https_enabled": "yes"},
            {"httpsport": 8080},
            {"httpsport": 443},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                validate_settings({**DEFAULTS, **changes})


@unittest.skipUnless(OPENSSL, "OpenSSL required for real certificate and TLS tests")
class TlsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.folder = Path(cls.tmp.name)
        cls.env = patch.dict(os.environ, PATH=str(Path(OPENSSL).parent) + os.pathsep + os.environ["PATH"])
        cls.env.start()
        ensure_certificate(cls.folder)
        cls.cert = (cls.folder / "tls-cert.pem").read_text()
        cls.key = (cls.folder / "tls-key.pem").read_text()

    @classmethod
    def tearDownClass(cls):
        cls.env.stop()
        cls.tmp.cleanup()

    def test_tls_handshake_warnings_are_rate_limited(self):
        server = WebServer(("127.0.0.1", 0), self.folder)
        try:
            with patch("vinylpi.web_server.LOG.warning") as warning, patch(
                "vinylpi.web_server.time.monotonic", return_value=0.0
            ) as clock:
                for elapsed, expected in [(0.0, 1), (0.0, 1), (59.9, 1), (60.0, 2), (60.1, 2)]:
                    clock.return_value = elapsed
                    try:
                        raise ssl.SSLError("untrusted client")
                    except ssl.SSLError:
                        server.handle_error(None, None)
                    self.assertEqual(warning.call_count, expected)
        finally:
            server.server_close()

    def test_real_key_pair_and_chain(self):
        info = validate_pair(self.cert, self.key)
        self.assertEqual(len(info["fingerprint"]), 64)
        self.assertEqual(validate_pair(self.cert + self.cert, self.key)["fingerprint"], info["fingerprint"])

    def test_expired_certificate_is_rejected(self):
        original = datetime.datetime

        class Future(original):
            @classmethod
            def now(cls, tz=None):
                return original.now(tz) + datetime.timedelta(days=366)

        with patch("vinylpi.web_tls.datetime.datetime", Future):
            with self.assertRaisesRegex(ValueError, "expired"):
                validate_pair(self.cert, self.key)

    def test_hostname_must_match_certificate_san(self):
        validate_pair(self.cert, self.key, "localhost")
        validate_pair(self.cert, self.key, "127.0.0.1")
        with self.assertRaisesRegex(ValueError, "SAN"):
            validate_pair(self.cert, self.key, "wrong.example.test")

    def test_mismatched_malformed_encrypted_and_oversize(self):
        with tempfile.TemporaryDirectory() as folder:
            ensure_certificate(folder)
            other = (Path(folder) / "tls-key.pem").read_text()
        for cert, key in [
            (self.cert, other),
            ("invalid", self.key),
            (self.cert, "ENCRYPTED KEY"),
            ("x" * 65537, self.key),
        ]:
            with self.assertRaises(ValueError):
                validate_pair(cert, key)

    def test_tls_http_and_https_share_identity_and_enforce_scheme(self):
        sessions = BrowserSessions()

        def broker(req):
            return {"ok": True}

        plain = WebServer(("127.0.0.1", 0), self.folder, sessions=sessions, broker=broker)
        https = WebServer(("127.0.0.1", 0), self.folder, sessions=sessions, broker=broker)
        https.scheme = "https"
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(self.folder / "tls-cert.pem", self.folder / "tls-key.pem")
        https.socket = context.wrap_socket(https.socket, server_side=True, do_handshake_on_connect=False)
        threads = []
        try:
            for server in (plain, https):
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                threads.append(thread)
            conn = http.client.HTTPConnection("127.0.0.1", plain.server_port, timeout=5)
            conn.request("GET", "/api/session")
            response = conn.getresponse()
            cookie = response.getheader("Set-Cookie").split(";")[0]
            csrf = json.loads(response.read())["csrf"]
            conn.close()
            trusted = ssl.create_default_context(cafile=str(self.folder / "tls-cert.pem"))
            conn = http.client.HTTPSConnection("127.0.0.1", https.server_port, context=trusted, timeout=5)
            conn.request("GET", "/api/session", headers={"Cookie": cookie})
            response = conn.getresponse()
            self.assertEqual(json.loads(response.read())["csrf"], csrf)
            for scheme, expected in [("http", 403), ("https", 200)]:
                conn.request(
                    "POST",
                    "/api/action",
                    "{}",
                    {
                        "Cookie": cookie,
                        "X-VinylPi-CSRF": csrf,
                        "Origin": f"{scheme}://127.0.0.1:{https.server_port}",
                        "Content-Type": "application/json",
                    },
                )
                response = conn.getresponse()
                response.read()
                self.assertEqual(response.status, expected)
            conn.close()
        finally:
            for server in (plain, https):
                server.shutdown()
                server.server_close()
            for thread in threads:
                thread.join()

    def test_certificate_transaction_is_private_and_rolls_back(self):
        from test_web import TransactionTests

        fixture = TransactionTests()
        fixture.setUp()
        try:
            original = dict(fixture.original)
            values = {**DEFAULTS, "http_enabled": True, "https_enabled": True}
            with patch.object(fixture.control, "port_available"):
                trial = fixture.control.apply(
                    values, fixture.owner, {"chain": self.cert, "key": self.key}, 8080, "http"
                )
            public = json.dumps(trial) + json.dumps(fixture.control.pending)
            self.assertNotIn("PRIVATE KEY", public)
            self.assertEqual(trial["new_scheme"], "https")
            fixture.control._apply(
                trial["id"], values, fixture.control.config()[1], fixture.control.config()[2]
            )
            self.assertEqual((fixture.root / "tls-key.pem").read_text(), self.key)
            with patch.object(fixture.control, "healthy", return_value=True):
                with self.assertRaises(ValueError):
                    fixture.control.confirm(trial["id"], fixture.owner, 8443, "http")
            fixture.control.rollback(restart=False)
            for name, content in original.items():
                self.assertEqual((fixture.root / name).read_bytes(), content)
        finally:
            fixture.doCleanups()
