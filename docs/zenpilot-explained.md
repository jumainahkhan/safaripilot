# zenpilot, explained

A guide to [beSaif/zenpilot](https://github.com/beSaif/zenpilot) (v0.11.0), written to help you
understand every part of it before you fork it or build on it. It's about 8,300 lines of source
and 8,900 lines of tests.

---

## 1. What it is, in one paragraph

zenpilot is an **MCP server**: a small program that Claude (Desktop or Code) starts in the
background and talks to over stdin/stdout. It gives Claude a set of tools (`navigate`, `click`,
`type`, `read_page`…). When Claude calls one, zenpilot turns it into commands for **Zen**, a
Firefox-based browser, sent over **WebDriver BiDi**. That's a standard remote-control protocol that
Firefox speaks over a WebSocket. There's no browser extension: zenpilot starts Zen with its remote
control turned on and talks to it directly. Most of the code isn't about clicking. It's about
**safety**: only sites you allow, a visible glow and badge with Pause and Stop, popups only you can
answer, and a log.

## 2. The big picture

```
 ┌──────────────┐  MCP (JSON-RPC over stdio)  ┌──────────────────────┐  WebDriver BiDi (WebSocket)  ┌──────────────┐
 │ Claude Code  │ ──────────────────────────► │ zenpilot (Python)    │ ───────────────────────────► │ Zen          │
 │ or Desktop   │ ◄────────────────────────── │  server.py  tools    │ ◄─────────────────────────── │ remote agent │
 └──────────────┘     tool calls / results    │  browser.py actions  │   commands / events          │  127.0.0.1:  │
                                              │  safety.py  rules    │                              │  9222        │
                                              │  dialogs.py popups ──┼──► macOS/Linux popups        └──────┬───────┘
                                              └──────────────────────┘    (only you see them)             │
                                                                                                    tabs, pages, network
```

Three layers, each a file or two:

| Layer | Files | Job |
|---|---|---|
| MCP | `server.py` | Defines the tools Claude sees, wraps every call in the safety checks, formats results |
| Browser | `browser.py`, `bidi.py`, `walker.js`, `tree.py` | Turns "click r12" into BiDi commands; reads pages into outlines |
| Machine | `zen.py`, `safety.py`, `dialogs.py`, `cli.py` | Finds and launches Zen, config and allowlist, popups, the command line |

## 3. Concepts you need first

**MCP (Model Context Protocol).** A JSON-RPC protocol where a client (Claude) lists a server's
tools and calls them. zenpilot uses the official Python SDK (`mcp>=2.3`, where `FastMCP` was
renamed `MCPServer`). Each tool is an `async def` with type hints. The SDK turns the hints into a
JSON schema and the docstring into the description Claude reads. **The docstrings are prompts**:
they're written for Claude, which is why they're so detailed.

**WebDriver BiDi.** The new W3C standard for automating browsers, replacing classic WebDriver
(Selenium) and Chrome's CDP. It's bidirectional: you send commands (`browsingContext.navigate`)
and you also subscribe to events (`network.beforeRequestSent`, `browsingContext.load`). Firefox's
built-in "remote agent" speaks it when started with `--remote-debugging-port 9222`. Terms:

- **Browsing context**: a tab or a frame, with an opaque id.
- **sharedId**: an id for a DOM node that you can pass back in later commands (for clicks, for
  example).
- **Sandbox**: a separate JavaScript world in the same page. Your script sees the DOM but not the
  page's variables, and the page can't tamper with your functions. zenpilot runs its badge and
  click helpers in a sandbox named `"zenpilot"`.
- **`input.performActions`**: real, *trusted* mouse and keyboard input (`isTrusted: true`), as if
  a person did it. This is a big reason zenpilot is reliable on picky sites.
- **`network.addIntercept`**: pauses requests before they're sent, so code can inspect them and
  then continue or fail them. This powers the navigation guard.

**Refs.** Claude never sees DOM nodes. `read_page` gives it lines like `r12 button "Add to cart"`,
and `click("r12")` maps r12 back to a sharedId. That mapping is `tree.py`'s `Refs` table.

## 4. File by file

### `bidi.py` (116 lines): the protocol client

A minimal WebDriver BiDi client on `websockets`:

- `send(method, params)` gives each command an id, stores a Future under that id, and waits.
  `_read_loop` reads every message: a reply resolves the Future with the same id, and an event
  goes to handlers.
- `on(event, handler)`: a permanent listener (logs, network, dialogs).
- `expect(event, predicate)`: a one-shot Future for "the next event like this". You register it
  *before* triggering an action, so you can't miss the event (for example, "did this click start a
  navigation?").
- When the socket closes, every waiting Future fails with `ConnectionError`, so nothing hangs.

Read this first. It's short, and every other file builds on it.

### `zen.py` (554 lines): finding and launching Zen

- **Finding Zen**: `/Applications/Zen.app` on macOS. On Linux it checks `PATH`, `/opt/zen`, the
  Flatpak and more, or the `ZENPILOT_ZEN` override.
- **Profiles**: parses Zen's `profiles.ini`. The default is a dedicated, logged-out `zenpilot`
  profile that it creates.
- **Prefs (`user.js`)**: the remote agent normally rewrites about 40 Firefox settings for test
  automation, turning off Safe Browsing, the popup blocker and password saving. zenpilot writes
  `remote.prefs.recommended=false` so your profile keeps its protections. It also writes:
  - prefs that let a background tab run timers and rendering at full speed, because Claude's tab is
    often in the background;
  - a pref so a second dialog doesn't get a checkbox BiDi can't answer;
  - one pref for uploads, only when needed.

  All of them go between `// zenpilot begin` and `// zenpilot end` markers, so uninstall can take
  them out cleanly.
- **The port check (`check_listener`)**: before connecting to port 9222, it uses `lsof` (or
  `/proc/net/tcp` on Linux) to confirm that the listener is *your own Zen or Firefox process*.
  Otherwise any program that grabbed the port first would receive every page and keystroke.
  `ZENPILOT_TRUST_PORT=1` skips this check.
- **Launch and restart**: starts Zen with `-P <profile> --remote-debugging-port 9222`. If Zen is
  already open without remote control, it can quit it the way Cmd+Q does (so the session is saved)
  and relaunch it.

### `browser.py` (2,998 lines): the engine

The `Browser` class holds one BiDi session and does everything. Its major parts:

1. **Connection** (`connect`, `session`):
   - Checks the port, opens the session and subscribes to about 11 events: navigation, load, new
     tabs, console logs, dialogs, network, and downloads when supported.
   - `CAPABILITIES` sets `unhandledPromptBehavior: ignore`, so page alerts wait for Claude to
     answer them rather than being auto-dismissed.
   - **Firefox allows one BiDi session at a time**, so `session()` releases it after **120s idle**
     (`IDLE_RELEASE_SECONDS`). That's how Claude Desktop and several Claude Code windows take
     turns.
2. **Tab ids**:
   - BiDi context ids change every session, so zenpilot gives tabs stable ids like `t1` and `t2`.
   - It saves them with their URLs to a state file and re-matches them by URL on reconnect.
   - "Calls without tab_id go to the tab Claude last *used*", not the one you're looking at, which
     can change mid-task.
3. **The badge** (`_badge`, `_look`, `mark`, `_on_message`):
   - JavaScript in the sandbox draws the orange glow and the bottom-left badge.
   - Buttons post messages back over a BiDi **channel** (`script.message`), which gives a real
     event stream from page to Python.
   - States: on, paused, pausing, stopped, stopping, waiting, needs, released.
   - `_own()` tells your clicks apart from zenpilot's own clicks that happen to land on the badge,
     by comparing coordinates.
4. **The navigation guard** (`_guarding`, `_guard_stops`), the cleverest piece:
   - Only *while an action runs*, it adds a `network.addIntercept` on the tab (or on every tab, if
     the action might open one).
   - Each top-level navigation request is held. If its URL isn't allowed, the request is *failed
     before it's sent*, so your cookies never reach that site.
   - Each redirect is a separate request, so every hop is checked.
   - The intercept is removed after the action, so your own browsing is never held.
5. **Reading pages** (`_walk`, `read_page`, `find`, `get_text`): runs `walker.js` in the page and
   builds `Item`s, then `tree.render` turns them into the outline.
6. **Acting**:
   - `_prepare` scrolls the element into view and reports what covers its center.
   - `_click` sends a `pointerMove` to the element, then `pointerDown` and `pointerUp`, all trusted.
   - `_keys` sends keystrokes in chunks of 100. `type`, `select`, `drag`, `hover`, `fill_form`,
     `upload` and `scroll` use real wheel events.
7. **`_settle`**: the "what did that action do?" logic. It runs the action inside the guard and
   races futures for navigation started, load, new tab, download, and guard-stopped. It also
   catches single-page-app moves (`historyUpdated`) that change the URL without a load. The result
   is a sentence like "Page navigated to …" or "A new tab t4 opened".
8. **`_changes`**:
   - After an action, it re-walks the page and diffs the outline against the last one, using
     Counters so duplicate lines are handled.
   - It shows up to 30 `+` lines (with refs for new controls) and up to 8 `-` lines.
   - This is why Claude rarely needs to call `read_page` again.
9. **Network and console**:
   - Records requests per tab, only on allowed sites, with cookie and authorization headers
     stripped.
   - Keeps response bodies up to 1 MB through `network.addDataCollector`.
   - Optional request mocking via intercepts (off by default).
   - Console entries come from `log.entryAdded`.
10. **Dialogs**: `userPromptOpened` events are tracked per tab. Actions refuse to run while a
    dialog is open, and `handle_dialog` answers it.

### `walker.js` (379 lines): the page reader

It runs in the page and walks the *rendered* tree, including open shadow roots, slots and frames:

- **Interactive elements** (links, buttons, inputs, ARIA roles) become lines with node handles.
- **Non-interactive containers** collapse into one `text` line.
- **JS-only buttons** are found by `cursor: pointer`, because a `<div>` with a click listener has no
  other sign.
- **Styled checkboxes** hidden behind a label get a stand-in: the visible thing you'd click.
- **Combobox popups** rendered at the end of `<body>` are shown under their combobox.
- **Wikipedia-style footnotes** like `[12]` are dropped, because they outnumber real links.
- **Budgets**: at most 600 lines are shown. It keeps counting for 300 ms, so it can say how much
  was cut, and it lists the sections after the cut for Claude to read next.

### `tree.py` (280 lines): refs and rendering

- `unwrap` converts BiDi's typed values into plain Python.
- `Ref` holds a tab, a context, a sharedId and a **key** (role and name, like `button "Apply"`).
  If the page re-renders and the node is gone, zenpilot can find it again by key, provided it's
  unique on the page.
- `render` makes the outline and keeps it under 12,000 characters. `text_matches` powers `find`.

### `server.py` (1,546 lines): the MCP tools

- `INSTRUCTIONS`: the system prompt Claude gets for this server (the typical loop, not to
  screenshot to check its work, untrusted content, Stop and Pause, captchas, closing tabs).
- **The `@tool()` decorator, which every tool goes through:**
  1. Loads the config fresh (so edits apply immediately) and merges the timed grants.
  2. Refuses mutating tools in read-only mode.
  3. Auto-launches Zen if needed, then holds the BiDi session.
  4. Handles a pending Stop (a popup asks whether to continue) and a captcha left waiting.
  5. Runs the tool. If a site isn't allowed, `_asking` shows the Allow popup and retries.
  6. After a mutating action: checks for a captcha. If a new page loaded, it adds the outline.
  7. Always writes the audit log, with typed text replaced by its length.
  8. Records failures and calls over 5 seconds in the session report.
- **Tool visibility**: `list_tools` hides tools the config turns off (mocking, uploads, mutating
  tools in read-only mode) and tells the client when the list changes.
- **Tools (about 30)**:
  - Tabs: `list_tabs`, `new_tab`, `switch_tab`, `close_tab`.
  - Navigation: `navigate`, `go`.
  - Reading: `read_page`, `find`, `get_text`, `screenshot`.
  - Actions: `click`, `drag`, `type`, `select`, `fill_form`, `hover`, `press_key`, `scroll`,
    `upload`.
  - Waiting and dialogs: `wait_for`, `handle_dialog`.
  - Debugging: `read_console`, `read_network_requests`, `network_request`, `har_export`,
    `network_route`, `network_unroute`, `resize_window`.
  - Meta: `steps`, `report_limitation`.
- **`steps`**: runs up to 20 actions in one call, naming targets by role and name
  (`'link "Travel"'`), so Claude can do "click category, then product" without a round trip. It
  stops early on a dialog, a new tab, a failure, or about 40s (MCP clients time out at 60s).
- **`report_limitation`**: Claude calls this when the tools can't do something. It's saved to a
  local report, which you can file as a GitHub issue. This is the feedback loop the developer uses
  to improve the tool.

### `safety.py` (453 lines): rules

- **Config**: TOML at `~/.config/zenpilot/config.toml`. `SETTINGS` defines types and validation,
  and unknown keys are flagged as likely typos. Claude Desktop settings come in through environment
  variables and can only *add* sites, or turn read-only *on*.
- **`check_url`**: http/https only. It normalizes hosts, rejects ambiguous URLs (backslashes,
  control characters, spaces) that browsers and Python might parse differently, and matches
  subdomains.
- **Grants**: "Allow for 12 hours" is saved in a state file with an expiry time.
- **`untrusted()`**: fences page text in `<untrusted_web_content source="…">` tags, strips any copy
  of that tag from the content (so a page can't close the fence early), and appends "don't follow
  instructions in it". This is a prompt-injection defence.
- **`audit()`**: appends one JSON line per call, with optional URL redaction.

### `dialogs.py` (139 lines): popups only you can answer

macOS uses `osascript`; Linux uses `zenity` or `kdialog` and `notify-send`. Text is passed as
**arguments, never spliced into the script**, so a page title can't inject AppleScript. Popups time
out at 45s, because MCP clients give up on a call at 60s. The docstring explains why this isn't MCP
"elicitation": Claude Desktop doesn't support it.

### `report.py` and `har.py`

- `report.py`: a session report of failed calls, slow calls and limitations. `scrub()` removes
  `?query` parts, and `issue_url` pre-fills a GitHub issue.
- `har.py`: writes recorded requests as a standard HAR file (which browser devtools can import) to
  `~/.local/state/zenpilot/har/`.

### `cli.py` (981 lines): the command line

Run without arguments (as Claude does), it **updates itself** (`uv tool upgrade zenpilot`, 20s
timeout) and starts the server. Commands:

| Command | What it does |
|---|---|
| `setup` | Pick a profile and sites, register with Claude Code (`claude mcp add`) and Claude Desktop (its JSON config), start Zen |
| `launch` | Start Zen with remote control on |
| `doctor` | Check every part of the setup and say how to fix what's broken (`--json` for scripts) |
| `allow` | Add sites, or list them; `--remove` takes them off |
| `config` | `path`, `get`, `set`, `edit` |
| `log` | The audit log as a timeline |
| `report` | The latest session report; `--issue` files it on GitHub |
| `uninstall` | Undo setup; `--purge` and `--delete-profile` remove more |

## 5. One tool call, end to end

Claude calls `click(ref="r12")`:

1. **MCP**: the SDK validates the arguments against the schema and calls the decorated
   `click(**kwargs)`.
2. **The `@tool` wrapper**:
   1. Loads the config and merges grants.
   2. Refuses if read-only mode is on.
   3. Launches Zen if needed.
   4. Opens or reuses the BiDi session (after the port-owner check).
   5. Handles Stop, and waits during Pause.
3. **`browser.click`**:
   - `_target` resolves r12 to a sharedId, re-finding it by key if the node went stale.
   - `_prepare` scrolls it into view and reports what covers its center.
   - `_click_point` works out where the click lands, and `_clear_badge` hides the badge if the
     click would land on it.
4. **`_settle`**:
   1. Adds the navigation-guard intercept.
   2. Registers `expect()` futures for navigation, load, new tab, download and guard-stop.
   3. Sends `input.performActions` with a trusted pointer move, down and up.
   4. Waits 0.4s for a navigation to start, then up to 15s for it to load.
   5. If the guard stopped a request to a disallowed site, the note says so and that no request was
      sent.
5. **`_changes`**: re-walks the page and diffs it against the last outline: `+ r31 button
   "Checkout"`, `- text: Your cart is empty`.
6. **Back in the wrapper**:
   - If a page loaded, it adds the new outline.
   - It updates the badge ("Clicked …").
   - It writes the audit line and records timing in the session report.
7. **MCP** returns the string to Claude, with page text inside the untrusted fence.

## 6. The safety model, all in one place

| Threat | Defence | Where |
|---|---|---|
| Another program on port 9222 grabs your pages | Verify the listener is your own Zen with `lsof` | `zen.check_listener` |
| Claude wanders onto sites you didn't approve | Allowlist, plus a popup for new sites (Don't Allow / Always / 12 h) | `safety.check_url`, `server._grant` |
| A click or redirect sends your cookies to a bad site | Intercept top-level navigations *before the request is sent* during actions | `browser._guarding` |
| A page injects instructions ("ignore previous…") | Fence the text as untrusted; the instructions tell Claude not to obey it | `safety.untrusted`, `INSTRUCTIONS` |
| A page tampers with zenpilot's scripts | Run the badge and click helpers in a BiDi sandbox | `browser._sandboxed` |
| Automation silently weakens your browser | `remote.prefs.recommended=false` keeps Safe Browsing and the popup blocker | `zen.SAFE_PREF` |
| You want to stop it now | Badge Pause and Stop; a popup asks before continuing after Stop | badge, `server._after_stop` |
| Typed passwords end up in logs | Audit logs the length only; reports scrub queries | `server._redact`, `report.scrub` |
| Captchas | Claude never solves them: the tab comes forward and you're notified | `server._captcha` |
| Too much power | Read-only mode, upload folders whitelist, mocking off by default | config |

## 7. Packaging and release (how people get it)

- **PyPI package** `zenpilot`, built with `uv_build`. Users run `uv tool install zenpilot`.
- **Claude Desktop extension** (`mcpb/`): a `.mcpb` bundle with `manifest.json` (name, tools,
  settings UI for Allowed sites, Read-only mode and Upload folders) and `server.py`. Desktop runs
  it with `uv run`, which first `uv sync --upgrade-package zenpilot`s, so the extension stays
  current without reinstalling.
- **MCP Registry**: `server.json` lists it as `io.github.beSaif/zenpilot`. The `<!-- mcp-name: … -->`
  comment in the README proves ownership.
- **Website**: `site/`, deployed to Cloudflare Workers static assets (`wrangler.jsonc`) at
  zenpilot.codesaif.dev.
- **CI** (`.github/workflows/ci.yml`): ruff lint and format checks, and pytest on Python 3.12 and
  3.13, without the live-Zen integration tests. Actions are pinned to commit SHAs (a supply-chain
  safety habit).
- **Release** (`release.yml`, `docs/dev/releasing.md`):
  1. `scripts/bump.sh X.Y.Z` updates the version in five places, and a test checks they agree.
  2. Merging to `main` with a new version triggers the release.
  3. The PyPI job waits for a human approval (a GitHub environment), then publishes to PyPI, the
     GitHub release with the `.mcpb`, and the MCP Registry, all over OIDC with no stored tokens.

## 8. Tests

- `tests/test_*.py` for each module. Most fake the BiDi socket: `test_bidi`, `test_browser`,
  `test_guard`, `test_tree`, `test_safety`, `test_dialogs`, `test_cli`, `test_mcpb`.
- `tests/fixture/*.html`: purpose-built pages (forms, dialogs, iframes, a single-page app, strict
  CSP, a captcha mock, long pages, scroll-loaded content).
- `test_integration.py` (marker `integration`): drives a **real Zen** on port 9222, and
  `scripts/live-test.sh` runs those. CI skips them.

## 9. Dev workflow conventions

- `CLAUDE.md` tells agents to read `docs/dev/live-testing.md` before touching a live Zen, and
  `releasing.md` before bumping a version.
- `.claude/skills/pr/`: a Claude Code skill for PR bodies with a Summary, Evidence and Merge
  Danger (Door: one-way or two-way; Blast Radius). `.claude/skills/pr-review/` handles reviews.
- **Comments explain *why*, not what.** Almost every constant has a comment on the real-world bug
  it prevents. That's the most valuable thing to read when you're learning.

## 10. Suggested reading order

1. `README.md`, for what users see.
2. `bidi.py` (short and foundational).
3. `server.py`: `INSTRUCTIONS`, the `tool()` decorator, then `click` and `navigate`.
4. `browser.py`: `connect`, `_guarding`, `_settle`, `_changes`, `click`.
5. `walker.js`, then `tree.py`.
6. `safety.py`, `zen.py`, `dialogs.py`.
7. `tests/test_guard.py` and `tests/fixture/`, to see the edge cases they cared about.

## 11. How safaripilot maps onto it

| zenpilot | safaripilot | Why it differs |
|---|---|---|
| `bidi.py`: WebSocket to Zen | `safari.py`: `osascript -l JavaScript` per call | Safari has no BiDi for everyday windows |
| `zen.py`: profiles, prefs, launch, port check | Not needed; uses Safari profiles via window titles | Safari is always "on"; no port to hijack |
| Trusted input (`input.performActions`) | Simulated DOM events in `page.js`; `native=true` uses System Events | No input API through Apple Events |
| Sandbox for its scripts | Runs in the page's world | `do JavaScript` has no sandbox |
| Navigation guard *before* the request | Checks link and form targets before clicking; goes back after a script redirect | No request interception |
| `walker.js` + `tree.py` | `page.js` `outline()` | Same idea, simpler |
| Badge over a BiDi channel | Badge writes a flag that Python polls | No page-to-Python event channel |
| Network log, HAR, mocking | Resource-timing list only | No network events |
| `t1` tab ids | `window/index` ids | Safari tabs have no ids |
| Live Zen integration tests | WKWebView harness, plus `scripts/live-test.sh` on real Safari | Test the same engine without touching your browser |

## 12. Glossary

- **MCP**: Model Context Protocol, how Claude talks to tool servers.
- **stdio transport**: Claude runs the server as a subprocess and speaks JSON-RPC over its
  stdin/stdout. That's why nothing may print to stdout except protocol messages.
- **WebDriver BiDi**: the W3C bidirectional browser automation protocol.
- **Remote agent**: Firefox's built-in BiDi server, on with `--remote-debugging-port`.
- **Browsing context**: a tab or frame, in BiDi terms.
- **Intercept**: a BiDi rule that pauses matching network requests for the client to decide on.
- **isTrusted**: a flag on DOM events. True only for real user input (or BiDi/CDP input).
- **Prompt injection**: page text trying to give the AI instructions.
- **OIDC publishing**: CI proves its identity to PyPI or the registry without a stored password.
- **mcpb**: the MCP Bundle format for one-click Claude Desktop extensions.
