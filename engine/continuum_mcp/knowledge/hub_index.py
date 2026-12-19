"""A local index of the knowledge hub, built once and refreshed cheaply.

The hub is a public folder of small text files. Scanning it per question cost 39 seconds cold,
which is the difference between an app that feels alive and one that feels broken. So the text
lives on disk beside the app's data, and a refresh asks the hub for each file's size with a HEAD
request before deciding to download it again.

It reports what it is doing while it builds, says when it was last built, and says plainly when
it no longer matches the hub: a cache that quietly stops matching is worse than no cache.
"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

from .hub import HUB_HOST, HubError, HubReader, folder_id_from, locator_for

INDEX_VERSION = 1


class HubIndex:
    def __init__(self, reader: HubReader, *, data_dir, stale_after_hours: float = 24.0,
                 progress=None):
        self.reader = reader
        self.data_dir = Path(data_dir)
        self.stale_after_hours = stale_after_hours
        self.progress = progress or (lambda message: None)
        self.meta_path = self.data_dir / "hub_index.json"
        self.text_dir = self.data_dir / "hub_index"
        self.meta = self._load()

    # -- storage -----------------------------------------------------------
    def _load(self) -> dict:
        try:
            data = json.loads(self.meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"version": INDEX_VERSION, "built_at": None, "files": {}}
        if data.get("version") != INDEX_VERSION:
            return {"version": INDEX_VERSION, "built_at": None, "files": {}}
        return data

    def _save(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.meta_path.write_text(json.dumps(self.meta, ensure_ascii=False), encoding="utf-8")

    def text_of(self, file_id: str) -> str:
        try:
            return (self.text_dir / f"{file_id}.txt").read_text(encoding="utf-8")
        except OSError:
            return ""

    # -- building ----------------------------------------------------------
    def size_on_disk(self) -> int:
        total = 0
        for path in [self.meta_path, *self.text_dir.glob("*.txt")] if self.text_dir.exists() else [self.meta_path]:
            try:
                total += path.stat().st_size
            except OSError:
                pass
        return total

    def is_stale(self) -> bool:
        built = self.meta.get("built_at")
        if not built:
            return True
        try:
            age_hours = (time.time() - float(built)) / 3600.0
        except (TypeError, ValueError):
            return True
        return age_hours > self.stale_after_hours

    def refresh(self, *, rebuild: bool = False) -> dict:
        """Bring the index up to date, downloading only files whose size changed."""
        started = time.time()
        if rebuild:
            self.meta = {"version": INDEX_VERSION, "built_at": None, "files": {}}
        listing = self.reader.listing()
        entries = [dict(f, folder="") for f in listing["files"]]
        for folder in listing["folders"]:
            try:
                inner = self.reader.listing(folder["id"])
            except HubError:
                continue
            entries.extend(dict(f, folder=folder["name"]) for f in inner["files"])
        total = len(entries)
        fetched = reused = failed = 0
        self.text_dir.mkdir(parents=True, exist_ok=True)
        from concurrent.futures import ThreadPoolExecutor

        def one(position_entry):
            position, entry = position_entry
            self.progress(f"Reading the knowledge base: {position} of {total} files")
            known = self.meta["files"].get(entry["id"])
            size = self._remote_size(entry["id"])
            if known and size is not None and known.get("remote_bytes") == size and \
                    (self.text_dir / f"{entry['id']}.txt").exists():
                return ("reused", entry, None, size)
            try:
                return ("fetched", entry, self.reader.fetch(entry["id"]), size)
            except HubError:
                return ("failed", entry, None, size)

        # Eight at a time: the hub is a public folder of small files, and a serial walk was the
        # difference between a cold build measured in seconds and one measured in tens of seconds.
        with ThreadPoolExecutor(max_workers=8) as pool:
            for status, entry, text, size in pool.map(one, list(enumerate(entries, start=1))):
                if status == "reused":
                    self.meta["files"][entry["id"]].update({"name": entry["name"],
                                                            "folder": entry.get("folder", "")})
                    reused += 1
                elif status == "failed":
                    failed += 1
                else:
                    (self.text_dir / f"{entry['id']}.txt").write_text(text, encoding="utf-8")
                    self.meta["files"][entry["id"]] = {
                        "name": entry["name"], "folder": entry.get("folder", ""),
                        "bytes": len(text.encode("utf-8")), "remote_bytes": size,
                        "chars": len(text)}
                    fetched += 1
        for file_id in list(self.meta["files"]):
            if file_id not in {entry["id"] for entry in entries}:
                self.meta["files"].pop(file_id, None)   # a file removed from the hub leaves no ghost
        self.meta["built_at"] = time.time()
        self.meta["total"] = total
        self._save()
        return {"files": total, "fetched": fetched, "reused": reused, "failed": failed,
                "seconds": round(time.time() - started, 2),
                "size_on_disk": self.size_on_disk(), "built_at": self.meta["built_at"]}

    def _remote_size(self, file_id: str):
        """The file's size. None when the source does not say, and then it is fetched.

        A local folder knows its own sizes and needs no request at all: asking Drive about a
        local file's id would be a HEAD to a folder that has never heard of it.
        """
        local = getattr(self.reader, "size_of", None)
        if local is not None:
            return local(file_id)
        request = urllib.request.Request(f"{HUB_HOST}/uc?export=download&id={file_id}", method="HEAD")
        try:
            with urllib.request.urlopen(request, timeout=self.reader.timeout) as response:
                length = response.headers.get("content-length")
                return int(length) if length and length.isdigit() else None
        except Exception:
            return None

    # -- searching ---------------------------------------------------------
    def search(self, query: str, *, limit: int = 3) -> list:
        words = [w for w in re.split(r"[^\w\u0600-\u06FF]+", (query or "").casefold()) if len(w) >= 3]
        if not words:
            raise HubError("search", "empty_query")
        scored = []
        for file_id, meta in self.meta["files"].items():
            text = self.text_of(file_id)
            folded = text.casefold()
            hits = [w for w in words if w in folded]
            if hits:
                scored.append((len(hits), file_id, meta, text, hits))
        scored.sort(key=lambda row: -row[0])
        out = []
        for _score, file_id, meta, text, hits in scored[:limit]:
            excerpts = []
            for word in hits[:2]:
                excerpt = _excerpt(text, word, lines=3)
                if excerpt and excerpt not in excerpts:
                    excerpts.append(excerpt)
            out.append({"file": meta["name"], "id": file_id, "folder": meta.get("folder", ""),
                        "excerpt": "\n".join(excerpts),
                        "locator": locator_for(text, hits[0]) if hits else {},
                        "chars": sum(len(e) for e in excerpts)})
        return out


def _excerpt(text: str, word: str, *, lines: int = 3) -> str:
    rows = text.splitlines()
    for index, row in enumerate(rows):
        if word in row.casefold():
            start, end = max(0, index - lines), min(len(rows), index + lines + 1)
            return "\n".join(rows[start:end]).strip()
    return ""
