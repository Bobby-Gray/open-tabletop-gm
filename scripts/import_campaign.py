#!/usr/bin/env python3
"""
import_campaign.py — extract raw text from a campaign source file for /gm import.

Supported input formats:
  .pdf      — PyMuPDF column-aware extraction.
              Multi-column books (most published modules) are de-columned by
              sorting text blocks into reading order, so chapter/section structure
              survives for segmentation. Falls back to poppler's pdftotext in
              reading-order mode when PyMuPDF is unavailable.
  .md       — read directly (plain markdown)
  .txt      — read directly
  .docx     — python-docx extraction

Usage:
  python3 import_campaign.py <filepath>            # print full extracted text
  python3 import_campaign.py <filepath> --info     # print file info + page/word count only
  python3 import_campaign.py <filepath> --chunk N  # print chunk N (~4000 words of Latin text,
                                                   #  ~6000 characters of CJK; line breaks kept)
  python3 import_campaign.py <filepath> --chunks   # print total number of chunks

Output is UTF-8 plain text, written to stdout. The GM maps this to campaign files.
"""

import argparse
import codecs
from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import unicodedata
import zipfile

# Force UTF-8 on stdout/stderr so non-Latin modules never fail on a C / GBK locale.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except Exception:
        pass

CHUNK_WORDS = 4000

# Chunks are measured in WEIGHT, not words or raw byte length, while guaranteeing
# character count <= CHUNK_WEIGHT == CHUNK_CHARS because every character weighs >= 1.
# Wide CJK/Hangul glyphs weigh 4 so 24,000 weight holds ~4,000 English words or
# ~6,000 CJK characters — comparable context reads either way.
CHUNK_WEIGHT = 24000
CHUNK_CHARS = CHUNK_WEIGHT
WIDE_WEIGHT = 4


def order_blocks(blocks, page_width, gutter_frac=0.05, min_col_share=0.15):
    """Sort text blocks into human reading order, de-columning multi-column pages.

    `blocks` is a list of (x0, y0, x1, y1, text) tuples (PyMuPDF block geometry).
    Returns the block texts in reading order.
    """
    blocks = [b for b in blocks if b[4] and b[4].strip()]
    if not blocks:
        return []
    if page_width <= 0:
        return [b[4] for b in sorted(blocks, key=lambda b: (round(b[1], 1), b[0]))]

    mid = page_width / 2.0
    tol = page_width * gutter_frac
    left, right, full = [], [], []
    for b in blocks:
        x0, x1 = b[0], b[2]
        if x0 < mid - tol and x1 > mid + tol:
            full.append(b)
        elif x1 <= mid + tol:
            left.append(b)
        elif x0 >= mid - tol:
            right.append(b)
        else:
            (left if (x0 + x1) / 2.0 < mid else right).append(b)

    total = len(blocks)
    threshold = max(1, min_col_share * total)
    if len(left) < threshold or len(right) < threshold:
        return [b[4] for b in sorted(blocks, key=lambda b: (round(b[1], 1), b[0]))]

    full_sorted = sorted(full, key=lambda b: b[1])
    band_edges = [(-float("inf"))] + [(f[1] + f[3]) / 2.0 for f in full_sorted] + [float("inf")]

    def cy(b):
        return (b[1] + b[3]) / 2.0

    ordered = []
    for i in range(len(full_sorted) + 1):
        lo, hi = band_edges[i], band_edges[i + 1]
        band_left = sorted((b for b in left if lo <= cy(b) < hi), key=lambda b: b[1])
        band_right = sorted((b for b in right if lo <= cy(b) < hi), key=lambda b: b[1])
        ordered.extend(b[4] for b in band_left)
        ordered.extend(b[4] for b in band_right)
        if i < len(full_sorted):
            ordered.append(full_sorted[i][4])
    return ordered


def _extract_pdf_pymupdf(path: str) -> str:
    """Column-aware extraction via PyMuPDF. Returns reading-order text or ''."""
    import fitz  # PyMuPDF
    doc = fitz.open(path)
    pages = []
    for page in doc:
        raw = page.get_text("blocks")
        blocks = [
            (b[0], b[1], b[2], b[3], b[4])
            for b in raw
            if len(b) >= 7 and b[6] == 0 and b[4] and b[4].strip()
        ]
        ordered = order_blocks(blocks, page.rect.width)
        if ordered:
            pages.append("\n\n".join(ordered))
    return "\n\n".join(pages)


def extract_pdf(path: str) -> str:
    """Extract PDF text in reading order.

    Primary path is PyMuPDF column-aware extraction. Falls back to poppler's
    `pdftotext` in reading-order mode (never `-layout`, which interleaves columns).
    """
    try:
        import fitz  # noqa: F401
        have_fitz = True
    except ImportError:
        have_fitz = False

    if have_fitz:
        try:
            text = _extract_pdf_pymupdf(path)
            if text.strip():
                return text
            print("[import] PyMuPDF returned no text; trying pdftotext.", file=sys.stderr)
        except Exception as e:
            print(f"[import] PyMuPDF extraction failed ({e}); trying pdftotext.", file=sys.stderr)

    try:
        result = subprocess.run(
            ["pdftotext", path, "-"],
            capture_output=True, encoding="utf-8", text=True, timeout=60,
        )
        if result.returncode == 0 and result.stdout.strip():
            if not have_fitz:
                print(
                    "[import] Using pdftotext fallback. For reliable multi-column "
                    "extraction, initialize PDF support with gm.py --prepare pdf.",
                    file=sys.stderr,
                )
            return result.stdout
    except FileNotFoundError:
        pass

    raise RuntimeError(
        "PDF extraction failed. Initialize PDF support with gm.py --prepare pdf "
        "or provide poppler's pdftotext."
    )


def strip_obsidian_frontmatter(text: str) -> str:
    """Remove YAML frontmatter block (common in markdown files)."""
    if text.startswith("---"):
        end = text.find("---", 3)
        if end != -1:
            return text[end + 3:].lstrip()
    return text


strip_frontmatter = strip_obsidian_frontmatter


def extract_docx(path: str) -> str:
    try:
        from docx import Document
        from docx.opc.exceptions import PackageNotFoundError
    except ImportError as exc:
        raise RuntimeError("DOCX support is unavailable. Initialize it with gm.py --prepare docx.") from exc
    try:
        doc = Document(path)
    except (PackageNotFoundError, zipfile.BadZipFile, KeyError, ValueError) as exc:
        raise ValueError(f"Cannot read Word document {path}: {exc}") from exc
    return "\n\n".join(p.text for p in doc.paragraphs if p.text.strip())


def read_source(path, encoding=None):
    """Return decoded text, the codec actually used, and the original byte digest."""
    path = Path(path)
    ext = path.suffix.lower()
    if ext in (".pdf", ".docx"):
        if encoding and encoding != ext[1:]:
            raise ValueError("--encoding applies to plain-text and Markdown sources")
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        reader = extract_pdf if ext == ".pdf" else extract_docx
        return reader(str(path)), ext[1:], digest.hexdigest()
    raw = path.read_bytes()
    if not encoding:
        encoding = "utf-8"
        for marks, codec in (((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE), "utf-32"),
                             ((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE), "utf-16"),
                             ((codecs.BOM_UTF8,), "utf-8-sig")):
            if raw.startswith(marks):
                encoding = codec
                break
    try:
        encoding = codecs.lookup(encoding).name
        text = raw.decode(encoding).removeprefix("\ufeff")
        if "\x00" in text:
            raise ValueError("decoded text contains NUL characters")
    except (LookupError, UnicodeError, ValueError) as exc:
        raise ValueError(f"Cannot decode {path.name} as {encoding}. Supply the book's "
                         f"original encoding, e.g. --encoding gb18030. {exc}") from exc
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if ext in (".md", ".txt", ".markdown"):
        text = strip_obsidian_frontmatter(text)
    return text, encoding, hashlib.sha256(raw).hexdigest()


def extract(path: str, encoding=None) -> str:
    return read_source(path, encoding)[0]


def word_count(text: str) -> int:
    return len(text.split())


def _weight(ch: str) -> int:
    return WIDE_WEIGHT if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def text_weight(text: str) -> int:
    return sum(_weight(ch) for ch in text)


def split_chunks(text: str, budget: int = CHUNK_WEIGHT) -> list:
    """Split text into chunks of at most `budget` weight, on line boundaries.

    Lines are kept whole, newlines included, so "".join(chunks) == text. A
    single line heavier than the budget is cut by characters rather than
    returned oversized.
    """
    chunks, cur, cur_w = [], [], 0
    for line in text.splitlines(keepends=True):
        w = text_weight(line)
        if w > budget:
            for c in line:
                cw = _weight(c)
                if cur and cur_w + cw > budget:
                    chunks.append("".join(cur))
                    cur, cur_w = [], 0
                cur.append(c)
                cur_w += cw
            continue
        if cur and cur_w + w > budget:
            chunks.append("".join(cur))
            cur, cur_w = [], 0
        cur.append(line)
        cur_w += w
    if cur:
        chunks.append("".join(cur))
    return chunks or [""]


def chunk_text(text: str, chunk_index: int) -> str:
    """Return chunk N (0-indexed), with the source's line structure intact."""
    chunks = split_chunks(text)
    if chunk_index < 0 or chunk_index >= len(chunks):
        return ""
    return chunks[chunk_index]


def total_chunks(text: str) -> int:
    return len(split_chunks(text))


def _format_info(path, wc, characters, chunks):
    ext = os.path.splitext(path)[1].lower()
    lines = [
        f"File:   {os.path.basename(path)}",
        f"Type:   {ext or 'unknown'}",
        f"Words:  {wc:,}",
        f"Chars:  {characters:,}",
        f"Chunks: {chunks}  (--chunk 0 through --chunk {chunks - 1})",
    ]
    return "\n".join(lines)


def file_info(path: str, text: str) -> str:
    return _format_info(path, word_count(text), len(text), total_chunks(text))


def _fingerprint(path):
    stat = path.stat()
    return [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns]


def _saved_encoding(campaign):
    """Older ledgers only recorded the normalized text hash."""
    from paths import find_campaign

    ledger = find_campaign(campaign) / ".import-progress.sqlite3"
    if ledger.is_file():
        with closing(sqlite3.connect(ledger)) as db:
            if any(row[1] == "encoding" for row in db.execute("PRAGMA table_info(source)")):
                row = db.execute("SELECT encoding FROM source").fetchone()
                return row[0] if row else None
    return None


@contextmanager
def source_index(args):
    """Cache extraction and indexed chunks by physical source within the active scope."""
    src = Path(args.filepath).resolve(strict=True)
    encoding = args.encoding
    cache = ":memory:"
    if args.campaign:
        from paths import runtime_dir
        encoding = encoding or _saved_encoding(args.campaign)
        directory = runtime_dir() / "imports"
        directory.mkdir(parents=True, exist_ok=True)
        key = hashlib.sha256(os.fsencode(src)).hexdigest()
        cache = directory / (key + ".sqlite3")
    with closing(sqlite3.connect(cache, timeout=120)) as db:
        db.execute("BEGIN IMMEDIATE")
        signature = _fingerprint(src)
        db.execute("CREATE TABLE IF NOT EXISTS metadata (id INTEGER PRIMARY KEY, value TEXT NOT NULL)")
        db.execute("CREATE TABLE IF NOT EXISTS parts (n INTEGER PRIMARY KEY, body TEXT NOT NULL, sha TEXT NOT NULL)")
        row = db.execute("SELECT value FROM metadata WHERE id=1").fetchone()
        meta = json.loads(row[0]) if row else {}
        if (meta.get("fingerprint") != signature
                or encoding not in (meta.get("requested"), meta.get("encoding"))):
            text, actual_encoding, raw_sha = read_source(src, encoding)
            if not text.strip():
                raise ValueError("Extracted text is empty. The source may be an image-only PDF.")
            parts = split_chunks(text)
            if _fingerprint(src) != signature:
                raise ValueError("The book changed during extraction. Retry with a stable source file.")
            meta = {"fingerprint": signature, "requested": encoding, "encoding": actual_encoding,
                    "raw_sha": raw_sha, "sha": hashlib.sha256(text.encode()).hexdigest(),
                    "words": word_count(text), "chars": len(text), "count": len(parts)}
            db.execute("DELETE FROM parts")
            db.executemany("INSERT INTO parts VALUES (?, ?, ?)",
                           ((n, body, hashlib.sha256(body.encode()).hexdigest())
                            for n, body in enumerate(parts)))
            db.execute("INSERT OR REPLACE INTO metadata VALUES (1, ?)", (json.dumps(meta),))
        # Keep one consistent index visible throughout a delivered chunk and its receipt.
        try:
            yield db, meta
        finally:
            db.commit()


def import_step(args, meta, index, *, delivered=False):
    from paths import find_campaign
    from corpus_check import CHAPTER_ID, check_layout, indexed_ids
    from model_routing import agy_model

    camp = find_campaign(args.campaign)
    ledger = camp / ".import-progress.sqlite3"
    count = meta["count"]
    digest = meta["sha"]
    status = {"status": "new", "model": None, "encoding": meta["encoding"], "total_chunks": count,
              "completed": {}, "pending": list(range(count)), "next_chunk": 0}
    if not ledger.exists() and not args.prepare:
        if args.progress:
            return status
        raise ValueError("Start this import with --prepare and the player's chosen --model")
    if args.prepare:
        camp.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(ledger)
    try:
        with db:
            # Serialize progress with publication. An interrupted transaction can
            # be retried with the same source, chapter IDs and model selection.
            db.execute("BEGIN" if args.progress or (args.chunk is not None and not delivered) else "BEGIN IMMEDIATE")
            if args.prepare:
                db.execute("CREATE TABLE IF NOT EXISTS source "
                           "(sha TEXT PRIMARY KEY, model TEXT NOT NULL, published INTEGER DEFAULT 0, "
                           "raw_sha TEXT, encoding TEXT)")
                db.execute("CREATE TABLE IF NOT EXISTS reads (n INTEGER PRIMARY KEY, sha TEXT NOT NULL)")
                db.execute("CREATE TABLE IF NOT EXISTS chunks "
                           "(n INTEGER PRIMARY KEY, chapters TEXT NOT NULL)")
            columns = [r[1] for r in db.execute("PRAGMA table_info(source)")]
            source = db.execute("SELECT sha, model, published FROM source").fetchone()
            if not source:
                if not args.prepare:
                    raise ValueError("Initialize this import with --prepare")
                if (camp / "source-index.md").exists():
                    raise ValueError("This campaign already has a published source index")
                model = args.model or "inherit"
                db.execute("INSERT INTO source(sha, model) VALUES (?, ?)", (digest, model))
                source = (digest, model, False)
            original = db.execute("SELECT raw_sha FROM source").fetchone()[0] if "raw_sha" in columns else None
            if source[0] != digest or (original and original != meta["raw_sha"]):
                raise ValueError("The source has changed. Resume with the original file.")
            if not original and (args.prepare or delivered or args.complete is not None or args.publish):
                if "raw_sha" not in columns:
                    db.execute("ALTER TABLE source ADD COLUMN raw_sha TEXT")
                    db.execute("ALTER TABLE source ADD COLUMN encoding TEXT")
                db.execute("UPDATE source SET raw_sha=?, encoding=?", (meta["raw_sha"], meta["encoding"]))
            if args.model and agy_model(args.model) != agy_model(source[1]):
                raise ValueError(f"This import already uses {source[1]!r}. Resume with that selection.")
            status.update(status="published" if source[2] else "in_progress", model=source[1])
            done = {n: json.loads(ids) for n, ids in db.execute("SELECT n, chapters FROM chunks ORDER BY n")}
            if delivered:
                chunk_hash = index.execute("SELECT sha FROM parts WHERE n=?", (args.chunk,)).fetchone()[0]
                db.execute("INSERT OR IGNORE INTO reads VALUES (?, ?)", (args.chunk, chunk_hash))
            if args.complete is not None:
                n = args.complete
                if n not in range(count):
                    raise ValueError(f"Chunk {n} is out of range")
                receipt = db.execute("SELECT sha FROM reads WHERE n=?", (n,)).fetchone()
                chunk_hash = index.execute("SELECT sha FROM parts WHERE n=?", (n,)).fetchone()[0]
                if not receipt or receipt[0] != chunk_hash:
                    raise ValueError(f"Read --chunk {n} with --campaign before marking it complete")
                ids = list(dict.fromkeys(args.chapter))
                if not ids or any(not re.fullmatch(CHAPTER_ID, cid) for cid in ids):
                    raise ValueError("--complete requires one or more valid --chapter IDs")
                if n in done and done[n] != ids:
                    if source[2]:
                        raise ValueError("Published chapter mappings cannot be changed")
                    if not args.remap:
                        raise ValueError(f"Chunk {n} already covers {done[n]}. Use --remap to revise it.")
                for cid in ids:
                    path = camp / "source" / (cid + ".md")
                    if not path.is_file() or not path.read_text(encoding="utf-8").strip():
                        raise ValueError(f"Write chapter source/{cid}.md before completing chunk {n}")
                db.execute("INSERT INTO chunks VALUES (?, ?) ON CONFLICT(n) DO UPDATE "
                           "SET chapters=excluded.chapters", (n, json.dumps(ids)))
                done[n] = ids
            pending = [n for n in range(count) if n not in done]
            status.update(completed=done, pending=pending, next_chunk=pending[0] if pending else None)
            if args.publish:
                if pending:
                    raise ValueError(f"Unprocessed source chunks: {pending}")
                published = camp / "source-index.md"
                draft = camp / "source-index.draft.md"
                # If publication was interrupted after the rename, recheck the
                # published file and finish the transaction on the next call.
                index = draft if not source[2] and draft.is_file() else published
                if not index.is_file():
                    raise ValueError("Write source-index.draft.md before publishing")
                code, issues = check_layout(camp, index)
                covered = {cid for ids in done.values() for cid in ids}
                indexed = indexed_ids(index.read_text(encoding="utf-8"))
                if covered != indexed:
                    issues.append(f"Chunk coverage and index differ: {sorted(covered ^ indexed)}")
                if code or issues:
                    raise ValueError("\n".join(issues))
                if index == draft:
                    os.replace(draft, published)
                db.execute("UPDATE source SET published=1")
                status["status"] = "published"
        return status
    finally:
        db.close()


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Extract text from a campaign source file.")
    parser.add_argument("filepath", help="Path to the source file")
    parser.add_argument("--encoding", help="Source text encoding when UTF-8 or a Unicode BOM is insufficient")
    parser.add_argument("-c", "--campaign", help="Campaign owning this import")
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--prepare", action="store_true", help="Initialize a resumable import")
    actions.add_argument("--progress", action="store_true", help="Report saved model and pending chunks")
    actions.add_argument("--complete", type=int, metavar="N", help="Record the chapters written for chunk N")
    actions.add_argument("--publish", action="store_true", help="Validate every chunk and publish the draft index")
    parser.add_argument("--model", help="Record the player's choice on --prepare, or verify it on a campaign step")
    parser.add_argument("--chapter", action="append", default=[], metavar="ID",
                        help="A source chapter written for --complete, repeatable")
    parser.add_argument("--remap", action="store_true",
                        help="Revise a completed chunk's chapter list before publication")
    actions.add_argument("--info", action="store_true", help="Print file info only")
    actions.add_argument("--chunks", action="store_true", help="Print total chunk count")
    actions.add_argument("--chunk", type=int, default=None, metavar="N",
                        help="Print chunk N (0-indexed; ~4000 words or ~6000 CJK characters)")
    args = parser.parse_args(argv)
    ledger_action = args.prepare or args.progress or args.complete is not None or args.publish
    if ledger_action and not args.campaign:
        parser.error("Specify --campaign for import progress")
    if args.model and not (args.campaign and (ledger_action or args.chunk is not None)):
        parser.error("--model requires a campaign import step")
    if args.chapter and args.complete is None:
        parser.error("Specify --chapter when completing a chunk")
    if args.remap and args.complete is None:
        parser.error("--remap requires --complete N and the updated --chapter IDs")

    return args


def main():
    args = parse_args()
    ledger_action = args.prepare or args.progress or args.complete is not None or args.publish
    try:
        with source_index(args) as (index, meta):
            if ledger_action or (args.campaign and args.chunk is not None):
                status = import_step(args, meta, index)
                if ledger_action:
                    print(json.dumps(status, ensure_ascii=False))
                    return
            if args.info:
                print(_format_info(args.filepath, meta["words"], meta["chars"], meta["count"]))
            elif args.chunks:
                print(meta["count"])
            elif args.chunk is not None:
                row = index.execute("SELECT body FROM parts WHERE n=?", (args.chunk,)).fetchone()
                if row is None:
                    raise ValueError(f"chunk {args.chunk} out of range (max: {meta['count'] - 1})")
                chunk = row[0]
                print(chunk, end="" if chunk.endswith("\n") else "\n", flush=True)
                if args.campaign:
                    import_step(args, meta, index, delivered=True)
            else:
                for (body,) in index.execute("SELECT body FROM parts ORDER BY n"):
                    print(body, end="")
                print()
    except (OSError, ValueError, RuntimeError, sqlite3.Error, subprocess.SubprocessError) as e:
        sys.exit(f"Import: {e}")


if __name__ == "__main__":
    main()
