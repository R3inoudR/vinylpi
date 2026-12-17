# Reviewed runtime dependency versions

py311.txt, py312.txt and py313.txt pin the combined runtime dependency closure for
Python 3.11, 3.12 and 3.13. They apply to both application virtual environments;
constraints do not cause unused packages to be installed. The core requirements
remain shazamio 0.9.0; playback remains PyChromecast 14.1.1.

The initial versions come from successful run 46478538460 at base commit 7be474e,
using the corresponding Python jobs. The sets currently agree, but are selected
separately so future Python-specific changes cannot silently affect another set.
CI validates each on native Linux x86_64 and aarch64 runners.

All install entry points use the selected file with pip -c and require binary
wheels. Missing constraints, unsupported Python versions, unavailable wheels or
mismatched/unreviewed installed packages fail explicitly. The helper selection
itself needs only Python's standard library. Selected constraints are retained
under /opt/vinylpi/constraints for provenance.

This is version pinning, not wheel hash verification or an offline wheelhouse.
TLS/index trust and artifact availability remain relevant. OS packages, pip,
setuptools and wheel bootstrap are outside this runtime constraint set. The
AirPlay executable and its notices remain separately version/checksum pinned.

## Updating constraints

1. Use a disposable environment for each supported Python/architecture combination.
2. Resolve both root requirements there; review the complete dependency changes,
   package names, wheel availability and imports. Do not freeze an arbitrary
   working environment containing private indexes, editable projects or extra tools.
3. Update the exact pins deliberately; keep core and playback environments separate.
4. Repeat CI, pip check and installed-version verification, then test fresh install
   and upgrade. Qualify real service/reboot behavior separately from file-copy tests.
5. Note the new set in the changelog and listen to the result on real hardware
   before relying on it.

References: [pip repeatable installs](https://pip.pypa.io/en/stable/topics/repeatable-installs/)
and [constraints files](https://pip.pypa.io/en/stable/user_guide/#constraints-files).
