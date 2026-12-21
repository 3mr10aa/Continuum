//! Geometry core of the render engine: canonical model -> GPU-ready scene.
//!
//! This file has no dependency outside `std` on purpose. It is the piece the
//! 3D pipeline, the 2D plan and the tests all read from, so it is the one part
//! of the renderer that can be checked on its own, without a window or a GPU.
//!
//! Units are millimetres, Z is up. The canonical model is plan-first (x, y)
//! with a per-level elevation; walls become boxes from elevation to
//! elevation + height, and openings are subtracted from their host wall along
//! its length.

pub const C_WALL: [f32; 3] = [0.78, 0.82, 0.90];
// The frame's orange is an author's colour (#FF6A28 for Claude), not a column's:
// a column takes the neutral element colour, and an author colour only appears
// when the drawing is telling who did what.
pub const C_COLUMN: [f32; 3] = [0.93, 0.94, 0.96];
pub const C_DOOR: [f32; 3] = [0.35, 0.72, 0.68];
pub const C_WINDOW: [f32; 3] = [0.40, 0.62, 0.95];
pub const C_SLAB: [f32; 3] = [0.02, 0.41, 1.0];
/// The selection marker's line colour: the frame's dashed rectangle.
pub const C_MARK: [f32; 3] = [0.55, 0.80, 1.0];
/// The three structural families the frame keeps in the same grey as the walls:
/// a beam is structure under the slab, a stair is a run of treads, and a
/// foundation is below the lowest level.
pub const C_BEAM: [f32; 3] = [0.72, 0.76, 0.86];
pub const C_STAIR: [f32; 3] = [0.80, 0.84, 0.92];
pub const C_FOUND: [f32; 3] = [0.62, 0.66, 0.76];

// ---------------------------------------------------------------- the model

#[derive(Debug, Clone, Default)]
pub struct Level {
    pub id: String,
    pub name: String,
    pub elevation: f32,
}

#[derive(Debug, Clone, Default)]
pub struct Wall {
    pub id: String,
    pub level: String,
    pub start: [f32; 2],
    pub end: [f32; 2],
    pub thickness: f32,
    pub height: f32,
}

#[derive(Debug, Clone, Default)]
pub struct Opening {
    pub id: String,
    pub kind: String, // "door" | "window"
    pub host: String,
    pub offset: f32,
    pub width: f32,
    pub height: f32,
    pub sill: f32,
}

#[derive(Debug, Clone, Default)]
pub struct Column {
    pub id: String,
    pub level: String,
    pub center: [f32; 2],
    pub width: f32,
    pub depth: f32,
    pub height: f32,
}

#[derive(Debug, Clone, Default)]
pub struct Beam {
    pub id: String,
    pub level: String,
    pub start: [f32; 2],
    pub end: [f32; 2],
    pub width: f32,
    pub depth: f32,
    pub top_offset: f32,
}

#[derive(Debug, Clone, Default)]
pub struct Stair {
    pub id: String,
    pub level: String,
    pub to_level: String,
    pub boundary: [f32; 4],
    pub kind: String,
    pub width: f32,
    pub riser: f32,
    pub tread: f32,
    pub steps: u32,
    pub rise: f32,
    pub direction: String,
}

#[derive(Debug, Clone, Default)]
pub struct Foundation {
    pub id: String,
    pub level: String,
    pub kind: String,
    pub boundary: [f32; 4],
    pub thickness: f32,
    pub top_elevation: Option<f32>,
}

/// One element as it sits in the file, kept whole. The details panel reads
/// this object's own keys, so a type that lands in the format later shows up
/// without a line of new UI code.
#[derive(Debug, Clone, Default)]
pub struct Room {
    pub id: String,
    pub level: String,
    pub name: String,
    pub number: String,
    /// The closed boundary, in plan millimetres. The area is computed from it and
    /// never stored: quantities are the store's job, not the engine's.
    pub boundary: Vec<[f32; 2]>,
}

#[derive(Debug, Clone, Default)]
pub struct ElementRec {
    pub id: String,
    pub kind_ar: String,
    pub kind_en: String,
    pub level: String,
    pub data: serde_json::Value,
}

#[derive(Debug, Clone, Default)]
pub struct Model {
    pub elements: Vec<ElementRec>,
    pub schema: String,
    pub units: String,
    pub levels: Vec<Level>,
    pub walls: Vec<Wall>,
    pub openings: Vec<Opening>,
    pub columns: Vec<Column>,
    pub beams: Vec<Beam>,
    pub stairs: Vec<Stair>,
    pub foundations: Vec<Foundation>,
    pub rooms: Vec<Room>,
}

impl Model {
    pub fn elevation(&self, level: &str) -> f32 {
        self.levels
            .iter()
            .find(|l| l.id == level)
            .map(|l| l.elevation)
            .unwrap_or(0.0)
    }
}

// ---------------------------------------------------------------- the scene

#[repr(C)]
#[derive(Debug, Clone, Copy)]
pub struct Vertex {
    pub pos: [f32; 3],
    pub normal: [f32; 3],
    pub color: [f32; 3],
    /// Multiplier on the face alpha. 1 = a normal surface; the slab is lighter
    /// so it reads as the frame's blue plate rather than a wall.
    pub alpha: f32,
    /// 0 = solid, 1 = opening; kept in the vertex so the shader can tint
    /// changed elements without a second buffer.
    pub kind: f32,
}

#[derive(Debug, Clone, Default)]
pub struct Scene {
    pub vertices: Vec<Vertex>,
    pub indices: Vec<u32>,
    /// One entry per quad, in the order the quads were pushed: the polygon of the
    /// file it came from, so a fan's internal edges are not drawn as if they were
    /// edges of the model. Zero means "no face", and then every edge is drawn.
    pub quad_face: Vec<u32>,
    /// One entry per quad, in the order the quads were pushed: the element the
    /// quad belongs to. The page needs it to answer a click in the solid view,
    /// which has no element list of its own. Empty for geometry that is not an
    /// element (a level's plate, its wire box).
    pub quad_ids: Vec<String>,
    pub bbox_min: [f32; 3],
    pub bbox_max: [f32; 3],
}

impl Scene {
    pub fn triangles(&self) -> usize {
        self.indices.len() / 3
    }

    fn push_quad(&mut self, a: [f32; 3], b: [f32; 3], c: [f32; 3], d: [f32; 3], color: [f32; 3], kind: f32, alpha: f32) {
        self.push_quad_of(a, b, c, d, color, kind, alpha, "");
    }

    /// The same quad, with the element it belongs to. A click in the solid view
    /// is answered from this, so every element that is drawn can be named.
    fn push_quad_of(&mut self, a: [f32; 3], b: [f32; 3], c: [f32; 3], d: [f32; 3],
                    color: [f32; 3], kind: f32, alpha: f32, owner: &str) {
        let n = normal(a, b, c);
        let base = self.vertices.len() as u32;
        for p in [a, b, c, d] {
            self.vertices.push(Vertex { pos: p, normal: n, color, kind, alpha });
            self.note(p);
        }
        self.indices.extend_from_slice(&[base, base + 1, base + 2, base, base + 2, base + 3]);
        self.quad_ids.push(owner.to_string());
        self.quad_face.push(0);
    }

    /// A quad that belongs to a polygon of the file, so the fan that fills a face
    /// with more than four corners does not put lines across it.
    fn push_quad_face(&mut self, a: [f32; 3], b: [f32; 3], c: [f32; 3], d: [f32; 3],
                      color: [f32; 3], face: u32, owner: &str) {
        self.push_quad_of(a, b, c, d, color, 0.0, 1.0, owner);
        let n = self.quad_face.len();
        if n > 0 {
            self.quad_face[n - 1] = face;
        }
    }

    fn note(&mut self, p: [f32; 3]) {
        for i in 0..3 {
            if p[i] < self.bbox_min[i] {
                self.bbox_min[i] = p[i];
            }
            if p[i] > self.bbox_max[i] {
                self.bbox_max[i] = p[i];
            }
        }
    }

    pub fn new() -> Self {
        Self {
            vertices: Vec::new(),
            indices: Vec::new(),
            quad_face: Vec::new(),
            quad_ids: Vec::new(),
            bbox_min: [f32::INFINITY; 3],
            bbox_max: [f32::NEG_INFINITY; 3],
        }
    }

    pub fn center(&self) -> [f32; 3] {
        [
            (self.bbox_min[0] + self.bbox_max[0]) * 0.5,
            (self.bbox_min[1] + self.bbox_max[1]) * 0.5,
            (self.bbox_min[2] + self.bbox_max[2]) * 0.5,
        ]
    }

    pub fn span(&self) -> f32 {
        (self.bbox_max[0] - self.bbox_min[0]).max(self.bbox_max[1] - self.bbox_min[1])
    }
}

fn sub(a: [f32; 3], b: [f32; 3]) -> [f32; 3] {
    [a[0] - b[0], a[1] - b[1], a[2] - b[2]]
}

fn cross(a: [f32; 3], b: [f32; 3]) -> [f32; 3] {
    [
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    ]
}

fn normal(a: [f32; 3], b: [f32; 3], c: [f32; 3]) -> [f32; 3] {
    let n = cross(sub(b, a), sub(c, a));
    let l = (n[0] * n[0] + n[1] * n[1] + n[2] * n[2]).sqrt();
    if l < 1e-9 {
        [0.0, 0.0, 1.0]
    } else {
        [n[0] / l, n[1] / l, n[2] / l]
    }
}

fn box_axis(cx: f32, cy: f32, z0: f32, z1: f32, sx: f32, sy: f32) -> [[f32; 3]; 8] {
    let (x0, x1, y0, y1) = (cx - sx, cx + sx, cy - sy, cy + sy);
    [
        [x0, y0, z0], [x1, y0, z0], [x1, y1, z0], [x0, y1, z0],
        [x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1],
    ]
}

/// Box along a plan segment with half thickness `ht`.
fn oriented_box(a: [f32; 2], b: [f32; 2], ht: f32, z0: f32, z1: f32) -> [[f32; 3]; 8] {
    let (dx, dy) = (b[0] - a[0], b[1] - a[1]);
    let l = (dx * dx + dy * dy).sqrt();
    let (ux, uy) = if l < 1e-6 { (1.0, 0.0) } else { (dx / l, dy / l) };
    let (nx, ny) = (-uy * ht, ux * ht);
    [
        [a[0] + nx, a[1] + ny, z0], [b[0] + nx, b[1] + ny, z0],
        [b[0] + nx, b[1] + ny, z1], [a[0] + nx, a[1] + ny, z1],
        [a[0] - nx, a[1] - ny, z0], [b[0] - nx, b[1] - ny, z0],
        [b[0] - nx, b[1] - ny, z1], [a[0] - nx, a[1] - ny, z1],
    ]
}

const BOX_FACES: [[usize; 4]; 6] = [
    [0, 3, 2, 1],
    [4, 5, 6, 7],
    [0, 1, 5, 4],
    [1, 2, 6, 5],
    [2, 3, 7, 6],
    [3, 0, 4, 7],
];

/// One wall split into solid pieces around its hosted openings.
/// Returns (t0, t1, z0, z1, color, kind) along the wall axis.
fn wall_pieces(wall: &Wall, base: f32, openings: &[Opening]) -> Vec<(f32, f32, f32, f32, [f32; 3], f32)> {
    let mut cuts: Vec<(f32, f32, f32, f32, [f32; 3], f32)> = Vec::new();
    let mut hosted: Vec<&Opening> = openings.iter().filter(|o| o.host == wall.id).collect();
    hosted.sort_by(|a, b| a.offset.partial_cmp(&b.offset).unwrap_or(std::cmp::Ordering::Equal));
    for o in hosted {
        let t0 = o.offset;
        let t1 = o.offset + o.width;
        let sill = o.sill;
        let top = o.sill + o.height;
        cuts.push((t0, t1, sill, top, if o.kind == "door" { C_DOOR } else { C_WINDOW }, 1.0));
    }
    let len = {
        let (dx, dy) = (wall.end[0] - wall.start[0], wall.end[1] - wall.start[1]);
        (dx * dx + dy * dy).sqrt()
    };
    let h = wall.height;
    let mut out = Vec::new();
    let mut cursor = 0.0f32;
    for (t0, t1, sill, top, color, kind) in cuts {
        let t0 = t0.max(0.0).min(len);
        let t1 = t1.max(t0).min(len);
        if t0 > cursor {
            out.push((cursor, t0, base, base + h, C_WALL, 0.0));
        }
        if sill > 0.0 {
            out.push((t0, t1, base, base + sill, C_WALL, 0.0));
        }
        if top < h {
            out.push((t0, t1, base + top, base + h, C_WALL, 0.0));
        }
        out.push((t0, t1, base + sill, base + top, color, kind));
        cursor = cursor.max(t1);
    }
    if cursor < len {
        out.push((cursor, len, base, base + h, C_WALL, 0.0));
    }
    out
}

pub fn build_scene(model: &Model) -> Scene {
    let mut s = Scene::new();

    // slab per level, sized to the wall footprint
    let (mut x0, mut y0, mut x1, mut y1) = (f32::INFINITY, f32::INFINITY, f32::NEG_INFINITY, f32::NEG_INFINITY);
    for w in &model.walls {
        for p in [w.start, w.end] {
            x0 = x0.min(p[0]);
            y0 = y0.min(p[1]);
            x1 = x1.max(p[0]);
            y1 = y1.max(p[1]);
        }
    }
    if x0.is_finite() {
        let m = 400.0;
        let (cx, cy) = ((x0 - m + x1 + m) * 0.5, (y0 - m + y1 + m) * 0.5);
        let (sx, sy) = ((x1 - x0) * 0.5 + m, (y1 - y0) * 0.5 + m);
        let levels: Vec<(String, f32)> = if model.levels.is_empty() {
            vec![("L1".to_string(), 0.0)]
        } else {
            model.levels.iter().map(|l| (l.id.clone(), l.elevation)).collect()
        };
        let slab_on = std::env::var("PROTO_NO_SLAB").is_err();
        for (id, elev) in levels {
            // The level's surface: one flat plate at its elevation, not a thin box
            // - the frame draws a floor plane, and edge-on a box reads as a sliver.
            let p = box_axis(cx, cy, elev - 2.0, elev - 2.0, sx, sy);
            if slab_on {
                // The slab keeps its own factor: at the frame's 7% face alpha it would
                // vanish, and Amr chose the blue plate explicitly (12 Dec). 6.0 x 0.07 = 42%.
                s.push_quad(p[0], p[1], p[2], p[3], C_SLAB, 0.0, 6.0);
            }
            // No selection rectangle: Amr chose the blue slab at every level and
            // only the slab (12 Dec, via main). The marker geometry is gone, not
            // hidden behind a variable.
            // The level's own box, wire only: faces at alpha 0 so the edge pass
            // draws the frame's thin outline and nothing fills it.
            let ht = model
                .walls
                .iter()
                .filter(|w| w.level == id)
                .map(|w| w.height)
                .fold(0.0f32, f32::max);
            let ht = if ht > 1.0 { ht } else { 3000.0 };
            let b = box_axis(cx, cy, elev, elev + ht, sx, sy);
            for f in BOX_FACES {
                s.push_quad(b[f[0]], b[f[1]], b[f[2]], b[f[3]], C_WALL, 0.0, 1.0);
            }
        }
    }

    // Beams: a box along the beam's axis, its top at the level plus its offset
    // and its depth hanging under that - the same oriented box the walls use.
    for b in &model.beams {
        let top = model.elevation(&b.level) + b.top_offset;
        let z0 = top - b.depth.max(1.0);
        let bx = oriented_box(b.start, b.end, b.width.max(1.0) * 0.5, z0, top);
        for f in BOX_FACES {
            s.push_quad_of(bx[f[0]], bx[f[1]], bx[f[2]], bx[f[3]], C_BEAM, 0.0, 1.0, &b.id);
        }
    }

    // Stairs: the run is computed, never written. The rise is the difference
    // between the two levels' elevations (or the stair's own rise when it says
    // so), the number of risers is that divided by the riser and rounded, and
    // every tread is drawn at its own height.
    for st in &model.stairs {
        let e0 = model.elevation(&st.level);
        let e1 = if st.to_level.is_empty() { e0 } else { model.elevation(&st.to_level) };
        let rise = if st.rise > 1.0 { st.rise } else { (e1 - e0).max(0.0) };
        if rise <= 1.0 {
            continue;
        }
        let riser = if st.riser > 1.0 { st.riser } else { 175.0 };
        let steps = if st.steps > 0 { st.steps } else { (rise / riser).round().max(1.0) as u32 };
        let tread = if st.tread > 1.0 { st.tread } else { 280.0 };
        let step_rise = rise / steps as f32;
        let (x0, y0, x1, y1) = (st.boundary[0], st.boundary[1], st.boundary[2], st.boundary[3]);
        let along_y = !st.direction.contains('x');
        let (w0, w1) = if along_y { (x0, x1) } else { (y0, y1) };
        let width = if st.width > 1.0 { st.width } else { (w1 - w0).abs() };
        let mid = (w0 + w1) * 0.5;
        for i in 0..steps {
            let z = e0 + step_rise * (i + 1) as f32;
            let a = if along_y { y0 + tread * i as f32 } else { x0 + tread * i as f32 };
            let b2 = a + tread;
            let bx = if along_y {
                oriented_box([mid, a], [mid, b2], width * 0.5, z - step_rise, z)
            } else {
                oriented_box([a, mid], [b2, mid], width * 0.5, z - step_rise, z)
            };
            for f in BOX_FACES {
                s.push_quad_of(bx[f[0]], bx[f[1]], bx[f[2]], bx[f[3]], C_STAIR, 0.0, 1.0, &st.id);
            }
        }
    }

    // Foundations: a slab of its own thickness under the level it sits on.
    for fd in &model.foundations {
        let top = fd.top_elevation.unwrap_or_else(|| model.elevation(&fd.level));
        let (x0, y0, x1, y1) = (fd.boundary[0], fd.boundary[1], fd.boundary[2], fd.boundary[3]);
        let t = fd.thickness.max(1.0);
        let bx = box_axis(
            (x0 + x1) * 0.5,
            (y0 + y1) * 0.5,
            top - t,
            top,
            (x1 - x0).abs() * 0.5,
            (y1 - y0).abs() * 0.5,
        );
        for f in BOX_FACES {
            s.push_quad_of(bx[f[0]], bx[f[1]], bx[f[2]], bx[f[3]], C_FOUND, 0.0, 1.0, &fd.id);
        }
    }

    for w in &model.walls {
        let (dx, dy) = (w.end[0] - w.start[0], w.end[1] - w.start[1]);
        let len = (dx * dx + dy * dy).sqrt();
        if len < 1e-6 {
            continue;
        }
        let (ux, uy) = (dx / len, dy / len);
        let base = model.elevation(&w.level);
        let ht = w.thickness * 0.5;
        for (t0, t1, z0, z1, color, kind) in wall_pieces(w, base, &model.openings) {
            if t1 - t0 < 1e-6 || z1 - z0 < 1e-6 {
                continue;
            }
            let a = [w.start[0] + ux * t0, w.start[1] + uy * t0];
            let b = [w.start[0] + ux * t1, w.start[1] + uy * t1];
            let c = oriented_box(a, b, ht, z0, z1);
            for f in BOX_FACES {
                s.push_quad_of(c[f[0]], c[f[1]], c[f[2]], c[f[3]], color, kind, 1.0, &w.id);
            }
        }
    }

    for col in &model.columns {
        let elev = model.elevation(&col.level);
        let c = box_axis(col.center[0], col.center[1], elev, elev + col.height, col.width * 0.5, col.depth * 0.5);
        for f in BOX_FACES {
            s.push_quad_of(c[f[0]], c[f[1]], c[f[2]], c[f[3]], C_COLUMN, 0.0, 1.0, &col.id);
        }
    }

    s
}

// ------------------------------------------------------------------- camera

#[derive(Debug, Clone)]
pub struct Camera {
    pub target: [f32; 3],
    pub distance: f32,
    pub yaw: f32,
    pub pitch: f32,
    pub fov_deg: f32,
}

impl Camera {
    pub fn for_scene(scene: &Scene) -> Self {
        Self {
            target: scene.center(),
            distance: (scene.span() * 1.5).max(1000.0),
            yaw: -1.05,
            pitch: 0.55,
            fov_deg: 42.0,
        }
    }

    pub fn eye(&self) -> [f32; 3] {
        let c = self.pitch.cos();
        [
            self.target[0] + self.distance * c * self.yaw.cos(),
            self.target[1] + self.distance * c * self.yaw.sin(),
            self.target[2] + self.distance * self.pitch.sin(),
        ]
    }

    /// The camera's right and up axes in world space: what a screen offset is measured
    /// along. A zoom at the cursor needs them, because the point under the pointer has
    /// to keep its place while the eye moves.
    pub fn right_up(&self) -> ([f32; 3], [f32; 3]) {
        let (sy, cy) = (self.yaw.sin(), self.yaw.cos());
        let (sp, cp) = (self.pitch.sin(), self.pitch.cos());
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
        (right, up)
    }

    /// Distance that makes the scene fill a view of this aspect ratio.
    ///
    /// The eight corners of the model are pushed into camera space and each
    /// one gives a lower bound on the distance for both axes; the answer is
    /// the largest bound, so a flat model viewed obliquely still fills the
    /// frame instead of fitting an oversized bounding sphere.
    pub fn fit(&mut self, scene: &Scene, width: f32, height: f32) {
        self.target = scene.center();
        let aspect = if height > 0.0 { width / height } else { 1.0 };
        let tan_v = (self.fov_deg.to_radians() * 0.5).tan();
        let tan_h = tan_v * aspect;

        let dir = [
            self.pitch.cos() * self.yaw.cos(),
            self.pitch.cos() * self.yaw.sin(),
            self.pitch.sin(),
        ];
        let f = [-dir[0], -dir[1], -dir[2]];
        let right = normalize(cross(f, [0.0, 0.0, 1.0]));
        let up = cross(right, f);

        // Real vertices, not the bounding box: a rotated box has empty corners
        // and fitting them leaves the model small in the frame.
        let mut d: f32 = 1.0;
        let stride = (scene.vertices.len() / 20_000).max(1);
        for v in scene.vertices.iter().step_by(stride) {
            let r = sub(v.pos, self.target);
            let s = dot(r, f);
            let need = (dot(r, right).abs() / tan_h).max(dot(r, up).abs() / tan_v) - s;
            if need > d {
                d = need;
            }
        }
        // The frame's own margin: 1.06 fitted the model 10% wider than
        // f_corelayers_all (824 vs 748 px at 1600), so the fit is opened up to
        // the frame's size rather than left at the old constant.
        self.distance = (d * 1.270).max(200.0);
    }

    pub fn orbit(&mut self, dx: f32, dy: f32) {
        self.yaw -= dx * 0.008;
        self.pitch = (self.pitch + dy * 0.008).clamp(-1.45, 1.45);
    }

    pub fn zoom(&mut self, steps: f32) {
        self.distance = (self.distance * 0.88f32.powf(steps)).clamp(500.0, 400_000.0);
    }

    /// Column-major view-projection matrix, the layout WGSL expects.
    pub fn view_proj(&self, width: f32, height: f32) -> [[f32; 4]; 4] {
        let eye = self.eye();
        let f = normalize(sub(self.target, eye));
        let s = normalize(cross(f, [0.0, 0.0, 1.0]));
        let u = cross(s, f);
        let view = [
            [s[0], u[0], -f[0], 0.0],
            [s[1], u[1], -f[1], 0.0],
            [s[2], u[2], -f[2], 0.0],
            [-dot(s, eye), -dot(u, eye), dot(f, eye), 1.0],
        ];
        let aspect = if height > 0.0 { width / height } else { 1.0 };
        let t = 1.0 / (self.fov_deg.to_radians() * 0.5).tan();
        let (near, far) = (10.0f32, 1_000_000.0f32);
        let proj = [
            [t / aspect, 0.0, 0.0, 0.0],
            [0.0, t, 0.0, 0.0],
            [0.0, 0.0, far / (near - far), -1.0],
            [0.0, 0.0, near * far / (near - far), 0.0],
        ];
        mul(proj, view)
    }
}

fn dot(a: [f32; 3], b: [f32; 3]) -> f32 {
    a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
}

fn normalize(v: [f32; 3]) -> [f32; 3] {
    let l = dot(v, v).sqrt();
    if l < 1e-9 {
        [0.0, 0.0, 1.0]
    } else {
        [v[0] / l, v[1] / l, v[2] / l]
    }
}

fn mul(a: [[f32; 4]; 4], b: [[f32; 4]; 4]) -> [[f32; 4]; 4] {
    let mut out = [[0.0f32; 4]; 4];
    for i in 0..4 {
        for j in 0..4 {
            out[i][j] = (0..4).map(|k| a[k][j] * b[i][k]).sum();
        }
    }
    out
}

// ------------------------------------------------------------------- the plan

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum PlanKind {
    Room,
    Slab,
    Wall,
    Column,
    Door,
    Window,
    Stair,
    Beam,
    Foundation,
    /// A dimension, a hatch, a leader or a solid: the drawing's annotation. It is drawn as
    /// lines with its number, never as a solid, and it is the one kind the plan reads straight
    /// from the drawing's own records rather than from the model.
    Annotation,
}

#[derive(Debug, Clone)]
pub struct PlanShape {
    pub kind: PlanKind,
    pub points: Vec<[f32; 2]>,
    /// The element this shape belongs to, so a click can name what it hit.
    pub id: String,
    /// What the plan writes on the shape itself (a room's name and area).
    pub label: String,
    /// A stair's going, in millimetres, so the plan can draw its treads. Zero on
    /// everything that is not a stair.
    pub step: f32,
}

pub const PLAN_CUT_HEIGHT: f32 = 1200.0;

/// Shoelace area in square millimetres, always positive.
pub fn polygon_area(p: &[[f32; 2]]) -> f32 {
    let mut a = 0.0;
    let n = p.len();
    let mut j = n - 1;
    for i in 0..n {
        a += (p[j][0] + p[i][0]) * (p[j][1] - p[i][1]);
        j = i;
    }
    (a * 0.5).abs()
}

/// A plan is a section of the same model at plan height: wall footprints,
/// gaps where doors and windows sit, column footprints.

/// A mesh from the geometry kernel, as the page's own scene.
///
/// The kernel writes OBJ in millimetres with Z up, which is this file's own frame, so
/// nothing is converted: the vertices are read as they are. A face of four corners is
/// a quad; a triangle is kept as a quad with its last corner repeated, which the
/// rasteriser draws as the triangle it is.
pub fn scene_from_obj(text: &str, color: [f32; 3]) -> Scene {
    let mut verts: Vec<[f32; 3]> = Vec::new();
    let mut faces: Vec<Vec<usize>> = Vec::new();
    for line in text.lines() {
        if let Some(rest) = line.strip_prefix("v ") {
            let n: Vec<f32> = rest.split_whitespace().filter_map(|t| t.parse::<f32>().ok()).collect();
            if n.len() >= 3 {
                verts.push([n[0], n[1], n[2]]);
            }
        } else if let Some(rest) = line.strip_prefix("f ") {
            let idx: Vec<usize> = rest
                .split_whitespace()
                .filter_map(|t| t.split('/').next().and_then(|x| x.parse::<i64>().ok()))
                .map(|i| if i > 0 { (i - 1) as usize } else { (verts.len() as i64 + i) as usize })
                .collect();
            if idx.len() >= 3 {
                faces.push(idx);
            }
        }
    }
    scene_from_faces(&verts, &faces, color)
}

/// The same, from vertices and faces already parsed: the JSON the engine's solid
/// route answers with carries them as arrays, and both roads must draw the same way.
pub fn scene_from_faces(verts: &[[f32; 3]], faces: &[Vec<usize>], color: [f32; 3]) -> Scene {
    let mut s = Scene::new();
    for (fi, f) in faces.iter().enumerate() {
        let get = |i: usize| verts.get(i).copied().unwrap_or([0.0; 3]);
        // A fan over the polygon: a triangle is one quad with its last corner
        // repeated, a quad is one quad, and anything larger is fanned. Every piece
        // carries the face's own id, so the fan's internal edges are not drawn.
        for k in 1..f.len().saturating_sub(1) {
            let a = get(f[0]);
            let b = get(f[k]);
            let c = get(f[k + 1]);
            let d = if f.len() == 4 { get(f[3]) } else { c };
            s.push_quad_face(a, b, c, d, color, fi as u32 + 1, "solid");
        }
    }
    s
}

pub fn build_plan(model: &Model, level: &str) -> Vec<PlanShape> {
    let mut out = Vec::new();
    let on_level = |l: &str| level.is_empty() || l == level;
    // The floor plate reads in the plan as a light shade under everything else,
    // taken from the walls' own extents rather than a written rectangle.
    let (mut x0, mut y0, mut x1, mut y1) = (f32::INFINITY, f32::INFINITY, f32::NEG_INFINITY, f32::NEG_INFINITY);
    for w in &model.walls {
        for p in [w.start, w.end] {
            x0 = x0.min(p[0]);
            y0 = y0.min(p[1]);
            x1 = x1.max(p[0]);
            y1 = y1.max(p[1]);
        }
    }
    if x0.is_finite() && x1 > x0 {
        out.push(PlanShape {
            kind: PlanKind::Slab,
            points: vec![[x0, y0], [x1, y0], [x1, y1], [x0, y1]],
            id: String::from("slab"),
            label: String::new(),
            step: 0.0,
        });
    }
    // Rooms: the boundary the file gives, and the area computed from it.
    for r in &model.rooms {
        if !on_level(&r.level) || r.boundary.len() < 3 {
            continue;
        }
        let a = polygon_area(&r.boundary) / 1_000_000.0;
        out.push(PlanShape {
            kind: PlanKind::Room,
            points: r.boundary.clone(),
            id: r.id.clone(),
            label: format!("{} · {:.1} م²", if r.name.is_empty() { &r.number } else { &r.name }, a),
            step: 0.0,
        });
    }
    let level_walls: Vec<&Wall> = model.walls.iter().filter(|w| on_level(&w.level)).collect();
    for w in &model.walls {
        if !on_level(&w.level) {
            continue;
        }
        let (dx, dy) = (w.end[0] - w.start[0], w.end[1] - w.start[1]);
        let len = (dx * dx + dy * dy).sqrt();
        if len < 1e-6 {
            continue;
        }
        let (ux, uy) = (dx / len, dy / len);
        let (nx, ny) = (-uy * w.thickness * 0.5, ux * w.thickness * 0.5);

        // How far each end runs past its own end point: to the far face of the
        // wall it meets. An L corner then closes as one clean square (each wall
        // reaches the other's outer face), and a T runs through to the host's
        // far face. The joint is the walls themselves, not a cap drawn over them.
        let (mut ext_s, mut ext_e) = (0.0f32, 0.0f32);
        for o in level_walls.iter().filter(|o| o.id != w.id) {
            let half = o.thickness * 0.5;
            if seg_dist(w.start, o.start, o.end) <= half + 1.0 {
                ext_s = ext_s.max(half);
            }
            if seg_dist(w.end, o.start, o.end) <= half + 1.0 {
                ext_e = ext_e.max(half);
            }
        }

        // solid runs between openings at cut height
        let mut gaps: Vec<(f32, f32, PlanKind)> = Vec::new();
        for o in model.openings.iter().filter(|o| o.host == w.id) {
            if o.sill < PLAN_CUT_HEIGHT {
                gaps.push((o.offset, o.offset + o.width,
                           if o.kind == "door" { PlanKind::Door } else { PlanKind::Window }));
            }
        }
        gaps.sort_by(|a, b| a.0.partial_cmp(&b.0).unwrap_or(std::cmp::Ordering::Equal));
        let mut cursor = -ext_s;
        for (g0, g1, kind) in gaps {
            if g0 > cursor {
                out.push(PlanShape { kind: PlanKind::Wall, points: quad(w.start, w.end, ux, uy, nx, ny, cursor, g0), id: w.id.clone(), label: String::new(), step: 0.0 });
            }
            out.push(PlanShape { kind, points: quad(w.start, w.end, ux, uy, nx, ny, g0, g1), id: w.id.clone(), label: String::new(), step: 0.0 });
            cursor = cursor.max(g1);
        }
        if cursor < len + ext_e {
            out.push(PlanShape { kind: PlanKind::Wall, points: quad(w.start, w.end, ux, uy, nx, ny, cursor, len + ext_e), id: w.id.clone(), label: String::new(), step: 0.0 });
        }
    }
    // Stairs: the flight's own rectangle, cut at plan height, and the going so
    // the treads can be drawn. The model carries the riser and the rise; the
    // step count is computed from them, never written by hand.
    for st in &model.stairs {
        if !on_level(&st.level) {
            continue;
        }
        let [x0, y0, x1, y1] = st.boundary;
        out.push(PlanShape {
            kind: PlanKind::Stair,
            points: vec![[x0, y0], [x1, y0], [x1, y1], [x0, y1]],
            id: st.id.clone(),
            // A count of zero is not a count: the field may be absent in the model,
            // and a wrong number on a drawing is worse than no number.
            label: if st.steps > 0 {
                format!("{} قائمة", st.steps)
            } else {
                "قائمة".to_string()
            },
            step: st.tread,
        });
    }
    // Beams sit above the cut and the raft below it: both read as hidden work.
    for b in &model.beams {
        if !on_level(&b.level) {
            continue;
        }
        let (dx, dy) = (b.end[0] - b.start[0], b.end[1] - b.start[1]);
        let len = (dx * dx + dy * dy).sqrt();
        if len < 1e-6 {
            continue;
        }
        let (ux, uy) = (dx / len, dy / len);
        let (nx, ny) = (-uy * b.width * 0.5, ux * b.width * 0.5);
        out.push(PlanShape {
            kind: PlanKind::Beam,
            points: quad(b.start, b.end, ux, uy, nx, ny, 0.0, len),
            id: b.id.clone(),
            label: String::new(),
            step: 0.0,
        });
    }
    for f in &model.foundations {
        if !on_level(&f.level) {
            continue;
        }
        let [x0, y0, x1, y1] = f.boundary;
        out.push(PlanShape {
            kind: PlanKind::Foundation,
            points: vec![[x0, y0], [x1, y0], [x1, y1], [x0, y1]],
            id: f.id.clone(),
            label: String::new(),
            step: 0.0,
        });
    }

    for c in &model.columns {
        if !on_level(&c.level) {
            continue;
        }
        let (hw, hd) = (c.width * 0.5, c.depth * 0.5);
        out.push(PlanShape {
            id: c.id.clone(),
            label: String::new(),
            step: 0.0,
            kind: PlanKind::Column,
            points: vec![
                [c.center[0] - hw, c.center[1] - hd],
                [c.center[0] + hw, c.center[1] - hd],
                [c.center[0] + hw, c.center[1] + hd],
                [c.center[0] - hw, c.center[1] + hd],
            ],
        });
    }
    out
}

/// Distance from a point to a segment, in the model's own units. Two wall ends
/// closer than the other wall's half thickness are a joint.
fn seg_dist(p: [f32; 2], a: [f32; 2], b: [f32; 2]) -> f32 {
    let (dx, dy) = (b[0] - a[0], b[1] - a[1]);
    let l2 = dx * dx + dy * dy;
    if l2 < 1e-9 {
        return ((p[0] - a[0]).powi(2) + (p[1] - a[1]).powi(2)).sqrt();
    }
    let t = (((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / l2).clamp(0.0, 1.0);
    let (cx, cy) = (a[0] + dx * t, a[1] + dy * t);
    ((p[0] - cx).powi(2) + (p[1] - cy).powi(2)).sqrt()
}

fn quad(start: [f32; 2], _end: [f32; 2], ux: f32, uy: f32, nx: f32, ny: f32, t0: f32, t1: f32) -> Vec<[f32; 2]> {
    vec![
        [start[0] + ux * t0 + nx, start[1] + uy * t0 + ny],
        [start[0] + ux * t1 + nx, start[1] + uy * t1 + ny],
        [start[0] + ux * t1 - nx, start[1] + uy * t1 - ny],
        [start[0] + ux * t0 - nx, start[1] + uy * t0 - ny],
    ]
}

// -------------------------------------------------------------------- tests

#[cfg(test)]
mod tests {
    use super::*;

    fn sample() -> Model {
        let mut m = Model::default();
        m.schema = "canonical-bim/1".into();
        m.units = "mm".into();
        m.levels.push(Level { id: "L1".into(), name: "Ground".into(), elevation: 0.0 });
        let walls = [
            ("W1", [0.0, 0.0], [12000.0, 0.0]),
            ("W2", [12000.0, 0.0], [12000.0, 8000.0]),
            ("W3", [12000.0, 8000.0], [0.0, 8000.0]),
            ("W4", [0.0, 8000.0], [0.0, 0.0]),
            ("W5", [6000.0, 200.0], [6000.0, 7800.0]),
        ];
        for (id, s, e) in walls {
            m.walls.push(Wall { id: id.into(), level: "L1".into(), start: s, end: e, thickness: 200.0, height: 3000.0 });
        }
        m.openings.push(Opening { id: "O1".into(), kind: "door".into(), host: "W1".into(), offset: 3000.0, width: 900.0, height: 2100.0, sill: 0.0 });
        m.columns.push(Column { id: "C1".into(), level: "L1".into(), center: [400.0, 400.0], width: 300.0, depth: 300.0, height: 3000.0 });
        m
    }

    fn full_sample() -> Model {
        let mut m = Model::default();
        m.schema = "canonical-bim/1".into();
        m.units = "mm".into();
        m.levels.push(Level { id: "L1".into(), name: "Level 1".into(), elevation: 0.0f32 });
        m.walls.push(Wall { id: "W1".into(), level: "L1".into(), start: [0.0f32, 0.0f32], end: [12000.0f32, 0.0f32], thickness: 200.0f32, height: 3000.0f32 });
        m.walls.push(Wall { id: "W2".into(), level: "L1".into(), start: [12000.0f32, 0.0f32], end: [12000.0f32, 8000.0f32], thickness: 200.0f32, height: 3000.0f32 });
        m.walls.push(Wall { id: "W3".into(), level: "L1".into(), start: [12000.0f32, 8000.0f32], end: [0.0f32, 8000.0f32], thickness: 200.0f32, height: 3000.0f32 });
        m.walls.push(Wall { id: "W4".into(), level: "L1".into(), start: [0.0f32, 8000.0f32], end: [0.0f32, 0.0f32], thickness: 200.0f32, height: 3000.0f32 });
        m.walls.push(Wall { id: "W5".into(), level: "L1".into(), start: [6000.0f32, 200.0f32], end: [6000.0f32, 7800.0f32], thickness: 200.0f32, height: 3000.0f32 });
        m.openings.push(Opening { id: "O1".into(), kind: "door".into(), host: "W1".into(), offset: 3000.0f32, width: 900.0f32, height: 2100.0f32, sill: 0.0f32 });
        m.openings.push(Opening { id: "O2".into(), kind: "door".into(), host: "W1".into(), offset: 9000.0f32, width: 900.0f32, height: 2100.0f32, sill: 0.0f32 });
        m.openings.push(Opening { id: "O3".into(), kind: "window".into(), host: "W3".into(), offset: 3000.0f32, width: 1350.0f32, height: 1200.0f32, sill: 900.0f32 });
        m.openings.push(Opening { id: "O4".into(), kind: "window".into(), host: "W3".into(), offset: 9000.0f32, width: 1350.0f32, height: 1200.0f32, sill: 900.0f32 });
        m.columns.push(Column { id: "C1".into(), level: "L1".into(), center: [400.0f32, 400.0f32], width: 300.0f32, depth: 300.0f32, height: 3000.0f32 });
        m.columns.push(Column { id: "C2".into(), level: "L1".into(), center: [11600.0f32, 400.0f32], width: 300.0f32, depth: 300.0f32, height: 3000.0f32 });
        m.columns.push(Column { id: "C3".into(), level: "L1".into(), center: [11600.0f32, 7600.0f32], width: 300.0f32, depth: 300.0f32, height: 3000.0f32 });
        m.columns.push(Column { id: "C4".into(), level: "L1".into(), center: [400.0f32, 7600.0f32], width: 300.0f32, depth: 300.0f32, height: 3000.0f32 });
        m
    }

    #[test]
    fn full_sample_matches_the_python_reference() {
        // plan_model.json is the canonical model the Python renderer drew; the same
        // model must give the same triangle count here, plus the level's own plate:
        // one quad, two triangles, added after that reference was taken because Amr
        // chose a blue slab at every level. So the count is the reference's 288 + 2,
        // and the difference is the plate and nothing else.
        let s = build_scene(&full_sample());
        assert_eq!(s.triangles(), 290, "the reference's 288 and the level's plate");
        assert_eq!(s.vertices.len(), 290 * 2);
        let plate = s.quad_ids.iter().filter(|id| id.is_empty()).count();
        assert!(plate >= 1, "the plate is a quad of its own, not an element");
    }

    #[test]
    fn scene_has_geometry() {
        let s = build_scene(&sample());
        assert!(s.triangles() > 0);
        assert!(s.span() > 10000.0);
    }

    #[test]
    fn camera_projects_centre_to_centre_of_screen() {
        let s = build_scene(&sample());
        let cam = Camera::for_scene(&s);
        let m = cam.view_proj(1600.0, 1000.0);
        let c = cam.target;
        let clip = [
            m[0][0] * c[0] + m[1][0] * c[1] + m[2][0] * c[2] + m[3][0],
            m[0][1] * c[0] + m[1][1] * c[1] + m[2][1] * c[2] + m[3][1],
            m[0][2] * c[0] + m[1][2] * c[1] + m[2][2] * c[2] + m[3][2],
            m[0][3] * c[0] + m[1][3] * c[1] + m[2][3] * c[2] + m[3][3],
        ];
        let ndc = [clip[0] / clip[3], clip[1] / clip[3]];
        assert!(ndc[0].abs() < 1e-3 && ndc[1].abs() < 1e-3, "centre must land at screen centre: {:?}", ndc);
        assert!(clip[3] > 0.0, "target must be in front of the camera");
    }

    #[test]
    fn plan_section_is_solid_where_walls_are() {
        let shapes = build_plan(&sample(), "");
        assert!(shapes.iter().any(|s| s.kind == PlanKind::Wall));
        assert!(shapes.iter().any(|s| s.kind == PlanKind::Door));
        assert!(shapes.iter().any(|s| s.kind == PlanKind::Column));
    }
}

#[cfg(test)]
mod fit_probe {
    use super::*;

    #[test]
    fn probe_fit() {
        let mut m = Model::default();
        m.levels.push(Level { id: "L1".into(), name: "G".into(), elevation: 0.0 });
        m.walls.push(Wall { id: "W1".into(), level: "L1".into(), start: [0.0, 0.0], end: [12000.0, 0.0], thickness: 200.0, height: 3000.0 });
        m.walls.push(Wall { id: "W2".into(), level: "L1".into(), start: [12000.0, 0.0], end: [12000.0, 8000.0], thickness: 200.0, height: 3000.0 });
        m.walls.push(Wall { id: "W3".into(), level: "L1".into(), start: [12000.0, 8000.0], end: [0.0, 8000.0], thickness: 200.0, height: 3000.0 });
        m.walls.push(Wall { id: "W4".into(), level: "L1".into(), start: [0.0, 8000.0], end: [0.0, 0.0], thickness: 200.0, height: 3000.0 });
        let s = build_scene(&m);
        let mut cam = Camera::for_scene(&s);
        let (w, h) = (804.0f32, 224.87f32);
        cam.fit(&s, w, h);
        let m4 = cam.view_proj(w, h);
        let eye = cam.eye();
        let mut max = 0.0f32;
        for v in s.vertices.iter() {
            let p = v.pos;
            let clip = [
                m4[0][0] * p[0] + m4[1][0] * p[1] + m4[2][0] * p[2] + m4[3][0],
                m4[0][1] * p[0] + m4[1][1] * p[1] + m4[2][1] * p[2] + m4[3][1],
                m4[0][3] * p[0] + m4[1][3] * p[1] + m4[2][3] * p[2] + m4[3][3],
            ];
            let ndc = [(clip[0] / clip[2]).abs(), (clip[1] / clip[2]).abs()];
            max = max.max(ndc[0]).max(ndc[1]);
        }
        eprintln!("probe dist {:.1} eye {:?} max_ndc {:.3}", cam.distance, eye, max);
        assert!(max > 0.5);
    }
}
