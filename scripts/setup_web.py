#!/usr/bin/env python3
"""Interactive web port setup; no user accounts."""

import json
import os
import secrets
import socket
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from vinylpi.web_tls import ensure_certificate
from vinylpi.web_config import atomic_write, public_settings, read_env, validate_settings


def main():
    if os.geteuid() != 0 or not sys.stdin.isatty():
        raise SystemExit("Run from an interactive sudo terminal.")
    root = Path("/etc/vinylpi")
    ensure_certificate(root)
    if (root / "web.json").exists():
        print("Keeping the existing HTTP/HTTPS listeners.")
        return
    values = public_settings(read_env(root / "vinylpi.env"), {})
    raw = input("HTTP interface port [8080]: ").strip()
    values.update(webport=int(raw or "8080"), http_enabled=True, https_enabled=False)
    validate_settings(values)
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        probe.bind(("0.0.0.0", values["webport"]))
    atomic_write(
        root / "web.json",
        json.dumps(dict(port=values["webport"], httpsport=values["httpsport"], http_enabled=True, https_enabled=False, instance_id=secrets.token_hex(16))).encode(),
    )
    print("Web interface configured. Management is available to devices on the trusted LAN.")


if __name__ == "__main__":
    main()
