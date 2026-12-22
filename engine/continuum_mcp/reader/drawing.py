# SPDX-License-Identifier: GPL-3.0-or-later
"""A drawing of any supported type -> primitives with layers, or a refusal that names why.

Nothing here recognises walls. This module answers one question: what did the file
actually contain, in a shape the rest of the reader can measure. Every path ends in one
of two ways - a `Drawing`, or a `Refusal` whose `code` is stable and whose `message` is a
sentence a person can act on.

A refusal is never silence. A format this build cannot open says which program or which
tool would open it, and a file that opened but carries nothing the reader understands
says what it did carry.
"""
from __future__ import annotations

import hashlib
import math
import re
from pathlib import Path

#: Formats this build turns into lines. A picture is not one of them: it is recognised and
#: refused by name, so the list a refusal quotes is the list that actually reads.
READABLE_SUFFIXES = (".dxf", ".dwg", ".ifc", ".rvt", ".pdf")
PICTURE_SUFFIXES = (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp")
#: Everything the reader answers for - the formats it reads, and the pictures it refuses with
#: a reason. One list for "is this mine", two lists for "what does it do with it".
SUPPORTED_SUFFIXES = READABLE_SUFFIXES + PICTURE_SUFFIXES

#: A layer name -> what the drawing uses it for. The names are the drawing's own, in the
#: three languages the drawings in this project carry: German practice names (a_bu_*),
#: English (A-WALL) and Arabic. A rule that matches nothing leaves the layer as "other",
#: which the ledger counts rather than hides.
_ROLE_RULES = (
    ("wall", re.compile(r"(^|[_.\-\s])(drywall|masonry|concrete|wall|walls|partition)([_.\-\s]|$)"
                        r"|a-wal|جدار|حوائط|حائط|مباني|duvar|duvarlar|dolgu"
                        r"|pared|paredes|parede|muro|muros|tabique|tabiques"
                        r"|alvenaria|alvenarias|parete|pareti|tramezzo|tramezzi"
                        r"|mur|murs|cloison|cloisons|wand|waende|wände|mauer|trennwand"
                        r"|стен|перегородк", re.I)),
    ("column", re.compile(r"(^|[_.\-\s])(col|cols|column|columns|stütze|stuetze)([_.\-\s]|$)"
                          r"|s-cols|عمود|أعمدة|اعمدة|kolon|kolonlar"
                          r"|pilar|pilares|columna|columnas|coluna|colunas"
                          r"|poteau|poteaux|colonne|colonnes|pilastro|pilastri|колонн|стоек",
                          re.I)),
    ("door", re.compile(r"(^|[_.\-\s])(door|doors|tür|tuer|dr)([_.\-\s]|$)|a-door|باب|أبواب"
                         r"|kapi|kapı|kapilar|kapılar"
                         r"|puerta|puertas|porta|portas|porte|portes|двер", re.I)),
    ("window", re.compile(r"(^|[_.\-\s])(window|windows|fenster|win)([_.\-\s]|$)|a-glaz|شباك|نافذة"
                           r"|pencere|pencereler|ventana|ventanas|ventanario|ventanarios"
                           r"|janela|janelas|fenetre|fenêtre|fenetres|fenêtres"
                           r"|finestra|finestre|окн", re.I)),
    # A floor is a space: its closed boundary is the room, measured, not a room inferred from
    # the walls around it. A-FLOR, A-FLOOR, S-FLOR, PAV, and the same word in Arabic.
    ("floor", re.compile(r"(^|[_.\-\s])(flor|floor|floors|slab|pav|pavimento|suelo|piso|boden)"
                         r"([_.\-\s]|$)|a-flor|s-flor|أرضية|أرضيات|ارضية|ارضيات|zemin",
                         re.I)),
    ("glass", re.compile(r"glass|verre|زجاج|vidrio|cristal|vidro|vetro|(^|[_.\-\s])glas([_.\-\s]|$)",
                         re.I)),
    ("aluminium", re.compile(r"alu|aluminium|aluminum|ألمنيوم|الومنيوم|aluminio|alumínio|alluminio",
                             re.I)),
    ("stair", re.compile(r"stair|stairs|treppe|سلم|سلالم|درج|merdiven"
                         r"|escalera|escaleras|escala|escada|escadas|escalier|escaliers"
                         r"|scala|scale|лестниц", re.I)),
    ("axis", re.compile(r"axis|axes|raster|achse|محور|محاور|(^|[_.\-\s])aks([_.\-\s]|$)"
                        r"|eje|ejes|eixo|eixos|(^|[_.\-\s])axe([_.\-\s]|$)|asse|assi|ось|оси",
                        re.I)),
    ("dimension", re.compile(r"dim|bem|بعد|أبعاد|ابعاد|ölçü|olcu"
                             r"|cota|cotas|acotacion|acotación|cotation|cotations|quota|quote"
                             r"|размер", re.I)),
    ("fill", re.compile(r"floorcover|floor|boden|belag|hatch|fill|تغطية|أرضية|tarama"
                        r"|sombreado|relleno|piso|suelo|pavimento|hachura|hachure"
                        r"|revetement|revêtement|tratteggio", re.I)),
    ("text", re.compile(r"text|lettering|beschrift|نص|كتابة|metin"
                        r"|texto|textos|rotulo|rótulo|rotulos|letrero|letreros"
                        r"|texte|textes|testo|testi|текст", re.I)),
    ("frame", re.compile(r"frame|plankopf|rahmen|border|إطار"
                         r"|marco|cajetin|cajetín|cuadro|moldura|carimbo|cadre|cartouche"
                         r"|cornice|cartiglio", re.I)),
    ("steel", re.compile(r"steel|stahl|حديد|acero|aço|aco|acier|acciaio|сталь", re.I)),
    ("stone", re.compile(r"naturalstone|stone|marmor|حجر|رخام|piedra|marmol|mármol|pierre|marbre"
                         r"|pietra|marmo", re.I)),
    ("insulation", re.compile(r"insulation|dämm|damm|عزل|aislante|aislamiento|isolation"
                              r"|isolamento", re.I)),
    ("facing", re.compile(r"facing|verkleid|تشطيب|واجهة|revestimiento|fachada|façade|facade"
                          r"|facciata", re.I)),
    ("detail", re.compile(r"detail|تفاصيل|تفصيل|detalle|detalles|detalhe|detalhes|détail|détails"
                          r"|dettaglio|dettagli|детал", re.I)),
    ("legend", re.compile(r"legend|index|جدول|مفتاح|leyenda|leyendas|legenda|legendas"
                          r"|légende|legende|легенда", re.I)),
    ("reference", re.compile(r"hilf|helper|defpoints|insert_block|referenz|auxiliar|referencia"
                             r"|auxiliaire|ausiliario", re.I)),
)

#: Wall layer suffixes that mean "drawn at this level, cut by the section plane". The
#: other suffixes in the same family (`_hb`, `_hf`, `_e`) are the same wall above or below
#: the cut, or its edge, and counting them as walls is how a plan reports twice the walls
#: it has.
_CUT_SUFFIX = re.compile(r"_s$", re.I)
#: Names that mark a layer as construction linework rather than a built element: the
#: drawing's own "xxx" auxiliary family, the "-u1" variants, and helper layers.
_AUXILIARY = re.compile(r"xxx|[-_]u\d+($|-)|hilf|helper|construction|defpoints", re.I)


class Refusal(Exception):
    """A drawing that will not become primitives, with a code and a sentence."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def layer_role(name: str) -> str:
    """What the drawing uses this layer for, from the layer's own name."""
    for role, pattern in _ROLE_RULES:
        if pattern.search(name or ""):
            return role
    return "other"


def is_cut_layer(name: str) -> bool:
    """A wall layer that carries the walls cut at this level (not above/below the cut)."""
    if layer_role(name) != "wall":
        return False
    if _AUXILIARY.search(name or ""):
        return False
    if re.search(r"_(hb|hf|e)$", name or "", re.I):
        return False
    return True


class Drawing:
    """One file, read: primitives in millimetres, the layer table, and what was refused."""

    def __init__(self, path: Path, prims: list, layers: dict, meta: dict, notes: list):
        # Every primitive carries its own id from the moment it is read. A number on a page
        # that cannot be traced back to the thing it was measured from is a number nobody can
        # check, and "nothing was lost" cannot be answered by a count that never named what
        # it counted.
        for index, prim in enumerate(prims):
            prim.setdefault("id", f"P{index:05d}")
        self.path = path
        self.prims = prims
        self.layers = layers
        self.meta = meta
        self.notes = notes

    # -- convenience -----------------------------------------------------
    @property
    def name(self) -> str:
        return self.path.stem

    def prims_on(self, *roles: str) -> list:
        return [p for p in self.prims if self.layers.get(p["layer"], {}).get("role") in roles]

    def extent(self):
        """(x0, y0, x1, y1) over every primitive that has a position, in mm."""
        xs, ys = [], []
        for p in self.prims:
            for point in p.get("pts") or ():
                xs.append(point[0]); ys.append(point[1])
            centre = p.get("center")
            if centre:
                r = p.get("r") or 0.0
                xs += [centre[0] - r, centre[0] + r]; ys += [centre[1] - r, centre[1] + r]
        if not xs:
            return None
        return (min(xs), min(ys), max(xs), max(ys))

    def layer_counts(self) -> dict:
        counts = {}
        for p in self.prims:
            counts[p["layer"]] = counts.get(p["layer"], 0) + 1
        return dict(sorted(counts.items(), key=lambda kv: -kv[1]))


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


#: What the reader turns into a primitive, or reads past on purpose. A type in neither set
#: is in the file and not in the model: the ledger names it with its count rather than
#: reporting a complete reading of a file part of which was never looked at.
HANDLED_TYPES = frozenset((
    "LINE", "LWPOLYLINE", "POLYLINE", "VERTEX", "SEQEND", "CIRCLE", "ARC", "ELLIPSE", "SPLINE",
    "TEXT", "MTEXT", "ATTDEF", "ATTRIB", "INSERT", "POINT", "SOLID", "3DFACE", "TRACE",
    "BLOCK", "ENDBLK", "SECTION", "ENDSEC", "EOF", "VIEWPORT",
))
#: A record name is letters and underscores. A value that drifted into the record position
#: is not a type, and counting it would invent types the file does not hold.
_RECORD_NAME = re.compile(r"[A-Z][A-Z_]{2,}$")
#: Read past on purpose, each with the reason it is not a loss.
READ_PAST_TYPES = {
    "VIEWPORT": "a sheet viewport is a window onto the model, not geometry",
    # SEQEND carries nothing: it ends the run of attributes that follow a block reference, and
    # those attributes are read. Counting the terminator as unread would be counting a full stop.
    "SEQEND": "ends a block's attribute run; the attributes themselves are read",
}


def entity_type_census(path: Path) -> dict:
    """Every entity type the file's ENTITIES and BLOCKS sections hold, counted.

    The decoder builds primitives from the types it knows, so a type it does not know leaves
    no trace in the primitives and cannot be counted there. This pass reads the file's own
    record names, before any rule, so the ledger can say "the file holds 560 DIMENSION and
    this reader reads none of them" instead of calling the reading complete.

    A DXF record is a group code line and a value line, in pairs. SECTION is followed by the
    code "2" and then the section's name, which is why the section is read two lines later
    rather than on the next line.
    """
    counts: dict[str, int] = {}
    section = None
    after_section = 0
    previous = ""
    # A binary DXF is the same records in bytes: it is converted first, or this pass reads the
    # sentinel as a group code and reports the file as unreadable while the reader has just read
    # it perfectly well.
    try:
        head = Path(path).open("rb").read(len(b"AutoCAD Binary DXF"))
    except OSError:
        return {}
    if head.startswith(b"AutoCAD Binary DXF"):
        from ..programs.unified.dxf_reader import binary_to_ascii
        try:
            text = binary_to_ascii(Path(path).read_bytes())
        except Exception:
            return {}
        section, previous, after_section = None, "", 0
        for line in text.splitlines():
            value = line.strip()
            if after_section == 1:
                after_section = 2
            elif after_section == 2:
                section = value.upper()
                after_section = 0
            elif previous == "0" and value:
                if value == "SECTION":
                    after_section = 1
                elif section in ("ENTITIES", "BLOCKS"):
                    counts[value] = counts.get(value, 0) + 1
            previous = value
        return counts
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                value = line.strip()
                if after_section == 1:
                    after_section = 2          # the group code line that names the section
                elif after_section == 2:
                    section = value.upper()
                    block = None          # a section boundary ends whatever block was open
                    after_section = 0
                elif previous == "0" and value:
                    name = value.upper()
                    if name == "SECTION":
                        after_section = 1
                    elif section in ("ENTITIES", "BLOCKS") and _RECORD_NAME.match(name):
                        counts[name] = counts.get(name, 0) + 1
                previous = value
    except OSError:
        return {}
    return counts



def unused_block_records(path: Path, placed) -> dict:
    """Records that live in block definitions nothing ever places.

    They are defined and not drawn: a legend the drawing carries but never puts on the sheet.
    Counting them as "unread" would be calling an unused definition a reading failure, so they
    are counted here and reported in their own column. `placed` is the set of block names the
    reader actually expanded, which is the only definition of "on the sheet" that matters.
    """
    # `*Model_Space` and `*Paper_Space*` are the drawing's own spaces, not reusable blocks: the
    # model space block repeats the ENTITIES section, and a layout block holds its sheet. They
    # are never INSERTed, and counting their contents as unused would call the drawing unused.
    placed = {name for name in (placed or ()) if not name.startswith("*")}
    block_counts, block = {}, None
    awaiting_name = False
    previous = ""
    section = None
    after_section = 0
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                value = line.strip()
                if after_section == 1:
                    after_section = 2
                elif after_section == 2:
                    section = value.upper()
                    after_section = 0
                elif previous == "0" and value:
                    name = value.upper()
                    if name == "SECTION":
                        after_section = 1
                    elif section == "BLOCKS":
                        if name == "BLOCK":
                            awaiting_name = True
                            block = None
                        elif name == "ENDBLK":
                            block = None
                            awaiting_name = False
                        elif block is not None and _RECORD_NAME.match(name):
                            block_counts.setdefault(block, {})
                            block_counts[block][name] = block_counts[block].get(name, 0) + 1
                elif awaiting_name and previous == "2" and section == "BLOCKS":
                    block = value
                    awaiting_name = False
                previous = value
    except OSError:
        return {}
    unused = {}
    for name, counts in block_counts.items():
        if name in placed:
            continue
        for kind, count in counts.items():
            unused[kind] = unused.get(kind, 0) + count
    return unused

def _roles_for(names) -> dict:
    return {name: {"role": layer_role(name)} for name in names}


def _scaled_prims(prims, factor):
    """Every model-space coordinate multiplied by one factor, and paper space left alone.

    Paper space is already in paper units: multiplying it by the model's unit a second time
    put a 1,643 mm title block at 1,643,863 mm. The two spaces are converted separately.
    """
    out = []
    for prim in prims:
        if prim.get("space") == "paper":
            out.append(prim)
            continue
        prim = dict(prim)
        prim["pts"] = [(p[0] * factor, p[1] * factor) for p in prim.get("pts") or []]
        if prim.get("center"):
            prim["center"] = (prim["center"][0] * factor, prim["center"][1] * factor)
        for key in ("r", "width", "depth", "height"):
            if isinstance(prim.get(key), (int, float)):
                prim[key] = prim[key] * factor
        for key in ("insertion_pt", "align_pt", "dim_line"):
            if prim.get(key):
                prim[key] = [prim[key][0] * factor, prim[key][1] * factor]
        out.append(prim)
    return out


def _implied_unit_mm(prims, layers, declared):
    """The unit the walls themselves measure, and the runner-up it beat.

    A wall's thickness is the one length a plan states in every file: 80 to 610 mm whatever the
    sheet. Reading the unit off it is circular - the wall decides the unit, the unit decides
    the wall - so the answer is never presented as a measurement: it is reported with the
    table it came from, and every number computed with it says it was derived from the walls.

    More than one unit can qualify. Two candidates that both make walls is not an ambiguity to
    hand back: the file is consistent with one of them and the ranking says which. The unit
    that pairs the most wall bodies wins, because that is the one the drawing's own geometry
    lines up with; a tie goes to the thickness nearest a common architectural wall, 200-250 mm.
    What is left is only ambiguous when the two are the same reading twice - same wall count,
    thicknesses within 15% of each other.
    """
    from .plan import UNITS_MM, _is_cut, _segments, _walls

    wall_layers = {name for name, state in layers.items() if (state or {}).get("role") == "wall"}
    if not wall_layers:
        return {"chosen": None, "runner_up": None, "reason": "no_layer_is_named_for_walls",
                "evidence": {}}
    cut = {name for name in wall_layers if _is_cut(name)} or wall_layers

    class _Shim:
        pass

    shim = _Shim()
    shim.prims = prims
    segs = _segments(shim, cut)
    if len(segs) < 8:
        return {"chosen": None, "runner_up": None, "reason": "too_little_wall_linework",
                "evidence": {"segments": len(segs)}}
    # The header's own unit is measured first. When it makes walls, the decision is not in
    # question and the other candidates are not measured: five passes over every segment of a
    # 22,909-primitive drawing cost more than the whole reading budget, and the table only
    # exists to decide between candidates.
    table, qualifying = {}, []
    declared_entry = None
    if declared in UNITS_MM:
        factor = 1.0
        scaled = [dict(seg, a=seg["a"] * factor, b=seg["b"] * factor, off=seg["off"] * factor)
                  for seg in segs]
        found, _plates, _bodies = _walls(scaled)
        thickness = sorted(w["thickness"] for w in found if w.get("thickness"))
        median = thickness[len(thickness) // 2] if thickness else None
        qualifies = bool(len(found) >= 4 and median and 80.0 <= median <= 610.0)
        declared_entry = {"walls": len(found),
                          "thickness_median_mm": round(median, 1) if median else None,
                          "qualifies": qualifies}
        table[f"{declared:g}"] = declared_entry
        if qualifies:
            return {"chosen": declared, "runner_up": None, "chosen_walls": len(found),
                    "chosen_thickness_mm": round(median, 1),
                    "reason": (f"the header's {declared:g} mm per unit makes {len(found)} walls at "
                               f"{median:.0f} mm; the other units were not measured because the "
                               f"header's own unit already makes walls"),
                    "evidence": table, "evidence_complete": False}
    for unit in UNITS_MM:
        if declared_entry is not None and unit == declared:
            continue
        factor = unit / declared if declared else 1.0
        scaled = [dict(seg, a=seg["a"] * factor, b=seg["b"] * factor, off=seg["off"] * factor)
                  for seg in segs]
        found, _plates, _bodies = _walls(scaled)
        thickness = sorted(w["thickness"] for w in found if w.get("thickness"))
        median = thickness[len(thickness) // 2] if thickness else None
        qualifies = bool(len(found) >= 4 and median and 80.0 <= median <= 610.0)
        table[f"{unit:g}"] = {"walls": len(found),
                              "thickness_median_mm": round(median, 1) if median else None,
                              "qualifies": qualifies}
        if qualifies:
            qualifying.append((unit, len(found), median))
    if not qualifying:
        return {"chosen": None, "runner_up": None, "reason": "no_unit_makes_walls",
                "evidence": table}
    # Most wall bodies first; a tie goes to the thickness nearest 225 mm, the middle of the
    # band a real partition or wall sits in.
    ranked = sorted(qualifying, key=lambda row: (-row[1], abs(row[2] - 225.0), row[2]))
    chosen, walls_chosen, thickness_chosen = ranked[0]
    runner = ranked[1] if len(ranked) > 1 else None
    same_count = bool(runner and runner[1] == walls_chosen)
    close_thickness = bool(runner and abs(runner[2] - thickness_chosen) / thickness_chosen <= 0.15)
    if same_count and close_thickness:
        # Two readings of the same walls: the file does not say which unit it is in.
        return {"chosen": None, "runner_up": runner[0], "reason": "two_units_read_the_same_walls",
                "evidence": table}
    reason = (f"{walls_chosen} walls at {thickness_chosen:.0f} mm beats "
              f"{runner[1]} walls at {runner[2]:.0f} mm" if runner else
              f"{walls_chosen} walls at {thickness_chosen:.0f} mm, and no other unit makes walls")
    return {"evidence_complete": True,
            "chosen": chosen, "runner_up": runner[0] if runner else None,
            "chosen_walls": walls_chosen, "chosen_thickness_mm": round(thickness_chosen, 1),
            "runner_up_walls": runner[1] if runner else None,
            "runner_up_thickness_mm": round(runner[2], 1) if runner else None,
            "margin_walls": (walls_chosen - runner[1]) if runner else None,
            "margin_thickness_pct": (round(abs(runner[2] - thickness_chosen) / thickness_chosen * 100.0, 1)
                                     if runner else None),
            "reason": reason, "evidence": table}


def _from_dxf(path: Path) -> Drawing:
    from ..programs.unified import dxf_reader as dxf

    try:
        read = dxf.read_dxf(str(path))
    except dxf.TooLarge as exc:
        # Too big for this machine is not a broken file: it carries its own code and the numbers
        # that made the decision, so a sweep counts it apart from a failure.
        raise Refusal("reader_too_large", f"{path.name}: {exc}") from exc
    except dxf.DxfError as exc:
        raise Refusal("read_failed", f"{path.name} could not be read: {exc}") from exc
    prims = read["entities"]
    if not prims:
        # A DWG whose conversion yields nothing is a converter loss, and saying "no entities"
        # would file a readable drawing as an empty one.
        code = "converter_loss" if path.suffix.lower() == ".dwg" else "no_entities"
        raise Refusal(code, f"{path.name} opened but carries no entities in its model space"
                            + (" - the converter lost the drawing" if code == "converter_loss" else ""))
    table = dxf.read_layer_table(str(path)) if hasattr(dxf, "read_layer_table") else {}
    layers = _roles_for({p["layer"] for p in prims} | set(table))
    for name, state in table.items():
        layers.setdefault(name, {"role": layer_role(name)}).update(state)
    # One units path: the unit is decided here, applied here, and reported here. The plan used
    # to decide it too, and only the plan's copy reached recognition while every drawn
    # coordinate kept the header's: FLOOR was read as metres and drawn at 1 mm per unit, so its
    # 36 m plan sat on a sheet that read 0.25 m across.
    declared = float(read.get("scale_mm") or 1.0)
    unit_read = _implied_unit_mm(prims, layers, declared)
    implied = unit_read.get("chosen")
    units = {"declared_mm": declared, "applied_mm": declared, "source": "file_header",
             "derived_from_walls": False, "unresolved": False,
             "chosen": implied, "runner_up": unit_read.get("runner_up"),
             "margin": {"walls": unit_read.get("margin_walls"),
                        "thickness_pct": unit_read.get("margin_thickness_pct")},
             "choice_reason": unit_read.get("reason"),
             "chosen_walls": unit_read.get("chosen_walls"),
             "chosen_thickness_mm": unit_read.get("chosen_thickness_mm"),
             "runner_up_walls": unit_read.get("runner_up_walls"),
             "runner_up_thickness_mm": unit_read.get("runner_up_thickness_mm"),
             "evidence": unit_read.get("evidence") or {}}
    # The header keeps its say: a declared unit the walls confirm is the file's unit, and no
    # geometry reading outranks it. The geometry only decides when the header's unit does not
    # make walls at all.
    declared_qualifies = bool(((unit_read.get("evidence") or {}).get(f"{declared:g}") or {})
                              .get("qualifies"))
    if declared_qualifies:
        implied = None
    if implied is None and unit_read.get("reason") == "two_units_read_the_same_walls":
        units.update(source="ambiguous_units", unresolved=True)
    if implied and abs(implied - declared) > 1e-9:
        if read.get("units_assumed"):
            # The file declares no unit at all ($INSUNITS = 0): the walls decide, and the
            # factor is applied to every model-space coordinate so that what was computed is
            # what is drawn.
            factor = implied / declared
            prims = _scaled_prims(prims, factor)
            units.update(applied_mm=implied, source="geometry", derived_from_walls=True)
        else:
            # The header states one unit and the walls measure another, decisively: the walls
            # win because a unit that makes no walls is not the file's unit - but the header is
            # named as contradicted, not quietly overruled.
            factor = implied / declared
            prims = _scaled_prims(prims, factor)
            units.update(applied_mm=implied, source="geometry_vs_header", derived_from_walls=True,
                         header_conflict=True)
    off = [n for n, s in layers.items() if s.get("off")]
    notes = []
    if off:
        notes.append(
            f"{len(off)} of {len(layers)} layers are switched off in the file (negative colour); "
            "they are read and drawn anyway, because a layer state is a view, not a fact")
    if read.get("units_assumed"):
        notes.append("the file declares no drawing unit ($INSUNITS=0); lengths are read as "
                     f"{read['scale_mm']:.0f} mm per unit")
    paper_scale = read.get("paper_scale_mm", 1.0)
    if paper_scale != read["scale_mm"]:
        notes.append(
            f"the sheet is drawn in paper units: paper space was converted at {paper_scale:g} mm "
            f"per unit, not at the model's {read['scale_mm']:g}, because a sheet is not drawn in "
            "the model's unit")
    if units["derived_from_walls"]:
        notes.append(f"the file declares no drawing unit; the walls measure it: "
                     f"{units['applied_mm']:g} mm per unit ({units.get('choice_reason')}), "
                     "applied to every coordinate")
    if units["unresolved"]:
        notes.append(f"the header declares {units['declared_mm']:g} mm per unit and the walls "
                     f"measure another unit ({implied or 'none'}); the file's unit is unresolved "
                     "and its lengths are not measurements")
    meta = {"suffix": path.suffix.lower(), "insunits": read["insunits"],
            "units": "mm", "scale_mm": units["applied_mm"],
            # Which unit was applied and where it came from: header, walls, or a conflict.
            "units_detail": units,
            "paper_scale_mm": paper_scale,
            "plot_paper_units": read.get("plot_paper_units"),
            "sha256": read["sha256"],
            "unsupported": read.get("unsupported") or {},
            # The same list with a handle on every record: "87 unread" says nothing a person can
            # act on, "ATTRIB 3F2A, 3F2B, ..." says which ones.
            "unsupported_records": read.get("unsupported_records") or [],
            "converted_from": "dwg" if path.suffix.lower() == ".dwg" else None,
            "records_source": read.get("records_source"),
            "expansion": read.get("expansion") or {},
            # What the block table holds, as against what the drawing places: a file with
            # thousands of definition records and a few hundred placed entities is not a file
            # that lost 92% of itself.
            "blocks": read.get("blocks") or {},
            "file_types": entity_type_census(path),
            "read_by_kind": read.get("read_by_kind") or {},
            "blocks_placed": sorted(read.get("block_names") or ()),
            "unused_block_records": read.get("unused_block_records") or {},
            "hatch": read.get("hatch") or {},
            "layouts": read.get("layouts") or []}
    return Drawing(path, prims, layers, meta, notes)


def converter_roots(module_file: str, executable: str | None = None,
                    cwd: str | None = None) -> list[Path]:
    """Every folder the application itself might be sitting in, in the order it is checked.

    Two layouts, because the same code runs in both: a source tree, where this file is
    `<repo>/engine/continuum_mcp/reader/drawing.py`, and the installed build, where it is
    `<app>/continuum_mcp/reader/drawing.py` and the program is `<app>/py/python.exe`. The
    installed build keeps its converter in `<app>/dwg/`, which is neither on PATH nor beside
    the program - and a reader that only asked PATH refused every DWG on a machine that had
    the converter all along. That refusal is why this function exists.
    """
    import sys

    here = Path(module_file).resolve()
    roots: list[Path] = []
    for index in (2, 3):  # <app> installed, then <repo> from source
        if len(here.parents) > index:
            roots.append(here.parents[index])
    exe = Path(executable or sys.executable).resolve()
    roots.extend([exe.parent, exe.parent.parent])
    roots.append(Path(cwd or Path.cwd()).resolve())
    seen, ordered = set(), []
    for root in roots:
        key = str(root).lower()
        if key not in seen:
            seen.add(key)
            ordered.append(root)
    return ordered


def converter(name: str = "dwg2dxf", env_var: str = "DWG2DXF",
              roots: list[Path] | None = None) -> Path | None:
    """LibreDWG's converter, in this order.

    1. `DWG2DXF` in the environment, when it names a file that exists.
    2. `<app>/dwg/<name>.exe` - the copy the build pins and hash-checks, before any copy
       the machine happens to carry.
    3. PATH.
    4. `<app>/libredwg`, `<app>/tools/libredwg`, `<app>/tools/dwg`, and the same under the
       running program and the working folder.
    """
    import os
    import shutil

    named = (os.environ.get(env_var) or "").strip()
    if named and Path(named).exists():
        return Path(named)

    ordered = roots if roots is not None else converter_roots(__file__)
    for root in ordered:
        for candidate in (name, f"{name}.exe"):
            found = root / "dwg" / candidate
            if found.exists():
                return found
    on_path = shutil.which(name) or shutil.which(f"{name}.exe")
    if on_path:
        return Path(on_path)
    for root in ordered:
        for folder in ("libredwg", "tools/libredwg", "tools/dwg"):
            for candidate in (name, f"{name}.exe"):
                found = root / folder / candidate
                if found.exists():
                    return found
    return None


def _from_dwg(path: Path) -> Drawing:
    import os

    tool = converter()
    if not tool:
        raise Refusal(
            "dwg_needs_converter",
            f"{path.name} is a DWG and this build has no DWG reader of its own. A DWG is read by "
            "converting it with LibreDWG's dwg2dxf. It is not on this machine's PATH, not named "
            "by DWG2DXF, and not in this build's own dwg folder. Install LibreDWG, or save the "
            "drawing as DXF and open that.")
    # The converter finds its own libraries beside itself, and the DXF walk finds the converter
    # on PATH: the folder it was found in goes on PATH for the length of this read, so both are
    # true without either of them being told about the other.
    os.environ["PATH"] = str(tool.parent) + os.pathsep + os.environ.get("PATH", "")
    return _from_dxf(path)


def _from_ifc(path: Path) -> Drawing:
    from ..programs.unified.ifc_reader import IfcReadError, read_ifc

    try:
        record = read_ifc(path)
    except IfcReadError as exc:
        raise Refusal("read_failed", f"{path.name} could not be read: {exc}") from exc
    prims, layers = [], {}
    products = [p for p in (record.get("products") or ()) if len(p.get("footprint") or []) >= 3]
    reclassified = _proxy_walls(products)
    for product in products:
        layer = f"IFC/{product.get('type', 'element')}"
        if product.get("guid") in reclassified:
            layer = "IFC/IFCWALL"
        layers.setdefault(layer, {"role": _ifc_role(layer.split("/")[-1])})
        prims.append({"type": "poly", "layer": layer, "handle": product.get("guid") or "",
                      "closed": True,
                      "pts": [(q[0] * 1000.0, q[1] * 1000.0) for q in product["footprint"]]})
    if not prims:
        raise Refusal("no_geometry",
                      f"{path.name} opened as IFC but carries no product with a plan footprint")
    notes = ["IFC is read with IfcOpenShell; a product's plan footprint is its own solid's "
             "bounding footprint, not its axis"]
    notes.extend(reclassified["notes"])
    # A product with no footprint is not silently dropped: it is counted, with the kinds that
    # could not be turned into a plan outline, so the ledger cannot say "everything read" while
    # a stair is missing from the drawing.
    skipped = [p for p in (record.get("products") or ()) if len(p.get("footprint") or []) < 3]
    if skipped:
        kinds = sorted({str(p.get("type")) for p in skipped})
        why = sorted({str(d) for p in skipped for d in (p.get("defeated") or [])})
        notes.append(f"{len(skipped)} products carry no plan outline this build can read "
                     f"({', '.join(kinds[:6])})"
                     + (f"; what defeated them: {', '.join(why[:4])}" if why else ""))
    meta = {"suffix": ".ifc", "insunits": 6, "units": "mm", "scale_mm": 1000.0,
            "sha256": _sha256(path), "unsupported": {}, "records_source": "IfcOpenShell"}
    return Drawing(path, prims, layers, meta, notes)


def _ifc_role(ifc_type: str) -> str:
    kind = (ifc_type or "").upper()
    if "WALL" in kind:
        return "wall"
    if "COLUMN" in kind:
        return "column"
    if "SLAB" in kind or "FOOTING" in kind or "PLATE" in kind:
        return "slab"
    if "DOOR" in kind:
        return "door"
    if "WINDOW" in kind:
        return "window"
    if "STAIR" in kind:
        return "stair"
    if "SPACE" in kind:
        return "space"
    return "other"


def open_drawing(path, pdf_scale: float | None = None) -> Drawing:
    """Open a drawing of any supported type. Raises Refusal with the reason.

    `pdf_scale` is the drawing scale a vector PDF was plotted at (100 for 1:100). A PDF
    carries no units, so without it the file cannot be read at a real size and the
    refusal says so rather than guessing one.
    """
    file = Path(str(path or "").strip())
    if not str(path or "").strip():
        raise Refusal("no_path", "no drawing was named")
    if not file.exists():
        raise Refusal("not_found", f"there is no file at {file}")
    if not file.is_file():
        raise Refusal("not_a_file", f"{file} is not a file")
    suffix = file.suffix.lower()
    if suffix == ".dxf":
        return _from_dxf(file)
    if suffix == ".dwg":
        return _from_dwg(file)
    if suffix == ".ifc":
        return _from_ifc(file)
    if suffix == ".rvt":
        from .compound import rvt_facts

        facts = rvt_facts(file)
        said = (f"{file.name} is a Revit model. Its own file carries: {facts['summary']}. "
                f"The drawing itself is stored in a compressed format that is not published, so "
                f"no reader here can turn it into lines without Revit; the file is not empty and "
                f"nothing about it is broken. Export it from Revit as IFC or DXF, and this reads "
                f"that.")
        raise Refusal("rvt_geometry_unpublished", said)
    if suffix == ".pdf":
        return _from_pdf(file, pdf_scale)
    if suffix in (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp"):
        raise Refusal(
            "raster_needs_vector",
            f"{file.name} is a picture: pixels, not lines. This reader reads vector drawings - DXF, "
            "DWG, IFC, and vector PDF - and will not invent walls out of pixels. Save the drawing as "
            "DXF/PDF from the program that made it, or vectorise the scan first.")
    raise Refusal("unsupported_format",
                  f"{file.name}: {suffix or 'no suffix'} is not a drawing format this build reads. "
                  f"It reads: {', '.join(READABLE_SUFFIXES)}. Pictures "
                  f"({', '.join(PICTURE_SUFFIXES)}) are recognised and refused by name - pixels, "
                  f"not lines - and are not on the list of formats it reads.")


def _from_pdf(path: Path, scale: float | None) -> Drawing:
    from ..programs.unified import pdf_reader

    if not scale or scale <= 0:
        raise Refusal(
            "pdf_needs_scale",
            f"{path.name} is a vector PDF. A PDF carries no drawing unit, so it is read at a scale "
            "you give (100 for 1:100); without that number the lengths would be a guess. Pass the "
            "scale, or open the DXF the PDF was plotted from.")
    try:
        read = pdf_reader.read_pdf(str(path), scale=scale, layer="PDF")
    except Exception as exc:  # the optional reader says why it cannot, in its own words
        raise Refusal("pdf_reader_unavailable",
                      f"{path.name} is a PDF and the PDF reader could not run: {exc}") from exc
    prims = read.get("entities") or read.get("prims") or []
    if not prims:
        raise Refusal("raster_pdf",
                      f"{path.name} opened as a PDF but its pages carry no vector linework - a scanned "
                      "page is a picture, and this reader does not invent lines for one")
    layers = _roles_for({p.get("layer", "PDF") for p in prims})
    meta = {"suffix": ".pdf", "insunits": 0, "units": "mm", "scale_mm": 1.0,
            "sha256": _sha256(path), "unsupported": {}, "records_source": "pdfplumber"}
    return Drawing(path, prims, layers, meta,
                   [f"PDF has no layers and no units; it was read at the scale you gave (1:{scale:g})"])

def _proxy_walls(products):
    """The elements the file does not call walls but that are walls, and the ones that are not.

    Revit exports a lot of a building as IfcBuildingElementProxy and IfcBeam, so a reader that
    takes the type at its word draws a school with almost no wall in it. A proxy is read as a
    wall only when all three of these hold, and each one keeps something else out:

    * it is long and thin - ten times longer than it is thick, and 80 to 600 mm thick - which
      is a wall's shape and not a railing's, a bench's or a desk's;
    * it touches another wall at one of its ends, within 500 mm: a wall stands in a building,
      and a thin solid standing on its own is not one;
    * no real IfcWall already occupies the same place, because then it is the same wall twice.

    What was rejected is counted with its reason, so a person can see what the rule did.
    """
    boxes = {}
    for product in products:
        xs = [q[0] for q in product["footprint"]]
        ys = [q[1] for q in product["footprint"]]
        boxes[product.get("guid")] = (min(xs), min(ys), max(xs), max(ys),
                                      product.get("type", "").upper())
    true_walls = [b for b in boxes.values() if "WALL" in b[4]]
    accepted, rejected = {}, {"shape": 0, "alone": 0, "duplicate": 0}
    candidates = []
    for guid, (x0, y0, x1, y1, kind) in boxes.items():
        if "WALL" in kind:
            continue
        width, depth = x1 - x0, y1 - y0
        if width <= 0 or depth <= 0:
            continue
        long_side, short_side = max(width, depth), min(width, depth) * 1000.0
        if long_side / (short_side / 1000.0) < 10 or not 80 <= short_side <= 600:
            rejected["shape"] += 1
            continue
        candidates.append((long_side, guid, x0, y0, x1, y1))

    def near(box, others, reach):
        for other in others:
            if (box[0] - reach <= other[2] and other[0] <= box[2] + reach
                    and box[1] - reach <= other[3] and other[1] <= box[3] + reach):
                return True
        return False

    accepted_boxes = list(true_walls)
    for long_side, guid, x0, y0, x1, y1 in sorted(candidates, reverse=True):
        box = (x0, y0, x1, y1, "PROXY")
        # A duplicate is the same wall twice: its middle sits inside a real wall's outline.
        # Overlapping boxes are not duplicates - two walls meeting at a corner overlap.
        centre = ((x0 + x1) / 2.0, (y0 + y1) / 2.0)
        if any(wall[0] <= centre[0] <= wall[2] and wall[1] <= centre[1] <= wall[3]
               for wall in true_walls):
            rejected["duplicate"] += 1
            continue
        if not near(box, accepted_boxes, 0.5):
            rejected["alone"] += 1
            continue
        accepted[guid] = box
        accepted_boxes.append(box)

    notes = []
    if accepted:
        notes.append(f"{len(accepted)} proxies are long thin solids that meet another wall and "
                     f"are read as walls (10:1 or longer, 80-600 mm thick, touching within 500 mm)")
    if any(rejected.values()):
        notes.append(f"{rejected['shape']} proxies rejected for shape (not 10:1 or not 80-600 mm "
                     f"thick), {rejected['alone']} for standing alone (no wall within 500 mm), "
                     f"{rejected['duplicate']} as duplicates of a real IfcWall")
    return {"notes": notes, **accepted}
