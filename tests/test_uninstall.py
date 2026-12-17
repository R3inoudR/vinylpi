"""Run the shipped uninstaller against an isolated filesystem and service stub."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


@unittest.skipUnless(os.name == 'posix' and shutil.which('bash'), 'Linux shell integration')
class UninstallTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.app = self.root / 'opt/vinylpi'
        self.config = self.root / 'etc/vinylpi'
        self.units = self.root / 'etc/systemd/system'
        self.policy = self.root / 'etc/systemd/journald@vinylpi.conf.d/20-vinylpi.conf'
        self.calls = self.root / 'service-calls'
        for folder in (self.app, self.config, self.units, self.policy.parent,
                       self.root / 'var/lib/vinylpi-web', self.root / 'var/lib/vinylpi-control'):
            folder.mkdir(parents=True)
        for folder in (self.app, self.config):
            (folder / '.managed').write_text('VinylPi managed installation v1\n')
        (self.config / 'journal-retention.conf').write_text('[Journal]\n')
        self.policy.symlink_to(self.config / 'journal-retention.conf')
        (self.units / 'vinylstream.service').write_text('[Unit]\nDescription=VinylPi capture\n')
        binary = self.root / 'bin'
        binary.mkdir()
        stub = binary / 'systemctl'
        stub.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "' + str(self.calls) + '"\n')
        stub.chmod(0o755)
        source = (Path(__file__).resolve().parents[1] / 'uninstall.sh').read_text()
        # Only this isolated copy bypasses root/TTY and replaces all mutable paths.
        source = source.replace('[[ $EUID -eq 0 && -t 0 ]]', '[[ 1 == 1 ]]')
        source = source.replace('export PATH=/usr/sbin:/usr/bin:/sbin:/bin',
                                f'export PATH={binary}:/usr/sbin:/usr/bin:/sbin:/bin')
        for prefix in ('/opt/', '/etc/', '/var/lib/'):
            source = source.replace(prefix, str(self.root) + prefix)
        self.script = self.root / 'uninstall.sh'
        self.script.write_text(source)

    def invoke(self, purge=False):
        return subprocess.run(['bash', str(self.script)] + (['--purge-config'] if purge else []),
                              input='UNINSTALL\nPURGE\n', text=True, capture_output=True, timeout=10)

    def test_retains_configuration_but_removes_owned_journal_link(self):
        unrelated = self.policy.parent / 'other.conf'
        unrelated.write_text('[Journal]\n')
        result = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.app.exists())
        self.assertTrue(self.config.exists())
        self.assertFalse(self.policy.is_symlink())
        self.assertTrue(unrelated.exists())
        self.assertIn('disable --now vinylstream.service', self.calls.read_text())

    def test_purge_removes_application_configuration_and_owned_link(self):
        result = self.invoke(purge=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        for path in (self.app, self.config, self.policy.parent,
                     self.root / 'var/lib/vinylpi-web', self.root / 'var/lib/vinylpi-control'):
            self.assertFalse(path.exists(), str(path))

    def test_foreign_policy_is_rejected_before_services_or_files_change(self):
        self.policy.unlink()
        self.policy.symlink_to(self.root / 'unrelated.conf')
        result = self.invoke(purge=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Refusing unmanaged journal policy', result.stderr)
        self.assertTrue(self.app.exists())
        self.assertTrue(self.config.exists())
        self.assertTrue((self.units / 'vinylstream.service').exists())
        self.assertFalse(self.calls.exists())
