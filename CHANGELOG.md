# Changelog

## Unreleased

Made for complex web apps (tested against the shapes of Microsoft Power Automate's designer).

- **Outline coverage.** Overlay layers (dialogs, menus, listboxes, popovers, Fluent UI `.ms-Layer` and
  `.fui-Portal` portals) are listed first, under `layers:`. Visible content under `aria-hidden` (what a
  modal hides from screen readers) is listed with refs; open shadow roots, same-origin frames and
  `cursor: pointer` elements (`clickable`) too. Other sites' frames are asked through a postMessage relay
  (refs like `f2:r14`); Safari can't put the script there, so in Safari they're listed as unreadable with
  how to act in them instead.
- **Coordinates.** New `click_at(x, y)` (also `native=true` for the real mouse) and `type_at(x, y, text)`;
  `hover`, `scroll` and `click` take `x`, `y`; `click(text=…)` clicks a control by name. Coordinates are
  CSS pixels of the viewport; screenshots say how their pixels map to them.
- **Wheel scrolling.** `scroll(ref, dy, dx)` sends `wheel` events to the element (canvases pan and zoom),
  with `mode`: `auto` (default: wheel, then the nearest scrollable box if the page ignores it), `wheel`,
  `scrollTop`.
- **run_js(code, tab_id, frame)** evaluates in the page with top-level `await` and returns JSON or the
  thrown error. Gated like other actions (allowlist, read-only mode).
- **paste(text, ref)** pastes through the clipboard and ⌘V, then restores the clipboard (all types).
- **press_key(text=…)** types with real keystrokes.
- **screenshot** names the binary and the app that need Screen Recording, crops refs inside frames, and
  reports viewport size, devicePixelRatio, zoom and image-to-CSS scale.
- **read_page** takes `filter` (`all` / `interactive`), `max_chars` and `include_hidden_layers`.
- `read_page(ref=…)` on a single control now shows it (it showed nothing).
