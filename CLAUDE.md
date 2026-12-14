safaripilot: an MCP server that drives the user's real Safari via JXA (`osascript -l JavaScript`).

- `src/safaripilot/page.js` runs inside pages (sent whole on every call); `safari.py` is the osascript bridge;
  `server.py` the MCP tools; `safety.py` config/allowlist/popups/audit; `cli.py` the command line.
- Tests: `uv run pytest` (end-to-end tests use the WKWebView harness in tests/harness, never real Safari).
  `scripts/live-test.sh` drives real Safari in one new localhost tab; ask the user before running it.
- Never flip the user's Safari settings or grant sites on their behalf.
