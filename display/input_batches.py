"""Durable FIFO of player actions shared by the display, CLI and PTY readers."""
import contextlib
import json
import pathlib
import sqlite3

from runtime_paths import rt


def campaign():
    try:
        return pathlib.Path(rt(".campaign")).read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return ""


def _insert(db, entries):
    return db.execute("INSERT INTO batches(scope, entries) VALUES (?, ?)", (campaign(), json.dumps(entries))).lastrowid


@contextlib.contextmanager
def _transaction():
    db = sqlite3.connect(rt("player-input.sqlite3"), timeout=10, isolation_level=None)
    try:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS batches (
            id INTEGER PRIMARY KEY AUTOINCREMENT, scope TEXT NOT NULL, entries TEXT, consumer TEXT)""")
        db.execute("CREATE TABLE IF NOT EXISTS imports (filename TEXT, stamp TEXT, PRIMARY KEY(filename, stamp))")
        # Older displays used these two files. Commit the import before removing an
        # original, so a crash on either side of the commit preserves each batch once.
        originals = []
        for name in (".input_queue", "player_input.json"):
            path = pathlib.Path(rt(name))
            try:
                stat = path.stat()
                raw = path.read_text(encoding="utf-8").strip()
            except FileNotFoundError:
                continue
            stamp = f"{stat.st_ino}/{stat.st_mtime_ns}/{stat.st_size}"
            if db.execute("INSERT OR IGNORE INTO imports VALUES (?, ?)", (name, stamp)).rowcount:
                try:
                    entries = json.loads(raw)
                except ValueError:
                    entries = [raw] if raw else []
                if entries:
                    _insert(db, entries if isinstance(entries, list) else [raw])
            originals.append((path, stat))
        yield db
        db.commit()
        for path, stat in originals:
            try:
                current = path.stat()
                if (current.st_ino, current.st_mtime_ns, current.st_size) == (stat.st_ino, stat.st_mtime_ns, stat.st_size):
                    path.unlink(missing_ok=True)
            except FileNotFoundError:
                pass
    finally:
        db.close()  # rolls back on failed delivery


def enqueue(entries):
    with _transaction() as db:
        return _insert(db, entries)


def pending():
    with _transaction() as db:
        rows = db.execute("SELECT entries FROM batches WHERE scope=? AND entries IS NOT NULL ORDER BY id", (campaign(),))
        return [entry for (payload,) in rows for entry in json.loads(payload)]


def _next(db, consumer, scope):
    row = db.execute("SELECT id, entries, consumer FROM batches WHERE scope=? AND entries IS NOT NULL ORDER BY id LIMIT 1", (scope,)).fetchone()
    if row is None:
        return None
    batch_id, payload, owner = row
    if owner and owner != consumer:
        return None
    return {"batch_id": batch_id, "entries": json.loads(payload)}


def claim(consumer, scope=None):
    """Retrying a claim returns the same ID until acknowledged; other readers wait."""
    if not consumer:
        raise ValueError("A consumer ID is required")
    with _transaction() as db:
        batch = _next(db, consumer, campaign() if scope is None else scope)
        if batch:
            db.execute("UPDATE batches SET consumer=? WHERE id=?", (consumer, batch["batch_id"]))
        return batch


def acknowledge(batch_id, consumer):
    """Retain an ID/owner receipt for idempotent retries, discarding delivered text."""
    with _transaction() as db:
        row = db.execute("SELECT consumer FROM batches WHERE id=?", (batch_id,)).fetchone()
        if not consumer or not row or row[0] != consumer:
            return False
        db.execute("UPDATE batches SET entries=NULL WHERE id=?", (batch_id,))
        return True


def release(batch_id, consumer):
    """Return an undelivered claim to the FIFO head after an explicit handover."""
    with _transaction() as db:
        return bool(db.execute("UPDATE batches SET consumer=NULL WHERE id=? AND consumer=? AND entries IS NOT NULL",
                               (batch_id, consumer)).rowcount)


def deliver(write, scope=None):
    """Serialize legacy single-call readers and acknowledge only after write/flush."""
    with _transaction() as db:
        batch = _next(db, None, campaign() if scope is None else scope)
        if batch:
            write(batch)
            db.execute("DELETE FROM batches WHERE id=?", (batch["batch_id"],))
        return bool(batch)


def lines(batch):
    result = []
    for entry in batch["entries"]:
        if isinstance(entry, str):
            result.extend(entry.splitlines())
        elif isinstance(entry, dict) and str(entry.get("text", "")).strip():
            result.append(f"[{entry.get('character', 'Player')}]: {entry['text']}")
    return result
