"""Validated environment configuration; never execute configuration as shell code."""
import math
import os
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Config:
    device: str = "hw:CARD=USB,DEV=0"
    password: str = ""
    icecast_port: int = 8000
    proxy_host: str = "0.0.0.0"
    proxy_port: int = 8001
    bitrate: int = 320
    rate: int = 44100
    channels: int = 2
    mount: str = "vinyl.mp3"
    interval: int = 30
    duration: int = 12
    silence: float = -45
    reset_after: int = 90
    max_age: int = 180
    fallback: str = "Turntable"

    @property
    def upstream(self):
        return f"http://127.0.0.1:{self.icecast_port}/{self.mount}"

    @classmethod
    def from_env(cls, env=None):
        e = os.environ if env is None else env
        c = cls(
            device=e.get("ALSA_DEVICE", cls.device),
            password=e.get("ICECAST_PASSWORD", ""),
            icecast_port=int(e.get("ICECAST_PORT", 8000)),
            proxy_host=e.get("PROXY_HOST", "0.0.0.0"),
            proxy_port=int(e.get("PROXY_PORT", 8001)),
            bitrate=int(e.get("MP3_BITRATE_KBPS", 320)),
            rate=int(e.get("CAPTURE_RATE", 44100)),
            channels=int(e.get("CAPTURE_CHANNELS", 2)),
            mount=e.get("STREAM_MOUNT", "vinyl.mp3"),
            interval=int(e.get("RECOGNITION_INTERVAL", 30)),
            duration=int(e.get("SAMPLE_DURATION", 12)),
            silence=float(e.get("SILENCE_THRESHOLD", -45)),
            reset_after=int(e.get("RESET_AFTER", 90)),
            max_age=int(e.get("METADATA_MAX_AGE", 180)),
            fallback=e.get("FALLBACK_TITLE", "Turntable"),
        )
        if not re.fullmatch(r"(?:plug)?hw:CARD=[A-Za-z0-9_-]+,DEV=\d+", c.device):
            raise ValueError("Use an ALSA card ID: hw:CARD=<ID>,DEV=<number>")
        if not (1024 <= c.icecast_port <= 65535 and 1024 <= c.proxy_port <= 65535):
            raise ValueError("Ports must be between 1024 and 65535")
        if c.proxy_port == c.icecast_port:
            raise ValueError("Icecast and proxy ports must differ")
        if c.bitrate not in (128, 192, 256, 320):
            raise ValueError("MP3 bitrate must be 128, 192, 256 or 320 kbps")
        if c.rate not in (44100, 48000) or c.channels not in (1, 2):
            raise ValueError("Capture rate must be 44100/48000 Hz; channels 1 or 2")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,59}\.mp3", c.mount):
            raise ValueError("Invalid MP3 mount filename")
        if not (15 <= c.interval <= 900 and 5 <= c.duration <= 12):
            raise ValueError("Interval must be 15..900; sample duration 5..12 seconds")
        if c.interval < c.duration or not (30 <= c.reset_after <= 3600):
            raise ValueError("Invalid timing configuration")
        if not (30 <= c.max_age <= 3600):
            raise ValueError("Metadata age must be 30..3600 seconds")
        if not math.isfinite(c.silence) or not -100 <= c.silence <= 0:
            raise ValueError("Silence threshold must be -100..0 dBFS")
        if not c.fallback or len(c.fallback) > 200 or any(ord(x) < 32 for x in c.fallback):
            raise ValueError("Invalid fallback title")
        return c
