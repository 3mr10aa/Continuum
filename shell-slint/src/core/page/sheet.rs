//! The reader's answer, made drawable.
//!
//! One read of one drawing arrives as a single JSON object: the canonical model, the solid
//! the geometry kernel builds from it, the drawing's own primitives with their layers and
//! colours, the dimensions the file states, and the reader's own verdict. This file turns
//! that answer into the five things the page draws from - model, scene, plan, ink, counts -
//! and refuses, in Arabic, when the answer holds nothing to draw.
//!
//! One rule, learned the hard way on 25 December: every number the drawing uses comes from
//! the file or from a named constant with a comment saying where it came from. A dimension's
//! number was drawn at `height: 420.0` - a number written by hand - and 580 numbers came out
//! eight times wider than the screen. There is no geometric number from the code's own head.
//!
//! The rule about a blank page, decided on 22 December and kept here: a file that states no
//! geometry and no sheet is a refusal, and a file that states a sheet with nothing on it is
//! a real page. An empty sheet is what the person opened; a blank screen is not.

use serde_json::Value;

use super::PageError;
use crate::core::geom::{self, Model, PlanShape, Scene, SheetShape};
use crate::core::model_json;

/// The numbers the page states about the drawing it is showing. Every one of them is counted
/// from what is actually drawn, never carried in from the answer as a claim.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct SheetCounts {
    /// Primitives of the drawing itself, all layers, hidden or not.
    pub ink: usize,
    /// Shapes the plan draws from the model on this level.
    pub plan: usize,
    /// Dimensions the drawing states.
    pub dims: usize,
    /// Dimensions whose number disagrees with the line it sits on.
    pub mismatch: usize,
    /// Words the drawing writes.
    pub words: usize,
    /// Distinct layers the drawing puts ink on.
    pub layers: usize,
    /// Single points: block references and dimension dots, drawn as marks.
    pub marks: usize,
    /// Hatch lines the reader counted, in the one bucket each of them falls in. A fill is not
    /// drawn as lines on this page, so the page cannot count them from what it draws; these are
    /// the reader's own census, carried so the screen can state them beside the drawn numbers.
    pub hatch_lines: usize,
    pub hatch_in_element: usize,
    pub hatch_ambiguous: usize,
    pub hatch_no_element: usize,
}

/// One drawing, read once.
/// Provenance is separate from the space used to render a primitive.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SpaceSource {
    Read,
    Default,
    Unreported,
    Generated,
}

impl SpaceSource {
    fn from_draw(item: &Value) -> Self {
        match item.get("space_source").and_then(Value::as_str) {
            Some("read") if item.get("sp").is_some_and(Value::is_string) => Self::Read,
            Some("default") => Self::Default,
            _ if item.get("sp").is_some_and(Value::is_string) => Self::Unreported,
            _ => Self::Default,
        }
    }
}

#[derive(Debug, Clone)]
pub struct Sheet {
    pub name: String,
    pub path: String,
    pub read_at: String,
    /// What the reader decided the file is: dxf, dwg, ifc, rvt.
    pub kind: String,
    /// The unit the reader applied, as it names it.
    pub units: String,
    pub model: Model,
    pub scene: Scene,
    /// The level the plan is drawn at, by id.
    pub level: String,
    /// Every level the file states, lowest first: id, name, elevation.
    pub levels: Vec<(String, String, f32)>,
    /// The plan of `level`.
    pub plan: Vec<PlanShape>,
    /// The box the plan's own shapes occupy, in model millimetres. This is the drawing's size in
    /// the space it is drawn in, and it is what the 2D page is fitted to: the paper frame is a
    /// different space (a 1:100 plot of the same building is 100 times smaller), so a fit that
    /// mixes the two leaves the drawing at a fraction of the window.
    pub plan_box: ([f32; 2], [f32; 2]),
    /// The box of the ink the page draws, in the space it draws it in: after the model -> drawing
    /// mapping, so it is in the same millimetres as the paper frame. This is the box the 2D fit
    /// takes. It is stored with the sheet because the box belongs to the drawing, not to whatever
    /// window happens to be looking at it: the plan's model box is 93.3 m and the paper frame is
    /// 796 mm, and a fit in either of those spaces is a fit of something that is not on the page.
    pub ink_box: ([f32; 2], [f32; 2]),
    /// The drawing itself, primitive by primitive.
    pub ink: Vec<SheetShape>,
    /// One source for each item in `ink`; only the engine marks a wire value as read.
    pub space_sources: Vec<SpaceSource>,
    /// The primitives the drawing puts on the paper itself (`sp == "paper"`), which is what
    /// the page is fitted to. `ink` keeps every primitive it draws, model-space included, so
    /// nothing that reads it changes meaning; this is the subset the old Core screen used for
    /// its box (`src/lib.rs:9685`), and the paper is the page.
    pub paper_ink: Vec<SheetShape>,
    /// The element each primitive belongs to, when the reader could say. Exactly as long as
    /// `ink`, one entry per primitive, because the two are pushed together in one loop: a
    /// parallel list that can drift is worse than none, so this one cannot drift.
    pub eid: Vec<String>,
    /// The layer of every name in the file and the role the reader gave it.
    pub roles: Vec<(String, String)>,
    /// Explicit file visibility states. Missing flags do not turn a layer off.
    pub file_hidden_layers: std::collections::BTreeMap<String, (bool, bool)>,
    pub file_off_count: usize,
    pub file_layer_count: usize,
    pub counts: SheetCounts,
    /// What the reader said about the file, in its own words.
    pub notes: Vec<String>,
    /// Elements refused, by code: what the page does not claim to have built.
    pub refusals: Vec<(String, String)>,
    pub verify_errors: usize,
    pub verify_warnings: usize,
    /// The box of everything drawable, updated when layers hide part of the ink.
    pub draw_box: ([f32; 2], [f32; 2]),
    /// The box of the model's own geometry, kept so a fit can tell the two apart.
    pub model_box: ([f32; 2], [f32; 2]),
    /// The paper this drawing is printed on, in millimetres, when the reader measured it.
    /// The plan is fitted to this, not to `draw_box`: a drawing with a stray primitive a
    /// hundred metres away has a draw box that puts the building in a corner of the window
    /// (25 December: 151,426 mm against the old screen's 857.82 mm for the same sheet).
    pub paper_box: Option<([f32; 2], [f32; 2])>,
    /// The frame the drawing draws inside the paper (`frame_box_mm`). The old screen fits
    /// this box, not the paper: `gate plan: plan_span=796 plan_center=(1378,295)` on 26-3.
    pub frame_box: Option<([f32; 2], [f32; 2])>,
    /// Elements the reader could not name, kept whole for the profile's unknown list.
    pub unknown: Vec<Value>,
}

impl Sheet {
    /// The height a person states for the storey, and the bodies that follow from it.
    ///
    /// The drawing states no storey height on 26-3, so nothing is built and the page says so.
    /// The number a person types is theirs, not the drawing's: it is kept beside the project, it
    /// is applied to every wall at once, and clearing it puts the page back where it was. The
    /// bodies are rebuilt from the same model the page already holds - no second reading of the
    /// file, and no second number to disagree with the first.
    pub fn set_storey_height(&mut self, mm: Option<f32>) -> bool {
        let next = mm.filter(|h| *h > 1.0);
        if self.model.storey_height == next {
            return false;
        }
        self.model.storey_height = next;
        self.scene = geom::build_scene(&self.model);
        true
    }

    /// One answer -> one drawable drawing, or the reason there is none.
    ///
    /// Two envelopes reach this function and both are real: the geometry route's answer
    /// (`{model, draw, annotation, ...}`) and the smaller object the page keeps in its cache
    /// (`{name, path, model, ...}`). A value that is itself a canonical model is accepted
    /// too, because that is what the demo asset holds.
    pub fn from_answer(v: &Value, sheet_name: &str) -> Result<Sheet, PageError> {
        let model_value = match v.get("model") {
            Some(m) if m.is_object() => m,
            _ => v,
        };
        let model = model_json::parse(model_value).map_err(|e| {
            PageError::new(
                "bad_model",
                "الملف وصل بصيغة البناء ده مش فاهمها.",
                format!("canonical-bim/1 was not readable: {e}"),
            )
        })?;
        if model.elements.is_empty() && !states_a_sheet(v) && !states_a_sheet(model_value) {
            return Err(PageError::new(
                "no_geometry",
                "الملف اتقرأ ومفيش فيه أي حاجة تترسم.",
                "the answer states no geometry and no sheet",
            ));
        }

        // The floor's own outline, and the numbers that decide whether it can be drawn: the
        // ring, its area, how many walls lie on it. Printed before anything is filled, because
        // a slab that covers a courtyard is worse than no slab and the numbers say which.
        if std::env::var("PROTO_GATE_COUNTERS").is_ok() {
            match geom::floor_envelope(&model) {
                Ok(e) => eprintln!(
                    "envelope: ring={} area_m2={:.1} walls_on_it={} of {} curved_on_it={}",
                    e.ring.len(), e.area_m2, e.walls_on_it, model.walls.len(), e.curved_on_it),
                Err(r) => eprintln!("envelope: refused {} — {}", r.code, r.why),
            }
        }
        let scene = geom::build_scene(&model);
        if std::env::var("PROTO_GATE_COUNTERS").is_ok() {
            // Which key the model came from, how many elements it holds, and where the scene
            // lands. The old screen and this page call the same builder, so a different box
            // means a different model went in, and the field name says which one.
            let field = if v.get("model").map(|m| m.is_object()).unwrap_or(false) { "model" } else { "(the answer itself)" };
            let first = model
                .elements
                .iter()
                .find_map(|e| {
                    e.data
                        .get("pts")
                        .and_then(|p| p.as_array())
                        .and_then(|p| p.first())
                        .and_then(|p| p.as_array())
                        .and_then(|p| {
                            let x = p.first()?.as_f64()? as f32;
                            let y = p.get(1)?.as_f64()? as f32;
                            Some([x, y])
                        })
                })
                .unwrap_or([0.0, 0.0]);
            eprintln!(
                "plan-model page=new field={} elements={} first=({:.1},{:.1}) bbox=({:.1},{:.1})..({:.1},{:.1})",
                field, model.elements.len(), first[0], first[1],
                scene.bbox_min[0], scene.bbox_min[1], scene.bbox_max[0], scene.bbox_max[1]);
        }

        // The levels the page offers: what the model layer recognised, and where it recognised
        // nothing, the elevations the drawing itself writes. Lowest first, because the plan
        // opens on the floor a person stands on and that is the bottom of the file.
        let mut levels: Vec<(String, String, f32)> = model
            .levels
            .iter()
            .map(|l| (l.id.clone(), l.name.clone(), l.elevation))
            .collect();
        if levels.is_empty() {
            levels = geom::derived_levels(&model)
                .into_iter()
                .map(|(id, elev, name, _)| (id, name, elev))
                .collect();
        }
        levels.sort_by(|a, b| a.2.partial_cmp(&b.2).unwrap_or(std::cmp::Ordering::Equal));
        let level = levels.first().map(|l| l.0.clone()).unwrap_or_default();

        // The sheet's window, copied from the old screen (`src/lib.rs:9814-9873`): the window
        // is `sheets[sheet_i].views[0]`, not the layout list, and the model's own box goes into
        // that window at `min(pw/mw, ph/mh) * 0.98`. On 25 December this page read the layout
        // list instead, got a window 616x548 at scale 10 for a model 151 metres wide, and
        // clamped every point to the window edge - one white slab over the whole screen.
        let window = (|| {
            let sheets = v.get("sheets")?;
            let list = sheets
                .get("sheets")
                .and_then(|x| x.as_array())
                .or_else(|| sheets.as_array())?;
            let sh = list
                .iter()
                .find(|s| {
                    !sheet_name.is_empty()
                        && s.get("layout").and_then(|x| x.as_str()) == Some(sheet_name)
                })
                .or_else(|| {
                    v.get("sheet_index")
                        .and_then(|x| x.as_u64())
                        .and_then(|i| list.get(i as usize))
                })?;
            let v0 = sh.get("views")?.as_array()?.first()?;
            let c = v0.get("paper_center_mm")?.as_array()?;
            let pw = v0.get("paper_width_mm")?.as_f64()? as f32;
            let ph = v0.get("paper_height_mm")?.as_f64()? as f32;
            if pw <= 0.0 || ph <= 0.0 {
                return None;
            }
            let m = v0.get("model_view_center_mm").and_then(|x| x.as_array());
            let stated = v0
                .get("custom_scale_paper_to_model")
                .and_then(|x| x.as_f64())
                .map(|x| x as f32)
                .or_else(|| {
                    v0.get("model_view_height_mm")
                        .and_then(|x| x.as_f64())
                        .map(|mh| ph / mh as f32)
                })?;
            Some((
                c[0].as_f64()? as f32,
                c[1].as_f64()? as f32,
                pw,
                ph,
                m.and_then(|m| m.first()).and_then(|x| x.as_f64()).unwrap_or(0.0) as f32,
                m.and_then(|m| m.get(1)).and_then(|x| x.as_f64()).unwrap_or(0.0) as f32,
                stated,
            ))
        })();
        // The model's box, measured from the primitives themselves, and the scale that puts it
        // in the window with a two per cent margin on the wider side.
        let model_box = v.get("draw").and_then(|x| x.as_array()).and_then(|list| {
            let mut lo = [f32::INFINITY, f32::INFINITY];
            let mut hi = [f32::NEG_INFINITY, f32::NEG_INFINITY];
            for item in list {
                if item.get("sp").and_then(|x| x.as_str()) == Some("paper") {
                    continue;
                }
                if let Some(points) = item.get("p").and_then(|x| x.as_array()) {
                    for q in points {
                        let Some(pair) = q.as_array() else { continue };
                        let f = |i: usize| pair.get(i).and_then(|x| x.as_f64()).unwrap_or(0.0) as f32;
                        lo[0] = lo[0].min(f(0));
                        lo[1] = lo[1].min(f(1));
                        hi[0] = hi[0].max(f(0));
                        hi[1] = hi[1].max(f(1));
                    }
                }
            }
            if lo[0].is_finite() && hi[0] >= lo[0] { Some((lo, hi)) } else { None }
        });
        let window = window.map(|(cx, cy, pw, ph, mx0, my0, stated)| match model_box {
            Some((lo, hi)) => {
                let (mw, mh) = ((hi[0] - lo[0]).max(1.0), (hi[1] - lo[1]).max(1.0));
                (
                    cx,
                    cy,
                    pw,
                    ph,
                    (lo[0] + hi[0]) / 2.0,
                    (lo[1] + hi[1]) / 2.0,
                    (pw / mw).min(ph / mh) * 0.98,
                )
            }
            None => (cx, cy, pw, ph, mx0, my0, stated),
        });
        let plan = if level.is_empty() {
            Vec::new()
        } else {
            geom::build_plan(&model, &level)
        };

        let mut ink: Vec<SheetShape> = Vec::new();
        let mut space_sources = Vec::new();
        let mut eid: Vec<String> = Vec::new();
        let mut dims = 0usize;
        let mut mismatch = 0usize;
        let mut paper_ink: Vec<SheetShape> = Vec::new();
        let mut model_lo = [f32::INFINITY, f32::INFINITY];
        let mut model_hi = [f32::NEG_INFINITY, f32::NEG_INFINITY];
        let mut mapped_lo = [f32::INFINITY, f32::INFINITY];
        let mut mapped_hi = [f32::NEG_INFINITY, f32::NEG_INFINITY];
        let mut mapped_pts = 0usize;
        let mut cut_outside = 0usize;
        if let Some(list) = v.get("draw").and_then(|x| x.as_array()) {
            for item in list {
                // Which sheet a primitive belongs to, copied from the old screen
                // (`src/lib.rs:9578-9584`): an element whose `layout` is not the open sheet is
                // another sheet's border, and drawing it here puts four borders on one page.
                // The two border layers are the exception the old screen keeps, so a file that
                // states its own border still shows one.
                let layer = item.get("l").and_then(|x| x.as_str()).unwrap_or("").to_lowercase();
                let is_paper = item.get("sp").and_then(|x| x.as_str()) == Some("paper");
                // The sheet filter is for PAPER, and only for paper. The old screen applies it
                // inside its paper branch (`src/lib.rs:10041-10058`): an element in model space
                // belongs to every sheet through its viewport and carries no layout of its own,
                // so filtering it by layout drops the whole building and leaves a border. On
                // 25 December this page filtered both, kept 475 paper primitives of 25,838 and
                // mapped zero points, and three commits of window transform changed no pixel.
                if is_paper && layer != "a-border" && layer != "m-thin" {
                    let lay = item.get("layout").and_then(|x| x.as_str()).unwrap_or("");
                    if !sheet_name.is_empty() && lay != sheet_name {
                        continue;
                    }
                }
                if let Some(mut shape) = shape_of(item) {
                    if is_paper {
                        paper_ink.push(shape.clone());
                    } else if let Some((cx, cy, pw, ph, mx, my, scale)) = window {
                        // `paper = window_centre + (model - model_centre) * scale`, and a
                        // primitive entirely outside the window is not on this sheet: a
                        // viewport is a cut, so it is dropped, not clamped into the margin.
                        let (x0, x1) = (cx - pw / 2.0, cx + pw / 2.0);
                        let (y0, y1) = (cy - ph / 2.0, cy + ph / 2.0);
                        let mut all_outside = true;
                        for q in shape.pts.iter_mut() {
                            let before = [q[0], q[1]];
                            q[0] = cx + (q[0] - mx) * scale;
                            q[1] = cy + (q[1] - my) * scale;
                            if !(q[0] < x0 || q[0] > x1 || q[1] < y0 || q[1] > y1) {
                                all_outside = false;
                            }
                            if before[0].is_finite() && before[1].is_finite() {
                                model_lo[0] = model_lo[0].min(before[0]);
                                model_lo[1] = model_lo[1].min(before[1]);
                                model_hi[0] = model_hi[0].max(before[0]);
                                model_hi[1] = model_hi[1].max(before[1]);
                                mapped_pts += 1;
                            }
                        }
                        if all_outside {
                            cut_outside += 1;
                            continue;
                        }
                        for q in shape.pts.iter_mut() {
                            q[0] = q[0].clamp(x0, x1);
                            q[1] = q[1].clamp(y0, y1);
                            mapped_lo[0] = mapped_lo[0].min(q[0]);
                            mapped_lo[1] = mapped_lo[1].min(q[1]);
                            mapped_hi[0] = mapped_hi[0].max(q[0]);
                            mapped_hi[1] = mapped_hi[1].max(q[1]);
                        }
                        // A word's height is stated in model units beside its point, so it
                        // scales with the drawing (`lib.rs:10268`): `f(2) * scale`.
                        if shape.height > 0.0 {
                            shape.height *= scale;
                        }
                    }
                    if std::env::var("PROTO_GATE_COUNTERS").is_ok() {
                        // The raw item, every field with its name, for the words whose height
                        // came out enormous: 420 mm is not in the file (its tallest word is
                        // 1000 units = 3.55 mm), so the field being read as a height is named
                        // in this line - or the page reads one element twice, once small and
                        // once large, and the counts say that too.
                        static BIG: std::sync::atomic::AtomicUsize =
                            std::sync::atomic::AtomicUsize::new(0);
                        if shape.height > 50.0 {
                            let n = BIG.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
                            if n < 10 {
                                let raw = serde_json::to_string(item).unwrap_or_default();
                                eprintln!(
                                    "page-raw[{n}]: height_mm={:.2} label={:?} item={}",
                                    shape.height,
                                    shape.label.chars().take(16).collect::<String>(),
                                    &raw[..raw.len().min(320)],
                                );
                            }
                        }
                    }
                    ink.push(shape);
                    space_sources.push(SpaceSource::from_draw(item));
                    eid.push(
                        item.get("eid")
                            .and_then(|x| x.as_str())
                            .unwrap_or("")
                            .to_string(),
                    );
                }
            }
        }
        if std::env::var("PROTO_GATE_COUNTERS").is_ok() {
            // Three counts and two boxes, from the things themselves: what the page holds,
            // what it draws from the model's own list, and where those points landed.
            eprintln!(
                "plan-ink: ink={} paper={} plan_shapes={} mapped_pts={} cut_outside={} model_box=({:.1},{:.1})..({:.1},{:.1}) mapped_box=({:.1},{:.1})..({:.1},{:.1})",
                ink.len(),
                paper_ink.len(),
                if ink.is_empty() { plan.len() } else { 0 },
                mapped_pts,
                cut_outside,
                model_lo[0], model_lo[1], model_hi[0], model_hi[1],
                mapped_lo[0], mapped_lo[1], mapped_hi[0], mapped_hi[1],
            );
        }
        // The height a dimension's number is drawn at is the height the file gives that
        // number, taken from the drawing's own word with the same text. It is not a number
        // chosen here: 420 mm was hard-coded on this line, 580 numbers came out eight times
        // wider than the screen, and not one of them was the file's. A number with no word to
        // take its height from is counted, not given a height.
        let mut word_height: std::collections::HashMap<String, f32> = std::collections::HashMap::new();
        for sh in ink.iter().filter(|s| !s.label.is_empty() && s.height > 0.0) {
            word_height.entry(sh.label.clone()).or_insert(sh.height);
        }
        // The dimensions the file states arrive beside the drawing, not inside it: one entry
        // per dimension with the two points of its line and the number written on it. They are
        // drawn as a line and a word, and a number that disagrees with its own line is drawn in
        // the warning colour, because that is the one thing on a sheet that must not look
        // ordinary.
        if let Some(list) = v.get("annotation").and_then(|x| x.as_array()) {
            for a in list {
                let pts = points_of(a.get("p").unwrap_or(&Value::Null));
                if pts.len() < 2 {
                    continue;
                }
                dims += 1;
                let stated = a.get("stated_mm").and_then(|x| x.as_f64());
                let measured = a.get("measured_mm").and_then(|x| x.as_f64());
                let bad = a.get("stated_mismatch").and_then(|x| x.as_bool()).unwrap_or(false);
                if bad {
                    mismatch += 1;
                }
                let number = stated.or(measured).unwrap_or(0.0);
                let text = if number.fract().abs() < 0.05 {
                    format!("{number:.0}")
                } else {
                    format!("{number:.1}")
                };
                let colour = if bad { [0.98, 0.72, 0.30] } else { [0.60, 0.84, 0.97] };
                let mid = [(pts[0][0] + pts[1][0]) * 0.5, (pts[0][1] + pts[1][1]) * 0.5];
                eid.push(String::new());
                space_sources.push(SpaceSource::Generated);
                ink.push(SheetShape {
                    pts: pts.clone(),
                    color: colour,
                    weight: 2.4,
                    closed: false,
                    rank: 7,
                    label: String::new(),
                    height: 0.0,
                    layer: String::new(),
                    id: String::new(),
                    space: "page".to_string(),
                });
                eid.push(String::new());
                space_sources.push(SpaceSource::Generated);
                ink.push(SheetShape {
                    pts: vec![mid],
                    color: colour,
                    weight: 0.0,
                    closed: false,
                    rank: 8,
                    label: text.clone(),
                    height: word_height.get(&text).copied().unwrap_or(0.0),
                    layer: String::new(),
                    id: String::new(),
                    space: "page".to_string(),
                });
            }
        }

        let words = ink.iter().filter(|s| s.rank == 8 && !s.label.is_empty()).count();
        let marks = ink.iter().filter(|s| s.pts.len() == 1 && s.label.is_empty()).count();
        let mut names: Vec<&str> = ink.iter().map(|s| s.layer.as_str()).collect();
        names.sort_unstable();
        names.dedup();
        // The reader's hatch census, by bucket. On 26-3 it is 13,022 lines: 12,749 inside an
        // element, 273 ambiguous, none outside an element - and the three add up to the total,
        // which is the check a bucket list is for.
        let hatch = v
            .get("counts")
            .and_then(|c| c.get("hatch_fills"))
            .or_else(|| model_value.get("counts").and_then(|c| c.get("hatch_fills")));
        let h = |key: &str| -> usize {
            hatch
                .and_then(|x| x.get(key))
                .and_then(Value::as_u64)
                .unwrap_or(0) as usize
        };
        let counts = SheetCounts {
            ink: ink.len(),
            plan: plan.len(),
            dims,
            mismatch,
            words,
            layers: names.len(),
            marks,
            hatch_lines: h("lines"),
            hatch_in_element: h("lines_in_element"),
            hatch_ambiguous: h("ambiguous_lines"),
            hatch_no_element: h("unclaimed_lines") + h("lines_without_region"),
        };

        // The role of each layer, from the reader. The engine writes it inside its `layers` map
        // (`{name: {role, off, frozen}}`); `layer_roles` was a second name for the same fact and
        // was never written, so the page read nothing and gave every layer an empty role - which
        // then read as "helper" and hid the whole drawing. One source: `layers`. A model that
        // still carries `layer_roles` is read too, so an old file keeps its roles.
        let roles: Vec<(String, String)> = {
            let mut out: Vec<(String, String)> = Vec::new();
            if let Some(m) = model_value.get("layers").and_then(Value::as_object)
                .or_else(|| v.get("layers").and_then(Value::as_object)) {
                for (k, state) in m {
                    let role = state
                        .get("role")
                        .and_then(|r| r.as_str())
                        .unwrap_or("")
                        .to_string();
                    out.push((k.clone(), role));
                }
            }
            if out.is_empty() {
                if let Some(m) = v.get("layer_roles").and_then(|x| x.as_object()) {
                    for (k, role) in m {
                        out.push((k.clone(), role.as_str().unwrap_or("").to_string()));
                    }
                }
            }
            out
        };

        let file_layer_states = model_value.get("layers").and_then(Value::as_object)
            .or_else(|| v.get("layers").and_then(Value::as_object));
        let file_layer_count = file_layer_states.map_or(0, |states| states.len());
        let file_off_count = file_layer_states.into_iter().flatten().filter(|(_, state)|
            state.get("off").and_then(Value::as_bool) == Some(true)).count();
        let file_hidden_layers = file_layer_states.into_iter().flatten().filter_map(|(name, state)| {
                let off = state.get("off").and_then(Value::as_bool) == Some(true);
                let frozen = state.get("frozen").and_then(Value::as_bool) == Some(true);
                (off || frozen).then(|| (name.to_ascii_lowercase(), (off, frozen)))
            }).collect();
        let mut notes: Vec<String> = Vec::new();
        if let Some(list) = v.get("notes").and_then(|x| x.as_array()) {
            for n in list {
                if let Some(t) = n.as_str() {
                    if !t.trim().is_empty() {
                        notes.push(t.to_string());
                    }
                }
            }
        }
        if let Some(t) = v.get("draw_note").and_then(|x| x.as_str()) {
            if !t.trim().is_empty() {
                notes.push(t.to_string());
            }
        }
        let refusals: Vec<(String, String)> = scene
            .refusals
            .iter()
            .map(|r| (r.code.clone(), format!("{} · {}", r.element, r.detail)))
            .collect();
        let verify = v.get("verify").cloned().unwrap_or(Value::Null);
        let verify_errors = verify.get("errors").and_then(|x| x.as_u64()).unwrap_or(0) as usize;
        let verify_warnings = verify.get("warnings").and_then(|x| x.as_u64()).unwrap_or(0) as usize;
        let unknown = v
            .get("unknown")
            .and_then(|x| x.as_array())
            .cloned()
            .unwrap_or_default();

        let model_box = box_of_scene(&scene);
        let ink_box = box_of(&ink);
        let draw_box = union(model_box, ink_box);
        // The sheet's own paper, when the answer carries it. The reader states it per layout
        // under `sheets.sheets[]`; the page fits the plan to it and leaves `draw_box` for
        // drawing, so nothing on the sheet is dropped and the building fills the window.
        let paper_box = v
            .get("sheets")
            .and_then(|s| s.get("sheets"))
            .and_then(|list| list.as_array())
            .and_then(|list| list.iter().find_map(|sheet| {
                let b = sheet.get("paper_box_mm")?.as_array()?;
                if b.len() != 4 {
                    return None;
                }
                let n = |i: usize| b.get(i).and_then(|x| x.as_f64()).map(|x| x as f32);
                Some(([n(0)?, n(1)?], [n(2)?, n(3)?]))
            }));

        // The page itself, copied from the old screen (`src/lib.rs:10855-10876`): one
        // rectangle from the sheet's own `frame_box_mm`, rank 0, `id == "paper"`. The renderer
        // finds the white veil and the sheet's edge by that id (`raster.rs:653`), so without
        // this shape the paper is in the list and never on the screen - which is what the frame
        // of 25 December showed: 498 paper primitives, and not one pixel of sheet.
        if let Some(list) = v
            .get("sheets")
            .and_then(|s| s.get("sheets"))
            .and_then(|x| x.as_array())
        {
            let want = if sheet_name.is_empty() { None } else { Some(sheet_name) };
            let pick = list
                .iter()
                .find(|s| want.is_some() && s.get("layout").and_then(|x| x.as_str()) == want)
                .or_else(|| list.first());
            if let Some(pb) = pick
                .and_then(|s| s.get("frame_box_mm"))
                .and_then(|x| x.as_array())
            {
                let g = |i: usize| pb.get(i).and_then(|x| x.as_f64()).unwrap_or(0.0) as f32;
                let (x0, y0, x1, y1) = (g(0), g(1), g(2), g(3));
                if x1 > x0 && y1 > y0 {
                    eid.push(String::new());
                    space_sources.push(SpaceSource::Generated);
                    ink.push(SheetShape {
                        pts: vec![[x0, y0], [x1, y0], [x1, y1], [x0, y1]],
                        color: [0.85, 0.85, 0.85],
                        weight: 0.25,
                        closed: true,
                        rank: 0,
                        label: String::new(),
                        height: 0.0,
                        layer: "paper".to_string(),
                        id: "paper".to_string(),
                        space: "paper".to_string(),
                    });
                }
            }
        }
        let frame_box = v
            .get("sheets")
            .and_then(|s| s.get("sheets"))
            .and_then(|list| list.as_array())
            .and_then(|list| {
                let pick = if sheet_name.is_empty() {
                    list.first()
                } else {
                    list.iter()
                        .find(|s| s.get("layout").and_then(|x| x.as_str()) == Some(sheet_name))
                        .or_else(|| list.first())
                }?;
                let b = pick.get("frame_box_mm")?.as_array()?;
                if b.len() != 4 {
                    return None;
                }
                let n = |i: usize| b.get(i).and_then(|x| x.as_f64()).map(|x| x as f32);
                Some(([n(0)?, n(1)?], [n(2)?, n(3)?]))
            });
        // The box the plan's own shapes occupy, in model millimetres: the drawing's size in the
        // space it is drawn in. Counted before the sheet is built, because the plan moves into it.
        let plan_box = {
            let mut lo = [f32::INFINITY, f32::INFINITY];
            let mut hi = [f32::NEG_INFINITY, f32::NEG_INFINITY];
            for shape in plan.iter().filter(|sh| !matches!(sh.kind, crate::core::geom::PlanKind::Annotation)) {
                for q in &shape.points {
                    lo[0] = lo[0].min(q[0]); lo[1] = lo[1].min(q[1]);
                    hi[0] = hi[0].max(q[0]); hi[1] = hi[1].max(q[1]);
                }
            }
            if lo[0] > hi[0] {
                // No structural shape: the annotation is the drawing, and it is the box.
                for shape in &plan {
                    for q in &shape.points {
                        lo[0] = lo[0].min(q[0]); lo[1] = lo[1].min(q[1]);
                        hi[0] = hi[0].max(q[0]); hi[1] = hi[1].max(q[1]);
                    }
                }
            }
            if lo[0] > hi[0] { ([0.0, 0.0], [0.0, 0.0]) } else { (lo, hi) }
        };
        // The box of the mapped ink, taken from the points after the mapping - the same points
        // the page will draw. A file whose ink is all on the paper already carries its own space,
        // so the paper box is the fallback and not a second measurement.
        let ink_box = if mapped_lo[0] <= mapped_hi[0] {
            (mapped_lo, mapped_hi)
        } else {
            let mut lo = [f32::INFINITY, f32::INFINITY];
            let mut hi = [f32::NEG_INFINITY, f32::NEG_INFINITY];
            for shape in &paper_ink {
                for q in &shape.pts {
                    lo[0] = lo[0].min(q[0]); lo[1] = lo[1].min(q[1]);
                    hi[0] = hi[0].max(q[0]); hi[1] = hi[1].max(q[1]);
                }
            }
            if lo[0] > hi[0] { ([0.0, 0.0], [0.0, 0.0]) } else { (lo, hi) }
        };
        Ok(Sheet {
            name: text_of(v, "name", "نموذج"),
            path: text_of(v, "path", ""),
            read_at: text_of(v, "read_at", ""),
            kind: text_of(v, "kind", ""),
            units: text_of(v, "units", ""),
            model,
            scene,
            level,
            levels,
            plan,
            ink,
            space_sources,
            paper_ink,
            eid,
            roles,
            file_hidden_layers,
            file_off_count,
            file_layer_count,
            counts,
            notes,
            refusals,
            verify_errors,
            verify_warnings,
            plan_box,
            ink_box,
            draw_box,
            paper_box,
            frame_box,
            model_box,
            unknown,
        })
    }

    /// Draw another level's plan. The ink and the model do not change: only the floor does.
    pub fn set_level(&mut self, id: &str) -> bool {
        if id.is_empty() || !self.levels.iter().any(|l| l.0 == id) {
            return false;
        }
        self.plan = geom::build_plan(&self.model, id);
        self.level = id.to_string();
        self.counts.plan = self.plan.len();
        true
    }

    /// The name a person reads for a level, falling back to the file's own id.
    pub fn level_name(&self, id: &str) -> String {
        self.levels
            .iter()
            .find(|l| l.0 == id)
            .map(|l| if l.1.trim().is_empty() { l.0.clone() } else { l.1.clone() })
            .unwrap_or_else(|| id.to_string())
    }

    /// Recompute the box everything drawable occupies, for a set of primitives the layers
    /// still let through. Called when a layer is switched off: the drawing that is left is
    /// the drawing a fit must fit.
    pub fn refresh_box(&mut self, visible: &[SheetShape]) {
        self.draw_box = union(self.model_box, box_of(visible));
    }

    /// Whether the drawing has a solid at all. A drawing of axes and notes has none, and the
    /// page says so in the note instead of showing an empty grey frame.
    pub fn has_solid(&self) -> bool {
        !self.scene.indices.is_empty()
    }
}

/// A file states a sheet when it names one. A sheet with nothing on it is still a page.
fn states_a_sheet(v: &Value) -> bool {
    ["sheets", "layouts", "sheet_index"]
        .iter()
        .any(|k| v.get(*k).and_then(|x| x.as_array()).map(|a| !a.is_empty()).unwrap_or(false))
        || v.get("sheet").map(|x| !x.is_null()).unwrap_or(false)
}

fn text_of(v: &Value, key: &str, default: &str) -> String {
    v.get(key)
        .and_then(|x| x.as_str())
        .map(|x| x.to_string())
        .filter(|x| !x.trim().is_empty())
        .unwrap_or_else(|| default.to_string())
}

/// The points of one primitive, as the reader writes them: a list of pairs, or of triples and
/// quadruples on a word (x, y, height, rotation).
fn points_of(v: &Value) -> Vec<[f32; 2]> {
    let mut out = Vec::new();
    if let Some(list) = v.as_array() {
        for p in list {
            if let Some(pair) = p.as_array() {
                let g = |i: usize| pair.get(i).and_then(|x| x.as_f64()).unwrap_or(0.0) as f32;
                out.push([g(0), g(1)]);
            }
        }
    }
    out
}

/// The colour the drawing gave a primitive: a hex string from the AutoCAD colour index, or a
/// plain triple. Anything else is the sheet's own ink, never a guess at a colour.
fn colour_of(v: &Value) -> [f32; 3] {
    const INK: [f32; 3] = [0.86, 0.90, 0.95];
    if let Some(t) = v.as_str() {
        let t = t.trim();
        if let Some(hex) = t.strip_prefix('#') {
            if hex.len() >= 6 {
                let c = |i: usize| u8::from_str_radix(&hex[i..i + 2], 16).unwrap_or(0) as f32 / 255.0;
                if hex.is_char_boundary(6) {
                    return [c(0), c(2), c(4)];
                }
            }
        }
        return INK;
    }
    if let Some(a) = v.as_array() {
        if a.len() >= 3 {
            let g = |i: usize| a.get(i).and_then(|x| x.as_f64()).unwrap_or(0.0) as f32;
            let (r, gg, b) = (g(0), g(1), g(2));
            let scale = if r > 1.0 || gg > 1.0 || b > 1.0 { 1.0 / 255.0 } else { 1.0 };
            return [r * scale, gg * scale, b * scale];
        }
    }
    INK
}

/// Where a primitive sits in the stack. The drawing is read for this: a dimension is never
/// under a wall, and a word is never under anything.
fn rank_of(kind: &str, geom_type: &str) -> u8 {
    match kind {
        "floor_covering" => 0,
        "hatch" | "hatch_line" => 1,
        "facade" | "facade_detail" => 2,
        "axis" => 4,
        "wall_face" | "wall" => 5,
        "opening_symbol" | "door" | "window" => 6,
        "dimension" => 7,
        "text" => 8,
        _ => match geom_type {
            "text" => 8,
            "dimension" => 7,
            _ => 3,
        },
    }
}

/// One primitive of the drawing as a shape the renderer draws.
fn shape_of(item: &Value) -> Option<SheetShape> {
    let geom_type = item.get("t").and_then(|x| x.as_str()).unwrap_or("");
    let kind = item.get("k").and_then(|x| x.as_str()).unwrap_or("");
    let pts = points_of(item.get("p").unwrap_or(&Value::Null));
    let label = item.get("s").and_then(|x| x.as_str()).unwrap_or("").to_string();
    if pts.is_empty() && label.is_empty() {
        return None;
    }
    let layer = item
        .get("lay")
        .or_else(|| item.get("l"))
        .and_then(|x| x.as_str())
        .unwrap_or("")
        .to_string();
    let height = item
        .get("p")
        .and_then(|x| x.as_array())
        .and_then(|a| a.first())
        .and_then(|p| p.as_array())
        .and_then(|p| p.get(2))
        .and_then(|x| x.as_f64())
        .unwrap_or(0.0) as f32;
    let closed = item
        .get("closed")
        .and_then(|x| x.as_bool())
        .unwrap_or_else(|| {
            geom_type == "poly"
                && pts.len() > 2
                && (pts[0][0] - pts[pts.len() - 1][0]).abs() < 0.5
                && (pts[0][1] - pts[pts.len() - 1][1]).abs() < 0.5
        });
    // A line the file states no width for arrives as 0.0, and a line drawn zero millimetres
    // wide is a line that is not there: on a real DXF the 141 wall primitives vanished this
    // way. A stroke gets the thinnest width a drafter would accept; a word keeps its own,
    // because a word is not a stroke.
    let stated = item.get("w").and_then(|x| x.as_f64()).unwrap_or(0.25) as f32;
    let weight = if pts.len() >= 2 { stated.max(0.25) } else { stated };
    Some(SheetShape {
        pts,
        color: colour_of(item.get("c").unwrap_or(&Value::Null)),
        weight,
        closed,
        rank: rank_of(kind, geom_type),
        label,
        height: if geom_type == "text" { height.max(0.0) } else { 0.0 },
        layer,
        // The primitive's own name in the file, and the space it lives in: a model
        // millimetre and a paper millimetre are not the same length on the page.
        id: item
            .get("pid")
            .or_else(|| item.get("id"))
            .and_then(|x| x.as_str())
            .unwrap_or("")
            .to_string(),
        space: item
            .get("sp")
            .and_then(|x| x.as_str())
            .unwrap_or("model")
            .to_string(),
    })
}

/// The box of a set of primitives. Empty gives a degenerate box at the origin, which a fit
/// reads as "nothing to fit" rather than as a division by zero.
fn box_of(ink: &[SheetShape]) -> ([f32; 2], [f32; 2]) {
    let mut lo = [f32::INFINITY, f32::INFINITY];
    let mut hi = [f32::NEG_INFINITY, f32::NEG_INFINITY];
    for s in ink {
        for p in &s.pts {
            if !p[0].is_finite() || !p[1].is_finite() {
                continue;
            }
            lo[0] = lo[0].min(p[0]);
            lo[1] = lo[1].min(p[1]);
            hi[0] = hi[0].max(p[0]);
            hi[1] = hi[1].max(p[1]);
        }
    }
    if lo[0] > hi[0] {
        return ([0.0, 0.0], [0.0, 0.0]);
    }
    (lo, hi)
}

fn box_of_scene(scene: &Scene) -> ([f32; 2], [f32; 2]) {
    let lo = [scene.bbox_min[0], scene.bbox_min[1]];
    let hi = [scene.bbox_max[0], scene.bbox_max[1]];
    if !lo[0].is_finite() || !lo[1].is_finite() || !hi[0].is_finite() || !hi[1].is_finite() {
        return ([0.0, 0.0], [0.0, 0.0]);
    }
    (lo, hi)
}

fn union(a: ([f32; 2], [f32; 2]), b: ([f32; 2], [f32; 2])) -> ([f32; 2], [f32; 2]) {
    let empty = |x: ([f32; 2], [f32; 2])| x.0[0] == 0.0 && x.0[1] == 0.0 && x.1[0] == 0.0 && x.1[1] == 0.0;
    match (empty(a), empty(b)) {
        (true, true) => ([0.0, 0.0], [0.0, 0.0]),
        (true, false) => b,
        (false, true) => a,
        _ => (
            [a.0[0].min(b.0[0]), a.0[1].min(b.0[1])],
            [a.1[0].max(b.1[0]), a.1[1].max(b.1[1])],
        ),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn demo() -> Value {
        serde_json::from_str(crate::core::DEMO_JSON).unwrap_or(Value::Null)
    }

    #[test]
    fn the_demo_is_a_drawing_with_a_plan_and_a_solid() {
        let sheet = Sheet::from_answer(&demo(), "").expect("the demo reads");
        assert!(!sheet.model.elements.is_empty());
        assert!(sheet.has_solid());
        assert!(!sheet.levels.is_empty());
        assert_eq!(sheet.level, sheet.levels[0].0);
        assert!(!sheet.plan.is_empty());
    }

    #[test]
    fn a_file_with_no_geometry_and_no_sheet_is_refused_rather_than_drawn() {
        let empty = serde_json::json!({ "schema": "canonical-bim/1", "elements": [] });
        let e = Sheet::from_answer(&empty, "").expect_err("refused");
        assert_eq!(e.code, "no_geometry");
    }

    #[test]
    fn a_sheet_with_nothing_on_it_is_a_page() {
        let only_sheet = serde_json::json!({
            "schema": "canonical-bim/1", "elements": [],
            "sheets": ["AA4-F04-A01_100"]
        });
        let sheet = Sheet::from_answer(&only_sheet, "").expect("a sheet is a page");
        assert_eq!(sheet.counts.ink, 0);
        assert!(sheet.levels.is_empty());
    }

    #[test]
    fn a_dimension_that_disagrees_with_its_own_line_is_counted_and_drawn_in_warning() {
        let answer = serde_json::json!({
            "model": {
                "schema": "canonical-bim/1",
                "levels": [{ "id": "L1", "name": "الأرضي", "elevation": 0 }],
                "walls": [{ "id": "w1", "level": "L1", "start": [0, 0], "end": [3000, 0],
                            "thickness": 200, "height": 3000 }]
            },
            "annotation": [
                { "p": [[0, 0], [3000, 0]], "stated_mm": 3000, "measured_mm": 3000 },
                { "p": [[0, 0], [3000, 0]], "stated_mm": 3200, "measured_mm": 3000, "stated_mismatch": true }
            ]
        });
        let sheet = Sheet::from_answer(&answer, "").expect("reads");
        assert_eq!(sheet.counts.dims, 2);
        assert_eq!(sheet.counts.mismatch, 1);
        let warnings = sheet.ink.iter().filter(|s| s.color == [0.98, 0.72, 0.30]).count();
        assert_eq!(warnings, 2, "the line and its number are both drawn in the warning colour");
    }

    #[test]
    fn the_element_of_every_primitive_is_kept_beside_it() {
        let answer = serde_json::json!({
            "model": {
                "schema": "canonical-bim/1",
                "levels": [{ "id": "L1", "name": "الأرضي", "elevation": 0 }],
                "walls": [{ "id": "w1", "level": "L1", "start": [0, 0], "end": [3000, 0],
                            "thickness": 200, "height": 3000,
                            "face_left": [[0, 100], [3000, 100]],
                            "face_right": [[0, -100], [3000, -100]] }]
            },
            "draw": [
                { "k": "wall_face", "t": "line", "lay": "A-WALL", "eid": "w1", "sp": "model", "space_source": "read", "w": 0.7, "p": [[0, 0], [3000, 0]] },
                { "k": "axis", "t": "line", "lay": "A-AXIS", "p": [[0, -500], [3000, -500]] }
            ],
            "annotation": [{ "p": [[0, 0], [3000, 0]], "stated_mm": 3000 }]
        });
        let sheet = Sheet::from_answer(&answer, "").expect("reads");
        assert_eq!(sheet.ink.len(), sheet.eid.len(), "one id per primitive, always");
        assert_eq!(sheet.eid[0], "w1", "the wall primitive names its wall");
        assert_eq!(sheet.eid[1], "", "a primitive with no element says so with nothing");
        assert_eq!(sheet.ink[0].space, "model");
        assert_eq!(sheet.space_sources.len(), sheet.ink.len());
        assert_eq!(sheet.space_sources[0], SpaceSource::Read);
        assert_eq!(sheet.space_sources[1], SpaceSource::Default);
        assert_eq!(SpaceSource::from_draw(&serde_json::json!({"sp": "paper"})), SpaceSource::Unreported);
        assert_eq!(sheet.ink[0].weight, 0.7);
        assert_eq!(sheet.model.walls[0].thickness, 200.0);
    }

    #[test]
    fn a_stated_polyline_closes_without_a_duplicate_vertex() {
        // The DXF closure flag is the truth, not whether the last corner repeats the first.
        let mut item = serde_json::json!({"t":"poly", "closed":true,
            "p":[[0,0],[10,0],[10,10],[0,10]], "sp":"model"});
        assert!(shape_of(&item).unwrap().closed);
        item["closed"] = Value::Bool(false);
        assert!(!shape_of(&item).unwrap().closed);
    }

    #[test]
    fn a_hex_colour_from_the_drawing_becomes_the_colour_the_page_draws() {
        assert_eq!(colour_of(&serde_json::json!("#ff8000")), [1.0, 128.0 / 255.0, 0.0]);
        assert_eq!(colour_of(&serde_json::json!("nonsense")), [0.86, 0.90, 0.95]);
    }

    #[test]
    fn a_line_the_file_gives_no_width_is_drawn_at_the_thinnest_width_not_at_zero() {
        let line = serde_json::json!({"k": "wall_face", "t": "line", "w": 0.0, "p": [[0, 0], [10, 0]]});
        assert_eq!(shape_of(&line).unwrap().weight, 0.25);
        let word = serde_json::json!({"k": "text", "t": "text", "w": 0.0, "p": [[0, 0, 300, 0]], "s": "x"});
        assert_eq!(shape_of(&word).unwrap().weight, 0.0, "a word is not a stroke");
        let thick = serde_json::json!({"k": "wall_face", "t": "line", "w": 0.7, "p": [[0, 0], [10, 0]]});
        assert_eq!(shape_of(&thick).unwrap().weight, 0.7, "a stated width is kept");
    }

    #[test]
    fn a_word_keeps_its_own_height_and_a_line_has_none() {
        let word = serde_json::json!({"k": "text", "t": "text", "p": [[10, 20, 350, 0]], "s": "غرفة"});
        let s = shape_of(&word).expect("a word is a shape");
        assert_eq!(s.rank, 8);
        assert_eq!(s.height, 350.0);
        assert_eq!(s.pts.len(), 1);
        let line = serde_json::json!({"k": "wall_face", "t": "line", "p": [[0, 0], [1, 1]]});
        let l = shape_of(&line).expect("a line is a shape");
        assert_eq!(l.rank, 5);
        assert_eq!(l.height, 0.0);
    }
}

#[cfg(test)]
mod no_invented_numbers {
    /// A geometric number written by hand in the sheet's own drawing path is a number the
    /// drawing does not state, and it draws something the file never asked for. The test reads
    /// this file and refuses any bare float assigned to a height, a size or a width: those come
    /// from the file (`word_height`, `item`), from a named constant, or they are zero.
    #[test]
    fn no_geometric_number_written_by_hand() {
        let src = include_str!("sheet.rs");
        let mut bad = Vec::new();
        for (i, line) in src.lines().enumerate() {
            let l = line.trim();
            for field in ["height:", "size:", "width:"] {
                let Some(rest) = l.strip_prefix(field) else { continue };
                let v = rest.trim().trim_end_matches(',').trim();
                if v == "0.0" || v == "0" || v.is_empty() {
                    continue;
                }
                // A value that is computed, looked up, or named is fine; a bare float is not.
                let bare = v
                    .trim_start_matches('-')
                    .chars()
                    .all(|c| c.is_ascii_digit() || c == '.');
                if bare {
                    bad.push(format!("line {}: {}", i + 1, l));
                }
            }
        }
        assert!(
            bad.is_empty(),
            "a geometric number written by hand in the sheet's drawing path: {bad:?}"
        );
    }
}
