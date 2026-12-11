"""Small RAG context assembler preserving source provenance."""
from __future__ import annotations
from typing import Any

def build_context(results: list[dict[str,Any]], max_chars: int=12000) -> str:
    parts=[]; used=0
    for i,r in enumerate(results,1):
        snippet=str(r.get("text", ""))[:max(0,max_chars-used)]
        if not snippet: break
        uri=r.get("uri", ""); source=r.get("source_id", "unknown")
        block=f"[Source {i} | id={source} | uri={uri}]\n{snippet}"
        if used+len(block)>max_chars: break
        parts.append(block); used+=len(block)
    return "\n\n".join(parts)
