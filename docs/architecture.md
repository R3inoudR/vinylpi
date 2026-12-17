# Architecture and changes from the working installation

VinylPi separates capture, recognition, audio delivery, browser management and
device playback into seven systemd services. Private configuration lives under
`/etc/vinylpi`; runtime code/assets and isolated Python dependencies live under
`/opt/vinylpi`.

| Component | Responsibility |
| --- | --- |
| vinylpi-icecast | Dedicated Icecast process, custom XML, loopback port default 8000 |
| vinylstream | ALSA capture through FFmpeg, MP3 320 kbps stereo to Icecast |
| vinylrecognition | Icecast sampling, ShazamIO, source-title update and JSON |
| vinylproxy | Pass-through audio and ICY metadata, default port 8001 |
| vinylpi-control | Root management broker, restricted local socket and allowlisted operations |
| vinylpi-web | Unprivileged browser interface and Cast/AirPlay control |
| vinylpi-airplay-clock | Restricted shared AirPlay timing helper, low-port bind capability |

The original used the OS `icecast2` service and separate `/opt` directories. The
repository uses one `/opt/vinylpi` tree, private `/etc/vinylpi` config and a dedicated
Icecast service to avoid overwriting the package XML or personal source settings.
The stream mount `/vinyl.mp3`, encoding, sampling defaults and bind-mount pattern
remain the same. Clean application installation has been tested on an isolated ARM64 Pi; pristine-OS
and broader soundcard qualification remain separate.
The dedicated Icecast listener binds only to `127.0.0.1`; LAN listeners use
VinylProxy on port 8001. Recognition and FFmpeg still use Icecast internally.

## Dynamic users and metadata

Recognition has `DynamicUser=yes`, `RuntimeDirectory=vinylmetadata`, mode 0755 and
`RuntimeDirectoryPreserve=restart`. In the working installation the runtime path is
a symlink into `/run/private/vinylmetadata`. The private parent is inaccessible to
other service users even when the JSON is 0644.

The proxy therefore mounts the **directory** into its own namespace:

```ini
BindReadOnlyPaths=/run/private/vinylmetadata:/run/vinylshared
```

Recognition writes through a temporary file followed by atomic rename; proxy reads
only from `/run/vinylshared/metadata.json`. Mounting a file instead would pin an old
inode across replacements. Do not chmod `/run/private`, grant the proxy write
access, or run either application as root. Confirm this exact mount behavior on the
target systemd version; a root `nsenter` check alone does not prove dynamic-user access.

`Requires=vinylrecognition.service` and `After=` preserve startup ordering. A normal
recognition restart preserves the directory, but an explicit stop may remove it and
stop the proxy. Start/check the proxy after maintenance.

## Audio and ICY

The source opens the ALSA card once. Recognition and each proxy listener connect
to Icecast independently. The proxy requests `Icy-MetaData: 0` upstream to receive
clean MP3. Listeners requesting `Icy-MetaData: 1` receive a metadata block after
every 16384 audio bytes; others receive byte-identical audio with no inserted data.

An ICY block is one length byte followed by UTF-8 text padded to a multiple of 16
bytes, maximum 4080 payload bytes. It includes `StreamTitle` and `StreamUrl`.
Short reads are accumulated to maintain exact offsets. Both title and artwork are
read afresh at each metadata boundary. Embedded controls/quotes and invalid artwork
URLs are rejected/sanitized. Missing, malformed, future-dated or expired JSON falls
back to `Turntable` without artwork.

This is a small trusted-LAN proxy, with a 16-connection ceiling and timeouts. It
is not a public streaming server. No authentication or TLS is implemented.

## Recognition behavior

Below the silence threshold, no Shazam request is made. A recognized artist/title
updates JSON and Icecast metadata. Missing matches expire after 90 seconds by
default; errors back off exponentially to at most 900 seconds. Expired proxy data
falls back independently, including when recognition is hung or offline.

JSON is saved before calling the Icecast metadata endpoint, so an admin update
failure does not block new proxy artwork. Admin errors are retried. Logs report
error types, not exception strings containing credentials or URLs.

ShazamIO 0.9.0 is pinned as a direct dependency. The adapter supports dictionary
responses and typed `track` objects with `subtitle`, `title`, `photo_url`; both
shapes are covered by offline tests. Transitive dependencies are resolved by pip
and recorded per installation; this is not a fully locked reproducible environment.

## Upstream references

- [ShazamIO project and API examples](https://github.com/shazamio/ShazamIO)
- [ShazamIO 0.9.0 release](https://pypi.org/project/shazamio/0.9.0/)
- [FFmpeg Icecast protocol](https://ffmpeg.org/ffmpeg-protocols.html#Icecast)
- [Icecast metadata admin interface](https://icecast.org/docs/icecast-latest/admin_interface/)
- [systemd execution and bind mounts](https://www.freedesktop.org/software/systemd/man/latest/systemd.exec.html)
