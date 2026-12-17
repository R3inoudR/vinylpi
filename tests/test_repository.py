import configparser
import re
import shlex
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class RepositoryTests(unittest.TestCase):
    def test_unit_security_and_shared_paths(self):
        units = {}
        for path in (ROOT / "systemd").glob("*.service"):
            parser = configparser.ConfigParser(strict=False, interpolation=None)
            parser.optionxform = str
            parser.read(path, encoding="utf-8")
            units[path.stem] = parser
            if path.stem == 'vinylpi-control':
                self.assertEqual(parser['Service']['User'], 'root')
                self.assertEqual(parser['Service']['Type'], 'notify')
                self.assertEqual(parser['Service']['RuntimeDirectoryMode'], '0750')
            elif path.stem == 'vinylpi-web':
                self.assertEqual(parser['Service']['User'], 'vinylpi-web')
                self.assertEqual(parser['Service']['LoadCredential'], 'tls-key:/etc/vinylpi/tls-key.pem')
                self.assertIn('LoadCredential=tls-cert:/etc/vinylpi/tls-cert.pem', path.read_text(encoding='utf-8'))
            elif path.stem == 'vinylpi-airplay-clock':
                self.assertEqual(parser['Service']['User'], 'vinylpi-web')
                self.assertEqual(parser['Service']['CapabilityBoundingSet'], 'CAP_NET_BIND_SERVICE')
                self.assertEqual(parser['Service']['AmbientCapabilities'], 'CAP_NET_BIND_SERVICE')
                self.assertEqual(parser['Service']['ReadWritePaths'], '/dev/shm')
            else:
                self.assertEqual(parser["Service"]["DynamicUser"], "yes")
            self.assertEqual(parser["Service"]["ProtectSystem"], "strict")
            self.assertEqual(parser['Service']['NoNewPrivileges'], 'yes')
        self.assertEqual(len(units), 7)
        self.assertEqual(units["vinylrecognition"]["Service"]["RuntimeDirectory"], "vinylmetadata")
        self.assertEqual(units["vinylproxy"]["Service"]["BindReadOnlyPaths"],
                         "/run/private/vinylmetadata:/run/vinylshared")
        self.assertEqual(units["vinylstream"]["Service"]["SupplementaryGroups"], "audio")
        self.assertEqual(units['vinylstream']['Service']['Type'], 'exec')
        self.assertEqual(units["vinylstream"]["Service"]["LoadCredential"],
                         "capture-mixer.state:/etc/vinylpi/capture-mixer.state")
        self.assertTrue(units["vinylstream"]["Service"]["ExecStartPost"].endswith("-m vinylpi.mixer"))
        self.assertIn("proxy.env", units["vinylproxy"]["Service"]["EnvironmentFile"])

    def test_playback_updater_ships_native_cast_dependency(self):
        # Existing installations do not have the new native-session module.
        source = (ROOT / "install-playback.sh").read_text()
        copies = []
        for line in source.splitlines():
            if line.startswith("install -m 0644 ") and line.endswith(" /opt/vinylpi/vinylpi/"):
                copies.extend(shlex.split(line)[3:-1])
        self.assertIn("$ROOT/vinylpi/cast_native.py", copies)
        for name in copies:
            if name.startswith("$ROOT/"):
                self.assertTrue((ROOT / name.removeprefix("$ROOT/")).is_file(), name)

    def test_markdown_relative_links_resolve(self):
        for file in ROOT.rglob("*.md"):
            for link in re.findall(r"\]\(([^)]+)\)", file.read_text(encoding="utf-8")):
                if "://" in link or link.startswith("#"):
                    continue
                self.assertTrue((file.parent / link.split("#")[0]).exists(), f"{file}: {link}")

    def test_logo_is_standalone_svg(self):
        root = ET.parse(ROOT / "assets/logo.svg").getroot()
        self.assertEqual(root.tag, "{http://www.w3.org/2000/svg}svg")
        self.assertNotIn("http://", "".join(root.itertext()))

    def test_no_generated_secrets_or_recordings(self):
        forbidden = {"icecast.xml", "vinylpi.env", "proxy.env", "installed-requirements.txt", "capture-mixer.state", "web-auth.json", "sessions.json", "browser-sessions.json", "tls-key.pem", "tls-cert.pem", "log-clear.json"}
        for file in ROOT.rglob("*"):
            if file.is_file():
                self.assertNotIn(file.name, forbidden)
                self.assertNotIn(file.suffix, (".wav", ".mp3", ".log", ".pem", ".key", ".crt"))


if __name__ == "__main__":
    unittest.main()
