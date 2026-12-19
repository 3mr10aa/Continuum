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
from pathlib import Path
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
                                       "excerpt": _excerpt(text, first),
                                       "locator": locator_for(text, first)}))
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


def locator_for(text: str, needle: str, *, lines: int = 3) -> dict:
    """Where in a document an excerpt sits, in a unit the document really has.

    A page belongs to a rendered document. A plain text file has no pages, so a hit that says
    "page 7" for a .txt is an invented number wearing a citation's authority. Two truthful
    shapes, one field name:

      {"kind": "page", "page": N}                  the text carries page breaks (a form feed,
                                                   which is what pdftotext writes between pages)
      {"kind": "lines", "from": A, "to": B,        the line range of the excerpt, and the
       "heading": "..."}                           nearest heading above it when there is one

    A caller prints what it has and never converts one into the other.
    """
    folded = text.casefold()
    at = folded.find((needle or "").casefold())
    if at < 0:
        # A question is not a substring of a document, and neither is a phrase: locate by the
        # first of its words that is really there, which is the word the hit matched on.
        for word in re.split(r"[^\w\u0600-\u06FF]+", (needle or "").casefold()):
            if len(word) >= 3 and (found := folded.find(word)) >= 0:
                at = found
                break
    if at < 0:
        return {}
    if "\f" in text:
        return {"kind": "page", "page": text.count("\f", 0, at) + 1}
    line = text.count("\n", 0, at) + 1
    rows = text.splitlines()
    heading = ""
    for index in range(min(line, len(rows)) - 1, -1, -1):
        match = re.match(r"^\s{0,3}#{1,6}\s+(\S.*)$", rows[index])
        if match:
            heading = match.group(1).strip()
            break
    found = {"kind": "lines", "from": line, "to": line + lines - 1}
    if heading:
        found["heading"] = heading
    return found


def _excerpt(text: str, needle: str, width: int = 200) -> str:
    at = text.casefold().find(needle)
    if at < 0:
        return ""
    start = max(0, at - width // 2)
    return text[start:start + width].replace("\n", " ").strip()


LOCAL_TEXT_SUFFIXES = {".txt", ".md", ".markdown", ".rst", ".csv", ".tsv", ".json", ".log"}


class LocalFolderReader:
    """A folder on this machine as the knowledge hub, with the same calls the Drive reader answers.

    A fresh install has no public link, so the hub reported `not_configured` and the person's own
    documents were never consulted - the base was there on disk and the app never looked. This
    reads the folder the app owns: no network, no credential, and the same listing/fetch/search
    contract, so HubIndex, hub_context and hub_decision cannot tell the two sources apart.
    """

    def __init__(self, root, *, timeout: float = 20.0, max_files: int = 40):
        self.root = Path(root)
        self.timeout = timeout
        self.max_files = max_files
        self._texts: dict[str, str] = {}

    # -- paths -------------------------------------------------------------
    def _inside(self, file_id: str) -> Path:
        """A path inside the folder, or a named refusal. `..` never climbs out of it."""
        relative = Path(file_id or ".")
        if relative.is_absolute() or ".." in relative.parts:
            raise HubError("read", "outside", f"{file_id} is not inside the knowledge folder")
        return self.root / relative

    # -- reading -----------------------------------------------------------
    def listing(self, folder_id: str = "") -> dict:
        base = self._inside(folder_id)
        if not base.is_dir():
            raise HubError("list", "missing", f"no folder at {folder_id or self.root}")
        folders, files = [], []
        for entry in sorted(base.iterdir()):
            name = entry.name
            if name.startswith("."):
                continue
            rel = f"{folder_id}/{name}" if folder_id else name
            if entry.is_dir():
                folders.append({"id": rel, "name": name})
            elif entry.suffix.lower() in LOCAL_TEXT_SUFFIXES:
                files.append({"id": rel, "name": name})
        if not folders and not files:
            raise HubError("list", "empty", "the knowledge folder holds no readable text files")
        return {"folders": folders, "files": files}

    def fetch(self, file_id: str) -> str:
        if file_id in self._texts:
            return self._texts[file_id]
        path = self._inside(file_id)
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            raise HubError("fetch", "not_text", f"{file_id} is not UTF-8 text") from None
        except OSError as exc:
            raise HubError("fetch", "missing", str(exc)) from None
        self._texts[file_id] = text
        return text

    def size_of(self, file_id: str):
        """The file's size in bytes, so a rebuild reuses what did not change. None if unknown."""
        try:
            return self._inside(file_id).stat().st_size
        except OSError:
            return None

    def search(self, query: str, *, limit: int = 5, folder_id: str = "") -> list:
        """The same word search as the Drive reader, over this folder's text files."""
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
                                       "excerpt": _excerpt(text, first),
                                       "locator": locator_for(text, first)}))
        scored.sort(key=lambda pair: -pair[0])
        return [hit for _score, hit in scored[:limit]]

    def _files_deep(self, folder_id: str = "") -> list:
        listing = self.listing(folder_id)
        files = [dict(f, folder="") for f in listing["files"]]
        for folder in listing["folders"]:
            try:
                inner = self.listing(folder["id"])
            except HubError:
                continue
            files.extend(dict(f, folder=folder["name"]) for f in inner["files"])
        return files


def local_hub(folder) -> "LocalFolderReader | None":
    """The folder as a hub when it exists and holds something readable, else None.

    None is the honest answer for an empty folder: `hub_decision` then says `not_configured`,
    which is true, rather than `no_match`, which would tell a person their documents were
    searched when there were none to search.
    """
    root = Path(folder)
    if not root.is_dir():
        return None
    try:
        LocalFolderReader(root).listing()
    except HubError:
        return None
    return LocalFolderReader(root)
def _where(locator: dict) -> str:
    """A locator as a person reads it: a page, or a line range with its heading. Nothing invented."""
    kind = (locator or {}).get("kind")
    if kind == "page":
        return f" (page {locator['page']})"
    if kind == "lines":
        said = f" (lines {locator['from']}-{locator['to']}"
        if locator.get("heading"):
            said += f", under {locator['heading']!r}"
        return said + ")"
    return ""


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
    attached = [{"file": hit["file"], "id": hit.get("id", ""), "excerpt": hit["excerpt"],
                 "locator": hit.get("locator") or {}} for hit in hits]
    lines = ["The knowledge hub matched these passages. Use them, and name the file each fact "
             "came from, with where in it the passage sits:"]
    for hit in attached:
        lines.append(f"- {hit['file']}{_where(hit['locator'])}: {hit['excerpt']}")
    return {"attached": attached, "note": "\n".join(lines), "error": ""}
