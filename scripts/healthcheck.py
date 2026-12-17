#!/usr/bin/env python3
"""Read-only local health check. No secrets, raw logs or track details printed."""
import argparse
import json
import subprocess
import urllib.request


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--proxy-port", type=int, default=None)
    args = parser.parse_args()
    port = args.proxy_port
    mount = 'vinyl.mp3'
    try:
        with open('/etc/vinylpi/install.json', encoding='utf-8') as stream:
            mount = json.load(stream).get('mount', mount)
    except (OSError, ValueError):
        pass
    if port is None:
        try:
            with open("/etc/vinylpi/install.json", encoding="utf-8") as stream:
                port = json.load(stream)["proxy_port"]
        except (OSError, ValueError, KeyError):
            port = 8001
    ok = True
    for unit in ("vinylpi-icecast", "vinylstream", "vinylrecognition", "vinylproxy"):
        result = subprocess.run(["systemctl", "is-active", "--quiet", unit], check=False)
        active = result.returncode == 0
        print(f"{unit}: {'active' if active else 'FAILED'}")
        ok &= active
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/metadata", timeout=5) as response:
            metadata = json.load(response)
        fresh = "updated_at" in metadata
        print(f"Metadata: {'fresh' if fresh else 'fallback (missing, invalid or stale)'}")
        ok &= fresh
        request = urllib.request.Request(f"http://127.0.0.1:{port}/{mount}",
                                         headers={"Icy-MetaData": "1"})
        with urllib.request.urlopen(request, timeout=10) as response:
            interval = int(response.headers["icy-metaint"])
            audio = response.read(interval)
            size = response.read(1)
            payload = response.read(size[0] * 16) if size else b""
            framed = len(audio) == interval and b"StreamTitle=" in payload and b"StreamUrl=" in payload
            print(f"Audio + ICY: {'OK' if framed else 'FAILED'}")
            ok &= framed
    except (OSError, ValueError, KeyError, TypeError):
        print("Proxy: FAILED (check services and configured port)")
        ok = False
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
