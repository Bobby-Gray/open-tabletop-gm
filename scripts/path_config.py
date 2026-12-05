"""
path_config.py — view and configure campaign data root.

Usage:
    python3 path_config.py [--project <dir>]                  # show current paths
    python3 path_config.py [--project <dir>] set <path>       # persist data root
    python3 path_config.py [--project <dir>] reset            # reset to default

In global mode, persists AGY_GM_CAMPAIGN_ROOT to the user's shell rc on
macOS/Linux or via `setx` on Windows. In project mode (detected via
AGY_GM_WORKSPACE / `.agents/agy-gm-project.json` / `--project`), updates
`data_root` inside `.agents/agy-gm-project.json` without touching shell rc.
"""
import argparse
import os
import pathlib
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

from gm import file_lock
from paths import (PROJECT_CONFIG_NAME, _root, campaigns_dir, characters_dir, list_campaigns,
                   checked_project_data_root, filesystem_name, path_text, project_context, read_json,
                   read_project_config, write_json)

ENV_VAR = "AGY_GM_CAMPAIGN_ROOT"
SHELLRC_CANDIDATES = [
    pathlib.Path("~/.zshrc").expanduser(),
    pathlib.Path("~/.bashrc").expanduser(),
    pathlib.Path("~/.bash_profile").expanduser(),
]
EXPORT_RE = re.compile(
    r'^\s*export\s+(?:AGY_GM_CAMPAIGN_ROOT|GM_CAMPAIGN_ROOT)=.*\n?', re.MULTILINE
)


def _is_windows() -> bool:
    return os.name == "nt"


def _shellrc() -> pathlib.Path:
    shell = os.environ.get("SHELL", "")
    if "zsh" in shell:
        return pathlib.Path("~/.zshrc").expanduser()
    if "bash" in shell:
        for p in (pathlib.Path("~/.bashrc").expanduser(),
                  pathlib.Path("~/.bash_profile").expanduser()):
            if p.exists():
                return p
    for p in SHELLRC_CANDIDATES:
        if p.exists():
            return p
    return pathlib.Path("~/.zshrc").expanduser()


def show() -> None:
    raw_agy = os.environ.get(ENV_VAR, "").strip()
    raw_legacy = os.environ.get("GM_CAMPAIGN_ROOT", "").strip()
    ctx = project_context()
    root = _root()
    cdir = campaigns_dir()
    chdir = characters_dir()
    n_campaigns = len(list_campaigns())
    n_chars = len(list(chdir.glob("*.md"))) if chdir.exists() else 0
    if ctx is not None:
        source = f"project install — {path_text(ctx['config_path'])}"
    elif raw_agy:
        source = f"from {ENV_VAR}"
    elif raw_legacy:
        source = "from GM_CAMPAIGN_ROOT (legacy)"
    else:
        source = f"default — {ENV_VAR} not set"
    print(f"Campaign root: {path_text(root)}  ({source})")
    print(f"  campaigns/   → {path_text(cdir)}  ({n_campaigns} campaigns)")
    print(f"  characters/  → {path_text(chdir)}  ({n_chars} characters)")
    if not (raw_agy or raw_legacy):
        if ctx is not None:
            print(f"  Tip: /gm path <new-path> updates data_root in {path_text(ctx['config_path'])}")
        else:
            print("  Tip: /gm path <new-path> to move data (e.g. ~/Dropbox/gm)")


def _set_windows(target: pathlib.Path) -> None:
    result = subprocess.run(
        ["setx", ENV_VAR, str(target)],
        capture_output=True, text=True, encoding="utf-8",
    )
    if result.returncode != 0:
        sys.stderr.write(result.stderr or "setx failed\n")
        raise SystemExit(result.returncode)
    print(f"Set {ENV_VAR}={path_text(target)}")
    print("Persisted via setx (user environment).")
    print("Open a new terminal for the change to take effect.")


def _set_unix(target: pathlib.Path) -> None:
    rc = _shellrc()
    if "\n" in str(target) or "\r" in str(target):
        raise ValueError("A shell profile export requires a single-line path")
    line = f"export {ENV_VAR}={shlex.quote(path_text(target))}"
    existing = rc.read_text(encoding="utf-8") if rc.exists() else ""
    if EXPORT_RE.search(existing):
        # Update existing line(s) in-place cleanly, collapsing legacy alias
        new_text = EXPORT_RE.sub("", existing)
        sep = "" if new_text.endswith("\n") or not new_text else "\n"
        new_text = f"{new_text}{sep}{line}\n"
    else:
        sep = "" if existing.endswith("\n") or not existing else "\n"
        new_text = f"{existing}{sep}{line}\n"
    rc.write_text(new_text, encoding="utf-8")
    print(f"Set {ENV_VAR}={path_text(target)}")
    print(f"Persisted to {path_text(rc)}")
    print(f"Run: {line}  (or open a new shell)")


def _write_project_data_root(ctx: dict, stored_value: str) -> None:
    cfg_path = ctx["config_path"]
    with file_lock(cfg_path.parent / ".agy-tabletop-gm.lock"):
        cfg = read_project_config(cfg_path)
        cfg.setdefault("version", 1)
        cfg.setdefault("mode", ctx.get("mode", "plugin"))
        cfg["data_root"] = path_text(stored_value)
        write_json(cfg_path, cfg)


def _set_project(ctx: dict, new: str) -> None:
    proj_root = ctx["project_root"].resolve()
    target = checked_project_data_root(proj_root, new)
    target.mkdir(parents=True, exist_ok=True)
    for sub in ("campaigns", "characters", ".runtime"):
        (target / sub).mkdir(parents=True, exist_ok=True)
    stored = target.relative_to(proj_root).as_posix()
    _write_project_data_root(ctx, stored)
    print(f"Set project data_root={path_text(stored)}  (resolved: {path_text(target)})")
    print(f"Updated {path_text(ctx['config_path'])}")


def _reset_project(ctx: dict) -> None:
    checked_project_data_root(ctx["project_root"], "data")
    _write_project_data_root(ctx, "data")
    resolved = (ctx["project_root"].resolve() / "data").resolve()
    print(f"Reset project data_root=data  (resolved: {path_text(resolved)})")
    print(f"Updated {path_text(ctx['config_path'])}")


def migrate_project(destination: str) -> None:
    """Explicitly copy durable saves from the project's previous external data root."""
    ctx = project_context()
    if ctx is None:
        raise ValueError("Select a project installation with --project")
    project = ctx["project_root"].resolve()
    target = checked_project_data_root(project, destination)
    marker = ctx["config_path"]
    with file_lock(marker.parent / ".agy-tabletop-gm.lock"):
        config = read_project_config(marker)
        source = (project / pathlib.Path(filesystem_name(config.get("data_root") or "data")).expanduser()).resolve()
        receipt = target / ".agy-gm-migration.json"
        if source == target and target.is_dir():
            if receipt.exists() and read_json(receipt).get("project") == path_text(project):
                receipt.unlink()
            print(f"Project already uses {path_text(target)}")
            return
        if source.is_relative_to(project) or not source.is_dir():
            raise ValueError("The project marker must identify an existing external save root")
        identity = {"project": path_text(project), "source": path_text(source)}
        if target.is_relative_to(source) or (target.exists() and not target.is_dir()):
            raise ValueError("Choose an unused project destination outside the source")
        if receipt.exists():
            if read_json(receipt) != identity:
                raise ValueError("This destination belongs to a different migration")
        else:
            if target.exists() and any(target.iterdir()):
                raise ValueError("Choose an empty project destination")
            target.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=target.parent) as staging:
                staged = pathlib.Path(staging) / "data"
                staged.mkdir()
                for name in ("campaigns", "characters", ".name_registry.json", ".name_registry_config.json"):
                    item = source / name
                    if item.is_symlink() or (item.is_dir() and any(p.is_symlink() for p in item.rglob("*"))):
                        raise ValueError(f"Resolve linked save files in {item} before migration")
                    if item.is_dir():
                        shutil.copytree(item, staged / name)
                    elif item.is_file():
                        shutil.copy2(item, staged / name)
                write_json(staged / receipt.name, identity)
                if target.exists():
                    target.rmdir()
                staged.rename(target)
        config["data_root"] = path_text(target.relative_to(project).as_posix())
        write_json(marker, config)
        receipt.unlink()
    print(f"Copied saves to {path_text(target)}; original saves remain at {path_text(source)}")


def set_path(new: str, force_project: bool = False) -> None:
    ctx = project_context()
    if ctx is not None:
        _set_project(ctx, new)
        return
    target = pathlib.Path(new).expanduser().resolve()
    target.mkdir(parents=True, exist_ok=True)
    if _is_windows():
        _set_windows(target)
    else:
        _set_unix(target)


def _reset_windows() -> None:
    removed = False
    for var in (ENV_VAR, "GM_CAMPAIGN_ROOT"):
        result = subprocess.run(
            ["reg", "delete", "HKCU\\Environment", "/F", "/V", var],
            capture_output=True, text=True, encoding="utf-8",
        )
        if result.returncode == 0:
            print(f"Removed {var} from user environment.")
            removed = True
    if removed:
        print("Open a new terminal for the change to take effect.")
    else:
        print("No persisted value found in user environment.")


def _reset_unix() -> None:
    rc = _shellrc()
    if not rc.exists():
        print(f"No persisted value (no {path_text(rc)}).")
        return
    text = rc.read_text(encoding="utf-8")
    if not EXPORT_RE.search(text):
        print(f"No {ENV_VAR} or GM_CAMPAIGN_ROOT line found in {path_text(rc)}.")
        return
    cleaned = EXPORT_RE.sub("", text)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    rc.write_text(cleaned, encoding="utf-8")
    print(f"Removed {ENV_VAR} from {path_text(rc)}.")
    print(f"Run: unset {ENV_VAR} GM_CAMPAIGN_ROOT  (or open a new shell)")


def reset(force_project: bool = False) -> None:
    ctx = project_context()
    if ctx is not None:
        _reset_project(ctx)
        return
    if _is_windows():
        _reset_windows()
    else:
        _reset_unix()


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    top_shared = argparse.ArgumentParser(add_help=False)
    top_shared.add_argument(
        "--project",
        default="",
        help="Target a project-level install directory containing .agents/agy-gm-project.json",
    )
    sub_shared = argparse.ArgumentParser(add_help=False)
    sub_shared.add_argument(
        "--project",
        default=argparse.SUPPRESS,
        help="Target a project-level install directory containing .agents/agy-gm-project.json",
    )
    p = argparse.ArgumentParser(parents=[top_shared])
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("show", parents=[sub_shared])
    s = sub.add_parser("set", parents=[sub_shared])
    s.add_argument("path")
    migrate = sub.add_parser("migrate", parents=[sub_shared], help="copy external campaign data into this project")
    migrate.add_argument("path")
    sub.add_parser("reset", parents=[sub_shared])
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    proj_arg = getattr(args, "project", "")
    prev_ws = os.environ.get("AGY_GM_WORKSPACE")
    prev_agy_root = os.environ.get(ENV_VAR)
    prev_legacy_root = os.environ.get("GM_CAMPAIGN_ROOT")
    if proj_arg:
        proj_dir = pathlib.Path(os.path.abspath(os.path.expanduser(proj_arg)))
        os.environ["AGY_GM_WORKSPACE"] = str(proj_dir)
        os.environ.pop(ENV_VAR, None)
        os.environ.pop("GM_CAMPAIGN_ROOT", None)
    try:
        if proj_arg and project_context() is None:
            print(
                f"ERROR: No project install found ({PROJECT_CONFIG_NAME}) under {proj_arg}",
                file=sys.stderr,
            )
            return 2
        force_proj = bool(proj_arg)
        if args.cmd == "set":
            set_path(args.path, force_project=force_proj)
        elif args.cmd == "migrate":
            migrate_project(args.path)
        elif args.cmd == "reset":
            reset(force_project=force_proj)
        else:
            show()
        return 0
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    finally:
        if proj_arg:
            for key, prev in (
                ("AGY_GM_WORKSPACE", prev_ws),
                (ENV_VAR, prev_agy_root),
                ("GM_CAMPAIGN_ROOT", prev_legacy_root),
            ):
                if prev is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = prev


if __name__ == "__main__":
    sys.exit(main())
