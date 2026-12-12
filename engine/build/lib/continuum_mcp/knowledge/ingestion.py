from __future__ import annotations
import hashlib, mimetypes
from pathlib import Path
from typing import Any
from ..models import ChunkRecord
from ..exceptions import IngestionError
from .chunking import chunk_text

class KnowledgeService:
    def __init__(self, vector_store: Any, text_embedder: Any, *, clip_embedder: Any=None, data_dir: Path=Path("./data"),
                 text_collection: str="continuum_text"):
        self.store,self.text_embedder,self.clip_embedder=vector_store,text_embedder,clip_embedder
        self.text_collection=text_collection
        self.data_dir=data_dir.resolve(); self.asset_dir=self.data_dir/"assets"/"images"; self.asset_dir.mkdir(parents=True,exist_ok=True)

    @staticmethod
    def _extract_text(path: Path) -> tuple[str,str]:
        mime=mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        suffix=path.suffix.lower()
        if suffix in {".txt",".md",".markdown",".py",".json",".yaml",".yml",".toml",".csv",".xml",".html",".css",".js",".ts",".jsonl",".ndjson",".rst",".log",".ini",".cfg",".env",".example",".text"}:
            raw=path.read_bytes()
            if raw.startswith(b"PK\x03\x04"):
                raise IngestionError(f"File has a text extension but is a ZIP archive: {path.name}")
            for encoding in ("utf-8-sig","utf-16","cp1256","latin-1"):
                try: return raw.decode(encoding),mime
                except (UnicodeDecodeError, UnicodeError): continue
            raise IngestionError(f"File could not be decoded as text: {path.name}")
        if suffix==".pdf":
            try:
                from pypdf import PdfReader
                reader=PdfReader(str(path)); return "\n\n".join((p.extract_text() or "") for p in reader.pages),mime
            except ImportError: raise IngestionError("Install the 'documents' extra to ingest PDF files.") from None
            except Exception: raise IngestionError(f"Could not parse PDF: {path.name}") from None
        if suffix==".docx":
            try:
                from docx import Document
                doc=Document(str(path)); return "\n".join(p.text for p in doc.paragraphs),mime
            except ImportError: raise IngestionError("Install the 'documents' extra to ingest DOCX files.") from None
            except Exception: raise IngestionError(f"Could not parse DOCX: {path.name}") from None
        raise IngestionError(f"Unsupported file type: {suffix or 'unknown'}")

    def ingest_file(self, path: Path, *, chunk_size: int=900, overlap: int=120,
                    progress: Any=None, cancelled: Any=None) -> dict[str,Any]:
        def check_cancelled() -> None:
            if cancelled is not None and cancelled():
                raise InterruptedError("Ingestion cancelled before the index was modified.")
        def report(value: int, total: int, message: str) -> None:
            if progress is not None:
                progress(value, total, message)
        check_cancelled()
        path=path.resolve()
        if not path.is_file(): raise IngestionError("Source file does not exist or is not a regular file.")
        if path.stat().st_size > 25_000_000: raise IngestionError("File exceeds the 25 MB ingestion limit.")
        if path.suffix.lower() in {".png",".jpg",".jpeg",".webp",".bmp"}:
            check_cancelled()
            report(1, 3, "Validating image")
            result = self._ingest_image(path, cancelled=cancelled)
            report(3, 3, "Committed image index")
            return result
        content,mime=self._extract_text(path)
        report(1, 3, "Extracted source text")
        check_cancelled()
        chunks=chunk_text(content,chunk_size=chunk_size,overlap=overlap)
        digest=hashlib.sha256(path.read_bytes()).hexdigest(); source_id=digest[:32]
        vectors=self.text_embedder.encode(chunks)
        report(2, 3, "Created embeddings")
        check_cancelled()
        if len(vectors)!=len(chunks): raise IngestionError("Embedding provider returned an unexpected vector count.")
        records=[]
        for i,(chunk,vector) in enumerate(zip(chunks,vectors)):
            records.append(ChunkRecord(record_id=f"{source_id}:{i}",source_id=source_id,text=chunk,embedding_model_id=self.text_embedder.model_id,embedding=vector,metadata={"uri":str(path),"filename":path.name,"chunk_index":i,"content_hash":digest,"mime_type":mime}))
        check_cancelled()
        self.store.upsert(self.text_collection,records)
        report(3, 3, "Committed indexed chunks")
        return {"source_id":source_id,"filename":path.name,"chunks_indexed":len(records),"content_hash":digest,"modality":"text"}

    def _ingest_image(self,path:Path, *, cancelled: Any=None)->dict[str,Any]:
        if cancelled is not None and cancelled():
            raise InterruptedError("Image ingestion cancelled before indexing.")
        if self.clip_embedder is None: raise IngestionError("Image indexing is disabled; configure CLIP first.")
        if path.stat().st_size > 15_000_000: raise IngestionError("Image exceeds the 15 MB limit.")
        try:
            from PIL import Image
            with Image.open(path) as im:
                if im.width*im.height>40_000_000: raise IngestionError("Image pixel count exceeds the safety limit.")
                im.verify()
        except ImportError: raise IngestionError("Install the 'vision' extra to ingest images.") from None
        except IngestionError: raise
        except Exception: raise IngestionError("Image is invalid or unsupported.") from None
        digest=hashlib.sha256(path.read_bytes()).hexdigest(); source_id=digest[:32]
        dest=self.asset_dir/f"{source_id}{path.suffix.lower()}"
        created_asset = not dest.exists()
        if created_asset: dest.write_bytes(path.read_bytes())
        try:
            vector=self.clip_embedder.encode_images([dest])[0]
            rec=ChunkRecord(record_id=source_id,source_id=source_id,text=f"[image asset: {dest.name}]",modality="image",embedding_model_id=self.clip_embedder.model_id,embedding=vector,metadata={"uri":str(dest),"filename":path.name,"content_hash":digest,"mime_type":mimetypes.guess_type(path.name)[0] or "image/unknown"})
            if cancelled is not None and cancelled():
                raise InterruptedError("Image ingestion cancelled before indexing.")
            self.store.upsert("continuum_clip",[rec])
        except BaseException:
            if created_asset and dest.exists():
                dest.unlink()
            raise
        return {"source_id":source_id,"filename":path.name,"chunks_indexed":1,"content_hash":digest,"modality":"image","asset":dest.name}

    def search_text(self, query: str, top_k: int=5):
        if not query.strip(): raise ValueError("query must not be empty")
        vector=self.text_embedder.encode([query])[0]
        return [r.model_dump() for r in self.store.query(self.text_collection,vector,top_k)]

    def search_images_by_text(self, query: str, top_k: int=5):
        if self.clip_embedder is None: raise IngestionError("CLIP image search is not configured.")
        vector=self.clip_embedder.encode_text([query])[0]
        return [r.model_dump() for r in self.store.query("continuum_clip",vector,top_k)]

    def search_images_by_image(self, path: Path, top_k: int=5):
        if self.clip_embedder is None: raise IngestionError("CLIP image search is not configured.")
        path=path.resolve()
        if not path.is_file() or path.stat().st_size>15_000_000: raise IngestionError("Image is missing or exceeds the 15 MB limit.")
        try:
            from PIL import Image
            with Image.open(path) as image:
                if image.width*image.height>40_000_000: raise IngestionError("Image pixel count exceeds the safety limit.")
                image.verify()
        except ImportError: raise IngestionError("Install the vision extra to search by image.") from None
        except IngestionError: raise
        except Exception: raise IngestionError("Query image is invalid or unsupported.") from None
        vector=self.clip_embedder.encode_images([path])[0]
        return [r.model_dump() for r in self.store.query("continuum_clip",vector,top_k)]
