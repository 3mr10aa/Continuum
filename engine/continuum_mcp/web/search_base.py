from typing import Protocol
from ..models import WebSearchHit
class SearchProvider(Protocol):
    async def search(self, query: str, limit: int=5) -> list[WebSearchHit]: ...
