# Troubleshooting and maintenance

| Symptom | Check |
| --- | --- |
| No capture devices | `lsusb`, `arecord -l`, USB data port, adapter and power |
| Device busy | Stop `vinylstream` before `arecord`; stop other audio capture processes |
| Unsupported sample format | Probe S16_LE / 44100 / 2 channels; use a supported stereo interface |
| Silence | LINE output, real line-in socket, capture source/switch and gain |
| Distortion | Lower line-in gain; avoid PHONO/LINE mismatch and clipping |
| Icecast authentication failure | Source password must match private XML and env file |
| Icecast unavailable / 404 | Check dedicated service and active FFmpeg source; mount exists only while source connects |
| Proxy 502 | Icecast unavailable or unexpectedly returning embedded ICY upstream |
| `/metadata` lacks `updated_at` | Missing, unreadable, malformed or expired JSON; check recognition and bind mount |
| Permission denied | Verify dynamic-user runtime directory/mount; never chmod `/run/private` |
| Recognition errors | Internet/DNS, provider availability, sample level and dependency compatibility; wait for backoff |
| Quiet music skipped | Lower threshold, e.g. -50 dBFS; retest silence and soft passages |
| Noise recognized as music | Raise threshold, e.g. -40 dBFS; address hum/capture gain |
| Title correct, cover absent | Check JSON artwork, ICY StreamUrl, image reachability and MA client/version support |
| Old cover persists | Wait for new metadata; stop playback, clear queue, restart station |
| Wrong release cover | Recognition identifies a digital release; not necessarily the physical pressing |
| Proxy stopped after recognition maintenance | Start recognition, then restart proxy and check both |
| Dropouts | Test local/tunneled Icecast in VLC; inspect Wi-Fi, CPU, USB power and client count |
| Reboot loses gain | Check `alsa-restore.service` and stored mixer state |

```bash
systemctl status vinylpi-icecast vinylstream vinylrecognition vinylproxy --no-pager
sudo journalctl -b -u vinylstream -u vinylrecognition -u vinylproxy -n 60 --no-pager
sudo python3 /opt/vinylpi/scripts/healthcheck.py
```

Inspect logs locally: FFmpeg logs/process arguments can reveal the source password.
Do not paste raw `systemctl status`, journals, environment or process listings into
public issues. Redact first. Icecast logs are under `/var/log/vinylpi-icecast`.
They are size-limited by Icecast settings; review retention on your host.

If unit files change, run `sudo systemctl daemon-reload`. Restart services in order:
dedicated Icecast, stream, recognition, proxy. An explicit recognition stop may
stop the proxy; a later start does not guarantee reverse-dependent units restart.

## Back up and upgrade

There is no automatic in-place upgrader; see [upgrade and recovery](upgrade-recovery.md). Keep the application checkout/ZIP,
private `/etc/vinylpi`, unit files, `/var/lib/alsa/asound.state`, version information
and any custom station image. Back up secrets encrypted and outside a Git repository.
The venv is rebuildable and should not be your only dependency backup. Preserve
`installed-requirements.txt` privately for your known-good installation.

Test new versions on a separate card/host first. For a clean reinstall, securely
back up config, uninstall, explicitly purge the retained config, then run the new
installer and reapply only understood settings. A new source password is harmless
to MA because MA connects to an unauthenticated audio URL. Do not blindly merge
old unit/config files into a new release. See [migration](migration.md).

For audio diagnostics while the proxy is unavailable, use Icecast locally or
through an authenticated SSH tunnel as described in [integrations](integrations.md).
MA normally stays on port 8001; port 8000 is intentionally not exposed to the LAN.
Retain the original installation privately if you need to roll back the whole application.
