# VinylPi visual identity and interface concept

**Analog soul. Digital reach.** A record and a waveform connect the analog source
to digital listening. Use the same mark, palette and typography in the repository
and future local Pi web interface.

## Reusable assets

| Asset | Use |
| --- | --- |
| [logo.svg](../assets/logo.svg) | Existing dark README/project banner; preserved unchanged |
| [logo-light.svg](../assets/logo-light.svg) | Light project banner |
| [wordmark-dark.svg](../assets/wordmark-dark.svg) | Transparent horizontal logo for dark backgrounds |
| [wordmark-light.svg](../assets/wordmark-light.svg) | Transparent horizontal logo for light backgrounds |
| [brand-mark.svg](../assets/brand-mark.svg) | Transparent record/waveform mark; app icon and favicon source |
| [brand-tokens.css](../assets/brand-tokens.css) | Shared light/dark interface colors and font families |

The original record geometry and waveform are reused throughout. Dark-background
logos use cream lettering and mint accents. Light-background logos use deep teal
lettering and a darker green accent for legibility. The mint record label stays
consistent in both. Allow clear space around the mark; do not distort or recolor
individual pieces. SVG text uses Arial/Helvetica fallbacks, so exact glyphs may
vary slightly by host. No external fonts or image dependencies are required.

## Palette and typography

Core dark teal: `#10252b`; vinyl black: `#071217`; mint: `#a8e88f`;
warm cream: `#f6f0d7`; pale background: `#f7f8f3`; light-mode accent: `#286443`.
Use the paired tokens instead of placing mint text on a light background.
Arial/Helvetica for controls, branding and metadata; Georgia for the current
track headline; monospace for full log output. Artwork itself retains its colors
when the interface theme changes.

## Interface behavior

The live dashboard in `web/app` implements this design; see [web interface](web-interface.md).

- **Auto / Deep Groove / Paper Sleeve / After Hours:** Auto follows device appearance
  and reacts to changes. Deep Groove, the default brand palette, is listed second
  and uses deep green/teal. Paper Sleeve uses warm pale surfaces; After Hours uses
  neutral near-black surfaces. Auto chooses Paper Sleeve for a light device
  preference and Deep Groove for a dark preference.
  Manual choices override automatic detection. Remember the choice per browser.
  The corner theme icon opens the menu below it; it uses a consistent high-contrast
  control style in every palette.
- **Now playing first:** cover, title, artist and available album metadata are the
  main content: large centered artwork with track information underneath. Do not
  invent album/year values when recognition does not supply them.
- **Details:** information around the core artwork/title is shown by default and
  can be hidden. Display settings are independent of the audio services.
- **Display only:** show artwork and track information without navigation, service
  details or logging. Provide a small corner exit icon and support Escape; entering this
  mode must not pause capture or recognition.
  Display-only controls fade after inactivity and reappear on mouse, touch or
  keyboard/remote input. The full-window export scales cover and typography using
  available width and height. Closing details reallocates space too. The two view
  controls are grouped in a View options menu beside appearance controls, keeping
  view preferences out of the music content. Redundant introductory captions are omitted.
  The optional recognition/audio information includes a green live indicator;
  technical metadata is left to logs. The original logo and lower-left slogan
  remain distinct; service health is aligned to the lower right.
- **System controls:** Status includes Restart services, Reboot system and Shutdown
  system, each with a confirmation dialog describing the interruption. A warning or
  failed service exposes a Restart service button for that service.
  A restart shows Restarting until completion, with duplicate actions disabled.
  Reboot shows Rebooting; shutdown shows Shutting down and then Offline.
- **Logs:** full chronological lines with timestamps, level and service; no shortened
  friendly summary substituted for the original output. A service selector narrows
  the displayed lines. Wrap toggles line wrapping; disabling it allows horizontal
  scrolling. Plain disables syntax highlighting while preserving the text.
  Download exports the selected log lines as UTF-8 text, independent of wrapping
  and highlighting. The concept uses synthetic logs and downloads example text.
  Access logs from the Status action row; the top navigation contains Now playing
  and Status. Keep the centered Status-page width and cap the responsive log height.
  Omit captions that repeat the Wrap/Plain controls or state that lines are untruncated.

When implementing actual service logs, use a restricted read-only backend and
redact secrets before display/export: FFmpeg may log its source URL/password.
No web control needs root access or arbitrary shell/journal commands. This is an
implementation requirement for the future backend, not a feature already tested.

All included brand assets use the repository's MIT license.
