# Existing installations and migration

For an existing **managed** VinylPi suite, use the scoped
[upgrade and recovery instructions](upgrade-recovery.md). The procedure below is
for an older/unmanaged installation, not an ordinary web/playback update.

The installer does **not** upgrade the working installation described in the
private rebuild guide. It refuses `/etc/vinylstream.env`, `/opt/vinylrecognition`,
`/opt/vinylproxy`, a legacy `/etc/tmpfiles.d/vinylmetadata.conf`, existing matching
units and managed VinylPi directories. It also
refuses an active package `icecast2.service`. This is intentional protection.

The safest evaluation is a separate microSD card or a separate Pi. Keep the current
installation intact until the new one plays, recognizes and survives a reboot.

If you deliberately migrate the same host:

1. Make a private, encrypted backup of legacy scripts, configs/secrets, unit files,
   mixer state, package versions and MA station settings. Confirm you can restore it.
2. Stop/disable the legacy proxy, recognition and stream services. Preserve their
   unit files and directories outside the installer-owned paths. Do not simply
   delete them to bypass conflict checks.
3. Stop/disable the old Icecast service once no other application depends on it.
   The new installer does not alter the legacy `/etc/icecast2/icecast.xml`.
4. Move backed-up legacy application paths/config/unit files away from the checked
   locations, reload systemd, and run the fresh installer. An inactive vendor Icecast
   unit may remain; do not enable it on the dedicated instance's port.
5. Choose your actual capture device. Do not copy historical card IDs, hostnames,
   addresses, passwords or mixer controls into a generic installation.
6. Validate audio, recognition, read-only sharing, reboot and MA cover rendering.
7. To restore the old installation, uninstall the new services, restore your private
   backup and enable the original units. Keep a record of which Icecast service owns
   the selected port. Never run both on the same port.

The new service name is `vinylpi-icecast`; the three application service names stay
`vinylstream`, `vinylrecognition` and `vinylproxy`. Paths moved to `/opt/vinylpi` and
`/etc/vinylpi`. Runtime metadata paths and the read-only bind mount are preserved.
