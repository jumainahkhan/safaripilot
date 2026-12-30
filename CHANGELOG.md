# Changelog

## Unreleased

- Frames known to answer (their agent said hello) are waited for up to 3 s in outlines and diffs,
  not 0.6 s, so a slow machine doesn't drop them (outlines still return as soon as every frame answers).
- **upload_file(paths, ref)** attaches files from the Mac to a file field without a file picker: the
  bytes go to the page in chunks, become `File` objects, and are put in the input with a
  `DataTransfer` (then `input` and `change` fire). `ref` may be the field, its label, an
  *Upload*/*Attach* button (the hidden input in the same widget is found) or a drop area (gets
  `dragenter`/`dragover`/`drop`). The user is asked in a popup before files leave the Mac, unless
  their folder is in the new `upload_dirs` setting (*Always Allow This Folder* adds it). Hidden paths
  and `~/Library` are refused; 25 MB per call.

After a first real run on Power Automate, where leaving an unsaved flow put up a dialog that blocked
Safari's scripts for every later call:

- **Ask before losing unsaved changes.** `navigate`, `history`, `close_tab` and clicks on links that
  replace the page check first whether the page would ask *Leave this page?* (a synthetic
  `beforeunload`, which can't show a dialog). If it would, they stop and tell Claude to ask the user;
  the new `discard_changes=true` (on navigate, history, close_tab, click, click_at) clears the page's
  handlers and goes.
- **Fail fast while Safari is stuck.** When a page script times out, Safari is marked busy: later
  calls first send a tiny script with a 3 s timeout and, if that doesn't answer either, fail at once
  saying a dialog is probably up and to ask the user. `list_tabs` keeps working. Page scripts time out
  after 15 s instead of 30 s (loading pages still waits as before).
- **Follow the tab Claude works in.** Reading or acting in a tab makes it the visible tab of its
  window, only while Safari is the frontmost app (never activating Safari or raising windows).
  `new_tab` no longer switches tabs when you're in another app. Config: `follow_tab` (default true).
- **The glow and badge stay** on the tab Claude works in while it's active (working, dimmed while
  waiting or paused, off when stopped) instead of fading 6 s after each action, and go away when
  Claude moves to another tab, closes it, or after 2 minutes without a call.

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
