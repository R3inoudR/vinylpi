import io
import os
import threading
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from vinylpi.airplay import AirPlaySession
from vinylpi.airplay_group import AirPlayGroupSession, GroupPlaybackError, clock_available
from vinylpi.casting import Device, PlaybackManager


class Member:
    def __init__(self, ident):
        self.device = Device('airplay:' + ident, 'airplay', ident, '192.168.1.20')
        self.failed, self.buffered, self.clock_ready, self.started = [threading.Event() for _ in range(4)]
        self.buffered.set()
        self.clock_ready.set()
        self.owned, self.pair_required, self.closed = True, False, False
        self.process = SimpleNamespace(stdin=MagicMock())
        self.commands, self.scheduled_start = [], None

    def prepare(self, **kwargs):
        self.prepared = kwargs

    def _send(self, text):
        self.commands.append(text)
        self.scheduled_start = int(text.splitlines()[0].split('=')[1])
        self.started.set()

    def update_metadata(self, metadata):
        self.metadata = metadata

    def status(self, url):
        return dict(owned=self.owned, phase='playing', volume=20, muted=False)

    def command(self, action, value):
        self.commands.append((action, value))

    def close(self):
        self.closed = True


class GroupTests(unittest.TestCase):
    def group(self):
        members = [Member('one'), Member('two')]
        group = AirPlayGroupSession(members, '/usr/bin/ffmpeg')
        self.addCleanup(group.close)
        return group, members

    def test_shared_start_one_decoder_and_member_status(self):
        group, members = self.group()
        feed = MagicMock()
        feed.poll.return_value = None
        with patch('vinylpi.airplay_group.clock_available', return_value=True), \
                patch('vinylpi.airplay_group.os.set_blocking'), \
                patch('vinylpi.airplay_group.subprocess.Popen', return_value=feed) as decoder, \
                patch('vinylpi.airplay_group.threading.Thread'):
            group.play('http://192.168.1.10:8001/vinyl.mp3', {'title': 'Artist - Song'})
        decoder.assert_called_once()
        self.assertEqual(members[0].commands, members[1].commands)
        self.assertGreater(members[0].scheduled_start, 0)
        self.assertEqual(members[0].prepared, {'grouped': True})
        self.assertEqual(len(group.status('unused')['members']), 2)
        group.command('volume', 35)
        self.assertEqual([member.commands[-1] for member in members], [('volume', 35)] * 2)

    def test_corrected_anchor_aborts_every_receiver(self):
        group, members = self.group()
        original = members[1]._send
        def corrected(text):
            original(text)
            members[1].scheduled_start += 100
        members[1]._send = corrected
        with patch('vinylpi.airplay_group.clock_available', return_value=True), \
                patch('vinylpi.airplay_group.os.set_blocking'), \
                patch('vinylpi.airplay_group.subprocess.Popen'), \
                patch('vinylpi.airplay_group.threading.Thread'):
            with self.assertRaises(GroupPlaybackError):
                group.play('http://192.168.1.10:8001/vinyl.mp3', {})
        self.assertTrue(all(member.closed for member in members))

    def test_missing_clock_fails_before_receiver_or_decoder_start(self):
        group, members = self.group()
        with patch('vinylpi.airplay_group.clock_available', return_value=False), \
                patch('vinylpi.airplay_group.subprocess.Popen') as decoder:
            with self.assertRaisesRegex(GroupPlaybackError, 'clock'):
                group.play('unused', {})
        decoder.assert_not_called()
        self.assertTrue(all(not hasattr(member, 'prepared') for member in members))

    def test_member_loss_closes_the_entire_group(self):
        group, members = self.group()
        members[1].owned = False
        with self.assertRaises(OSError):
            group.status('unused')
        self.assertTrue(all(member.closed for member in members))

    def test_start_deadline_does_not_wait_forever(self):
        group, members = self.group()
        members[1].clock_ready.clear()
        with self.assertRaises(TimeoutError):
            group._wait(lambda: all(s.clock_ready.is_set() for s in members), 0)

    def test_metadata_failure_does_not_stop_other_members(self):
        group, members = self.group()
        members[0].update_metadata = MagicMock(side_effect=OSError('offline artwork'))
        group.update_metadata({'title': 'New song'})
        self.assertEqual(members[1].metadata['title'], 'New song')
        self.assertFalse(group.stopping.is_set())

    @unittest.skipUnless(os.name == 'posix', 'POSIX audio pipes')
    def test_partial_pipe_writes_send_identical_pcm_to_each_receiver(self):
        group, members = self.group()
        reads = []
        for member in members:
            read_fd, write_fd = os.pipe()
            member.process.stdin = os.fdopen(write_fd, 'wb', buffering=0)
            reads.append(read_fd)
            self.addCleanup(os.close, read_fd)
            self.addCleanup(member.process.stdin.close)
        original = os.write
        with patch('vinylpi.airplay_group.os.write', side_effect=lambda fd, data: original(fd, data[:7])):
            group._broadcast(b'abcdefgh' * 100)
        self.assertEqual(os.read(reads[0], 800), b'abcdefgh' * 100)
        self.assertEqual(os.read(reads[1], 800), b'abcdefgh' * 100)

    def test_stalled_pipe_times_out_instead_of_dropping_audio(self):
        group, _ = self.group()
        group.phase = 'playing'
        with patch('vinylpi.airplay_group.time.monotonic', side_effect=[0, 4]):
            with self.assertRaises(TimeoutError):
                group._broadcast(b'abcd')

    def test_initial_clock_lock_is_allowed_longer_than_the_runtime_stall_limit(self):
        group, _ = self.group()
        with patch('vinylpi.airplay_group.time.monotonic', side_effect=[0, 4, 31]), \
                patch('vinylpi.airplay_group.select.select', return_value=([], [], [])) as writable:
            with self.assertRaises(TimeoutError):
                group._broadcast(b'abcd')
        writable.assert_called_once()

    def test_group_parser_waits_for_coordinator(self):
        member = AirPlaySession('helper', 'decoder', Member('one').device, {}, 'identity')
        member.grouped = True
        member.process = MagicMock(stdout=io.BytesIO(
            b'[STATUS] clock_ready mode=ptp state=probing\n[STATUS] audio buffered_ms=10\n'
            b'[STATUS] clock_ready mode=ptp state=ready\n'
            b'[STATUS] started requested_unix_ms=12345 at_unix_ms=12345\n'))
        member._send = MagicMock()
        member._read()
        member._send.assert_not_called()
        self.assertTrue(member.buffered.is_set())
        self.assertTrue(member.clock_ready.is_set())
        self.assertEqual(member.scheduled_start, 12345)

    def test_api_rejects_mixed_unknown_duplicate_and_oversized_selections(self):
        manager = PlaybackManager(lambda: {}, lambda: {}, providers={})
        self.addCleanup(manager.close)
        manager.devices = {device.id: device for device in [Member('one').device, Member('two').device,
                           Device('cast:one', 'cast', 'Cast', '192.168.1.21')]}
        selections = [None, [], ['airplay:one'], ['airplay:one'] * 2,
                      ['airplay:one', 'cast:one'], ['airplay:one', 'unknown'], list(map(str, range(7))), [[], {}]]
        for selection in selections:
            with self.subTest(selection=selection), self.assertRaises(ValueError):
                manager.command(dict(action='play-group', devices=selection))
        self.assertIsNone(manager.worker)

    def test_member_volume_and_mute_target_only_the_selected_receiver(self):
        group, members = self.group()
        group.command_member(members[0].device.id, 'volume', 37)
        group.command_member(members[1].device.id, 'mute', True)
        self.assertEqual(members[0].commands, [('volume', 37)])
        self.assertEqual(members[1].commands, [('mute', True)])
        with self.assertRaises(ValueError):
            group.command_member('unknown', 'volume', 50)
        with self.assertRaises(ValueError):
            group.command_member(members[0].device.id, 'stop', None)

    @unittest.skipUnless(os.name == 'posix', 'POSIX sender integration')
    def test_real_process_pipeline_with_fake_receivers_and_decoder(self):
        # Only local pipes/files: no socket, speaker, TV or live stream is opened.
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            helper = root / 'receiver'
            helper.write_text(f'#!{sys.executable}\n' + '''
import os,sys,threading
from pathlib import Path
pipe=sys.argv[sys.argv.index('--cmdpipe')+1]
def commands():
 with open(pipe) as source:
  start=0
  for line in source:
   if line.startswith('START_UNIX_MS='):start=int(line.split('=')[1])
   if line.strip()=='ACTION=START':print(f'[STATUS] started requested_unix_ms={start} at_unix_ms={start}',flush=True)
threading.Thread(target=commands,daemon=True).start()
print('[STATUS] clock_ready mode=ptp state=ready',flush=True)
with open(Path(__file__).parent/sys.argv[-1],'wb',buffering=0) as target:
 first=True
 while True:
  data=os.read(0,4096)
  if not data:break
  target.write(data)
  if first:print('[STATUS] audio buffered_ms=10',flush=True);first=False
''', encoding='utf8')
            decoder = root / 'decoder'
            decoder.write_text(f'#!{sys.executable}\n' + '''
import os,time
while True:
 os.write(1,bytes(range(256))*4)
 time.sleep(.01)
''', encoding='utf8')
            helper.chmod(0o755)
            decoder.chmod(0o755)
            sessions = [AirPlaySession(str(helper), str(decoder),
                                      Device('airplay:' + str(index), 'airplay', 'Receiver', '192.168.1.' + str(index)),
                                      dict(port=7000, protocol='airplay2', txt={}), 'test') for index in (21, 22)]
            group = AirPlayGroupSession(sessions, str(decoder))
            try:
                with patch('vinylpi.airplay_group.clock_available', return_value=True):
                    group.play('unused fake URL', {'title': 'Test track'})
                self.assertEqual(group.status('unused')['phase'], 'playing')
                limit = time.monotonic() + 3
                outputs = [root / session.device.host for session in sessions]
                while time.monotonic() < limit and any(not p.exists() or p.stat().st_size < 4096 for p in outputs):
                    time.sleep(.01)
                group.close()
                for session in sessions:
                    self.assertIsNotNone(session.process.poll())
                    self.assertIsNone(session.folder)
                data = outputs[0].read_bytes()
                self.assertGreaterEqual(len(data), 4096)
                self.assertEqual(data[:4096], bytes(range(256))*16)
                other = outputs[1].read_bytes()
                common = min(len(data), len(other))
                self.assertGreaterEqual(common, 4096)
                self.assertEqual(data[:common], other[:common])
                self.assertIsNotNone(group.feed.poll())
            finally:
                group.close()

    def test_stale_shared_memory_does_not_count_as_a_running_clock(self):
        with patch('vinylpi.airplay_group.Path.exists', return_value=True), \
                patch('vinylpi.airplay_group.subprocess.run', return_value=SimpleNamespace(returncode=3)):
            self.assertFalse(clock_available())


if __name__ == '__main__':
    unittest.main()
