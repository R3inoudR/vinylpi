#!/usr/bin/env bash
set -Eeuo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
case "${1:-}" in
    --help|-h) echo 'Usage: sudo bash uninstall.sh [--purge-config]'; exit 0 ;;
    --purge-config|'') ;;
    *) echo 'Unknown option' >&2; exit 2 ;;
esac
[[ $# -le 1 ]] || exit 2
[[ $EUID -eq 0 && -t 0 ]] || { echo 'Run with sudo in an interactive terminal.' >&2; exit 1; }
[[ ! -L /opt/vinylpi && ! -L /etc/vinylpi ]] || { echo 'Refusing symlinked installation paths.' >&2; exit 1; }
[[ -e /opt/vinylpi/.managed || -e /etc/vinylpi/.managed ]] || { echo 'No managed VinylPi installation found.' >&2; exit 1; }
for directory in /opt/vinylpi /etc/vinylpi; do
    if [[ -e "$directory" ]]; then
        [[ -f "$directory/.managed" ]] || { echo "Unmanaged directory: $directory" >&2; exit 1; }
        [[ $(cat "$directory/.managed") == 'VinylPi managed installation v1' ]] || exit 1
    fi
done
echo 'Remove VinylPi services and /opt/vinylpi. OS packages and mixer settings remain.'
echo 'Configuration/secrets and Icecast logs remain unless --purge-config is specified.'
read -r -p 'Type UNINSTALL to continue: ' answer
[[ $answer == UNINSTALL ]] || exit 1
if [[ ${1:-} == --purge-config ]]; then
    read -r -p 'Also delete saved secrets/configuration? Type PURGE: ' answer
    [[ $answer == PURGE ]] || exit 1
fi
units=(vinylpi-airplay-clock vinylpi-web vinylpi-control vinylproxy vinylrecognition vinylstream vinylpi-icecast)
for unit in "${units[@]}"; do
    path="/etc/systemd/system/$unit.service"
    [[ ! -L "$path" ]] || { echo "Refusing symlinked unit: $unit" >&2; exit 1; }
    if [[ -f "$path" ]]; then
        grep -q '^Description=VinylPi' "$path" || { echo "Unmanaged unit: $unit" >&2; exit 1; }
    fi
done
journal_policy=/etc/systemd/journald@vinylpi.conf.d/20-vinylpi.conf
if [[ -e "$journal_policy" || -L "$journal_policy" ]]; then
    [[ -L "$journal_policy" && $(readlink -- "$journal_policy") == /etc/vinylpi/journal-retention.conf ]] || {
        echo 'Refusing unmanaged journal policy.' >&2; exit 1;
    }
fi
for unit in "${units[@]}"; do
    if [[ -f "/etc/systemd/system/$unit.service" ]]; then
        systemctl disable --now "$unit.service"
        rm -- "/etc/systemd/system/$unit.service"
    fi
done
dropfile=/etc/systemd/system/vinylpi-web.service.d/50-playback.conf
if [[ -f "$dropfile" && ! -L "$dropfile" ]] && grep -q '^# VinylPi optional device playback$' "$dropfile"; then
    rm -- "$dropfile"
fi
if [[ -L "$journal_policy" ]]; then
    rm -- "$journal_policy"
    rmdir -- /etc/systemd/journald@vinylpi.conf.d 2>/dev/null || true
fi
systemctl daemon-reload
if [[ -d /var/lib/vinylpi-web ]]; then rm -rf -- /var/lib/vinylpi-web; fi
if [[ ${1:-} == --purge-config && -d /var/lib/vinylpi-control ]]; then rm -rf -- /var/lib/vinylpi-control; fi
if [[ -d /opt/vinylpi ]]; then rm -rf -- /opt/vinylpi; fi
if [[ ${1:-} == --purge-config && -d /etc/vinylpi ]]; then rm -rf -- /etc/vinylpi; fi
echo 'VinylPi removed. OS packages, Icecast package configuration and logs were retained.'
