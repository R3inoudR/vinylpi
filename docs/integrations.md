# Music Assistant and Home Assistant

## Music Assistant

Prove audio in VLC using the LAN proxy URL:

```text
http://<PI-LAN-ADDRESS>:8001/vinyl.mp3
```

Use your selected ports. Add a custom radio station through Music Assistant's
Builtin provider, name it VinylPi or Turntable, and use the proxy URL. Keep a
static station image for fallback. Where available in your MA version, enable
online metadata retrieval and artist/track artwork lookup for radio streams.
After edits, stop playback, clear the queue and play the station again.

The original setup demonstrated Icecast title updates and MA's automatic artwork
lookup. It also demonstrated transmission of the Shazam artwork URL in proxy ICY
`StreamUrl`. Actual dynamic artwork rendering through the proxy was not separately
recorded. Client support for that field and image URL access must be checked on
your MA version; it is not guaranteed just because `/metadata` looks correct.

Test multiple tracks on one player before testing a speaker group. Different
playback protocols and buffering can introduce delay. This is a live radio source,
so ordinary track seeking and per-track queue navigation do not apply.

For direct Icecast diagnostics, use `http://127.0.0.1:8000/vinyl.mp3` on the Pi.
From another computer, create an authenticated SSH tunnel (replace the placeholders):

```bash
ssh -L 18000:127.0.0.1:8000 <USER>@<PI-LAN-ADDRESS>
```

Then use `http://127.0.0.1:18000/vinyl.mp3` on that computer while SSH stays open.
This is a diagnostic path; the MA radio URL stays on port 8001.

[Music Assistant Builtin provider documentation](https://www.music-assistant.io/music-providers/builtin/)

## Home Assistant

Use the MA integration's media-player entity rather than an underlying Cast/Sonos
entity when inspecting MA metadata. Entity IDs and library URIs are installation
specific. This example contains placeholders; replace both and verify the installed
integration's action fields in Developer Tools before use:

```yaml
alias: Play vinyl
icon: mdi:record-player
sequence:
  - action: music_assistant.play_media
    target:
      entity_id: media_player.YOUR_MA_PLAYER
    data:
      media_id: "library://radio/YOUR_RADIO_ID"
      media_type: radio
      enqueue: replace
mode: restart
```

Inspect the chosen entity's title, artist and picture attributes while a known
record plays. VinylPi does not configure Home Assistant or modify dashboards.

Alexa and other remote/cloud playback paths are outside the validated baseline.
Do not expose Icecast or VinylProxy directly to make a cloud speaker work; use the
appropriate MA integration and complete its own secure configuration/testing.
