"""Build an allowlisted release, install it for AGY, or inspect an installation."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import uuid

sys.dont_write_bytecode = True
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import gm_runtime as gm
import paths
from paths import read_json, write_json

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
PLUGIN_NAME = "agy-tabletop-gm"
SKILL_NAME = "gm"
ALLOWLIST = "release-files.txt"
RELEASE = "release-info.json"
REPOSITORY = "https://github.com/Ninzero/open-tabletop-gm"


def default_target_root() -> Path:
    return Path(os.environ.get("AGY_HOME") or Path.home() / ".gemini" / "config").expanduser().resolve()


def target_path(root: Path, mode: str) -> Path:
    return root / ("plugins" if mode == "plugin" else "skills") / (PLUGIN_NAME if mode == "plugin" else SKILL_NAME)


def project_install_root(project: Path) -> Path:
    # The final plugin or skill may be a deliberate developer link. Its parent,
    # the installation lock and every file we may append to belong to the project.
    root = gm.project_path(project, ".agents")
    for name in ("plugins", "skills", ".agy-tabletop-gm.lock"):
        gm.project_path(project, ".agents", name)
    gm.project_path(project, ".gitignore")
    return root


def _receipt(root: Path, mode: str) -> Path:
    return root / f".agy-tabletop-gm-{mode}.json"


def _hash(file: Path) -> str:
    return hashlib.sha256(file.read_bytes()).hexdigest()


def _listed(source: Path) -> list[str]:
    names = (source / ALLOWLIST).read_text(encoding="utf-8").splitlines()
    for name in names:
        p = Path(name)
        if (not name or name == "." or p.is_absolute() or ".." in p.parts or "\\" in name
                or p.as_posix() != name or name == RELEASE):
            raise ValueError(f"Invalid release entry {name!r}")
    if len(names) != len(set(names)) or ALLOWLIST not in names:
        raise ValueError(f"Invalid {ALLOWLIST}")
    if (source / ".git").exists():
        ignored = subprocess.run(["git", "-C", str(source), "check-ignore", "--no-index", "-z", "--stdin"],
                                 input=b"".join(os.fsencode(n) + b"\0" for n in names),
                                 capture_output=True)
        if ignored.returncode not in (0, 1):
            raise RuntimeError(f"Git ignore check failed: {os.fsdecode(ignored.stderr)}")
        if ignored.stdout:
            blocked = ", ".join(os.fsdecode(n) for n in ignored.stdout.split(b"\0") if n)
            raise ValueError(f"Git ignores release entries: {blocked}. Release was not built.")
    return names


def build_release(source: Path, stage: Path, mode: str = "plugin") -> dict:
    source = source.resolve()
    manifest = read_json(source / "plugin.json")
    version = (source / "VERSION").read_text(encoding="utf-8").strip()
    if manifest.get("name") != PLUGIN_NAME or manifest.get("version") != version:
        raise ValueError("Source manifest identity/version differs from VERSION")
    entries = {}
    for name in _listed(source):
        file = source / name
        if file.resolve() != file or not file.is_file():
            raise ValueError(f"Release entry is missing or symlinked: {name}")
        relative = name
        if mode == "skill":
            if name.startswith("skills/gm/"):
                relative = name.removeprefix("skills/gm/")
            elif name.split("/")[0] not in {"scripts", "systems", "templates", "display",
                                             "data", "docs", "VERSION", "LICENSE"}:
                continue
        dest = stage / relative
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(file, dest)
        entries[relative] = _hash(dest)
    info = {"name": PLUGIN_NAME, "mode": mode, "version": version,
            "repository": manifest.get("repository", REPOSITORY), "files": entries}
    write_json(stage / RELEASE, info)
    inspect_layout(stage, mode)
    return info


def inspect_layout(dest: Path, mode: str) -> str:
    version = (dest / "VERSION").read_text(encoding="utf-8").strip()
    skill = dest / "skills" / "gm" if mode == "plugin" else dest
    if mode == "plugin":
        manifest = read_json(dest / "plugin.json")
        if (manifest.get("name") != PLUGIN_NAME or manifest.get("version") != version
                or not (dest / manifest["logo"]).is_file()):
            raise ValueError(f"Invalid installed manifest: {dest}")
        for path in ("agents/companion.md", "hooks.json"):
            if not (dest / path).is_file():
                raise ValueError(f"Missing {path} at {dest}")
    entry = (skill / "SKILL.md").read_text(encoding="utf-8")
    if "name: gm" not in entry or len(entry) > 8500 or not (skill / "references" / "gm-core.md").is_file():
        raise ValueError(f"Invalid gm skill at {skill}")
    if not (dest / "scripts" / "gm.py").is_file():
        raise ValueError(f"Missing command launcher at {dest}")
    return version


def verify_copy(dest: Path, mode: str) -> dict:
    """Verify all owned files before replacing anything. Foreign content stays put."""
    info = read_json(dest / RELEASE)
    if info.get("name") != PLUGIN_NAME or info.get("mode") != mode or not isinstance(info.get("files"), dict):
        raise ValueError(f"Unrecognized release at {dest}")
    files = info["files"]
    allowed = {Path(name) for name in files} | {Path(RELEASE)}
    dirs = {parent for file in allowed for parent in file.parents}
    for item in dest.rglob("*"):
        rel = item.relative_to(dest)
        if item.is_symlink() or (rel not in dirs if item.is_dir() else rel not in allowed):
            raise ValueError(f"Preserved user content at {item}. Move it before replacing this installation.")
    for name, digest in files.items():
        rel = Path(name)
        if rel.is_absolute() or ".." in rel.parts or rel.as_posix() != name:
            raise ValueError(f"Invalid managed path: {name!r}")
        item = dest / rel
        if not item.is_file() or _hash(item) != digest:
            raise ValueError(f"Preserved installation with a changed managed file: {item}")
    return info


def ownership(root: Path, mode: str) -> dict | None:
    dest = target_path(root, mode)
    receipt = _receipt(root, mode)
    record = read_json(receipt) if receipt.exists() else {}
    if dest.is_symlink():
        if record.get("kind") != "link" or paths.path_text(dest.resolve(strict=False)) != record.get("source"):
            raise ValueError(f"Preserved unknown symlink: {dest}")
        return record
    if not dest.exists():
        return None
    if not dest.is_dir() or not (dest / RELEASE).is_file():
        raise ValueError(f"Preserved unowned installation target: {dest}")
    if record and (record.get("kind") not in ("copy", "native") or record.get("release") != _hash(dest / RELEASE)):
        raise ValueError(f"Installation receipt does not match {dest}")
    info = verify_copy(dest, mode)
    if record:
        return record
    # A release installed directly with "agy plugin install ." has no external receipt.
    native_root = (Path.home() / ".gemini" / "config").resolve()
    if mode != "plugin" or root.resolve() != native_root:
        raise ValueError(f"Preserved installation without an ownership receipt: {dest}")
    return {"kind": "native", "version": info["version"]}


def _remove_owned(path: Path):
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.exists():
        shutil.rmtree(path)


def _transaction(root: Path, mode: str) -> Path:
    return root / f".agy-tabletop-gm-{mode}.transaction"


def _begin_transaction(root: Path, mode: str, journal: dict) -> None:
    # Publish the recovery directory only after its journal is durable.
    with tempfile.TemporaryDirectory(prefix=".agy-gm-journal-", dir=root) as tmp:
        prepared = Path(tmp) / "transaction"
        prepared.mkdir()
        write_json(prepared / "journal.json", journal)
        prepared.replace(_transaction(root, mode))


def _snapshot(file: Path) -> str | None:
    if file.is_symlink():
        raise ValueError(f"Unexpected symlink: {file}")
    return file.read_bytes().decode("utf-8") if file.exists() else None


def _restore(file: Path, contents: str | None) -> None:
    if contents is None:
        file.unlink(missing_ok=True)
    else:
        paths.write_bytes_atomic(file, contents.encode("utf-8"))


def _project_ownership(root: Path) -> dict:
    record = _receipt(root, "project")
    if not record.exists():
        return {}
    state = read_json(record)
    if (state.get("name") != PLUGIN_NAME or "original" not in state
            or not isinstance(state.get("installed_hash"), str)):
        raise ValueError(f"Preserved unrecognized project receipt: {record}")
    return state


def _update_marker(root: Path, mode: str, config: dict | None) -> None:
    marker = root / paths.PROJECT_CONFIG_NAME
    record = _receipt(root, "project")
    state = _project_ownership(root)
    current = _snapshot(marker)
    managed = bool(state and current is not None and state["installed_hash"] == _hash(marker))
    original = state["original"] if managed else current
    if config is None:
        other = "skill" if mode == "plugin" else "plugin"
        sibling = target_path(root, other)
        if sibling.exists() or sibling.is_symlink():
            if not managed:
                return
            config = paths.read_project_config(marker)
            config["mode"] = other
        else:
            # Older installations have no proof of marker ownership. A later user
            # edit also supersedes the installer's snapshot and stays in place.
            if managed:
                _restore(marker, original)
            if state:
                record.unlink()
            return
    write_json(marker, config)
    write_json(record, {"name": PLUGIN_NAME, "original": original, "installed_hash": _hash(marker)})


def recover(root: Path, mode: str) -> None:
    txn = _transaction(root, mode)
    if not txn.exists():
        return
    if txn.is_symlink() or not txn.is_dir():
        raise ValueError(f"Preserved unrecognized installation transaction: {txn}")
    if not (txn / "journal.json").exists():
        # Older installers could stop immediately after mkdir, or while writing
        # the first temporary file. No live files had moved at that point.
        if (txn / "previous").exists() or (txn / "previous").is_symlink():
            raise ValueError(f"Interrupted installation has a backup but no journal: {txn}")
        saved = root / f".{PLUGIN_NAME}.interrupted-{uuid.uuid4().hex}"
        txn.replace(saved)
        print(f"Preserved unfinished journal at {paths.path_text(saved)}", file=sys.stderr)
        return
    journal = read_json(txn / "journal.json")
    dest = target_path(root, mode)
    if journal.get("target") != paths.path_text(dest):
        raise ValueError(f"Preserved unrecognized installation transaction: {txn}")
    if not (txn / "done").exists():
        old = txn / "previous"
        if (old.exists() or old.is_symlink()) or not journal["had_target"]:
            if dest.exists() or dest.is_symlink():
                # Never delete a partial/foreign result after an interrupted host install.
                saved = root / f".{dest.name}.interrupted-{uuid.uuid4().hex}"
                dest.replace(saved)
                print(f"Preserved interrupted installation at {paths.path_text(saved)}", file=sys.stderr)
            if old.exists() or old.is_symlink():
                old.replace(dest)
        if "marker" in journal:
            _restore(root / paths.PROJECT_CONFIG_NAME, journal["marker"])
            _restore(_receipt(root, "project"), journal["marker_receipt"])
        elif "config" in journal:
            cfg_path = root / paths.PROJECT_CONFIG_NAME
            if journal["config"] is None:
                cfg_path.unlink(missing_ok=True)
            else:
                write_json(cfg_path, journal["config"])
        receipt = _receipt(root, mode)
        if journal["receipt"] is None:
            receipt.unlink(missing_ok=True)
        else:
            write_json(receipt, journal["receipt"])
    _remove_owned(txn)


def _host_validate(dest: Path) -> dict | None:
    agy = shutil.which("agy")
    if not agy:
        return None
    result = subprocess.run([agy, "plugin", "validate", str(dest), "--strict", "--json"],
                            capture_output=True, text=True, encoding="utf-8")
    if result.returncode:
        raise ValueError(f"AGY validation failed: {result.stdout} {result.stderr}")
    counts = json.loads(result.stdout)["components"]
    if any(counts.get(key, 0) < 1 for key in ("skills", "agents", "hooks")):
        raise ValueError(f"AGY discovery missing a component: {counts}")
    return counts


def deploy(source: Path, root: Path, mode: str, kind: str, *, project: bool = False,
           data_dir: str = "") -> Path:
    if project:
        root = project_install_root(root.parent)
    dest = target_path(root, mode)
    linked = source if mode == "plugin" else source / "skills" / "gm"
    if not dest.is_symlink() and not (source / RELEASE).is_file() and dest.resolve() in (source.resolve(), linked.resolve()):
        if kind == "link":
            return dest
        raise ValueError(f"Preserved live source tree: {dest}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with gm.file_lock(root / ".agy-tabletop-gm.lock"):
        # Both layouts share the project marker, so an interrupted sibling
        # operation must be recovered before either installer touches it.
        for layout in (("plugin", "skill") if project else (mode,)):
            recover(root, layout)
        old = ownership(root, mode)
        if kind == "uninstall" and old is None:
            return dest
        config = None
        if project and kind != "uninstall":
            config, data = project_settings(root, data_dir)
            config["mode"] = mode
            for sub in ("campaigns", "characters", ".runtime"):
                (data / sub).mkdir(parents=True, exist_ok=True)
            _ignore_runtime(root.parent, data)
        txn = _transaction(root, mode)
        receipt = _receipt(root, mode)
        with tempfile.TemporaryDirectory(prefix=".agy-gm-stage-", dir=dest.parent) as temp:
            stage = Path(temp) / PLUGIN_NAME
            version = ""
            if kind in ("copy", "native"):
                stage.mkdir()
                release = build_release(source, stage, mode)
                version = release["version"]
                if mode == "plugin":
                    _host_validate(stage)
            elif kind == "link":
                version = inspect_layout(source, "plugin")
            journal = {"target": paths.path_text(dest), "had_target": old is not None,
                       "receipt": read_json(receipt) if receipt.exists() else None}
            if project:
                _project_ownership(root)
                journal["marker"] = _snapshot(root / paths.PROJECT_CONFIG_NAME)
                journal["marker_receipt"] = _snapshot(_receipt(root, "project"))
            _begin_transaction(root, mode, journal)
            try:
                if old:
                    dest.replace(txn / "previous")
                if kind == "native":
                    subprocess.run(["agy", "plugin", "install", str(stage)], check=True)
                    verify_copy(dest, mode)
                    if _hash(dest / RELEASE) != _hash(stage / RELEASE):
                        raise ValueError("AGY installed a different release")
                elif kind == "copy":
                    stage.replace(dest)
                elif kind == "link":
                    dest.symlink_to(linked.resolve(), target_is_directory=True)
                if kind == "uninstall":
                    receipt.unlink(missing_ok=True)
                else:
                    record = {"name": PLUGIN_NAME, "kind": kind, "version": version}
                    if kind == "link":
                        record["source"] = paths.path_text(linked.resolve())
                    else:
                        record["release"] = _hash(dest / RELEASE)
                    write_json(receipt, record)
                if project:
                    _update_marker(root, mode, config)
                (txn / "done").touch()
            finally:
                recover(root, mode)
    return dest


def project_settings(root: Path, value: str) -> tuple[dict, Path]:
    cfg_path = root / paths.PROJECT_CONFIG_NAME
    cfg = paths.read_project_config(cfg_path) if cfg_path.exists() else {"version": 1}
    stored = paths.path_text(value) if value else cfg.get("data_root") or "data"
    data = paths.checked_project_data_root(root.parent, stored)
    cfg["data_root"] = paths.path_text(data.relative_to(root.parent.resolve()).as_posix())
    return cfg, data


def _ignore_runtime(project: Path, data: Path) -> None:
    f = project / ".gitignore"
    if (not f.is_file() and not (project / ".git").exists()) or not data.is_relative_to(project):
        return
    entry = paths.path_text((data.relative_to(project) / ".runtime").as_posix()) + "/"
    old = f.read_text(encoding="utf-8") if f.exists() else ""
    if entry.rstrip("/") in {line.strip().strip("/") for line in old.splitlines()}:
        return
    with f.open("a", encoding="utf-8") as out:
        if old and not old.endswith("\n"):
            out.write("\n")
        out.write(entry + "\n")


def doctor(root: Path, project: Path | None) -> int:
    print(f"Source:      {paths.path_text(PLUGIN_ROOT)} (version {(PLUGIN_ROOT / 'VERSION').read_text(encoding='utf-8').strip()})")
    issues = []
    found = False
    for mode in ("plugin", "skill"):
        dest = target_path(root, mode)
        if _transaction(root, mode).exists():
            issues.append(f"Interrupted {mode} installation. Rerun the installer to recover it.")
        if not dest.exists() and not dest.is_symlink():
            continue
        found = True
        try:
            if dest.is_symlink() and not dest.exists():
                raise ValueError(f"Broken {mode} symlink at {dest}")
            owner = ownership(root, mode)
            link = dest.is_symlink()
            if link and mode == "skill":
                version = inspect_layout(dest.resolve().parents[1], "plugin")
            else:
                version = inspect_layout(dest, mode)
            print(f"Installed:   {mode} {'symlink' if link else 'copy'} {paths.path_text(dest)} (version {version}, {owner['kind']})")
            if mode == "plugin":
                components = _host_validate(dest)
                print(f"Discovery:   {components or 'AGY CLI unavailable; files checked locally'}")
                if not project and root == (Path.home() / ".gemini" / "config").resolve() and components:
                    listing = subprocess.run(["agy", "plugin", "list", "--json"], check=True,
                                             capture_output=True, text=True, encoding="utf-8")
                    if not any(p["name"] == PLUGIN_NAME and p.get("enabled") and p.get("version") == version
                               and "gm" in p.get("skills", []) and "companion" in p.get("agents", [])
                               for p in json.loads(listing.stdout)):
                        raise ValueError(f"AGY did not discover enabled plugin version {version}")
        except (OSError, ValueError, RuntimeError, KeyError, subprocess.CalledProcessError) as exc:
            issues.append(str(exc))
    if not found:
        issues.append(f"No installation found under {root}")
    if project and not (root / paths.PROJECT_CONFIG_NAME).is_file():
        issues.append(f"Missing project marker under {root}")
    env_dir = gm.environment_dir(project) if project else gm.global_environment_dir()
    python = gm.interpreter(env_dir)
    print(f"Python:      {paths.path_text(python)}")
    if found:
        if not gm.ready(python):
            issues.append("Supported dedicated Python or PyYAML unavailable. Run scripts/gm.py --prepare core.")
        else:
            # Exercise the installed command with the same interpreter that will save the game.
            for mode in ("plugin", "skill"):
                dest = target_path(root, mode)
                if not dest.exists():
                    continue
                code = (dest.resolve().parents[1] if mode == "skill" and dest.is_symlink() else dest)
                try:
                    with tempfile.TemporaryDirectory() as campaign:
                        smoke = subprocess.run([str(python), "-B", str(code / "scripts/graph_extract_deterministic.py"),
                                               "--campaign-dir", campaign], capture_output=True,
                                               timeout=15, env=paths.child_env())
                    if smoke.returncode or smoke.stdout.strip() != b"[]":
                        issues.append(f"Installed graph command failed with {python}: "
                                      + smoke.stderr.decode("utf-8", errors="replace").strip())
                except (OSError, subprocess.TimeoutExpired) as exc:
                    issues.append(f"Could not run installed graph command: {exc}")
    print(f"Campaigns:   {paths.path_text(paths.campaigns_dir())}")
    if issues:
        for issue in issues:
            print(f"ERROR: {paths.path_text(issue)}", file=sys.stderr)
        return 1
    print("Doctor:      OK")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("plugin", "skill"), default="plugin")
    style = parser.add_mutually_exclusive_group()
    style.add_argument("--link", action="store_true")
    style.add_argument("--copy", action="store_true")
    location = parser.add_mutually_exclusive_group()
    location.add_argument("--target-root", type=Path)
    location.add_argument("--project", type=Path)
    parser.add_argument("--data-dir", default="")
    parser.add_argument("--yes", action="store_true", help="Accept the printed Python installation plan")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--release-dir", type=Path, help="Build into a new or empty directory")
    action.add_argument("--doctor", action="store_true")
    action.add_argument("--uninstall", action="store_true")
    args = parser.parse_args(argv)
    project = args.project.expanduser().resolve() if args.project else None
    if args.data_dir and project is None:
        parser.error("--data-dir requires --project")
    if args.doctor and not project and not args.target_root:
        ctx = paths.project_context()
        project = ctx["project_root"] if ctx else None
    root = project / ".agents" if project else (args.target_root or default_target_root()).expanduser().resolve()
    old_ws = os.environ.get("AGY_GM_WORKSPACE")
    if project:
        os.environ["AGY_GM_WORKSPACE"] = str(project)
    try:
        if args.release_dir:
            target = args.release_dir.expanduser().resolve()
            if target.exists() and (not target.is_dir() or any(target.iterdir())):
                raise ValueError(f"Release output must be new or empty: {target}")
            target.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
                stage = Path(tmp) / PLUGIN_NAME
                stage.mkdir()
                build_release(PLUGIN_ROOT, stage)
                _host_validate(stage)
                if target.exists():
                    target.rmdir()
                stage.replace(target)
            print(f"Release: {paths.path_text(target)}")
            return 0
        if project:
            root = project_install_root(project)
        if args.doctor:
            return doctor(root, project)
        dest = target_path(root, args.mode)
        kind = "link" if args.link else "copy"
        if not args.copy and not args.link and not project and not args.target_root and not os.getenv("AGY_HOME") and args.mode == "plugin":
            kind = "native"
        if args.uninstall:
            kind = "uninstall"
        if kind == "link" and not dest.is_symlink() and dest.resolve() == PLUGIN_ROOT.resolve():
            print(f"Already installed in place at {paths.path_text(dest)}")
            return 0
        cfg = data = None
        if project:
            cfg, data = project_settings(root, args.data_dir)
        if kind != "uninstall":
            active_data = data or gm.global_environment_dir().parents[1]
            code = (PLUGIN_ROOT if kind == "link" else dest).resolve()
            if code.is_relative_to(active_data) or active_data.is_relative_to(code):
                raise ValueError(f"Campaign data and plugin installation overlap: {active_data}, {code}")
            if kind == "native" and not shutil.which("agy"):
                raise ValueError("AGY CLI is required for native installation")
            # Check target ownership before setting up any dependencies.
            if not _transaction(root, args.mode).exists():
                ownership(root, args.mode)
            env_dir = gm.environment_dir(project) if project else gm.global_environment_dir()
            gm.prepare(env_dir, yes=args.yes, installer=True)
        installed = deploy(PLUGIN_ROOT, root, args.mode, kind, project=bool(project), data_dir=args.data_dir)
        print(f"{'Removed' if kind == 'uninstall' else 'Installed'} {args.mode} ({kind}): {paths.path_text(installed)}")
        if data:
            print(f"Campaign data: {paths.path_text(data)}")
        return 0
    except gm.SetupRequired as exc:
        print(exc, file=sys.stderr)
        print("Review the plan, then rerun interactively or pass --yes to approve it.", file=sys.stderr)
        return 3
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.CalledProcessError) as exc:
        print(f"ERROR: {paths.path_text(str(exc))}", file=sys.stderr)
        return 2
    finally:
        if project and old_ws is None:
            os.environ.pop("AGY_GM_WORKSPACE", None)
        elif project:
            os.environ["AGY_GM_WORKSPACE"] = old_ws


if __name__ == "__main__":
    raise SystemExit(main())
