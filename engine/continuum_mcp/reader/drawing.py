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
from . import memory_budget
import re
from pathlib import Path

#: The formats that produce a drawing here, and only those. `.rvt`, `.png` and the rest of the
#: rasters were on this list, so a caller asking "can this reader open a .png?" was told yes and
#: then given a refusal: the list said supported and the code said no, and the list was the one
#: exported. Two lists now, each true.
#: A DWG template is a DWG: the same binary, the same converter, the same reading. The only
#: difference is what the file is for, and the reader does not care what a file is for.
DWG_SUFFIXES = (".dwg", ".dwt")

SUPPORTED_SUFFIXES = (".dxf", ".dwg", ".dwt", ".ifc", ".pdf")

#: The formats this reader recognises and always refuses, with the refusal each one gives. A
#: picture is pixels and a Revit model's geometry is not published: both are named, neither is
#: silent, and neither is on the supported list.
REFUSED_SUFFIXES = {
    ".rvt": "rvt_geometry_unpublished",
    ".png": "raster_needs_vector", ".jpg": "raster_needs_vector",
    ".jpeg": "raster_needs_vector", ".tif": "raster_needs_vector",
    ".tiff": "raster_needs_vector", ".bmp": "raster_needs_vector",
}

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


def _insunits_name(declared):
    """The unit an $INSUNITS code names, or None when the file declares none."""
    if not isinstance(declared, dict):
        return None
    return {1: "inch", 2: "ft", 4: "mm", 5: "cm", 6: "m"}.get(declared.get("insunits"))


def _unit_name(mm_per_unit):
    """The name of a unit from its millimetres-per-unit, for a factor that is a round number."""
    for name, factor in (("mm", 1.0), ("cm", 10.0), ("m", 1000.0), ("inch", 25.4), ("ft", 304.8)):
        if abs(mm_per_unit - factor) < 1e-6:
            return name
    return f"{mm_per_unit:g} mm/unit"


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
    # A VERTEX is not a record of its own: it is one point of the POLYLINE that owns it, and the
    # polyline is read with those points. Counting every vertex as unread put 2,376 unread records
    # in museum-1 while the polylines that hold them were read in full.
    "VERTEX": "one point of the polyline that owns it, read with that polyline",
}


UNNAMED_RECORDS = "<a group code, not a type name>"
"""The bucket for a record whose type name is a number.

A DXF type name is never a number. When one appears, the file was read a byte off - a group code
took the place of a name - and the census says so instead of inventing a type called "10" or
"100" and counting it as a kind of entity the drawing contains.
"""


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
                    if value.isdigit():
                        # A binary DXF read a byte off reports a group code where a type name
                        # belongs. A name that is a number is not a name: it goes in a bucket that
                        # says so, instead of inventing types called "10" and "100".
                        counts[UNNAMED_RECORDS] = counts.get(UNNAMED_RECORDS, 0) + 1
                    else:
                        if value.isdigit():
                            counts[UNNAMED_RECORDS] = counts.get(UNNAMED_RECORDS, 0) + 1
                        else:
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


def block_names_in_file(path: Path) -> dict:
    """Every block definition the file carries, by name, whether or not anything places it.

    `unused_block_records` can only speak about definitions it can see, and a file the reader
    could not expand has none placed to compare against, so "0 primitives came out of a block"
    reads the same for a drawing with no blocks and for a drawing whose blocks were never opened.
    This pass names the definitions themselves, so the two cases can be told apart and the second
    one can be reported as a hole rather than counted as a zero.
    """
    names: list[str] = []
    section, after_section, previous, awaiting_name = None, 0, "", False
    try:
        raw = Path(path).read_bytes()
    except OSError as error:
        return {"definitions": None, "reason": f"the file could not be read: {error}"}
    if raw.startswith(b"AutoCAD Binary DXF"):
        from ..programs.unified.dxf_reader import binary_to_ascii
        try:
            text = binary_to_ascii(raw).splitlines()
        except Exception as error:      # noqa: BLE001 - the reason travels, not the traceback
            return {"definitions": None,
                    "reason": f"the binary DXF could not be decoded: {type(error).__name__}"}
    else:
        # The reader decodes with the file's declared codepage, so a block name read here has to
        # be decoded the same way or the two lists disagree on names that are the same name.
        from ..programs.unified.dxf_reader import _decode
        try:
            text = _decode(raw).splitlines()
        except Exception as error:      # noqa: BLE001 - the reason travels
            return {"definitions": None,
                    "reason": f"the file's text could not be decoded: {type(error).__name__}"}
    for line in text:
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
                elif name == "ENDBLK":
                    awaiting_name = False
        elif awaiting_name and previous == "2" and section == "BLOCKS":
            if value:
                names.append(value)
            awaiting_name = False
        previous = value
    return {"definitions": names, "reason": None}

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


def _geometry_unit_candidates(prims):
    """What unit the drawing could be in, read from its own size - and only that.

    A file that declares no unit and whose walls decide nothing has no unit at all, and reading
    it at 1 mm per unit is a silent change of scale: 12-.dwg is drawn in metres, so every wall
    in it became 0.2 "mm" thick and the 50-600 mm band could never pair one. The measure is the
    drawing's own size - how far across it is and how long its longest linework runs - because a
    building is metres across and a table is not. The middle edge is not used: on 12-.dwg the
    middle of 121,715 edges is 0.014 units, which measures the fill fragments, not the plan.

    Nothing here guesses. When more than one unit gives the drawing a building's size, the file
    does not say which and no unit is applied.
    """
    xs, ys, longest = [], [], 0.0
    for prim in prims:
        # The fill the reader generated from a HATCH, the points, the dimensions and the text are
        # not the drawing's linework.
        if prim.get("type") in ("hatch_line", "point", "dimension", "text") or prim.get("fill"):
            continue
        pts = prim.get("pts") or prim.get("points") or []
        for q in pts:
            xs.append(float(q[0]))
            ys.append(float(q[1]))
        for a, b in zip(pts, pts[1:]):
            longest = max(longest, math.hypot(float(b[0]) - float(a[0]), float(b[1]) - float(a[1])))
    if not xs or longest <= 0.0:
        return {"chosen": None, "reason": "no_linework_to_measure", "candidates": []}
    extent = max(max(xs) - min(xs), max(ys) - min(ys))
    table = {}
    for name, mm in (("mm", 1.0), ("cm", 10.0), ("inch", 25.4), ("foot", 304.8), ("metre", 1000.0)):
        extent_m = extent * mm / 1000.0
        longest_m = longest * mm / 1000.0
        # A building, a site or a sheet: 5 m to 2 km across, with its longest line in the same
        # range. A drawing that fits no unit here is not a drawing of a building, and its unit
        # stays unknown rather than being assumed.
        qualifies = 5.0 <= extent_m <= 2000.0 and 5.0 <= longest_m <= 2000.0
        table[name] = {"mm_per_unit": mm, "extent_m": round(extent_m, 3),
                       "longest_line_m": round(longest_m, 3), "qualifies": qualifies}
    fitting = [name for name, row in table.items() if row["qualifies"]]
    if len(fitting) == 1:
        row = table[fitting[0]]
        return {"chosen": row["mm_per_unit"], "unit": fitting[0],
                "reason": (f"{fitting[0]}: the drawing is {row['extent_m']:g} m across with a "
                           f"{row['longest_line_m']:g} m longest line, and no other unit is a "
                           f"building's size"),
                "evidence": table, "extent_m": row["extent_m"],
                "longest_line_m": row["longest_line_m"]}
    return {"chosen": None, "candidates": fitting, "evidence": table,
            "extent_units": round(extent, 3), "longest_line_units": round(longest, 3),
            "reason": ("no unit gives this drawing a building's size" if not fitting else
                       f"{len(fitting)} units give this drawing a building's size "
                       f"({', '.join(fitting)}): the file does not say which")}


def _unit_from_dimensions(prims):
    """A unit chosen from the drawing's own sizes, before any wall exists.

    The wall test cannot run first: walls are built in the resolved unit, so a resolver that needs
    walls is a circle, and the circle closes by silently falling back to the declared unit - which
    is how a rebar table in inches was reported as 4.4 km of building. Sizes are there from the
    first primitive: a drawing's median line is a few hundred millimetres at most, and the same
    line read in the wrong unit is metres or microns.
    """
    # The size of a primitive, not the length of one of its edges: a table's cell is a rectangle
    # whose longest side is the cell, and the drawing's sizes are what is being judged.
    lengths = []
    for prim in prims:
        pts = prim.get("pts") or ()
        if len(pts) < 2:
            continue
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        size = max(max(xs) - min(xs), max(ys) - min(ys))
        if size > 0:
            lengths.append(size)
    if not lengths:
        return {"chosen": None, "reason": "no measurable line in the drawing", "evidence": {}}
    lengths.sort()
    def pct(fraction):
        return lengths[min(len(lengths) - 1, int(fraction * len(lengths)))]
    median_units, p90_units = pct(0.5), pct(0.9)
    table = {}
    for factor, name in ((1.0, "mm"), (10.0, "cm"), (25.4, "inch"), (304.8, "ft"), (1000.0, "m")):
        median_mm = median_units * factor
        p90_mm = p90_units * factor
        # A drawn line is between a few millimetres and a few hundred metres; the median of a
        # drawing's linework is under three metres in every real plan seen here.
        plausible = 5.0 <= median_mm <= 3000.0 and p90_mm <= 500000.0
        table[name] = {"factor": factor, "median_mm": round(median_mm, 2),
                       "p90_mm": round(p90_mm, 1), "plausible": plausible}
    qualifying = [(name, row) for name, row in table.items() if row["plausible"]]
    if not qualifying:
        return {"chosen": None, "reason": "no unit makes the drawing's line sizes plausible",
                "evidence": table}
    # The middle of the band wins ties: a line of a few hundred millimetres is a plan detail.
    qualifying.sort(key=lambda item: (abs(item[1]["median_mm"] - 300.0), -item[1]["median_mm"]))
    name, row = qualifying[0]
    return {"chosen": row["factor"], "unit": name, "evidence": table,
            "reason": (f"the drawing's median line is {row['median_mm']:g} mm in {name} "
                       f"(90th percentile {row['p90_mm']:g} mm), and that is the only reading of "
                       f"its sizes that is a drawing")}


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
    table, qualifying = {}, []
    for unit in UNITS_MM:
        factor = unit / declared if declared else 1.0
        scaled = [dict(seg, a=seg["a"] * factor, b=seg["b"] * factor, off=seg["off"] * factor)
                  for seg in segs]
        found, _plates, _bodies = _walls(scaled)
        thickness = sorted(w["thickness"] for w in found if w.get("thickness"))
        median = thickness[len(thickness) // 2] if thickness else None
        qualifies = bool(len(found) >= 4 and median and 80.0 <= median <= 610.0)
        # A wall that measures 100-350 mm is a wall in a building; one that measures 490 mm is
        # a drawing read in the wrong unit. The share of walls inside that band is a physical
        # property of the plan, so it ranks above how many lines happened to pair up: reading a
        # drawing in a smaller unit always pairs more lines, so counting walls rewards the unit
        # that invents the impossible ones. Decided by Amr, 23 December, after a metre drawing
        # was read as inches (8 walls at 490 mm beating 7 at 200 mm).
        plausible = [t for t in thickness if 100.0 <= t <= 350.0]
        share = (len(plausible) / len(thickness)) if thickness else 0.0
        xs = [p for seg in scaled for p in (seg["a"], seg["b"])]
        longest_mm = (max(xs) - min(xs)) if xs else 0.0
        # A plan is a building: metres across, not centimetres and not kilometres.
        dims_ok = 3000.0 <= longest_mm <= 500000.0
        table[f"{unit:g}"] = {"walls": len(found),
                              "thickness_median_mm": round(median, 1) if median else None,
                              "plausible_wall_share": round(share, 3),
                              "longest_side_m": round(longest_mm / 1000.0, 2),
                              "dims_plausible": dims_ok,
                              "qualifies": qualifies}
        if qualifies:
            qualifying.append((unit, len(found), median, share, dims_ok))
    if not qualifying:
        return {"chosen": None, "runner_up": None, "reason": "no_unit_makes_walls",
                "evidence": table}
    # The order is plausibility, not volume: the share of walls a building could have, then a
    # size a building could have, and only then how many walls paired up. A tie goes to the
    # thickness nearest 225 mm, the middle of the band a real partition or wall sits in.
    #
    # This is a precaution, not a repair of something seen in the field: every drawing Amr has
    # given the engine so far declares its unit, so this branch never runs on his files (checked
    # on 23 December across /downloads - apartment plan, factory site, hall, museum, level 1 and
    # the 26-3 conversion: source=declared on all of them). It exists so that a file that
    # declares nothing cannot be read in a unit that invents impossible walls, which is what the
    # old order did on a synthetic drawing: 8 walls at 490 mm beat 7 at 200 mm.
    ranked = sorted(qualifying,
                    key=lambda row: (-row[3], not row[4], -row[1], abs(row[2] - 225.0), row[2]))
    chosen, walls_chosen, thickness_chosen, share_chosen, dims_chosen = ranked[0]
    runner = ranked[1] if len(ranked) > 1 else None
    same_count = bool(runner and runner[1] == walls_chosen)
    close_thickness = bool(runner and abs(runner[2] - thickness_chosen) / thickness_chosen <= 0.15)
    if same_count and close_thickness:
        # Two readings of the same walls: the file does not say which unit it is in.
        return {"chosen": None, "runner_up": runner[0], "reason": "two_units_read_the_same_walls",
                "evidence": table}
    reason = (f"{walls_chosen} walls at {thickness_chosen:.0f} mm, "
              f"{share_chosen:.0%} of them a wall's thickness, beats "
              f"{runner[1]} walls at {runner[2]:.0f} mm" if runner else
              f"{walls_chosen} walls at {thickness_chosen:.0f} mm, and no other unit makes walls")
    return {"chosen": chosen, "runner_up": runner[0] if runner else None,
            "chosen_walls": walls_chosen, "chosen_thickness_mm": round(thickness_chosen, 1),
            "runner_up_walls": runner[1] if runner else None,
            "runner_up_thickness_mm": round(runner[2], 1) if runner else None,
            "margin_walls": (walls_chosen - runner[1]) if runner else None,
            "margin_thickness_pct": (round(abs(runner[2] - thickness_chosen) / thickness_chosen * 100.0, 1)
                                     if runner else None),
            "reason": reason, "evidence": table}


#: The ceiling is declared once, in `limits.py`, with the measurement behind it. Two numbers
#: lived here and a third inside the parser: a file refused by one was accepted by another, which
#: is an argument, not a guard. The module attributes stay, because a test raises them.
from . import limits

DXF_MAX_BYTES = limits.MAX_PARSED_BYTES


def _dxf_size_guard(path: Path) -> None:
    """Whether this machine is expected to have the memory the file needs, not a size ceiling.

    A fixed ceiling refused four of Amr's own project drawings by their size before the reader
    had opened them, and Amr's rule is that nothing in this code carries a ceiling. What replaces
    it is a measured estimate with both numbers in the message: what the file is expected to
    need, and what the machine says it has. On a machine with the memory the same file reads.
    """
    size = path.stat().st_size
    if path.suffix.lower() in DWG_SUFFIXES:
        # The DXF a DWG becomes is what the reader holds; the measured expansion on these files
        # runs 2.3x to 6.5x. The estimate is applied to the DXF once it exists (below); a DWG is
        # converted first, and the conversion itself is measured at its own expansion.
        return
    refusal = limits.memory_estimate(path.name, size)
    if refusal is not None:
        needed, available, message = refusal
        raise Refusal("not_enough_memory", message)


def _from_dxf(path: Path) -> Drawing:
    from ..programs.unified import dxf_reader as dxf

    _dxf_size_guard(path)
    try:
        read = dxf.read_dxf(str(path), max_bytes=None)
    except MemoryError as exc:
        # The estimate above is a measurement, and a measurement can be wrong. When it is, the
        # answer is still a sentence with the numbers in it, not a crash: the size of the file,
        # what it was expected to need, and what the machine had.
        size = path.stat().st_size
        estimate = limits.memory_estimate(path.name, size, available_mb=0)
        needed = estimate[0] if estimate else None
        raise Refusal(
            "not_enough_memory",
            f"{path.name} ran out of memory while being read: the file is "
            f"{size / (1024 * 1024):.1f} MB and was expected to need about "
            f"{needed if needed is not None else 'more than this machine has'} MB at peak "
            f"({limits.PEAK_MB_PER_DXF_MB:g} MB per MB of DXF, measured), and the machine "
            f"reports {limits.available_memory_mb()} MB available. Nothing is wrong with the "
            "file; it is too big to open here") from exc
    except dxf.DxfError as exc:
        raise Refusal("read_failed", f"{path.name} could not be read: {exc}") from exc
    prims = read["entities"]
    if not prims and not read.get("library_only"):
        # A DWG whose conversion yields nothing is a converter loss, and saying "no entities"
        # would file a readable drawing as an empty one.
        code = "converter_loss" if path.suffix.lower() == ".dwg" else "no_entities"
        raise Refusal(code, f"{path.name} opened but carries no entities in its model space"
                            + (" - the converter lost the drawing" if code == "converter_loss" else ""))
    # A file whose content is entirely in block definitions that nothing places is not an empty
    # drawing and not a lost one: it is a symbol library, and the ledger says so with its
    # counts. Refusing it here threw away the one fact that explains the zero.
    # The unit as the file declares it, the drawing's size in that unit, and whether a building
    # that size is possible. The declaration is a claim and the size is measured, so the two are
    # recorded side by side: `12-.dwg` declares nothing at all ($INSUNITS 0) and its 193.4 by
    # 77.1 units read as millimetres is a hall 19 cm wide, which is not a building. Naming that
    # is what stops the millimetre number travelling as if the file had said it.
    _xs = [q[0] for prim in prims for q in (prim.get("pts") or ())]
    _ys = [q[1] for prim in prims for q in (prim.get("pts") or ())]
    _w = round(max(_xs) - min(_xs), 1) if _xs else 0.0
    _h = round(max(_ys) - min(_ys), 1) if _ys else 0.0
    _declared = read.get("insunits")
    _unit_names = {0: "absent", 1: "inches", 2: "feet", 4: "millimetres", 5: "centimetres",
                   6: "metres", 14: "decimetres"}
    _unit = _unit_names.get(_declared, f"INSUNITS {_declared}")
    declared_unit = {"insunits": _declared, "name": _unit,
                     "source": (f"DXF header $INSUNITS {_declared}" if _declared
                                else "absent: the file declares no unit")}
    # A hall is metres to tens of metres. The bounds are deliberately wide - they are here to
    # catch a factor of 1000, not to judge a building.
    _span = max(_w, _h)
    if _span <= 0:
        plausibility = {"verdict": "implausible", "reason": "the drawing has no extent"}
    elif _span < 1000.0:
        _as = "and the file declares no unit" if _unit == "absent" else f"read as {_unit}"
        plausibility = {"verdict": "implausible",
                        "reason": f"the drawing measures {_span:g} units across, {_as}: that is "
                                  f"under a metre, which is not a building"}
    elif _span > 500000.0:
        plausibility = {"verdict": "implausible",
                        "reason": f"the drawing measures {_span:g} units across, read as {_unit}: "
                                  f"that is over half a kilometre"}
    else:
        plausibility = {"verdict": "plausible_for_a_building",
                        "reason": f"{_span:g} units across, read as {_unit}"}
    bbox_in_declared_unit = [_w, _h]
    implied_sheet = None
    # Two extents, because they answer two questions. The header's is the drawing's size; the
    # primitives' is where the expanded blocks ended up. They are reported side by side and a
    # large disagreement is said out loud rather than averaged into one number.
    # `-2e+20` (and `1e20`) is the format's way of saying there is no extent, not a box: read as a
    # box it made a drawing report "the file states a box and no primitive is inside it", which is
    # true of the sentinel and false of the file.
    _SENTINEL = 1e20
    _raw_min, _raw_max = read.get("extmin"), read.get("extmax")
    _sentinel_seen = None
    if _raw_min and _raw_max and all(v is not None for v in list(_raw_min) + list(_raw_max)):
        for _v in list(_raw_min) + list(_raw_max):
            if abs(float(_v)) >= _SENTINEL:
                _sentinel_seen = _v
                break
    if _sentinel_seen is not None:
        _emin = _emax = None
    else:
        _emin, _emax = _raw_min, _raw_max
    extent_from_header = ([round(_emax[0] - _emin[0], 1), round(_emax[1] - _emin[1], 1)]
                          if _emin and _emax and None not in list(_emin) + list(_emax) else None)
    extent_from_geometry = [_w, _h]
    extent_disagreement = None
    if extent_from_header and extent_from_geometry:
        _hdr = max(extent_from_header)
        _geo = max(extent_from_geometry)
        if _hdr > 0 and _geo / _hdr > 4.0:
            extent_disagreement = (
                f"the header states {_hdr:g} units across and the expanded primitives span "
                f"{_geo:g}: the blocks are placed far from the drawing's origin, so the "
                f"primitives' box measures where the blocks sit, not the drawing's size")
    # Where each extent comes from, and which primitives make the geometry's box as large as it
    # is. A box 9.4 km across on a 131 x 151 m building is not the building's size: it is where
    # the blocks sit, and a reader that prints it as the drawing's size has published a number
    # nobody can use. The count and the furthest few are named so the box can be explained.
    extent_region_from = {
        "header": ("$EXTMIN/$EXTMAX, the drawing's own statement" if extent_from_header
                   else "none: the file states no usable $EXTMIN/$EXTMAX"),
        "geometry": (f"the bounding box of {len(prims)} primitives as expanded, in millimetres")}
    extent_outliers = None
    extent_of_the_drawing = None
    # The unit test reads the drawing, not the coordinate space it was placed in: one stray axis
    # marker 9.4 km away made a 131 x 151 m building look like a 9.5 km one, and the unit verdict
    # was being taken on that box. The inliers are used when the header gives a box; without a
    # header there is nothing to call an outlier and every primitive counts.
    prims_for_units = prims
    if extent_from_header and _emin and _emax:
        # The header is in the file's declared unit and the primitives are in millimetres, so
        # the box is converted before anything is compared with it: comparing two units put
        # 11,021 of 11,029 primitives outside a box they were inside.
        _f = float(read.get("scale_mm") or 1.0)
        _cx, _cy = (_emin[0] + _emax[0]) / 2.0 * _f, (_emin[1] + _emax[1]) / 2.0 * _f
        _half_w = max((_emax[0] - _emin[0]) * _f, 1e-9)
        _half_h = max((_emax[1] - _emin[1]) * _f, 1e-9)
        _far = []
        for _prim in prims:
            _pts = _prim.get("pts") or []
            if not _pts:
                continue
            _px = sum(_p[0] for _p in _pts) / len(_pts)
            _py = sum(_p[1] for _p in _pts) / len(_pts)
            if abs(_px - _cx) > _half_w or abs(_py - _cy) > _half_h:
                _far.append((round(((_px - _cx) ** 2 + (_py - _cy) ** 2) ** 0.5, 1),
                             _prim.get("handle") or ""))
        _far.sort(reverse=True)
        _far_handles = {_h for _d, _h in _far}
        extent_outliers = {
            "count": len(_far), "of_primitives": len(prims),
            "rule": "a primitive whose centre lies outside the header's own box",
            "furthest": [{"handle": _h, "distance_from_header_centre": _d}
                         for _d, _h in _far[:5]]}
        # Two boxes, and they are not the same question: where the primitives ended up, and how
        # big the drawing is. One stray primitive 9.4 km from the header's centre made the first
        # one 9.4 km across on a 131 x 151 m building, and it was printed as the building's size.
        _in = [_p for _p in prims if (_p.get("handle") or "") not in _far_handles]
        prims_for_units = _in
        if _in:
            _xs = [_p[0] for _prim in _in for _p in (_prim.get("pts") or [])]
            _ys = [_p[1] for _prim in _in for _p in (_prim.get("pts") or [])]
            if _xs and _ys:
                extent_of_the_drawing = [round(max(_xs) - min(_xs), 1),
                                         round(max(_ys) - min(_ys), 1)]
                extent_region_from["drawing"] = (
                    f"the bounding box of the {len(_in)} primitives whose centre is inside the "
                    f"header's box; {len(_far)} outside it are named in extent_outliers")
    table = dxf.read_layer_table(str(path)) if hasattr(dxf, "read_layer_table") else {}
    layers = _roles_for({p["layer"] for p in prims} | set(table))
    for name, state in table.items():
        layers.setdefault(name, {"role": layer_role(name)}).update(state)
    # One units path: the unit is decided here, applied here, and reported here. The plan used
    # to decide it too, and only the plan's copy reached recognition while every drawn
    # coordinate kept the header's: FLOOR was read as metres and drawn at 1 mm per unit, so its
    # 36 m plan sat on a sheet that read 0.25 m across.
    #
    # Everything this function hands out is in millimetres, and nothing outside converts it
    # again. On 24 December a report took a window symbol's width of 50.8 mm - 2.00 inches in
    # the file, converted here once - and multiplied it by this scale a second time, putting
    # 1,290 mm in a report for an object the file draws 50.8 mm across. A number that has been
    # converted cannot be told from one that has not by looking at it, which is why the
    # conversion happens here and nowhere else.
    declared = float(read.get("scale_mm") or 1.0)
    unit_read = _implied_unit_mm(prims_for_units, layers, declared)
    if extent_outliers:
        unit_read["extent_used"] = {
            "primitives": len(prims_for_units), "of": len(prims),
            "excluded": extent_outliers["count"],
            "rule": ("the unit test measures the drawing's own box: primitives outside the "
                     "header's box are excluded by name in extent_outliers")}
    implied = unit_read.get("chosen")
    # The circle: the wall test needs walls, and walls are built in the resolved unit. When it
    # finds nothing, the drawing's sizes decide - they exist before any wall does - and the walls
    # confirm or contradict afterwards.
    dimension_read = None
    if implied is None:
        dimension_read = _unit_from_dimensions(prims_for_units)
        # A declaration the drawing's own sizes agree with is not overruled by a rule looking for
        # a rescuer: the sizes are consulted to test the declaration, and only to replace it when
        # it fails. Overruling it turned a 4.4 m column layout declared in millimetres into 119 m.
        declared_row = (dimension_read.get("evidence") or {}).get(_unit_name(declared)) or {}
        if declared_row.get("plausible"):
            dimension_read = {**dimension_read, "chosen": declared,
                              "reason": (f"the file declares {_unit_name(declared)} and the "
                                         f"drawing's median size is "
                                         f"{declared_row.get('median_mm'):g} mm in it, which is a "
                                         f"drawing"),
                              "kept_declaration": True}
        if dimension_read.get("chosen") is not None:
            implied = dimension_read["chosen"]
            unit_read["chosen"] = implied
            unit_read["reason"] = dimension_read["reason"]
            unit_read["dimension_evidence"] = dimension_read["evidence"]
    # A file that declares no unit did not declare one: `declared` is 1.0 because there was
    # nothing to read, and calling that "file_header" is a value where the answer is unknown.
    # Main's rule of 31 December. The source is only "file_header" when the header said something.
    units = {"declared_mm": declared, "applied_mm": declared,
             "source": "unit_unknown" if read.get("units_assumed") else "file_header",
             "derived_from_walls": False, "unresolved": False,
             "chosen": implied, "runner_up": unit_read.get("runner_up"),
             "margin": {"walls": unit_read.get("margin_walls"),
                        "thickness_pct": unit_read.get("margin_thickness_pct")},
             "choice_reason": unit_read.get("reason"),
             "chosen_walls": unit_read.get("chosen_walls"),
             "chosen_thickness_mm": unit_read.get("chosen_thickness_mm"),
             "runner_up_walls": unit_read.get("runner_up_walls"),
             "runner_up_thickness_mm": unit_read.get("runner_up_thickness_mm"),
             "evidence": unit_read.get("evidence") or {},
             "resolution_evidence": (
                 "walls" if unit_read.get("chosen_walls") and not dimension_read else
                 ("dimensions" if dimension_read else "declared")),
             "dimension_evidence": unit_read.get("dimension_evidence"),
             "confirmed_by_walls": bool(unit_read.get("chosen_walls"))}
    # The header keeps its say: a declared unit the walls confirm is the file's unit, and no
    # geometry reading outranks it. The geometry only decides when the header's unit does not
    # make walls at all.
    declared_qualifies = bool(((unit_read.get("evidence") or {}).get(f"{declared:g}") or {})
                              .get("qualifies"))
    if declared_qualifies:
        implied = None
    # A factor that leaves the drawing smaller than a room is not a reading of a building. The
    # walls can pair a room's two long sides at any factor - on a 7x4 drawing read as inches the
    # pair is 101.6 mm apart, which is a wall thickness a rule that only looks at thickness will
    # accept - and the drawing is then 0.18 m across. Main's rule of 31 December: a reading whose
    # result is not physically possible is refused by name, and the floor is written down here
    # (5 m, the same floor the size table uses) rather than implied.
    _SIZE_FLOOR_M = 5.0
    if implied is not None and read.get("units_assumed"):
        _pts = [q for prim in prims for q in (prim.get("pts") or ())]
        if _pts:
            _w_m = (max(q[0] for q in _pts) - min(q[0] for q in _pts)) * implied / 1000.0
            _h_m = (max(q[1] for q in _pts) - min(q[1] for q in _pts)) * implied / 1000.0
            if max(_w_m, _h_m) < _SIZE_FLOOR_M:
                units["walls_factor_refused"] = {
                    "mm_per_unit": implied,
                    "extent_m": round(max(_w_m, _h_m), 3),
                    "floor_m": _SIZE_FLOOR_M,
                    "reason": (f"the walls chose {implied:g} mm per unit, which makes the whole "
                               f"drawing {max(_w_m, _h_m):.3f} m across - smaller than a room, so "
                               f"that is not a reading of a building"),
                }
                implied = None
    # A file that declares no unit was read at 1 mm per unit only because there was nothing to
    # read it at. Walls that then "choose" that same 1.0 chose no conversion at all - the number
    # is the default, not a measurement - so it is not a decision and it does not outrank the
    # drawing's own size. Main's rule of 31 December: a plausible value in the place of "I do not
    # know" is the defect, and 1.0 here is exactly that value.
    if read.get("units_assumed") and implied is not None and abs(implied - declared) <= 1e-9:
        implied = None
    # Two evidences that disagree do not get settled by picking the nicer one. When the walls
    # measure one factor and the drawing's own size measures another, neither is applied: the
    # page says the unit is unknown and carries both readings, so the disagreement is visible
    # instead of being resolved by precedence nobody can see.
    _walls_qualify = bool(((unit_read.get("evidence") or {}).get(f"{implied:g}") or {})
                          .get("qualifies")) if implied is not None else False
    if read.get("units_assumed") and implied is not None and abs(implied - declared) > 1e-9 and _walls_qualify:
        _size = _geometry_unit_candidates(prims)
        _by_size = _size.get("chosen")
        if _by_size and abs(_by_size - implied) > 1e-9:
            units.update(applied_mm=None, unresolved=True, unit_unknown=True,
                         source="unit_unknown", unit_unresolved_reason="walls_and_size_disagree",
                         walls_chosen_mm=implied, size_chosen_mm=_by_size,
                         geometry_candidates=_size.get("candidates") or [],
                         choice_reason=(f"the walls measure {implied:g} mm per unit and the "
                                        f"drawing's own size measures {_by_size:g} mm per unit; "
                                        f"two readings that disagree are both reported and "
                                        f"neither is applied"))
            implied = None
    if implied is None and unit_read.get("reason") == "two_units_read_the_same_walls":
        units.update(source="ambiguous_units", unresolved=True)
    if implied is None and read.get("units_assumed") and not units["unresolved"]:
        # The header declares nothing and no unit makes walls - which is the case where the old
        # path read the file at 1 mm per unit without saying so. The drawing's own size is asked
        # next, and if it does not answer, the model says the unit is unknown instead of
        # carrying a scale nobody chose.
        geometry = _geometry_unit_candidates(prims)
        units["geometry_evidence"] = geometry.get("evidence") or {}
        units["geometry_candidates"] = geometry.get("candidates") or []
        if geometry.get("chosen"):
            factor = geometry["chosen"] / declared
            prims = _scaled_prims(prims, factor)
            units.update(applied_mm=geometry["chosen"], source="geometry_extents",
                         derived_from_extents=True, choice_reason=geometry["reason"],
                         inferred_unit=geometry.get("unit"),
                         extent_m=geometry.get("extent_m"),
                         longest_line_m=geometry.get("longest_line_m"))
        else:
            units.update(source="unit_unknown", unit_unknown=True,
                         choice_reason=geometry.get("reason"),
                         extent_units=geometry.get("extent_units"),
                         longest_line_units=geometry.get("longest_line_units"))
    if (implied is None and unit_read.get("reason") == "no_unit_makes_walls"
            and unit_read.get("evidence")):
        # Every unit the reader can apply was tried against this drawing's own walls and none of
        # them made walls. A number that was never chosen is not a measurement, so none is
        # applied: the geometry is read and counted in its own units and says so, rather than
        # carrying the header's factor in a coat of arithmetic. The candidates and what each one
        # produced stay in the payload, because "no unit" is only useful next to the evidence.
        candidates = [{"mm_per_unit": float(name), **values}
                      for name, values in sorted((unit_read.get("evidence") or {}).items(),
                                                 key=lambda kv: -float(kv[0]))]
        units.update(applied_mm=None, unresolved=True, unit_unknown=True,
                     source="unit_unknown", unit_unresolved_reason="no_unit_makes_walls",
                     unit_candidates=candidates)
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
    if units.get("unit_unknown"):
        notes.append(
            "the file declares no drawing unit and its own size does not decide one "
            f"({units.get('choice_reason')}): the numbers on this page are in the file's own "
            "units, and the unit is unknown")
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
    # What the sheet says it is, before anything geometric is read off it.
    from .identity import identity as _sheet_identity

    _identity = _sheet_identity(Drawing(path, prims, layers, {}, []))
    # A third witness on the unit, and a free one: the scale the sheet states plus the drawing's
    # own extent give the size of the paper it was printed on. 127.5 units at 1:125 is a sheet
    # 1,020 mm wide if a unit is a metre, and 26 mm wide if it is an inch - and 26 mm is not a
    # sheet. Nothing is assumed here; the arithmetic either lands on a paper size or it does not.
    _scale_text = ((_identity).get("scale") or "")
    _denominator = None
    if ":" in _scale_text:
        try:
            _denominator = float(_scale_text.split(":", 1)[1])
        except ValueError:
            _denominator = None
    # The extents were taken with the declared unit before the unit was resolved. When the
    # resolution disagrees with the declaration they are recomputed here, once, with the factor
    # that is actually applied - a box measured with the wrong factor is the 4.4 km rebar table.
    _stray_reach_m = None
    if units.get("applied_mm") and _emin and _emax:
        _f = float(units["applied_mm"])
        extent_from_header = [round((_emax[0] - _emin[0]) * _f, 1),
                              round((_emax[1] - _emin[1]) * _f, 1)]
        _cx, _cy = (_emin[0] + _emax[0]) / 2.0 * _f, (_emin[1] + _emax[1]) / 2.0 * _f
        # Half the header's width, because the test is a distance from its centre: passing the
        # whole width made the box twice as wide as the drawing's own header said it was.
        _hw = max((_emax[0] - _emin[0]) * _f / 2.0, 1e-9)
        _hh = max((_emax[1] - _emin[1]) * _f / 2.0, 1e-9)
        def _far_d(_p, _cx, _cy, _hw_, _hh_):
            _pts = _p.get("pts") or []
            if not _pts:
                return 0.0
            _qx = max(abs(q[0] - _cx) for q in _pts)
            _qy = max(abs(q[1] - _cy) for q in _pts)
            return round((max(0.0, _qx - _hw_) ** 2 + max(0.0, _qy - _hh_) ** 2) ** 0.5, 1)

        _far, _in = [], []
        for _prim in prims:
            _pts = _prim.get("pts") or []
            if not _pts:
                continue
            _px = sum(_p[0] for _p in _pts) / len(_pts)
            _py = sum(_p[1] for _p in _pts) / len(_pts)
            # Any point outside the box is a stray, not only a primitive whose centre is: a line
            # that reaches 7 km is not part of a 173 m drawing, and calling it part of one because
            # its centre happened to land inside made the drawing's size depend on where a line
            # started.
            outside = any(abs(q[0] - _cx) > _hw or abs(q[1] - _cy) > _hh for q in _pts)
            if outside:
                _far.append(_prim)
            else:
                _in.append(_prim)
        extent_outliers = {
            "count": len(_far), "of_primitives": len(prims),
            "rule": ("a primitive with any point outside the header's own box, in the unit the "
                     "reading resolved"),
            # Each stray is named by handle, type and layer, and its distance is measured from
            # the box's edge rather than its centre: "how far outside the drawing" is a question
            # about the drawing's edge, and 9,471 mm past the centre of a 151 m box is not 9,471 m
            # outside it.
            "furthest": [{"handle": p.get("handle") or "", "type": p.get("type"),
                          "layer": p.get("layer"),
                          "distance_from_header_centre": _far_d(p, _cx, _cy, 0.0, 0.0),
                          "distance_outside_header_box": _far_d(p, _cx, _cy, _hw, _hh)}
                         for p in sorted(_far, key=lambda p: -_far_d(p, _cx, _cy, _hw, _hh))[:5]]}
        if _in:
            _xs = [_p[0] for _prim in _in for _p in (_prim.get("pts") or [])]
            _ys = [_p[1] for _prim in _in for _p in (_prim.get("pts") or [])]
            if _xs and _ys:
                extent_of_the_drawing = [round(max(_xs) - min(_xs), 1),
                                         round(max(_ys) - min(_ys), 1)]
        extent_region_from["drawing"] = (
            f"the bounding box of the {len(_in)} primitives with no point outside the header's "
            f"box, in the resolved unit; {len(_far)} that reach outside it are named in "
            f"extent_outliers")
        _stray_reach_m = (round(max((entry["distance_outside_header_box"]
                                     for entry in extent_outliers["furthest"]), default=0.0)
                                / 1000.0, 3) if extent_outliers and extent_outliers["furthest"]
                          else 0.0)
        extent_region_from["recomputed_with"] = (
            f"factor {units['applied_mm']:g} (the one applied), not the declared {declared:g}")

    # The primitives' box is measured here, after the unit has been applied, because measuring
    # it where the file was parsed gave the box in the file's declared unit and the field name
    # said millimetres: Column.dwg's box read 7,401,297 "mm" and was 7,401,297 inches.
    _gxs = [q[0] for _prim in prims for q in (_prim.get("pts") or ())]
    _gys = [q[1] for _prim in prims for q in (_prim.get("pts") or ())]
    if _gxs and _gys:
        extent_from_geometry = [round(max(_gxs) - min(_gxs), 1), round(max(_gys) - min(_gys), 1)]
    # A building is metres to hundreds of metres, and a small drawing is not a defect: a column
    # detail 4.93 m across is a column detail. What is not a building is a small drawing carrying
    # thousands of segments, or one whose own wall layers carry a hundred lines - the density is
    # the evidence, not the size alone. museum-1 read as inches is 3.13 m across with 51,945 line
    # entities in it: a museum three metres wide, and it was reported as a size. The guard is on
    # the output, so it catches a wrong unit whatever chose it.
    import re as _re_span
    # A box that takes the furthest point measures the furthest point. When the file states no
    # box, the drawing's size is the 1st to 99th percentile of its own points, and how many
    # points that leaves out travels with it: museum-1's furthest primitive is 3,239 m out and
    # the building is not.
    _px = sorted(q[0] for p in prims for q in (p.get("pts") or ()))
    _py = sorted(q[1] for p in prims for q in (p.get("pts") or ()))
    _robust = None
    if len(_px) >= 100 and len(_py) >= 100:
        def _pct(values, frac):
            return values[min(len(values) - 1, max(0, int(round(frac * (len(values) - 1)))))]
        _rx0, _rx1 = _pct(_px, 0.01), _pct(_px, 0.99)
        _ry0, _ry1 = _pct(_py, 0.01), _pct(_py, 0.99)
        _outside = (sum(1 for v in _px if v < _rx0 or v > _rx1)
                    + sum(1 for v in _py if v < _ry0 or v > _ry1))
        _robust = {"box_mm": [round(_rx1 - _rx0, 1), round(_ry1 - _ry0, 1)],
                   "method": "1st to 99th percentile of the drawing's own points",
                   "points": len(_px) + len(_py), "points_outside": _outside,
                   "max_point_mm": round(max(max(_px) - min(_px), max(_py) - min(_py)), 1)}
    _segment_count = sum(max(len(p.get("pts") or ()) - 1, 0) for p in prims
                         if p.get("type") in ("line", "poly"))
    _wall_lines = sum(max(len(p.get("pts") or ()) - 1, 0) for p in prims
                      if p.get("type") in ("line", "poly")
                      and _re_span.search("WALL|WAND|MURO|PAROI", p.get("layer") or "", _re_span.I))
    # Two scales in one file, said by name: a detail block inserted at a different scale, or a
    # title block in one unit and the plan in another. The percentile box holds the scale most of
    # the drawing is at; a furthest point a hundred times beyond it is geometry at another scale.
    _mixed_scale = None
    if _robust and _robust.get("box_mm") and max(_robust["box_mm"]) > 0:
        _ratio = _robust["max_point_mm"] / max(_robust["box_mm"])
        if _ratio >= 100.0:
            _mixed_scale = {
                "ratio": round(_ratio, 1), "box_mm": _robust["box_mm"],
                "furthest_point_mm": _robust["max_point_mm"], "points": _robust["points"],
                "points_outside": _robust["points_outside"],
                "statement": (f"the file holds geometry at two scales: the drawing's box is "
                              f"{max(_robust['box_mm']):,.1f} mm and its furthest point is "
                              f"{_robust['max_point_mm']:,.1f} mm, {_ratio:,.0f} times further; "
                              f"a block inserted at another scale or a title block in another "
                              f"unit, not a stray")}
    # Strays named in their own field, with how far out they are: the guard decides on the box,
    # and a single stray must not decide the fate of a drawing whose box is a building.
    _strays_outside_box = None
    if _robust:
        _strays_outside_box = {
            "count": _robust["points_outside"], "of_points": _robust["points"],
            "furthest_mm": round(_robust["max_point_mm"] - max(_robust["box_mm"]), 1),
            "rule": "points outside the 1st to 99th percentile box, in millimetres"}
    _extent_from_the_header = extent_of_the_drawing is not None
    if extent_of_the_drawing is None and _robust is not None:
        extent_of_the_drawing = _robust["box_mm"]
    _span_candidate = (max(extent_of_the_drawing or extent_from_geometry)
                       if (extent_of_the_drawing or extent_from_geometry) else None)
    _unit_unresolved = None
    if _span_candidate is not None:
        _span_m_candidate = _span_candidate / 1000.0
        _dense = (_segment_count >= 5000 or _wall_lines >= 100)
        if _span_m_candidate < 5.0 and _dense:
            _unit_unresolved = (f"unit_unresolved: the drawing reads {_span_m_candidate:.2f} m "
                                f"across with {_segment_count} line segments in it, which is not "
                                f"a building; the unit it was read in is wrong and so is every "
                                f"distance in the file")
        elif _span_m_candidate > 500.0 and _segment_count >= 1000:
            _unit_unresolved = (f"unit_unresolved: the drawing reads {_span_m_candidate:.1f} m "
                                f"across with {_segment_count} line segments in it, which is not "
                                f"a building; the unit it was read in is wrong and so is every "
                                f"distance in the file")
    meta = {"suffix": path.suffix.lower(), "insunits": read["insunits"],
            "declared_unit": declared_unit, "bbox_in_declared_unit": bbox_in_declared_unit,
            "extent_from_header": extent_from_header, "extent_from_geometry": extent_from_geometry,
            "extent_region_from": extent_region_from, "extent_outliers": extent_outliers,
            # The primitives' box and the drawing's box, as two numbers with two names: 9.4 km
            # and 131 x 151 m are both true and they answer different questions.
            # The unit is in the name: a field called `extent_of_primitives` was read as metres by
            # one consumer and as millimetres by another, and both were reading the same number.
            "extent_of_primitives_mm": extent_from_geometry,
            "extent_of_the_drawing_mm": extent_of_the_drawing,
            # One reference number, in metres, for anything that quotes the drawing's size.
            # Three sizes, because any two of them alone would lie: the drawing's box with strays
            # out, every primitive without excluding anything, and how far the furthest stray
            # reaches. A drawing with a 7 km line is 173 m and also 7 km, and a report that says
            # only one of the two hides the other.
            "span_m": (None if _unit_unresolved else
                       (round(max(extent_of_the_drawing or extent_from_geometry) / 1000.0, 2)
                        if (extent_of_the_drawing or extent_from_geometry) else None)),
            # Not a number and not silence: the reason, and the box that produced it.
            "unit_unresolved": _unit_unresolved,
            "mixed_scale": _mixed_scale,
            "strays_outside_box": _strays_outside_box,
            # Which box the size came from, so a percentile box is never read as the file's own.
            "extent_method": ({"method": "the header's box, strays outside it left out"}
                              if _extent_from_the_header else
                              (_robust or {"method": "every primitive: no header box and too few "
                                                     "points for a percentile box"})),
            "span_m_if_the_unit_were_right": (
                round(max(extent_of_the_drawing or extent_from_geometry) / 1000.0, 2)
                if _unit_unresolved and (extent_of_the_drawing or extent_from_geometry) else None),
            # Where the drawing's size came from: its own header's box, or - when the file states
            # no box - every primitive, because without a box there is nothing to call a stray.
            "span_source": ("the header's box, strays outside it left out"
                            if extent_of_the_drawing else
                            (("the file states a box and no primitive is inside it, so every "
                              "primitive is used and the box measures nothing")
                             if extent_from_header else
                             ("every primitive: the file states no box to measure strays against"
                              if extent_from_geometry else None))),
            "span_all_primitives_m": (round(max(extent_from_geometry) / 1000.0, 2)
                                      if extent_from_geometry else None),
            "stray_reach_m": _stray_reach_m, "strays": (extent_outliers or {}).get("count"),
            "extmin_units": _emin, "extmax_units": _emax,
            # Named, not a number: a reader has to be able to tell "no box" from "a box of 0".
            "header_box": ("none (sentinel %g)" % _sentinel_seen if _sentinel_seen is not None
                           else ("stated" if _emin and _emax else "none (the file states no extent)")),
            "identity": _identity,
            "extent_disagreement": extent_disagreement,
            "plausibility": plausibility,
            "units": "mm", "scale_mm": units["applied_mm"],
            # Declared, effective and the factor between them, as three fields: a file can
            # declare one unit and draw in another, and the absence of a declaration is its own
            # answer rather than a default to metres.
            # Three units, each with its own name, because "effective" was read by two people as
            # two different things: the unit the file declares, the unit the reading resolved from
            # the geometry, and the unit the output is written in. When the resolution fails the
            # declared unit is what gets applied - and that is said in `resolution`, not left to be
            # inferred from a factor.
            "unit": {
                "declared_input_unit": _insunits_name((read.get("unit") or {}).get("declared")),
                "declared_raw": (read.get("unit") or {}).get("declared"),
                # The name of the unit whose factor was APPLIED, not a separate choice: a file
                # declared in metres, resolved as feet and applied at 1000 reported "ft" beside a
                # factor of 1000, and the two said different things in the same record.
                "resolved_input_unit": (_unit_name(units["applied_mm"])
                                        if units.get("applied_mm") is not None else None),
                "resolution_chosen_unit": (units.get("chosen") and _unit_name(units.get("chosen"))
                                           or None),
                "output_unit": "mm",
                "factor_to_mm": (units["applied_mm"] if units.get("applied_mm") is not None
                                 else (read.get("unit") or {}).get("factor_to_mm")),
                "resolution": (
                    f"resolved from the drawing: {units.get('choice_reason')}"
                    if units.get("chosen") else
                    f"unresolved: {units.get('choice_reason') or 'no unit makes walls'}; the "
                    f"declared unit was applied (factor {units['applied_mm']})"),
                "resolution_source": units.get("source"),
                "resolution_evidence": units.get("resolution_evidence"),
                "confirmed_by_walls": units.get("confirmed_by_walls"),
            },
            # Which unit was applied and where it came from: header, walls, or a conflict.
            "units_detail": units,
            # The file's own statement about the system it was drawn in, with who wrote it:
            # `dxf_header` is the drawing, `converter` is dwg2dxf, `absent` is neither.
            "measurement": read.get("measurement"),
            "measurement_source": read.get("measurement_source") or "absent",
            "paper_scale_mm": paper_scale,
            "plot_paper_units": read.get("plot_paper_units"),
            # A sheet drawn in inches is multiplied by 25.4, and that 25.4 is an assumption about
            # the DXF convention rather than a statement in the file. An assumption a reader can
            # see is not one it has to trust.
            "plot_paper_unit_assumed": read.get("plot_paper_unit_assumed"),
            "sha256": read["sha256"],
            # The dimensions, leaders and hatches the parser read, with the number each one
            # measures. They are not building geometry, so they are not in `prims` - but they
            # were read, and until now they were thrown away here: 560 dimensions of a real
            # drawing were counted by the parser and absent from the Drawing, so nothing above
            # could name them, hide their layer, or say what they measured.
            "annotations": read.get("annotations") or [],
            # The shapes those annotations draw, so a page can draw them as their own layer
            # instead of a page of geometry with the dimensions missing.
            "annotation_graphics": read.get("annotation_graphics") or [],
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
            # A drawing bigger than the entity guard is reported here rather than refused in the
            # decoder: the number says how big, and the guard's own limit travels with it.
            "entity_guard": read.get("entity_guard") or {},
            # Every memory number in a report carries the budget it was measured against.

            "unused_block_records": read.get("unused_block_records") or {},
            "hatch": read.get("hatch") or {},
            "layouts": read.get("layouts") or []}
    # The frame is the unit, not the file: a file with two sheets gives two papers, and a file
    # whose frames cannot be told apart says so with the number of candidates it looked at. The
    # meta goes in, not an empty dict: a layout the file declares and draws no frame for is a
    # sheet with no bounds, and the reader can only name it if it is told which layouts exist.
    # The unit travels with it too: a viewport's scale is paper millimetres per model unit.
    from .identity import sheets as _sheet_sheets

    meta["sheets"] = _sheet_sheets(Drawing(path, prims, layers, meta, []), units["applied_mm"])
    _sheets = meta["sheets"]
    implied_sheet = None
    # A file that holds more than one sheet has no file-level paper: the extent covers every sheet
    # and dividing it by one scale gives a size that does not exist. The per-frame answer is in
    # `sheets`, and this field says why it is not answering instead of answering wrongly.
    if (_sheets.get("count") or 0) > 1:
        implied_sheet = {"scale": _scale_text or None, "paper_mm": None,
                         "verdict": f"the file holds {_sheets['count']} sheets; each one's paper "
                                    f"is in `sheets`, and a paper for the whole file is not a "
                                    f"thing that exists"}
    elif _denominator and extent_from_header and units["applied_mm"] is None:
        # No unit was chosen, so there is no sheet size to compute: a paper measured through a
        # factor nobody chose is a paper that does not exist.
        implied_sheet = {"scale": _scale_text or None, "paper_mm": None,
                         "verdict": "no unit was chosen, so the sheet cannot be sized"}
    elif _denominator and extent_from_header:
        _paper = max(extent_from_header) * units["applied_mm"] / _denominator
        if 150.0 <= _paper <= 1300.0:
            _verdict = "a known sheet size"
        elif _paper < 150.0:
            _verdict = "smaller than any sheet: the unit cannot be what the file declares"
        else:
            _verdict = "larger than any sheet: the unit cannot be what the file declares"
        implied_sheet = {"scale": _scale_text, "paper_mm": round(_paper, 1), "verdict": _verdict}
    meta["implied_sheet"] = implied_sheet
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


#: The largest DWG this build converts. The conversion itself is quick; what kills the process is
#: parsing the DXF it produces, and that file is six to eight times the DWG. Measured on 24
#: The largest DWG this build converts, for the same reason: just above the largest measured
#: working. Measured 24 December: 22-2.dwg at 5.2 MB reads (108 walls, 12.7 s); 19-.dwg at 9.6 MB
#: converts to 59 MB of DXF and kills the process. The band between them is untested, and a
#: refusal says which setting raises the limit.
#: A DWG is converted before it is parsed, so its guard is the parsed ceiling divided by the
#: smallest DWG-to-DXF expansion measured (2.3x on 22-2.dwg). One ceiling, two doors.
DWG_MAX_BYTES = limits.MAX_DWG_BYTES


def _from_dwg(path: Path) -> Drawing:
    import os

    # No size ceiling here either. A DWG is converted and then measured: the DXF it becomes is
    # what the reader holds, and the estimate taken on that file decides with both numbers in
    # the message. The ceiling refused 19-.dwg, مشروع فيلا and مشروع قرية سياحية by their size
    # before the converter had run, which is refusing a file for being big rather than for being
    # unreadable here.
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
    # A model carries its own length unit, and this build reads it rather than assuming metres:
    # multiplying by 1000 turned a millimetre model's 20 m segment into 20 km. A unit this build
    # cannot convert is not guessed at - the primitives stay in the file's own units and the
    # model says the unit is unknown, so the counts are read and the measurements are not.
    unit = record.get("length_unit") or {}
    mm_per_unit = unit.get("mm_per_unit")
    scale = float(mm_per_unit) if mm_per_unit else 1.0
    products = [p for p in (record.get("products") or ()) if len(p.get("footprint") or []) >= 3]
    reclassified = _proxy_walls(products)
    for product in products:
        layer = f"IFC/{product.get('type', 'element')}"
        if product.get("guid") in reclassified:
            layer = "IFC/IFCWALL"
        layers.setdefault(layer, {"role": _ifc_role(layer.split("/")[-1])})
        prims.append({"type": "poly", "layer": layer, "handle": product.get("guid") or "",
                      "closed": True,
                      "pts": [(q[0] * scale, q[1] * scale) for q in product["footprint"]]})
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
    if mm_per_unit:
        units_detail = {"unit_unknown": False, "mm_per_unit": scale,
                        "declared": unit.get("source")}
    else:
        units_detail = {"unit_unknown": True, "choice_reason": unit.get("reason")}
        notes.append(
            f"the file's length unit could not be converted ({unit.get('reason')}): the counts "
            "are read and every number on this page is in the file's own units, not millimetres")
    meta = {"suffix": ".ifc", "insunits": 6,
            "units": "mm" if mm_per_unit else "unknown",
            "scale_mm": scale if mm_per_unit else None,
            "units_detail": units_detail,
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
    # The budget goes on the process before the read, not after it: what a drawing will need is
    # the one thing nobody can know in advance, so a read that goes past the budget fails here
    # with the numbers instead of being killed by the kernel with nothing said.
    budget = memory_budget.enforce_or_report(str(file))
    try:
        drawing = None
        if suffix == ".dxf":
            drawing = _from_dxf(file)
        elif suffix in DWG_SUFFIXES:
            drawing = _from_dwg(file)
        elif suffix == ".ifc":
            drawing = _from_ifc(file)
        if drawing is not None:
            # Every memory number in a report carries the budget it was measured against.
            drawing.meta["memory_budget"] = budget
            return drawing
    except MemoryError as error:
        if isinstance(error, memory_budget.MemoryBudgetExceeded):
            raise
        limit = budget.get("limit_mb")
        raise memory_budget.MemoryBudgetExceeded(
            needed_mb=limit or 0.0,
            available_mb=memory_budget.available_mb() or 0.0,
            budget_mb=limit or 0.0,
            where=str(file)) from error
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
                  f"It reads: {', '.join(SUPPORTED_SUFFIXES)}. It also recognises "
                  f"{', '.join(sorted(REFUSED_SUFFIXES))} and refuses them by name, each with its "
                  f"own reason - a picture is pixels and a Revit model's geometry is not "
                  f"published.")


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
    # A PDF carries no unit at all. What makes these numbers millimetres is the scale the caller
    # gave - 1:100 - and that is written beside them as the source, rather than "mm" standing on
    # its own as if the file had said it.
    meta = {"suffix": ".pdf", "insunits": 0, "units": "mm", "scale_mm": 1.0,
            "units_detail": {"unit_unknown": False, "source": "caller_scale",
                             "drawing_scale": scale, "declared_by_file": False},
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
