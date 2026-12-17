"""Restore a private capture-card profile after FFmpeg opens the device."""
import logging
import os
import re
import subprocess
import time
from pathlib import Path

from .config import Config

LOG = logging.getLogger(__name__)


def capture_path(device, proc=Path('/proc/asound')):
    match = re.fullmatch(r'(?:plug)?hw:CARD=([A-Za-z0-9_-]+),DEV=(\d+)', device)
    if not match:
        raise ValueError('A stable ALSA card ID is required')
    card, number = match.groups()
    return card, proc / card / f'pcm{number}c'


def restore(device, profile, *, proc=Path('/proc/asound'), timeout=12):
    profile = Path(profile)
    if not profile.is_file() or profile.stat().st_size == 0:
        raise ValueError('Capture mixer profile is missing or empty')
    card, pcm = capture_path(device, proc)
    deadline = time.monotonic() + timeout
    while True:
        running = False
        for status in pcm.glob('sub*/status'):
            try:
                running |= bool(re.search(r'^state:\s+RUNNING\s*$', status.read_text(), re.M))
            except OSError:
                continue
        if running:
            break
        if time.monotonic() >= deadline:
            raise TimeoutError('Capture device did not reach RUNNING')
        time.sleep(0.2)
    # Restore only the selected card. No shell expansion and no global state write.
    subprocess.run(['/usr/sbin/alsactl', '--no-lock', '--no-init-fallback', '--pedantic',
                    '-f', str(profile), 'restore', card],
                   check=True, timeout=10, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL)


def main():
    from .journal_logging import configure
    configure()
    try:
        directory = os.environ.get('CREDENTIALS_DIRECTORY')
        if not directory:
            raise ValueError('Mixer credential is unavailable')
        restore(Config.from_env().device, Path(directory) / 'capture-mixer.state')
        LOG.info('Saved capture-card mixer settings restored')
    except (OSError, ValueError, TimeoutError, subprocess.SubprocessError) as error:
        safe_reasons = {
            'Mixer credential is unavailable',
            'Capture mixer profile is missing or empty',
            'A stable ALSA card ID is required',
            'Capture device did not reach RUNNING',
        }
        reason = str(error) if str(error) in safe_reasons else 'restore operation failed'
        LOG.error('Capture mixer restoration failed (%s): %s', type(error).__name__, reason)
        raise SystemExit(1) from None


if __name__ == '__main__':
    main()
