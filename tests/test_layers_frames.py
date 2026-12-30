"""Outline coverage: overlay layers, aria-hidden but visible content, shadow DOM, clickables, frames."""

import re

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from safaripilot import safety, server
from safaripilot.safari import PAGE_JS


def ref(outline: str, pattern: str) -> str:
    for line in outline.splitlines():
        if re.search(pattern, line):
            m = re.search(r"\[((?:f\d+:)?r\d+)\]\s*$", line)
            if m:
                return m.group(1)
    raise AssertionError(f"no line matching {pattern!r} in:\n{outline}")


def body(out: str) -> list[str]:
    return out.split("<page-content untrusted>\n", 1)[1].split("\n</page-content>", 1)[0].splitlines()


# ---------- layers and aria-hidden ----------


async def test_layers_come_first_and_aria_hidden_app_is_listed(browser, site):
    out = await server.new_tab(f"{site}/portal.html")
    lines = body(out)
    assert lines[0] == "layers:"
    assert lines[1] == '  dialog "Choose an operation" (modal):'
    assert re.search(r'^    searchbox "Search connectors and actions" \[r\d+\]$', out, re.M)
    assert re.search(r'^      option "Send an email \(V2\)" \[r\d+\]$', out, re.M)
    assert '  menu "More":' in lines
    assert re.search(r'menuitem "Rename" \[r\d+\]', out)
    page_at = lines.index("page:")
    assert page_at > lines.index('  menu "More":')
    # The app behind the modal is aria-hidden, but on screen: it's listed, with refs.
    assert re.search(r'^    button "\+ New step" \[r\d+\]$', out, re.M)
    # Not listed: opacity 0, display:none layers, empty layers, icon-font glyphs.
    assert "Invisible button" not in out and "Invisible text" not in out
    assert "Visible again" in out and "Parked slide" not in out
    assert "Ghost" not in out and "Hidden dialog" not in out
    assert "" not in out
    assert out.count("layer") == 1  # only "layers:"; no header for the empty .ms-Layer


async def test_aria_hidden_controls_are_clickable(browser, site):
    out = await server.new_tab(f"{site}/portal.html")
    r = await server.click(ref(out, r'button "\+ New step"'))
    assert "step added" in r
    r = await server.click(ref(out, r'option "Send an email'))
    assert "picked email" in r


async def test_cursor_pointer_div_is_clickable(browser, site):
    out = await server.new_tab(f"{site}/portal.html")
    r = await server.click(ref(out, r'clickable "Manually trigger a flow"'))
    assert "trigger chosen" in r


async def test_open_shadow_root_controls(browser, site):
    out = await server.new_tab(f"{site}/portal.html")
    assert "Card in shadow DOM" in out
    r = await server.click(ref(out, r'button "Shadow save"'))
    assert "saved from shadow" in r


async def test_include_hidden_layers_false_is_the_strict_tree(browser, site):
    await server.new_tab(f"{site}/portal.html")
    out = await server.read_page(include_hidden_layers=False)
    assert "Choose an operation" in out
    assert "New step" not in out and "Manually trigger" not in out


async def test_find_searches_layers(browser, site):
    await server.new_tab(f"{site}/portal.html")
    f = await server.find("email")
    assert re.search(r'option "Send an email \(V2\)" \[r\d+\]', f)
    assert "New step" not in f
    assert "page:" not in f  # empty sections are dropped


async def test_click_by_text_prefers_layers(browser, site):
    await server.new_tab(f"{site}/portal.html")
    r = await server.click(text="send an email")
    assert 'Clicked option "Send an email (V2)"' in r and "picked email" in r
    with pytest.raises(ToolError, match="No control"):
        await server.click(text="no such thing")
    with pytest.raises(ToolError, match="Pass a ref"):
        await server.click()


# ---------- read_page options ----------


async def test_read_page_filter_interactive(browser, site):
    await server.new_tab(f"{site}/portal.html")
    out = await server.read_page(filter="interactive")
    assert re.search(r'button "\+ New step" \[r\d+\]', out)
    assert "heading" not in out and "text:" not in out
    assert "layers:" in out


async def test_read_page_max_chars_and_ref(browser, site):
    out = await server.new_tab(f"{site}/portal.html")
    cut = await server.read_page(max_chars=200)
    assert "cut at max_chars=200" in cut
    assert len(body(cut + "\n</page-content>")) < len(body(out))
    with pytest.raises(ToolError, match="at least 100"):
        await server.read_page(max_chars=10)
    sub = await server.read_page(ref=ref(out, r"searchbox"))
    assert "searchbox" in sub and "layers:" not in sub


async def test_index_page_outline_is_unchanged(browser, site):
    out = await server.new_tab(f"{site}/index.html")
    assert "layers:" not in out and "page:" not in out
    assert re.search(r'clickable "A div button" \[r\d+\]', out)


# ---------- frames ----------


async def test_same_origin_frame_is_read_and_acted_on(browser, site):
    out = await server.new_tab(f"{site}/frames.html")
    assert 'iframe "Designer" [f1]:' in out
    r = await server.click(ref(out, r'button "Add an action"'))
    assert "action added" in r
    await server.type_(ref(out, r'textbox "Flow name"'), "My flow")
    assert 'value="My flow"' in await server.read_page()


async def test_cross_origin_frame_not_allowed(browser, site):
    out = await server.new_tab(f"{site}/frames.html")
    assert re.search(r"iframe \"Connector\" \[f2\] \(another site's frame on 127.0.0.1, which isn't allowed\)", out)
    with pytest.raises(ToolError, match="isn't allowed"):
        await server.click("f2:r1")


async def test_cross_origin_frame_without_agent_says_so(browser, site):
    safety.set_config_value("allowlist", ["localhost", "127.0.0.1"])
    out = await server.new_tab(f"{site}/frames.html")
    assert "Safari can't run scripts in it" in out
    with pytest.raises(ToolError, match="didn't answer.*native=true"):
        await server.click("f2:r1")


async def install_agent(browser):
    res = await browser.call(op="frame_js", tab=browser.current, url="xframe", code=PAGE_JS + '("state", {}, "test")')
    assert res["results"] and '"ok":true' in res["results"][0]


async def test_cross_origin_frame_through_the_relay(browser, site):
    safety.set_config_value("allowlist", ["localhost", "127.0.0.1"])
    await server.new_tab(f"{site}/frames.html")
    await install_agent(browser)
    out = await server.read_page()
    assert 'iframe "Connector" [f2] (another site\'s frame):' in out
    assert re.search(r'^  button "Sign in" \[f2:r\d+\]$', out, re.M)
    r = await server.click(ref(out, r'button "Sign in"'))
    assert 'Clicked button "Sign in"' in r and "signed in" in r
    await server.type_(ref(out, r'textbox "Email"'), "sam@example.com")
    assert 'textbox "Email" value="sam@example.com"' in await server.read_page()
    f = await server.find("Sign")
    assert re.search(r'button "Sign in" \[f2:r\d+\]', f)
    sub = await server.read_page(ref=ref(out, r'textbox "Email"'))
    assert re.search(r'textbox "Email" .*\[f2:r\d+\]', sub)


async def test_relay_refuses_wrong_token_and_frame_navigating_away(browser, site):
    safety.set_config_value("allowlist", ["localhost", "127.0.0.1"])
    await server.new_tab(f"{site}/frames.html")
    await install_agent(browser)
    # The page itself (or anyone) posting a request without the session's token gets nothing done.
    await browser.call(
        op="js",
        tab=browser.current,
        code="document.getElementById('other').contentWindow.postMessage({sp:'safaripilot',kind:'req',id:'x',"
        "token:'nope',cmd:'click',args:{ref:'r1'}}, '*'); 'ok'",
    )
    out = await server.read_page()
    assert "signed out" in out
    # Once 127.0.0.1 isn't allowed any more, the frame's content isn't read.
    safety.set_config_value("allowlist", ["localhost"])
    out = await server.read_page()
    assert "Sign in" not in out and "which isn't allowed" in out


async def test_click_at_inside_frames(browser, site):
    safety.set_config_value("allowlist", ["localhost", "127.0.0.1"])
    await server.new_tab(f"{site}/frames.html")
    # Same-origin frame: find the button's spot with run_js, then click there.
    pos = await server.run_js(
        "const f = document.getElementById('same'), r = f.getBoundingClientRect();"
        "const b = f.contentDocument.querySelector('button').getBoundingClientRect();"
        "return [r.left + f.clientLeft + b.left + 5, r.top + f.clientTop + b.top + 5]"
    )
    x, y = (float(v) for v in re.search(r"\[([\d.]+),([\d.]+)\]", pos).groups())
    r = await server.click_at(x, y)
    assert 'button "Add an action"' in r and "action added" in r
    # Another site's frame: without the agent there, it says to use native=true.
    other = await server.run_js(
        "const f = document.getElementById('other').getBoundingClientRect(); return [f.left, f.top]"
    )
    ox, oy = (float(v) for v in re.search(r"\[([\d.]+),([\d.]+)\]", other).groups())
    # #sign is at padding 20px + h2; aim at its middle (computed inside the frame below).
    with pytest.raises(ToolError, match=r"inside another site's frame \[f2\].*native=true"):
        await server.click_at(ox + 30, oy + 80)
    await install_agent(browser)
    res = await browser.call(
        op="frame_js",
        tab=browser.current,
        url="xframe",
        code="(() => { const b = document.getElementById('sign').getBoundingClientRect();"
        " return JSON.stringify([b.left + 10, b.top + 10]); })()",
    )
    bx, by = (float(v) for v in re.search(r"\[([\d.]+),([\d.]+)\]", res["results"][0]).groups())
    r = await server.click_at(ox + bx, oy + by)
    assert re.search(r'button "Sign in" \[f2:r\d+\]', r) and "signed in" in r


async def test_run_js_in_frames(browser, site):
    safety.set_config_value("allowlist", ["localhost", "127.0.0.1"])
    await server.new_tab(f"{site}/frames.html")
    assert '"Designer frame"' in await server.run_js("document.title", frame="f1")
    await server.read_page()  # gives the frames their ids
    with pytest.raises(ToolError, match="didn't answer"):
        await server.run_js("document.title", frame="f2")
    await install_agent(browser)
    assert '"Connector frame"' in await server.run_js("document.title", frame="f2")
    assert "42" in await server.run_js("await new Promise(r => setTimeout(() => r(42), 50))", frame="f2")
    with pytest.raises(ToolError, match="frame id"):
        await server.run_js("1", frame="top")


async def test_a_silent_frame_isnt_waited_for_on_every_read(browser, site, monkeypatch):
    """Safari never answers in other sites' frames: read_page and find wait for one once, not every call.
    They ask again after the page changes, after a while, or when the frame's agent says hello."""
    safety.set_config_value("allowlist", ["localhost", "127.0.0.1"])
    asked = []
    real = server._relay_send

    async def counting(tab, fid, cmd, args):
        asked.append(fid)
        return await real(tab, fid, cmd, args)

    monkeypatch.setattr(server, "_relay_send", counting)
    out = await server.new_tab(f"{site}/frames.html")
    assert asked == ["f2"] and "Safari can't run scripts in it" in out
    assert "Safari can't run scripts in it" in await server.read_page()
    assert 'heading2 "Designer"' in await server.find("Designer")
    assert "Safari can't run scripts in it" in await server.read_page()
    assert asked == ["f2"]  # not asked (or waited for) again

    # After a while it's asked again.
    key = next(iter(server.S.silent))
    url, when = server.S.silent[key]
    server.S.silent[key] = (url, when - server.SILENT_RETRY - 1)
    await server.read_page()
    assert asked == ["f2", "f2"]
    await server.read_page()
    assert asked == ["f2", "f2"]

    # And once its agent starts, at once: it says hello, and the outline lists its content.
    await install_agent(browser)
    out = await server.read_page()
    assert asked == ["f2", "f2", "f2"] and re.search(r'button "Sign in" \[f2:r\d+\]', out)


async def test_a_silent_frame_is_asked_again_after_navigating(browser, site, monkeypatch):
    safety.set_config_value("allowlist", ["localhost", "127.0.0.1"])
    asked = []
    real = server._relay_send

    async def counting(tab, fid, cmd, args):
        asked.append(fid)
        return await real(tab, fid, cmd, args)

    monkeypatch.setattr(server, "_relay_send", counting)
    await server.new_tab(f"{site}/frames.html")
    await server.navigate(f"{site}/frames.html?again")
    assert asked == ["f2", "f2"]


async def test_live_frame_that_answers_slowly_still_shows(browser, site, monkeypatch):
    """A slow machine: the frame's answers come later than FRAME_WAIT. A frame known to be live
    is waited for."""
    safety.set_config_value("allowlist", ["localhost", "127.0.0.1"])
    out = await server.new_tab(f"{site}/frames.html")
    assert "Safari can't run scripts in it" in out  # no agent yet: remembered as silent
    await install_agent(browser)
    real = server.S.safari.page
    sent_at = [0.0]

    async def slow(window, index, cmd, args=None, **kw):
        # The frame's answer only shows up a while after the request was passed on to it.
        if cmd == "relay":
            sent_at[0] = server.time.monotonic()
        elif cmd == "relay_result":
            ready = sent_at[0] + server.FRAME_WAIT + 0.4
            if server.time.monotonic() < ready:
                return {"results": {}}
        return await real(window, index, cmd, args, **kw)

    monkeypatch.setattr(server.S.safari, "page", slow)
    out = await server.read_page()
    assert re.search(r'^  button "Sign in" \[f2:r\d+\]$', out, re.M), out
