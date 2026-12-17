#!/usr/bin/env bash
# Device playback updater. Capture unit definition updates; running audio is not restarted.
set -Eeuo pipefail
umask 077
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
case "${1:-}" in
    --help|-h) echo 'Usage: sudo bash install-playback.sh [--disable]'; exit 0 ;;
    --disable|'') ;;
    *) exit 2 ;;
esac
[[ $# -le 1 && $EUID -eq 0 && -t 0 ]] || { echo 'Use an interactive sudo terminal.' >&2; exit 1; }
[[ ! -L /opt/vinylpi && -f /opt/vinylpi/.managed ]] || exit 1
[[ $(cat /opt/vinylpi/.managed) == 'VinylPi managed installation v1' ]] || exit 1
[[ -f /etc/systemd/system/vinylpi-web.service ]] || { echo 'Install the web interface first.' >&2; exit 1; }
dropdir=/etc/systemd/system/vinylpi-web.service.d
dropfile=$dropdir/50-playback.conf
[[ ! -L "$dropdir" && ! -L "$dropfile" ]] || exit 1
if [[ -e "$dropfile" ]]; then grep -q '^# VinylPi optional device playback$' "$dropfile" || exit 1; fi
clock=/etc/systemd/system/vinylpi-airplay-clock.service
[[ ! -L "$clock" ]] || exit 1
if [[ -f "$clock" ]]; then grep -q '^Description=VinylPi' "$clock" || exit 1; fi
if [[ ${1:-} == --disable ]]; then
    install -d -m 0755 "$dropdir"
    cat > "$dropfile" <<'EOF'
# VinylPi optional device playback
[Service]
Environment=VINYLPI_PLAYBACK=0
EOF
    systemctl daemon-reload
    systemctl restart vinylpi-web.service
    if [[ -f "$clock" ]]; then systemctl disable --now vinylpi-airplay-clock.service; fi
    echo 'Device playback disabled; audio services were not restarted.'
    exit 0
fi
CONSTRAINTS=$(python3 "$ROOT/scripts/dependency_constraints.py")

echo 'Updates Google Cast/AirPlay device playback for trusted-LAN users.'
echo 'Only the web interface restarts. No speaker is started automatically.'
echo 'The capture unit definition is updated; its start behavior applies on the next capture start/reboot.'
echo 'Running capture/Icecast are not restarted. Stream ports, router and firewall settings stay unchanged.'
read -r -p 'Type PLAYBACK to install: ' answer
[[ $answer == PLAYBACK ]] || exit 1
for directory in /opt/vinylpi/web /opt/vinylpi/web/app /opt/vinylpi/vinylpi; do
    [[ ! -L "$directory" ]] || exit 1
done
capture_unit=/etc/systemd/system/vinylstream.service
[[ ! -L "$capture_unit" && -f "$capture_unit" ]] || { echo 'Managed capture unit is missing.' >&2; exit 1; }
grep -q '^Description=VinylPi' "$capture_unit" || { echo 'Refusing unmanaged capture unit.' >&2; exit 1; }
backup=$(mktemp -d /var/backups/vinylpi-playback.XXXXXXXX)
cp -a -- "$capture_unit" "$backup/"
cp -a -- /opt/vinylpi/web/app "$backup/app"
cp -a -- /opt/vinylpi/vinylpi/web_server.py "$backup/web_server.py"
cp -a -- /opt/vinylpi/vinylpi "$backup/code"
if [[ -f "$clock" ]]; then cp -a -- "$clock" "$backup/"; fi
if [[ -f "$dropfile" ]]; then cp -a -- "$dropfile" "$backup/50-playback.conf"; fi
# Preparation never modifies the live venv. Versioned paths keep venv shebangs valid.
runtime=$(python3 "$ROOT/scripts/playback_runtime.py" prepare "$ROOT" /opt/vinylpi)
restore_runtime_on_error() {
    local status=$?
    if [[ $status -ne 0 ]]; then
        python3 "$ROOT/scripts/playback_runtime.py" rollback /opt/vinylpi "$backup" || echo 'Runtime recovery needs manual review; keep the private backup.' >&2
    fi
}
trap restore_runtime_on_error EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
systemctl stop vinylpi-web.service
python3 "$ROOT/scripts/playback_runtime.py" activate /opt/vinylpi "$runtime" "$backup"
python3 "$ROOT/scripts/install_airplay.py"
install -d -m 0755 /opt/vinylpi/constraints
install -m 0644 "$CONSTRAINTS" /opt/vinylpi/constraints/
install -m 0644 "$ROOT/vinylpi/casting.py" "$ROOT/vinylpi/cast_native.py" "$ROOT/vinylpi/airplay.py" "$ROOT/vinylpi/airplay_group.py" "$ROOT/vinylpi/player_artwork.py" "$ROOT/vinylpi/web_server.py" /opt/vinylpi/vinylpi/
install -m 0644 "$ROOT"/web/app/* /opt/vinylpi/web/app/
install -m 0644 "$ROOT/uninstall.sh" /opt/vinylpi/
install -d -m 0755 "$dropdir"
cat > "$dropfile" <<'EOF'
# VinylPi optional device playback
[Unit]
After=vinylpi-airplay-clock.service

[Service]
ExecStart=
ExecStart=/opt/vinylpi/playback-venv/bin/python -m vinylpi.web_server
Environment=VINYLPI_PLAYBACK=1
# ifaddr/getifaddrs needs netlink to enumerate local interfaces for discovery.
RestrictAddressFamilies=
RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6 AF_NETLINK
EOF
install -m 0644 "$ROOT/systemd/vinylpi-airplay-clock.service" /etc/systemd/system/vinylpi-airplay-clock.service
install -m 0644 "$ROOT/systemd/vinylstream.service" "$capture_unit"
systemctl daemon-reload
systemctl enable --now vinylpi-airplay-clock.service
systemctl restart vinylpi-web.service
systemctl is-active vinylpi-web.service
printf 'Device playback installed. Backup: %s\n' "$backup"
