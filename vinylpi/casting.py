"""Unprivileged, on-demand device playback. Never operates the audio services."""

import importlib.util
import ipaddress
import json
import re
import socket
import threading
import time
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from urllib.parse import urlsplit

from .web_config import atomic_write, audio_stream_origin


def local_address(value):
    """Only literal LAN unicast addresses; no URL, DNS rebinding or loopback proxy."""
    try:
        address = ipaddress.ip_address(value)
    except ValueError as error:
        raise ValueError("Enter a local device IP address, not a URL or hostname.") from error
    networks = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7")
    if not any(address in ipaddress.ip_network(network) for network in networks):
        raise ValueError("Use an address on your local network.")
    return str(address)


def stream_url(settings, host):
    if not settings.get('base') and not settings.get('https_host'):
        address = ipaddress.ip_address(host)
        if address.is_loopback or address.is_unspecified:
            raise ValueError("The player needs a reachable LAN address for VinylPi.")
    return audio_stream_origin(settings, host) + '/' + settings['mount']


def route_address(target):
    family = socket.AF_INET6 if ":" in target else socket.AF_INET
    with socket.socket(family, socket.SOCK_DGRAM) as probe:
        # UDP connect chooses the route/source address without sending a packet.
        probe.connect((target, 8009))
        return probe.getsockname()[0]


@dataclass(frozen=True)
class Device:
    id: str
    protocol: str
    name: str
    host: str
    group: bool = False
    paired: bool = False


class CastProvider:
    key = "cast"
    label = "Google Cast"
    native_cast = True

    def __init__(self):
        self.infos = {}
        self.zc = None

    def available(self):
        return importlib.util.find_spec("pychromecast") is not None

    def discover(self, hosts=()):
        import pychromecast
        import zeroconf

        if self.zc is None:
            self.zc = zeroconf.Zeroconf(ip_version=zeroconf.IPVersion.V4Only)
        self.infos = {}
        browser = pychromecast.CastBrowser(
            pychromecast.SimpleCastListener(lambda *_: None), self.zc, known_hosts=list(hosts)
        )
        try:
            browser.start_discovery()
            threading.Event().wait(4)
            devices = []
            for info in list(browser.devices.values())[:64]:
                try:
                    host = local_address(info.host)
                except ValueError:
                    continue
                ident = "cast:" + str(info.uuid)
                self.infos[ident] = info
                devices.append(Device(ident, self.key, str(info.friendly_name)[:100], host, info.cast_type == "group"))
            return devices
        finally:
            browser.stop_discovery()
            self.zc = None  # PyChromecast 14 closes its shared Zeroconf here.

    def connect(self, device):
        info = self.infos.get(device.id)
        if info is None:
            self.discover([device.host])
            info = self.infos.get(device.id)
        if info is None:
            raise RuntimeError("Device not found")
        return self.connect_info(info)

    def connect_info(self, info):
        import pychromecast
        from pychromecast.models import HostServiceInfo

        local_address(info.host)
        # A controller outlives discovery; use the resolved endpoint, not its closed mDNS loop.
        info = replace(info, services={HostServiceInfo(info.host, info.port)})
        cast = pychromecast.get_chromecast_from_cast_info(info, None, tries=1, timeout=5, retry_wait=1)
        try:
            cast.wait(timeout=15)
        except Exception:
            cast.disconnect()
            raise
        return CastSession(cast)

    def connect_native(self, device):
        from .cast_native import NativeCastSession
        return NativeCastSession(self, device)

    def close(self):
        if self.zc is not None:
            self.zc.close()
            self.zc = None


class CastMembershipError(ValueError):
    """Safe feedback for a rejected or unconfirmed native session change."""


class CastStartupTimeout(TimeoutError):
    """A load was sent, but playback has not yet been confirmed."""


class CastSession:
    def __init__(self, cast):
        self.cast = cast
        self.app_id = None
        self.requested_url = None
        self.awaiting_start = False

    @staticmethod
    def media_metadata(metadata):
        title = str(metadata.get('title') or 'VinylPi')[:300]
        artist, separator, track = title.partition(' - ')
        extra = dict(metadataType=3, title=track if separator else title, albumName='VinylPi live')
        if separator:
            extra['artist'] = artist
        artwork = metadata.get('artwork', '')
        if urlsplit(artwork).scheme in ('http', 'https'):
            extra['images'] = [dict(url=artwork)]
        return extra

    def play(self, url, metadata):
        extra = self.media_metadata(metadata)
        self.requested_url, self.awaiting_start = url, True
        self.cast.media_controller.play_media(url, "audio/mpeg", stream_type="LIVE", metadata=extra)
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            if not self.cast.socket_client.is_connected:
                raise OSError('Cast connection ended during startup')
            media = self.cast.media_controller.status
            if media.content_id == url and media.player_state == 'PLAYING' and self.cast.status.app_id:
                self.app_id = self.cast.status.app_id
                self.awaiting_start = False
                return
            threading.Event().wait(0.1)
        raise CastStartupTimeout('Playback was not confirmed within 45 seconds. The player may still be starting; its status will update automatically.')

    def status(self, expected_url):
        media = self.cast.media_controller.status
        if not self.cast.socket_client.is_connected:
            raise OSError("Disconnected")
        if self.awaiting_start:
            if (self.requested_url == expected_url and media.content_id == expected_url
                    and media.player_state in ('PLAYING', 'BUFFERING') and self.cast.status.app_id):
                self.app_id, self.awaiting_start = self.cast.status.app_id, False
            else:
                return dict(owned=False, phase='unavailable', volume=round(self.cast.status.volume_level * 100),
                            muted=bool(self.cast.status.volume_muted))
        return dict(owned=bool(self.app_id) and self.cast.status.app_id == self.app_id and media.content_id == expected_url, phase=str(media.player_state).lower(),
                    volume=round(self.cast.status.volume_level * 100), muted=bool(self.cast.status.volume_muted))

    def command(self, action, value=None):
        if action == "stop":
            self.cast.media_controller.stop()
        elif action == "volume":
            self.cast.set_volume(value / 100)
        elif action == "mute":
            self.cast.set_volume_muted(value)

    def close(self):
        # Disconnecting the controller does not stop the receiver's audio.
        self.awaiting_start = False
        self.cast.disconnect(timeout=3)


class PlaybackLimitError(ValueError):
    """Safe capacity feedback without affecting existing audio."""


class _PlaybackOutput:
    """One independent Cast target or coordinated AirPlay audio transport."""

    def __init__(self, manager):
        self.settings, self.metadata, self.route = manager.settings, manager.metadata, manager.route
        self.providers, self.lock = manager.providers, manager.lock
        self.connection, self.session = None, None
        self.member_devices, self.checked = [], 0

    def rows(self):
        if not self.session:
            return []
        if (getattr(self.connection, 'native_cast', False) is not True and len(self.member_devices) < 2
                and (not self.member_devices or self.member_devices[0].id == self.session['device']['id'])):
            return [dict(self.session)]
        statuses = {member['id']: member for member in self.session.get('members', [])}
        rows = []
        for device in self.member_devices:
            status = statuses.get(device.id, {})
            phase = self.session['phase'] if self.session['phase'] in ('unavailable', 'released') else status.get('phase', self.session['phase'])
            rows.append(dict(device=asdict(device), url=self.session['url'], phase=phase,
                             owned=bool(self.session['owned'] and status.get('owned', True)),
                             volume=status.get('volume'), muted=status.get('muted', False)))
        return rows

    def member_control(self, ident, action, value):
        if getattr(self.connection, 'native_cast', False) is True:
            self.connection.command_member(ident, action, value)
            self._refresh()
            return
        if len(self.member_devices) < 2:
            return self._control(action, value)
        status = self.connection.status(self.session['url'])
        if not status['owned']:
            self.session.update(status, phase='released')
            return
        self.connection.command_member(ident, action, value)
        self._refresh()

    def _metadata_for(self, device):
        metadata = dict(self.metadata() or {})
        if metadata.get('title') == 'Turntable':
            metadata['title'] = 'VinylPi'
        if not metadata.get('artwork'):
            settings = self.settings()
            host = self.route(device.host)
            host = '[' + host + ']' if ':' in host else host
            if settings.get('http_enabled', True):
                metadata['artwork'] = f"http://{host}:{settings.get('webport', 8080)}/fallback-cover.jpg"
            else:
                host = settings.get('https_host') or host
                metadata['artwork'] = f"https://{host}:{settings.get('httpsport', 8443)}/fallback-cover.jpg"
        return metadata

    def _refresh(self):
        if not self.connection or not self.session:
            return
        status = self.connection.status(self.session["url"])
        if getattr(self.connection, 'native_cast', False) is True:
            self.member_devices = list(self.connection.devices)
        if status['owned'] and hasattr(self.connection, 'update_metadata'):
            try:
                self.connection.update_metadata(self._metadata_for(Device(**self.session['device'])))
            except (OSError, ValueError, TypeError):
                pass  # An artwork/metadata failure must not mark healthy audio unavailable.
        with self.lock:
            self.session.update(status)
            self.error = ''
            if not status["owned"] and status['phase'] not in ('connecting', 'unavailable'):
                self.session["phase"] = "released"

    def _play(self, device, members=None):
        # Stop only our previous source; never stop audio another app has replaced it with.
        if self.connection:
            try:
                if self.connection.status(self.session["url"])["owned"]:
                    self.connection.command("stop")
            except Exception:
                pass  # A lost old controller must not prevent an explicit reconnect.
            finally:
                self.connection.close()
                self.connection = None
        self.member_devices = list(members or [device])
        self.session = dict(device=asdict(device), url="", owned=False, phase="connecting", volume=None, muted=False)
        provider = self.providers[device.protocol]
        connection = (provider.connect_group(members) if members
                      else provider.connect_native(device) if getattr(provider, 'native_cast', False) is True
                      else provider.connect(device))
        try:
            url = stream_url(self.settings(), self.route(device.host))
            connection.play(url, self._metadata_for(device))
        except CastStartupTimeout:
            # LOAD can finish late on a receiver. Keep the controller so polling
            # can confirm that playback and restore its controls without a reload.
            self.connection = connection
            self.session.update(url=url, phase='unavailable', owned=False)
            raise
        except Exception:
            connection.close()
            self.session.update(phase="unavailable", owned=False)
            raise
        with self.lock:
            self.connection = connection
            self.session = dict(device=asdict(device), url=url, owned=True, phase="connecting", volume=None, muted=False)
        self._refresh()

    def _control(self, action, value):
        if action == 'stop' and self.session and self.connection is None:
            self.session = None
            return
        if not self.connection or not self.session:
            raise ValueError("Choose a player first.")
        if action == 'stop':
            connection = self.connection
            try:
                status = connection.status(self.session['url'])
                if status['owned']:
                    connection.command('stop')
            except Exception:
                # Closing our AirPlay sender ends only its own pushed audio.
                # An unreachable Cast receiver cannot be confirmed stopped.
                if self.session['device']['protocol'] != 'airplay':
                    raise
            finally:
                try:
                    connection.close()
                finally:
                    with self.lock:
                        self.connection, self.session = None, None
            return
        status = self.connection.status(self.session["url"])
        if not status["owned"]:
            with self.lock:
                self.session.update(status, phase="released")
            return
        self.connection.command(action, value)
        with self.lock:
            self.session['volume' if action == 'volume' else 'muted'] = value
            self.checked = time.monotonic()



class PlaybackManager:
    """One bounded operation at a time; receiver failures never reach capture."""

    def __init__(self, settings, metadata, *, state=None, providers=None, route=route_address):
        self.settings, self.metadata, self.route = settings, metadata, route
        from .airplay import AirPlayProvider
        self.providers = providers if providers is not None else {
            "cast": CastProvider(),
            'airplay': AirPlayProvider(Path(state).with_name('airplay-credentials.json') if state else None)}
        self.state = Path(state) if state else None
        self.lock = threading.RLock()
        self.devices, self.manual = {}, []
        self.outputs = {}
        self.operation, self.error = "", ""
        self.checked = 0
        self.closed = False
        self.worker = None
        if self.state and self.state.exists():
            try:
                saved = json.loads(self.state.read_text())
                self.manual = [{"protocol": item["protocol"], "host": local_address(item["host"])}
                               for item in saved[:32] if item["protocol"] in self.providers]
            except (ValueError, KeyError, TypeError):
                self.manual = []

    @property
    def session(self):
        return next((output.session for output in self.outputs.values() if output.session), None)

    @property
    def connection(self):
        return next((output.connection for output in self.outputs.values() if output.session), None)

    def players(self):
        return [row for output in self.outputs.values() for row in output.rows()]

    def view(self):
        with self.lock:
            return dict(protocols=[dict(id=key, name=provider.label, available=provider.available())
                                   for key, provider in self.providers.items()],
                        devices=[asdict(device) for device in sorted(self.devices.values(), key=lambda d: (d.protocol, d.name.casefold()))],
                        cast_group_source=next((output.session['device']['id'] for output in self.outputs.values()
                                                if output.session and output.session['owned'] and output.session['device']['group']
                                                and getattr(output.connection, 'native_cast', False) is True
                                                and output.session['device']['id'] not in {row['device']['id'] for row in output.rows()}), None),
                        sessions=self.players(), session=dict(self.session) if self.session else None, busy=self.operation not in ('', 'status'),
                        operation=self.operation, error=self.error,
                        pairing=next((p.pairing() for p in self.providers.values() if hasattr(p, "pairing") and p.pairing()), None))

    def _start(self, operation, function):
        # The UI remains usable while status/metadata refreshes in the background.
        # Serialize a requested action behind that refresh instead of randomly
        # rejecting its click. Other explicit operations still reject overlap.
        if operation != 'status':
            with self.lock:
                status_worker = self.worker if self.operation == 'status' else None
            if status_worker:
                status_worker.join(timeout=7)

        def run():
            try:
                function()
            except Exception as error:
                from .airplay import PairingRequired
                from .airplay_group import GroupPlaybackError
                with self.lock:
                    self.error = str(error) if isinstance(error, (PairingRequired, GroupPlaybackError, PlaybackLimitError, CastStartupTimeout, CastMembershipError)) else "Could not reach the player. Check its connection and try again."
            finally:
                with self.lock:
                    self.operation = ""
        with self.lock:
            if self.closed:
                raise ValueError("Device playback is stopping.")
            if self.operation:
                raise ValueError("Wait for the current device operation to finish.")
            self.operation = operation
            if operation != 'status':
                self.error = ''
            self.worker = threading.Thread(target=run, name="vinylpi-playback", daemon=True)
            self.worker.start()
        return self.view()

    def _discover(self, protocol=None, host=None):
        found, failed = {}, []
        for key, provider in self.providers.items():
            if protocol and protocol != key:
                continue
            if not provider.available():
                continue
            hosts = [item["host"] for item in self.manual if item["protocol"] == key]
            if host:
                hosts.append(host)
            try:
                for device in provider.discover(hosts):
                    if device.protocol == key and device.id.startswith(key + ":"):
                        local_address(device.host)
                        found[device.id] = device
            except Exception:
                failed.append(provider.label)
        with self.lock:
            # A vanished receiver must not remain a seemingly playable cached entry.
            self.devices = {key: value for key, value in self.devices.items()
                            if protocol and value.protocol != protocol}
            self.devices.update(dict(list(found.items())[:64]))
            if failed:
                self.error = "Discovery failed for " + ", ".join(failed) + ". You can retry or add an IP address."
            if host:
                if not any(device.host == host for device in found.values()):
                    self.error = "No supported player found at that address."
                    return
                item = dict(protocol=protocol, host=host)
                if item not in self.manual:
                    self.manual.append(item)
                    self.manual = self.manual[-32:]
                    if self.state:
                        atomic_write(self.state, json.dumps(self.manual).encode())

    @staticmethod
    def _active(row):
        return row['owned'] and row['phase'] in ('playing', 'paused', 'buffering', 'connecting', 'transitioning')

    def _refresh(self):
        errors = []
        for output in list(self.outputs.values()):
            if not output.session:
                continue
            try:
                output._refresh()
            except Exception:
                output.session.update(phase='unavailable', owned=False)
                errors.append(output.session['device']['name'])
        self.error = 'Player unavailable: ' + ', '.join(errors) if errors else ''

    def refresh(self):
        with self.lock:
            if not self.session or self.operation or time.monotonic() - self.checked < 5:
                return self.view()
            self.checked = time.monotonic()
            return self._start('status', self._refresh)

    def _airplay_devices(self, output):
        return [self.devices.get(row['device']['id'], Device(**row['device']))
                for row in output.rows() if self._active(row)]

    def _start_airplay(self, output, devices):
        previous = {row['device']['id']: row for row in output.rows() if self._active(row)}
        if len(devices) > 1:
            device = Device('airplay:outputs', 'airplay', 'AirPlay players', devices[0].host)
            output._play(device, devices)
        else:
            output._play(devices[0])
        for device in devices:
            old = previous.get(device.id)
            if old:
                if old['volume'] is not None:
                    output.member_control(device.id, 'volume', old['volume'])
                if old['muted']:
                    output.member_control(device.id, 'mute', True)
        output._refresh()

    def _play(self, device):
        native_cast = device.protocol == 'cast' and getattr(self.providers['cast'], 'native_cast', False) is True
        key = 'airplay' if device.protocol == 'airplay' else 'cast' if native_cast else device.id
        output = self.outputs.get(key)
        if output:
            try:
                output._refresh()
            except Exception:
                output.session.update(phase='unavailable', owned=False)
            if any(row['device']['id'] == device.id and self._active(row) for row in output.rows()):
                return
            if native_cast and output.session and output.session['owned']:
                if len(self.players()) >= 8 and device.id not in {row['device']['id'] for row in self.players()}:
                    raise PlaybackLimitError('You can play on up to 8 players at once.')
                try:
                    output.connection.add_player(device, max_players=8-len([row for row in self.players() if row['device']['protocol'] != 'cast']))
                except CastMembershipError:
                    try:
                        output._refresh()
                    except Exception:
                        pass
                    raise
                output._refresh()
                return
        elif len(self.players()) >= 8:
            raise PlaybackLimitError('You can play on up to 8 players at once.')
        if output is None:
            output = _PlaybackOutput(self)
            with self.lock:
                self.outputs[key] = output
        devices = self._airplay_devices(output) if device.protocol == 'airplay' else []
        if device.protocol == 'airplay' and len(devices) >= 6:
            raise PlaybackLimitError('You can play on up to 6 AirPlay players at once.')
        if len(self.players()) >= 8 and not any(row['device']['id'] == device.id for row in output.rows()):
            raise PlaybackLimitError('You can play on up to 8 players at once.')
        try:
            if device.protocol == 'airplay':
                self._start_airplay(output, devices + [device])
            else:
                output._play(device)
        except Exception:
            if output.session:
                output.session.update(phase='unavailable', owned=False)
            if device.protocol == 'airplay' and output.connection:
                output.connection.close()
            raise

    def _control(self, action, value, ident=None):
        rows = self.players()
        if ident is None:
            if len(rows) != 1:
                raise ValueError('Choose the player to control.')
            ident = rows[0]['device']['id']
        key, output = next(((key, output) for key, output in self.outputs.items()
                            if (any(row['device']['id'] == ident for row in output.rows())
                                or (output.session and output.session['device']['id'] == ident
                                    and output.session['device']['group'] and getattr(output.connection, 'native_cast', False) is True))), (None, None))
        if output is None:
            raise ValueError('Choose a connected player.')
        if action == 'stop':
            if getattr(output.connection, 'native_cast', False) is True:
                try:
                    keep_playing = output.connection.remove_player(ident)
                except CastMembershipError:
                    if output.connection.closed:
                        output.session = None
                        with self.lock:
                            self.outputs.pop(key, None)
                    else:
                        try:
                            output._refresh()
                        except Exception:
                            pass
                    raise
                if keep_playing:
                    output._refresh()
                else:
                    output.session = None
                    with self.lock:
                        self.outputs.pop(key, None)
                return
            if key == 'airplay' and len(output.member_devices) > 1:
                try:
                    output._refresh()
                except Exception:
                    output.session.update(phase='unavailable', owned=False)
                remaining = [device for device in self._airplay_devices(output) if device.id != ident]
                if remaining:
                    self._start_airplay(output, remaining)
                    return
            try:
                output._control(action, value)
            finally:
                if not output.session:
                    with self.lock:
                        self.outputs.pop(key, None)
        else:
            try:
                output.member_control(ident, action, value)
            except CastMembershipError:
                try:
                    output._refresh()
                except Exception:
                    pass
                raise
            except Exception:
                if output.session:
                    output.session.update(phase='unavailable', owned=False)
                raise

    def _pair(self, device, pin=None):
        self.providers[device.protocol].pair(device, pin)
        self.devices[device.id] = replace(device, paired=device.id in self.providers[device.protocol].saved)

    def _forget(self, device):
        if any(row['device']['id'] == device.id for row in self.players()):
            self._control('stop', None, device.id)
        self.providers[device.protocol].forget(device)
        self.devices[device.id] = replace(device, paired=False)

    def command(self, body):
        if not isinstance(body, dict) or set(body) - {"action", "device", "value", "protocol", "host", "pin"}:
            raise ValueError("Unsupported playback request.")
        action = body.get("action")
        if not isinstance(action, str) or any(key in body and not isinstance(body[key], str)
                                             for key in ('device', 'protocol', 'host')):
            raise ValueError("Use a valid action and player identifier.")
        if action == "discover":
            return self._start("discover", self._discover)
        if action == "add":
            protocol = body.get("protocol")
            if protocol not in self.providers or not self.providers[protocol].available():
                raise ValueError("That playback protocol is not installed.")
            host = local_address(body.get("host", ""))
            return self._start("discover", lambda: self._discover(protocol, host))
        if action in ('pair', 'forget'):
            device = self.devices.get(body.get('device'))
            if device is None or device.protocol != 'airplay':
                raise ValueError('Choose an available AirPlay player.')
            pin = body.get('pin')
            if pin is not None and (not isinstance(pin, str) or not re.fullmatch(r'([0-9]{4}|[0-9]{8}|[0-9]{3}-[0-9]{2}-[0-9]{3})', pin)):
                raise ValueError('Enter the PIN shown on your TV.')
            return self._start('pairing' if action == 'pair' else 'forget',
                               lambda: self._pair(device, pin) if action == 'pair' else self._forget(device))
        if action == 'cancel-pairing':
            return self._start('pairing', lambda: self.providers['airplay'].cancel_pairing())
        if action == "play":
            device = self.devices.get(body.get("device"))
            if device is None:
                raise ValueError("Refresh the list and choose an available player.")
            return self._start("connecting", lambda: self._play(device))
        if action not in ("stop", "volume", "mute"):
            raise ValueError("Unsupported playback action.")
        value = body.get("value")
        if action == "volume" and (type(value) is not int or not 0 <= value <= 100):
            raise ValueError("Volume must be a whole number from 0 to 100.")
        if action == "mute" and type(value) is not bool:
            raise ValueError("Mute must be true or false.")
        return self._start(action, lambda: self._control(action, value, body.get("device")))

    def close(self):
        with self.lock:
            self.closed = True
        for provider in self.providers.values():
            if hasattr(provider, "cancel_pending"):
                provider.cancel_pending()
        if self.worker:
            self.worker.join(timeout=20)
        if self.worker and self.worker.is_alive():
            return  # Daemon operation owns its resources until process exit.
        for output in self.outputs.values():
            if output.connection:
                output.connection.close()
        for provider in self.providers.values():
            provider.close()
