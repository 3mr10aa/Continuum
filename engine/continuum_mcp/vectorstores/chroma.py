from __future__ import annotations
from pathlib import Path
from typing import Any
from ..exceptions import StorageError
from ..models import ChunkRecord, SearchResult

class ChromaVectorStore:
    def __init__(self, path: Path):
        try: import chromadb
        except ImportError: raise StorageError("Install the 'chroma' extra to use ChromaDB.") from None
        self._client = chromadb.PersistentClient(path=str(path))
    def _collection(self, name: str):
        try:
            return self._client.get_collection(name)
        except Exception:
            try:
                return self._client.create_collection(name, metadata={"hnsw:space": "cosine"})
            except Exception:
                return self._client.get_or_create_collection(name)
    def upsert(self, collection: str, records: list[ChunkRecord]) -> None:
        if not records: return
        dims = {len(r.embedding) for r in records}
        if len(dims) != 1: raise StorageError("Embedding dimensions differ within one upsert batch.")
        c = self._collection(collection)
        c.upsert(ids=[r.record_id for r in records], embeddings=[r.embedding for r in records],
                 documents=[r.text for r in records], metadatas=[{"source_id":r.source_id,"modality":r.modality,"embedding_model_id":r.embedding_model_id,"uri":str(r.metadata.get("uri","")),**{k:v for k,v in r.metadata.items() if isinstance(v,(str,int,float,bool))}} for r in records])
    def query(self, collection: str, vector: list[float], top_k: int=5, filters: dict[str,Any]|None=None) -> list[SearchResult]:
        c=self._collection(collection)
        result=c.query(query_embeddings=[vector],n_results=max(1,min(top_k,50)),where=filters or None,include=["documents","metadatas","distances"])
        rows=[]
        for i,rid in enumerate(result.get("ids",[[]])[0]):
            meta=(result.get("metadatas",[[]])[0] or [{}])[i] or {}
            rows.append(SearchResult(source_id=meta.get("source_id",""),record_id=rid,text=(result.get("documents",[[]])[0] or [""])[i] or "",score=1-float((result.get("distances",[[]])[0] or [1])[i]),modality=meta.get("modality","text"),uri=meta.get("uri",""),metadata=meta))
        return rows
    def get_source(self, collection: str, source_id: str) -> list[dict[str, Any]]:
        result = self._collection(collection).get(
            where={"source_id": source_id}, limit=1000, include=["documents", "metadatas"]
        )
        ids = result.get("ids", [])
        docs = result.get("documents", []) or []
        metas = result.get("metadatas", []) or []
        return [{"record_id": ids[i], "text": docs[i] or "", "metadata": metas[i] or {}}
                for i in range(len(ids))]

    def delete(self, collection: str, ids: list[str]) -> None:
        if ids: self._collection(collection).delete(ids=ids)
    def close(self) -> None: pass
