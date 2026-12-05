"""Check or update the installed copy, or fast-forward its linked checkout."""
from __future__ import annotations

import argparse
from pathlib import Path
import re
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
import plugin_install as installer

ROOT = Path(__file__).resolve().parents[1]


def git(directory: Path, *args: str) -> str:
    result = subprocess.run(["git", "-C", str(directory), *args], capture_output=True,
                            text=True, encoding="utf-8")
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or f"git {args[0]} returned {result.returncode}")
    return result.stdout.strip()


def confirm(args: argparse.Namespace) -> bool:
    if args.check:
        return False
    if args.yes:
        return True
    try:
        return input("Apply update? [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return False


def version(root: Path) -> tuple[int, ...]:
    raw = (root / "VERSION").read_text(encoding="utf-8").strip()
    if not re.fullmatch(r"\d+\.\d+\.\d+", raw):
        raise ValueError(f"Invalid release version: {raw!r}")
    return tuple(map(int, raw.split(".")))


def update_checkout(args: argparse.Namespace) -> int:
    branch = git(ROOT, "symbolic-ref", "--short", "HEAD")
    if not args.check and git(ROOT, "status", "--porcelain"):
        print("Local changes in the linked checkout. Preserve those changes before updating.", file=sys.stderr)
        return 3
    print(f"Linked checkout: {ROOT}, branch {branch}, origin {git(ROOT, 'remote', 'get-url', 'origin')}")
    git(ROOT, "fetch", "--quiet", "origin", branch)
    remote = "FETCH_HEAD"
    behind = int(git(ROOT, "rev-list", "--count", f"HEAD..{remote}"))
    if not behind:
        print("Up to date.")
        return 0
    print(git(ROOT, "log", "--oneline", f"HEAD..{remote}"))
    if confirm(args):
        print(git(ROOT, "merge", "--ff-only", remote))
        print("Start a new AGY session to load the update.")
    return 0


def update_copy(args: argparse.Namespace) -> int:
    info = installer.read_json(ROOT / installer.RELEASE)
    mode = info["mode"]
    root = ROOT.parents[1]
    if (info.get("name") != installer.PLUGIN_NAME or mode not in ("plugin", "skill")
            or installer.target_path(root, mode).resolve() != ROOT):
        raise ValueError("Run /gm update from the installed plugin or standalone skill")
    owner = installer.ownership(root, mode)
    print(f"Installed {owner['kind']} at {ROOT}, version {info['version']}, source {info['repository']}")
    with tempfile.TemporaryDirectory(prefix="agy-gm-update-") as tmp:
        source = args.source.expanduser().resolve() if args.source else Path(tmp) / "source"
        if not args.source:
            # Fetch into a disposable checkout, never mutate a live installation with Git.
            git(Path(tmp), "clone", "--quiet", "--depth", "1", "--", info["repository"], str(source))
        installed = version(ROOT)
        offered = version(source)
        if offered <= installed:
            print(f"No newer release (source version {'.'.join(map(str, offered))}).")
            return 0
        candidate = Path(tmp) / "validated"
        candidate.mkdir()
        proposed = installer.build_release(source, candidate)
        installer._host_validate(candidate)
        print(f"Available version: {proposed['version']}")
        if confirm(args):
            installer.deploy(candidate, root, mode, owner["kind"])
            print("Update installed. Start a new AGY session to load it.")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--check", action="store_true")
    action.add_argument("--yes", action="store_true")
    parser.add_argument("--source", type=Path, help="Check a local release/source directory for a copied installation")
    args = parser.parse_args(argv)
    try:
        print(f"Current version: {(ROOT / 'VERSION').read_text(encoding='utf-8').strip()}")
        if (ROOT / ".git").exists():
            if args.source:
                raise ValueError("Linked checkouts update from their Git origin")
            return update_checkout(args)
        if (ROOT / installer.RELEASE).is_file():
            return update_copy(args)
        raise ValueError(f"Missing release receipt. Use the installer from {installer.REPOSITORY}.")
    except (OSError, ValueError, RuntimeError, KeyError, subprocess.CalledProcessError) as exc:
        print(f"Update failed: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
