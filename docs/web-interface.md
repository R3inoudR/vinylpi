# Web interface

The dashboard in `web/app` uses real playback metadata, artwork, signal activity
and service states.

## Access and installation

The interface deliberately has no accounts or login. Devices that can reach the
web port can view logs, change configuration and use restart/reboot/shutdown
controls. Deploy on a trusted LAN or use an SSH tunnel. The native web server supports independent HTTP and HTTPS listeners.
A local reverse proxy can add HTTPS; see [Behind a reverse proxy](#behind-a-reverse-proxy).
Do not expose the interface to the internet.

Fresh installation runs `install-web.sh` after the audio setup. To add the web
interface to an existing managed installation, run `sudo bash install-web.sh`
from the extracted repository. Fresh installations default to HTTP on port 8080, with HTTPS disabled; no username/password is asked. Existing installations keep their listener configuration.
Existing web configuration is retained. A private backup is saved under
`/var/backups`. The add-on installer restarts recognition and the stream proxy
once to load the current activity gate; capture keeps running.

## Navigation and appearance

One Menu button provides playback details, Listening view and System.
System has a Back to now playing button.
The logo returns to Now playing. Listening view shows artwork and song details,
hides the Menu button and fades its exit control when idle. Escape exits it.

System combines service status, stream/recognition configuration and appearance.
Deep Groove is the default theme for a browser without a saved preference. System
also offers Auto (follows OS light/dark changes), Paper Sleeve and After Hours.
Theme choice and display preferences are stored only in that browser.

Configure opens without login. Clicking the backdrop or Cancel closes it without applying edits. Sample rate, mono/stereo/Auto, MP3 bitrate,
recognition interval, stream/internal/web ports, MP3 filename and advertised
origin are validated on the device. Auto probes capture combinations when
applied, preferring stereo at 44.1 kHz. Capture may pause during that probe; the
saved mixer profile is retained. The stream URL uses the current page hostname/IP
unless an advertised origin is configured. That origin does not configure DNS,
TLS or a reverse proxy.

Technical details contains transport diagnostics and raw metadata. Log and system
controls remain at the bottom of System, outside that disclosure. Logs show up to
300 entries with adjacent service and severity checkbox filters, wrapping, plain
text and filtered download. Source credentials are redacted by the local broker.
Clear logs below the viewer requires confirmation. It rotates and vacuums only
the VinylPi journal namespace; older entries in the shared OS journal are hidden
using a cutoff marker rather than deleting OS logs. New messages continue appearing.

Configuration has expandable Logs and Network settings sections. Log retention is
an integer number of days (default 30; 0 disables the age limit). Storage limit is
in bytes (default 0: no custom size cap; 65536 = 64 KiB). System journal disk
safeguards still apply. Limits affect the VinylPi namespace only; active journal
files mean a size cap is not an exact physical ceiling. Normal listener disconnects
are Debug messages, suppressed at the normal Info logging level.
Restart/reboot/shutdown have confirmation dialogs. Shutdown requires manually
powering the device back on.

## HTTP, HTTPS and certificates

Under Configuration → Network settings, HTTP and HTTPS have independent enable
switches and ports. Both can run at once. At least one must remain enabled:
the last active switch is protected in the UI, and the device also rejects a
request that disables both. Ports must be distinct and between 1024 and 65535.
Fresh setup uses HTTP only, on 8080 by default. HTTPS is disabled until enabled explicitly; its default port is 8443. Old configurations without the
new fields retain their existing HTTP listener until explicitly changed.

Enabling HTTPS reveals its hostname and certificate fields directly below it.
The optional HTTPS hostname is a DNS name or IP address, without scheme, port or
path. It controls the web address and its allowed Host header. It must resolve to
the device on the client network and match a Subject Alternative Name in the
certificate. VinylPi does not create DNS records. An IP address works only when
the certificate includes that IP as an IP SAN. DNS certificates require the DNS
name in the URL. DNS wildcards match one label only.

## Behind a reverse proxy

VinylPi rejects requests whose Host header is not the device's own address and
web port (HTTP 421). This protects against DNS rebinding. To publish the web
interface through a reverse proxy such as Nginx Proxy Manager, enter its public
name under Configuration → Network settings → **Reverse proxy hostname**, for
example `vinylpi.example.net`. VinylPi then also accepts that name on the default
ports (no port, 80 or 443), and accepts `https://` and `http://` origins for it.
HTTPS on the device can stay disabled: the proxy terminates TLS and forwards to
the HTTP port. Do not enable the proxy's "spoof Host header" option.

The proxy hostname does not change the audio stream. With the automatic stream
address, players still get `http://<name>:<stream port>`. Behind a proxy, set the
audio stream base URL explicitly, for example to `https://vinylpi.example.net`,
and forward `/<mp3 filename>` to the stream port with response buffering off.
Change web ports and listeners from the device address, not through the proxy.

Setup creates a self-signed device certificate with the detected hostname and
local IP addresses. It is not automatically trusted by browsers. Download the public certificate through `/api/certificate` to inspect/trust it on your own devices, or upload
a certificate issued by your own/public CA. If an address changes, the old
certificate may no longer cover it. Automatic issuance, renewal and DNS
configuration are not provided.

To replace the certificate, choose both a PEM certificate chain (leaf first,
followed by intermediates) and an unencrypted matching PEM private key. Each file
is limited to 64 KiB. The pair, validity dates and configured HTTPS hostname SAN
are validated before installation. Leaving both files empty keeps the installed
pair. Use an already trusted HTTPS connection or an SSH tunnel when transferring
a private key; ordinary HTTP does not encrypt the upload.

The private key is stored mode 0600 under the root-only /etc/vinylpi directory.
The unprivileged web process receives private copies through systemd
LoadCredential. Private transaction backups retain previous keys for recovery;
protect those backups as carefully as the active key. Keys are never returned
by the web API, written to public settings, or included in distribution ZIPs.
The public certificate can be downloaded through `/api/certificate`; the configuration dialog shows a compact Installed badge instead of download/help text. TLS 1.2 or newer is required.

The audio stream base URL is a different setting: it overrides the shared audio
link, such as http://vinylpi.example.net:8001, to which /vinyl.mp3 is appended.
The web hostname may use the same DNS name, with a separate HTTPS port. Web HTTPS
does not encrypt the MP3/ICY endpoint or expose internal Icecast.

## Connection safeguard

Listener/certificate changes restart only the web service. If the connection that
started the change remains enabled at the same address, the browser stays there.
The device checks all enabled listeners, the instance identity and service
recovery before keeping the change automatically. There is no fullscreen
confirmation for an unaffected HTTP connection when only HTTPS is changed.

If that browser's address changes, a private backup and 60-second watchdog protect
the transition. The originating browser moves to the new scheme, hostname and
port, and confirms there. Other browsers are not redirected or shown a confirmation
they cannot use. A one-use token in the URL fragment transfers transaction ownership
when a DNS change requires a new browser cookie; it is bound to the intended new
endpoint and removed from the address bar after use. The old endpoint cannot keep
the change. Without confirmation, the entire pending change, including certificate
material, is restored even if the browser closes. A broker restart or reboot also
restores an unconfirmed change before normal service startup.

A self-signed/untrusted or mismatching certificate may cause a browser interstitial.
If the new address cannot be opened and confirmed in time, reconnect to the previous
address after rollback. Browser trust and DNS setup on your own network are yours
to arrange.

## Implementation boundaries

The network-facing process runs as unprivileged `vinylpi-web`. A root broker
listens only on a restricted Unix socket, checks the peer UID and accepts validated
settings and a fixed service/action list. No arbitrary shell command endpoint is
exposed. Strict Host/Origin checks and per-browser CSRF tokens protect mutations
from requests issued by unrelated websites. The anonymous browser cookie also
identifies the owner of a pending port transaction and survives web restarts; it
is not user authentication. These checks do not restrict other LAN visitors.

Playback activity is measured independently of song matches, with DC removal,
a quiet-input threshold and heuristics for stationary broadband noise/mains hum.
Idle input shows Nothing playing and clears artwork/live indication. Recognition
uses the same gate to skip provider calls and clear stale metadata. Quiet passages
and different soundcards still require listening tests.

The dashboard uses locally bundled Lucide SVGs, sourced from official
`lucide-static` 0.468.0 under the included ISC license. No CDN JavaScript is loaded.

## Log filter design

Filtering follows the persistent-label/selection-count multi-select pattern, with
individual checkboxes and separate Select all/Clear actions; no ambiguous mixed
All checkbox is shown. Reference: [Carbon dropdown guidelines](https://www.carbondesignsystem.com/building-blocks/core/components/dropdown/guidelines).
TLS implementation reference: [Python SSLContext](https://docs.python.org/3/library/ssl.html#ssl.SSLContext).


## Power recovery

After reboot, or after manually turning the device on following shutdown, an open
power status page reconnects automatically when it detects a new boot. While the
device is offline or still on its previous boot, the power message remains visible.
The audio player may need playback selected again after a full system reboot.
