"""Run the original ALSA -> FFmpeg -> Icecast MP3 pipeline."""
import os
from urllib.parse import quote

from .config import Config


def command(config):
    if not config.password:
        raise ValueError("ICECAST_PASSWORD is required")
    destination = (f"icecast://source:{quote(config.password, safe='')}@"
                   f"127.0.0.1:{config.icecast_port}/{config.mount}")
    return ["/usr/bin/ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "warning",
            "-f", "alsa", "-thread_queue_size", "1024", "-sample_rate", str(config.rate),
            "-channels", str(config.channels), "-i", config.device, "-c:a", "libmp3lame", "-b:a", f"{config.bitrate}k",
            "-content_type", "audio/mpeg", "-ice_name", "VinylPi", "-ice_description",
            "Analog soul. Digital reach.", "-ice_genre", "Vinyl", "-f", "mp3", destination]


def main():
    args = command(Config.from_env())
    os.execv(args[0], args)


if __name__ == "__main__":
    main()
