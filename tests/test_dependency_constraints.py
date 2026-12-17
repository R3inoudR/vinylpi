import re
import tempfile
import unittest
from pathlib import Path

from scripts.dependency_constraints import check_installed, constraints_path

ROOT = Path(__file__).resolve().parents[1]


class DependencyConstraintTests(unittest.TestCase):
    def test_each_supported_python_selects_a_complete_pinned_set(self):
        for minor in (11, 12, 13):
            with self.subTest(minor=minor):
                path = constraints_path(ROOT, (3, minor))
                rows = [line for line in path.read_text().splitlines() if line and not line.startswith('#')]
                self.assertEqual(len(rows), len(set(line.split('==')[0] for line in rows)))
                self.assertIn('shazamio==0.9.0', rows)
                self.assertIn('pychromecast==14.1.1', rows)
                for row in rows:
                    self.assertRegex(row, r'^[a-z0-9-]+==[0-9][a-zA-Z0-9.+-]*$')

    def test_unsupported_python_never_falls_back_to_unbounded_resolution(self):
        for version in ((3, 10), (3, 14), (4, 0)):
            with self.assertRaises(ValueError):
                constraints_path(ROOT, version)

    def test_missing_constraint_file_fails_closed(self):
        with tempfile.TemporaryDirectory() as folder, self.assertRaises(ValueError):
            constraints_path(folder, (3, 12))

    def test_installed_versions_and_names_are_checked(self):
        check_installed(ROOT, (3, 12), [('PyChromecast', '14.1.1'), ('typing_extensions', '4.16.0'),
                                         ('pip', '99.0'), ('setuptools', '99.0')])
        for installed in ([('PyChromecast', '14.1.2')], [('unexpected-extra', '1.0')]):
            with self.assertRaises(ValueError):
                check_installed(ROOT, (3, 12), installed)

    def test_all_install_entrypoints_apply_and_verify_constraints(self):
        for name in ('install.sh', 'install-web.sh', 'install-playback.sh'):
            with self.subTest(script=name):
                source = (ROOT / name).read_text()
                if name != 'install.sh':
                    self.assertIn('playback_runtime.py" prepare', source)
                    self.assertNotIn('pip uninstall', source)
                    source += (ROOT / 'scripts/playback_runtime.py').read_text()
                installs = [line for line in source.splitlines() if '-m pip install ' in line]
                self.assertTrue(installs or "'pip', 'install', '--only-binary=:all:', '-c', pins" in source)
                for line in installs:
                    self.assertIn('-c "$CONSTRAINTS"', line)
                    self.assertIn('--only-binary=:all:', line)
                self.assertTrue('dependency_constraints.py" --check-installed' in source or
                                "'scripts/dependency_constraints.py', '--check-installed'" in source)
                self.assertIn('install -m 0644 "$CONSTRAINTS" /opt/vinylpi/constraints/', source)
                if installs:
                    self.assertLess(source.index('CONSTRAINTS=$'), source.index('-m pip install '))

    def test_constraint_files_contain_no_unpinned_requirement_syntax(self):
        for path in (ROOT / 'constraints').glob('*.txt'):
            for row in path.read_text().splitlines():
                if row and not row.startswith('#'):
                    self.assertIsNotNone(re.fullmatch(r'[a-z0-9-]+==[0-9][a-zA-Z0-9.+-]*', row))
