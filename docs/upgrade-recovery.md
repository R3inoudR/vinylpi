# Upgrade and recovery

Use files from one exact commit of this repository. Do not mix files from old
staging directories, run downloaded shell text through a pipe, or run the fresh
installer over an existing installation.

## Before changing an existing managed installation

Record the installed revision and archive checksum, OS/architecture and configured
ports/device. Save a private full recovery backup outside `/opt/vinylpi` and
`/etc/vinylpi`. Include these when present:

- `/opt/vinylpi` including both Python runtimes and AirPlay helper/notices.
- `/etc/vinylpi` including environment/XML, mixer profile, web config and TLS files.
- `/var/lib/vinylpi-web` (pairings) and `/var/lib/vinylpi-control` (management state).
- The seven VinylPi unit files, the web unit's drop-ins and the owned
  `/etc/systemd/journald@vinylpi.conf.d/20-vinylpi.conf` policy link.
- Relevant journal evidence and the existing package/mixer baseline when needed.

Keep the backup root-only or encrypted. Check archive readability and a checksum;
confirm that it contains the saved configuration, state and units before proceeding.
Do not share it in GitHub. The backup paths printed by individual updaters can be
partial backups; they are not substitutes for this full recovery copy.

Stop VinylPi receiver playback before a web update: restarting the web sender ends
AirPlay output. The selected receiver's source may remain active or need manual
selection afterward depending on the protocol; closing a browser alone is not Stop.

## Choose the appropriate path

| Situation | Reviewed entry point | Expected effect |
| --- | --- | --- |
| Fresh host / deliberately purged app | `bash install.sh --check`, then `sudo bash install.sh` | Full audio suite, web interface and playback dependencies; no receiver auto-start |
| Existing managed suite: current web/shared-code update | `sudo bash install-web.sh` | Web/control/clock update; recognition and proxy restart once; capture/Icecast are intended to keep their PIDs |
| Existing managed web suite: device-playback update | `sudo bash install-playback.sh` | Playback runtime/assets and capture-unit definition update; web restarts and clock is enabled; running audio is not restarted; confirm `PLAYBACK` |
| Disable direct device playback | `sudo bash install-playback.sh --disable` | Web restarts and clock is disabled; MP3 stream continues |
| Older unmanaged/legacy installation | [migration](migration.md) | Separate backup and deliberate migration; never bypass conflict checks by deleting unknown files |

These are scoped entry points, not a promise of arbitrary version-to-version
upgrades. If core dependencies, service layout or required migration steps change,
follow that release's explicit migration instructions or use a separate clean OS
image. `install-web.sh` does not recreate the core audio Python environment.
The playback updater also copies `cast_native.py`, which older installations lack.

The playback updater adds clock ordering through its managed drop-in and keeps the
base web unit unchanged. It also replaces the capture-unit definition: the running
capture process is not restarted, but updated start/credential behavior takes effect
on the next capture start or reboot. Reboot once after running the
updater; compare capture/Icecast PIDs before that planned reboot.

After updating, verify seven services, configuration, stream audio and the chosen
player, then recognition/idle behavior and UI. A process being Active alone does
not establish acoustic quality or complete recovery.

## If an update or install fails

Stop and preserve the installer output/result plus private backup. Do not repeatedly
run a partially completed installer or discard configuration to silence a failure.
Consult [installation recovery](installation.md#if-installation-stops).

For a full restore, use the backup from the exact installation being restored:

1. Review which steps completed and identify only the managed VinylPi services/paths.
2. Stop those services; do not stop unrelated Icecast, network or smart-home services.
3. Remove the failed managed installation through its reviewed uninstaller where
   possible, retaining a separate copy of both old and failed configuration.
4. Restore the matching application, private config/state, unit files and owned
   drop-ins/policy from the private backup, preserving ownership and permissions.
5. Run `sudo systemctl daemon-reload`, then enable/start only the seven restored
   VinylPi units. Verify ports, mixer, stream and recognition; reconnect receivers
   explicitly. Never start a second capture/Icecast instance on the same device/port.

No automatic destructive full-suite rollback is claimed. The web listener's
60-second transaction rollback restores its own saved settings/certificate change;
it is not an application-package rollback mechanism.

## Playback runtime migration

Both web/playback updaters build a **new** playback environment under
`/opt/vinylpi/.playback-runtimes/runtime-*`. They never run pip against the live
`playback-venv`. Installations from before the Sonos removal keep their SoCo,
appdirs, lxml and xmltodict packages in the old environment; they are not copied
to the new one and are not uninstalled. Do not add these obsolete packages to the current constraints.

Before stopping services, the candidate must pass constrained binary-wheel
installation, pip check, the installed-version check and a PyChromecast import
and interpreter-prefix check. A preparation error removes only its own staging
directory and leaves the installed runtime, code, units and running services
unchanged. An empty runtime-storage directory/private backup may remain.

After verification, the updater stops web before switching. An existing real
`playback-venv` directory is retained at a unique `previous-*` path in the same
runtime storage. Existing managed runtime links retain their original targets.
The stable `playback-venv` path becomes a symlink to the new versioned runtime.
The new environment is **never renamed**, so pip/console-script absolute paths
remain valid. Foreign or broken runtime links are rejected. A first migration
from a real directory involves two renames while web is stopped; subsequent
link replacements are atomic. This is not a crash/power-loss transaction.

The private updater backup contains `playback-runtime.json`, recording the old
runtime and candidate. Both remain on disk after success. Normal error exits,
SIGINT and SIGTERM after activation attempt to restore the previous runtime
reference; they do not automatically restore every changed application file or
restart services. SIGKILL/power loss cannot run the recovery handler. Stop on any
failure, keep the output and backup, and inspect service state before restarting.

### Service state and full recovery after an activation failure

Runtime recovery is not full application rollback. If the failure occurs after
the stop step and before a successful service start, `install-playback.sh` leaves
`vinylpi-web.service` stopped. At that stage `install-web.sh` also leaves the
previously installed control and clock services stopped. The recovery handler
does not restart them. A failure later, after enable/start/restart was attempted,
can instead leave services active or failed; do not assume that every failed
update leaves every service stopped. The final service operation in
`install-web.sh` restarts `vinylrecognition.service` and `vinylproxy.service`;
a failure there can also leave either of those services stopped or failed.

After a late failure, web can still be running from the new runtime while the
recovery handler has already pointed `playback-venv` back to the old one. A web
restart would then load the newly copied application code with the old runtime.
Stop and inspect this state rather than treating a responding page or a restored
symlink as proof of full recovery.

New application code, frontend assets, helper files and unit definitions already
copied by the update remain on disk even when the previous runtime is restored.
Do not simply restart this mixture. Full rollback is an explicit manual recovery
from the verified private full backup: stop the affected web/control/clock
services, restore their matching application files, runtime, configuration, units
and drop-ins, reload systemd, then start and verify the restored version. Include
recognition/proxy in that recovery review if their final restart was attempted;
inspect their actual state and recover matching files before restarting them. Preserve
the failed-update evidence first. The updater's partial backup alone is not a
guarantee that every changed file can be restored. Running capture/Icecast must
not be restarted merely to recover a web/playback update.

To restore a successful update, first stop web/control/clock and restore their
matching code, assets, units and configuration from the private full backup.
From the same reviewed source tree, run
`sudo python3 scripts/playback_runtime.py rollback /opt/vinylpi <private-updater-backup>`
to restore the old runtime path, then reload/restart the appropriate matching
services and verify them. The helper refuses to overwrite a runtime changed by
a later update; do not bypass that guard. A previously retained directory is
renamed back to `playback-venv`, restoring its original absolute script paths.
For a power-loss interruption between renames, review the recovery record and
restore its retained directory manually with web stopped. Never delete either
runtime until the update works and the full backup has been checked. Retention costs
additional disk space per update; disk/download/verification failures during
preparation leave the working environment intact.

### Retention and manual cleanup of old playback runtimes

There is no automatic runtime cleanup. Each update can leave another complete
environment under `.playback-runtimes`, including a candidate left after runtime
rollback. Account for this disk usage before another update; inspect the actual
size rather than assuming a fixed amount per environment.

Keep the current runtime and a complete previous known-good recovery set until
the update has run without problems for a while. As a maintenance
policy, keep that previous recovery set for at least seven days after those
checks pass; keep it longer while an incident or rollback decision is open. This
is an operator policy, not an installer timer.

Perform cleanup only in an agreed maintenance window:

1. Finish any update/rollback, stop receiver playback and `vinylpi-web.service`,
   and verify that no process still uses a runtime proposed for removal. Only web
   uses the playback-runtime: control uses system Python and clock uses the
   AirPlay helper. Control/clock do not need to be stopped for runtime-only
   cleanup. Do not stop capture/Icecast for this maintenance.
2. Verify a private full backup outside `/opt/vinylpi`, including the contents of
   retained environments, their symlink targets and matching application/state
   files. A backup containing only the `playback-venv` symlink is insufficient.
   Restore a versioned runtime to its exact original `runtime-*` path, never a
   different directory: its console scripts contain absolute paths. Restore a
   retained legacy directory through the recovery procedure above to its original
   `playback-venv` path before using its console scripts.
3. Inventory the resolved current `playback-venv` target and every
   `playback-runtime.json` recovery record whose rollback must remain available.
   The updater records are under `/var/backups/vinylpi-playback.*/` and
   `/var/backups/vinylpi-web.*/`; also review any privately relocated records.
   Protect both `candidate` and `previous` paths in those records, plus the
   previous known-good recovery set and any runtime still used by a process.
   Keep a candidate while that record's rollback still needs to be performed:
   the helper checks the candidate before restoring the previous environment.
   After that rollback has completed, the candidate need not remain solely for
   that completed step; still protect it if it is active, used by a process or
   required by another retained record/recovery set. Keep all intermediate
   records/runtimes needed for a planned step-by-step rollback chain.
4. Only retire environments belonging exclusively to closed, superseded update
   records outside the recovery window. Confirm each exact resolved directory is
   a real direct child of `/opt/vinylpi/.playback-runtimes`, not a symlink, mount
   point, current target or protected recovery path. Remove only those explicitly
   reviewed directories individually. Never delete by `runtime-*`, `previous-*`,
   age alone or a recursive command against the runtime-storage root. If ownership
   or references are unclear, leave the environment in place.
5. Mark the associated retired recovery records as archival evidence, not usable
   rollback points. Keep them private and outside the app; do not leave a runbook
   claiming that a removed environment remains recoverable through the helper.
   Restart web with the matching current files and verify web, stream and
   recognition; resume receiver playback explicitly when desired.

Deleting a retained runtime deliberately removes that on-disk recovery option.
If disk space is already too low to stage another update, stop and arrange this
reviewed maintenance first; never delete the active or sole recovery environment
to force the updater to proceed.

The isolated regression installs the reconstructed
[legacy freeze](../tests/fixtures/README.md), verifies real pip freeze/pip check,
reproduces the old SoCo-uninstall failure, then exercises both updater scripts,
retention and rollback on all six CI profiles. Service/account/helper operations
are recorded/stubbed. This does not replace the privileged upgrade/reboot test
or justify changing a Pi during an uninterrupted duration measurement.

`sudo bash uninstall.sh` retains configuration by default; `--purge-config` also
removes saved app state/configuration, including pairings and certificates.
OS packages, mixer settings and previous journal records remain. A truly pristine
installation test uses a fresh OS/SD card. Tests and private archives stay separate
from the installed runtime.

## Reviewed dependency constraints

All three installers select the packaged Python 3.11, 3.12 or 3.13 constraint set
before installing dependencies. Every listed runtime dependency has an exact
version. Binary wheels are required to avoid an unbounded source-build toolchain;
missing wheels or constraint files stop installation. Other Python versions are
rejected until a reviewed set and validation are added. See
[constraint maintenance](../constraints/README.md).

Constraints bound versions, not wheel bytes: this is not pip hash-checking mode or
a fully offline artifact guarantee. OS packages and Python bootstrap tools are not
locked here. The installed environment is checked for unreviewed/mismatched Python
packages; unexpected extras in a newly built candidate stop its activation.
Legacy extras in the retained playback environment do not contaminate that
candidate. Preserve a private backup and review any error rather than deleting
the working environment blindly. The selected constraint file is retained in
/opt/vinylpi/constraints after installation.
