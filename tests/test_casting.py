import json
from dataclasses import dataclass
from types import SimpleNamespace
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from vinylpi.casting import CastProvider, CastSession, Device, PlaybackManager, local_address, stream_url


SETTINGS = dict(port=8001, mount='vinyl.mp3', base='')
DEVICE = Device('cast:one', 'cast', 'Living room', '192.168.1.20')


class FakeSession:
    def __init__(self):
        self.owned = True
        self.commands = []
        self.closed = False

    def play(self, url, metadata):
        self.url, self.metadata = url, metadata

    def status(self, expected):
        return dict(owned=self.owned, phase='playing', volume=25, muted=False)

    def command(self, action, value=None):
        self.commands.append((action, value))

    def close(self):
        self.closed = True


class FakeProvider:
    key, label = 'cast', 'Google Cast'

    def __init__(self):
        self.connection = FakeSession()
        self.items = [DEVICE]

    def available(self):
        return True

    def discover(self, hosts):
        return self.items

    def connect(self, device):
        return self.connection

    def close(self):
        pass


class PlaybackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.provider = FakeProvider()
        self.manager = PlaybackManager(lambda: dict(SETTINGS), lambda: dict(title='Artist - Song'),
                                       providers={'cast': self.provider}, route=lambda _: '192.168.1.10',
                                       state=Path(self.tmp.name) / 'players.json')
        self.addCleanup(self.manager.close)

    def command(self, body):
        result = self.manager.command(body)
        self.manager.worker.join(timeout=2)
        self.assertFalse(self.manager.worker.is_alive())
        return result

    def play(self):
        self.command(dict(action='discover'))
        self.command(dict(action='play', device=DEVICE.id))

    def test_play_uses_route_and_server_settings_not_client_url(self):
        self.play()
        self.assertEqual(self.provider.connection.url, 'http://192.168.1.10:8001/vinyl.mp3')
        self.assertEqual(self.provider.connection.metadata['title'], 'Artist - Song')
        self.assertEqual(self.manager.view()['session']['phase'], 'playing')
        with self.assertRaises(ValueError):
            self.manager.command(dict(action='play', device=DEVICE.id, url='http://evil.test'))

    def test_stop_and_volume_require_ownership(self):
        self.play()
        self.command(dict(action='volume', value=30))
        self.assertEqual(self.provider.connection.commands, [('volume', 30)])
        self.provider.connection.owned = False
        self.command(dict(action='stop'))
        self.assertEqual(self.provider.connection.commands, [('volume', 30)])
        self.assertIsNone(self.manager.view()['session'])
        self.assertTrue(self.provider.connection.closed)

    def test_unreachable_cast_stop_releases_controller_without_claiming_remote_stop(self):
        self.play()
        self.provider.connection.status = MagicMock(side_effect=OSError('offline'))
        self.command(dict(action='stop'))
        self.assertIsNone(self.manager.view()['session'])
        self.assertTrue(self.provider.connection.closed)
        self.assertEqual(self.provider.connection.commands, [])
        self.assertTrue(self.manager.view()['error'])

    def test_disconnected_airplay_group_stop_cleans_up_stale_session(self):
        self.play()
        self.manager.session['device']['protocol'] = 'airplay'
        self.provider.connection.status = MagicMock(side_effect=OSError('group already ended'))
        self.command(dict(action='stop'))
        self.assertIsNone(self.manager.view()['session'])
        self.assertTrue(self.provider.connection.closed)
        self.assertEqual(self.manager.view()['error'], '')

    def test_remote_stop_error_still_releases_the_controller(self):
        self.play()
        self.provider.connection.command = MagicMock(side_effect=OSError('network lost'))
        self.command(dict(action='stop'))
        self.assertTrue(self.provider.connection.closed)
        self.assertIsNone(self.manager.view()['session'])
        self.assertTrue(self.manager.view()['error'])

    def test_stop_own_source_clears_session(self):
        self.play()
        self.command(dict(action='stop'))
        self.assertIsNone(self.manager.view()['session'])
        self.assertTrue(self.provider.connection.closed)
        self.assertEqual(self.provider.connection.commands, [('stop', None)])

    def test_shutdown_controller_does_not_stop_receiver(self):
        self.play()
        self.manager.close()
        self.assertEqual(self.provider.connection.commands, [])
        self.assertTrue(self.provider.connection.closed)

    def test_unavailable_receiver_can_be_replaced_without_double_retry(self):
        self.play()
        old = self.provider.connection
        old.status = MagicMock(side_effect=OSError('offline'))
        self.provider.connection = FakeSession()
        self.command(dict(action='play', device=DEVICE.id))
        self.assertTrue(old.closed)
        self.assertEqual(self.manager.view()['session']['phase'], 'playing')

    def test_idle_fallback_uses_vinylpi_logo_at_the_current_web_port(self):
        self.manager.metadata = lambda: dict(title='Turntable', artwork='')
        self.play()
        self.assertEqual(self.provider.connection.metadata['title'], 'VinylPi')
        self.assertEqual(self.provider.connection.metadata['artwork'], 'http://192.168.1.10:8080/fallback-cover.jpg')

    def test_metadata_failure_does_not_mark_healthy_receiver_unavailable(self):
        self.play()
        self.provider.connection.update_metadata = MagicMock(side_effect=OSError('cover unavailable'))
        self.manager.refresh()
        self.manager.worker.join(2)
        self.assertEqual(self.manager.view()['session']['phase'], 'playing')
        self.assertEqual(self.manager.view()['error'], '')

    def test_validation_and_no_arbitrary_target(self):
        for body in (dict(action='shell'), dict(action='play', device='unknown'),
                     dict(action='volume', value=True), dict(action='volume', value=101),
                     dict(action='mute', value=1), dict(action='add', protocol='cast', host='127.0.0.1')):
            with self.subTest(body=body), self.assertRaises(ValueError):
                self.manager.command(body)

    def test_manual_address_persists_only_after_device_identification(self):
        self.command(dict(action='add', protocol='cast', host=DEVICE.host))
        saved = json.loads(self.manager.state.read_text())
        self.assertEqual(saved, [dict(protocol='cast', host=DEVICE.host)])
        self.command(dict(action='add', protocol='cast', host='192.168.1.99'))
        self.assertEqual(json.loads(self.manager.state.read_text()), saved)

    def test_disappeared_devices_are_removed(self):
        self.command(dict(action='discover'))
        self.provider.items = []
        self.command(dict(action='discover'))
        self.assertEqual(self.manager.view()['devices'], [])

    def test_failed_discovery_is_reported_and_does_not_raise_into_web(self):
        self.provider.discover = MagicMock(side_effect=OSError('secret diagnostic'))
        self.command(dict(action='discover'))
        self.assertIn('Discovery failed', self.manager.view()['error'])
        self.assertNotIn('secret', self.manager.view()['error'])

    def test_concurrent_operations_are_bounded(self):
        gate = threading.Event()
        self.provider.discover = lambda _: gate.wait(2) or []
        self.manager.command(dict(action='discover'))
        try:
            with self.assertRaises(ValueError):
                self.manager.command(dict(action='discover'))
        finally:
            gate.set()
            self.manager.worker.join(2)

    def test_refresh_is_throttled_and_detects_source_change(self):
        self.play()
        self.provider.connection.owned = False
        self.manager.refresh()
        self.manager.worker.join(2)
        self.assertFalse(self.manager.view()['session']['owned'])
        with patch.object(self.manager, '_start') as start:
            self.manager.refresh()
            start.assert_not_called()

    def test_control_waits_for_background_status_without_rejecting_the_click(self):
        self.play()
        entered, release, requested, done = [threading.Event() for _ in range(4)]
        original_status = self.provider.connection.status
        def delayed_status(url):
            entered.set()
            release.wait(2)
            return original_status(url)
        self.provider.connection.status = delayed_status
        self.manager.refresh()
        self.assertTrue(entered.wait(1))
        self.assertFalse(self.manager.view()['busy'])
        errors = []
        def request():
            requested.set()
            try:
                self.manager.command(dict(action='mute', value=True))
            except Exception as error:
                errors.append(error)
            finally:
                done.set()
        control = threading.Thread(target=request)
        control.start()
        try:
            self.assertTrue(requested.wait(1))
            self.assertFalse(done.wait(.1), 'Control must wait while status owns the connection')
        finally:
            release.set()
            control.join(2)
            self.manager.worker.join(2)
        self.assertTrue(done.is_set())
        self.assertEqual(errors, [])
        self.assertEqual(self.provider.connection.commands, [('mute', True)])


class AddressAndAdapterTests(unittest.TestCase):
    def test_addresses_reject_non_lan_and_url_targets(self):
        for host in ('127.0.0.1', '::1', '0.0.0.0', '8.8.8.8', '169.254.169.254',
                     'https://192.168.1.2', 'speaker.local', '224.0.0.251'):
            with self.subTest(host=host), self.assertRaises(ValueError):
                local_address(host)
        self.assertEqual(local_address('192.168.1.20'), '192.168.1.20')

    def test_url_uses_current_ports_filename_and_override(self):
        self.assertEqual(stream_url(SETTINGS, 'fd00::10'), 'http://[fd00::10]:8001/vinyl.mp3')
        self.assertEqual(stream_url({**SETTINGS, 'https_host':'vinylpi.example.test'}, '192.168.1.2'), 'http://vinylpi.example.test:8001/vinyl.mp3')
        self.assertEqual(stream_url({**SETTINGS, 'https_host':'fd00::5'}, '192.168.1.2'), 'http://[fd00::5]:8001/vinyl.mp3')
        self.assertEqual(stream_url({**SETTINGS, 'base':'https://audio.example.test'}, '192.168.1.2'), 'https://audio.example.test/vinyl.mp3')
        with self.assertRaises(ValueError):
            stream_url(SETTINGS, '127.0.0.1')

    def test_cast_connection_outlives_closed_discovery(self):
        @dataclass(frozen=True)
        class Endpoint:
            host: str
            port: int
        @dataclass(frozen=True)
        class Info:
            services: set
            host: str = DEVICE.host
            port: int = 8009
        cast = MagicMock()
        library = SimpleNamespace(get_chromecast_from_cast_info=MagicMock(return_value=cast))
        provider = CastProvider()
        provider.infos[DEVICE.id] = Info({'closed-mdns-service'})
        provider.zc = object()
        with patch.dict('sys.modules', {'pychromecast':library, 'pychromecast.models':SimpleNamespace(HostServiceInfo=Endpoint)}):
            provider.connect(DEVICE)
        args, _ = library.get_chromecast_from_cast_info.call_args
        self.assertIsNone(args[1])
        self.assertEqual(args[0].services, {Endpoint(DEVICE.host, 8009)})
        cast.wait.assert_called_once_with(timeout=15)

    def test_google_cast_uses_live_mp3_and_metadata_without_track_reload(self):
        cast = MagicMock()
        cast.media_controller.status.content_id = 'http://192.168.1.10:8001/vinyl.mp3'
        cast.media_controller.status.player_state = 'PLAYING'
        cast.status.app_id = 'CC1AD845'
        session = CastSession(cast)
        session.play('http://192.168.1.10:8001/vinyl.mp3', dict(title='Artist - Song', artwork='https://example.test/cover.jpg'))
        args, kwargs = cast.media_controller.play_media.call_args
        self.assertEqual(args[1], 'audio/mpeg')
        self.assertEqual(kwargs['stream_type'], 'LIVE')
        self.assertEqual(kwargs['metadata']['title'], 'Song')
        self.assertEqual(kwargs['metadata']['artist'], 'Artist')
        cast.media_controller.status.content_id = args[0]
        cast.media_controller.status.player_state = 'PLAYING'
        cast.status.volume_level = 0.25
        self.assertTrue(session.status(args[0])['owned'])
        session.command('volume', 30)
        cast.set_volume.assert_called_once_with(0.3)
        self.assertEqual(cast.media_controller.play_media.call_count, 1)
        cast.status.app_id = 'ANOTHER_APP'
        self.assertFalse(session.status(args[0])['owned'])


class ProtocolIsolationTests(unittest.TestCase):
    def test_one_broken_protocol_does_not_hide_other_discovered_players(self):
        cast, airplay = FakeProvider(), FakeProvider()
        airplay.label = 'AirPlay'
        airplay.discover = MagicMock(side_effect=OSError('unreachable'))
        manager = PlaybackManager(lambda: SETTINGS, lambda: {}, providers={'cast':cast,'airplay':airplay})
        self.addCleanup(manager.close)
        manager.command(dict(action='discover'))
        manager.worker.join(2)
        self.assertEqual(manager.view()['devices'][0]['id'], DEVICE.id)
        self.assertIn('AirPlay', manager.view()['error'])
