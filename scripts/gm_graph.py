"""
gm_graph.py — typed-edge relationship graph over campaign nodes.

Subcommands cover initialization, edge maintenance, deterministic verb-table
extraction (`extract` with optional `--apply` + `--min-confidence`), and
scene-relevant subgraph queries (`scene-context` / `subgraph`).

Supplements markdown — npcs-full.md and session-log.md remain authoritative.
The graph is an *index over* canonical sources used to extract scene-relevant
subgraphs at lower token cost than loading the full npcs.md index at /gm load.

Storage: <campaign-dir>/graph.json
  {
    "version": 1,
    "nodes": [
      {"id": "npc_velkyn", "type": "npc", "name": "Velkyn", "tags": [...], "summary": "..."}
    ],
    "edges": [
      {"id": "e1", "from": "<id>", "to": "<id>", "type": "loyal_to",
       "since_session": 1, "until_session": null, "note": "..."}
    ]
  }

Node types (open vocab, suggested): npc, faction, place, item, thread.
Edge types (open vocab, common): loyal_to, opposes, allied_with, member_of,
  lives_in, controls, knows_about, friends_with, lover_of, owes, rules,
  related_by_blood, advances_thread, blocks_thread.

Edges are time-stamped. An edge is "active at session N" iff:
  since_session <= N AND (until_session is null OR until_session > N).
Use close-edge to set until_session when a relationship ends.

Usage:
  python3 gm_graph.py <subcommand> --campaign <name> [args]

Subcommands:
  init           create an empty graph.json (idempotent on an empty graph;
                 refuses, exit 1, when the graph already has nodes or edges)
  add-node       --type T --name N [--id ID] [--tags t1,t2] [--summary S]
  add-edge       --from FROM --to TO --type T [--since N] [--until N] [--note S]
  set-disposition --to NPC_OR_FACTION --level L [--since N] [--note S]
                 (L = allied|friendly|neutral|suspicious|hostile; party stance)
  close-edge     --id EDGE_ID [--at-session N]
  list           [--type T] [--at-session N]
  show           --id ID
  scene-context  --place ID [--present ID,ID] [--threads ID,ID] [--hops H]
                 [--at-session N]
  subgraph       --seed ID [--seed ID ...] [--hops H] [--at-session N]
"""
import argparse
import datetime
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
from typing import Optional

from model_routing import TextClient, text_client
from paths import find_campaign
from utf8io import TextDecodeError, read_text


# -------- IO --------

def _graph_path(campaign: str):
    return find_campaign(campaign) / "graph.json"


def _backup_corrupt(p: pathlib.Path) -> pathlib.Path:
    """Copy an unreadable graph aside before any write-back can flatten it."""
    ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    target = p.with_name(f"graph.json.corrupt-{ts}")
    shutil.copy2(p, target)
    return target


def _load(campaign: str) -> dict:
    p = _graph_path(campaign)
    if not p.exists():
        return {"version": 1, "nodes": [], "edges": []}
    try:
        data = json.loads(read_text(p))
    except (TextDecodeError, json.JSONDecodeError):
        backup = _backup_corrupt(p)
        print(
            f"[gm_graph] {p}: unreadable (corrupt JSON or unknown encoding) — "
            f"backed up to {backup}; continuing with an empty graph",
            file=sys.stderr,
        )
        return {"version": 1, "nodes": [], "edges": []}
    data.setdefault("version", 1)
    data.setdefault("nodes", [])
    data.setdefault("edges", [])
    return data


def _save(campaign: str, data: dict) -> None:
    p = _graph_path(campaign)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


# -------- disposition / standing vocabulary --------

# Normalized 5-point scale for how the PARTY stands toward an NPC or faction.
# Mirrors the display's faction `standing` values so the graph and the sidebar
# speak the same language. Ordered best → worst.
DISPOSITION_LEVELS = ["allied", "friendly", "neutral", "suspicious", "hostile"]

# The party's own node — the one endpoint every disposition/standing edge shares.
PARTY_NODE_ID = "party"

# Edge type per target: the party's stance toward an NPC is a `disposition`;
# toward a faction it is a `standing`. Both carry a `level` from the scale above.
_DISPOSITION_EDGE_TYPES = ("disposition", "standing")


# -------- helpers --------

def _slug(s: str) -> str:
    return "".join(c if c.isalnum() else "_" for c in s.lower()).strip("_")


def _next_edge_id(edges: list) -> str:
    n = 1
    existing = {e["id"] for e in edges if e.get("id", "").startswith("e")}
    while f"e{n}" in existing:
        n += 1
    return f"e{n}"


def _node_by_id(data: dict, node_id: str) -> Optional[dict]:
    for n in data["nodes"]:
        if n["id"] == node_id:
            return n
    return None


def _resolve_node(data: dict, ref: str) -> Optional[str]:
    """Resolve a user-supplied ref to a node id. Tries exact id, then
    case-insensitive name, then name prefix. Raises ValueError on ambiguity."""
    if not ref:
        return None
    if _node_by_id(data, ref):
        return ref
    ref_low = ref.lower()
    exact = [n for n in data["nodes"] if n.get("name", "").lower() == ref_low]
    if len(exact) == 1:
        return exact[0]["id"]
    if len(exact) > 1:
        ids = ", ".join(n["id"] for n in exact)
        raise ValueError(f"name '{ref}' matches multiple nodes: {ids}. use id directly.")
    prefix = [n for n in data["nodes"] if n.get("name", "").lower().startswith(ref_low)]
    if len(prefix) == 1:
        return prefix[0]["id"]
    if len(prefix) > 1:
        ids = ", ".join(n["id"] for n in prefix)
        raise ValueError(f"name prefix '{ref}' matches multiple nodes: {ids}. use id directly.")
    return None


def _resolve_or_die(data: dict, ref: str, label: str) -> str:
    try:
        node_id = _resolve_node(data, ref)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(1)
    if node_id is None:
        print(f"error: {label} '{ref}' not found (no id or name match).", file=sys.stderr)
        sys.exit(1)
    return node_id


def _resolve_csv(data: dict, csv: str, label: str) -> list:
    if not csv:
        return []
    return [_resolve_or_die(data, ref.strip(), label) for ref in csv.split(",") if ref.strip()]


def _edge_by_id(data: dict, edge_id: str) -> Optional[dict]:
    for e in data["edges"]:
        if e.get("id") == edge_id:
            return e
    return None


def _edge_active_at(edge: dict, session: Optional[int]) -> bool:
    """Is the edge active at the given session?

    Returns False if the edge was superseded (hard retcon) — superseded edges
    stay in the graph for audit trail but never surface as 'active' state.
    """
    if edge.get("superseded_by"):
        return False
    if session is None:
        return edge.get("until_session") is None
    since = edge.get("since_session", 0) or 0
    until = edge.get("until_session")
    if since > session:
        return False
    if until is not None and until <= session:
        return False
    return True


# -------- subcommands --------

def cmd_init(args) -> int:
    """Create the campaign's graph file, empty. Safe to run more than once.

    Seeding is the GM's job — proposing nodes and edges from the campaign files
    and asking for approval (SKILL-commands.md, `/gm graph init`). This only
    makes the file exist so that flow, and `scene-context`, have one to work
    with. A graph that already holds anything is left exactly as it is.
    """
    p = _graph_path(args.campaign)
    if not p.parent.exists():
        print(f"error: no campaign directory at {p.parent}", file=sys.stderr)
        return 1
    if p.exists():
        try:
            data = json.loads(read_text(p))
            data.setdefault("nodes", [])
            data.setdefault("edges", [])
        except (TextDecodeError, json.JSONDecodeError, OSError) as e:
            print(f"error: {p} exists but is unreadable ({e}); not overwriting",
                  file=sys.stderr)
            return 1
        if data["nodes"] or data["edges"]:
            print(f"refusing to overwrite {p}: it already holds "
                  f"{len(data['nodes'])} nodes and {len(data['edges'])} edges",
                  file=sys.stderr)
            return 1
        print(f"graph already initialized (empty): {p}")
        return 0
    _save(args.campaign, {"version": 1, "nodes": [], "edges": []})
    print(f"graph initialized: {p} (empty — seed it with add-node / add-edge)")
    return 0


def cmd_add_node(args) -> int:
    data = _load(args.campaign)
    node_id = args.id or f"{args.type}_{_slug(args.name)}"
    if _node_by_id(data, node_id):
        print(f"error: node id '{node_id}' already exists. use --id to override.",
              file=sys.stderr)
        return 1
    node = {
        "id": node_id,
        "type": args.type,
        "name": args.name,
    }
    if args.tags:
        node["tags"] = [t.strip() for t in args.tags.split(",") if t.strip()]
    if args.summary:
        node["summary"] = args.summary
    data["nodes"].append(node)
    _save(args.campaign, data)
    print(f"added node {node_id}  ({args.type}: {args.name})")
    return 0


def cmd_add_edge(args) -> int:
    data = _load(args.campaign)
    from_id = _resolve_or_die(data, args.from_id, "source")
    to_id = _resolve_or_die(data, args.to_id, "target")
    edge = {
        "id": _next_edge_id(data["edges"]),
        "from": from_id,
        "to": to_id,
        "type": args.type,
        "since_session": args.since,
        "until_session": args.until,
    }
    if args.note:
        edge["note"] = args.note
    data["edges"].append(edge)
    _save(args.campaign, data)
    sess = f" since:{args.since}" if args.since is not None else ""
    print(f"added edge {edge['id']}  {from_id} --[{args.type}]--> {to_id}{sess}")
    return 0


def cmd_close_edge(args) -> int:
    data = _load(args.campaign)
    edge = _edge_by_id(data, args.id)
    if not edge:
        print(f"error: edge '{args.id}' not found.", file=sys.stderr)
        return 1
    if edge.get("until_session") is not None:
        print(f"warning: edge {args.id} was already closed at session "
              f"{edge['until_session']}; overwriting.", file=sys.stderr)
    edge["until_session"] = args.at_session
    if getattr(args, "anchor", None):
        edge["closed_anchor"] = args.anchor
    _save(args.campaign, data)
    msg = f"closed edge {args.id} at session {args.at_session}"
    if getattr(args, "anchor", None):
        msg += f' — "{args.anchor[:60]}"'
    print(msg)
    return 0


def cmd_supersede_edge(args) -> int:
    """Mark an edge as superseded by another (hard retcon).

    Use when canon explicitly contradicts a prior extraction — e.g. a session
    log was corrected, or a relationship was misinterpreted. The old edge
    stays in the graph for audit trail; scene-context filters it out, but
    historical / subgraph queries can still surface it.

    Distinct from `close-edge`: close-edge ends a state cleanly (the relationship
    was real, then ended). supersede-edge says the original edge was wrong.
    """
    data = _load(args.campaign)
    wrong = _edge_by_id(data, args.id)
    if not wrong:
        print(f"error: edge '{args.id}' not found.", file=sys.stderr)
        return 1
    correct = _edge_by_id(data, args.by) if args.by else None
    if args.by and not correct:
        print(f"error: superseding edge '{args.by}' not found.", file=sys.stderr)
        return 1
    if args.by:
        wrong["superseded_by"] = args.by
    else:
        wrong["superseded_by"] = True
    if getattr(args, "reason", None):
        wrong["supersede_reason"] = args.reason
    _save(args.campaign, data)
    target = f"by edge {args.by}" if args.by else "(no replacement)"
    print(f"marked edge {args.id} as superseded {target}")
    return 0


def _ensure_party_node(data: dict) -> None:
    """Make sure the shared `party` node exists (created on first disposition set)."""
    if _node_by_id(data, PARTY_NODE_ID) is None:
        data["nodes"].append({
            "id": PARTY_NODE_ID,
            "type": "party",
            "name": "The Party",
        })


def cmd_set_disposition(args) -> int:
    """Type the party's stance toward an NPC or faction on the normalized scale.

    party --[disposition]--> npc   (allied/friendly/neutral/suspicious/hostile)
    party --[standing]-----> faction

    Single-valued and current: any prior active party→target stance edge is
    closed at this session (its arc is preserved for history), then the new
    level is added. The edge type is inferred from the target node's type —
    `standing` for a faction, `disposition` for everything else.
    """
    level = (args.level or "").strip().lower()
    if level not in DISPOSITION_LEVELS:
        print(f"error: --level must be one of {', '.join(DISPOSITION_LEVELS)} (got {args.level!r}).",
              file=sys.stderr)
        return 1

    data = _load(args.campaign)
    to_id = _resolve_or_die(data, args.to_id, "target")
    if to_id == PARTY_NODE_ID:
        print("error: cannot set the party's disposition toward itself.", file=sys.stderr)
        return 1
    _ensure_party_node(data)

    target = _node_by_id(data, to_id)
    edge_type = "standing" if (target and target.get("type") == "faction") else "disposition"

    # Close any prior active party→target stance edge so only the current one is
    # active at this session. History stays queryable via --at-session on old N.
    closed = 0
    for e in data["edges"]:
        if (e.get("from") == PARTY_NODE_ID and e.get("to") == to_id
                and e.get("type") in _DISPOSITION_EDGE_TYPES
                and e.get("until_session") is None and not e.get("superseded_by")):
            e["until_session"] = args.since
            closed += 1

    edge = {
        "id": _next_edge_id(data["edges"]),
        "from": PARTY_NODE_ID,
        "to": to_id,
        "type": edge_type,
        "level": level,
        "since_session": args.since,
        "until_session": None,
    }
    if args.note:
        edge["note"] = args.note
    data["edges"].append(edge)
    _save(args.campaign, data)

    sess = f" since:{args.since}" if args.since is not None else ""
    prior = f" (closed {closed} prior)" if closed else ""
    print(f"set {edge_type} {edge['id']}  party --[{edge_type}:{level}]--> {to_id}{sess}{prior}")
    return 0


def cmd_list(args) -> int:
    data = _load(args.campaign)
    nodes = data["nodes"]
    if args.type:
        nodes = [n for n in nodes if n.get("type") == args.type]
    nodes_sorted = sorted(nodes, key=lambda n: (n.get("type", ""), n.get("name", "")))
    if getattr(args, "mermaid", False):
        allowed = {n["id"] for n in nodes_sorted}
        edges = [
            e for e in data["edges"]
            if e["from"] in allowed and e["to"] in allowed
            and not e.get("superseded_by")
            and (args.at_session is None or _edge_active_at(e, args.at_session))
        ]
        _emit_mermaid({"nodes": nodes_sorted, "edges": edges}, args.at_session)
        return 0
    print(f"# {args.campaign} graph — {len(data['nodes'])} nodes, "
          f"{len(data['edges'])} edges")
    if args.at_session is not None:
        active = [e for e in data["edges"] if _edge_active_at(e, args.at_session)]
        print(f"# active edges at session {args.at_session}: {len(active)}")
    print()
    def _plural(t: str) -> str:
        if t and t.endswith("y"):
            return t[:-1] + "ies"
        return (t or "?") + "s"
    cur_type = None
    for n in nodes_sorted:
        if n.get("type") != cur_type:
            cur_type = n.get("type")
            print(f"## {_plural(cur_type)}")
        tags = " [" + ",".join(n.get("tags", [])) + "]" if n.get("tags") else ""
        print(f"  {n['id']}  {n['name']}{tags}")
    return 0


def cmd_show(args) -> int:
    data = _load(args.campaign)
    node_id = _resolve_or_die(data, args.id, "node")
    n = _node_by_id(data, node_id)
    print(f"{n['id']}  ({n.get('type', '?')})  {n.get('name', '')}")
    if n.get("tags"):
        print(f"  tags: {', '.join(n['tags'])}")
    if n.get("summary"):
        print(f"  summary: {n['summary']}")
    print()
    incoming = [e for e in data["edges"] if e["to"] == node_id]
    outgoing = [e for e in data["edges"] if e["from"] == node_id]
    if outgoing:
        print("outgoing:")
        for e in outgoing:
            _print_edge(e, data, direction="out")
    if incoming:
        print("incoming:")
        for e in incoming:
            _print_edge(e, data, direction="in")
    return 0


def _print_edge(e: dict, data: dict, direction: str = "out") -> None:
    other_id = e["to"] if direction == "out" else e["from"]
    other = _node_by_id(data, other_id)
    other_name = other["name"] if other else other_id
    arrow = "-->" if direction == "out" else "<--"
    sess = []
    if e.get("since_session") is not None:
        sess.append(f"since s{e['since_session']}")
    if e.get("until_session") is not None:
        sess.append(f"until s{e['until_session']}")
    sess_str = " (" + ", ".join(sess) + ")" if sess else ""
    note = f"  — {e['note']}" if e.get("note") else ""
    print(f"  [{e.get('id', '?')}] {arrow} {e['type']}: {other_name}{sess_str}{note}")


def cmd_subgraph(args) -> int:
    data = _load(args.campaign)
    if not data["nodes"]:
        print(f"# graph not initialized for campaign '{args.campaign}' — skipping.")
        return 0
    seeds = [_resolve_or_die(data, s, "seed") for s in args.seed if s]
    sub = _expand(data, seeds, args.hops, args.at_session)
    if getattr(args, "mermaid", False):
        _emit_mermaid(sub, args.at_session)
    else:
        _emit_subgraph(sub, args.at_session)
    return 0


def cmd_scene_context(args) -> int:
    data = _load(args.campaign)
    if not data["nodes"]:
        # Graph not yet initialized for this campaign. Print a brief notice and
        # exit 0 so this is safe to call unconditionally during /gm load.
        print(f"# graph not initialized for campaign '{args.campaign}' — skipping scene-context.")
        return 0
    seeds: list = []
    if args.place:
        seeds.append(_resolve_or_die(data, args.place, "place"))
    if args.present:
        seeds.extend(_resolve_csv(data, args.present, "present"))
    if args.threads:
        seeds.extend(_resolve_csv(data, args.threads, "thread"))
    if not seeds:
        print("error: scene-context needs at least --place, --present, or --threads.",
              file=sys.stderr)
        return 1
    sub = _expand(data, seeds, args.hops, args.at_session)
    if getattr(args, "mermaid", False):
        _emit_mermaid(sub, args.at_session)
        return 0
    print(f"# scene context — seeds: {', '.join(seeds)}, hops: {args.hops}"
          + (f", at session {args.at_session}" if args.at_session is not None else ""))
    print()
    _emit_subgraph(sub, args.at_session)
    return 0


def _expand(data: dict, seeds: list[str], hops: int,
            at_session: Optional[int]) -> dict:
    """BFS from seeds, hops bounded, only traversing edges active at at_session."""
    visited_nodes = set(seeds)
    frontier = set(seeds)
    visited_edges: list[dict] = []
    edges_by_node: dict[str, list[dict]] = {}
    for e in data["edges"]:
        if at_session is not None and not _edge_active_at(e, at_session):
            continue
        edges_by_node.setdefault(e["from"], []).append(e)
        edges_by_node.setdefault(e["to"], []).append(e)
    for _ in range(hops):
        next_frontier = set()
        for node_id in frontier:
            for e in edges_by_node.get(node_id, []):
                if e not in visited_edges:
                    visited_edges.append(e)
                other = e["to"] if e["from"] == node_id else e["from"]
                if other not in visited_nodes:
                    next_frontier.add(other)
                    visited_nodes.add(other)
        frontier = next_frontier
        if not frontier:
            break
    nodes = [n for n in data["nodes"] if n["id"] in visited_nodes]
    return {"nodes": nodes, "edges": visited_edges}


def _mermaid_escape(text: str) -> str:
    return " ".join(str(text).splitlines()).replace('"', "&quot;").strip()


def _emit_mermaid(sub: dict, at_session: Optional[int]) -> None:
    nodes = list(sub.get("nodes") or [])
    edges = [e for e in (sub.get("edges") or []) if not e.get("superseded_by")]
    used_ids: set[str] = set()
    id_map: dict[str, str] = {}

    def _safe_id(raw_id: str) -> str:
        if raw_id in id_map:
            return id_map[raw_id]
        base = re.sub(r"[^A-Za-z0-9_]", "_", str(raw_id)).strip("_") or "node"
        if base[0].isdigit():
            base = "n_" + base
        cand = base
        idx = 2
        while cand in used_ids:
            cand = f"{base}_{idx}"
            idx += 1
        used_ids.add(cand)
        id_map[raw_id] = cand
        return cand

    # Include any endpoint IDs referenced by edges even if filtered out of nodes
    known_ids = {n["id"] for n in nodes}
    lines = ["flowchart LR"]
    if at_session is not None:
        lines.append(f"  %% at_session: {at_session}")
    for n in sorted(nodes, key=lambda x: (x.get("type", ""), x.get("name", ""), x.get("id", ""))):
        sid = _safe_id(n["id"])
        ntype = n.get("type", "node")
        name = n.get("name") or n["id"]
        suffix = f" ({ntype}; unnamed)" if n.get("category_node") else f" ({ntype})"
        lines.append(f'  {sid}["{_mermaid_escape(name + suffix)}"]')
    for e in edges:
        if e["from"] not in known_ids:
            known_ids.add(e["from"])
            lines.append(f'  {_safe_id(e["from"])}["{_mermaid_escape(e["from"])}"]')
        if e["to"] not in known_ids:
            known_ids.add(e["to"])
            lines.append(f'  {_safe_id(e["to"])}["{_mermaid_escape(e["to"])}"]')
    for e in edges:
        f_sid = _safe_id(e["from"])
        t_sid = _safe_id(e["to"])
        etype = f"{e['type']}:{e['level']}" if e.get("level") else e["type"]
        sess = []
        if e.get("since_session") is not None:
            sess.append(f"s{e['since_session']}+")
        if e.get("until_session") is not None:
            sess.append(f"closed s{e['until_session']}")
        elabel = f"{etype} ({', '.join(sess)})" if sess else etype
        lines.append(f'  {f_sid} -->|"{_mermaid_escape(elabel)}"| {t_sid}')
    print("\n".join(lines))


def _emit_subgraph(sub: dict, at_session: Optional[int]) -> None:
    by_type: dict[str, list[dict]] = {}
    for n in sub["nodes"]:
        by_type.setdefault(n.get("type", "?"), []).append(n)

    def _label(n: dict) -> str:
        if n.get("category_node"):
            return f"{n['name']} (unnamed)"
        return n["name"]

    def _plural(t: str) -> str:
        if t and t.endswith("y"):
            return t[:-1] + "ies"
        return (t or "?") + "s"

    for t in sorted(by_type):
        print(f"## {_plural(t)} ({len(by_type[t])})")
        for n in sorted(by_type[t], key=lambda x: x.get("name", "")):
            tags = " [" + ",".join(n.get("tags", [])) + "]" if n.get("tags") else ""
            summary = f" — {n['summary']}" if n.get("summary") else ""
            print(f"  {n['id']}  {_label(n)}{tags}{summary}")
        print()
    if sub["edges"]:
        print(f"## relationships ({len(sub['edges'])})")
        node_label = {n["id"]: _label(n) for n in sub["nodes"]}
        for e in sub["edges"]:
            f_name = node_label.get(e["from"], e["from"])
            t_name = node_label.get(e["to"], e["to"])
            sess = []
            if e.get("since_session") is not None:
                sess.append(f"s{e['since_session']}+")
            if e.get("until_session") is not None:
                sess.append(f"closed s{e['until_session']}")
            if e.get("superseded_by"):
                sess.append(f"superseded by {e['superseded_by']}")
            sess_str = " (" + ", ".join(sess) + ")" if sess else ""
            note = f"  — {e['note']}" if e.get("note") else ""
            # Disposition/standing edges carry a level on the normalized scale;
            # fold it into the type so the party's stance reads at a glance.
            etype = f"{e['type']}:{e['level']}" if e.get("level") else e["type"]
            print(f"  {f_name} --[{etype}]--> {t_name}{sess_str}{note}")



def _existing_edge_match(data: dict, frm_id: str, to_id: str, etype: str) -> bool:
    """True if an active edge with same from/to/type already exists."""
    for e in data.get("edges", []):
        if (e["from"] == frm_id and e["to"] == to_id and e["type"] == etype
                and e.get("until_session") is None
                and not e.get("superseded_by")):
            return True
    return False


_CONFIDENCE_RANK = {"low": 0, "medium": 1, "high": 2}


def _apply_proposal(data: dict, p: dict, no_auto_nodes: bool = False):
    """Apply a single proposal dict to `data`, deduping by existing active edge.

    Returns (applied, nodes_created, message).
    """
    nodes_created = 0

    def resolve_or_create(name: str, is_category: bool = False) -> str:
        nonlocal nodes_created
        existing_id = _resolve_node(data, name)
        if existing_id:
            return existing_id
        if is_category:
            new_id = f"cat_{_slug(name)}"
            data.setdefault("nodes", []).append({
                "id": new_id, "type": "category", "name": name,
                "tags": [], "summary": "",
                "category_node": True,
                "_auto_created_from_extract": True,
            })
            nodes_created += 1
            return new_id
        if no_auto_nodes:
            raise ValueError(f"node not found and --no-auto-nodes set: {name!r}")
        new_id = f"npc_{_slug(name)}"
        data.setdefault("nodes", []).append({
            "id": new_id, "type": "npc", "name": name, "tags": [], "summary": "",
            "_auto_created_from_extract": True,
        })
        nodes_created += 1
        return new_id

    frm_name = p.get("from", "")
    to_name = p.get("to", "")
    etype = p.get("type", "")
    try:
        frm_id = resolve_or_create(frm_name, is_category=bool(p.get("category_from")))
        to_id = resolve_or_create(to_name, is_category=bool(p.get("category_to")))
    except ValueError as e:
        return False, nodes_created, str(e)

    if _existing_edge_match(data, frm_id, to_id, etype):
        return False, nodes_created, "already in graph"

    edge = {
        "id": _next_edge_id(data["edges"]),
        "from": frm_id,
        "to": to_id,
        "type": etype,
        "since_session": p.get("since_session"),
        "until_session": None,
        "note": p.get("note") or "",
    }
    if p.get("source"):
        edge["source"] = p["source"]
    data["edges"].append(edge)
    return True, nodes_created, f"{edge['id']}  {frm_id} --[{etype}]--> {to_id}"


_EXTRACTION_SYSTEM = """You extract relationship facts from tabletop RPG campaign session text.

Output ONLY a JSON array (no prose, no preamble). Each element is an edge object:
{
  "from":       "<exact entity name>",
  "to":         "<exact entity name>",
  "type":       "<relationship verb>",
  "confidence": "high",
  "since_session": <int>,
  "source": { "file": "<filename>", "session": <int>, "anchor": "<verbatim phrase from text>" },
  "note":       "<optional 1-line clarification>"
}

Rules:
- Use exact entity names as they appear in the text (e.g. "Captain Voss", "Northwall Compact", "The Wharf").
- One edge per discrete fact. Don't compound.
- Capture relational shifts or structural relationships only — not generic ambient movement.
- The `anchor` MUST be a verbatim phrase copied from the source text.
- Skip self-edges, hypotheticals, hearsay-only claims, and out-of-character GM notes.
- Common edge types: met, knows, fears, owes, opposes, allied_with, member_of, lives_in, based_at, holds, controls, watches, hunts, referred, committed_to, has_history_with, originates_from, advances_thread, blocks_thread.
- Output [] if no relationships are found.
"""


def _last_session_slice(text: str) -> str:
    matches = list(re.finditer(r"(?m)^## Session\b", text))
    if not matches:
        return text
    return text[matches[-1].start():]


def _resolve_extract_llm_cmd(model: str) -> TextClient | None:
    override = (
        os.environ.get("AGY_GM_EXTRACT_CMD", "").strip()
        or os.environ.get("OTGM_EXTRACT_CMD", "").strip()
    )
    return text_client(override, model or os.environ.get("AGY_GM_LIGHT_MODEL", "").strip())


def _build_extraction_prompt(sources: list[tuple[str, str]]) -> str:
    parts = [
        "Extract relationship edges from the following session-log content. "
        "Output a single JSON array of edge objects matching the system schema.\n"
    ]
    for fname, text in sources:
        parts.append(f"=== FILE: {fname} ===\n{text}\n")
    return "\n".join(parts)


def _parse_extraction_output(raw: str) -> list:
    """Parse LLM JSON output, tolerating surrounding prose or markdown fences."""
    s = raw.strip()
    if s.startswith("```"):
        lines = s.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].startswith("```"):
            lines = lines[:-1]
        s = "\n".join(lines).strip()
    start = s.find("[")
    end = s.rfind("]")
    if start < 0 or end < 0 or end <= start:
        raise ValueError("no JSON array found in output")
    parsed = json.loads(s[start:end + 1])
    if not isinstance(parsed, list):
        raise ValueError("extracted output must be a JSON array")
    return parsed


def _llm_extract_proposals(campaign_dir: pathlib.Path, args) -> list:
    archive = campaign_dir / "session-log-archive.md"
    log = campaign_dir / "session-log.md"
    sources: list[tuple[str, str]] = []
    if getattr(args, "last_session_only", False):
        if log.exists():
            sources.append((log.name, _last_session_slice(read_text(log))))
    else:
        if archive.exists():
            sources.append((archive.name, read_text(archive)))
        if log.exists():
            sources.append((log.name, read_text(log)))
    if not sources:
        raise RuntimeError(f"no session-log files in {campaign_dir}")

    prompt = _build_extraction_prompt(sources)
    client = _resolve_extract_llm_cmd(getattr(args, "model", "") or "")
    if client is None:
        raise RuntimeError(
            "LLM extraction needs agy or an explicit AGY_GM_EXTRACT_CMD. "
            "Omit --llm to use local deterministic extraction."
        )
    stdin_text = f"{_EXTRACTION_SYSTEM}\n\n---\n\n{prompt}"
    reply = client.request(stdin_text, timeout=420)
    proposals = _parse_extraction_output(reply["response"])
    for item in proposals:
        if isinstance(item, dict):
            item.setdefault("confidence", "high")
    return proposals


def cmd_extract(args) -> int:
    """Extract relationship edge proposals (deterministic default, or `--llm` Hydrogen pass)."""
    campaign_dir = find_campaign(args.campaign)
    if getattr(args, "llm", False):
        try:
            proposals = _llm_extract_proposals(campaign_dir, args)
        except (RuntimeError, ValueError, json.JSONDecodeError, OSError, subprocess.TimeoutExpired) as e:
            print(f"error: LLM extraction failed: {e}", file=sys.stderr)
            return 1
        source_label = "LLM extraction"
    else:
        try:
            from graph_extract_deterministic import extract_proposals as _det_extract
        except ImportError as e:
            print(f"error: deterministic extractor module not available: {e}", file=sys.stderr)
            return 1
        proposals = _det_extract(
            campaign_dir,
            last_session_only=getattr(args, "last_session_only", False),
        )
        source_label = "Deterministic extraction"

    if getattr(args, "apply", False):
        min_conf = getattr(args, "min_confidence", "high")
        min_rank = _CONFIDENCE_RANK.get(min_conf, 2)
        data = _load(args.campaign)
        applied_edges = applied_nodes = skipped = below = 0
        for p in proposals:
            rank = _CONFIDENCE_RANK.get(p.get("confidence", "medium"), 1)
            if rank < min_rank:
                below += 1
                continue
            ok, made, msg = _apply_proposal(
                data, p, no_auto_nodes=getattr(args, "no_auto_nodes", False),
            )
            applied_nodes += made
            if ok:
                applied_edges += 1
                print(f"  applied {msg}")
            else:
                skipped += 1
        _save(args.campaign, data)
        print(
            f"# done: +{applied_nodes} nodes, +{applied_edges} edges, "
            f"{skipped} already present, {below} below {min_conf}-confidence"
        )
        return 0

    out_json = json.dumps(proposals, indent=2, ensure_ascii=False)
    print(f"# {source_label} — {len(proposals)} proposals from "
          f"{campaign_dir.name}", file=sys.stderr)
    if getattr(args, "write", None):
        pathlib.Path(args.write).write_text(out_json, encoding="utf-8")
        print(f"# wrote proposals to {args.write}", file=sys.stderr)
    else:
        print(out_json)
    return 0


def cmd_extract_apply(args) -> int:
    """Apply edge proposals from a JSON file produced by extract --write."""
    proposals_path = pathlib.Path(args.proposals).expanduser()
    if not proposals_path.exists():
        print(f"proposals file not found: {proposals_path}", file=sys.stderr)
        return 1
    proposals = json.loads(proposals_path.read_text(encoding="utf-8"))
    pick = None
    if args.pick:
        pick = set(int(x.strip()) for x in args.pick.split(",") if x.strip())

    review = bool(getattr(args, "review", False))
    if review and pick is not None:
        print("error: --review and --pick are mutually exclusive", file=sys.stderr)
        return 2

    data = _load(args.campaign)
    applied_nodes = 0
    applied_edges = 0
    skipped = 0
    review_skipped = 0

    def _review_prompt(idx: int, total: int, p: dict) -> str:
        src = p.get("source", {}) or {}
        anchor = (src.get("anchor") or "")[:140]
        conf = p.get("confidence", "?")
        print(f"\n[{idx}/{total}] {p.get('from','?')} --[{p.get('type','?')}]--> {p.get('to','?')}"
              f"  (s{p.get('since_session','?')}+, confidence={conf})")
        if anchor:
            print(f"    src: {src.get('file','?')} s{src.get('session','?')} — \"{anchor}\"")
        if p.get("note"):
            print(f"    note: {p['note']}")
        while True:
            try:
                a = input("    apply? [y]es / [n]o / [q]uit: ").strip().lower()
            except EOFError:
                return "q"
            if a in {"y", "yes", ""}:
                return "y"
            if a in {"n", "no", "s", "skip"}:
                return "n"
            if a in {"q", "quit", "exit"}:
                return "q"
            print("    please enter y / n / q")

    quit_review = False
    for i, p in enumerate(proposals, 1):
        if quit_review:
            review_skipped += 1
            continue
        if pick is not None and i not in pick:
            continue
        if review:
            decision = _review_prompt(i, len(proposals), p)
            if decision == "q":
                quit_review = True
                review_skipped += 1
                continue
            if decision == "n":
                review_skipped += 1
                continue
        ok, made, msg = _apply_proposal(data, p, no_auto_nodes=args.no_auto_nodes)
        applied_nodes += made
        if not ok:
            if msg != "already in graph":
                print(f"  skip {i}: {msg}", file=sys.stderr)
            skipped += 1
            continue
        applied_edges += 1
        since = p.get("since_session")
        print(f"  applied {msg} (s{since}+)")

    _save(args.campaign, data)
    msg = f"# done: +{applied_nodes} nodes, +{applied_edges} edges, {skipped} skipped"
    if review_skipped:
        msg += f", {review_skipped} declined in review"
    print(msg)
    return 0


# -------- argparse --------

def main() -> int:
    p = argparse.ArgumentParser(prog="gm_graph")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add_camp(sp):
        sp.add_argument("--campaign", required=True)

    sp = sub.add_parser("init",
        help="create an empty graph.json for the campaign; never overwrites "
             "a graph that already has nodes or edges")
    add_camp(sp)
    sp.set_defaults(func=cmd_init)

    sp = sub.add_parser("add-node")
    add_camp(sp)
    sp.add_argument("--type", required=True,
                    help="node type (npc, faction, place, item, thread, ...)")
    sp.add_argument("--name", required=True)
    sp.add_argument("--id", help="explicit id (default: <type>_<name-slug>)")
    sp.add_argument("--tags", help="comma-separated")
    sp.add_argument("--summary", help="one-line summary")
    sp.set_defaults(func=cmd_add_node)

    sp = sub.add_parser("add-edge")
    add_camp(sp)
    sp.add_argument("--from", dest="from_id", required=True)
    sp.add_argument("--to", dest="to_id", required=True)
    sp.add_argument("--type", required=True,
                    help="edge type (loyal_to, opposes, lives_in, ...)")
    sp.add_argument("--since", dest="since", type=int, default=None,
                    help="session number when edge became active")
    sp.add_argument("--until", dest="until", type=int, default=None,
                    help="session number when edge ended (rare on add)")
    sp.add_argument("--note")
    sp.set_defaults(func=cmd_add_edge)

    sp = sub.add_parser("close-edge")
    add_camp(sp)
    sp.add_argument("--id", required=True, help="edge id to close")
    sp.add_argument("--at-session", dest="at_session", type=int, required=True)
    sp.add_argument("--anchor",
        help="verbatim phrase from canon that justifies the closure (recorded as closed_anchor)")
    sp.set_defaults(func=cmd_close_edge)

    sp = sub.add_parser("supersede-edge",
        help="mark an edge as superseded (hard retcon) — preserves audit trail "
             "but excludes from active queries")
    add_camp(sp)
    sp.add_argument("--id", required=True, help="edge id to mark wrong")
    sp.add_argument("--by", help="optional id of the corrected edge that replaces it")
    sp.add_argument("--reason", help="one-line explanation of the retcon")
    sp.set_defaults(func=cmd_supersede_edge)

    sp = sub.add_parser("set-disposition",
        help="type the party's stance toward an NPC (disposition) or faction "
             "(standing) on the allied/friendly/neutral/suspicious/hostile scale")
    add_camp(sp)
    sp.add_argument("--to", dest="to_id", required=True,
                    help="target NPC or faction (node id or name)")
    sp.add_argument("--level", required=True,
                    help="allied | friendly | neutral | suspicious | hostile")
    sp.add_argument("--since", type=int, default=None,
                    help="session number this stance became true")
    sp.add_argument("--note", help="one-line reason for the stance")
    sp.set_defaults(func=cmd_set_disposition)

    sp = sub.add_parser("list")
    add_camp(sp)
    sp.add_argument("--type", help="filter by node type")
    sp.add_argument("--at-session", dest="at_session", type=int, default=None)
    sp.add_argument("--mermaid", action="store_true", help="emit Mermaid flowchart LR diagram")
    sp.set_defaults(func=cmd_list)

    sp = sub.add_parser("show")
    add_camp(sp)
    sp.add_argument("--id", required=True)
    sp.set_defaults(func=cmd_show)

    sp = sub.add_parser("subgraph")
    add_camp(sp)
    sp.add_argument("--seed", action="append", required=True,
                    help="repeat for multiple seeds")
    sp.add_argument("--hops", type=int, default=2)
    sp.add_argument("--at-session", dest="at_session", type=int, default=None)
    sp.add_argument("--mermaid", action="store_true", help="emit Mermaid flowchart LR diagram")
    sp.set_defaults(func=cmd_subgraph)

    sp = sub.add_parser("scene-context")
    add_camp(sp)
    sp.add_argument("--place")
    sp.add_argument("--present", help="comma-separated node ids in scene")
    sp.add_argument("--threads", help="comma-separated thread node ids")
    sp.add_argument("--hops", type=int, default=2)
    sp.add_argument("--at-session", dest="at_session", type=int, default=None)
    sp.add_argument("--mermaid", action="store_true", help="emit Mermaid flowchart LR diagram")
    sp.set_defaults(func=cmd_scene_context)

    sp = sub.add_parser("extract",
        help="extract relationship proposals from session logs (deterministic default, or --llm Hydrogen pass)")
    add_camp(sp)
    sp.add_argument("--write", metavar="FILE",
        help="write proposals as JSON for later --apply / extract-apply review")
    mode_grp = sp.add_mutually_exclusive_group()
    mode_grp.add_argument("--deterministic", action="store_true",
        help="deterministic verb-table extraction (default mode)")
    mode_grp.add_argument("--llm", action="store_true",
        help="run lightweight LLM extraction (uses AGY Hydrogen)")
    sp.add_argument("--model",
        help="override model passed with --llm (default: $AGY_GM_LIGHT_MODEL or 'hydrogen')")
    sp.add_argument("--last-session-only", action="store_true",
        help="only scan the last ## Session N block of session-log.md")
    sp.add_argument("--apply", action="store_true",
        help="auto-apply proposals at/above --min-confidence straight into graph.json")
    sp.add_argument("--min-confidence", choices=["low", "medium", "high"], default="high",
        help="(with --apply) lowest confidence tier to auto-apply (default: high)")
    sp.add_argument("--no-auto-nodes", action="store_true",
        help="(with --apply) skip edges referencing unknown nodes")
    sp.set_defaults(func=cmd_extract)

    sp = sub.add_parser("extract-apply",
        help="apply edge proposals from a JSON file produced by extract --write")
    add_camp(sp)
    sp.add_argument("--proposals", required=True, metavar="FILE",
        help="proposals JSON file path")
    sp.add_argument("--pick", metavar="N1,N2,...",
        help="apply only the listed proposal numbers (1-indexed); default: apply all")
    sp.add_argument("--review", action="store_true",
        help="walk proposals one at a time with y/n/q prompts; mutually exclusive with --pick")
    sp.add_argument("--no-auto-nodes", action="store_true",
        help="error on edges referencing unknown nodes instead of auto-creating placeholder npc nodes")
    sp.set_defaults(func=cmd_extract_apply)

    args = p.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
