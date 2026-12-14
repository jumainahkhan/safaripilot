import pytest

from safaripilot import safety
from safaripilot.server import _native_script


@pytest.mark.parametrize(
    "url, ok",
    [
        ("http://localhost:3000/x", True),
        ("https://github.com/a", True),
        ("https://gist.github.com/a", True),  # subdomains count
        ("https://notgithub.com/", False),
        ("https://github.com.evil.io/", False),
        ("file:///etc/passwd", False),
        ("javascript:alert(1)", False),
        ("about:blank", True),
        ("favorites://", True),
    ],
)
def test_allowed(url, ok):
    cfg = safety.Config(allowlist=["localhost", "github.com"])
    assert safety.allowed(cfg, url) is ok


def test_all_sites_switch_still_refuses_file_urls():
    cfg = safety.Config(allowlist=[], dangerously_allow_all_sites=True)
    assert safety.allowed(cfg, "https://anything.example")
    assert not safety.allowed(cfg, "file:///etc/passwd")


@pytest.mark.parametrize(
    "raw, norm",
    [("https://www.GitHub.com/x", "github.com"), ("example.com:8080", "example.com"), ("  www.a.b ", "a.b")],
)
def test_normalize(raw, norm):
    assert safety.normalize_site(raw) == norm


def test_set_config_keeps_comments_and_rejects_bad_types():
    safety.CONFIG_PATH.write_text(safety.DEFAULT_TOML)
    safety.set_config_value("read_only", True)
    text = safety.CONFIG_PATH.read_text()
    assert "read_only = true" in text and "# true: Claude can look" in text
    assert safety.load_config().read_only is True
    safety.CONFIG_PATH.write_text('read_only = "yes"\n')
    with pytest.raises(ValueError, match="true or false"):
        safety.load_config()


def test_grants_expire(monkeypatch):
    safety.save_grant("a.com", 1)
    safety.save_grant("b.com", None)
    assert set(safety.grants()) == {"a.com", "b.com"}
    real = safety.time.time
    monkeypatch.setattr(safety.time, "time", lambda: real() + 7200)
    assert set(safety.grants()) == {"b.com"}


def test_audit_hides_typed_text(tmp_path):
    cfg = safety.Config(audit_log=str(tmp_path / "a.jsonl"))
    safety.audit(cfg, "type", {"ref": "r1", "text": "hunter2"}, True)
    line = (tmp_path / "a.jsonl").read_text()
    assert "hunter2" not in line and "<7 chars>" in line


def test_native_keys():
    assert "key code 36 using {command down}" in _native_script("Meta+Enter")
    assert 'keystroke "a"' in _native_script("a")
    with pytest.raises(ValueError):
        _native_script("Hyper+Q")


def test_crop_box_handles_toolbar_and_page_zoom():
    from safaripilot.server import crop_box

    # 1440x792pt window at 2x (2880x1584 capture), 113pt toolbar, page at 100%.
    r = {"outerW": 1440, "innerW": 1440, "innerH": 679, "x": 100, "y": 50, "w": 200, "h": 20}
    assert crop_box(r, 2880, 1584, False) == (0, 226, 2880, 1358)
    assert crop_box(r, 2880, 1584, True) == (200, 326, 400, 40)
    # The same window with the page zoomed to 85%: CSS viewport is 1694x798.8.
    z = {"outerW": 1440, "innerW": 1694, "innerH": 798.8, "x": 100, "y": 50, "w": 200, "h": 20}
    left, top, w, h = crop_box(z, 2880, 1584, False)
    assert (left, w) == (0, 2880) and abs(top - 226) <= 1 and abs(h - 1358) <= 1
