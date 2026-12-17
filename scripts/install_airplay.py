#!/usr/bin/env python3
"""Install a checksum-pinned upstream AirPlay helper; never run it as root."""

import hashlib
import os
import platform
import tempfile
import urllib.request
from pathlib import Path

VERSION = 'v0.5.19'
ASSETS = {
    'aarch64': ('cliairplay-linux-aarch64', '81a307454c062be66784ae98e87de5803215a4e52cbd319515403d3c6f025a34'),
    'x86_64': ('cliairplay-linux-x86_64', '73615aaa3367e870e320e3e55d583e69ee25f1219af6ce7130741d982d7e6cc3'),
}
NOTICES = {
    'LICENSE': '3972dc9744f6499f0f9b2dbf76696f2ae7ad8af9b23dde66d6af86c9dfb36986',
    'THIRD_PARTY_NOTICES.md': 'af63620f15cde1ab3757d0c53c84c32e33afbfd1c89dc6491d645dcae532a875',
}


def download(name, digest):
    url = f'https://github.com/music-assistant/airplay-cli/releases/download/{VERSION}/{name}'
    with urllib.request.urlopen(url, timeout=30) as response:
        data = response.read(10 * 1024 * 1024 + 1)
    if len(data) > 10 * 1024 * 1024 or hashlib.sha256(data).hexdigest() != digest:
        raise ValueError('AirPlay download checksum mismatch; installation stopped.')
    return data


def install(target=Path('/opt/vinylpi/airplay')):
    asset = ASSETS.get(platform.machine())
    if not asset:
        print('AirPlay preview requires 64-bit ARM or x86 Linux; other playback remains available.')
        return
    if target.is_symlink() or any(p.is_symlink() for p in target.parents):
        raise ValueError('Refusing symlinked AirPlay installation directory.')
    # Stage every verified asset before replacing any installed helper.
    files = {'cliairplay': download(*asset)}
    files.update({name: download(name, digest) for name, digest in NOTICES.items()})
    files['SOURCE.txt'] = (
        f'Upstream airplay-cli {VERSION}, GPL-3.0 combined binary; VinylPi invokes it as a separate process.\n'
        f'https://github.com/music-assistant/airplay-cli/tree/{VERSION}\n'
        f'Complete corresponding source: git clone --recursive --branch {VERSION} '
        'https://github.com/music-assistant/airplay-cli.git\n'
        'See THIRD_PARTY_NOTICES.md for component licenses and upstream licensing qualifications.\n'
    ).encode()
    target.mkdir(mode=0o755, parents=True, exist_ok=True)
    target.chmod(0o755)  # Installer umask is private; the unprivileged web user needs traversal.
    for name, data in files.items():
        descriptor, temporary = tempfile.mkstemp(dir=target, prefix='.install-')
        try:
            with os.fdopen(descriptor, 'wb') as output:
                output.write(data)
                os.fchmod(output.fileno(), 0o755 if name == 'cliairplay' else 0o644)
                os.fsync(output.fileno())
            os.replace(temporary, target / name)
        finally:
            Path(temporary).unlink(missing_ok=True)
    print(f'AirPlay helper {VERSION} installed; no receiver started.')


if __name__ == '__main__':
    install()
