"""safaripilot's command line. With no command (as Claude starts it), it runs the MCP server."""

import argparse
import asyncio
import json
import os
import shutil
import subprocess
import sys
import tomllib
from datetime import datetime
from pathlib import Path

from . import __version__
from .native import blame, check_permissions
from .safari import AUTOMATION_HELP, ENABLE_JS_HELP, Safari, SafariError, running
from .safety import (
    CONFIG_PATH,
    DEFAULT_TOML,
    grants,
    load_config,
    normalize_site,
    remove_grant,
    set_config_value,
    unknown_keys,
)

DESKTOP_CONFIG = Path("~/Library/Application Support/Claude/claude_desktop_config.json").expanduser()
NAME = "safaripilot"


def _command() -> list[str]:
    """How Claude should start safaripilot: the installed script if there is one."""
    exe = shutil.which("safaripilot")
    if exe:
        return [exe, "serve"]
    return [sys.executable, "-m", "safaripilot", "serve"]


def _yes(question: str, default: bool = True) -> bool:
    if not sys.stdin.isatty():
        return default
    hint = "[Y/n]" if default else "[y/N]"
    answer = input(f"{question} {hint} ").strip().lower()
    return default if not answer else answer.startswith("y")


# ---------- checks ----------


def check_js() -> tuple[bool, str]:
    """Can safaripilot run JavaScript in Safari? Uses the front tab, read-only."""
    if not running():
        return False, "Safari isn't running."
    s = Safari()

    async def probe():
        tabs = await s.tabs()
        front = [t for t in tabs if t.front and t.url.startswith("http")]
        if not front:
            return None
        t = front[0]
        return await s._run(["js", str(t.window), str(t.index), "1+1"])

    try:
        out = asyncio.run(probe())
    except SafariError as e:
        return False, str(e)
    if out is None:
        return True, "Safari answers, but no web page is open to test scripts in. Open one and run doctor again."
    return out.strip() == "2", "Safari runs scripts from safaripilot." if out.strip() == "2" else f"odd answer: {out}"


def permission_rows(perms: dict | None, b) -> list[tuple[str, bool, str]]:
    """doctor's Screen Recording and Accessibility rows. macOS grants them to the app that started
    safaripilot (b.app), not to Python, so the rows name that app. Neither is required."""
    if perms is None:
        return [("permissions", True, "couldn't check Screen Recording and Accessibility")]
    who = f"{b.app_name} ({b.app})" if b.app else "the app you run safaripilot from (your terminal, or Claude)"
    note = f" for {who}; Claude Desktop and each terminal app have their own switch"
    rows = []
    for key, label, pane, use in (
        ("screen", "Screen Recording", "Screen & System Audio Recording", "screenshots"),
        ("accessibility", "Accessibility", "Accessibility", "paste, native keys and native clicks"),
    ):
        if perms.get(key):
            rows.append((label, True, "on" + note))
        else:
            rows.append(
                (label, False, f"off{note}. Without it {use} won't work: System Settings → Privacy & Security → {pane}")
            )
    return rows


def doctor(as_json: bool = False) -> int:
    results: list[tuple[str, bool, str]] = []
    results.append(
        ("macOS", sys.platform == "darwin", "safaripilot needs macOS." if sys.platform != "darwin" else "ok")
    )
    try:
        cfg = load_config()
        extra = unknown_keys()
        msg = f"{CONFIG_PATH}" + (f" (unknown keys, maybe typos: {', '.join(extra)})" if extra else "")
        results.append(("config", not extra, msg))
    except (OSError, ValueError) as e:
        cfg = None
        results.append(("config", False, str(e)))
    results.append(("Safari running", running(), "ok" if running() else "Open Safari."))
    if running():
        ok, msg = check_js()
        results.append(("scripting", ok, msg))
    if cfg:
        sites = [*cfg.allowlist, *grants().keys()]
        results.append(("allowed sites", True, ", ".join(sites) or "none yet"))
        if cfg.read_only:
            results.append(("read-only", True, "on: Claude can look but not act"))
    if sys.platform == "darwin":
        results.extend(permission_rows(check_permissions(), blame()))
    code_ok = shutil.which("claude") is not None
    registered = False
    if code_ok:
        p = subprocess.run(["claude", "mcp", "get", NAME], capture_output=True, text=True)
        registered = p.returncode == 0
    results.append(
        (
            "Claude Code",
            registered,
            "connected"
            if registered
            else "not connected: run `safaripilot setup`"
            if code_ok
            else "claude not found (fine if you use Desktop)",
        )
    )
    if DESKTOP_CONFIG.exists():
        try:
            d = json.loads(DESKTOP_CONFIG.read_text())
            on = NAME in d.get("mcpServers", {})
        except ValueError:
            on = False
        results.append(("Claude Desktop", on, "connected" if on else "not connected: run `safaripilot setup`"))
    if as_json:
        print(json.dumps([{"check": c, "ok": ok, "detail": m} for c, ok, m in results], indent=1))
    else:
        for c, ok, m in results:
            print(f"{'✓' if ok else '✗'} {c:<15} {m}")
    hard = {"macOS", "config", "Safari running", "scripting"}
    return 0 if all(ok for c, ok, _ in results if c in hard) else 1


# ---------- setup ----------


def _profiles() -> list[str]:
    try:
        wins = asyncio.run(Safari().windows())
    except SafariError:
        return []
    names = []
    for w in wins:
        n = w.get("name", "")
        if " — " in n:
            p = n.split(" — ", 1)[0]
            if p not in names and p != "Private Browsing":
                names.append(p)
    return names


def setup(args) -> int:
    if sys.platform != "darwin":
        print("safaripilot needs macOS.")
        return 1
    if not CONFIG_PATH.exists():
        CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        CONFIG_PATH.write_text(DEFAULT_TOML)
        print(f"Wrote settings to {CONFIG_PATH}")

    if not running():
        subprocess.run(["open", "-a", "Safari"])
        print("Opening Safari…")
        import time

        time.sleep(3)

    ok, msg = check_js()
    if not ok:
        print("\n" + (msg if msg not in (ENABLE_JS_HELP, AUTOMATION_HELP) else msg))
        if "Allow JavaScript" in msg:
            print("\nOpening Safari settings for you. Turn the setting on, then run `safaripilot setup` again.")
            subprocess.run(["osascript", "-e", 'tell application "Safari" to activate'])
            subprocess.run(
                ["osascript", "-e", 'tell application "System Events" to keystroke "," using command down'],
                capture_output=True,
            )
        return 1
    print(f"✓ {msg}")

    profiles = _profiles()
    if profiles and sys.stdin.isatty():
        print("\nWhich Safari profile should Claude use? Its new tabs open in a window of that profile.")
        print("  0. Any window")
        for i, p in enumerate(profiles, 1):
            print(f"  {i}. {p}")
        choice = input("Number [0]: ").strip() or "0"
        if choice.isdigit() and 0 < int(choice) <= len(profiles):
            set_config_value("profile", profiles[int(choice) - 1])
            print(f"Claude will use your '{profiles[int(choice) - 1]}' profile.")

    if sys.stdin.isatty():
        sites = input("\nSites Claude may use, separated by spaces (more later with `safaripilot allow`): ").split()
        if sites:
            allow(sites, remove=False)

    cmd = _command()
    if shutil.which("claude") and (args.yes or _yes("\nConnect safaripilot to Claude Code?")):
        subprocess.run(["claude", "mcp", "remove", "--scope", "user", NAME], capture_output=True)
        p = subprocess.run(
            ["claude", "mcp", "add", "--scope", "user", NAME, "--", *cmd], capture_output=True, text=True
        )
        print("✓ Connected to Claude Code" if p.returncode == 0 else f"✗ Claude Code: {p.stderr.strip()}")
    if DESKTOP_CONFIG.parent.exists() and (args.yes or _yes("Connect safaripilot to Claude Desktop?")):
        d = json.loads(DESKTOP_CONFIG.read_text()) if DESKTOP_CONFIG.exists() else {}
        d.setdefault("mcpServers", {})[NAME] = {"command": cmd[0], "args": cmd[1:]}
        DESKTOP_CONFIG.write_text(json.dumps(d, indent=2))
        print("✓ Connected to Claude Desktop (restart it to load safaripilot)")
    print('\nDone. Ask Claude something like: "open example.com in Safari and tell me what\'s there".')
    return 0


def uninstall(args) -> int:
    if not args.yes and not _yes("Disconnect safaripilot from Claude Code and Claude Desktop?"):
        return 1
    if shutil.which("claude"):
        subprocess.run(["claude", "mcp", "remove", "--scope", "user", NAME], capture_output=True)
        print("Disconnected from Claude Code.")
    if DESKTOP_CONFIG.exists():
        d = json.loads(DESKTOP_CONFIG.read_text())
        if d.get("mcpServers", {}).pop(NAME, None) is not None:
            DESKTOP_CONFIG.write_text(json.dumps(d, indent=2))
            print("Disconnected from Claude Desktop.")
    if args.purge:
        cfg = load_config()
        for p in (CONFIG_PATH.parent, cfg.audit_path.parent):
            shutil.rmtree(p, ignore_errors=True)
        print("Deleted settings, grants and the log.")
    print(
        "To stop Safari running scripts from other apps, turn off Settings → Developer → "
        "'Allow JavaScript from Apple Events'."
    )
    return 0


# ---------- allow, config, log ----------


def allow(sites: list[str], remove: bool) -> int:
    cfg = load_config()
    if not CONFIG_PATH.exists():
        CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        CONFIG_PATH.write_text(DEFAULT_TOML)
    current = tomllib.loads(CONFIG_PATH.read_text()).get("allowlist", [])
    if not sites:
        g = grants()
        for s in current:
            print(s)
        for d, exp in g.items():
            until = "always" if exp is None else "until " + datetime.fromtimestamp(exp).strftime("%H:%M %b %d")
            print(f"{d}  ({until}, from a popup)")
        if not current and not g:
            print("No sites allowed yet.")
        return 0
    norm = [normalize_site(s) for s in sites]
    if remove:
        new = [s for s in current if normalize_site(s) not in norm]
        for d in norm:
            remove_grant(d)
        set_config_value("allowlist", new)
        print("Removed: " + ", ".join(norm))
    else:
        new = current + [d for d in norm if d and d not in [normalize_site(c) for c in current]]
        set_config_value("allowlist", new)
        print("Allowed: " + ", ".join(norm))
    del cfg
    return 0


def config_cmd(args) -> int:
    if args.action == "path":
        print(CONFIG_PATH)
    elif args.action == "edit":
        if not CONFIG_PATH.exists():
            CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
            CONFIG_PATH.write_text(DEFAULT_TOML)
        subprocess.run([os.environ.get("EDITOR", "nano"), str(CONFIG_PATH)])
        try:
            load_config()
        except ValueError as e:
            print(f"✗ {e}")
            return 1
    elif args.action == "get":
        cfg = load_config()
        d = {k: getattr(cfg, k) for k in cfg.__dataclass_fields__}
        print(json.dumps(d.get(args.key) if args.key else d, indent=1))
    elif args.action == "set":
        if not args.key or args.value is None:
            print("usage: safaripilot config set KEY VALUE")
            return 2
        v: object = args.value
        if v in ("true", "false"):
            v = v == "true"
        elif args.key == "allowlist":
            v = [s.strip() for s in args.value.split(",") if s.strip()]
        elif args.key == "upload_dirs":
            v = [str(Path(s.strip()).expanduser().resolve()) for s in args.value.split(",") if s.strip()]
        set_config_value(args.key, v)
        load_config()
        print(f"{args.key} = {json.dumps(v)}")
    return 0


def log(n: int, errors: bool) -> int:
    path = load_config().audit_path
    if not path.exists():
        print("Nothing logged yet.")
        return 0
    lines = path.read_text().splitlines()
    recs = [json.loads(x) for x in lines if x.strip()]
    if errors:
        recs = [r for r in recs if not r.get("ok")]
    for r in recs[-n:]:
        ts = r["ts"][11:19]
        args = " ".join(f"{k}={json.dumps(v)}" for k, v in r.get("args", {}).items() if v not in (None, False, ""))
        mark = "✓" if r.get("ok") else "✗"
        print(
            f"{ts} {mark} {r['tool']:<13} {args[:100]}" + (f"\n           {r['error'][:200]}" if r.get("error") else "")
        )
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(prog="safaripilot", description="Let Claude use your Safari, on sites you allow.")
    parser.add_argument("--version", action="version", version=f"safaripilot {__version__}")
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("serve", help="run the MCP server (what Claude starts)")
    p = sub.add_parser("setup", help="set everything up")
    p.add_argument("--yes", action="store_true")
    p = sub.add_parser("allow", help="allow sites, or list them")
    p.add_argument("sites", nargs="*")
    p.add_argument("--remove", action="store_true")
    p = sub.add_parser("doctor", help="check your setup")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("config", help="show or change settings")
    p.add_argument("action", choices=["path", "get", "set", "edit"])
    p.add_argument("key", nargs="?")
    p.add_argument("value", nargs="?")
    p = sub.add_parser("log", help="what Claude did lately")
    p.add_argument("-n", type=int, default=50)
    p.add_argument("--errors", action="store_true")
    p = sub.add_parser("uninstall", help="undo setup")
    p.add_argument("--yes", action="store_true")
    p.add_argument("--purge", action="store_true", help="also delete settings and the log")
    args = parser.parse_args()

    if args.cmd in (None, "serve"):
        if args.cmd is None and sys.stdin.isatty():
            parser.print_help()
            return
        from .server import serve

        serve()
        return
    try:
        code = {
            "setup": lambda: setup(args),
            "allow": lambda: allow(args.sites, args.remove),
            "doctor": lambda: doctor(args.json),
            "config": lambda: config_cmd(args),
            "log": lambda: log(args.n, args.errors),
            "uninstall": lambda: uninstall(args),
        }[args.cmd]()
    except (ValueError, OSError) as e:
        print(f"✗ {e}")
        code = 1
    sys.exit(code)
