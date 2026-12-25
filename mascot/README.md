# Onibi spirit cat mascot

A wholly new stylized vector drawing inspired by the supplied picture of a round calico spirit cat. No game images, textures, fonts or sound are bundled, and the original flame charm is unique to this design.

## HTML overlay (no WebGL, no network)

Load `mascot.html` in a transparent WebView2 or equivalent view. The document has a fully transparent background, an accessible SVG title and description, scales to its container, and needs no install or runtime packages.

- `window.OnibiMascot.setState('idle')` (gentle breathing, periodic blink, tail sway).
- `window.OnibiMascot.setState('thinking')` (tilt, upward eyes, raised paw, floating thought bubbles).
- `window.OnibiMascot.setState('happy', 1400)` (happy expression, bounces, waving paw, sparkles, returns to idle after 1.4 seconds).
- `window.OnibiMascot.setState('alert', 1500)` (alert expression, ear twitch and small exclamation mark).

Invalid states are ignored. A state change cancels prior timers. Respect system reduced-motion preference. Initial state can optionally be set by URL, e.g. `mascot.html?state=thinking`.

## Native overlay (no browser)

Generated `sprites/manifest.json` describes four 32-bit RGBA sprite sheets rendered directly from the same vector (360 × 310 px per frame; eight frames per row; 100 ms per frame). Use zero-based frame number n and crop x=(n % columns)*width, y=(n // columns)*height. Draw the crop with normal alpha compositing. Animate at the manifest interval; honor frame count, not entire padded rows. Transition on advice events by resetting frame n=0 for the selected state; idle repeats until next state. For reduced motion, display frame 0 only.

`render_sprites.cjs` generates these sheets from `mascot.html` using Node + sharp (build-time only). The PNG outputs are not checked into Git; they are generated artifacts. Keep the SVG source as the art source of truth. No GPU is necessary to play pre-rendered PNGs.

The four `preview-*.png` files show actual rendered frames for visual review. They need not be shipped.

## Validation

- State controller executed under the Node VM with actual embedded JS: state transitions, invalid state rejection, timer reset/cancellation/cap, initial query selection, no network assets.
- SVG parses, all referenced IDs exist; static art visually inspected.
- Four sprite sheets rendered and opened: 48 idle + 24 thinking + 12 happy + 12 alert RGBA frames. Transparency and animation-frame difference tests pass.
- Browser tests included as `test_mascot.py` (run `python -m playwright install chromium` then `python test_mascot.py` locally). Cloud Chromium wrapper was present but binary absent; actual animation in browser and live Windows transparent overlay not yet verified.
