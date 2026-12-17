"""Slow Cast receivers must not produce early errors or lose their controller."""
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from vinylpi.casting import CastSession, CastStartupTimeout, Device, PlaybackManager

URL = 'http://192.168.1.10:8001/vinyl.mp3'


class CastStartupTests(unittest.TestCase):
    def cast(self):
        cast = MagicMock()
        cast.media_controller.status = SimpleNamespace(content_id=URL, player_state='BUFFERING')
        cast.status = SimpleNamespace(app_id='RECEIVER', volume_level=.3, volume_muted=False)
        cast.socket_client.is_connected = True
        return cast

    def test_twenty_second_start_waits_through_buffering_and_sends_load_once(self):
        cast = self.cast()
        session = CastSession(cast)
        clock = [0.0]
        def advance(seconds):
            clock[0] += seconds
            if clock[0] >= 20:
                cast.media_controller.status.player_state = 'PLAYING'
        with patch('vinylpi.casting.time.monotonic', side_effect=lambda: clock[0]), \
                patch('vinylpi.casting.threading.Event') as event:
            event.return_value.wait.side_effect = advance
            session.play(URL, {})
        self.assertGreaterEqual(clock[0], 20)
        self.assertLess(clock[0], 45)
        self.assertTrue(session.status(URL)['owned'])
        self.assertEqual(cast.media_controller.play_media.call_count, 1)

    def test_timeout_is_bounded_and_late_confirmation_recovers_without_reload(self):
        cast = self.cast()
        cast.media_controller.status.content_id = 'http://other.example/music.mp3'
        session = CastSession(cast)
        clock = [0.0]
        with patch('vinylpi.casting.time.monotonic', side_effect=lambda: clock[0]), \
                patch('vinylpi.casting.threading.Event') as event:
            event.return_value.wait.side_effect = lambda seconds: clock.__setitem__(0, clock[0]+seconds)
            with self.assertRaises(CastStartupTimeout):
                session.play(URL, {})
        self.assertGreaterEqual(clock[0], 45)
        self.assertLess(clock[0], 45.2)
        self.assertFalse(session.status(URL)['owned'])
        cast.media_controller.status.content_id = URL
        cast.media_controller.status.player_state = 'PLAYING'
        self.assertTrue(session.status(URL)['owned'])
        self.assertEqual(cast.media_controller.play_media.call_count, 1)
        cast.status.app_id = 'ANOTHER_APP'
        self.assertFalse(session.status(URL)['owned'])

    def test_closed_socket_fails_promptly_instead_of_waiting_full_startup(self):
        cast = self.cast()
        cast.socket_client.is_connected = False
        with patch('vinylpi.casting.threading.Event') as event:
            with self.assertRaises(OSError):
                CastSession(cast).play(URL, {})
            event.return_value.wait.assert_not_called()

    def test_manager_retains_timed_out_controller_and_restores_late_playback(self):
        cast = self.cast()
        cast.media_controller.status.content_id = ''
        session = CastSession(cast)
        def slow_play(url, metadata):
            session.requested_url, session.awaiting_start = url, True
            raise CastStartupTimeout('Playback was not confirmed within 45 seconds.')
        session.play = slow_play
        provider = MagicMock()
        provider.connect.return_value = session
        manager = PlaybackManager(lambda: dict(port=8001, mount='vinyl.mp3', base=''), lambda: {},
                                  providers={'cast': provider}, route=lambda _: '192.168.1.10')
        self.addCleanup(manager.close)
        device = Device('cast:slow', 'cast', 'Slow speaker', '192.168.1.20')
        manager.devices[device.id] = device
        manager.command(dict(action='play', device=device.id))
        manager.worker.join(2)
        self.assertEqual(manager.view()['sessions'][0]['phase'], 'unavailable')
        cast.disconnect.assert_not_called()
        cast.media_controller.status.content_id = URL
        cast.media_controller.status.player_state = 'PLAYING'
        manager._refresh()
        self.assertTrue(manager.view()['sessions'][0]['owned'])
        self.assertEqual(manager.view()['sessions'][0]['phase'], 'playing')
        self.assertEqual(manager.view()['error'], '')
        self.assertEqual(provider.connect.call_count, 1)


if __name__ == '__main__':
    unittest.main()
