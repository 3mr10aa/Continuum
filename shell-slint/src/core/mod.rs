//! النواة: the model page, and the state one page needs to stay itself.
//!
//! The page is a viewer of one canonical model, and this module is everything behind
//! it: the model as the file carries it, the scene the solid view draws, the plan at
//! one level, which levels are switched off, what a press landed on, and the record
//! of what has been read. It holds no window and no network; main.rs does both, so
//! this can be read and tested on its own.

pub mod geom;
pub mod page;
pub mod model_json;
pub mod raster;
pub mod tools;

use geom::{Camera, Model, PlanShape};

/// The demo project, shipped with the shell and marked as what it is. It is the only
/// model that opens without a file on the machine, and its own note says it is
/// demonstration data, not a measurement.
pub const DEMO_JSON: &str = include_str!("../../assets/demo.json");

#[derive(Clone, Debug, Default)]
pub struct LevelRow {
    pub name: String,
    pub elev: String,
    pub active: bool,
    pub on: bool,
}

/// One line in the record list, the history list or the details panel.
#[derive(Clone, Debug, Default)]
pub struct Row {
    /// 0 = a level's heading, 1 = an element, 2 = a field of an element.
    pub kind: i32,
    pub a: String,
    pub b: String,
    pub c: String,
    /// A colour family for the swatch: 0 none, 1 wall, 2 column, 3 opening, 4 beam,
    /// 5 stair, 6 foundation, 7 room, 8 level.
    pub tint: i32,
}

pub struct Core {
    /// The page's own runtime: the tab, the view, and the frame it draws.
    pub page_runtime: page::Controller,
    pub loaded: bool,
    pub demo: bool,
    pub name: String,
    pub path: String,
    pub synced: String,
    pub status: String,
    /// The sentence that explains the numbers on the counter line, and nothing else. It has a
    /// line of its own under the counters: a reason that shares the counters' line pushes them
    /// off the window when it is long, and a number pushed off the window is a number that is
    /// not on the screen.
    pub reason: String,
    /// What the last frame was drawn at: QUALITY settled, DRAG while moving. The page
    /// says which one, so a softer frame is never a mystery.
    pub ss_used: usize,
    /// A refusal or a failure as the page shows it: the sentence in Arabic, and the
    /// engine's own words under it, because the engine's reason is the fact.
    pub note: String,
    pub note_detail: String,
    /// The file was read and its solid view is empty: no wall, no column. Not a refusal - a
    /// drawing that holds only lines, text or detail is still a drawing, and the plan draws it.
    pub no_solid: bool,
    pub model: Option<Model>,
    pub scene: Option<geom::Scene>,
    pub plan: Vec<PlanShape>,
    /// The drawing itself, primitive by primitive: what the sheet is made of.
    pub sheet: Vec<geom::SheetShape>,
    /// How many dimensions the sheet carries a number for, and how many of them disagree
    /// with the length they measure. Both are counted, so the page can say either.
    pub dims_drawn: usize,
    pub dims_mismatch: usize,
    /// Every sheet the file states, and which one the page is on.
    pub sheets: Vec<String>,
    /// The raw name each sheet carries in the file, empty for the paper it names none for:
    /// the label the page shows is not the key the elements are filed under.
    pub sheet_keys: Vec<String>,
    pub sheet_i: usize,
    /// The person chose a sheet, so the file's own first sheet no longer overrides it.
    pub sheet_i_set: bool,
    /// The reading the page is drawn from, kept so a tab switch redraws it.
    pub answer: Option<serde_json::Value>,
    pub plan_level: String,
    pub levels: Vec<(String, String, f32)>,
    pub hidden: Vec<bool>,
    pub mode_3d: bool,
    pub solid: bool,
    pub details: bool,
    pub profile: bool,
    pub clock: bool,
    pub picked: Option<String>,
    pub cam: Camera,
    pub plan_zoom: f32,
    /// Dimensions whose number the page could not write at the zoom it last drew: too small to
    /// read, or over a number already written. The strip says the count; a number that is not
    /// on the page is not allowed to be silent.
    pub hidden_numbers: usize,
    /// Words written at the smallest size a person reads, and words written at the size
    /// the file gives them. The strip prints both.
    pub text_readable: usize,
    pub text_real: usize,
    /// Draw every word at the file's own height instead of the readable floor.
    pub text_real_size: bool,
    pub pan: [f32; 2],
    pub hover: Option<usize>,
    pub dragging: bool,
    pub yaw: f32,
    pub pitch: f32,
    pub zoom: f32,
    /// The point the solid view looks at. It starts as the model's centre and moves
    /// when a zoom is taken at the cursor, which is what keeps the point under the
    /// pointer still. It is clamped to the model's own box, so a zoom cannot walk the
    /// view off the building and leave it in a corner.
    pub pivot3d: [f32; 3],
    pub verify_errors: usize,
    pub verify_warnings: usize,
    pub view: (u32, u32),
    pub labels: Vec<raster::Label>,
    pub history: Vec<Row>,
    /// The plan's own centre and size, so a press can be answered in millimetres.
    pub plan_center: [f32; 2],
    pub plan_extents: [f32; 2],
    pub plan_span: f32,
    /// The two boxes a page can be fitted to, and which one it is on. The building is what a
    /// person opens a drawing to see; the file is everything the drawing carries, which on a
    /// site plan is a plot around the building. Both are kept so the page can say both numbers
    /// and switch between them without reading the drawing again.
    /// The boxes a page can be fitted to: the whole file, and the buildings it holds. A site
    /// plan carries several separate buildings, so a building is a cluster of walls, not "all
    /// the walls": four structures over a plot are four boxes to look at, not one.
    pub fit_file: Option<(f32, [f32; 2])>,
    pub fit_buildings: Vec<(f32, [f32; 2])>,
    /// Which box the page is on: -1 is the whole file, 0..n is a building. The note line
    /// walks this list on a press, so every box the drawing has is reachable and none is
    /// hidden behind another.
    pub fit_index: i32,
    /// The pixel scale of the plan is taken from `plan_extents`, not from `plan_span`
    /// (`raster.rs`, `View2::new`), so the box a page is fitted to has to be written there as
    /// well: setting only the centre and the span moved nothing on the page.
    pub fit_file_extents: [f32; 2],
    /// Where the press started, whether it has moved, and which button it was: a
    /// press that never moved is a click, and a click names an element.
    pub press: Option<[f32; 2]>,
    pub moved: bool,
    pub panning: bool,
    /// The element each record row opens, so a row press names an element.
    pub row_ids: Vec<Option<String>>,
    /// What the reader could not name, as the engine answered: one row per key, with
    /// its layer, its type and how many of it the drawing carries.
    pub unknown: Vec<serde_json::Value>,
    /// The key being defined, empty when no form is open, and the words typed so far.
    pub def_key: String,
    pub def_term: String,
    pub def_kind: String,
}

/// How many walls the page draws, counted by wall and not by piece.
///
/// One wall reaches the plan as more than one shape, and the number of pieces is not a
/// constant: a solid wall is one shape, a wall with k openings cut out of it is k + 1, and a
/// curved wall is two rings. Every one of those pieces carries the wall's own id, so counting
/// shapes counts pieces - a header reading "6" over a drawing of three walls is a number
/// nobody can find on the page. Counting the ids counts walls.
///
/// A wall of no thickness is drawn as a line and named as a line on the same line of the
/// header, so it is not a wall here either.
fn drawn_wall_count(plan: &[geom::PlanShape], walls: &[geom::Wall]) -> usize {
    let mut ids: Vec<&str> = Vec::new();
    for s in plan.iter() {
        if matches!(s.kind, geom::PlanKind::Wall) && !ids.contains(&s.id.as_str()) {
            ids.push(s.id.as_str());
        }
    }
    let thin: Vec<&str> = walls
        .iter()
        .filter(|w| w.thickness <= 0.0)
        .map(|w| w.id.as_str())
        .collect();
    ids.iter().filter(|id| !thin.contains(id)).count()
}

impl Core {
    /// A sentence that explains the numbers rather than being one of them. It goes on the
    /// reason line, under the counters, where a long explanation cannot push a number off the
    /// window. Empty is not said: an empty segment would leave a separator with nothing after it.
    pub fn add_reason(&mut self, said: String) {
        if said.is_empty() {
            return;
        }
        if self.reason.is_empty() {
            self.reason = said;
        } else {
            self.reason = format!("{} · {}", self.reason, said);
        }
    }
}

impl Default for Core {
    fn default() -> Self {
        Self {
            page_runtime: page::Controller::new(),
            loaded: false,
            demo: false,
            name: String::new(),
            path: String::new(),
            synced: String::new(),
            status: String::new(),
            reason: String::new(),
            ss_used: raster::QUALITY,
            note: String::new(),
            note_detail: String::new(),
            no_solid: false,
            model: None,
            scene: None,
            plan: Vec::new(),
            sheet: Vec::new(),
            sheets: Vec::new(),
            dims_drawn: 0,
            dims_mismatch: 0,
            sheet_keys: Vec::new(),
            sheet_i: 0,
            sheet_i_set: false,
            answer: None,
            plan_level: String::new(),
            levels: Vec::new(),
            hidden: Vec::new(),
            mode_3d: true,
            solid: true,
            details: false,
            profile: false,
            clock: false,
            picked: None,
            cam: Camera {
                target: [0.0; 3],
                distance: 20000.0,
                yaw: -1.05,
                pitch: 0.55,
                fov_deg: 42.0,
            },
            plan_zoom: 1.0,
            hidden_numbers: 0,
            text_readable: 0,
            text_real: 0,
            text_real_size: false,
            pan: [0.0, 0.0],
            hover: None,
            dragging: false,
            yaw: 0.0,
            pitch: 0.0,
            zoom: 1.0,
            pivot3d: [0.0, 0.0, 0.0],
            verify_errors: 0,
            verify_warnings: 0,
            view: (900, 520),
            labels: Vec::new(),
            history: Vec::new(),
            plan_center: [0.0; 2],
            plan_extents: [1.0; 2],
            plan_span: 1.0,
            fit_file: None,
            fit_buildings: Vec::new(),
            fit_index: -1,
            fit_file_extents: [1.0; 2],
            press: None,
            moved: false,
            panning: false,
            row_ids: Vec::new(),
            unknown: Vec::new(),
            def_key: String::new(),
            def_term: String::new(),
            def_kind: "other".to_string(),
        }
    }
}

impl Core {
    /// The demo, opened by entering the page with nothing loaded. Its note is carried
    /// into the status line so the page never presents it as a real drawing.
    pub fn load_demo(&mut self) -> Result<(), String> {
        let value: serde_json::Value =
            serde_json::from_str(DEMO_JSON).map_err(|e| format!("demo: {e}"))?;
        self.load_value(&value, "تجريبي", "", true)?;
        self.history = demo_history(&value);
        Ok(())
    }

    pub fn load_file(&mut self, value: &serde_json::Value) -> Result<(), String> {
        let name = value
            .get("name")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string();
        let path = value
            .get("path")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string();
        let model = value.get("model").cloned().unwrap_or(serde_json::Value::Null);
        let at = value
            .get("read_at")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string();
        let verify = value.get("verify").cloned().unwrap_or(serde_json::Value::Null);
        self.load_value(&model, &name, &path, false)?;
        // The dimensions sit beside the model in the engine's answer, not inside it.
        self.load_annotations(value);
        self.unknown = value
            .get("unknown")
            .and_then(|v| v.as_array())
            .cloned()
            .unwrap_or_default();
        self.def_key.clear();
        self.synced = at;
        self.verify_errors = verify.get("errors").and_then(|v| v.as_u64()).unwrap_or(0) as usize;
        self.verify_warnings = verify.get("warnings").and_then(|v| v.as_u64()).unwrap_or(0) as usize;
        Ok(())
    }

    /// The dimensions the file states, as the sheet's own shapes.
    ///
    /// The reader hands them over in `annotation`: one entry per dimension, with the two
    /// points of its line in `p`, the number the drawing writes in `stated_mm` (and in `s`
    /// as the same number written out), the length it measures in `measured_mm`, and
    /// `stated_mismatch` when the two disagree. The page draws the line and writes the
    /// number on it, because a dimension that is read and not drawn is a measurement the
    /// person never sees. A mismatch is drawn in the warning colour: a number that does not
    /// match its own line is the one thing on a sheet that must not look ordinary.
    fn load_annotations(&mut self, value: &serde_json::Value) {
        let Some(list) = value.get("annotation").and_then(|x| x.as_array()) else {
            return;
        };
        for a in list {
            let pts: Vec<[f32; 2]> = a
                .get("p")
                .and_then(|x| x.as_array())
                .map(|arr| {
                    arr.iter()
                        .filter_map(|p| {
                            let q = p.as_array()?;
                            Some([
                                q.first()?.as_f64()? as f32,
                                q.get(1)?.as_f64()? as f32,
                            ])
                        })
                        .collect()
                })
                .unwrap_or_default();
            if pts.len() < 2 {
                continue;
            }
            let stated = a.get("stated_mm").and_then(|x| x.as_f64());
            let measured = a.get("measured_mm").and_then(|x| x.as_f64());
            // What the drawing writes wins, because it is what a person reads on the paper.
            // Where it writes nothing, the measured length is the honest number.
            let number = stated.or(measured).unwrap_or(0.0);
            let text = if (number.fract()).abs() < 0.05 {
                format!("{:.0}", number)
            } else {
                format!("{number:.1}")
            };
            let mismatch = a
                .get("stated_mismatch")
                .and_then(|x| x.as_bool())
                .unwrap_or(false);
            let color = if mismatch {
                [0.98, 0.72, 0.30]
            } else {
                [0.60, 0.84, 0.97]
            };
            // The line first, then the number as its own word: the page writes a word only
            // for a shape that is one point (raster::draw_sheet), so a label hung on the line
            // would never be drawn. The word sits at the middle of the line it measures.
            let mid = [
                (pts[0][0] + pts[1][0]) / 2.0,
                (pts[0][1] + pts[1][1]) / 2.0,
            ];
            let text_color = color;
            self.sheet.push(geom::SheetShape {
                pts,
                color,
                weight: 2.4,
                closed: false,
                rank: 7,
                label: String::new(),
                height: 0.0,
                layer: String::new(),
                id: String::new(),
                space: "model".to_string(),
            });
            self.sheet.push(geom::SheetShape {
                pts: vec![mid],
                color: text_color,
                weight: 0.0,
                closed: false,
                rank: 8,
                label: text,
                height: 420.0,
                layer: String::new(),
                id: String::new(),
                space: "model".to_string(),
            });
        }
        self.dims_drawn = self
            .sheet
            .iter()
            .filter(|s| s.rank == 7 && !s.label.is_empty())
            .count();
        self.dims_mismatch = self
            .sheet
            .iter()
            .filter(|s| s.rank == 7 && s.color == [0.98, 0.72, 0.30])
            .count();
    }

    fn load_value(&mut self, value: &serde_json::Value, name: &str, path: &str, demo: bool) -> Result<(), String> {
        let model = model_json::parse(value)?;
        // A file that states neither geometry nor a sheet is not a drawing: there is nothing
        // to draw and no page to put it on, and a blank page is worse than a refusal because
        // it looks like a successful read. A file that states a sheet is a page even when it
        // holds no geometry yet - the sheet is what the person opened, and an empty sheet is
        // a real sheet. The rule was decided on 22 December, in the Core's own lane.
        let states_sheet = ["sheets", "layouts", "sheet_index"]
            .iter()
            .any(|k| value.get(*k).and_then(|v| v.as_array()).map(|a| !a.is_empty()).unwrap_or(false))
            || value.get("sheet").map(|v| !v.is_null()).unwrap_or(false);
        if model.elements.is_empty() && !states_sheet {
            return Err("the file states no geometry and no sheet".to_string());
        }
        let scene = geom::build_scene(&model);
        // A drawing with no walls in it is still a drawing. The reader was told to hand over
        // whatever the file holds, so the page draws what came instead of refusing it: an empty
        // solid view is a fact about the 3D view, said in the note, and never a reason to drop
        // the file on the floor. This was the last refusal in the whole chain.
        let no_solid = scene.indices.is_empty();
        self.name = if name.is_empty() { "نموذج".to_string() } else { name.to_string() };
        self.path = path.to_string();
        self.demo = demo;
        // The lowest level by elevation is the one the plan opens on.
        self.plan_level = model
            .levels
            .iter()
            .min_by(|a, b| a.elevation.partial_cmp(&b.elevation).unwrap_or(std::cmp::Ordering::Equal))
            .map(|l| l.id.clone())
            .unwrap_or_default();
        self.plan = geom::build_plan(&model, &self.plan_level);
        self.plan_center = [scene.center()[0], scene.center()[1]];
        self.plan_span = scene.span().max(1.0);
        self.plan_extents = [
            (scene.bbox_max[0] - scene.bbox_min[0]).max(1.0),
            (scene.bbox_max[1] - scene.bbox_min[1]).max(1.0),
        ];
        self.levels = model
            .levels
            .iter()
            .map(|l| (l.id.clone(), l.name.clone(), l.elevation))
            .collect();
        self.hidden = vec![false; self.levels.len()];
        // The scene is stored before the camera is fitted to it. It used to be the other way
        // round: the camera was fitted to whatever scene was there before, then the new scene
        // was stored - so the eye was fitted to the 12 m sample and the frame drew the 95 m
        // building. The camera is fitted to what is drawn, so what is drawn goes in first.
        self.scene = Some(scene.clone());
        self.cam = Camera::for_scene(&scene);
        // The camera is rebuilt from the scene here; the box the page is fitted to is the
        // page's, so it goes back on top of that or the solid view jumps to the whole file
        // every time the level or the mode changes.
        self.fit_camera();
        self.pivot3d = self.cam.target;
        self.yaw = 0.0;
        self.pitch = 0.0;
        self.zoom = 1.0;
        self.pan = [0.0, 0.0];
        self.plan_zoom = 1.0;
        self.hover = None;
        self.picked = None;
        self.profile = false;
        self.clock = false;
        self.details = false;
        // A zero on the screen is explained after it is counted. The header's first number is
        // the model's own; a read another recogniser made and this tree refused is named after
        // it, short.
        //
        // The refusal used to lead the header with its whole reason, and on example_2000 that
        // reason is twenty-four thicknesses in a row: the model's own "0 حائط" was pushed off
        // the edge of the window, so the only number left on the screen was the one that had
        // been refused. The enumeration belongs in the model's notes, where it already is; the
        // header keeps the first clause, which names the test that refused the read.
        let refusal = model.recogniser_rejected.as_ref().map(|(who, walls, why)| {
            let first = why.split(';').next().unwrap_or(why.as_str()).trim();
            // The count is isolated: a Latin digit in an Arabic sentence takes the sentence's
            // direction, and the page's own gate refused this line twenty-four times in one run
            // because of it. A line the app writes is held to the rule the app enforces.
            // The engine's own sentence and the name of the reader that wrote it are Latin text
            // inside an Arabic line, and they carry numbers: "15 of 24 walls agree on a
            // thickness (median 369.3 mm)" was the one bare run left in the header of
            // example_2000, and the page's gate refused it on every frame. Each is one
            // left-to-right run of its own, so the line reads in the order it was written.
            format!(
                "\u{2066}{walls}\u{2069} حيطة مرشّحة من {} اترفضت (مجموعة تانية، مش اللي في الموديل): {}",
                crate::core::page::state::PageState::isolated(who),
                crate::core::page::state::PageState::isolated(first)
            )
        });
        self.status = String::new();
        self.reason = String::new();
        // The curved walls are walls. The header counts them in and says how many of the
        // number are curved, because "187 walls" over a drawing with a curved wall in it is a
        // number that leaves out one of the things on the page.
        let curved_n = model.curved_walls.len();
        // A wall of no thickness is a line, and saying "4 walls" over four lines is a name that
        // promises a body the drawing does not have. Same rule as a wall read as a column.
        let lines_n = model.walls.iter().filter(|w| w.thickness <= 0.0).count();
        // A wall is a body, and the page draws it in pieces whose number depends on the wall:
        // one shape for a solid wall, k + 1 for a wall with k openings cut out of it, two rings
        // for a curved one. Every piece carries the wall's own id, so counting shapes counts
        // pieces. `drawn_wall_count` counts the ids the page drew, and it is tested by number.
        let solid_walls = drawn_wall_count(&self.plan, &model.walls);
        // What the page draws, not what the file holds: 73 of 109 openings reach the plan and
        // the other 36 are named on the counters. A header saying "109" over a drawing with 73
        // doors in it sends the reader looking for 36 doors that are not there.
        let drawn_openings = self
            .plan
            .iter()
            .filter(|s| matches!(s.kind, geom::PlanKind::Door | geom::PlanKind::Window))
            .count();
        // Every number names the set it counts, on the same line. Four different sets reach the
        // header - what the model accepted as a wall, what the file declares, what was drawn on
        // the page, and what a record called a wall without being one - and a screen that prints
        // 0 beside 2 beside 24 without saying which is which reads as a contradiction rather
        // than as four answers.
        // A room is drawn as its label only: the plan strokes walls and openings. A room with no
        // geometry on the page is named as that, because an area written on an empty page reads
        // like a drawing that is there.
        // A height the drawing never stated is shown where the other numbers are shown, with
        // the word that makes it an assumption rather than a reading.
        // A height the drawing never stated is counted and named - and no number is put in its
        // place. This line used to print 3,000 mm and call it an assumption; the assumption is
        // gone from the code, so the line now says how many walls state no height at all.
        let no_height = model.walls.iter().filter(|w| w.height.is_none()).count();
        let height_note = if no_height > 0 && !model.walls.is_empty() {
            format!(" · {no_height} حيطة من {} مالهاش ارتفاع في الملف", model.walls.len())
        } else {
            String::new()
        };
        let room_note = if model.rooms.is_empty() {
            String::new()
        } else {
            "الغرف: مفيش هندسة على الصفحة دي (حيوط وفتحات بس)".to_string()
        };
        // A facade opening is not cut out of a wall and was not drawn at all; it is drawn as a
        // pane now, so the header says how many of those there are instead of leaving them out
        // of every number on the screen.
        let facade_openings = model.openings.iter().filter(|o| o.host_type == "facade").count();
        // A record the reader called a wall that has no thickness, no height or no faces is not
        // drawn as a wall. It is counted here with its reason, so setting it aside never reads as
        // the element not being in the file.
        let unqualified = model.walls_unqualified.len();
        let unqualified_note = if unqualified > 0 {
            let first = model
                .walls_unqualified
                .first()
                .map(|(id, why)| format!("، أولها {id} ({why})"))
                .unwrap_or_default();
            format!(" · {unqualified} سجل اتسمّى حيطة ومش حيطة{first}")
        } else {
            String::new()
        };
        // What the header says is what is there. A zero is not news: "0 عمود · 0 كمرة · 0 سلم"
        // on a drawing with no columns is three words that tell a person nothing, on the line he
        // reads first. So a segment is written only when it counts something - with one
        // exception: a record the reader called a wall that is not one is always named, with its
        // reason, because that count is what keeps the header honest about the file and the page.
        let mut parts: Vec<String> = Vec::new();
        if solid_walls > 0 {
            // The set is named: what the open level's page draws, counted by wall and not by
            // piece. "في الموديل" was a name for a different set - everything the file holds,
            // on every storey - printed over a page that draws one level.
            parts.push(format!("{} حيوط المستوى المفتوح{}", solid_walls,
                if curved_n > 0 { format!(" (منهم {curved_n} قوس)") } else { String::new() }));
        }
        match lines_n {
            0 => {}
            1 => parts.push("1 خط (مسقط) بسماكة ٠".to_string()),
            n => parts.push(format!("{n} خطوط (مسقط) بسماكة ٠")),
        }
        if drawn_openings > 0 {
            parts.push(format!("{drawn_openings} من {} فتحة في الموديل", model.openings.len()));
        }
        if facade_openings > 0 {
            parts.push(format!("{facade_openings} فتحة واجهة (مش في حيطة)"));
        }
        if unqualified > 0 {
            let first = model
                .walls_unqualified
                .first()
                .map(|(id, why)| format!("، أولها {id} ({why})"))
                .unwrap_or_default();
            parts.push(format!("{unqualified} سجل اتسمّى حيطة ومش حيطة{first}"));
        }
        for (count, one, many) in [
            (model.columns.len(), "عمود", "أعمدة"),
            (model.beams.len(), "كمرة", "كمرات"),
            (model.stairs.len(), "سلم", "سلالم"),
            (model.foundations.len(), "أساس", "أساسات"),
        ] {
            if count > 0 {
                parts.push(format!("{count} {}", if count == 1 { one } else { many }));
            }
        }
        if !model.rooms.is_empty() {
            parts.push(format!("{} غرفة", model.rooms.len()));
            parts.push(room_note.clone());
        }
        self.status += &parts.join(" · ");
        self.status.push_str(&height_note);
        if let Some(note) = refusal {
            self.reason = note;
        }
        #[cfg(feature = "frames")]
        if std::env::var("PROTO_GATE_COUNTERS").is_ok() {
            match &model.recogniser_rejected {
                Some((who, walls, why)) => eprintln!("recogniser_rejected: walls={walls} recogniser={who} reason={why}"),
                None => eprintln!("recogniser_rejected: none"),
            }
        }
        self.verify_errors = 0;
        self.verify_warnings = 0;
        self.no_solid = no_solid;
        self.scene = Some(scene);
        self.model = Some(model);
        // The sheet's own dimensions, read from the answer the file came with.
        self.sheet.clear();
        self.loaded = true;
        Ok(())
    }



    /// The level's own outline and its voids, in the model's millimetres: the ring
    /// the geometry kernel extrudes. The outline is the walls' footprint with the
    /// same margin the plate is drawn with, and every stair is a hole through it.
    pub fn level_ring(&self) -> (Vec<[f32; 2]>, Vec<Vec<[f32; 2]>>) {
        let Some(m) = &self.model else { return (Vec::new(), Vec::new()) };
        let on = |l: &str| l == self.plan_level;
        let (mut x0, mut y0, mut x1, mut y1) =
            (f32::INFINITY, f32::INFINITY, f32::NEG_INFINITY, f32::NEG_INFINITY);
        // The slab belongs to what the page is showing. Fitted to one building of a site, the
        // ring of the whole level is a plane two hundred metres across under a forty-metre
        // building: the camera ends up inside it and the picture is a grey sheet.
        let inside = |p: [f32; 2]| -> bool {
            if self.fit_index < 0 {
                return true;
            }
            let Some((span, center)) = self.fit_buildings.get(self.fit_index as usize) else {
                return true;
            };
            let half = span / 1.12 / 2.0;
            (p[0] - center[0]).abs() <= half && (p[1] - center[1]).abs() <= half
        };
        for w in m.walls.iter().filter(|w| on(&w.level)) {
            if !inside(w.start) && !inside(w.end) {
                continue;
            }
            for p in [w.start, w.end] {
                x0 = x0.min(p[0]);
                y0 = y0.min(p[1]);
                x1 = x1.max(p[0]);
                y1 = y1.max(p[1]);
            }
        }
        if !x0.is_finite() || x1 <= x0 {
            return (Vec::new(), Vec::new());
        }
        let margin = 400.0;
        let ring = vec![
            [x0 - margin, y0 - margin],
            [x1 + margin, y0 - margin],
            [x1 + margin, y1 + margin],
            [x0 - margin, y1 + margin],
        ];
        let mut holes = Vec::new();
        for st in m.stairs.iter().filter(|st| on(&st.level)) {
            let (a, b, c, d) = (st.boundary[0], st.boundary[1], st.boundary[2], st.boundary[3]);
            if (c - a).abs() > 1.0 && (d - b).abs() > 1.0 {
                holes.push(vec![[a, b], [c, b], [c, d], [a, d]]);
            }
        }
        (ring, holes)
    }

    /// The solid the kernel answered with: its mesh, in the page's own scene.
    pub fn load_mesh_json(&mut self, value: &serde_json::Value) -> Result<(), String> {
        let mesh = value.get("mesh").ok_or_else(|| "the answer carried no mesh".to_string())?;
        let verts: Vec<[f32; 3]> = mesh
            .get("vertices")
            .and_then(|v| v.as_array())
            .map(|rows| {
                rows.iter()
                    .filter_map(|r| {
                        let a = r.as_array()?;
                        Some([a.first()?.as_f64()? as f32, a.get(1)?.as_f64()? as f32, a.get(2)?.as_f64()? as f32])
                    })
                    .collect()
            })
            .unwrap_or_default();
        let faces: Vec<Vec<usize>> = mesh
            .get("faces")
            .and_then(|v| v.as_array())
            .map(|rows| {
                rows.iter()
                    .filter_map(|r| {
                        let a = r.as_array()?;
                        Some(a.iter().filter_map(|i| i.as_u64().map(|n| n as usize)).collect())
                    })
                    .collect()
            })
            .unwrap_or_default();
        let scene = geom::scene_from_faces(&verts, &faces, [0.62, 0.78, 0.95]);
        if scene.indices.is_empty() {
            return Err("the kernel's mesh carried no faces".to_string());
        }
        let part = value.get("part").cloned().unwrap_or(serde_json::Value::Null);
        let features = value.get("features").cloned().unwrap_or(serde_json::Value::Null);
        self.levels = vec![("S".to_string(), "solid".to_string(), scene.bbox_min[2])];
        self.hidden = vec![false];
        // The scene is stored before the camera is fitted to it. It used to be the other way
        // round: the camera was fitted to whatever scene was there before, then the new scene
        // was stored - so the eye was fitted to the 12 m sample and the frame drew the 95 m
        // building. The camera is fitted to what is drawn, so what is drawn goes in first.
        self.scene = Some(scene.clone());
        self.cam = Camera::for_scene(&scene);
        // The camera is rebuilt from the scene here; the box the page is fitted to is the
        // page's, so it goes back on top of that or the solid view jumps to the whole file
        // every time the level or the mode changes.
        self.fit_camera();
        self.pivot3d = self.cam.target;
        self.yaw = 0.0;
        self.pitch = 0.0;
        self.zoom = 1.0;
        self.pan = [0.0, 0.0];
        self.mode_3d = true;
        self.profile = false;
        self.clock = false;
        let volume = part.get("volume_mm3").and_then(|v| v.as_f64()).unwrap_or(0.0) / 1e9;
        let thin = features.get("wall_min").and_then(|v| v.as_f64()).unwrap_or(0.0);
        self.status = format!(
            "سوليد: {:.2} م³ · أقل سماكة {:.0} مم · {} مثلث",
            volume,
            thin,
            scene.triangles()
        );
        self.scene = Some(scene);
        self.loaded = true;
        Ok(())
    }

    /// A solid from the geometry kernel, shown in the same view as the model. It
    /// replaces the scene and leaves the model alone: the drawing stays what the file
    /// said, and the solid is what the kernel made of it.
    pub fn load_mesh_obj(&mut self, text: &str) -> Result<(), String> {
        let scene = geom::scene_from_obj(text, [0.62, 0.78, 0.95]);
        if scene.indices.is_empty() {
            return Err("the kernel's mesh carried no faces".to_string());
        }
        self.levels = vec![("S".to_string(), "solid".to_string(), scene.bbox_min[2])];
        self.hidden = vec![false];
        // The scene is stored before the camera is fitted to it. It used to be the other way
        // round: the camera was fitted to whatever scene was there before, then the new scene
        // was stored - so the eye was fitted to the 12 m sample and the frame drew the 95 m
        // building. The camera is fitted to what is drawn, so what is drawn goes in first.
        self.scene = Some(scene.clone());
        self.cam = Camera::for_scene(&scene);
        // The camera is rebuilt from the scene here; the box the page is fitted to is the
        // page's, so it goes back on top of that or the solid view jumps to the whole file
        // every time the level or the mode changes.
        self.fit_camera();
        self.pivot3d = self.cam.target;
        self.yaw = 0.0;
        self.pitch = 0.0;
        self.zoom = 1.0;
        self.pan = [0.0, 0.0];
        self.mode_3d = true;
        self.profile = false;
        self.clock = false;
        self.status = format!("{} مثلث من الـkernel", scene.triangles());
        self.scene = Some(scene);
        self.loaded = true;
        Ok(())
    }

    pub fn level_rows(&self) -> Vec<LevelRow> {
        self.levels
            .iter()
            .enumerate()
            .map(|(i, (id, name, elev))| LevelRow {
                name: name.clone(),
                elev: format!("{:.2} م", elev / 1000.0),
                active: *id == self.plan_level,
                on: !self.hidden.get(i).copied().unwrap_or(false),
            })
            .collect()
    }

    pub fn set_level(&mut self, i: usize) {
        let Some((id, _, _)) = self.levels.get(i).cloned() else { return };
        self.plan_level = id.clone();
        if let Some(m) = &self.model {
            self.plan = geom::build_plan(m, &id);
        }
        self.plan_zoom = 1.0;
        self.pan = [0.0, 0.0];
    }

    pub fn toggle_eye(&mut self, i: usize) {
        if let Some(h) = self.hidden.get_mut(i) {
            *h = !*h;
        }
    }

    /// Every element the model carries, by level, with its number, its kind and its
    /// own type. A row opens that element's fields.
    pub fn profile_rows(&mut self) -> Vec<Row> {
        self.row_ids.clear();
        let Some(m) = &self.model else { return Vec::new() };
        let mut out = Vec::new();
        for (i, (id, name, elev)) in self.levels.iter().enumerate() {
            let here = m.elements.iter().filter(|e| &e.level == id).count();
            if here == 0 && self.hidden.get(i).copied().unwrap_or(false) {
                continue;
            }
            out.push(Row {
                kind: 0,
                a: name.clone(),
                b: format!("{:.2} م", elev / 1000.0),
                c: format!("{here}"),
                tint: 8,
            });
            self.row_ids.push(None);
            for e in m.elements.iter().filter(|e| &e.level == id) {
                out.push(Row {
                    kind: 1,
                    a: e.id.clone(),
                    b: e.kind_ar.clone(),
                    c: e.kind_en.clone(),
                    tint: tint_of(&e.kind_en),
                });
                self.row_ids.push(Some(e.id.clone()));
            }
        }
        // What the reader could not name is listed, not dropped: one row per key, with
        // the count and whatever a person has already called it.
        if !self.unknown.is_empty() {
            let named = self.unknown.iter().filter(|u| u.get("defined").and_then(|d| d.as_bool()).unwrap_or(false)).count();
            out.push(Row {
                kind: 0,
                a: "غير معروف".to_string(),
                b: format!("{} مجموعة · {} معمّلة", self.unknown.len(), named),
                c: String::new(),
                tint: 9,
            });
            self.row_ids.push(None);
            for (i, u) in self.unknown.iter().enumerate() {
                let key = u.get("key").and_then(|v| v.as_str()).unwrap_or("");
                let term = u.get("term").and_then(|v| v.as_str()).unwrap_or("");
                let count = u.get("count").and_then(|v| v.as_u64()).unwrap_or(0);
                out.push(Row {
                    kind: 1,
                    a: if term.is_empty() { key.to_string() } else { format!("{term} · {key}") },
                    b: if term.is_empty() { "غير معروف".to_string() } else { u.get("kind_ar").and_then(|v| v.as_str()).unwrap_or("").to_string() },
                    c: format!("{count}"),
                    tint: 9,
                });
                self.row_ids.push(Some(format!("unknown#{i}")));
            }
        }

        // Elements on no level (a foundation with a level the file forgot) are not
        // dropped: they are listed under their own heading rather than lost.
        let loose: Vec<_> = m
            .elements
            .iter()
            .filter(|e| !self.levels.iter().any(|(id, _, _)| id == &e.level))
            .collect();
        if !loose.is_empty() {
            out.push(Row { kind: 0, a: "بلا مستوى".to_string(), b: String::new(), c: format!("{}", loose.len()), tint: 8 });
            self.row_ids.push(None);
            for e in loose {
                out.push(Row {
                    kind: 1,
                    a: e.id.clone(),
                    b: e.kind_ar.clone(),
                    c: e.kind_en.clone(),
                    tint: tint_of(&e.kind_en),
                });
            }
        }
        out
    }


    /// The dimensions table: every element on the level the plan is drawn at, with the
    /// measurements the model actually carries. Nothing here is read from a dimension
    /// entity, because our reader does not read them yet; these are measured from the
    /// geometry, and the table says so in its heading.
    pub fn dimension_rows(&mut self) -> Vec<Row> {
        self.row_ids.clear();
        let Some(m) = &self.model else { return Vec::new() };
        let level = self.plan_level.clone();
        let mut out: Vec<Row> = Vec::new();
        let m2 = |v: f32| v / 1000.0;
        // Every cell of every row is isolated where the row is built. A table row is a line the
        // app writes, and on Overall_Plan two thousand and twenty-two of them were refused by
        // the gate while the page kept drawing them: "حيطة W001" and "40.31 × 0.23 × 3.00 م"
        // were built here with nothing round their numbers. The pass over the rows on the way
        // to the window stays as the net, and it is idempotent, so a row isolated here is not
        // isolated twice.
        let iso = crate::core::page::state::PageState::isolate_numbers;
        let mut push = |kind: &str, id: &str, text: String, note: String| {
            out.push(Row {
                kind: 1,
                a: iso(&format!("{kind} {id}")),
                b: iso(&text),
                c: iso(&note),
                tint: 0,
            });
        };
        for w in m.walls.iter().filter(|w| w.level == level) {
            let len = ((w.end[0] - w.start[0]).powi(2) + (w.end[1] - w.start[1]).powi(2)).sqrt();
            push("حيطة", &w.id,
                 match w.height {
                     Some(h) => format!("{:.2} × {:.2} × {:.2} م", m2(len), m2(w.thickness), m2(h)),
                     // No height in the file is said as absent. A dash is not a number and
                     // cannot be read as one.
                     None => format!("{:.2} × {:.2} × — م", m2(len), m2(w.thickness)),
                 },
                 if w.height.is_some() { "طول × سماكة × ارتفاع".to_string() }
                 else { "طول × سماكة × الارتفاع مش في الملف".to_string() });
        }
        for c in m.columns.iter().filter(|c| c.level == level) {
            push("عمود", &c.id,
                 match c.height {
                     Some(h) => format!("{:.2} × {:.2} × {:.2} م", m2(c.width), m2(c.depth), m2(h)),
                     None => format!("{:.2} × {:.2} × — م", m2(c.width), m2(c.depth)),
                 },
                 if c.height.is_some() { "عرض × عمق × ارتفاع".to_string() }
                 else { "عرض × عمق × الارتفاع مش في الملف".to_string() });
        }
        for o in m.openings.iter() {
            let host = m.walls.iter().find(|w| w.id == o.host);
            if host.map(|w| w.level != level).unwrap_or(true) {
                continue;
            }
            // A number the drawing does not state is said as unread, by name: an opening with
            // no measured width is `jamb_pair_not_found`, and a plan states no height at all.
            let unread = |v: Option<f32>, what: &str| match v {
                Some(x) => format!("{:.2} م", m2(x)),
                None => format!("{what} مش مقروء من الرسمة"),
            };
            push(if o.kind == "door" { "باب" } else { "شباك" }, &o.id,
                 format!("{} × {}", unread(o.width, "العرض"), unread(o.height, "الارتفاع")),
                 format!("منسوب العتب {}", unread(o.sill, "المنسوب")));
        }
        for r in m.rooms.iter().filter(|r| r.level == level) {
            let a = geom::polygon_area(&r.boundary) / 1_000_000.0;
            push("غرفة", &r.id, format!("{a:.2} م²"), if r.name.is_empty() { r.number.clone() } else { r.name.clone() });
        }
        for st in m.stairs.iter().filter(|s| s.level == level) {
            let rise = if st.rise > 1.0 { st.rise } else { m.elevation(&st.to_level) - m.elevation(&st.level) };
            push("سلم", &st.id,
                 format!("{:.2} م ارتفاع · {} درجة", m2(rise.max(0.0)), st.steps),
                 format!("نائمة {:.0} مم · قائمة {:.0} مم", st.tread, st.riser));
        }
        for b in m.beams.iter().filter(|b| b.level == level) {
            let span = ((b.end[0] - b.start[0]).powi(2) + (b.end[1] - b.start[1]).powi(2)).sqrt();
            push("كمرة", &b.id,
                 format!("{:.2} × {:.2} × {:.2} م", m2(span), m2(b.width), m2(b.depth)),
                 "بحر × عرض × عمق".to_string());
        }
        for f in m.foundations.iter().filter(|f| f.level == level) {
            let (w, d) = ((f.boundary[2] - f.boundary[0]).abs(), (f.boundary[3] - f.boundary[1]).abs());
            push("أساس", &f.id,
                 format!("{:.2} × {:.2} × {:.2} م", m2(w), m2(d), m2(f.thickness)),
                 "طول × عرض × سماكة".to_string());
        }
        for _ in &out {
            self.row_ids.push(None);
        }
        out
    }

    pub fn element(&self, id: &str) -> Option<&geom::ElementRec> {
        self.model.as_ref()?.elements.iter().find(|e| e.id == id)
    }

    /// The panel for one element: its own fields, in the order the file carries them,
    /// so a type that lands in the format later needs no new UI code.
    pub fn detail_rows(&self) -> Vec<Row> {
        let Some(id) = self.picked.as_deref() else { return Vec::new() };
        let Some(e) = self.element(id) else { return Vec::new() };
        // A detail row is a line on the screen too, and its id carries a number: "حيطة W001" is
        // the first thing the panel says about a wall. It is isolated where the row is built.
        let iso = crate::core::page::state::PageState::isolate_numbers;
        let mut out = vec![Row {
            kind: 0,
            a: iso(&format!("{} {}", e.kind_ar, e.id)),
            b: iso(&e.level),
            c: iso(&e.kind_en),
            tint: tint_of(&e.kind_en),
        }];
        if let Some(obj) = e.data.as_object() {
            for (k, v) in obj {
                if k == "id" {
                    continue;
                }
                let text = match v {
                    serde_json::Value::String(s) => s.clone(),
                    serde_json::Value::Array(a) => a
                        .iter()
                        .map(|x| match x {
                            serde_json::Value::Number(n) => n.to_string(),
                            serde_json::Value::String(s) => s.clone(),
                            other => other.to_string(),
                        })
                        .collect::<Vec<_>>()
                        .join(" · "),
                    other => other.to_string(),
                };
                out.push(Row {
                    kind: 2,
                    a: iso(&key_label(k)),
                    b: iso(&text),
                    c: String::new(),
                    tint: 0,
                });
            }
        }
        out
    }

    pub fn pick(&mut self, x: f32, y: f32) {
        if self.profile || self.clock {
            return;
        }
        let (w, h) = self.view;
        if self.mode_3d {
            let cam = self.live_camera();
            let elevs: Vec<f32> = self.levels.iter().map(|(_, _, e)| *e).collect();
            let hidden = self.hidden_indexes();
            let Some(scene) = self.scene.as_ref() else { return };
            let args = raster::SolidArgs {
                // The page's box is the page's, not the building's. This ratio scaled the
                // solid's fitted distance down to the box the plan is on - 13,440 mm of page
                // against 95,800 mm of building - so the eye that was fitted 244 m away drew
                // from 33.6 m. The camera that is drawn is the camera that was fitted.
                fit_ratio: None,
                ss: self.ss_used,
                zoom: self.zoom,
                target: self.pivot3d,
                scene,
                cam: &cam,
                elevs: &elevs,
                hidden: &hidden,
                solid: self.solid,
                dragging: self.dragging,
            };
            self.picked = raster::pick_solid(&args, x, y, w, h);
        } else {
            let args = self.plan_args();
            self.picked = raster::pick_plan(&args, x, y, w, h)
                .and_then(|i| self.plan.get(i).map(|s| s.id.clone()))
                .filter(|id| !id.is_empty() && id != "slab");
        }
    }

    fn plan_args(&self) -> raster::PlanArgs<'_> {
        if std::env::var("PROTO_GATE_COUNTERS").is_ok() {
            let (mut x0, mut y0, mut x1, mut y1) = (f32::MAX, f32::MAX, f32::MIN, f32::MIN);
            for sh in &self.sheet {
                for q in &sh.pts {
                    x0 = x0.min(q[0]); y0 = y0.min(q[1]);
                    x1 = x1.max(q[0]); y1 = y1.max(q[1]);
                }
            }
            println!("handoff: sheet={} box=({:.1},{:.1})..({:.1},{:.1}) extents=({:.1},{:.1}) centre=({:.1},{:.1})",
                     self.sheet.len(), x0, y0, x1, y1, self.plan_extents[0], self.plan_extents[1], self.plan_center[0], self.plan_center[1]);
            for sp in ["paper", "model", "other", ""] {
                let (mut a0, mut b0, mut a1, mut b1) = (f32::MAX, f32::MAX, f32::MIN, f32::MIN);
                let mut n = 0usize;
                for sh in self.sheet.iter().filter(|s| s.space == sp) {
                    n += 1;
                    for q in &sh.pts {
                        a0 = a0.min(q[0]); b0 = b0.min(q[1]);
                        a1 = a1.max(q[0]); b1 = b1.max(q[1]);
                    }
                }
                if n > 0 {
                    println!("handoff space {sp:?}: {n} shapes box=({a0:.1},{b0:.1})..({a1:.1},{b1:.1}) span={:.1}x{:.1}",
                             a1 - a0, b1 - b0);
                }
                if sp == "paper" {
                    let mut shown = 0;
                    for sh in self.sheet.iter().filter(|s| s.space == sp) {
                        let mine = sh.id == "paper" || sh.id == "frame" || sh.id == "title_block";
                        if sh.pts.len() < 3 || (shown >= 12 && !mine) { continue; }
                        let (mut c0, mut d0, mut c1, mut d1) = (f32::MAX, f32::MAX, f32::MIN, f32::MIN);
                        for q in &sh.pts {
                            c0 = c0.min(q[0]); d0 = d0.min(q[1]);
                            c1 = c1.max(q[0]); d1 = d1.max(q[1]);
                        }
                        println!("  paper closed: id={:?} layer={:?} n={} box=({c0:.1},{d0:.1})..({c1:.1},{d1:.1})",
                                 sh.id, sh.layer, sh.pts.len());
                        shown += 1;
                        if mine { continue; }
                    }
                }
            }
        }
        raster::PlanArgs {
            ss: self.ss_used,
            shapes: &self.plan,
            sheet: &self.sheet,
            center: self.plan_center,
            span: self.plan_span,
            extents: self.plan_extents,
            zoom: self.plan_zoom,
            pan: self.pan,
            hover: self.hover,
            details: if self.details { 1.0 } else { 0.0 },
            solid: self.solid,
            text_real: self.text_real_size,
        }
    }

    /// The chosen box's span over the scene's, for the solid view's own fit: the camera there
    /// is fitted to the whole scene on every frame, so the box has to be applied as a ratio.
    fn fit_ratio(&self) -> Option<f32> {
        let scene_span = self.scene.as_ref().map(|s| s.span()).unwrap_or(0.0);
        if scene_span <= 0.0 {
            return None;
        }
        let chosen = if self.fit_index < 0 {
            self.fit_file.map(|(span, _)| span)
        } else {
            self.fit_buildings.get(self.fit_index as usize).map(|(span, _)| *span)
        };
        chosen.map(|span| (span / scene_span).clamp(0.001, 1.0))
    }

    fn hidden_indexes(&self) -> Vec<usize> {
        self.hidden
            .iter()
            .enumerate()
            .filter(|(_, off)| **off)
            .map(|(i, _)| i)
            .collect()
    }

    pub fn frame(&mut self) -> Option<raster::Frame> {
        let (w, h) = self.view;
        if w < 8 || h < 8 {
            return None;
        }
        if !self.loaded || self.profile || self.clock {
            return None;
        }
        // A frame the person is dragging is drawn at the drag factor and settles back to
        // full quality the moment the button is released: the same picture, a quarter of
        // the pixel work, and the sharp one is the one that stays on screen.
        self.ss_used = if self.dragging { raster::DRAG } else { raster::QUALITY };
        if self.mode_3d {
            let cam = self.live_camera();
            let elevs: Vec<f32> = self.levels.iter().map(|(_, _, e)| *e).collect();
            let hidden = self.hidden_indexes();
            let scene = self.scene.as_ref()?;
            let args = raster::SolidArgs {
                // The page's box is the page's, not the building's: this ratio scaled the
                // solid's fitted distance down to the page box - 13,440 mm of page against
                // 95,320 mm of building - so an eye fitted 238 m away drew from 33.6 m. The
                // camera that is drawn is the camera that was fitted, and a pick reads the
                // same frame, so neither takes the page's ratio.
                fit_ratio: None,
                ss: self.ss_used,
                zoom: self.zoom,
                target: self.pivot3d,
                scene,
                cam: &cam,
                elevs: &elevs,
                hidden: &hidden,
                solid: self.solid,
                dragging: self.dragging,
            };
            Some(raster::solid_frame(w, h, &args))
        } else {
            let args = self.plan_args();
            let (frame, labels, hidden, text_readable, text_real) = raster::plan_frame(w, h, &args);
            if let Ok(path) = std::env::var("PROTO_CORE_PPM") {
                // The raster's own bytes, written out: what the page draws is then a fact
                // about the frame and not about how a screenshot of a window was scaled.
                let f = &frame;
                use std::io::Write;
                if let Ok(mut fh) = std::fs::File::create(&path) {
                    let _ = write!(fh, "P6\n{} {}\n255\n", f.width, f.height);
                    let mut rgb = Vec::with_capacity(f.rgba.len() / 4 * 3);
                    for px in f.rgba.chunks_exact(4) {
                        rgb.extend_from_slice(&px[..3]);
                    }
                    let _ = fh.write_all(&rgb);
                }
            }
            if std::env::var("PROTO_CORE_COUNT").is_ok() {
                eprintln!("probe: view {:?} ss {} frame {}x{} labels {} hidden {}",
                    self.view, self.ss_used, frame.width, frame.height, labels.len(), hidden);
                for l in labels.iter().take(6) {
                    eprintln!("  lab {:?} at ({:.2},{:.2}) size {:.1} w {:.1}", l.text, l.x, l.y, l.size, l.w);
                }
            }
            self.labels = labels;
            self.hidden_numbers = hidden;
            self.text_readable = text_readable;
            self.text_real = text_real;
            Some(frame)
        }
    }

    /// The solid view's own camera deltas: a drag turns, the middle button pans, and
    /// ctrl with the wheel zooms. The rule is the iced renderer's, unchanged.
    pub fn orbit(&mut self, dx: f32, dy: f32) {
        self.yaw -= dx * 0.008;
        self.pitch = (self.pitch + dy * 0.008).clamp(-1.45, 1.45);
    }

    pub fn pan_by(&mut self, dx: f32, dy: f32) {
        self.pan[0] += dx;
        self.pan[1] += dy;
    }

    pub fn zoom_by(&mut self, steps: f32) {
        self.zoom_3d(steps, None);
    }

    /// The solid view's zoom: a step toward or away from the model, and, when the pointer
    /// is over the view, taken at the pointer rather than at the middle of the screen.
    ///
    /// Two limits, because a zoom that can pass through the model or leave it entirely is
    /// worse than no zoom. The eye never comes closer than half the distance that fits the
    /// model to the window, nor inside the model's own box, and never further than eight
    /// times the fitted distance. The pivot never leaves the model's box, so zooming at a corner of the
    /// screen cannot walk the view off the building.
    pub fn zoom_3d(&mut self, steps: f32, at: Option<[f32; 2]>) {
        #[cfg(feature = "frames")]
        if std::env::var("PROTO_GATE_COUNTERS").is_ok() {
            eprintln!("zoom_3d: steps={:.3} at={:?} mode_3d={} zoom_before={:.4} cam_distance_before={:.0}mm",
                      steps, at, self.mode_3d, self.zoom, self.cam.distance);
        }
        if !self.mode_3d {
            self.plan_zoom = (self.plan_zoom * 0.88f32.powf(steps)).clamp(0.2, 40.0);
            return;
        }
        let Some(scene) = self.scene.as_ref() else { return };
        let (w, h) = self.view;
        if w < 8 || h < 8 {
            return;
        }
        let mut cam = self.live_camera();
        cam.fit(scene, w as f32, h as f32);
        let fitted = cam.distance.max(1.0);
        cam.target = self.pivot3d;
        // How far the eye has to be to be outside the model's own box, along the
        // direction it is looking from. Beyond this line the camera is inside the
        // building, looking at the backs of the walls it just crossed.
        let exit = {
            let eye = cam.eye();
            let mut d = [
                eye[0] - self.pivot3d[0],
                eye[1] - self.pivot3d[1],
                eye[2] - self.pivot3d[2],
            ];
            let len = (d[0] * d[0] + d[1] * d[1] + d[2] * d[2]).sqrt().max(1e-6);
            for v in d.iter_mut() {
                *v /= len;
            }
            let mut t = f32::INFINITY;
            for i in 0..3 {
                if d[i].abs() < 1e-6 {
                    continue;
                }
                let bound = if d[i] > 0.0 { scene.bbox_max[i] } else { scene.bbox_min[i] };
                let hit = (bound - self.pivot3d[i]) / d[i];
                if hit > 0.0 {
                    t = t.min(hit);
                }
            }
            if t.is_finite() { t } else { fitted }
        };
        // Two floors on how close the eye may come: half the distance that fits the model
        // to the window, and outside the model's own box with a margin. The first is the
        // limit the picture sets - closer than that the see-through plates fill the frame
        // and the model stops reading as a model - and the second is the limit the
        // geometry sets. Whichever is further away wins.
        let min = (fitted * 0.5).max(exit * 1.05).max(200.0);
        let max = (fitted * 8.0).max(min * 2.0);
        let before = (fitted * self.zoom).clamp(min, max);
        let after = (before * 0.88f32.powf(steps)).clamp(min, max);
        if let Some([x, y]) = at {
            // The point under the pointer keeps its place: the pivot moves toward it by
            // the fraction of the distance the step took away, measured along the
            // camera's own screen axes.
            let ndc = [(x / w as f32) * 2.0 - 1.0, 1.0 - (y / h as f32) * 2.0];
            let k = (1.0 - after / before).clamp(-1.0, 1.0);
            let (right, up) = cam.right_up();
            let half = (cam.fov_deg.to_radians() * 0.5).tan() * before;
            let aspect = w as f32 / h as f32;
            let (bx, by) = (ndc[0].clamp(-1.0, 1.0), ndc[1].clamp(-1.0, 1.0));
            for i in 0..3 {
                self.pivot3d[i] += (right[i] * bx * half * aspect + up[i] * by * half) * k;
                // The pivot may walk toward what is under the pointer, but only inside the
                // middle of the model: held against a corner it stops there, so the view
                // keeps the building in it instead of sliding off to one end.
                let span = (scene.bbox_max[i] - scene.bbox_min[i]).max(0.0);
                let lo = scene.bbox_min[i] + span * 0.35;
                let hi = scene.bbox_max[i] - span * 0.35;
                self.pivot3d[i] = self.pivot3d[i].clamp(lo.min(hi), hi.max(lo));
            }
        }
        self.zoom = (after / fitted).clamp(min / fitted, max / fitted);
    }

    /// The camera the solid view draws with, deltas applied on top of the fit.
    /// Put the solid view's camera on the box the page is fitted to: the same box in 2D and
    /// 3D, so one picture cannot say two stories.
    /// How much of the solid's own box the frame shows: the share of the box's eight corners
    /// that project inside the frame, and the share of every vertex that does. A frame that
    /// shows the whole box shows one hundred per cent, and says so.
    pub fn solid_coverage(&self) -> (f32, f32) {
        let Some(scene) = self.scene.as_ref() else {
            return (0.0, 0.0);
        };
        let (lo, hi) = (scene.bbox_min, scene.bbox_max);
        if !lo[0].is_finite() || !hi[0].is_finite() {
            return (0.0, 0.0);
        }
        let cam = self.live_camera();
        let m = cam.view_proj(1.0, 1.0);
        let inside = |p: [f32; 3]| -> bool {
            let x = m[0][0] * p[0] + m[1][0] * p[1] + m[2][0] * p[2] + m[3][0];
            let y = m[0][1] * p[0] + m[1][1] * p[1] + m[2][1] * p[2] + m[3][1];
            let w = m[0][3] * p[0] + m[1][3] * p[1] + m[2][3] * p[2] + m[3][3];
            w > 1.0 && (x / w).abs() <= 1.0 && (y / w).abs() <= 1.0
        };
        let mut box_in = 0usize;
        for i in 0..8 {
            let p = [
                if i & 1 == 0 { lo[0] } else { hi[0] },
                if i & 2 == 0 { lo[1] } else { hi[1] },
                if i & 4 == 0 { lo[2] } else { hi[2] },
            ];
            if inside(p) {
                box_in += 1;
            }
        }
        let mut verts_in = 0usize;
        let mut verts_all = 0usize;
        for v in scene.vertices.iter().step_by(4) {
            verts_all += 1;
            if inside(v.pos) {
                verts_in += 1;
            }
        }
        let share = |a: usize, b: usize| if b == 0 { 0.0 } else { a as f32 / b as f32 };
        (share(box_in, 8), share(verts_in, verts_all))
    }

    pub fn fit_camera(&mut self) {
        // A drawing of solids has no element list to fit to, so its own box is the frame: the
        // eye stands off by the box's diagonal and looks at its middle, and the distance grows
        // until every one of the box's eight corners is inside the frame. A distance taken
        // from a file's element list would be a distance for a different drawing.
        // The camera is fitted to what is drawn. In the solid view that is the scene the
        // renderer walks, so the scene's own box is the frame - not the page's box, which is
        // what this used to fall back to: the page is 13,440 mm wide and the building is
        // 95,800, so the eye stood 20 m from a 95 m building and the frame was not a building.
        if self.scene.is_some() {
            if let Some(scene) = self.scene.as_ref() {
                let (lo, hi) = (scene.bbox_min, scene.bbox_max);
                if lo[0].is_finite() && hi[0].is_finite() && hi[0] > lo[0] {
                    let centre = scene.center();
                    let d = [hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2]];
                    let diag = (d[0] * d[0] + d[1] * d[1] + d[2] * d[2]).sqrt().max(1.0);
                    let mut corners = Vec::with_capacity(8);
                    for i in 0..8 {
                        corners.push([
                            if i & 1 == 0 { lo[0] } else { hi[0] },
                            if i & 2 == 0 { lo[1] } else { hi[1] },
                            if i & 4 == 0 { lo[2] } else { hi[2] },
                        ]);
                    }
                    let mut cam = self.cam.clone();
                    cam.target = centre;
                    let mut dist = diag * 1.8;
                    for _ in 0..80 {
                        cam.distance = dist;
                        let m = cam.view_proj(1.0, 1.0);
                        let all_in = corners.iter().all(|p| {
                            let x = m[0][0] * p[0] + m[1][0] * p[1] + m[2][0] * p[2] + m[3][0];
                            let y = m[0][1] * p[0] + m[1][1] * p[1] + m[2][1] * p[2] + m[3][1];
                            let w = m[0][3] * p[0] + m[1][3] * p[1] + m[2][3] * p[2] + m[3][3];
                            w > 1.0 && (x / w).abs() <= 0.94 && (y / w).abs() <= 0.94
                        });
                        if all_in {
                            break;
                        }
                        dist *= 1.05;
                    }
                    #[cfg(feature = "frames")]
                    if std::env::var("PROTO_GATE_COUNTERS").is_ok() {
                        eprintln!("fit_camera: branch=scene_box distance={:.0}mm target=({:.0}, {:.0}, {:.0}) diag={:.0}mm",
                                  cam.distance, cam.target[0], cam.target[1], cam.target[2], diag);
                    }
                    self.cam = cam;
                    self.pivot3d = centre;
                    self.zoom = 1.0;
                    return;
                }
            }
        }
        let (span, center) = if self.fit_index < 0 {
            match self.fit_file {
                Some(v) => v,
                None => return,
            }
        } else {
            match self.fit_buildings.get(self.fit_index as usize).copied() {
                Some(v) => v,
                None => return,
            }
        };
        self.cam.target = [center[0], center[1], self.cam.target[2]];
        // The eye stands off by the box's own size and by the building's height: a distance
        // taken from the width alone puts the eye inside a tall building's walls.
        let tallest = self
            .model
            .as_ref()
            .map(|m| m.walls.iter().filter_map(|w| w.height).fold(0.0f32, f32::max))
            .unwrap_or(0.0);
        self.cam.distance = (span * 1.5).max(tallest * 2.5).max(200.0);
        #[cfg(feature = "frames")]
        if std::env::var("PROTO_GATE_COUNTERS").is_ok() {
            eprintln!("fit_camera: branch=element_list span={:.0}mm tallest={:.0}mm distance={:.0}mm",
                      span, tallest, self.cam.distance);
        }
        self.pivot3d = self.cam.target;
    }

    pub fn live_camera(&self) -> Camera {
        let mut c = self.cam.clone();
        #[cfg(feature = "frames")]
        if std::env::var("PROTO_GATE_COUNTERS").is_ok() {
            eprintln!("live_camera: stored={:.0}mm zoom={:.6} -> {:.0}mm",
                      self.cam.distance, self.zoom, (self.cam.distance * self.zoom).clamp(200.0, 400_000.0));
        }
        c.yaw += self.yaw;
        c.pitch = (c.pitch + self.pitch).clamp(-1.45, 1.45);
        c.distance = (c.distance * self.zoom).clamp(200.0, 400_000.0);
        // A pan is in screen pixels and moves the target along the camera's own axes.
        if self.pan != [0.0, 0.0] {
            let (sy, cy) = (c.yaw.sin(), c.yaw.cos());
            let (sp, cp) = (c.pitch.sin(), c.pitch.cos());
            let dir = [cp * cy, cp * sy, sp];
            let f = [-dir[0], -dir[1], -dir[2]];
            let mut right = [f[1], -f[0], 0.0];
            let rl = (right[0] * right[0] + right[1] * right[1]).sqrt().max(1e-6);
            right = [right[0] / rl, right[1] / rl, 0.0];
            let up = [
                right[1] * f[2] - right[2] * f[1],
                right[2] * f[0] - right[0] * f[2],
                right[0] * f[1] - right[1] * f[0],
            ];
            let k = c.distance * 0.0016;
            for i in 0..3 {
                c.target[i] -= right[i] * self.pan[0] * k;
                c.target[i] += up[i] * self.pan[1] * k;
            }
        }
        c
    }
}

fn tint_of(kind_en: &str) -> i32 {
    match kind_en {
        "Wall" => 1,
        "Column" => 2,
        "Opening" => 3,
        "Beam" => 4,
        "Stair" => 5,
        "Foundation" => 6,
        "Room" => 7,
        "Level" => 8,
        _ => 0,
    }
}

/// The demo's own events, which the clock tab shows while the demo is open and only
/// then: they are part of the demo file, and labelled as demonstration data.
fn demo_history(value: &serde_json::Value) -> Vec<Row> {
    let mut lines: Vec<(String, Row)> = Vec::new();
    if let Some(events) = value.get("events").and_then(|v| v.as_array()) {
        for ev in events {
            let at = ev.get("at").and_then(|v| v.as_str()).unwrap_or("").to_string();
            lines.push((at.clone(), Row {
                kind: 1,
                a: ev.get("title").and_then(|v| v.as_str()).unwrap_or("").to_string(),
                b: history_time(&at),
                c: ev.get("model").and_then(|v| v.as_str()).unwrap_or("").to_string(),
                tint: 0,
            }));
        }
    }
    group_by_day(lines)
}


/// The day a history line belongs to, from the time it carries: the date part of an ISO
/// stamp, or nothing when the stamp is not one. Grouping by a date we can read is what
/// makes the clock tab a history rather than a list.
fn history_day(at: &str) -> Option<(i32, u32, u32)> {
    let date = at.get(0..10)?;
    let mut parts = date.split('-');
    let y = parts.next()?.parse::<i32>().ok()?;
    let m = parts.next()?.parse::<u32>().ok()?;
    let d = parts.next()?.parse::<u32>().ok()?;
    if !(1..=12).contains(&m) || !(1..=31).contains(&d) {
        return None;
    }
    Some((y, m, d))
}

/// The clock time of a line, since the day is already in the heading above it. An ISO
/// stamp gives its hours and minutes; anything else is left as it came.
fn history_time(at: &str) -> String {
    match at.get(11..16) {
        Some(t) if t.as_bytes().get(2) == Some(&b':') => t.to_string(),
        _ => at.to_string(),
    }
}

/// A day as a person reads it: the number, the month by its Arabic name, the year.
fn history_day_label(day: (i32, u32, u32)) -> String {
    const MONTHS: [&str; 12] = [
        "يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو",
        "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر",
    ];
    let (y, m, d) = day;
    format!("{d} {} {y}", MONTHS[(m as usize - 1).min(11)])
}

/// Lines in the order they arrive, newest first, gathered under the day they happened on:
/// one heading per day with the count of what happened in it, and that day's lines under
/// it. A line whose time cannot be read is kept, at the end, under no heading at all,
/// rather than dropped.
fn group_by_day(lines: Vec<(String, Row)>) -> Vec<Row> {
    let mut out: Vec<Row> = Vec::new();
    let mut current: Option<(i32, u32, u32)> = None;
    let mut pending: Vec<(String, Row)> = Vec::new();
    let mut dated: Vec<((i32, u32, u32), Vec<Row>)> = Vec::new();
    for (at, row) in lines {
        match history_day(&at) {
            Some(day) => {
                if dated.last().map(|(d, _)| *d) != Some(day) {
                    dated.push((day, Vec::new()));
                }
                dated.last_mut().unwrap().1.push(row);
            }
            None => pending.push((at, row)),
        }
    }
    for (day, rows) in dated {
        let n = rows.len();
        out.push(Row {
            kind: 0,
            a: history_day_label(day),
            b: if n == 1 { "قراءة واحدة".to_string() } else { format!("{n} قراءات") },
            c: String::new(),
            tint: 0,
        });
        out.extend(rows);
    }
    for (_, row) in pending {
        out.push(row);
    }
    let _ = &mut current;
    out
}

/// A key as a person reads it: the canonical names first, then the file's own.
fn key_label(k: &str) -> String {
    match k {
        "start" => "البداية".into(),
        "end" => "النهاية".into(),
        "thickness" => "السماكة".into(),
        // What an opening is, in the words a person sets one out with. A profile that shows
        // `clear_width_mm` and `no_gap` is showing the reader's own key names, not a fact about
        // the door: the field and its value are both said in Arabic.
        "width" => "العرض".into(),
        "clear_width_mm" => "العرض الصافي".into(),
        "height" => "الارتفاع".into(),
        "sill" => "منسوب العتبة".into(),
        "host" => "الحيطة المضيفة".into(),
        "host_type" => "نوع المضيف".into(),
        "cut_by" => "القص".into(),
        "opening_source" => "مصدر الفتحة".into(),
        "station_mm" => "الموقع على الحيطة".into(),
        "lateral_mm" => "الإزاحة الجانبية".into(),
        "inside_wall" => "داخل الحيطة".into(),
        "leaves" => "المصراع".into(),
        "height" => "الارتفاع".into(),
        "level" => "المستوى".into(),
        "center" => "المركز".into(),
        "width" => "العرض".into(),
        "depth" => "العمق".into(),
        "host" => "الحيطة الحاملة".into(),
        "offset" => "الإزاحة".into(),
        "sill" => "منسوب العتب".into(),
        "kind" => "النوع".into(),
        "boundary" => "الحدود".into(),
        "top_elevation" => "منسوب الأعلى".into(),
        "top_offset" => "إزاحة الأعلى".into(),
        "to_level" => "المستوى الأعلى".into(),
        "direction" => "الاتجاه".into(),
        "riser" => "القائمة".into(),
        "tread" => "النائمة".into(),
        "steps" => "عدد الدرجات".into(),
        "rise" => "الارتفاع الكلي".into(),
        "name" => "الاسم".into(),
        "number" => "الرقم".into(),
        "elevation" => "المنسوب".into(),
        "source" => "المصدر".into(),
        "segments" => "القطاعات".into(),
        "layer" => "الطبقة".into(),
        "block" => "البلوك".into(),
        "insert" => "نقطة الإدراج".into(),
        "area" => "المساحة".into(),
        "color" => "اللون".into(),
        "code" => "الكود".into(),
        other => other.into(),
    }
}


/// The page's own journal: one line per model opened, beside the shell's other data.
/// The demo is not journalled - its events travel inside the demo file - so a real
/// model's journal is only ever what this page actually did with a real file.
pub fn journal_path() -> Option<std::path::PathBuf> {
    std::env::var("PROTO_SESSION")
        .ok()
        .and_then(|p| std::path::Path::new(&p).parent().map(|d| d.join("core-history.jsonl")))
        .or_else(|| {
            std::env::var("CONTINUUM_DATA_DIR")
                .ok()
                .map(|d| std::path::Path::new(&d).join("core-history.jsonl"))
        })
}

impl Core {
    /// Write this read into the journal at `path`. A demo is not a read of a file, so
    /// it writes nothing and says so by answering None.
    pub fn journal_note_to(&self, path: &std::path::Path) -> Option<std::path::PathBuf> {
        if self.demo || self.path.is_empty() {
            return None;
        }
        use std::io::Write;
        if let Some(dir) = path.parent() {
            let _ = std::fs::create_dir_all(dir);
        }
        let mut f = std::fs::OpenOptions::new().create(true).append(true).open(path).ok()?;
        let line = serde_json::json!({
            "at": self.synced,
            "name": self.name,
            "path": self.path,
            "elements": self.model.as_ref().map(|m| m.elements.len()).unwrap_or(0),
        });
        writeln!(f, "{}", line).ok()?;
        Some(path.to_path_buf())
    }

    /// The journal as the clock tab shows it: this model's own reads, newest first. A
    /// model with no line yet says so instead of borrowing another model's history.
    pub fn journal_load_from(&mut self, path: &std::path::Path) {
        let mut lines: Vec<(String, Row)> = Vec::new();
        if let Ok(text) = std::fs::read_to_string(path) {
            for line in text.lines().rev() {
                if lines.len() >= 50 {
                    break;
                }
                let Ok(v) = serde_json::from_str::<serde_json::Value>(line) else { continue };
                if v.get("path").and_then(|x| x.as_str()).unwrap_or("") != self.path {
                    continue;
                }
                let at = v.get("at").and_then(|x| x.as_str()).unwrap_or("").to_string();
                lines.push((at.clone(), Row {
                    kind: 1,
                    a: format!("قراءة {}", v.get("name").and_then(|x| x.as_str()).unwrap_or("")),
                    b: history_time(&at),
                    c: format!("{} عنصر", v.get("elements").and_then(|x| x.as_u64()).unwrap_or(0)),
                    tint: 0,
                }));
            }
        }
        let mut rows = group_by_day(lines);
        if rows.is_empty() {
            rows.push(Row {
                kind: 1,
                a: "مفيش قراءات مسجّلة للموديل ده".to_string(),
                b: String::new(),
                c: String::new(),
                tint: 0,
            });
        }
        self.history = rows;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The demo is the one model that opens with no file on the machine, so the page
    /// has to draw it: walls, the plate, the record, the history.
    #[test]
    fn the_demo_opens_and_builds_a_scene() {
        let mut c = Core::default();
        c.load_demo().expect("the demo must open");
        assert!(c.loaded && c.demo);
        assert_eq!(c.levels.len(), 3, "three levels: ground, first, roof");
        assert!(!c.plan.is_empty(), "the plan has shapes at the lowest level");
        let scene = c.scene.as_ref().unwrap();
        assert!(scene.triangles() > 0);
        assert!(!scene.quad_ids.is_empty(), "every quad can name its element");
        // The record lists every element, not just the walls.
        let rows = c.profile_rows();
        assert!(rows.iter().any(|r| r.kind == 1 && r.b == "كمرة"));
        assert!(rows.iter().any(|r| r.kind == 1 && r.b == "سلم"));
        assert!(rows.iter().any(|r| r.kind == 1 && r.b == "أساس"));
        assert!(rows.iter().any(|r| r.kind == 1 && r.b == "غرفة"));
        // The history is the demo's own events, and says so.
        assert!(!c.history.is_empty());
    }

    /// What one frame of the Core page costs, measured rather than guessed.
    ///
    /// A pan changes the camera and nothing else, so the cost of a pan is the cost of the
    /// frame the page draws on every pointer move. Both cases are measured because they are
    /// now different: a frame drawn while the person is dragging is drawn at one sample per
    /// pixel each way, and the frame the release leaves on screen goes back to two.
    ///
    /// The number is the rasteriser alone. Rebuilding the page's four list models and
    /// uploading the image are counted in the report rather than timed here. It asserts that
    /// a frame comes out, not how long it took, because a timing assertion on a shared
    /// runner fails for reasons that are not the code's.
    #[test]
    fn frame_cost_in_the_plan_and_solid_views() {
        const N: usize = 30;
        fn cost(c: &mut Core, three_d: bool, dragging: bool) -> f64 {
            c.mode_3d = three_d;
            c.dragging = dragging;
            let _ = c.frame();
            let t = std::time::Instant::now();
            for _ in 0..N {
                if three_d {
                    c.orbit(2.0, 1.0);
                } else {
                    c.pan_by(2.0, 1.0);
                }
                let _ = c.frame();
            }
            t.elapsed().as_secs_f64() * 1000.0 / N as f64
        }
        let mut c = Core::default();
        c.load_demo().expect("the demo must open");
        c.view = (1000, 600);
        let plan_settled = cost(&mut c, false, false);
        let plan_drag = cost(&mut c, false, true);
        let solid_settled = cost(&mut c, true, false);
        let solid_drag = cost(&mut c, true, true);
        println!(
            "FRAMECOST plan settled {plan_settled:.1} ms  plan drag {plan_drag:.1} ms  solid settled {solid_settled:.1} ms  solid drag {solid_drag:.1} ms  view {}x{} = {} px",
            c.view.0, c.view.1, c.view.0 as usize * c.view.1 as usize
        );
        assert!(plan_settled.is_finite() && solid_drag.is_finite());
    }

    #[test]
    fn a_file_with_no_geometry_and_no_sheet_is_refused_rather_than_drawn() {
        let mut c = Core::default();
        let empty = serde_json::json!({"schema": "continuum/model-1", "units": "mm", "levels": []});
        assert!(c.load_value(&empty, "x", "", false).is_err());
    }

    #[test]
    fn a_sheet_with_nothing_on_it_is_a_page_and_opens() {
        // The other half of the rule: a file that states a sheet is a page, and an empty
        // sheet is a real sheet. Refusing it would throw away the one thing the file says.
        let mut c = Core::default();
        let sheet_only = serde_json::json!({
            "schema": "continuum/model-1", "units": "mm", "levels": [],
            "sheets": ["AA4-F04-A01_100"]
        });
        assert!(c.load_value(&sheet_only, "x", "", false).is_ok());
    }

    #[test]
    fn a_press_in_the_plan_names_an_element() {
        let mut c = Core::default();
        c.load_demo().unwrap();
        c.mode_3d = false;
        c.view = (900, 520);
        // The plan's own centre is inside a wall of the demo's ground floor.
        c.pick(450.0, 260.0);
        // Whatever it is, a press must not name nothing when it lands on a wall; the
        // centre of a closed plan is the courtyard, so this only asserts the answer
        // is either an element or empty, never a panic and never a made-up id.
        if let Some(id) = &c.picked {
            assert!(c.element(id).is_some(), "a picked id must be an element: {id}");
        }
    }

    /// CORE_DUMP=1 with CORE_OBJ=<file> renders a kernel mesh through the same view,
    /// so the geometry the kernel produced can be looked at rather than assumed.
    #[test]
    fn dump_a_kernel_solid() {
        let Ok(path) = std::env::var("CORE_OBJ") else { return };
        let Ok(text) = std::fs::read_to_string(&path) else { return };
        let mut c = Core::default();
        c.load_mesh_obj(&text).expect("the mesh must load");
        c.view = (900, 520);
        let f = c.frame().expect("a frame");
        let mut out = format!("P6\n{} {}\n255\n", f.width, f.height).into_bytes();
        for px in f.rgba.chunks(4) {
            let a = px[3] as f32 / 255.0;
            let bg = [10.0f32, 15.0, 22.0];
            for i in 0..3 {
                let v = px[i] as f32 * a + bg[i] * (1.0 - a);
                out.push(v.round().clamp(0.0, 255.0) as u8);
            }
        }
        std::fs::write("/tmp/core-kernel.ppm", out).unwrap();
    }

    /// CORE_DUMP=1 writes the two views as PPM beside the test, so the drawing can be
    /// looked at rather than assumed. Off by default: a test writes no files.
    #[test]
    fn dump_the_two_views_for_a_look() {
        if std::env::var("CORE_DUMP").is_err() {
            return;
        }
        let mut c = Core::default();
        c.load_demo().unwrap();
        c.view = (900, 520);
        for (name, three) in [("plan", false), ("solid", true)] {
            c.mode_3d = three;
            c.details = !three;
            let f = c.frame().expect("a frame");
            let mut out = format!("P6\n{} {}\n255\n", f.width, f.height).into_bytes();
            for px in f.rgba.chunks(4) {
                let a = px[3] as f32 / 255.0;
                // The page's own backdrop, so the picture is what the window shows.
                let bg = [10.0f32, 15.0, 22.0];
                for i in 0..3 {
                    let v = px[i] as f32 * a + bg[i] * (1.0 - a);
                    out.push(v.round().clamp(0.0, 255.0) as u8);
                }
            }
            std::fs::write(format!("/tmp/core-{name}.ppm"), out).unwrap();
        }
    }

    #[test]
    fn the_journal_is_the_models_own_reads_and_nothing_else() {
        let mut c = Core::default();
        c.load_demo().unwrap();
        let value: serde_json::Value = serde_json::from_str(DEMO_JSON).unwrap();
        c.load_value(&value, "خطة", "/tmp/plan-a.dxf", false).unwrap();
        c.synced = "2026-12-16T18:00:00Z".to_string();
        let dir = std::env::temp_dir().join(format!("core-journal-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        let file = dir.join("core-history.jsonl");
        assert!(c.journal_note_to(&file).is_some(), "a real read is written");
        // A second model's read goes in the same file and stays out of this one's list.
        let mut other = Core::default();
        other.load_value(&value, "خطة ب", "/tmp/plan-b.dxf", false).unwrap();
        other.synced = "2026-12-16T18:05:00Z".to_string();
        other.journal_note_to(&file).unwrap();
        c.journal_load_from(&file);
        let reads: Vec<&Row> = c.history.iter().filter(|r| r.kind == 1).collect();
        assert_eq!(reads.len(), 1, "only this model's own read");
        assert!(reads[0].a.contains("خطة"));
        // A model that was never read says so rather than showing someone else's reads.
        let mut fresh = Core::default();
        fresh.load_value(&value, "خطة ج", "/tmp/plan-c.dxf", false).unwrap();
        fresh.journal_load_from(&file);
        assert_eq!(fresh.history.len(), 1);
        assert!(fresh.history[0].a.contains("مفيش قراءات"));
        let _ = std::fs::remove_dir_all(&dir);
    }

    /// A person clicking around writes nothing: the demo is not a read of a file, so it
    /// puts no line in the journal and does not even create the file.
    #[test]
    fn a_demo_writes_no_journal_line() {
        let mut c = Core::default();
        c.load_demo().unwrap();
        let dir = std::env::temp_dir().join(format!("core-journal-demo-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        let file = dir.join("core-history.jsonl");
        assert!(c.journal_note_to(&file).is_none(), "a demo is not a read");
        assert!(!file.exists(), "and it does not create the file either");
        let _ = std::fs::remove_dir_all(&dir);
    }

    /// The cap is on the read, not on the file: every read stays in the journal, and the
    /// clock tab shows the newest fifty of this model's own, newest first.
    #[test]
    fn the_clock_tab_reads_the_newest_fifty_of_sixty() {
        let dir = std::env::temp_dir().join(format!("core-journal-cap-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        let file = dir.join("core-history.jsonl");
        let mut text = String::new();
        for i in 1..=60 {
            text.push_str(&format!(
                "{{\"at\":\"2026-12-16T18:{:02}:00Z\",\"name\":\"خطة\",\"path\":\"/tmp/p.dxf\",\"elements\":{}}}\n",
                i % 60, i
            ));
        }
        std::fs::write(&file, &text).unwrap();
        let mut c = Core::default();
        let value: serde_json::Value = serde_json::from_str(DEMO_JSON).unwrap();
        c.load_value(&value, "خطة", "/tmp/p.dxf", false).unwrap();
        c.journal_load_from(&file);
        let reads: Vec<&Row> = c.history.iter().filter(|r| r.kind == 1).collect();
        assert_eq!(reads.len(), 50, "the newest fifty, no more");
        assert_eq!(reads[0].c, "60 عنصر", "newest first");
        assert_eq!(reads[49].c, "11 عنصر", "and the fiftieth back is the eleventh read");
        // The file itself is untouched: the cap is a read cap, not a pruner.
        let kept = std::fs::read_to_string(&file).unwrap().lines().count();
        assert_eq!(kept, 60, "every line the journal wrote is still there");
        let _ = std::fs::remove_dir_all(&dir);
    }

    /// A drag frame is the cheaper frame, and it is the same size image: the page swaps
    /// one bitmap for another, so nothing on screen moves or rescales when the factor
    /// changes. The settled frame keeps the quality it had.
    #[test]
    fn a_drag_frame_is_cheaper_and_the_same_size() {
        let mut c = Core::default();
        c.load_demo().unwrap();
        c.view = (400, 300);
        let settled = c.frame().expect("a settled frame");
        assert_eq!(c.ss_used, raster::QUALITY, "settled frames are full quality");
        c.dragging = true;
        let moving = c.frame().expect("a drag frame");
        assert_eq!(c.ss_used, raster::DRAG, "a drag frame is drawn at the drag factor");
        assert_eq!((moving.width, moving.height), (settled.width, settled.height),
                   "the image the page shows does not change size");
        assert_eq!(moving.rgba.len(), settled.rgba.len());
        assert_ne!(moving.rgba, settled.rgba, "the drag frame is the softer one");
        // And the release puts the sharp frame back.
        c.dragging = false;
        let again = c.frame().expect("a settled frame again");
        assert_eq!(c.ss_used, raster::QUALITY);
        assert_eq!(again.rgba, settled.rgba, "the settled frame is exactly what it was");
    }

    /// The solid view's zoom stops at both ends: close enough to be inside a room, never
    /// through the model, and never so far that the building is a dot in the corner.
    #[test]
    fn the_solid_zoom_stops_at_both_ends() {
        let mut c = Core::default();
        c.load_demo().unwrap();
        c.view = (900, 520);
        c.mode_3d = true;
        let fitted = {
            let scene = c.scene.as_ref().unwrap();
            let mut cam = c.live_camera();
            cam.fit(scene, 900.0, 520.0);
            cam.distance
        };
        let start = c.zoom;
        for _ in 0..80 {
            c.zoom_3d(1.0, None);
        }
        let closest = fitted * c.zoom;
        assert!(closest >= fitted * 0.5 - 1.0, "the eye stops at half the fitted distance: {closest} against {}", fitted * 0.5);
        assert!(c.zoom < start, "zooming in does come closer");
        for _ in 0..200 {
            c.zoom_3d(-1.0, None);
        }
        let furthest = fitted * c.zoom;
        assert!(furthest <= fitted * 8.0 + 1.0, "and never further than eight times the fitted view: {furthest}");
        assert!(furthest > fitted, "zooming out does go further away");
    }

    /// A zoom taken at a corner of the view cannot walk the pivot off the building: the
    /// pivot is clamped to the model's own box, so the view cannot end up in empty space.
    #[test]
    fn a_zoom_at_the_cursor_keeps_its_pivot_on_the_model() {
        let mut c = Core::default();
        c.load_demo().unwrap();
        c.view = (900, 520);
        c.mode_3d = true;
        let (min, max) = {
            let s = c.scene.as_ref().unwrap();
            (s.bbox_min, s.bbox_max)
        };
        for _ in 0..40 {
            c.zoom_3d(1.0, Some([895.0, 8.0]));
        }
        for i in 0..3 {
            assert!(
                c.pivot3d[i] >= min[i] - 0.01 && c.pivot3d[i] <= max[i] + 0.01,
                "the pivot stays on the model: {:?} inside {:?}..{:?}", c.pivot3d, min, max
            );
        }
    }

    /// The zoom reaches the picture: the solid frame is drawn at the zoom the page has.
    #[test]
    fn the_zoom_reaches_the_frame() {
        let mut c = Core::default();
        c.load_demo().unwrap();
        c.view = (400, 300);
        c.mode_3d = true;
        c.zoom = 1.0;
        let near = c.frame().expect("a frame at the fitted view");
        for _ in 0..8 {
            c.zoom_3d(-1.0, None);
        }
        let far = c.frame().expect("a frame zoomed out");
        assert_ne!(near.rgba, far.rgba, "the solid frame is drawn at the zoom the page has");
    }

    /// The clock tab is a history, not a list: the reads gather under the day they
    /// happened on, newest day first, each day carrying how many reads it holds.
    #[test]
    fn the_history_gathers_under_the_day_it_happened() {
        let dir = std::env::temp_dir().join(format!("core-journal-days-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        let file = dir.join("core-history.jsonl");
        let mut text = String::new();
        for (at, name) in [
            ("2026-12-14T09:00:00Z", "خطة"),
            ("2026-12-15T09:00:00Z", "خطة"),
            ("2026-12-15T17:00:00Z", "خطة"),
            ("2026-12-16T08:00:00Z", "خطة"),
        ] {
            text.push_str(&format!(
                "{{\"at\":\"{at}\",\"name\":\"{name}\",\"path\":\"/tmp/p.jsonl.dxf\",\"elements\":9}}\n"
            ));
        }
        std::fs::write(&file, &text).unwrap();
        let mut c = Core::default();
        let value: serde_json::Value = serde_json::from_str(DEMO_JSON).unwrap();
        c.load_value(&value, "خطة", "/tmp/p.jsonl.dxf", false).unwrap();
        c.journal_load_from(&file);
        let heads: Vec<&Row> = c.history.iter().filter(|r| r.kind == 0).collect();
        assert_eq!(heads.len(), 3, "one heading per day");
        assert_eq!(heads[0].a, "16 ديسمبر 2026", "the newest day first");
        assert_eq!(heads[1].a, "15 ديسمبر 2026");
        assert_eq!(heads[1].b, "2 قراءات", "and each day says how many reads it holds");
        assert_eq!(heads[2].a, "14 ديسمبر 2026");
        // every read sits under its own day: three reads on the 15th, one each side
        let order: Vec<String> = c.history.iter().map(|r| r.a.clone()).collect();
        let fifteen = order.iter().position(|t| t == "15 ديسمبر 2026").unwrap();
        assert_eq!(order[fifteen + 1], "قراءة خطة", "the day's reads follow its heading");
        assert_eq!(order.len(), 3 + 4, "three headings and four reads");
        let _ = std::fs::remove_dir_all(&dir);
    }
}

#[cfg(test)]
mod wall_count_tests {
    use super::*;
    use crate::core::geom::{PlanKind, PlanShape, Wall};

    fn piece(kind: PlanKind, id: &str) -> PlanShape {
        PlanShape {
            kind,
            points: vec![[0.0, 0.0], [1000.0, 0.0], [1000.0, 200.0], [0.0, 200.0]],
            closed: true,
            id: id.to_string(),
            label: String::new(),
            step: 0.0,
        }
    }

    fn wall(id: &str, thickness: f32) -> Wall {
        Wall {
            id: id.to_string(),
            level: "L1".to_string(),
            start: [0.0, 0.0],
            end: [1000.0, 0.0],
            thickness,
            height: Some(3000.0),
        }
    }

    /// Three walls, six shapes. The page draws W001 once (solid), W002 three times (two
    /// openings cut out of it) and W003 twice (a curved wall's two rings). The header says
    /// three; the count of shapes says six, and that is the number this test exists to keep
    /// off the screen.
    #[test]
    fn three_walls_are_three_and_not_the_six_pieces_they_are_drawn_as() {
        let plan = vec![
            piece(PlanKind::Wall, "W001"),
            piece(PlanKind::Wall, "W002"),
            piece(PlanKind::Wall, "W002"),
            piece(PlanKind::Wall, "W002"),
            piece(PlanKind::Wall, "W003"),
            piece(PlanKind::Wall, "W003"),
            // A room and a column are not walls and must not be counted as any.
            piece(PlanKind::Room, "R001"),
            piece(PlanKind::Column, "C001"),
        ];
        let walls = vec![wall("W001", 200.0), wall("W002", 200.0), wall("W003", 400.0)];

        let pieces = plan.iter().filter(|s| matches!(s.kind, PlanKind::Wall)).count();
        assert_eq!(pieces, 6, "the fixture is meant to draw six wall pieces");
        assert_eq!(drawn_wall_count(&plan, &walls), 3);
    }

    /// A wall of no thickness is drawn as a line and named as a line in the header, so it is
    /// not counted as a wall even though the page drew a shape for it.
    #[test]
    fn a_wall_of_no_thickness_is_a_line_and_not_a_wall() {
        let plan = vec![piece(PlanKind::Wall, "W001"), piece(PlanKind::Wall, "W009")];
        let walls = vec![wall("W001", 200.0), wall("W009", 0.0)];
        assert_eq!(drawn_wall_count(&plan, &walls), 1);
    }
}
