from __future__ import annotations
import asyncio
from ..models import WebSearchHit
from ..exceptions import ExternalFetchError

class DuckDuckGoSearch:
    async def search(self, query: str, limit: int=5) -> list[WebSearchHit]:
        if not query.strip(): raise ValueError("query must not be empty")
        try: from ddgs import DDGS
        except ImportError: raise ExternalFetchError("Install the 'web' extra to enable DuckDuckGo search.") from None
        def run():
            with DDGS() as ddgs: return list(ddgs.text(query, max_results=max(1,min(limit,20))))
        try: rows=await asyncio.to_thread(run)
        except Exception: raise ExternalFetchError("DuckDuckGo search provider failed.") from None
        out=[]
        for r in rows:
            try: out.append(WebSearchHit(title=str(r.get("title","")),url=r["href"],snippet=str(r.get("body","")),provider="duckduckgo"))
            except Exception: continue
        return out
