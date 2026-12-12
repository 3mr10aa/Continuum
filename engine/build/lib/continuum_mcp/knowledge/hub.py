"""Reading the knowledge hub from its public link, with no Google credential of any kind.

The access belongs to the application, not to an account: the folder is public by link, the link
is one configuration value, and nothing here touches OAuth, a service account or a token. If a
future change needs a credential, that change is in the wrong place.

Three failure states are named rather than flattened into an empty result, because "no knowledge
found" and "the link is not public" are different answers and only one of them is true:

    not_public    the link answered a sign-in or permission page
    unreachable   the request itself failed
    missing       the folder or the file named does not exist
"""
from __future__ import annotations

import html
import re
import urllib.error
import urllib.request

HUB_HOST = "https://drive.google.com"


class HubError(RuntimeError):
    """A hub read that failed, saying which step failed and why."""

    def __init__(self, step: str, reason: str, detail: str = ""):
        super().__init__(f"hub {step} failed: {reason}" + (f" ({detail})" if detail else ""))
        self.step, self.reason, self.detail = step, reason, detail


def folder_id_from(url: str) -> str:
    """The folder id inside a Drive link, or the id itself. Raises rather than guessing."""
    value = (url or "").strip()
    match = re.search(r"/(?:folders|d)/([A-Za-z0-9_-]{10,})", value)
    if match:
        return match.group(1)
    if re.fullmatch(r"[A-Za-z0-9_-]{10,}", value):
        return value
    raise HubError("resolve", "no folder id in the configured link")


def redact(text: str, *, url: str = "") -> str:
    """Strip the hub link and its folder id from anything about to be written or shown."""
    out = str(text)
    if url:
        try:
            fid = folder_id_from(url)
        except HubError:
            fid = ""
        if fid:
            out = out.replace(fid, "[hub]")
        out = out.replace(url, "[hub]")
    return re.sub(r"https://drive\.google\.com/\S+", "[hub]", out)


class HubReader:
    def __init__(self, url: str, *, timeout: float = 20.0, opener=None, max_files: int = 40):
        self.url = url
        self.timeout = timeout
        self._open = opener or urllib.request.urlopen
        self.max_files = max_files
        # The hub is a handful of small text files behind a public link; caching the listing and
        # each file's text keeps one question from re-downloading the whole folder.
        self._listings, self._texts = {}, {}

    # -- transport ---------------------------------------------------------
    def _get(self, url: str, step: str) -> bytes:
        request = urllib.request.Request(url, headers={"User-Agent": "continuum-hub-reader"})
        try:
            with self._open(request, timeout=self.timeout) as response:
                body = response.read()
                content_type = (response.headers.get("content-type") or "").lower()
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                raise HubError(step, "not_public",
                               "the folder is not shared publicly: only its owner can change that"
                               ) from exc
            if exc.code == 404:
                raise HubError(step, "missing", "no folder or file with that id") from exc
            raise HubError(step, f"HTTP {exc.code}") from exc
        except Exception as exc:
            raise HubError(step, "unreachable", type(exc).__name__) from exc
        if b"accounts.google.com" in body or b"<title>Sign in" in body or "signin" in content_type:
            raise HubError(step, "not_public",
                           "the folder is not shared publicly: a sign-in page answered, and only "
                           "its owner can change that")
        return body

    # -- reading -----------------------------------------------------------
    def listing(self, folder_id: str = "") -> dict:
        """The folder's subfolders and files, from the server-rendered listing."""
        fid = folder_id or folder_id_from(self.url)
        if fid in self._listings:
            return self._listings[fid]
        body = self._get(f"{HUB_HOST}/embeddedfolderview?id={fid}#list", "list").decode("utf-8", "replace")
        # The name sits inside one or more nested tags after the link, so intervening tags are
        # skipped rather than assumed away.
        name = r'(?:<[^>]+>)*\s*([^<]{1,200}?)\s*<'
        folders = [{"id": i, "name": html.unescape(n)}
                   for i, n in re.findall(r'/drive/folders/([A-Za-z0-9_-]{10,})[^>]*>' + name, body)]
        files = [{"id": i, "name": html.unescape(n)}
                 for i, n in re.findall(r'/file/d/([A-Za-z0-9_-]{10,})[^>]*>' + name, body)]
        if not folders and not files:
            raise HubError("list", "empty", "the link answered, but no files or folders were listed")
        listing = {"folders": folders, "files": files}
        self._listings[fid] = listing
        return listing

    def fetch(self, file_id: str) -> str:
        if file_id in self._texts:
            return self._texts[file_id]
        body = self._get(f"{HUB_HOST}/uc?export=download&id={file_id}", "fetch")
        try:
            text = body.decode("utf-8")
            self._texts[file_id] = text
            return text
        except UnicodeDecodeError:
            raise HubError("fetch", "not_text", "the file is not UTF-8 text") from None

    def search(self, query: str, *, limit: int = 5, folder_id: str = "") -> list:
        """Word search over the folder's text files, best match first, file named in every hit.

        A whole question is never a substring of a document, so the question is split into words
        of three characters or more and files are ranked by how many of them they contain.
        """
        words = [w for w in re.split(r"[^\w\u0600-\u06FF]+", (query or "").casefold()) if len(w) >= 3]
        if not words:
            raise HubError("search", "empty_query")
        scored = []
        for entry in self._files_deep(folder_id)[:self.max_files]:
            try:
                text = self.fetch(entry["id"])
            except HubError:
                continue
            folded = text.casefold()
            score = sum(1 for w in words if w in folded)
            if score:
                first = next(w for w in words if w in folded)
                scored.append((score, {"file": entry["name"], "id": entry["id"],
                                       "folder": entry.get("folder", ""),
                                       "excerpt": _excerpt(text, first)}))
        scored.sort(key=lambda pair: -pair[0])
        return [hit for _score, hit in scored[:limit]]

    def _files_deep(self, folder_id: str = "") -> list:
        """Files of a folder and of its subfolders, one level down, which is the hub's shape."""
        listing = self.listing(folder_id)
        files = [dict(f, folder=folder_id and "") for f in listing["files"]]
        for folder in listing["folders"]:
            try:
                inner = self.listing(folder["id"])
            except HubError:
                continue
            files.extend(dict(f, folder=folder["name"]) for f in inner["files"])
        return files


def _excerpt(text: str, needle: str, width: int = 200) -> str:
    at = text.casefold().find(needle)
    if at < 0:
        return ""
    start = max(0, at - width // 2)
    return text[start:start + width].replace("\n", " ").strip()


def hub_context(reader, question: str, *, limit: int = 3) -> dict:
    """The hub's contribution to one question, as one shape both surfaces use.

    Returns {"attached": [...], "note": str, "error": str}. `attached` is empty when nothing
    matched, and then `note` says the hub has no match rather than leaving the model to answer
    from general knowledge as though it came from the hub.
    """
    if reader is None:
        return {"attached": [], "note": "", "error": ""}
    try:
        hits = reader.search(question, limit=limit)
    except HubError as exc:
        return {"attached": [], "note": "", "error": str(exc)}
    if not hits:
        return {"attached": [], "note": "The knowledge hub was searched and has no match for this "
                                        "question. If the answer needs the hub, say that it has no "
                                        "match rather than answering from general knowledge.",
                "error": ""}
    attached = [{"file": hit["file"], "id": hit.get("id", ""), "excerpt": hit["excerpt"]} for hit in hits]
    lines = ["The knowledge hub matched these passages. Use them, and name the file each fact "
             "came from:"]
    for hit in attached:
        lines.append(f"- {hit['file']}: {hit['excerpt']}")
    return {"attached": attached, "note": "\n".join(lines), "error": ""}
