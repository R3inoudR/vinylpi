"""Sample Icecast, identify music, and publish atomic metadata."""
import asyncio
import base64
import logging
import json
import os
import math
import struct
import subprocess
import tempfile
import time
import urllib.parse
import urllib.request
import wave
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from .config import Config
from .activity import classify
from .metadata import WRITER_PATH, artwork_url, clean, save_metadata

LOG = logging.getLogger(__name__)


def save_status(phase, *, level=None, last_match=None, retry=None, error=None):
    """Separate operational health from track metadata; no audio or credentials."""
    path = WRITER_PATH.parent / 'status.json'
    data = dict(phase=phase, sample_dbfs=level, last_match=last_match,
                retry_seconds=retry, error=error, updated_at=time.time())
    name = None
    try:
        fd, name = tempfile.mkstemp(prefix='.status-', dir=path.parent)
        with os.fdopen(fd, 'w') as stream:
            json.dump(data, stream)
        os.chmod(name, 0o644)
        os.replace(name, path)
    except OSError:
        LOG.warning('Recognition status could not be written')
    finally:
        if name and os.path.exists(name):
            os.unlink(name)


def capture_audio(path, config):
    subprocess.run([
        "/usr/bin/ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
        "-rw_timeout", "15000000", "-i", config.upstream, "-t", str(config.duration),
        "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", "-y", str(path),
    ], check=True, timeout=config.duration + 25, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL)


def audio_level(path):
    with wave.open(str(path), "rb") as audio:
        if audio.getsampwidth() != 2 or audio.getnchannels() != 1:
            raise ValueError("Recognition requires mono signed 16-bit PCM")
        frames = audio.readframes(audio.getnframes())
    if not frames:
        return -100.0
    samples = [value[0] for value in struct.iter_unpack("<h", frames)]
    rms = math.sqrt(sum(x * x for x in samples) / len(samples))
    return 20 * math.log10(rms / 32768) if rms else -100.0


def parse_match(result):
    """Accept the 0.9 dictionary response and newer typed ShazamIO responses."""
    track = result.get("track") if isinstance(result, dict) else getattr(result, "track", None)
    if isinstance(track, dict):
        artist, title = track.get("subtitle"), track.get("title")
        images = track.get("images") or {}
        art = (images.get("coverarthq") or images.get("coverart")) if isinstance(images, dict) else ""
    else:
        artist, title = getattr(track, "subtitle", None), getattr(track, "title", None)
        art = getattr(track, "photo_url", "")
    if not isinstance(artist, str) or not isinstance(title, str) or not artist or not title:
        return None
    return clean(f"{artist} - {title}")[:500], artwork_url(art)


@dataclass
class RecognitionState:
    fallback: str
    reset_after: int
    title: str = ""
    artwork: str = ""
    last_match: float = 0
    silence_since: float | None = None

    def observe(self, now, silent=False, match=None):
        if silent:
            if self.silence_since is None:
                self.silence_since = now
        else:
            self.silence_since = None
            if match:
                title, artwork = match
                if title == self.title and not artwork:
                    artwork = self.artwork
                self.title, self.artwork, self.last_match = title, artwork, now
        expired = (now - self.last_match >= self.reset_after or
                   (self.silence_since is not None and now - self.silence_since >= self.reset_after))
        if not self.title or expired:
            self.title, self.artwork = self.fallback, ""
        return self.title, self.artwork


def retry_delay(interval, failures):
    return min(interval * 2 ** min(failures, 5), 900)


def update_icecast(song, config):
    params = urllib.parse.urlencode({"mount": "/" + config.mount, "mode": "updinfo", "song": song})
    credentials = base64.b64encode(f"source:{config.password}".encode()).decode()
    request = urllib.request.Request(
        f"http://127.0.0.1:{config.icecast_port}/admin/metadata?{params}",
        headers={"Authorization": f"Basic {credentials}"})
    with urllib.request.urlopen(request, timeout=10) as response:
        result = ET.fromstring(response.read(65536))
    if result.findtext("return") != "1":
        raise RuntimeError("Icecast rejected metadata")


async def run(config, shazam):
    state = RecognitionState(config.fallback, config.reset_after, last_match=time.monotonic())
    failures, published, last_identified = 0, None, None
    save_metadata(config.fallback)
    with tempfile.TemporaryDirectory(prefix="vinylpi-") as directory:
        path = Path(directory) / "sample.wav"
        while True:
            started, delay = time.monotonic(), config.interval
            try:
                await asyncio.to_thread(capture_audio, path, config)
                with wave.open(str(path), 'rb') as sample:
                    activity = classify(sample.readframes(sample.getnframes()), config.silence)
                level = activity['dbfs']
                silent = activity['phase'] != 'playing'
                match = None
                if not silent:
                    result = await asyncio.wait_for(shazam.recognize(str(path)), timeout=60)
                    match = parse_match(result)
                song, art = state.observe(time.monotonic(), silent=silent, match=match)
                if silent:
                    state.title, state.artwork = config.fallback, ''
                    song, art = config.fallback, ''
                if match:
                    last_identified = time.time()
                # Do not depend on a successful Icecast admin request to update proxy artwork.
                save_metadata(song, art)
                if song != published:
                    await asyncio.to_thread(update_icecast, song, config)
                    published = song
                    LOG.info("Track metadata updated")
                failures = 0
                save_status(activity['phase'] if silent else 'identified' if match else 'no-match',
                            level=level, last_match=last_identified)
            except Exception as error:
                failures += 1
                delay = retry_delay(config.interval, failures)
                # Clear stale track details after API/capture failure, too.
                song, art = state.observe(time.monotonic())
                if song == config.fallback:
                    save_metadata(song)
                LOG.warning("Recognition failed (%s); retry in %ss", type(error).__name__, delay)
                save_status('retrying', last_match=last_identified, retry=delay, error=type(error).__name__)
            await asyncio.sleep(max(1, delay - (time.monotonic() - started)))


def main():
    from shazamio import Shazam

    config = Config.from_env()
    if not config.password:
        raise ValueError("ICECAST_PASSWORD is required")
    from .journal_logging import configure
    configure()

    async def start():
        async with Shazam() as shazam:
            await run(config, shazam)

    asyncio.run(start())


if __name__ == "__main__":
    main()
