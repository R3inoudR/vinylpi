"""Join Google's active Cast session; never create or persist speaker groups."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from types import SimpleNamespace
import threading
import time
from uuid import UUID

from .casting import CastMembershipError, Device, local_address


def cast_id(value):
    try:
        return 'cast:' + str(UUID(str(value).removeprefix('cast:')))
    except ValueError as error:
        raise CastMembershipError('The Cast session returned an invalid player identifier.') from error


class _Listener:
    def __init__(self, owner, controller=None):
        self.owner, self.controller = owner, controller

    def multizone_member_added(self, _):
        pass

    def multizone_member_removed(self, _):
        pass

    def multizone_status_received(self):
        if self.controller is None or getattr(self.owner, 'mz', None) is self.controller:
            self.owner.status_received.set()

    def multizone_playback_session_updated(self, update):
        # Callbacks run on Cast's socket thread. Network waits happen only on
        # VinylPi's worker, never here (which would deadlock the socket reader).
        if (update.session_endpoint and not getattr(self.owner, 'closed', False)
                and (self.controller is None or getattr(self.owner, 'mz', None) is self.controller)):
            self.owner.pending_endpoint = update.session_endpoint


class NativeCastSession:
    native_cast = True

    def __init__(self, provider, device, *, controller_factory=None, wait_timeout=5, max_players=8):
        if controller_factory is None:
            from pychromecast.controllers.multizone import MultizoneController
            controller_factory = MultizoneController
        self.provider, self.source = provider, device
        self.controller_factory, self.wait_timeout = controller_factory, wait_timeout
        self.max_players = max_players
        self.devices, self.controllers, self.retry_after = [device], {}, {}
        self.records = dict(provider.infos)
        self.pending_endpoint, self.closed = None, False
        self.status_received = threading.Event()
        self.url, self._unresolved = '', False
        self.primary = provider.connect(device)
        self.controllers[device.id] = self.primary
        self._attach(self.primary)

    def _attach(self, primary):
        self.mz = self.controller_factory(primary.cast.cast_info.uuid)
        self.listener = _Listener(self, self.mz)
        self.mz.register_listener(self.listener)
        primary.cast.register_handler(self.mz)

    def _query(self):
        self.status_received.clear()
        self.mz.update_members()
        return self.status_received.wait(self.wait_timeout)

    def _infos(self):
        self.records.update(self.provider.infos)
        return self.records

    def _members(self):
        ids = [cast_id(value) for value in self.mz.members]
        if not ids and not self.source.group:
            ids = [cast_id(self.primary.cast.cast_info.uuid)]
        return set(ids)

    def _resolve(self, ids):
        infos = self._infos()
        if any(ident not in infos or infos[ident].cast_type == 'group' for ident in ids):
            raise CastMembershipError('Refresh the players first: not every member of the Cast session is known yet.')
        devices = []
        for ident in sorted(ids):
            info = infos[ident]
            local_address(info.host)
            devices.append(Device(ident, 'cast', str(info.friendly_name or 'Cast player')[:100], info.host))
        return devices

    def _sync_members(self):
        try:
            ids = self._members()
            if not ids:
                self._unresolved = True
                return
            devices = self._resolve(ids)
            if len(devices) > self.max_players:
                self._unresolved = True
                return
            self.devices, self._unresolved = devices, False
        except CastMembershipError:
            self._unresolved = True

    def play(self, url, metadata):
        self.url = url
        self.primary.play(url, metadata)
        self._query()
        self._sync_members()

    def _queue_response_endpoint(self, response):
        raw = response.get('sessionEndpoint') if isinstance(response, dict) else None
        if raw:
            try:
                self.pending_endpoint = SimpleNamespace(device_id=raw['deviceId'], host=raw['ipAddress'],
                                                        port=raw['port'], session_id=raw.get('sessionId'))
            except (KeyError, TypeError) as error:
                raise CastMembershipError('Cast returned an incomplete session address. Refresh the player status.') from error

    def _follow_endpoint(self):
        endpoint = self.pending_endpoint
        if endpoint is None:
            return
        ident = cast_id(endpoint.device_id)
        host = local_address(endpoint.host)
        port = endpoint.port
        if type(port) is not int or not 1 <= port <= 65535:
            raise CastMembershipError('Cast returned an invalid session port.')
        infos = self._infos()
        # A dynamic session may get a new UUID/port, but its host must be a
        # discovered Cast receiver. Never connect to an arbitrary advertised IP.
        if host not in {info.host for info in infos.values()}:
            raise CastMembershipError('Refresh players before following the new Cast session address.')
        current = self.primary.cast.cast_info
        if (host, port, ident) == (current.host, current.port, cast_id(current.uuid)):
            if self.pending_endpoint is endpoint:
                self.pending_endpoint = None
            return
        info = replace(current, uuid=UUID(ident[5:]), host=host, port=port,
                       cast_type=infos[ident].cast_type if ident in infos else 'group', friendly_name='VinylPi Cast session')
        candidate = self.provider.connect_info(info)
        try:
            candidate.cast.media_controller.update_status()
            deadline = time.monotonic() + self.wait_timeout
            while True:
                status = candidate.cast.status
                media = candidate.cast.media_controller.status
                if (status.app_id == self.primary.app_id and media.content_id == self.url
                        and media.player_state in ('PLAYING', 'BUFFERING', 'PAUSED')
                        and (not endpoint.session_id or status.session_id == endpoint.session_id)):
                    candidate.app_id = status.app_id
                    break
                if time.monotonic() >= deadline:
                    raise CastMembershipError('The Cast session moved, but playback at its new address is not confirmed yet.')
                threading.Event().wait(.05)
        except Exception:
            candidate.close()
            raise
        old, old_mz = self.primary, self.mz
        self.primary = candidate
        self._attach(candidate)
        if self.pending_endpoint is endpoint:
            self.pending_endpoint = None
        try:
            old.cast.unregister_handler(old_mz)
        except Exception:
            pass
        if old not in self.controllers.values():
            old.close()
        self._query()

    def _connect_members(self):
        now = time.monotonic()
        for ident, controller in list(self.controllers.items()):
            if controller is not self.primary and not controller.cast.socket_client.is_connected:
                self.controllers.pop(ident)
                controller.close()
        missing = [device for device in self.devices if device.id not in self.controllers and self.retry_after.get(device.id, 0) <= now]
        def connect(device):
            try:
                return device.id, self.provider.connect_info(self._infos()[device.id])
            except Exception:
                return device.id, None
        if missing:
            # These are independent, read-only control connections, not LOADs.
            with ThreadPoolExecutor(max_workers=min(len(missing), 8)) as pool:
                for ident, controller in pool.map(connect, missing):
                    if controller:
                        self.controllers[ident] = controller
                    else:
                        self.retry_after[ident] = now + 30
        selected = {device.id for device in self.devices}
        for ident in list(self.controllers):
            if ident not in selected:
                controller = self.controllers.pop(ident)
                if controller is not self.primary:
                    controller.close()

    def status(self, expected_url):
        self._follow_endpoint()
        status = self.primary.status(expected_url)
        if status['owned']:
            self.mz.update_members()
            self._sync_members()
        self._connect_members()
        members = []
        for device in self.devices:
            controller = self.controllers.get(device.id)
            connected = controller and controller.cast.socket_client.is_connected and controller.cast.status is not None
            members.append(dict(id=device.id, name=device.name, owned=bool(status['owned'] and connected),
                                phase=status['phase'] if connected else 'unavailable',
                                volume=round(controller.cast.status.volume_level*100) if connected else None,
                                muted=bool(controller.cast.status.volume_muted) if connected else False))
        return dict(status, members=members)

    def _expand(self, device):
        if not device.group:
            return self._resolve({device.id})
        probe = self.provider.connect(device)
        event = threading.Event()
        owner = SimpleNamespace(status_received=event, pending_endpoint=None)
        mz = self.controller_factory(probe.cast.cast_info.uuid)
        owner.mz = mz
        mz.register_listener(_Listener(owner, mz))
        probe.cast.register_handler(mz)
        try:
            mz.update_members()
            if not event.wait(self.wait_timeout) or not mz.members:
                raise CastMembershipError('Cast did not report this speaker group’s members. Refresh and retry.')
            return self._resolve({cast_id(value) for value in mz.members})
        finally:
            probe.close()

    def _set_devices(self, devices):
        if not devices or len(devices) > self.max_players or len({device.id for device in devices}) != len(devices):
            raise CastMembershipError('Choose between 1 and 8 different Cast players.')
        if not self.status(self.url)['owned']:
            raise CastMembershipError('Playback changed in another app. Start VinylPi again before changing players.')
        if self._unresolved:
            raise CastMembershipError('Refresh first: Cast has not confirmed all current session members.')
        self._query()
        capability = self.mz.playback_session
        if capability is None or capability.app_allows_grouping is not True or capability.is_video_content is True:
            raise CastMembershipError('This Cast session cannot add or remove individual players. Use a speaker group from Google Home instead.')
        session_id = self.primary.cast.status.session_id
        if not session_id:
            raise CastMembershipError('Cast has not reported the playback session yet. Wait briefly and retry.')
        infos = self._infos()
        if any(device.id not in infos for device in devices):
            raise CastMembershipError('Refresh the players before changing this session.')
        completed, response = threading.Event(), []
        def changed(ok, data):
            response.append((ok, data))
            completed.set()
        self.mz.set_playback_devices(session_id, [infos[device.id] for device in devices], callback_function=changed)
        received = completed.wait(15)
        if received:
            self._queue_response_endpoint(response[0][1])
        self._follow_endpoint()
        self._query()
        self._sync_members()
        actual = self._members()
        desired = {device.id for device in devices}
        if not received or not response[0][0] or actual != desired:
            raise CastMembershipError('Cast did not confirm every player change. The list shows the last confirmed session; refresh before retrying.')
        self.devices = devices
        self._connect_members()

    def add_player(self, device, *, max_players=8):
        if not self.status(self.url)['owned']:
            raise CastMembershipError('Start VinylPi again before adding a player.')
        if self._unresolved:
            raise CastMembershipError('Refresh the players first: current Cast members are not fully known.')
        selected = {item.id: item for item in self.devices}
        selected.update({item.id: item for item in self._expand(device)})
        if len(selected) > max_players:
            raise CastMembershipError('You can play on up to 8 players at once.')
        if set(selected) != {item.id for item in self.devices}:
            self._set_devices(list(selected.values()))

    def remove_player(self, ident):
        try:
            owned = self.status(self.url)['owned']
        except OSError as error:
            self.close()
            raise CastMembershipError('The player is unreachable. Its controls were disconnected, but audio may still be playing.') from error
        if not owned:
            self.close()
            return False
        if self.source.group and ident == self.source.id:
            self.primary.command('stop')
            self.close()
            return False
        if ident not in {device.id for device in self.devices}:
            raise CastMembershipError('Choose a current Cast player.')
        remaining = [device for device in self.devices if device.id != ident]
        if not remaining:
            self.primary.command('stop')
            self.close()
            return False
        self._set_devices(remaining)
        return True

    def command_member(self, ident, action, value):
        if action not in ('volume', 'mute') or ident not in {device.id for device in self.devices}:
            raise CastMembershipError('Choose a current Cast player.')
        if not self.status(self.url)['owned']:
            raise CastMembershipError('Playback changed in another app.')
        controller = self.controllers.get(ident)
        if controller is None or not controller.cast.socket_client.is_connected:
            raise CastMembershipError('This player’s volume control is unavailable. Refresh and retry.')
        controller.command(action, value)

    def command(self, action, value=None):
        if action == 'stop':
            if self.status(self.url)['owned']:
                self.primary.command('stop')
        elif len(self.devices) == 1:
            self.command_member(self.devices[0].id, action, value)
        else:
            raise CastMembershipError('Choose the individual player to control.')

    def close(self):
        if self.closed:
            return
        self.closed = True
        for controller in {self.primary, *self.controllers.values()}:
            controller.close()
