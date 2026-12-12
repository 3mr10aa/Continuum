"""Shared data contracts for ingestion, retrieval, search, and agent tools."""
from __future__ import annotations
from datetime import datetime, timezone
from typing import Any, Literal
from pydantic import BaseModel, Field, HttpUrl

def utc_now() -> datetime: return datetime.now(timezone.utc)

class SourceRecord(BaseModel):
    source_id: str
    uri: str
    title: str = ""
    mime_type: str = "text/plain"
    content_hash: str
    source_type: Literal["file", "web", "image"] = "file"
    created_at: datetime = Field(default_factory=utc_now)
    metadata: dict[str, Any] = Field(default_factory=dict)

class ChunkRecord(BaseModel):
    record_id: str
    source_id: str
    text: str = ""
    modality: Literal["text", "image"] = "text"
    embedding_model_id: str
    embedding: list[float]
    metadata: dict[str, Any] = Field(default_factory=dict)

class SearchResult(BaseModel):
    source_id: str
    record_id: str
    text: str = ""
    score: float
    modality: str
    uri: str = ""
    metadata: dict[str, Any] = Field(default_factory=dict)

class WebSearchHit(BaseModel):
    title: str
    url: HttpUrl
    snippet: str = ""
    provider: str
    retrieved_at: datetime = Field(default_factory=utc_now)

class AgentToolCall(BaseModel):
    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
