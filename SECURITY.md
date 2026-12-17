# Security and privacy

VinylPi is intended for a trusted home LAN. Icecast binds to `127.0.0.1` only;
its source/admin port is not exposed to the LAN. VinylProxy serves live audio
without listener authentication or TLS. Firewall access to intended consumers;
do not forward the proxy port from the internet. The proxy limits concurrent requests
and sets timeouts but is not designed as a public service.

The installer creates a unique source secret and separate relay/admin secrets.
Generated configuration is root-readable only. The proxy receives no credentials.
The stream/recognition services receive the source secret via systemd; Icecast gets
its XML via `LoadCredential`. All daemons use separate dynamic users.

**FFmpeg still receives the source password in its output URL.** It can be visible
to privileged users and possibly other local users through process inspection or
logs. Keep it unique to this local source. File permissions do not eliminate this
limitation. Never reuse a personal password. Redact process lists, service status
and raw FFmpeg journals before sharing.

Recognition uses ShazamIO, an unofficial third-party client. Audio is sampled and
processed into recognition requests/fingerprints for an external service. Internet
access is required and the service may change, rate-limit or fail. Disable
recognition if this is unacceptable; the original Icecast audio still works. The
proxy depends on the recognition runtime directory, so direct Icecast diagnostics
when disabling recognition require local access or an SSH tunnel. Temporary WAV samples are under the
service's private temporary directory and are removed on normal exit/restart.
Track metadata is volatile under `/run`, may be visible to local/LAN users, and is
not a listening-history database. Artwork URLs are passed through to clients.

Do not commit `/etc/vinylpi`, legacy `.env` files, generated Icecast XML, recordings,
host inventories, private domains or raw logs. Back up secrets encrypted outside
the repository. Uninstall retains config by default; `--purge-config` explicitly
removes saved secrets. OS packages and Icecast logs remain for manual review.

For a security report, use a private GitHub security advisory on the repository if
enabled. If no private reporting channel exists, do not post exploit details or
secrets in a public issue; request a private channel from the maintainer first.

## Native web HTTPS

The web interface supports independent HTTP and HTTPS listeners; fresh setup uses
HTTP only. TLS protects transport and does not add login or limit LAN management.
Unencrypted HTTP remains optional. The anonymous browser cookie supports cross-port
and cross-protocol transactions and intentionally remains shared with HTTP when
used; it is not authentication. Origin/Host/CSRF checks still apply on each listener.
Certificate keys and private recovery backups stay root-private. The unprivileged
web account receives TLS material through systemd credentials. Uploaded private
keys must be sent over trusted HTTPS or an SSH tunnel. See [certificate setup and
connection recovery](docs/web-interface.md).
