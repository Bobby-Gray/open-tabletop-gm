#!/usr/bin/env python3
"""
corpus_check.py — validate the lazy-corpus layout of a structured (imported) campaign.

A structured campaign created by `/gm import` keeps the full source as a
lazily-loaded reference layer:

  <campaign>/
    arc.md              # full act/chapter tree (chapter ids like "1.1")
    source-index.md     # chapter-id -> source file -> one-line scope
    source/<id>.md      # one file per chapter, holding that chapter's source text

This linter checks that the three stay consistent:
  - every chapter id referenced in source-index.md has a source/<id>.md file
  - every source/<id>.md file is referenced by source-index.md (no orphans)
  - arc.md exists when a source layer is present
  - (advisory) flags any chapter source file large enough that reading it on
    demand would weigh on the per-load context

Exit 0 = clean (or not a lazy-corpus campaign); exit 1 = problems found.

Usage:
  python3 corpus_check.py --campaign <name>
"""

import argparse
import os
from pathlib import Path
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import paths  # noqa: E402
from import_campaign import CHUNK_WEIGHT, text_weight

CHAPTER_ID = r"[\w][\w.\-]*"
_REF = re.compile(rf"source/({CHAPTER_ID})\.md")
_ARC_ID = re.compile(
    rf"""^\s*(?:-\s*)?(id|chapter_id|current_chapter)\s*:\s*["']?({CHAPTER_ID})""",
    re.MULTILINE | re.IGNORECASE)
_CHAPTER_HEADING = re.compile(
    r"^(?:#{1,6}\s+|[-*]\s+)(?:chapter\s+)?(\d+(?:\.\d+)+[A-Za-z]?)(?=[\s:：)\]—–-]|$)",
    re.MULTILINE | re.IGNORECASE)
_INDEX_ROW = re.compile(rf"^\s*(?:[-*]\s+|\|\s*)`?({CHAPTER_ID})`?\s*[:|]")
LARGE_CHAPTER_WEIGHT = 3 * CHUNK_WEIGHT


def indexed_ids(index_text: str) -> set:
    return set(_REF.findall(index_text))


def arc_source_pairs(content):
    """Collect each YAML chapter record's own ID and source_ref, in either field order."""
    records, stack = [], []
    for line in content.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indent = len(line) - len(line.lstrip())
        while stack and indent <= stack[-1][0]:
            stack.pop()
        body = line.strip()
        if body.startswith("- "):
            record = {}
            records.append(record)
            stack.append((indent, record))
            body = body[2:].lstrip()
        if stack:
            key, _, value = body.partition(":")
            if key in ("id", "chapter_id", "source_ref"):
                stack[-1][1][key] = value.split("#", 1)[0].strip().strip("\"'")
    for record in records:
        cid = record.get("id") or record.get("chapter_id")
        if cid and "source_ref" in record:
            for ref in _REF.findall(record["source_ref"]):
                yield cid, ref


def size_warnings(campaign: str) -> list:
    return _size_problems(paths.find_campaign(campaign) / "source")


def _size_problems(source_dir: Path) -> list:
    problems = []
    for p in sorted(source_dir.glob("*.md")):
        contents = p.read_text(encoding="utf-8")
        if not contents.strip():
            problems.append(f"empty chapter source/{p.name}")
            continue
        weight = text_weight(contents)
        if weight > LARGE_CHAPTER_WEIGHT:
            problems.append(f"oversized chapter source/{p.name}: {weight:,} weighted characters "
                            f"(limit {LARGE_CHAPTER_WEIGHT:,}). Split this chapter and update its references.")
    return problems


def check_layout(camp: Path, index: Path) -> tuple[int, list]:
    source_dir = camp / "source"
    if not source_dir.exists() and not index.exists():
        return 0, [f"{camp.name}: no source layer — nothing to check"]
    problems = []
    index_text = index.read_text(encoding="utf-8") if index.is_file() else ""
    refs = _REF.findall(index_text)
    indexed = set(refs)
    if not indexed:
        problems.append(f"{index.name} missing or references no source/<id>.md files")
    if len(indexed) != len(refs):
        problems.append(f"{index.name} lists a chapter more than once")
    for line in index_text.splitlines():
        row, ref = _INDEX_ROW.match(line), _REF.search(line)
        if row and ref and row[1] != ref[1]:
            problems.append(f"{index.name} chapter '{row[1]}' points to source/{ref[1]}.md")
    on_disk = {p.stem for p in source_dir.glob("*.md")}
    for cid in sorted(indexed - on_disk):
        problems.append(f"indexed chapter '{cid}' has no source/{cid}.md")
    for cid in sorted(on_disk - indexed):
        problems.append(f"orphan source file source/{cid}.md not in {index.name}")

    arc = camp / "arc.md"
    if not arc.is_file():
        problems.append("arc.md is missing")
    else:
        content = arc.read_text(encoding="utf-8")
        for cid, ref in arc_source_pairs(content):
            if cid != ref:
                problems.append(f"arc.md chapter '{cid}' points to source/{ref}.md")
        fields = _ARC_ID.findall(content)
        ids = [cid for field, cid in fields if field.lower() != "current_chapter"]
        declared = set(ids) | set(_CHAPTER_HEADING.findall(content))
        if len(ids) != len(set(ids)):
            problems.append("arc.md declares a chapter ID more than once")
        tree = declared or indexed_ids(content)
        for cid in sorted(indexed - tree):
            problems.append(f"indexed chapter '{cid}' is missing from the arc.md chapter tree")
        pointers = indexed_ids(content) | {cid for _, cid in fields}
        for cid in sorted((tree | pointers) - indexed):
            problems.append(f"arc.md refers to chapter '{cid}' absent from {index.name}")
    problems.extend(_size_problems(source_dir))
    return (1 if problems else 0), problems


def check(campaign: str) -> tuple[int, list]:
    camp = paths.find_campaign(campaign)
    if not camp.is_dir():
        return 1, [f"campaign not found: {campaign}"]
    return check_layout(camp, camp / "source-index.md")


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate lazy-corpus layout.")
    parser.add_argument("--campaign", required=True)
    args = parser.parse_args()

    code, messages = check(args.campaign)
    for m in messages:
        print(m)
    if code == 0 and not any("nothing to check" in m for m in messages):
        print(f"{args.campaign}: lazy-corpus layout OK")
    return code


if __name__ == "__main__":
    sys.exit(main())
