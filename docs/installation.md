# Installation

## Prepare a fresh Raspberry Pi

Use Raspberry Pi Imager to install Raspberry Pi OS Lite 64-bit. Configure your
own user, SSH and network. Prefer a DHCP reservation for the Pi. A Zero 2 W has
limited resources and only 2.4 GHz Wi-Fi; a stronger Pi or wired network can help
with multiple listeners. Full-suite installation was verified on an isolated ARM64
Debian 13 test Pi with virtual ALSA; that does not qualify every Pi model or physical soundcard.

Connect your stereo USB interface to the USB data/OTG port, not a power-only port.
Connect the turntable's LINE output to the actual line input. A PHONO output needs
a preamp. Do not assume a microphone socket accepts stereo line level.

Before installing, review this repository. Keep a backup of any existing system;
the installer is deliberately for a fresh host. Run:

```bash
bash install.sh --check
sudo bash install.sh
```

`--check` reads OS, architecture, systemd and existing paths/units; it makes no
changes. It does not install packages, enumerate cards or prove port availability.
Installation requires an interactive terminal and an explicit `INSTALL` response.
Use Python 3.11, 3.12 or 3.13 with the bundled dependency constraints. Missing
constraint sets or unsupported Python versions fail before package/config changes.

The installer then:

1. Updates apt indexes and installs ALSA utilities, FFmpeg, Icecast and Python tools.
2. If Icecast was newly installed, stops/disables only its newly installed package
   service. An already active Icecast instance is refused instead.
3. Lists capture devices from `arecord -l`, using stable ALSA IDs. USB devices are
   listed first when sysfs identifies them. You must explicitly choose a device.
4. Checks your selected listening ports and asks for or generates a unique source
   password. Enter 20–128 URL-safe characters for a custom password.
5. Shows the capture/port summary and requires `CONFIGURE`. Then runs a one-second
   S16_LE / 44.1 kHz / stereo capture probe to `/dev/null`; it saves/uploads no audio.
   The selected card's mixer controls are snapshotted before this probe and saved
   privately for restoration after capture opens at each stream startup.
6. Creates private config, the application/venv, dependency snapshot and four services.
7. Enables the audio services, then runs web setup: select the HTTP port, install
   Google Cast/AirPlay dependencies and the clock/web/control services. HTTPS is
   disabled initially. All seven units are enabled; no receiver starts automatically.
   Existing mixer settings are preserved and no reboot is performed.

Ports are checked before configuration; another process could claim them later.
Logs and the health check help detect that race. Package/network failures can leave
packages installed. The installer does not claim to be transactional.

## Configure the mixer

```bash
arecord -l
python3 scripts/detect_audio.py
# Substitute the selected card ID, without hw:CARD= or ,DEV=:
amixer -c <CARD_ID> scontents
alsamixer -c <CARD_ID>
```

Use Capture/All views, select Line as capture source, enable capture, disable
unwanted microphone/SPDIF inputs when supported and adjust gain while listening
to a loud passage. Aim below clipping in both channels. No universal mixer command
is safe across all interfaces, so installation never changes these controls.

For a direct capture meter, stop the stream first to avoid `Device busy`:

```bash
sudo systemctl stop vinylstream
arecord -D hw:CARD=<CARD_ID>,DEV=0 -f S16_LE -r 44100 -c 2 -vv /dev/null
# Ctrl+C ends the meter.
sudo alsactl store
sudo systemctl start vinylstream
```

Confirm `alsa-restore.service` restores settings after reboot. It can be a static
unit and need no manual enable. Do not blindly copy mixer percentages from other
soundcards.

Do this before accepting `CONFIGURE`: the snapshot preserves current controls,
including an incorrect Mic selection if you have not corrected it first. A valid
MP3 stream and fresh fallback metadata do not prove the turntable is audible.

## Verify before Music Assistant

```bash
systemctl is-active vinylpi-icecast vinylstream vinylrecognition vinylproxy
sudo python3 /opt/vinylpi/scripts/healthcheck.py
curl -fsS http://127.0.0.1:8001/metadata
```

Use your chosen proxy port if different. The health check reads the installer port
snapshot unless you pass `--proxy-port`. While a record plays, metadata should
contain `title`, an HTTP(S) `artwork` URL when supplied by Shazam, and `updated_at`.
Test `http://<PI-LAN-ADDRESS>:8001/vinyl.mp3` in VLC. Icecast port 8000 is loopback
only; local/SSH-tunnel diagnostics are described in [integrations.md](integrations.md).
Confirm both channels, no clipping, and no dropouts.

Then reboot once and check that audio, recognition and cover art in Music Assistant
come back without manual steps.

## If installation stops

Read the last error; do not keep rerunning a partly installed setup. Package
installation may already have occurred, and `/etc/vinylpi` or `/opt/vinylpi` may exist.
No existing unrelated config is automatically restored or deleted. If a VinylPi
managed directory exists, use this repository's `sudo bash uninstall.sh`, optionally
with `--purge-config` after making a private backup. The uninstall script checks
markers and the exact directories before removal. If only config exists, it can
remove that partial installation too. If no managed paths exist, fix the device,
network or port issue and rerun the installer.

OS packages remain after uninstall. A newly installed default `icecast2.service`
stays disabled; if you intend to use that service independently, configure it and
enable it yourself. Never enable both instances on the same port.

An unsupported ShazamIO native wheel on your OS/Python/architecture may require
build tooling or a different supported platform. This is not silently worked
around with an unpinned dependency. The installer records successful resolved
versions in `/etc/vinylpi/installed-requirements.txt`.

## Clean uninstall and reinstall qualification

Uninstall removes the owned journal-retention symlink as well as the application
and managed units. A foreign policy at that location is rejected before services
are stopped. Configuration is retained by default; `--purge-config` also removes
private application configuration and state. OS packages, mixer settings and old
journal records remain. Preserve a private recovery backup before a purge.

Installers copy runtime code/assets and required license material to the Pi, not
the test suite.
