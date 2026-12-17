"""AirPlay sender. No capture device or root broker."""

import hashlib
import http.client
import json
import os
import plistlib
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.request
import weakref
from pathlib import Path

from .web_config import atomic_write


class PairingRequired(RuntimeError):
    pass


def clean(value, limit=300):
    """The CLI command channel is line based; metadata cannot inject commands."""
    return re.sub(r"[\x00-\x1f\x7f]", " ", str(value))[:limit]


def terminate(process):
    if process is None:
        return
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=2)


class AirPlayProvider:
    key, label = 'airplay', 'AirPlay'

    def __init__(self, state=None):
        self.binary = os.environ.get('VINYLPI_AIRPLAY_BINARY', '/opt/vinylpi/airplay/cliairplay')
        self.decoder = os.environ.get('VINYLPI_FFMPEG', shutil.which('ffmpeg') or '')
        self.state = Path(state) if state else None
        self.infos, self.saved = {}, {}
        self.connections = weakref.WeakSet()
        self.closed = False
        self.lock = threading.RLock()
        self.pair_process, self.pair_timer = None, None
        self.pair_state, self.pair_secret = None, ''
        self.pair_event = threading.Event()
        self.identity = secrets.token_hex(8).upper()
        self.fallback_artwork = Path(__file__).resolve().parents[1] / 'web/app/fallback-cover.jpg'
        if self.state and self.state.exists():
            try:
                data = json.loads(self.state.read_text())
                if re.fullmatch(r'[A-F0-9]{16}', data['identity']):
                    self.identity = data['identity']
                self.saved = {key: value for key, value in data.get('credentials', {}).items()
                              if isinstance(value, str) and re.fullmatch(r'[0-9a-fA-F]{192}', value)}
            except (ValueError, KeyError, TypeError):
                pass

    def available(self):
        return os.path.isfile(self.binary) and os.access(self.binary, os.X_OK) and bool(self.decoder)

    def _save(self):
        if self.state:
            atomic_write(self.state, json.dumps(dict(identity=self.identity, credentials=self.saved)).encode())

    def pairing(self):
        with self.lock:
            return dict(self.pair_state) if self.pair_state else None

    def discover(self, hosts=()):
        from zeroconf import ServiceBrowser, ServiceListener, Zeroconf, IPVersion
        from .casting import Device, local_address

        found = {}
        guard = threading.Lock()

        class Listener(ServiceListener):
            def add_service(_, zc, kind, name):
                with guard:
                    if len(found) >= 64:
                        return
                info = zc.get_service_info(kind, name, timeout=800)
                if not info or not 1 <= info.port <= 65535:
                    return
                for candidate in info.parsed_addresses():
                    try:
                        host = local_address(candidate)
                    except ValueError:
                        continue
                    if ':' in host:
                        continue  # Pinned CLI pairing currently requires IPv4.
                    props = {clean(k.decode('utf8', 'replace'), 40).lower(): clean((v or b'').decode('utf8', 'replace'), 512)
                             for k, v in list(info.properties.items())[:32]
                             if k.decode('utf8', 'replace').lower() in {
                                 'deviceid', 'pi', 'features', 'flags', 'model', 'srcvers', 'pw', 'cn',
                                 'et', 'md', 'am', 'pk', 'sf', 'rsf', 'protovers', 'manufacturer', 'fv'}}
                    ident = props.get('deviceid') or props.get('pi') or name.split('@')[0]
                    ident = 'airplay:' + hashlib.sha256(ident.replace(':', '').lower().encode()).hexdigest()[:24]
                    label = name.split('._')[0].split('@')[-1]
                    with guard:
                        # Prefer the AirPlay endpoint if RAOP advertises the same device.
                        if ident not in found or kind.startswith('_airplay'):
                            found[ident] = (Device(ident, 'airplay', clean(label, 100), host,
                                                  paired=ident in self.saved),
                                            dict(port=info.port, txt=props, protocol='auto' if kind.startswith('_airplay') else 'raop'))
                    break

            def update_service(self, *args):
                self.add_service(*args)

            def remove_service(self, *args):
                pass

        with Zeroconf(ip_version=IPVersion.V4Only) as zc:
            browser = ServiceBrowser(zc, ['_airplay._tcp.local.', '_raop._tcp.local.'], Listener())
            try:
                threading.Event().wait(4)
            finally:
                browser.cancel()
        # An explicitly entered address is probed only on the standard AirPlay port.
        # No arbitrary URL, redirect following, or subnet sweep.
        for value in hosts[:32]:
            host = local_address(value)
            if ':' in host or any(device.host == host for device, _ in found.values()):
                continue
            try:
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
                with opener.open(f'http://{host}:7000/info', timeout=3) as response:
                    raw = response.read(65537)
                if len(raw) > 65536:
                    continue
                data = plistlib.loads(raw)
                device_id = str(data.get('deviceID') or host).replace(':', '').lower()
                ident = 'airplay:' + hashlib.sha256(device_id.encode()).hexdigest()[:24]
                found[ident] = (Device(ident, 'airplay', clean(data.get('name') or host, 100), host,
                                      paired=ident in self.saved), dict(port=7000, txt={}, protocol='airplay2'))
            except (OSError, ValueError, plistlib.InvalidFileException):
                continue
        self.infos = {ident: info for ident, (_, info) in found.items()}
        return [device for device, _ in found.values()]

    def connect(self, device):
        info = self.infos.get(device.id)
        if info is None:
            raise ValueError('Refresh the AirPlay player list.')
        with self.lock:
            if self.closed:
                raise OSError("AirPlay is stopping")
            session = AirPlaySession(self.binary, self.decoder, device, info, self.identity, self.saved.get(device.id), self.fallback_artwork)
            self.connections.add(session)
            return session

    def connect_group(self, devices):
        from .airplay_group import AirPlayGroupSession
        with self.lock:
            if self.closed:
                raise OSError('AirPlay is stopping')
            group = AirPlayGroupSession([self.connect(device) for device in devices], self.decoder)
            self.connections.add(group)
            return group

    def cancel_pairing(self):
        with self.lock:
            if self.pair_timer:
                self.pair_timer.cancel()
            terminate(self.pair_process)
            self.pair_process = None
            self.pair_state, self.pair_secret = None, ''
            self.pair_event.set()

    def pair(self, device, pin=None):
        if self.closed:
            raise ValueError("AirPlay is stopping")
        if pin is not None:
            with self.lock:
                if not self.pair_state or self.pair_state['device'] != device.id or self.pair_state['phase'] != 'pin':
                    raise ValueError('Start pairing again.')
                process = self.pair_process
                self.pair_event.clear()
                process.stdin.write((pin + '\n').encode())
                process.stdin.flush()
            try:
                process.wait(timeout=15)
                self.pair_event.wait(1)
                with self.lock:
                    if process.returncode != 0 or not re.fullmatch(r'[0-9a-fA-F]{192}', self.pair_secret):
                        raise PairingRequired('Pairing failed. Check the PIN and try again.')
                    self.saved[device.id] = self.pair_secret
                    self._save()
            finally:
                self.cancel_pairing()
            return
        self.cancel_pairing()
        info = self.infos[device.id]
        if info['protocol'] == 'raop':
            raise PairingRequired('Legacy AirPlay PIN pairing is not supported in this preview.')
        with self.lock:
            self.pair_event.clear()
            self.pair_state = dict(device=device.id, name=device.name, phase='connecting', expires_at=time.time() + 90)
            process = subprocess.Popen([self.binary, '--pair-setup', device.host, '--port', str(info['port']),
                                        '--dacp', self.identity], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                       stderr=subprocess.STDOUT, bufsize=0)
            self.pair_process = process
            self.pair_timer = threading.Timer(90, self.cancel_pairing)
            self.pair_timer.daemon = True
            self.pair_timer.start()

        def read_pairing():
            for raw in iter(lambda: process.stdout.readline(4096), b''):
                line = raw[:4096].decode('utf8', 'replace')
                with self.lock:
                    if process is not self.pair_process:
                        return
                    if 'Enter the PIN shown' in line:
                        self.pair_state['phase'] = 'pin'
                        self.pair_event.set()
                    if line.startswith('CREDENTIALS: '):
                        self.pair_secret = line.split(': ', 1)[1].strip()
            self.pair_event.set()

        threading.Thread(target=read_pairing, name='airplay-pairing', daemon=True).start()
        if not self.pair_event.wait(12) or process.poll() is not None:
            self.cancel_pairing()
            raise PairingRequired('The TV did not offer a PIN. Check that AirPlay is enabled.')

    def forget(self, device):
        self.cancel_pairing()
        self.saved.pop(device.id, None)
        self._save()

    def cancel_pending(self):
        with self.lock:
            self.closed = True
            connections = list(self.connections)
        self.cancel_pairing()
        for connection in connections:
            connection.close()

    def close(self):
        self.cancel_pending()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class AirPlaySession:
    def __init__(self, binary, decoder, device, info, identity, credentials=None, fallback_artwork=None):
        self.binary, self.decoder, self.device, self.info = binary, decoder, device, info
        self.identity, self.credentials = identity, credentials
        self.fallback_artwork = fallback_artwork
        self.process, self.feed, self.folder, self.pipe = None, None, None, None
        self.reader = None
        self.lock = threading.RLock()
        self.started, self.failed = threading.Event(), threading.Event()
        self.buffered, self.clock_ready = threading.Event(), threading.Event()
        self.scheduled_start = None
        self.grouped = False
        self.phase, self.owned, self.volume, self.muted = 'connecting', True, 20, False
        self.pair_required, self.last_metadata = False, None

    def _send(self, text):
        with self.lock:
            if self.pipe is None or self.process.poll() is not None:
                raise OSError('AirPlay session ended')
            os.write(self.pipe, text.encode())

    def _read(self):
        for raw in iter(lambda: self.process.stdout.readline(4096), b''):
            line = raw[:4096].decode('utf8', 'replace')
            if '[STATUS] clock_ready ' in line and ('mode=ntp' in line or 'state=ready' in line):
                self.clock_ready.set()
            if '[STATUS] audio buffered_ms=' in line:
                self.buffered.set()
                if self.grouped:
                    continue
                try:
                    self._send('START_UNIX_MS=0\nACTION=START\n')
                except OSError:
                    self.failed.set()
                    return
            if '[STATUS] started ' in line:
                actual = re.search(r'at_unix_ms=(\d+)', line)
                self.scheduled_start = int(actual.group(1)) if actual else None
                self.phase = 'playing'
                self.started.set()
            if '[STATUS] receiver_closed' in line:
                self.owned, self.phase = False, 'released'
            if '[STATUS] stopped' in line:
                self.owned, self.phase = False, 'idle'
            if '[ERROR]' in line or 'state=stalled' in line:
                self.pair_required = any(word in line.lower() for word in ('auth', 'pair', '401', '470', 'pin'))
                self.failed.set()
        self.failed.set()

    def prepare(self, *, grouped=False):
        self.grouped = grouped
        self.folder = tempfile.TemporaryDirectory(prefix='vinylpi-airplay-')
        os.chmod(self.folder.name, 0o700)
        path = Path(self.folder.name) / 'commands'
        os.mkfifo(path, 0o600)
        self.pipe = os.open(path, os.O_RDWR | os.O_NONBLOCK)
        args = [self.binary, '--protocol', self.info['protocol'], '--port', str(self.info['port']),
                '--timing', 'auto' if grouped else 'ntp', '--samplerate', '44100', '--bitdepth', '16', '--channels', '2',
                '--volume', str(self.volume), '--dacp', self.identity, '--cmdpipe', str(path)]
        if grouped:
            args += ['--ptp-shared']
        if self.info['txt']:
            args += ['--txt', ' '.join(f'{clean(k, 40)}={clean(v, 512).replace(" ", "")}' for k, v in self.info['txt'].items())]
        if self.credentials:
            args += ['--auth', self.credentials]
        args.append(self.device.host)
        try:
            self.process = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                            stderr=subprocess.STDOUT, bufsize=0)
            self.reader = threading.Thread(target=self._read, name='airplay-status', daemon=True)
            self.reader.start()
        except Exception:
            self.close()
            raise

    def play(self, url, metadata):
        try:
            self.prepare()
            self.feed = subprocess.Popen([self.decoder, '-nostdin', '-hide_banner', '-loglevel', 'error',
                                          '-rw_timeout', '10000000', '-i', url, '-vn', '-ac', '2', '-ar', '44100',
                                          '-acodec', 'pcm_s16le', '-f', 's16le', 'pipe:1'],
                                         stdin=subprocess.DEVNULL, stdout=self.process.stdin, stderr=subprocess.DEVNULL)
            self.process.stdin.close()
            deadline = time.monotonic() + 25
            while time.monotonic() < deadline:
                if self.started.wait(.1):
                    self.update_metadata(metadata)
                    return
                if self.failed.is_set() or self.feed.poll() is not None:
                    break
            if self.pair_required:
                raise PairingRequired('AirPlay requires pairing. Open the player options, choose Pair device and enter the PIN from your TV.')
            raise OSError('AirPlay did not start. Check the TV connection or try pairing.')
        except Exception:
            self.close()
            raise

    def update_metadata(self, metadata):
        title = clean(metadata.get('title') or 'VinylPi')
        key = (title, metadata.get('artwork', ''))
        if key == self.last_metadata:
            return
        artwork = self.fallback_artwork if self.fallback_artwork and self.fallback_artwork.is_file() else None
        if self.folder and metadata.get('artwork') and not metadata['artwork'].endswith('/fallback-cover.jpg'):
            from .player_artwork import fetch_artwork
            try:
                data = fetch_artwork(metadata['artwork'])
                artwork = Path(self.folder.name) / ('cover.png' if data.startswith(b'\x89PNG') else 'cover.jpg')
                atomic_write(artwork, data)
            except (OSError, ValueError, http.client.HTTPException):
                pass  # Covers must never interrupt live audio.
        artist, separator, track = title.partition(' - ')
        item_id = hashlib.sha256(repr(key).encode()).hexdigest()[:16]
        self._send(f'ITEMID={item_id}\nTITLE={track if separator else title}\nARTIST={artist if separator else ""}\nALBUM=VinylPi live\nARTWORKFILE={artwork or ""}\nACTION=SENDMETA\n')
        self.last_metadata = key

    def status(self, expected_url):
        if not self.owned:
            return dict(owned=False, phase=self.phase, volume=self.volume, muted=self.muted)
        if self.failed.is_set() or self.process.poll() is not None or (self.feed is not None and self.feed.poll() is not None):
            raise OSError('AirPlay disconnected')
        return dict(owned=True, phase=self.phase, volume=self.volume, muted=self.muted)

    def command(self, action, value=None):
        if action == 'stop':
            self._send('ACTION=STOP\n')
            self.owned, self.phase = False, 'idle'
        elif action == 'volume':
            self._send(f'VOLUME={0 if self.muted else value}\n')
            self.volume = value
        elif action == 'mute':
            self._send(f'VOLUME={0 if value else self.volume}\n')
            self.muted = value

    def close(self):
        with self.lock:
            # AirPlay pushes audio: stopping the sender necessarily ends its output.
            self.failed.set()
            terminate(self.feed)
            terminate(self.process)
            if self.reader and self.reader is not threading.current_thread():
                self.reader.join(timeout=.5)
            if self.process and self.process.stdout:
                self.process.stdout.close()
            if self.pipe is not None:
                os.close(self.pipe)
                self.pipe = None
            if self.process and self.process.stdin and not self.process.stdin.closed:
                self.process.stdin.close()
            if self.folder:
                self.folder.cleanup()
                self.folder = None
