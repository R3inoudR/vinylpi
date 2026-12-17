# Legacy playback fixture

playback-main-7c0a9e3.txt reconstructs a complete freeze-compatible environment
for the two exact roots in main 7c0a9e3: PyChromecast 14.1.1 and SoCo 0.32.5.
The SoCo wheel METADATA lists requests, xmltodict, ifaddr, appdirs and lxml as
unconditional dependencies. Its three removed-only dependencies are pinned here
to appdirs 1.4.4, lxml 5.3.0 (the QA reproducer) and xmltodict 0.14.2. Shared
dependencies use the already reviewed CI versions, not online latest resolution.

This is a reconstructed legacy freeze, not a claim to have read the production
Pi's private installed environment. No Pi access is needed. In all six native
Linux CI profiles the test installs real wheels into a real legacy venv, runs
pip check and compares actual pip freeze with this entire fixture. It reproduces
the old uninstall/check failure, restores SoCo, then tests both updater scripts,
byte-for-byte retention and rollback. Service/account/AirPlay-helper operations
are stubbed and filesystem paths redirected; this is not live systemd acceptance.
