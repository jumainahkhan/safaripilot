"""Real input and macOS permissions: the mouse, keystrokes, the clipboard, and who needs which permission.

Everything here runs osascript (JXA or AppleScript) through one runner that tests replace, so tests
never move the user's mouse, press keys or touch their clipboard.

macOS asks for permissions per app, not per process: Screen Recording and Accessibility are granted
to the app macOS holds "responsible" for safaripilot, which is the app that started it (Terminal,
iTerm, Claude Desktop, VS Code...). `responsible_app()` finds it by walking up the process tree, so
error messages can name it.
"""

import asyncio
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

OSASCRIPT = "/usr/bin/osascript"
SCREENCAPTURE = "/usr/sbin/screencapture"

# Real mouse clicks at a screen point (points, top-left origin, like CGEvent). argv: x y button clicks.
# CGEventPost silently drops events from apps without Accessibility, so check that first.
CLICK_JS = r"""
ObjC.import("CoreGraphics");
ObjC.import("ApplicationServices");
function run(argv) {
  if (!$.AXIsProcessTrusted()) throw new Error("not allowed to control the mouse (Accessibility is off)");
  const x = Number(argv[0]), y = Number(argv[1]), right = argv[2] === "right", times = Number(argv[3]) || 1;
  Application("Safari").activate();
  delay(0.3);
  const p = $.CGPointMake(x, y);
  const btn = right ? 1 : 0, down = right ? 3 : 1, up = right ? 4 : 2;
  $.CGEventPost(0, $.CGEventCreateMouseEvent(null, 5, p, btn));
  delay(0.05);
  for (let i = 1; i <= times; i++) {
    const d = $.CGEventCreateMouseEvent(null, down, p, btn);
    $.CGEventSetIntegerValueField(d, 1, i);
    $.CGEventPost(0, d);
    const u = $.CGEventCreateMouseEvent(null, up, p, btn);
    $.CGEventSetIntegerValueField(u, 1, i);
    $.CGEventPost(0, u);
    delay(0.05);
  }
  return "ok";
}
"""

# Paste text: save every item on the pasteboard, put the text there (marked transient and concealed,
# so clipboard managers skip it), press Command-V in Safari, then put the saved items back.
# argv: text, pasteboard name ("" = the system clipboard), "1" to press Command-V.
PASTE_JS = r"""
ObjC.import("AppKit");
function run(argv) {
  const text = argv[0], name = argv[1] || "", press = argv[2] === "1";
  const pb = name ? $.NSPasteboard.pasteboardWithName($(name)) : $.NSPasteboard.generalPasteboard;
  const saved = [];
  const items = pb.pasteboardItems;
  const n = items.isNil() ? 0 : items.count;
  for (let i = 0; i < n; i++) {
    const it = items.objectAtIndex(i), types = it.types, copy = [];
    for (let j = 0; j < types.count; j++) {
      const t = types.objectAtIndex(j), d = it.dataForType(t);
      if (!d.isNil()) copy.push([t, d]);
    }
    saved.push(copy);
  }
  pb.clearContents;
  const item = $.NSPasteboardItem.alloc.init;
  item.setStringForType($(text), $("public.utf8-plain-text"));
  item.setDataForType($.NSData.data, $("org.nspasteboard.TransientType"));
  item.setDataForType($.NSData.data, $("org.nspasteboard.ConcealedType"));
  pb.writeObjects($([item]));
  const seen = ObjC.unwrap(pb.stringForType($("public.utf8-plain-text")));
  let error = null;
  try {
    if (press) {
      Application("Safari").activate();
      delay(0.3);
      Application("System Events").keystroke("v", { using: "command down" });
      delay(0.6);
    }
  } catch (e) {
    error = String(e.message || e);
  } finally {
    pb.clearContents;
    if (saved.length) {
      pb.writeObjects($(saved.map((copy) => {
        const it = $.NSPasteboardItem.alloc.init;
        for (const [t, d] of copy) it.setDataForType(d, t);
        return it;
      })));
    }
  }
  return JSON.stringify({ seen, restored: saved.length, error });
}
"""

# Can this process (well, its responsible app) capture other apps' windows? Doesn't prompt. JXA's
# bridge doesn't know CGPreflightScreenCaptureAccess (it's newer than its metadata), so bind it by hand.
PREFLIGHT_JS = r"""
ObjC.import("CoreGraphics");
ObjC.bindFunction("CGPreflightScreenCaptureAccess", ["bool", []]);
function run() { return $.CGPreflightScreenCaptureAccess() ? "yes" : "no"; }
"""

# Both permissions at once, for `safaripilot doctor`. Neither call prompts.
PERMISSIONS_JS = r"""
ObjC.import("CoreGraphics");
ObjC.import("ApplicationServices");
ObjC.bindFunction("CGPreflightScreenCaptureAccess", ["bool", []]);
function run() {
  return JSON.stringify({screen: !!$.CGPreflightScreenCaptureAccess(), accessibility: !!$.AXIsProcessTrusted()});
}
"""


class NativeError(Exception):
    """osascript failed; the message is the raw error."""


async def osascript(args: list[str], timeout: float = 30) -> str:
    proc = await asyncio.create_subprocess_exec(
        OSASCRIPT, *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except TimeoutError:
        proc.kill()
        raise NativeError("osascript took too long") from None
    if proc.returncode != 0:
        raise NativeError(err.decode(errors="replace").strip())
    return out.decode(errors="replace").strip()


class Native:
    """Real mouse, keys and clipboard. `runner(args)` runs osascript with those arguments."""

    def __init__(self, runner=None):
        self._run = runner or osascript

    async def click(self, x: float, y: float, button: str = "left", clicks: int = 1) -> None:
        await self._run(["-l", "JavaScript", "-e", CLICK_JS, f"{x:.1f}", f"{y:.1f}", button, str(clicks)])

    async def applescript(self, script: str) -> None:
        await self._run(["-e", script])

    async def paste(self, text: str, pasteboard: str = "", press: bool = True) -> dict:
        out = await self._run(["-l", "JavaScript", "-e", PASTE_JS, text, pasteboard, "1" if press else "0"])
        return json.loads(out)

    async def can_capture_screen(self) -> bool:
        try:
            return (await self._run(["-l", "JavaScript", "-e", PREFLIGHT_JS])) == "yes"
        except NativeError:
            return True  # can't tell; let the capture itself say


def check_permissions(run=None) -> dict | None:
    """{"screen": bool, "accessibility": bool} for the app this process runs under, or None if osascript
    couldn't tell. run(args) -> stdout replaces osascript (tests)."""
    if run is None:

        def run(args):
            p = subprocess.run([OSASCRIPT, *args], capture_output=True, text=True, timeout=10)
            if p.returncode != 0:
                raise NativeError(p.stderr.strip())
            return p.stdout

    try:
        d = json.loads(run(["-l", "JavaScript", "-e", PERMISSIONS_JS]))
    except (OSError, ValueError, subprocess.SubprocessError, NativeError):
        return None
    if not isinstance(d, dict):
        return None
    return {"screen": bool(d.get("screen")), "accessibility": bool(d.get("accessibility"))}


# ---------- who needs the permission ----------


@dataclass
class Blame:
    app: str | None  # e.g. "/Applications/Utilities/Terminal.app"
    python: str  # the interpreter running safaripilot

    @property
    def app_name(self) -> str:
        return Path(self.app).stem if self.app else ""


def process_chain(pid: int | None = None, table: str | None = None) -> list[str]:
    """Executable paths from this process up to launchd. `table` is `ps -axo pid=,ppid=,comm=` output."""
    if table is None:
        try:
            table = subprocess.run(["ps", "-axo", "pid=,ppid=,comm="], capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.SubprocessError):
            return []
    parent: dict[int, int] = {}
    comm: dict[int, str] = {}
    for line in table.splitlines():
        parts = line.strip().split(None, 2)
        if len(parts) == 3 and parts[0].isdigit() and parts[1].isdigit():
            parent[int(parts[0])] = int(parts[1])
            comm[int(parts[0])] = parts[2]
    chain = []
    p = pid if pid is not None else os.getpid()
    while p in comm and p > 1 and len(chain) < 50:
        chain.append(comm[p])
        p = parent.get(p, 0)
    return chain


def responsible_app(chain: list[str]) -> str | None:
    """The outermost app bundle in the process chain: the app macOS asks about permissions."""
    app = None
    for path in chain:
        i = path.find(".app/")
        if i != -1:
            app = path[: i + 4]
    return app


def blame(chain: list[str] | None = None) -> Blame:
    return Blame(responsible_app(chain if chain is not None else process_chain()), sys.executable)


def _who(b: Blame) -> str:
    if b.app:
        return f"{b.app_name} ({b.app})"
    return "the app you run safaripilot from (your terminal, or Claude)"


def screen_recording_help(b: Blame, detail: str = "") -> str:
    msg = (
        f"macOS didn't let safaripilot capture the Safari window. Screenshots are taken by {SCREENCAPTURE}, "
        f"started by safaripilot's Python ({b.python}); macOS asks the app responsible for them, which is "
        f"{_who(b)}. Turn it on in System Settings → Privacy & Security → Screen & System Audio Recording "
        f"(add it with + if it isn't listed), then quit and reopen {b.app_name or 'that app'}. "
        "Without it, Claude can still read the page as text."
    )
    return msg + (f" ({detail})" if detail else "")


def accessibility_help(b: Blame, what: str, detail: str = "") -> str:
    msg = (
        f"macOS didn't let safaripilot {what}. Real keystrokes and mouse clicks are sent through osascript "
        f"for {_who(b)}, which needs Accessibility: System Settings → Privacy & Security → Accessibility "
        f"(add it with + if it isn't listed), then quit and reopen {b.app_name or 'that app'}."
    )
    return msg + (f" ({detail})" if detail else "")


def screen_point(r: dict, x: float, y: float) -> tuple[float, float]:
    """A point in CSS pixels of the page's viewport, in screen points (what CGEvent takes).

    r is page.js's "rect" answer. Like crop_box, it assumes the page fills the bottom-right of the
    window (no sidebar) and measures page zoom as outerWidth / innerWidth."""
    zoom = r["outerW"] / max(1, r["innerW"])
    if not 0.25 <= zoom <= 5:
        zoom = 1.0
    left = r["screenX"] + (r["outerW"] - r["innerW"] * zoom)
    top = r["screenY"] + (r["outerH"] - r["innerH"] * zoom)
    return left + x * zoom, top + y * zoom
