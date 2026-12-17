"""Per-player actions must leave other receivers and sources alone."""
import unittest

from vinylpi.casting import Device, PlaybackManager


class Receiver:
    def __init__(self, devices, fail=False):
        self.devices, self.fail = devices, fail
        self.owned, self.closed = True, False
        self.values = {device.id: dict(volume=20, muted=False) for device in devices}
        self.commands = []

    def play(self, url, metadata):
        self.url = url
        if self.fail:
            raise OSError('unreachable')

    def status(self, url):
        if self.closed:
            raise OSError('offline')
        values = self.values[self.devices[0].id]
        result = dict(owned=self.owned, phase='playing', **values)
        if len(self.devices) > 1:
            result['members'] = [dict(id=device.id, name=device.name, owned=self.owned, phase='playing', **self.values[device.id])
                                 for device in self.devices]
        return result

    def command(self, action, value=None):
        self.commands.append((action, value))
        if action in ('volume', 'mute'):
            for item in self.values.values():
                item['volume' if action == 'volume' else 'muted'] = value

    def command_member(self, ident, action, value):
        self.commands.append((ident, action, value))
        self.values[ident]['volume' if action == 'volume' else 'muted'] = value

    def close(self):
        self.closed = True


class Provider:
    def __init__(self, protocol):
        self.key, self.label = protocol, protocol
        self.items = [Device(protocol+':'+str(i), protocol, protocol+' '+str(i), '192.168.1.'+str(20+i), paired=True) for i in range(1, 8)]
        self.started = []
        self.fail = False

    def available(self):
        return True

    def discover(self, hosts):
        return self.items

    def connect(self, device):
        receiver = Receiver([device], self.fail)
        self.started.append(receiver)
        return receiver

    def connect_group(self, devices):
        receiver = Receiver(devices, self.fail)
        self.started.append(receiver)
        return receiver

    def close(self):
        pass


class MultiplePlayerTests(unittest.TestCase):
    def setUp(self):
        self.cast, self.airplay = Provider('cast'), Provider('airplay')
        self.manager = PlaybackManager(lambda: dict(port=8001, mount='vinyl.mp3', base=''), lambda: {},
                                       providers={'cast': self.cast, 'airplay': self.airplay}, route=lambda _: '192.168.1.10')
        self.addCleanup(self.manager.close)
        self.command('discover')

    def command(self, action, device=None, **extra):
        self.manager.command(dict(action=action, **({'device': device} if device else {}), **extra))
        self.manager.worker.join(2)
        self.assertFalse(self.manager.worker.is_alive())
        return self.manager.view()

    def test_second_cast_and_stop_leave_first_receiver_playing(self):
        self.command('play', 'cast:1')
        first = self.cast.started[-1]
        self.command('play', 'cast:2')
        second = self.cast.started[-1]
        self.assertEqual(len(self.manager.view()['sessions']), 2)
        self.assertFalse(first.closed)
        self.command('stop', 'cast:2')
        self.assertTrue(second.closed)
        self.assertFalse(first.closed)
        self.assertEqual(first.commands, [])
        self.assertEqual(self.manager.view()['sessions'][0]['device']['id'], 'cast:1')

    def test_volume_and_mute_target_only_the_requested_cast_player(self):
        self.command('play', 'cast:1')
        self.command('play', 'cast:2')
        self.command('volume', 'cast:2', value=39)
        self.command('mute', 'cast:2', value=True)
        self.assertEqual(self.cast.started[0].commands, [])
        self.assertEqual(self.cast.started[1].commands, [('volume', 39), ('mute', True)])
        self.command('play', 'cast:2')
        self.assertEqual(len(self.cast.started), 2)  # duplicate Play is idempotent
        with self.assertRaises(ValueError):
            self.manager._control('stop', None)  # no ambiguous legacy Stop

    def test_cast_and_airplay_run_together_and_stop_is_scoped(self):
        self.command('play', 'cast:1')
        first = self.cast.started[-1]
        self.command('play', 'airplay:1')
        self.command('play', 'airplay:2')
        self.assertEqual(len(self.manager.view()['sessions']), 3)
        self.command('stop', 'airplay:1')
        self.assertEqual({s['device']['id'] for s in self.manager.view()['sessions']}, {'cast:1', 'airplay:2'})
        self.assertFalse(first.closed)
        self.assertEqual(first.commands, [])

    def test_airplay_add_remove_preserve_per_player_volume_and_mute(self):
        self.command('play', 'airplay:1')
        self.command('volume', 'airplay:1', value=32)
        self.command('mute', 'airplay:1', value=True)
        first = self.airplay.started[-1]
        self.command('play', 'airplay:2')
        self.assertTrue(first.closed)
        together = self.airplay.started[-1]
        self.assertEqual(together.values['airplay:1'], dict(volume=32, muted=True))
        self.command('volume', 'airplay:2', value=46)
        self.assertEqual(together.values['airplay:1']['volume'], 32)
        self.command('stop', 'airplay:1')
        remaining = self.airplay.started[-1]
        self.assertTrue(together.closed)
        self.assertEqual([d.id for d in remaining.devices], ['airplay:2'])
        self.assertEqual(remaining.values['airplay:2']['volume'], 46)

    def test_one_unreachable_output_does_not_break_other_controls_or_refresh(self):
        self.command('play', 'cast:1')
        self.command('play', 'cast:2')
        self.cast.started[0].closed = True
        self.manager._refresh()
        sessions = self.manager.view()['sessions']
        self.assertEqual(sessions[0]['phase'], 'unavailable')
        self.assertEqual(sessions[1]['phase'], 'playing')
        self.command('volume', 'cast:2', value=42)
        self.command('stop', 'cast:1')
        self.assertEqual(self.manager.view()['sessions'][0]['device']['id'], 'cast:2')
        self.assertFalse(self.cast.started[1].closed)

    def test_foreign_source_is_not_stopped_and_is_not_readded_on_airplay_change(self):
        self.command('play', 'cast:1')
        cast = self.cast.started[-1]
        cast.owned = False
        self.command('stop', 'cast:1')
        self.assertEqual(cast.commands, [])
        self.command('play', 'airplay:1')
        previous = self.airplay.started[-1]
        previous.owned = False
        self.command('play', 'airplay:2')
        self.assertEqual(previous.commands, [])
        self.assertEqual([d.id for d in self.airplay.started[-1].devices], ['airplay:2'])

    def test_failed_new_cast_does_not_stop_a_healthy_output(self):
        self.command('play', 'cast:1')
        healthy = self.cast.started[-1]
        self.cast.fail = True
        self.command('play', 'cast:2')
        self.assertFalse(healthy.closed)
        self.assertTrue(self.cast.started[-1].closed)
        self.assertEqual(self.manager.view()['sessions'][0]['phase'], 'playing')

    def test_six_airplay_limit_rejects_without_stopping_existing_audio(self):
        for i in range(1, 7):
            self.command('play', 'airplay:'+str(i))
        current = self.airplay.started[-1]
        self.command('play', 'airplay:7')
        self.assertFalse(current.closed)
        self.assertEqual(len(self.airplay.started), 6)
        self.assertTrue(all(s['owned'] for s in self.manager.view()['sessions']))

    def test_total_player_limit_keeps_existing_transports_running(self):
        for i in range(1, 8):
            self.command('play', 'cast:'+str(i))
        self.command('play', 'airplay:1')
        self.command('play', 'airplay:2')
        self.assertEqual(len(self.manager.view()['sessions']), 8)
        self.assertTrue(all(row['owned'] for row in self.manager.view()['sessions']))
        self.assertTrue(all(not item.closed for item in self.cast.started+self.airplay.started))
        self.assertIn('8 players', self.manager.view()['error'])

    def test_connection_setup_failure_can_be_disconnected(self):
        def fail(_):
            raise OSError('connection refused')
        self.cast.connect = fail
        self.command('play', 'cast:1')
        self.assertEqual(self.manager.view()['sessions'][0]['phase'], 'unavailable')
        self.command('stop', 'cast:1')
        self.assertEqual(self.manager.view()['sessions'], [])

    def test_group_configuration_and_bulk_play_requests_are_removed(self):
        for action in ('save-group', 'delete-group', 'play-group'):
            with self.assertRaises(ValueError):
                self.manager.command(dict(action=action))
        self.assertNotIn('groups', self.manager.view())
        for body in (dict(action='play', device='unknown'), dict(action='play', devices=['cast:1'])):
            with self.assertRaises(ValueError):
                self.manager.command(body)


if __name__ == '__main__':
    unittest.main()
