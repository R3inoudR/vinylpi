# Changelog

## Unreleased — 0.2.0.dev0 (in use on `main`)

- Add a Reverse proxy hostname setting so the web interface works behind a TLS-terminating proxy such as Nginx Proxy Manager, while web HTTPS on the device stays off.
- Remove development and acceptance reports and the static web design preview from the repository; they remain in Git history.

- Wait for background player refresh before handling a control action, and keep Disconnect available for unavailable players. Refresh the setup-guide screenshot.

- Clear disconnected playback controllers when stopping, without stopping audio owned by another app.

- Wait for capture-process credential setup before starting mixer restoration, preventing an intermittent first-start failure.

- Allow immediate reinstallation on ports with recently closed TCP connections; still reject active listeners.

- AirPlay multiroom: fixed groups of 2–6 receivers, one PCM decoder, shared PTP clock and verified commanded start acknowledgements.
- Existing Google Cast groups remain native receiver targets; mixed Cast/AirPlay groups are not supported.

- Align player actions, improve panel legibility and scrolling, move pairing into device menus, and replace duplicate playback labels with an active indicator.
- Remove direct Sonos discovery, playback, dependency and setup guidance. AirPlay no longer displays an experimental label.

- Keep the AirPlay helper directory accessible to the web service under the private installer umask.

- Prefill the automatic audio origin using the configured device hostname and audio port; preserve explicit custom origins.

- Experimental AirPlay output with TV PIN pairing, single-device playback, volume/mute/stop and live text metadata.
- Checksum-pinned external AirPlay helper, private pairing storage and separate player instructions.

- Google Cast and Sonos included in the web installer, with a top-right Play on panel and mobile bottom sheet.
- Expandable player guides with separate native Home Assistant instructions and screenshots.
- Discovery, manual LAN address lookup, volume/mute/stop and external-source ownership checks.
- Stream URL sharing, M3U download and setup guidance for Sonos, Music Assistant, VLC and Kodi.
- Separate dependency environment and opt-in web-service drop-in; no production deployment.
- Receiver/discovery lifecycle, network failure, command validation and stale UI-response regressions.


## 0.1.0rc1 — 2026-11-27

- Complete live audio, recognition, ICY, idle/resume and power/recovery acceptance.
- Reconnect the existing shutdown page after manual power-on; retain the guard
  until a valid new boot identity is observed.
- Add reboot/shutdown recovery regressions and release-candidate qualification notes.
- Log the first TLS handshake warning immediately even on a freshly booted host;
  retain the per-minute warning limit.
- Stable release remains pending the 24–48 hour normal-use endurance run.


## 0.1.0 — 2026-11-26 (preview)

- Package the documented ALSA/FFmpeg/Icecast, ShazamIO and ICY proxy architecture.
- Preserve separate dynamic users and read-only runtime metadata directory sharing.
- Add generic capture selection, safe fresh installer, dedicated Icecast instance,
  health check and guarded uninstall.
- Add metadata validation, exact ICY offsets across short reads, stale fallback,
  recognition state tests and synthetic HTTP integration tests.
- Include English documentation, SVG branding, MIT license and GitHub Actions.
- Extend reusable brand assets with light/dark wordmarks, a record mark and shared
  theme tokens; document the proposed web interface separately from runtime features.
- Fresh Raspberry Pi installation, reboot recovery and actual proxy artwork
  rendering in Music Assistant remain untested for this repository.
