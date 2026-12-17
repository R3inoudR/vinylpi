"""Unprivileged live dashboard. Privileged actions use a peer-checked local broker."""

import argparse
import hashlib
import hmac
import http.cookies
import json
import mimetypes
import logging
import sys
import os
import secrets
import socket
import signal
import ssl
from contextlib import ExitStack
import subprocess
import threading
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .web_config import audio_stream_origin, DEFAULTS, atomic_write
from .activity import ActivityMonitor
from .web_control import call, service_states

LOG = logging.getLogger(__name__)
COOKIE = "vinylpi_browser"


class BrowserSessions:
    """Anonymous CSRF/transaction identity. Every LAN visitor can manage VinylPi."""
    def __init__(self, sessions=None):
        self.path = Path(sessions) if sessions else None
        self.sessions = {}
        self.lock = threading.RLock()
        if self.path and self.path.exists():
            self.sessions = json.loads(self.path.read_text())

    def _save(self):
        self.sessions = {key: value for key, value in self.sessions.items() if value["expires"] > time.time()}
        if self.path:
            atomic_write(self.path, json.dumps(self.sessions).encode())

    def session(self, cookie):
        try:
            values = http.cookies.SimpleCookie(cookie or "")
            sid = values[COOKIE].value if COOKIE in values else ""
        except http.cookies.CookieError:
            return None
        with self.lock:
            value = self.sessions.get(sid)
            return (sid, value) if value and value["expires"] > time.time() else None

    def ensure(self, cookie):
        with self.lock:
            existing = self.session(cookie)
            if existing:
                return existing
            self._save()
            if len(self.sessions) >= 128:
                self.sessions.pop(min(self.sessions, key=lambda key: self.sessions[key]["expires"]))
            sid = secrets.token_hex(32)
            value = dict(csrf=secrets.token_hex(16), expires=time.time()+12*3600)
            self.sessions[sid] = value
            self._save()
            return sid, value


def readonly_snapshot():
    states = service_states()
    return dict(
        settings=dict(DEFAULTS),
        resolved=dict(rate=44100, channels=2),
        services=states,
        action=None,
        trial=None,
        instance_id="readonly",
        boot_id=Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
        controls_available=False,
    )


class WebServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, assets, *, sessions=None, broker=call, readonly=False, snapshot=None):
        self.assets = Path(assets).resolve()
        self.sessions = sessions or BrowserSessions()
        self.broker = broker
        self.scheme = "http"
        self.readonly = readonly
        self.snapshot_source = snapshot or readonly_snapshot
        self.slots = threading.BoundedSemaphore(16)
        self.cache = None
        self.cache_time = 0
        self.cache_lock = threading.Lock()
        self.tls_warning_lock = threading.Lock()
        self.last_tls_warning = None
        self.activity = ActivityMonitor()
        self.playback = None
        super().__init__(address, Handler)

    def handle_error(self, request, client_address):
        error = sys.exc_info()[1]
        if isinstance(error, ssl.SSLError):
            with self.tls_warning_lock:
                now = time.monotonic()
                if self.last_tls_warning is None or now-self.last_tls_warning >= 60:
                    self.last_tls_warning = now
                    LOG.warning('TLS handshake rejected; check the browser certificate trust and HTTPS address')
            return
        if isinstance(error, (ConnectionResetError, BrokenPipeError, TimeoutError)):
            return
        super().handle_error(request, client_address)

    def process_request(self, request, address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.slots.release()

    def snapshot(self):
        with self.cache_lock:
            if self.cache and time.monotonic() - self.cache_time < 0.75:
                return dict(self.cache)
            data = self.snapshot_source() if self.readonly else self.broker(dict(op="snapshot"))
            settings = data["settings"]
            metadata = dict(title="Turntable", artwork="")
            try:
                with urllib.request.urlopen(
                    f"http://127.0.0.1:{settings['port']}/metadata", timeout=2
                ) as response:
                    metadata = json.loads(response.read(16384))
            except (OSError, ValueError):
                pass
            data.update(
                metadata=metadata, now=time.time(), readonly=self.readonly, activity=self.activity.value
            )
            self.cache, self.cache_time = data, time.monotonic()
            return dict(data)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    server_version = "VinylPi"

    def setup(self):
        self.request.settimeout(10)
        super().setup()

    def log_message(self, *_args):
        pass

    def proxied(self):
        """Host header names the configured reverse-proxy hostname on a default port."""
        raw = self.headers.get("Host", "")
        proxy = getattr(self.server, "proxy_host", "")
        if not proxy:
            return False
        parsed = urllib.parse.urlsplit("//" + raw)
        try:
            port = parsed.port
        except ValueError:
            return False
        return (
            parsed.hostname == proxy
            and not parsed.username
            and not parsed.password
            and not parsed.path
            and port in (None, 80, 443)
        )

    def host(self):
        raw = self.headers.get("Host", "")
        if self.proxied():
            return raw
        parsed = urllib.parse.urlsplit("//" + raw)
        try:
            port = parsed.port
        except ValueError:
            return None
        hostname = parsed.hostname
        local = self.connection.getsockname()[0]
        allowed = {
            local,
            "localhost",
            "127.0.0.1",
            "::1",
            socket.gethostname(),
            socket.gethostname() + ".local",
            getattr(self.server, "allowed_hostname", ""),
        }
        if (
            hostname not in allowed
            or parsed.username
            or parsed.password
            or parsed.path
            or port != self.server.server_port
        ):
            return None
        return raw

    def reply(self, status, body=b"", content_type="application/json; charset=utf-8", headers=None):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: https: http:; connect-src 'self' http: https:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
        )
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def error(self, status, text):
        self.reply(status, dict(error=text))

    def session(self):
        return self.server.sessions.session(self.headers.get("Cookie"))

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        if not self.host():
            return self.error(421, "Use this device’s address and current web port")
        url = urllib.parse.urlsplit(self.path)
        query = urllib.parse.parse_qs(url.query)
        session = self.session()
        try:
            if url.path in ('/api/playback', '/api/playback/playlist'):
                settings = self.server.snapshot()['settings']
                hostname = urllib.parse.urlsplit('//' + self.headers['Host']).hostname
                host = '[' + hostname + ']' if ':' in hostname else hostname
                stream = audio_stream_origin(settings, host) + '/' + settings['mount']
                if url.path.endswith('/playlist'):
                    return self.reply(200, ('#EXTM3U\n#EXTINF:-1,VinylPi\n' + stream + '\n').encode(),
                                      'audio/x-mpegurl', {'Content-Disposition': 'attachment; filename="VinylPi.m3u"'})
                data = self.server.playback.refresh() if self.server.playback else dict(
                    protocols=[], devices=[], session=None, busy=False, operation='', error='Device playback is not enabled in this preview.')
                return self.reply(200, {**data, 'stream_url': stream})
            if url.path == '/api/certificate':
                if self.server.readonly:
                    return self.error(503, 'TLS is not configured in this preview')
                certificate = self.server.broker(dict(op='certificate'))
                return self.reply(200, certificate.encode(), 'application/x-pem-file', {'Content-Disposition': 'attachment; filename="VinylPi.crt"'})
            if url.path == "/api/session":
                browser = self.server.sessions.ensure(self.headers.get("Cookie"))
                return self.reply(200, dict(csrf=browser[1]["csrf"]), headers={
                    "Set-Cookie": f"{COOKIE}={browser[0]}; Path=/; HttpOnly; SameSite=Strict; Max-Age=43200"})
            if url.path == "/api/health":
                data = self.server.snapshot()
                trial = data.get("trial")
                headers = {}
                origin = self.headers.get("Origin")
                if trial and origin:
                    other = urllib.parse.urlsplit(origin)
                    mine = urllib.parse.urlsplit("//" + self.headers["Host"])
                    if (
                        other.scheme in ("http", "https")
                        and other.hostname == mine.hostname
                        and (other.scheme, other.port) in ((trial.get("old_scheme", "http"), trial["old_port"]), (trial.get("new_scheme", "http"), trial["new_port"]))
                    ):
                        headers["Access-Control-Allow-Origin"] = origin
                        headers["Vary"] = "Origin"
                return self.reply(
                    200,
                    dict(
                        instance_id=data["instance_id"],
                        boot_id=data["boot_id"],
                        trial_id=trial["id"] if trial else None,
                        port=self.server.server_port,
                    ),
                    headers=headers,
                )
            if url.path == "/api/snapshot":
                data = self.server.snapshot()
                return self.reply(200, data)
            if url.path in ("/api/logs", "/api/trial"):
                if self.server.readonly:
                    return self.error(503, "Device controls are not available in read-only mode")
                owner = hashlib.sha256(session[0].encode()).hexdigest()[:32] if session else None
                if url.path == "/api/trial":
                    return self.reply(200, self.server.broker(dict(op="trial", owner=owner)))
                service = query.get("service", ["all"])
                severity = query.get('severity', ['all'])
                data = self.server.broker(dict(op="logs", service=service, severity=severity))
                if query.get("download") == ["1"]:
                    text = (
                        "\n".join(
                            f"{line['timestamp']} {line['level']:<7} [{line['service']}] {line['message']}"
                            for line in data["lines"]
                        )
                        + "\n"
                    )
                    return self.reply(
                        200,
                        text.encode(),
                        "text/plain; charset=utf-8",
                        {"Content-Disposition": 'attachment; filename="vinylpi-logs.txt"'},
                    )
                return self.reply(200, data)
            if url.path.startswith("/api/"):
                return self.error(404, "Unknown endpoint")
            path = "/index.html" if url.path == "/" else urllib.parse.unquote(url.path)
            file = (self.server.assets / path.lstrip("/")).resolve()
            if not file.is_relative_to(self.server.assets) or not file.is_file():
                return self.error(404, "Not found")
            content_type = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
            if file.suffix in (".html", ".css", ".js", ".svg", ".txt"):
                content_type += "; charset=utf-8"
            return self.reply(200, file.read_bytes(), content_type)
        except ValueError as error:
            self.error(400, str(error))
        except (OSError, subprocess.SubprocessError, KeyError):
            self.error(503, "Device services are temporarily unavailable")

    def do_POST(self):
        host = self.host()
        origin = self.headers.get("Origin", "")
        expected = {self.server.scheme + "://" + host} if host else set()
        if host and self.proxied():
            # The reverse proxy terminates TLS; the browser's origin is the public one.
            expected = {"https://" + host, "http://" + host}
        # Native listener is HTTP; TLS termination must forward to a localhost tunnel.
        if not host or origin not in expected:
            return self.error(403, "Request origin is not allowed")
        if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
            return self.error(415, "Use a JSON request")
        try:
            length = int(self.headers.get("Content-Length", "-1"))
            if not 0 <= length <= 150000:
                return self.error(413, "Request too large")
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise ValueError("Use a JSON object")
        except (ValueError, OSError):
            return self.error(400, "Invalid request")
        try:
            if self.path in ("/api/login", "/api/logout"):
                return self.error(404, "This interface does not use accounts")
            session = self.session()
            if not session:
                return self.error(403, "Reload this page to initialise its request token")
            if not hmac.compare_digest(self.headers.get("X-VinylPi-CSRF", ""), session[1]["csrf"]):
                return self.error(403, "Invalid request token. Reload and try again.")
            if self.server.readonly:
                return self.error(503, "Device controls are not available in read-only mode")
            if self.path == '/api/playback':
                if self.server.playback is None:
                    return self.error(503, 'Device playback is not available')
                return self.reply(200, self.server.playback.command(data))
            owner = hashlib.sha256(session[0].encode()).hexdigest()[:32]
            if self.path == "/api/action":
                req = dict(op="action", action=data.get("action"), service=data.get("service"))
            elif self.path == "/api/settings":
                req = dict(op="apply", settings=data.get("settings"), owner=owner, certificate=data.get("certificate"), receiving_port=self.server.server_port, receiving_scheme=self.server.scheme, receiving_host=urllib.parse.urlsplit("//"+host).hostname)
            elif self.path in ("/api/confirm", "/api/revert", "/api/claim"):
                req = dict(
                    op=self.path.split("/")[-1],
                    id=data.get("id"),
                    token=data.get("token"),
                    owner=owner,
                    receiving_port=self.server.server_port,
                    receiving_scheme=self.server.scheme,
                    receiving_host=urllib.parse.urlsplit("//"+host).hostname,
                )
            else:
                return self.error(404, "Unknown operation")
            self.server.cache_time = 0
            return self.reply(200, self.server.broker(req))
        except TimeoutError as error:
            self.error(429, str(error))
        except ValueError as error:
            self.error(400, str(error))
        except (OSError, RuntimeError, subprocess.SubprocessError):
            self.error(503, "Device controls are unavailable. Complete device setup from SSH.")


def main():
    from .journal_logging import configure
    configure()
    parser = argparse.ArgumentParser()
    parser.add_argument("--read-only", action="store_true")
    parser.add_argument("--port", type=int, default=8082)
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--assets", type=Path, default=Path(__file__).resolve().parents[1] / "web/app")
    args = parser.parse_args()
    sessions = BrowserSessions()
    port, host = args.port, args.host
    if not args.read_only:
        data = call(dict(op="snapshot"))
        port = data["settings"]["webport"]
        state = Path(os.environ.get("STATE_DIRECTORY", "/var/lib/vinylpi-web"))
        sessions = BrowserSessions(state / "browser-sessions.json")
    listeners = [('http', port)] if args.read_only else [
        (scheme, data['settings'][key]) for scheme, key, enabled in
        [('http', 'webport', 'http_enabled'), ('https', 'httpsport', 'https_enabled')]
        if data['settings'][enabled]]
    with ExitStack() as stack:
        servers = []
        for scheme, listen_port in listeners:
            server = stack.enter_context(WebServer((host, listen_port), args.assets, sessions=sessions, readonly=args.read_only))
            server.scheme = scheme
            server.allowed_hostname = "" if args.read_only else data["settings"]["https_host"]
            server.proxy_host = "" if args.read_only else data["settings"]["proxy_host"]
            if scheme == 'https':
                credentials = Path(os.environ['CREDENTIALS_DIRECTORY'])
                context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                context.minimum_version = ssl.TLSVersion.TLSv1_2
                context.load_cert_chain(credentials/'tls-cert', credentials/'tls-key')
                server.socket = context.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)
            servers.append(server)
        monitor = servers[0].activity
        for server in servers:
            server.activity = monitor
            threading.Thread(target=server.serve_forever, daemon=True).start()
            print('VinylPi web interface listening:', server.scheme, server.server_port, flush=True)
        def settings():
            return (readonly_snapshot() if args.read_only else call(dict(op='snapshot')))['settings']
        playback = None
        if not args.read_only and os.environ.get('VINYLPI_PLAYBACK') == '1':
            from .casting import PlaybackManager
            playback = PlaybackManager(settings, lambda: servers[0].snapshot()['metadata'],
                                       state=state / 'playback-devices.json')
            for server in servers:
                server.playback = playback
        threading.Thread(target=monitor.run, args=(settings,), daemon=True).start()
        def stop_sender(*_):
            raise KeyboardInterrupt
        signal.signal(signal.SIGTERM, stop_sender)
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            pass
        finally:
            if playback:
                playback.close()
            monitor.stop.set()
            for server in servers:
                server.shutdown()


if __name__ == "__main__":
    main()
