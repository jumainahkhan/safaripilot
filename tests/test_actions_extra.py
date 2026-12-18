"""Coordinate actions, wheel scrolling, run_js, paste, native keys and screenshots, against the harness."""

import re
import sys

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from safaripilot import native, safari, safety, server


def ref(outline: str, pattern: str) -> str:
    for line in outline.splitlines():
        if re.search(pattern, line):
            m = re.search(r"\[((?:f\d+:)?r\d+)\]\s*$", line)
            if m:
                return m.group(1)
    raise AssertionError(f"no line matching {pattern!r} in:\n{outline}")


async def js(code: str):
    """run_js's result, parsed."""
    import json

    out = await server.run_js(code)
    if "<page-content untrusted>\nundefined\n" in out:
        return None
    return json.loads(out.split("<page-content untrusted>\n", 1)[1].split("\n</page-content>", 1)[0])


async def box(selector: str) -> dict:
    return await js(
        f"const r = document.querySelector({selector!r}).getBoundingClientRect();"
        "return {x: r.left, y: r.top, w: r.width, h: r.height}"
    )


# ---------- coordinates ----------


async def test_click_at_canvas_pixel(browser, site):
    await server.new_tab(f"{site}/canvas.html")
    b = await box("#paint")
    r = await server.click_at(b["x"] + 50, b["y"] + 20)
    assert "canvas click 50,20" in r and 'canvas ""' in r
    r = await server.click(x=b["x"] + 7, y=b["y"] + 9)  # click's own fallback
    assert "canvas click 7,9" in r


async def test_click_at_validates_points(browser, site):
    await server.new_tab(f"{site}/canvas.html")
    with pytest.raises(ToolError, match="0 or more"):
        await server.click_at(-1, 5)
    with pytest.raises(ToolError, match="outside the page's viewport"):
        await server.click_at(5000, 5000)


async def test_type_at_and_hover_at(browser, site):
    await server.new_tab(f"{site}/canvas.html")
    await js("document.getElementById('free').scrollIntoView({block: 'center'})")
    b = await box("#free")
    r = await server.type_at(b["x"] + 5, b["y"] + 5, "typed by point")
    assert 'textbox "Free field"' in r
    assert await js("document.getElementById('free').value") == "typed by point"
    await js("window.scrollTo(0, 0)")
    b = await box("#hoverme")
    r = await server.hover(x=b["x"] + 3, y=b["y"] + 3)
    assert "Tooltip shown" in r
    with pytest.raises(ToolError, match="Pass a ref, or x and y"):
        await server.hover()


async def test_type_at_on_something_that_isnt_a_field(browser, site):
    await server.new_tab(f"{site}/canvas.html")
    b = await box("#paint")
    with pytest.raises(ToolError, match="isn't a text field"):
        await server.type_at(b["x"] + 5, b["y"] + 5, "x")


async def test_native_click_converts_to_screen_points(browser, site):
    await server.new_tab(f"{site}/canvas.html")
    r = await server.click_at(10, 20, native=True)
    assert "with the real mouse" in r
    call = browser.native.calls[-1]
    rect = await server.page(server.Tab(100, 1, "", ""), "rect", {})
    sx, sy = native.screen_point(rect, 10, 20)
    assert call == ("click", sx, sy, "left", 1)
    browser.native.fail = "execution error: not allowed to control the mouse (Accessibility is off)"
    with pytest.raises(ToolError, match="Accessibility"):
        await server.click_at(10, 20, native=True, double=True)


def test_screen_point_handles_zoom_and_toolbar():
    r = {"outerW": 1200, "innerW": 1200, "outerH": 900, "innerH": 800, "screenX": 100, "screenY": 50}
    assert native.screen_point(r, 10, 20) == (110, 170)
    zoomed = {**r, "innerW": 960, "innerH": 640}  # 125% page zoom: fewer, bigger CSS pixels
    assert native.screen_point(zoomed, 10, 20) == (112.5, 175)


# ---------- scrolling ----------


async def test_wheel_scroll_pans_a_virtualized_canvas(browser, site):
    out = await server.new_tab(f"{site}/canvas.html")
    assert "Step 1" in out and "Step 9" not in out
    r = await server.scroll(ref=ref(out, r'button "Step 2"'), dy=2000)
    assert "the page handled them" in r
    assert "Step 9" in r  # new nodes rendered after panning
    assert await js("window.scrollY") == 0  # the window didn't move
    assert await js("document.getElementById('log').textContent") == "pan -2000"


async def test_wheel_scroll_at_a_point(browser, site):
    await server.new_tab(f"{site}/canvas.html")
    b = await box("#pane")
    r = await server.scroll(x=b["x"] + 400, y=b["y"] + 10, dy=300)
    assert "the page handled them" in r
    assert await js("document.getElementById('log').textContent") == "pan -300"


async def test_auto_mode_scrolls_the_box_under_the_pointer(browser, site):
    await server.new_tab(f"{site}/canvas.html")
    b = await box("#list")
    r = await server.scroll(x=b["x"] + 20, y=b["y"] + 20, dy=250)
    assert "then scrolled" in r
    assert await js("document.getElementById('list').scrollTop") == 250
    assert await js("window.scrollY") == 0


async def test_scroll_modes_scrolltop_and_wheel(browser, site):
    out = await server.new_tab(f"{site}/canvas.html")
    step = ref(out, r'button "Step 1"')
    await server.scroll(ref=step, dy=500, mode="scrollTop")  # a node isn't scrollable: nothing happens
    assert await js("document.getElementById('log').textContent") == "pan 0"
    await server.scroll(ref=step, dy=300, mode="wheel")
    assert await js("document.getElementById('log').textContent") == "pan -300"


async def test_window_scroll_is_unchanged(browser, site):
    await server.new_tab(f"{site}/canvas.html")
    r = await server.scroll(dy=400)
    assert r.startswith("Scrolled to y=400")
    r = await server.scroll(to="top")
    assert r.startswith("Scrolled to y=0")


# ---------- run_js ----------


async def test_run_js_expressions_bodies_and_await(browser, site):
    await server.new_tab(f"{site}/index.html")
    assert await js("document.title") == "Fixture shop"
    assert await js("document.title;  ") == "Fixture shop"
    assert await js("const a = 2; return a * 21") == 42
    assert await js("await new Promise((r) => setTimeout(() => r({ok: [1, 2]}), 200))") == {"ok": [1, 2]}
    assert "undefined" in await server.run_js("void 0")
    assert await js("({m: new Map([[1, 2]]), s: new Set([3]), f() {}, big: 10n})") == {
        "m": {"[Map]": [[1, 2]]},
        "s": [3],
        "f": "[function f]",
        "big": "10n",
    }


async def test_run_js_elements_come_back_with_refs(browser, site):
    await server.new_tab(f"{site}/index.html")
    h = await js("document.querySelector('h1')")
    m = re.fullmatch(r'<heading "Order a pizza" \[(r\d+)\]>', h)
    assert m
    assert await js(f"$ref({m.group(1)!r}).tagName") == "H1"
    more = re.search(r"\[(r\d+)\]", await js("document.getElementById('more')")).group(1)
    assert "Thanks for clicking" in await server.click(more)


async def test_run_js_errors(browser, site):
    await server.new_tab(f"{site}/index.html")
    with pytest.raises(ToolError, match="The script threw: TypeError: nope"):
        await server.run_js("throw new TypeError('nope')")
    with pytest.raises(ToolError, match="The script threw: Error: late"):
        await server.run_js("await new Promise((_, no) => setTimeout(() => no(new Error('late')), 50))")
    with pytest.raises(ToolError, match="SyntaxError"):
        await server.run_js("this is not ( javascript")
    with pytest.raises(ToolError, match="still running"):
        await server.run_js("new Promise(() => {})", timeout=0.5)


async def test_run_js_result_size_and_read_only(browser, site):
    await server.new_tab(f"{site}/index.html")
    out = await server.run_js("'x'.repeat(5000)", max_chars=1000)
    assert "cut at 1000 of 5002 characters" in out
    safety.set_config_value("read_only", True)
    with pytest.raises(ToolError, match="Read-only"):
        await server.run_js("1")


async def test_run_js_navigation_to_unallowed_site_goes_back(browser, site):
    await server.new_tab(f"{site}/index.html")
    with pytest.raises(ToolError, match="isn't allowed"):
        await server.run_js(
            "location.href = document.querySelector('a[href*=\"127.0.0.1\"]').href;"
            " await new Promise(r => setTimeout(r, 1500)); return 1"
        )


# ---------- paste and keys ----------


async def test_paste_into_contenteditable_by_ref(browser, site):
    out = await server.new_tab(f"{site}/index.html")
    text = "@{triggerBody()?['text']} and [1, 2, 3]"
    r = await server.paste(text, ref=ref(out, r'textbox "Rich"'))
    assert f"Pasted {len(text)} characters into textbox" in r
    assert ("paste", text) in browser.native.calls
    assert text in await js("document.querySelector('[contenteditable]').textContent")


async def test_paste_into_focused_field_and_failures(browser, site):
    out = await server.new_tab(f"{site}/index.html")
    with pytest.raises(ToolError, match="Nothing has focus"):
        await server.paste("x")
    await server.click(ref(out, r'textbox "Notes"'))
    await server.paste("line one\nline two")
    assert await js("document.querySelector('textarea').value") == "line one\nline two"
    browser.native.fail = "System Events got an error: osascript is not allowed to send keystrokes. (1002)"
    with pytest.raises(ToolError, match="Accessibility"):
        await server.paste("again")


async def test_press_key_text_types_native_keystrokes(browser, site):
    await server.new_tab(f"{site}/index.html")
    r = await server.press_key(text='a"b\\\n')
    assert r.startswith("Typed 5 characters (native)")
    script = browser.native.calls[-1][1]
    assert 'keystroke "a"' in script and 'keystroke "\\""' in script and 'keystroke "\\\\"' in script
    assert "key code 36" in script and 'tell application "Safari" to activate' in script
    r = await server.press_key("ArrowDown", text="Se")
    assert r.startswith("Pressed ArrowDown and typed 2 characters (native)")
    assert "key code 125" in browser.native.calls[-2][1]
    with pytest.raises(ToolError, match="Pass keys"):
        await server.press_key()
    # The simulated path is unchanged.
    r = await server.press_key("Tab")
    assert r.startswith("Pressed Tab.") and len([c for c in browser.native.calls if c[0] == "applescript"]) == 3


async def test_press_key_native_needs_accessibility(browser, site):
    await server.new_tab(f"{site}/index.html")
    browser.native.fail = "System Events got an error: osascript is not allowed to send keystrokes. (1002)"
    with pytest.raises(ToolError, match="Privacy & Security → Accessibility"):
        await server.press_key("Enter", native=True)


# ---------- screenshots ----------


async def fake_capture(browser, tmp_path, monkeypatch):
    """Capture with the harness's snapshot (a real image of the page) instead of screencapture."""
    seen = {}

    async def shot(window, crop, max_size):
        path = tmp_path / "shot.png"
        await browser.call(op="snapshot", tab=browser.current, path=str(path))
        data = path.read_bytes()
        w, h = safari.png_size(data)
        seen["png"] = (w, h)
        seen["box"] = crop(w, h)
        return data

    monkeypatch.setattr(server.S.safari, "screenshot", shot)
    return seen


async def test_screenshot_reports_viewport_and_scale(browser, site, tmp_path, monkeypatch):
    seen = await fake_capture(browser, tmp_path, monkeypatch)
    await server.new_tab(f"{site}/index.html")
    note, img = await server.screenshot()
    assert img.data[:4] == b"\x89PNG"
    w, h = seen["png"]
    assert f"({w}x{h})" in note
    assert "Viewport 1200x800 CSS pixels" in note
    assert f"1 image pixel = {1200 / w:.3f} CSS pixels" in note


def png_pixels(data: bytes) -> tuple[int, int, int, list[bytearray]]:
    """(width, height, bytes per pixel, rows) of a non-interlaced 8-bit RGB or RGBA PNG."""
    import struct
    import zlib

    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    pos, idat = 8, b""
    while pos < len(data):
        n, kind = struct.unpack(">I4s", data[pos : pos + 8])
        chunk = data[pos + 8 : pos + 8 + n]
        if kind == b"IHDR":
            w, h, depth, color, _, _, interlace = struct.unpack(">IIBBBBB", chunk)
            assert depth == 8 and interlace == 0
            bpp = {2: 3, 6: 4}[color]
        elif kind == b"IDAT":
            idat += chunk
        pos += 12 + n
    raw, stride, rows = zlib.decompress(idat), w * bpp, []
    prev = bytearray(stride)
    for y in range(h):
        f, line = raw[y * (stride + 1)], bytearray(raw[y * (stride + 1) + 1 : (y + 1) * (stride + 1)])
        for i in range(stride):
            a = line[i - bpp] if i >= bpp else 0
            b, c = prev[i], (prev[i - bpp] if i >= bpp else 0)
            if f == 1:
                line[i] = (line[i] + a) & 255
            elif f == 2:
                line[i] = (line[i] + b) & 255
            elif f == 3:
                line[i] = (line[i] + (a + b) // 2) & 255
            elif f == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[i] = (line[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        rows.append(line)
        prev = line
    return w, h, bpp, rows


def with_toolbar(data: bytes, rows: int) -> bytes:
    """The PNG with rows of transparent black added on top, without decoding it: rows of zeros are what
    PNG's filters take as the row above the first, so the old rows still decode the same."""
    import struct
    import zlib

    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    pos, idat, ihdr = 8, b"", b""
    while pos < len(data):
        n, kind = struct.unpack(">I4s", data[pos : pos + 8])
        if kind == b"IHDR":
            ihdr = data[pos + 8 : pos + 8 + n]
        elif kind == b"IDAT":
            idat += data[pos + 8 : pos + 8 + n]
        pos += 12 + n
    w, h = struct.unpack(">II", ihdr[:8])
    bpp = {2: 3, 6: 4}[ihdr[9]]
    raw = bytes(rows * (w * bpp + 1)) + zlib.decompress(idat)
    head = struct.pack(">II", w, h + rows) + ihdr[8:]
    return data[:8] + chunk(b"IHDR", head) + chunk(b"IDAT", zlib.compress(raw, 1)) + chunk(b"IEND", b"")


PINK = (255, 0, 170)
TOOLBAR = 70  # CSS pixels of Safari's toolbar above the page


async def window_capture(browser, tmp_path, monkeypatch):
    """Make screencapture return what it does for a Safari window: a toolbar strip above the page. The
    page is the harness's real snapshot, taken when screencapture would run; the rest of the pipeline (crop
    box, AppKit crop) is the real one. The harness's window reports outerWidth 0, so give the page a
    window size like Safari's."""
    await js(
        f"for (const [k, v] of [['outerWidth', innerWidth], ['outerHeight', innerHeight + {TOOLBAR}]])"
        " Object.defineProperty(window, k, {get: () => v, configurable: true})"
    )
    window_png = tmp_path / "window.png"
    fake = tmp_path / "screencapture"
    fake.write_text(f'#!/bin/sh\nfor last; do :; done\ncp "{window_png}" "$last"\n')
    fake.chmod(0o755)
    monkeypatch.setattr(safari, "SCREENCAPTURE", str(fake))
    real = server.S.safari.screenshot

    async def shot(window, crop, max_size):
        snap = tmp_path / "snap.png"
        size = await browser.call(op="snapshot", tab=browser.current, path=str(snap))
        window_png.write_bytes(with_toolbar(snap.read_bytes(), round(TOOLBAR * size["width"] / 1200)))
        return await real(window, crop, max_size)

    monkeypatch.setattr(server.S.safari, "screenshot", shot)
    return float(await js("devicePixelRatio"))  # image pixels per CSS pixel


def all_pink(data: bytes, css_w: int, css_h: int, scale: float):
    """The cropped image is exactly the pink box: the right size, and pink from edge to edge."""
    w, h, bpp, rows = png_pixels(data)
    assert abs(w - css_w * scale) <= 2 and abs(h - css_h * scale) <= 2, (w, h)
    off = [
        (x, y)
        for y in range(1, h - 1)
        for x in range(1, w - 1)
        if any(abs(rows[y][x * bpp + i] - PINK[i]) > 8 for i in range(3))
    ]
    assert not off, f"{len(off)} of {w * h} pixels aren't the element's, first at {off[0]}"


async def test_screenshot_ref_inside_frames(browser, site, tmp_path, monkeypatch):
    """The crop is the element itself (checked by colour), on the page and in both kinds of frames."""
    safety.set_config_value("allowlist", ["localhost", "127.0.0.1"])
    out = await server.new_tab(f"{site}/frames.html")

    def paint(el, height=60):
        return (
            f"Object.assign({el}.style, {{background: 'rgb(255,0,170)', color: 'rgb(255,0,170)', border: '0',"
            f" borderRadius: '0', width: '160px', height: '{height}px', padding: '0', boxShadow: 'none'}}); 1"
        )

    await js(paint("document.querySelector('h1')", 40))  # 40px: clear of the frames, 60px down
    await server.run_js(paint("document.querySelector('button')"), frame="f1")
    res = await browser.call(
        op="frame_js", tab=browser.current, url="xframe", code=safari.PAGE_JS + '("state",{},"test")'
    )
    assert res["results"]
    res = await browser.call(
        op="frame_js", tab=browser.current, url="xframe", code=paint("document.getElementById('sign')")
    )
    assert res["results"]
    out = await server.read_page()
    scale = await window_capture(browser, tmp_path, monkeypatch)

    heading = re.search(r"\[(r\d+)\]", await server.run_js("document.querySelector('h1')")).group(1)
    for target, height in (
        (heading, 40),
        (ref(out, r'button "Add an action"'), 60),
        (ref(out, r'button "Sign in"'), 60),
    ):
        note, img = await server.screenshot(ref=target)
        all_pink(img.data, 160, height, scale)
        assert "top-left is at" in note

    # The whole page: the toolbar is cut off, the page's top-left pixel is the heading's margin (white).
    _, img = await server.screenshot()
    w, h, bpp, rows = png_pixels(img.data)
    assert abs(w / h - 1200 / 800) < 0.01
    assert tuple(rows[0][:3]) == (255, 255, 255)  # not the toolbar's black


async def test_screenshot_permission_errors_name_the_app(browser, site, monkeypatch, tmp_path):
    await server.new_tab(f"{site}/index.html")
    chain = ["/opt/homebrew/bin/python3.12", "/bin/zsh", "/Applications/Utilities/Terminal.app/Contents/MacOS/Terminal"]
    monkeypatch.setattr(native, "process_chain", lambda pid=None, table=None: chain)
    # screencapture fails (here /usr/bin/false stands in for it, so no real capture is attempted).
    monkeypatch.setattr(safari, "SCREENCAPTURE", "/usr/bin/false")
    with pytest.raises(ToolError) as e:
        await server.screenshot()
    msg = str(e.value)
    assert "Terminal (/Applications/Utilities/Terminal.app)" in msg
    assert "/usr/sbin/screencapture" in msg and "Screen & System Audio Recording" in msg
    assert sys.executable in msg  # the Python that starts the capture
    # macOS says it's off but the capture works anyway: the image comes back, with a warning.
    await fake_capture(browser, tmp_path, monkeypatch)
    browser.native.capture_ok = False
    note, img = await server.screenshot()
    assert img.data[:4] == b"\x89PNG"
    assert "Warning: macOS says Screen Recording is off for Terminal" in note


# ---------- regressions from the review ----------


async def test_type_at_on_a_link_to_a_blocked_site_never_clicks_it(browser, site, no_popups):
    """type_at clicks first; on a link to a site that isn't allowed it must refuse before the click."""
    import asyncio

    await server.new_tab(f"{site}/index.html")
    b = await box('a[href*="127.0.0.1"]')
    with pytest.raises(ToolError, match="127.0.0.1") as e:
        await server.type_at(b["x"] + 3, b["y"] + 3, "hi")
    assert "went back" not in str(e.value)  # refused up front, not undone afterwards
    await asyncio.sleep(0.8)
    url = (await browser.call(op="url", tab=browser.current))["url"]
    assert url == f"{site}/index.html"


async def test_native_input_raises_the_tabs_window_first(browser, site):
    """Real clicks, keys and Command-V go to the frontmost window, so each first raises the tab's own."""
    out = await server.new_tab(f"{site}/index.html")
    tab = (await server.resolve(None)).id
    await server.new_tab(f"{site}/page2.html")  # another tab is now current
    calls = browser.native.calls

    await server.click_at(10, 20, native=True, tab_id=tab)
    assert calls[-2:] == [("front", 100, 1), calls[-1]] and calls[-1][0] == "click"
    await server.press_key("Enter", native=True, tab_id=tab)
    assert calls[-2][0] == "front" and calls[-1][0] == "applescript"
    await server.paste("hello", ref=ref(out, r'textbox "Notes"'), tab_id=tab)
    assert calls[-2] == ("front", 100, 1) and calls[-1] == ("paste", "hello")
    assert browser.current == 1


async def test_front_raises_the_window_and_activates_safari():
    sent = []

    async def runner(args, timeout=30):
        sent.append(args)
        return "{}"

    await safari.Safari(token="t", runner=runner).front(7, 2)
    assert sent == [["front", "7", "2"]]
    branch = safari.JXA.split("cmd === 'front'", 1)[1].split("if (cmd ===", 1)[0]
    assert "w.currentTab" in branch and "w.index = 1" in branch and "s.activate()" in branch


async def test_simulated_keys_reach_the_focused_element_in_frames_and_shadow_roots(browser, site):
    """press_key goes to the element that has focus, not the iframe or shadow host around it."""
    await server.new_tab(f"{site}/keys.html")
    await js("document.getElementById('kf').contentDocument.getElementById('q').focus()")
    r = await server.press_key("ArrowDown")
    assert 'textbox "Search"' in r
    assert await js("document.getElementById('kf').contentDocument.getElementById('log').textContent") == (
        "frame got ArrowDown"
    )
    r = await server.press_key("Tab")  # moves focus among the frame's own controls
    assert 'textbox "Second"' in r
    await js("document.getElementById('host').shadowRoot.getElementById('si').focus()")
    await server.press_key("a")
    assert await js("document.getElementById('slog').textContent") == "shadow got a"


async def test_run_js_in_a_frame_sees_the_frames_own_globals(browser, site):
    out = await server.new_tab(f"{site}/keys.html")
    assert "[f1]" in out

    async def frame_js(code):
        import json

        res = await server.run_js(code, frame="f1")
        return json.loads(res.split("<page-content untrusted>\n", 1)[1].split("\n</page-content>", 1)[0])

    assert (await frame_js("location.href")).endswith("/keys-frame.html")
    assert (await frame_js("document.location.href")).endswith("/keys-frame.html")
    assert await frame_js("self === window && globalThis === window") is True
    assert await frame_js("frameMark") == "inside the frame"
    assert await frame_js("const n = document.querySelectorAll('input').length; return n") == 2
    with pytest.raises(ToolError, match="SyntaxError"):
        await server.run_js("return (", frame="f1")


async def test_run_js_in_a_frame_that_forbids_eval_still_gets_its_location(browser, site):
    out = await server.new_tab(f"{site}/keys.html")
    assert "[f2]" in out
    r = await server.run_js("[location.pathname, self.frameMark, document.getElementById('t').textContent]", frame="f2")
    assert '["/csp-frame.html","strict","Strict"]' in r
    # The documented limit: compiled in the top page, a bare name the frame defines isn't found.
    with pytest.raises(ToolError, match="ReferenceError"):
        await server.run_js("frameMark", frame="f2")


async def test_scroll_containers_get_a_ref(browser, site):
    out = await server.new_tab(f"{site}/scroll.html")
    lines = out.splitlines()
    i = next(n for n, line in enumerate(lines) if re.fullmatch(r'scrollable "Items" \[r\d+\]', line))
    assert lines[i + 1] == "  text: Item 1" and lines[i + 6] == "  text: Item 6"
    assert any(re.fullmatch(r"scrollable \[r\d+\]", line) for line in lines)  # the unlabelled strip
    assert "text: Clipped text" in out and "text: Fits in its box" in out
    assert out.count("scrollable") == 2  # not overflow:hidden, nor a box whose content fits, nor the page
    r = await server.scroll(ref=ref(out, r'scrollable "Items"'), dy=60)
    assert "Items" in r
    assert await js("document.getElementById('list').scrollTop") == 60
    assert await js("scrollY") == 0
    assert re.search(r'scrollable "Items" \[r\d+\]', await server.read_page(filter="interactive"))
