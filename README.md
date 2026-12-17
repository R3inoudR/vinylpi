<p align="center"><img src="assets/logo.svg" width="520" alt="VinylPi — Analog soul. Digital reach."></p>

# VinylPi

**Bring your vinyl collection into the smart home.**

VinylPi captures a turntable's stereo line output with ALSA, streams MP3 through
FFmpeg and Icecast, identifies music with ShazamIO, and adds current track artwork
to an ICY stream for compatible players and apps, including Music Assistant.

**Version 0.2.0.dev0.** `main` is the version in daily use: it runs on the
author's own Raspberry Pi with Google Cast and AirPlay playback. There is no
tagged release yet, and installations are not upgraded automatically. Read
[upgrade and recovery](docs/upgrade-recovery.md) before updating an installation.

## Device playback

VinylPi plays the turntable on Google Cast and AirPlay devices from **Play on**,
and shares the stream URL and an M3U playlist for other players; see the
[player setup guide](docs/player-guide.md). The full-suite and web installers
include the playback dependencies. No device starts automatically during installation.

AirPlay offers per-player Play/Stop with coordinated multiroom audio, local
discovery, TV PIN pairing and private credential storage. The web installers
fetch a checksum-pinned upstream `cliairplay` helper, license and third-party
notices for 64-bit ARM/x86 Linux. FFmpeg decodes the existing MP3 stream; no
second ALSA capture is opened. Google Cast plays on single receivers and on
existing Google Home groups. Mixed Cast/AirPlay groups are not supported.

## Features

- 44.1 kHz, 16-bit stereo capture; MP3 at 320 kbps by default (128/192/256/320 configurable).
- Generic ALSA capture device enumeration, USB preference and explicit selection.
- Interactive installation, capture probing, private generated secrets and conflict checks.
- Recognition from the Icecast stream: no second process opens the soundcard.
- Twelve-second mono recognition samples, silence detection and bounded error backoff.
- Atomic JSON metadata, stale-data fallback, ICY `StreamTitle` and `StreamUrl` artwork.
- A read-only systemd bind mount shares metadata between separate dynamic users.
- Dedicated Icecast instance, four audio services, health check and uninstall.
- Live dashboard, theme/display modes, logs/settings without login and a local management broker.
- Optional web HTTPS, or a reverse proxy such as Nginx Proxy Manager in front of HTTP.
- Independent 60-second rollback safeguard for web-port changes.
- Private capture-mixer profile restored after the selected PCM opens.
- English documentation, MIT license and GitHub Actions checks.

## Architecture

```text
Turntable (LINE, or external phono preamp)
  -> stereo USB line-in -> ALSA -> FFmpeg (320 kbps stereo)
  -> Icecast 127.0.0.1:8000/vinyl.mp3 ----------> local diagnostic audio
       |                 |
       |                 +-> 12 s sample -> ShazamIO -> metadata.json
       |                                               |
       +-> VinylProxy :8001/vinyl.mp3 <--- read-only systemd bind mount
                 | MP3 + ICY StreamTitle + artwork StreamUrl
                 +-> Music Assistant -> speakers / Home Assistant
```

The proxy does not re-encode audio and does not download or host cover images.
Icecast listens on loopback only; port 8001 is the LAN audio endpoint.
Players/metadata consumers must be able to fetch the returned artwork URL.
Recognition uses an unofficial external service. Its availability and accuracy
are independent of local audio playback.

## Requirements

- Raspberry Pi OS Lite **64-bit**, based on Debian 12/13; Python 3.11+,
  systemd 247+. The installer also accepts x86_64 Debian for development.
- A USB interface with **stereo line-in**, compatible with ALSA; many cheap USB
  microphone adapters only capture mono. Hardware detection cannot prove fidelity.
- Turntable set to LINE, or a suitable phono preamp; stable power/network.
- Internet for dependency installation and Shazam recognition; a trusted LAN for audio.
- A fresh host without another VinylPi installation or active Icecast instance.

## Install

Review the scripts before running them as root. Do not run this on your existing
working Pi without reading [migration](docs/migration.md). The installer refuses
the legacy paths rather than overwriting them.

```bash
git clone https://github.com/R3inoudR/vinylpi.git
cd vinylpi
bash install.sh --check
sudo bash install.sh
```

Select the capture device and ports, then confirm configuration. A source password
can be entered without echo or generated automatically. Relay/admin passwords are
generated independently; no secrets are printed. You must select and tune the
soundcard's line-in/capture mixer yourself, because controls vary by hardware.

The installer creates its own `vinylpi-icecast.service`. It does not overwrite
`/etc/icecast2/icecast.xml`. If it installs the Icecast OS package for the first time,
it stops/disables that package's newly installed default service before starting
the dedicated instance. Existing active Icecast installations cause an early exit.

Full steps and recovery: [installation guide](docs/installation.md).

## Play

Add a custom radio station in Music Assistant using your Pi's LAN address:

```text
http://<PI-LAN-ADDRESS>:8001/vinyl.mp3
```

Use your selected port if different. Set a static image for fallback, enable radio
metadata/artwork lookup where your MA version provides those settings, then stop
playback, clear the queue and restart the station. Start with a single player.
See [Music Assistant / Home Assistant](docs/integrations.md).

```bash
sudo python3 /opt/vinylpi/scripts/healthcheck.py
curl -fsS http://127.0.0.1:8001/metadata
```

Health checks verify local services, fresh metadata and a framed audio block;
they do not prove acoustic quality, recognition correctness or client cover rendering.

## Configuration and management

The web interface supports independent HTTP/HTTPS ports and certificate upload.
Fresh installations default to HTTP, with HTTPS optional. Behind a reverse proxy,
set its public name as the reverse proxy hostname. See
[web setup, TLS and reverse proxies](docs/web-interface.md).

The [example config](config/vinylpi.env.example) explains the generated settings.
See [configuration](docs/configuration.md), [troubleshooting](docs/troubleshooting.md)
and [architecture](docs/architecture.md) for tuning and service details.

```bash
sudo systemctl restart vinylstream
sudo systemctl restart vinylrecognition
sudo systemctl restart vinylproxy
# Remove services and application; retain config/secrets and OS packages:
sudo bash uninstall.sh
# Explicitly remove saved configuration too:
sudo bash uninstall.sh --purge-config
```

Audio ports are unauthenticated. Do not expose them to the internet. FFmpeg's
source password can appear in process arguments/logs despite private config file
permissions. Use a unique source secret; read [security](SECURITY.md) before
sharing diagnostics.

Reviewed Python 3.11–3.13 dependency sets ship in
[constraints](constraints/README.md) and are used by all installers.

## Develop

```bash
python3 -m unittest discover -s tests -v
python3 -m compileall -q vinylpi scripts tests
node --check web/app/app.js
node --test tests/test_dashboard.cjs
bash -n install.sh uninstall.sh
shellcheck install.sh uninstall.sh
```

Tests use synthetic audio, fake HTTP upstreams and mocked recognition/admin calls.
They make no Shazam requests. CI additionally installs ShazamIO, checks imports
and dependencies, and verifies systemd unit syntax on Linux. Passing tests do
not replace listening on real hardware after a change.

[Contributing](CONTRIBUTING.md) · [Brand assets](docs/branding.md) ·
[Changelog](CHANGELOG.md) · [MIT license](LICENSE)
