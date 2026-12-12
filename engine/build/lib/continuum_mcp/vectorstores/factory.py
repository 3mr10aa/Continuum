from ..config import Settings
from .chroma import ChromaVectorStore
from .lance import LanceVectorStore

def create_vector_store(config: Settings):
    if config.vector_backend == "chroma": return ChromaVectorStore(config.chroma_path)
    if config.vector_backend == "lancedb": return LanceVectorStore(config.lancedb_path)
    raise ValueError("Unsupported vector backend")
