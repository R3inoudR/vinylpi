#!/usr/bin/env bash
# VinylPi fresh-install workflow. Never run a remote script via curl | bash.
set -Eeuo pipefail
umask 022
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
UNITS=(vinylpi-icecast vinylstream vinylrecognition vinylproxy)

usage() {
    echo 'Usage: sudo bash install.sh [--check]'
    echo '--check performs read-only platform/conflict checks; it installs nothing.'
}
die() { printf '%s\n' "$*" >&2; exit 1; }

case "${1:-}" in
    --help|-h) usage; exit 0 ;;
    --check|'') ;;
    *) usage; exit 2 ;;
esac
[[ $# -le 1 ]] || { usage; exit 2; }
[[ $(uname -s) == Linux ]] || die 'A systemd Linux host is required.'
[[ -d /run/systemd/system ]] || die 'Boot a systemd Linux installation first.'
[[ -f /etc/debian_version ]] || die 'Use Raspberry Pi OS Lite 64-bit / Debian 12 or 13.'
[[ $(uname -m) == aarch64 || $(uname -m) == x86_64 ]] || die 'Use a 64-bit aarch64 or x86_64 OS.'
command -v python3 >/dev/null || die 'Install python3 before running this installer.'
CONSTRAINTS=$(python3 "$ROOT/scripts/dependency_constraints.py")
[[ $(systemctl --version | awk 'NR == 1 {print $2}') -ge 247 ]] || die 'systemd 247+ is required.'
for path in /opt/vinylpi /etc/vinylpi /etc/vinylstream.env /opt/vinylrecognition /opt/vinylproxy /etc/tmpfiles.d/vinylmetadata.conf; do
    [[ ! -e "$path" && ! -L "$path" ]] || die "Existing installation/configuration: $path. See docs/migration.md."
done
for unit in "${UNITS[@]}" vinylpi-control vinylpi-web; do
    [[ $(systemctl show "$unit.service" -p LoadState --value) == not-found ]] || die "Existing $unit.service: refusing to overwrite."
done
if systemctl is-active --quiet icecast2.service; then
    die 'An existing Icecast service is running. See docs/migration.md; it will not be replaced.'
fi
echo 'Preflight passed. This is a fresh install, not an in-place upgrade.'
[[ ${1:-} != --check ]] || exit 0
[[ $EUID -eq 0 ]] || die 'Run sudo bash install.sh, or use --check without sudo.'
[[ -t 0 ]] || die 'An interactive terminal is required.'
echo 'This installs OS/Python packages and four system services, and captures USB audio.'
echo 'It writes /opt/vinylpi, /etc/vinylpi and matching files in /etc/systemd/system.'
echo 'A newly installed Icecast package service is disabled in favor of our dedicated instance.'
echo 'Icecast is internal only (loopback). The proxy serves unauthenticated audio on your LAN.'
echo 'ShazamIO uses an unofficial online recognition service. Internet access is required.'
echo 'Existing mixer settings are retained. Keep these ports off the public internet.'
read -r -p 'Type INSTALL to continue: ' answer
[[ $answer == INSTALL ]] || die 'Cancelled without changes.'
trap 'echo "Installation stopped. Packages may remain. See docs/installation.md for recovery; no automatic destructive rollback." >&2' ERR
had_icecast=no
# shellcheck disable=SC2016 # dpkg, not the shell, expands ${Status}.
if dpkg-query -W -f='${Status}' icecast2 2>/dev/null | grep -q 'install ok installed'; then
    had_icecast=yes
fi
apt-get update
DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends openssl \
    python3 python3-venv python3-pip alsa-utils ffmpeg icecast2 ca-certificates
if [[ $had_icecast == no ]]; then
    # Only the newly installed package service; never stop an existing active instance.
    systemctl disable --now icecast2.service
fi
if systemctl is-active --quiet icecast2.service; then
    die 'Icecast became active during setup. Stopping here without changing its service.'
fi
python3 "$ROOT/scripts/configure.py"
python3 "$ROOT/scripts/setup_logging.py"
install -d -m 0755 /opt/vinylpi
printf '%s\n' 'VinylPi managed installation v1' > /opt/vinylpi/.managed
install -d -m 0755 /opt/vinylpi/vinylpi /opt/vinylpi/scripts
install -m 0644 "$ROOT"/vinylpi/*.py /opt/vinylpi/vinylpi/
install -m 0644 "$ROOT/requirements.txt" /opt/vinylpi/
install -d -m 0755 /opt/vinylpi/constraints
install -m 0644 "$CONSTRAINTS" /opt/vinylpi/constraints/
install -m 0644 "$ROOT/scripts/healthcheck.py" /opt/vinylpi/scripts/
install -m 0644 "$ROOT/uninstall.sh" /opt/vinylpi/
python3 -m venv /opt/vinylpi/venv
/opt/vinylpi/venv/bin/python -m pip install --only-binary=:all: -c "$CONSTRAINTS" -r /opt/vinylpi/requirements.txt
/opt/vinylpi/venv/bin/python -m pip check
/opt/vinylpi/venv/bin/python "$ROOT/scripts/dependency_constraints.py" --check-installed
/opt/vinylpi/venv/bin/python -c 'from shazamio import Shazam; assert callable(Shazam().recognize)'
/opt/vinylpi/venv/bin/python -m pip freeze > /etc/vinylpi/installed-requirements.txt
chmod 0600 /etc/vinylpi/installed-requirements.txt
for unit in "${UNITS[@]}"; do
    install -m 0644 "$ROOT/systemd/$unit.service" "/etc/systemd/system/$unit.service"
done
systemctl daemon-reload
for unit in "${UNITS[@]}"; do
    systemctl enable --now "$unit.service"
done
echo 'Installed. Set the soundcard line-in/capture mixer, then run:'
echo '  sudo python3 /opt/vinylpi/scripts/healthcheck.py'
echo 'Complete docs/acceptance.md before treating this installation as stable.'
echo 'Configure the live dashboard and device playback next.'
bash "$ROOT/install-web.sh"
