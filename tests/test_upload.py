"""upload_file: files reach the page's file field (or drop area) without a file picker, after the user agrees."""

import asyncio

import pytest
from mcp.server.mcpserver.exceptions import ToolError
from test_actions_extra import js, ref

from safaripilot import safety, server


@pytest.fixture
def files(tmp_path):
    d = tmp_path / "docs"
    d.mkdir()
    (d / "resume.pdf").write_text("%PDF-1.4 my resume")
    (d / "cover.txt").write_text("Dear team")
    (d / "a.png").write_bytes(b"\x89PNG one")
    (d / "b.png").write_bytes(b"\x89PNG two")
    return d


async def got(key: str, tries: int = 20):
    for _ in range(tries):
        v = await js(f"return window.got.{key} || null")
        if v:
            return v
        await asyncio.sleep(0.1)
    raise AssertionError(f"the page never got {key}")


async def test_attach_through_the_upload_button(browser, site, files, no_popups):
    out = await server.new_tab(f"{site}/upload.html")
    no_popups["upload"] = "once"
    r = await server.upload_file([str(files / "resume.pdf")], ref=ref(out, r'button "Attach"'))
    assert "Attached resume.pdf to button" in r
    g = await got("resume")
    assert g == {"name": "resume.pdf", "size": 18, "type": "application/pdf", "text": "%PDF-1.4 my resume"}
    assert "resume.pdf" in r  # the change shows in the diff
    names, folders, domain = no_popups["asked_upload"][0]
    assert names == ["resume.pdf"] and folders == [str(files.resolve())] and domain == "localhost"


async def test_large_file_goes_in_chunks(browser, site, files, no_popups, monkeypatch):
    monkeypatch.setattr(server, "UPLOAD_CHUNK", 1000)
    big = files / "big.pdf"
    big.write_text("x" * 5000 + "end")
    out = await server.new_tab(f"{site}/upload.html")
    no_popups["upload"] = "once"
    await server.upload_file(str(big), ref=ref(out, r'button "Attach"'))
    g = await got("resume")
    assert g["size"] == 5003 and g["text"].endswith("end")


async def test_multiple_files_and_labels(browser, site, files, no_popups):
    out = await server.new_tab(f"{site}/upload.html")
    no_popups["upload"] = "once"
    photos = ref(out, r'"Photos"')
    await server.upload_file([str(files / "a.png"), str(files / "b.png")], ref=photos)
    assert await got("photos") == ["a.png", "b.png"]
    with pytest.raises(ToolError, match="takes one file"):
        await server.upload_file([str(files / "a.png"), str(files / "b.png")], ref=ref(out, r'button "Attach"'))


async def test_accept_mismatch_is_noted(browser, site, files, no_popups):
    out = await server.new_tab(f"{site}/upload.html")
    no_popups["upload"] = "once"
    r = await server.upload_file(str(files / "cover.txt"), ref=ref(out, r'button "Attach"'))
    assert "asks for .pdf,.doc,.docx" in r


async def test_drop_area(browser, site, files, no_popups):
    out = await server.new_tab(f"{site}/upload.html")
    no_popups["upload"] = "once"
    r = await server.upload_file(str(files / "cover.txt"), ref=ref(out, r"Drop your cover letter"))
    assert "Dropped cover.txt on" in r and "were dropped on it" in r
    assert await got("drop") == {"name": "cover.txt", "text": "Dear team"}


async def test_without_ref_needs_a_single_field(browser, site, files, no_popups):
    await server.new_tab(f"{site}/upload.html")
    no_popups["upload"] = "once"
    with pytest.raises(ToolError, match="2 file fields"):
        await server.upload_file(str(files / "resume.pdf"))
    await js("document.getElementById('photos').remove()")
    await server.upload_file(str(files / "resume.pdf"))
    assert (await got("resume"))["name"] == "resume.pdf"


async def test_declined_upload_sends_nothing(browser, site, files, no_popups):
    out = await server.new_tab(f"{site}/upload.html")
    with pytest.raises(ToolError, match="didn't allow the upload"):
        await server.upload_file(str(files / "resume.pdf"), ref=ref(out, r'button "Attach"'))
    assert await js("return window.got.resume || null") is None


async def test_allowing_the_folder_skips_the_next_question(browser, site, files, no_popups):
    out = await server.new_tab(f"{site}/upload.html")
    no_popups["upload"] = "folder"
    await server.upload_file(str(files / "resume.pdf"), ref=ref(out, r'button "Attach"'))
    assert safety.load_config().upload_dirs == [str(files.resolve())]
    no_popups["upload"] = "no"
    await server.upload_file(str(files / "a.png"), ref=ref(out, r'"Photos"'))
    assert len(no_popups["asked_upload"]) == 1


async def test_no_prompts_means_only_upload_dirs(browser, site, files, no_popups):
    out = await server.new_tab(f"{site}/upload.html")
    safety.set_config_value("prompts", False)
    with pytest.raises(ToolError, match="config set upload_dirs"):
        await server.upload_file(str(files / "resume.pdf"), ref=ref(out, r'button "Attach"'))
    assert no_popups["asked_upload"] == []
    safety.set_config_value("upload_dirs", [str(files)])
    await server.upload_file(str(files / "resume.pdf"), ref=ref(out, r'button "Attach"'))
    assert (await got("resume"))["name"] == "resume.pdf"


async def test_refuses_hidden_missing_and_relative_paths(browser, site, files, tmp_path, no_popups):
    await server.new_tab(f"{site}/upload.html")
    no_popups["upload"] = "once"
    hidden = tmp_path / ".secret"
    hidden.mkdir()
    (hidden / "key").write_text("k")
    with pytest.raises(ToolError, match="hidden or app-data"):
        await server.upload_file(str(hidden / "key"))
    with pytest.raises(ToolError, match="isn't a file"):
        await server.upload_file(str(files / "nope.pdf"))
    with pytest.raises(ToolError, match="full path"):
        await server.upload_file("resume.pdf")
    assert no_popups["asked_upload"] == []


async def test_read_only_blocks_uploads(browser, site, files, no_popups):
    await server.new_tab(f"{site}/upload.html")
    safety.set_config_value("read_only", True)
    with pytest.raises(ToolError, match="Read-only"):
        await server.upload_file(str(files / "resume.pdf"))


def test_upload_is_in_the_tool_list():
    assert "upload_file" in server.MUTATING
    assert "upload_file" in server.INSTRUCTIONS


def test_upload_dirs_config_round_trip(tmp_path):
    safety.set_config_value("upload_dirs", [str(tmp_path)])
    assert safety.load_config().upload_dirs == [str(tmp_path)]
