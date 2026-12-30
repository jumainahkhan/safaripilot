import os
import tempfile

# Settings, grants and the log go to a throwaway folder, before safaripilot is imported.
_TMP = tempfile.mkdtemp(prefix="safaripilot-test-")
os.environ["SAFARIPILOT_CONFIG_DIR"] = os.path.join(_TMP, "config")
os.environ["SAFARIPILOT_STATE_DIR"] = os.path.join(_TMP, "state")

import asyncio  # noqa: E402
import functools  # noqa: E402
import http.server  # noqa: E402
import json  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402
import threading  # noqa: E402
from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

from safaripilot import safety, server  # noqa: E402
from safaripilot.safari import Safari, SafariError  # noqa: E402

HERE = Path(__file__).parent
WINDOW = 100


@pytest.fixture(autouse=True)
def no_popups(monkeypatch):
    """Tests never show real dialogs. A test sets `answers` to choose what the popup would say."""
    answers = {"site": "no", "continue": False, "upload": "no", "asked_upload": []}
    monkeypatch.setattr(server, "ask_site", lambda domain, url="": answers["site"])

    def ask_upload(names, folders, domain):
        answers["asked_upload"].append((names, folders, domain))
        return answers["upload"]

    monkeypatch.setattr(server, "ask_upload", ask_upload)
    monkeypatch.setattr(server, "ask_continue_after_stop", lambda: answers["continue"])
    monkeypatch.setattr(server, "notify", lambda text: None)
    return answers


@pytest.fixture(autouse=True)
def fresh_config():
    cfg_dir = Path(os.environ["SAFARIPILOT_CONFIG_DIR"])
    shutil.rmtree(cfg_dir, ignore_errors=True)
    cfg_dir.mkdir(parents=True)
    safety.CONFIG_PATH.write_text('allowlist = ["localhost"]\n')
    safety.GRANTS_PATH.unlink(missing_ok=True)
    safety._declined.clear()
    yield


class _Handler(http.server.SimpleHTTPRequestHandler):
    blocked = ""

    def do_GET(self):  # noqa: N802
        path = (HERE / "fixture" / self.path.split("?")[0].lstrip("/")).resolve()
        if not path.is_file():
            self.send_error(404)
            return
        body = path.read_bytes().replace(b"{{BLOCKED}}", self.blocked.encode())
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


@pytest.fixture(scope="session")
def site():
    """Fixtures served at http://localhost:PORT (allowed); the same server as 127.0.0.1 is 'another site'."""
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = srv.server_address[1]
    _Handler.blocked = f"http://127.0.0.1:{port}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://localhost:{port}"
    srv.shutdown()


@pytest.fixture(scope="session")
def harness_bin(tmp_path_factory):
    if not shutil.which("swiftc"):
        pytest.skip("needs swiftc to build the WebKit harness")
    out = tmp_path_factory.mktemp("harness") / "webkit-harness"
    subprocess.run(["swiftc", "-O", "-o", str(out), str(HERE / "harness" / "webkit.swift")], check=True)
    return out


class Harness:
    """Speaks the JXA subcommands safari.py sends, backed by WKWebViews in one fake window."""

    def __init__(self, proc):
        self.proc = proc
        self.lock = asyncio.Lock()
        self.current = 1
        self.frontmost = True  # whether "Safari" is the frontmost app (follow_tab only selects tabs then)
        self.hang = False  # stop answering, like Safari behind a dialog no script can see
        self.log: list[list[str]] = []  # the commands sent (page scripts shortened)

    async def call(self, **cmd) -> dict:
        async with self.lock:
            self.proc.stdin.write((json.dumps(cmd) + "\n").encode())
            await self.proc.stdin.drain()
            line = await asyncio.wait_for(self.proc.stdout.readline(), 30)
        d = json.loads(line)
        if "error" in d:
            raise SafariError(d["error"])
        return d

    async def run(self, args: list[str], timeout: float = 30) -> str:
        cmd = args[0]
        self.log.append(args[:3] if cmd != "js" else [*args[:3], "1" if args[3] == "1" else "page.js"])
        if self.hang and cmd not in ("list", "window"):
            # Like Safari behind a "Leave this page?" dialog: scripts and tab commands never answer.
            await asyncio.Event().wait()
        if cmd == "list":
            tabs = (await self.call(op="list"))["tabs"]
            title = tabs[self.current - 1]["title"] if tabs else ""
            return json.dumps(
                [
                    {
                        "id": WINDOW,
                        "name": f"Personal — {title}",
                        "current": self.current,
                        "visible": True,
                        "mini": False,
                        "urls": [t["url"] for t in tabs],
                        "titles": [t["title"] for t in tabs],
                    }
                ]
            )
        if cmd == "window":
            return json.dumps({"id": WINDOW})
        if cmd != "new" and int(args[1]) != WINDOW:
            raise SafariError("That tab or window is gone. Call list_tabs for current ids.")
        if cmd == "js":
            return (await self.call(op="js", tab=int(args[2]), code=args[3]))["result"]
        if cmd == "url":
            return json.dumps(await self.call(op="url", tab=int(args[2])))
        if cmd == "go":
            await self.call(op="go", tab=int(args[2]), url=args[3])
            return "{}"
        if cmd == "show":
            self.current = int(args[2])
            return "{}"
        if cmd == "follow":  # selects the tab only while Safari is the frontmost app
            if self.frontmost:
                self.current = int(args[2])
            return json.dumps({"shown": self.frontmost})
        if cmd == "front":  # Safari's real one also raises the window and activates Safari
            self.current = int(args[2])
            self.native.calls.append(("front", int(args[1]), int(args[2])))
            return "{}"
        if cmd == "close":
            await self.call(op="close", tab=int(args[2]))
            if self.current >= int(args[2]) and self.current > 1:
                self.current -= 1  # as Safari does: the tab beside it becomes current
            return "{}"
        if cmd == "new":
            url = None if args[2] == "about:blank" else args[2]
            idx = (await self.call(op="new", url=url) if url else await self.call(op="new"))["index"]
            if args[3] == "show":
                self.current = idx
            return json.dumps({"index": idx})
        raise SafariError("unknown " + cmd)


class FakeNative:
    """Stands in for real input and the clipboard: records what would be sent. paste() acts like
    Command-V by inserting the text where the focus is (in the harness's current tab)."""

    def __init__(self, harness=None):
        self.harness = harness
        self.calls: list[tuple] = []
        self.capture_ok = True
        self.fail: str | None = None  # make the next native call fail with this osascript error

    def _maybe_fail(self):
        if self.fail:
            from safaripilot.native import NativeError

            msg, self.fail = self.fail, None
            raise NativeError(msg)

    async def click(self, x, y, button="left", clicks=1):
        self._maybe_fail()
        self.calls.append(("click", x, y, button, clicks))

    async def applescript(self, script):
        self._maybe_fail()
        self.calls.append(("applescript", script))

    async def paste(self, text, pasteboard="", press=True):
        self.calls.append(("paste", text))
        if self.fail:
            msg, self.fail = self.fail, None
            return {"seen": text, "restored": 1, "error": msg}
        code = (
            "(() => { let a = document.activeElement; while (a && a.shadowRoot && a.shadowRoot.activeElement)"
            " a = a.shadowRoot.activeElement; document.execCommand('insertText', false, " + json.dumps(text) + ");"
            " return 'ok'; })()"
        )
        await self.harness.call(op="js", tab=self.harness.current, code=code)
        return {"seen": text, "restored": 1, "error": None}

    async def can_capture_screen(self):
        return self.capture_ok


@pytest.fixture
async def browser(harness_bin):
    """A fresh WebKit 'Safari' with one blank tab, wired into the server's session."""
    proc = await asyncio.create_subprocess_exec(
        str(harness_bin), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE
    )
    h = Harness(proc)
    h.native = FakeNative(h)
    server.S = server.Session(Safari(token="test", runner=h.run), native=h.native)
    yield h
    proc.stdin.close()
    proc.kill()
    await proc.wait()


def tool(name):
    """The undecorated-by-MCP tool function (MCPServer.tool returns the function as is)."""
    return functools.partial(getattr(server, name))
