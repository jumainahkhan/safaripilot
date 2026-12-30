# safaripilot

Let Claude use your real Safari: your windows, your tabs, your logins, but only on the sites you allow.
It works with Claude Code and Claude Desktop, kind of like Claude in Chrome but for Safari. It's
inspired by [zenpilot](https://github.com/beSaif/zenpilot), which does the same for Zen.

There's no browser extension. safaripilot is an MCP server that drives Safari through Apple Events,
which are built into macOS.

## Install

You need macOS, Safari, and [uv](https://docs.astral.sh/uv/).

```sh
uv tool install git+https://github.com/jumainahkhan/safaripilot   # or, from a clone: uv tool install .
safaripilot setup
```

`setup` checks that Safari will take scripts from safaripilot, asks which Safari profile and sites
Claude may use, and connects safaripilot to Claude Code and Claude Desktop. Restart Claude Desktop
afterwards.

### Safari settings (one time)

1. Safari → Settings → Advanced: turn on **Show features for web developers**.
2. Safari → Settings → Developer: turn on **Allow JavaScript from Apple Events**.

The first time Claude acts, macOS asks whether your terminal (or Claude) may control Safari. Click
**Allow**. Screenshots also need **Screen & System Audio Recording**, and real input (`press_key`
with `native=true` or `text`, `paste`, `click_at` with `native=true`) needs **Accessibility**. Both
are in System Settings → Privacy & Security, and both go to the app that started safaripilot
(Terminal, Claude Desktop, VS Code…), not to Python: when one is missing, the error names that app.

`safaripilot doctor` checks all of this, including both permissions for the app that needs them, and
tells you what to fix.

## Use it

Just ask Claude: *"open news.ycombinator.com in Safari and summarise the top 5 posts"*.

- **Allow this site?** When Claude needs a site you haven't allowed, a popup asks: *Don't Allow*,
  *Always Allow* or *Allow for 12 Hours*. After *Don't Allow* it won't ask again for 10 minutes.
- **The glow and the badge.** The tab Claude works in has a blue glow around the page and a badge
  in the bottom-left corner saying what it's doing. They stay while Claude is active: bright while it
  acts or reads, dimmed between its calls and while paused, and gone when Claude moves to another
  tab, closes it, or makes no call for 2 minutes. **Pause** holds Claude's actions until you press
  **Resume**. **Stop** stops Claude (the glow goes off), and it asks you how to go on. If it tries
  again anyway, a popup asks whether to let it continue. Screenshots leave them out.
- **Following along.** While you're in Safari, the tab Claude reads or acts in becomes the visible tab
  of its window, so you see what it does. When you're in another app, safaripilot leaves your tabs
  alone and never brings Safari to the front for this (`follow_tab = false` turns it off). Only real
  mouse clicks, keystrokes and pastes (`native=true`, `paste`) bring the tab's window to the front,
  because macOS sends them to the frontmost window.
- **Unsaved changes.** Before Claude navigates, goes back, reloads, closes a tab or clicks a link away
  from a page that would ask *Leave this page?*, safaripilot stops and Claude asks you whether to save
  first or discard. Only when you say discard does it go (`discard_changes=true`).
- **Safari stuck behind a dialog?** A dialog AppleScript can't see (*Leave this page?*, an alert, a
  sign-in sheet), even in a background tab, holds up scripts in all your tabs. When a page script
  times out, safaripilot tells Claude to ask you to look at Safari, and later calls fail within a
  few seconds instead of waiting out a timeout each, until Safari answers again.
- **Captchas.** Claude doesn't solve them. When one shows up, safaripilot brings the tab forward,
  sends you a notification and waits for you to solve it.
- **Profiles.** If you use Safari profiles (Personal, Work…), `setup` asks which one Claude uses.
  It then only sees and opens tabs in that profile's windows. Private windows are always left out,
  because Safari hides their pages from scripts.

## What Claude can do

| | Tools |
|---|---|
| Tabs | `list_tabs`, `new_tab`, `switch_tab`, `close_tab` |
| Browse | `navigate`, `history` (back, forward, reload), `read_page`, `find`, `get_text`, `scroll`, `wait_for`, `screenshot` |
| Act | `click` (and double or right click), `type`, `select`, `fill_form`, `hover`, `press_key`, `handle_dialog`, `paste`, `upload_file` |
| By position | `click_at`, `type_at`, and `hover` / `scroll` / `click` with `x`, `y` |
| Script | `run_js` |
| Debug | `read_console`, `read_network` |

Pages come back as an outline of headings, text and controls with refs (`button "Order" [r12]`)
that Claude clicks and types into. Each action reports what changed, or the new page if one loaded.

- **Layers first.** Open dialogs, menus, side panels and popovers (including the portals UI kits
  like Fluent UI append to `<body>`) are listed first, under `layers:`, then the rest under `page:`.
  Content a modal marks `aria-hidden` but that's still on screen is listed too
  (`read_page(include_hidden_layers=false)` leaves it out). So are open shadow roots, frames, and
  elements that are only clickable by their looks (`cursor: pointer`), as `clickable`.
- **read_page options.** `filter="interactive"` (controls only), `max_chars`, and `ref` for one section.
  Boxes that scroll on their own are listed as `scrollable "name" [rN]`, for `scroll(ref)`.
- **No ref?** `click_at(x, y)`, `type_at(x, y, text)`, and `hover`/`scroll` with `x`, `y` act at a
  point in CSS pixels of the viewport. Every screenshot says how its pixels map to those.
  `click_at(native=true)` uses the real mouse. `click(text="Save")` clicks a control by name.
  Real mouse, keys and paste first bring the tab's window to the front, since they go to whatever
  window is frontmost.
- **Canvases.** `scroll(ref, dy=…)` sends real `wheel` events to the element, which is how flow
  designers and maps pan and zoom (`mode="wheel"` or `"scrollTop"` to pick one way).
- **Editors.** `paste(text, ref)` pastes through the clipboard and ⌘V (where `type` doesn't work:
  code editors, rich text, expression boxes), then puts your clipboard back. `press_key(text=…)`
  types with real keystrokes.
- **File uploads.** `upload_file(paths, ref)` attaches files from your Mac (a resume, a photo) to a
  file field without opening the file picker. `ref` can be the field, its *Upload*/*Attach* button
  (the hidden file input next to it is found) or a drop area; with no ref, the page's only file field.
  safaripilot asks you in a popup before any file leaves your Mac, naming the files and the site;
  *Always Allow This Folder* adds the folder to `upload_dirs`, and files from there go without asking.
  Hidden files and folders (like `~/.ssh`) and `~/Library` are never uploaded. Up to 25 MB per call.
- **run_js** runs JavaScript in the page (top-level `await` works) and returns the result as JSON.
  With `frame="f1"` it runs inside that frame, with the frame's own globals.
  It's an action: read-only mode refuses it, and it only runs on allowed sites.

## Staying safe

- **Allowlist.** Claude only reads and acts on sites you've allowed. Add one with
  `safaripilot allow github.com` (subdomains count too).
- **Links are checked before clicking.** If a link or form would go to a site you haven't allowed,
  safaripilot asks you first. If the page's own script sends the tab somewhere else, safaripilot
  goes back right away and tells Claude. Unlike zenpilot, it can't stop that request before it's
  sent, because Safari offers no way to intercept navigation.
- **This is your real Safari.** You're logged in, so a shady page could try to trick Claude into
  doing things in your accounts. Only allow sites you trust, and watch what it does.
- **Read-only mode.** `safaripilot config set read_only true` lets Claude look but not click,
  type or navigate.
- **Log.** Every call is written to `~/.local/state/safaripilot/audit.jsonl`. Typed text isn't
  logged, only its length. `safaripilot log` shows it.
- **Uploads ask first.** No file goes to a site unless you click *Upload* in safaripilot's popup, or
  its folder is in `upload_dirs`. With `prompts = false`, only `upload_dirs` works.
- **Dialogs.** A page's `confirm()` and `prompt()` are answered *Cancel* unless Claude calls
  `handle_dialog` first, so Claude never accepts something by accident.
- **When you're done**, you can turn off *Allow JavaScript from Apple Events* again. While it's on,
  any app you've given the Automation permission for Safari can run scripts in your tabs.

## How it differs from zenpilot

Zen speaks WebDriver BiDi, a real remote-control protocol. Safari doesn't, for your everyday
windows (`safaridriver` only drives separate, empty automation windows). So safaripilot runs its
script inside each page with AppleScript's `do JavaScript`. That has trade-offs:

- **Clicks and typing are simulated inside the page.** They work on almost every site, including
  React and other framework forms, but a page can tell they aren't real (`isTrusted` is false). If
  a site ignores them, Claude can use `press_key` with `native=true`, which sends real keystrokes.
- **Another site's frames are off limits to page scripts.** Safari runs `do JavaScript` in a tab's
  top frame only, and the browser keeps that frame's script out of frames from other sites. Frames
  from the same site are read and used like the rest of the page. For another site's frame,
  safaripilot asks over `postMessage` (refs then look like `f2:r14`), but in Safari nothing can put
  safaripilot's script inside that frame, so it doesn't answer and the outline says so (it asks again
  only after the page changes or 30 seconds, so reading the page doesn't keep waiting). To act in
  one, use `click_at`, `type_at` or `press_key` with `native=true` (real mouse and keys), or open the
  frame's address in its own tab. (The relay is tested in the test harness, which can run scripts in
  any frame, the way a browser extension could.)
- **The page can see safaripilot's script.** It runs in the page's own world, so a hostile page
  could interfere with it. That's another reason to allow only sites you trust.
- **Network info is limited** to what the page itself can see (URLs, timing, sizes, and status
  where Safari reports it). There are no bodies, headers, HAR export or request mocking.
- **Tab ids are `window/index`** (like `6192/3`), because Safari gives tabs no lasting id.
  safaripilot follows a tab when an earlier tab closes, but `list_tabs` always has the current ids.
- **The unsaved-changes check is a good guess, not a guarantee.** It fires a synthetic
  `beforeunload` in the page (and its same-site frames) and sees whether a handler asks to stay; the
  browser can't show a dialog for it, but the page's handlers do run. It can't see handlers that
  ignore synthetic events, other sites' frames, or a form submit or script navigation: pages
  usually drop their warning when saving, so form submits aren't checked. If Safari does show the
  dialog, the next call says so within seconds.

## Commands

| Command | What it does |
|---|---|
| `safaripilot setup` | Set everything up |
| `safaripilot allow [site...]` | Allow sites. `--remove` takes them off. No sites lists them. |
| `safaripilot doctor` | Check your setup and say how to fix anything that's broken (`--json` too) |
| `safaripilot config` | `path`, `get [key]`, `set key value`, `edit` |
| `safaripilot log` | Show what Claude did lately. `-n 200` for more, `--errors` for failures only |
| `safaripilot uninstall` | Disconnect from Claude. `--purge` also deletes settings and the log |

## Settings

`~/.config/safaripilot/config.toml`. Changes apply right away.

```toml
allowlist = ["localhost", "127.0.0.1"]   # "example.com" covers its subdomains too
read_only = false                        # true: Claude can look but not click, type or navigate
profile = ""                             # Safari profile Claude uses (e.g. "Personal"); "" = any window
prompts = true                           # ask in a popup when Claude needs a site you haven't allowed
audit_redact_urls = false                # true: leave ?query and #fragment out of the log
follow_tab = true                        # show the tab Claude works in (only while you're in Safari)
upload_dirs = []                         # folders Claude may upload files from without asking each time
dangerously_allow_all_sites = false      # skips the allowlist. Please don't.
```

## Hacking on it

```sh
uv sync
uv run pytest          # unit tests, plus end-to-end tests in real WebKit (needs Xcode's swiftc)
uv run ruff check src tests
scripts/live-test.sh   # against your real Safari, in a new tab on a local test page
```

The end-to-end tests run the real server against a small headless WebKit app
(`tests/harness/webkit.swift`) that stands in for Safari, so the page script is tested in the same
engine without touching your browser.

## License

[MIT](LICENSE)
