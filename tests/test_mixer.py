import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from vinylpi.mixer import capture_path, restore, main
from scripts.configure import capture_probe_with_profile


class MixerTests(unittest.TestCase):
    def test_main_does_not_log_unexpected_exception_details(self):
        with patch.dict('os.environ', {'CREDENTIALS_DIRECTORY':'/test'}, clear=True), \
                patch('vinylpi.mixer.restore', side_effect=ValueError('sensitive-context')), \
                self.assertLogs('vinylpi.mixer', level='ERROR') as logs, \
                self.assertRaises(SystemExit) as stopped:
            main()
        self.assertEqual(stopped.exception.code, 1)
        self.assertNotIn('sensitive-context', '\n'.join(logs.output))
        self.assertIn('restore operation failed', '\n'.join(logs.output))

    def test_main_fails_before_restore_without_credential(self):
        with patch.dict('os.environ', {}, clear=True), \
                patch('vinylpi.mixer.restore') as run, \
                self.assertLogs('vinylpi.mixer', level='ERROR') as logs, \
                self.assertRaises(SystemExit):
            main()
        run.assert_not_called()
        self.assertIn('Mixer credential is unavailable', '\n'.join(logs.output))

    def test_installer_snapshots_before_opening_capture(self):
        calls = []
        def run(args, **_kwargs):
            calls.append(args[0])
            if args[0] == '/usr/sbin/alsactl':
                Path(args[args.index('-f')+1]).write_bytes(b'known-good-controls')
            elif args[0] == 'arecord':
                self.assertEqual(calls, ['/usr/sbin/alsactl', 'arecord'])
                self.assertEqual(args[-1], '/dev/null')
        with patch('scripts.configure.subprocess.run', side_effect=run):
            self.assertEqual(capture_probe_with_profile('hw:CARD=Test,DEV=0'), b'known-good-controls')

    def test_card_selection_rejects_paths_and_shell_tokens(self):
        self.assertEqual(capture_path('plughw:CARD=Other_USB,DEV=2', Path('/test')),
                         ('Other_USB', Path('/test/Other_USB/pcm2c')))
        for device in ('hw:CARD=../../etc,DEV=0', 'hw:CARD=USB;bad,DEV=0', 'default'):
            with self.subTest(device=device), self.assertRaises(ValueError):
                capture_path(device)

    def test_restore_waits_for_capture_and_limits_selected_card(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            profile = root / 'profile.state'
            profile.write_text('saved state')
            pcm = root / 'Test/pcm1c/sub0'
            pcm.mkdir(parents=True)
            status = pcm / 'status'
            status.write_text('closed\n')
            def start_capture(_delay):
                status.write_text('state: RUNNING\n')
            with patch('vinylpi.mixer.subprocess.run') as run, patch('vinylpi.mixer.time.sleep', side_effect=start_capture):
                restore('hw:CARD=Test,DEV=1', profile, proc=root)
            args = run.call_args.args[0]
            self.assertEqual(args[-2:], ['restore', 'Test'])
            self.assertIn('--no-lock', args)
            self.assertIn('--no-init-fallback', args)
            self.assertIn('--pedantic', args)
            self.assertEqual(args[args.index('-f')+1], str(profile))
            self.assertNotIn('store', args)

    def test_missing_profile_and_capture_timeout_fail_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaises(ValueError):
                restore('hw:CARD=Test,DEV=0', root/'missing', proc=root)
            profile = root/'profile.state'
            profile.write_text('saved state')
            with patch('vinylpi.mixer.subprocess.run') as run:
                with self.assertRaises(TimeoutError):
                    restore('hw:CARD=Test,DEV=0', profile, proc=root, timeout=0)
                run.assert_not_called()
