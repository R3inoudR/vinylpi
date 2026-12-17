#!/usr/bin/env python3
"""Enumerate actual ALSA capture devices; no hardcoded vendor or card number."""
import argparse
import json
import re
import subprocess
from pathlib import Path


def parse_devices(text, sysfs=Path("/sys/class/sound")):
    devices = []
    for line in text.splitlines():
        match = re.match(r"card (\d+): ([\w-]+) \[([^]]+)\], device (\d+): (.+)", line)
        if match:
            number, card, name, device, description = match.groups()
            physical = (sysfs / f"card{number}" / "device").resolve()
            devices.append({"alsa": f"hw:CARD={card},DEV={device}", "name": name,
                            "description": description, "usb": "usb" in str(physical).lower()})
    # USB is a convenience preference, never an automatic selection without confirmation.
    return sorted(devices, key=lambda item: not item["usb"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    result = subprocess.run(["arecord", "-l"], env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
                            capture_output=True, text=True, check=True)
    devices = parse_devices(result.stdout)
    if args.json:
        print(json.dumps(devices, indent=2))
    else:
        for i, item in enumerate(devices, 1):
            print(f"{i}. {item['alsa']} | {item['name']} | USB={item['usb']}")
    return 0 if devices else 1


if __name__ == "__main__":
    raise SystemExit(main())
