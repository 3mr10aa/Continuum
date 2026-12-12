from __future__ import annotations

def chunk_text(text: str, *, chunk_size: int = 900, overlap: int = 120) -> list[str]:
    if chunk_size < 1 or overlap < 0 or overlap >= chunk_size: raise ValueError("Require chunk_size > overlap >= 0")
    text="\n".join(line.rstrip() for line in text.replace("\r\n","\n").replace("\r","\n").split("\n")).strip()
    if not text:return []
    chunks=[]; start=0
    while start < len(text):
        end=min(len(text),start+chunk_size)
        if end < len(text):
            boundary=max(text.rfind("\n",start,end),text.rfind(" ",start,end))
            if boundary > start + chunk_size//2: end=boundary
        piece=text[start:end].strip()
        if piece: chunks.append(piece)
        if end >= len(text):break
        start=max(start+1,end-overlap)
    return chunks

def block_chunks(text: str, *, suffix: str = "", max_chars: int = 1200, keep_whole: int = 2400) -> list[str]:
    """Chunk on code structure: a function, a class, or a docstring is never split.

    Measured reason: 400-character chunks split two identifiers that belong to the
    same class onto different chunks, and no fusion setting could put them back
    together at rank 1 (see knowledge/hybrid.py). Blocks keep a definition whole;
    a class longer than max_chars is split at its method boundaries only, so the
    class header and its docstring travel with the first method.
    """
    import ast
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if suffix.lower() != ".py":
        return _paragraph_chunks(text, max_chars=max_chars)
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return _paragraph_chunks(text, max_chars=max_chars)
    lines = text.split("\n")
    blocks: list[str] = []
    cursor = 0
    def emit(start: int, end: int) -> None:
        seg = "\n".join(lines[start:end]).strip()
        if seg:
            blocks.append(seg)
    for node in tree.body:
        start, end = node.lineno - 1, node.end_lineno
        if start > cursor:
            emit(cursor, start)
        seg = "\n".join(lines[start:end])
        if isinstance(node, ast.ClassDef) and len(seg) > max_chars:
            header_end = (node.body[0].lineno - 1) if node.body else end
            emit(start, header_end)
            for child in node.body:
                cs, ce = child.lineno - 1, child.end_lineno
                cseg = "\n".join(lines[cs:ce])
                if len(cseg) > keep_whole:
                    for piece in _paragraph_chunks(cseg, max_chars=max_chars):
                        blocks.append(piece)
                else:
                    emit(cs, ce)
        elif len(seg) > keep_whole:
            for piece in _paragraph_chunks(seg, max_chars=max_chars):
                blocks.append(piece)
        else:
            emit(start, end)
        cursor = end
    if cursor < len(lines):
        emit(cursor, len(lines))
    return [b for b in blocks if b.strip()]

def _paragraph_chunks(text: str, *, max_chars: int = 1200) -> list[str]:
    """Pack whole paragraphs up to max_chars; a paragraph is never split unless it alone is too long."""
    blocks, buf = [], ""
    for para in text.split("\n\n"):
        para = para.strip("\n")
        if not para.strip():
            continue
        if len(buf) + len(para) + 2 <= max_chars:
            buf = f"{buf}\n\n{para}" if buf else para
        else:
            if buf:
                blocks.append(buf)
            if len(para) <= max_chars:
                buf = para
            else:
                for i in range(0, len(para), max_chars):
                    piece = para[i:i + max_chars].strip()
                    if piece:
                        blocks.append(piece)
                buf = ""
    if buf:
        blocks.append(buf)
    return blocks
