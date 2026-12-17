#!/usr/bin/env python3
"""Interactive configuration writer, called only after installer review."""
import getpass
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from vinylpi.config import Config  # noqa: E402
from scripts.detect_audio import parse_devices  # noqa: E402


def prompt_port(label, default):
    value = int(input(f"{label} [{default}]: ").strip() or default)
    if not 1024 <= value <= 65535:
        raise ValueError("Choose a port between 1024 and 65535")
    with socket.socket() as sock:
        # Match the listeners: recently closed connections must not look like
        # another running service during an immediate reinstall.
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("0.0.0.0", value))
    return value


def icecast_xml(password, relay, admin, port):
    root = ET.Element("icecast")

    def child(parent, name, value):
        ET.SubElement(parent, name).text = str(value)

    child(root, "location", "Private LAN")
    child(root, "admin", "admin@localhost")
    limits = ET.SubElement(root, "limits")
    for key, value in {"clients": 32, "sources": 2, "queue-size": 524288,
                       "client-timeout": 30, "header-timeout": 15,
                       "source-timeout": 10, "burst-size": 65535}.items():
        child(limits, key, value)
    auth = ET.SubElement(root, "authentication")
    for key, value in {"source-password": password, "relay-password": relay,
                       "admin-user": "admin", "admin-password": admin}.items():
        child(auth, key, value)
    child(root, "hostname", "localhost")
    listen = ET.SubElement(root, "listen-socket")
    child(listen, "port", port)
    child(listen, "bind-address", "127.0.0.1")
    child(root, "fileserve", 0)
    paths = ET.SubElement(root, "paths")
    for key, value in {"basedir": "/usr/share/icecast2", "logdir": "/var/log/vinylpi-icecast",
                       "webroot": "/usr/share/icecast2/web", "adminroot": "/usr/share/icecast2/admin"}.items():
        child(paths, key, value)
    logs = ET.SubElement(root, "logging")
    child(logs, "accesslog", "access.log")
    child(logs, "errorlog", "error.log")
    child(logs, "loglevel", 2)
    child(logs, "logsize", 1000)
    child(root, "security", "")
    ET.indent(root)
    return ET.tostring(root, encoding="unicode") + "\n"


def capture_probe_with_profile(device):
    match = re.fullmatch(r"(?:plug)?hw:CARD=([A-Za-z0-9_-]+),DEV=\d+", device)
    if not match:
        raise ValueError("A stable ALSA card ID is required")
    # Snapshot before the capture probe: opening/closing some USB devices resets controls.
    with tempfile.TemporaryDirectory(prefix="vinylpi-mixer-") as directory:
        mixer = Path(directory) / "capture-mixer.state"
        subprocess.run(["/usr/sbin/alsactl", "-f", str(mixer), "store", match.group(1)],
                       check=True, timeout=10)
        profile = mixer.read_bytes()
        if not profile:
            raise RuntimeError("Capture mixer snapshot is empty")
        subprocess.run(["arecord", "-q", "-D", device, "-f", "S16_LE", "-r", "44100",
                        "-c", "2", "-d", "1", "/dev/null"], check=True, timeout=10)
        return profile


def main():
    result = subprocess.run(["arecord", "-l"], capture_output=True, text=True,
                            env={**os.environ, "LC_ALL": "C"}, check=True)
    devices = parse_devices(result.stdout)
    if not devices:
        raise RuntimeError("No ALSA capture devices. Connect a USB line-in interface first.")
    for index, item in enumerate(devices, 1):
        print(f"{index}. {item['alsa']} | {item['name']} | USB={item['usb']}")
    selection = int(input("Select capture device number: "))
    if not 1 <= selection <= len(devices):
        raise ValueError("Invalid capture device number")
    device = devices[selection - 1]["alsa"]
    port = prompt_port("Internal Icecast port", 8000)
    proxy_port = prompt_port("Proxy port", 8001)
    if proxy_port == port:
        raise ValueError("Ports must differ")
    password = getpass.getpass("New Icecast source password (Enter generates one): ")
    if password:
        if not re.fullmatch(r"[A-Za-z0-9_-]{20,128}", password):
            raise ValueError("Use 20..128 letters, digits, underscores or hyphens")
        if password != getpass.getpass("Repeat source password: "):
            raise ValueError("Passwords do not match")
    else:
        password = secrets.token_urlsafe(32)
    Config.from_env({"ALSA_DEVICE": device, "ICECAST_PORT": str(port),
                     "PROXY_PORT": str(proxy_port)})
    print(f"\nCapture {device}: 44100 Hz / S16_LE / stereo / MP3 320 kbps")
    print(f"Icecast 127.0.0.1:{port} (internal only); proxy :{proxy_port} on the trusted LAN.")
    print("Mixer settings will not be changed. Recognition sends samples to Shazam.")
    print("The current mixer controls for this capture card will be saved and restored at stream startup.")
    print("Set the correct input, capture switches and gain before proceeding; an open device alone does not prove music is present.")
    if input("Type CONFIGURE to write this configuration: ") != "CONFIGURE":
        raise RuntimeError("Cancelled")
    mixer_profile = capture_probe_with_profile(device)
    destination = Path("/etc/vinylpi")
    os.umask(0o077)
    destination.mkdir(mode=0o700, exist_ok=False)
    (destination / ".managed").write_text("VinylPi managed installation v1\n", encoding="utf-8")
    (destination / "capture-mixer.state").write_bytes(mixer_profile)
    (destination / "vinylpi.env").write_text(
        f"ALSA_DEVICE={device}\nICECAST_PASSWORD={password}\nICECAST_PORT={port}\n"
        f"PROXY_PORT={proxy_port}\nPROXY_HOST=0.0.0.0\nRECOGNITION_INTERVAL=30\n"
        "MP3_BITRATE_KBPS=320\nSAMPLE_DURATION=12\nSILENCE_THRESHOLD=-45\nRESET_AFTER=90\n"
        "METADATA_MAX_AGE=180\nFALLBACK_TITLE=Turntable\n", encoding="utf-8")
    (destination / "icecast.xml").write_text(
        icecast_xml(password, secrets.token_urlsafe(32), secrets.token_urlsafe(32), port),
        encoding="utf-8")
    # Public proxy configuration deliberately has no Icecast credentials.
    (destination / "proxy.env").write_text(
        f"ICECAST_PORT={port}\nPROXY_PORT={proxy_port}\nPROXY_HOST=0.0.0.0\nMP3_BITRATE_KBPS=320\n"
        "METADATA_MAX_AGE=180\nFALLBACK_TITLE=Turntable\n", encoding="utf-8")
    (destination / "install.json").write_text(json.dumps({"device": device, "icecast_port": port,
                                                        "proxy_port": proxy_port}), encoding="utf-8")
    print("Configuration written with private permissions. No passwords printed.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as error:
        print(f"Configuration stopped: {type(error).__name__}. Check device/ports and retry.", file=sys.stderr)
        raise SystemExit(1)
