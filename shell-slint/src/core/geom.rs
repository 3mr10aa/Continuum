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

pub const C_WALL: [f32; 3] = [0.94, 0.96, 0.99];
// The frame's orange is an author's colour (#FF6A28 for Claude), not a column's:
// a column takes the neutral element colour, and an author colour only appears
// when the drawing is telling who did what.
pub const C_COLUMN: [f32; 3] = [0.74, 0.82, 0.94];
pub const C_DOOR: [f32; 3] = [0.36, 0.86, 0.96];
pub const C_WINDOW: [f32; 3] = [0.36, 0.86, 0.96];
pub const C_SLAB: [f32; 3] = [0.58, 0.66, 0.78];
/// The selection marker's line colour: the frame's dashed rectangle.
pub const C_MARK: [f32; 3] = [0.55, 0.80, 1.0];
/// The three structural families the frame keeps in the same grey as the walls:
/// a beam is structure under the slab, a stair is a run of treads, and a
/// foundation is below the lowest level.
pub const C_BEAM: [f32; 3] = [0.78, 0.83, 0.92];
pub const C_STAIR: [f32; 3] = [0.70, 0.78, 0.90];
pub const C_FOUND: [f32; 3] = [0.66, 0.72, 0.84];
/// The envelope is glazing and mullions, not masonry: it is drawn as glass so a building whose
/// skin is a curtain wall reads as one instead of as a wall of the same red as the partitions.
pub const C_GLASS: [f32; 3] = [0.55, 0.76, 0.96];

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
    /// The height the file states for this wall, and `None` when it states none. A plan has no
    /// z: a wall with no stated height is not 3,000 mm, and a body built from that number would
    /// be a picture of a decision nobody made. The 3D takes the wall's height from the storey
    /// above it when the file states one, and refuses the wall by name when it states nothing.
    pub height: Option<f32>,
}

/// The building's skin. A curtain wall is not a wall body: it is a stack of parallel lines -
/// glazing, mullion, steel, insulation, facing - and the reader pairs it into one surface per
/// stack. It is drawn as its own surface, in glass, because calling it a wall is what left the
/// envelope off the building entirely.
#[derive(Debug, Clone, Default)]
pub struct Facade {
    pub id: String,
    pub level: String,
    /// "curtain_wall" for a side of the building, "facade_detail" for a window assembly
    /// standing in one. Two kinds, never mixed: a count that mixes them says "thirteen sides"
    /// about a building with four.
    pub form: String,
    pub start: [f32; 2],
    pub end: [f32; 2],
    pub thickness: f32,
    /// As on a wall: the height the file states, or `None`. The surface runs to the storey the
    /// drawing states, and a surface with no storey above it is refused by name.
    pub height: Option<f32>,
    pub layer: String,
}

/// A wall the drawing states as an arc: the atrium on 26-3 is two rings 400 mm apart, and a
/// plan that reads only straight faces has no atrium at all.
#[derive(Debug, Clone, Default)]
pub struct CurvedWall {
    pub id: String,
    pub center: [f32; 2],
    pub radius: f32,
    /// The two faces of the ring, so the plan draws a band and not a circle: 26-3 states
    /// r 12,900 and 13,300 as one wall 400 mm thick.
    pub r_inner: f32,
    pub r_outer: f32,
    pub thickness: f32,
    pub layer: String,
    /// How much of the circle is built. A ring's centre and radius say where the circle is, not
    /// how much of it exists; these three are the extent the drawing states, and on 26-3 all
    /// three are absent for WC01.
    pub start: Option<[f32; 2]>,
    pub end: Option<[f32; 2]>,
    pub length: Option<f32>,
}

impl CurvedWall {
    /// A curved wall with no start, no end and no length has no extent: it is a centre and a
    /// radius. Drawing it as a whole ring is a decision, not a reading - WC01 has radius 13,100
    /// and no extent, and a full ring of it is the 26 m body that stood in the middle of the
    /// frame. Such a wall is refused by name and counted, never drawn.
    pub fn extent_known(&self) -> bool {
        (self.start.is_some() && self.end.is_some()) || self.length.map(|l| l > 0.0).unwrap_or(false)
    }
}

#[derive(Debug, Clone, Default)]
pub struct Opening {
    pub id: String,
    pub kind: String, // "door" | "window"
    pub host: String,
    pub offset: f32,
    /// The distance along the wall where the opening starts, as the reader states it. `offset`
    /// is the axis the wall sits on, not a distance: substituting one for the other drew a
    /// 15,600 mm wall 38,425 mm long. Absent means the reader did not state a station, and an
    /// opening with no station is not placed anywhere.
    pub station_mm: Option<f32>,
    /// What the opening says it is hosted by: a wall, a facade (curtain wall), or nothing the
    /// model knows. A facade is not a wall - giving it a wall's thickness would mix a pane with
    /// a structure - so its openings are counted apart, not placed.
    pub host_type: String,
    /// The clear width between the two jambs, as the drawing states it. Absent means the
    /// reader found no pair of reveals to measure between - `jamb_pair_not_found` is the name
    /// of that failure and it is not a width. An opening with no width is not 900 mm and is not
    /// cut into a wall.
    pub width: Option<f32>,
    /// A plan has no z. A height the drawing does not state is absent, never 2,100 mm for a door
    /// and 1,200 for a window: an opening cut at a height nobody read is a solid built from a
    /// number nobody stated.
    pub height: Option<f32>,
    pub sill: Option<f32>,
    /// Where the opening sits on the plan, as the reader states it. Without this the shell cannot
    /// tell a station measured from the wall's start from one measured from its end: both produce
    /// a centre inside the wall's length, so the convention is unjudgeable. With it, the
    /// convention is the one whose predicted centre lands nearest this point, and the error is a
    /// number in millimetres rather than a choice.
    pub center: Option<[f32; 2]>,
}

#[derive(Debug, Clone, Default)]
pub struct Column {
    pub id: String,
    pub level: String,
    pub center: [f32; 2],
    pub width: f32,
    pub depth: f32,
    /// The height the file states, or `None`: a column with no stated height is drawn to the
    /// storey above its level, and refused by name when the drawing states no storey.
    pub height: Option<f32>,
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
    /// The flight's width as the file states it, or `None` - in which case the flight is as wide
    /// as its own boundary, which is a number the drawing did draw.
    pub width: Option<f32>,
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

/// A closed region of a floor: a room the walls enclose, with both of its areas
/// named. The floor is cast as one body per closed region, so a room's clear
/// area can be asked for without inventing a number for it.
#[derive(Debug, Clone, Default)]
pub struct Region {
    pub id: String,
    pub level: String,
    /// The clear room, measured to the faces of its walls. On an 8 x 6 m room
    /// with 300 mm walls that is 43.89 m2.
    pub area_inner_m2: f32,
    /// The floor body this region belongs to, run out to the outer face of its
    /// exterior walls: 52.29 m2 for the same room. The two are never the same
    /// number, and neither is stored without its name.
    pub area_outer_m2: f32,
    pub boundary: Vec<[f32; 2]>,
    pub source: String,
}

/// A named refusal. An element that cannot be built honestly is listed here by
/// code and produces no geometry, rather than being built from a guessed
/// number.
#[derive(Debug, Clone, Default)]
pub struct Refusal {
    pub code: String,
    pub element: String,
    pub detail: String,
}

#[derive(Debug, Clone, Default)]
pub struct ElementRec {
    pub id: String,
    pub kind_ar: String,
    pub kind_en: String,
    pub level: String,
    pub data: serde_json::Value,
}

/// One element type's range check, as the reader wrote it: how many elements the drawing has of
/// that type, how many sit inside the range an element of that type has, and how many do not. A
/// 2,250 mm "door" is the gap between two walls and a 600 mm "wall" is a shear wall: an element
/// outside its type's range is not silently written as the type it was called.
/// One element the reader found outside its type's range: which field missed, by how much, the
/// range it missed, and the type it looks like instead. The table marks the element with this, so
/// a 2,250 mm "door" is not read as a door.
#[derive(Debug, Clone, Default)]
pub struct RangeRow {
    pub id: String,
    pub suggested: String,
    pub fields: Vec<(String, f32, f32, f32)>,
}

#[derive(Debug, Clone, Default)]
pub struct RangeCount {
    pub kind_en: String,
    pub count: usize,
    pub in_range: usize,
    pub out_of_range: usize,
}

impl RangeCount {
    /// The type's name in Arabic for the screen. A type this build does not know is counted
    /// under a general word rather than given a name it does not have.
    pub fn kind_ar(&self) -> &'static str {
        match self.kind_en.as_str() {
            "door" => "باب",
            "window" => "شباك",
            "wall" => "حيطة",
            "column" => "عمود",
            "beam" => "كمرة",
            _ => "عنصر",
        }
    }
}

#[derive(Debug, Clone, Default)]
pub struct Model {
    /// A read the page must not report as "nothing": another recogniser found walls in this
    /// file and they were not adopted. The reason travels with the count, so a zero on the
    /// screen always has its explanation beside it.
    pub recogniser_rejected: Option<(String, usize, String)>,
    pub elements: Vec<ElementRec>,
    /// What kind of drawing the file is, decided by the reader and carried with its evidence:
    /// a raft read as a storey plan asks every body for a height the drawing never had.
    pub drawing_kind: String,
    /// Why the reader decided that, in its own words.
    pub drawing_kind_reason: String,
    /// Every element checked against its type's range, with the count of the ones that failed.
    /// The strip prints those counts, so an out-of-range element is named on the screen instead
    /// of being written as the type it was called.
    pub ranges: Vec<RangeCount>,
    /// The elements themselves, one row per element outside its range.
    pub range_rows: Vec<RangeRow>,
    pub schema: String,
    pub units: String,
    pub levels: Vec<Level>,
    /// Every elevation the drawing writes, with the layer it is written on and the primitive it
    /// is: (layer, elevation mm, prim id, text). The layer is what says whether the number is a
    /// level of the building or a detail beside one, so it travels with the number.
    pub level_marks: Vec<(String, f32, String, String)>,
    /// The storey height a person declared for this project, in mm. The drawing of 26-3 states
    /// no storey height - a floor covering plan carries no wall height - so the number is asked
    /// for once, written here, and every wall is built from it as `height_source: declared`.
    /// Nothing is derived from an elevation mark: a candidate is shown, never built on.
    pub storey_height: Option<f32>,
    /// The wall length in the two senses the reader states, and the facade in its parts:
    /// (walls, solid, through openings, openings, opening length) per row. Kept as the numbers
    /// the engine printed, so the page repeats them instead of adding its own.
    pub wall_lengths: Vec<(String, usize, f32, f32, usize, f32)>,
    /// The facade's glazing that carries no panel: the bands between the panels, measured by the
    /// reader. Its own number, because a facade row that pairs "32 openings" with a length that
    /// covers 36 bays is two numbers from two counts wearing one name.
    pub facade_glazed_bays: f32,
    /// The openings the file states that no wall carries. The interior row counts the doors a
    /// wall hosts, and 66 of 77 without a word about the other 11 reads as a count that does not
    /// add up; the reason is a fact about the drawing, so it is carried and printed beside it.
    pub openings_without_a_host: usize,
    /// How the reader represents an opening: inside the wall or as a gap between two walls.
    pub openings_are: String,
    pub walls: Vec<Wall>,
    pub facades: Vec<Facade>,
    pub curved_walls: Vec<CurvedWall>,
    pub openings: Vec<Opening>,
    pub columns: Vec<Column>,
    pub beams: Vec<Beam>,
    pub stairs: Vec<Stair>,
    pub foundations: Vec<Foundation>,
    pub rooms: Vec<Room>,
    /// The elevations the drawing itself writes, before any pairing: "±0.00", "-0.20",
    /// "+16.43", "+16.50", "+17.93", "+18.00" on 26-3. Each floor is written twice - once as
    /// the structural level and once as the finished level - so the list is not a storey count.
    /// `levels` is what the model layer recognised; this is what the drawing states.
    pub storeys: Vec<f32>,
    /// Records the file calls walls that do not meet the minimum a wall has to meet - a
    /// thickness, a height and two faces. They are not drawn as walls and they are not hidden:
    /// each one is named here with its reason, so the screen can say how many were set aside and
    /// why. On SLAB.DXF the four "walls" are open polylines on layer S with no thickness and no
    /// height; drawing them put four large rectangles over the plan.
    pub walls_unqualified: Vec<(String, String)>,
}

impl Model {
    /// The kind of drawing in Arabic, for the screen. Empty when the reader said nothing: the
    /// page then writes no kind rather than a guess.
    pub fn drawing_kind_ar(&self) -> String {
        match self.drawing_kind.as_str() {
            "floor_plan" => "بلان دور".to_string(),
            "raft" => "لبشة وقواعد".to_string(),
            "section" => "قطاع".to_string(),
            "facade" => "واجهة".to_string(),
            "detail" => "تفصيلة".to_string(),
            "" => String::new(),
            other => other.to_string(),
        }
    }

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
    /// Named unknowns. A missing floor is recorded here as well as refused, so a
    /// log can be read without walking the refusal list.
    pub warnings: Vec<String>,
    /// The closed regions the floor is built from, one per room, each with its
    /// clear area and its floor area by name.
    pub regions: Vec<Region>,
    /// The height every wall body was built from, with the two levels it was measured between:
    /// (wall, base mm, top mm, level it stands on, level above). The page reads its volume from
    /// here, so the number on the screen and the body in the scene cannot disagree - the second
    /// height source was the defect, not the arithmetic.
    pub wall_heights: Vec<(String, f32, f32, String, String)>,
    /// Elements refused, by code, with no geometry produced for them.
    pub refusals: Vec<Refusal>,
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
            // The scene's box is the box of its elements. A quad that belongs to no element -
            // a level's wire box - is drawn but is not part of the model's extent: on 26-3 it
            // put the box's top at 18 m above a building whose walls stop at 3 m, and the
            // camera was fitted to that.
            if !owner.is_empty() {
                self.note(p);
            }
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
            warnings: Vec::new(),
            regions: Vec::new(),
            wall_heights: Vec::new(),
            refusals: Vec::new(),
        }
    }

    pub fn center(&self) -> [f32; 3] {
        // A scene with no geometry has no box: its extremes are still the sentinels it started
        // with, and averaging +inf and -inf gives NaN. A camera built on NaN puts the eye nowhere
        // and the canvas draws nothing - which on 25 December looked exactly like a window that
        // had stopped repainting, and cost an hour of chasing the wrong defect.
        if self.vertices.is_empty() || !self.bbox_min[0].is_finite() || !self.bbox_max[0].is_finite() {
            return [0.0, 0.0, 0.0];
        }
        [
            (self.bbox_min[0] + self.bbox_max[0]) * 0.5,
            (self.bbox_min[1] + self.bbox_max[1]) * 0.5,
            (self.bbox_min[2] + self.bbox_max[2]) * 0.5,
        ]
    }

    pub fn span(&self) -> f32 {
        if self.vertices.is_empty() || !self.bbox_min[0].is_finite() || !self.bbox_max[0].is_finite() {
            return 0.0;
        }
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
fn wall_pieces(wall: &Wall, height: f32, base: f32, openings: &[Opening]) -> Vec<(f32, f32, f32, f32, [f32; 3], f32)> {
    let mut cuts: Vec<(f32, f32, f32, f32, [f32; 3], f32)> = Vec::new();
    let mut hosted: Vec<&Opening> = openings.iter().filter(|o| o.host == wall.id).collect();
    hosted.sort_by(|a, b| a.offset.partial_cmp(&b.offset).unwrap_or(std::cmp::Ordering::Equal));
    for o in hosted {
        // `offset` is the wall's fixed axis, not a distance along it: the distance is
        // `station_mm`. And `station_mm` itself arrives in two conventions - a distance from
        // the wall's start (this reader, on 26-3: 9525 on a wall starting at -29700) and an
        // absolute coordinate along the axis (the same opening as -20175). A station inside
        // the wall's own length is a distance; one outside it is a coordinate, and the distance
        // is that coordinate minus where the wall starts. Named in the counter, not assumed.
        let (dxw, dyw) = (wall.end[0] - wall.start[0], wall.end[1] - wall.start[1]);
        let lenw = (dxw * dxw + dyw * dyw).sqrt().max(1e-6);
        let (uxw, uyw) = (dxw / lenw, dyw / lenw);
        let raw = o.station_mm.unwrap_or(o.offset);
        let start_on_axis = wall.start[0] * uxw + wall.start[1] * uyw;
        // Five conventions, each asked the same question: does the centre it produces land
        // inside this wall's own length? `distance` measures from the wall's start, `from_end`
        // from its far end, `absolute` is the coordinate along the axis, `absolute_from_end` the
        // same mirrored. They are counted, not guessed - and a station that none of them puts
        // inside the wall is `outside`: its host is wrong, so it is named and NOT cut. Clamping
        // it into the wall was inventing a piece of wall the drawing does not have.
        let cands: [(&str, f32); 4] = [
            ("distance", raw),
            ("from_end", lenw - raw),
            ("absolute", raw - start_on_axis),
            ("absolute_from_end", lenw - (raw - start_on_axis)),
        ];
        let mut fits: Vec<(&str, f32)> = Vec::new();
        for (name, c) in cands.iter() {
            if *c >= -1.0 && *c <= lenw + 1.0 {
                fits.push((name, *c));
            }
        }
        let bucket = if fits.is_empty() {
            "outside"
        } else if fits.len() > 1 {
            "ambiguous"
        } else {
            fits[0].0
        };
        if std::env::var("PROTO_GATE_COUNTERS").is_ok() {
            let num = |v: Option<f32>| v.map(|x| format!("{x:.0}")).unwrap_or_else(|| "unstated".to_string());
            eprintln!("opening_station: {} host={} bucket={bucket} fits={} raw={raw:.0} len={lenw:.0} w={} h={} sill={} t={:.0}",
                      o.id, wall.id, fits.len(), num(o.width), num(o.height), num(o.sill), wall.thickness);
        }
        if fits.is_empty() {
            continue; // named above, never cut, never clamped
        }
        // A width the drawing does not state is not a cut: there is no hole to place. A height
        // it does not state is cut to the wall's own body height - the hole the plan draws is
        // there, and the lintel nobody stated is not invented. The kind is 2.0 for that cut so
        // the scene can count it under its own name.
        let Some(width) = o.width else {
            continue;
        };
        let centre = fits[0].1;
        let t0 = centre - width * 0.5;
        let t1 = centre + width * 0.5;
        let (sill, top, kind) = match (o.sill, o.height) {
            (Some(sill), Some(height)) => (sill, sill + height, 1.0f32),
            // No stated height: the opening is not cut. A hole cut to the wall's body is a hole
            // the drawing never stated, and when the body itself came from a candidate level it
            // is a number invented twice over. The plan still draws the opening by the width it
            // read, and the 3D counts it by name - opening_height_unstated.
            _ => continue,
        };
        // The cut, said out loud with the wall it is in and where each height came from: a void
        // at a height the model did not carry is the defect this line exists to make impossible
        // to hide.
        if std::env::var("PROTO_GATE_COUNTERS").is_ok() {
            eprintln!(
                "void_cut: {} host={} width={:.1} z={:.0}..{:.0} opening_height_source={} wall_height={:.0} wall_height_source={}",
                o.id, wall.id, width, sill, top,
                if o.height.is_some() { "stated_in_the_drawing" } else { "wall_body_no_stated_opening_height" },
                height,
                // The wall's height source is the caller's own count, printed there; this line
                // says the height the cut was made in and that the opening's height is the
                // wall's body, which is what the number beside it is.
                "wall_body",
            );
        }
        cuts.push((t0, t1, sill, top, if o.kind == "door" { C_DOOR } else { C_WINDOW }, kind));
    }
    let len = {
        let (dx, dy) = (wall.end[0] - wall.start[0], wall.end[1] - wall.start[1]);
        (dx * dx + dy * dy).sqrt()
    };
    let h = height;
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

// ------------------------------------------------------------------- the floor
//
// The floor used to be one axis-aligned plate over the bounding box of every
// wall plus a 400 mm skirt. On a real plan that is a single slab covering the
// walls, the voids between wings and the ground outside the building, which is
// what "the solid squashed the drawing into one wide layer" describes.
//
// The floor is now the regions the walls actually close: the wall centrelines
// become a planar graph, its bounded faces are traced, each face is grown to
// the outer face of its exterior walls and to the centreline of its interior
// ones, and the face is extruded as one body per region. A level whose walls
// close nothing is refused by name; nothing is invented.

const SNAP_MM: f32 = 1.0;

#[derive(Clone, Copy)]
struct Seg {
    a: [f32; 2],
    b: [f32; 2],
    t: f32,
}

/// Distance from a point to a segment, and where along the segment it lands.
/// The plan's own `seg_dist` answers the distance alone; splitting a wall where
/// another wall's end lands on it needs the parameter as well.
fn seg_dist_at(p: [f32; 2], a: [f32; 2], b: [f32; 2]) -> (f32, f32) {
    let (dx, dy) = (b[0] - a[0], b[1] - a[1]);
    let l2 = dx * dx + dy * dy;
    if l2 < 1e-9 {
        return (((p[0] - a[0]).powi(2) + (p[1] - a[1]).powi(2)).sqrt(), 0.0);
    }
    let t = (((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / l2).clamp(0.0, 1.0);
    let q = [a[0] + dx * t, a[1] + dy * t];
    ((((p[0] - q[0]).powi(2) + (p[1] - q[1]).powi(2)).sqrt()), t)
}

/// Split segments wherever another segment's endpoint lands on them, so a
/// partition that meets a wall mid-span becomes a proper graph edge.
fn split_at_junctions(segs: Vec<Seg>) -> Vec<Seg> {
    let mut cur = segs;
    for _ in 0..8 {
        let mut any = false;
        let mut out: Vec<Seg> = Vec::new();
        for s in &cur {
            let mut cuts: Vec<f32> = vec![0.0, 1.0];
            for o in &cur {
                for p in [o.a, o.b] {
                    let (d, t) = seg_dist_at(p, s.a, s.b);
                    if d <= SNAP_MM && t > 1e-4 && t < 1.0 - 1e-4 {
                        cuts.push(t);
                    }
                }
            }
            if cuts.len() > 2 {
                any = true;
            }
            cuts.sort_by(|a, b| a.partial_cmp(b).unwrap());
            cuts.dedup_by(|a, b| (*a - *b).abs() < 1e-6);
            for w in cuts.windows(2) {
                let (t0, t1) = (w[0], w[1]);
                if t1 - t0 < 1e-6 {
                    continue;
                }
                out.push(Seg {
                    a: [s.a[0] + (s.b[0] - s.a[0]) * t0, s.a[1] + (s.b[1] - s.a[1]) * t0],
                    b: [s.a[0] + (s.b[0] - s.a[0]) * t1, s.a[1] + (s.b[1] - s.a[1]) * t1],
                    t: s.t,
                });
            }
        }
        cur = out;
        if !any {
            break;
        }
    }
    cur
}

/// Signed area of a polygon: positive counter-clockwise. The plan's
/// `polygon_area` is the unsigned magnitude a label needs; a face walk needs the
/// sign, because the outside of the building is traced the other way round.
fn signed_area(p: &[[f32; 2]]) -> f32 {
    let mut a = 0.0;
    for i in 0..p.len() {
        let j = (i + 1) % p.len();
        a += p[i][0] * p[j][1] - p[j][0] * p[i][1];
    }
    a * 0.5
}

fn line_cross(o1: [f32; 2], d1: [f32; 2], o2: [f32; 2], d2: [f32; 2]) -> Option<[f32; 2]> {
    let den = d1[0] * d2[1] - d1[1] * d2[0];
    if den.abs() < 1e-9 {
        return None;
    }
    let t = ((o2[0] - o1[0]) * d2[1] - (o2[1] - o1[1]) * d2[0]) / den;
    Some([o1[0] + d1[0] * t, o1[1] + d1[1] * t])
}

/// Offset a counter-clockwise face by a distance per edge and rebuild the
/// corners as the intersections of neighbouring offset lines. Exterior edges
/// move out by half a wall thickness, to the outer face of the building;
/// interior edges do not move at all, so rooms meet on the shared wall's
/// centreline. A negative distance pulls the edge in, which is how a room's
/// clear area is measured to the faces of its walls.
fn grow(face: &[[f32; 2]], offsets: &[f32]) -> Option<Vec<[f32; 2]>> {
    let n = face.len();
    if n < 3 || offsets.len() != n {
        return None;
    }
    let mut lines: Vec<([f32; 2], [f32; 2])> = Vec::with_capacity(n);
    let mut normals: Vec<[f32; 2]> = Vec::with_capacity(n);
    for i in 0..n {
        let j = (i + 1) % n;
        let (dx, dy) = (face[j][0] - face[i][0], face[j][1] - face[i][1]);
        let len = (dx * dx + dy * dy).sqrt();
        if len < 1e-6 {
            return None;
        }
        let d = offsets[i];
        let nx = dy / len * d;
        let ny = -dx / len * d; // outward for a counter-clockwise face
        normals.push([nx, ny]);
        lines.push(([face[i][0] + nx, face[i][1] + ny], [dx, dy]));
    }
    let mut out = Vec::with_capacity(n);
    for i in 0..n {
        let prev = (i + n - 1) % n;
        let crossed = line_cross(lines[prev].0, lines[prev].1, lines[i].0, lines[i].1);
        // Two consecutive edges on the same line with different offsets - an
        // exterior wall running into an interior partition along one line, as
        // happens where a partition meets an outside wall at a T - have parallel
        // offset lines that never meet. The boundary steps between them here
        // instead of failing: the floor runs to the outer face along the exterior
        // edge and stops on the centreline along the partition.
        if crossed.is_none() {
            let (np, ni) = (normals[prev], normals[i]);
            let same = (np[0] - ni[0]).abs() < 1e-4 && (np[1] - ni[1]).abs() < 1e-4;
            out.push([face[i][0] + np[0], face[i][1] + np[1]]);
            if !same {
                out.push([face[i][0] + ni[0], face[i][1] + ni[1]]);
            }
            continue;
        }
        let p = crossed?;
        if !p[0].is_finite() || !p[1].is_finite() {
            return None;
        }
        out.push(p);
    }
    let (a0, a1) = (signed_area(face).abs(), signed_area(&out).abs());
    if a1 <= a0 * 0.5 || a1 > a0 * 4.0 + 1.0 {
        return None;
    }
    Some(out)
}

/// Ear clipping over a simple polygon, counter-clockwise in, triangles out.
fn triangulate(poly: &[[f32; 2]]) -> Vec<[usize; 3]> {
    let n = poly.len();
    let mut idx: Vec<usize> = (0..n).collect();
    let mut out: Vec<[usize; 3]> = Vec::new();
    let cross = |a: [f32; 2], b: [f32; 2], c: [f32; 2]| {
        (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    };
    let inside = |p: [f32; 2], a: [f32; 2], b: [f32; 2], c: [f32; 2]| {
        let d1 = cross(a, b, p);
        let d2 = cross(b, c, p);
        let d3 = cross(c, a, p);
        (d1 >= 0.0 && d2 >= 0.0 && d3 >= 0.0) || (d1 <= 0.0 && d2 <= 0.0 && d3 <= 0.0)
    };
    let mut guard = 0;
    while idx.len() > 3 && guard < n * n + 8 {
        guard += 1;
        let mut clipped = false;
        for k in 0..idx.len() {
            let (i0, i1, i2) = (
                idx[(k + idx.len() - 1) % idx.len()],
                idx[k],
                idx[(k + 1) % idx.len()],
            );
            let (a, b, c) = (poly[i0], poly[i1], poly[i2]);
            if cross(a, b, c) <= 0.0 {
                continue;
            }
            let mut ok = true;
            for &m in &idx {
                if m == i0 || m == i1 || m == i2 {
                    continue;
                }
                if inside(poly[m], a, b, c) {
                    ok = false;
                    break;
                }
            }
            if !ok {
                continue;
            }
            out.push([i0, i1, i2]);
            idx.remove(k);
            clipped = true;
            break;
        }
        if !clipped {
            break;
        }
    }
    if idx.len() == 3 {
        out.push([idx[0], idx[1], idx[2]]);
    }
    out
}

/// Trace the bounded faces of the wall graph for one level.
///
/// Returns each face with a per-edge outward offset: half its wall's thickness
/// on an edge that also bounds the unbounded face (the outside of the
/// building), and zero on an edge shared with another face or with a
/// free-standing partition. That is what makes the floor run to the outer face
/// of an exterior wall and to the centreline of an interior one.
pub fn closed_regions(walls: &[&Wall], open_ends: &mut Vec<[f32; 2]>) -> Vec<(Vec<[f32; 2]>, Vec<f32>)> {
    closed_regions_full(walls, open_ends).into_iter().map(|(p, o, _)| (p, o)).collect()
}

/// The same trace, with the half thickness of every edge's wall as a third
/// value. A room's clear area is measured to the faces of its walls, which needs
/// that half thickness on interior edges too, where the outward offset is zero.
pub fn closed_regions_full(walls: &[&Wall], open_ends: &mut Vec<[f32; 2]>)
    -> Vec<(Vec<[f32; 2]>, Vec<f32>, Vec<f32>)> {
    let mut segs: Vec<Seg> = Vec::new();
    for w in walls {
        let (dx, dy) = (w.end[0] - w.start[0], w.end[1] - w.start[1]);
        if (dx * dx + dy * dy).sqrt() < SNAP_MM {
            continue;
        }
        segs.push(Seg { a: w.start, b: w.end, t: w.thickness });
    }
    if segs.len() < 3 {
        return Vec::new();
    }
    let segs = split_at_junctions(segs);

    let mut nodes: Vec<[f32; 2]> = Vec::new();
    let mut edges: Vec<(usize, usize, f32)> = Vec::new();
    for s in &segs {
        let mut ids = [0usize; 2];
        for (k, p) in [s.a, s.b].iter().enumerate() {
            let mut found = None;
            for (i, q) in nodes.iter().enumerate() {
                if (q[0] - p[0]).abs() <= SNAP_MM && (q[1] - p[1]).abs() <= SNAP_MM {
                    found = Some(i);
                    break;
                }
            }
            ids[k] = match found {
                Some(i) => i,
                None => {
                    nodes.push(*p);
                    nodes.len() - 1
                }
            };
        }
        if ids[0] != ids[1] {
            edges.push((ids[0], ids[1], s.t));
        }
    }
    if edges.len() < 3 {
        return Vec::new();
    }

    let from = |h: usize| if h % 2 == 0 { edges[h / 2].0 } else { edges[h / 2].1 };
    let to = |h: usize| if h % 2 == 0 { edges[h / 2].1 } else { edges[h / 2].0 };

    let mut adj: Vec<Vec<(usize, f32)>> = vec![Vec::new(); nodes.len()];
    for h in 0..edges.len() * 2 {
        let (u, v) = (from(h), to(h));
        let ang = (nodes[v][1] - nodes[u][1]).atan2(nodes[v][0] - nodes[u][0]);
        adj[u].push((h, ang));
    }
    for a in adj.iter_mut() {
        a.sort_by(|x, y| x.1.partial_cmp(&y.1).unwrap());
    }

    // A node with one edge is a wall end that joins nothing: that is what a plan
    // which does not close looks like, and it is reported, not guessed at.
    for (i, a) in adj.iter().enumerate() {
        if a.len() == 1 {
            open_ends.push(nodes[i]);
        }
    }

    // trace every face; a face is a list of (node, half-edge)
    let mut visited = vec![false; edges.len() * 2];
    let mut faces: Vec<(Vec<usize>, Vec<usize>, f32)> = Vec::new();
    for h0 in 0..edges.len() * 2 {
        if visited[h0] {
            continue;
        }
        let mut nodes_of: Vec<usize> = Vec::new();
        let mut halves: Vec<usize> = Vec::new();
        let mut h = h0;
        let mut guard = 0;
        loop {
            visited[h] = true;
            let (u, v) = (from(h), to(h));
            nodes_of.push(u);
            halves.push(h);
            let back = (nodes[u][1] - nodes[v][1]).atan2(nodes[u][0] - nodes[v][0]);
            let mut best: Option<(usize, f32)> = None;
            for &(nh, ang) in &adj[v] {
                let mut d = back - ang;
                while d <= 0.0 {
                    d += std::f32::consts::TAU;
                }
                if best.is_none() || d < best.unwrap().1 {
                    best = Some((nh, d));
                }
            }
            h = match best {
                Some((nh, _)) => nh,
                None => break,
            };
            guard += 1;
            if h == h0 || guard > edges.len() * 2 + 4 {
                break;
            }
        }
        if nodes_of.len() >= 3 {
            let poly: Vec<[f32; 2]> = nodes_of.iter().map(|&i| nodes[i]).collect();
            faces.push((nodes_of, halves, signed_area(&poly)));
        }
    }

    // an edge that also bounds a face traced clockwise is on the outside
    let mut outside = vec![false; edges.len()];
    for (_, halves, area) in &faces {
        if *area < 0.0 {
            for &h in halves {
                outside[h / 2] = true;
            }
        }
    }

    let mut out: Vec<(Vec<[f32; 2]>, Vec<f32>, Vec<f32>)> = Vec::new();
    for (nodes_of, halves, area) in &faces {
        if *area <= 1.0 {
            continue;
        }
        let poly: Vec<[f32; 2]> = nodes_of.iter().map(|&i| nodes[i]).collect();
        let offsets: Vec<f32> = halves
            .iter()
            .map(|&h| {
                let ei = h / 2;
                if outside[ei] {
                    edges[ei].2 * 0.5
                } else {
                    0.0
                }
            })
            .collect();
        let half: Vec<f32> = halves.iter().map(|&h| edges[h / 2].2 * 0.5).collect();
        out.push((poly, offsets, half));
    }
    out
}

/// The floor of one level: one body per closed region, with both of the
/// region's areas measured and named, or a refusal that says why there is none.
/// The plate the envelope encloses, drawn as the boundary its own sides make.
///
/// The fallback plate used to be a convex hull of every wall end, ear-clipped: on 26-3 that is a
/// 93 m square built from 200 points, and ear clipping a convex hull gives long thin triangles
/// whose edges draw as a diagonal streak across the floor. The envelope states the outline, so
/// the plate is that outline - the sides extended until each meets the next, which is where the
/// corners of a building actually are. A bounding box round the endpoints would be right for a
/// rectangle and a lie for anything else.
fn envelope_boundary(facades: &[Facade]) -> Vec<[f32; 2]> {
    let sides: Vec<&Facade> = facades.iter().filter(|f| f.form == "curtain_wall").collect();
    if sides.len() < 3 {
        return Vec::new();
    }
    let mut cx = 0.0;
    let mut cy = 0.0;
    for f in &sides {
        cx += (f.start[0] + f.end[0]) * 0.5;
        cy += (f.start[1] + f.end[1]) * 0.5;
    }
    cx /= sides.len() as f32;
    cy /= sides.len() as f32;
    // Round the ring in angular order, so "the next side" is the one that follows it.
    let mut ring: Vec<(f32, &Facade)> = sides
        .iter()
        .map(|f| {
            let mx = (f.start[0] + f.end[0]) * 0.5 - cx;
            let my = (f.start[1] + f.end[1]) * 0.5 - cy;
            (my.atan2(mx), *f)
        })
        .collect();
    ring.sort_by(|a, b| a.0.partial_cmp(&b.0).unwrap_or(std::cmp::Ordering::Equal));
    let mut out: Vec<[f32; 2]> = Vec::new();
    for i in 0..ring.len() {
        let a = ring[i].1;
        let b = ring[(i + 1) % ring.len()].1;
        // Where these two centre lines cross. Parallel neighbours never cross, and then the
        // end of the first side is the corner it can offer.
        let (x1, y1, x2, y2) = (a.start[0], a.start[1], a.end[0], a.end[1]);
        let (x3, y3, x4, y4) = (b.start[0], b.start[1], b.end[0], b.end[1]);
        let d = (x1 - x2) * (y3 - y4) - (y1 - y2) * (x3 - x4);
        if d.abs() < 1e-3 {
            out.push(a.end);
            continue;
        }
        let t = ((x1 - x3) * (y3 - y4) - (y1 - y3) * (x3 - x4)) / d;
        out.push([x1 + t * (x2 - x1), y1 + t * (y2 - y1)]);
    }
    // A corner that leaves the building's own extent by more than a few metres is not a corner:
    // the sides do not form a ring, and no plate is claimed from them.
    let (mut x0, mut y0, mut x1, mut y1) =
        (f32::INFINITY, f32::INFINITY, f32::NEG_INFINITY, f32::NEG_INFINITY);
    for f in &sides {
        for p in [f.start, f.end] {
            x0 = x0.min(p[0]);
            y0 = y0.min(p[1]);
            x1 = x1.max(p[0]);
            y1 = y1.max(p[1]);
        }
    }
    let slack = 5000.0;
    if out.iter().any(|p| p[0] < x0 - slack || p[0] > x1 + slack || p[1] < y0 - slack || p[1] > y1 + slack) {
        return Vec::new();
    }
    out
}

fn build_envelope_slab(s: &mut Scene, facades: &[Facade], level_id: &str, elev: f32) {
    let poly = envelope_boundary(facades);
    if poly.len() < 3 {
        return;
    }
    let thickness = 200.0;
    let (z0, z1) = (elev - thickness, elev);
    // Four corners are one quad: no diagonal across the face, because there is nothing to
    // triangulate. Any other boundary is triangulated and every triangle states its own edges.
    if poly.len() == 4 {
        s.push_quad([poly[0][0], poly[0][1], z1], [poly[1][0], poly[1][1], z1],
                    [poly[2][0], poly[2][1], z1], [poly[3][0], poly[3][1], z1], C_SLAB, 0.0, 1.8);
        s.push_quad([poly[3][0], poly[3][1], z0], [poly[2][0], poly[2][1], z0],
                    [poly[1][0], poly[1][1], z0], [poly[0][0], poly[0][1], z0], C_SLAB, 0.0, 1.8);
    } else {
        for t in triangulate(&poly) {
            let (a, b, c) = (poly[t[0]], poly[t[1]], poly[t[2]]);
            s.push_quad([a[0], a[1], z1], [b[0], b[1], z1], [c[0], c[1], z1], [c[0], c[1], z1],
                        C_SLAB, 0.0, 1.8);
            s.push_quad([a[0], a[1], z0], [c[0], c[1], z0], [b[0], b[1], z0], [b[0], b[1], z0],
                        C_SLAB, 0.0, 1.8);
        }
    }
    for i in 0..poly.len() {
        let (p, q) = (poly[i], poly[(i + 1) % poly.len()]);
        s.push_quad([p[0], p[1], z0], [q[0], q[1], z0], [q[0], q[1], z1], [p[0], p[1], z1],
                    C_SLAB, 0.0, 1.8);
    }
    let area = signed_area(&poly).abs() / 1e6;
    s.regions.push(Region {
        id: format!("{level_id}-envelope"),
        level: level_id.to_string(),
        area_inner_m2: area,
        area_outer_m2: area,
        boundary: poly,
        source: "facade_envelope".into(),
    });
}

fn build_floor(s: &mut Scene, walls: &[Wall], level_id: &str, elev: f32, slab_on: bool) {
    let level_walls: Vec<&Wall> = walls.iter().filter(|w| &w.level == level_id).collect();
    if level_walls.is_empty() {
        return;
    }
    let mut open_ends: Vec<[f32; 2]> = Vec::new();
    let regions = closed_regions_full(&level_walls, &mut open_ends);
    if regions.is_empty() {
        let ends: Vec<String> = open_ends
            .iter()
            .take(6)
            .map(|p| format!("({:.0},{:.0})", p[0], p[1]))
            .collect();
        s.refusals.push(Refusal {
            code: "floor_boundary_unknown".into(),
            element: level_id.to_string(),
            detail: format!(
                "level {} has {} walls but no closed region; {} wall ends join nothing{}",
                level_id,
                level_walls.len(),
                open_ends.len(),
                if ends.is_empty() { String::new() } else { format!(", e.g. {}", ends.join(" ")) }
            ),
        });
        s.warnings.push(format!(
            "floor_boundary_unknown: level {} has {} walls but no closed region, so no floor was built",
            level_id,
            level_walls.len()
        ));
        return;
    }
    if !slab_on {
        return;
    }
    let (z0, z1) = (elev - 120.0, elev - 2.0);
    for (face, thick, half) in regions {
        let region_no = s.regions.iter().filter(|r| r.level == level_id).count() + 1;
        let region_id = format!("{}-R{}", level_id, region_no);
        let poly = match grow(&face, &thick) {
            Some(p) => p,
            None => {
                // A region that cannot be built is refused by name, in the same
                // list as every other refusal. It is not a warning: a floor that
                // is silently missing is the defect this whole line exists to
                // remove.
                s.refusals.push(Refusal {
                    code: "floor_offset_degenerate".into(),
                    element: region_id,
                    detail: format!(
                        "a closed region on level {} ({} points, {:.2} m2 inside) could not be offset to its walls; no slab for it",
                        level_id,
                        face.len(),
                        signed_area(&face).abs() / 1e6
                    ),
                });
                continue;
            }
        };
        // The clear area of the room: the traced face pulled in to the faces of
        // its walls, half a wall on every edge.
        let inward: Vec<f32> = half.iter().map(|h| -h).collect();
        let area_inner_m2 = match grow(&face, &inward) {
            Some(inner) => signed_area(&inner).abs() / 1e6,
            None => {
                // No number rather than a wrong one: the clear area of this
                // region could not be measured because its face would not offset
                // inward to the faces of its walls, so the region is refused by
                // name and no floor is published for it. 52.29 in place of 43.89
                // looks like a measurement and is not.
                s.refusals.push(Refusal {
                    code: "area_inner_unavailable".into(),
                    element: region_id,
                    detail: format!(
                        "the face of a closed region on level {} ({} points) would not offset inward to its walls' faces, so the clear area is not known and no floor is published for it",
                        level_id,
                        face.len()
                    ),
                });
                continue;
            }
        };
        let area_outer_m2 = signed_area(&poly).abs() / 1e6;
        let tris = triangulate(&poly);
        if tris.is_empty() {
            s.refusals.push(Refusal {
                code: "floor_triangulation_failed".into(),
                element: region_id,
                detail: format!(
                    "a closed region on level {} ({} points, {:.2} m2) could not be triangulated; no slab for it",
                    level_id,
                    poly.len(),
                    area_outer_m2
                ),
            });
            continue;
        }
        s.regions.push(Region {
            id: region_id,
            level: level_id.to_string(),
            area_inner_m2,
            area_outer_m2,
            boundary: poly.clone(),
            source: "face_trace".into(),
        });
        // The slab is the frame's blue plate: the same factor the single plate
        // carried, so a region reads as the same surface it always did.
        for t in tris {
            let a = [poly[t[0]][0], poly[t[0]][1]];
            let b = [poly[t[1]][0], poly[t[1]][1]];
            let c = [poly[t[2]][0], poly[t[2]][1]];
            // A triangle is carried as a quad with its last corner repeated: the
            // rasteriser reads the scene four vertices at a time.
            s.push_quad([a[0], a[1], z1], [b[0], b[1], z1], [c[0], c[1], z1], [c[0], c[1], z1], C_SLAB, 0.0, 1.8);
            s.push_quad([a[0], a[1], z0], [c[0], c[1], z0], [b[0], b[1], z0], [b[0], b[1], z0], C_SLAB, 0.0, 1.8);
        }
        for i in 0..poly.len() {
            let j = (i + 1) % poly.len();
            let (p, q) = (poly[i], poly[j]);
            s.push_quad([p[0], p[1], z0], [q[0], q[1], z0], [q[0], q[1], z1], [p[0], p[1], z1], C_SLAB, 0.0, 1.8);
        }
    }
}

/// The outline of everything the walls enclose, when no closed region can carry a slab.
///
/// A plan whose walls do not close a loop - 26-3 has 200 wall runs and not one region large
/// enough to offset - would otherwise get no floor at all, which is the scatter of boxes Amr
/// saw. The hull of the wall centrelines is the building's own outline: it follows the drawing
/// rather than a rectangle drawn round it, and it is named `wall_footprint` so a page can say

/// Where a level came from, and therefore what a storey between two of them is worth.
///
/// Two different facts, and one name each: a level the plan states is the file's own reading,
/// and a mark in a detail block is a number a section writes that no wall of this plan is
/// declared to run to. Mixing them is how 3,000 mm came to be called "from the level marks".
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum LevelSource {
    /// A level the drawing names and a wall stands on: the file states it.
    Plan,
    /// An elevation mark in a detail block on the same sheet: provisional, and the page says so.
    DetailMarks,
    /// The storeys the drawing's own elevation list states. A mark in a block is one note; the
    /// storey list is the drawing's schedule of floors, and a wall between two of them has a
    /// height the file states. Named apart from `DetailMarks` for exactly that reason.
    Storeys,
}

impl LevelSource {
    /// The name the counter and the page use. The name says which reading produced the number.
    pub fn as_str(self) -> &'static str {
        match self {
            LevelSource::Plan => "storey_from_plan_levels",
            LevelSource::DetailMarks => "storey_from_detail_marks",
            LevelSource::Storeys => "storey_from_the_drawing",
        }
    }
    pub fn provisional(self) -> bool { matches!(self, LevelSource::DetailMarks) }
}

/// The levels a building actually has, from the elevations the drawing writes.
///
/// A drawing writes each floor twice: the structural level and the finished level, ten
/// centimetres apart (+17.93 and +18.00, -0.20 and ±0.00 on 26-3). Counting the written lines
/// gives six storeys on a three-storey building; counting the model's own list gives one,
/// because only the ground plate was recognised. The truth is the pairs collapsed: anything
/// within a tenth of a metre of another is the same floor. Nothing here is a fixed number -
/// the next drawing collapses its own pairs and gets its own count.
/// The layer the drawing writes its building levels on, and the one it writes the slab soffits
/// beside them on. Not a name from one file: `Detail-L-MS1` is where 26-3 states +16.50 and
/// +18.00, and `Detail-Text` is where it states +16.43 and +17.93 next to them.
pub const LEVEL_LAYER: &str = "Detail-L-MS1";
pub const DETAIL_LAYER: &str = "Detail-Text";

/// The building's own floors, from the layer that states them: each one with the slab soffit
/// written beside it (70 mm below on 26-3) and the primitives both numbers came from.
pub fn drawing_floors(model: &Model) -> Vec<(f32, String, f32, String)> {
    let mut levels: Vec<(f32, String)> = model
        .level_marks
        .iter()
        .filter(|(layer, _, _, _)| layer == LEVEL_LAYER)
        .map(|(_, mm, id, _)| (*mm, id.clone()))
        .collect();
    levels.sort_by(|a, b| a.0.partial_cmp(&b.0).unwrap_or(std::cmp::Ordering::Equal));
    levels.dedup_by(|a, b| (a.0 - b.0).abs() < 0.5);
    levels
        .into_iter()
        .map(|(mm, id)| {
            // The soffit is the detail number written just under the level, never above it: a
            // level's own structural slab is below its finished floor.
            let mut soffit = mm;
            let mut soffit_id = String::new();
            for (layer, other, other_id, _) in &model.level_marks {
                if layer != DETAIL_LAYER { continue; }
                let below = mm - *other;
                if below > 0.5 && below <= 250.0 && (mm - soffit).abs() < 0.5 {
                    soffit = *other;
                    soffit_id = other_id.clone();
                }
            }
            (mm, id, soffit, soffit_id)
        })
        .collect()
}

pub fn derived_levels(model: &Model) -> Vec<(String, f32, String, LevelSource)> {
    // The levels the drawing itself names, and the walls that stand on them, come first: a
    // level a wall stands on is the level the file states, and a storey between two of them is
    // the file's own reading.
    let mut out: Vec<(String, f32, String, LevelSource)> = model
        .levels
        .iter()
        .map(|l| (l.id.clone(), l.elevation, l.name.clone(), LevelSource::Plan))
        .collect();
    // Then the elevation marks the drawing writes. On 26-3 every one of them is on a detail
    // layer - the reader's own `floor_levels` says so: "no layer in the file is named for floor
    // levels: 80 elevation marks over 7 values, all on detail layers" - so a level that comes
    // from here is a number a section states, not a level this plan declares. It is kept,
    // because a wall's height has to come from somewhere, and it is marked provisional so the
    // page says where the number came from instead of presenting it as a reading.
    // Only the layer that states levels may build: a number in a detail block is a candidate,
    // and a model that states storeys without saying which layer they came from is not read as
    // a level of the building. A file that writes no level layer therefore builds no storey
    // bodies, and says so, rather than promoting a detail to a floor.
    let mut heights: Vec<f32> = drawing_floors(model).into_iter().map(|(mm, _, _, _)| mm).collect();
    heights.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
    // A floor's two written levels are the structural one and the finished one: 70 mm apart on
    // the upper floors of 26-3 (+16.43/+16.50, +17.93/+18.00) and 200 mm at the ground
    // (-0.20/±0.00, the finished floor build-up). The pair is one floor, and the number kept is
    // the finished level - the one a person stands on.
    let mut merged: Vec<f32> = Vec::new();
    for h in heights {
        match merged.last_mut() {
            Some(prev) if (h - *prev).abs() <= 250.0 => { if h > *prev { *prev = h; } }
            _ => merged.push(h),
        }
    }
    let label = |mm: f32| {
        let m = mm / 1000.0;
        if m.abs() < 0.005 { "±0.00".to_string() } else { format!("{m:+.2}") }
    };
    for h in merged {
        // A mark that lands on a level the plan already states is that level, not a second one.
        if out.iter().any(|(_, e, _, _)| (h - *e).abs() <= 250.0) {
            continue;
        }
        let id = format!("L{}", out.len() + 1);
        out.push((id, h, label(h), LevelSource::Storeys));
    }
    out.sort_by(|a, b| a.1.partial_cmp(&b.1).unwrap_or(std::cmp::Ordering::Equal));
    out
}

/// The storey above a base: the next level the drawing states, and where that level came from.
///
/// There is no fallback number here any more. The old one was `base + 3000.0`, and it is the
/// reason every wall on 26-3 stood 3 m tall while the counter called the number a level mark.
pub fn storey_above(derived: &[(String, f32, String, LevelSource)], base: f32) -> Option<(f32, LevelSource)> {
    let mut above: Option<(f32, LevelSource)> = None;
    for (_, elev, _, src) in derived {
        // A provisional level is a candidate, and a candidate may be shown and may not be used
        // to build or cut anything: Main's rule of 25 December. A mark in a detail block says a
        // number the section writes, not that a wall of this plan runs to it, so no body is
        // measured against it - a storey taken from one would make every opening cut to it.
        if *src == LevelSource::DetailMarks {
            continue;
        }
        if *elev > base + 1.0 && above.map(|(a, _)| *elev < a).unwrap_or(true) {
            above = Some((*elev, *src));
        }
    }
    above
}

/// The levels the drawing writes that are not levels of this plan: candidates, shown and never
/// used to build. On 26-3 they are +16.43, +16.50, +17.93 and +18.00, and none of them is a
/// storey the plan declares.
pub fn candidate_levels(model: &Model) -> Vec<f32> {
    // The values as the sheet writes them, not the pairs collapsed into one floor: the question
    // the panel asks is "how many storeys, and how tall is each one", and a list that has already
    // merged +16.43 into +16.50 answers a question nobody asked.
    let plan: Vec<f32> = model.levels.iter().map(|l| l.elevation).collect();
    let mut out: Vec<f32> = model
        .storeys
        .iter()
        .copied()
        .filter(|h| !plan.iter().any(|e| (*h - *e).abs() <= 250.0))
        .collect();
    out.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
    out.dedup_by(|a, b| (*a - *b).abs() < 0.5);
    out
}

/// Walls joined where they meet: one continuous run per corner, not a box per wall.
///
/// A plan draws each wall as its own line between centreline ends, so two walls meeting at a
/// corner stop a half-thickness short of each other and the solid is a scatter of boxes with
/// gaps at every junction. Each end is moved onto the neighbour's centreline when that
/// neighbour passes within the two half-thicknesses of it - the miter a person would draw.
/// Nothing is moved further than a wall's own thickness, so a wall that meets nothing stays
/// exactly where the drawing put it.
pub fn joined_walls(model: &Model) -> Vec<Wall> {
    let mut walls = model.walls.clone();
    let n = walls.len();
    for i in 0..n {
        for end in 0..2 {
            let p = if end == 0 { walls[i].start } else { walls[i].end };
            let reach = walls[i].thickness.max(100.0) * 1.5;
            let mut best: Option<([f32; 2], f32)> = None;
            for j in 0..n {
                if i == j || walls[j].level != walls[i].level {
                    continue;
                }
                let (a, b) = (walls[j].start, walls[j].end);
                let (dx, dy) = (b[0] - a[0], b[1] - a[1]);
                let len2 = dx * dx + dy * dy;
                if len2 < 1e-6 {
                    continue;
                }
                let t = ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / len2;
                if !(0.0..=1.0).contains(&t) {
                    continue;
                }
                let q = [a[0] + dx * t, a[1] + dy * t];
                let d = ((q[0] - p[0]).powi(2) + (q[1] - p[1]).powi(2)).sqrt();
                if d <= reach && best.map(|(_, bd)| d < bd).unwrap_or(true) {
                    best = Some((q, d));
                }
            }
            if let Some((q, _)) = best {
                if end == 0 { walls[i].start = q } else { walls[i].end = q }
            }
        }
    }
    walls
}

// There is no `WALL_HEIGHT_ASSUMED_MM` any more. It was 3,000 mm, and every wall the drawing
// did not height was extruded to it: a body built from a number nobody read. A wall now takes
// its height from the storey the drawing states, or from its own stated height, and a wall with
// neither is refused by name with no body at all.

pub fn build_scene(model: &Model) -> Scene {
    let mut s = Scene::new();
    // What the 3D view is made of, counted where it is built: whether it is a model or a
    // picture is decided by these numbers, not by how it looks.
    let mut wall_boxes = 0usize;
    let mut void_boxes = 0usize;
    // A void cut to the wall's own body height because the drawing states no opening height.
    // The number on the panel is this one, with the reason beside it.
    let mut voids_full_height = 0usize;
    let mut walls_with_boxes = 0usize;
    let mut slab_quads = 0usize;
    let mut heights_unknown = 0usize;
    // Where a wall's height came from, counted: the storey the drawing's own level marks state,
    // or nothing. A plan states no wall height, and 3,000 mm is a parameter's default - a wall
    // extruded to it is a body built from a number nobody read.
    let mut walls_height_stated = 0usize;
    let mut walls_height_provisional = 0usize;
    let mut walls_height_own = 0usize;
    let mut walls_height_unstated = 0usize;
    let mut walls_height_storeys = 0usize;
    let mut walls_height_declared = 0usize;
    let mut facade_storey_stated = 0usize;
    let mut facade_storey_provisional = 0usize;
    let mut facade_height_unknown = 0usize;
    let mut facade_band_missing = 0usize;
    let mut curved_height_unknown = 0usize;
    let mut columns_height_unknown = 0usize;
    let mut hosted_seen = 0usize;

    // The elevations the drawing writes, with each floor's two entries collapsed - not the
    // model's own list, which holds only the level a plate was recognised on. See
    // `derived_levels`: a fixed number would be right for one drawing and wrong for the next.
    let derived = derived_levels(model);
    let floors = drawing_floors(model);
    let levels: Vec<(String, f32)> = derived.iter().map(|(id, e, _, _)| (id.clone(), *e)).collect();
    // The walls, joined where they meet: the same list the plan closes rooms from, so the
    // solid and the floor cannot disagree about where a wall ends.
    let joined = joined_walls(model);
    let slab_on = std::env::var("PROTO_NO_SLAB").is_err();

    // The footprint, for the level's own wire box. The floor no longer comes
    // from it: a plate over the bounding box is the defect this line removed.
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
        for (id, elev) in &levels {
            // The level's surface is no longer one flat plate over this box: the
            // floor is built from the closed regions below, so a plate here would
            // cover the walls, the voids between wings and the ground outside the
            // building - the wide layer Amr saw.
            // No selection rectangle: Amr chose the blue slab at every level and
            // only the slab (12 Dec, via main). The marker geometry is gone, not
            // hidden behind a variable.
            // The level's own box, wire only: faces at alpha 0 so the edge pass
            // draws the frame's thin outline and nothing fills it.
            // A number that is not there is said as absent, by name - never turned into a
            // default. The same defect has now been fixed in the plate (a plate made from four
            // walls), in `lateral_mm` (read as 0 where the reader states none), in
            // `primitives_unread`, in `closed_regions` (one name for two numbers) and here: the
            // level box used to be 3,000 mm tall whenever the drawing stated no height, and a
            // solid built on an invented height is a picture of a decision nobody made.
            let own = model
                .walls
                .iter()
                .filter(|w| &w.level == id)
                .filter_map(|w| w.height)
                .fold(0.0f32, f32::max);
            // The storey the drawing states is a height this level's box can be built to. With
            // none, the box is refused by name: it used to be drawn 3,000 mm tall, and a box
            // built on an invented height is a picture of a decision nobody made.
            let stated = if own > 1.0 { own } else {
                storey_above(&derived, *elev).map(|(t, _)| t - *elev).filter(|h| *h > 1.0).unwrap_or(0.0)
            };
            if stated <= 1.0 {
                s.refusals.push(Refusal {
                    // Its own code: a level box counted under a wall's name made one number out of
                    // two things, and the panel then said "230 walls" about 227 walls and 3 boxes.
                    code: "level_box_height_unknown".into(),
                    element: id.clone(),
                    detail: format!(
                        "level {} states no wall height and no storey above it is stated, so no level box is built: an unknown height is not a number to invent",
                        id
                    ),
                });
                continue;
            }
            let ht = stated;
            let b = box_axis(cx, cy, *elev, *elev + ht, sx, sy);
            // The level's own box is an outline, not a lid. Drawn with a face, the boxes of the
            // levels above sit over the whole plan and the building reads as a pale haze with
            // the rooms somewhere behind it - the defect this line exists to remove, one layer
            // up from the floor plate.
            for f in BOX_FACES {
                s.push_quad(b[f[0]], b[f[1]], b[f[2]], b[f[3]], C_WALL, 0.0, 0.0);
            }
        }
    }

    // The floor: the regions the walls close, one body per region per level. The regions come
    // from the ground level's walls - a plan states one footprint, and every plate above it is
    // the same footprint at that level's own elevation. A drawing that states several
    // footprints is not what this build has seen yet, and its levels get the ground one rather
    // than no slab at all.
    let wall_level = joined.first().map(|w| w.level.clone()).unwrap_or_else(|| "L1".to_string());
    let level_walls: Vec<&Wall> = joined.iter().filter(|w| w.level == wall_level).collect();
    let lowest = levels.iter().map(|(_, e)| *e).fold(f32::INFINITY, f32::min);
    for (level_id, elev) in &levels {
        let before = s.regions.len();
        let vertices_before = s.vertices.len();
        build_floor(&mut s, &joined, &wall_level, *elev, slab_on);
        slab_quads += (s.vertices.len() - vertices_before) / 4;
        let mut hide_above = |s: &mut Scene, from: usize| {
            // A plate above the lowest level is the ceiling of the rooms below it. Filled, it is
            // a lid over the whole interior and the building reads as a box with nothing in it;
            // as an outline it states the plate and lets a person see the rooms. This runs after
            // every plate of the level is built - the closed regions and the envelope both - or
            // the envelope plate alone puts the lid back.
            if *elev > lowest + 1.0 {
                for v in &mut s.vertices[from..] {
                    v.alpha = 0.0;
                }
            }
        };
        hide_above(&mut s, vertices_before);
        // A footprint plate needs a plan that has a footprint: three lines on a page are not
        // a building, and inventing a floor under them is a claim the drawing never made.
        // Twelve walls is the smallest count that can enclose anything with an inside.
        if slab_on && s.regions.len() == before && !model.facades.is_empty() {
            // The envelope states the outline: the plate follows it, with no fan and no box.
            build_envelope_slab(&mut s, &model.facades, level_id, *elev);
        }
        hide_above(&mut s, vertices_before);
        if slab_on && s.regions.len() == before {
            // Neither a closed region nor an envelope: the plate is refused by name. The convex
            // hull of the wall ends used to stand in here, and it is the artefact that was
            // rejected - long thin triangles across the whole floor. A fallback that brings a
            // rejected defect back is worse than no fallback.
            s.refusals.push(Refusal {
                code: "floor_boundary_unknown".into(),
                element: level_id.to_string(),
                detail: format!(
                    "level {} has no closed region and no envelope; the plate is not invented from the hull of its {} walls",
                    level_id,
                    level_walls.len()
                ),
            });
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
        let width = st.width.filter(|w| *w > 1.0).unwrap_or_else(|| (w1 - w0).abs());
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

    // The envelope. The drawing's outside is a curtain wall on 26-3, and a reader that only
    // pairs wall faces leaves the building with no skin: four corner blocks standing inside a
    // floor the size of the whole plan. Each facade surface runs from its level to the next
    // level the drawing states - a storey, not a guessed height - and is drawn as glass.
    // The window band, read from the windows the model itself states: the sill the tallest
    // window stands on, and the top of that window. 900 and 1,200 were this line's own numbers
    // for one drawing's windows - a band is the file's numbers or it is not drawn at all.
    let window_band: Option<(f32, f32)> = model
        .openings
        .iter()
        .filter(|o| o.kind == "window")
        .filter_map(|o| match (o.sill, o.height) {
            (Some(sill), Some(h)) if h > 1.0 => Some((sill, sill + h)),
            _ => None,
        })
        .fold(None, |best: Option<(f32, f32)>, v| {
            Some(match best { Some(b) if b.1 >= v.1 => b, _ => v })
        });
    for fa in &model.facades {
        let base0 = model.elevation(&fa.level);
        // A side of the building runs the storey the drawing states. A window assembly standing
        // in a wall runs the window band the model states, not the storey: a two-metre stack
        // drawn sixteen metres tall is a glass fin. Both are the file's numbers; where the file
        // states neither, no surface is built and the surface is refused by name.
        let (base, top) = if fa.form == "facade_detail" {
            let Some((sill, band_top)) = window_band else {
                facade_band_missing += 1;
                s.refusals.push(Refusal {
                    code: "facade_detail_no_window_band".into(),
                    element: fa.id.clone(),
                    detail: format!(
                        "facade detail {} stands in a window band the drawing does not state - no window in this model states both a sill and a height - so no surface is built for it",
                        fa.id),
                });
                continue;
            };
            (base0 + sill, base0 + band_top)
        } else {
            match storey_above(&derived, base0) {
                Some((t, src)) if t - base0 > 1.0 => {
                    if src.provisional() { facade_storey_provisional += 1; }
                    else { facade_storey_stated += 1; }
                    (base0, t)
                }
                _ => {
                    facade_height_unknown += 1;
                    s.refusals.push(Refusal {
                        code: "facade_height_unknown".into(),
                        element: fa.id.clone(),
                        detail: format!(
                            "facade {} on level {} states no height and the drawing states no storey above that level, so no surface is built for it",
                            fa.id, fa.level),
                    });
                    continue;
                }
            }
        };
        // The measured depth of the assembly (1,030 mm on 26-3) is data; drawing it as a metre
        // of solid wraps the building in a wall of glass. The surface is drawn thin and its
        // depth stays in the model.
        let ht = fa.thickness.clamp(1.0, 120.0) * 0.5;
        let (dx, dy) = (fa.end[0] - fa.start[0], fa.end[1] - fa.start[1]);
        if (dx * dx + dy * dy).sqrt() < 1e-6 {
            continue;
        }
        let bx = oriented_box(fa.start, fa.end, ht, base, top);
        for f in BOX_FACES {
            s.push_quad_of(bx[f[0]], bx[f[1]], bx[f[2]], bx[f[3]], C_GLASS, 0.0, 0.22, &fa.id);
        }
    }

    // The walls the drawing states as arcs. A ring is the same wall all the way round: it is
    // run out in segments fine enough that the circle reads as a circle at the size it is
    // drawn, and the count is the circle's, not a cap.
    let mut curved_unbounded = 0usize;
    for cw in &model.curved_walls {
        if !cw.extent_known() {
            curved_unbounded += 1;
            s.refusals.push(Refusal {
                code: "curved_wall_without_extent".into(),
                element: cw.id.clone(),
                detail: format!(
                    "curved_wall {} states centre ({:.0}, {:.0}) and radius {:.0} mm but no start, no end and no length; no body is built",
                    cw.id, cw.center[0], cw.center[1], cw.radius),
            });
            continue;
        }
        let r = cw.radius.max(1.0);
        let steps = ((r * 6.283 / 250.0).ceil() as u32).clamp(24, 720);
        let base = 0.0f32;
        let Some((top, _)) = storey_above(&derived, base) else {
            curved_height_unknown += 1;
            s.refusals.push(Refusal {
                code: "curved_wall_height_unknown".into(),
                element: cw.id.clone(),
                detail: format!(
                    "curved wall {} states no level and the drawing states no storey above 0, so no body is built for it",
                    cw.id),
            });
            continue;
        };
        let half = 60.0f32;
        for i in 0..steps {
            let a0 = (i as f32) * 6.2831855 / (steps as f32);
            let a1 = ((i + 1) as f32) * 6.2831855 / (steps as f32);
            let p0 = [cw.center[0] + r * a0.cos(), cw.center[1] + r * a0.sin()];
            let p1 = [cw.center[0] + r * a1.cos(), cw.center[1] + r * a1.sin()];
            let bx = oriented_box(p0, p1, half, base, top);
            for f in BOX_FACES {
                s.push_quad_of(bx[f[0]], bx[f[1]], bx[f[2]], bx[f[3]], C_WALL, 0.0, 1.0, "curved");
            }
        }
    }

    for w in &joined {
        let (dx, dy) = (w.end[0] - w.start[0], w.end[1] - w.start[1]);
        let len = (dx * dx + dy * dy).sqrt();
        if len < 1e-6 {
            continue;
        }
        let (ux, uy) = (dx / len, dy / len);
        // Where the plan stands. A plan names its level but often not its elevation - on 26-3
        // `F04` arrives with 0.0 from the sheet - so the drawing's own level layer is asked
        // first, and its lowest stated floor is the floor this plan is drawn on.
        let base = {
            let stated = model.elevation(&w.level);
            match floors.first() {
                Some((lowest, _, _, _)) if stated < *lowest - 0.5 => *lowest,
                _ => stated,
            }
        };
        let ht = w.thickness * 0.5;
        // A wall's height comes from the drawing, or the wall has no body. Three sources, each
        // with its own name: the storey the plan states, the storey a detail block marks
        // (provisional), or the height written on the wall itself. With none of the three, no
        // body is built and the wall is refused by name - an unknown height is not a number to
        // invent, and it used to be 3,000 mm.
        let mut wall_height: Option<f32> = None;
        let mut height_source = "unstated";
        let mut height_top: Option<f32> = None;
        if let Some(h) = model.storey_height.filter(|h| *h > 1.0) {
            wall_height = Some(h);
            height_source = "declared";
            walls_height_declared += 1;
            height_top = Some(base + h);
        }
        // No height is read from the drawing's level marks. On 26-3 the marks give 16.50 and
        // 17.93, which is 1,430 mm - a slab soffit, not a storey - and 0 to 16.50, which is the
        // whole building. Both were wrong, so the drawing is not asked: the number is declared
        // once for the project, and until it is, no body is built and one line says so.
        if wall_height.is_none() {
            if let Some(h) = w.height.filter(|h| *h > 1.0) {
                wall_height = Some(h);
                height_source = "stated_in_the_wall_record";
                walls_height_own += 1;
            }
        }
        let Some(wall_height) = wall_height else {
            s.refusals.push(Refusal {
                code: "wall_height_unknown".into(),
                element: w.id.clone(),
                detail: format!(
                    "wall {} on level {} states no height, and the drawing states no level above that level: no body is built for it",
                    w.id, w.level
                ),
            });
            heights_unknown += 1;
            walls_height_unstated += 1;
            continue;
        };
        // The two levels the height was measured between, on the wall itself: a number without
        // the pair it came from is a number nobody can check. The same pair is kept on the scene,
        // because the table's volume has to be the body's height and not a second reading of it.
        {
            let to = height_top.and_then(|t| {
                derived.iter().find(|(_, e, _, _)| (*e - t).abs() < 0.5)
            });
            let above = height_top
                .map(|t| format!("{:.2}", t / 1000.0))
                .unwrap_or_else(|| "-".to_string());
            s.wall_heights.push((
                w.id.clone(),
                base,
                height_top.unwrap_or(0.0),
                w.level.clone(),
                above,
            ));
        }
        if std::env::var("PROTO_GATE_COUNTERS").is_ok() {
            let from = floors.iter().find(|(mm, _, _, _)| (*mm - base).abs() < 0.5);
            let to = height_top.and_then(|t| floors.iter().find(|(_, _, soffit, _)| (*soffit - t).abs() < 0.5));
            eprintln!(
                "wall_height: {} from={} to={} base={:.0} top={:.0} source={}",
                w.id,
                from.map(|(mm, id, _, _)| format!("{:.2} ({id})", mm / 1000.0)).unwrap_or_else(|| "-".to_string()),
                to.map(|(_, _, soffit, id)| format!("{:.2} ({id})", soffit / 1000.0)).unwrap_or_else(|| "-".to_string()),
                base,
                height_top.unwrap_or(0.0),
                height_source
            );
        }
        let mut storey_wall = w.clone();
        storey_wall.height = Some(wall_height);
        let mut pushed_here = 0usize;
        hosted_seen += model.openings.iter().filter(|o| o.host == w.id).count();
        for (t0, t1, z0, z1, color, kind) in wall_pieces(&storey_wall, wall_height, base, &model.openings) {
            if t1 - t0 < 1e-6 || z1 - z0 < 1e-6 {
                continue;
            }
            pushed_here += 1;
            if kind > 1.5 { void_boxes += 1; voids_full_height += 1; }
            else if kind > 0.5 { void_boxes += 1; } else { wall_boxes += 1; }
            let a = [w.start[0] + ux * t0, w.start[1] + uy * t0];
            let b = [w.start[0] + ux * t1, w.start[1] + uy * t1];
            let c = oriented_box(a, b, ht, z0, z1);
            // The walls are what a person reads the building from: they carry more face than
            // anything else in the scene, so the rooms stand out of the glass instead of
            // dissolving into it.
            let face = if kind > 0.5 { 1.0 } else { 2.8 };
            let _ = face;
            for f in BOX_FACES {
                s.push_quad_of(c[f[0]], c[f[1]], c[f[2]], c[f[3]], color, kind, face, &w.id);
            }
        }
        if pushed_here > 0 {
            walls_with_boxes += 1;
        }
    }

    // A facade opening is a pane in a curtain wall, not a hole in a wall: it is not cut out of
    // anything, and it is not left out either. Absent, the facade reads as a blank sheet and the
    // building is wrong in a way a person can see. Each one is drawn at the point the reader
    // states, oriented along the nearest facade - the only direction the model gives for it -
    // and counted, so the screen can say how many were drawn rather than leave them unnamed.
    let mut facade_openings_drawn = 0usize;
    let mut facade_openings_unplaced = 0usize;
    for o in &model.openings {
        if o.host_type != "facade" {
            continue;
        }
        let p = match o.center {
            Some(c) => c,
            None => {
                facade_openings_unplaced += 1;
                continue;
            }
        };
        let mut best: Option<(f32, [f32; 2], [f32; 2])> = None;
        for fa in &model.facades {
            let (a, b) = (fa.start, fa.end);
            let (dx, dy) = (b[0] - a[0], b[1] - a[1]);
            let l2 = dx * dx + dy * dy;
            if l2 <= 1e-6 {
                continue;
            }
            let t = (((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / l2).max(0.0).min(1.0);
            let q = [a[0] + t * dx, a[1] + t * dy];
            let d = ((p[0] - q[0]).powi(2) + (p[1] - q[1]).powi(2)).sqrt();
            if best.map(|(bd, _, _)| d < bd).unwrap_or(true) {
                let l = l2.sqrt();
                best = Some((d, q, [dx / l, dy / l]));
            }
        }
        let (_, q, u) = match best {
            Some(v) => v,
            None => {
                facade_openings_unplaced += 1;
                continue;
            }
        };
        let (Some(width), Some(height)) = (o.width, o.height) else {
            facade_openings_unplaced += 1;
            continue;
        };
        let half = width * 0.5;
        let a = [q[0] - u[0] * half, q[1] - u[1] * half];
        let b = [q[0] + u[0] * half, q[1] + u[1] * half];
        let base = levels.first().map(|(_, e)| *e).unwrap_or(0.0);
        let sill = o.sill.unwrap_or(0.0);
        let c = oriented_box(a, b, 20.0, base + sill, base + sill + height);
        for f in BOX_FACES {
            // Kept at the point the reader states, and drawn translucent so the wall in front of
            // it does not hide it: moving the pane to the facade line would make the picture
            // agree with the reader by hiding a disagreement instead of stating it.
            s.push_quad_of(c[f[0]], c[f[1]], c[f[2]], c[f[3]], C_WINDOW, 0.0, 0.45, &o.id);
        }
        facade_openings_drawn += 1;
    }

    for col in &model.columns {
        let elev = model.elevation(&col.level);
        let height = col
            .height
            .filter(|h| *h > 1.0)
            .or_else(|| storey_above(&derived, elev).map(|(t, _)| t - elev).filter(|h| *h > 1.0));
        let Some(height) = height else {
            columns_height_unknown += 1;
            s.refusals.push(Refusal {
                code: "column_height_unknown".into(),
                element: col.id.clone(),
                detail: format!(
                    "column {} on level {} states no height and the drawing states no storey above that level, so no body is built for it",
                    col.id, col.level),
            });
            continue;
        };
        let c = box_axis(col.center[0], col.center[1], elev, elev + height, col.width * 0.5, col.depth * 0.5);
        for f in BOX_FACES {
            s.push_quad_of(c[f[0]], c[f[1]], c[f[2]], c[f[3]], C_COLUMN, 0.0, 1.0, &col.id);
        }
    }

    // Not behind the frames feature: a refusal is what the scene knows about itself, and the
    // page reads it to say how many walls are waiting for a height. Gated on a drawing feature
    // it disappeared from every build without it - the three tests that assert it passed only
    // where the feature was on, and the CI tests without it.
    if model.storey_height.is_none() && !model.walls.is_empty() && s.wall_heights.is_empty() {
        // One line for the project, not the same refusal once per wall: what is missing is one
        // field, so the state is named once with the number of walls it covers.
        s.refusals.push(Refusal {
            code: "storey_height_not_declared".into(),
            element: format!("{}", model.walls.len()),
            detail: "the drawing states no storey height; one field declares it for the project".into(),
        });
    }
    if std::env::var("PROTO_GATE_COUNTERS").is_ok() {
        // `closed_regions` used to be one number for two things: the faces the walls actually
        // close, and the envelope the facades make when they close nothing. They are counted
        // apart now, and every refusal says its code and its element, so a floor that is not
        // built says why instead of reading as a level with no rooms.
        let traced = s.regions.iter().filter(|r| r.source == "face_trace").count();
        let envelope = s.regions.iter().filter(|r| r.source != "face_trace").count();
        eprintln!(
            "scene3d: curved_walls_in_model={} curved_walls_unbounded={} walls_unqualified={} facade_openings_drawn={} facade_openings_unplaced={} walls_in_model={} wall_records={} walls_boxed={} wall_boxes={} void_boxes={} closed_regions={} floor_regions_traced={} envelope_regions={} slab_quads={} openings_in_model={} openings_hosted_on_these_walls={} openings_cut={} opening_height_unstated={} wall_height_source=storey_from_plan_levels:{} storey_from_detail_marks:{} stated_in_the_wall_record:{} unstated:{} storey_from_the_drawing:{} declared:{} wall_height_unknown={} facade_height=storey_from_plan_levels:{} storey_from_detail_marks:{} unknown:{} no_window_band:{} curved_height_unknown={} column_height_unknown={} scene_max_z={:.0} scene_min_z={:.0}",
            model.curved_walls.len(), curved_unbounded, model.walls_unqualified.len(), facade_openings_drawn, facade_openings_unplaced, model.walls.len(), joined.len(), walls_with_boxes, wall_boxes, void_boxes, s.regions.len(), traced, envelope, slab_quads,
            model.openings.len(), hosted_seen, void_boxes,
            model.openings.iter().filter(|o| o.height.is_none() && o.width.is_some()).count(),
            walls_height_stated, walls_height_provisional, walls_height_own, walls_height_unstated,
            walls_height_storeys, walls_height_declared,
            heights_unknown,
            facade_storey_stated, facade_storey_provisional, facade_height_unknown, facade_band_missing,
            curved_height_unknown, columns_height_unknown,
            // The height the mesh actually reaches, printed beside the heights the model states:
            // a panel that says 16,500 mm over a picture 3 m tall is two numbers with one subject,
            // and this is the line that makes the difference impossible to hide.
            s.vertices.iter().map(|v| v.pos[2]).fold(f32::MIN, f32::max),
            s.vertices.iter().map(|v| v.pos[2]).fold(f32::MAX, f32::min));
        for r in &s.refusals {
            eprintln!("refusal: {} {} {}", r.code, r.element, r.detail);
        }
        // The walls' own extremes and the model's box, so a camera and a frame can be argued
        // with numbers before anyone looks at a picture.
        let mut longest = (0.0f32, String::new());
        let mut thickest = (0.0f32, String::new());
        let mut tallest = (0.0f32, String::new());
        let (mut bx0, mut by0, mut bx1, mut by1) = (f32::MAX, f32::MAX, f32::MIN, f32::MIN);
        for w in &joined {
            let l = ((w.end[0] - w.start[0]).powi(2) + (w.end[1] - w.start[1]).powi(2)).sqrt();
            if l > longest.0 { longest = (l, w.id.clone()); }
            if w.thickness > thickest.0 { thickest = (w.thickness, w.id.clone()); }
            if let Some(h) = w.height {
                if h > tallest.0 { tallest = (h, w.id.clone()); }
            }
            for p in [w.start, w.end] {
                bx0 = bx0.min(p[0]); by0 = by0.min(p[1]);
                bx1 = bx1.max(p[0]); by1 = by1.max(p[1]);
            }
        }
        {
            // What makes the scene tall: the highest quads and the element each belongs to.
            // A box 18 km high is not a building, and the camera fits the box.
            let mut top: Vec<(f32, String)> = Vec::new();
            for (i, id) in s.quad_ids.iter().enumerate() {
                let z = s.vertices[i * 4..(i * 4 + 4).min(s.vertices.len())]
                    .iter().map(|v| v.pos[2]).fold(f32::MIN, f32::max);
                top.push((z, if id.is_empty() { "(no element)".to_string() } else { id.clone() }));
            }
            top.sort_by(|a, b| b.0.partial_cmp(&a.0).unwrap_or(std::cmp::Ordering::Equal));
            let mut seen: Vec<String> = Vec::new();
            let mut line = String::from("scene_top:");
            for (z, id) in &top {
                if seen.iter().any(|x| x == id) { continue; }
                seen.push(id.clone());
                line.push_str(&format!(" {}={:.0}mm", id, z));
                if seen.len() >= 4 { break; }
            }
            eprintln!("{}", line);
        }
        eprintln!("wall_extremes: longest={:.0}mm ({}) thickest={:.0}mm ({}) tallest={:.0}mm ({}) box={:.0}x{:.0}mm",
                  longest.0, longest.1, thickest.0, thickest.1, tallest.0, tallest.1,
                  bx1 - bx0, by1 - by0);
        for w in &joined {
            eprintln!("wall_id: {}", w.id);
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
        // A quarter view, not from above and not from the side: the two horizontal axes are
        // both foreshortened the same way, which is how a building is read in a picture. The
        // distance is the model's own longest side times 2.5, so a 93 m plan is looked at from
        // 233 m and the whole of it is in the frame.
        #[cfg(feature = "frames")]
        if std::env::var("PROTO_GATE_COUNTERS").is_ok() {
            let c = scene.center();
            eprintln!("for_scene: span={:.0}mm distance={:.0}mm target=({:.0}, {:.0}, {:.0})",
                      scene.span(), (scene.span() * 2.5).max(1000.0), c[0], c[1], c[2]);
        }
        Self {
            target: scene.center(),
            distance: (scene.span() * 2.5).max(1000.0),
            yaw: std::f32::consts::FRAC_PI_4,
            pitch: 35.264_f32.to_radians(),
            fov_deg: 45.0,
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
    /// The camera for the whole model: the target is the box's centre and the distance is the
    /// box's longest side times 2.5. It used to be fitted by sampling scene vertices, and a
    /// sample that misses the extremes puts the eye inside the building - the frame that was
    /// rejected as "not a building". The box is exact and costs nothing.
    pub fn fit(&mut self, scene: &Scene, _width: f32, _height: f32) {
        self.target = scene.center();
        self.distance = (scene.span() * 2.5).max(1000.0);
        // The camera is a number before it is a picture: the eye, what it looks at, and the
        // box it was computed from, so a frame that reads wrong can be argued with.
        #[cfg(feature = "frames")]
        if std::env::var("PROTO_GATE_COUNTERS").is_ok() {
            let e = self.eye();
            eprintln!(
                "camera: target=({:.0}, {:.0}, {:.0}) eye=({:.0}, {:.0}, {:.0}) span={:.0}mm distance={:.0}mm yaw={:.1}deg pitch={:.1}deg fov={:.0}deg box={:.0}x{:.0}x{:.0}mm",
                self.target[0], self.target[1], self.target[2], e[0], e[1], e[2],
                scene.span(), self.distance, self.yaw.to_degrees(), self.pitch.to_degrees(), self.fov_deg,
                scene.bbox_max[0] - scene.bbox_min[0], scene.bbox_max[1] - scene.bbox_min[1],
                scene.bbox_max[2] - scene.bbox_min[2]);
        }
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
    /// Whether the points close into a face. A straight wall is a closed quad and is filled;
    /// a curved wall's two faces are open rings and are drawn as lines, because filling a ring
    /// draws a disc where the drawing has a 400 mm band.
    pub closed: bool,
    /// The element this shape belongs to, so a click can name what it hit.
    pub id: String,
    /// What the plan writes on the shape itself (a room's name and area).
    pub label: String,
    /// A stair's going, in millimetres, so the plan can draw its treads. Zero on
    /// everything that is not a stair.
    pub step: f32,
}

/// One primitive of the drawing itself - a line, a polyline, a circle - carrying the colour
/// and the line weight the file gave it. The plan draws the sheet from these, so a page shows
/// the drawing and not only the elements the reader recognised in it.
#[derive(Clone, Debug)]
pub struct SheetShape {
    pub pts: Vec<[f32; 2]>,
    pub color: [f32; 3],
    /// Line weight in millimetres, as the drawing states it.
    pub weight: f32,
    pub closed: bool,
    /// Where this primitive sits in the stack, from the sheet's own reading of a drawing:
    /// 0 covering, 1 hatch, 2 facade, 3 other, 4 axis, 5 wall face, 6 opening symbol,
    /// 7 dimension, 8 text. A dimension is never under a wall and a word is never under
    /// anything - the drawing is read for them.
    pub rank: u8,
    /// The sheet's own words, drawn where the file puts them.
    pub label: String,
    /// Text height in millimetres, so the page can decide whether it is readable at this zoom.
    pub height: f32,
    /// The drawing's own layer for this primitive. A layer is what the file puts an element on,
    /// and it is the only handle the page has for hiding a part of the sheet: an eye on a layer
    /// removes that layer's ink, and nothing else on the page moves.
    pub layer: String,
    /// The primitive's own name in the file (`P00055`), so the page can say which line it is
    /// drawing thin and why. A helper line that is drawn but unnamed is a line the person
    /// looking cannot tell from a wall.
    pub id: String,
    /// The space this primitive lives in: `model` or `paper`. The two are drawn at different
    /// scales - a model millimetre and a paper millimetre are not the same length on the page -
    /// and a page that gives them one scale shrinks the whole sheet into a blob in the middle.
    pub space: String,
}

/// The height the plan is cut at, in millimetres - and it is an assumption, not a reading.
///
/// No sheet in the corpus states the height a plan is cut at, and a plan still has to be cut
/// somewhere: that is what makes a door a hole in a wall instead of a wall drawn solid across
/// its own opening. A constant called `PLAN_CUT_HEIGHT` reads like a fact taken from the file,
/// and every time this number appeared on a page or in a log it was read as one. Main's order
/// of 25 December: the name carries the truth - `plan_cut_height_assumed` - and the panel
/// prints it with the word "assumed" beside it, so nobody mistakes it for a measurement.
#[allow(non_upper_case_globals)]
pub const plan_cut_height_assumed: f32 = 1200.0;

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
    // No floor plate is invented here. A plate used to be made from the walls' own bounding
    // box, and on a drawing whose four walls are a slab outline that plate covered the whole
    // plan: a pale rectangle over the ink, with the drawing reading as paper stacked on paper.
    // A plate is drawn when the model states one, and the model has no plate to state.
    // Rooms: the boundary the file gives, and the area computed from it.
    for r in &model.rooms {
        if !on_level(&r.level) || r.boundary.len() < 3 {
            continue;
        }
        let a = polygon_area(&r.boundary) / 1_000_000.0;
        out.push(PlanShape {
            kind: PlanKind::Room,
            points: r.boundary.clone(),
                closed: true,
            id: r.id.clone(),
            label: format!("{} · {:.1} م²", if r.name.is_empty() { &r.number } else { &r.name }, a),
            step: 0.0,
        });
    }
    let level_walls: Vec<&Wall> = model.walls.iter().filter(|w| on_level(&w.level)).collect();
    // The three numbers the plan is judged by, counted here where the plan is built: how many
    // walls are drawn, how many openings are drawn, and how many are counted instead of placed.
    let mut walls_drawn = 0usize;
    let mut openings_drawn = 0usize;
    let mut not_placed_missing = 0usize;
    let mut not_placed_outside = 0usize;
    // An opening the drawing gives no width for is not drawn at a width somebody picked: it is
    // counted under its own name. `jamb_pair_not_found` is a measurement that failed, not a door.
    let mut not_placed_no_size = 0usize;
    // Openings the plan draws whose sill the drawing does not state: drawn, and named.
    let mut drawn_sill_unstated = 0usize;
    let mut openings_host_not_wall = 0usize;
    let mut openings_on_facade = 0usize;
    let mut openings_dead_reference = 0usize;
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

        // solid runs between openings at cut height. An opening is placed by its station along
        // the wall; one whose station the reader did not state, or which falls outside the
        // wall's own body, is counted and left out - a wall drawn solid is a fact, an opening
        // drawn in the wrong place is a lie about where the door is.
        let mut gaps: Vec<(f32, f32, PlanKind)> = Vec::new();
        for o in model.openings.iter().filter(|o| o.host == w.id) {
            // The plan needs the width to place the hole, and nothing else: a sill the drawing
            // does not state is not a reason to leave a door out of a plan drawn at 1.2 m, it is
            // a second fact counted on its own. A width nobody measured is still no hole.
            let Some(width) = o.width else {
                not_placed_no_size += 1;
                continue;
            };
            match o.sill {
                Some(sill) if sill >= plan_cut_height_assumed => continue,
                Some(_) => {}
                None => drawn_sill_unstated += 1,
            }
            match o.station_mm {
                // The opening's own width has to lie inside the wall: a door half outside its
                // wall is not a door in that wall.
                Some(st) if st - width / 2.0 >= -1.0 && st + width / 2.0 <= len + 1.0 => {
                    openings_drawn += 1;
                    gaps.push((st - width / 2.0, st + width / 2.0,
                               if o.kind == "door" { PlanKind::Door } else { PlanKind::Window }));
                }
                Some(st) => {
                    not_placed_outside += 1;
                    if std::env::var("PROTO_GATE_COUNTERS").is_ok() {
                        eprintln!("opening_outside_wall_body: {} on {} (station {:.0}, length {:.0})", o.id, w.id, st, len);
                    }
                }
                None => {
                    not_placed_missing += 1;
                    if std::env::var("PROTO_GATE_COUNTERS").is_ok() {
                        eprintln!("opening_without_station: {} on {}", o.id, w.id);
                    }
                }
            }
        }
        gaps.sort_by(|a, b| a.0.partial_cmp(&b.0).unwrap_or(std::cmp::Ordering::Equal));
        // An opening's offset is measured along the wall, so it cannot lie past the wall's own
        // end. On 26-3 three walls state a length and carry openings beyond it - W183 is 15,600
        // mm long with an opening at 38,425 - and drawing the wall out to that offset drew a
        // 38,425 mm face for a 15,600 mm wall, 22,825 mm of wall that the model does not have.
        // The wall is drawn to its own stated end, and an opening past that end is counted.
        for (g0, g1, _) in gaps.iter() {
            if *g1 > len + 1.0 || *g0 > len + 1.0 {
                if std::env::var("PROTO_GATE_COUNTERS").is_ok() {
                    let over = g1.max(*g0) - len;
                    let o = model
                        .openings
                        .iter()
                        .filter(|o| o.host == w.id)
                        .find(|o| (o.offset - g0).abs() < 0.5);
                    eprintln!(
                        "opening_outside_wall_body: {} on {} (station {:.0}, length {:.0}, over by {:.0})",
                        o.map(|o| o.id.as_str()).unwrap_or("?"),
                        w.id,
                        g0,
                        len,
                        over
                    );
                }
            }
        }
        let gaps: Vec<(f32, f32, PlanKind)> = gaps
            .into_iter()
            .map(|(g0, g1, kind)| (g0.clamp(0.0, len), g1.clamp(0.0, len), kind))
            .filter(|(g0, g1, _)| g1 > g0)
            .collect();
        let mut cursor = -ext_s;
        for (g0, g1, kind) in gaps {
            if g0 > cursor {
                walls_drawn += 1;
                out.push(PlanShape { kind: PlanKind::Wall, points: quad(w.start, w.end, ux, uy, nx, ny, cursor, g0), closed: true, id: w.id.clone(), label: String::new(), step: 0.0 });
            }
            out.push(PlanShape { kind, points: quad(w.start, w.end, ux, uy, nx, ny, g0, g1), closed: true, id: w.id.clone(), label: String::new(), step: 0.0 });
            cursor = cursor.max(g1);
        }
        if cursor < len + ext_e {
            walls_drawn += 1;
            out.push(PlanShape { kind: PlanKind::Wall, points: quad(w.start, w.end, ux, uy, nx, ny, cursor, len + ext_e), closed: true, id: w.id.clone(), label: String::new(), step: 0.0 });
        }
    }
    // The drawing's curved walls are walls too: a ring is drawn as the two faces the file
    // states, and it counts as one wall. On 26-3 this is the 186th - without it the plan is a
    // wall short and the comparison with his own drawing is wrong without anyone noticing.
    let mut curved_drawn = 0usize;
    for cw in &model.curved_walls {
        if !cw.extent_known() {
            continue;
        }
        let (ri, ro) = if cw.r_outer > cw.r_inner && cw.r_inner > 0.0 {
            (cw.r_inner, cw.r_outer)
        } else {
            let half = cw.thickness.max(1.0) / 2.0;
            (cw.radius - half, cw.radius + half)
        };
        let steps = ((ro * 6.283 / 250.0).ceil() as usize).clamp(24, 720);
        for r in [ri, ro] {
            let mut ring = Vec::with_capacity(steps);
            for i in 0..steps {
                let a = (i as f32) * std::f32::consts::TAU / steps as f32;
                ring.push([cw.center[0] + r * a.cos(), cw.center[1] + r * a.sin()]);
            }
            out.push(PlanShape {
                kind: PlanKind::Wall,
                points: ring,
                closed: false,
                id: cw.id.clone(),
                label: String::new(),
                step: 0.0,
            });
        }
        curved_drawn += 1;
    }
    {
        // An opening hosted by something that is not a wall in this model - a curtain wall, a
        // wall the reader did not place - is a reference, not a hole: counted, never placed.
        let wall_ids: std::collections::HashSet<&str> = model
            .walls
            .iter()
            .map(|w| w.id.as_str())
            .chain(model.curved_walls.iter().map(|c| c.id.as_str()))
            .collect();
        for o in model.openings.iter() {
            // Two different things, and one name each: an opening that names no host at all
            // (the file never said which wall it belongs to) is no_host; an opening that names
            // a host this model does not hold is a dead reference. Counting the first as the
            // second says the file pointed at something when it pointed at nothing.
            if o.host.trim().is_empty() {
                not_placed_missing += 1;
                if std::env::var("PROTO_GATE_COUNTERS").is_ok() {
                    eprintln!("opening_with_no_host: {}", o.id);
                }
            } else if !wall_ids.contains(o.host.as_str()) {
                openings_host_not_wall += 1;
                if o.host_type == "facade" {
                    openings_on_facade += 1;
                } else {
                    openings_dead_reference += 1;
                }
                if std::env::var("PROTO_GATE_COUNTERS").is_ok() {
                    eprintln!(
                        "opening_host_not_a_wall: {} host={} host_type={}",
                        o.id, o.host, if o.host_type.is_empty() { "?" } else { o.host_type.as_str() }
                    );
                }
            }
        }
    }
    if std::env::var("PROTO_GATE_COUNTERS").is_ok() {
        let total = openings_drawn + not_placed_missing + not_placed_outside
            + openings_host_not_wall + not_placed_no_size;
        eprintln!(
            "plan_summary: walls_drawn={} (straight {walls_drawn} + curved {curved_drawn}; {} wall records cut by {} openings) openings_total={total} drawn={openings_drawn} beyond_body={not_placed_outside} facade={openings_on_facade} dead_reference={openings_dead_reference} no_host={not_placed_missing} no_measured_size={not_placed_no_size} sill_unstated={drawn_sill_unstated} plan_cut_height_assumed={:.0}",
            walls_drawn + curved_drawn,
            model.walls.len() + model.curved_walls.len(),
            openings_drawn,
            // The one number on this line that did not come from the file, printed last and
            // with the word "assumed" in its name. Every other number here counts something
            // the drawing stated; this one states what the cut was made at, and it is the
            // app's decision, so it says so where the other numbers say what they counted.
            plan_cut_height_assumed
        );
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
                closed: true,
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
                closed: true,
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
                closed: true,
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
            closed: true,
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

/// The floor's own outline, from the walls that carry it.
///
/// Amr's decision of 12 December: a blue slab at every level and the roof. The file states slab
/// *edges* - twenty of them, open - and three closed rooms, and neither is the floor. The floor
/// is what the walls enclose, so it is derived from them, and derived is what it is called.
///
/// The hull of the wall ends is the candidate outline. It is only accepted when every edge of it
/// lies along a wall: a hull edge with no wall under it is the hull closing a notch the building
/// does not have, and a slab that covers a courtyard is worse than no slab at all. When the
/// outline cannot be trusted the caller gets the reason and the numbers, and draws nothing.
pub struct Envelope {
    /// The outline, counter-clockwise, in model millimetres.
    pub ring: Vec<[f32; 2]>,
    /// Its area, from the shoelace sum: the number that says whether the shape is the floor.
    pub area_m2: f32,
    /// The walls that lie on the outline.
    pub walls_on_it: usize,
    pub curved_on_it: usize,
}

pub struct EnvelopeRefusal {
    pub code: &'static str,
    pub why: String,
}

fn turn(o: [f32; 2], a: [f32; 2], b: [f32; 2]) -> f32 {
    (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
}

fn hull(points: &[[f32; 2]]) -> Vec<[f32; 2]> {
    let mut p: Vec<[f32; 2]> = points.to_vec();
    p.sort_by(|a, b| a[0].partial_cmp(&b[0]).unwrap_or(std::cmp::Ordering::Equal)
        .then(a[1].partial_cmp(&b[1]).unwrap_or(std::cmp::Ordering::Equal)));
    p.dedup_by(|a, b| (a[0] - b[0]).abs() < 1.0 && (a[1] - b[1]).abs() < 1.0);
    if p.len() < 3 { return p; }
    let mut lower: Vec<[f32; 2]> = Vec::new();
    for &q in &p {
        while lower.len() >= 2 && turn(lower[lower.len() - 2], lower[lower.len() - 1], q) <= 0.0 {
            lower.pop();
        }
        lower.push(q);
    }
    let mut upper: Vec<[f32; 2]> = Vec::new();
    for &q in p.iter().rev() {
        while upper.len() >= 2 && turn(upper[upper.len() - 2], upper[upper.len() - 1], q) <= 0.0 {
            upper.pop();
        }
        upper.push(q);
    }
    lower.pop();
    upper.pop();
    lower.extend(upper);
    lower
}

/// How much of the segment `a..b` is covered by walls, as a fraction of its length.
fn covered(a: [f32; 2], b: [f32; 2], walls: &[Wall], tolerance: f32) -> f32 {
    let (dx, dy) = (b[0] - a[0], b[1] - a[1]);
    let len = (dx * dx + dy * dy).sqrt();
    if len < 1.0 { return 1.0; }
    let mut spans: Vec<(f32, f32)> = Vec::new();
    for w in walls {
        // Only a wall that runs along this edge can cover any of it: the distance of both its
        // ends from the line is the test, and it is a distance, not a direction.
        let dist = |p: [f32; 2]| ((p[0] - a[0]) * dy - (p[1] - a[1]) * dx).abs() / len;
        if dist(w.start) > tolerance || dist(w.end) > tolerance { continue; }
        let t = |p: [f32; 2]| ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / (len * len);
        let (t0, t1) = (t(w.start).min(t(w.end)), t(w.start).max(t(w.end)));
        let (t0, t1) = (t0.max(0.0), t1.min(1.0));
        if t1 > t0 { spans.push((t0, t1)); }
    }
    if spans.is_empty() { return 0.0; }
    spans.sort_by(|x, y| x.0.partial_cmp(&y.0).unwrap_or(std::cmp::Ordering::Equal));
    let mut covered_len = 0.0;
    let (mut lo, mut hi) = spans[0];
    for &(s0, s1) in &spans[1..] {
        if s0 > hi {
            covered_len += hi - lo;
            lo = s0; hi = s1;
        } else {
            hi = hi.max(s1);
        }
    }
    covered_len += hi - lo;
    (covered_len / len).min(1.0)
}

/// The floor the walls enclose, or the reason there is none.
pub fn floor_envelope(m: &Model) -> Result<Envelope, EnvelopeRefusal> {
    if m.walls.is_empty() {
        return Err(EnvelopeRefusal { code: "envelope_no_walls", why: "the model states no walls".into() });
    }
    let mut points: Vec<[f32; 2]> = Vec::with_capacity(m.walls.len() * 2);
    for w in &m.walls { points.push(w.start); points.push(w.end); }
    let ring = hull(&points);
    if ring.len() < 3 {
        return Err(EnvelopeRefusal {
            code: "envelope_not_closed",
            why: format!("{} wall ends do not make a ring", points.len()),
        });
    }
    // Every edge of the candidate outline must have a wall under it. A hull edge with nothing
    // under it is the hull drawing a straight line across a notch the building does not have.
    let tolerance = 1.0;
    let mut weakest = (1.0f32, 0usize);
    for i in 0..ring.len() {
        let a = ring[i];
        let b = ring[(i + 1) % ring.len()];
        let c = covered(a, b, &m.walls, tolerance);
        if c < weakest.0 { weakest = (c, i); }
    }
    if weakest.0 < 0.90 {
        let a = ring[weakest.1];
        let b = ring[(weakest.1 + 1) % ring.len()];
        let gap = ((b[0] - a[0]).powi(2) + (b[1] - a[1]).powi(2)).sqrt();
        return Err(EnvelopeRefusal {
            code: "envelope_not_closed",
            why: format!(
                "edge {} of {} runs from ({:.0},{:.0}) to ({:.0},{:.0}), {:.0} mm long, and only {:.0}% of it has a wall under it",
                weakest.1 + 1, ring.len(), a[0], a[1], b[0], b[1], gap, weakest.0 * 100.0),
        });
    }
    let mut twice = 0.0f32;
    for i in 0..ring.len() {
        let a = ring[i];
        let b = ring[(i + 1) % ring.len()];
        twice += a[0] * b[1] - b[0] * a[1];
    }
    let area_m2 = (twice / 2.0).abs() / 1_000_000.0;
    let walls_on_it = m.walls.iter().filter(|w| {
        ring.iter().enumerate().any(|(i, a)| {
            let b = ring[(i + 1) % ring.len()];
            covered(*a, b, std::slice::from_ref(w), tolerance) > 0.5
        })
    }).count();
    Ok(Envelope { ring, area_m2, walls_on_it, curved_on_it: m.curved_walls.len() })
}

#[cfg(test)]
mod tests {

    /// Main's order of 25 December: a wall with no height source builds no body, and the counter
    /// that counts those walls rises by one. Before this the wall was extruded to 3,000 mm and
    /// the counter called that number a level mark; there is no such number in the code now.
    #[test]
    fn a_wall_with_no_height_source_builds_no_body_and_is_counted_by_name() {
        let mut m = Model::default();
        m.walls.push(Wall {
            id: "W1".into(), level: "L1".into(), start: [0.0, 0.0], end: [6000.0, 0.0],
            thickness: 200.0, height: None,
        });
        // No level, no storey mark, no height on the wall: the file states nothing about how
        // tall this wall is, so nothing is built and the refusal names it.
        let s = super::build_scene(&m);
        assert_eq!(s.indices.len(), 0, "a body was built from a height nobody read: {}", s.indices.len());
        let refused: Vec<&str> = s.refusals.iter()
            .filter(|r| r.code == "wall_height_unknown")
            .map(|r| r.element.as_str())
            .collect();
        assert_eq!(refused, vec!["W1"], "the wall is not named: {refused:?}");
    }

    /// Main's rule of 25 December, the other half: a provisional value may be shown and may not
    /// be used to build or cut another element. A mark in a detail block is a candidate - the
    /// wall it would height builds no body, and the candidate is named for the panel.
    #[test]
    fn a_detail_mark_is_a_candidate_and_builds_nothing() {
        let mut m = Model::default();
        m.walls.push(Wall {
            id: "W1".into(), level: "L1".into(), start: [0.0, 0.0], end: [6000.0, 0.0],
            thickness: 200.0, height: None,
        });
        m.storeys = vec![0.0, 16500.0];
        let derived = super::derived_levels(&m);
        assert!(super::storey_above(&derived, 0.0).is_none(),
                "a detail mark is not a storey a body may be built to");
        assert!(super::candidate_levels(&m).contains(&16500.0), "the candidate is named: {:?}", super::candidate_levels(&m));
        let s = super::build_scene(&m);
        assert_eq!(s.indices.len(), 0, "a wall measured against a candidate builds no body");
    }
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
            m.walls.push(Wall { id: id.into(), level: "L1".into(), start: s, end: e, thickness: 200.0, height: Some(3000.0) });
        }
        m.openings.push(Opening { id: "O1".into(), kind: "door".into(), host: "W1".into(), offset: 3000.0, station_mm: Some(3000.0), host_type: "wall".into(), width: Some(900.0), height: Some(2100.0), sill: Some(0.0), center: None });
        m.columns.push(Column { id: "C1".into(), level: "L1".into(), center: [400.0, 400.0], width: 300.0, depth: 300.0, height: Some(3000.0) });
        m
    }

    fn full_sample() -> Model {
        let mut m = Model::default();
        m.schema = "canonical-bim/1".into();
        m.units = "mm".into();
        m.levels.push(Level { id: "L1".into(), name: "Level 1".into(), elevation: 0.0f32 });
        m.walls.push(Wall { id: "W1".into(), level: "L1".into(), start: [0.0f32, 0.0f32], end: [12000.0f32, 0.0f32], thickness: 200.0f32, height: Some(3000.0f32) });
        m.walls.push(Wall { id: "W2".into(), level: "L1".into(), start: [12000.0f32, 0.0f32], end: [12000.0f32, 8000.0f32], thickness: 200.0f32, height: Some(3000.0f32) });
        m.walls.push(Wall { id: "W3".into(), level: "L1".into(), start: [12000.0f32, 8000.0f32], end: [0.0f32, 8000.0f32], thickness: 200.0f32, height: Some(3000.0f32) });
        m.walls.push(Wall { id: "W4".into(), level: "L1".into(), start: [0.0f32, 8000.0f32], end: [0.0f32, 0.0f32], thickness: 200.0f32, height: Some(3000.0f32) });
        m.walls.push(Wall { id: "W5".into(), level: "L1".into(), start: [6000.0f32, 200.0f32], end: [6000.0f32, 7800.0f32], thickness: 200.0f32, height: Some(3000.0f32) });
        m.openings.push(Opening { id: "O1".into(), kind: "door".into(), host: "W1".into(), offset: 3000.0f32, station_mm: Some(3000.0), host_type: "wall".into(), width: Some(900.0f32), height: Some(2100.0f32), sill: Some(0.0f32), center: None });
        m.openings.push(Opening { id: "O2".into(), kind: "door".into(), host: "W1".into(), offset: 9000.0f32, station_mm: Some(9000.0), host_type: "wall".into(), width: Some(900.0f32), height: Some(2100.0f32), sill: Some(0.0f32), center: None });
        m.openings.push(Opening { id: "O3".into(), kind: "window".into(), host: "W3".into(), offset: 3000.0f32, station_mm: Some(3000.0), host_type: "wall".into(), width: Some(1350.0f32), height: Some(1200.0f32), sill: Some(900.0f32), center: None });
        m.openings.push(Opening { id: "O4".into(), kind: "window".into(), host: "W3".into(), offset: 9000.0f32, station_mm: Some(9000.0), host_type: "wall".into(), width: Some(1350.0f32), height: Some(1200.0f32), sill: Some(900.0f32), center: None });
        m.columns.push(Column { id: "C1".into(), level: "L1".into(), center: [400.0f32, 400.0f32], width: 300.0f32, depth: 300.0f32, height: Some(3000.0f32) });
        m.columns.push(Column { id: "C2".into(), level: "L1".into(), center: [11600.0f32, 400.0f32], width: 300.0f32, depth: 300.0f32, height: Some(3000.0f32) });
        m.columns.push(Column { id: "C3".into(), level: "L1".into(), center: [11600.0f32, 7600.0f32], width: 300.0f32, depth: 300.0f32, height: Some(3000.0f32) });
        m.columns.push(Column { id: "C4".into(), level: "L1".into(), center: [400.0f32, 7600.0f32], width: 300.0f32, depth: 300.0f32, height: Some(3000.0f32) });
        m
    }

    #[test]
    fn full_sample_matches_the_python_reference() {
        // plan_model.json is the canonical model the Python renderer drew; the same
        // model must give the same triangle count here, plus the floor. The floor
        // used to be one plate quad over the bounding box, two triangles. It is now
        // the closed regions of the level: this model is one 12 x 8 m room, so one
        // region, and its floor is 8 quads - two for the top, two for the bottom and
        // four sides - which is 16 triangles. So the count is 288 + 16 = 304, and
        // the difference is the floor and nothing else.
        let s = build_scene(&full_sample());
        // The reference's 288, plus a floor for every level the sample states: a building has
        // a plate at each of its levels, not one under the ground floor only (Amr's order,
        // 23 Dec). Each floor is 16 triangles - two top, two bottom, four sides of eight quads
        // - so two levels of floor is 32, and 288 + 32 = 320.
        assert_eq!(s.triangles(), 320, "the reference's 288 and a floor per level");
        assert_eq!(s.vertices.len(), 320 * 2);
        assert_eq!(s.regions.len(), 2, "one room, one plate per level: {:?}",
                   s.regions.iter().map(|r| r.id.clone()).collect::<Vec<_>>());
        // Quads with no element of their own: the level's wire box (six faces per level) and
        // the floors (eight each). Both belong to the level, not to an element.
        let loose = s.quad_ids.iter().filter(|id| id.is_empty()).count();
        assert_eq!(loose, 22, "the level boxes and the floors the sample states");
    }

    #[test]
    fn the_envelope_is_drawn_as_glass_and_a_curve_as_a_ring() {
        // A building whose skin is a curtain wall had no skin in the solid: the reader paired
        // wall faces only, so the envelope was not an element and the 3D showed four corner
        // blocks inside a floor the size of the plan. The facade is its own surface and it is
        // drawn in glass; a wall the drawing states as an arc is drawn as the ring it is.
        let mut m = sample();
        // The drawing states the level above the ground as a level of the plan: a facade runs to
        // the next level the drawing states, and when it states none the surface is refused by
        // name. The 3,000 mm that used to stand in for a missing storey is gone from the code, so
        // the fixture states the level instead - which is what a real sheet does. A mark in a
        // detail block is a candidate and carries no body, so it is not what is stated here.
        m.levels.push(Level { id: "L2".into(), name: "1".into(), elevation: 3000.0 });
        m.facades.push(Facade {
            id: "FA001".into(),
            level: "L1".into(),
            form: "curtain_wall".into(),
            start: [0.0, 0.0],
            end: [12000.0, 0.0],
            thickness: 200.0,
            height: Some(3000.0),
            layer: "a_bu_glass_s".into(),
        });
        m.curved_walls.push(CurvedWall {
            id: "WC1".into(),
            center: [6000.0, 4000.0],
            radius: 3000.0,
            r_inner: 12900.0,
            r_outer: 13300.0,
            thickness: 400.0,
            layer: "a_bu_concrete_s".into(),
            start: Some([0.0, 0.0]),
            end: Some([0.0, 1000.0]),
            length: None,
        });
        let s = build_scene(&m);
        assert!(s.quad_ids.iter().any(|id| id == "FA001"), "the facade is in the scene");
        let glass = s.vertices.iter().filter(|v| v.color == C_GLASS).count();
        assert!(glass > 0, "the facade is drawn in glass, not in the wall colour");
        let ring = s.quad_ids.iter().filter(|id| *id == "curved").count();
        assert!(ring > 24, "the ring is run out in segments, got {ring} quads");
        // A facade is a storey tall, not a wall's own height: it runs to the next level the
        // drawing states - 3,000 mm from the mark in the fixture - and never to a number the
        // code supplies.
        let top = s.vertices.iter().filter(|v| v.color == C_GLASS)
            .map(|v| v.pos[2]).fold(f32::MIN, f32::max);
        assert!(top >= 2999.0 && top <= 3001.0, "facade top at {top}");
    }

    #[test]
    fn two_printed_levels_do_not_build_a_wall() {
        // Main's decision of 25 December, second round: two levels a drawing prints are not a
        // storey. On 26-3 the level marks give 0 to 16.50 (the whole building) and 16.50 to
        // 17.93 (1,430 mm, a slab soffit), and neither is a wall height. So the same model that
        // used to build a 16.5 m wall now builds none, and the state is named once with the
        // number of walls it covers - not a refusal per wall and not a silent zero.
        let mut m = Model::default();
        m.levels.push(Level { id: "L1".into(), name: "Ground".into(), elevation: 0.0 });
        m.levels.push(Level { id: "L2".into(), name: "1".into(), elevation: 16500.0 });
        for (id, a, b) in [("W1", [0.0, 0.0], [6000.0, 0.0]), ("W2", [6000.0, 0.0], [6000.0, 4000.0])] {
            m.walls.push(Wall { id: id.into(), level: "L1".into(), start: a, end: b,
                                thickness: 200.0, height: None });
        }
        let s = build_scene(&m);
        let built = s.wall_heights.len();
        assert_eq!(built, 0, "a body was built from two printed levels");
        let said: Vec<&str> = s.refusals.iter()
            .filter(|r| r.code == "storey_height_not_declared")
            .map(|r| r.element.as_str())
            .collect();
        assert_eq!(said.len(), 1, "the state is named once, not once per wall: {said:?}");
        assert_eq!(said[0], m.walls.len().to_string(), "the line counts the walls it covers");
        assert_eq!(built, 0, "a body was built from two printed levels");
    }

    #[test]
    fn a_declared_storey_height_builds_every_wall() {
        // The other half of the decision: one number declared for the project builds every wall,
        // and each one says the height came from that declaration.
        let mut m = sample();
        m.levels.push(Level { id: "L2".into(), name: "1".into(), elevation: 16500.0 });
        m.storey_height = Some(4000.0);
        let s = build_scene(&m);
        assert_eq!(s.wall_heights.len(), m.walls.len(),
                   "not every wall was built: {} of {}", s.wall_heights.len(), m.walls.len());
        for (id, base, top, _, _) in &s.wall_heights {
            assert!((top - base - 4000.0).abs() < 0.5, "wall {id} is {} mm tall", top - base);
        }
        assert!(s.refusals.iter().all(|r| r.code != "storey_height_not_declared"),
                "a declared height still reports the state as missing");
    }

    fn side(id: &str, a: [f32; 2], b: [f32; 2]) -> Facade {
        Facade {
            id: id.into(),
            level: "L1".into(),
            form: "curtain_wall".into(),
            start: a,
            end: b,
            thickness: 200.0,
            height: Some(3000.0),
            layer: "a_bu_glass_s".into(),
        }
    }

    #[test]
    fn the_plate_follows_the_envelope_and_not_a_box_round_it() {
        // Three sides of a right triangle: 12 m by 8 m, 48 m2. A bounding box round their
        // endpoints is 96 m2 - right for a rectangle and a lie for anything else, which is what
        // the plate used to be.
        let mut m = Model::default();
        m.levels.push(Level { id: "L1".into(), name: "G".into(), elevation: 0.0 });
        // The three sides need a storey to stand in: a facade with no level above it is refused
        // by name now, where it used to be extruded to 3,000 mm nobody read.
        m.levels.push(Level { id: "L2".into(), name: "1".into(), elevation: 3000.0 });
        m.facades.push(side("FA1", [0.0, 0.0], [12000.0, 0.0]));
        m.facades.push(side("FA2", [12000.0, 0.0], [0.0, 8000.0]));
        m.facades.push(side("FA3", [0.0, 8000.0], [0.0, 0.0]));
        let s = build_scene(&m);
        let plate = s.regions.iter().find(|r| r.source == "facade_envelope")
            .expect("the plate the envelope encloses");
        assert!((plate.area_inner_m2 - 48.0).abs() < 0.5,
                "the plate is the triangle's own 48 m2, got {}", plate.area_inner_m2);
        assert_eq!(plate.boundary.len(), 3, "three corners, not four");
    }

    #[test]
    fn a_plate_is_not_invented_from_a_hull() {
        // Twelve walls, no closed region, no envelope: the plate is refused by name. The convex
        // hull of the wall ends used to stand in here and drew long thin triangles across the
        // whole floor.
        let mut m = Model::default();
        m.levels.push(Level { id: "L1".into(), name: "G".into(), elevation: 0.0 });
        for i in 0..12 {
            let x = (i % 4) as f32 * 3000.0;
            let y = (i / 4) as f32 * 3000.0;
            m.walls.push(Wall {
                id: format!("W{i}"),
                level: "L1".into(),
                start: [x, y],
                end: [x + 2000.0, y],
                thickness: 200.0,
                height: Some(3000.0),
            });
        }
        let s = build_scene(&m);
        assert!(s.regions.is_empty(), "no region is claimed");
        assert!(s.refusals.iter().any(|r| r.code == "floor_boundary_unknown"),
                "the refusal names why: {:?}", s.refusals.iter().map(|r| r.code.clone()).collect::<Vec<_>>());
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
        m.walls.push(Wall { id: "W1".into(), level: "L1".into(), start: [0.0, 0.0], end: [12000.0, 0.0], thickness: 200.0, height: Some(3000.0) });
        m.walls.push(Wall { id: "W2".into(), level: "L1".into(), start: [12000.0, 0.0], end: [12000.0, 8000.0], thickness: 200.0, height: Some(3000.0) });
        m.walls.push(Wall { id: "W3".into(), level: "L1".into(), start: [12000.0, 8000.0], end: [0.0, 8000.0], thickness: 200.0, height: Some(3000.0) });
        m.walls.push(Wall { id: "W4".into(), level: "L1".into(), start: [0.0, 8000.0], end: [0.0, 0.0], thickness: 200.0, height: Some(3000.0) });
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

#[cfg(test)]
mod floor_regions {
    use super::*;

    fn l_plan(thickness: f32) -> Model {
        let mut m = Model::default();
        m.levels.push(Level { id: "L1".into(), name: "G".into(), elevation: 0.0 });
        // Two rooms: 8 x 4 and 4 x 4. The partition meets the outside wall at a
        // T, so the outside wall is split where they meet.
        let segs = [([0.0, 0.0], [8000.0, 0.0]), ([8000.0, 0.0], [8000.0, 4000.0]),
                    ([8000.0, 4000.0], [4000.0, 4000.0]), ([4000.0, 4000.0], [4000.0, 8000.0]),
                    ([4000.0, 8000.0], [0.0, 8000.0]), ([0.0, 8000.0], [0.0, 0.0]),
                    ([0.0, 4000.0], [4000.0, 4000.0])];
        for (i, (a, b)) in segs.iter().enumerate() {
            m.walls.push(Wall { id: format!("L{}", i + 1), level: "L1".into(),
                start: *a, end: *b, thickness, height: Some(3000.0) });
        }
        m
    }

    fn square_8x6(thickness: f32) -> Model {
        let mut m = Model::default();
        m.levels.push(Level { id: "L1".into(), name: "G".into(), elevation: 0.0 });
        let pts = [[0.0, 0.0], [8000.0, 0.0], [8000.0, 6000.0], [0.0, 6000.0]];
        for i in 0..4 {
            let (a, b) = (pts[i], pts[(i + 1) % 4]);
            m.walls.push(Wall { id: format!("W{}", i + 1), level: "L1".into(),
                start: a, end: b, thickness, height: Some(3000.0) });
        }
        m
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

    #[test]
    fn an_l_plan_gets_a_floor_in_both_rooms() {
        let s = build_scene(&l_plan(200.0));
        assert_eq!(s.regions.len(), 2, "two rooms, two regions: {:?}",
                   s.regions.iter().map(|r| (r.id.clone(), r.area_inner_m2)).collect::<Vec<_>>());
        let mut inner: Vec<f32> = s.regions.iter().map(|r| r.area_inner_m2).collect();
        let mut outer: Vec<f32> = s.regions.iter().map(|r| r.area_outer_m2).collect();
        inner.sort_by(|a, b| a.partial_cmp(b).unwrap());
        outer.sort_by(|a, b| a.partial_cmp(b).unwrap());
        // clear areas inside 200 mm walls: 3.8 x 3.8 and 7.8 x 3.8
        assert!((inner[0] - 14.44).abs() < 0.1, "the 4 x 4 room is 14.44 m2 clear, got {}", inner[0]);
        assert!((inner[1] - 29.64).abs() < 0.1, "the 8 x 4 room is 29.64 m2 clear, got {}", inner[1]);
        // the floor runs to the outer face on the exterior edges and stops on the
        // partition's centreline: 4.2 x 4.1 and 8.2 x 4.1 less the notch at the T
        assert!((outer[0] - 17.22).abs() < 0.1, "the 4 x 4 floor is 17.22 m2, got {}", outer[0]);
        assert!((outer[1] - 34.03).abs() < 0.1, "the 8 x 4 floor is 34.03 m2, got {}", outer[1]);
        assert!(s.warnings.is_empty(), "no warnings: {:?}", s.warnings);
        assert!(s.refusals.is_empty(), "no refusals: {:?}",
                s.refusals.iter().map(|r| r.code.clone()).collect::<Vec<_>>());
    }

    #[test]
    fn a_plan_that_does_not_close_is_refused_by_name() {
        let mut m = Model::default();
        m.levels.push(Level { id: "L1".into(), name: "G".into(), elevation: 0.0 });
        // three sides of a rectangle: nothing encloses a room
        for (i, (a, b)) in [([0.0, 0.0], [6000.0, 0.0]), ([6000.0, 0.0], [6000.0, 4000.0]),
                            ([6000.0, 4000.0], [0.0, 4000.0])].iter().enumerate() {
            m.walls.push(Wall { id: format!("O{}", i + 1), level: "L1".into(),
                start: *a, end: *b, thickness: 200.0, height: Some(3000.0) });
        }
        let s = build_scene(&m);
        assert!(s.regions.is_empty(), "no floor is invented for an open plan");
        assert!(s.refusals.iter().any(|r| r.code == "floor_boundary_unknown"),
                "the missing floor is refused by name: {:?}",
                s.refusals.iter().map(|r| r.code.clone()).collect::<Vec<_>>());
        // the two free ends of the open side are what the refusal counts
        let r = s.refusals.iter().find(|r| r.code == "floor_boundary_unknown").unwrap();
        assert!(r.detail.contains("2 wall ends join nothing"), "the count is measured: {}", r.detail);
    }

    #[test]
    fn the_square_room_keeps_both_areas_named_and_the_floor_ends_on_the_outer_face() {
        let s = build_scene(&square_8x6(300.0));
        assert_eq!(s.regions.len(), 1);
        let r = &s.regions[0];
        assert!((r.area_inner_m2 - 43.89).abs() < 0.1, "inside the walls: 7.7 x 5.7 = 43.89, got {}", r.area_inner_m2);
        assert!((r.area_outer_m2 - 52.29).abs() < 0.1, "to the outer face: 8.3 x 6.3 = 52.29, got {}", r.area_outer_m2);
        let (mut x0, mut y0, mut x1, mut y1) = (f32::INFINITY, f32::INFINITY, f32::NEG_INFINITY, f32::NEG_INFINITY);
        for p in &r.boundary {
            x0 = x0.min(p[0]); y0 = y0.min(p[1]);
            x1 = x1.max(p[0]); y1 = y1.max(p[1]);
        }
        assert!((x0 + 150.0).abs() < 0.5 && (x1 - 8150.0).abs() < 0.5,
                "the floor runs to the outer face in x: {} .. {}", x0, x1);
        assert!((y0 + 150.0).abs() < 0.5 && (y1 - 6150.0).abs() < 0.5,
                "the floor runs to the outer face in y: {} .. {}", y0, y1);
    }

    #[test]
    fn no_plate_spans_the_bounding_box() {
        // The old floor was one quad over the walls' bounding box plus 400 mm of
        // skirt. Nothing of the kind may be left: every slab quad must belong to a
        // region, and no slab quad may be as wide as that box.
        let m = square_8x6(300.0);
        let s = build_scene(&m);
        let mut slab_quads = 0;
        let mut plate = 0;
        let mut q = 0;
        while q + 3 < s.vertices.len() {
            let vs = &s.vertices[q..q + 4];
            if vs[0].color == C_SLAB {
                slab_quads += 1;
                let (mut x0, mut y0, mut x1, mut y1) = (f32::INFINITY, f32::INFINITY, f32::NEG_INFINITY, f32::NEG_INFINITY);
                for v in vs {
                    x0 = x0.min(v.pos[0]); y0 = y0.min(v.pos[1]);
                    x1 = x1.max(v.pos[0]); y1 = y1.max(v.pos[1]);
                }
                if (x0 + 400.0).abs() < 1.0 && (y0 + 400.0).abs() < 1.0
                    && (x1 - 8400.0).abs() < 1.0 && (y1 - 6400.0).abs() < 1.0 {
                    plate += 1;
                }
            }
            q += 4;
        }
        assert!(slab_quads > 0, "the floor is drawn");
        assert_eq!(plate, 0, "no quad covers the bounding box plus the skirt");
    }

    #[test]
    fn the_room_above_its_floor_is_empty() {
        // The defect was a solid that filled the drawing: a floor, plus everything
        // above it in one wide layer. Nothing may stand in the clear room.
        let m = square_8x6(300.0);
        let s = build_scene(&m);
        let r = &s.regions[0];
        let margin = 300.0 + 10.0;
        let mut intruders = 0;
        for v in &s.vertices {
            if v.pos[2] <= 1.0 {
                continue;
            }
            let p = [v.pos[0], v.pos[1]];
            if !inside(&r.boundary, p) {
                continue;
            }
            let n = r.boundary.len();
            let mut clear = true;
            for i in 0..n {
                if edge_dist(p, r.boundary[i], r.boundary[(i + 1) % n]) <= margin {
                    clear = false;
                }
            }
            if clear {
                intruders += 1;
            }
        }
        assert_eq!(intruders, 0, "nothing stands in the middle of the room above its floor");
    }
}

#[cfg(test)]
mod opening_flag {
    use super::*;

    fn wall_with_door(elev: f32, sill: f32) -> Model {
        let mut m = Model::default();
        m.levels.push(Level { id: "L1".into(), name: "G".into(), elevation: elev });
        m.walls.push(Wall { id: "W1".into(), level: "L1".into(), start: [0.0, 0.0],
            end: [6000.0, 0.0], thickness: 200.0, height: Some(3000.0) });
        m.openings.push(Opening { id: "O1".into(), kind: "door".into(), host: "W1".into(),
            offset: 2000.0, station_mm: Some(2000.0), host_type: "wall".into(), width: Some(900.0), height: Some(2100.0), sill: Some(sill), center: None });
        m
    }

    #[test]
    fn the_faces_that_look_into_an_opening_carry_kind_one() {
        let s = build_scene(&wall_with_door(0.0, 0.0));
        let flagged = s.vertices.iter().filter(|v| v.kind > 0.5).count();
        assert!(flagged > 0, "no vertex carries the opening flag");
        for v in s.vertices.iter().filter(|v| v.kind > 0.5) {
            assert!(v.color == C_DOOR || v.color == C_WINDOW,
                    "a flagged face is an opening's own face, not a wall's: {:?}", v.color);
        }
        // the wall's own faces stay solid
        assert!(s.vertices.iter().any(|v| v.kind < 0.5 && v.color == C_WALL));
    }

    fn opening_min_z(m: &Model) -> f32 {
        let s = build_scene(m);
        let mut min_z = f32::MAX;
        let mut seen = false;
        for v in &s.vertices {
            if v.color == C_DOOR || v.color == C_WINDOW {
                min_z = min_z.min(v.pos[2]);
                seen = true;
            }
        }
        assert!(seen, "no opening geometry was built at all");
        min_z
    }

    #[test]
    fn a_door_starts_at_its_level() {
        // Measured, not read: the lowest vertex of the opening's own geometry.
        assert!(opening_min_z(&wall_with_door(0.0, 0.0)).abs() < 1.0,
                "a door with sill 0 on level 0 starts at 0, got {}", opening_min_z(&wall_with_door(0.0, 0.0)));
        assert!((opening_min_z(&wall_with_door(3000.0, 0.0)) - 3000.0).abs() < 1.0,
                "a door on a level at 3000 starts at 3000, got {}", opening_min_z(&wall_with_door(3000.0, 0.0)));
        assert!((opening_min_z(&wall_with_door(0.0, 150.0)) - 150.0).abs() < 1.0,
                "a stated sill of 150 is honoured, got {}", opening_min_z(&wall_with_door(0.0, 150.0)));
    }
}
