#!/usr/bin/env python3
"""
sync_srd.py — check upstream sources for updates and rebuild dnd5e_srd.json if stale

Compares the latest commit SHA on both upstream repos against the SHA recorded
in dnd5e_srd.json._meta. Rebuilds only if either source has new commits.

Usage:
    python3 sync_srd.py            # check and rebuild if stale
    python3 sync_srd.py --check    # check only, don't rebuild
    python3 sync_srd.py --force    # always rebuild regardless of SHAs
"""

import argparse
import json
import os
import re
import subprocess
import sys

from srd_cache import dataset_path, edition, github_sha as _latest_sha
BUILD_PY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "build_srd.py")

APIS = {
    "5e-bits":    "https://api.github.com/repos/5e-bits/5e-database/commits/main",
    "foundryvtt": "https://api.github.com/repos/foundryvtt/dnd5e/commits/master",
}


def _stored_meta(ruleset) -> dict:
    path = dataset_path(ruleset)
    if not path.is_file():
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    meta = data.get("_meta") if isinstance(data, dict) else None
    return meta if isinstance(meta, dict) else {}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("-c", "--campaign")
    parser.add_argument("--ruleset", choices=("2014", "2024"))
    args = parser.parse_args()
    try:
        ruleset = edition(args.campaign, args.ruleset)
    except ValueError as e:
        parser.error(str(e))
    meta = _stored_meta(ruleset)
    sources = meta.get("sources")
    if not isinstance(sources, dict):
        sources = {}

    if not meta:
        print("Dataset not found — will build from scratch.")
        stale = True
    elif args.force:
        print("--force: rebuilding regardless of upstream state.")
        stale = True
    else:
        print(f"Checking upstream sources…")
        stale = False
        for src, api_url in APIS.items():
            source = sources.get(src)
            stored_sha = source.get("sha") if isinstance(source, dict) else None
            if not isinstance(stored_sha, str) or not re.fullmatch(r"[a-f0-9]{40}", stored_sha):
                stored_sha = "missing or invalid"
            try:
                current_sha = _latest_sha(api_url)
            except (OSError, ValueError) as e:
                sys.exit(f"Could not check {src}: {e}. Existing D&D {ruleset} cache retained.")
            if stored_sha == current_sha:
                print(f"  {src:<12}  up to date  (sha {current_sha[:12]}…)")
            else:
                print(f"  {src:<12}  update needed  stored={stored_sha}  upstream={current_sha}")
                stale = True

    if args.check:
        print()
        print("Stale." if stale else "Up to date. No rebuild needed.")
        return

    if not stale:
        built_at = meta.get("built_at", "?")
        print(f"\nDataset is current (built {built_at}). Nothing to do.")
        print("Use --force to rebuild anyway.")
        return

    print("\nRebuilding dataset…")
    result = subprocess.run(
        [sys.executable, "-B", BUILD_PY, "--ruleset", ruleset],
        check=False,
    )
    if result.returncode == 0:
        print("\nSync complete.")
    else:
        print(f"\nBuild failed (exit {result.returncode}). Check output above.")
        sys.exit(result.returncode)


if __name__ == "__main__":
    main()
