"""
paths.py — canonical path resolution for agy-tabletop-gm campaign and character data.

All scripts that need to locate campaign or character files should import from
here rather than hardcoding ~/agy-tabletop-gm/. Set AGY_GM_CAMPAIGN_ROOT (or legacy
GM_CAMPAIGN_ROOT) to move your data anywhere — iCloud, Dropbox, network share,
etc. Defaults to ~/agy-tabletop-gm (with transparent fallback to ~/open-tabletop-gm).

Usage:
    from paths import campaigns_dir, characters_dir, campaign_dir, find_campaign

Environment:
    AGY_GM_CAMPAIGN_ROOT  Root of campaign data tree. Default: ~/agy-tabletop-gm
                          Example: export AGY_GM_CAMPAIGN_ROOT=~/Dropbox/gm
    GM_CAMPAIGN_ROOT      Legacy alias for AGY_GM_CAMPAIGN_ROOT.
    AGY_GM_RUNTIME_DIR    Writable runtime state dir (display certs/tokens/queues).
                          Falls back to GM_RUNTIME_DIR, PLUGIN_DATA,
                          CLAUDE_PLUGIN_DATA, else <data-root>/.runtime.
    AGY_GM_PLUGIN_ROOT    Optional override for installed code root (must hold scripts/).
"""
from __future__ import annotations

import json
import os
import pathlib
import stat
import tempfile
import sys

# ── Non-English console safety ───────────────────────────────────────────────
# On Windows, Python encodes stdout/stderr with the system ANSI code page
# (cp1251 for Russian, cp936/GBK for Chinese), not UTF-8. Printing a campaign's
# own text through that raises UnicodeEncodeError on the first non-ASCII
# character, or silently mojibakes it when piped — which is how a Russian
# calendar came back as "18 РЎРµСЂРїР°РЅСЊ" instead of "18 Серпань" (#36).
#
# Every script that touches campaign data imports this module, so forcing the
# streams here covers them all rather than relying on each one remembering.
# .reconfigure() exists from 3.7 and is a no-op where the stream is already
# UTF-8, so this costs nothing on macOS and Linux.
for _stream in (sys.stdin, sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except Exception:      # not a TextIOWrapper (pytest capture, a pipe, ...)
        pass


def _default_root() -> pathlib.Path:
    """Where campaigns live when AGY_GM_CAMPAIGN_ROOT / GM_CAMPAIGN_ROOT are unset.

    Resolved lazily and defensively. `expanduser()` raises RuntimeError when no
    home directory can be determined — which happens on Windows whenever
    USERPROFILE is absent, including under a stripped subprocess environment.
    """
    try:
        return pathlib.Path("~/agy-tabletop-gm").expanduser()
    except RuntimeError:
        return pathlib.Path.cwd() / "agy-tabletop-gm"


def _legacy_default_root() -> pathlib.Path:
    """Return the pre-agy default root (`~/open-tabletop-gm`) safely."""
    try:
        return pathlib.Path("~/open-tabletop-gm").expanduser()
    except RuntimeError:
        return pathlib.Path.cwd() / "open-tabletop-gm"


PROJECT_CONFIG_NAME = "agy-gm-project.json"
AGENT_DOTDIRS = (".agents", ".agent", ".gemini")


def _custom_root_raw() -> str:
    return (
        os.environ.get("AGY_GM_CAMPAIGN_ROOT", "").strip()
        or os.environ.get("GM_CAMPAIGN_ROOT", "").strip()
    )


def read_json(file: pathlib.Path) -> dict:
    if file.is_symlink():
        raise ValueError(f"Unexpected symlink: {file}")
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise ValueError(f"Invalid JSON in {file}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"Expected an object in {file}")
    return data


def write_bytes_atomic(file: pathlib.Path, payload: bytes) -> None:
    if file.is_symlink():
        raise ValueError(f"Unexpected symlink: {file}")
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=file.parent, delete=False) as out:
            temp = pathlib.Path(out.name)
            if file.exists():
                os.chmod(temp, stat.S_IMODE(file.stat().st_mode))
            out.write(payload)
            out.flush()
            os.fsync(out.fileno())
        temp.replace(file)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def write_json(file: pathlib.Path, data: dict) -> None:
    payload = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    write_bytes_atomic(file, payload.encode("utf-8", errors="backslashreplace"))


def read_project_config(file: pathlib.Path) -> dict:
    cfg = read_json(file)
    if "data_root" in cfg and not isinstance(cfg["data_root"], str):
        raise ValueError(f"Expected a path string for data_root in {file}")
    return cfg


def _find_project_marker_upwards(start_dir: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path] | None:
    """Walk start_dir and ancestors looking for .agents/.agent/.gemini agy-gm-project.json."""
    cur = start_dir
    if cur.is_file():
        cur = cur.parent
    while True:
        for dotdir in AGENT_DOTDIRS:
            cfg = cur / dotdir / PROJECT_CONFIG_NAME
            if cfg.is_file():
                return cur, cfg
        parent = cur.parent
        if parent == cur:
            return None
        cur = parent


def set_hook_workspace(event: object) -> None:
    """Decode AGY's JSON workspace paths before looking them up or exporting them."""
    if not isinstance(event, dict):
        return
    candidates = []
    for key in ("workspacePaths", "workspace_paths"):
        value = event.get(key)
        if isinstance(value, list):
            candidates.extend(value)
    candidates.extend(event.get(key) for key in ("workspacePath", "workspace", "cwd"))
    native = [filesystem_name(value) for value in candidates if isinstance(value, str) and value.strip()]
    for value in native:
        directory = pathlib.Path(value).expanduser().absolute()
        if _find_project_marker_upwards(directory):
            os.environ["AGY_GM_WORKSPACE"] = value
            return
    if native:
        os.environ["AGY_GM_WORKSPACE"] = native[0]


def _project_from_dotdir_chain(raw_path: str) -> tuple[pathlib.Path, pathlib.Path] | None:
    """Locate project root from an unresolved path traversing <project>/.agents/..."""
    if not raw_path:
        return None
    cur = pathlib.Path(os.path.abspath(raw_path))
    if not cur.is_dir():
        cur = cur.parent
    while True:
        if cur.name in AGENT_DOTDIRS:
            cfg = cur / PROJECT_CONFIG_NAME
            if cfg.is_file():
                return cur.parent, cfg
        parent = cur.parent
        if parent == cur:
            return None
        cur = parent


def _build_project_context(project_root: pathlib.Path, cfg_path: pathlib.Path) -> dict:
    if not cfg_path.resolve().is_relative_to(project_root.resolve()):
        raise ValueError(f"Project installation path leaves its workspace: {path_text(cfg_path)}")
    cfg = read_project_config(cfg_path)
    raw_data = str(cfg.get("data_root", "") or "data").strip() or "data"
    data_path = pathlib.Path(filesystem_name(raw_data)).expanduser()
    if not data_path.is_absolute():
        data_path = project_root / data_path
    return {
        "project_root": pathlib.Path(os.path.abspath(str(project_root))),
        "config_path": cfg_path,
        "data_root": data_path.resolve(),
        "mode": str(cfg.get("mode", "") or "plugin"),
    }


def project_context() -> dict | None:
    """Return active project-install context dict, or None when running globally."""
    ws_raw = os.environ.get("AGY_GM_WORKSPACE", "").strip()
    if ws_raw:
        ws_path = pathlib.Path(os.path.abspath(os.path.expanduser(ws_raw)))
        hit = _find_project_marker_upwards(ws_path)
        if hit is None:
            return None
        return _build_project_context(*hit)

    argv0 = sys.argv[0] if sys.argv else ""
    if argv0 and argv0 not in ("-", "-c", "-m"):
        hit = _project_from_dotdir_chain(argv0)
        if hit is not None:
            return _build_project_context(*hit)

    hit = _project_from_dotdir_chain(__file__)
    if hit is not None:
        return _build_project_context(*hit)

    cwd = os.getcwd()
    pwd = os.environ.get("PWD", "").strip()
    if pwd and os.path.isdir(pwd):
        try:
            if os.path.samefile(pwd, cwd):
                hit = _find_project_marker_upwards(pathlib.Path(os.path.abspath(pwd)))
                if hit is not None:
                    return _build_project_context(*hit)
        except OSError:
            pass

    hit = _find_project_marker_upwards(pathlib.Path(cwd))
    if hit is not None:
        return _build_project_context(*hit)
    return None


def is_project_mode() -> bool:
    """Return True when campaign storage is scoped to an active project install."""
    return project_context() is not None


def checked_project_data_root(project_root: pathlib.Path, raw: str | pathlib.Path) -> pathlib.Path:
    """Resolve a project data folder, including links, before using or creating it."""
    project = project_root.resolve()
    target = (project / pathlib.Path(filesystem_name(os.fspath(raw))).expanduser()).resolve()
    if (target == project or not target.is_relative_to(project)
            or target.relative_to(project).parts[0].casefold() in AGENT_DOTDIRS):
        raise ValueError(f"Project data must be in a game folder inside {path_text(project)}: {path_text(target)}. "
                         "For an existing external save root use path_config.py migrate <new-local-folder> "
                         "to copy saves, or set <local-folder> to start fresh.")
    for name in ("campaigns", "characters", ".runtime", "rules", ".name_registry.json",
                 ".name_registry.lock", ".name_registry_config.json"):
        if not (target / name).resolve().is_relative_to(target):
            raise ValueError(f"Project data link leaves its data root: {path_text(target / name)}")
    return target


def _check_project_tree(directory: pathlib.Path, boundary: pathlib.Path) -> None:
    """Check directory entries without opening campaign text, assets, or cached book chunks."""
    first = directory.resolve()
    if not first.is_relative_to(boundary):
        raise ValueError(f"Project data link leaves its data root: {path_text(directory)}")
    if not first.is_dir():
        return
    pending = [first]
    seen = set()
    while pending:
        parent = pending.pop()
        if parent in seen:
            continue
        seen.add(parent)
        with os.scandir(parent) as entries:
            for entry in entries:
                if entry.is_symlink():
                    dest = pathlib.Path(entry.path).resolve()
                    if not dest.is_relative_to(boundary):
                        raise ValueError(f"Project data link leaves its data root: {path_text(entry.path)}")
                    if dest.is_dir():
                        pending.append(dest)
                elif entry.is_dir(follow_symlinks=False):
                    pending.append(pathlib.Path(entry.path))


def _root() -> pathlib.Path:
    """Return the configured data root, expanded and absolute."""
    explicit = os.environ.get("AGY_GM_DATA_OVERRIDE", "").strip()
    ctx = project_context()
    if ctx is not None:
        return checked_project_data_root(ctx["project_root"], explicit or ctx["data_root"])
    if explicit:
        return pathlib.Path(explicit).expanduser().resolve()
    raw = _custom_root_raw()
    return pathlib.Path(raw).expanduser().resolve() if raw else _default_root()


def child_env() -> dict[str, str]:
    """Pass the selected workspace through a change of cwd or a source symlink."""
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1",
               PYTHONDONTWRITEBYTECODE="1")
    ctx = project_context()
    if ctx is not None:
        env["AGY_GM_WORKSPACE"] = str(ctx["project_root"])
        if env.get("AGY_GM_DATA_OVERRIDE"):
            checked_project_data_root(ctx["project_root"], env["AGY_GM_DATA_OVERRIDE"])
    return env


def skill_root() -> pathlib.Path:
    """Return the package/plugin code root (holds scripts/, display/, systems/)."""
    installed = pathlib.Path(__file__).resolve().parent.parent
    if is_project_mode():
        return installed
    for var in ("AGY_GM_PLUGIN_ROOT", "PLUGIN_ROOT"):
        env = os.environ.get(var, "").strip()
        if env:
            p = pathlib.Path(env).expanduser().resolve()
            if (p / "scripts").is_dir():
                return p
    return pathlib.Path(__file__).resolve().parent.parent


def data_dir() -> pathlib.Path:
    """Bundled dataset directory."""
    return skill_root() / "data"


def scripts_dir() -> pathlib.Path:
    """Directory holding the helper scripts (this file's directory)."""
    return pathlib.Path(__file__).resolve().parent


def display_dir() -> pathlib.Path:
    """Display-companion CODE directory (Flask app, send.py, push_stats.py, ...)."""
    return skill_root() / "display"


def runtime_dir(*, use_data_override: bool = True) -> pathlib.Path:
    """Return the writable runtime-state directory, creating it if needed.

    Kept separate from the read-only/upgradeable code root so tokens, device
    approvals, and TLS certs survive plugin updates.
    """
    d = None
    overrides = () if is_project_mode() else (
        "AGY_GM_RUNTIME_DIR", "GM_RUNTIME_DIR", "PLUGIN_DATA", "CLAUDE_PLUGIN_DATA"
    )
    for var in overrides:
        val = os.environ.get(var, "").strip()
        if val:
            d = pathlib.Path(val).expanduser()
            break
    if d is None:
        root = _root()
        if not use_data_override and os.environ.get("AGY_GM_DATA_OVERRIDE"):
            # The host Stop hook cannot inherit a single command's --data-root.
            # Keep the conversation index in its normal configured location.
            ctx = project_context()
            raw = _custom_root_raw()
            root = (checked_project_data_root(ctx["project_root"], ctx["data_root"]) if ctx else
                    (pathlib.Path(raw).expanduser().resolve() if raw else _default_root()))
        d = root / ".runtime"
        if is_project_mode():
            _check_project_tree(d, root)
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return d


def campaigns_dir() -> pathlib.Path:
    """Return the campaigns directory under the configured root."""
    return _root() / "campaigns"


def characters_dir() -> pathlib.Path:
    """Return the global characters directory under the configured root.

    Falls back to ~/open-tabletop-gm/characters only when no custom root is
    configured, the new default does not exist yet, and the legacy dir exists.
    """
    root = _root()
    primary = root / "characters"
    if is_project_mode():
        _check_project_tree(primary, root)
        return primary
    if _custom_root_raw() or os.environ.get("AGY_GM_DATA_OVERRIDE") or primary.exists():
        return primary
    legacy = _legacy_default_root() / "characters"
    if legacy.exists():
        return legacy
    return primary


def _campaign_roots() -> list[pathlib.Path]:
    primary = campaigns_dir()
    if is_project_mode() or os.environ.get("AGY_GM_DATA_OVERRIDE"):
        return [primary]
    return list(dict.fromkeys((primary, _default_root() / "campaigns",
                               _legacy_default_root() / "campaigns")))


def list_campaigns() -> list[pathlib.Path]:
    """List each valid save, including both locations of a duplicate global name."""
    scoped = is_project_mode()
    result = []
    for root in _campaign_roots():
        if root.is_dir():
            for p in root.iterdir():
                if scoped:
                    _check_project_tree(p, root.resolve())
                if (p / "state.md").is_file():
                    result.append(p)
    return sorted(result, key=lambda p: p.name.casefold())


def validate_name(name: str) -> str:
    if (not name or name in (".", "..") or "/" in name or "\\" in name
            or pathlib.PureWindowsPath(name).drive or any(ord(c) < 32 for c in name)):
        raise ValueError(f"Expected a single campaign name: {name!r}")
    return name


def filesystem_name(text: str) -> str:
    """Represent a UTF-8 game filename in the OS encoding used by pathlib."""
    if os.name == "nt":
        return text  # Windows accepts native Unicode paths.
    try:
        os.fsencode(text)
    except UnicodeEncodeError:
        return os.fsdecode(text.encode("utf-8", errors="surrogateescape"))
    return text


def path_text(path: str | pathlib.Path) -> str:
    """Convert native filenames to stable UTF-8 strings for JSON and workspace keys."""
    return os.fspath(path).encode("utf-8", "surrogateescape").decode("utf-8", "surrogateescape")


def _display_path(path: str | pathlib.Path) -> str:
    """Render surrogate-escaped POSIX filename bytes on the plugin's UTF-8 console."""
    return os.fspath(path).encode("utf-8", "surrogateescape").decode("utf-8", "backslashreplace")


def find_campaign(name: str) -> pathlib.Path:
    """Select the same valid save for reads and writes. Never provision a folder."""
    validate_name(name)
    component = filesystem_name(name)
    candidates = [root / component for root in _campaign_roots()]
    if is_project_mode():
        candidate = candidates[0]
        _check_project_tree(candidate, candidate.parent.resolve())
    saves = [p for p in candidates if (p / "state.md").is_file()]
    if len(saves) > 1:
        print(f"[paths] Multiple saves named {_display_path(name)!r}. Using {_display_path(saves[0])}. "
              f"Other locations: {', '.join(map(_display_path, saves[1:]))}. "
              "Use gm.py --data-root DIR to select another root.", file=sys.stderr)
    return saves[0] if saves else candidates[0]


campaign_dir = find_campaign


# ── System version selection (system-agnostic) ────────────────────────────
# A campaign declares an optional version string for its game system on the
# state.md header line, e.g.:
#
#     **System Version:** 2024
#
# The value is opaque to core — it is whatever the chosen game system uses to
# distinguish edition/ruleset (e.g. "2014" vs "2024" for D&D 5e, "1e" vs "2e"
# for some other system). When unset (legacy campaigns predating the field) a
# system-supplied default is returned. Core knows nothing about valid values;
# the system module owns that.

import re as _re

_SYSTEM_VERSION_PAT = _re.compile(
    r"\*\*System Version:\*\*\s*([^\s|]+)", _re.IGNORECASE
)


def campaign_system_version(name: str, default: str = "") -> str:
    """Return the campaign's declared system version, or `default` if unset.

    Reads the state.md header. Returns the empty string by default — callers
    that need a system-specific fallback should pass it explicitly (e.g.
    `campaign_system_version(name, default="2014")` from the dnd5e module).
    """
    state = find_campaign(name) / "state.md"
    if not state.exists():
        return default
    try:
        text = state.read_text(errors="replace", encoding="utf-8")
    except OSError:
        return default
    m = _SYSTEM_VERSION_PAT.search(text)
    if not m:
        return default
    return m.group(1).strip()


_SYSTEM_MODULE_PAT = _re.compile(
    r"\*\*System Module:\*\*\s*([^\s|]+)", _re.IGNORECASE
)


def campaign_system(name: str, default: str = "dnd5e") -> str:
    """Return the campaign's system *module* directory name, or `default` if unset.

    Reads a `**System Module:** <name>` header line from state.md, where `<name>`
    matches a directory under `systems/` (e.g. `dnd5e`, `shadowrun5e`). This is
    deliberately distinct from the human-readable `**System:**` label some
    campaigns carry (e.g. "D&D 5e") — that's for display, this is for resolution.
    Campaigns predating the field fall back to `default`, so nothing breaks.

    Also distinct from `campaign_system_version`, which returns the
    edition/ruleset string (e.g. "2014"); this returns which module owns the
    campaign.
    """
    state = find_campaign(name) / "state.md"
    if not state.exists():
        return default
    try:
        text = state.read_text(errors="replace", encoding="utf-8")
    except OSError:
        return default
    m = _SYSTEM_MODULE_PAT.search(text)
    if not m:
        return default
    return m.group(1).strip()


def resolve_system(campaign: str = "", override: str = "", default: str = "dnd5e") -> str:
    """Return the system module a script should apply rules for.

    An explicit `override` (a `--system` flag) wins; otherwise the campaign's
    `**System Module:**` header; otherwise `default`. Scripts that apply
    system-specific mechanics call this rather than assuming D&D 5e.
    """
    if override and override.strip():
        return override.strip().lower()
    if campaign and campaign.strip():
        if not (find_campaign(campaign.strip()) / "state.md").exists():
            # A mistyped -c would otherwise apply the default system's rules
            # with nothing on screen to say so.
            import sys
            print(f"warning: no campaign '{campaign.strip()}' (no state.md); "
                  f"applying {default} rules", file=sys.stderr)
        return campaign_system(campaign.strip(), default=default).lower()
    return default


def system_data_path(system: str, version: str = "", filename: str = "") -> pathlib.Path:
    """Writable rule cache under the active data root, separated by edition."""
    if not system or any(p in (".", "..") or "/" in p or "\\" in p or ":" in p
                         for p in (system, version, filename)):
        raise ValueError("System, edition and filename must be individual path components")
    root = _root()
    path = root / "rules" / system / version / filename
    if is_project_mode() and not path.resolve().is_relative_to(root):
        raise ValueError(f"Rule cache link leaves this project: {path_text(path)}")
    return path


# ── CLI passthrough ───────────────────────────────────────────────────────
# Useful from shell for procedural commands (e.g. /gm load migration check).
if __name__ == "__main__":
    if sys.argv[1:] == ["list"]:
        for saved in list_campaigns():
            print(f"{_display_path(saved.name)}\t{_display_path(saved)}")
        sys.exit(0)
    if len(sys.argv) >= 3 and sys.argv[1] == "campaign-system-version":
        default = sys.argv[3] if len(sys.argv) >= 4 else ""
        print(campaign_system_version(sys.argv[2], default=default))
        sys.exit(0)
    if len(sys.argv) >= 3 and sys.argv[1] == "system-data-path":
        system = sys.argv[2]
        version = sys.argv[3] if len(sys.argv) >= 4 else ""
        filename = sys.argv[4] if len(sys.argv) >= 5 else ""
        print(_display_path(system_data_path(system, version, filename)))
        sys.exit(0)
    if len(sys.argv) >= 2 and sys.argv[1] == "runtime-dir":
        print(_display_path(runtime_dir()))
        sys.exit(0)
    if len(sys.argv) >= 2 and sys.argv[1] == "skill-root":
        print(_display_path(skill_root()))
        sys.exit(0)
    if len(sys.argv) >= 3 and sys.argv[1] == "campaign-dir":
        print(_display_path(find_campaign(sys.argv[2])))
        sys.exit(0)
    if len(sys.argv) >= 2 and sys.argv[1] == "campaigns-dir":
        print(_display_path(campaigns_dir()))
        sys.exit(0)
    if len(sys.argv) >= 2 and sys.argv[1] == "characters-dir":
        print(_display_path(characters_dir()))
        sys.exit(0)
    if len(sys.argv) >= 2 and sys.argv[1] == "data-root":
        print(_display_path(_root()))
        sys.exit(0)
    if len(sys.argv) >= 2 and sys.argv[1] == "mode":
        print("project" if is_project_mode() else "global")
        sys.exit(0)
    print(
        "usage:\n"
        "  python3 paths.py campaign-system-version <campaign-name> [default]\n"
        "  python3 paths.py system-data-path <system> [version] [filename]\n"
        "  python3 paths.py runtime-dir\n"
        "  python3 paths.py skill-root\n"
        "  python3 paths.py campaign-dir <campaign-name>\n"
        "  python3 paths.py campaigns-dir\n"
        "  python3 paths.py list\n"
        "  python3 paths.py characters-dir\n"
        "  python3 paths.py data-root\n"
        "  python3 paths.py mode",
        file=sys.stderr,
    )
    sys.exit(2)
