"""Hybrid retrieval: dense + literal + settings/facts side indexes.

Measurements this unit is built on (12 real questions, same corpus, 2026-12-10).
Every line here is a measured result, not a preference:

NEGATIVE RESULTS - do not repeat these:
* 400-char chunks with dense search only: rank-1 dropped 4/12 -> 0/12 while
  answer-in-top-5 rose 7/12 -> 8/12. Smaller chunks alone make the "which file"
  signal worse, so chunk size is never shipped on its own.
* A BM25/lexical channel alone at 900-char chunks: 4/12 rank-1, no gain over
  dense. At 400-char chunks it only pays off fused with dense (rank-1 0 -> 4).
* Fusing the settings index at equal weight with RRF: identical to without it
  (4/12, 5/12, 8/12). Weighting it x3: answer-in-top-5 fell 8/12 -> 7/12.
* Routing on the word "default" (or its Arabic equivalent): best top-5 (9/12)
  but it broke questions that merely contain the word - Q1 1/1 -> 3/3 and
  Q12 1/1 -> 1/3. Keyword routing is not used here.

WHAT WORKS: gap-routed side indexes - a side index only contributes when the
identifier it knows about is absent from the dense top-5. That keeps Q1 and Q12
at rank 1 while fixing Q3/Q4/Q10 (all three: file rank 1, answer rank 1).
Result: rank-1 6/12, top-5 8/12, answer-in-top-5 11/12.

MEASURED AFTER THIS UNIT WAS WIRED (same 12 questions):
* plain mode (dense + literal + gap-routed settings + facts): rank-1 8/12,
  top-5 10/12, answer-in-top-5 11/12.
* counting questions: Q7 and Q8 went from "no hit at all" to file rank 1 and
  answer rank 1 once index_json_facts summarised the JSON structure. Retrieval
  alone can never answer them; the number is not in any text chunk.
* file-level citation (file_level=True): rank-1 8 -> 6, answer-in-top-5 11 -> 9.
  It fixes Q2's answer rank (5 -> 1) and Q9's (2 -> 1) but displaces the right
  file for Q1 and Q8, so it is NOT the default. Citation precision for Q9/Q11
  needs a definition-site map (identifier -> file that declares it) built from
  the code, not chunk aggregation.
"""
from __future__ import annotations
import ast, json, math, re
from pathlib import Path
from typing import Any

STOP = set("""a an the is are was were be been being of in on at to for from by with about into over after before
what which who whom whose how many much does do did done it its this that these those and or not no if then than
there here i you he she we they me my your our their as such can could should would will shall may might must
إيه ايه ما ماذا اللي التي الذي في من على عن إلى الى هو هي هم كام كم يعني بتاع بتاعة والـ الـ""".split())

def identifiers(query: str) -> list[str]:
    """Candidate literal identifiers, including a_b / a_b_c joins of query words."""
    toks = [t for t in re.findall(r"[A-Za-z][A-Za-z0-9_]+", query) if t.lower() not in STOP and len(t) >= 3]
    out = {t.lower() for t in toks}
    out |= {f"{a.lower()}_{b.lower()}" for a, b in zip(toks, toks[1:])}
    out |= {f"{a.lower()}_{b.lower()}_{c.lower()}" for a, b, c in zip(toks, toks[1:], toks[2:])}
    return [c for c in out if len(c) >= 4]

def literal_scores(query: str, texts: list[str]) -> list[float]:
    cands = identifiers(query)
    if not cands:
        return [0.0] * len(texts)
    low = [t.lower() for t in texts]
    n = len(texts)
    idf = {c: math.log(1 + n / (1 + sum(1 for t in low if c in t))) for c in cands}
    out = []
    for t in low:
        s = 0.0
        for c in cands:
            k = t.count(c)
            if k:
                s += idf[c] * min(k, 4)
                if re.search(rf"{re.escape(c)}\s*[:=]", t):
                    s *= 1.6
        out.append(s)
    return out

def _rrf(lists: list[tuple[list[dict], float]]) -> list[dict]:
    acc: dict[str, dict] = {}
    for lst, weight in lists:
        for rank, item in enumerate(lst, 1):
            key = item["record_id"]
            acc.setdefault(key, {"score": 0.0, "item": item})
            acc[key]["score"] += weight / (60 + rank)
    return [x["item"] for x in sorted(acc.values(), key=lambda x: -x["score"])]

class HybridRetriever:
    """Dense + literal fusion with gap-routed settings/facts indexes and file-level citation."""

    def __init__(self, store: Any, embedder: Any, *, text_collection: str = "continuum_text_400",
                 settings_collection: str = "continuum_settings", facts_collection: str = "continuum_facts",
                 candidate_k: int = 20):
        self.store, self.embedder = store, embedder
        self.text_collection = text_collection
        self.settings_collection = settings_collection
        self.facts_collection = facts_collection
        self.candidate_k = candidate_k
        self.symbols: dict = {}
        self._docs: list[str] | None = None
        self._ids: list[str] = []
        self._meta: list[dict] = []

    # ---- corpus cache -------------------------------------------------
    def _load_corpus(self) -> None:
        if self._docs is not None:
            return
        client = getattr(self.store, "_client", None)
        if client is None:
            raise RuntimeError("HybridRetriever needs a ChromaVectorStore to read the corpus cache.")
        got = client.get_collection(self.text_collection).get(include=["documents", "metadatas"])
        self._ids = got["ids"]
        self._docs = got["documents"]
        self._meta = got["metadatas"]
        self._by_id = {i: k for k, i in enumerate(self._ids)}

    def neighbours(self, record_id: str) -> str:
        """Text of the chunk plus its two neighbours, so a name pair split by a boundary is still whole."""
        self._load_corpus()
        if ":" not in record_id:
            return ""
        sid, idx = record_id.rsplit(":", 1)
        try:
            i = int(idx)
        except ValueError:
            return ""
        parts = []
        for j in (i - 1, i, i + 1):
            rid = f"{sid}:{j}"
            if rid in self._by_id:
                parts.append(self._docs[self._by_id[rid]])
        return "\n".join(parts)

    # ---- side indexes -------------------------------------------------
    def index_settings(self, package_dir: Path) -> int:
        """One document per configuration field, taken from the code that declares it."""
        docs, seen = [], set()
        for path in sorted(Path(package_dir).rglob("*.py")):
            try:
                src = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if "BaseSettings" not in src and "env_prefix" not in src:
                continue
            try:
                tree = ast.parse(src)
            except SyntaxError:
                continue
            for node in ast.walk(tree):
                if not (isinstance(node, ast.ClassDef) and any("BaseSettings" in ast.unparse(b) for b in node.bases)):
                    continue
                for stmt in node.body:
                    if not isinstance(stmt, ast.AnnAssign) or stmt.value is None:
                        continue
                    name = ast.unparse(stmt.target)
                    if (name, ast.unparse(stmt.value)) in seen:
                        continue
                    seen.add((name, ast.unparse(stmt.value)))
                    raw = (ast.get_source_segment(src, stmt) or "").strip()
                    docs.append({"id": f"set:{name}", "uri": str(path),
                                 "text": f"SETTING {name}\nline: {raw}\nenv: CONTINUUM_{name.upper()}\n"
                                         f"default: {ast.unparse(stmt.value)}\ntype: {ast.unparse(stmt.annotation)}\n"
                                         f"file: {path.name}"})
        self._upsert(self.settings_collection, docs)
        return len(docs)

    def index_json_facts(self, files: list[Path]) -> int:
        """Structural summaries for JSON sources: retrieval cannot count, this can."""
        docs, seen = [], set()
        for path in files:
            try:
                raw = Path(path).read_text(encoding="utf-8", errors="replace")
                data = json.loads(raw)
            except Exception:
                continue
            digest = __import__("hashlib").sha256(raw.encode("utf-8", "replace")).hexdigest()[:10]
            if digest in seen:
                continue
            seen.add(digest)
            if isinstance(data, list):
                kinds: dict[str, int] = {}
                for row in data:
                    if isinstance(row, dict):
                        for key in ("kind", "type", "category"):
                            if isinstance(row.get(key), str):
                                kinds[row[key]] = kinds.get(row[key], 0) + 1
                                break
                keys = sorted({k for row in data if isinstance(row, dict) for k in row})
                body = (f"JSON FILE {Path(path).name}\ntype: array\nentries: {len(data)}\n"
                        f"item keys: {', '.join(keys[:20])}\n"
                        + (f"counts by kind: {', '.join(f'{k}={v}' for k, v in sorted(kinds.items()))}\n" if kinds else ""))
            elif isinstance(data, dict):
                lines = [f"JSON FILE {Path(path).name}", "type: object",
                         f"keys: {', '.join(list(data)[:20])}"]
                biggest = None
                for key, value in data.items():
                    if isinstance(value, list):
                        lines.append(f"{key}: {len(value)} items")
                        if biggest is None or len(value) > len(biggest[1]):
                            biggest = (key, value)
                    elif isinstance(value, dict):
                        lines.append(f"{key}: {len(value)} keys")
                if biggest:
                    kinds = {}
                    for row in biggest[1]:
                        if isinstance(row, dict):
                            for key in ("kind", "type", "category"):
                                if isinstance(row.get(key), str):
                                    kinds[row[key]] = kinds.get(row[key], 0) + 1
                                    break
                    if kinds:
                        lines.append(f"counts by {biggest[0]} kind: " + ", ".join(f"{k}={v}" for k, v in sorted(kinds.items())))
                body = "\n".join(lines) + "\n"
            else:
                continue
            docs.append({"id": f"fact:{Path(path).name}:{digest}", "uri": str(path), "text": body})
        self._upsert(self.facts_collection, docs)
        return len(docs)

    def _upsert(self, collection: str, docs: list[dict]) -> None:
        if not docs:
            return
        from ..models import ChunkRecord
        vecs = self.embedder.encode([d["text"] for d in docs])
        recs = [ChunkRecord(record_id=d["id"], source_id=d["id"], text=d["text"],
                            embedding_model_id=self.embedder.model_id, embedding=v,
                            metadata={"uri": d["uri"], "filename": Path(d["uri"]).name})
                for d, v in zip(docs, vecs)]
        self.store.upsert(collection, recs)

    # ---- search -------------------------------------------------------
    def _side(self, collection: str, vector: list[float], query: str) -> list[dict]:
        try:
            rows = [r.model_dump() for r in self.store.query(collection, vector, 10)]
        except Exception:
            return []
        cands = identifiers(query)
        hits = [r for r in rows if any(c in (r.get("text") or "").lower() for c in cands)]
        return hits or rows[:5]

    def index_symbols(self, files: list) -> int:
        """Build the definition map used to correct citations."""
        from .definitions import symbol_map
        self.symbols = symbol_map(list(files))
        return len(self.symbols)

    def search(self, query: str, top_k: int = 5, *, file_level: bool | str = False,
               symbol_citation: bool = False) -> list[dict]:
        """file_level: False = rank chunks, True = rank files, "expand" = rank chunks, return chunk with neighbours."""
        if not query.strip():
            raise ValueError("query must not be empty")
        self._load_corpus()
        vector = self.embedder.encode([query])[0]
        dense = [r.model_dump() for r in self.store.query(self.text_collection, vector, self.candidate_k)]
        lit = literal_scores(query, self._docs)
        lit_rank = [i for i in sorted(range(len(self._docs)), key=lambda i: -lit[i])[:self.candidate_k] if lit[i] > 0]
        lit_items = [{"record_id": self._ids[i], "text": self._docs[i], "uri": (self._meta[i] or {}).get("uri", "")}
                     for i in lit_rank]
        fused = _rrf([(dense, 1.0), (lit_items, 1.0)])

        # gap-routed side indexes: only when the identifier is absent from the dense top-5
        top5_text = " ".join((r.get("text") or "") for r in fused[:5]).lower()
        side = self._side(self.settings_collection, vector, query)
        cands = identifiers(query)
        missing = [c for c in cands if any(c in (s.get("text") or "").lower() for s in side) and c not in top5_text]
        if missing:
            head = [s for s in side if any(c in (s.get("text") or "").lower() for c in missing)][:2]
            fused = head + [r for r in fused if r["record_id"] not in {h["record_id"] for h in head}]

        # facts: a counting question names its file; the summary decides it, retrieval cannot count
        facts = self._side(self.facts_collection, vector, query)
        low_q = query.lower()
        # whole-word match on the file name: "knowledge" inside "KnowledgeService" is not a file reference
        named = [f for f in facts
                 if re.search(rf"\b{re.escape(Path(f.get('uri', '')).name.lower())}\b", low_q)
                 or re.search(rf"\b{re.escape(Path(f.get('uri', '')).stem.lower())}\b", low_q)]
        if named:
            fused = named[:2] + [r for r in fused if r["record_id"] not in {n["record_id"] for n in named}]

        if symbol_citation and self.symbols:
            from .definitions import symbols_in
            hit = symbols_in(query, self.symbols)
            if hit:
                target = next(iter(hit.values()))
                match = next((r for r in fused if r.get("uri") == target), None)
                if match is None:
                    # the defining file is not in the fused list: take its best-matching chunk, not its first line
                    own = [i for i, m in enumerate(self._meta) if (m or {}).get("uri") == target]
                    if own:
                        idx = max(own, key=lambda i: lit[i]) if lit else own[0]
                        match = {"record_id": self._ids[idx], "text": self._docs[idx], "uri": target}
                if match is not None:
                    fused = [match] + [r for r in fused if r["record_id"] != match["record_id"]]

        rows = []
        if not file_level or file_level == "expand":
            for r in fused[:top_k]:
                text = (self.neighbours(r["record_id"]) or r.get("text", "")) if file_level == "expand" else r.get("text", "")
                rows.append({"record_id": r["record_id"], "uri": r.get("uri", ""), "text": text,
                             "score": round(1 / (1 + fused.index(r)), 4)})
            return rows

        # file-level scoring: the citation names the file that decides the answer, not the luckiest chunk
        by_file: dict[str, list[dict]] = {}
        for rank, r in enumerate(fused[:self.candidate_k]):
            uri = r.get("uri") or ""
            if uri:
                by_file.setdefault(uri, []).append({"item": r, "rank": rank})
        ranked = sorted(by_file.items(), key=lambda kv: -(1 / (60 + kv[1][0]["rank"]) + 0.5 / (60 + (kv[1][1]["rank"] if len(kv[1]) > 1 else 999))))
        for uri, hits in ranked[:top_k]:
            best = hits[0]["item"]
            rows.append({"record_id": best["record_id"], "uri": uri,
                         "text": self.neighbours(best["record_id"]) or best.get("text", ""),
                         "score": round(1 / (60 + hits[0]["rank"]), 4)})
        return rows
