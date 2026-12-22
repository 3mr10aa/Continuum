"""Auditable quantity take-off for the Continuum unified model.

Every measured quantity here is produced by one named rule whose calculation
method is written down in :data:`TAKEOFF_RULES`. A quantity is emitted only
when its inputs are present and dimensionally valid; otherwise the element is
reported as a finding. No quantity is filled in, extrapolated or defaulted.

Units are SI: m3 for volume, m2 for area, m for length, kg for mass, nr for
count. Conversion from the model's own unit system happens in
:mod:`continuum_mcp.engineering_platform.cost.model_source`.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence

from ..core.contracts import canonical_digest
from .model_source import Dimensions, ElementSnapshot, ModelView

__all__ = [
    "STEEL_DENSITY_KG_M3",
    "TAKEOFF_RULES",
    "TakeoffRule",
    "MeasuredQuantity",
    "TakeoffFinding",
    "TakeoffResult",
    "ExcavationZone",
    "RebarScheduleEntry",
    "TakeoffOptions",
    "run_takeoff",
    "element_role",
    "rebar_unit_weight_kg_per_m",
]

STEEL_DENSITY_KG_M3 = 7850.0
"""Density of reinforcing steel used by the weight formula (kg/m3)."""

CLASS_ROLES: dict[str, str] = {
    "ifcslab": "slab", "ifcslabstandardcase": "slab", "ifcroof": "slab",
    "ifcbeam": "beam", "ifcbeamstandardcase": "beam",
    "ifccolumn": "column", "ifccolumnstandardcase": "column",
    "ifcwall": "wall", "ifcwallstandardcase": "wall",
    "ifcfooting": "footing", "ifcpadfooting": "footing", "ifcstripfooting": "footing",
    "ifcpile": "pile", "ifcstair": "stair", "ifcstairflight": "stair", "ifcramp": "ramp",
    "ifcopeningelement": "opening", "ifcdoor": "door", "ifcwindow": "window",
    "ifcreinforcingbar": "rebar", "ifcreinforcingmesh": "mesh",
    "ifccovering": "covering", "ifcplate": "plate", "ifcmember": "member",
    "ifcbuildingelementproxy": "proxy", "ifcbuildingstorey": "storey",
}

_ROLE_LABELS_EN = {
    "slab": "Suspended slab", "beam": "Beam", "column": "Column", "wall": "Wall",
    "footing": "Foundation", "pile": "Pile", "stair": "Stair", "ramp": "Ramp",
    "opening": "Opening", "door": "Door", "window": "Window", "rebar": "Reinforcing bar",
    "mesh": "Reinforcing mesh", "covering": "Covering", "plate": "Plate",
    "member": "Member", "proxy": "Element", "storey": "Storey",
}
_ROLE_LABELS_AR = {
    "slab": "بلاطة خرسانية", "beam": "كمرة خرسانية", "column": "عمود خرساني", "wall": "حائط",
    "footing": "أساس", "pile": "خازوق", "stair": "سلم", "ramp": "منحدر",
    "opening": "فتحة", "door": "باب", "window": "شباك", "rebar": "حديد تسليح",
    "mesh": "شبكة تسليح", "covering": "غطاء", "plate": "لوح", "member": "عنصر إنشائي",
    "proxy": "عنصر", "storey": "دور",
}

_CONCRETE_ROLES = ("slab", "beam", "column", "wall", "footing", "pile", "stair", "ramp")


def element_role(element: ElementSnapshot) -> str | None:
    """Structural role from the element's IFC class; ``None`` when unclassified."""
    key = (element.ifc_class or "").strip().lower()
    return CLASS_ROLES.get(key)


@dataclass(frozen=True)
class TakeoffRule:
    """One named measurement rule with its written calculation method."""

    id: str
    category: str
    roles: tuple[str, ...]
    unit: str
    method_en: str
    method_ar: str

    def applies_to(self, role: str | None) -> bool:
        return role is not None and role in self.roles


TAKEOFF_RULES: tuple[TakeoffRule, ...] = (
    TakeoffRule("CONC-VOL-01", "concrete", _CONCRETE_ROLES, "m3",
                "Concrete volume = kernel BREP volume, else Net/GrossVolume, else L x W x H, else area x thickness.",
                "حجم الخرسانة = حجم الجسم من نواة الهندسة، وإلا صافي/إجمالي الحجم، وإلا الطول × العرض × الارتفاع، وإلا المساحة × السمك."),
    TakeoffRule("FORM-BEAM-01", "formwork", ("beam",), "m2",
                "Beam formwork = soffit (L x W) + two sides (2 x L x (D - top deduction)).",
                "شدة الكمرة = القاع (الطول × العرض) + الوجهان (2 × الطول × (العمق - خصم أعلى الكمرة))."),
    TakeoffRule("FORM-COL-01", "formwork", ("column",), "m2",
                "Column formwork = 2 x (a + b) x clear height.",
                "شدة العمود = 2 × (أ + ب) × الارتفاع الصافي."),
    TakeoffRule("FORM-SLAB-01", "formwork", ("slab",), "m2",
                "Slab formwork = soffit area (net area, else L x W).",
                "شدة البلاطة = مساحة القاع (الصافي، وإلا الطول × العرض)."),
    TakeoffRule("FORM-WALL-01", "formwork", ("wall",), "m2",
                "Wall formwork = faces x net area, net area = gross face area - openings.",
                "شدة الحائط = عدد الأوجه × المساحة الصافية، والصافي = المساحة الإجمالية - الفتحات."),
    TakeoffRule("FORM-FOOT-01", "formwork", ("footing",), "m2",
                "Foundation formwork = perimeter x depth = 2 x (L + W) x D.",
                "شدة الأساس = المحيط × العمق = 2 × (الطول + العرض) × العمق."),
    TakeoffRule("REBAR-KG-01", "reinforcement", ("rebar",), "kg",
                "Bar weight = count x length x (pi/4 x d^2) x 7850 kg/m3 x (1 + lap ratio).",
                "وزن الحديد = العدد × الطول × (ط/4 × القطر²) × 7850 كجم/م³ × (1 + نسبة الوصلات)."),
    TakeoffRule("MASONRY-M2-01", "masonry", ("wall",), "m2",
                "Masonry net area = gross face area - sum of hosted opening areas.",
                "مساحة المباني الصافية = مساحة الوجه الإجمالية - مجموع مساحات الفتحات المستضافة."),
    TakeoffRule("INSUL-M2-01", "insulation", ("slab", "wall", "covering", "beam", "footing"), "m2",
                "Insulation area = the insulated face area of the element; volume = area x layer thickness.",
                "مساحة العزل = مساحة الوجه المعزول للعنصر؛ والحجم = المساحة × سمك الطبقة."),
    TakeoffRule("EXCAV-M3-01", "earthworks", (), "m3",
                "Excavation volume = frustum with working space and side slopes: V = d/3 x (Ab + At + sqrt(Ab x At)).",
                "حجم الحفر = هرم ناقص مع مساحة عمل وميول جانبية: V = العمق/3 × (مساحة القاع + مساحة السطح + جذر حاصل ضربهما)."),
    TakeoffRule("BACKFILL-M3-01", "earthworks", (), "m3",
                "Backfill = excavation - concrete poured in the pit - bedding volume.",
                "الردم = الحفر - حجم الخرسانة المصبوبة في الحفرة - حجم فرشة النظافة."),
    TakeoffRule("OPEN-NR-01", "openings", ("door", "window"), "nr",
                "Count of door and window elements; area from W x H when both are present.",
                "عدّ الأبواب والشبابيك؛ والمساحة من العرض × الارتفاع عند توفر الاثنين."),
)

_RULE_INDEX = {rule.id: rule for rule in TAKEOFF_RULES}


@dataclass(frozen=True)
class MeasuredQuantity:
    item_key: str
    category: str
    rule_id: str
    description_en: str
    description_ar: str
    unit: str
    value: float
    element_id: str
    element_class: str
    storey: str | None
    formula: str
    inputs: Mapping[str, float]
    evidence: tuple[str, ...]
    derivation_digest: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "item_key": self.item_key, "category": self.category, "rule_id": self.rule_id,
            "description_en": self.description_en, "description_ar": self.description_ar,
            "unit": self.unit, "value": self.value, "element_id": self.element_id,
            "element_class": self.element_class, "storey": self.storey, "formula": self.formula,
            "inputs": dict(self.inputs), "evidence": list(self.evidence),
            "derivation_digest": self.derivation_digest,
        }


@dataclass(frozen=True)
class TakeoffFinding:
    code: str
    element_id: str
    message: str
    detail: Mapping[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {"code": self.code, "element_id": self.element_id, "message": self.message,
                "detail": dict(self.detail)}


@dataclass(frozen=True)
class ExcavationZone:
    """A pit defined by its plan dimensions, not by model geometry."""

    id: str
    length_m: float
    width_m: float
    depth_m: float
    count: int = 1
    working_space_m: float = 0.0
    side_slope_hv: float = 0.0
    bedding_thickness_m: float = 0.0
    concrete_element_ids: tuple[str, ...] = ()
    soil_type: str = "unspecified"
    source_ref: str = ""

    def __post_init__(self):
        if not self.id or not self.id.strip():
            raise ValueError("excavation zone requires an id")
        for name in ("length_m", "width_m", "depth_m"):
            value = getattr(self, name)
            if not isinstance(value, (int, float)) or not math.isfinite(float(value)) or value <= 0:
                raise ValueError(f"excavation zone {self.id}: {name} must be a positive finite number")
        if self.count < 1:
            raise ValueError("excavation zone count must be at least 1")
        if self.working_space_m < 0 or self.side_slope_hv < 0 or self.bedding_thickness_m < 0:
            raise ValueError("excavation working space, side slope and bedding cannot be negative")


@dataclass(frozen=True)
class RebarScheduleEntry:
    """An engineer-supplied bar group for one concrete element."""

    element_id: str
    diameter_mm: float
    count: int
    length_m: float
    mark: str = ""
    lap_ratio: float = 0.0
    grade: str = ""
    source_ref: str = ""

    def __post_init__(self):
        if not self.element_id.strip():
            raise ValueError("rebar schedule entry requires an element id")
        if self.diameter_mm <= 0 or not math.isfinite(self.diameter_mm):
            raise ValueError("rebar diameter must be positive and finite")
        if self.count < 1:
            raise ValueError("rebar count must be at least 1")
        if self.length_m <= 0 or not math.isfinite(self.length_m):
            raise ValueError("rebar length must be positive and finite")
        if not 0 <= self.lap_ratio < 1:
            raise ValueError("rebar lap ratio must be in [0, 1)")


@dataclass(frozen=True)
class TakeoffOptions:
    beam_top_deduction_m: float = 0.0
    column_top_deduction_m: float = 0.0
    wall_formwork_faces: int = 2
    insulation_faces: int = 1
    block_length_m: float = 0.0
    block_height_m: float = 0.0
    opening_area_overrides: Mapping[str, float] = field(default_factory=dict)
    include_roles: tuple[str, ...] = ()
    """When non-empty, only these structural roles are measured."""


@dataclass(frozen=True)
class TakeoffResult:
    quantities: tuple[MeasuredQuantity, ...]
    findings: tuple[TakeoffFinding, ...]
    item_totals: Mapping[str, dict[str, Any]]
    rule_book: tuple[TakeoffRule, ...]
    model_digest: str
    project_id: str
    coverage: Mapping[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {
            "project_id": self.project_id, "model_digest": self.model_digest,
            "quantities": [q.as_dict() for q in self.quantities],
            "findings": [f.as_dict() for f in self.findings],
            "item_totals": {k: dict(v) for k, v in self.item_totals.items()},
            "rule_book": [{"id": r.id, "category": r.category, "unit": r.unit,
                           "method_en": r.method_en, "method_ar": r.method_ar} for r in self.rule_book],
            "coverage": dict(self.coverage),
        }


def rebar_unit_weight_kg_per_m(diameter_mm: float, density_kg_m3: float = STEEL_DENSITY_KG_M3) -> float:
    """Theoretical bar mass per metre: pi/4 x d^2 x density."""
    if diameter_mm <= 0 or not math.isfinite(diameter_mm):
        raise ValueError("bar diameter must be positive and finite")
    area_m2 = math.pi / 4.0 * (diameter_mm / 1000.0) ** 2
    return area_m2 * density_kg_m3


def _fmt(value: float) -> str:
    return f"{value:.4f}".rstrip("0").rstrip(".") if value != int(value) else f"{value:.1f}"


class _Builder:
    """Accumulates quantities and findings for one take-off run."""

    def __init__(self, model: ModelView):
        self.model = model
        self.quantities: list[MeasuredQuantity] = []
        self.findings: list[TakeoffFinding] = []

    def add(self, *, rule_id: str, element: ElementSnapshot, category: str, item_key: str,
            description_en: str, description_ar: str, unit: str, value: float,
            formula: str, inputs: Mapping[str, float], evidence: Iterable[str]) -> None:
        rule = _RULE_INDEX[rule_id]
        if rule.unit != unit:
            raise RuntimeError(f"rule {rule_id} declares unit {rule.unit} but produced {unit}")
        if not math.isfinite(value):
            self.find(f"QUANTITY_NOT_FINITE:{rule_id}", element.element_id, "Measured quantity is not finite.")
            return
        payload = {"item_key": item_key, "rule_id": rule_id, "element_id": element.element_id,
                   "value": value, "unit": unit, "formula": formula, "inputs": dict(inputs)}
        self.quantities.append(MeasuredQuantity(
            item_key=item_key, category=category, rule_id=rule_id,
            description_en=description_en, description_ar=description_ar, unit=unit, value=value,
            element_id=element.element_id, element_class=element.ifc_class,
            storey=element.storey_name, formula=formula, inputs=dict(inputs),
            evidence=tuple(sorted(set(evidence))), derivation_digest=canonical_digest(payload)))

    def find(self, code: str, element_id: str, message: str, **detail: Any) -> None:
        self.findings.append(TakeoffFinding(code, element_id, message, detail))


def _evidence(element: ElementSnapshot, extra: Iterable[str] = ()) -> list[str]:
    evidence = list(element.source_refs)
    evidence.extend(extra)
    return evidence


def _require_positive(builder: _Builder, element: ElementSnapshot, name: str, value: float | None) -> bool:
    if value is None:
        builder.find("DIMENSION_MISSING", element.element_id, f"{name} is required for this measurement.")
        return False
    if value <= 0:
        builder.find("DIMENSION_NOT_POSITIVE", element.element_id, f"{name} must be positive.",
                     value=value)
        return False
    return True


def _concrete(builder: _Builder, element: ElementSnapshot, options: TakeoffOptions) -> None:
    grade = element.concrete_grade
    if grade is None:
        builder.find("CONCRETE_GRADE_MISSING", element.element_id,
                     "No concrete material or grade is declared on the element; concrete volume is not stated.")
        return
    dims = element.dimensions
    role = element_role(element) or "proxy"
    label_en = _ROLE_LABELS_EN.get(role, "Element")
    label_ar = _ROLE_LABELS_AR.get(role, "عنصر")
    evidence = _evidence(element)
    volume: float | None = None
    formula = ""
    if element.geometry is not None and element.geometry.volume_m3 is not None:
        volume = element.geometry.volume_m3
        formula = f"V = BREP volume = {_fmt(volume)} m3 ({element.geometry.computed_by})"
        evidence.append(element.geometry.evidence_ref or "geometry-kernel")
    elif role == "wall":
        if element.material_by_category("masonry", "block", "brick", "masonry_unit"):
            return  # masonry walls are not formed
        net = _wall_net_area(builder, element, options)
        if net is None:
            return
        net_area, net_formula, net_evidence = net
        thickness = dims.thickness_m
        if thickness is None and dims.width_m is not None:
            thickness = dims.width_m
        if not _require_positive(builder, element, "Thickness", thickness):
            return
        volume = net_area * thickness
        formula = f"V = A_net x t = {_fmt(net_area)} x {_fmt(thickness)} = {_fmt(volume)} m3 ({net_formula})"
        evidence.extend(net_evidence)
        evidence.append("dimensions:Thickness")
    elif dims.net_volume_m3 is not None or dims.gross_volume_m3 is not None:
        volume = dims.net_volume_m3 if dims.net_volume_m3 is not None else dims.gross_volume_m3
        key = dims.provenance.get("net_volume_m3") or dims.provenance.get("gross_volume_m3")
        formula = f"V = {key} = {_fmt(volume)} m3"
        evidence.append(key)
    elif role == "column" and dims.width_m is not None and dims.depth_m is not None and dims.height_m is not None:
        volume = dims.width_m * dims.depth_m * dims.height_m
        formula = (f"V = a x b x H = {_fmt(dims.width_m)} x {_fmt(dims.depth_m)} x "
                   f"{_fmt(dims.height_m)} = {_fmt(volume)} m3")
        evidence.append("dimensions:Width,Depth,Height")
    elif role == "slab" and dims.area_m2 is not None and dims.thickness_m is not None:
        volume = dims.area_m2 * dims.thickness_m
        formula = f"V = A x t = {_fmt(dims.area_m2)} x {_fmt(dims.thickness_m)} = {_fmt(volume)} m3"
        evidence.append("dimensions:Area,Thickness")
    elif role == "slab" and dims.length_m is not None and dims.width_m is not None and dims.thickness_m is not None:
        volume = dims.length_m * dims.width_m * dims.thickness_m
        formula = (f"V = L x W x t = {_fmt(dims.length_m)} x {_fmt(dims.width_m)} x "
                   f"{_fmt(dims.thickness_m)} = {_fmt(volume)} m3")
        evidence.append("dimensions:Length,Width,Thickness")
    elif dims.length_m is not None and dims.width_m is not None and (dims.depth_m is not None or dims.height_m is not None):
        third = dims.depth_m if dims.depth_m is not None else dims.height_m
        third_name = "D" if dims.depth_m is not None else "H"
        volume = dims.length_m * dims.width_m * third
        formula = f"V = L x W x {third_name} = {_fmt(dims.length_m)} x {_fmt(dims.width_m)} x {_fmt(third)} = {_fmt(volume)} m3"
        evidence.append("dimensions:Length,Width," + ("Depth" if third_name == "D" else "Height"))
    elif dims.area_m2 is not None and dims.thickness_m is not None:
        volume = dims.area_m2 * dims.thickness_m
        formula = f"V = area x t = {_fmt(dims.area_m2)} x {_fmt(dims.thickness_m)} = {_fmt(volume)} m3"
        evidence.append("dimensions:Area,Thickness")
    if volume is None:
        builder.find("CONCRETE_DIMENSIONS_MISSING", element.element_id,
                     "No volume, plan dimensions or area+thickness are available for the concrete element.")
        return
    if volume <= 0:
        builder.find("CONCRETE_VOLUME_NOT_POSITIVE", element.element_id, "Computed concrete volume is not positive.",
                     volume=volume)
        return
    item_key = f"CONC|{role}|{grade}"
    builder.add(rule_id="CONC-VOL-01", element=element, category="concrete", item_key=item_key,
                description_en=f"Concrete {grade}, {label_en.lower()}", description_ar=f"خرسانة {grade} - {label_ar}",
                unit="m3", value=volume, formula=formula,
                inputs={"volume_m3": volume}, evidence=evidence)


def _opening_area(builder: _Builder, opening: ElementSnapshot, options: TakeoffOptions) -> float | None:
    override = options.opening_area_overrides.get(opening.element_id)
    if override is not None:
        if override <= 0:
            builder.find("OPENING_AREA_NOT_POSITIVE", opening.element_id, "Opening area override must be positive.")
            return None
        return float(override)
    if opening.dimensions.area_m2 is not None:
        return opening.dimensions.area_m2
    width, height = opening.dimensions.width_m, opening.dimensions.height_m
    if width is not None and height is not None and width > 0 and height > 0:
        return width * height
    builder.find("OPENING_AREA_UNKNOWN", opening.element_id,
                 "Hosted opening has no area and no width x height; the host quantity is not stated to avoid overstating it.")
    return None


def _hosted_opening_area(builder: _Builder, element: ElementSnapshot, options: TakeoffOptions) -> float | None:
    openings = builder.model.hosted_openings(element.element_id)
    if not openings:
        return 0.0
    total = 0.0
    for opening in openings:
        area = _opening_area(builder, opening, options)
        if area is None:
            return None
        total += area
    return total


def _wall_net_area(builder: _Builder, element: ElementSnapshot, options: TakeoffOptions) -> tuple[float, str, list[str]] | None:
    """Net wall face area.

    ``NetArea`` from the model is already the net area and is used as it stands.
    Otherwise the gross face area is reduced by the hosted openings, and a wall
    whose opening areas are unknown is not measured at all.
    """
    dims = element.dimensions
    if dims.net_area_m2 is not None:
        return (dims.net_area_m2,
                f"A_net = {dims.provenance.get('net_area_m2')} = {_fmt(dims.net_area_m2)} m2",
                [dims.provenance.get("net_area_m2", "property:NetArea")])
    openings = _hosted_opening_area(builder, element, options)
    if openings is None:
        return None
    if dims.gross_area_m2 is not None:
        net = dims.gross_area_m2 - openings
        if net <= 0:
            builder.find("WALL_NET_AREA_NOT_POSITIVE", element.element_id,
                         "Openings remove the whole wall area; net area is not positive.", net_area=net)
            return None
        return (net, f"A_net = A_gross - A_openings = {_fmt(dims.gross_area_m2)} - {_fmt(openings)} = {_fmt(net)} m2",
                ["property:GrossArea", "hosted openings"])
    if dims.length_m is None or dims.height_m is None:
        builder.find("WALL_DIMENSIONS_MISSING", element.element_id,
                     "Wall needs NetArea, GrossArea or length and height to be measured.")
        return None
    gross = dims.length_m * dims.height_m
    net = gross - openings
    if net <= 0:
        builder.find("WALL_NET_AREA_NOT_POSITIVE", element.element_id,
                     "Openings remove the whole wall area; net area is not positive.", net_area=net)
        return None
    formula = (f"A_net = L x H - A_openings = {_fmt(dims.length_m)} x {_fmt(dims.height_m)} - "
               f"{_fmt(openings)} = {_fmt(net)} m2")
    return net, formula, ["dimensions:Length,Height", "hosted openings"]


def _formwork(builder: _Builder, element: ElementSnapshot, options: TakeoffOptions) -> None:
    role = element_role(element)
    dims = element.dimensions
    evidence = _evidence(element)
    if role == "beam":
        if not _require_positive(builder, element, "Length", dims.length_m):
            return
        if not _require_positive(builder, element, "Width", dims.width_m):
            return
        if not _require_positive(builder, element, "Depth", dims.depth_m):
            return
        if dims.depth_m <= options.beam_top_deduction_m:
            builder.find("BEAM_DEPTH_AFTER_DEDUCTION_NOT_POSITIVE", element.element_id,
                         "Beam depth is not greater than the top deduction.", depth=dims.depth_m,
                         deduction=options.beam_top_deduction_m)
            return
        soffit = dims.length_m * dims.width_m
        sides = 2 * dims.length_m * (dims.depth_m - options.beam_top_deduction_m)
        area = soffit + sides
        formula = (f"A = L x W + 2 x L x (D - {_fmt(options.beam_top_deduction_m)}) = "
                   f"{_fmt(dims.length_m)} x {_fmt(dims.width_m)} + 2 x {_fmt(dims.length_m)} x "
                   f"{_fmt(dims.depth_m - options.beam_top_deduction_m)} = {_fmt(area)} m2")
        evidence.append("dimensions:Length,Width,Depth")
    elif role == "column":
        if not _require_positive(builder, element, "Width", dims.width_m):
            return
        second = dims.depth_m if dims.depth_m is not None else dims.length_m
        if not _require_positive(builder, element, "Depth/Length", second):
            return
        if not _require_positive(builder, element, "Height", dims.height_m):
            return
        clear = dims.height_m - options.column_top_deduction_m
        if clear <= 0:
            builder.find("COLUMN_HEIGHT_AFTER_DEDUCTION_NOT_POSITIVE", element.element_id,
                         "Column height is not greater than the top deduction.", height=dims.height_m)
            return
        area = 2 * (dims.width_m + second) * clear
        formula = (f"A = 2 x (a + b) x (H - {_fmt(options.column_top_deduction_m)}) = 2 x "
                   f"({_fmt(dims.width_m)} + {_fmt(second)}) x {_fmt(clear)} = {_fmt(area)} m2")
        evidence.append("dimensions:Width,Depth,Height")
    elif role == "slab":
        area = dims.area_m2
        if area is None and dims.length_m is not None and dims.width_m is not None:
            area = dims.length_m * dims.width_m
            formula = f"A = L x W = {_fmt(dims.length_m)} x {_fmt(dims.width_m)} = {_fmt(area)} m2"
            evidence.append("dimensions:Length,Width")
        elif area is not None:
            formula = f"A = soffit area = {_fmt(area)} m2"
            evidence.append("dimensions:Area")
        else:
            builder.find("SLAB_AREA_MISSING", element.element_id, "Slab has no area and no plan dimensions.")
            return
        if area <= 0:
            builder.find("SLAB_AREA_NOT_POSITIVE", element.element_id, "Slab area is not positive.")
            return
    elif role == "wall":
        if element.material_by_category("masonry", "block", "brick", "masonry_unit"):
            return  # masonry walls are not formed
        net = _wall_net_area(builder, element, options)
        if net is None:
            return
        net_area, net_formula, net_evidence = net
        area = options.wall_formwork_faces * net_area
        formula = f"A = {options.wall_formwork_faces} x A_net = {options.wall_formwork_faces} x {_fmt(net_area)} = {_fmt(area)} m2 ({net_formula})"
        evidence.extend(net_evidence)
    elif role == "footing":
        if not _require_positive(builder, element, "Length", dims.length_m):
            return
        if not _require_positive(builder, element, "Width", dims.width_m):
            return
        if not _require_positive(builder, element, "Depth", dims.depth_m):
            return
        area = 2 * (dims.length_m + dims.width_m) * dims.depth_m
        formula = (f"A = 2 x (L + W) x D = 2 x ({_fmt(dims.length_m)} + {_fmt(dims.width_m)}) x "
                   f"{_fmt(dims.depth_m)} = {_fmt(area)} m2")
        evidence.append("dimensions:Length,Width,Depth")
    else:
        return
    rule_id = {"beam": "FORM-BEAM-01", "column": "FORM-COL-01", "slab": "FORM-SLAB-01",
               "wall": "FORM-WALL-01", "footing": "FORM-FOOT-01"}[role]
    builder.add(rule_id=rule_id, element=element, category="formwork", item_key=f"FORM|{role}",
                description_en=f"Formwork to {_ROLE_LABELS_EN[role].lower()}",
                description_ar=f"شدة خشبية - {_ROLE_LABELS_AR[role]}",
                unit="m2", value=area, formula=formula, inputs={"area_m2": area}, evidence=evidence)


def _reinforcement(builder: _Builder, element: ElementSnapshot, schedules: Mapping[str, Sequence[RebarScheduleEntry]],
                   options: TakeoffOptions) -> None:
    entries: list[tuple[float, int, float, float, str, str]] = []
    # 1. Bar elements carried by the model itself (IfcReinforcingBar).
    if element_role(element) == "rebar":
        diameter_m = element.number("NominalDiameter")
        count_value = element.number("BarCount")
        if count_value is None:
            count_value = element.number("NumberOfBars")
        length_m = element.number("BarLength")
        if length_m is None:
            length_m = element.dimensions.length_m
        if diameter_m is None or count_value is None or length_m is None:
            builder.find("REBAR_INPUTS_MISSING", element.element_id,
                         "Reinforcing bar needs NominalDiameter, BarCount and BarLength.")
            return
        diameter_mm = diameter_m * 1000.0
        if not 4.0 <= diameter_mm <= 60.0:
            builder.find("REBAR_DIAMETER_OUT_OF_RANGE", element.element_id,
                         "Nominal diameter is outside the 4-60 mm range after unit conversion.",
                         diameter_mm=diameter_mm)
            return
        if count_value != int(count_value) or count_value < 1:
            builder.find("REBAR_COUNT_INVALID", element.element_id, "Bar count must be a positive integer.",
                         count=count_value)
            return
        entries.append((diameter_mm, int(count_value), length_m, 0.0,
                        element.steel_grade or "unspecified", element.element_id))
    # 2. Engineer-supplied schedule for this element.
    for entry in schedules.get(element.element_id, ()):
        entries.append((entry.diameter_mm, entry.count, entry.length_m, entry.lap_ratio,
                        entry.grade or element.steel_grade or "unspecified", entry.element_id))
    if not entries:
        return
    for diameter_mm, count, length_m, lap_ratio, grade, element_id in entries:
        if length_m <= 0 or count <= 0 or diameter_mm <= 0:
            builder.find("REBAR_INPUTS_INVALID", element_id, "Rebar count, diameter and length must be positive.")
            continue
        unit_weight = rebar_unit_weight_kg_per_m(diameter_mm)
        weight = count * length_m * unit_weight * (1.0 + lap_ratio)
        declared = element.number("SteelWeight")
        if declared is not None and declared > 0 and abs(declared - weight) > max(1e-6, weight * 0.01):
            builder.find("REBAR_DECLARED_WEIGHT_DIFFERS", element_id,
                         "Declared SteelWeight differs from the computed weight by more than 1%.",
                         declared_kg=declared, computed_kg=weight)
        diameter_label = f"{diameter_mm:g}"
        formula = (f"W = n x L x (pi/4 x d^2) x 7850 x (1 + laps) = {count} x {_fmt(length_m)} x "
                   f"({math.pi / 4:.6f} x {_fmt(diameter_mm / 1000.0)}^2) x 7850 x "
                   f"{1.0 + lap_ratio:.3f} = {_fmt(weight)} kg")
        evidence = _evidence(element)
        if element_id != element.element_id:
            evidence.append(f"rebar-schedule:{element_id}")
        builder.add(rule_id="REBAR-KG-01", element=element, category="reinforcement",
                    item_key=f"REBAR|D{diameter_label}|{grade}",
                    description_en=f"High yield reinforcement, {grade}, diameter {diameter_label} mm",
                    description_ar=f"حديد تسليح عالي المقاومة {grade} - قطر {diameter_label} مم",
                    unit="kg", value=weight, formula=formula,
                    inputs={"count": float(count), "length_m": length_m, "diameter_mm": diameter_mm,
                            "unit_weight_kg_per_m": unit_weight, "lap_ratio": lap_ratio},
                    evidence=evidence)


def _masonry(builder: _Builder, element: ElementSnapshot, options: TakeoffOptions) -> None:
    layer = element.material_by_category("masonry", "block", "brick", "masonry_unit")
    if layer is None:
        return
    net = _wall_net_area(builder, element, options)
    if net is None:
        return
    net_area, formula, evidence_extra = net
    thickness = element.dimensions.thickness_m
    if thickness is None:
        builder.find("MASONRY_THICKNESS_MISSING", element.element_id,
                     "Masonry wall has no thickness; wall area is measured but the thickness is not stated.")
    description_en = f"Masonry wall, {layer.name}" + (f", {int(round(thickness * 1000))} mm" if thickness else "")
    description_ar = f"حوائط مباني {layer.name}" + (f" - سمك {int(round(thickness * 1000))} مم" if thickness else "")
    builder.add(rule_id="MASONRY-M2-01", element=element, category="masonry",
                item_key=f"MASONRY|{layer.name}|{int(round((thickness or 0) * 1000))}",
                description_en=description_en, description_ar=description_ar, unit="m2",
                value=net_area, formula=formula, inputs={"net_area_m2": net_area},
                evidence=_evidence(element, evidence_extra))


def _insulation(builder: _Builder, element: ElementSnapshot, options: TakeoffOptions) -> None:
    layers = [layer for layer in element.materials if layer.is_insulation]
    if not layers:
        return
    dims = element.dimensions
    role = element_role(element)
    evidence = _evidence(element)
    if role in ("slab", "footing"):
        area = element.geometry.footprint_area_m2 if element.geometry and element.geometry.footprint_area_m2 else dims.area_m2
        if area is None and dims.length_m is not None and dims.width_m is not None:
            area = dims.length_m * dims.width_m
        basis = "plan area"
    elif role == "wall":
        if element.material_by_category("masonry", "block", "brick", "masonry_unit"):
            return  # masonry walls are not formed
        net = _wall_net_area(builder, element, options)
        if net is None:
            return
        area = net[0] * options.insulation_faces
        basis = "net wall face area"
        evidence.extend(net[2])
    elif role in ("beam", "column"):
        perimeter_source = element.geometry.total_surface_area_m2 if element.geometry else None
        if perimeter_source is None:
            builder.find("INSULATION_AREA_BASIS_MISSING", element.element_id,
                         "Insulation on a linear element needs a classified surface area; none is available.")
            return
        area = perimeter_source
        basis = "kernel total surface area"
    else:
        area = dims.area_m2
        if area is None and dims.length_m is not None and dims.width_m is not None:
            area = dims.length_m * dims.width_m
        if area is None and element.geometry is not None:
            area = element.geometry.footprint_area_m2
        basis = "element area"
    if area is None or area <= 0:
        builder.find("INSULATION_AREA_MISSING", element.element_id, "Insulated element has no usable area.")
        return
    for layer in layers:
        if layer.thickness_m is None:
            builder.find("INSULATION_THICKNESS_MISSING", element.element_id,
                         f"Insulation layer {layer.name!r} has no thickness.")
            continue
        volume = area * layer.thickness_m
        formula = (f"A = {basis} = {_fmt(area)} m2; V = A x t = {_fmt(area)} x "
                   f"{_fmt(layer.thickness_m)} = {_fmt(volume)} m3")
        builder.add(rule_id="INSUL-M2-01", element=element, category="insulation",
                    item_key=f"INSUL|{layer.name}|{int(round(layer.thickness_m * 1000))}",
                    description_en=f"Insulation, {layer.name}, {int(round(layer.thickness_m * 1000))} mm",
                    description_ar=f"عزل {layer.name} - سمك {int(round(layer.thickness_m * 1000))} مم",
                    unit="m2", value=area, formula=formula,
                    inputs={"area_m2": area, "thickness_m": layer.thickness_m, "volume_m3": volume},
                    evidence=evidence)


def _openings(builder: _Builder, element: ElementSnapshot) -> None:
    role = element_role(element)
    if role not in ("door", "window"):
        return
    dims = element.dimensions
    area = dims.area_m2
    if area is None and dims.width_m is not None and dims.height_m is not None:
        area = dims.width_m * dims.height_m
    item_key = f"OPEN|{role}|{element.type_name or element.ifc_class}"
    formula = f"A = W x H = {_fmt(area)} m2" if area is not None else "count only; no W x H available"
    builder.add(rule_id="OPEN-NR-01", element=element, category="openings", item_key=item_key,
                description_en=f"{_ROLE_LABELS_EN[role]} {element.type_name}".strip(),
                description_ar=f"{_ROLE_LABELS_AR[role]} {element.type_name}".strip(),
                unit="nr", value=1.0, formula=formula,
                inputs={"count": 1.0, **({"area_m2": area} if area else {})}, evidence=_evidence(element))


def _earthworks(builder: _Builder, zones: Sequence[ExcavationZone]) -> None:
    for zone in zones:
        base_l = zone.length_m + 2 * zone.working_space_m
        base_w = zone.width_m + 2 * zone.working_space_m
        top_l = base_l + 2 * zone.side_slope_hv * zone.depth_m
        top_w = base_w + 2 * zone.side_slope_hv * zone.depth_m
        a_bottom = base_l * base_w
        a_top = top_l * top_w
        unit_volume = zone.depth_m / 3.0 * (a_bottom + a_top + math.sqrt(a_bottom * a_top))
        excavation = unit_volume * zone.count
        formula = (f"V = d/3 x (Ab + At + sqrt(Ab x At)) x n = {_fmt(zone.depth_m)}/3 x "
                   f"({_fmt(a_bottom)} + {_fmt(a_top)} + sqrt({_fmt(a_bottom * a_top)})) x {zone.count} = "
                   f"{_fmt(excavation)} m3")
        synthetic = ElementSnapshot(
            element_id=zone.id, name=zone.id, ifc_class="ExcavationZone", type_name="Excavation",
            discipline="civil", predefined_type="NOTDEFINED", storey_id=None, storey_name=None,
            properties={}, property_units={}, materials=(), dimensions=Dimensions(),
            geometry=None, source_refs=(zone.source_ref,) if zone.source_ref else ())
        builder.add(rule_id="EXCAV-M3-01", element=synthetic, category="earthworks",
                    item_key=f"EXCAV|{zone.soil_type}",
                    description_en=f"Excavation in {zone.soil_type}", description_ar=f"حفر في تربة {zone.soil_type}",
                    unit="m3", value=excavation, formula=formula,
                    inputs={"depth_m": zone.depth_m, "area_bottom_m2": a_bottom, "area_top_m2": a_top,
                            "count": float(zone.count)},
                    evidence=(zone.source_ref,) if zone.source_ref else ())
        concrete = 0.0
        missing: list[str] = []
        for element_id in zone.concrete_element_ids:
            element = builder.model.elements.get(element_id)
            if element is None:
                missing.append(element_id)
                continue
            matches = [q for q in builder.quantities if q.category == "concrete" and q.element_id == element_id]
            if not matches:
                missing.append(element_id)
                continue
            concrete += sum(q.value for q in matches)
        if missing:
            builder.find("BACKFILL_CONCRETE_UNKNOWN", zone.id,
                         "Backfill is not stated: concrete volume is unavailable for some elements in the pit.",
                         element_ids=sorted(set(missing)))
            continue
        bedding = a_bottom * zone.bedding_thickness_m * zone.count
        backfill = excavation - concrete - bedding
        if backfill < 0:
            builder.find("BACKFILL_NEGATIVE", zone.id,
                         "Concrete and bedding exceed the excavation volume; backfill is not stated.",
                         excavation_m3=excavation, concrete_m3=concrete, bedding_m3=bedding)
            continue
        builder.add(rule_id="BACKFILL-M3-01", element=synthetic, category="earthworks",
                    item_key="BACKFILL|granular",
                    description_en="Backfill and compaction of excavated material",
                    description_ar="ردم ودمك ناتج الحفر",
                    unit="m3", value=backfill,
                    formula=(f"V = excavation - concrete - bedding = {_fmt(excavation)} - {_fmt(concrete)} - "
                             f"{_fmt(bedding)} = {_fmt(backfill)} m3"),
                    inputs={"excavation_m3": excavation, "concrete_m3": concrete, "bedding_m3": bedding},
                    evidence=(zone.source_ref,) if zone.source_ref else ())
        disposal = excavation - backfill
        builder.add(rule_id="BACKFILL-M3-01", element=synthetic, category="earthworks",
                    item_key="DISPOSAL|surplus",
                    description_en="Disposal of surplus excavated material off site",
                    description_ar="نقل والتخلص من ناتج الحفر الزائد",
                    unit="m3", value=disposal,
                    formula=f"V = excavation - backfill = {_fmt(excavation)} - {_fmt(backfill)} = {_fmt(disposal)} m3",
                    inputs={"excavation_m3": excavation, "backfill_m3": backfill},
                    evidence=(zone.source_ref,) if zone.source_ref else ())


def run_takeoff(model: ModelView, *, excavation_zones: Sequence[ExcavationZone] = (),
                rebar_schedules: Mapping[str, Sequence[RebarScheduleEntry]] | None = None,
                options: TakeoffOptions | None = None) -> TakeoffResult:
    """Measure the model with the rules in :data:`TAKEOFF_RULES`."""
    options = options or TakeoffOptions()
    schedules = rebar_schedules or {}
    builder = _Builder(model)
    counted = 0
    unclassified: list[str] = []
    for element in model.sorted_elements():
        role = element_role(element)
        if role is None:
            unclassified.append(element.element_id)
            builder.find("ELEMENT_UNCLASSIFIED", element.element_id,
                         f"IFC class {element.ifc_class!r} has no take-off role; element is not measured.")
            continue
        if options.include_roles and role not in options.include_roles:
            continue
        counted += 1
        if role == "wall" and element.material_by_category("masonry", "block", "brick", "masonry_unit"):
            _masonry(builder, element, options)
        elif role in _CONCRETE_ROLES:
            _concrete(builder, element, options)
            _formwork(builder, element, options)
        if role == "rebar" or element.element_id in schedules:
            _reinforcement(builder, element, schedules, options)
        if role in ("slab", "wall", "covering", "beam", "column", "footing"):
            _insulation(builder, element, options)
        if role in ("door", "window"):
            _openings(builder, element)
    _earthworks(builder, excavation_zones)

    totals: dict[str, dict[str, Any]] = {}
    for quantity in builder.quantities:
        bucket = totals.setdefault(quantity.item_key, {
            "category": quantity.category, "description_en": quantity.description_en,
            "description_ar": quantity.description_ar, "unit": quantity.unit,
            "quantity": 0.0, "element_ids": [], "rule_ids": []})
        bucket["quantity"] += quantity.value
        bucket["element_ids"].append(quantity.element_id)
        if quantity.rule_id not in bucket["rule_ids"]:
            bucket["rule_ids"].append(quantity.rule_id)
    for bucket in totals.values():
        bucket["element_ids"] = sorted(set(bucket["element_ids"]))
        bucket["element_count"] = len(bucket["element_ids"])

    roles_measured = sorted({element_role(e) or "unclassified" for e in model.elements.values()})
    coverage = {
        "elements_total": len(model.elements),
        "elements_measured": counted,
        "elements_unclassified": sorted(unclassified),
        "roles_present": roles_measured,
        "quantity_count": len(builder.quantities),
        "finding_count": len(builder.findings),
        "item_count": len(totals),
        "unmeasured_roles": sorted({r for r in roles_measured if r not in {
            "slab", "beam", "column", "wall", "footing", "pile", "stair", "ramp", "door", "window",
            "rebar", "covering", "opening", "proxy", "plate", "member", "mesh", "storey"}}),
    }
    return TakeoffResult(tuple(builder.quantities), tuple(builder.findings), totals, TAKEOFF_RULES,
                         model.digest, model.project_id, coverage)
