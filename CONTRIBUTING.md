# Contributing

Reports from other hardware are especially useful. Include your OS/architecture,
Python/systemd versions, interface capture capabilities and what you tested. Do not claim artwork support from JSON alone;
verify actual client rendering. Share sanitized summaries, not raw credentials,
recordings or private host inventories.

Run the offline suite and syntax checks from README before opening a pull request.
Runtime dependency installation/import and Linux unit verification are separate CI
steps. Avoid real provider requests in automated tests. Add meaningful regression
tests when fixing protocol, metadata or recognition behavior.

Keep default hardware detection generic. Do not change mixer controls automatically
without a hardware-specific opt-in design. Installer/uninstaller changes must keep
existing-install protection, interactive review and clear partial-failure behavior.
Use LF line endings for scripts and units.

Keep changes small and explain the trigger, resulting behavior, validation and any
remaining hardware limitations. Contributions are under the repository's MIT license.
