import io
import json
import math
import struct
import tempfile
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from vinylpi.config import Config
from vinylpi.metadata import artwork_url, icy_metadata, load_metadata, relay_audio, save_metadata
from vinylpi.recognition import (RecognitionState, audio_level, capture_audio, parse_match,
                                 retry_delay, update_icecast)
from vinylpi.stream import command
from scripts.detect_audio import parse_devices
from scripts.configure import icecast_xml


class MetadataTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "metadata.json"

    def test_atomic_write_and_expiry(self):
        save_metadata("Artist - Title", "https://example.org/cover.jpg", self.path, now=100)
        self.assertEqual(load_metadata(self.path, now=110)["title"], "Artist - Title")
        save_metadata("New song", path=self.path, now=120)
        self.assertEqual(load_metadata(self.path, now=121)["title"], "New song")
        self.assertNotIn("updated_at", load_metadata(self.path, now=301))
        self.assertEqual(list(Path(self.tmp.name).iterdir()), [self.path])

    def test_invalid_metadata_falls_back(self):
        for value in ([], None, "oops", {"updated_at": True},
                      {"title": "Song", "updated_at": "100"},
                      {"title": "Song", "updated_at": float("nan")},
                      {"title": "Song", "updated_at": 200},
                      {"title": {}, "updated_at": 100}):
            with self.subTest(value=value):
                self.path.write_text(json.dumps(value), encoding="utf-8")
                self.assertEqual(load_metadata(self.path, now=100)["title"], "Turntable")
        self.path.write_text("{broken", encoding="utf-8")
        self.assertEqual(load_metadata(self.path)["artwork"], "")

    def test_icy_framing_and_sanitization(self):
        payload = icy_metadata({"title": "Björk's\r\nSong\x00", "artwork": "https://example.org/a"})
        self.assertEqual(len(payload), 1 + payload[0] * 16)
        self.assertIn("Björk’sSong".encode(), payload)
        self.assertIn(b"StreamUrl='https://example.org/a';", payload)
        self.assertNotIn(b"\r", payload)
        huge = icy_metadata({"title": "音" * 4000, "artwork": "https://example.org/" + "x" * 1950})
        self.assertLessEqual(len(huge), 4081)

    def test_unsafe_artwork(self):
        for value in (None, 123, "file:///etc/passwd", "https://", "https://u:p@example.org/a",
                      "https://example.org/a';bad='1", "https://example.org/\nX"):
            self.assertEqual(artwork_url(value), "")

    def test_short_reads_preserve_icy_offsets(self):
        class ShortReads(io.BytesIO):
            def read(self, n):
                return super().read(min(n, 3))

        original = bytes(range(100))
        output = io.BytesIO()
        def meta():
            return {"title": "Song", "artwork": ""}
        relay_audio(ShortReads(original), output, True, meta, interval=16)
        wire, offset, audio = output.getvalue(), 0, bytearray()
        while len(audio) + 16 <= len(original):
            audio.extend(wire[offset:offset + 16])
            offset += 16
            count = wire[offset]
            self.assertIn(b"StreamTitle='Song'", wire[offset + 1:offset + 1 + count * 16])
            offset += 1 + count * 16
        audio.extend(wire[offset:])
        self.assertEqual(bytes(audio), original)
        output = io.BytesIO()
        relay_audio(ShortReads(original), output, False, meta, interval=16)
        self.assertEqual(output.getvalue(), original)

    def test_metadata_refreshes_at_each_boundary(self):
        updates = iter([{"title": "First", "artwork": "https://example.org/first"},
                        {"title": "Next", "artwork": "https://example.org/next"}])
        output = io.BytesIO()
        relay_audio(io.BytesIO(b"a" * 32), output, True, lambda: next(updates), interval=16)
        wire = output.getvalue()
        self.assertIn(b"StreamTitle='First';", wire)
        self.assertIn(b"StreamTitle='Next';", wire)
        self.assertIn(b"StreamUrl='https://example.org/next';", wire)


class RecognitionTests(unittest.TestCase):
    def test_match_formats(self):
        old = {"track": {"subtitle": "Artist", "title": "Song", "images": {
            "coverart": "https://example.org/low", "coverarthq": "https://example.org/high"}}}
        self.assertEqual(parse_match(old), ("Artist - Song", "https://example.org/high"))
        new = SimpleNamespace(track=SimpleNamespace(subtitle="Artist", title="Song",
                                                    photo_url="https://example.org/cover"))
        self.assertEqual(parse_match(new)[0], "Artist - Song")
        for value in ({}, None, {"track": []}, {"track": {"title": 12}}):
            self.assertIsNone(parse_match(value))

    def test_state_silence_no_match_and_artwork(self):
        state = RecognitionState("Turntable", 90)
        self.assertEqual(state.observe(1), ("Turntable", ""))
        state.observe(10, match=("Artist - Song", "https://example.org/a"))
        self.assertEqual(state.observe(30, match=("Artist - Song", ""))[1], "https://example.org/a")
        self.assertEqual(state.observe(60)[0], "Artist - Song")
        self.assertEqual(state.observe(121), ("Turntable", ""))
        state.observe(200, match=("New song", "https://example.org/b"))
        state.observe(210, silent=True)
        self.assertEqual(state.observe(301, silent=True), ("Turntable", ""))
        self.assertEqual(state.observe(302, match=("Next", ""))[0], "Next")

    def test_backoff_is_bounded(self):
        self.assertEqual(retry_delay(30, 1), 60)
        self.assertEqual(retry_delay(30, 100000), 900)

    def test_pcm_level(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "audio.wav"
            for level in (0, 16384):
                with wave.open(str(path), "wb") as wav:
                    wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
                    wav.writeframes(struct.pack("<h", level) * 160)
                expected = -100 if level == 0 else 20 * math.log10(0.5)
                self.assertAlmostEqual(audio_level(path), expected)

    @patch("vinylpi.recognition.subprocess.run")
    def test_capture_uses_icecast_not_alsa(self, run):
        capture_audio("sample.wav", Config())
        args = run.call_args.args[0]
        self.assertIn("http://127.0.0.1:8000/vinyl.mp3", args)
        self.assertNotIn("alsa", args)
        self.assertEqual(run.call_args.kwargs["timeout"], 37)

    def test_icecast_admin_auth_and_result(self):
        response = unittest.mock.MagicMock()
        response.__enter__.return_value.read.return_value = b"<iceresponse><return>1</return></iceresponse>"
        with patch("vinylpi.recognition.urllib.request.urlopen", return_value=response) as request:
            update_icecast("Artist & Song", Config(password="secret"))
            sent = request.call_args.args[0]
            self.assertIn("song=Artist+%26+Song", sent.full_url)
            self.assertTrue(sent.headers["Authorization"].startswith("Basic "))
        response.__enter__.return_value.read.return_value = b"<iceresponse><return>0</return></iceresponse>"
        with patch("vinylpi.recognition.urllib.request.urlopen", return_value=response):
            with self.assertRaises(RuntimeError):
                update_icecast("Song", Config(password="secret"))


class ConfigurationTests(unittest.TestCase):
    def test_validated_configuration(self):
        for env in ({"SAMPLE_DURATION": "90"}, {"SILENCE_THRESHOLD": "nan"},
                    {"ICECAST_PORT": "8001"}, {"ALSA_DEVICE": "$(bad)"},
                    {"RESET_AFTER": "0"}, {"RECOGNITION_INTERVAL": "0"},
                    {"MP3_BITRATE_KBPS": "123"}):
            with self.subTest(env=env), self.assertRaises(ValueError):
                Config.from_env(env)

    def test_ffmpeg_preserves_stereo_and_escapes_password(self):
        args = command(Config(password="s@:/#%"))
        self.assertIn("320k", args)
        self.assertIn("44100", args)
        self.assertEqual(args[args.index("-channels") + 1], "2")
        self.assertIn("s%40%3A%2F%23%25@127.0.0.1", args[-1])
        with self.assertRaises(ValueError):
            command(Config())

    def test_configured_bitrate_reaches_ffmpeg(self):
        for bitrate in (128, 192, 256, 320):
            with self.subTest(bitrate=bitrate):
                config = Config.from_env({"MP3_BITRATE_KBPS": str(bitrate), "ICECAST_PASSWORD": "secret"})
                args = command(config)
                self.assertEqual(args[args.index("-b:a") + 1], f"{bitrate}k")
                self.assertEqual(args[args.index("-channels") + 1], "2")

    def test_capture_detection_different_cards(self):
        text = """**** List of CAPTURE Hardware Devices ****
card 2: Generic [Generic USB Audio], device 0: USB Audio [USB Audio]
  Subdevices: 1/1
card 4: Other_ID [Another Capture], device 1: PCM [Stereo]
"""
        devices = parse_devices(text)
        self.assertEqual({d["alsa"] for d in devices},
                         {"hw:CARD=Generic,DEV=0", "hw:CARD=Other_ID,DEV=1"})
        self.assertEqual(parse_devices("no soundcards found..."), [])

    def test_icecast_configuration_xml(self):
        import xml.etree.ElementTree as ET
        root = ET.fromstring(icecast_xml("a&b", "relay", "admin", 8000))
        self.assertEqual(root.findtext("authentication/source-password"), "a&b")
        self.assertEqual(root.findtext("listen-socket/port"), "8000")
        self.assertEqual(root.findtext("listen-socket/bind-address"), "127.0.0.1")
        self.assertEqual(root.findtext("fileserve"), "0")


if __name__ == "__main__":
    unittest.main()
