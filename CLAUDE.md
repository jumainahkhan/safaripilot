safaripilot: an MCP server that drives the user's real Safari via JXA (`osascript -l JavaScript`).

- `src/safaripilot/page.js` runs inside pages (sent whole on every call); `safari.py` is the osascript bridge;
  `server.py` the MCP tools; `safety.py` config/allowlist/popups/audit; `cli.py` the command line;
  `native.py` real mouse/keys/clipboard and which app needs which macOS permission (tests fake it: `FakeNative`).
- Outlines list overlay layers first. Other sites' frames are reached through a postMessage relay in page.js
  (refs `f2:r14`; `server.relay`); Safari itself never answers it, the harness can (`frame_js` op).
  Frames that stay silent are remembered in `Session.silent`; an agent's `hello` marks a frame live again.
- Before unloading a page (navigate, history, close_tab, links) `server._leave` runs page.js `would_warn`;
  `discard_changes=true` runs `discard`. A tab-command timeout sets `Safari.busy` (raises `SafariBusy`,
  deliberately not a `SafariError`); then a ping gates every tab command. `_claim` follows the tab
  (`follow` JXA, only if Safari is frontmost) and moves the glow (`S.glow_tab`, page.js `unbadge`).
  The harness has `frontmost`, `hang` and `log` for testing these.
- `upload_file` sends files base64 in `upload_chunk` calls (argv is ~1 MB), then page.js `upload` sets
  `input.files` from a DataTransfer or drops on the element. `ask_upload` / `upload_dirs` gate it.
- Native input calls `Safari.front` first (the harness records it in `FakeNative.calls`). Screenshot tests
  fake `screencapture` as a window image (`window_capture` in test_actions_extra.py) and check crops by colour.
- Tests: `uv run pytest` (end-to-end tests use the WKWebView harness in tests/harness, never real Safari).
  `scripts/live-test.sh` drives real Safari in one new localhost tab; ask the user before running it.
- Never flip the user's Safari settings or grant sites on their behalf.
