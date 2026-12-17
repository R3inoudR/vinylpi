"""Atomic, bounded metadata sharing and ICY framing."""
import json
import math
import os
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

META_INTERVAL = 16384
WRITER_PATH = Path("/run/vinylmetadata/metadata.json")
READER_PATH = Path("/run/vinylshared/metadata.json")


def clean(value):
    return "".join(c for c in str(value) if ord(c) >= 32 and ord(c) != 127).replace("'", "’")


def artwork_url(value):
    if not isinstance(value, str) or len(value) > 2000:
        return ""
    try:
        url = urlsplit(value)
        if (url.scheme in ("http", "https") and url.hostname and not url.username
                and not any(ord(c) < 33 or c in "';\\" for c in value)):
            return value
    except ValueError:
        pass
    return ""


def save_metadata(title, artwork="", path=WRITER_PATH, now=None):
    data = {"title": clean(title)[:500], "artwork": artwork_url(artwork),
            "updated_at": time.time() if now is None else now}
    # Mount the directory, not the file: atomic rename changes the file inode.
    fd, tmp = tempfile.mkstemp(prefix=".metadata-", dir=Path(path).parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def load_metadata(path=READER_PATH, *, max_age=180, fallback="Turntable", now=None):
    try:
        with open(path, encoding="utf-8") as stream:
            data = json.loads(stream.read(16385))
        if not isinstance(data, dict):
            raise ValueError("Metadata must be an object")
        stamp = data.get("updated_at")
        current = time.time() if now is None else now
        if (isinstance(stamp, bool) or not isinstance(stamp, (float, int))
                or not math.isfinite(stamp) or not 0 <= current - stamp <= max_age):
            raise ValueError("Expired or invalid timestamp")
        title = data.get("title")
        if not isinstance(title, str) or not title:
            raise ValueError("Missing title")
        return {"title": clean(title)[:500], "artwork": artwork_url(data.get("artwork")),
                "updated_at": stamp}
    except (OSError, ValueError, TypeError, OverflowError):
        return {"title": fallback, "artwork": ""}


def icy_metadata(data, fallback="Turntable"):
    title = clean(data.get("title") or fallback)[:500]
    artwork = artwork_url(data.get("artwork"))
    payload = f"StreamTitle='{title}';StreamUrl='{artwork}';".encode("utf-8")
    if len(payload) > 4080:
        payload = f"StreamTitle='{clean(fallback)[:200]}';StreamUrl='';".encode("utf-8")
    blocks = (len(payload) + 15) // 16
    return bytes([blocks]) + payload.ljust(blocks * 16, b"\0")


def relay_audio(upstream, output, wants_icy, metadata, interval=META_INTERVAL):
    """Accumulate short upstream reads before inserting metadata at exact offsets."""
    remaining = interval
    while True:
        chunk = upstream.read(remaining)
        if not chunk:
            return
        output.write(chunk)
        remaining -= len(chunk)
        if remaining == 0:
            if wants_icy:
                output.write(icy_metadata(metadata()))
            remaining = interval
        output.flush()
