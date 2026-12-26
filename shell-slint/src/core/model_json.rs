//! canonical-bim/1 JSON -> geom::Model. The only file that knows the wire
//! format, so a schema change touches one place.

use super::geom::{Beam, Column, CurvedWall, ElementRec, Facade, Foundation, Level, Model, Opening, RangeCount, RangeRow, Room, Stair, Wall};
use serde_json::Value;

fn f(v: &Value, key: &str, default: f32) -> f32 {
    v.get(key).and_then(|x| x.as_f64()).map(|x| x as f32).unwrap_or(default)
}

/// A number the file may simply not state. `None` is not zero and never a default: a wall the
/// drawing does not height has no height, and the scene refuses it by name instead of extruding
/// it to a number nobody read. This is the field the engine sends as `null`.
fn of(v: &Value, key: &str) -> Option<f32> {
    v.get(key).and_then(|x| x.as_f64()).map(|x| x as f32)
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

/// A point the file may not state at all. An absent point is absent, not (0, 0): a curved
/// wall's start is unknown when the file does not give it, and the shell says so.
fn opt_pair(v: &Value, k: &str) -> Option<[f32; 2]> {
    let a = v.get(k)?.as_array()?;
    if a.len() < 2 { return None; }
    Some([a[0].as_f64()? as f32, a[1].as_f64()? as f32])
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
    // A file that states no schema has not claimed one, so it is not refused: the reader's own
    // saved model carries its shape in its fields, and a file the person has is a drawing they
    // can open. A file that states a schema this build does not know is refused by name - that
    // one did claim something, and guessing at it would draw a shape nobody wrote.
    if !schema.is_empty() && schema != "continuum/model-1" && schema != "canonical-bim/1" {
        return Err(format!("schema غير معروف: {schema}"));
    }
    let mut m = Model {
        schema,
        units: s(v, "units"),
        ..Default::default()
    };
    // A fallback that was refused is a fact about the read, not an internal detail: the page
    // said "no walls" over a file another recogniser called 93 walls.
    if let Some(r) = v.get("recogniser_rejected").filter(|x| !x.is_null()) {
        let who = r.get("recogniser").and_then(|x| x.as_str()).unwrap_or("");
        let walls = r.get("walls").and_then(|x| x.as_u64()).unwrap_or(0) as usize;
        let why = r.get("reason").and_then(|x| x.as_str()).unwrap_or("");
        m.recogniser_rejected = Some((who.to_string(), walls, why.to_string()));
    }
    // What kind of drawing this is, and why the reader said so. The page has to know it before it
    // classifies anything: a raft read as a storey plan asks every body for a height the drawing
    // never had, and every one of those requests is a number nobody wrote.
    if let Some(k) = v.get("drawing_kind").filter(|x| !x.is_null()) {
        m.drawing_kind = s(k, "kind");
        m.drawing_kind_reason = s(k, "reason");
    }
    // The reader's range check, read as it was written. A count the page does not read is a count
    // the page cannot print, and an element outside its type's range has to be named on screen.
    if let Some(r) = v.get("ranges").and_then(|x| x.as_object()) {
        let mut keys: Vec<&String> = r.keys().collect();
        keys.sort();
        for k in keys {
            let o = &r[k];
            m.ranges.push(RangeCount {
                kind_en: k.clone(),
                count: o.get("count").and_then(|x| x.as_u64()).unwrap_or(0) as usize,
                in_range: o.get("in_range").and_then(|x| x.as_u64()).unwrap_or(0) as usize,
                out_of_range: o.get("out_of_range").and_then(|x| x.as_u64()).unwrap_or(0) as usize,
            });
            if let Some(rows) = o.get("rows").and_then(|x| x.as_array()) {
                for row in rows {
                    let mut rr = RangeRow {
                        id: s(row, "id"),
                        suggested: s(row, "suggested_type"),
                        fields: Vec::new(),
                    };
                    if let Some(bad) = row.get("outside_range").and_then(|x| x.as_array()) {
                        for b in bad {
                            let rng = b.get("range").and_then(|x| x.as_array());
                            let (lo, hi) = match rng {
                                Some(a) if a.len() >= 2 => (
                                    a[0].as_f64().unwrap_or(0.0) as f32,
                                    a[1].as_f64().unwrap_or(0.0) as f32,
                                ),
                                _ => (0.0, 0.0),
                            };
                            rr.fields.push((
                                s(b, "field"),
                                b.get("value").and_then(|x| x.as_f64()).unwrap_or(0.0) as f32,
                                lo,
                                hi,
                            ));
                        }
                    }
                    m.range_rows.push(rr);
                }
            }
        }
    }
    m.openings_are = v
        .get("wall_lengths")
        .and_then(|w| w.get("openings_are"))
        .and_then(|x| x.as_str())
        .unwrap_or("")
        .to_string();
    if let Some(lengths) = v.get("wall_lengths").and_then(|x| x.as_object()) {
        for (name, row) in lengths {
            if !row.is_object() {
                continue;
            }
            let n = |k: &str| row.get(k).and_then(|x| x.as_f64()).unwrap_or(0.0) as f32;
            m.wall_lengths.push((
                name.clone(),
                row.get("walls").and_then(|x| x.as_u64()).unwrap_or(0) as usize,
                n("solid"),
                n("through_openings"),
                row.get("openings").and_then(|x| x.as_u64()).unwrap_or(0) as usize,
                n("opening_length"),
            ));
        }
        m.wall_lengths.sort_by(|a, b| a.0.cmp(&b.0));
        m.openings_without_a_host = v
            .get("wall_lengths")
            .and_then(|w| w.get("openings_without_a_host"))
            .and_then(|x| x.as_u64())
            .unwrap_or(0) as usize;
        m.facade_glazed_bays = v
            .get("wall_lengths")
            .and_then(|w| w.get("facade"))
            .and_then(|f| f.get("glazed_bays_without_a_panel"))
            .and_then(|x| x.as_f64())
            .unwrap_or(0.0) as f32;
    }
    m.storey_height = v
        .get("storey_height_mm")
        .or_else(|| v.get("model").and_then(|m| m.get("storey_height_mm")))
        .and_then(|x| x.as_f64())
        .map(|h| h as f32);
    if let Some(marks) = v.get("level_annotations").and_then(|x| x.as_array()) {
        for k in marks {
            let mm = k.get("elevation_mm").and_then(|x| x.as_f64());
            let layer = k.get("layer").and_then(|x| x.as_str()).unwrap_or("");
            let id = k.get("id").and_then(|x| x.as_str()).unwrap_or("");
            let text = k.get("text").and_then(|x| x.as_str()).unwrap_or("");
            if let Some(mm) = mm {
                m.level_marks.push((layer.to_string(), mm as f32, id.to_string(), text.to_string()));
            }
        }
    }
    if let Some(levels) = v.get("levels").and_then(|x| x.as_array()) {
        for l in levels {
            m.levels.push(Level {
                id: s(l, "id"),
                name: s(l, "name"),
                // The unit is in the name: the old `elevation` was metres and said nothing, so
                // it is read under its new name and the old one only as a fallback for files
                // written before the rename.
                elevation: f(l, "elevation_mm", f(l, "elevation", 0.0)),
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
                // The unit comes from the model, not from habit. The reader states these
                // elevations as `elevation_mm` - millimetres - and this line used to multiply
                // them by 1000 on the assumption that they were metres: an 18 m level became
                // 18,000,000 mm and the scene box 18 km tall, which is what the camera was
                // then asked to fit. A model that states its unit is read in that unit; a
                // model that states none is read as the field name says.
                let unit = v.get("storeys_unit").or_else(|| v.get("unit_rule"))
                    .and_then(|x| x.as_str()).unwrap_or("elevation_mm");
                let in_mm = unit.contains("mm") || unit.is_empty();
                m.storeys.push(if in_mm { n as f32 } else { (n as f32) * 1000.0 });
            }
        }
    }
    if let Some(walls) = v.get("walls").and_then(|x| x.as_array()) {
        for w in walls {
            // What a wall has to have to be a wall: a thickness, a height, and two faces. A
            // record without them is a line the reader met on a wall layer, and drawing it as a
            // wall puts a rectangle over the plan. It is set aside by name, never silently.
            let id = s(w, "id");
            let thickness = w.get("thickness").and_then(|x| x.as_f64()).map(|v| v as f32);
            let height = w.get("height").and_then(|x| x.as_f64()).map(|v| v as f32);
            let faces = w.get("face_left").map(|v| !v.is_null()).unwrap_or(false)
                && w.get("face_right").map(|v| !v.is_null()).unwrap_or(false);
            let mut missing: Vec<&str> = Vec::new();
            if !(thickness.unwrap_or(0.0) > 0.0) {
                missing.push("no thickness");
            }
            // A height is not what makes a wall a wall. A plan states no height at all - that is
            // what a plan is - and a wall dropped for it is a wall this page refuses to know
            // about while the file drew it. The height comes from the storey above the wall's
            // level, and a wall with no storey either is refused by name in the scene, where the
            // number it lacked is the thing being said.
            if !faces {
                missing.push("no faces");
            }
            if !missing.is_empty() {
                m.walls_unqualified
                    .push((id.clone(), missing.join(", ")));
                continue;
            }
            m.walls.push(Wall {
                id,
                level: s(w, "level"),
                start: pair(w, "start"),
                end: pair(w, "end"),
                thickness: thickness.unwrap_or(0.0),
                height,
            });
        }
    }
    // The envelope. A curtain wall is not a wall body: it is a stack of parallel lines read as
    // one surface, and it is what a building with a glass skin has instead of exterior walls.
    let facade_list = v.get("facades").and_then(|x| x.as_array()).cloned()
        .or_else(|| v.get("model").and_then(|m| m.get("facades")).and_then(|x| x.as_array()).cloned());
    if let Some(list) = facade_list {
        for fa in &list {
            m.facades.push(Facade {
                id: s(fa, "id"),
                level: s(fa, "level"),
                form: s(fa, "form"),
                start: pair(fa, "start"),
                end: pair(fa, "end"),
                thickness: f(fa, "thickness", 200.0),
                height: of(fa, "height"),
                layer: s(fa, "layer"),
            });
        }
    }
    // A wall the drawing states as an arc, kept as the circle it is drawn as.
    let curved_list = v.get("curved_walls").and_then(|x| x.as_array()).cloned()
        .or_else(|| v.get("model").and_then(|m| m.get("curved_walls")).and_then(|x| x.as_array()).cloned());
    if let Some(list) = curved_list {
        for c in &list {
            m.curved_walls.push(CurvedWall {
                id: s(c, "id"),
                center: pair(c, "center"),
                radius: f(c, "radius", 0.0),
                // The two faces the file states: a ring drawn as one circle is a line where the
                // drawing has a 400 mm wall.
                r_inner: f(c, "r_inner", 0.0),
                r_outer: f(c, "r_outer", 0.0),
                thickness: f(c, "thickness", 0.0),
                layer: s(c, "layer"),
                // Absent, not zero: a curved wall with no start, no end and no length has no
                // extent, and the shell refuses it by name instead of drawing a whole ring.
                start: opt_pair(c, "start"),
                end: opt_pair(c, "end"),
                length: c.get("length").and_then(|x| x.as_f64()).map(|x| x as f32),
            });
        }
    }
    if let Some(openings) = v.get("openings").and_then(|x| x.as_array()) {
        for o in openings {
            m.openings.push(Opening {
                id: s(o, "id"),
                kind: s(o, "kind"),
                host: s(o, "host"),
                // The station along the wall, not the wall's fixed coordinate: the reader
                // writes `station_mm` for the distance along the wall and `offset` for the
                // axis the wall sits on, and reading the axis as a distance drew a 15,600 mm
                // wall 38,425 mm long on 26-3.
                offset: f(o, "offset", 0.0),
                // The station, and only the station. `offset` is the wall's fixed coordinate
                // and is not a substitute: an opening with no station is counted, not moved.
                station_mm: o.get("station_mm").and_then(|x| x.as_f64()).map(|v| v as f32),
                host_type: s(o, "host_type"),
                // Absent, not defaulted. A width nobody measured is not 900 mm and a height
                // nobody read is not 2,100: the reader writes `null` and the name of the fact it
                // did not read, and the shell carries it as absent.
                width: o.get("width").and_then(|x| x.as_f64()).map(|v| v as f32),
                height: o.get("height").and_then(|x| x.as_f64()).map(|v| v as f32),
                sill: o.get("sill").and_then(|x| x.as_f64()).map(|v| v as f32),
                // Only if the file states it. A defaulted [0,0] would be a point at the drawing's
                // origin pretending to be the opening's own position.
                center: o.get("center").and_then(|x| x.as_array()).filter(|a| a.len() >= 2).map(|a| {
                    [
                        a[0].as_f64().unwrap_or(0.0) as f32,
                        a[1].as_f64().unwrap_or(0.0) as f32,
                    ]
                }),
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
                height: of(c, "height"),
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
                width: of(st, "width"),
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

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_engine_envelope_and_arcs_reach_the_model() {
        // The engine has carried `curved_walls` since the atrium was read, and this file never
        // asked for it, so the round atrium on 26-3 was in the model and absent from every
        // frame. The envelope is new on the same wire: a facade surface and the arcs beside it.
        let v: serde_json::Value = serde_json::from_str(
            r#"{
              "schema": "continuum/model-1",
              "units": "mm",
              "levels": [{"id": "L1", "name": "Level 1", "elevation": 0.0}],
              "facades": [{"id": "FA001", "level": "L1", "form": "curtain_wall", "start": [-47600.0, -46720.0],
                           "end": [-47600.0, 46720.0], "thickness": 1030.0,
                           "height": 3000.0, "layer": "A_BU_ALU_S"}],
              "curved_walls": [{"center": [0.0, 0.0], "radius": 12900.0, "arcs": 4,
                                "layer": "a_bu_concrete_s"}]
            }"#,
        )
        .unwrap();
        let m = parse(&v).expect("the engine's own model parses");
        assert_eq!(m.facades.len(), 1);
        assert_eq!(m.facades[0].id, "FA001");
        assert_eq!(m.facades[0].form, "curtain_wall");
        assert_eq!(m.facades[0].thickness, 1030.0);
        assert_eq!(m.facades[0].end, [-47600.0, 46720.0]);
        assert_eq!(m.curved_walls.len(), 1);
        assert_eq!(m.curved_walls[0].radius, 12900.0);
    }
}
