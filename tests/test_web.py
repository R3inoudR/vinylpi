import http.client
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from vinylpi.web_config import (
    DEFAULTS,
    env_bytes,
    validate_settings,
    affected_services,
    read_env,
    retention_bytes,
)
from vinylpi.web_control import Controller, FILES
from vinylpi.web_server import BrowserSessions, WebServer


class SettingsTests(unittest.TestCase):
    def test_validation_rejects_unsafe_and_ambiguous_input(self):
        self.assertEqual(validate_settings(dict(DEFAULTS)), DEFAULTS)
        for changes in (
            {"port": True},
            {"port": 80},
            {"webport": 8000},
            {"mount": "../secret.mp3"},
            {"mount": "a.mp3?x"},
            {"base": "https://user:pass@example.org"},
            {"base": "http://example.org/path"},
            {"channels": "8"},
            {"rate": "96000"},
            {"interval": 1},
            {"unknown": 42},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                validate_settings({**DEFAULTS, **changes})

    def test_environment_roundtrip_is_literal(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings"
            expected = {"ICECAST_PASSWORD": 'spaces "quotes" \\ slash $() `cmd`', "MP3_BITRATE_KBPS": "320"}
            path.write_bytes(env_bytes(expected))
            self.assertEqual(read_env(path), expected)

    def test_restart_scope(self):
        self.assertEqual(affected_services(DEFAULTS, {**DEFAULTS, "webport": 8081}), ["web"])
        self.assertEqual(affected_services(DEFAULTS, {**DEFAULTS, "base": "http://example.org"}), [])
        self.assertEqual(affected_services(DEFAULTS, {**DEFAULTS, "interval": 60}), ["recognition", "proxy"])
        self.assertEqual(affected_services(DEFAULTS, {**DEFAULTS, "logdays": 14}), ["journal"])

    def test_retention_is_bounded_and_namespace_specific(self):
        self.assertIn(b"MaxRetentionSec=7day", retention_bytes(7))
        self.assertNotIn(b"SystemMaxUse=", retention_bytes(30))
        self.assertIn(b"SystemMaxUse=65536", retention_bytes(30, 65536))
        self.assertIn(b"SystemMaxUse=16777216", retention_bytes(30, 16777216))
        for size in (-1, 1, True, 1073741825):
            with self.assertRaises(ValueError):
                retention_bytes(30, size)
        for value in (-1, 3651, True, "7"):
            with self.assertRaises(ValueError):
                retention_bytes(value)


class TransactionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "config"
        self.root.mkdir()
        self.state = Path(self.tmp.name) / "state"
        content = {
            "vinylpi.env": env_bytes({"ICECAST_PASSWORD": "test-only-password"}),
            "proxy.env": env_bytes({}),
            "icecast.xml": b"<icecast><listen-socket><port>8000</port><bind-address>127.0.0.1</bind-address></listen-socket></icecast>",
            "web.json": b'{"port":8080,"instance_id":"test-instance"}',
            "install.json": b"{}",
            "tls-cert.pem": b"test-only certificate",
            "tls-key.pem": b"test-only key",
            "journal-retention.conf": retention_bytes(7),
        }
        for name, data in content.items():
            (self.root / name).write_bytes(data)
        self.original = content
        self.commands = []
        self.services = lambda: {
            key: {"ActiveState": "active", "MainPID": "10"}
            for key in ["web", "stream", "proxy", "recognition", "icecast"]
        }
        self.control = Controller(
            self.root,
            self.state,
            runner=lambda args, **kw: self.commands.append(args),
            services=self.services,
            start_threads=False,
        )
        self.owner = "a" * 32

    def begin(self):
        with patch.object(self.control, "port_available"):
            return self.control.apply({**DEFAULTS, "webport": 8081}, self.owner)

    def test_adding_https_preserves_current_http_without_manual_confirmation(self):
        with patch.object(self.control, "port_available"), patch("vinylpi.web_control.validate_pair"):
            trial = self.control.apply(
                {**DEFAULTS, "https_enabled": True},
                self.owner,
                receiving_port=8080,
                receiving_scheme="http",
                receiving_host="127.0.0.1",
            )
        self.assertFalse(trial["web_changed"])
        self.assertIn("web", trial["affected"])

    def test_dns_handoff_is_one_use_and_bound_to_target_origin(self):
        values = {**DEFAULTS, "https_enabled": True, "https_host": "new.example.test"}
        with patch.object(self.control, "port_available"), patch("vinylpi.web_control.validate_pair"):
            trial = self.control.apply(
                values,
                self.owner,
                receiving_port=8443,
                receiving_scheme="https",
                receiving_host="old.example.test",
            )
        self.control.pending["phase"] = "waiting"
        self.assertTrue(trial["web_changed"])
        self.assertNotIn("handoff", self.control.trial())
        request = dict(
            op="claim",
            id=trial["id"],
            token=trial["handoff"],
            owner="b" * 32,
            receiving_scheme="https",
            receiving_port=8443,
            receiving_host="wrong.example.test",
        )
        with self.assertRaises(ValueError):
            self.control.dispatch(request)
        request["receiving_host"] = "new.example.test"
        self.assertTrue(self.control.dispatch(request)["can_manage"])
        with self.assertRaises(ValueError):
            self.control.dispatch(request)
        with patch.object(self.control, "healthy", return_value=True):
            self.assertEqual(
                self.control.confirm(trial["id"], "b" * 32, 8443, "https", "new.example.test")["phase"],
                "accepted",
            )

    def test_old_port_and_other_session_cannot_confirm(self):
        trial = self.begin()
        self.control.pending["phase"] = "waiting"
        with patch.object(self.control, "healthy", return_value=True):
            for owner, port in [(self.owner, 8080), ("b" * 32, 8081)]:
                with self.assertRaises(ValueError):
                    self.control.confirm(trial["id"], owner, port)
            self.assertEqual(self.control.confirm(trial["id"], self.owner, 8081)["phase"], "accepted")

    def test_expired_trial_cannot_be_confirmed(self):
        trial = self.begin()
        self.control.pending.update(phase="waiting", expires_mono=time.monotonic() - 1)
        with self.assertRaises(ValueError):
            self.control.confirm(trial["id"], self.owner, 8081)

    def test_unhealthy_trial_cannot_be_kept(self):
        trial = self.begin()
        self.control.pending["phase"] = "waiting"
        with patch.object(self.control, "healthy", return_value=False), self.assertRaises(ValueError):
            self.control.confirm(trial["id"], self.owner, 8081)

    def test_rollback_restores_every_private_file(self):
        self.begin()
        for name in FILES:
            (self.root / name).write_bytes(b"changed")
        self.control.rollback(restart=False)
        for name in FILES:
            self.assertEqual((self.root / name).read_bytes(), self.original[name])

    def test_broker_restart_recovers_unconfirmed_change(self):
        self.begin()
        (self.root / "web.json").write_text('{"port":8081}')
        recovered = Controller(
            self.root, self.state, runner=lambda *_: None, services=self.services, start_threads=False
        )
        self.assertEqual(recovered.pending["phase"], "reverted")
        self.assertEqual((self.root / "web.json").read_bytes(), self.original["web.json"])

    def test_completed_rollback_does_not_trigger_recovery_on_every_start(self):
        self.begin()
        self.control.rollback(restart=False)
        recovered=Controller(self.root,self.state,runner=lambda *_:None,services=self.services,start_threads=False)
        self.assertFalse(recovered.recovered_pending)

    def test_service_and_operation_allowlist(self):
        for request in [
            dict(op="shell"),
            dict(op="action", action="restart-service", service="ssh"),
            dict(op="action", action="execute"),
            dict(op="logs", service="../../etc/shadow"),
        ]:
            with self.assertRaises(ValueError):
                self.control.dispatch(request)
        self.assertFalse(self.commands)

    def test_pending_change_blocks_second_change_and_power_action(self):
        self.begin()
        with self.assertRaises(ValueError):
            self.begin()
        with self.assertRaises(ValueError):
            self.control.action_request("reboot", None)

    def test_log_clear_is_namespace_only_and_hides_legacy_history(self):
        self.control.clear_logs()
        self.assertEqual(
            self.commands,
            [
                ["journalctl", "--namespace=vinylpi", "--rotate"],
                ["journalctl", "--namespace=vinylpi", "--vacuum-time=1us"],
            ],
        )
        self.assertTrue((self.state / "log-clear.json").is_file())

    def test_zero_retention_has_no_age_filter(self):
        web = json.loads((self.root / "web.json").read_text())
        web["logdays"] = 0
        (self.root / "web.json").write_text(json.dumps(web))
        calls = []
        self.control.run = lambda args: calls.append(args) or b""
        self.control.logs("proxy")
        self.assertNotIn("--since", calls[0])

    def test_current_pid_is_not_accepted_as_restart_success(self):
        self.assertFalse(self.control.healthy(["web"], {"web": "10"}))

    def test_log_severity_and_legacy_python_prefixes(self):
        rows = [
            dict(
                MESSAGE=message,
                PRIORITY=str(priority),
                __REALTIME_TIMESTAMP=str(1795780000000000 + index),
                _SYSTEMD_UNIT="vinylproxy.service",
            )
            for index, (message, priority) in enumerate(
                [
                    ("normal status", 6),
                    ("WARNING: old style warning", 6),
                    ("real error", 3),
                    ("debug detail", 7),
                ]
            )
        ]
        calls = []

        def runner(args, **_kwargs):
            calls.append(args)
            return "\n".join(json.dumps(row) for row in rows).encode()

        self.control.run = runner
        lines = self.control.logs(["proxy"], ["warning", "error"])["lines"]
        self.assertEqual([row["level"] for row in lines], ["WARNING", "ERROR"])
        self.assertEqual(lines[0]["message"], "old style warning")
        self.assertIn("--namespace=*", calls[0])
        self.assertIn("30 days ago", calls[0])
        self.assertEqual(len(self.control.logs("proxy", "debug")["lines"]), 1)
        self.assertEqual(len(self.control.logs("proxy", ["warning"])["lines"]), 1)
        self.assertEqual(self.control.logs([], ["info"])["lines"], [])
        self.assertEqual(self.control.logs(["proxy"], [])["lines"], [])
        with self.assertRaises(ValueError):
            self.control.logs("proxy", "arbitrary-command")

    def test_watchdog_restores_without_any_browser_request(self):
        self.begin()
        (self.root / "web.json").write_text('{"port":8081}')
        self.control.pending["expires_mono"] = time.monotonic() - 1
        restart_requested = threading.Event()
        original_run = self.control.run
        expected_restart = ["systemctl", "--no-block", "restart", "vinylpi-web.service"]

        def runner(args, **kwargs):
            result = original_run(args, **kwargs)
            if args == expected_restart:
                restart_requested.set()
            return result

        self.control.run = runner
        worker = threading.Thread(target=self.control.watch, daemon=True)
        worker.start()
        try:
            self.assertTrue(restart_requested.wait(3), "Watchdog did not request service recovery")
            self.assertEqual(self.control.pending["phase"], "reverted")
            self.assertEqual((self.root / "web.json").read_bytes(), self.original["web.json"])
            self.assertIn(["systemctl", "--no-block", "restart", "vinylpi-web.service"], self.commands)
        finally:
            self.control.stop.set()
            worker.join(2)

    def test_apply_updates_resolved_capture_and_mount(self):
        values = {**DEFAULTS, "rate": "48000", "channels": "1", "mount": "record.mp3"}
        with patch.object(self.control, "port_available"):
            trial = self.control.apply(values, self.owner)
        _, config, web = self.control.config()
        with (
            patch.object(self.control, "_probe", return_value=(48000, 1)),
            patch("vinylpi.web_control.time.sleep"),
        ):
            self.control._apply(trial["id"], values, config, web)
        env = read_env(self.root / "vinylpi.env")
        self.assertEqual(
            (env["CAPTURE_RATE"], env["CAPTURE_CHANNELS"], env["STREAM_MOUNT"]), ("48000", "1", "record.mp3")
        )
        self.assertEqual(env["ICECAST_PASSWORD"], "test-only-password")


class HttpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)
        (self.path / "index.html").write_text("<h1>VinylPi</h1>")
        sessions = BrowserSessions(self.path / "browser-sessions.json")

        self.broker_requests = []

        def broker(req):
            self.broker_requests.append(req)
            if req["op"] == "snapshot":
                return dict(
                    settings=dict(DEFAULTS),
                    resolved=dict(rate=44100, channels=2),
                    services={},
                    instance_id="test",
                    boot_id="test",
                    trial=None,
                    controls_available=True,
                )
            if req["op"] == "logs":
                return dict(
                    lines=[
                        dict(
                            timestamp="2026-01-01",
                            level="INFO",
                            service="proxy",
                            message="full line " + ("x" * 10000),
                        )
                    ]
                )
            return dict(ok=True)

        self.server = WebServer(("127.0.0.1", 0), self.path, sessions=sessions, broker=broker)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop)
        self.host = "127.0.0.1:" + str(self.server.server_port)
        self.cookie = ""
        self.csrf = ""

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def request(self, path, body=None, **headers):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=4)
        hdr = {
            "Host": self.host,
            "Origin": "http://" + self.host,
            "Content-Type": "application/json",
            **({"Cookie": self.cookie} if self.cookie else {}),
            **({"X-VinylPi-CSRF": self.csrf} if self.csrf else {}),
            **headers,
        }
        conn.request(
            "POST" if body is not None else "GET", path, json.dumps(body) if body is not None else None, hdr
        )
        response = conn.getresponse()
        data = response.read()
        result = (response.status, dict(response.getheaders()), data)
        conn.close()
        return result

    def initialise(self):
        status, headers, body = self.request("/api/session")
        self.assertEqual(status, 200)
        self.cookie = headers["Set-Cookie"].split(";")[0]
        self.csrf = json.loads(body)["csrf"]

    def test_logs_public_and_mutations_require_browser_token(self):
        self.assertEqual(self.request("/api/logs")[0], 200)
        self.assertEqual(self.request("/api/action", {"action": "reboot"})[0], 403)
        self.initialise()
        self.assertEqual(self.request("/api/action", {"action": "reboot"})[0], 200)
        self.assertEqual(self.request("/api/settings", {"settings": dict(DEFAULTS)})[0], 200)

    def test_csrf_and_host_checks(self):
        self.initialise()
        self.assertEqual(self.request("/api/action", {}, Origin="http://evil.example")[0], 403)
        self.assertEqual(self.request("/api/action", {}, **{"X-VinylPi-CSRF": "wrong"})[0], 403)
        self.assertEqual(self.request("/", Host="evil.example:" + str(self.server.server_port))[0], 421)

    def test_reverse_proxy_hostname_is_accepted_only_when_configured(self):
        self.assertEqual(self.request("/api/health", Host="vinylpi.example.net")[0], 421)
        self.server.proxy_host = "vinylpi.example.net"
        for host in ("vinylpi.example.net", "vinylpi.example.net:443", "VinylPi.Example.Net"):
            self.assertEqual(self.request("/api/health", Host=host)[0], 200, host)
        for host in ("vinylpi.example.net:8443", "evil.example", "user@vinylpi.example.net"):
            self.assertEqual(self.request("/api/health", Host=host)[0], 421, host)
        self.initialise()
        proxied = dict(Host="vinylpi.example.net")
        self.assertEqual(self.request("/api/action", {"action": "reboot"}, Origin="https://vinylpi.example.net", **proxied)[0], 200)
        self.assertEqual(self.request("/api/action", {"action": "reboot"}, Origin="https://evil.example", **proxied)[0], 403)
        self.assertEqual(self.request("/api/action", {"action": "reboot"}, Origin="https://vinylpi.example.net")[0], 403)

    def test_proxy_hostname_setting_is_validated(self):
        self.assertEqual(validate_settings({**DEFAULTS, "proxy_host": " VinylPi.Example.Net. "})["proxy_host"], "vinylpi.example.net")
        for bad in ("https://vinylpi.example.net", "vinylpi.example.net:443", "vinylpi.example.net/x", 5):
            with self.assertRaises(ValueError):
                validate_settings({**DEFAULTS, "proxy_host": bad})

    def test_download_preserves_full_lines_without_login(self):
        self.initialise()
        status, headers, body = self.request("/api/logs?download=1")
        self.assertEqual(status, 200)
        self.assertIn("attachment", headers["Content-Disposition"])
        self.assertIn(b"x" * 10000, body)

    def test_log_multiselect_is_preserved_for_view_and_download(self):
        query = "service=proxy&service=recognition&severity=warning&severity=error"
        for suffix in ("", "&download=1"):
            self.assertEqual(self.request("/api/logs?" + query + suffix)[0], 200)
            req = self.broker_requests[-1]
            self.assertEqual(req["service"], ["proxy", "recognition"])
            self.assertEqual(req["severity"], ["warning", "error"])

    def test_sessions_survive_web_restart(self):
        self.initialise()
        sessions = BrowserSessions(self.path / "browser-sessions.json")
        self.assertIsNotNone(sessions.session(self.cookie))

    def test_no_login_endpoints_or_credentials(self):
        self.assertEqual(self.request("/api/login", {})[0], 404)
        self.assertEqual(self.request("/api/logout", {})[0], 404)

    def test_browser_token_is_persistent_and_cannot_be_forged(self):
        self.initialise()
        self.assertEqual(self.request("/api/action", {}, Cookie="vinylpi_browser=forged")[0], 403)
        current = self.cookie
        self.initialise()
        self.assertEqual(self.cookie, current)

    def test_path_traversal_and_security_headers(self):
        self.assertEqual(self.request("/%2e%2e/sensitive")[0], 404)
        status, headers, _ = self.request("/")
        self.assertEqual(status, 200)
        self.assertEqual(headers["X-Frame-Options"], "DENY")
        self.assertIn("script-src 'self'", headers["Content-Security-Policy"])

    def test_playback_reads_and_playlist_use_shared_audio_origin(self):
        status, _, body = self.request('/api/playback')
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)['stream_url'], 'http://127.0.0.1:8001/vinyl.mp3')
        status, headers, body = self.request('/api/playback/playlist')
        self.assertEqual(status, 200)
        self.assertIn('VinylPi.m3u', headers['Content-Disposition'])
        self.assertIn(b'#EXTM3U', body)

    def test_shared_audio_links_follow_device_hostname_without_enabling_audio_tls(self):
        from unittest.mock import patch
        settings = {**DEFAULTS, 'https_host':'vinylpi.example.test', 'https_enabled':True}
        with patch.object(self.server, 'snapshot', return_value=dict(settings=settings)):
            status, _, body = self.request('/api/playback')
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body)['stream_url'], 'http://vinylpi.example.test:8001/vinyl.mp3')
            status, _, body = self.request('/api/playback/playlist')
            self.assertEqual(status, 200)
            self.assertIn(b'http://vinylpi.example.test:8001/vinyl.mp3', body)
            settings['base'] = 'https://audio.example.test:9443'
            self.assertIn(b'https://audio.example.test:9443/vinyl.mp3', self.request('/api/playback/playlist')[2])

    def test_playback_controls_use_csrf_and_cannot_reach_root_broker(self):
        class Playback:
            def command(self, body):
                if body.get('action') != 'discover':
                    raise ValueError('Unsupported playback action')
                return dict(busy=True)
        self.server.playback = Playback()
        self.assertEqual(self.request('/api/playback', dict(action='discover'))[0], 403)
        self.initialise()
        self.assertEqual(self.request('/api/playback', dict(action='discover'), Origin='http://evil.example')[0], 403)
        self.assertEqual(self.request('/api/playback', dict(action='discover'))[0], 200)
        self.assertEqual(self.request('/api/playback', dict(action='reboot'))[0], 400)


if __name__ == "__main__":
    unittest.main()
