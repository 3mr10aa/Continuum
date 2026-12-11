"""Item 13: one local memory every model reads from, with a retrieval path.

The run log stays the append-only record; this index makes the same history
searchable by meaning so a later run can pull what earlier runs did.
"""
from __future__ import annotations
from ..models import ChunkRecord

class HistoryIndex:
    def __init__(self, store, embedder, *, collection: str = "continuum_history"):
        self.store, self.embedder, self.collection = store, embedder, collection

    @staticmethod
    def _text(record: dict) -> str:
        parts = [f"RUN {record.get('run_id','')} purpose={record.get('purpose','')} at={record.get('created_at','')}"]
        for row in record.get("results", []):
            parts.append(f"MODEL {row.get('model')} status={row.get('status')} latency_ms={row.get('latency_ms')}\n"
                         f"{(row.get('output') or row.get('error') or '')[:1200]}")
        for key in ("winner", "decision"):
            if record.get(key):
                parts.append(f"{key.upper()}: {record[key]}")
        return "\n\n".join(parts)

    def record(self, record: dict) -> dict:
        text = self._text(record)
        vector = self.embedder.encode([text])[0]
        rec = ChunkRecord(record_id=f"run:{record['run_id']}", source_id=f"run:{record['run_id']}", text=text,
                          embedding_model_id=self.embedder.model_id, embedding=vector,
                          metadata={"uri": f"run://{record['run_id']}", "run_id": record["run_id"],
                                    "created_at": str(record.get("created_at", "")), "purpose": str(record.get("purpose", ""))})
        self.store.upsert(self.collection, [rec])
        return {"run_id": record["run_id"], "indexed": True}

    def recall(self, query: str, top_k: int = 5) -> list:
        vector = self.embedder.encode([query])[0]
        return [r.model_dump() for r in self.store.query(self.collection, vector, top_k)]
