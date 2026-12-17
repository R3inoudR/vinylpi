import hashlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from vinylpi.airplay import AirPlayProvider, AirPlaySession, NoRedirect, clean, terminate
from vinylpi.casting import Device, PlaybackManager
from scripts.install_airplay import download, install


DEVICE = Device('airplay:tv', 'airplay', 'Example TV', '192.168.1.20')
INFO = dict(port=7000, txt={}, protocol='airplay2')


class AirPlayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def session(self):
        return AirPlaySession('/trusted/cliairplay', '/usr/bin/ffmpeg', DEVICE, INFO, 'AB' * 8)

    def test_metadata_cannot_inject_commands_and_does_not_restart_audio(self):
        session = self.session()
        session._send = MagicMock()
        session.update_metadata(dict(title='Artist - Track\nACTION=STOP\x00'))
        command = session._send.call_args.args[0]
        self.assertNotIn('\nACTION=STOP', command)
        self.assertEqual(command.count('\nACTION='), 1)
        self.assertIn('ACTION=SENDMETA\n', command)
        self.assertIn('ARTIST=Artist\n', command)
        session.update_metadata(dict(title='Artist - Track\nACTION=STOP\x00'))
        self.assertEqual(session._send.call_count, 1)
        self.assertEqual(len(clean('x' * 400)), 300)

    def test_mute_restores_the_requested_volume(self):
        session = self.session()
        session._send = MagicMock()
        session.command('volume', 35)
        session.command('mute', True)
        session.command('volume', 45)
        session.command('mute', False)
        self.assertEqual([call.args[0] for call in session._send.call_args_list],
                         ['VOLUME=35\n', 'VOLUME=0\n', 'VOLUME=0\n', 'VOLUME=45\n'])

    def test_audio_start_waits_for_buffer_and_receiver_ack(self):
        session = self.session()
        session.process = MagicMock(stdout=io.BytesIO(
            b'[STATUS] connected\n[STATUS] audio buffered_ms=10\n[STATUS] started requested_unix_ms=0 at_unix_ms=1\n'))
        session._send = MagicMock()
        session._read()
        session._send.assert_called_once_with('START_UNIX_MS=0\nACTION=START\n')
        self.assertTrue(session.started.is_set())

    def test_external_sender_releases_ownership(self):
        session = self.session()
        session.process = MagicMock(stdout=io.BytesIO(b'[STATUS] receiver_closed\n'))
        session._read()
        self.assertFalse(session.status('unused')['owned'])
        self.assertEqual(session.status('unused')['phase'], 'released')

    def test_process_failure_never_reports_playing(self):
        session = self.session()
        session.process = MagicMock(stdout=io.BytesIO(b'[ERROR] pair-verify failed 401\n'))
        session._read()
        self.assertTrue(session.pair_required)
        with self.assertRaises(OSError):
            session.status('unused')

    @unittest.skipUnless(hasattr(os, 'mkfifo'), 'POSIX sender runtime')
    def test_failed_start_removes_fifo_and_children(self):
        session = self.session()
        with patch('vinylpi.airplay.subprocess.Popen', side_effect=OSError('spawn failed')):
            with self.assertRaises(OSError):
                session.play('http://192.168.1.10:8001/vinyl.mp3', {})
        self.assertIsNone(session.pipe)
        self.assertIsNone(session.folder)

    def test_termination_escalates_and_reaps_process(self):
        import subprocess
        process = MagicMock()
        process.poll.return_value = None
        process.wait.side_effect = [subprocess.TimeoutExpired('helper', 2), 0]
        terminate(process)
        process.terminate.assert_called_once()
        process.kill.assert_called_once()
        self.assertEqual(process.wait.call_count, 2)

    def test_identity_credentials_persist_privately_and_forget(self):
        path = Path(self.tmp.name) / 'credentials.json'
        provider = AirPlayProvider(path)
        provider.saved[DEVICE.id] = 'a' * 192
        provider._save()
        restored = AirPlayProvider(path)
        self.assertEqual(restored.identity, provider.identity)
        self.assertEqual(restored.saved, provider.saved)
        self.assertIsNone(restored.pairing())
        restored.forget(DEVICE)
        self.assertEqual(json.loads(path.read_text())['credentials'], {})
        if os.name == 'posix':
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_cancel_pairing_reaps_process_and_clears_private_material(self):
        provider = AirPlayProvider()
        provider.pair_process = MagicMock()
        provider.pair_process.poll.return_value = 0
        provider.pair_state = dict(device=DEVICE.id, phase='pin')
        provider.pair_secret = 'a' * 192
        provider.cancel_pairing()
        self.assertIsNone(provider.pairing())
        self.assertEqual(provider.pair_secret, '')

    def test_provider_shutdown_cancels_an_inflight_sender(self):
        provider = AirPlayProvider()
        provider.infos[DEVICE.id] = INFO
        with patch('vinylpi.airplay.AirPlaySession') as constructor:
            connection = provider.connect(DEVICE)
            provider.close()
            connection.close.assert_called_once()
            constructor.assert_called_once()

    def test_manual_probe_never_follows_redirects(self):
        self.assertIsNone(NoRedirect().redirect_request(None, None, None, None, None, None))

    @unittest.skipUnless(os.name == 'posix', 'POSIX install permissions')
    def test_private_installer_umask_does_not_hide_helper_from_web_user(self):
        target = Path(self.tmp.name) / 'airplay'
        previous = os.umask(0o077)
        try:
            with patch('scripts.install_airplay.platform.machine', return_value='aarch64'), \
                    patch('scripts.install_airplay.download', return_value=b'verified asset'):
                install(target)
        finally:
            os.umask(previous)
        self.assertEqual(target.stat().st_mode & 0o777, 0o755)
        self.assertEqual((target / 'cliairplay').stat().st_mode & 0o777, 0o755)
        self.assertEqual((target / 'LICENSE').stat().st_mode & 0o777, 0o644)

    def test_installer_refuses_wrong_binary_checksum(self):
        response = MagicMock()
        response.__enter__.return_value.read.return_value = b'wrong binary'
        with patch('scripts.install_airplay.urllib.request.urlopen', return_value=response):
            with self.assertRaises(ValueError):
                download('cliairplay-linux-aarch64', hashlib.sha256(b'expected').hexdigest())

    def test_pair_request_validation_and_no_secret_in_view(self):
        provider = AirPlayProvider()
        provider.available = lambda: True
        provider.infos[DEVICE.id] = INFO
        provider.saved[DEVICE.id] = 'a' * 192
        manager = PlaybackManager(lambda: {}, lambda: {}, providers={'airplay': provider})
        self.addCleanup(manager.close)
        manager.devices[DEVICE.id] = DEVICE
        for pin in ['1234\nACTION=STOP', 1234, 'not a pin', '12345']:
            with self.subTest(pin=pin), self.assertRaises(ValueError):
                manager.command(dict(action='pair', device=DEVICE.id, pin=pin))
        self.assertNotIn('a' * 192, json.dumps(manager.view()))


if __name__ == '__main__':
    unittest.main()
