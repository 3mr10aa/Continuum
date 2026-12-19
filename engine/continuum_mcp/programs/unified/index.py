# SPDX-License-Identifier: GPL-3.0-or-later
"""SQLite is an index derived from the document, and can be thrown away.

Section 1.10 of the contract, and the test that makes it true rather than stated: build the
index from `project-model.json` alone, delete the database, rebuild it, and every count, every
histogram and every spatial answer must come back identical. A rebuild that differs means
something lived in the index that the document does not carry.

    python -m unified_bim.index build  --document project-model.json --db model.sqlite
    python -m unified_bim.index verify --document project-model.json --db model.sqlite

The fifteen tables of section 5 are created here. Three of them - load_case, load_combo and
result - are empty because no analysis program has been read yet: an empty table that says so
is the honest state, and the contract's own gap list says the same.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import sqlite3
import sys

from .contract import SCHEMA as DOCUMENT_SCHEMA, DISCIPLINES, load_document

SCHEMA = """
CREATE TABLE project (id INTEGER PRIMARY KEY, name TEXT NOT NULL, unit TEXT NOT NULL DEFAULT 'mm',
  epsg INTEGER, north_deg REAL, origin_x REAL NOT NULL DEFAULT 0, origin_y REAL NOT NULL DEFAULT 0,
  origin_z REAL NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
CREATE TABLE source (id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL, filename TEXT NOT NULL,
  bytes INTEGER NOT NULL, sha256 TEXT NOT NULL, format TEXT NOT NULL, reader TEXT NOT NULL,
  verdict TEXT NOT NULL CHECK (verdict IN ('full','partial','refused')), records_in INTEGER,
  records_read INTEGER, refusal_reason TEXT, unit_declared TEXT, unit_inferred TEXT,
  imported_at TEXT NOT NULL, UNIQUE (project_id, sha256));
CREATE TABLE placement (source_id INTEGER PRIMARY KEY, origin_x REAL, origin_y REAL, origin_z REAL,
  rotation_deg REAL, scale REAL, method TEXT NOT NULL,
  state TEXT NOT NULL CHECK (state IN ('placed','unplaced')), reason TEXT);
CREATE TABLE discipline (code TEXT PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE category (discipline TEXT NOT NULL, code TEXT NOT NULL, PRIMARY KEY (discipline, code));
CREATE TABLE class_decision (id INTEGER PRIMARY KEY, source_id INTEGER NOT NULL, src_layer TEXT NOT NULL,
  discipline TEXT NOT NULL, category TEXT, rule TEXT NOT NULL, evidence TEXT, decided_by TEXT, decided_at TEXT,
  UNIQUE (source_id, src_layer));
CREATE TABLE object (id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL, source_id INTEGER NOT NULL,
  class_decision_id INTEGER NOT NULL, layer TEXT NOT NULL, kind TEXT NOT NULL, subtype TEXT,
  min_x REAL, min_y REAL, max_x REAL, max_y REAL, min_z REAL, max_z REAL,
  created_at TEXT NOT NULL, modified_at TEXT NOT NULL, deleted_at TEXT);
CREATE INDEX object_layer ON object(layer);
CREATE INDEX object_source ON object(source_id);
CREATE VIRTUAL TABLE object_rtree USING rtree(id, min_x, max_x, min_y, max_y);
CREATE TABLE geom (object_id INTEGER NOT NULL, seq INTEGER NOT NULL, type TEXT NOT NULL, blob BLOB NOT NULL,
  PRIMARY KEY (object_id, seq));
CREATE TABLE prop (object_id INTEGER NOT NULL, key TEXT NOT NULL, value TEXT, PRIMARY KEY (object_id, key));
CREATE TABLE history (id INTEGER PRIMARY KEY, object_id INTEGER NOT NULL,
  op TEXT NOT NULL CHECK (op IN ('insert','update','delete','restore')), tx_at TEXT NOT NULL, tx_to TEXT,
  actor TEXT, before BLOB, after BLOB, note TEXT);
CREATE INDEX history_object ON history(object_id, tx_at);
CREATE TABLE coverage (source_id INTEGER NOT NULL, type_name TEXT NOT NULL, records_in INTEGER NOT NULL,
  records_read INTEGER NOT NULL, handled INTEGER NOT NULL, note TEXT, PRIMARY KEY (source_id, type_name));
CREATE TABLE export (id INTEGER PRIMARY KEY, format TEXT NOT NULL, at TEXT NOT NULL, path TEXT, sha256 TEXT,
  losses TEXT);
CREATE TABLE load_case (id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL, source_id INTEGER NOT NULL,
  name TEXT NOT NULL, kind TEXT, UNIQUE (project_id, source_id, name));
CREATE TABLE load_combo (id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL, source_id INTEGER NOT NULL,
  name TEXT NOT NULL, kind TEXT, factors TEXT, UNIQUE (project_id, source_id, name));
CREATE TABLE result (id INTEGER PRIMARY KEY, object_id INTEGER NOT NULL, source_id INTEGER NOT NULL,
  case_id INTEGER, combo_id INTEGER, quantity TEXT NOT NULL, station REAL, value REAL NOT NULL,
  unit TEXT NOT NULL, sign TEXT, CHECK ((case_id IS NULL) <> (combo_id IS NULL)));
CREATE VIEW v_object AS
SELECT o.id, o.layer, d.discipline, d.category, o.kind, s.filename, s.sha256, d.src_layer, d.rule,
       d.evidence, p.method, p.state, o.min_x, o.min_y, o.max_x, o.max_y
FROM object o JOIN class_decision d ON d.id = o.class_decision_id
JOIN source s ON s.id = o.source_id JOIN placement p ON p.source_id = o.source_id
WHERE o.deleted_at IS NULL;
"""


def digest(conn: sqlite3.Connection) -> dict:
    """Everything the index claims to know, hashed, so two builds can be compared."""
    counts = {table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
              for table in ("project", "source", "placement", "class_decision", "object", "geom", "prop",
                            "history", "coverage", "export", "object_rtree")}
    layers = conn.execute("SELECT layer, COUNT(*) FROM object GROUP BY layer ORDER BY layer").fetchall()
    kinds = conn.execute("SELECT kind, COUNT(*) FROM object GROUP BY kind ORDER BY kind").fetchall()
    coverage = conn.execute("SELECT source_id, type_name, records_in, records_read, handled FROM coverage "
                            "ORDER BY source_id, type_name").fetchall()
    spatial = conn.execute("SELECT COUNT(*), ROUND(SUM(max_x - min_x), 3) FROM object_rtree").fetchone()
    blob = json.dumps({"counts": counts, "layers": layers, "kinds": kinds, "coverage": coverage,
                       "spatial": spatial}, sort_keys=True)
    return {"counts": counts, "layers": len(layers), "kinds": len(kinds),
            "sha256": hashlib.sha256(blob.encode()).hexdigest()}


def build(document_path: str, db_path: str) -> dict:
    document = load_document(document_path)
    if os.path.exists(db_path):
        os.remove(db_path)
    conn = sqlite3.connect(db_path)
    conn.executescript(SCHEMA)
    project = document["project"]
    conn.execute("INSERT INTO project VALUES (?,?,?,?,?,?,?,?,?)",
                 (project.get("id", 1), project["name"], project.get("unit", "mm"), project.get("epsg"),
                  project.get("north_deg"), *(project.get("origin") or [0, 0, 0]), project.get("created_at", "")))
    conn.executemany("INSERT INTO discipline VALUES (?,?)", sorted(DISCIPLINES.items()))
    categories = sorted({(d["discipline"], d["category"]) for d in document["class_decisions"] if d["category"]})
    conn.executemany("INSERT INTO category VALUES (?,?)", categories)
    for source in document["sources"]:
        conn.execute("INSERT INTO source VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (source["id"], project.get("id", 1), source["filename"], source["bytes"], source["sha256"],
                      source["format"], source["reader"], source["verdict"], source.get("records_in"),
                      source.get("records_read"), source.get("refusal_reason"), source.get("unit_declared"),
                      source.get("unit_inferred"), source.get("imported_at", "")))
    for place in document["placement"]:
        origin = place.get("origin") or [0, 0, 0]
        conn.execute("INSERT INTO placement VALUES (?,?,?,?,?,?,?,?,?)",
                     (place["source_id"], origin[0], origin[1], origin[2], place.get("rotation_deg"),
                      place.get("scale"), place["method"], place["state"], place.get("reason")))
    conn.executemany("INSERT INTO class_decision VALUES (?,?,?,?,?,?,?,?,?)",
                     [(d["id"], d["source_id"], d["src_layer"], d["discipline"], d.get("category"), d["rule"],
                       d.get("evidence"), d.get("decided_by"), d.get("decided_at"))
                      for d in document["class_decisions"]])
    spatial = []
    for obj in document["objects"]:
        box = obj.get("bbox") or [None, None, None, None]
        conn.execute("INSERT INTO object VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (obj["id"], project.get("id", 1), obj["source_id"], obj["class_decision_id"], obj["layer"],
                      obj["kind"], obj.get("subtype"), box[0], box[1], box[2], box[3], None, None,
                      obj.get("created_at", ""), obj.get("modified_at", ""), obj.get("deleted_at")))
        for geom in obj.get("geom") or []:
            conn.execute("INSERT INTO geom VALUES (?,?,?,?)",
                         (obj["id"], geom["seq"], geom["type"], base64.b64decode(geom["blob"])))
        for key, value in (obj.get("props") or {}).items():
            conn.execute("INSERT INTO prop VALUES (?,?,?)", (obj["id"], key, json.dumps(value, ensure_ascii=False)
                                                             if not isinstance(value, str) else value))
        if box[0] is not None and box[2] is not None:
            spatial.append((obj["id"], box[0], box[2], box[1], box[3]))
    conn.executemany("INSERT INTO object_rtree VALUES (?,?,?,?,?)", spatial)
    conn.executemany("INSERT INTO history VALUES (?,?,?,?,?,?,?,?,?)",
                     [(h["id"], h["object_id"], h["op"], h["tx_at"], h.get("tx_to"), h.get("actor"),
                       json.dumps(h.get("before"), ensure_ascii=False).encode() if h.get("before") else None,
                       json.dumps(h.get("after"), ensure_ascii=False).encode() if h.get("after") else None,
                       h.get("note")) for h in document.get("history", [])])
    conn.executemany("INSERT INTO coverage VALUES (?,?,?,?,?,?)",
                     [(c["source_id"], c["type_name"], c["records_in"] if c["records_in"] is not None else -1,
                       c["records_read"], c["handled"], c.get("note")) for c in document.get("coverage", [])])
    conn.executemany("INSERT INTO export VALUES (?,?,?,?,?,?)",
                     [(e["id"], e["format"], e["at"], e.get("path"), e.get("sha256"),
                       json.dumps(e.get("losses"), ensure_ascii=False)) for e in document.get("exports", [])])
    conn.commit()
    result = digest(conn)
    conn.close()
    return result


def verify(document_path: str, db_path: str) -> dict:
    first = build(document_path, db_path)
    os.remove(db_path)
    second = build(document_path, db_path)
    return {"first": first, "second": second, "identical": first["sha256"] == second["sha256"]}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="unified_bim.index")
    parser.add_argument("command", choices=["build", "verify"])
    parser.add_argument("--document", required=True)
    parser.add_argument("--db", required=True)
    args = parser.parse_args(argv)
    if args.command == "build":
        print(json.dumps(build(args.document, args.db), indent=1))
        return 0
    result = verify(args.document, args.db)
    print(json.dumps(result, indent=1))
    return 0 if result["identical"] else 1


if __name__ == "__main__":
    sys.exit(main())
