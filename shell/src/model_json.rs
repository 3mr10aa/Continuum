//! canonical-bim/1 JSON -> geom::Model. The only file that knows the wire
//! format, so a schema change touches one place.

use crate::geom::{Column, Level, Model, Opening, Wall};
use serde_json::Value;

fn f(v: &Value, key: &str, default: f32) -> f32 {
    v.get(key).and_then(|x| x.as_f64()).map(|x| x as f32).unwrap_or(default)
}

fn s(v: &Value, key: &str) -> String {
    v.get(key).and_then(|x| x.as_str()).unwrap_or("").to_string()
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
    if schema != "canonical-bim/1" {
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
    Ok(m)
}
