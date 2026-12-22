"""Optional ezdxf adapter that preserves CAD entity identity and authored geometry.

Layer names are not automatically interpreted as architectural semantics. This
adapter reads DXF modelspace entities only and leaves explicit mapping to callers.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class CadEntity:
    handle: str
    entity_type: str
    layer: str
    geometry: dict[str, Any]
    attributes: dict[str, Any] = field(default_factory=dict)
    source_insert_handle: str | None = None
    insert_path: tuple[str, ...] = ()


@dataclass(frozen=True)
class CadDrawing:
    source_path: str
    units_code: int
    measurement: int
    entities: tuple[CadEntity, ...]
    layers: tuple[str, ...]


def read_dxf_entities(path, *, include_entity_types=None) -> CadDrawing:
    """Read DXF modelspace with ezdxf; unsupported types are retained as metadata."""
    try:
        import ezdxf
    except ImportError as exc:
        raise RuntimeError("DXF adapter requires optional dependency 'ezdxf'") from exc
    source=Path(path)
    if not source.is_file():
        raise FileNotFoundError(source)
    doc=ezdxf.readfile(str(source))
    msp=doc.modelspace()
    allowed=set(include_entity_types or ())
    entities=[]
    for entity in msp:
        kind=entity.dxftype()
        if allowed and kind not in allowed:
            continue
        handle=entity.dxf.get("handle") or ""
        layer=entity.dxf.get("layer") or "0"
        geometry={}
        attrs={"color":entity.dxf.get("color"),"linetype":entity.dxf.get("linetype"),
               "lineweight":entity.dxf.get("lineweight"),"visible":not bool(entity.dxf.get("invisible",0))}
        if kind=="LINE":
            geometry={"start":tuple(entity.dxf.start),"end":tuple(entity.dxf.end)}
        elif kind=="LWPOLYLINE":
            # Preserve bulges and widths; no lossy tessellation or wall inference.
            geometry={"vertices":tuple(tuple(v) for v in entity.get_points("xyseb")),
                      "closed":entity.closed,"elevation":float(entity.dxf.elevation),
                      "extrusion":tuple(entity.dxf.extrusion)}
        elif kind=="POLYLINE":
            geometry={"vertices":tuple(tuple(v.dxf.location) for v in entity.vertices),
                      "closed":bool(entity.is_closed),"mode":"3d" if entity.is_3d_polyline else "2d"}
        elif kind in {"ARC","CIRCLE"}:
            geometry={"center":tuple(entity.dxf.center),"radius":float(entity.dxf.radius),
                      "start_angle":float(entity.dxf.get("start_angle",0.0)),
                      "end_angle":float(entity.dxf.get("end_angle",360.0))}
        elif kind=="SPLINE":
            geometry={"control_points":tuple(tuple(p) for p in entity.control_points),
                      "fit_points":tuple(tuple(p) for p in entity.fit_points),
                      "knots":tuple(entity.knots),"weights":tuple(entity.weights),
                      "degree":int(entity.dxf.degree),"closed":bool(entity.closed)}
        elif kind=="INSERT":
            geometry={"block_name":entity.dxf.name,"insert":tuple(entity.dxf.insert),
                      "xscale":float(entity.dxf.xscale),"yscale":float(entity.dxf.yscale),
                      "zscale":float(entity.dxf.zscale),"rotation":float(entity.dxf.rotation)}
        elif kind in {"TEXT","MTEXT"}:
            geometry={"insert":tuple(entity.dxf.insert),
                      "text":entity.dxf.text if kind=="TEXT" else entity.text}
        else:
            # Retain type/handle/layer even if this adapter does not decode geometry.
            geometry={"preserved_as_metadata_only":True}
        entities.append(CadEntity(handle,kind,layer,geometry,attrs))
    return CadDrawing(str(source.resolve()),int(doc.header.get("$INSUNITS",0)),
                      int(doc.header.get("$MEASUREMENT",0)),tuple(entities),
                      tuple(sorted(layer.dxf.name for layer in doc.layers)))


def map_layers_explicitly(drawing: CadDrawing, layer_to_kind: dict[str,str]) -> tuple[dict[str,Any], ...]:
    """Return candidates only for caller-authored mappings; never infer from names."""
    mapped=[]
    for entity in drawing.entities:
        if entity.layer in layer_to_kind:
            kind=layer_to_kind[entity.layer]
            if not isinstance(kind,str) or not kind.strip():
                raise ValueError(f"invalid semantic mapping for CAD layer {entity.layer!r}")
            mapped.append({"source_handle":entity.handle,"layer":entity.layer,
                           "kind":kind,"entity_type":entity.entity_type,
                           "geometry":entity.geometry,"source_path":drawing.source_path})
    return tuple(mapped)


@dataclass(frozen=True)
class CurveSample:
    """Bounded-error sampled curve; samples are in the entity's current WCS."""
    handle: str
    entity_type: str
    points: tuple[tuple[float, float, float], ...]
    closed: bool
    max_chord_error: float


def sample_curve_entity(entity, *, max_chord_error: float) -> CurveSample:
    """Sample supported DXF curves with ezdxf's sagitta/chord-distance control.

    The tolerance is a geometric sagitta bound in drawing units. It is not a
    topology repair or a guarantee about arbitrary non-planar CAD geometry.
    """
    import math
    if not math.isfinite(max_chord_error) or max_chord_error <= 0:
        raise ValueError("max_chord_error must be a finite positive drawing-unit value")
    kind = entity.dxftype()
    if kind in {"ARC", "CIRCLE", "ELLIPSE", "SPLINE"}:
        vertices = list(entity.flattening(max_chord_error))
        closed = bool(getattr(entity, "closed", kind == "CIRCLE"))
    elif kind in {"LWPOLYLINE", "POLYLINE"}:
        # virtual_entities() converts bulged segments into ARC entities and
        # preserves the original entity as the source of identity.
        vertices = []
        parts = list(entity.virtual_entities()) if kind == "LWPOLYLINE" else None
        if parts is not None:
            for part in parts:
                if part.dxftype() == "LINE":
                    pair = [part.dxf.start, part.dxf.end]
                elif part.dxftype() == "ARC":
                    pair = list(part.flattening(max_chord_error))
                else:
                    raise ValueError(f"unsupported virtual polyline segment: {part.dxftype()}")
                if vertices and pair:
                    # Avoid a duplicate junction while preserving exact segment endpoints.
                    if tuple(vertices[-1]) == tuple(pair[0]):
                        pair = pair[1:]
                vertices.extend(pair)
        else:
            vertices = [v.dxf.location for v in entity.vertices]
        closed = bool(entity.closed if kind == "LWPOLYLINE" else entity.is_closed)
    else:
        raise TypeError(f"{kind} is not a supported curve entity")
    points = tuple((float(p.x), float(p.y), float(p.z)) for p in vertices)
    if len(points) < 2:
        raise ValueError("curve sampling produced fewer than two points")
    return CurveSample(str(entity.dxf.get("handle") or ""), kind, points, closed, float(max_chord_error))


def expand_dxf_inserts(path, *, max_depth: int = 8, max_entities: int = 100_000,
                       max_chord_error: float = 0.01) -> tuple[CadEntity, ...]:
    """Expand INSERT references into transformed virtual entities, fail-closed.

    Returned geometry is already transformed by ezdxf's virtual entity API.
    Identity is synthetic and deterministic within the source INSERT path;
    original source INSERT handles are retained for provenance. XREFs and
    unsupported virtual entities are skipped by ezdxf and are not silently
    represented as expanded geometry.
    """
    try:
        import ezdxf
    except ImportError as exc:
        raise RuntimeError("DXF adapter requires optional dependency 'ezdxf'") from exc
    if not isinstance(max_depth, int) or max_depth < 1:
        raise ValueError("max_depth must be a positive integer")
    if not isinstance(max_entities, int) or max_entities < 1:
        raise ValueError("max_entities must be a positive integer")
    import math
    if not math.isfinite(max_chord_error) or max_chord_error <= 0:
        raise ValueError("max_chord_error must be finite and positive")
    source = Path(path)
    if not source.is_file():
        raise FileNotFoundError(source)
    doc = ezdxf.readfile(str(source))
    result: list[CadEntity] = []

    def decode(entity, synthetic_handle, root_handle, insert_path):
        kind = entity.dxftype()
        layer = str(entity.dxf.get("layer") or "0")
        geometry: dict[str, Any]
        if kind == "LINE":
            geometry = {"start": tuple(entity.dxf.start), "end": tuple(entity.dxf.end)}
        elif kind == "LWPOLYLINE":
            geometry = {"vertices": tuple(tuple(v) for v in entity.get_points("xyseb")),
                        "closed": bool(entity.closed), "elevation": float(entity.dxf.elevation),
                        "extrusion": tuple(entity.dxf.extrusion)}
        elif kind in {"ARC", "CIRCLE"}:
            geometry = {"center": tuple(entity.dxf.center), "radius": float(entity.dxf.radius),
                        "start_angle": float(entity.dxf.get("start_angle", 0.0)),
                        "end_angle": float(entity.dxf.get("end_angle", 360.0))}
        elif kind in {"SPLINE", "ELLIPSE"}:
            sampled = sample_curve_entity(entity, max_chord_error=max_chord_error)
            geometry = {"sampled_points": sampled.points, "closed": sampled.closed,
                        "sampling_tolerance": sampled.max_chord_error}
        elif kind in {"TEXT", "MTEXT"}:
            geometry = {"insert": tuple(entity.dxf.insert),
                        "text": entity.dxf.text if kind == "TEXT" else entity.text}
        elif kind == "POINT":
            geometry = {"location": tuple(entity.dxf.location)}
        else:
            geometry = {"preserved_as_metadata_only": True}
        attrs = {"color": entity.dxf.get("color"), "linetype": entity.dxf.get("linetype"),
                 "lineweight": entity.dxf.get("lineweight"),
                 "visible": not bool(entity.dxf.get("invisible", 0))}
        result.append(CadEntity(synthetic_handle, kind, layer, geometry, attrs,
                                root_handle, tuple(insert_path)))
        if len(result) > max_entities:
            raise ValueError(f"INSERT expansion exceeded max_entities={max_entities}")

    def walk_insert(insert, root_handle, path_parts, block_stack, depth):
        block_name = str(insert.dxf.name)
        if depth > max_depth:
            raise ValueError(f"INSERT expansion exceeded max_depth={max_depth}: {block_name}")
        if block_name in block_stack:
            raise ValueError(f"recursive block reference detected: {' -> '.join((*block_stack, block_name))}")
        try:
            virtual = insert.virtual_entities()
            for index, child in enumerate(virtual):
                token = f"{block_name}:{index}"
                child_path = (*path_parts, token)
                if child.dxftype() == "INSERT":
                    walk_insert(child, root_handle, child_path, (*block_stack, block_name), depth + 1)
                else:
                    handle = f"insert:{root_handle}/" + "/".join(child_path)
                    decode(child, handle, root_handle, child_path)
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError(f"could not transform INSERT {insert.dxf.get('handle') or block_name}: {exc}") from exc

    for entity in doc.modelspace():
        if entity.dxftype() == "INSERT":
            root_handle = str(entity.dxf.get("handle") or "INSERT")
            walk_insert(entity, root_handle, (), (), 1)
    return tuple(result)
