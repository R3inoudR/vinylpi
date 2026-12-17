"""Exercise the updater against a legacy filesystem; never call real systemd/pip."""
import configparser
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.name == 'posix' and shutil.which('bash'), 'Linux shell integration')
class PlaybackUpdaterTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.source = self.root / 'source'
        self.source.mkdir()
        for name in ('vinylpi', 'web/app', 'systemd', 'scripts', 'constraints'):
            shutil.copytree(REPO / name, self.source / name)
        for name in ('install-playback.sh', 'install-web.sh', 'requirements-playback.txt', 'uninstall.sh'):
            shutil.copy2(REPO / name, self.source / name)
        self.app = self.root / 'opt/vinylpi'
        self.units = self.root / 'etc/systemd/system'
        self.dropin = self.units / 'vinylpi-web.service.d/50-playback.conf'
        for folder in (self.app / 'vinylpi', self.app / 'web/app', self.app / 'playback-venv/bin',
                       self.units, self.root / 'var/backups', self.root / 'bin'):
            folder.mkdir(parents=True, exist_ok=True)
        (self.app / '.managed').write_text('VinylPi managed installation v1\n')
        config = self.root / 'etc/vinylpi'
        config.mkdir()
        (config / '.managed').write_text('VinylPi managed installation v1\n')
        (self.app / 'vinylpi/web_server.py').write_text('# older server\n')
        (self.app / 'web/app/index.html').write_text('older page')
        self.web = self.units / 'vinylpi-web.service'
        self.old_web = '[Unit]\nDescription=VinylPi web\nAfter=network.target custom.service\n[Service]\nUser=vinylpi-web\n'
        self.web.write_text(self.old_web)
        self.capture = self.units / 'vinylstream.service'
        self.capture.write_text('[Unit]\nDescription=VinylPi capture\n[Service]\nType=simple\n')
        self.calls = self.root / 'service-calls'
        stub = self.root / 'bin/systemctl'
        stub.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "' + str(self.calls) + '"\n')
        stub.chmod(0o755)
        for command in ('getent', 'id', 'groupadd', 'useradd'):
            stub = self.root / 'bin' / command
            stub.write_text('#!/bin/sh\nexit 0\n')
            stub.chmod(0o755)
        python = self.root / 'bin/python3'
        runner = self.root / 'runtime-runner.py'
        runner.write_text('''import os, sys
from pathlib import Path
sys.path.insert(0, str(Path(sys.argv[1]).parent))
import playback_runtime
sys.argv = sys.argv[1:]
if os.environ.get('VINYLPI_TEST_REAL_RUNTIME') != '1':
    def fake_run(args):
        args = [str(arg) for arg in args]
        failure = os.environ.get('VINYLPI_TEST_RUNTIME_FAILURE')
        stage = ('venv' if args[1:3] == ['-m', 'venv'] else
                 'pip' if 'install' in args else 'check' if 'check' in args else
                 'pins' if '--check-installed' in args else 'import')
        if failure == stage:
            raise RuntimeError('Injected staging failure: ' + stage)
        if stage == 'venv':
            python = Path(args[-1]) / 'bin/python'
            python.parent.mkdir(parents=True)
            python.write_text('#!/bin/sh\\nexit 0\\n')
            python.chmod(0o755)
    playback_runtime.run = fake_run
playback_runtime.main()
''')
        python.write_text('#!/bin/sh\ncase "$1" in\n*/dependency_constraints.py) exec "' + sys.executable +
                          '" "$@";;\n*/playback_runtime.py) exec "' + sys.executable + '" "' + str(runner) +
                          '" "$@";;\nesac\nexit 0\n')
        python.chmod(0o755)
        virtual_python = self.app / 'playback-venv/bin/python'
        virtual_python.write_text('#!/bin/sh\nif [ "$1" = "-c" ]; then exit 1; fi\nexit 0\n')
        virtual_python.chmod(0o755)
        for name in ('install-playback.sh', 'install-web.sh'):
            text = (self.source / name).read_text()
            # Only private copies bypass root/TTY and redirect installed paths.
            text = text.replace('[[ $# -le 1 && $EUID -eq 0 && -t 0 ]]', '[[ $# -le 1 ]]')
            text = text.replace('[[ $EUID -eq 0 && -t 0 ]]', '[[ 1 == 1 ]]')
            text = text.replace('export PATH=/usr/sbin:/usr/bin:/sbin:/bin',
                                f'export PATH={self.root / "bin"}:/usr/sbin:/usr/bin:/sbin:/bin')
            for prefix in ('/opt/', '/etc/', '/var/backups/'):
                text = text.replace(prefix, str(self.root) + prefix)
            (self.source / name).write_text(text)

    def invoke(self, disable=False, script='install-playback.sh', env=None):
        return subprocess.run(['bash', str(self.source / script)] +
                              (['--disable'] if disable else []), input='PLAYBACK\n',
                              text=True, capture_output=True, timeout=300, env=env)

    def test_legacy_upgrade_adds_ordering_preserves_base_and_does_not_restart_audio(self):
        result = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.web.read_text(), self.old_web)
        dropin = configparser.ConfigParser(interpolation=None, strict=False)
        dropin.read(self.dropin)
        self.assertEqual(dropin['Unit']['After'], 'vinylpi-airplay-clock.service')
        self.assertEqual((self.app / 'vinylpi/cast_native.py').read_bytes(),
                         (REPO / 'vinylpi/cast_native.py').read_bytes())
        self.assertIn('Type=exec', self.capture.read_text())
        calls = self.calls.read_text()
        self.assertIn('restart vinylpi-web.service', calls)
        self.assertIn('enable --now vinylpi-airplay-clock.service', calls)
        for unit in ('vinylstream', 'vinylpi-icecast', 'vinylrecognition', 'vinylproxy'):
            self.assertNotIn(unit, calls)
        self.assertIn('next capture start/reboot', result.stdout)
        backups = list((self.root / 'var/backups').glob('vinylpi-playback.*'))
        self.assertEqual(len(backups), 1)
        self.assertIn('Type=simple', (backups[0] / 'vinylstream.service').read_text())

    def test_disable_and_reenable_restore_clock_ordering(self):
        self.assertEqual(self.invoke().returncode, 0)
        self.assertEqual(self.invoke(disable=True).returncode, 0)
        self.assertIn('Environment=VINYLPI_PLAYBACK=0', self.dropin.read_text())
        result = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('After=vinylpi-airplay-clock.service', self.dropin.read_text())
        self.assertIn('Environment=VINYLPI_PLAYBACK=1', self.dropin.read_text())
        self.assertEqual(self.web.read_text(), self.old_web)

    def test_foreign_dropin_is_rejected_before_install_or_service_commands(self):
        self.dropin.parent.mkdir()
        self.dropin.write_text('# user-owned override\n')
        result = self.invoke()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.web.read_text(), self.old_web)
        self.assertFalse(self.calls.exists())
        self.assertIn('Type=simple', self.capture.read_text())

    def test_staging_failures_leave_legacy_runtime_and_services_untouched(self):
        live = self.app / 'playback-venv'
        sentinel = live / 'legacy-freeze.txt'
        sentinel.write_text((REPO / 'tests/fixtures/playback-main-7c0a9e3.txt').read_text())
        for script in ('install-playback.sh', 'install-web.sh'):
            for stage in ('venv', 'pip', 'check', 'pins', 'import'):
                with self.subTest(script=script, stage=stage):
                    before = tree_digest(self.app)
                    result = self.invoke(script=script, env={**os.environ, 'VINYLPI_TEST_RUNTIME_FAILURE': stage})
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(tree_digest(self.app), before)
                    self.assertFalse(self.calls.exists())
                    self.assertFalse(live.is_symlink())
                    self.assertEqual(self.web.read_text(), self.old_web)

    def test_failure_after_activation_restores_the_old_runtime_for_both_updaters(self):
        live = self.app / 'playback-venv'
        for script in ('install-playback.sh', 'install-web.sh'):
            with self.subTest(script=script):
                before = tree_digest(live)
                # AirPlay setup is the first external installation step after activation.
                python = self.root / 'bin/python3'
                normal = python.read_text()
                python.write_text(normal.replace('case "$1" in', 'case "$1" in\n*/install_airplay.py) exit 91;;'))
                try:
                    result = self.invoke(script=script)
                finally:
                    python.write_text(normal)
                self.assertEqual(result.returncode, 91, result.stderr)
                self.assertFalse(live.is_symlink())
                self.assertEqual(tree_digest(live), before)
                self.assertIn('Type=simple', self.capture.read_text())

    def test_unmanaged_runtime_link_is_rejected_without_following_it(self):
        live = self.app / 'playback-venv'
        shutil.rmtree(live)
        outside = self.root / 'unmanaged-venv'
        outside.mkdir()
        live.symlink_to(outside, target_is_directory=True)
        for script in ('install-playback.sh', 'install-web.sh'):
            result = self.invoke(script=script)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(live.resolve(), outside)
            self.assertFalse(self.calls.exists())

    def test_later_update_failure_restores_the_previous_managed_link(self):
        self.assertEqual(self.invoke().returncode, 0)
        live = self.app / 'playback-venv'
        previous = live.resolve()
        before = tree_digest(previous)
        for script in ('install-playback.sh', 'install-web.sh'):
            python = self.root / 'bin/python3'
            normal = python.read_text()
            python.write_text(normal.replace('case "$1" in', 'case "$1" in\n*/install_airplay.py) exit 91;;'))
            try:
                result = self.invoke(script=script)
            finally:
                python.write_text(normal)
            self.assertEqual(result.returncode, 91, result.stderr)
            self.assertEqual(live.resolve(), previous)
            self.assertEqual(tree_digest(previous), before)


def tree_digest(folder):
    return {str(path.relative_to(folder)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in folder.rglob('*') if path.is_file()}


@unittest.skipUnless(os.name == 'posix' and os.environ.get('VINYLPI_TEST_LEGACY_VENV') == '1',
                     'Real Linux venv regression; enabled in all six CI test jobs')
class LegacyRuntimeTests(unittest.TestCase):
    """Real wheels/venvs and updater shell; OS/service/helper side effects stubbed."""

    setUp = PlaybackUpdaterTests.setUp
    invoke = PlaybackUpdaterTests.invoke

    def test_real_main_freeze_upgrades_and_retains_identical_legacy_venv(self):
        live = self.app / 'playback-venv'
        shutil.rmtree(live)
        subprocess.run([sys.executable, '-m', 'venv', str(live)], check=True)
        python = live / 'bin/python'
        fixture = REPO / 'tests/fixtures/playback-main-7c0a9e3.txt'
        subprocess.run([str(python), '-m', 'pip', 'install', '--only-binary=:all:', '-r', str(fixture)],
                       check=True, capture_output=True, timeout=300)
        subprocess.run([str(python), '-m', 'pip', 'check'], check=True, capture_output=True)
        freeze = subprocess.check_output([str(python), '-m', 'pip', 'freeze'], text=True)
        expected = {line.lower().replace('_', '-') for line in fixture.read_text().splitlines()
                    if line and not line.startswith('#')}
        self.assertEqual(set(freeze.lower().replace('_', '-').splitlines()), expected)
        # Reproduce the original regression independently: pip uninstall is not autoremove.
        subprocess.run([str(python), '-m', 'pip', 'uninstall', '-y', 'SoCo'], check=True, capture_output=True)
        rejected = subprocess.run([str(python), str(REPO / 'scripts/dependency_constraints.py'),
                                   '--check-installed'], capture_output=True, text=True)
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn('Unreviewed dependency', rejected.stderr)
        self.assertTrue(any(name in rejected.stderr.lower() for name in ('appdirs', 'lxml', 'xmltodict')))
        # Restore the exact baseline before testing either updater.
        subprocess.run([str(python), '-m', 'pip', 'install', '--only-binary=:all:', '-r', str(fixture)],
                       check=True, capture_output=True, timeout=300)
        env = {**os.environ, 'VINYLPI_TEST_REAL_RUNTIME': '1', 'PYTHONDONTWRITEBYTECODE': '1'}
        for script in ('install-playback.sh', 'install-web.sh'):
            with self.subTest(script=script):
                before = tree_digest(live)
                # A verification error with the actual old venv still in place.
                failed = self.invoke(script=script, env={**os.environ, 'VINYLPI_TEST_RUNTIME_FAILURE': 'pins'})
                self.assertNotEqual(failed.returncode, 0)
                self.assertEqual(tree_digest(live), before)
                result = self.invoke(script=script, env=env)
                self.assertEqual(result.returncode, 0, result.stderr[-6000:])
                self.assertTrue(live.is_symlink())
                candidate = live.resolve()
                self.assertEqual(candidate.parent, self.app / '.playback-runtimes')
                subprocess.run([str(python), '-m', 'pip', 'check'], check=True, capture_output=True)
                subprocess.run([str(python), str(REPO / 'scripts/dependency_constraints.py'),
                                '--check-installed'], check=True, capture_output=True)
                subprocess.run([str(python), '-c', 'import pychromecast; import importlib.util; '
                                'assert importlib.util.find_spec("soco") is None; '
                                'assert importlib.util.find_spec("lxml") is None'], check=True)
                backups = list((self.root / 'var/backups').glob('*/playback-runtime.json'))
                record = next(path for path in backups if json.loads(path.read_text())['candidate'] == str(candidate))
                state = json.loads(record.read_text())
                self.assertEqual(tree_digest(Path(state['previous'])), before)
                # Real pip console script must still work: the new venv was never moved.
                subprocess.run([str(live / 'bin/pip'), '--version'], check=True, capture_output=True)
                subprocess.run([sys.executable, str(self.source / 'scripts/playback_runtime.py'),
                                'rollback', str(self.app), str(record.parent)], check=True)
                self.assertFalse(live.is_symlink())
                self.assertEqual(tree_digest(live), before)
