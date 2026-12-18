safaripilot: an MCP server that drives the user's real Safari via JXA (`osascript -l JavaScript`).

- `src/safaripilot/page.js` runs inside pages (sent whole on every call); `safari.py` is the osascript bridge;
  `server.py` the MCP tools; `safety.py` config/allowlist/popups/audit; `cli.py` the command line;
  `native.py` real mouse/keys/clipboard and which app needs which macOS permission (tests fake it: `FakeNative`).
- Outlines list overlay layers first. Other sites' frames are reached through a postMessage relay in page.js
  (refs `f2:r14`; `server.relay`); Safari itself never answers it, the harness can (`frame_js` op).
- Tests: `uv run pytest` (end-to-end tests use the WKWebView harness in tests/harness, never real Safari).
  `scripts/live-test.sh` drives real Safari in one new localhost tab; ask the user before running it.
- Never flip the user's Safari settings or grant sites on their behalf.
