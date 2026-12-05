"""
name_registry.py — persistent cache of every character name ever used
across all campaigns under this account.

Storage: <AGY_GM_CAMPAIGN_ROOT|GM_CAMPAIGN_ROOT>/.name_registry.json (defaults
to ~/agy-tabletop-gm/.name_registry.json).

Purpose:
    1. Detect duplicate-name proposals at /gm new, /gm character new,
       /gm npc <new> time (consumed by Piece 2 — uniqueness check).
    2. Power the random-name path of /gm npc rename (Piece 3) — never
       pick a name already in the registry.
    3. Auditable footprint of who's been used where.

Schema per entry (keyed by slug):
    {
        "name": "Aldric Voss",
        "slug": "aldric_voss",
        "type": "npc" | "pc",
        "first_campaign": "campaign-name",
        "first_session": 1,
        "first_used": "YYYY-MM-DD",
        "currently_active_in": ["campaign-1", "campaign-2"],
        "retired_from": [
            {"campaign": "campaign-name", "replaced_by": "new_slug",
             "date": "YYYY-MM-DD"}
        ]
    }

CLI:
    python3 name_registry.py rebuild           # scan all campaigns
    python3 name_registry.py list [--campaign C] [--type npc|pc]
    python3 name_registry.py lookup <name>     # case-insensitive
    python3 name_registry.py add --name N --type T --campaign C --session N
    python3 name_registry.py retire --name N --campaign C [--replaced-by NEW]
"""
from __future__ import annotations

import argparse
import datetime
from functools import wraps
import json
import os
import pathlib
import re
import sys
import unicodedata

from gm import file_lock
from paths import (list_campaigns, find_campaign, characters_dir, _root, _default_root,
                   _legacy_default_root, _custom_root_raw, is_project_mode, read_json,
                   write_json, write_bytes_atomic, filesystem_name, path_text)


def _registry_path() -> pathlib.Path:
    return _root() / ".name_registry.json"


def _today() -> str:
    return datetime.date.today().isoformat()


def slug(name: str) -> str:
    """Lowercase, snake_case slug. Drop punctuation; collapse whitespace.

    Strips parenthetical content first so 'Vedra Ceth (V.C.)' and
    'Vedra Ceth' produce the same slug. Strips trailing/leading whitespace.
    """
    s = name.strip().lower()
    s = re.sub(r"\s*\([^)]*\)\s*", " ", s)  # drop parenthetical asides
    s = re.sub(r"[^\w\s]", "", s)            # drop remaining punctuation
    s = re.sub(r"\s+", "_", s).strip("_")    # collapse whitespace to _
    return s


def _legacy_file(name):
    if (not is_project_mode() and not _custom_root_raw() and not os.environ.get("AGY_GM_DATA_OVERRIDE")
            and _root() == _default_root()):
        path = _legacy_default_root() / name
        if path.is_file() and path.resolve() != (_root() / name).resolve():
            return path
    return None


def _load() -> dict:
    path = _registry_path()
    data = read_json(path) if path.exists() else {"version": 1, "entries": {}}
    legacy = _legacy_file(path.name)
    if not legacy or data.get("legacy_imported"):
        return data
    for key, old in read_json(legacy)["entries"].items():
        old_profiles = _profiles(old)
        for profile in old_profiles.values():
            profile["registered"] = True
        current = data["entries"].setdefault(key, old)
        if current is old:
            continue
        current_profiles = _profiles(current)
        inactive = {r["campaign"] for r in current.get("retired_from", [])}
        active = current.setdefault("currently_active_in", [])
        for campaign, old_profile in old_profiles.items():
            profile = current_profiles.setdefault(campaign, dict(old_profile))
            profile["aliases"] = list(dict.fromkeys(profile.get("aliases", []) + old_profile.get("aliases", [])))
            profile["registered"] = True
            if campaign in old.get("currently_active_in", []) and campaign not in inactive and campaign not in active:
                active.append(campaign)
        history = current.setdefault("retired_from", [])
        history.extend(r for r in old.get("retired_from", []) if r not in history)
        current["aliases"] = list(dict.fromkeys(a for p in current_profiles.values() for a in p.get("aliases", [])))
        if old.get("first_used") and old["first_used"] < (current.get("first_used") or "9999"):
            for field in ("first_used", "first_campaign", "first_session"):
                if field in old:
                    current[field] = old[field]
    data["legacy_imported"] = True
    return data


def _registry_config():
    name = ".name_registry_config.json"
    legacy = _legacy_file(name)
    config = read_json(legacy) if legacy else {}
    current = _root() / name
    if current.exists():
        config.update(read_json(current))
    return config


def _save(data: dict) -> None:
    data["updated"] = _today()
    p = _registry_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    if _legacy_file(".name_registry_config.json"):
        write_json(p.parent / ".name_registry_config.json", _registry_config())
    write_json(p, data)


def registry_lock():
    return file_lock(_root() / ".name_registry.lock")


def _locked(fn):
    @wraps(fn)
    def update(*args, **kwargs):
        with registry_lock():
            return fn(*args, **kwargs)
    return update


# ── Scanners ──────────────────────────────────────────────────────────────

_NPCS_TABLE_ROW = re.compile(r"^\|\s*([^|]+?)\s*\|", re.MULTILINE)
_NPC_HEADER = re.compile(r"^#{2,3}[ \t]+([^\n]+?)\s*$", re.MULTILINE)
_NPC_SECTIONS = {"personality", "relationships", "notes", "npcs", "npc index", "full npc entries",
                 "性格", "个性", "人际关系", "关系", "人物关系", "备注", "笔记", "人物索引", "角色索引"}
_CHARACTER_H1 = re.compile(r"^#\s+([^\n]+?)\s*$", re.MULTILINE)
_SESSION_COUNT = re.compile(r"\*\*Session count:\*\*\s*(\d+)")
_LAST_SESSION = re.compile(r"\*\*Last session:\*\*\s*(\d{4}-\d{2}-\d{2})")
_CREATED = re.compile(r"\*\*Created:\*\*\s*(\d{4}-\d{2}-\d{2})")


def _campaign_session_count(camp_dir: pathlib.Path) -> int:
    state = camp_dir / "state.md"
    if not state.exists():
        return 0
    m = _SESSION_COUNT.search(state.read_text(errors="replace", encoding="utf-8"))
    return int(m.group(1)) if m else 0


def campaign_npc_names(camp_dir: pathlib.Path) -> list[str]:
    """Read npcs.md table column 1 + npcs-full.md ### headers; return names."""
    names: list[str] = []
    npcs = camp_dir / "npcs.md"
    if npcs.exists():
        for row in _NPCS_TABLE_ROW.finditer(npcs.read_text(errors="replace", encoding="utf-8")):
            cell = row.group(1).strip()
            # Skip header rows ("Name" / "名字" / "姓名") and divider rows ("---")
            if not cell or cell.lower() in {"name", "名字", "姓名", "名称", "角色名"} or set(cell) <= {"-", " ", ":"}:
                continue
            names.append(cell)
    full = camp_dir / "npcs-full.md"
    if full.exists():
        for heading in _NPC_HEADER.finditer(full.read_text(encoding="utf-8-sig")):
            name = heading[1].strip()
            if name.casefold() not in _NPC_SECTIONS and not name.startswith("<"):
                names.append(name)
    return names


def campaign_pc_names(camp_dir: pathlib.Path) -> list[str]:
    """Read characters/*.md H1 line; return PC names."""
    pcs: list[str] = []
    char_dir = camp_dir / "characters"
    if not char_dir.exists():
        return pcs
    for f in sorted(char_dir.glob("*.md")):
        text = f.read_text(errors="replace", encoding="utf-8")
        m = _CHARACTER_H1.search(text)
        if m:
            pcs.append(m.group(1).strip())
    return pcs


def roster_file(name):
    key = slug(name)
    if not key:
        raise ValueError(f"Character name has no usable filename: {name!r}")
    return characters_dir() / filesystem_name(key + ".md")


def _sheet_name(sheet):
    match = _CHARACTER_H1.search(sheet.read_text(encoding="utf-8-sig"))
    if not match:
        raise ValueError(f"Give {sheet} a character name in its first-level heading")
    return match[1].strip()


def character_sheet(camp, name):
    for sheet in sorted((camp / "characters").glob("*.md")):
        if _sheet_name(sheet) == name:
            return sheet
    return None


def check_mirror(target, name):
    if target.is_symlink() or (target.exists() and _sheet_name(target) != name):
        raise ValueError(f"A different character already uses {target}")


@_locked
def sync(campaign):
    """Mirror named PC sheets and register the active cast of this campaign."""
    camp = find_campaign(campaign)
    if not (camp / "state.md").is_file():
        raise ValueError(f"Unknown campaign: {campaign}")
    data = _load()
    entries = data["entries"]
    session = _campaign_session_count(camp)
    names = [(n, "npc") for n in campaign_npc_names(camp)]
    mirrors = {}
    for sheet in sorted((camp / "characters").glob("*.md")):
        name = _sheet_name(sheet)
        target = roster_file(name)
        check_mirror(target, name)
        if target in mirrors:
            raise ValueError(f"Two campaign sheets share the same roster name: {name}")
        mirrors[target] = sheet
        names.append((name, "pc"))
    for name, kind in names:
        entry = entries.get(slug(name), {})
        if (campaign not in entry.get("currently_active_in", []) and
                any(r["campaign"] == campaign for r in entry.get("retired_from", []))):
            mirrors.pop(roster_file(name), None)
            continue
        _ensure_entry(entries, name, kind, campaign, session)
    for target, sheet in mirrors.items():
        contents = sheet.read_bytes()
        if not target.exists() or target.read_bytes() != contents:
            target.parent.mkdir(parents=True, exist_ok=True)
            write_bytes_atomic(target, contents)
    _save(data)
    return len(mirrors)


def _scan_campaign_graph(camp_dir: pathlib.Path) -> list[tuple[str, str]]:
    """Read graph.json node names + types — returns [(name, type), ...]."""
    g = camp_dir / "graph.json"
    if not g.exists():
        return []
    try:
        data = json.loads(g.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return []
    out = []
    for node in data.get("nodes", []):
        name = node.get("name") or node.get("label")
        ntype = node.get("type", "npc")
        # Only collect npc/pc nodes — places/factions/threads aren't characters
        if name and ntype in {"npc", "pc"}:
            out.append((name, ntype))
    return out


# ── Operations ────────────────────────────────────────────────────────────

def _profiles(entry):
    """Materialize the scoped identities of entries written by older versions."""
    if "campaigns" not in entry:
        tables = dict.fromkeys(entry.get("currently_active_in", []))
        tables.update((r["campaign"], None) for r in entry.get("retired_from", []) if r.get("campaign"))
        entry["campaigns"] = {
            c: {"type": entry["type"], "aliases": list(entry.get("aliases", [])), "registered": True}
            for c in tables
        }
    return entry["campaigns"]


def _ensure_entry(entries: dict, name: str, ntype: str,
                  campaign: str, session: int) -> dict:
    s = slug(name)
    e = entries.setdefault(s, {
        "name": name, "slug": s, "type": ntype,
        "first_campaign": campaign, "first_session": session,
        "first_used": _today(), "currently_active_in": [], "retired_from": [],
    })
    profiles = _profiles(e)
    if campaign not in e.get("currently_active_in", []):
        e.setdefault("currently_active_in", []).append(campaign)
    profile = profiles.setdefault(campaign, {"type": ntype, "aliases": []})
    if ntype == "pc":
        profile["type"] = "pc"  # a PC sheet outranks a prose NPC mention at the same table
    return e


def _views(entry, campaign=None):
    profiles = _profiles(entry)
    for name in entry.get("currently_active_in", []):
        if not campaign or campaign == name:
            profile = profiles.get(name, {"type": entry["type"], "aliases": []})
            yield {**entry, **profile, "currently_active_in": [name]}


def _rebuild() -> dict:
    """Refresh scanned names while preserving registrations, aliases and retirements."""
    data = _load()
    old_entries = data.get("entries", {})
    new_entries: dict = {}

    campaign_count = 0
    for camp in list_campaigns():
        if not camp.is_dir() or camp.name.startswith("."):
            continue
        if ".backup-" in camp.name:
            continue
        campaign_count += 1
        sess = _campaign_session_count(camp)

        for name in campaign_npc_names(camp):
            _ensure_entry(new_entries, name, "npc", path_text(camp.name), sess)
        for name in campaign_pc_names(camp):
            _ensure_entry(new_entries, name, "pc", path_text(camp.name), sess)
        for name, ntype in _scan_campaign_graph(camp):
            _ensure_entry(new_entries, name, ntype, path_text(camp.name), sess)

    # Rebuilding canonical names cannot infer player-declared aliases or manual registrations.
    for s, old in old_entries.items():
        target = new_entries.get(s)
        if target is None:
            if old.get("retired_from") or any(v.get("aliases") or v.get("registered") for v in _profiles(old).values()):
                new_entries[s] = old
            continue
        target["retired_from"] = old.get("retired_from", [])
        for field in ("first_used", "first_campaign", "first_session"):
            if field in old:
                target[field] = old[field]
        retired = {r["campaign"] for r in target["retired_from"]} - set(old.get("currently_active_in", []))
        target["currently_active_in"] = [c for c in target["currently_active_in"] if c not in retired]
        target["aliases"] = list(old.get("aliases", []))
        for camp, profile in _profiles(old).items():
            if not (profile.get("aliases") or profile.get("registered")):
                continue
            if camp not in target["campaigns"] and camp in old.get("currently_active_in", []):
                target["currently_active_in"].append(camp)
            prior = target["campaigns"].setdefault(camp, dict(profile))
            prior["aliases"] = list(profile.get("aliases", []))
            if profile.get("registered"):
                prior["type"] = profile["type"]
                prior["registered"] = True

    data["entries"] = new_entries
    _save(data)
    return {"campaigns": campaign_count, "entries": len(new_entries)}


rebuild = _locked(_rebuild)


def _register(data, name, ntype, campaign, session, aliases):
    entry = _ensure_entry(data["entries"], name, ntype, campaign, session)
    profile = _profiles(entry)[campaign]
    profile.update(type=ntype, registered=True)
    profile["aliases"] = list(dict.fromkeys(profile["aliases"] + [a.strip() for a in aliases if a.strip()]))
    # Retain the historical top-level field for readers listing every table.
    entry["aliases"] = list(dict.fromkeys(a for v in _profiles(entry).values() for a in v["aliases"]))
    return entry


@_locked
def add(name: str, ntype: str, campaign: str, session: int, aliases=()) -> dict:
    data = _load()
    entry = _register(data, name, ntype, campaign, session, aliases)
    _save(data)
    return entry


def _retire(data, name, campaign, replaced_by):
    s = slug(name)
    if s not in data["entries"]:
        return None
    e = data["entries"][s]
    if campaign not in e.get("currently_active_in", []):
        return e
    e["currently_active_in"] = [c for c in e.get("currently_active_in", []) if c != campaign]
    e.setdefault("retired_from", []).append({
        "campaign": campaign,
        "replaced_by": slug(replaced_by) if replaced_by else None,
        "date": _today(),
    })
    return e


@_locked
def retire(name: str, campaign: str, replaced_by: str | None = None) -> dict | None:
    data = _load()
    e = _retire(data, name, campaign, replaced_by)
    if e:
        profile = _profiles(e).get(campaign)
        if profile and profile.get("type") == "pc" and any(r["campaign"] == campaign for r in e.get("retired_from", [])):
            # Keep all sheet versions recoverable. A shared PC still in another
            # active campaign keeps its live roster copy.
            camp_sheet = character_sheet(find_campaign(campaign), name)
            mirror = roster_file(name)
            sheets = [camp_sheet] if camp_sheet else []
            if mirror.exists() and not any(v["type"] == "pc" for v in _views(e)):
                check_mirror(mirror, name)
                sheets.append(mirror)
            moves = [(sheet, sheet.parent / "retired" / sheet.name) for sheet in sheets]
            for sheet, dest in moves:
                if dest.exists() and dest.read_bytes() != sheet.read_bytes():
                    raise ValueError(f"An older retired sheet already exists at {dest}")
            for sheet, dest in moves:
                dest.parent.mkdir(exist_ok=True)
                sheet.replace(dest)
        _save(data)
    return e


def record_rename(old, new, ntype, campaign, session):
    """Commit both identity changes while the character rename holds registry_lock."""
    data = _load()
    past = _ensure_entry(data["entries"], old, ntype, campaign, session)
    aliases = list(_profiles(past)[campaign].get("aliases", []))
    if slug(old) != slug(new):
        _retire(data, old, campaign, new)
    current = _register(data, new, ntype, campaign, session, aliases)
    current["name"] = new
    _save(data)


def lookup(name: str, campaign: str | None = None) -> dict | None:
    entry = _load()["entries"].get(slug(name))
    if not campaign or not entry:
        return entry
    return next(_views(entry, campaign), None)


def list_entries(campaign: str | None = None,
                 ntype: str | None = None,
                 source: str | None = None) -> list[dict]:
    data = _load()
    out = []
    for e in data["entries"].values():
        if source and e.get("source", "canonical") != source:
            continue
        if not campaign and not ntype:
            out.append(e)
            continue
        views = [v for v in _views(e, campaign) if not ntype or v["type"] == ntype]
        if views:
            out.append({**views[0],
                        "aliases": sorted({a for v in views for a in v["aliases"]}),
                        "currently_active_in": [v["currently_active_in"][0] for v in views]})
    return sorted(out, key=lambda x: x["name"].lower())


def all_taken_slugs() -> set[str]:
    """Used by random-name path to exclude every name ever seen."""
    data = _load()
    return set(data["entries"].keys())


# Titles and forms of address that come before a name and are not part of it.
# "Captain Mira Voss" and "Mira" share a first name; "Captain" is not one.
# Compared case-insensitively with a trailing period removed.
HONORIFICS = {
    "sir", "dame", "lady", "lord", "master", "mistress", "madam", "madame",
    "mr", "mrs", "ms", "miss", "dr", "doctor", "prof", "professor",
    "captain", "capt", "commander", "general", "lieutenant", "sergeant",
    "father", "mother", "brother", "sister", "friar", "abbot", "abbess",
    "elder", "old", "young", "king", "queen", "prince", "princess",
    "duke", "duchess", "baron", "baroness", "count", "countess",
    "saint", "st", "high", "grand", "the",
    "monsieur", "mademoiselle", "señor", "señora", "don", "doña",
    "herr", "frau", "signor", "signora",
}


NO_DELIMITER_SCRIPT = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]")


def first_name(name: str) -> str:
    """The first word of a name once leading honorifics are removed, casefolded.

    Returns "" when nothing but honorifics is left or for unspaced CJK names.
    """
    s = re.sub(r"\s*\([^)]*\)\s*", " ", name or "").strip()
    words = []
    for word in s.split():
        bare = word.strip(".,;:'\"’").casefold()
        if bare:
            words.append(bare)
    while words and words[0] in HONORIFICS:
        words = words[1:]
    if not words:
        return ""
    if len(words) == 1 and NO_DELIMITER_SCRIPT.search(words[0]) and len(words[0]) > 1:
        return ""
    return words[0]


def _addresses(name: str, aliases=()) -> set[str]:
    """Compare whole explicit call names; never guess an unspaced family name."""
    result = {first_name(name)}
    for value in (name, *aliases):
        value = unicodedata.normalize("NFKC", value).strip().casefold()
        value = re.sub(r"(?<=[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af])\s*"
                       r"(?:さん|様|さま|殿|先生|くん|君|ちゃん|氏|小姐|大人|夫人|姑娘|公子|씨|님)$",
                       "", value)
        result.add(slug(value))
    return {a for a in result if a}


def pc_first_name_clashes(name: str, campaign: str | None = None, aliases=()) -> list[dict]:
    """PC entries whose first name matches `name`'s first name.

    Two characters at one table answering to "Mira" makes every line of
    dialogue ambiguous, even when their surnames differ, so an NPC proposal
    that shares a PC's first name is worth a warning on its own. An exact
    duplicate is reported by check() as a duplicate, not repeated here.
    """
    want = _addresses(name, aliases)
    if not want:
        return []
    own = slug(name)
    out = []
    for e in list_entries(campaign, "pc"):
        if e.get("slug") != own and want & _addresses(e.get("name", ""), e.get("aliases", [])):
            out.append(e)
    return sorted(out, key=lambda x: x["name"].lower())


def all_first_name_clashes(campaign: str | None = None) -> list[tuple[str, list[str]]]:
    """Every NPC entry whose first name matches a PC's: [(npc, [pcs])]."""
    out = {}
    for e in _load().get("entries", {}).values():
        for npc in _views(e, campaign):
            if npc["type"] != "npc":
                continue
            table = npc["currently_active_in"][0]
            pcs = pc_first_name_clashes(npc["name"], table, npc["aliases"])
            if pcs:
                out.setdefault(npc["name"], set()).update(pc["name"] for pc in pcs)
    return [(name, sorted(out[name])) for name in sorted(out)]


def check(name: str, campaign: str | None = None, aliases=()) -> dict:
    """Check whether a proposed name collides with the registry.

    Returns:
        {
            "name": str,                # the proposed name (as given)
            "is_duplicate": bool,
            "entry": dict | None,       # the existing entry if duplicate
            "first_name_clash": [dict], # PCs sharing the first name
            "severity": "none" | "warn" | "strict",
            "message": str,             # human-readable summary
        }

    `campaign` limits the first-name check to PCs active in that campaign;
    without it every PC in the registry is considered.

    Severity is read from `<AGY_GM_CAMPAIGN_ROOT|GM_CAMPAIGN_ROOT>/.name_registry_config.json`
    (key `severity`); defaults to `"warn"`. `"none"` skips the check entirely
    (returns is_duplicate=False even when dup); `"warn"` reports but allows;
    `"strict"` reports and recommends abort.
    """
    severity = _registry_config().get("severity", "warn")

    if severity == "none":
        return {"name": name, "is_duplicate": False, "entry": None,
                "first_name_clash": [],
                "severity": severity, "message": "registry check disabled"}

    clashes = pc_first_name_clashes(name, campaign, aliases)
    clash_msg = ""
    if clashes:
        pcs = "; ".join(
            f"{c['name']} ({', '.join(c.get('currently_active_in', [])) or 'retired'})"
            for c in clashes)
        shared = sorted(set().union(*(_addresses(c["name"], c.get("aliases", [])) for c in clashes))
                        & _addresses(name, aliases))
        clash_msg = f"form of address {', '.join(shared)!r} is already a PC's: {pcs}"

    e = lookup(name, campaign) or lookup(name)
    if not e:
        if clashes:
            return {"name": name, "is_duplicate": False, "entry": None,
                    "first_name_clash": clashes, "severity": severity,
                    "message": f"'{name}' is unused, but its {clash_msg}"}
        return {"name": name, "is_duplicate": False, "entry": None,
                "first_name_clash": [], "severity": severity,
                "message": f"'{name}' is unique — safe to use"}

    where = ", ".join(e.get("currently_active_in", [])) or "(retired everywhere)"
    src = e.get("source", "canonical")
    msg = (f"'{name}' was first used in {e['first_campaign']} S{e['first_session']} "
           f"({src}); currently active in: {where}")
    if clash_msg:
        msg += f"; also, its {clash_msg}"
    return {"name": name, "is_duplicate": True, "entry": e,
            "first_name_clash": clashes,
            "severity": severity, "message": msg}


# ── Prose scan (--include-prose) ──────────────────────────────────────────

# Match capitalized 2-3 word sequences as candidate proper nouns.
#
# In any cased script, not only ASCII: `[A-Z][a-z]+` skipped every name with
# an accent or outside Latin — "Élodie Marchand", "Ярослав Мудрый",
# "Νίκος Παππάς" were invisible to the prose scan, and "Ana Núñez" was cut to
# nothing because "Núñez" failed `[a-z]+`. Python's `re` has no \p{Lu}, so the
# upper- and lowercase letter classes are built once from the Unicode
# database. Scripts without case (Han, Kana, Hangul, Thai, Arabic) carry no
# capitalisation signal at all and are out of reach of this heuristic.
def _letter_class(pred) -> str:
    ranges, start, prev = [], None, None
    for cp in range(0x2FFFF + 1):
        if 0xD800 <= cp <= 0xDFFF:
            ok = False
        else:
            ok = pred(chr(cp))
        if ok and start is None:
            start = cp
        if not ok and start is not None:
            ranges.append((start, prev))
            start = None
        prev = cp
    if start is not None:
        ranges.append((start, prev))
    return "".join(re.escape(chr(a)) if a == b else f"{re.escape(chr(a))}-{re.escape(chr(b))}"
                   for a, b in ranges)


_UPPER = _letter_class(lambda c: c.isupper() or c.istitle())
_LOWER = _letter_class(str.islower)
_PROSE_WORD = f"[{_UPPER}][{_LOWER}]+"
_PROSE_NAME_PAT = re.compile(rf"\b({_PROSE_WORD}(?:\s+{_PROSE_WORD}){{1,2}})\b")

# Bigram/trigram stopwords — common phrases that look like names but aren't.
# Add more as you encounter false positives.
_PROSE_STOP_PHRASES = {
    "Pale Court", "Muted Order", "Tithe Ledger", "Three Wells",
    "Marble Stairs", "Ennis Lane", "Coffin Lane", "Carver Lane",
    "Tannerway Lane", "Felk Lane", "Wick Lane", "Maret Street",
    "Coppergate Letter", "Speak with Dead", "Detect Magic",
    "Fog Cloud", "Wild Shape", "Hand of the Tower", "Bell and Hardrock",
    "Sand Bell", "Hit Dice", "Long Rest", "Short Rest",
    "Day Six", "Day Seven", "Day Eight", "Lower Archive",
    "Highward District", "Pillar Quarter", "Ledger Quarter",
    "Veiled Stair", "Rennick Family", "Greengate", "Veldrath",
    "Plan A", "Plan B", "Plan C", "Three Names", "Three Truths",
    "World State", "Faction Moves", "Live State", "Continuity Archive",
    "Recent Events", "Active Quests", "Open Threads", "Session Flags",
    "Campaign Arc", "DM Notes", "DM Style", "Pale Court", "Wood Elf",
    "Circle of Spores", "Hand of the Tower", "Threadbare", "Hierarch Watch",
    "Hollins", "Erynn Vaude", "Vehn Dral",
}

# Single-word common-noun starts that masquerade as names — first word
# patterns to drop entirely.
_PROSE_STOP_FIRST_WORDS = {
    "The", "A", "An", "This", "That", "These", "Those",
    "Day", "Night", "Morning", "Evening", "Bell",
    "Plan", "Stage", "Phase", "Round", "Turn",
    "Chapter", "Section", "Step", "Beat", "Act",
    "Substitution", "Disruption", "Compact",
}


_CJK_HONORIFIC_NAME = re.compile(
    r"(?<![\u3400-\u4dbf\u4e00-\u9fff\u30a0-\u30ff])"
    r"([\u3400-\u4dbf\u4e00-\u9fff\u30a0-\u30ff]{2,4})"
    r"(?:さん|様|さま|殿|先生|くん|君|ちゃん|氏|小姐|大人|夫人|姑娘|公子)"
)
_HANGUL_HONORIFIC_NAME = re.compile(r"(?<![\uac00-\ud7af])([\uac00-\ud7af]{2,4})(?:씨|님)")


def _prose_name_candidates(text: str) -> list[str]:
    """Extract capitalized cased-script multi-word runs plus CJK/Hangul honorific names."""
    out = [m.group(1).strip() for m in _PROSE_NAME_PAT.finditer(text)]
    out.extend(m.group(1) for m in _CJK_HONORIFIC_NAME.finditer(text))
    out.extend(m.group(1) for m in _HANGUL_HONORIFIC_NAME.finditer(text))
    return out


def _scan_prose(camp_dir: pathlib.Path,
                canonical_first_words: set[str]) -> list[str]:
    """Return candidate prose-only names from session-log files."""
    canonical_lower = {w.lower() for w in canonical_first_words}
    candidates: set[str] = set()
    for fname in ("session-log.md", "session-log-archive.md"):
        f = camp_dir / fname
        if not f.exists():
            continue
        text = f.read_text(errors="replace", encoding="utf-8")
        for cand in _prose_name_candidates(text):
            if cand in _PROSE_STOP_PHRASES:
                continue
            words = cand.split()
            if len(words) >= 2:
                first, second = words[0], words[1]
                if first in _PROSE_STOP_FIRST_WORDS:
                    continue
                if first.lower() in canonical_lower:
                    continue
                if second in _DND_MECHANIC_WORDS:
                    continue
            if any(w.endswith(tuple(str(d) for d in range(10))) for w in words):
                continue
            candidates.add(cand)
    return sorted(candidates)


# D&D mechanic words that appear capitalized but aren't NPC name parts.
# Used to filter out "Ben Healing Word", "Kat Stealth", "Ben Medicine 25" etc.
_DND_MECHANIC_WORDS = {
    "Healing", "Cure", "Detect", "Speak", "Wild", "Fog", "Mass", "Word",
    "Bless", "Bane", "Shield", "Hold", "Charm", "Sleep", "Sacred",
    "Insight", "Stealth", "Persuasion", "Medicine", "Investigation",
    "Perception", "Arcana", "History", "Religion", "Nature", "Survival",
    "Athletics", "Acrobatics", "Deception", "Intimidation", "Performance",
    "Sleight", "Animal", "Initiative", "Stealth", "Fog",
    "Long", "Short", "Hit", "Spell", "Cantrip", "Action", "Bonus",
    "Reaction", "Concentration", "Damage", "Saving",
    "Strength", "Dexterity", "Constitution", "Intelligence", "Wisdom", "Charisma",
    "STR", "DEX", "CON", "INT", "WIS", "CHA",
    # Common verbs/nouns that capitalize at sentence start
    "Briefed", "Cast", "Rolled", "Took", "Asked", "Told", "Said", "Made",
    "Walked", "Came", "Went", "Got", "Found", "Saw", "Knew", "Heard",
    "Both", "And", "But", "When", "Then", "Now", "Here", "There",
    "Bonus", "Crit", "Critical", "Combat", "Round", "Turn",
}


def _canonical_first_words(entries: dict) -> set[str]:
    """Return first-name set from canonical entries (used to filter prose scan)."""
    out: set[str] = set()
    for e in entries.values():
        if e.get("source", "canonical") != "canonical":
            continue
        parts = e["name"].split()
        if parts:
            out.add(parts[0])
    return out


@_locked
def rebuild_with_prose() -> dict:
    """Like rebuild() but also scans session-log files for likely NPCs.

    Prose-found names are tagged `source: prose` to distinguish from
    canonical npcs.md / npcs-full.md / characters/ entries (`source:
    canonical`). When both sources surface the same name, canonical wins.
    """
    # Run the normal rebuild first to populate canonical entries
    canonical_result = _rebuild()
    data = _load()
    entries = data.get("entries", {})

    # Mark all existing entries as canonical source
    for e in entries.values():
        e.setdefault("source", "canonical")

    canonical_first_words = _canonical_first_words(entries)
    prose_added = 0
    for camp in list_campaigns():
        if not camp.is_dir() or camp.name.startswith(".") or ".backup-" in camp.name:
            continue
        sess = _campaign_session_count(camp)
        for cand in _scan_prose(camp, canonical_first_words):
            s = slug(cand)
            if not s:
                continue
            if s in entries:
                # Already canonical — record additional active-in but don't downgrade
                existing = entries[s]
                cname = path_text(camp.name)
                if not any(r["campaign"] == cname for r in existing.get("retired_from", [])):
                    _ensure_entry(entries, cand, "npc", cname, sess)
                continue
            # New prose-only entry
            entries[s] = {
                "name": cand,
                "slug": s,
                "type": "npc",
                "first_campaign": path_text(camp.name),
                "first_session": sess,
                "first_used": _today(),
                "currently_active_in": [path_text(camp.name)],
                "retired_from": [],
                "source": "prose",
            }
            prose_added += 1

    data["entries"] = entries
    _save(data)
    return {"campaigns": canonical_result["campaigns"],
            "entries": len(entries),
            "prose_added": prose_added}


# ── CLI ───────────────────────────────────────────────────────────────────

def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    pb = sub.add_parser("rebuild", help="scan all campaigns, populate registry")
    pb.add_argument("--include-prose", action="store_true",
                    help="also scan session-log.md / session-log-archive.md "
                         "for capitalized name-like sequences (tagged "
                         "source:prose to distinguish from canonical entries)")

    pl = sub.add_parser("list", help="list registry entries")
    pl.add_argument("--campaign", help="filter to this campaign's active set")
    pl.add_argument("--type", choices=["npc", "pc"], help="filter by type")
    pl.add_argument("--source", choices=["canonical", "prose"],
                    help="filter by source (canonical = npcs.md/characters/, "
                         "prose = session-log mentions)")

    pk = sub.add_parser("lookup", help="case-insensitive lookup by name")
    pk.add_argument("name")
    pk.add_argument("--campaign", help="Show the role and aliases used at this table")

    ps = sub.add_parser("sync", help="Register this campaign's cast and mirror its active PC sheets")
    ps.add_argument("--campaign", required=True)

    pc = sub.add_parser("check",
                        help="check if a proposed name collides with the registry; "
                             "exit 0 if unique, 1 if duplicate")
    pc.add_argument("name")
    pc.add_argument("--alias", action="append", default=[], help="A spoken name or alias (repeatable)")
    pc.add_argument("--json", action="store_true",
                    help="emit JSON instead of human text")
    pc.add_argument("--campaign",
                    help="limit the PC first-name check to this campaign's PCs")

    pcl = sub.add_parser("clashes",
                         help="list NPCs whose first name (honorifics stripped) "
                              "matches a player character's; exit 1 if any")
    pcl.add_argument("--campaign", help="limit to this campaign's active set")

    pa = sub.add_parser("add", help="record a new name")
    pa.add_argument("--name", required=True)
    pa.add_argument("--alias", action="append", default=[], help="A spoken name or alias (repeatable)")
    pa.add_argument("--type", choices=["npc", "pc"], default="npc")
    pa.add_argument("--campaign", required=True)
    pa.add_argument("--session", type=int, default=1)

    pr = sub.add_parser("retire", help="mark a name as retired in a campaign")
    pr.add_argument("--name", required=True)
    pr.add_argument("--campaign", required=True)
    pr.add_argument("--replaced-by", help="slug of replacement entry")

    args = p.parse_args()

    if args.cmd == "sync":
        print(f"Synced {sync(args.campaign)} character sheets")
        return 0

    if args.cmd == "rebuild":
        if args.include_prose:
            result = rebuild_with_prose()
            print(f"name_registry: scanned {result['campaigns']} campaigns; "
                  f"{result['entries']} unique names recorded "
                  f"({result['prose_added']} added from session-log prose scan)")
        else:
            result = rebuild()
            print(f"name_registry: scanned {result['campaigns']} campaigns; "
                  f"{result['entries']} unique names recorded")
        print(f"  registry: {_registry_path()}")
        return 0

    if args.cmd == "list":
        entries = list_entries(campaign=args.campaign, ntype=args.type,
                               source=args.source)
        for e in entries:
            active = ",".join(e.get("currently_active_in", [])) or "(retired everywhere)"
            src = e.get("source", "canonical")
            src_marker = "" if src == "canonical" else f" [{src}]"
            print(f"  {e['type']:3s}  {e['name']:30s}  first: {e['first_campaign']} S{e['first_session']}  active: {active}{src_marker}")
        print(f"\n  total: {len(entries)} entries")
        return 0

    if args.cmd == "lookup":
        e = lookup(args.name, args.campaign)
        if not e:
            print(f"  no entry for '{args.name}'")
            return 1
        print(json.dumps(e, indent=2, ensure_ascii=False))
        return 0

    if args.cmd == "check":
        result = check(args.name, campaign=args.campaign, aliases=args.alias)
        flagged = result["is_duplicate"] or bool(result["first_name_clash"])
        if args.json:
            print(json.dumps(result, indent=2, ensure_ascii=False))
        else:
            marker = "WARN" if result["severity"] == "warn" else "STRICT"
            if result["is_duplicate"]:
                print(f"  [{marker}] DUPLICATE — {result['message']}")
            elif result["first_name_clash"]:
                print(f"  [{marker}] FIRST NAME / ALIAS — {result['message']}")
            else:
                print(f"  [OK] {result['message']}")
        return 1 if flagged else 0

    if args.cmd == "clashes":
        found = all_first_name_clashes(args.campaign)
        for npc, pcs in found:
            print(f"  NPC {npc} shares a form of address with PC {', '.join(pcs)}")
        if not found:
            print("  no NPC shares a form of address with a player character")
        return 1 if found else 0

    if args.cmd == "add":
        e = add(args.name, args.type, args.campaign, args.session, aliases=args.alias)
        print(json.dumps(e, indent=2, ensure_ascii=False))
        return 0

    if args.cmd == "retire":
        e = retire(args.name, args.campaign, args.replaced_by)
        if not e:
            print(f"  no entry for '{args.name}'")
            return 1
        print(json.dumps(e, indent=2, ensure_ascii=False))
        return 0

    return 0


if __name__ == "__main__":
    sys.exit(main())
