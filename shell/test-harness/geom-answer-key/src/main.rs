//! The geometry answer key: a canonical model in, the scene's own numbers out.
//!
//! This is a measuring instrument, not a second implementation. It carries the
//! shell's geometry core in by path (`shell-slint/src/core/geom.rs`), so what it
//! prints is what the Core page draws: the same `build_scene`, the same closed
//! regions, the same refusals. Run it on a fixture and read the numbers:
//!
//!     cargo run --quiet -- fixtures/square-8x6-300.json
//!
//! Every field answers a question that was asked of the floor:
//!   regions                 how many closed regions the walls enclose
//!   area_inner_m2           the clear room, to the faces of its walls
//!   area_outer_m2           the floor body, out to the outer face of the walls
//!   floor_extent            the floor's own extent in plan millimetres
//!   quads_spanning_the_bounding_box
//!                           quads as wide as the walls' bounding box plus the
//!                           400 mm skirt: the single plate this replaced
//!   vertices_inside_a_room_above_the_floor
//!                           anything standing in the middle of a room above its
//!                           floor, which must be nothing

#[path = "../../../../shell-slint/src/core/geom.rs"]
mod geom;
#[path = "../../../../shell-slint/src/core/model_json.rs"]
mod model_json;

use geom::PlanKind;
use geom::C_SLAB;
use serde_json::{json, Value};

fn edge_dist(p: [f32; 2], a: [f32; 2], b: [f32; 2]) -> f32 {
    let (dx, dy) = (b[0] - a[0], b[1] - a[1]);
    let l2 = dx * dx + dy * dy;
    if l2 < 1e-9 {
        return ((p[0] - a[0]).powi(2) + (p[1] - a[1]).powi(2)).sqrt();
    }
    let t = (((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / l2).clamp(0.0, 1.0);
    let q = [a[0] + dx * t, a[1] + dy * t];
    ((p[0] - q[0]).powi(2) + (p[1] - q[1]).powi(2)).sqrt()
}

/// Strictly inside the room, by a margin that clears the walls: the region's
/// boundary is the outer face, so a point `margin` inside it is past the inner
/// face of the thickest wall.
fn strictly_inside(poly: &[[f32; 2]], p: [f32; 2], margin: f32) -> bool {
    if !inside(poly, p) {
        return false;
    }
    let n = poly.len();
    for i in 0..n {
        if edge_dist(p, poly[i], poly[(i + 1) % n]) <= margin {
            return false;
        }
    }
    true
}

fn inside(poly: &[[f32; 2]], p: [f32; 2]) -> bool {
    let mut c = false;
    let n = poly.len();
    let mut j = n - 1;
    for i in 0..n {
        let (a, b) = (poly[i], poly[j]);
        if (a[1] > p[1]) != (b[1] > p[1]) {
            let x = (b[0] - a[0]) * (p[1] - a[1]) / (b[1] - a[1]) + a[0];
            if p[0] < x {
                c = !c;
            }
        }
        j = i;
    }
    c
}

fn main() {
    let path = match std::env::args().nth(1) {
        Some(p) => p,
        None => {
            eprintln!("usage: geom-answer-key <canonical-model.json>");
            std::process::exit(2);
        }
    };
    let text = std::fs::read_to_string(&path).expect("the model file");
    let v: Value = serde_json::from_str(&text).expect("the model is JSON");
    let model = model_json::parse(&v).expect("the model is canonical-bim/1");
    let s = geom::build_scene(&model);

    let regions: Vec<Value> = s
        .regions
        .iter()
        .map(|r| {
            json!({
                "id": r.id,
                "level": r.level,
                "area_inner_m2": (r.area_inner_m2 * 10000.0).round() / 10000.0,
                "area_outer_m2": (r.area_outer_m2 * 10000.0).round() / 10000.0,
                "boundary": r.boundary.iter().map(|p| json!([p[0], p[1]])).collect::<Vec<_>>(),
                "source": r.source,
            })
        })
        .collect();

    let refusals: Vec<Value> = s
        .refusals
        .iter()
        .map(|r| json!({ "code": r.code, "element": r.element, "detail": r.detail }))
        .collect();

    // The floor's own extent in plan.
    let (mut fx0, mut fy0, mut fx1, mut fy1) =
        (f32::INFINITY, f32::INFINITY, f32::NEG_INFINITY, f32::NEG_INFINITY);
    for r in &s.regions {
        for p in &r.boundary {
            fx0 = fx0.min(p[0]);
            fy0 = fy0.min(p[1]);
            fx1 = fx1.max(p[0]);
            fy1 = fy1.max(p[1]);
        }
    }

    // The walls' bounding box, and the plate the old code drew over it: 400 mm
    // of skirt on every side.
    let (mut bx0, mut by0, mut bx1, mut by1) =
        (f32::INFINITY, f32::INFINITY, f32::NEG_INFINITY, f32::NEG_INFINITY);
    for w in &model.walls {
        for p in [w.start, w.end] {
            bx0 = bx0.min(p[0]);
            by0 = by0.min(p[1]);
            bx1 = bx1.max(p[0]);
            by1 = by1.max(p[1]);
        }
    }

    // Count the floor's own quads (C_SLAB) that are as wide as that plate: one
    // of these is the single slab over the bounding box this replaced. The
    // scene carries four vertices per face, so a quad is one group of four.
    let mut plate_quads = 0usize;
    let mut q = 0usize;
    while q + 3 < s.vertices.len() {
        let vs = &s.vertices[q..q + 4];
        let (mut x0, mut y0, mut x1, mut y1) =
            (f32::INFINITY, f32::INFINITY, f32::NEG_INFINITY, f32::NEG_INFINITY);
        for v in vs {
            x0 = x0.min(v.pos[0]);
            y0 = y0.min(v.pos[1]);
            x1 = x1.max(v.pos[0]);
            y1 = y1.max(v.pos[1]);
        }
        if vs[0].color == C_SLAB && bx0.is_finite()
            && (x0 - (bx0 - 400.0)).abs() < 1.0
            && (y0 - (by0 - 400.0)).abs() < 1.0
            && (x1 - (bx1 + 400.0)).abs() < 1.0
            && (y1 - (by1 + 400.0)).abs() < 1.0
        {
            plate_quads += 1;
        }
        q += 4;
    }

    // Anything standing in the middle of a room above its own floor. The
    // margin is the thickest wall plus 10 mm: the region's boundary is the outer
    // face, so what is left is the clear room, and the floor is below it.
    let thickest = model.walls.iter().map(|w| w.thickness).fold(0.0f32, f32::max);
    let margin = thickest + 10.0;
    let mut inside_above_floor = 0usize;
    let mut inside_above_floor_ids: Vec<String> = Vec::new();
    for r in &s.regions {
        let elev = model.elevation(&r.level);
        for v in &s.vertices {
            if v.pos[2] > elev + 1.0 && strictly_inside(&r.boundary, [v.pos[0], v.pos[1]], margin) {
                inside_above_floor += 1;
                if inside_above_floor_ids.len() < 4 {
                    inside_above_floor_ids.push(format!("({:.0},{:.0},{:.0})", v.pos[0], v.pos[1], v.pos[2]));
                }
            }
        }
    }

    let plan = geom::build_plan(&model, "");
    let plan_rooms = plan.iter().filter(|p| p.kind == PlanKind::Room).count();
    let plan_slabs = plan.iter().filter(|p| p.kind == PlanKind::Slab).count();

    let out = json!({
        "model": path,
        "walls_in": model.walls.len(),
        "openings_in": model.openings.len(),
        "levels": model.levels.len(),
        "vertices": s.vertices.len(),
        "triangles": s.triangles(),
        "regions": regions,
        "refusals": refusals,
        "warnings": s.warnings,
        "floor_extent": if fx0.is_finite() {
            json!({ "x": [fx0, fx1], "y": [fy0, fy1] })
        } else {
            Value::Null
        },
        "walls_bbox": if bx0.is_finite() {
            json!({ "x": [bx0, bx1], "y": [by0, by1] })
        } else {
            Value::Null
        },
        "quads_spanning_the_bounding_box": plate_quads,
        "vertices_inside_a_room_above_the_floor": inside_above_floor,
        "inside_examples": inside_above_floor_ids,
        "plan_rooms": plan_rooms,
        "plan_slabs": plan_slabs,
    });
    println!("{}", serde_json::to_string_pretty(&out).expect("json out"));
}
