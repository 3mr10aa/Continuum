"""Conservative ASCII-DXF salvage parser used only when ezdxf normal/recovery parsing fails.

This is intentionally a salvage reader, not a replacement for a standards-compliant DXF parser.
It preserves raw group-code values and expands basic block inserts without modifying source data.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable
import math


@dataclass(slots=True)
class RawRecord:
    kind: str
    tags: list[tuple[int, str]] = field(default_factory=list)

    def all(self, code: int) -> list[str]:
        return [v for c, v in self.tags if c == code]

    def first(self, code: int, default: str | None = None) -> str | None:
        values = self.all(code)
        return values[0] if values else default

    def number(self, code: int, default: float = 0.0) -> float:
        value = self.first(code)
        if value is None:
            return default
        try:
            return float(value)
        except (TypeError, ValueError):
            return default

    def json(self) -> dict[str, Any]:
        return {"type": self.kind, "groups": [[c, v] for c, v in self.tags]}


@dataclass(slots=True)
class RawDXF:
    header: dict[str, str]
    blocks: dict[str, tuple[tuple[float, float, float], list[RawRecord], int]]
    entities: list[RawRecord]
    warnings: list[str]
    encoding: str


def _decode(path: Path) -> tuple[str, str]:
    data = path.read_bytes()
    if data.startswith(b"AutoCAD Binary DXF"):
        raise ValueError("DXF ثنائي؛ مسار الإنقاذ النصي لا يتعامل مع Binary DXF.")
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return data.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    raise ValueError("تعذر فك ترميز ملف DXF النصي.")


def _pairs(text: str) -> tuple[list[tuple[int, str]], list[str]]:
    lines = text.splitlines()
    pairs: list[tuple[int, str]] = []
    warnings: list[str] = []
    i = 0
    while i < len(lines):
        raw_code = lines[i].strip()
        if i + 1 >= len(lines):
            warnings.append(f"سطر أخير بلا قيمة عند السطر {i + 1}.")
            break
        try:
            code = int(raw_code)
            if code < -5 or code > 1071:
                raise ValueError
        except ValueError:
            warnings.append(f"تم تجاوز group code تالف عند السطر {i + 1}: {raw_code[:40]!r}.")
            i += 1
            continue
        pairs.append((code, lines[i + 1].rstrip("\r")))
        i += 2
    return pairs, warnings


def parse_ascii_dxf(path: str | Path) -> RawDXF:
    path = Path(path)
    text, encoding = _decode(path)
    pairs, warnings = _pairs(text)
    header: dict[str, str] = {}
    blocks: dict[str, tuple[tuple[float, float, float], list[RawRecord], int]] = {}
    entities: list[RawRecord] = []
    section: str | None = None
    section_records: list[RawRecord] = []
    current: RawRecord | None = None

    def flush_record() -> None:
        nonlocal current
        if current is None:
            return
        if section == "ENTITIES":
            entities.append(current)
        elif section == "BLOCKS":
            section_records.append(current)
        elif section == "HEADER":
            pass
        current = None

    def flush_section() -> None:
        nonlocal section_records
        if section == "BLOCKS":
            name: str | None = None
            base = (0.0, 0.0, 0.0)
            block_unit = 0
            children: list[RawRecord] = []
            in_block = False
            for rec in section_records:
                if rec.kind == "BLOCK":
                    if in_block and name:
                        blocks[name] = (base, children, block_unit)
                    in_block = True
                    name = rec.first(2, rec.first(3, "")) or ""
                    base = (rec.number(10), rec.number(20), rec.number(30))
                    block_unit = int(rec.number(70, 0))
                    children = []
                elif rec.kind == "ENDBLK":
                    if in_block and name:
                        blocks[name] = (base, children, block_unit)
                    in_block = False
                    name = None
                    children = []
                elif in_block:
                    children.append(rec)
            if in_block and name:
                blocks[name] = (base, children, block_unit)
        section_records = []

    i = 0
    while i < len(pairs):
        code, value = pairs[i]
        if code == 0 and value == "SECTION":
            flush_record()
            flush_section()
            section = pairs[i + 1][1] if i + 1 < len(pairs) and pairs[i + 1][0] == 2 else None
            i += 2
            continue
        if code == 0 and value == "ENDSEC":
            flush_record()
            flush_section()
            section = None
            i += 1
            continue
        if code == 0 and value == "EOF":
            flush_record()
            flush_section()
            break
        if section == "HEADER" and code == 9:
            if i + 1 < len(pairs):
                header[value] = pairs[i + 1][1]
        elif code == 0:
            flush_record()
            if section in {"ENTITIES", "BLOCKS"}:
                current = RawRecord(value, [])
        elif current is not None and section in {"ENTITIES", "BLOCKS"}:
            current.tags.append((code, value))
        i += 1
    flush_record()
    flush_section()
    if not entities:
        warnings.append("لم يعثر مسار الإنقاذ على كيانات داخل قسم ENTITIES.")
    return RawDXF(header, blocks, entities, warnings, encoding)


def _compose(a: tuple[float, float, float, float, float, float],
             b: tuple[float, float, float, float, float, float]):
    # Affine 2D transforms represented as (a,b,c,d,tx,ty).
    aa, ab, ac, ad, atx, aty = a
    ba, bb, bc, bd, btx, bty = b
    return (
        aa * ba + ac * bb,
        ab * ba + ad * bb,
        aa * bc + ac * bd,
        ab * bc + ad * bd,
        aa * btx + ac * bty + atx,
        ab * btx + ad * bty + aty,
    )


def _apply(t, p: tuple[float, float]):
    a, b, c, d, tx, ty = t
    x, y = p
    return (a * x + c * y + tx, b * x + d * y + ty)


def _insert_transform(rec: RawRecord, base: tuple[float, float, float],
                      insert_offset: tuple[float, float] = (0.0, 0.0)):
    sx, sy = rec.number(41, 1.0), rec.number(42, 1.0)
    angle = math.radians(rec.number(50, 0.0))
    ca, sa = math.cos(angle), math.sin(angle)
    ix = rec.number(10) + insert_offset[0]
    iy = rec.number(20) + insert_offset[1]
    bx, by = base[0], base[1]
    # Translate block base to origin, scale, rotate, then translate to insertion point.
    a, c = ca * sx, -sa * sy
    b, d = sa * sx, ca * sy
    tx = ix - a * bx - c * by
    ty = iy - b * bx - d * by
    return (a, b, c, d, tx, ty)


def _common(rec: RawRecord, transform, transform_chain):
    out = rec.json()
    out["handle"] = rec.first(5, "")
    out["layer"] = rec.first(8, "0")
    out["transform"] = list(transform)
    out["transform_chain"] = list(transform_chain)
    return out


def expand_raw_records(raw: RawDXF, *, max_depth: int = 24, max_entities: int = 200_000):
    """Expand ASCII-DXF INSERT/MINSERT records and preserve every affine decision.

    Returns (expanded_records, warnings, decisions). Transform matrices are represented
    as [a,b,c,d,tx,ty] and compose in source-to-world order.
    """
    expanded: list[dict[str, Any]] = []
    warnings = list(raw.warnings)
    decisions: list[dict[str, Any]] = []
    identity = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)

    def visit(records: Iterable[RawRecord], parent, block_path: list[str], stack: tuple[str, ...],
              depth: int, inherited_layer: str | None = None,
              transform_chain: list[dict[str, Any]] | None = None):
        transform_chain = list(transform_chain or [])
        if depth > max_depth:
            warnings.append(f"تجاوز عمق تداخل البلوكات الحد {max_depth}; تم إيقاف هذا الفرع.")
            return
        for rec in records:
            if len(expanded) >= max_entities:
                warnings.append(f"تم بلوغ حد الكيانات الآمن {max_entities}.")
                return
            if rec.kind == "INSERT":
                name = rec.first(2, "")
                definition = raw.blocks.get(name)
                if definition is None:
                    warnings.append(f"بلوك غير موجود أو XREF غير متاح: {name!r} (handle={rec.first(5, '')}).")
                    continue
                if name in stack:
                    warnings.append(f"تم اكتشاف دورة تداخل في البلوك {name!r}; تم إيقافها.")
                    continue
                base, children, block_units = definition
                document_units = int(float(raw.header.get("$INSUNITS", "0") or 0))
                if block_units and document_units and block_units != document_units:
                    warnings.append(
                        f"وحدة البلوك {name!r} تختلف عن وحدة الرسم (block={block_units}, drawing={document_units}); "
                        "لم يطبق القارئ تحويل وحدات ضمنيًا."
                    )
                cols = max(1, int(rec.number(70, 1)))
                rows = max(1, int(rec.number(71, 1)))
                col_spacing = rec.number(44, 0.0) * rec.number(41, 1.0)
                row_spacing = rec.number(45, 0.0) * rec.number(42, 1.0)
                insert_layer = rec.first(8, "0") or "0"
                effective_insert_layer = inherited_layer if insert_layer == "0" and inherited_layer else insert_layer
                before_count = len(expanded)
                instance_summaries: list[dict[str, Any]] = []
                for row in range(rows):
                    for col in range(cols):
                        angle = math.radians(rec.number(50, 0.0))
                        ox = col * col_spacing
                        oy = row * row_spacing
                        rox = math.cos(angle) * ox - math.sin(angle) * oy
                        roy = math.sin(angle) * ox + math.cos(angle) * oy
                        local = _insert_transform(rec, base, (rox, roy))
                        combined = _compose(parent, local)
                        instance_index = row * cols + col
                        step = {
                            "operation": "INSERT_AFFINE_TRANSFORM",
                            "insert_handle": rec.first(5, ""),
                            "block_name": name,
                            "row": row, "column": col, "instance_index": instance_index,
                            "local_affine_2d": list(local),
                            "combined_affine_2d": list(combined),
                            "raw_insert_groups": rec.json()["groups"],
                        }
                        instance_summaries.append({"instance_index": instance_index,
                                                   "row": row, "column": col,
                                                   "local_affine_2d": list(local),
                                                   "combined_affine_2d": list(combined)})
                        visit(children, combined, block_path + [name], stack + (name,), depth + 1,
                              effective_insert_layer, transform_chain + [step])
                decisions.append({
                    "action": "BLOCK_INSERT_EXPANSION",
                    "reason": "توسيع INSERT/MINSERT مع حفظ مصفوفة التحويل وتسلسلها دون تعديل المصدر.",
                    "before": {"insert": rec.json(), "expanded_entity_count": before_count},
                    "after": {"block_name": name, "expanded_entity_count": len(expanded) - before_count,
                              "instances": instance_summaries},
                })
                continue
            out = _common(rec, parent, transform_chain)
            out["block_path"] = list(block_path)
            raw_layer = rec.first(8, "0") or "0"
            out["raw_layer"] = raw_layer
            out["layer"] = inherited_layer if raw_layer == "0" and inherited_layer else raw_layer
            out["raw_entity"] = rec
            expanded.append(out)
            if rec.kind == "DIMENSION":
                geometry_name = rec.first(2, "") or ""
                geometry_block = raw.blocks.get(geometry_name)
                if geometry_name and geometry_block:
                    before_count = len(expanded)
                    _base, dimension_graphics, _units = geometry_block
                    visit(dimension_graphics, parent, block_path + [f"DIMENSION:{geometry_name}"],
                          stack + (geometry_name,), depth + 1,
                          inherited_layer if (rec.first(8, "0") or "0") == "0" else rec.first(8, "0"),
                          transform_chain + [{"operation": "DIMENSION_GRAPHICS_REFERENCE",
                                              "dimension_handle": rec.first(5, ""),
                                              "block_name": geometry_name,
                                              "affine_2d": list(parent)}])
                    decisions.append({
                        "action": "DIMENSION_GRAPHICS_EXPANSION",
                        "reason": "استخراج الرسم المخبأ للبعد من بلوك graphics مع الاحتفاظ بكيان DIMENSION وقياسه.",
                        "before": {"dimension": rec.json(), "graphics_block": geometry_name},
                        "after": {"expanded_graphic_entity_count": len(expanded) - before_count},
                    })
                elif geometry_name:
                    warnings.append(
                        f"كيان DIMENSION يشير إلى بلوك رسومي غير متاح: {geometry_name!r}."
                    )

    visit(raw.entities, identity, [], tuple(), 0, None, [])
    return expanded, warnings, decisions
