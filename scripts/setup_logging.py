#!/usr/bin/env python3
"""Prepare a retention policy for VinylPi's own journal namespace only."""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from vinylpi.web_config import atomic_write, retention_bytes


def main():
    if os.geteuid() != 0:
        raise SystemExit('Run as root')
    root = Path('/etc/vinylpi')
    web = json.loads((root/'web.json').read_text()) if (root/'web.json').exists() else {}
    policy = root/'journal-retention.conf'
    if not policy.exists():
        atomic_write(policy, retention_bytes(web.get('logdays', 30), web.get('logbytes', 0)))
    directory = Path('/etc/systemd/journald@vinylpi.conf.d')
    directory.mkdir(mode=0o755, parents=True, exist_ok=True)
    link = directory/'20-vinylpi.conf'
    if link.exists() or link.is_symlink():
        if not link.is_symlink() or link.resolve() != policy.resolve():
            raise SystemExit('An unmanaged VinylPi journal policy already exists')
    else:
        link.symlink_to(policy)
    print('VinylPi-only journal retention configured.')


if __name__ == '__main__':
    main()
