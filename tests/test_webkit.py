"""The server's tools end to end, against real WebKit (the WKWebView harness) instead of Safari."""

import re

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from safaripilot import safety, server


def ref(outline: str, pattern: str) -> str:
    for line in outline.splitlines():
        if re.search(pattern, line):
            m = re.search(r"\[(r\d+)\]\s*$", line)
            if m:
                return m.group(1)
    raise AssertionError(f"no line matching {pattern!r} in:\n{outline}")


async def open_index(site):
    return await server.new_tab(f"{site}/index.html")


async def test_outline_lists_controls_with_refs(browser, site):
    out = await open_index(site)
    assert "Tab 100/1: Fixture shop" in out
    assert 'heading1 "Order a pizza"' in out
    assert re.search(r'textbox "Name" required \[r\d+\]', out)
    assert re.search(r'combobox "Size" selected="Small" options=\["Small", "Medium", "Large"\]', out)
    assert re.search(r'checkbox "Bacon" \[r\d+\]', out)
    assert 'link "Page two" -> /page2.html' in out
    assert "Hidden button" not in out
    assert "<page-content untrusted>" in out
    assert re.search(r'clickable "A div button"|text: A div button', out)


async def test_click_reports_new_controls(browser, site):
    out = await open_index(site)
    r = await server.click(ref(out, r'button "Show more"'))
    assert 'Clicked button "Show more"' in r
    assert "Thanks for clicking" in r
    assert re.search(r'button "Undo" \[r\d+\]', r)


async def test_type_select_check_and_react_style_input(browser, site):
    out = await open_index(site)
    await server.type_(ref(out, r'textbox "Name"'), "Sam")
    await server.select(ref(out, r'combobox "Size"'), "large")
    r = await server.type_(ref(out, r'textbox "Controlled"'), "hello")
    assert "echo:hello" in r  # the page's input listener saw it
    page = await server.read_page()
    assert 'value="Sam"' in page
    assert 'selected="Large"' in page


async def test_fill_form_and_submit_loads_new_page(browser, site):
    out = await open_index(site)
    r = await server.fill_form(
        [
            {"ref": ref(out, r'textbox "Name"'), "value": "Sam"},
            {"ref": ref(out, r'combobox "Size"'), "value": "Medium"},
            {"ref": ref(out, r'checkbox "Bacon"'), "value": True},
            {"ref": ref(out, r'textbox "Notes"'), "value": "extra cheese"},
        ],
        submit_ref=ref(out, r'button "Order"'),
    )
    assert "It loaded a new page." in r
    assert "Second page" in r
    assert "name=Sam" in r and "size=Medium" in r and "bacon=on" in r


async def test_contenteditable(browser, site):
    out = await open_index(site)
    await server.type_(ref(out, r'textbox "Rich"'), "bold idea")
    assert "bold idea" in await server.get_text()


async def test_link_to_unallowed_site_is_stopped_before_clicking(browser, site, no_popups):
    out = await open_index(site)
    with pytest.raises(ToolError, match="127.0.0.1"):
        await server.click(ref(out, r'link "Elsewhere"'))
    assert "Fixture shop" in await server.read_page()  # never left


async def test_popup_allow_lets_the_click_through(browser, site, no_popups):
    out = await open_index(site)
    no_popups["site"] = "hours"
    r = await server.click(ref(out, r'link "Elsewhere"'))
    assert "Second page" in r
    assert "127.0.0.1" in safety.grants()


async def test_script_redirect_to_unallowed_site_goes_back(browser, site):
    out = await server.new_tab(f"{site}/redirect.html")
    with pytest.raises(ToolError, match="went back"):
        await server.click(ref(out, r'button "Go away"'))
    assert "Redirector" in await server.read_page()


async def test_navigate_refuses_unallowed_site(browser, site):
    await open_index(site)
    with pytest.raises(ToolError, match="didn't allow"):
        await server.navigate("https://example.com")


async def test_confirm_is_cancelled_unless_told_otherwise(browser, site):
    out = await open_index(site)
    r = await server.click(ref(out, r'button "Delete"'))
    assert "Really delete?" in r and "answered Cancel" in r
    assert "kept" in r
    await server.handle_dialog(accept=True)
    r = await server.click(ref(out, r'button "Delete"'))
    assert "deleted" in r


async def test_target_blank_opens_a_tab_claude_can_use(browser, site):
    out = await open_index(site)
    r = await server.click(ref(out, r'link "Open in new tab"'))
    assert "opened a new tab 100/2" in r
    tabs = await server.list_tabs()
    assert "100/2" in tabs


async def test_find_and_stale_refs(browser, site):
    await open_index(site)
    f = await server.find("bacon")
    assert "checkbox" in f and "Order a pizza" not in f
    with pytest.raises(ToolError, match="gone from the page"):
        await server.click("r9999")


async def test_stop_button_halts_actions(browser, site, no_popups):
    out = await open_index(site)
    await server.page(server.Tab(100, 1, "", ""), "badge", {"text": "x"})
    await browser.call(op="js", tab=1, code="window['__safaripilot_test'].stop = true; 'ok'")
    with pytest.raises(ToolError, match="pressed Stop"):
        await server.click(ref(out, r'button "Show more"'))
    with pytest.raises(ToolError, match="pressed Stop"):  # popup says keep stopped
        await server.click(ref(out, r'button "Show more"'))
    no_popups["continue"] = True
    assert "Thanks for clicking" in await server.click(ref(out, r'button "Show more"'))


async def test_read_only_refuses_actions_but_reads(browser, site):
    out = await open_index(site)
    safety.set_config_value("read_only", True)
    with pytest.raises(ToolError, match="Read-only"):
        await server.click(ref(out, r'button "Show more"'))
    assert "Order a pizza" in await server.read_page()


async def test_console_capture_and_history(browser, site):
    out = await open_index(site)
    await browser.call(op="js", tab=1, code="console.error('boom'); 'ok'")
    assert "[error] boom" in await server.read_console()
    await server.click(ref(out, r'link "Page two"'))
    r = await server.history("back")
    assert "Order a pizza" in r


async def test_close_tab(browser, site):
    await open_index(site)
    await server.new_tab(f"{site}/page2.html")
    await server.close_tab("100/1")
    assert "Page two" in await server.list_tabs()
    assert "Fixture shop" not in await server.list_tabs()
