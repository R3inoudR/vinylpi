#!/usr/bin/env bash
# Add the live dashboard and updated recognition gate to a managed installation.
set -Eeuo pipefail
umask 077
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
[[ $EUID -eq 0 && -t 0 ]] || { echo 'Run sudo bash install-web.sh in an interactive terminal.' >&2; exit 1; }
[[ -f /opt/vinylpi/.managed && -f /etc/vinylpi/.managed ]] || { echo 'Install the audio suite first.' >&2; exit 1; }
[[ ! -L /opt/vinylpi && ! -L /etc/vinylpi ]] || exit 1
[[ -f "$ROOT/web/app/index.html" && -f "$ROOT/web/app/app.js" ]] || exit 1
for unit in vinylpi-control vinylpi-web vinylpi-airplay-clock; do
    path="/etc/systemd/system/$unit.service"
    [[ ! -L "$path" ]] || { echo 'Refusing symlinked web unit.' >&2; exit 1; }
    if [[ -f "$path" ]]; then
        grep -q '^Description=VinylPi' "$path" || { echo 'Refusing unmanaged web unit.' >&2; exit 1; }
    fi
done
capture_unit=/etc/systemd/system/vinylstream.service
[[ ! -L "$capture_unit" && -f "$capture_unit" ]] || { echo 'Managed capture unit is missing.' >&2; exit 1; }
grep -q '^Description=VinylPi' "$capture_unit" || { echo 'Refusing unmanaged capture unit.' >&2; exit 1; }
echo 'Adds the live dashboard and a local management broker. Capture keeps running.'
echo 'Recognition and the stream proxy restart once to load idle/noise detection; listeners may briefly reconnect.'
echo 'This interface has no login. Use it only on a trusted LAN or over an SSH tunnel.'
echo 'No firewall or router ports are opened. Icecast remains on loopback.'
CONSTRAINTS=$(python3 "$ROOT/scripts/dependency_constraints.py")
# Fail before stopping any service or changing installed files if staging fails.
runtime=$(python3 "$ROOT/scripts/playback_runtime.py" prepare "$ROOT" /opt/vinylpi)
backup=$(mktemp -d /var/backups/vinylpi-web.XXXXXXXX)
chmod 0700 "$backup"
cp -a -- /etc/vinylpi "$backup/config"
cp -a -- /opt/vinylpi/vinylpi "$backup/code"
cp -a -- "$capture_unit" "$backup/"
if [[ -d /opt/vinylpi/web/app ]]; then cp -a -- /opt/vinylpi/web/app "$backup/app"; fi
restore_runtime_on_error() {
    local status=$?
    if [[ $status -ne 0 ]]; then
        python3 "$ROOT/scripts/playback_runtime.py" rollback /opt/vinylpi "$backup" || echo 'Runtime recovery needs manual review; keep the private backup.' >&2
    fi
}
trap restore_runtime_on_error EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
for unit in vinylpi-control vinylpi-web vinylpi-airplay-clock; do
    if [[ -e "/etc/systemd/system/$unit.service" ]]; then
        cp -a -- "/etc/systemd/system/$unit.service" "$backup/"
        systemctl stop "$unit.service"
    fi
done
python3 "$ROOT/scripts/playback_runtime.py" activate /opt/vinylpi "$runtime" "$backup"
install -d -m 0755 /opt/vinylpi/constraints
install -m 0644 "$CONSTRAINTS" /opt/vinylpi/constraints/
python3 "$ROOT/scripts/install_airplay.py"
if ! getent group vinylpi-web >/dev/null; then groupadd --system vinylpi-web; fi
if ! id vinylpi-web >/dev/null 2>&1; then
    useradd --system --gid vinylpi-web --home-dir /nonexistent --no-create-home --shell /usr/sbin/nologin vinylpi-web
fi
install -d -m 0755 /opt/vinylpi/vinylpi /opt/vinylpi/scripts /opt/vinylpi/web/app
install -m 0644 "$ROOT"/vinylpi/*.py /opt/vinylpi/vinylpi/
install -m 0644 "$ROOT"/web/app/* /opt/vinylpi/web/app/
install -m 0644 "$ROOT/scripts/setup_web.py" /opt/vinylpi/scripts/
install -m 0644 "$ROOT/uninstall.sh" /opt/vinylpi/
command -v openssl >/dev/null || { echo 'Install openssl before running this installer.' >&2; exit 1; }
python3 /opt/vinylpi/scripts/setup_web.py
python3 "$ROOT/scripts/setup_logging.py"
for unit in vinylpi-control vinylpi-web vinylpi-airplay-clock; do
    install -m 0644 "$ROOT/systemd/$unit.service" "/etc/systemd/system/$unit.service"
done
# Apply credential/start ordering on the next capture restart. Do not restart
# capture here: existing listeners and endurance monitoring keep their source.
install -m 0644 "$ROOT/systemd/vinylstream.service" "$capture_unit"
systemctl daemon-reload
systemctl enable --now vinylpi-airplay-clock.service vinylpi-control.service vinylpi-web.service
systemctl is-active vinylpi-airplay-clock.service vinylpi-control.service vinylpi-web.service
systemctl restart vinylrecognition.service vinylproxy.service
echo "Web interface installed. Private recovery backup: $backup"
echo 'Open http://<device-address>:<chosen-HTTP-port>/ (fresh install; existing listeners are preserved) to use playback, settings, logs and system controls.'
