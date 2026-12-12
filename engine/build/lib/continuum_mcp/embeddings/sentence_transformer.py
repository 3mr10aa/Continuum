"""Local text embeddings. Model downloads happen only when explicitly initialized."""
from __future__ import annotations
from pathlib import Path
from ..exceptions import EmbeddingError

class SentenceTransformerEmbedder:
    def __init__(self, model_id: str, cache_dir: Path, device: str = "cpu"):
        if not model_id: raise EmbeddingError("Configure CONTINUUM_TEXT_EMBEDDING_MODEL before enabling text RAG.")
        self.model_id, self._cache_dir, self.device = model_id, cache_dir, device
        self._model = None
    def _load(self):
        """Load the model on first use so importing or configuring RAG stays cheap."""
        if self._model is None:
            try: from sentence_transformers import SentenceTransformer
            except ImportError: raise EmbeddingError("Install the 'rag' extra to use sentence-transformers.") from None
            try: self._model = SentenceTransformer(self.model_id, cache_folder=str(self._cache_dir), device=self.device)
            except Exception: raise EmbeddingError("The configured text embedding model could not be loaded.") from None
        return self._model
    @property
    def dimension(self) -> int:
        model = self._load()
        fn = getattr(model, "get_embedding_dimension", None) or model.get_sentence_embedding_dimension
        return fn()
    def encode(self, texts: list[str]) -> list[list[float]]:
        if not texts: return []
        try: return self._load().encode(texts, normalize_embeddings=True).tolist()
        except EmbeddingError: raise
        except Exception: raise EmbeddingError("Text embedding inference failed.") from None
