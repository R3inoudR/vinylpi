"""MP3 passthrough with current ICY title and artwork; no re-encoding."""
import json
import logging
import socket
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from .config import Config
from .metadata import META_INTERVAL, READER_PATH, load_metadata, relay_audio

LOG = logging.getLogger(__name__)


class ProxyServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, config, metadata_path=READER_PATH):
        self.config = config
        self.metadata_path = metadata_path
        # Bound all connections, including clients that never complete headers.
        self.slots = threading.BoundedSemaphore(16)
        super().__init__(address, Handler)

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

    def metadata(self):
        return load_metadata(self.metadata_path, max_age=self.config.max_age,
                             fallback=self.config.fallback)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    server_version = "VinylPi"

    def setup(self):
        self.request.settimeout(20)
        super().setup()

    def log_message(self, *_args):
        # Avoid logging listener addresses and untrusted request strings.
        pass

    def headers_for_stream(self, icy):
        self.send_response(200)
        self.send_header("Content-Type", "audio/mpeg")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.send_header("icy-name", "VinylPi")
        self.send_header("icy-genre", "Vinyl")
        self.send_header("icy-br", str(self.server.config.bitrate))
        if icy:
            self.send_header("icy-metaint", str(META_INTERVAL))
        self.end_headers()

    def do_HEAD(self):
        self.respond(head=True)

    def do_GET(self):
        self.respond(head=False)

    def respond(self, head):
        path = urlsplit(self.path).path
        if path == "/metadata":
            payload = json.dumps(self.server.metadata(), ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if not head:
                self.wfile.write(payload)
            return
        if path != "/" + self.server.config.mount:
            self.send_error(404)
            return
        request = urllib.request.Request(self.server.config.upstream,
                                         headers={"Icy-MetaData": "0"})
        try:
            upstream = urllib.request.urlopen(request, timeout=15)
        except (OSError, urllib.error.URLError):
            self.send_error(502, "Icecast unavailable")
            return
        with upstream:
            # Unexpected upstream ICY would corrupt our offsets. Refuse it.
            if upstream.headers.get("icy-metaint"):
                self.send_error(502, "Unexpected upstream metadata")
                return
            icy = self.headers.get("Icy-MetaData") == "1"
            try:
                self.headers_for_stream(icy)
                if not head:
                    relay_audio(upstream, self.wfile, icy, self.server.metadata)
            except (BrokenPipeError, ConnectionResetError):
                LOG.debug("Listener disconnected")
            except (OSError, socket.timeout) as error:
                LOG.warning('Audio relay interrupted (%s)', type(error).__name__)


def main():
    from .journal_logging import configure
    configure()
    config = Config.from_env()
    with ProxyServer((config.proxy_host, config.proxy_port), config) as server:
        LOG.info("VinylProxy listening on port %s", config.proxy_port)
        server.serve_forever()


if __name__ == "__main__":
    main()
