//! canonical-bim/1 JSON -> geom::Model. The only file that knows the wire
//! format, so a schema change touches one place.

use super::geom::{Beam, Column, ElementRec, Foundation, Level, Model, Opening, Room, Stair, Wall};
use serde_json::Value;

fn f(v: &Value, key: &str, default: f32) -> f32 {
    v.get(key).and_then(|x| x.as_f64()).map(|x| x as f32).unwrap_or(default)
}

fn s(v: &Value, key: &str) -> String {
    v.get(key).and_then(|x| x.as_str()).unwrap_or("").to_string()
}

fn quad4(v: &Value, key: &str) -> [f32; 4] {
    let mut out = [0.0f32; 4];
    if let Some(a) = v.get(key).and_then(|x| x.as_array()) {
        for (i, x) in a.iter().take(4).enumerate() {
            out[i] = x.as_f64().unwrap_or(0.0) as f32;
        }
    }
    out
}

fn pair(v: &Value, key: &str) -> [f32; 2] {
    let a = v.get(key).and_then(|x| x.as_array());
    match a {
        Some(a) if a.len() >= 2 => [
            a[0].as_f64().unwrap_or(0.0) as f32,
            a[1].as_f64().unwrap_or(0.0) as f32,
        ],
        _ => [0.0, 0.0],
    }
}

pub fn parse(v: &Value) -> Result<Model, String> {
    let schema = s(v, "schema");
    // The engine's own model is continuum/model-1. canonical-bim/1 is the store
    // contract's name and used to be this file's too; it is still read so an old
    // project opens, but it is never written back.
    if schema != "continuum/model-1" && schema != "canonical-bim/1" {
        return Err(format!("schema غير معروف: {}", if schema.is_empty() { "?" } else { &schema }));
    }
    let mut m = Model {
        schema,
        units: s(v, "units"),
        ..Default::default()
    };
    if let Some(levels) = v.get("levels").and_then(|x| x.as_array()) {
        for l in levels {
            m.levels.push(Level {
                id: s(l, "id"),
                name: s(l, "name"),
                elevation: f(l, "elevation", 0.0),
            });
        }
    }
    // The elevations the drawing writes, which are not the model's level list: each floor is
    // written twice (structural and finished), so the count here is not a storey count.
    let storey_list = v.get("storeys").and_then(|x| x.as_array()).cloned()
        .or_else(|| v.get("model").and_then(|m| m.get("storeys")).and_then(|x| x.as_array()).cloned());
    if let Some(list) = storey_list {
        for h in list {
            if let Some(n) = h.as_f64() {
                // The engine states elevations in metres (18.0 for +18.00); the model's own
                // levels are millimetres. One unit per field, converted once here, or every
                // threshold that compares them is off by a thousand.
                m.storeys.push((n as f32) * 1000.0);
            }
        }
    }
    if let Some(walls) = v.get("walls").and_then(|x| x.as_array()) {
        for w in walls {
            m.walls.push(Wall {
                id: s(w, "id"),
                level: s(w, "level"),
                start: pair(w, "start"),
                end: pair(w, "end"),
                thickness: f(w, "thickness", 200.0),
                height: f(w, "height", 3000.0),
            });
        }
    }
    if let Some(openings) = v.get("openings").and_then(|x| x.as_array()) {
        for o in openings {
            m.openings.push(Opening {
                id: s(o, "id"),
                kind: s(o, "kind"),
                host: s(o, "host"),
                offset: f(o, "offset", 0.0),
                width: f(o, "width", 900.0),
                height: f(o, "height", 2100.0),
                sill: f(o, "sill", 0.0),
            });
        }
    }
    if let Some(cols) = v.get("columns").and_then(|x| x.as_array()) {
        for c in cols {
            m.columns.push(Column {
                id: s(c, "id"),
                level: s(c, "level"),
                center: pair(c, "center"),
                width: f(c, "width", 300.0),
                depth: f(c, "depth", 300.0),
                height: f(c, "height", 3000.0),
            });
        }
    }
    if let Some(beams) = v.get("beams").and_then(|x| x.as_array()) {
        for b in beams {
            m.beams.push(Beam {
                id: s(b, "id"),
                level: s(b, "level"),
                start: pair(b, "start"),
                end: pair(b, "end"),
                width: f(b, "width", 300.0),
                depth: f(b, "depth", 600.0),
                top_offset: f(b, "top_offset", 0.0),
            });
        }
    }
    if let Some(stairs) = v.get("stairs").and_then(|x| x.as_array()) {
        for st in stairs {
            m.stairs.push(Stair {
                id: s(st, "id"),
                level: s(st, "level"),
                to_level: s(st, "to_level"),
                boundary: quad4(st, "boundary"),
                kind: s(st, "kind"),
                width: f(st, "width", 1200.0),
                riser: f(st, "riser", 0.0),
                tread: f(st, "tread", 0.0),
                steps: f(st, "steps", 0.0) as u32,
                rise: f(st, "rise", 0.0),
                direction: s(st, "direction"),
            });
        }
    }
    if let Some(rooms) = v.get("rooms").and_then(|x| x.as_array()) {
        for r in rooms {
            let mut boundary: Vec<[f32; 2]> = Vec::new();
            if let Some(pts) = r.get("boundary").and_then(|x| x.as_array()) {
                for pt in pts {
                    if let Some(a) = pt.as_array() {
                        if a.len() >= 2 {
                            boundary.push([
                                a[0].as_f64().unwrap_or(0.0) as f32,
                                a[1].as_f64().unwrap_or(0.0) as f32,
                            ]);
                        }
                    }
                }
            }
            m.rooms.push(Room {
                id: s(r, "id"),
                level: s(r, "level"),
                name: s(r, "name"),
                number: s(r, "number"),
                boundary,
            });
        }
    }
    if let Some(fds) = v.get("foundations").and_then(|x| x.as_array()) {
        for fd in fds {
            m.foundations.push(Foundation {
                id: s(fd, "id"),
                level: s(fd, "level"),
                kind: s(fd, "kind"),
                boundary: quad4(fd, "boundary"),
                thickness: f(fd, "thickness", 600.0),
                top_elevation: fd.get("top_elevation").and_then(|x| x.as_f64()).map(|x| x as f32),
            });
        }
    }
    // One record per element, kept whole and labelled: the details panel walks
    // this list and the object's own keys, so a new type needs a row here and
    // nothing in the UI.
    for (key, ar, en) in [
        ("levels", "مستوى", "Level"),
        ("walls", "حيطة", "Wall"),
        ("columns", "عمود", "Column"),
        ("openings", "فتحة", "Opening"),
        ("beams", "كمرة", "Beam"),
        ("stairs", "سلم", "Stair"),
        ("foundations", "أساس", "Foundation"),
        ("rooms", "غرفة", "Room"),
    ] {
        if let Some(arr) = v.get(key).and_then(|x| x.as_array()) {
            for el in arr {
                m.elements.push(ElementRec {
                    id: s(el, "id"),
                    kind_ar: ar.to_string(),
                    kind_en: en.to_string(),
                    level: s(el, "level"),
                    data: el.clone(),
                });
            }
        }
    }
    Ok(m)
}
