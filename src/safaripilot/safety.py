"""Settings, the site allowlist, timed grants, the macOS popups and the audit log."""

import json
import os
import re
import subprocess
import time
import tomllib
from dataclasses import dataclass, field, fields
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

CONFIG_DIR = Path(os.environ.get("SAFARIPILOT_CONFIG_DIR", "~/.config/safaripilot")).expanduser()
STATE_DIR = Path(os.environ.get("SAFARIPILOT_STATE_DIR", "~/.local/state/safaripilot")).expanduser()
CONFIG_PATH = CONFIG_DIR / "config.toml"
GRANTS_PATH = STATE_DIR / "grants.json"
GRANT_HOURS = 12
DECLINE_MINUTES = 10

# Pages that are fine to be on (nothing to leak there) but that aren't sites.
NEUTRAL_SCHEMES = {"about", "favorites", "bookmarks", "history", "topsites"}


@dataclass
class Config:
    allowlist: list[str] = field(default_factory=lambda: ["localhost", "127.0.0.1"])
    read_only: bool = False
    profile: str = ""  # Safari profile name (as in window titles, "Personal — …"); "" = any window
    prompts: bool = True
    audit_log: str = str(STATE_DIR / "audit.jsonl")
    audit_redact_urls: bool = False
    dangerously_allow_all_sites: bool = False
    follow_tab: bool = True  # show the tab Claude works in, while Safari is the frontmost app
    upload_dirs: list[str] = field(default_factory=list)  # folders upload_file may use without asking

    @property
    def audit_path(self) -> Path:
        return Path(self.audit_log).expanduser()


DEFAULT_TOML = """\
# safaripilot settings. Changes apply right away.
allowlist = ["localhost", "127.0.0.1"]   # "example.com" covers its subdomains too
read_only = false                        # true: Claude can look but not click, type or navigate
profile = ""                             # Safari profile Claude uses (e.g. "Personal"); "" = any window
prompts = true                           # ask in a popup when Claude needs a site you haven't allowed
audit_redact_urls = false                # true: leave ?query and #fragment out of the log
follow_tab = true                        # show the tab Claude works in (only while you're in Safari)
upload_dirs = []                         # folders Claude may upload files from without asking each time
dangerously_allow_all_sites = false      # skips the allowlist. Please don't.
"""


def load_config(path: Path | None = None) -> Config:
    path = path or CONFIG_PATH
    cfg = Config()
    if path.exists():
        data = tomllib.loads(path.read_text())
        known = {f.name: f for f in fields(Config)}
        for k, v in data.items():
            if k not in known:
                continue  # doctor reports unknown keys
            default = getattr(cfg, k)
            if isinstance(default, bool) and not isinstance(v, bool):
                raise ValueError(f"{k} must be true or false (without quotes) in {path}")
            if isinstance(default, list) and not (isinstance(v, list) and all(isinstance(x, str) for x in v)):
                raise ValueError(f"{k} must be a list of strings in {path}")
            if isinstance(default, str) and not isinstance(v, str):
                raise ValueError(f"{k} must be a string in {path}")
            setattr(cfg, k, v)
    extra = os.environ.get("SAFARIPILOT_EXTRA_ALLOWLIST", "")
    cfg.allowlist = [*cfg.allowlist, *[s.strip() for s in extra.split(",") if s.strip()]]
    if os.environ.get("SAFARIPILOT_READ_ONLY", "").lower() in ("1", "true"):
        cfg.read_only = True
    cfg.allowlist = [d for d in (normalize_site(s) for s in cfg.allowlist) if d]
    return cfg


def unknown_keys(path: Path | None = None) -> list[str]:
    path = path or CONFIG_PATH
    if not path.exists():
        return []
    known = {f.name for f in fields(Config)}
    return [k for k in tomllib.loads(path.read_text()) if k not in known]


def _toml_value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, list):
        return "[" + ", ".join(json.dumps(x) for x in v) + "]"
    return json.dumps(v)


def set_config_value(key: str, value, path: Path | None = None) -> None:
    """Set one key, keeping the rest of the file (comments included) as it is."""
    path = path or CONFIG_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    text = path.read_text() if path.exists() else DEFAULT_TOML
    lines = text.splitlines()
    new = f"{key} = {_toml_value(value)}"
    for i, line in enumerate(lines):
        if line.split("=")[0].strip() == key and not line.lstrip().startswith("#"):
            m = re.search(r"\s+#[^\"\]]*$", line)  # a trailing comment, not a # inside a value
            lines[i] = f"{new.ljust(40)} {m.group(0).strip()}" if m else new
            break
    else:
        lines.append(new)
    out = "\n".join(lines) + "\n"
    tomllib.loads(out)  # never write a file that doesn't parse
    path.write_text(out)


def normalize_site(site: str) -> str:
    s = site.strip().lower()
    if not s:
        return ""
    if "://" in s:
        s = urlsplit(s).hostname or ""
    s = s.split("/")[0].split(":")[0] if not s.startswith("[") else s
    return s.removeprefix("www.").strip(".")


def domain_of(url: str) -> str:
    try:
        host = urlsplit(url).hostname or ""
    except ValueError:
        return ""
    return host.lower().removeprefix("www.")


def scheme_of(url: str) -> str:
    return url.split(":", 1)[0].lower() if ":" in url else ""


def is_neutral(url: str) -> bool:
    return not url or scheme_of(url) in NEUTRAL_SCHEMES


def matches(host: str, site: str) -> bool:
    return host == site or host.endswith("." + site)


class Blocked(Exception):
    """A site Claude may not use."""

    def __init__(self, domain: str, reason: str):
        super().__init__(reason)
        self.domain = domain


# ---------- grants (popups' "Allow for 12 hours" and "Always allow" outside config) ----------


def grants() -> dict[str, float | None]:
    """domain -> expiry timestamp, or None for always. Expired ones are dropped."""
    try:
        data = json.loads(GRANTS_PATH.read_text())
    except (OSError, ValueError):
        return {}
    now = time.time()
    return {d: e for d, e in data.items() if e is None or e > now}


def save_grant(domain: str, hours: float | None) -> None:
    g = grants()
    g[domain] = None if hours is None else time.time() + hours * 3600
    GRANTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    GRANTS_PATH.write_text(json.dumps(g, indent=1))


def remove_grant(domain: str) -> bool:
    g = grants()
    if domain not in g:
        return False
    del g[domain]
    GRANTS_PATH.write_text(json.dumps(g, indent=1))
    return True


def allowed(cfg: Config, url: str) -> bool:
    if is_neutral(url):
        return True
    if cfg.dangerously_allow_all_sites:
        return scheme_of(url) in ("http", "https")
    if scheme_of(url) not in ("http", "https"):
        return False  # file:, javascript:, data: and the like
    host = domain_of(url)
    if not host:
        return False
    sites = [*cfg.allowlist, *grants().keys()]
    return any(matches(host, s) for s in sites)


def check_url(cfg: Config, url: str) -> None:
    if allowed(cfg, url):
        return
    scheme = scheme_of(url)
    if scheme not in ("http", "https"):
        raise Blocked("", f"safaripilot only opens http and https pages, not {scheme or 'that'}: links.")
    d = domain_of(url)
    raise Blocked(d, f"{d} isn't on your allowed sites.")


# ---------- popups ----------

_declined: dict[str, float] = {}


def declined_lately(domain: str) -> bool:
    t = _declined.get(domain)
    return t is not None and time.time() - t < DECLINE_MINUTES * 60


def _osascript(script: str, timeout: float = 130) -> tuple[int, str]:
    try:
        p = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return 1, ""
    return p.returncode, p.stdout.strip()


def _as_string(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def ask_site(domain: str, url: str = "") -> str:
    """Ask the user about a site. Returns 'always', 'hours' or 'no'."""
    if declined_lately(domain):
        return "no"
    shown = url if len(url) < 120 else url[:117] + "…"
    msg = f"Claude wants to use {domain} in Safari." + (f"\n\n{shown}" if shown else "")
    script = (
        f'display dialog {_as_string(msg)} with title "safaripilot" '
        'buttons {"Don\'t Allow", "Always Allow", "Allow for 12 Hours"} '
        'default button "Allow for 12 Hours" cancel button "Don\'t Allow" '
        "with icon caution giving up after 120"
    )
    code, out = _osascript(script)
    if code != 0 or "gave up:true" in out:
        if code != 0:
            _declined[domain] = time.time()
        return "no"
    if "Always Allow" in out:
        return "always"
    if "Allow for 12 Hours" in out:
        return "hours"
    return "no"


def ask_continue_after_stop() -> bool:
    code, out = _osascript(
        'display dialog "You pressed Stop, but Claude wants to keep going in Safari." with title "safaripilot" '
        'buttons {"Keep Stopped", "Let Claude Continue"} default button "Keep Stopped" '
        'cancel button "Keep Stopped" giving up after 120'
    )
    return code == 0 and "Let Claude Continue" in out and "gave up:true" not in out


def ask_upload(names: list[str], folders: list[str], domain: str) -> str:
    """Ask before files leave the Mac. Returns 'once', 'folder' (also allow those folders from now on) or 'no'."""
    shown = ", ".join(names) if len(names) < 4 else f"{', '.join(names[:3])} and {len(names) - 3} more"
    where = folders[0] if len(folders) == 1 else "several folders"
    msg = f"Claude wants to upload {shown} to {domain or 'this page'} in Safari.\n\nFrom {where}"
    allow_dir = "Always Allow This Folder" if len(folders) == 1 else "Always Allow These Folders"
    script = (
        f'display dialog {_as_string(msg)} with title "safaripilot" '
        f'buttons {{"Don\'t Upload", "{allow_dir}", "Upload"}} '
        'default button "Upload" cancel button "Don\'t Upload" '
        "with icon caution giving up after 120"
    )
    code, out = _osascript(script)
    if code != 0 or "gave up:true" in out:
        return "no"
    if allow_dir in out:
        return "folder"
    return "once" if "Upload" in out else "no"


def notify(text: str) -> None:
    _osascript(f'display notification {_as_string(text)} with title "safaripilot"', timeout=5)


# ---------- audit ----------


def redact_url(url: str) -> str:
    try:
        p = urlsplit(url)
        return f"{p.scheme}://{p.netloc}{p.path}" if p.scheme else url
    except ValueError:
        return url


def audit(cfg: Config, tool: str, args: dict, ok: bool, url: str = "", error: str = "", ms: int = 0) -> None:
    safe = {}
    for k, v in args.items():
        if k in ("text",) and isinstance(v, str):
            safe[k] = f"<{len(v)} chars>"
        elif k == "fields" and isinstance(v, list):
            safe[k] = [{"ref": f.get("ref"), "value": f"<{len(str(f.get('value', '')))} chars>"} for f in v]
        elif k == "url" and isinstance(v, str) and cfg.audit_redact_urls:
            safe[k] = redact_url(v)
        else:
            safe[k] = v
    rec = {"ts": datetime.now(UTC).isoformat(timespec="seconds"), "tool": tool, "args": safe, "ok": ok, "ms": ms}
    if url:
        rec["url"] = redact_url(url) if cfg.audit_redact_urls else url
    if error:
        rec["error"] = error[:500]
    try:
        cfg.audit_path.parent.mkdir(parents=True, exist_ok=True)
        with cfg.audit_path.open("a") as f:
            f.write(json.dumps(rec) + "\n")
    except OSError:
        pass
