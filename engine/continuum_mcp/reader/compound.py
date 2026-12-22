# SPDX-License-Identifier: GPL-3.0-or-later
"""A compound file, read far enough to take a named stream out of it.

A Revit model is an OLE compound document: a small filesystem inside one file, with a
directory and streams. The geometry in it is compressed in a format that is not published,
but the model also carries a preview image, and that image is a stream with a name. Reading
one named stream is a bounded job and it is the difference between showing a person their
drawing and telling them their drawing cannot be opened.

Nothing here guesses at the geometry. It reads the directory, takes the stream that was asked
for, and says what it found.
"""
from __future__ import annotations

import re
import struct
from pathlib import Path

MAGIC = bytes.fromhex("d0cf11e0a1b11ae1")
_END = 0xFFFFFFFA  # any sector number at or above this is not a sector


class NotCompound(Exception):
    """The file is not a compound document, so there is no stream to take."""


def _u16(data: bytes, at: int) -> int:
    return struct.unpack("<H", data[at:at + 2])[0]


def _u32(data: bytes, at: int) -> int:
    return struct.unpack("<I", data[at:at + 4])[0]


class Compound:
    """The directory and the streams of one compound file, in memory."""

    def __init__(self, data: bytes):
        if data[:8] != MAGIC:
            raise NotCompound("the file does not start with a compound-document header")
        self.data = data
        self.sector = 1 << _u16(data, 30)
        self.mini_sector = 1 << _u16(data, 32)
        self.mini_cutoff = _u32(data, 56) or 4096
        self._fat = self._build_fat()
        self.entries = self._read_directory()
        self._mini = None

    # -- the pieces of the internal filesystem -------------------------------------------------
    def _sector(self, index: int) -> bytes:
        # The header is one sector, padded: with 512-byte sectors it is 512 bytes, and with
        # 4096-byte sectors the same header is padded out to 4096. Reading sector 0 at offset
        # 512 in a 4096-sector file lands in the middle of sector 0, which is how a directory
        # gets read as if it were a stream.
        start = (index + 1) * self.sector
        return self.data[start:start + self.sector]

    def _build_fat(self) -> list[int]:
        difat = [_u32(self.data, 76 + 4 * i) for i in range(109)]
        following, guard = _u32(self.data, 68), 0
        while following < _END and guard < 1000:
            block = self._sector(following)
            values = list(struct.unpack("<%dI" % (self.sector // 4), block))
            difat.extend(values[:-1])
            following, guard = values[-1], guard + 1
        fat: list[int] = []
        for index in difat:
            if index >= _END:
                continue
            fat.extend(struct.unpack("<%dI" % (self.sector // 4), self._sector(index)))
        return fat

    def _chain(self, start: int, table: list[int]) -> list[int]:
        out, seen, sector = [], set(), start
        while sector < _END and sector not in seen and sector < len(table):
            seen.add(sector)
            out.append(sector)
            sector = table[sector]
        return out

    def _read_directory(self) -> list[dict]:
        raw = b"".join(self._sector(s) for s in self._chain(_u32(self.data, 48), self._fat))
        entries = []
        for at in range(0, len(raw) - 127, 128):
            block = raw[at:at + 128]
            length = _u16(block, 64)
            if length < 2 or length > 64:
                continue
            name = block[:length - 2].decode("utf-16-le", "replace")
            entries.append({"name": name, "type": block[66],
                            "start": _u32(block, 116), "size": _u32(block, 120)})
        return entries

    def _mini_fat(self) -> list[int]:
        if self._mini is None:
            raw = b"".join(self._sector(s) for s in self._chain(_u32(self.data, 60), self._fat))
            self._mini = list(struct.unpack("<%dI" % (len(raw) // 4), raw))
        return self._mini

    def stream(self, name: str) -> bytes | None:
        """One named stream, or None when the file has no stream by that name."""
        for entry in self.entries:
            if entry["name"] != name or entry["type"] != 2:
                continue
            if entry["size"] >= self.mini_cutoff:
                raw = b"".join(self._sector(s) for s in self._chain(entry["start"], self._fat))
                return raw[:entry["size"]]
            root = next((e for e in self.entries if e["type"] == 5), None)
            if root is None:
                return None
            mini = b"".join(self._sector(s) for s in self._chain(root["start"], self._fat))
            chain = self._chain(entry["start"], self._mini_fat())
            raw = b"".join(mini[s * self.mini_sector:(s + 1) * self.mini_sector] for s in chain)
            return raw[:entry["size"]]
        return None

    def names(self) -> list[str]:
        return [entry["name"] for entry in self.entries if entry["type"] == 2]


def _image_kind(data: bytes) -> str | None:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if data[:2] == b"BM":
        return "bmp"
    if data[:4] == b"\x01\x00\x00\x00" and b" EMF" in data[:64]:
        return "emf"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def _first(xml: str, tag: str) -> str | None:
    found = re.search(rf"<A:{tag}[^>]*>(.*?)</A:{tag}>", xml, re.S)
    return found.group(1).strip() if found else None


def rvt_facts(path: str | Path) -> dict:
    """What a Revit model says about itself, read from its own streams.

    The version that wrote it, the streams it keeps, and the external files it points at are
    all readable here without Revit. The geometry is not, and this says so rather than calling
    the file unreadable: those are two different facts and a person is owed the difference.
    """
    data = Path(path).read_bytes()
    try:
        compound = Compound(data)
    except NotCompound:
        return {"summary": "not a compound document, so its streams could not be read",
                "streams": [], "version": None}
    names = compound.names()
    version, title, updated = None, None, None
    # PartAtom: the model's own description of itself, as XML inside ProjectInformation.
    project = compound.stream("ProjectInformation")
    if project:
        try:
            import io
            import zipfile

            archive = zipfile.ZipFile(io.BytesIO(project))
            for name in archive.namelist():
                xml = archive.read(name).decode("utf-8", "replace")
                version = version or _first(xml, "product-version")
                title = title or _first(xml, "title")
                updated = updated or _first(xml, "updated")
        except Exception:
            pass
    if not version:
        transmission = compound.stream("TransmissionData")
        if transmission:
            text = transmission.decode("utf-16-le", "replace").lstrip("\ufeff\x00")
            found = re.search(r"RVT (\d{4})", text)
            version = found.group(1) if found else None
    summary = f"{len(names)} streams, among them {', '.join(names[:4])}"
    if title:
        summary += f"; its own title is {title}"
    if version:
        summary += f"; written by Revit {version}"
    if updated:
        summary += f"; last saved {updated}"
    return {"summary": summary, "streams": names, "version": version,
            "title": title, "updated": updated}


def preview_of(path: str | Path) -> dict | None:
    """The preview image a Revit model carries, with its kind and its streams.

    A `.rvt` holds `RevitPreview4.0`: a small image of the model, put there for file browsers
    to show. It is not the drawing, and it is not geometry - but it is the difference between
    a page that shows the person their file and a page that shows them a refusal.
    """
    data = Path(path).read_bytes()
    try:
        compound = Compound(data)
    except NotCompound:
        return None
    for name in ("RevitPreview4.0", "RevitPreview3.0", "Preview"):
        stream = compound.stream(name)
        if not stream:
            continue
        # The stream opens with a header of its own, and the picture inside it is a PNG: the
        # signature sits at a fixed offset in the header this file uses, and scanning for it
        # is what makes the preview readable instead of "a format nobody documents".
        at = stream.find(b"\x89PNG\r\n\x1a\n")
        if at < 0:
            at = stream.find(b"\xff\xd8\xff")
        image = stream[at:] if at >= 0 else stream
        kind = _image_kind(image)
        return {"stream": name, "kind": kind, "bytes": image if kind else None,
                "header_bytes": at, "streams": compound.names()}
    return {"stream": None, "kind": None, "bytes": None, "streams": compound.names()}
