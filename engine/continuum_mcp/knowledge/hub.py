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
    def __init__(self, url: str, *, timeout: float = 20.0, opener=None):
        self.url = url
        self.timeout = timeout
        self._open = opener or urllib.request.urlopen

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
        return {"folders": folders, "files": files}

    def fetch(self, file_id: str) -> str:
        body = self._get(f"{HUB_HOST}/uc?export=download&id={file_id}", "fetch")
        try:
            return body.decode("utf-8")
        except UnicodeDecodeError:
            raise HubError("fetch", "not_text", "the file is not UTF-8 text") from None

    def search(self, query: str, *, limit: int = 5) -> list:
        """Substring search over the folder's text files, with the file named in every hit."""
        needle = (query or "").casefold().strip()
        if not needle:
            raise HubError("search", "empty_query")
        hits = []
        for entry in self.listing()["files"]:
            try:
                text = self.fetch(entry["id"])
            except HubError:
                continue
            if needle in text.casefold():
                hits.append({"file": entry["name"], "id": entry["id"],
                             "excerpt": _excerpt(text, needle)})
            if len(hits) >= limit:
                break
        return hits


def _excerpt(text: str, needle: str, width: int = 200) -> str:
    at = text.casefold().find(needle)
    if at < 0:
        return ""
    start = max(0, at - width // 2)
    return text[start:start + width].replace("\n", " ").strip()
