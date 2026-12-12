from __future__ import annotations
from pathlib import Path
from typing import Any
from ..exceptions import StorageError
from ..models import ChunkRecord, SearchResult

class LanceVectorStore:
    def __init__(self, path: Path):
        try: import lancedb
        except ImportError: raise StorageError("Install the 'lance' extra to use LanceDB.") from None
        self._db=lancedb.connect(str(path)); self._tables={}
    def _table(self,name:str):
        if name not in self._tables:
            try: self._tables[name]=self._db.open_table(name)
            except Exception: self._tables[name]=None
        return self._tables[name]
    def upsert(self, collection: str, records: list[ChunkRecord]) -> None:
        if not records:return
        rows=[{"record_id":r.record_id,"source_id":r.source_id,"text":r.text,"vector":r.embedding,"modality":r.modality,"embedding_model_id":r.embedding_model_id,"uri":str(r.metadata.get("uri","")),"metadata":r.metadata} for r in records]
        table=self._table(collection)
        if table is None: self._tables[collection]=self._db.create_table(collection,data=rows,mode="overwrite")
        else:
            try: table.merge_insert("record_id").when_matched_update_all().when_not_matched_insert_all().execute(rows)
            except Exception: table.add(rows)
    def query(self, collection: str, vector: list[float], top_k: int=5, filters: dict[str,Any]|None=None) -> list[SearchResult]:
        table=self._table(collection)
        if table is None:return []
        q=table.search(vector).limit(max(1,min(top_k,50)))
        if filters:
            clauses=[]
            for k,v in filters.items():
                if not k.replace("_", "").isalnum() or not isinstance(v,(str,int,float,bool)): raise StorageError("Unsupported metadata filter.")
                clauses.append(f"{k} = '{v}'" if isinstance(v,str) else f"{k} = {v}")
            q=q.where(" AND ".join(clauses))
        rows=q.to_list(); return [SearchResult(source_id=r.get("source_id",""),record_id=r["record_id"],text=r.get("text", ""),score=1-float(r.get("_distance",1)),modality=r.get("modality","text"),uri=r.get("uri",""),metadata=r.get("metadata",{})) for r in rows]
    def get_source(self, collection: str, source_id: str) -> list[dict[str, Any]]:
        table = self._table(collection)
        if table is None:
            return []
        rows = table.to_arrow().to_pylist()
        return [{"record_id": row.get("record_id", ""), "text": row.get("text", ""),
                 "metadata": row.get("metadata", {}) or {}} for row in rows
                if row.get("source_id") == source_id][:1000]

    def delete(self, collection: str, ids: list[str]) -> None:
        table=self._table(collection)
        if table and ids: table.delete("record_id IN ("+",".join("'"+x.replace("'","''")+"'" for x in ids)+")")
    def close(self) -> None: pass
