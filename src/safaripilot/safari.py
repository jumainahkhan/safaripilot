"""Talks to Safari through osascript (JavaScript for Automation).

Safari has no remote-control protocol for your everyday windows (safaridriver only drives separate,
empty automation windows), so safaripilot uses Apple Events: list windows and tabs, open, switch and
close tabs, set a tab's URL, and run JavaScript in a tab with `doJavaScript`. That last one needs
Safari's "Allow JavaScript from Apple Events" setting, and the app running safaripilot needs the
Automation permission for Safari.

A tab is addressed as "<window id>/<tab index>". Safari gives tabs no lasting id, so indexes shift
when a tab before them closes; the caller checks a tab's URL before acting on it.
"""

import asyncio
import json
import os
import secrets
import shutil
import tempfile
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path

from .native import SCREENCAPTURE, blame, screen_recording_help

PAGE_JS = files("safaripilot").joinpath("page.js").read_text()
OSASCRIPT = "/usr/bin/osascript"
TIMEOUT = 30.0  # commands that load or change tabs
PAGE_TIMEOUT = 15.0  # one page script (page.js commands finish in well under a second; waits poll)
PING_TIMEOUT = 3.0  # the tiny script that checks Safari answers again after a timeout

BUSY_HELP = (
    "Safari isn't answering scripts. A page is probably showing a dialog ('Leave this page?', an alert, a "
    "sign-in sheet) in one of your tabs, possibly a background one. Ask the user to look at Safari and answer "
    "it; don't retry until they say so."
)

ENABLE_JS_HELP = (
    "Safari won't run scripts from other apps yet. In Safari, open Settings → Advanced and turn on "
    "'Show features for web developers', then in Settings → Developer turn on "
    "'Allow JavaScript from Apple Events'. Run `safaripilot doctor` to check."
)
AUTOMATION_HELP = (
    "macOS hasn't let this app control Safari. Open System Settings → Privacy & Security → Automation, "
    "find the app running safaripilot (your terminal, or Claude) and turn on Safari under it."
)

# One JXA script with subcommands. argv[0] is the command, the rest its arguments.
JXA = r"""
function run(argv) {
  const s = Application('Safari');
  const cmd = argv[0];
  const tab = (w, t) => s.windows.byId(parseInt(w, 10)).tabs[parseInt(t, 10) - 1];
  if (cmd === 'list') {
    const ids = s.windows.id(), names = s.windows.name();
    const out = [];
    for (let i = 0; i < ids.length; i++) {
      const w = s.windows.byId(ids[i]);
      let urls = [], titles = [], cur = 0, visible = true, mini = false;
      try { urls = w.tabs.url(); titles = w.tabs.name(); cur = w.currentTab.index(); } catch (e) {}
      try { visible = w.visible(); mini = w.miniaturized(); } catch (e) {}
      out.push({id: ids[i], name: names[i] || '', current: cur, visible, mini, urls, titles});
    }
    return JSON.stringify(out);
  }
  if (cmd === 'js') return s.doJavaScript(argv[3], {in: tab(argv[1], argv[2])});
  if (cmd === 'url') { const t = tab(argv[1], argv[2]); return JSON.stringify({url: t.url(), title: t.name()}); }
  if (cmd === 'go') { tab(argv[1], argv[2]).url = argv[3]; return '{}'; }
  if (cmd === 'show') {
    const w = s.windows.byId(parseInt(argv[1], 10));
    w.currentTab = w.tabs[parseInt(argv[2], 10) - 1];
    return '{}';
  }
  if (cmd === 'follow') {
    // Show the tab Claude works in, but only while the user is in Safari: no activate(), no raising.
    if (!s.frontmost()) return JSON.stringify({shown: false});
    const w = s.windows.byId(parseInt(argv[1], 10)), n = parseInt(argv[2], 10);
    if (w.currentTab.index() !== n) w.currentTab = w.tabs[n - 1];
    return JSON.stringify({shown: true});
  }
  if (cmd === 'front') {
    const w = s.windows.byId(parseInt(argv[1], 10));
    w.currentTab = w.tabs[parseInt(argv[2], 10) - 1];
    w.index = 1;
    s.activate();
    return '{}';
  }
  if (cmd === 'close') { tab(argv[1], argv[2]).close(); return '{}'; }
  if (cmd === 'new') {
    const w = s.windows.byId(parseInt(argv[1], 10));
    const t = s.Tab({url: argv[2] || 'about:blank'});
    w.tabs.push(t);
    const n = w.tabs.length;
    if (argv[3] === 'show') w.currentTab = w.tabs[n - 1];
    return JSON.stringify({index: n});
  }
  if (cmd === 'window') {
    s.Document().make();
    delay(0.3);
    return JSON.stringify({id: s.windows[0].id()});
  }
  throw new Error('unknown command ' + cmd);
}
"""


class SafariError(Exception):
    """Something Safari or macOS refused, with a message meant for Claude and the user."""


class SafariTimeout(SafariError):
    """osascript didn't finish in time."""


class SafariBusy(Exception):
    """Safari stopped answering scripts (probably a dialog is up somewhere): fail fast until it answers.
    Not a SafariError, so code that shrugs off one failed page call doesn't keep waiting on it."""


class PageError(Exception):
    """page.js threw: a missing ref, a field that can't take text, and so on."""


class Stopped(Exception):
    """The user pressed Stop on the badge."""


@dataclass
class Tab:
    window: int
    index: int
    url: str
    title: str
    window_name: str = ""
    front: bool = False  # the current tab of its window

    @property
    def id(self) -> str:
        return f"{self.window}/{self.index}"


def parse_tab_id(tab_id: str) -> tuple[int, int]:
    try:
        w, t = tab_id.strip().split("/")
        return int(w), int(t)
    except ValueError as e:
        raise SafariError(f"'{tab_id}' isn't a tab id. Tab ids look like 6192/3; call list_tabs.") from e


def _explain(stderr: str) -> str:
    if "Allow JavaScript from Apple Events" in stderr:
        return ENABLE_JS_HELP
    if "-1743" in stderr or "Not authorized to send Apple events" in stderr:
        return AUTOMATION_HELP
    if "-600" in stderr or "isn't running" in stderr or "Application isn't running" in stderr:
        return "Safari isn't running. Open Safari and try again."
    if "Invalid index" in stderr or "-1719" in stderr or "Can't get object" in stderr or "-1728" in stderr:
        return "That tab or window is gone. Call list_tabs for current ids."
    msg = stderr.strip().splitlines()[-1] if stderr.strip() else "osascript failed"
    return msg.split("execution error: ")[-1]


class Safari:
    """Async wrapper around osascript. One instance per server; token names this session's refs."""

    def __init__(self, token: str | None = None, runner=None):
        self.token = token or secrets.token_hex(4)
        self._run = runner or self._osascript
        # Set when a tab command timed out: Safari runs Apple Events one at a time, and a dialog the script
        # can't see (like "Leave this page?") holds up every later one, in every tab. Until a short ping
        # answers, calls fail at once instead of each waiting for their full timeout.
        self.busy = False

    async def _tab_call(self, args: list[str], timeout: float) -> str:
        """A command that touches a tab or the window (and so can wait behind a page's dialog)."""
        if self.busy:
            try:
                await self._timed(["js", args[1], args[2], "1"] if len(args) > 2 else ["list"], PING_TIMEOUT)
            except SafariTimeout:
                raise SafariBusy(BUSY_HELP) from None
            except SafariError:
                pass  # it answered (with an error about that tab): Safari isn't stuck
            self.busy = False
        try:
            return await self._timed(args, timeout)
        except SafariTimeout:
            self.busy = True
            raise SafariBusy(f"Safari didn't answer within {timeout:g} s. {BUSY_HELP}") from None

    async def _timed(self, args: list[str], timeout: float) -> str:
        try:
            return await asyncio.wait_for(self._run(args, timeout), timeout + 0.5)  # osascript's own comes first
        except TimeoutError:
            raise SafariTimeout("osascript took too long") from None

    async def _osascript(self, args: list[str], timeout: float = TIMEOUT) -> str:
        proc = await asyncio.create_subprocess_exec(
            OSASCRIPT,
            "-l",
            "JavaScript",
            "-e",
            JXA,
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            out, err = await asyncio.wait_for(proc.communicate(), timeout)
        except TimeoutError:
            proc.kill()
            raise SafariTimeout("osascript took too long") from None
        if proc.returncode != 0:
            raise SafariError(_explain(err.decode(errors="replace")))
        return out.decode(errors="replace").rstrip("\n")

    async def tabs(self) -> list[Tab]:
        raw = json.loads(await self._run(["list"]))
        out = []
        for w in raw:
            for i, (url, title) in enumerate(zip(w["urls"], w["titles"], strict=False), start=1):
                if url == "":  # private windows hide their URLs from scripts; leave them alone
                    continue
                out.append(Tab(w["id"], i, url or "", title or "", w["name"], i == w["current"]))
        return out

    async def windows(self) -> list[dict]:
        return json.loads(await self._run(["list"]))

    async def tab_url(self, window: int, index: int) -> tuple[str, str]:
        d = json.loads(await self._tab_call(["url", str(window), str(index)], PAGE_TIMEOUT))
        return d.get("url") or "", d.get("title") or ""

    async def go(self, window: int, index: int, url: str) -> None:
        await self._tab_call(["go", str(window), str(index), url], TIMEOUT)

    async def show(self, window: int, index: int) -> None:
        await self._tab_call(["show", str(window), str(index)], PAGE_TIMEOUT)

    async def follow(self, window: int, index: int) -> bool:
        """Select the tab in its window if Safari is the frontmost app (never activates or raises anything).
        Returns whether it did."""
        d = json.loads(await self._tab_call(["follow", str(window), str(index)], PING_TIMEOUT))
        return bool(d.get("shown"))

    async def front(self, window: int, index: int) -> None:
        """Show the tab, raise its window above Safari's others and bring Safari to the front: real
        clicks, keys and Command-V go to whatever window is frontmost."""
        await self._tab_call(["front", str(window), str(index)], PAGE_TIMEOUT)

    async def close(self, window: int, index: int) -> None:
        await self._tab_call(["close", str(window), str(index)], TIMEOUT)

    async def new_tab(self, window: int, url: str | None, show: bool = True) -> int:
        d = json.loads(await self._run(["new", str(window), url or "about:blank", "show" if show else ""]))
        return int(d["index"])

    async def new_window(self) -> int:
        return int(json.loads(await self._run(["window"]))["id"])

    async def page(
        self,
        window: int,
        index: int,
        cmd: str,
        args: dict | None = None,
        timeout: float | None = None,
        fn: str | None = None,
    ) -> dict:
        """Run a page.js command in a tab and return its result. fn is JavaScript source for a function
        page.js gets as its 4th argument (run_js sends the code this way, so no eval is needed)."""
        js = f"{PAGE_JS}({json.dumps(cmd)}, {json.dumps(args or {})}, {json.dumps(self.token)}"
        js += f", {fn})" if fn else ")"
        try:
            raw = await self._tab_call(["js", str(window), str(index), js], timeout or PAGE_TIMEOUT)
        except SafariError as e:
            if "missing value" in str(e):
                raise SafariError("Safari can't run scripts in that tab (a start page or Safari's own page).") from e
            raise
        if not raw or raw == "missing value" or raw == "undefined":
            raise SafariError(
                "Safari can't run scripts in that tab. It may be a start page, a PDF, or a page still loading."
            )
        try:
            result = json.loads(raw)
        except json.JSONDecodeError as e:
            raise SafariError(f"Unexpected answer from the page: {raw[:200]}") from e
        if not result.get("ok"):
            if result.get("stopped"):
                raise Stopped(result.get("error", "Stopped"))
            raise PageError(result.get("error", "the page script failed"))
        return result

    async def screenshot(self, window: int, crop, max_size: int) -> bytes:
        """Capture a window (even behind others). crop(width, height) gives (x, y, w, h) in its pixels."""
        if not Path(SCREENCAPTURE).exists() and not shutil.which("screencapture"):
            raise SafariError("screencapture isn't available")
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "shot.png"
            proc = await asyncio.create_subprocess_exec(
                SCREENCAPTURE if Path(SCREENCAPTURE).exists() else "screencapture",
                "-x",
                "-o",
                "-t",
                "png",
                "-l",
                str(window),
                str(path),
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
            )
            _, err = await asyncio.wait_for(proc.communicate(), 15)
            if proc.returncode != 0 or not path.exists() or path.stat().st_size == 0:
                raise SafariError(screen_recording_help(blame(), err.decode(errors="replace").strip()))
            x = y = w = h = 0
            if crop:
                pw, ph = png_size(path.read_bytes()[:32])
                x, y, w, h = (max(0, int(v)) for v in crop(pw, ph))
                w, h = min(w, pw - x), min(h, ph - y)
            await _crop(path, x, y, w, h, max_size)
            return path.read_bytes()


CROP_JS = files("safaripilot").joinpath("crop.js")


async def _crop(path: Path, x: int, y: int, w: int, h: int, max_size: int) -> None:
    """Crop to (x, y, w, h) (0 width: whole image) and shrink to max_size, with AppKit."""
    proc = await asyncio.create_subprocess_exec(
        OSASCRIPT,
        "-l",
        "JavaScript",
        str(CROP_JS),
        str(path),
        str(x),
        str(y),
        str(w),
        str(h),
        str(max_size),
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    _, err = await asyncio.wait_for(proc.communicate(), 15)
    if proc.returncode != 0:
        raise SafariError("Couldn't crop the screenshot: " + err.decode(errors="replace").strip())


def png_size(data: bytes) -> tuple[int, int]:
    return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")


def running() -> bool:
    return os.system("pgrep -xq Safari") == 0
