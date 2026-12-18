# SPDX-License-Identifier: GPL-3.0-or-later
"""Writes a small synthetic project (ASCII DXF files + project.json) with KNOWN, seeded defects.

    python unified_bim/examples/make_sample.py out/sample

The drawings are invented for testing. They are not a real building and not a design.
"""
import json
import sys
from pathlib import Path


class Dxf:
    """ASCII DXF R2000 writer: lines, polylines, text, blocks, inserts.

    The file it writes carries the tables, block records and subclass markers that
    R13+ requires (100 AcDbEntity, 100 AcDbPolyline, ...), so a conformant reader
    other than ours opens it: `ezdxf.readfile` returns it with no audit errors.
    Entity handles are handed out from 0x100 in creation order, and entities inside
    a block carry no handle of their own (the reader names them by their insert),
    which keeps element ids stable across a rewrite of this writer.
    """

    def __init__(self, insunits=4):
        self.insunits = insunits
        self.blocks, self.entities, self._handle = [], [], 0x100
        self._table_handle = 0x40

    def _h(self):
        self._handle += 1
        return f"{self._handle:X}"

    def _t(self):
        self._table_handle += 1
        return f"{self._table_handle:X}"

    @staticmethod
    def _text(value):
        """Text in the file's own codepage (ANSI_1256), with \\U+XXXX for what it lacks.

        R2000 DXF is not UTF-8: it declares $DWGCODEPAGE and the strings are in that
        codepage, or escaped. Writing UTF-8 bytes under an ANSI_1256 header is what
        makes another reader show Arabic as mojibake, so this writer does neither by
        halves: cp1256 where the character exists there, an escape where it does not.
        """
        out = []
        for ch in str(value):
            if ch.isascii():
                out.append(ch)
                continue
            try:
                ch.encode("cp1256")
                out.append(ch)
            except UnicodeEncodeError:
                out.append(f"\\U+{ord(ch):04X}")
        return "".join(out)

    @classmethod
    def _emit(cls, out, pairs):
        for code, value in pairs:
            out += [str(code), cls._text(value)]

    def line(self, layer, a, b):
        self.entities.append([(0, "LINE"), (5, self._h()), (8, layer), (10, a[0]), (20, a[1]), (11, b[0]), (21, b[1])])

    def poly(self, layer, pts, closed=False):
        rec = [(0, "LWPOLYLINE"), (5, self._h()), (8, layer), (90, len(pts)), (70, 1 if closed else 0)]
        for x, y in pts:
            rec += [(10, x), (20, y)]
        self.entities.append(rec)

    def rect(self, layer, x0, y0, x1, y1):
        self.poly(layer, [(x0, y0), (x1, y0), (x1, y1), (x0, y1)], closed=True)

    def circle(self, layer, center, radius):
        self.entities.append([(0, "CIRCLE"), (5, self._h()), (8, layer), (10, center[0]), (20, center[1]),
                              (40, radius)])

    def text(self, layer, at, value, height=150):
        self.entities.append([(0, "TEXT"), (5, self._h()), (8, layer), (10, at[0]), (20, at[1]), (40, height), (1, value)])

    def block(self, name, entities):
        self.blocks.append((name, entities))

    def insert(self, layer, name, at, angle=0.0):
        self.entities.append([(0, "INSERT"), (5, self._h()), (8, layer), (2, name), (10, at[0]), (20, at[1]),
                              (41, 1), (42, 1), (50, angle)])

    # -- entity -> (subclass markers, body) -------------------------------------
    # The body keeps the entity's own group codes; the markers are what R13+ adds.
    @staticmethod
    def _entity(entity, owner):
        kind = entity[0][1]
        body = [pair for pair in entity if pair[0] not in (0,)]
        handle = next((v for c, v in body if c == 5), None)
        body = [(c, v) for c, v in body if c != 5]
        layer = next((v for c, v in body if c == 8), "0")
        rest = [(c, v) for c, v in body if c not in (8,)]
        head = [(0, kind)]
        if handle is not None:
            head += [(5, handle)]
        head += [(330, owner), (100, "AcDbEntity"), (8, layer)]
        if kind == "LINE":
            head += [(100, "AcDbLine")]
        elif kind == "LWPOLYLINE":
            head += [(100, "AcDbPolyline"), (43, 0)]
        elif kind == "TEXT":
            head += [(100, "AcDbText")]
            rest += [(100, "AcDbText")]
        elif kind == "CIRCLE":
            head += [(100, "AcDbCircle")]
        elif kind == "ARC":
            head += [(100, "AcDbCircle")]
            rest = [(c, v) for c, v in rest if c not in (50, 51)]
            head += [(100, "AcDbArc")]
        elif kind == "INSERT":
            head += [(100, "AcDbBlockReference")]
        else:  # anything the writer does not model: keep it readable, marked as a proxy-free entity
            head += [(100, "AcDb" + kind.title())]
        return head + rest

    def save(self, path):
        layers = {"0"}
        for entity in self.entities + [e for _, entities in self.blocks for e in entities]:
            for code, value in entity:
                if code == 8:
                    layers.add(str(value))
        layers = sorted(layers)

        # Handles for everything that is not an entity. Entities keep the 0x100 range.
        h = {name: self._t() for name in ("vport_tbl", "vport", "ltype_tbl", "byblock", "bylayer", "continuous",
                                          "layer_tbl", "style_tbl", "standard", "view_tbl", "ucs_tbl",
                                          "appid_tbl", "appid", "dimstyle_tbl", "dimstyle",
                                          "blockrec_tbl", "model_rec", "paper_rec",
                                          "model_block", "model_end", "paper_block", "paper_end")}
        h.update({f"layer:{name}": self._t() for name in layers})
        h.update({f"block:{name}": self._t() for name, _ in self.blocks})
        h.update({f"blockdef:{name}": self._t() for name, _ in self.blocks})
        h.update({f"blockend:{name}": self._t() for name, _ in self.blocks})

        tables = []
        self._emit(tables, [(0, "TABLE"), (2, "VPORT"), (5, h["vport_tbl"]), (330, 0), (100, "AcDbSymbolTable"), (70, 1)])
        self._emit(tables, [(0, "VPORT"), (5, h["vport"]), (330, h["vport_tbl"]), (100, "AcDbSymbolTableRecord"),
                            (100, "AcDbViewportTableRecord"), (2, "*ACTIVE"), (70, 0),
                            (10, 0), (20, 0), (11, 1), (21, 1), (12, 0), (22, 0), (13, 0), (23, 0),
                            (14, 10), (24, 10), (15, 10), (25, 10), (16, 0), (26, 0), (36, 1), (17, 0), (27, 0),
                            (37, 0), (40, 1000), (41, 1.5), (42, 50), (43, 0), (44, 0), (50, 0), (51, 0),
                            (71, 0), (72, 100), (73, 1), (74, 3), (75, 0), (76, 0), (77, 0), (78, 0)])
        self._emit(tables, [(0, "ENDTAB")])

        self._emit(tables, [(0, "TABLE"), (2, "LTYPE"), (5, h["ltype_tbl"]), (330, 0), (100, "AcDbSymbolTable"), (70, 3)])
        for name, key, desc in (("ByBlock", "byblock", ""), ("ByLayer", "bylayer", ""), ("Continuous", "continuous", "Solid line")):
            self._emit(tables, [(0, "LTYPE"), (5, h[key]), (330, h["ltype_tbl"]), (100, "AcDbSymbolTableRecord"),
                                (100, "AcDbLinetypeTableRecord"), (2, name), (70, 0), (3, desc), (72, 65),
                                (73, 0), (40, 0)])
        self._emit(tables, [(0, "ENDTAB")])

        self._emit(tables, [(0, "TABLE"), (2, "LAYER"), (5, h["layer_tbl"]), (330, 0), (100, "AcDbSymbolTable"),
                            (70, len(layers))])
        for name in layers:
            self._emit(tables, [(0, "LAYER"), (5, h[f"layer:{name}"]), (330, h["layer_tbl"]),
                                (100, "AcDbSymbolTableRecord"), (100, "AcDbLayerTableRecord"), (2, name),
                                (70, 0), (62, 7), (6, "Continuous")])
        self._emit(tables, [(0, "ENDTAB")])

        self._emit(tables, [(0, "TABLE"), (2, "STYLE"), (5, h["style_tbl"]), (330, 0), (100, "AcDbSymbolTable"), (70, 1)])
        self._emit(tables, [(0, "STYLE"), (5, h["standard"]), (330, h["style_tbl"]), (100, "AcDbSymbolTableRecord"),
                            (100, "AcDbTextStyleTableRecord"), (2, "Standard"), (70, 0), (40, 0), (41, 1), (50, 0),
                            (71, 0), (42, 2.5), (3, "txt"), (4, "")])
        self._emit(tables, [(0, "ENDTAB")])

        for table in ("VIEW", "UCS"):
            key = "view_tbl" if table == "VIEW" else "ucs_tbl"
            self._emit(tables, [(0, "TABLE"), (2, table), (5, h[key]), (330, 0), (100, "AcDbSymbolTable"), (70, 0)])
            self._emit(tables, [(0, "ENDTAB")])

        self._emit(tables, [(0, "TABLE"), (2, "APPID"), (5, h["appid_tbl"]), (330, 0), (100, "AcDbSymbolTable"), (70, 1)])
        self._emit(tables, [(0, "APPID"), (5, h["appid"]), (330, h["appid_tbl"]), (100, "AcDbSymbolTableRecord"),
                            (100, "AcDbRegAppTableRecord"), (2, "ACAD"), (70, 0)])
        self._emit(tables, [(0, "ENDTAB")])

        self._emit(tables, [(0, "TABLE"), (2, "DIMSTYLE"), (5, h["dimstyle_tbl"]), (330, 0), (100, "AcDbSymbolTable"),
                            (70, 1), (100, "AcDbDimStyleTable"), (71, 1)])
        self._emit(tables, [(0, "DIMSTYLE"), (105, h["dimstyle"]), (330, h["dimstyle_tbl"]),
                            (100, "AcDbSymbolTableRecord"), (100, "AcDbDimStyleTableRecord"), (2, "Standard"), (70, 0)])
        self._emit(tables, [(0, "ENDTAB")])

        self._emit(tables, [(0, "TABLE"), (2, "BLOCK_RECORD"), (5, h["blockrec_tbl"]), (330, 0),
                            (100, "AcDbSymbolTable"), (70, 2 + len(self.blocks))])
        for name, key in (("*Model_Space", "model_rec"), ("*Paper_Space", "paper_rec")):
            self._emit(tables, [(0, "BLOCK_RECORD"), (5, h[key]), (330, h["blockrec_tbl"]),
                                (100, "AcDbSymbolTableRecord"), (100, "AcDbBlockTableRecord"), (2, name)])
        for name, _ in self.blocks:
            self._emit(tables, [(0, "BLOCK_RECORD"), (5, h[f"block:{name}"]), (330, h["blockrec_tbl"]),
                                (100, "AcDbSymbolTableRecord"), (100, "AcDbBlockTableRecord"), (2, name)])
        self._emit(tables, [(0, "ENDTAB")])

        blocks = []
        self._emit(blocks, [(0, "SECTION"), (2, "BLOCKS")])
        for name, record, begin, end in (("*Model_Space", "model_rec", "model_block", "model_end"),
                                         ("*Paper_Space", "paper_rec", "paper_block", "paper_end")):
            self._emit(blocks, [(0, "BLOCK"), (5, h[begin]), (330, h[record]), (100, "AcDbEntity"), (8, "0"),
                                (100, "AcDbBlockBegin"), (2, name), (70, 0), (10, 0), (20, 0), (30, 0),
                                (3, name), (1, "")])
            self._emit(blocks, [(0, "ENDBLK"), (5, h[end]), (330, h[record]), (100, "AcDbEntity"), (8, "0"),
                                (100, "AcDbBlockEnd")])
        for name, entities in self.blocks:
            self._emit(blocks, [(0, "BLOCK"), (5, h[f"blockdef:{name}"]), (330, h[f"block:{name}"]),
                                (100, "AcDbEntity"), (8, "0"), (100, "AcDbBlockBegin"), (2, name), (70, 0),
                                (10, 0), (20, 0), (30, 0), (3, name), (1, "")])
            for entity in entities:
                self._emit(blocks, self._entity(entity, h[f"block:{name}"]))
            self._emit(blocks, [(0, "ENDBLK"), (5, h[f"blockend:{name}"]), (330, h[f"block:{name}"]),
                                (100, "AcDbEntity"), (8, "0"), (100, "AcDbBlockEnd")])
        self._emit(blocks, [(0, "ENDSEC")])

        entities = []
        self._emit(entities, [(0, "SECTION"), (2, "ENTITIES")])
        for entity in self.entities:
            self._emit(entities, self._entity(entity, h["model_rec"]))
        self._emit(entities, [(0, "ENDSEC")])

        objects = []
        root, group = self._t(), self._t()
        self._emit(objects, [(0, "SECTION"), (2, "OBJECTS")])
        self._emit(objects, [(0, "DICTIONARY"), (5, root), (330, 0), (100, "AcDbDictionary"), (281, 1),
                             (3, "ACAD_GROUP"), (350, group)])
        self._emit(objects, [(0, "DICTIONARY"), (5, group), (330, root), (100, "AcDbDictionary"), (281, 1)])
        self._emit(objects, [(0, "ENDSEC")])

        every = [int(value, 16) for value in (h.values() if isinstance(h, dict) else [])]
        every += [int(e[1][1], 16) for e in self.entities if e[1][0] == 5]
        seed = max(every) + 1

        header = []
        self._emit(header, [(0, "SECTION"), (2, "HEADER"), (9, "$ACADVER"), (1, "AC1015"),
                            (9, "$HANDSEED"), (5, f"{seed:X}"), (9, "$INSUNITS"), (70, self.insunits),
                            (9, "$MEASUREMENT"), (70, 1), (9, "$DWGCODEPAGE"), (3, "ANSI_1256"),
                            (0, "ENDSEC")])

        preamble, endsec, tail = [], [], []
        self._emit(preamble, [(0, "SECTION"), (2, "TABLES")])
        self._emit(endsec, [(0, "ENDSEC")])
        self._emit(tail, [(0, "EOF")])
        out = header + preamble + tables + endsec + blocks + entities + objects + tail
        Path(path).write_text("\n".join(out) + "\n", encoding="cp1256")


DOOR_BLOCK = [[(0, "LINE"), (8, "0"), (10, 0), (20, 0), (11, 900), (21, 0)],
              [(0, "ARC"), (8, "0"), (10, 0), (20, 0), (40, 900), (50, 0), (51, 90)]]
WINDOW_BLOCK = [[(0, "LWPOLYLINE"), (8, "0"), (90, 4), (70, 1), (10, 0), (20, -100), (10, 1200), (20, -100),
                 (10, 1200), (20, 100), (10, 0), (20, 100)]]

COLUMNS = [(0, 0), (6000, 0), (12000, 0), (0, 8000), (6000, 8000), (12000, 8000)]
GRID_X = {"A": 0, "B": 6000, "C": 12000}
GRID_Y = {"1": 0, "2": 8000}


def grids(d):
    for label, x in GRID_X.items():
        d.line("S-GRID", (x, -1500), (x, 9500))
        d.text("S-TEXT", (x, -1800), label)
    for label, y in GRID_Y.items():
        d.line("S-GRID", (-1500, y), (13500, y))
        d.text("S-TEXT", (-1800, y), label)


def arch(path):
    d = Dxf()
    d.block("DOOR900", DOOR_BLOCK)
    d.block("WINDOW1200", WINDOW_BLOCK)
    grids(d)
    # exterior walls, 200 thick, two faces each
    d.line("A-WALL", (-100, -100), (12100, -100)); d.line("A-WALL", (100, 100), (11900, 100))
    d.line("A-WALL", (-100, 8100), (12100, 8100)); d.line("A-WALL", (100, 7900), (11900, 7900))
    d.line("A-WALL", (-100, -100), (-100, 8100)); d.line("A-WALL", (100, 100), (100, 7900))
    d.line("A-WALL", (12100, -100), (12100, 8100)); d.line("A-WALL", (11900, 100), (11900, 7900))
    # interior wall on grid B, 150 thick, with a door gap from y=2000 to y=2900
    for x in (5925, 6075):
        d.line("A-WALL", (x, 100), (x, 2000)); d.line("A-WALL", (x, 2900), (x, 7900))
    d.insert("A-DOOR", "DOOR900", (6000, 2000), 90)
    d.insert("A-GLAZ", "WINDOW1200", (2000, 0))
    d.insert("A-GLAZ", "WINDOW1200", (8000, 0))
    # architectural columns (references). The last one is 150 mm off the structural drawing.
    for x, y in COLUMNS[:-1]:
        d.rect("A-COLS", x - 150, y - 150, x + 150, y + 150)
    d.rect("A-COLS", 12000 - 150, 8000 - 150 + 150, 12000 + 150, 8000 + 150 + 150)
    d.rect("A-AREA", 100, 100, 5925, 7900); d.text("A-TEXT", (2500, 4000), "صالة")
    d.rect("A-AREA", 6075, 100, 11900, 7900); d.text("A-TEXT", (8500, 4000), "غرفة معيشة")
    d.save(path)


def struct_l01(path):
    d = Dxf()
    grids(d)
    for x, y in COLUMNS:
        d.rect("S-COLUMN", x - 150, y - 150, x + 150, y + 150)
    # beam on grid y=4000, drawn as two faces 250 apart, both ends on walls
    d.line("S-BEAM", (0, 3875), (12000, 3875)); d.line("S-BEAM", (0, 4125), (12000, 4125))
    # SEEDED DEFECT: this beam ends in the air at (3000, 7000)
    d.line("S-BEAM", (2875, 4000), (2875, 7000)); d.line("S-BEAM", (3125, 4000), (3125, 7000))
    d.save(path)


def mech_l01(path):
    d = Dxf()
    grids(d)
    d.poly("M-DUCT", [(500, 4000), (11500, 4000)])          # sized by the note below
    d.text("M-TEXT", (2000, 4350), "DUCT 600x400 BOD=+2600")
    d.poly("M-DUCT", [(500, 6000), (11500, 6000)])          # no note: size and level are ASSUMED
    d.poly("P-DRAIN", [(9000, 500), (9000, 7500)])
    d.text("P-TEXT", (9150, 1200), "DN150 CL=+2800")
    d.poly("P-DRAIN", [(5000, 2450), (7000, 2450)])         # crosses the door at 1000 mm
    d.text("P-TEXT", (5000, 2600), "DN50 CL=+1000")
    # SEEDED: a stray line on a layer no rule knows. It must land in the model on X-UNKNOWN-<source>
    # and be named in the ledger, never dropped and never guessed at.
    d.line("MYSTERY-LAYER", (500, 9000), (1500, 9500))
    d.poly("E-TRAY", [(7000, 1000), (11000, 1000)])
    d.text("E-TEXT", (7000, 1150), "300x50 BOT=+1900")      # 1.9 m headroom
    d.save(path)


def struct_l02(path):
    d = Dxf()
    grids(d)
    for x, y in COLUMNS[:-1]:
        d.rect("S-COLUMN", x - 150, y - 150, x + 150, y + 150)
    # SEEDED DEFECT: nothing carries this column on level 1
    d.rect("S-COLUMN", 7000 - 150, 8000 - 150, 7000 + 150, 8000 + 150)
    d.save(path)


def main(folder):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    arch(folder / "arch_L01.dxf")
    struct_l01(folder / "struct_L01.dxf")
    mech_l01(folder / "mech_L01.dxf")
    struct_l02(folder / "struct_L02.dxf")
    project = {
        "name": "مبنى تجريبي",
        "levels": [{"id": "L01", "name": "الدور الأرضي", "elevation": 0, "height": 3200},
                   {"id": "L02", "name": "الدور الأول", "elevation": 3200, "height": 3000}],
        "drawings": [
            {"id": "arch-L01", "file": "arch_L01.dxf", "discipline": "arch", "level": "L01"},
            {"id": "struct-L01", "file": "struct_L01.dxf", "discipline": "struct", "level": "L01"},
            {"id": "mech-L01", "file": "mech_L01.dxf", "discipline": "mech", "level": "L01"},
            {"id": "struct-L02", "file": "struct_L02.dxf", "discipline": "struct", "level": "L02"}],
        "rules": {"min_headroom": 2200}}
    (folder / "project.json").write_text(json.dumps(project, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print("wrote", folder)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "examples/sample")
