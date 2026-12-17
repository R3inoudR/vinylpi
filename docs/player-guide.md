# Listening on speakers and in other apps

VinylPi provides a local live MP3 stream independently of Music Assistant or Home
Assistant. Open **Play on → Use the stream in another app** to copy the current
stream URL or download an M3U playlist. The address includes your configured host,
stream port and MP3 filename; the web interface's HTTP/HTTPS port is separate.

## Direct device playback

Open **Play on** and press **Play** next to each speaker or TV you want to hear.
Every active player has its own volume, mute and **Stop** controls. Stopping one
player leaves unrelated receivers running. Closing the browser leaves audio running.
Unpaired AirPlay players show **Pair** first; the device options (⋯) let you forget
an existing pairing. Google Cast and AirPlay are supported; the Sonos adapter is removed.

### Multiple players

Press **Play** on another supported Cast player to join the same native Google
playback session. **Stop** removes that player while others continue; volume and
mute target the physical receiver. Google handles synchronization and session
relocation. VinylPi creates no persistent speaker groups. Unsupported sessions
show an error and preserve current playback, with no independent-stream fallback.
Existing Google Home groups can still be started. Their known members appear with
individual controls; the group row stops the whole Cast session.

For AirPlay, press **Play** on each receiver individually (up to 6). There is no
group creation or saved-group menu. Adding/removing an AirPlay receiver rebuilds
the coordinated AirPlay audio and may briefly interrupt the other AirPlay receivers.
Their volume and mute settings are preserved. Independent Cast targets keep playing.
Up to 8 receiver entries can be controlled in total. Cast and AirPlay can play at
the same time, but timing between protocols can differ.

One FFmpeg decoder supplies identical PCM to all AirPlay members. Receivers share
a commanded start time; native AirPlay 2 receivers also use a shared PTP clock.
The separate clock service has only the privileged-port capability; the web
interface remains unprivileged. PTP requires LAN UDP 319/320 connectivity.
VinylPi does not change router or firewall rules. A missing clock, timeout,
receiver disconnect or corrected start aborts the entire group. Capture and the
MP3 stream remain independent. Restarting the web sender ends AirPlay playback.

Multiroom alignment has been checked by ear on two Samsung TVs. Long-term drift
and recovery may differ per receiver model.

Discovery uses local multicast. For routed networks use **Device not listed? →
IP address**, with device-control and stream access allowed by your router.
There is no subnet sweep. Manual addresses must be private LAN addresses.

Cast receivers fetch the MP3 stream from the Pi; AirPlay is pushed from the Pi.
Enabling HTTPS for the web UI does not enable HTTPS on the MP3 listener.
Cast receives title/artwork at playback start; VinylPi does not reload audio for
each identification. AirPlay metadata updates do not restart its audio feed.
Artwork availability and buffering delay depend on the receiver.

## Native Home Assistant (without Music Assistant)

A dashboard shortcut named VinylPi can send the local MP3 stream directly to an
existing media_player entity. On Home Assistant 2026.5 or later, add a Manual card
to an editable dashboard and paste the following, replacing the entity and URL:

```yaml
type: shortcut
label: VinylPi
icon: mdi:record-player
tap_action:
  action: perform-action
  perform_action: media_player.play_media
  target:
    entity_id: media_player.your_speaker
  data:
    media_content_id: "http://vinylpi.local:8001/vinyl.mp3"
    media_content_type: music
```

On older versions use `type: button` and `name: VinylPi` instead of `type: shortcut`
and `label: VinylPi`, keeping the tap action. The player must accept MP3 URLs and
reach VinylPi. Music Assistant is optional. The web guide generates both this
card and a standalone action with the current stream address; no Home Assistant
configuration is created automatically.

The same play_media action can be used in Tools → Actions (Developer tools in
older versions), a script or an automation. Playback runs on the selected speaker.
Use that speaker's media controls for volume and Stop.

An item in Home Assistant's Media browser is a different integration point:
media-source integrations supply the browser's entries. Radio Browser exposes a
shared internet-station directory; it does not register this private stream.
VinylPi does not ship a Home Assistant media-source integration. The dashboard
shortcut provides a persistent launch control without one.

[Shortcut card](https://www.home-assistant.io/dashboards/shortcut/),
[Play media action](https://www.home-assistant.io/actions/media_player.play_media/),
[Media sources](https://www.home-assistant.io/integrations/media_source/),
[Radio Browser](https://www.home-assistant.io/integrations/radio_browser/).

## Other platforms

| Platform | Way to use the stream | Tested |
| --- | --- | --- |
| Google Cast | Direct playback and native session expansion; existing Google Home groups | Single receivers and existing Google Home groups |
| Apple AirPlay | Direct sender; Pair before Play; multiple receivers coordinated by VinylPi | Samsung TVs, audio and artwork |
| Home Assistant | Native play_media action or a permanent dashboard shortcut | URL playback; no dedicated VinylPi media-source integration |
| Music Assistant | Add a custom radio station using the Builtin provider | Live audio and changing track information |
| VLC | Open Network Stream; paste the URL, or open the M3U playlist | Not tested on a device |
| Kodi | Put the URL in a file named VinylPi.strm and open it | Not tested on a device |

References:
- [Music Assistant Builtin provider](https://www.music-assistant.io/music-providers/builtin/)
- [VLC media documentation](https://docs.videolan.me/vlc-user/desktop/3.0/en/basic/media.html)
- [Kodi stream files](https://kodi.wiki/view/Strm)
- [PyChromecast](https://github.com/home-assistant-libs/pychromecast)

## Installation and recovery

Full-suite and web installations include the separate playback
Python runtime by default. No receiver starts automatically.

For an older installation, `sudo bash install-playback.sh` updates only the web
service and its playback runtime. A private backup is printed by the installer.
`sudo bash install-playback.sh --disable` writes an explicit playback opt-out and
restarts only the web service. Stop receiver playback first if desired; closing a
controller does not stop the receiver. Re-running the updater enables it again.

The extra dependencies are pinned separately in `requirements-playback.txt`.

This has no login, like the rest of VinylPi: any permitted LAN visitor can select
and control players. Existing Host/Origin/CSRF checks also protect player commands.
The root management broker never receives casting commands.


The web service includes AF_NETLINK to the web process's existing address-family
allowlist because ifaddr/getifaddrs needs it for interface enumeration. This was
reproduced under a transient systemd user unit: enumeration failed without it and
passed with it. Existing no-root, no-new-privileges and filesystem protections stay.

## AirPlay pairing and artwork

Enable AirPlay on the receiver. Select **Pair** next to its name, enter the displayed PIN,
then choose the receiver to start playback. Pairing expires after 90 seconds and
is stored in the private web-service state directory, never in API responses.
Forget removes the saved pairing. Initial output volume is 20%.

The Pi sends audio continuously, so closing the browser is fine but a web-service
restart ends AirPlay output. The existing MP3 listener and ALSA capture continue.
Single-player output uses 44.1 kHz, 16-bit stereo PCM and NTP timing; groups
also use the separate shared clock service described above. Text metadata and cover artwork update without reconnecting. Missing covers use
the Deep Groove record logo. Artwork fetches are bounded and restricted to public
recognition CDNs; download failure cannot interrupt the audio.
64-bit ARM/x86 Linux are supported by the pinned helper assets. HomePods, stereo
pairs, physical multiroom, legacy RAOP PIN pairing and password-only receivers
remain outside qualified device support.

The external helper is downloaded from the official airplay-cli release with a
pinned checksum. Its GPL license, third-party notices and corresponding-source
reference are installed alongside it; VinylPi's own code retains its license.
Upstream documents remaining component licensing qualifications in its notices.
No helper executable is redistributed in the VinylPi repository or ZIP.

## Automatic audio address

Configuration shows the resolved audio base URL. Automatic mode uses the HTTPS
hostname when one is configured, otherwise the current device address. It always
uses the audio port and HTTP; enabling web HTTPS does not enable audio TLS.
Disable Use automatic stream address to supply a custom origin, for example an
HTTPS audio reverse proxy. Custom origins take precedence. Automatic mode remains
stored as an empty override, so later hostname/port changes continue to apply.
The shared URL, M3U playlist and direct player connections use the same rule.

## Guide screenshots

The web guide uses real VinylPi screenshots captured with fictional receiver names
and a simulated device provider, never a private installation. No real receiver is
started to produce these images. Google Cast shows the player panel; AirPlay shows
the actual pairing form. Music Assistant and VLC images are linked from their
official documentation with source attribution and no referrer. Those external
images require internet access; the written instructions remain available offline.
Home Assistant also includes generated configuration using the current stream URL. Kodi
uses a one-line STRM file rather than an invented setup screen.
