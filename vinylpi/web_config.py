"""Typed public settings and private configuration updates for web management."""

import os
import ipaddress
import re
import shlex
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urlsplit

from .config import Config

DEFAULTS = dict(
    bitrate=320,
    interval=30,
    rate="44100",
    channels="2",
    port=8001,
    iceport=8000,
    webport=8080,
    http_enabled=True,
    https_enabled=False,
    httpsport=8443,
    https_host="",
    proxy_host="",
    mount="vinyl.mp3",
    base="",
    logdays=30,
    logbytes=0,
)
FIELDS = set(DEFAULTS)


def audio_stream_origin(settings, hostname):
    """Shared audio origin; a web TLS hostname does not enable audio TLS."""
    if settings.get('base'):
        return settings['base'].rstrip('/')
    host = (settings.get('https_host') or hostname).strip('[]')
    if ':' in host:
        host = '[' + host + ']'
    return f"http://{host}:{settings['port']}"


def read_env(path):
    result = {}
    for line in Path(path).read_text().splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, value = line.split("=", 1)
        values = shlex.split(value, comments=False)
        if len(values) > 1 or not re.fullmatch("[A-Z][A-Z0-9_]*", key):
            raise ValueError("Unsupported environment configuration syntax")
        result[key] = values[0] if values else ""
    return result


def normalise_host(host, label):
    """A bare DNS name or IP address, lower-case, without protocol, port or path."""
    if not isinstance(host, str):
        raise ValueError(f'{label} must be a DNS name or IP address')
    host = host.strip().rstrip('.').lower()
    if not host:
        return ''
    try:
        return str(ipaddress.ip_address(host))
    except ValueError:
        pass
    try:
        host = host.encode('idna').decode('ascii')
    except UnicodeError as error:
        raise ValueError(f'Invalid {label}') from error
    if len(host) > 253 or any(not re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', part) for part in host.split('.')):
        raise ValueError('Use a DNS hostname without protocol, port or path')
    return host


def validate_settings(data):
    if not isinstance(data, dict) or set(data) != FIELDS:
        raise ValueError("Submit exactly the supported settings fields")
    result = {}
    for key in ("bitrate", "interval", "port", "iceport", "webport", "httpsport", "logdays", "logbytes"):
        value = data[key]
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError("Ports, bitrate and interval must be whole numbers")
        result[key] = value
    if result["bitrate"] not in (128, 192, 256, 320):
        raise ValueError("Unsupported bitrate")
    if result["interval"] not in (15, 30, 60, 90, 120):
        raise ValueError("Unsupported recognition interval")
    if not 0 <= result['logdays'] <= 3650:
        raise ValueError('Log retention must be 0..3650 days')
    if not (result['logbytes'] == 0 or 65536 <= result['logbytes'] <= 1073741824):
        raise ValueError('Log size must be 0 or 65536..1073741824 bytes')
    for key in ('http_enabled', 'https_enabled'):
        if type(data[key]) is not bool:
            raise ValueError('HTTP and HTTPS switches must be booleans')
        result[key] = data[key]
    if not result['http_enabled'] and not result['https_enabled']:
        raise ValueError('Keep at least one web listener enabled')
    result['https_host'] = normalise_host(data['https_host'], 'HTTPS hostname')
    result['proxy_host'] = normalise_host(data['proxy_host'], 'Reverse proxy hostname')
    ports = [result[key] for key in ("port", "iceport", "webport", "httpsport")]
    if len(set(ports)) != 4 or not all(1024 <= p <= 65535 for p in ports):
        raise ValueError("Choose four different ports between 1024 and 65535")
    for key, allowed in (("rate", ("auto", "44100", "48000")), ("channels", ("auto", "1", "2"))):
        if data[key] not in allowed:
            raise ValueError("Unsupported sample rate or channel mode")
        result[key] = data[key]
    mount = data["mount"]
    if not isinstance(mount, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,59}\.mp3", mount):
        raise ValueError("Use a simple MP3 filename, for example vinyl.mp3")
    result["mount"] = mount
    base = data["base"]
    if not isinstance(base, str) or len(base) > 250:
        raise ValueError("Invalid advertised origin")
    base = base.rstrip("/")
    if base:
        url = urlsplit(base)
        try:
            port = url.port
        except ValueError:
            raise ValueError("Invalid advertised origin port") from None
        if (
            not re.fullmatch(r"https?://[^/?#\s]+", base, re.I)
            or url.scheme not in ("http", "https")
            or not url.hostname
            or url.username
            or url.password
            or url.path
            or url.query
            or url.fragment
            or (port is not None and not 1 <= port <= 65535)
        ):
            raise ValueError("Advertised URL must be an HTTP(S) origin without credentials or a path")
    result["base"] = base
    return result


def public_settings(env, web):
    c = Config.from_env(env)
    values = dict(
        bitrate=c.bitrate,
        interval=c.interval,
        rate=env.get("AUDIO_RATE_MODE", str(c.rate)),
        channels=env.get("AUDIO_CHANNEL_MODE", str(c.channels)),
        port=c.proxy_port,
        iceport=c.icecast_port,
        webport=web.get("port", 8080),
        http_enabled=web.get("http_enabled", True),
        https_enabled=web.get("https_enabled", False),
        httpsport=web.get("httpsport", 8443),
        https_host=web.get("https_host", ""),
        proxy_host=web.get("proxy_host", ""),
        mount=c.mount,
        base=env.get("STREAM_ORIGIN", ""),
        logdays=web.get('logdays', 30),
        logbytes=web.get('logbytes', 0),
    )
    return validate_settings(values)


def affected_services(old, new):
    def changed(*keys):
        return any(old[k] != new[k] for k in keys)

    services = set()
    if changed("iceport", "mount"):
        services.update(("icecast", "stream", "recognition", "proxy"))
    if changed("bitrate", "rate", "channels"):
        services.update(("stream", "proxy"))
    if changed("interval"):
        services.update(("recognition", "proxy"))
    if changed("port"):
        services.add("proxy")
    if changed("webport", "httpsport", "https_host", "proxy_host", "http_enabled", "https_enabled"):
        services.add("web")
    if changed('logdays', 'logbytes'):
        services.add('journal')
    return [key for key in ("icecast", "stream", "recognition", "proxy", "web", 'journal') if key in services]


def retention_bytes(days, size=0):
    if type(days) is not int or not 0 <= days <= 3650:
        raise ValueError('Unsupported retention period')
    if type(size) is not int or not (size == 0 or 65536 <= size <= 1073741824):
        raise ValueError('Unsupported log byte limit')
    # Zero omits an application-specific cap. journald's own disk safeguards remain.
    limit = f'SystemMaxUse={size}\nSystemMaxFileSize={max(65536, min(8388608, size//8))}\n' if size else ''
    return (f'[Journal]\nStorage=persistent\nMaxRetentionSec={days}day\nMaxFileSec=1day\n'
            + limit + 'SystemKeepFree=128M\nRuntimeMaxUse=16M\nRuntimeMaxFileSize=4M\n').encode()


def atomic_write(path, data):
    path = Path(path)
    fd, name = tempfile.mkstemp(prefix=".web-", dir=path.parent)
    try:
        os.chmod(name, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
        if os.name != "nt":
            directory = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def env_bytes(env):
    def quote(value):
        return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'

    return "".join(f"{key}={quote(value)}\n" for key, value in env.items()).encode()


def updated_files(root, settings, resolved):
    root = Path(root)
    env = read_env(root / "vinylpi.env")
    proxy = read_env(root / "proxy.env")
    common = dict(
        ICECAST_PORT=settings["iceport"],
        PROXY_PORT=settings["port"],
        MP3_BITRATE_KBPS=settings["bitrate"],
        STREAM_MOUNT=settings["mount"],
        CAPTURE_RATE=resolved[0],
        CAPTURE_CHANNELS=resolved[1],
        AUDIO_RATE_MODE=settings["rate"],
        AUDIO_CHANNEL_MODE=settings["channels"],
        STREAM_ORIGIN=settings["base"],
    )
    env.update(common, RECOGNITION_INTERVAL=settings["interval"])
    proxy.update(common)
    Config.from_env({key: str(value) for key, value in env.items()})
    tree = ET.fromstring((root / "icecast.xml").read_text())
    tree.find("listen-socket/port").text = str(settings["iceport"])
    tree.find("listen-socket/bind-address").text = "127.0.0.1"
    return {
        "vinylpi.env": env_bytes(env),
        "proxy.env": env_bytes(proxy),
        "icecast.xml": ET.tostring(tree, encoding="utf-8"),
    }
