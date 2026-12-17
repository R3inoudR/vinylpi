"""One bounded PCM feed and commanded start for a fixed AirPlay group."""

import os
import select
import subprocess
import threading
import time
from pathlib import Path

from .airplay import PairingRequired, terminate


class GroupPlaybackError(RuntimeError):
    """Safe, actionable group feedback for the web interface."""


def clock_available():
    if not Path('/dev/shm/cliairplay-ptp').exists():
        return False
    try:
        return subprocess.run(['/bin/systemctl', 'is-active', '--quiet', 'vinylpi-airplay-clock.service'],
                              timeout=2, check=False, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


class AirPlayGroupSession:
    def __init__(self, sessions, decoder):
        self.sessions, self.decoder = sessions, decoder
        self.feed, self.worker = None, None
        self.stopping, self.failed = threading.Event(), threading.Event()
        self.lock = threading.RLock()
        self.volume, self.muted, self.phase = 20, False, 'connecting'

    def _check(self):
        if self.stopping.is_set() or self.failed.is_set():
            raise OSError('AirPlay group stopped')
        for session in self.sessions:
            if session.pair_required:
                raise PairingRequired('Pair each AirPlay player before pressing Play.')
            if session.failed.is_set() or not session.owned:
                raise OSError('An AirPlay group member disconnected')

    def _wait(self, predicate, deadline):
        while not predicate():
            self._check()
            if time.monotonic() >= deadline:
                raise TimeoutError('AirPlay group did not become ready')
            self.stopping.wait(.025)
        self._check()

    def _broadcast(self, chunk):
        # Never drop a frame for one receiver: that would shift its entire timeline.
        # One 4096-byte chunk in memory; an unresponsive sink aborts the group.
        pending = {session.process.stdin.fileno(): memoryview(chunk) for session in self.sessions}
        # Receivers may stop consuming PCM while their initial PTP clock locks.
        # The coordinator's overall 30-second startup deadline still applies.
        deadline = time.monotonic() + (30 if self.phase == 'connecting' else 3)
        while pending:
            self._check()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('AirPlay receiver stopped consuming audio')
            _, writable, _ = select.select([], list(pending), [], min(.1, remaining))
            for fd in writable:
                try:
                    size = os.write(fd, pending[fd])
                except BlockingIOError:
                    continue
                if not size:
                    raise OSError('AirPlay audio pipe closed')
                pending[fd] = pending[fd][size:]
                if not pending[fd]:
                    del pending[fd]

    def _pump(self):
        try:
            while not self.stopping.is_set():
                chunk = self.feed.stdout.read(4096)
                if not chunk:
                    raise OSError('Audio source ended')
                self._broadcast(chunk)
        except (OSError, ValueError):
            self.failed.set()
            self.close()  # Do not leave healthy receivers playing a partial group.

    def play(self, url, metadata):
        try:
            # A shared native AirPlay 2 clock is provided by a separate, narrowly
            # privileged service. The web process never binds privileged ports.
            if not clock_available():
                raise GroupPlaybackError('AirPlay multiroom clock is not running. Check the VinylPi clock service.')
            deadline = time.monotonic() + 30
            for session in self.sessions:
                self._check()
                session.prepare(grouped=True)
                os.set_blocking(session.process.stdin.fileno(), False)
            self.feed = subprocess.Popen(
                [self.decoder, '-nostdin', '-hide_banner', '-loglevel', 'error',
                 '-rw_timeout', '10000000', '-i', url, '-vn', '-ac', '2', '-ar', '44100',
                 '-acodec', 'pcm_s16le', '-f', 's16le', 'pipe:1'],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
            self.worker = threading.Thread(target=self._pump, name='airplay-group-audio', daemon=True)
            self.worker.start()
            self._wait(lambda: all(s.buffered.is_set() and s.clock_ready.is_set() for s in self.sessions), deadline)
            start = int(time.time() * 1000) + 2000
            for session in self.sessions:
                session._send(f'START_UNIX_MS={start}\nACTION=START\n')
            self._wait(lambda: all(s.started.is_set() for s in self.sessions), deadline)
            if any(s.scheduled_start != start for s in self.sessions):
                raise OSError('Receivers could not honor the common start time')
            self.phase = 'playing'
            self.update_metadata(metadata)
        except (PairingRequired, GroupPlaybackError):
            self.close()
            raise
        except Exception as error:
            self.close()
            raise GroupPlaybackError('The selected AirPlay players could not start together. Check each player and retry.') from error

    def status(self, expected_url):
        try:
            self._check()
            if self.feed is None or self.feed.poll() is not None:
                raise OSError('Group decoder ended')
            members = [dict(id=s.device.id, name=s.device.name, **s.status(expected_url)) for s in self.sessions]
            return dict(owned=True, phase=self.phase, volume=self.volume, muted=self.muted, members=members)
        except Exception:
            self.close()
            raise

    def command(self, action, value=None):
        if action == 'stop':
            self.close()
            return
        self._check()
        try:
            for session in self.sessions:
                session.command(action, value)
            if action == 'volume':
                self.volume = value
            elif action == 'mute':
                self.muted = value
        except Exception:
            self.close()
            raise

    def update_metadata(self, metadata):
        for session in self.sessions:
            try:
                session.update_metadata(metadata)
            except (OSError, ValueError, TypeError):
                pass  # Cover delivery must not interrupt the shared audio feed.

    def command_member(self, ident, action, value):
        if action not in ('volume', 'mute'):
            raise ValueError('Unsupported player control')
        session = next((item for item in self.sessions if item.device.id == ident), None)
        if session is None:
            raise ValueError('Choose a connected AirPlay player')
        self._check()
        session.command(action, value)

    def close(self):
        with self.lock:
            self.stopping.set()
            terminate(self.feed)
            for session in self.sessions:
                session.close()
            if self.feed and self.feed.stdout:
                self.feed.stdout.close()
            self.phase = 'idle'
