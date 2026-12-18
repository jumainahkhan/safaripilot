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
- **Scroll containers** (overflow `auto`/`scroll` with more content than fits) are listed as
  `scrollable "name" [rN]`, with their content below, so `scroll(ref)` can aim at them.
- **Native input goes to the right window.** `click_at(native=true)`, `press_key(native=true / text)`
  and `paste` show the tab, raise its window above Safari's others and activate Safari first.
- **doctor** reports Screen Recording and Accessibility, naming the app macOS asks about.
- Fixed: `type_at` on a link to a site that isn't allowed followed it; it now refuses before clicking.
- Fixed: the Screen Recording warning on screenshots never showed (the macOS check wasn't bound in JXA).
- Fixed: simulated `press_key` went to the iframe or shadow host instead of the focused field inside.
- Fixed: `run_js(frame=…)` saw the top page's `location`, `self` and globals; it now runs in the frame
  (where a frame forbids `eval`, `window`, `document`, `self`, `globalThis` and `location` still are the
  frame's).
- Fixed: every `read_page` and `find` waited for other sites' frames that never answer. Such a frame is
  now asked once, then again after the page changes or 30 seconds.
