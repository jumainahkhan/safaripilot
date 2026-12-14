"""Live smoke test against the real Safari (see live-test.sh)."""

import asyncio
import http.server
import os
import re
import sys
import tempfile
import threading
from pathlib import Path

os.environ.setdefault("SAFARIPILOT_CONFIG_DIR", tempfile.mkdtemp())  # allowlist: localhost only
os.environ.setdefault("SAFARIPILOT_STATE_DIR", tempfile.mkdtemp())

from safaripilot import server  # noqa: E402

FIXTURE = Path(__file__).parent.parent / "tests" / "fixture"


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=str(FIXTURE), **k)

    def log_message(self, *a):
        pass


def ref(text, pattern):
    for line in text.splitlines():
        if re.search(pattern, line) and (m := re.search(r"\[(r\d+)\]\s*$", line)):
            return m.group(1)
    raise SystemExit(f"no {pattern!r} in:\n{text}")


async def main():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://localhost:{srv.server_address[1]}"
    server.ask_site = lambda d, u="": "no"  # never grant anything from this script
    out = await server.new_tab(f"{base}/index.html")
    print(out[:600], "\n…")
    tab = server.S.current
    try:
        print(await server.click(ref(out, r'button "Show more"')))
        print(
            await server.fill_form(
                [
                    {"ref": ref(out, r'textbox "Name"'), "value": "Sam"},
                    {"ref": ref(out, r'combobox "Size"'), "value": "Large"},
                ]
            )
        )
        shot = await server.screenshot()
        print(shot[0])
        print(await server.click(ref(out, r'button "Order"')))
        print("\nLIVE TEST PASSED")
    finally:
        await server.close_tab(tab)


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
