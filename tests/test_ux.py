"""Leaving pages with unsaved changes, failing fast when Safari stops answering, and showing the tab Claude
works in (tab following, the glow and badge). Against the WKWebView harness."""

import asyncio
import json
import time

import pytest
from mcp.server.mcpserver.exceptions import ToolError
from test_actions_extra import ref

from safaripilot import safari, safety, server

KEY = "__safaripilot_test"


async def page_js(browser, code: str, tab: int | None = None) -> str:
    """Evaluate in a harness tab directly (not through safaripilot, so nothing follows or glows)."""
    return (await browser.call(op="js", tab=tab or browser.current, code=code))["result"]


async def url_of(browser, tab: int | None = None) -> str:
    return (await browser.call(op="url", tab=tab or browser.current))["url"]


async def glow_state(browser, tab: int | None = None) -> str:
    """The badge host's state (working, waiting, paused, stopped), or "none" if it isn't on the page."""
    code = (
        f"(() => {{ const h = document.getElementById({KEY!r}); return h ? h.getAttribute('data-state') : 'none'; }})()"
    )
    return await page_js(browser, code, tab)


# ---------- 1. leaving a page with unsaved changes ----------


@pytest.mark.parametrize("how", ["listener", "property", "returnValue"])
async def test_navigate_stops_before_leaving_unsaved_changes(browser, site, how):
    await server.new_tab(f"{site}/unsaved.html?how={how}")
    with pytest.raises(ToolError, match=r"unsaved changes .*call navigate again with discard_changes=true"):
        await server.navigate(f"{site}/page2.html")
    assert (await url_of(browser)).endswith(f"/unsaved.html?how={how}")  # never left
    # The check ran the page's handler once, showed nothing and left the page as it was.
    assert await page_js(browser, "document.getElementById('calls').textContent") == "1"
    if how == "property":
        assert await page_js(browser, "typeof window.onbeforeunload") == "function"
    out = await server.navigate(f"{site}/page2.html", discard_changes=True)
    assert "Second page" in out and (await url_of(browser)).endswith("/page2.html")


@pytest.mark.parametrize("how", [None, "quiet"])
async def test_pages_that_wouldnt_ask_are_left_without_a_word(browser, site, how):
    await server.new_tab(f"{site}/unsaved.html" + (f"?how={how}" if how else ""))
    assert "Second page" in await server.navigate(f"{site}/page2.html")


async def test_the_check_sees_a_handler_added_later_and_in_a_same_site_frame(browser, site):
    await server.new_tab(f"{site}/frames.html")
    assert "Draft" in await server.navigate(f"{site}/unsaved.html")  # nothing to lose: goes
    await page_js(browser, "addEventListener('beforeunload', (e) => e.preventDefault()); 1")
    with pytest.raises(ToolError, match="unsaved changes"):
        await server.history("reload")
    await server.history("reload", discard_changes=True)
    await server.navigate(f"{site}/frames.html")
    await page_js(
        browser,
        "document.getElementById('same').contentWindow.addEventListener('beforeunload', e => e.preventDefault()); 1",
    )
    with pytest.raises(ToolError, match="call history again with discard_changes=true"):
        await server.history("back")


async def test_discard_neutralises_the_pages_handlers(browser, site):
    """WKWebView doesn't show the real dialog, so check what a real beforeunload would see after discarding."""
    out = await server.new_tab(f"{site}/unsaved.html?how=listener")
    await page_js(browser, "onbeforeunload = () => 'stay'; 1")
    tab = await server.resolve(None)
    await server.page(tab, "discard")
    fired = await page_js(
        browser,
        "(() => { const e = document.createEvent('BeforeUnloadEvent'); e.initEvent('beforeunload', false, true);"
        " dispatchEvent(e); return JSON.stringify([e.defaultPrevented, e.returnValue, window.onbeforeunload]); })()",
    )
    assert json.loads(fired) == [False, "", None]
    assert "Draft" in out


async def test_close_tab_asks_first_too(browser, site):
    await server.new_tab(f"{site}/index.html")
    await server.new_tab(f"{site}/unsaved.html?how=property")
    tab = server.S.current
    before = len((await browser.call(op="list"))["tabs"])
    with pytest.raises(ToolError, match="call close_tab again with discard_changes=true"):
        await server.close_tab(tab)
    assert len((await browser.call(op="list"))["tabs"]) == before
    await server.close_tab(tab, discard_changes=True)
    assert len((await browser.call(op="list"))["tabs"]) == before - 1


async def test_links_away_from_unsaved_changes_ask_first(browser, site):
    out = await server.new_tab(f"{site}/unsaved.html?how=listener")
    with pytest.raises(ToolError, match="call click again with discard_changes=true"):
        await server.click(ref(out, r'link "Next page"'))
    with pytest.raises(ToolError, match="unsaved changes"):
        await server.click(text="Next page")
    assert (await url_of(browser)).endswith("?how=listener")
    # Links that don't replace this page go ahead: a new tab, a jump within the page, a download.
    r = await server.click(ref(out, r'link "Jump to notes"'))
    assert "Clicked" in r
    r = await server.click(ref(out, r'link "Next in a new tab"'))
    assert "Clicked" in r
    r = await server.click(ref(out, r'link "Next page"'), discard_changes=True)
    assert "Second page" in r


async def test_click_at_on_such_a_link_asks_first(browser, site):
    await server.new_tab(f"{site}/unsaved.html?how=returnValue")
    b = json.loads(
        await page_js(
            browser,
            "(() => { const r = [...document.links].find(a => a.textContent === 'Next page').getBoundingClientRect();"
            " return JSON.stringify([r.left + 3, r.top + 3]); })()",
        )
    )
    with pytest.raises(ToolError, match="call click again with discard_changes=true"):
        await server.click_at(*b)
    with pytest.raises(ToolError, match="unsaved changes"):
        await server.click_at(*b, native=True)  # a real click would get the dialog too
    assert browser.native.calls == []
    assert "Second page" in await server.click_at(*b, discard_changes=True)


# ---------- 2. never pile up behind a blocked Safari ----------


async def test_a_timeout_makes_later_calls_fail_fast_until_safari_answers(browser, site, monkeypatch):
    monkeypatch.setattr(safari, "PAGE_TIMEOUT", 2.0)
    monkeypatch.setattr(safari, "PING_TIMEOUT", 0.3)
    await server.new_tab(f"{site}/index.html")
    browser.hang = True  # a "Leave this page?" sheet in some tab: no script answers
    with pytest.raises(ToolError, match=r"didn't answer within 2 s\. Safari isn't answering scripts"):
        await server.read_page()
    assert server.S.safari.busy
    for call in (server.read_page(), server.run_js("1"), server.navigate(f"{site}/page2.html")):
        t = time.monotonic()
        with pytest.raises(ToolError, match=r"^Safari isn't answering scripts.*don't retry until they say so"):
            await call
        assert time.monotonic() - t < 1.5  # one short ping (0.3 s), not a full timeout (2 s)
    assert browser.log[-1] == ["js", "100", "1", "1"]  # the ping
    assert "index.html" in await server.list_tabs()  # no page script: still works
    browser.hang = False  # the user answered the dialog
    assert "Fixture shop" in await server.read_page()
    assert not server.S.safari.busy


async def test_a_busy_safari_isnt_waited_on_by_actions(browser, site, monkeypatch):
    """An action whose follow-up checks time out reports the dialog at once instead of polling for a load."""
    monkeypatch.setattr(safari, "PAGE_TIMEOUT", 2.0)
    monkeypatch.setattr(safari, "PING_TIMEOUT", 0.3)
    out = await server.new_tab(f"{site}/index.html")
    real = server.S.safari.page

    async def page(window, index, cmd, args=None, timeout=None, fn=None):
        if cmd == "click":  # the click opens a dialog no script sees
            r = await real(window, index, cmd, args, timeout, fn)
            browser.hang = True
            return r
        return await real(window, index, cmd, args, timeout, fn)

    monkeypatch.setattr(server.S.safari, "page", page)
    t = time.monotonic()
    with pytest.raises(ToolError, match="Safari isn't answering scripts"):
        await server.click(ref(out, r'button "Show more"'))
    assert time.monotonic() - t < 5  # one page timeout (2 s), not LOAD_TIMEOUT (20 s) of retries
    browser.hang = False


# ---------- 3. showing the tab Claude works in ----------


async def test_follow_tab_selects_the_tab_only_while_safari_is_frontmost(browser, site):
    await server.new_tab(f"{site}/index.html")
    first = server.S.current
    await server.new_tab(f"{site}/page2.html")
    assert browser.current == 2
    await server.read_page(tab_id=first)  # reading counts: the user sees the tab Claude reads
    assert browser.current == 1
    browser.frontmost = False  # the user is in another app: leave Safari's tabs alone
    await server.read_page(tab_id="100/2")
    await server.new_tab(f"{site}/index.html")
    assert browser.current == 1
    assert not any(c[0] in ("front", "show") for c in browser.log[-12:])  # nothing raised or activated
    browser.frontmost = True
    safety.set_config_value("follow_tab", False)
    await server.read_page(tab_id="100/3")
    assert browser.current == 1 and not any(c[0] == "follow" for c in browser.log[-6:])


async def test_the_glow_stays_while_claude_works_and_dims_between_calls(browser, site, monkeypatch):
    monkeypatch.setattr(server, "GLOW_WAIT", 1.0)
    out = await server.new_tab(f"{site}/index.html")
    assert await glow_state(browser) == "working"
    await asyncio.sleep(2.5)  # the page's own timer dims it: Claude is thinking
    assert await glow_state(browser) == "waiting"
    await server.read_page()
    assert await glow_state(browser) == "working"
    await asyncio.sleep(7)  # longer than the old fade-out: it's still there
    assert await glow_state(browser) == "waiting"
    await server.click(ref(out, r'button "Show more"'))
    assert await glow_state(browser) == "working"
    await page_js(browser, f"window[{KEY!r}].paused = true; 1")
    await server.get_text()
    assert await glow_state(browser) == "paused"
    await page_js(browser, f"window[{KEY!r}].paused = false; window[{KEY!r}].stop = true; 1")
    await server.get_text()
    assert await glow_state(browser) == "stopped"


async def test_the_glow_comes_back_on_a_new_page_and_leaves_with_claude(browser, site):
    await server.new_tab(f"{site}/index.html")
    await page_js(browser, "location.href = '/page2.html'; 1")  # the page navigates by itself
    await asyncio.sleep(0.8)
    assert await glow_state(browser) == "none"
    await server.read_page()
    assert await glow_state(browser) == "working"
    await server.new_tab(f"{site}/index.html")  # Claude moves on: the old tab is left clean
    assert await glow_state(browser, 1) == "none" and await glow_state(browser, 2) == "working"
    await server.read_page(tab_id="100/1")
    assert await glow_state(browser, 1) == "working" and await glow_state(browser, 2) == "none"
    await server.close_tab("100/1")
    assert server.S.glow_tab is None


async def test_the_glow_goes_after_a_while_without_calls(browser, site, monkeypatch):
    monkeypatch.setattr(server, "GLOW_RELEASE", 2.0)
    await server.new_tab(f"{site}/index.html")
    await asyncio.sleep(3.5)  # the page's own timer
    assert await glow_state(browser) == "none"
    await server.read_page()  # Claude is back: so is the glow
    assert await glow_state(browser) == "working"


async def test_screenshots_leave_the_glow_out_and_put_it_back(browser, site, monkeypatch):
    seen = {}

    async def shot(window, crop, max_size):
        seen["visibility"] = await page_js(browser, f"document.getElementById({KEY!r}).style.visibility")
        return (await browser.call(op="snapshot", tab=browser.current, path="/tmp/sp-ux-shot.png")) and open(
            "/tmp/sp-ux-shot.png", "rb"
        ).read()

    monkeypatch.setattr(server.S.safari, "screenshot", shot)
    await server.new_tab(f"{site}/index.html")
    await server.screenshot()
    assert seen["visibility"] == "hidden"
    assert await page_js(browser, f"document.getElementById({KEY!r}).style.visibility") == "visible"
