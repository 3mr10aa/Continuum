"""CSI MasterFormat tree + link to this server's tools.

Data lives in autodesk_mcp/data/ (read from disk, no network):
  csi_masterformat.json  divisions (level 1) and sections (levels 2+), every node names its source
  csi_tool_map.json      per division: which of our tools serve it, or an explicit "none" with the reason

Only numbers, titles and our own mapping are stored. Specification text is never stored.
Nothing here counts from memory: every figure reported by coverage()/verify() is recounted from the files.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from pathlib import Path

DATA = Path(__file__).resolve().parent / "data"
TREE_FILE = DATA / "csi_masterformat.json"
MAP_FILE = DATA / "csi_tool_map.json"

DIVISION_STATUS = {"titled", "disputed", "reserved"}
COVERAGE = {"direct", "partial", "none"}
NUMBER = re.compile(r"^(\d{2})(\d{2})(\d{2})(?:\.(\d{1,2}))?$")


def load_tree(path: Path | None = None) -> dict:
    return json.loads(Path(path or TREE_FILE).read_text(encoding="utf-8"))


def load_map(path: Path | None = None) -> dict:
    return json.loads(Path(path or MAP_FILE).read_text(encoding="utf-8"))


def normalize(number: str) -> str | None:
    """'03 30 00', '033000', '03.30.00', '03 30 00.13' -> '03 30 00' / '03 30 00.13'. None if not a MasterFormat number."""
    raw = str(number).strip()
    m = re.match(r"^(\d{2})[ .]?(\d{2})[ .]?(\d{2})(?:\.(\d{1,2}))?$", raw)
    if not m:
        return None
    a, b, c, d = m.groups()
    return f"{a} {b} {c}" + (f".{d}" if d else "")


def level_by_pattern(number: str) -> int:
    """Level guessed from the digit pattern only. NOT authoritative: some official level-2 entries
    do not follow the pattern (e.g. numbers ending in 05), so these levels are stored as level_basis='pattern'."""
    n = normalize(number)
    a, b, c = n[:2], n[3:5], n[6:8]
    if "." in n:
        return 5
    if b == "00" and c == "00":
        return 1
    if c != "00":
        return 4
    return 2 if b.endswith("0") else 3


# ------------------------------------------------------------------ queries
def division_index(tree: dict) -> dict:
    return {d["number"]: d for d in tree["divisions"]}


def tree_view(tree: dict, division: str | None = None, depth: int = 1) -> dict:
    divs = tree["divisions"]
    secs = tree["sections"]
    if division is not None:
        division = str(division).zfill(2)
        divs = [d for d in divs if d["number"] == division]
        if not divs:
            raise KeyError(f"no division {division} (valid: 00-49)")
    out = []
    for d in divs:
        node = {k: d[k] for k in ("number", "title", "status", "confidence") if k in d}
        mine = [s for s in secs if s["number"][:2] == d["number"]]
        node["sections_loaded"] = len(mine)
        if depth >= 2:
            node["sections"] = [s for s in mine if s["level"] <= depth]
        out.append(node)
    return {"divisions": out, "sections_status": tree["sections_status"],
            "sections_loaded_total": len(secs)}


def lookup(tree: dict, tmap: dict, number: str) -> dict:
    n = normalize(number)
    if n is None:
        return {"found": False, "reason": f"'{number}' is not a MasterFormat number (expected NN NN NN)"}
    div = division_index(tree).get(n[:2])
    if div is None:
        return {"found": False, "number": n, "reason": f"division {n[:2]} is outside 00-49"}
    mp = tmap["divisions"].get(div["number"])
    link = ({"coverage": "not_applicable", "reason": "reserved division"} if div["status"] == "reserved" else
            {k: mp[k] for k in ("coverage", "tools", "evidence", "gap_reason")})
    if n[3:] == "00 00":
        return {"found": True, "level": 1, "node": div, "tool_link": link}
    sec = next((s for s in tree["sections"] if s["number"] == n), None)
    if sec:
        return {"found": True, "level": sec["level"], "node": sec, "division": div["number"], "tool_link": link}
    return {"found": False, "number": n, "division": div["number"], "division_title": div.get("title"),
            "division_status": div["status"],
            "reason": "section not loaded: this tree holds divisions only unless the official list has been imported "
                      "(see csi_verify). Absence here does NOT mean the number does not exist in MasterFormat.",
            "tool_link_for_division": link}


def coverage(tree: dict) -> dict:
    divs, secs = tree["divisions"], tree["sections"]
    by_status = {s: sum(d["status"] == s for d in divs) for s in sorted(DIVISION_STATUS)}
    levels: dict[str, int] = {}
    for s in secs:
        levels[str(s["level"])] = levels.get(str(s["level"]), 0) + 1
    active = [d["number"] for d in divs if d["status"] != "reserved"]
    with_secs = {s["number"][:2] for s in secs}
    return {"division_slots": len(divs), "divisions_by_status": by_status,
            "divisions_with_title_conflict": [d["number"] for d in divs
                                              if d["confidence"] in ("sources_differ_on_wording", "sources_conflict_on_existence")],
            "sections_loaded": len(secs), "sections_by_level": levels,
            "sections_with_pattern_only_level": sum(s.get("level_basis") == "pattern" for s in secs),
            "non_reserved_divisions": len(active),
            "non_reserved_divisions_with_sections": sum(a in with_secs for a in active),
            "non_reserved_divisions_without_sections": [a for a in active if a not in with_secs]}


def tool_map(tree: dict, tmap: dict, division: str | None = None) -> dict:
    rows = []
    for d in tree["divisions"]:
        if division is not None and d["number"] != str(division).zfill(2):
            continue
        if d["status"] == "reserved":
            rows.append({"division": d["number"], "title": None, "status": "reserved", "coverage": "not_applicable"})
            continue
        m = tmap["divisions"][d["number"]]
        rows.append({"division": d["number"], "title": d["title"], "status": d["status"], **m})
    if division is not None and not rows:
        raise KeyError(f"no division {division}")
    cnt = {c: sum(r["coverage"] == c for r in rows) for c in sorted(COVERAGE | {"not_applicable"})}
    return {"rows": rows, "counts": cnt, "cross_cutting": tmap["cross_cutting_tools"]}


def gaps(tree: dict, tmap: dict) -> dict:
    """Divisions with no tool (and, separately, only partial coverage), ranked by tier, then loaded section count
    (largest first), then number. Section counts are 0 until the official list is imported - say so, don't guess."""
    secs_per: dict[str, int] = {}
    for s in tree["sections"]:
        secs_per[s["number"][:2]] = secs_per.get(s["number"][:2], 0) + 1
    sizes_known = bool(tree["sections"])

    def row(d):
        m = tmap["divisions"][d["number"]]
        return {"division": d["number"], "title": d["title"], "status": d["status"], "tier": m["tier"],
                "tier_reason": m["tier_reason"], "gap_reason": m["gap_reason"], "coverage": m["coverage"],
                "tools_today": m["tools"],
                "sections_loaded": secs_per.get(d["number"], 0) if sizes_known else None}

    live = [d for d in tree["divisions"] if d["status"] != "reserved"]
    key = lambda r: (r["tier"], -(r["sections_loaded"] or 0), r["division"])
    none_rows = sorted((row(d) for d in live if tmap["divisions"][d["number"]]["coverage"] == "none"), key=key)
    part_rows = sorted((row(d) for d in live if tmap["divisions"][d["number"]]["coverage"] == "partial"), key=key)
    return {"no_tool": none_rows, "partial_only": part_rows,
            "ranking": "tier (editorial, see csi_tool_map.json tier_note) -> sections loaded desc -> division number",
            "size_known": sizes_known,
            "size_note": None if sizes_known else
            "Section counts are unknown because levels 2-4 are not loaded; ranking is by tier only. "
            "Gaps at section level (e.g. which concrete sections have no tool) cannot be listed until the official list is imported.",
            "reserved_slots_skipped": [d["number"] for d in tree["divisions"] if d["status"] == "reserved"]}


# ------------------------------------------------------------------ validation
def validate(tree: dict, tmap: dict, tool_names: set[str] | None = None) -> list[str]:
    """Return a list of problems (empty list = internally consistent). Never ignores an empty/unsourced node."""
    p: list[str] = []
    srcs = tree.get("sources", {})
    divs = tree.get("divisions", [])
    nums = [d.get("number") for d in divs]
    if nums != [f"{i:02d}" for i in range(50)]:
        p.append("divisions must be exactly 00..49 in order, once each")
    for d in divs:
        n = d.get("number")
        if d.get("status") not in DIVISION_STATUS:
            p.append(f"division {n}: bad status {d.get('status')!r}")
        if not d.get("sources") or any(s not in srcs for s in d["sources"]):
            p.append(f"division {n}: missing or unknown source")
        if d.get("status") == "reserved":
            if d.get("title") is not None:
                p.append(f"division {n}: reserved but has a title")
        elif not (isinstance(d.get("title"), str) and d["title"].strip()):
            p.append(f"division {n}: non-reserved without title")
        if d.get("confidence") in ("sources_differ_on_wording", "sources_conflict_on_existence") and not d.get("note"):
            p.append(f"division {n}: conflict without a note")
    seen = set()
    div_status = {d["number"]: d["status"] for d in divs}
    for s in tree.get("sections", []):
        n = s.get("number")
        if normalize(n or "") != n:
            p.append(f"section {n!r}: not a normalized number")
            continue
        if n in seen:
            p.append(f"section {n}: duplicate")
        seen.add(n)
        if not (isinstance(s.get("title"), str) and s["title"].strip()):
            p.append(f"section {n}: empty title")
        if div_status.get(n[:2], "reserved") == "reserved":
            p.append(f"section {n}: division {n[:2]} is reserved/unknown")
        if s.get("source") not in srcs:
            p.append(f"section {n}: source {s.get('source')!r} not in sources")
        if s.get("level") not in (2, 3, 4, 5) or s.get("level_basis") not in ("pattern", "source"):
            p.append(f"section {n}: bad level/level_basis")
    live = {d["number"] for d in divs if d["status"] != "reserved"}
    mp = tmap.get("divisions", {})
    for n in sorted(live):
        m = mp.get(n)
        if not m:
            p.append(f"tool map: division {n} has no entry (write 'none' with a reason, do not omit)")
            continue
        if m.get("coverage") not in COVERAGE:
            p.append(f"tool map {n}: bad coverage")
        if m.get("tier") not in (1, 2, 3, 4, 5) or not m.get("tier_reason"):
            p.append(f"tool map {n}: tier/tier_reason missing")
        if m.get("coverage") == "none":
            if m.get("tools") or not (m.get("gap_reason") or "").strip():
                p.append(f"tool map {n}: 'none' needs empty tools and a gap_reason")
        else:
            if not m.get("tools") or not (m.get("evidence") or "").strip() or not (m.get("gap_reason") or "").strip():
                p.append(f"tool map {n}: {m.get('coverage')} needs tools, evidence and gap_reason")
        if tool_names is not None:
            for t in m.get("tools", []):
                if t not in tool_names:
                    p.append(f"tool map {n}: unknown tool {t}")
    for n in mp:
        if n not in live:
            p.append(f"tool map has entry for {n}, which is reserved or absent")
    if tool_names is not None:
        for t in tmap.get("cross_cutting_tools", {}).get("tools", []):
            if t not in tool_names:
                p.append(f"cross-cutting: unknown tool {t}")
    return p


def verify(tree: dict, tmap: dict, tool_names: set[str] | None = None) -> dict:
    """Completeness verdict. 'complete_relative_to_source' needs: no validation problems, an imported official file
    (kind official_file, with sha256), and at least one section under every non-reserved division.
    Even then it is complete only relative to that file; the file's own completeness is the licence holder's to confirm."""
    problems = validate(tree, tmap, tool_names)
    cov = coverage(tree)
    official = [k for k, s in tree["sources"].items() if s.get("kind") == "official_file" and s.get("sha256")]
    reasons = []
    if problems:
        reasons.append(f"{len(problems)} validation problem(s)")
    if not official:
        reasons.append("no official numbers-and-titles file has been imported")
    if cov["non_reserved_divisions_without_sections"]:
        reasons.append(f"{len(cov['non_reserved_divisions_without_sections'])} of {cov['non_reserved_divisions']} "
                       f"non-reserved divisions have no sections loaded")
    if cov["divisions_with_title_conflict"]:
        reasons.append(f"{len(cov['divisions_with_title_conflict'])} divisions have conflicting sources")
    status = "complete_relative_to_source" if not reasons else "incomplete"
    return {"status": status, "reasons": reasons, "problems": problems, "coverage": cov,
            "counting_method": "recounted from csi_masterformat.json on every call; division slots are 00..49 (50); "
                               "sections are the entries of the 'sections' array grouped by 'level'"}


# ------------------------------------------------------------------ import of the official list
LINE = re.compile(r"^\s*(\d{2})[ .]?(\d{2})[ .]?(\d{2})(\.\d{1,2})?\s*(?:[-–—:]|\s)\s*(\S.*?)\s*$")
DIV_HEADER = re.compile(r"^\s*DIVISION\s+(\d{2})\s*[-–—:]?\s*(.*?)\s*$", re.I)


def parse_list(text: str, fmt: str = "text") -> dict:
    """Parse an official numbers-and-titles export. fmt 'text': lines like '03 30 00 Title' (level guessed from pattern);
    fmt 'csv': columns number,title[,level] (level taken from the file when present)."""
    entries, headers, unparsed = {}, {}, []
    conflicts = []
    if fmt == "csv":
        rows = [r for r in csv.reader(io.StringIO(text)) if r and any(c.strip() for c in r)]
        lines = [(r, None) for r in rows]
    else:
        lines = [(ln, None) for ln in text.splitlines() if ln.strip()]
    for item, _ in lines:
        if fmt == "csv":
            raw_num, title = item[0].strip(), (item[1].strip() if len(item) > 1 else "")
            lvl = item[2].strip() if len(item) > 2 and item[2].strip().isdigit() else None
            n = normalize(raw_num)
            if n is None or not title:
                if raw_num.lower() in ("number", "section", "code"):   # header row
                    continue
                unparsed.append(",".join(item)); continue
        else:
            h = DIV_HEADER.match(item)
            if h:
                headers[h.group(1)] = h.group(2); continue
            m = LINE.match(item)
            if not m:
                unparsed.append(item.strip()); continue
            n = f"{m.group(1)} {m.group(2)} {m.group(3)}" + (m.group(4) or "")
            title, lvl = m.group(5), None
        if n in entries and entries[n]["title"] != title:
            conflicts.append({"number": n, "titles": [entries[n]["title"], title]}); continue
        entries[n] = {"number": n, "title": title,
                      "level": int(lvl) if lvl else level_by_pattern(n),
                      "level_basis": "source" if lvl else "pattern"}
    return {"entries": entries, "division_headers": headers, "unparsed": unparsed, "conflicts": conflicts}


def import_into(tree: dict, text: str, *, fmt: str, source_name: str, edition: str) -> tuple[dict, dict]:
    """Return (new_tree, report). The official file is the authority for division titles: a division-level entry
    (NN 00 00 line, or a 'DIVISION NN' header) sets that division's title and confidence, and the previous value is kept
    under 'history'. A division that was reserved/disputed becomes titled only when the file itself names it.
    Sections under a division that is still reserved or unknown are rejected and counted. Nothing is dropped silently."""
    if not edition.strip():
        raise ValueError("edition is required (which MasterFormat edition is this file?)")
    parsed = parse_list(text, fmt)
    sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
    sid = "S3"
    while sid in tree["sources"] and tree["sources"][sid].get("sha256") != sha:
        sid = f"S{int(sid[1:]) + 1}"
    new = json.loads(json.dumps(tree))
    divs = division_index(new)

    file_div_titles = dict(parsed["division_headers"])
    for n, e in parsed["entries"].items():
        if e["level"] == 1:
            file_div_titles[n[:2]] = e["title"]
    div_checks, changed = [], []
    for num, ttl in sorted(file_div_titles.items()):
        d = divs.get(num)
        if d is None:
            continue
        known = {t.strip().lower() for t in [d.get("title") or ""] + list(d.get("title_variants", {}).values())
                 + ([d["conflict"]["S1"]] if "conflict" in d else []) if t}
        match = ttl.strip().lower() in known
        div_checks.append({"division": num, "file_title": ttl, "table_title_before": d["title"],
                           "matched_a_known_title": match, "previous_status": d["status"]})
        if ttl.strip() and (d["title"] != ttl or d["status"] != "titled" or d["confidence"] != "official_file_confirms"):
            d.setdefault("history", []).append({k: d.get(k) for k in ("title", "status", "confidence")})
            d["title"], d["status"], d["confidence"] = ttl.strip(), "titled", "official_file_confirms"
            d["sources"] = sorted(set(d["sources"]) | {sid})
            d.pop("note", None)
            changed.append(num)

    added, rejected = [], []
    for n, e in parsed["entries"].items():
        if e["level"] == 1:
            continue
        d = divs.get(n[:2])
        if d is None or d["status"] == "reserved":
            rejected.append(n); continue
        added.append({**e, "source": sid})
    new["sources"][sid] = {"kind": "official_file", "name": source_name, "edition": edition, "sha256": sha,
                           "entries_parsed": len(parsed["entries"]), "sections_added": len(added),
                           "unparsed_line_count": len(parsed["unparsed"]),
                           "unparsed_first_20": parsed["unparsed"][:20],
                           "title_conflicts": parsed["conflicts"], "format": fmt}
    existing = {s["number"]: s for s in new["sections"]}
    replaced = sum(1 for a in added if a["number"] in existing and existing[a["number"]]["title"] != a["title"])
    for a in added:
        existing[a["number"]] = a
    new["sections"] = [existing[k] for k in sorted(existing)]
    new["sections_status"] = {"loaded": bool(new["sections"]),
                              "reason": f"Loaded from {source_name} ({edition}), sha256 {sha[:12]}...",
                              "how_to_load": "re-run scripts/csi_import.py with a new file to add or replace entries"}
    report = {"source_id": sid, "entries_parsed": len(parsed["entries"]), "sections_added_or_updated": len(added),
              "titles_replaced": replaced, "divisions_updated_from_file": changed,
              "rejected_division_reserved_or_unknown": rejected,
              "unparsed_line_count": len(parsed["unparsed"]), "title_conflicts_in_file": parsed["conflicts"],
              "division_title_checks": div_checks,
              "divisions_whose_title_matched_no_known_title": [c["division"] for c in div_checks if not c["matched_a_known_title"]]}
    return new, report
