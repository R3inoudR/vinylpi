"""Root-only local control broker; no network management listener or arbitrary commands."""

import datetime
import json
import logging
import os
import re
import secrets
import socket
import ssl
import socketserver
import struct
import subprocess
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

from .web_tls import validate_pair, public_certificate
from .config import Config
from .web_config import (
    affected_services,
    atomic_write,
    public_settings,
    retention_bytes,
    read_env,
    updated_files,
    validate_settings,
)

LOG = logging.getLogger(__name__)
SOCKET = "/run/vinylpi-control/control.sock"
UNITS = dict(
    icecast="vinylpi-icecast",
    stream="vinylstream",
    recognition="vinylrecognition",
    proxy="vinylproxy",
    web="vinylpi-web",
    journal='systemd-journald@vinylpi',
    control='vinylpi-control',
)
FILES = ("vinylpi.env", "proxy.env", "icecast.xml", "web.json", "install.json", 'journal-retention.conf', 'tls-cert.pem', 'tls-key.pem')


def run(args, timeout=8):
    return subprocess.run(args, capture_output=True, check=True, timeout=timeout).stdout


def service_states():
    output = run(
        [
            "systemctl",
            "show",
            *UNITS.values(),
            "-p",
            "Id",
            "-p",
            "ActiveState",
            "-p",
            "SubState",
            "-p",
            "MainPID",
            "-p",
            "NRestarts",
        ]
    ).decode()
    inverse = {value + ".service": key for key, value in UNITS.items()}
    result = {}
    for block in output.strip().split("\n\n"):
        values = dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
        key = inverse.get(values.get("Id"))
        if key:
            result[key] = values
    return result


class Controller:
    def __init__(
        self,
        root=Path("/etc/vinylpi"),
        state=Path("/var/lib/vinylpi-control"),
        *,
        runner=run,
        services=service_states,
        start_threads=True,
    ):
        self.root, self.state = Path(root), Path(state)
        self.run, self.services = runner, services
        self.state.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.pending = None
        self.recovered_pending = False
        self.action = None
        self.stop = threading.Event()
        self.apply_worker = None
        self.start_threads = start_threads
        self.boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip() if os.name != "nt" else "test"
        path = self.state / "pending.json"
        if path.exists():
            self.pending = json.loads(path.read_text())
            if self.pending["phase"] in ("applying", "waiting"):
                self.rollback("The control service restarted before confirmation.", restart=False)
                self.recovered_pending = True

    def spawn(self, target, *args):
        if self.start_threads:
            threading.Thread(target=target, args=args, daemon=True).start()

    def config(self):
        web = json.loads((self.root / "web.json").read_text())
        env = read_env(self.root / "vinylpi.env")
        return public_settings(env, web), Config.from_env(env), web

    def save_pending(self):
        atomic_write(self.state / "pending.json", json.dumps(self.pending).encode())

    def trial(self, owner=None):
        if not self.pending:
            return None
        data = {
            key: self.pending[key]
            for key in ("id", "phase", "old_port", "new_port", "web_changed", "affected", "message")
        }
        data.update(old_scheme=self.pending.get("old_scheme", "http"), new_scheme=self.pending.get("new_scheme", "http"), old_host=self.pending.get("old_host", ""), new_host=self.pending.get("new_host", ""))
        data["remaining"] = max(0, int(self.pending["expires_mono"] - time.monotonic() + 0.999))
        data["can_manage"] = bool(owner and secrets.compare_digest(owner, self.pending["owner"]))
        if data["can_manage"] and self.pending.get("handoff"):
            data["handoff"] = self.pending["handoff"]
        return data

    def snapshot(self):
        settings, config, web = self.config()
        states = self.services()
        pending = self.trial()
        recognition = None
        try:
            recognition = json.loads(Path("/run/vinylmetadata/status.json").read_text())
        except (OSError, ValueError):
            pass
        return dict(
            settings=settings,
            tls=public_certificate(self.root),
            resolved=dict(rate=config.rate, channels=config.channels),
            services=states,
            action=self.action,
            trial=pending,
            instance_id=web["instance_id"],
            boot_id=self.boot,
            controls_available=True,
            recognition=recognition,
            fallback=config.fallback,
            metadata_max_age=config.max_age,
        )

    def _restart(self, keys):
        units = [UNITS[key] + ".service" for key in keys]
        if units:
            self.run(["systemctl", "--no-block", "restart", *units])

    def port_available(self, port, previous):
        if port in previous:
            return
        with socket.socket(socket.AF_INET) as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            probe.bind(("0.0.0.0", port))

    def apply(self, values, owner, certificate=None, receiving_port=None, receiving_scheme="http", receiving_host=""):
        values = validate_settings(values)
        if not re.fullmatch("[a-f0-9]{32}", owner):
            raise ValueError("Invalid management session")
        with self.lock:
            if self.apply_worker is not None:
                raise ValueError("Wait for the previous configuration worker to finish")
            if self.pending and self.pending["phase"] in ("applying", "waiting"):
                raise ValueError("A configuration change is already pending")
            if self.action and self.action["phase"] == "running":
                raise ValueError("Wait for the current service operation")
            old, config, web = self.config()
            keys = affected_services(old, values)
            tls_files = {}
            if certificate is not None:
                if not isinstance(certificate, dict) or set(certificate) != {'chain', 'key'}:
                    raise ValueError('Provide both certificate chain and private key')
                validate_pair(certificate['chain'], certificate['key'], values['https_host'] or receiving_host if values['https_enabled'] else '')
                tls_files = {'tls-cert.pem': certificate['chain'].encode(), 'tls-key.pem': certificate['key'].encode()}
                if 'web' not in keys:
                    keys.append('web')
            if values['https_enabled'] and not tls_files:
                try:
                    validate_pair((self.root/'tls-cert.pem').read_text(), (self.root/'tls-key.pem').read_text(), values['https_host'] or receiving_host)
                except OSError as error:
                    raise ValueError('TLS certificate missing; run install-web.sh or upload both PEM files') from error
            if old == values and not tls_files:
                raise ValueError("No settings changed")
            if old["port"] != values["port"]:
                self.port_available(values["port"], {old["port"]})
            if old["iceport"] != values["iceport"]:
                self.port_available(values["iceport"], {old["iceport"]})
            previous = {old[key] for key, enabled in [('webport', 'http_enabled'), ('httpsport', 'https_enabled')] if old[enabled]}
            for key, enabled in [('webport', 'http_enabled'), ('httpsport', 'https_enabled')]:
                if values[enabled]:
                    self.port_available(values[key], previous)
            old_scheme = receiving_scheme
            old_port = receiving_port or old['webport']
            new_scheme = 'https' if values['https_enabled'] else 'http'
            new_port = values['httpsport'] if values['https_enabled'] else values['webport']
            current_lost = (not values['http_enabled'] or old_port != values['webport']) if old_scheme == 'http' else (not values['https_enabled'] or old_port != values['httpsport'] or values['https_host'] != old['https_host'] or bool(tls_files))
            ident = secrets.token_hex(16)
            directory = self.state / ident
            directory.mkdir(mode=0o700)
            for name in FILES:
                if (self.root / name).exists():
                    atomic_write(directory / name, (self.root / name).read_bytes())
            for name, content in tls_files.items():
                atomic_write(directory / ("candidate-"+name), content)
            self.pending = dict(
                id=ident,
                phase="applying",
                owner=owner,
                boot=self.boot,
                expires_mono=time.monotonic() + 60,
                old_port=old_port,
                new_port=new_port,
                old_scheme=old_scheme,
                new_scheme=new_scheme,
                web_changed=current_lost and "web" in keys,
                old_host=receiving_host,
                new_host=values["https_host"] if new_scheme == "https" else receiving_host,
                handoff=secrets.token_hex(32),
                certificate_changed=bool(tls_files),
                affected=keys,
                settings=values,
                message="Applying temporary settings.",
                baseline_pids={k: v.get("MainPID", "0") for k, v in self.services().items()},
            )
            self.save_pending()
            if self.start_threads:
                self.apply_worker = ident
            self.spawn(self._apply, ident, values, config, web)
            return self.trial(owner)

    def _valid(self, ident):
        return (
            self.pending
            and self.pending["id"] == ident
            and self.pending["phase"] in ("applying", "waiting")
            and time.monotonic() < self.pending["expires_mono"]
        )

    def _probe(self, config, settings, ident):
        if settings["rate"] == "auto":
            rates = [44100, 48000]
        else:
            rates = [int(settings["rate"])]
        channels = [2, 1] if settings["channels"] == "auto" else [int(settings["channels"])]
        with self.lock:
            if not self._valid(ident):
                raise ValueError("Configuration change expired")
            self.run(["systemctl", "stop", UNITS["stream"]])
        for count in channels:
            for rate in rates:
                with self.lock:
                    if not self._valid(ident):
                        raise ValueError("Configuration change expired")
                try:
                    self.run(
                        [
                            "/usr/bin/arecord",
                            "-q",
                            "-D",
                            config.device,
                            "-f",
                            "S16_LE",
                            "-r",
                            str(rate),
                            "-c",
                            str(count),
                            "-d",
                            "1",
                            "/dev/null",
                        ],
                        timeout=5,
                    )
                    return rate, count
                except (OSError, subprocess.SubprocessError):
                    continue
        raise ValueError("The capture device did not accept this sample-rate/channel combination")

    def _apply(self, ident, settings, config, web):
        # Let the HTTP worker finish the response before its own listener is restarted.
        time.sleep(0.8)
        try:
            with self.lock:
                if not self._valid(ident):
                    return
            original = public_settings(
                read_env(self.state / ident / "vinylpi.env"),
                json.loads((self.state / ident / "web.json").read_text()),
            )
            resolved = (config.rate, config.channels)
            if any(settings[key] != original[key] for key in ("rate", "channels")):
                resolved = self._probe(config, settings, ident)
            with self.lock:
                if not self._valid(ident):
                    self._restart(["stream", "proxy"])
                    return
                files = updated_files(self.root, settings, resolved)
                web = {**web, "port": settings["webport"], "httpsport": settings["httpsport"], "https_host": settings["https_host"], "proxy_host": settings["proxy_host"], "http_enabled": settings["http_enabled"], "https_enabled": settings["https_enabled"], 'logdays': settings['logdays'], 'logbytes': settings['logbytes']}
                if self.pending.get('certificate_changed'):
                    for name in ('tls-cert.pem', 'tls-key.pem'):
                        files[name] = (self.state/ident/('candidate-'+name)).read_bytes()
                files["web.json"] = json.dumps(web).encode()
                files['journal-retention.conf'] = retention_bytes(settings['logdays'], settings['logbytes'])
                install = json.loads((self.root / "install.json").read_text())
                install.update(
                    icecast_port=settings["iceport"], proxy_port=settings["port"], mount=settings["mount"]
                )
                files["install.json"] = json.dumps(install).encode()
                for name, content in files.items():
                    atomic_write(self.root / name, content)
                self.pending["phase"] = "waiting"
                self.pending["message"] = (
                    "Confirm from the new web address before the deadline."
                    if self.pending["web_changed"]
                    else "Checking restarted services."
                )
                self.save_pending()
                keys = list(self.pending["affected"])
            self._restart(keys)
        except Exception as error:
            LOG.error("Configuration application failed (%s)", type(error).__name__)
            with self.lock:
                if self.pending and self.pending["id"] == ident:
                    self.rollback("Settings could not be applied; the previous configuration was restored.")
        finally:
            with self.lock:
                if self.apply_worker == ident:
                    self.apply_worker = None

    def healthy(self, affected, baseline=None):
        if not affected:
            return True
        states = self.services()
        if not all(states.get(key, {}).get("ActiveState") == "active" for key in affected):
            return False
        if baseline and any(
            states.get(key, {}).get("MainPID", "0") in ("0", baseline.get(key)) for key in affected
        ):
            return False
        if 'web' in affected:
            settings, _, web_config = self.config()
            for scheme, key, enabled in [('http', 'webport', 'http_enabled'), ('https', 'httpsport', 'https_enabled')]:
                if not settings[enabled]:
                    continue
                try:
                    context = None
                    if scheme == 'https':
                        context = ssl.create_default_context(cafile=str(self.root/'tls-cert.pem'))
                        context.check_hostname = False  # Local probe pins the installed certificate, independent of DNS routing.
                        context.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
                    with urllib.request.urlopen(f"{scheme}://127.0.0.1:{settings[key]}/api/health", context=context, timeout=2) as response:
                        health = json.load(response)
                        if response.status != 200 or health.get("instance_id") != web_config["instance_id"] or health.get("port") != settings[key]:
                            return False
                except OSError:
                    return False
        if not set(affected).intersection(("stream", "icecast", "proxy", "recognition")):
            return True
        _, config, _ = self.config()
        try:
            with urllib.request.urlopen(
                f"http://127.0.0.1:{config.proxy_port}/{config.mount}", timeout=2
            ) as response:
                return response.status == 200 and len(response.read(128)) == 128
        except OSError:
            return False

    def confirm(self, ident, owner, receiving_port, receiving_scheme="http", receiving_host=""):
        with self.lock:
            if not self.pending or self.pending["id"] != ident:
                raise ValueError("No matching pending change")
            if not secrets.compare_digest(owner, self.pending["owner"]):
                raise ValueError("Confirm using the browser that started this change")
            if not self._valid(ident) or self.pending["phase"] != "waiting":
                raise ValueError("This change has expired or is not ready")
            if receiving_port != self.pending["new_port"] or receiving_scheme != self.pending.get("new_scheme", "http"):
                raise ValueError("The previous web port cannot confirm the new port")
            if self.pending.get("new_host") and receiving_host != self.pending["new_host"]:
                raise ValueError("Confirm using the configured web hostname")
            if not self.healthy(self.pending["affected"], self.pending["baseline_pids"]):
                raise ValueError("The affected services have not recovered yet")
            self.pending.update(phase="accepted", message="New settings confirmed and kept.")
            self.save_pending()
            return self.trial(owner)

    def rollback(self, message="Previous settings restored.", restart=True):
        with self.lock:
            if not self.pending or self.pending["phase"] not in ("applying", "waiting"):
                return
            directory = self.state / self.pending["id"]
            for name in FILES:
                if (directory / name).exists():
                    atomic_write(self.root / name, (directory / name).read_bytes())
            keys = list(self.pending["affected"])
            self.pending.update(phase="reverted", message=message)
            self.save_pending()
        if restart:
            try:
                self._restart(keys)
            except Exception as error:
                LOG.error("Rollback restart failed (%s)", type(error).__name__)
                with self.lock:
                    self.pending["message"] = (
                        "Previous settings restored, but service recovery needs attention."
                    )
                    self.save_pending()

    def watch(self):
        while not self.stop.wait(0.5):
            try:
                with self.lock:
                    active = bool(self.pending and self.pending["phase"] in ("applying", "waiting"))
                    expired = active and time.monotonic() >= self.pending["expires_mono"]
                    automatic = (
                        active and self.pending["phase"] == "waiting" and not self.pending["web_changed"]
                    )
                    keys = list(self.pending["affected"]) if active else []
                    baseline = dict(self.pending.get("baseline_pids", {})) if active else {}
                if expired:
                    self.rollback(
                        "The change was not confirmed within 60 seconds. Previous settings restored."
                    )
                elif automatic and self.healthy(keys, baseline):
                    with self.lock:
                        if (
                            self.pending
                            and self.pending["phase"] == "waiting"
                            and time.monotonic() < self.pending["expires_mono"]
                        ):
                            self.pending.update(
                                phase="accepted", message="Settings applied; services are running."
                            )
                            self.save_pending()
            except Exception as error:
                LOG.error("Configuration watchdog check failed (%s)", type(error).__name__)

    def action_request(self, name, service):
        if name not in ("restart-all", "restart-service", "reboot", "shutdown", "clear-logs"):
            raise ValueError("Unsupported management action")
        if name == "restart-service" and service not in ("icecast", "stream", "recognition", "proxy"):
            raise ValueError("Unsupported service")
        with self.lock:
            if self.pending and self.pending["phase"] in ("applying", "waiting"):
                raise ValueError("Finish the pending configuration change first")
            if self.action and self.action["phase"] == "running":
                raise ValueError("A service operation is already running")
            keys = (
                list(UNITS)[:4] if name == "restart-all" else [service] if name == "restart-service" else []
            )
            if "recognition" in keys and "proxy" not in keys:
                keys.append("proxy")
            self.action = dict(
                id=secrets.token_hex(8),
                name=name,
                affected=keys,
                phase="running",
                message="Operation requested.",
                baseline_pids={k: v.get("MainPID", "0") for k, v in self.services().items()},
            )
            self.spawn(self._action, dict(self.action))
            return self.action

    def _action(self, action):
        time.sleep(0.5)
        try:
            if action['name'] == 'clear-logs':
                self.clear_logs()
                self.action.update(phase='complete', message='Stored VinylPi logs cleared.')
                return
            if action["name"] in ("reboot", "shutdown"):
                verb = "reboot" if action["name"] == "reboot" else "poweroff"
                self.run(
                    [
                        "systemd-run",
                        "--quiet",
                        "--collect",
                        "--unit=vinylpi-power-" + action["id"],
                        "--on-active=2s",
                        "/usr/bin/systemctl",
                        verb,
                    ]
                )
                return
            self._restart(action["affected"])
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                if self.healthy(action["affected"], action["baseline_pids"]):
                    self.action.update(phase="complete", message="Requested services are running.")
                    return
                time.sleep(1)
            raise TimeoutError("Services did not recover")
        except Exception as error:
            LOG.error("Management action failed (%s)", type(error).__name__)
            self.action.update(
                phase="failed", message="The operation did not complete. Check the service logs."
            )

    def clear_logs(self):
        self.run(['journalctl', '--namespace=vinylpi', '--rotate'])
        self.run(['journalctl', '--namespace=vinylpi', '--vacuum-time=1us'])
        atomic_write(self.state/'log-clear.json', json.dumps(dict(at_us=int(time.time()*1000000))).encode())
        LOG.info('Stored VinylPi logs cleared')

    def logs(self, service, severity='all'):
        chosen_levels = [severity] if isinstance(severity, str) else severity
        if not isinstance(chosen_levels, list) or any(value not in ('all', 'debug', 'info', 'warning', 'error') for value in chosen_levels):
            raise ValueError('Unsupported log severity')
        allowed_levels = {'DEBUG', 'INFO', 'WARNING', 'ERROR'} if 'all' in chosen_levels else {value.upper() for value in chosen_levels}
        chosen_services = [service] if isinstance(service, str) else service
        if not isinstance(chosen_services, list):
            raise ValueError('Unsupported log service')
        keys = list(UNITS) if 'all' in chosen_services else chosen_services
        if any(not isinstance(key, str) or key not in UNITS for key in keys):
            raise ValueError('Unsupported log service')
        if not keys or not allowed_levels:
            return dict(lines=[], timezone=str(datetime.datetime.now().astimezone().tzinfo))
        settings, _, _ = self.config()
        args = ["journalctl", '--namespace=*', "--no-pager", "-n", "1000", "-o", "json",
                ]
        if settings['logdays']:
            args.extend(('--since', f"{settings['logdays']} days ago"))
        cleared = self.state/'log-clear.json'
        cutoff = json.loads(cleared.read_text())['at_us'] if cleared.exists() else 0
        for key in keys:
            args.extend(("-u", UNITS[key]))
        output = self.run(args).decode(errors="replace")
        secrets_to_hide = [read_env(self.root / "vinylpi.env").get("ICECAST_PASSWORD", "")]
        auth = ET.fromstring((self.root / "icecast.xml").read_text()).find("authentication")
        if auth is not None:
            secrets_to_hide.extend(node.text or "" for node in auth if "password" in node.tag)
        lines = []
        inverse = {unit + ".service": key for key, unit in UNITS.items()}
        for raw in output.splitlines():
            item = json.loads(raw)
            if int(item["__REALTIME_TIMESTAMP"]) <= cutoff:
                continue
            message = item.get("MESSAGE", "")
            if not isinstance(message, str):
                continue
            for secret in secrets_to_hide:
                if secret:
                    message = message.replace(secret, "[redacted]").replace(
                        urllib.parse.quote(secret, safe=""), "[redacted]"
                    )
            message = re.sub(r"(?i)(https?|icecast)://[^/\s@]+@", r"\1://[redacted]@", message)
            stamp = (
                datetime.datetime.fromtimestamp(int(item["__REALTIME_TIMESTAMP"]) / 1000000)
                .astimezone()
                .isoformat(timespec="milliseconds")
            )
            priority = int(item.get("PRIORITY", 6))
            level = 'ERROR' if priority <= 3 else 'WARNING' if priority == 4 else 'DEBUG' if priority == 7 else 'INFO'
            prefixed = re.match(r'^(DEBUG|INFO|WARNING|ERROR|CRITICAL):\s*', message)
            if prefixed:
                level = 'ERROR' if prefixed[1] == 'CRITICAL' else prefixed[1]
                message = message[prefixed.end():]
            if level not in allowed_levels:
                continue
            lines.append(
                dict(
                    timestamp=stamp,
                    level=level,
                    service=inverse.get(item.get("_SYSTEMD_UNIT"), "system"),
                    message=message,
                )
            )
        return dict(lines=lines[-300:], timezone=str(datetime.datetime.now().astimezone().tzinfo))

    def dispatch(self, req):
        op = req.get("op")
        if op == "snapshot":
            return self.snapshot()
        if op == "certificate":
            return (self.root/"tls-cert.pem").read_text()
        if op == "logs":
            return self.logs(req.get("service", "all"), req.get('severity', 'all'))
        if op == "action":
            return self.action_request(req.get("action"), req.get("service"))
        if op == "apply":
            return self.apply(req.get("settings"), req.get("owner", ""), req.get("certificate"), req.get("receiving_port"), req.get("receiving_scheme", "http"), req.get("receiving_host", ""))
        if op == 'claim':
            with self.lock:
                if not self.pending or not self._valid(req.get('id')) or not isinstance(req.get('token'), str) or not secrets.compare_digest(req['token'], self.pending.get('handoff', '')):
                    raise ValueError('This handoff is invalid or expired')
                if (req.get('receiving_scheme'), req.get('receiving_port')) != (self.pending.get('new_scheme', 'http'), self.pending['new_port']) or (self.pending.get('new_host') and req.get('receiving_host') != self.pending['new_host']):
                    raise ValueError('Open the intended new web address')
                owner = req.get('owner', '')
                if not re.fullmatch('[a-f0-9]{32}', owner):
                    raise ValueError('Invalid browser identity')
                self.pending.update(owner=owner, handoff=secrets.token_hex(32))
                self.save_pending()
                return self.trial(owner)
        if op == "trial":
            return self.trial(req.get("owner"))
        if op in ("confirm", "revert"):
            if op == "confirm":
                return self.confirm(req.get("id"), req.get("owner", ""), req.get("receiving_port"), req.get("receiving_scheme", "http"), req.get("receiving_host", ""))
            with self.lock:
                if (
                    not self.pending
                    or self.pending["id"] != req.get("id")
                    or not secrets.compare_digest(self.pending["owner"], req.get("owner", ""))
                ):
                    raise ValueError("No matching owned transaction")
            self.rollback(restart=False)
            self.spawn(self._delayed_restart, list(self.pending["affected"]))
            return self.trial(req.get("owner"))
        raise ValueError("Unsupported control operation")

    def _delayed_restart(self, keys):
        time.sleep(0.8)
        self._restart(keys)


def call(req, path=SOCKET):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(10)
        client.connect(str(path))
        client.sendall(json.dumps(req).encode() + b"\n")
        with client.makefile("rb") as stream:
            response = json.loads(stream.readline(4 * 1024 * 1024))
    if not response.get("ok"):
        raise ValueError(response.get("error", "Control operation failed"))
    return response["data"]


def main():
    import pwd

    from .journal_logging import configure
    configure()
    if os.geteuid() != 0:
        raise SystemExit("The local control broker must run as root")
    web_uid = pwd.getpwnam("vinylpi-web").pw_uid
    controller = Controller()

    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            self.request.settimeout(10)
            _, uid, _ = struct.unpack(
                "3i", self.request.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
            )
            if uid not in (0, web_uid):
                return
            try:
                raw = self.rfile.readline(150001)
                if len(raw) > 150000 or not raw.endswith(b"\n"):
                    raise ValueError("Invalid request size")
                data = controller.dispatch(json.loads(raw))
                response = dict(ok=True, data=data)
            except ValueError as error:
                response = dict(ok=False, error=str(error))
            except Exception as error:
                LOG.error("Control request failed (%s)", type(error).__name__)
                response = dict(ok=False, error="Device operation failed. Check the system logs.")
            self.wfile.write(json.dumps(response).encode() + b"\n")

    class Server(socketserver.ThreadingUnixStreamServer):
        daemon_threads = True

        def __init__(self, *args):
            self.slots = threading.BoundedSemaphore(16)
            super().__init__(*args)

        def process_request(self, request, address):
            if not self.slots.acquire(blocking=False):
                self.shutdown_request(request)
                return
            try:
                super().process_request(request, address)
            except Exception:
                self.slots.release()
                raise

        def process_request_thread(self, request, address):
            try:
                super().process_request_thread(request, address)
            finally:
                self.slots.release()

    path = Path(SOCKET)
    if path.exists():
        path.unlink()
    with Server(str(path), Handler) as server:
        os.chmod(path, 0o660)
        controller.spawn(controller.watch)
        notify = os.environ.get("NOTIFY_SOCKET")
        if notify:
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
                sock.connect(("\0" + notify[1:]) if notify.startswith("@") else notify)
                sock.sendall(b"READY=1")
        if controller.recovered_pending:
            controller.spawn(controller._restart, controller.pending["affected"])
        LOG.info("Local control broker ready")
        server.serve_forever()


if __name__ == "__main__":
    main()
