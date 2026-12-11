"""Application resource lifecycle; optional heavy components load only when enabled."""
from __future__ import annotations
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any
from .config import Settings, settings

@dataclass
class AppResources:
    settings: Settings
    vector_store: Any = None
    text_embedder: Any = None
    clip_embedder: Any = None
    fetcher: Any = None

@asynccontextmanager
async def app_lifespan(_server: Any = None):
    resources = AppResources(settings=settings)
    try:
        yield resources
    finally:
        if resources.fetcher is not None:
            await resources.fetcher.aclose()
        if resources.vector_store is not None and hasattr(resources.vector_store, "close"):
            resources.vector_store.close()
