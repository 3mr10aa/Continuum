"""CLIP shared text/image embedding adapter."""
from __future__ import annotations
from pathlib import Path
from ..exceptions import EmbeddingError

class CLIPEmbedder:
    def __init__(self, model_id: str, cache_dir: Path, device: str = "cpu"):
        if not model_id: raise EmbeddingError("Configure CONTINUUM_CLIP_MODEL before enabling image RAG.")
        self.model_id, self._cache_dir, self.device = model_id, cache_dir, device
        self._model = None
        self._processor = None
        self._torch = None
    def _load(self):
        """Load CLIP on first use; transformers 5 returns ModelOutput rather than a tensor."""
        if self._model is None:
            try:
                import torch
                from transformers import CLIPModel, CLIPProcessor
            except ImportError: raise EmbeddingError("Install the 'vision' extra to use CLIP embeddings.") from None
            try:
                self._processor = CLIPProcessor.from_pretrained(self.model_id, cache_dir=str(self._cache_dir), local_files_only=False)
                self._model = CLIPModel.from_pretrained(self.model_id, cache_dir=str(self._cache_dir), local_files_only=False).to(self.device).eval()
            except Exception: raise EmbeddingError("The configured CLIP model could not be loaded.") from None
            self._torch = torch
        return self._model
    @staticmethod
    def _as_tensor(out):
        # transformers 5.x wraps the projected features in a ModelOutput
        return getattr(out, "pooler_output", out)
    def encode_text(self, texts: list[str]) -> list[list[float]]:
        try:
            model = self._load()
            batch = self._processor(text=texts, return_tensors="pt", padding=True, truncation=True)
            batch = {k:v.to(self.device) for k,v in batch.items()}
            with self._torch.no_grad(): out = self._as_tensor(model.get_text_features(**batch))
            return self._torch.nn.functional.normalize(out, dim=-1).cpu().tolist()
        except EmbeddingError: raise
        except Exception: raise EmbeddingError("CLIP text embedding failed.") from None
    def encode_images(self, paths: list[Path]) -> list[list[float]]:
        try:
            from PIL import Image
            model = self._load()
            images = [Image.open(p).convert("RGB") for p in paths]
            batch = self._processor(images=images, return_tensors="pt")
            batch = {k:v.to(self.device) for k,v in batch.items()}
            with self._torch.no_grad(): out = self._as_tensor(model.get_image_features(**batch))
            return self._torch.nn.functional.normalize(out, dim=-1).cpu().tolist()
        except EmbeddingError: raise
        except Exception: raise EmbeddingError("CLIP image embedding failed.") from None
