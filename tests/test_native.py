"""Native helpers: who needs a permission, and the osascript programs (compiled, never run against the
real mouse, keyboard or clipboard)."""

import shutil
import subprocess
import uuid

import pytest

from safaripilot import native

TABLE = """\
  1     0 /sbin/launchd
 500     1 /Applications/Claude.app/Contents/MacOS/Claude
 510   500 /Applications/Claude.app/Contents/Frameworks/Claude Helper.app/Contents/MacOS/Claude Helper
 520   510 /Users/me/.local/bin/uv
 530   520 /Users/me/.cache/uv/python/bin/python3.12
 900     1 /Applications/Utilities/Terminal.app/Contents/MacOS/Terminal
 910   900 /usr/bin/login
 920   910 -zsh
 930   920 /opt/homebrew/bin/python3
"""


def test_process_chain_and_responsible_app():
    chain = native.process_chain(530, TABLE)
    assert chain[0].endswith("python3.12") and chain[-1].endswith("MacOS/Claude")
    assert native.responsible_app(chain) == "/Applications/Claude.app"  # the outer app, not the helper
    terminal = native.process_chain(930, TABLE)
    assert native.responsible_app(terminal) == "/Applications/Utilities/Terminal.app"
    assert native.responsible_app(["/usr/bin/python3", "/usr/sbin/sshd"]) is None


def test_help_messages_name_binary_and_app():
    b = native.blame(native.process_chain(930, TABLE))
    msg = native.screen_recording_help(b, "could not create image from window")
    assert "/usr/sbin/screencapture" in msg and b.python in msg
    assert "Terminal (/Applications/Utilities/Terminal.app)" in msg and "quit and reopen Terminal" in msg
    assert msg.endswith("(could not create image from window)")
    nobody = native.screen_recording_help(native.blame([]))
    assert "the app you run safaripilot from" in nobody
    acc = native.accessibility_help(b, "send keystrokes")
    assert "Accessibility" in acc and "Terminal" in acc


@pytest.mark.skipif(not shutil.which("osacompile"), reason="needs macOS")
@pytest.mark.parametrize("name", ["CLICK_JS", "PASTE_JS", "PREFLIGHT_JS", "PERMISSIONS_JS"])
def test_jxa_programs_compile(name, tmp_path):
    src = tmp_path / "x.js"
    src.write_text(getattr(native, name))
    p = subprocess.run(
        ["osacompile", "-l", "JavaScript", "-o", str(tmp_path / "x.scpt"), str(src)], capture_output=True
    )
    assert p.returncode == 0, p.stderr


@pytest.mark.skipif(not shutil.which("osascript"), reason="needs macOS")
async def test_paste_saves_and_restores_a_pasteboard():
    """On a private, named pasteboard (not the user's clipboard), without pressing any key."""
    name = f"safaripilot-test-{uuid.uuid4().hex}"
    seed = (
        'ObjC.import("AppKit"); function run(a) { const pb = $.NSPasteboard.pasteboardWithName($(a[0]));'
        ' pb.clearContents; pb.setStringForType($("before"), $("public.utf8-plain-text"));'
        ' pb.setStringForType($("<b>before</b>"), $("public.html")); return "ok"; }'
    )
    read = (
        'ObjC.import("AppKit"); function run(a) { const pb = $.NSPasteboard.pasteboardWithName($(a[0]));'
        ' const s = [ObjC.unwrap(pb.stringForType($("public.utf8-plain-text"))),'
        ' ObjC.unwrap(pb.stringForType($("public.html")))]; pb.releaseGlobally; return JSON.stringify(s); }'
    )
    await native.osascript(["-l", "JavaScript", "-e", seed, name])
    r = await native.Native().paste('{"a": "ü ✓"}\nline 2', name, press=False)
    assert r == {"seen": '{"a": "ü ✓"}\nline 2', "restored": 1, "error": None}
    assert await native.osascript(["-l", "JavaScript", "-e", read, name]) == '["before","<b>before</b>"]'


@pytest.mark.skipif(not shutil.which("osascript"), reason="needs macOS")
async def test_screen_capture_preflight_really_answers():
    """The one CoreGraphics query (doesn't touch Safari, doesn't prompt). Unbound, JXA threw a TypeError
    that can_capture_screen took for "can't tell", so the screenshot warning never showed."""
    assert await native.osascript(["-l", "JavaScript", "-e", native.PREFLIGHT_JS]) in ("yes", "no")
    for script in (native.PREFLIGHT_JS, native.PERMISSIONS_JS):
        assert 'ObjC.bindFunction("CGPreflightScreenCaptureAccess", ["bool", []])' in script


async def test_can_capture_screen_reads_the_preflight():
    async def no(args):
        assert native.PREFLIGHT_JS in args
        return "no"

    async def broken(args):
        raise native.NativeError("TypeError")

    assert await native.Native(runner=no).can_capture_screen() is False
    assert await native.Native(runner=broken).can_capture_screen() is True  # can't tell: let the capture say


def test_check_permissions_with_a_fake_osascript():
    seen = []

    def run(args):
        seen.append(args)
        return '{"screen": false, "accessibility": true}\n'

    assert native.check_permissions(run) == {"screen": False, "accessibility": True}
    assert seen == [["-l", "JavaScript", "-e", native.PERMISSIONS_JS]]

    def fails(args):
        raise native.NativeError("execution error")

    assert native.check_permissions(fails) is None
    assert native.check_permissions(lambda a: "nonsense") is None
    assert native.check_permissions(lambda a: "[1]") is None


def test_doctor_names_the_app_that_needs_each_permission(monkeypatch, capsys, tmp_path):
    from safaripilot import cli

    b = native.blame(native.process_chain(930, TABLE))
    monkeypatch.setattr(cli.sys, "platform", "darwin")
    monkeypatch.setattr(cli, "running", lambda: False)  # never asks the real Safari
    monkeypatch.setattr(cli.shutil, "which", lambda name: None)
    monkeypatch.setattr(cli, "DESKTOP_CONFIG", tmp_path / "none.json")
    monkeypatch.setattr(cli, "blame", lambda: b)
    monkeypatch.setattr(cli, "check_permissions", lambda: {"screen": False, "accessibility": True})
    cli.doctor()
    out = capsys.readouterr().out
    screen = next(line for line in out.splitlines() if "Screen Recording" in line)
    acc = next(line for line in out.splitlines() if "Accessibility" in line)
    assert screen.startswith("✗") and "Terminal (/Applications/Utilities/Terminal.app)" in screen
    assert "screenshots won't work" in screen and "Screen & System Audio Recording" in screen
    assert acc.startswith("✓") and "on for Terminal" in acc

    monkeypatch.setattr(cli, "check_permissions", lambda: None)
    cli.doctor(as_json=True)
    rows = {r["check"]: r for r in __import__("json").loads(capsys.readouterr().out)}
    assert rows["permissions"]["ok"] and "couldn't check" in rows["permissions"]["detail"]
    assert "Screen Recording" not in rows

    rows = cli.permission_rows({"screen": True, "accessibility": False}, native.blame([]))
    assert rows[0][1] and not rows[1][1] and "the app you run safaripilot from" in rows[1][2]
