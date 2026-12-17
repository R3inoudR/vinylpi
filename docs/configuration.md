# Configuration

Use **Menu → System → Configure** for supported audio, recognition, log and
network settings. The sections below describe the underlying advanced files; do
not edit them concurrently with a pending web configuration transaction.

The installer writes `/etc/vinylpi` mode 0700 and private files mode 0600. Systemd
reads the environment files before switching to each service's dynamic user.
Do not `source` these files, commit them or paste them in issues.

| Setting | Default | Meaning |
| --- | --- | --- |
| ALSA_DEVICE | Selected interactively | `hw:CARD=<stable ID>,DEV=<number>`; `plughw:` also accepted for deliberate ALSA conversion |
| ICECAST_PASSWORD | Generated or entered | Source authentication; must match Icecast XML |
| ICECAST_PORT | 8000 | Internal loopback requests and Icecast listening port |
| PROXY_HOST | 0.0.0.0 | Proxy IPv4 bind address; `127.0.0.1` restricts access to this host |
| PROXY_PORT | 8001 | Proxy HTTP port |
| MP3_BITRATE_KBPS | 320 | MP3 encoder bitrate and ICY bitrate header; 128, 192, 256 or 320 |
| RECOGNITION_INTERVAL | 30 | Seconds between cycle starts when processing finishes in time; 15–900 |
| SAMPLE_DURATION | 12 | Recognition sample duration, 5–12 seconds |
| SILENCE_THRESHOLD | -45 | Skip recognition below this RMS dBFS value; -100 through 0 |
| RESET_AFTER | 90 | Clear metadata after no recent match / sustained silence; 30–3600 seconds |
| METADATA_MAX_AGE | 180 | Proxy rejects older JSON; 30–3600 seconds |
| FALLBACK_TITLE | Turntable | Display while idle/unknown; no artwork |

The stream defaults to 44.1 kHz stereo MP3 at 320 kbps. The web configuration also
offers 48 kHz and mono, or capability-based automatic rate/channel selection.
Auto probes supported formats; it does not prove both physical inputs have sound.
When editing advanced files manually, set the same
`MP3_BITRATE_KBPS` in both environment files when changing bitrate, then restart
capture and proxy. Recognition decodes a separate
12-second mono PCM WAV at 16 kHz from Icecast. It never opens ALSA directly.

`vinylpi.env` contains stream/recognition settings and the source password.
`proxy.env` contains only Icecast/proxy ports, bitrate, bind address, max age and fallback
title; the proxy receives no source credentials. Keep common settings consistent
in both files. Use `sudoedit` and preserve permissions. For a title with spaces,
use systemd environment syntax, e.g. `FALLBACK_TITLE="My Turntable"`.

`icecast.xml` is the dedicated instance's configuration. Its source/relay/admin
passwords are different secrets. A source-password change must also update
`vinylpi.env`. Port changes must match XML, both env files, and the MA station.
Update `/etc/vinylpi/install.json` for the health check, or pass `--proxy-port`.

```bash
sudo systemctl restart vinylpi-icecast
sudo systemctl restart vinylstream
sudo systemctl restart vinylrecognition
sudo systemctl restart vinylproxy
```

For recognition-only changes, restart recognition then proxy. Explicitly stopping
recognition can stop the proxy because of `Requires=`. Its read-only bind mount
requires the recognition runtime directory to exist. Always check both afterward.

The max age should exceed the normal recognition interval. During long API error
backoff, the proxy intentionally falls back even if the recognition service is
still running. A transient missing artwork URL for the same track retains the last
known artwork. A different track without artwork clears it.

The read-only metadata paths are intentionally fixed: writer
`/run/vinylmetadata/metadata.json`, proxy `/run/vinylshared/metadata.json`, and
mount source `/run/private/vinylmetadata`. Do not change `/run/private` permissions.

## Capture mixer profile

`/etc/vinylpi/capture-mixer.state` is a private snapshot of the selected capture
card's mixer controls, taken before the installer capture probe. Set the intended
input, capture enable switches and gain before configuration. The installer does
not guess hardware-specific controls or gains.

Systemd supplies this profile as a read-only credential to `vinylstream`.
`ExecStartPost` waits for the selected ALSA capture PCM to reach RUNNING, then
restores only that card with the stream user's audio-group permissions. A missing
profile, capture-start timeout or failed restore fails service startup; it does
not silently initialize the soundcard to a different input. The profile is separate
from the global ALSA shutdown state, which may otherwise retain unwanted defaults.

Existing installations created before this fix need a verified mixer profile,
the new `vinylpi.mixer` module and the matching stream unit installed together.
Do not replace only the unit: its required credential must already exist.
