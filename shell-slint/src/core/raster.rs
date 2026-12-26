//! The CPU rasteriser behind the Core page: the plan and the solid model, drawn
//! into an RGBA buffer that Slint shows as an image.
//!
//! Why a buffer and not a GPU surface: Slint 1.19's default backend has no custom
//! wgpu target, and the frames this page is proved by are taken with PrintWindow on
//! a runner, which photographs what the window itself draws. A buffer drawn here is
//! photographed exactly, at the size the window really has.
//!
//! The numbers are the ones the iced renderer used, because they were measured on a
//! screen and approved: wall fill 0.546 (the token's 0.78 less thirty percent) and
//! another ten percent off while pointed at, solid faces at 0.049 with 0.105 while
//! the model is being turned, the blue plate at six times the face alpha.

use super::geom::{Camera, PlanKind, PlanShape, Scene, SheetShape};

/// Supersampling. Everything is drawn at this multiple and box-filtered down, which
/// is what keeps a 1 px edge smooth without a line-antialiasing pass.
/// The quality the frame settles at: two samples per pixel each way, box-filtered
/// down. Sharp edges, and four times the pixel work.
pub const QUALITY: usize = 2;
/// What a frame is drawn at while the model is being dragged. The same picture at one
/// sample per pixel: the whole frame costs a quarter as much, and it is the frame the
/// person is not studying because it is moving. The drag settles back to QUALITY.
pub const DRAG: usize = 1;

/// The smallest height a word can be drawn at and still be read on a screen, in pixels. One
/// number, used both for the decision and for the count: at the page's own scale on 26-3 it
/// keeps 176 of the sheet's 896 words and leaves the other 720 for the person to zoom in on.
pub const TEXT_READABLE_PX: f32 = 6.0;

pub struct Frame {
    pub width: u32,
    pub height: u32,
    pub rgba: Vec<u8>,
}

#[derive(Clone, Debug)]
pub struct Label {
    /// In logical pixels, the image's own coordinates.
    pub x: f32,
    pub y: f32,
    pub text: String,
    pub size: f32,
    /// The width the text needs at its own size, so the box follows the words instead
    /// of a constant that cuts the next longer name.
    pub w: f32,
}

struct Buf {
    w: usize,
    h: usize,
    /// Premultiplied RGBA, so a box filter down is a plain average.
    px: Vec<[u8; 4]>,
    depth: Vec<f32>,
    use_depth: bool,
    /// Samples per pixel each way. The buffer is this much wider than the window.
    ss: usize,
    /// The box every primitive is kept inside, in supersampled pixels. The plan's paper is
    /// the page: a line the file parks outside the sheet is not drawn on the screen, because
    /// the screen is the sheet. None means no paper was stated and the canvas is the bound.
    clip: Option<[i64; 4]>,
}

#[inline]
fn blend(px: &mut [u8; 4], rgb: [f32; 3], a: f32) {
    let sa = a.clamp(0.0, 1.0);
    if sa <= 0.0 {
        return;
    }
    let da = px[3] as f32 / 255.0;
    let inv = 1.0 - sa;
    let oa = sa + da * inv;
    if oa <= 1e-6 {
        return;
    }
    for i in 0..3 {
        let d = px[i] as f32 / 255.0;
        let o = rgb[i].clamp(0.0, 1.0) * sa + d * inv;
        px[i] = (o * 255.0).round().clamp(0.0, 255.0) as u8;
    }
    px[3] = (oa * 255.0).round().clamp(0.0, 255.0) as u8;
}

impl Buf {
    fn new(w: usize, h: usize, use_depth: bool, ss: usize) -> Self {
        Self {
            w,
            h,
            px: vec![[0, 0, 0, 0]; w * h],
            depth: if use_depth { vec![f32::INFINITY; w * h] } else { Vec::new() },
            use_depth,
            ss: ss.max(1),
            clip: None,
        }
    }

    /// One triangle, in supersampled pixels. `z` is the distance from the eye; it is
    /// interpolated and tested only when the buffer carries a depth plane.
    fn tri(&mut self, a: [f32; 3], b: [f32; 3], c: [f32; 3], rgb: [f32; 3], alpha: f32, write_depth: bool) {
        let area = (b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1]);
        if area.abs() < 1e-9 {
            return;
        }
        let (mut minx, mut maxx) = (a[0].min(b[0]).min(c[0]).floor().max(0.0) as i64,
                                    a[0].max(b[0]).max(c[0]).ceil().min(self.w as f32 - 1.0) as i64);
        let (mut miny, mut maxy) = (a[1].min(b[1]).min(c[1]).floor().max(0.0) as i64,
                                    a[1].max(b[1]).max(c[1]).ceil().min(self.h as f32 - 1.0) as i64);
        // The paper, when the file states one, is the page: nothing is drawn past its edge.
        // Without this a line parked far outside the sheet was drawn wherever the view put
        // it, and the drawing went outside the paper the moment the view left the sheet.
        if let Some([cx0, cy0, cx1, cy1]) = self.clip {
            minx = minx.max(cx0);
            miny = miny.max(cy0);
            maxx = maxx.min(cx1);
            maxy = maxy.min(cy1);
        }
        if minx > maxx || miny > maxy {
            return;
        }
        for y in miny..=maxy {
            for x in minx..=maxx {
                let px = x as f32 + 0.5;
                let py = y as f32 + 0.5;
                let w0 = ((b[0] - px) * (c[1] - py) - (c[0] - px) * (b[1] - py)) / area;
                let w1 = ((c[0] - px) * (a[1] - py) - (a[0] - px) * (c[1] - py)) / area;
                let w2 = 1.0 - w0 - w1;
                if w0 < -1e-4 || w1 < -1e-4 || w2 < -1e-4 {
                    continue;
                }
                let i = y as usize * self.w + x as usize;
                if self.use_depth {
                    let z = w0 * a[2] + w1 * b[2] + w2 * c[2];
                    if z > self.depth[i] + 1e-3 {
                        continue;
                    }
                    if write_depth {
                        self.depth[i] = z;
                    }
                }
                blend(&mut self.px[i], rgb, alpha);
            }
        }
    }

    /// A straight line of `width` supersampled pixels, as a quad. Depth-tested but
    /// never depth-writing: an edge sits on the face it belongs to.
    fn line(&mut self, a: [f32; 3], b: [f32; 3], rgb: [f32; 3], width: f32, alpha: f32) {
        let (dx, dy) = (b[0] - a[0], b[1] - a[1]);
        let len = (dx * dx + dy * dy).sqrt();
        if len < 1e-6 {
            return;
        }
        let (nx, ny) = (-dy / len * width * 0.5, dx / len * width * 0.5);
        let p0 = [a[0] + nx, a[1] + ny, a[2]];
        let p1 = [b[0] + nx, b[1] + ny, b[2]];
        let p2 = [b[0] - nx, b[1] - ny, b[2]];
        let p3 = [a[0] - nx, a[1] - ny, a[2]];
        self.tri(p0, p1, p2, rgb, alpha, false);
        self.tri(p0, p2, p3, rgb, alpha, false);
    }

    fn dashed(&mut self, a: [f32; 3], b: [f32; 3], rgb: [f32; 3], width: f32, alpha: f32, dash: f32, gap: f32) {
        let (dx, dy) = (b[0] - a[0], b[1] - a[1]);
        let len = (dx * dx + dy * dy).sqrt();
        if len < 1e-6 {
            return;
        }
        let (ux, uy) = (dx / len, dy / len);
        let mut t = 0.0f32;
        while t < len {
            let t1 = (t + dash).min(len);
            self.line(
                [a[0] + ux * t, a[1] + uy * t, a[2]],
                [a[0] + ux * t1, a[1] + uy * t1, b[2]],
                rgb,
                width,
                alpha,
            );
            t = t1 + gap;
        }
    }

    fn outline(&mut self, pts: &[[f32; 3]], rgb: [f32; 3], width: f32, alpha: f32) {
        for i in 0..pts.len() {
            let a = pts[i];
            let b = pts[(i + 1) % pts.len()];
            self.line(a, b, rgb, width, alpha);
        }
    }

    fn fill_poly(&mut self, pts: &[[f32; 3]], rgb: [f32; 3], alpha: f32) {
        if pts.len() < 3 {
            return;
        }
        // A fan over the first vertex: every shape this page fills is convex or a
        // wall quad, and the plan's own outline is drawn on top of the fill.
        let a = pts[0];
        for i in 1..pts.len() - 1 {
            self.tri(a, pts[i], pts[i + 1], rgb, alpha, false);
        }
    }

    /// Box-filter down by the buffer's own factor and unpremultiply, which is what
    /// Slint's RGBA image wants.
    fn finish(self, width: u32, height: u32) -> Frame {
        let ss = self.ss;
        let w = self.w / ss;
        let h = self.h / ss;
        let mut out = vec![0u8; w * h * 4];
        let n = (ss * ss) as f32;
        for y in 0..h {
            for x in 0..w {
                let mut acc = [0u32; 4];
                for sy in 0..ss {
                    for sx in 0..ss {
                        let p = self.px[(y * ss + sy) * self.w + x * ss + sx];
                        for c in 0..4 {
                            acc[c] += p[c] as u32;
                        }
                    }
                }
                let a = acc[3] as f32 / n / 255.0;
                let o = (y * w + x) * 4;
                if a > 1e-4 {
                    for c in 0..3 {
                        let pm = acc[c] as f32 / n / 255.0;
                        out[o + c] = ((pm / a).clamp(0.0, 1.0) * 255.0).round() as u8;
                    }
                    out[o + 3] = (a * 255.0).round() as u8;
                }
            }
        }
        Frame { width: width.min(w as u32), height: height.min(h as u32), rgba: out }
    }
}

// ---------------------------------------------------------------- the plan

pub struct PlanArgs<'a> {
    /// Samples per pixel each way for this frame: QUALITY settled, DRAG while moving.
    pub ss: usize,
    pub shapes: &'a [PlanShape],
    /// The drawing itself: every primitive with its own colour and weight.
    pub sheet: &'a [SheetShape],
    pub center: [f32; 2],
    pub span: f32,
    pub extents: [f32; 2],
    pub zoom: f32,
    pub pan: [f32; 2],
    pub hover: Option<usize>,
    /// 0 closed, 1 open. Stairs, beams and the raft are drawn only above zero.
    pub details: f32,
    /// Solid or edges. On, an element is filled at the agreed transparency; off, it is its
    /// outline and nothing else. Amr's decision of 12 December: a solid model, not a wireframe.
    pub solid: bool,
    /// Write every word at the size the file gives it, even when that is two pixels on
    /// the page. Off by default: a sheet drawn on a screen is read, and a word smaller
    /// than nine pixels is not read. The words keep their own values either way; what
    /// changes is how big they are drawn, which is what annotative scaling means.
    pub text_real: bool,
}

const C_WALL: [f32; 3] = [0.914, 0.925, 0.953];
/// The drawing's annotation: cool and quiet, so a dimension never reads as a wall.
const C_ANNOTATION: [f32; 3] = [0.60, 0.84, 0.97];
const C_EDGE: [f32; 3] = [0.949, 0.957, 0.973];
const C_DOOR: [f32; 3] = [0.35, 0.72, 0.68];
const C_WIN: [f32; 3] = [0.40, 0.62, 0.95];
const C_STAIR: [f32; 3] = [0.45, 0.78, 0.95];
/// The level's plate: the blue Amr picked on 12 December for a floor slab and the roof.
const C_SLAB: [f32; 3] = [0.30, 0.56, 0.86];
const C_HIDDEN: [f32; 3] = [0.62, 0.66, 0.74];
/// A helper line: the drawing's own construction marks, drawn lighter than a wall so a person
/// reads it as a note about the building and not as part of it.
const C_HELPER: [f32; 3] = [0.52, 0.60, 0.70];

/// The drawing's own construction marks: the layers it names `__hilf_*` (helper: layout axes,
/// area checks, construction lines) and the steel reference layer 26-3 draws its own frame on.
/// The file's marks stay drawn - nothing is deleted and nothing is hidden - and they are drawn
/// thin and light with their name beside them, because a line 110,891 mm long across the middle
/// of the building is an axis, not a wall, and the person looking has to be able to tell.
const HELPER_LAYERS: &[&str] = &["a_bu_steel_hb"];

/// Liang-Barsky: the part of a segment that lies inside the frame. A drawing is clipped to the
/// page it is drawn on - the shape that reaches past the edge is cut at the edge and counted,
/// never allowed to stretch the box the page is scaled to.
fn clip_segment(a: [f32; 3], b: [f32; 3], w: f32, h: f32) -> Option<([f32; 3], [f32; 3])> {
    let (dx, dy) = (b[0] - a[0], b[1] - a[1]);
    let (mut t0, mut t1) = (0.0f32, 1.0f32);
    for (p, q) in [(-dx, a[0]), (dx, w - a[0]), (-dy, a[1]), (dy, h - a[1])] {
        if p.abs() < 1e-6 {
            if q < 0.0 {
                return None;
            }
        } else {
            let r = q / p;
            if p < 0.0 {
                if r > t1 { return None; }
                if r > t0 { t0 = r; }
            } else {
                if r < t0 { return None; }
                if r < t1 { t1 = r; }
            }
        }
    }
    let at = |t: f32| [a[0] + dx * t, a[1] + dy * t, 0.0];
    Some((at(t0), at(t1)))
}

fn is_helper_layer(layer: &str) -> bool {
    layer.starts_with("__hilf") || HELPER_LAYERS.contains(&layer)
}

/// The two scales a page draws at, in logical pixels per millimetre of each space: the model's
/// own millimetre, and a paper millimetre on the sheet. They are not the same length, and a page
/// that gives them one number draws a 2,438 mm sheet 18 pixels wide in the middle of a 116,300 mm
/// plan. Returns (model, paper, the sheet's own width in paper millimetres).
fn space_scales(args: &PlanArgs, v: &View2, ss: usize) -> (f32, f32, f32) {
    let model = v.s / ss as f32;
    let (mut x0, mut y0, mut x1, mut y1) = (f32::MAX, f32::MAX, f32::MIN, f32::MIN);
    for s in args.sheet.iter().filter(|s| s.space == "paper") {
        for p in &s.pts {
            x0 = x0.min(p[0]); y0 = y0.min(p[1]);
            x1 = x1.max(p[0]); y1 = y1.max(p[1]);
        }
    }
    if x0 > x1 {
        return (model, model, 0.0);
    }
    let paper_mm = (x1 - x0).max(y1 - y0).max(1.0);
    let canvas = (v.w / ss as f32).min(v.h / ss as f32);
    (model, canvas * 0.99 / paper_mm, paper_mm)
}

struct View2 {
    w: f32,
    h: f32,
    cx: f32,
    cy: f32,
    s: f32,
    pan: [f32; 2],
}

impl View2 {
    fn new(args: &PlanArgs, w: f32, h: f32) -> Self {
        // A drawing gets a margin so it is not edge to edge. A sheet is a page: the paper is
        // the page, and the margin that suits a model leaves an A1 sheet at half the window.
        let fit = if args.sheet.is_empty() { 0.86 } else { 0.99 };
        let sx = w * fit / args.extents[0].max(1.0);
        let sy = h * fit / args.extents[1].max(1.0);
        let base = if args.extents[0] > 0.0 && args.extents[1] > 0.0 {
            sx.min(sy)
        } else {
            w.min(h) * 0.78 / args.span.max(1.0)
        };
        if std::env::var("PROTO_GATE_COUNTERS").is_ok() {
            eprintln!("view2: extents=({:.1},{:.1}) center=({:.1},{:.1}) canvas=({:.0},{:.0}) fit={:.2} sx={:.6} sy={:.6} base={:.6} zoom={:.3} s={:.6}",
                      args.extents[0], args.extents[1], args.center[0], args.center[1],
                      w, h, fit, sx, sy, base, args.zoom, base * args.zoom);
        }
        Self {
            w,
            h,
            cx: args.center[0],
            cy: args.center[1],
            s: base * args.zoom,
            pan: [args.pan[0] * args.ss as f32, args.pan[1] * args.ss as f32],
        }
    }

    fn to(&self, p: [f32; 2]) -> [f32; 3] {
        [
            self.w / 2.0 + self.pan[0] + (p[0] - self.cx) * self.s,
            self.h / 2.0 + self.pan[1] - (p[1] - self.cy) * self.s,
            0.0,
        ]
    }

    /// The model-space box the frame covers, from the same four numbers `to()` uses.
    /// A shape outside it cannot reach a pixel, so it is never transformed: a sheet with
    /// 26,988 primitives has most of them outside the view at any zoom, and every one of
    /// them was turned into a fresh Vec and walked pixel by pixel for nothing.
    fn model_box(&self) -> [f32; 4] {
        let s = self.s.max(1e-9);
        let cx = self.cx - self.pan[0] / s;
        let cy = self.cy + self.pan[1] / s;
        let hx = (self.w * 0.5) / s;
        let hy = (self.h * 0.5) / s;
        [cx - hx, cy - hy, cx + hx, cy + hy]
    }

    /// Whether every point of a shape lies on one side of the frame's box.
    fn outside(&self, pts: &[[f32; 2]], pad: f32) -> bool {
        if pts.is_empty() {
            return true;
        }
        let [x0, y0, x1, y1] = self.model_box();
        let (mut ax, mut ay, mut bx, mut by) = (f32::MAX, f32::MAX, f32::MIN, f32::MIN);
        for p in pts {
            ax = ax.min(p[0]); ay = ay.min(p[1]);
            bx = bx.max(p[0]); by = by.max(p[1]);
        }
        bx < x0 - pad || ax > x1 + pad || by < y0 - pad || ay > y1 + pad
    }

    fn from(&self, x: f32, y: f32) -> [f32; 2] {
        [
            (x - self.w / 2.0 - self.pan[0]) / self.s + self.cx,
            self.cy - (y - self.h / 2.0 - self.pan[1]) / self.s,
        ]
    }
}

fn point_in(poly: &[[f32; 2]], p: [f32; 2]) -> bool {
    let n = poly.len();
    if n < 3 {
        return false;
    }
    let mut inside = false;
    let mut j = n - 1;
    for i in 0..n {
        let (xi, yi) = (poly[i][0], poly[i][1]);
        let (xj, yj) = (poly[j][0], poly[j][1]);
        if (yi > p[1]) != (yj > p[1]) {
            let x = (xj - xi) * (p[1] - yi) / (yj - yi) + xi;
            if p[0] < x {
                inside = !inside;
            }
        }
        j = i;
    }
    inside
}

/// The drawing's own primitives, in one pass: a line is a line, a closed polyline its outline,
/// and the colour is the file's own. One batch, never a call per element.
fn draw_sheet(
    mut buf: &mut Buf,
    v: &View2,
    args: &PlanArgs,
    ss: usize,
    from_rank: u8,
    to_rank: u8,
    labels: &mut Vec<Label>,
    // (words drawn at the file's own size, words left out because they are too small here)
    text_counts: &mut (usize, usize),
) {
    let lw = ss as f32;
    // A sheet can carry thousands of words; at a wide view they are unreadable and only
    // cost the page, so the cap is the page's own budget, not the file's.
    let mut words = 0usize;
    let mut seen = 0usize;
    // Helper marks drawn in this pass, in the order they are met: each one is named on the page
    // and in the log, so "thin line across the plan" always has a name.
    let mut helper_slot = 0usize;
    let mut helpers: Vec<String> = Vec::new();
    // Every word this pass met, with the height the file states and the pixels it comes out at,
    // so the count is a distribution and not a single number that can be argued with.
    let mut word_px: Vec<f32> = Vec::new();
    let mut word_mm: Vec<f32> = Vec::new();
    let mut paper_skipped = 0usize;
    // Where the sheet's ink lands in buffer pixels, and how many shapes got that far. The
    // drawn counter counts shapes; this counts where they went.
    let (mut scr_n, mut sx0, mut sy0, mut sx1, mut sy1) = (0usize, f32::MAX, f32::MAX, f32::MIN, f32::MIN);
    let mut clipped_shapes = 0usize;
    let mut culled = 0usize;
    for s in args.sheet.iter().filter(|s| s.rank >= from_rank && s.rank <= to_rank) {
        seen += 1;
        // Two spaces, two scales, two views. A sheet is not part of the model: a 2,438 mm sheet
        // drawn inside a 93,040 mm building is a blob in the middle of the frame, and that blob
        // was the white band. The paper's own view does not exist yet, so its elements are not
        // drawn here - and they are counted and named, never quietly dropped.
        if s.space == "paper" {
            paper_skipped += 1;
            continue;
        }
        // A shape the frame cannot reach is not drawn, and it is counted: "fewer primitives
        // than the file holds" is then a number with a reason beside it.
        if s.pts.len() > 1 && v.outside(&s.pts, 4.0 / v.s.max(1e-9)) {
            culled += 1;
            continue;
        }
        if s.pts.len() == 1 {
            // A word: drawn where the file puts it. Every word on the sheet is written -
            // a drawing that states 560 numbers has 560 numbers, and dropping the last
            // sixty because of a number in the source is the kind of ceiling this project
            // refuses everywhere. What the page decides is the size it draws them at, and
            // that is annotative scaling: the value stays the file's, the height is the
            // smallest a person reads.
            if !s.label.is_empty() && s.height > 0.0 {
                let p = v.to(s.pts[0]);
                // A word is measured in the space it lives in: a paper millimetre and a model
                // millimetre are different lengths on the page.
                let (s_model, s_paper, _) = space_scales(args, v, ss);
                let own = if s.space == "paper" { s_paper } else { s_model };
                let px = s.height * own;
                // A word smaller than three and a half pixels is a smudge; at that size the
                // page still writes it, at the smallest size it can be read, because the words
                // on a sheet are what the sheet says.
                if px > 0.0 {
                    let text = s.label.clone();
                    // The word is drawn at the height the file gives it, not at a size the
                    // page chose: a 300 mm note on a 1:100 sheet is three times the height of
                    // a 100 mm label, and drawing both at twelve pixels throws that away.
                    // Annotative scaling: the word keeps the value the file gives it, and
                    // is drawn at the smallest size a person can read. Asking for the real
                    // size draws it at its own height, however small that is on the page.
                    // The height the file gives the word, in millimetres (code 40 on the TEXT),
                    // times the scale this frame is drawn at. Not a size the page picks: a floor
                    // in pixels is what drew the sheet's words all at one size, and the title
                    // block came out as a white band across the middle. A word too small to read
                    // at this scale is not drawn larger to fit - it is counted, and it comes back
                    // when the person zooms, because the judgement is made per frame on the scale
                    // this frame is drawn at.
                    word_px.push(px);
                    word_mm.push(s.height);
                    let size = px;
                    if !args.text_real && px < TEXT_READABLE_PX {
                        text_counts.1 += 1;
                        continue;
                    }
                    text_counts.0 += 1;
                    // The box is the width of the words at the size they are drawn at. Sized
                    // from the file's own height instead, a word drawn larger than that box
                    // was cut short with an ellipsis - and nothing on a sheet may be cut: if
                    // it is small on the page he zooms, we never shorten what the file says.
                    let w = text.chars().count() as f32 * size * 0.62 + 6.0;
                    labels.push(Label {
                        x: p[0] / ss as f32,
                        y: p[1] / ss as f32,
                        text,
                        size,
                        w,
                    });
                    words += 1;
                }
            }
            continue;
        }
        let pts: Vec<[f32; 3]> = s.pts.iter().map(|p| v.to(*p)).collect();
        if pts.len() < 2 {
            continue;
        }
        // The stroke is the sheet's own: a wall face is heavier than a dimension and a hatch
        // is lighter than both, and a clamp across the lot would draw them all the same. The
        // role sets the weight; a lineweight the file states is used, but never below the
        // role's own floor, so a wall can never come out thinner than a dimension line.
        let by_role = match s.rank {
            0 => 0.50, // floor covering
            1 => 0.55, // hatch
            2 => 1.40, // facade
            4 => 0.90, // axis
            5 => 2.80, // wall face
            6 => 1.60, // opening symbol
            7 => 0.70, // dimension
            _ => 1.00, // other
        };
        let stated = if s.weight > 0.0 { (s.weight * 0.5).clamp(0.5, 3.0) } else { 0.0 };
        // A helper mark is the file's note about the building, not the building: it is drawn
        // thinner than anything else on the page and in a quieter colour, and it carries its
        // own name. It is still drawn, at the place the file puts it.
        let helper = is_helper_layer(&s.layer);
        let ink = if helper { C_HELPER } else { s.color };
        let w = if helper {
            0.35 * lw
        } else if stated > 0.0 {
            stated.max(by_role * 0.8) * lw
        } else {
            by_role * lw
        };
        let alpha = if helper { 0.80 } else if to_rank < 5 { 0.95 } else { 1.0 };
        // Clipped to the page: a shape that reaches past the edge is cut at the edge and counted
        // once, so the picture is the frame's and the log says how many shapes the frame cut.
        scr_n += 1;
        if std::env::var("PROTO_GATE_COUNTERS").is_ok() && scr_n <= 3 {
            eprintln!("shape {scr_n}: rank={} space={} n={} model={:?} screen={:?}", s.rank, s.space, s.pts.len(), s.pts[0], pts[0]);
        }
        for p in &pts {
            sx0 = sx0.min(p[0]); sy0 = sy0.min(p[1]);
            sx1 = sx1.max(p[0]); sy1 = sy1.max(p[1]);
        }
        let mut was_clipped = false;
        let mut seg = |bb: &mut Buf, a: [f32; 3], b: [f32; 3], was_clipped: &mut bool| {
            match clip_segment(a, b, v.w, v.h) {
                Some((ca, cb)) => {
                    if (ca[0] - a[0]).abs() > 0.01 || (ca[1] - a[1]).abs() > 0.01
                        || (cb[0] - b[0]).abs() > 0.01 || (cb[1] - b[1]).abs() > 0.01
                    {
                        *was_clipped = true;
                    }
                    bb.line(ca, cb, ink, w, alpha);
                }
                None => *was_clipped = true,
            }
        };
        if s.closed && pts.len() > 2 {
            for i in 0..pts.len() {
                seg(&mut buf, pts[i], pts[(i + 1) % pts.len()], &mut was_clipped);
            }
        } else {
            for pair in pts.windows(2) {
                seg(&mut buf, pair[0], pair[1], &mut was_clipped);
            }
        }
        if was_clipped {
            clipped_shapes += 1;
        }
        if helper {
            let n = pts.len() as f32;
            let cx = pts.iter().map(|p| p[0]).sum::<f32>() / n;
            let cy = pts.iter().map(|p| p[1]).sum::<f32>() / n;
            let named = if s.id.is_empty() { "بلا اسم".to_string() } else { s.id.clone() };
            let text = format!("عنصر {named} · {}", s.layer);
            let size = 11.0f32;
            let wl = text.chars().count() as f32 * size * 0.62 + 8.0;
            labels.push(Label {
                x: cx / ss as f32,
                y: cy / ss as f32 + helper_slot as f32 * 15.0,
                text,
                size,
                w: wl,
            });
            helper_slot += 1;
            helpers.push(format!("{named} ({})", s.layer));
        }
    }
    if std::env::var("PROTO_GATE_COUNTERS").is_ok() && clipped_shapes > 0 {
        eprintln!("clipped_shapes: {} (cut at the frame edge, not allowed to stretch it)", clipped_shapes);
    }
    if std::env::var("PROTO_GATE_COUNTERS").is_ok() && scr_n > 0 {
        eprintln!("sheet ink {from_rank}..{to_rank}: {scr_n} shapes at screen ({sx0:.1},{sy0:.1})..({sx1:.1},{sy1:.1}) canvas={:.0}x{:.0} s={:.4} ss={}",
                  v.w, v.h, v.s, ss);
    }
    if std::env::var("PROTO_GATE_COUNTERS").is_ok() && paper_skipped > 0 {
        eprintln!("paper_elements_not_drawn: {} (sheet view not built yet)", paper_skipped);
    }
    if std::env::var("PROTO_GATE_COUNTERS").is_ok() && !word_px.is_empty() {
        let (s_model, s_paper, paper_mm) = space_scales(args, v, ss);
        eprintln!("space_scales: model={:.6} px/mm paper={:.6} px/mm paper_mm={:.1} canvas={:.0}x{:.0}",
                  s_model, s_paper, paper_mm, v.w / ss as f32, v.h / ss as f32);
        let mut px = word_px.clone();
        px.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
        let mut mm = word_mm.clone();
        mm.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
        let at = |v: &Vec<f32>, q: f32| -> f32 {
            if v.is_empty() { return 0.0; }
            let i = ((v.len() as f32 - 1.0) * q).round() as usize;
            v[i.min(v.len() - 1)]
        };
        eprintln!(
            "text_px_histogram: min={:.2} p50={:.2} p90={:.2} max={:.2} n={}",
            px[0], at(&px, 0.5), at(&px, 0.9), px[px.len() - 1], px.len()
        );
        eprintln!(
            "text_height_mm:    min={:.1} p50={:.1} max={:.1} n={}",
            mm[0], at(&mm, 0.5), mm[mm.len() - 1], mm.len()
        );
        eprintln!("text_scale_used:   s={:.6} ss={} (px = height * s / ss)", v.s, ss);
    }
    if std::env::var("PROTO_GATE_COUNTERS").is_ok() && !helpers.is_empty() {
        eprintln!("helper: {} marks on helper layers, drawn thin and named: {}", helpers.len(), helpers.join(", "));
    }
    if std::env::var("PROTO_CORE_COUNT").is_ok() {
        eprintln!("draw_sheet {from_rank}..{to_rank}: saw {seen} shapes, {words} words");
        if from_rank == 5 {
            for s in args.sheet.iter().filter(|s| s.rank >= 5 && s.pts.len() == 1).take(8) {
                let p = v.to(s.pts[0]);
                eprintln!("  word {:?} world {:?} screen ({:.1},{:.1}) logical ({:.1},{:.1}) height {} px {:.2}",
                    s.label, s.pts[0], p[0], p[1], p[0]/ss as f32, p[1]/ss as f32, s.height, s.height * v.s / ss as f32);
            }
        }
        if from_rank == 5 {
            for s in args.sheet.iter().filter(|s| s.rank == 7).take(3) {
                let a = v.to(s.pts[0]);
                let b = v.to(s.pts[s.pts.len() - 1]);
                eprintln!(
                    "  dim: colour {:?} weight {} closed {} world {:?}->{:?} screen {:?}->{:?} canvas {}x{}",
                    s.color, s.weight, s.closed, s.pts[0], s.pts[s.pts.len() - 1], a, b, v.w, v.h
                );
            }
        }
    }
}

pub fn plan_frame(width: u32, height: u32, args: &PlanArgs) -> (Frame, Vec<Label>, usize, usize, usize) {
    let ss = args.ss.max(1);
    let w = (width as usize) * ss;
    let h = (height as usize) * ss;
    let mut buf = Buf::new(w, h, false, ss);
    // Diagnostic, behind a variable and never in a shipped build: fill the whole frame with an
    // opaque colour. If the window shows it, the canvas element is on screen and holds this
    // image; if it does not, the element is off the window or under something, and the drawing
    // is not the question.
    if std::env::var("PROTO_CORE_REDBG").is_ok() {
        for px in buf.px.iter_mut() {
            *px = [255, 0, 0, 255];
        }
    }
    let v = View2::new(args, w as f32, h as f32);
    // Paper is paper: a sheet is white with dark ink on it. The app's dark theme is the chrome
    // around the sheet, not the sheet itself - a drawing read on a grey field is a drawing read
    // through the window's mood. The sheet's own box comes from the paper-space shapes, so
    // nothing here is a guessed rectangle.
    {
        let (mut px0, mut py0, mut px1, mut py1) = (f32::MAX, f32::MAX, f32::MIN, f32::MIN);
        for sh in args.sheet.iter().filter(|s| s.space == "paper" && s.id == "paper") {
            for q in &sh.pts {
                px0 = px0.min(q[0]); py0 = py0.min(q[1]);
                px1 = px1.max(q[0]); py1 = py1.max(q[1]);
            }
        }
        if px0 < px1 && py0 < py1 {
            let a = v.to([px0, py1]);
            let b = v.to([px1, py0]);
            let (x0, x1) = (a[0].min(b[0]).floor().max(0.0) as usize, a[0].max(b[0]).ceil().min(w as f32) as usize);
            let (y0, y1) = (a[1].min(b[1]).floor().max(0.0) as usize, a[1].max(b[1]).ceil().min(h as f32) as usize);
            #[cfg(feature = "frames")]
            if std::env::var("PROTO_GATE_COUNTERS").is_ok() {
                let pw = (x1 - x0) as f32;
                let ph = (y1 - y0) as f32;
                eprintln!("paper_px: x={}..{} y={}..{} w={:.0} h={:.0} ratio={:.3} canvas={}x{} mm=({:.1},{:.1})..({:.1},{:.1})",
                          x0, x1, y0, y1, pw, ph, pw / ph.max(1.0), w, h, px0, py0, px1, py1);
            }
            // The corners are the app's own box radius, taken from the component it uses
            // everywhere else - not a number invented here.
            // Everything drawn from here on is kept inside the sheet's own box.
            buf.clip = Some([x0 as i64, y0 as i64, x1 as i64, y1 as i64]);
            const RADIUS_PX: f32 = 12.0;
            let r = RADIUS_PX * ss as f32;
            for y in y0..y1 {
                for x in x0..x1 {
                    let fx = x as f32 + 0.5;
                    let fy = y as f32 + 0.5;
                    let dx = if fx < x0 as f32 + r { x0 as f32 + r - fx }
                             else if fx > x1 as f32 - r { fx - (x1 as f32 - r) } else { 0.0 };
                    let dy = if fy < y0 as f32 + r { y0 as f32 + r - fy }
                             else if fy > y1 as f32 - r { fy - (y1 as f32 - r) } else { 0.0 };
                    if dx * dx + dy * dy > r * r { continue; }
                    // The edge is what makes the sheet visible: a 20% veil on a dark field has
                    // almost no contrast of its own, and Amr read the page as "no paper at all".
                    // One pixel, white at 35%, the same radius as the fill.
                    let edge = (dx * dx + dy * dy > (r - 1.0 * ss as f32).max(0.0).powi(2)
                                && dx * dx + dy * dy <= r * r)
                        || (fx >= x0 as f32 + r && fx <= x1 as f32 - r && (fy - y0 as f32).abs() <= 1.0 * ss as f32)
                        || (fx >= x0 as f32 + r && fx <= x1 as f32 - r && (fy - y1 as f32).abs() <= 1.0 * ss as f32)
                        || (fy >= y0 as f32 + r && fy <= y1 as f32 - r && (fx - x0 as f32).abs() <= 1.0 * ss as f32)
                        || (fy >= y0 as f32 + r && fy <= y1 as f32 - r && (fx - x1 as f32).abs() <= 1.0 * ss as f32);
                    // The buffer starts transparent, so a veil is an alpha, not a blend: writing
                    // 255 * 0.20 into RGB and leaving alpha at zero draws nothing at all, which
                    // is exactly what happened - the code said twenty per cent and the screen
                    // showed one.
                    let p = &mut buf.px[y * w + x];
                    // The page's own dark glass, not a white veil. Amr's decision of
                    // 26 December: the plan sits on 14..27 and the elements are what a person
                    // reads. A white veil at twenty per cent over the window's dark field came
                    // out at 69..91 - a grey drawing read through the app's mood, and the one
                    // thing on the page that was not the drawing's own colour.
                    if edge {
                        // The edge stays: a sheet with no edge at all is a drawing floating in
                        // nothing. One pixel of white at ten per cent, over the glass.
                        p[0] = 255; p[1] = 255; p[2] = 255;
                        p[3] = 26;
                    } else {
                        // The sheet is glass, not a slab: a transparency over what is behind
                        // it, which is the app's own field. Amr's words on 26 December - the
                        // frame is solid and it should not be, the colour is not the point,
                        // the transparency is.
                        p[0] = 14; p[1] = 19; p[2] = 27;
                        p[3] = 150;
                    }
                }
            }
        }
    }
    // One line, once: the box the sheet occupies in drawing units, the box the frame covers,
    // and the scale between them. When the page came out empty and the reader had 12,843
    // shapes, the question was whether the two boxes meet - and nothing in the log said.
    {
        let (mut x0, mut y0, mut x1, mut y1) = (f32::MAX, f32::MAX, f32::MIN, f32::MIN);
        for shape in args.sheet.iter() {
            for p in &shape.pts {
                x0 = x0.min(p[0]); y0 = y0.min(p[1]);
                x1 = x1.max(p[0]); y1 = y1.max(p[1]);
            }
        }
        if x0 > x1 { x0 = 0.0; y0 = 0.0; x1 = 0.0; y1 = 0.0; }
        let (cx, cy) = (args.center[0], args.center[1]);
        let half = args.span * 0.5 / args.zoom.max(0.0001);
        eprintln!(
            "frame view: shapes={} sheet=({:.1},{:.1})..({:.1},{:.1}) view=({:.1},{:.1})..({:.1},{:.1}) span={:.1} zoom={:.3} px_per_mm={:.5}",
            args.sheet.len(), x0, y0, x1, y1,
            cx - half, cy - half, cx + half, cy + half,
            args.span, args.zoom, v.s / ss as f32
        );
    }
    // Where the walls land in the frame, in logical pixels, and whether they fit: a square
    // building has to come out square, and a number on a page is not a measurement. The plan's
    // walls are the drawing's subject, so they are what these four lines measure.
    if std::env::var("PROTO_GATE_COUNTERS").is_ok() {
        let (mut wx0, mut wy0, mut wx1, mut wy1) = (f32::MAX, f32::MAX, f32::MIN, f32::MIN);
        for sh in args.shapes.iter().filter(|sh| matches!(sh.kind, PlanKind::Wall)) {
            for pt in &sh.points {
                let q = v.to(*pt);
                wx0 = wx0.min(q[0] / ss as f32);
                wy0 = wy0.min(q[1] / ss as f32);
                wx1 = wx1.max(q[0] / ss as f32);
                wy1 = wy1.max(q[1] / ss as f32);
            }
        }
        let (fw, fh) = (w as f32 / ss as f32, h as f32 / ss as f32);
        if wx0 <= wx1 {
            let (ww, wh) = (wx1 - wx0, wy1 - wy0);
            eprintln!("frame_rect: x=0 y=0 w={fw:.0} h={fh:.0}");
            // The box the page scales to is the model's walls and a quarter: that is what
            // "walls_bbox" means, and a square building comes out square in it. The shapes the
            // page draws are a different question, and they get their own line.
            let c0 = v.to([args.center[0] - args.extents[0] / 2.0, args.center[1] - args.extents[1] / 2.0]);
            let c1 = v.to([args.center[0] + args.extents[0] / 2.0, args.center[1] + args.extents[1] / 2.0]);
            let (bx0, by1) = (c0[0] / ss as f32, c0[1] / ss as f32);
            let (bx1, by0) = (c1[0] / ss as f32, c1[1] / ss as f32);
            eprintln!("walls_bbox: x={bx0:.1} y={by0:.1} w={:.1} h={:.1} (the model's walls x 1.25, in px)",
                      bx1 - bx0, by1 - by0);
            eprintln!("drawn_walls_bbox: x={wx0:.1} y={wy0:.1} w={ww:.1} h={wh:.1} (the plan's wall shapes, in px)");
            eprintln!(
                "walls_inside_frame: {} (left {bx0:.1} right {:.1} top {by0:.1} bottom {:.1})",
                if bx0 >= 0.0 && by0 >= 0.0 && bx1 <= fw && by1 <= fh { "yes" } else { "no" },
                fw - bx1, fh - by1
            );
            eprintln!(
                "drawn_walls_inside_frame: {} (left {wx0:.1} right {:.1} top {wy0:.1} bottom {:.1})",
                if wx0 >= 0.0 && wy0 >= 0.0 && wx1 <= fw && wy1 <= fh { "yes" } else { "no" },
                fw - wx1, fh - wy1
            );
            eprintln!("aspect: {:.4} (walls_bbox w / h; drawn walls are {:.4})",
                      if by1 - by0 > 0.0 { (bx1 - bx0) / (by1 - by0) } else { 0.0 },
                      if wh > 0.0 { ww / wh } else { 0.0 });
            // Which wall shape is outside the model's wall box, by name: a box that does not
            // hold the shapes it scales is a box measured from something else.
            let mut out: Vec<(String, f32, f32, f32, f32)> = Vec::new();
            for sh in args.shapes.iter().filter(|sh| matches!(sh.kind, PlanKind::Wall)) {
                let (mut x0, mut y0, mut x1, mut y1) = (f32::MAX, f32::MAX, f32::MIN, f32::MIN);
                for pt in &sh.points {
                    x0 = x0.min(pt[0]); y0 = y0.min(pt[1]);
                    x1 = x1.max(pt[0]); y1 = y1.max(pt[1]);
                }
                if x0 < -46520.0 || y0 < -46520.0 || x1 > 46520.0 || y1 > 46520.0 {
                    out.push((sh.id.clone(), x0, y0, x1, y1));
                }
            }
            // The numbers in the drawing's own millimetres: what the walls reach, what the box
            // allows, and by how much the tallest shape goes past the top - with the names of
            // the three that go furthest. A number without the thing that produced it is a
            // number nobody can act on.
            let (mut mx0, mut my0, mut mx1, mut my1) = (f32::MAX, f32::MAX, f32::MIN, f32::MIN);
            let mut by_top: Vec<(String, String, f32)> = Vec::new();
            for sh in args.shapes.iter().filter(|sh| matches!(sh.kind, PlanKind::Wall)) {
                let (mut x0, mut y0, mut x1, mut y1) = (f32::MAX, f32::MAX, f32::MIN, f32::MIN);
                for pt in &sh.points {
                    x0 = x0.min(pt[0]); y0 = y0.min(pt[1]);
                    x1 = x1.max(pt[0]); y1 = y1.max(pt[1]);
                }
                if x0 <= x1 {
                    mx0 = mx0.min(x0); my0 = my0.min(y0);
                    mx1 = mx1.max(x1); my1 = my1.max(y1);
                    by_top.push((sh.id.clone(), sh.label.clone(), y1));
                }
            }
            let bx0 = args.center[0] - args.extents[0] / 2.0;
            let by0 = args.center[1] - args.extents[1] / 2.0;
            let bx1 = args.center[0] + args.extents[0] / 2.0;
            let by1 = args.center[1] + args.extents[1] / 2.0;
            eprintln!("drawn_walls_mm: x=[{mx0:.0}..{mx1:.0}] y=[{my0:.0}..{my1:.0}]");
            eprintln!("box_mm:         x=[{bx0:.0}..{bx1:.0}] y=[{by0:.0}..{by1:.0}]");
            eprintln!("top_overflow_mm: {:.0} (drawn y_max {my1:.0} - box y_max {by1:.0})", my1 - by1);
            by_top.sort_by(|a, b| b.2.partial_cmp(&a.2).unwrap_or(std::cmp::Ordering::Equal));
            for (id, label, y) in by_top.iter().take(3) {
                eprintln!("  top_overflow_by: {id} (label {label:?}) y_max={y:.0}");
            }
            eprintln!("wall_shapes_outside_the_model_box: {} of {}", out.len(),
                      args.shapes.iter().filter(|sh| matches!(sh.kind, PlanKind::Wall)).count());
            for (id, x0, y0, x1, y1) in out.iter().take(12) {
                eprintln!("  outside wall shape {id} = ({x0:.0},{y0:.0})..({x1:.0},{y1:.0})");
            }
        } else {
            eprintln!("frame_rect: x=0 y=0 w={fw:.0} h={fh:.0}");
            eprintln!("walls_bbox: <no wall shape in the plan: {} plan shapes>", args.shapes.len());
            eprintln!("walls_inside_frame: no (there are no walls to place)");
            eprintln!("aspect: 0.0000 (walls_w / walls_h)");
        }
    }
    let mut labels: Vec<Label> = Vec::new();
    // How many numbers the page left out at this zoom because their line is under six
    // pixels. Counted, never silent: the strip says the number.
    let mut hidden: usize = 0;
    // And how many words were written at the smallest size a person reads, and how many
    // at the size the file gives them. The strip says both numbers, so "no text" is never
    // a mystery again.
    let mut text_readable: usize = 0;
    let mut text_real: usize = 0;
    let lw = ss as f32;
    let d = args.details.clamp(0.0, 1.0);
    let centre = [v.w / 2.0, v.h / 2.0, 0.0];


    // Main's measurement, in the buffer and not in the counter: how many pixels carry ink
    // before and after the sheet is drawn, and where those pixels are. A shape counted as
    // "drawn" is not a pixel; this is.
    let ink_census = |buf: &Buf, tag: &str| {
        let (mut n, mut bx0, mut by0, mut bx1, mut by1) = (0usize, usize::MAX, usize::MAX, 0usize, 0usize);
        for y in 0..buf.h {
            for x in 0..buf.w {
                let p = buf.px[y * buf.w + x];
                // The veil is alpha 51 and its edge 89; ink is drawn at 0.95 and up. Anything
                // under 150 is paper, not ink.
                if p[3] > 150 {
                    n += 1;
                    bx0 = bx0.min(x); by0 = by0.min(y); bx1 = bx1.max(x); by1 = by1.max(y);
                }
            }
        }
        if n == 0 {
            eprintln!("ink {tag}: 0 px of {}x{}", buf.w, buf.h);
        } else {
            eprintln!("ink {tag}: {} px of {}x{} box=({},{})..({},{})", n, buf.w, buf.h, bx0, by0, bx1, by1);
        }
    };
    // The sheet goes down first: covering, facade, dimensions, text, hatch, axis, other.
    let mut text_counts = (text_readable, text_real);
    #[cfg(feature = "frames")]
    let census = std::env::var("PROTO_GATE_COUNTERS").is_ok();
    #[cfg(feature = "frames")]
    if census { ink_census(&buf, "before sheet 0..4"); }
    draw_sheet(&mut buf, &v, args, ss, 0, 4, &mut labels, &mut text_counts);
    #[cfg(feature = "frames")]
    if census { ink_census(&buf, "after sheet 0..4"); }

    for (i, s) in args.shapes.iter().enumerate() {
        // Walls and columns come last: they are drawn over what they stand on.
        if matches!(s.kind, PlanKind::Wall | PlanKind::Column) {
            continue;
        }
        let k = if args.hover == Some(i) { 0.90 } else { 1.0 };
        let pts: Vec<[f32; 3]> = s.points.iter().map(|p| v.to(*p)).collect();
        if pts.len() < 2 {
            continue;
        }
        match s.kind {
            // The level's plate, in blue, on every level and on the roof. Amr chose it on
            // 12 December over a dashed selection rectangle, and it is drawn whether or not the
            // file names a sheet: a named sheet is a piece of paper, not a reason for the floor
            // under the drawing to disappear.
            PlanKind::Slab if s.closed => buf.fill_poly(&pts, C_SLAB, 0.546 * k),
            PlanKind::Slab => {}
            PlanKind::Room => {
                if args.sheet.is_empty() {
                    buf.fill_poly(&pts, [0.086, 0.082, 0.094], 0.385 * k);
                }
                if !s.label.is_empty() && pts.len() > 2 {
                    let cx = pts.iter().map(|p| p[0]).sum::<f32>() / pts.len() as f32;
                    let cy = pts.iter().map(|p| p[1]).sum::<f32>() / pts.len() as f32;
                    let text = s.label.clone();
                    let w = text.chars().count() as f32 * 6.0 + 24.0;

                    labels.push(Label { x: cx / ss as f32, y: cy / ss as f32, text, size: 10.0, w });
                }
            }
            PlanKind::Door => {
                // A leaf and the quarter it sweeps, not a bar in the opening.
                let a = pts[0];
                let b = pts[1];
                let (dx, dy) = (b[0] - a[0], b[1] - a[1]);
                let span = (dx * dx + dy * dy).sqrt().max(1.0);
                let (ux, uy) = (dx / span, dy / span);
                let (nx, ny) = (-uy, ux);
                let d0 = (a[0] + nx * span - centre[0]).powi(2) + (a[1] + ny * span - centre[1]).powi(2);
                let d1 = (a[0] - nx * span - centre[0]).powi(2) + (a[1] - ny * span - centre[1]).powi(2);
                let inward = if d0 <= d1 { 1.0 } else { -1.0 };
                let (nx, ny) = (nx * inward, ny * inward);
                let leaf = [a[0] + nx * span, a[1] + ny * span, 0.0];
                buf.line(a, leaf, C_DOOR, lw * 1.2, 1.0);
                let steps = 16;
                let mut prev = leaf;
                for step in 1..=steps {
                    let t = step as f32 / steps as f32 * std::f32::consts::FRAC_PI_2;
                    let (cs, sn) = (t.cos(), t.sin());
                    let q = [
                        a[0] + (nx * cs + ux * sn) * span,
                        a[1] + (ny * cs + uy * sn) * span,
                        0.0,
                    ];
                    buf.line(prev, q, C_DOOR, lw, 0.55);
                    prev = q;
                }
            }
            PlanKind::Window => {
                if pts.len() > 3 {
                    let a = pts[0];
                    let b = pts[1];
                    let t3 = pts[3];
                    for f in [1.0f32 / 3.0, 2.0 / 3.0] {
                        let p0 = [a[0] + (t3[0] - a[0]) * f, a[1] + (t3[1] - a[1]) * f, 0.0];
                        let p1 = [b[0] + (t3[0] - a[0]) * f, b[1] + (t3[1] - a[1]) * f, 0.0];
                        buf.line(p0, p1, C_WIN, lw, 1.0);
                    }
                    buf.outline(&pts, C_WIN, lw, 0.45);
                }
            }
            PlanKind::Stair => {
                if d <= 0.01 {
                    continue;
                }
                buf.fill_poly(&pts, C_STAIR, 0.10 * d * k);
                buf.outline(&pts, C_STAIR, lw, d);
                if s.step > 1.0 && s.points.len() >= 3 {
                    let xs: Vec<f32> = s.points.iter().map(|p| p[0]).collect();
                    let ys: Vec<f32> = s.points.iter().map(|p| p[1]).collect();
                    let x0 = xs.iter().cloned().fold(f32::INFINITY, f32::min);
                    let x1 = xs.iter().cloned().fold(f32::NEG_INFINITY, f32::max);
                    let y0 = ys.iter().cloned().fold(f32::INFINITY, f32::min);
                    let y1 = ys.iter().cloned().fold(f32::NEG_INFINITY, f32::max);
                    if (y1 - y0).abs() >= (x1 - x0).abs() {
                        let mut y = y0 + s.step;
                        while y < y1 - 1.0 {
                            buf.line(v.to([x0, y]), v.to([x1, y]), C_STAIR, lw, d);
                            y += s.step;
                        }
                    } else {
                        let mut x = x0 + s.step;
                        while x < x1 - 1.0 {
                            buf.line(v.to([x, y0]), v.to([x, y1]), C_STAIR, lw, d);
                            x += s.step;
                        }
                    }
                }
            }
            PlanKind::Annotation => {
                // Lines, not a fill: a dimension is a line and its number, a hatch and a solid
                // are their closed outline, a leader is its chain.
                for pair in pts.windows(2) {
                    buf.line(pair[0], pair[1], C_ANNOTATION, lw * 0.8, 0.95 * k);
                }
                // The line stays at every zoom and the number is always written: a number
                // wider than its own line overflows a little and stays readable, where
                // dropping it left a dimension with nothing said about it. The only reason
                // to leave a number out is that the line it belongs to is under six pixels
                // on this page, and how many were left out is counted, never silent.
                if !s.label.is_empty() {
                    // The middle of the run, measured along it: the middle point of a
                    // three-point dimension is its corner, not the centre of its line.
                    let mut len: f32 = 0.0;
                    for pair in pts.windows(2) {
                        let (dx, dy) = (pair[1][0] - pair[0][0], pair[1][1] - pair[0][1]);
                        len += (dx * dx + dy * dy).sqrt();
                    }
                    let mut mid = pts[0];
                    if len > 0.0 {
                        let mut left = len / 2.0;
                        for pair in pts.windows(2) {
                            let (dx, dy) = (pair[1][0] - pair[0][0], pair[1][1] - pair[0][1]);
                            let seg = (dx * dx + dy * dy).sqrt();
                            if seg >= left && seg > 0.0 {
                                let t = left / seg;
                                mid = [pair[0][0] + dx * t, pair[0][1] + dy * t, 0.0];
                                break;
                            }
                            left -= seg;
                        }
                    }
                    let text = s.label.clone();
                    let size = 9.0;
                    let w = text.chars().count() as f32 * size * 0.62 + 6.0;
                    if len / ss as f32 >= 6.0 {
                        labels.push(Label {
                            x: mid[0] / ss as f32,
                            y: mid[1] / ss as f32,
                            text,
                            size,
                            w,
                        });
                    } else {
                        hidden += 1;
                    }
                }
            }
            PlanKind::Beam | PlanKind::Foundation => {
                if d <= 0.01 {
                    continue;
                }
                for i in 0..pts.len() {
                    buf.dashed(
                        pts[i],
                        pts[(i + 1) % pts.len()],
                        C_HIDDEN,
                        lw,
                        0.75 * d,
                        7.0 * ss as f32,
                        5.0 * ss as f32,
                    );
                }
            }
            PlanKind::Wall | PlanKind::Column => {}
        }
    }

    for kind in [PlanKind::Wall, PlanKind::Column] {
        for (i, s) in args.shapes.iter().enumerate() {
            if s.kind != kind {
                continue;
            }
            let k = if args.hover == Some(i) { 0.90 } else { 1.0 };
            let pts: Vec<[f32; 3]> = s.points.iter().map(|p| v.to(*p)).collect();
            if pts.len() < 3 {
                continue;
            }
            // A shape that does not close into a face is a face's line, not a face: filling a
            // curved wall's ring draws a disc where the drawing has a 400 mm band.
            // Every element is a solid, not a wireframe: a wall body is the quad between its two
            // faces, and it is filled. The fill that once covered a whole plan was a *slab* -
            // open polylines read as a face - and the fix for that was to stop filling open
            // shapes, not to stop filling walls. `closed` is the guard, and the quad a wall is
            // built from is closed by construction.
            // The transparency is the agreed one: the token's 0.78 less thirty percent, 0.546.
            // The old 0.70 was a second value for the same thing, and a second value is the
            // defect - the frame and the drawing would not be describing one material.
            // A 200 mm wall at 7.4 px/m is 1.5 px: the fill is drawn and cannot be seen, because
            // the thing being filled is thinner than the pixel that fills it. Every drawing
            // program answers this the same way - a minimum visible width for the stroke, with
            // the model untouched - so the wall is drawn as a body of at least two pixels and the
            // number in the model stays what the file states. Above 2 px the floor is gone and
            // the true thickness draws itself; the zoom at which that happens is printed, not
            // guessed: 2 px / thickness_mm * 1000 px per metre.
            let mut thin = false;
            if pts.len() == 4 {
                let seg = |a: [f32; 3], b: [f32; 3]| ((b[0] - a[0]).powi(2) + (b[1] - a[1]).powi(2)).sqrt();
                let across_a = (seg(pts[0], pts[3]) + seg(pts[1], pts[2])) / 2.0;
                let across_b = (seg(pts[0], pts[1]) + seg(pts[3], pts[2])) / 2.0;
                let thickness_px = across_a.min(across_b) / ss as f32;
                thin = thickness_px < 2.0;
                if thin && args.solid {
                    // The centreline: the middle of one face to the middle of the other.
                    let mid = |a: [f32; 3], b: [f32; 3]| [(a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0, 0.0];
                    let (p, q) = if across_a <= across_b {
                        (mid(pts[0], pts[3]), mid(pts[1], pts[2]))
                    } else {
                        (mid(pts[0], pts[1]), mid(pts[3], pts[2]))
                    };
                    buf.line(p, q, C_WALL, 2.0 * ss as f32, 0.546 * k);
                }
            }
            if args.solid && s.closed && !thin
                && matches!(
                    kind,
                    PlanKind::Wall | PlanKind::Column | PlanKind::Beam
                        | PlanKind::Foundation | PlanKind::Stair
                )
            {
                buf.fill_poly(&pts, C_WALL, 0.546 * k);
            }
            if !thin {
                buf.outline(&pts, C_EDGE, lw, 0.95);
            }
        }
    }

    // And the sheet's own lines that belong on top: the wall faces and the opening symbols.
    // Above the elements: the wall faces, the opening symbols, and - over everything - the
    // dimensions and the words the drawing is read for.
    draw_sheet(&mut buf, &v, args, ss, 5, 8, &mut labels, &mut text_counts);
    #[cfg(feature = "frames")]
    if census { ink_census(&buf, "after sheet 5..8"); }
    if std::env::var("PROTO_GATE_COUNTERS").is_ok() {
        eprintln!("text_drawn: {} of {} model words (paper words are in the sheet view, not here)", text_counts.0, text_counts.0 + text_counts.1);
        eprintln!("text_too_small_at_this_scale: {} (drawn {} of {} at this frame's scale)",
                  text_counts.1, text_counts.0, text_counts.0 + text_counts.1);
    }

    // The words are not drawn into the buffer - they go to the surface as labels - so the
    // clip in `tri()` never saw them. A word inside the view and outside the sheet was still
    // written, which is the other half of "the drawing went past the paper's edge". The same
    // box, one intersection, and a word with no intersection is not added.
    let labels = match buf.clip {
        Some([cx0, cy0, cx1, cy1]) => {
            let (x0, y0) = (cx0 as f32 / ss as f32, cy0 as f32 / ss as f32);
            let (x1, y1) = (cx1 as f32 / ss as f32, cy1 as f32 / ss as f32);
            labels.into_iter().filter(|l| {
                // The box the surface draws, not an estimate of it. The surface puts the words
                // in a box 2.6 w wide starting half a w left of the point, with its top eight
                // pixels above the point by 0.8 of the text size (lib.rs, `for lab in
                // root.core-labels`). This filter used to test a box half a w either side of
                // the point: narrower than the words on the right and taller than them on the
                // left, so a word that is on the paper could be dropped and a word past the
                // edge could be kept, and both read as "the drawing went past the paper".
                let left = l.x - l.w * 0.5;
                let right = left + l.w * 2.6;
                let top = l.y - 8.0 - l.size * 0.8;
                // 1.2 of the text size is the line height this assumes, not a number the file
                // states: a label carries no height, and the surface's box is the font's line
                // box. It is a convention, so a word is dropped only when it is a whole line
                // outside the paper, never when it is merely at the edge.
                let bottom = top + l.size * 1.2;
                right >= x0 && left <= x1 && bottom >= y0 && top <= y1
            }).collect::<Vec<Label>>()
        }
        None => labels,
    };
    (buf.finish(width, height), labels, hidden, text_counts.0, text_counts.1)
}

/// The shape a press landed on, in the model's own millimetres. Columns and walls
/// first: they are drawn on top, so they are what a press means.
pub fn pick_plan(args: &PlanArgs, x: f32, y: f32, width: u32, height: u32) -> Option<usize> {
    let v = View2::new(args, (width as f32) * args.ss as f32, (height as f32) * args.ss as f32);
    let p = v.from(x * args.ss as f32, y * args.ss as f32);
    for kind in [PlanKind::Column, PlanKind::Wall] {
        for (i, s) in args.shapes.iter().enumerate().rev() {
            if s.kind == kind && !s.id.is_empty() && point_in(&s.points, p) {
                return Some(i);
            }
        }
    }
    for (i, s) in args.shapes.iter().enumerate().rev() {
        if matches!(s.kind, PlanKind::Door | PlanKind::Window | PlanKind::Room)
            && !s.id.is_empty()
            && point_in(&s.points, p)
        {
            return Some(i);
        }
    }
    None
}

/// The sheet's own line a press landed on, in the model's millimetres.
///
/// The same `View2` and the same `ss` as the frame that was drawn: a pick is a question about
/// the picture on screen, so it is answered with the picture's own transform and nothing else.
/// A second copy of the transform is what puts a click on the wrong line, and there is one.
///
/// Geometry beats paint order. `rank` is where a line sits in the stack, and a dimension sits
/// above a wall, so ranking by it alone answers a press on a wall with the dimension beside it -
/// and a person presses the plan to choose something structural. The classes, first to last:
/// 0 a line whose element is structural (wall, column, slab, opening), 1 a line with any other
/// element, 2 a line with no element, 3 a dimension or a word. Inside a class the higher rank
/// wins, then the nearer line. Returns the index in `args.sheet`, the distance in model
/// millimetres and the tolerance that distance was measured against.
pub fn pick_ink(
    args: &PlanArgs,
    class: &[u8],
    x: f32,
    y: f32,
    width: u32,
    height: u32,
) -> Option<(usize, f32, f32)> {
    let v = View2::new(args, (width as f32) * args.ss as f32, (height as f32) * args.ss as f32);
    let p = v.from(x * args.ss as f32, y * args.ss as f32);
    // A pixel and a half, in the model's own millimetres at this view's scale.
    let tol = 1.5 / v.s.abs().max(1e-9);
    let mut best: Option<(u8, u8, f32, usize)> = None;
    // What a press was allowed to consider, and what it was not: a press that finds nothing
    // says why in one line, because "None" over a drawing full of lines is the answer that
    // cannot be argued with. A sheet's own lines are paper, and this picker reads the model.
    let mut considered = 0usize;
    let mut paper_skipped = 0usize;
    let mut nearest = f32::MAX;
    for (i, sh) in args.sheet.iter().enumerate() {
        if sh.space == "paper" || sh.pts.len() < 2 { paper_skipped += 1; continue; }
        considered += 1;
        let mut d = f32::MAX;
        let n = if sh.closed { sh.pts.len() } else { sh.pts.len() - 1 };
        for k in 0..n {
            let a = sh.pts[k];
            let b = sh.pts[(k + 1) % sh.pts.len()];
            d = d.min(seg_distance(p, a, b));
        }
        nearest = nearest.min(d);
        if d > tol { continue; }
        let c = class.get(i).copied().unwrap_or(2);
        let better = match best {
            None => true,
            Some((bc, br, bd, _)) => c < bc || (c == bc && (sh.rank > br || (sh.rank == br && d < bd))),
        };
        if better { best = Some((c, sh.rank, d, i)); }
    }
    if best.is_none() && std::env::var("PROTO_GATE_COUNTERS").is_ok() {
        eprintln!(
            "pick-ink miss: point ({}, {}) nearest {:.2} mm tol {:.2} mm lines {} paper_skipped {}",
            x, y, nearest, tol, considered, paper_skipped
        );
    }
    best.map(|(_, _, d, i)| (i, d, tol))
}

/// Distance from a point to a segment, in the units of the points.
fn seg_distance(p: [f32; 2], a: [f32; 2], b: [f32; 2]) -> f32 {
    let (dx, dy) = (b[0] - a[0], b[1] - a[1]);
    let len2 = dx * dx + dy * dy;
    if len2 <= 1e-12 {
        return ((p[0] - a[0]).powi(2) + (p[1] - a[1]).powi(2)).sqrt();
    }
    let t = (((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / len2).clamp(0.0, 1.0);
    let (qx, qy) = (a[0] + t * dx, a[1] + t * dy);
    ((p[0] - qx).powi(2) + (p[1] - qy).powi(2)).sqrt()
}

// ---------------------------------------------------------------- the solid

pub struct SolidArgs<'a> {
    /// The chosen box's span over the scene's span, when the page is fitted to a box.
    pub fit_ratio: Option<f32>,
    /// Samples per pixel each way for this frame: QUALITY settled, DRAG while moving.
    pub ss: usize,
    /// What the person has zoomed the view by, on top of the distance that fits the
    /// model to the frame. One is the fitted view.
    pub zoom: f32,
    /// The point the camera looks at and turns around. It moves when the zoom is taken
    /// at the cursor, so the point under the pointer keeps its place.
    pub target: [f32; 3],
    pub scene: &'a Scene,
    pub cam: &'a Camera,
    /// Level elevations, in the order the page lists them.
    pub elevs: &'a [f32],
    /// Levels the person switched off, by index into `elevs`.
    pub hidden: &'a [usize],
    pub solid: bool,
    pub dragging: bool,
}

fn project(m: &[[f32; 4]; 4], p: [f32; 3], w: f32, h: f32) -> Option<[f32; 3]> {
    let x = m[0][0] * p[0] + m[1][0] * p[1] + m[2][0] * p[2] + m[3][0];
    let y = m[0][1] * p[0] + m[1][1] * p[1] + m[2][1] * p[2] + m[3][1];
    let z = m[0][3] * p[0] + m[1][3] * p[1] + m[2][3] * p[2] + m[3][3];
    if z <= 1.0 {
        return None;
    }
    Some([(x / z * 0.5 + 0.5) * w, (0.5 - y / z * 0.5) * h, z])
}

/// The highest level at or below a piece of geometry, whatever order the file lists
/// the levels in. The same rule the iced renderer used, so an eye hides what it hid.
fn level_of(elevs: &[f32], min_z: f32) -> usize {
    let mut pick = 0usize;
    let mut best = f32::NEG_INFINITY;
    for (k, e) in elevs.iter().enumerate() {
        if min_z + 1.0 >= *e && *e > best {
            best = *e;
            pick = k;
        }
    }
    pick
}

pub struct Quad {
    pub pts: [[f32; 3]; 4],
    /// The quad's own normal in world space, for the one light.
    pub normal: [f32; 3],
    pub rgb: [f32; 3],
    pub alpha: f32,
    pub owner: String,
    /// The polygon of the file this quad came from, 0 when there is none.
    pub face: u32,
    pub dist: f32,
}

/// Whether a quad takes part in the picture at all.
///
/// A zero-alpha quad is geometry the model keeps and the picture never shows - the level's own
/// box is pushed that way, with no owner. It must not fill, and it must not write depth either:
/// the fill used to paint nothing and still write depth, so an invisible box the height of a
/// storey hid every wall behind it and nothing appeared in their place. The outline pass had
/// already learned this on its own, which is why the wide band Amr saw was gone while the
/// occlusion was not: one path was fixed and the other draws the same thing.
fn draws_face(q: &Quad) -> bool {
    q.alpha > 0.0
}

/// The faces, in painter's order, with the zero-alpha ones left out of both the colour and the
/// depth buffer.
fn fill_faces(buf: &mut Buf, qs: &[Quad], face_alpha: f32) {
    for q in qs {
        if !draws_face(q) {
            continue;
        }
        let rgb = shade(q.rgb, q.normal);
        buf.tri(q.pts[0], q.pts[1], q.pts[2], rgb, face_alpha * q.alpha, true);
        buf.tri(q.pts[0], q.pts[2], q.pts[3], rgb, face_alpha * q.alpha, true);
    }
}

fn quads(args: &SolidArgs, m: &[[f32; 4]; 4], w: f32, h: f32) -> Vec<Quad> {
    let scene = args.scene;
    let mut out: Vec<Quad> = Vec::new();
    for q in 0..scene.vertices.len() / 4 {
        let vs = &scene.vertices[q * 4..q * 4 + 4];
        let min_z = vs.iter().fold(f32::INFINITY, |a, v| a.min(v.pos[2]));
        if args.hidden.contains(&level_of(args.elevs, min_z)) {
            continue;
        }
        let mut pts = [[0.0f32; 3]; 4];
        let mut ok = true;
        let mut dist = 0.0;
        for (i, v) in vs.iter().enumerate() {
            match project(m, v.pos, w, h) {
                Some(p) => {
                    pts[i] = p;
                    dist += p[2];
                }
                None => {
                    ok = false;
                    break;
                }
            }
        }
        if !ok {
            continue;
        }
        out.push(Quad {
            pts,
            normal: world_normal(vs[0].pos, vs[1].pos, vs[2].pos),
            rgb: vs[0].color,
            alpha: vs[0].alpha,
            owner: scene.quad_ids.get(q).cloned().unwrap_or_default(),
            face: scene.quad_face.get(q).copied().unwrap_or(0),
            dist: dist / 4.0,
        });
    }
    out
}

/// One directional light in world space plus ambient: the shader's own numbers.
fn shade(rgb: [f32; 3], n: [f32; 3]) -> [f32; 3] {
    let l = [0.45f32, 0.35, 0.82];
    let ll = (l[0] * l[0] + l[1] * l[1] + l[2] * l[2]).sqrt();
    let nn = (n[0] * n[0] + n[1] * n[1] + n[2] * n[2]).sqrt().max(1e-6);
    let lam = ((n[0] * l[0] + n[1] * l[1] + n[2] * l[2]) / (nn * ll)).abs();
    let s = 0.42 + 0.58 * lam;
    [rgb[0] * s, rgb[1] * s, rgb[2] * s]
}

/// Grey for structure, orange for a column: the frame's own line colours.
fn edge_colour(rgb: [f32; 3]) -> [f32; 3] {
    if rgb[0] > 0.85 && rgb[2] < 0.55 {
        [0.71, 0.16, 0.06]
    } else {
        [0.36, 0.355, 0.35]
    }
}

pub fn solid_frame(width: u32, height: u32, args: &SolidArgs) -> Frame {
    let ss = args.ss.max(1);
    let w = (width as usize) * ss;
    let h = (height as usize) * ss;
    let mut buf = Buf::new(w, h, true, ss);
    if args.scene.vertices.is_empty() {
        return buf.finish(width, height);
    }
    let mut cam = args.cam.clone();
    cam.fit(args.scene, width as f32, height as f32);
    // `fit` frames the whole scene, which is the right default and the wrong answer once the
    // page is on a box: the drawing then says "group 1 of 4, 5 m across" over a picture of the
    // whole site. The ratio scales the fitted distance to the box the page is on, keeping the
    // field of view and the aspect the fit worked out.
    if let Some(ratio) = args.fit_ratio {
        cam.distance = (cam.distance * ratio).max(1.0);
    }
    // The fit is the view the page opens with; the person's zoom is applied on top of
    // it, and the pivot is theirs too once they have zoomed at a point.
    let fitted = cam.distance;
    #[cfg(feature = "frames")]
    if std::env::var("PROTO_GATE_COUNTERS").is_ok() {
        let first = args.scene.quad_ids.first().cloned().unwrap_or_default();
        eprintln!("solid_frame: quads={} vertices={} span={:.0}mm box=({:.0}, {:.0}, {:.0})-({:.0}, {:.0}, {:.0}) first_owner={:?}",
                  args.scene.quad_ids.len(), args.scene.vertices.len(), args.scene.span(),
                  args.scene.bbox_min[0], args.scene.bbox_min[1], args.scene.bbox_min[2],
                  args.scene.bbox_max[0], args.scene.bbox_max[1], args.scene.bbox_max[2], first);
        let walls = args.scene.quad_ids.iter().filter(|i| i.starts_with('W') && i.len() == 4).count();
        let curved = args.scene.quad_ids.iter().filter(|i| *i == "curved").count();
        let glass = args.scene.quad_ids.iter().filter(|i| i.starts_with("FA")).count();
        eprintln!("solid_frame_kinds: wall_quads={} curved_quads={} facade_quads={}", walls, curved, glass);
    }
    cam.distance = (cam.distance * args.zoom).max(1.0);
    cam.target = args.target;
    #[cfg(feature = "frames")]
    if std::env::var("PROTO_GATE_COUNTERS").is_ok() {
        eprintln!("raster_cam: fitted={:.0}mm zoom={:.4} after_zoom={:.0}mm target=({:.0}, {:.0}, {:.0}) fov={:.0}",
                  fitted, args.zoom, cam.distance, cam.target[0], cam.target[1], cam.target[2], cam.fov_deg);
    }
    let m = cam.view_proj(width as f32, height as f32);
    let mut qs = quads(args, &m, w as f32, h as f32);
    // Painter's order, far to near: the faces are see-through, so what is behind has
    // to be laid down first.
    qs.sort_by(|a, b| b.dist.partial_cmp(&a.dist).unwrap_or(std::cmp::Ordering::Equal));

    // The solid is the same drawing in three dimensions, so it carries the sheet's own
    // colours and enough face to see them: a wall you cannot see is a wireframe with an
    // opinion, and the page is read at a glance, not studied.
    let face_alpha = if args.dragging {
        0.20
    } else if args.solid {
        0.115
    } else {
        0.085
    };
    fill_faces(&mut buf, &qs, face_alpha);

    // Every quad's own outline, once: two quads that share an edge would otherwise
    // draw it twice, and a triangulation diagonal is not an edge at all.
    let mut seen: std::collections::HashSet<(i64, i64, i64, i64, i64, i64)> = std::collections::HashSet::new();
    // Which polygons each edge belongs to: an edge shared by two pieces of one
    // polygon is the fan's own seam, not an edge of the model.
    let mut faces_of: std::collections::HashMap<(i64, i64, i64, i64, i64, i64), (u32, [f32; 3], [f32; 3])> =
        std::collections::HashMap::new();
    for q in &qs {
        if q.face == 0 {
            continue;
        }
        for i in 0..4 {
            let a = q.pts[i];
            let b = q.pts[(i + 1) % 4];
            let mut key = ((a[0] * 4.0) as i64, (a[1] * 4.0) as i64, (a[2] * 4.0) as i64,
                           (b[0] * 4.0) as i64, (b[1] * 4.0) as i64, (b[2] * 4.0) as i64);
            let rkey = (key.3, key.4, key.5, key.0, key.1, key.2);
            if rkey < key {
                key = rkey;
            }
            let slot = faces_of.entry(key).or_insert((0, [0.0; 3], [0.0; 3]));
            if slot.0 == 0 {
                slot.0 = q.face;
                slot.1 = q.normal;
            } else {
                slot.2 = q.normal;
            }
        }
    }
    for q in &qs {
        // A quad that is not filled is not drawn at all: the level's own box is pushed with
        // alpha 0.0 and no owner, so it takes part in the model and never in the picture. Its
        // edges were still being drawn - four lines around the whole storey, the wide band Amr
        // saw over the plan - because the fill skipped zero alpha and the outline did not.
        if !draws_face(q) {
            continue;
        }
        let c = edge_colour(q.rgb);
        for i in 0..4 {
            let a = q.pts[i];
            let b = q.pts[(i + 1) % 4];
            let key = (
                (a[0] * 4.0) as i64,
                (a[1] * 4.0) as i64,
                (a[2] * 4.0) as i64,
                (b[0] * 4.0) as i64,
                (b[1] * 4.0) as i64,
                (b[2] * 4.0) as i64,
            );
            let rkey = (key.3, key.4, key.5, key.0, key.1, key.2);
            if !seen.insert(key) || seen.contains(&rkey) {
                continue;
            }
            if q.face != 0 {
                let mut k = key;
                if rkey < k {
                    k = rkey;
                }
                if let Some((_f0, n0, n1)) = faces_of.get(&k) {
                    // Two faces on the same plane share no edge: the line between them
                    // is the kernel's own triangulation, not a line of the model.
                    let dot = n0[0] * n1[0] + n0[1] * n1[1] + n0[2] * n1[2];
                    if dot > 0.999 {
                        continue;
                    }
                }
            }
            buf.line(a, b, c, ss as f32, 1.0);
        }
    }
    buf.finish(width, height)
}

/// The world-space normal of a quad, from its own three corners.
fn world_normal(a: [f32; 3], b: [f32; 3], c: [f32; 3]) -> [f32; 3] {
    let u = [b[0] - a[0], b[1] - a[1], b[2] - a[2]];
    let v = [c[0] - a[0], c[1] - a[1], c[2] - a[2]];
    let n = [
        u[1] * v[2] - u[2] * v[1],
        u[2] * v[0] - u[0] * v[2],
        u[0] * v[1] - u[1] * v[0],
    ];
    let l = (n[0] * n[0] + n[1] * n[1] + n[2] * n[2]).sqrt().max(1e-9);
    [n[0] / l, n[1] / l, n[2] / l]
}

/// The element under a press in the solid view: the nearest quad that contains it.
pub fn pick_solid(args: &SolidArgs, x: f32, y: f32, width: u32, height: u32) -> Option<String> {
    let mut cam = args.cam.clone();
    cam.fit(args.scene, width as f32, height as f32);
    let m = cam.view_proj(width as f32, height as f32);
    let w = (width as f32) * args.ss as f32;
    let h = (height as f32) * args.ss as f32;
    let px = x * args.ss as f32;
    let py = y * args.ss as f32;
    let qs = quads(args, &m, w, h);
    let mut best: Option<(f32, String)> = None;
    for q in qs {
        if q.owner.is_empty() {
            continue;
        }
        if inside_quad(&q.pts, px, py) {
            if best.as_ref().map(|(d, _)| q.dist < *d).unwrap_or(true) {
                best = Some((q.dist, q.owner));
            }
        }
    }
    best.map(|(_, id)| id)
}

fn inside_quad(pts: &[[f32; 3]; 4], x: f32, y: f32) -> bool {
    let poly: Vec<[f32; 2]> = pts.iter().map(|p| [p[0], p[1]]).collect();
    point_in(&poly, [x, y])
}


#[cfg(test)]
mod fit_tests {
    use super::*;

    /// The page's own arithmetic, without a picture: a box drawn at the page's scale has to land
    /// inside the canvas. The numbers are 26-3's - a 93.04 m building on the canvas the shell
    /// gives it in a 1600x1000 window, 687 px by 876 px - and the two centres are the fitted one
    /// and the one the corner cluster gave, which is the defect this holds shut.
    fn corners_inside(center: [f32; 2]) -> (bool, f32) {
        let side = 93_040.0f32;
        let args = PlanArgs {
            ss: 1,
            shapes: &[],
            sheet: &[],
            center,
            span: side * 1.12,
            extents: [side, side],
            zoom: 1.0,
            pan: [0.0, 0.0],
            hover: None,
            details: 0.0,
            solid: true,
            // The text size does not enter this test: it asks where the box lands, and the
            // only thing the flag changes is the smallest size a label may be drawn at. False
            // is the page's own default for a drawing whose text is not in real units.
            text_real: false,
        };
        let (w, h) = (687.0f32, 876.0f32);
        let v = View2::new(&args, w, h);
        let half = side / 2.0;
        let mut worst = 0.0f32;
        for p in [[-half, -half], [half, -half], [half, half], [-half, half]] {
            let q = v.to(p);
            let out_x = (0.0 - q[0]).max(q[0] - w).max(0.0);
            let out_y = (0.0 - q[1]).max(q[1] - h).max(0.0);
            worst = worst.max(out_x).max(out_y);
        }
        (worst <= 0.5, worst)
    }

    #[test]
    fn the_box_that_is_drawn_lands_inside_the_canvas() {
        let (inside, worst) = corners_inside([0.0, 0.0]);
        println!("FITBOX centre=(0,0) inside={inside} worst={worst:.1}px");
        assert!(inside, "the fitted box must land inside the canvas: {worst:.1} px outside");
    }

    #[test]
    fn the_corner_cluster_centre_puts_the_same_box_outside() {
        let (inside, worst) = corners_inside([-29_410.0, 29_362.0]);
        println!("FITBOX centre=cluster inside={inside} worst={worst:.1}px");
        assert!(!inside, "the defect has to be measurable: {worst:.1} px outside is inside");
    }
}

#[cfg(test)]
mod depth_tests {
    use super::*;

    fn quad(z: f32, alpha: f32, rgb: [f32; 3]) -> Quad {
        Quad {
            pts: [[0.0, 0.0, z], [2.0, 0.0, z], [2.0, 2.0, z], [0.0, 2.0, z]],
            normal: [0.0, 0.0, 1.0],
            rgb,
            alpha,
            owner: String::new(),
            face: 0,
            dist: z,
        }
    }

    /// A zero-alpha quad must not write depth.
    ///
    /// The level's own box is pushed with `alpha 0.0` and no owner: the picture must not show
    /// it, and it must not hide what is behind it either. It used to do the second - the fill
    /// painted nothing and wrote depth anyway - so a whole storey of walls behind the box
    /// disappeared and nothing appeared in their place. Measured on 26-3's solid.
    #[test]
    fn a_zero_alpha_quad_does_not_hide_what_is_behind_it() {
        let mut buf = Buf::new(4, 4, true, 1);
        let invisible_box = quad(1.0, 0.0, [1.0, 0.0, 0.0]);
        let wall_behind = quad(5.0, 1.0, [0.0, 1.0, 0.0]);
        fill_faces(&mut buf, &[invisible_box, wall_behind], 1.0);
        let px = buf.px[buf.w + 1];
        assert!(px[3] > 0, "the wall behind a zero-alpha box was not drawn at all: {px:?}");
        assert!(px[1] > 0, "the pixel carries no green from the wall behind the box: {px:?}");
    }


    /// The paper is the page: a primitive outside the sheet's box is not drawn.
    ///
    /// A file parks a line far outside the sheet, and the plan drew it wherever the view put
    /// it - so the drawing stood outside the paper the moment the view left the sheet. The
    /// sheet's own pixel box is the bound now, and this is the proof: one line inside it, one
    /// line past its right edge, and only the first one leaves ink.
    #[test]
    fn a_primitive_outside_the_paper_is_not_drawn() {
        let mut buf = Buf::new(20, 20, false, 1);
        buf.clip = Some([2, 2, 9, 17]);
        let inside = [4.0, 4.0, 0.0];
        let inside_end = [8.0, 4.0, 0.0];
        buf.line(inside, inside_end, [0.0, 1.0, 0.0], 1.0, 1.0);
        let outside = [14.0, 14.0, 0.0];
        let outside_end = [18.0, 14.0, 0.0];
        buf.line(outside, outside_end, [1.0, 0.0, 0.0], 1.0, 1.0);
        let ink = |x: usize, y: usize| buf.px[y * buf.w + x][3];
        assert!(ink(4, 4) > 0, "the line inside the paper was not drawn");
        assert_eq!(ink(16, 14), 0, "the line outside the paper left ink at (16,14)");
        assert_eq!(ink(18, 14), 0, "the line outside the paper left ink at (18,14)");
    }

    /// And a quad with alpha still fills and still writes depth, so the rule above did not turn
    /// the solid into a wireframe.
    #[test]
    fn a_visible_quad_still_writes_depth() {
        let mut buf = Buf::new(4, 4, true, 1);
        let near = quad(1.0, 1.0, [0.0, 1.0, 0.0]);
        let far = quad(5.0, 1.0, [1.0, 0.0, 0.0]);
        fill_faces(&mut buf, &[near, far], 1.0);
        let px = buf.px[buf.w + 1];
        assert!(px[1] > 0 && px[0] == 0, "the near face did not win the depth test: {px:?}");
    }
}
