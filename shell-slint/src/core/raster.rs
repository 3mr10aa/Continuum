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
        }
    }

    /// One triangle, in supersampled pixels. `z` is the distance from the eye; it is
    /// interpolated and tested only when the buffer carries a depth plane.
    fn tri(&mut self, a: [f32; 3], b: [f32; 3], c: [f32; 3], rgb: [f32; 3], alpha: f32, write_depth: bool) {
        let area = (b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1]);
        if area.abs() < 1e-9 {
            return;
        }
        let minx = a[0].min(b[0]).min(c[0]).floor().max(0.0) as i64;
        let maxx = a[0].max(b[0]).max(c[0]).ceil().min(self.w as f32 - 1.0) as i64;
        let miny = a[1].min(b[1]).min(c[1]).floor().max(0.0) as i64;
        let maxy = a[1].max(b[1]).max(c[1]).ceil().min(self.h as f32 - 1.0) as i64;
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
    /// The layers the person switched off. An eye on a layer removes that layer's ink from the
    /// sheet and nothing else: a layer is what the file put an element on, and it is the only
    /// handle the page has for hiding part of a drawing it did not author.
    pub hidden_layers: &'a [String],
    /// Layers the person locked: drawn faint, never removed.
    pub locked_layers: &'a [String],
}

const C_WALL: [f32; 3] = [0.914, 0.925, 0.953];
/// The drawing's annotation: cool and quiet, so a dimension never reads as a wall.
const C_ANNOTATION: [f32; 3] = [0.60, 0.84, 0.97];
const C_EDGE: [f32; 3] = [0.949, 0.957, 0.973];
const C_DOOR: [f32; 3] = [0.35, 0.72, 0.68];
const C_WIN: [f32; 3] = [0.40, 0.62, 0.95];
const C_STAIR: [f32; 3] = [0.45, 0.78, 0.95];
const C_HIDDEN: [f32; 3] = [0.62, 0.66, 0.74];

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

    fn from(&self, x: f32, y: f32) -> [f32; 2] {
        [
            (x - self.w / 2.0 - self.pan[0]) / self.s + self.cx,
            self.cy - (y - self.h / 2.0 - self.pan[1]) / self.s,
        ]
    }
}

/// The part of a segment that is on the page, or nothing when none of it is.
fn clip_to_page(a: [f32; 3], b: [f32; 3], w: f32, h: f32) -> Option<([f32; 2], [f32; 2])> {
    let (x0, y0, x1, y1) = (a[0], a[1], b[0], b[1]);
    let (dx, dy) = (x1 - x0, y1 - y0);
    let mut t0 = 0.0f32;
    let mut t1 = 1.0f32;
    for (p, q) in [(-dx, x0), (dx, w - x0), (-dy, y0), (dy, h - y0)] {
        if p.abs() < 1e-6 {
            if q < 0.0 {
                return None;
            }
            continue;
        }
        let r = q / p;
        if p < 0.0 {
            if r > t1 {
                return None;
            }
            if r > t0 {
                t0 = r;
            }
        } else {
            if r < t0 {
                return None;
            }
            if r < t1 {
                t1 = r;
            }
        }
    }
    if t1 <= t0 {
        return None;
    }
    Some(([x0 + dx * t0, y0 + dy * t0], [x0 + dx * t1, y0 + dy * t1]))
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
    buf: &mut Buf,
    v: &View2,
    args: &PlanArgs,
    ss: usize,
    from_rank: u8,
    to_rank: u8,
    labels: &mut Vec<Label>,
    dim_text: &mut Vec<(f32, Label)>,
) {
    let lw = ss as f32;
    // A sheet can carry thousands of words; at a wide view they are unreadable and only
    // cost the page, so the cap is the page's own budget, not the file's.
    let mut words = 0usize;
    for s in args.sheet.iter().filter(|s| s.rank >= from_rank && s.rank <= to_rank) {
        if !s.layer.is_empty() && args.hidden_layers.iter().any(|h| *h == s.layer) {
            continue;
        }
        // A locked layer keeps its ink and loses its strength: it is there, it is not yours to
        // touch. Nothing else on the page changes.
        let locked = !s.layer.is_empty() && args.locked_layers.iter().any(|h| *h == s.layer);
        if s.pts.len() == 1 {
            // A word: drawn where the file puts it, at the height the file gives it. Below
            // six pixels a word is a smudge, so it is not written at all.
            if !s.label.is_empty() && s.height > 0.0 && words < 500 {
                let p = v.to(s.pts[0]);
                let px = s.height * v.s / ss as f32;
                // A word smaller than three and a half pixels is a smudge; at that size the
                // page still writes it, at the smallest size it can be read, because the words
                // on a sheet are what the sheet says.
                // A sheet is a page of words: its smallest note is still a word a person
                // reads, so on a sheet the floor is what can be read on screen rather than
                // what the millimetre height happens to be at this zoom.
                // A sheet is a page of words: every word the file puts on it is written, at the
                // height the file gives it. At a wide view they are small - that is what a
                // real A1 looks like from across the room - and zooming is how a person
                // reads them. Dropping them was the bug: the page looked empty.
                let floor: f32 = if args.sheet.is_empty() { 3.5 } else { 1.5 };
                if px >= 0.4 && px <= 40.0 {
                    let text = s.label.clone();
                    // The word is drawn at the height the file gives it, not at a size the
                    // page chose: a 300 mm note on a 1:100 sheet is three times the height of
                    // a 100 mm label, and drawing both at twelve pixels throws that away.
                    let size = px.clamp(floor, 64.0);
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
        let w = if stated > 0.0 { stated.max(by_role * 0.8) } else { by_role } * lw;
        // A locked layer keeps its geometry and loses its strength: it is there, and it is not
        // yours to touch, which is the difference between a lock and an eye.
        let alpha = if locked {
            0.32
        } else if to_rank < 5 {
            0.95
        } else {
            1.0
        };
        if s.closed && pts.len() > 2 {
            for i in 0..pts.len() {
                buf.line(pts[i], pts[(i + 1) % pts.len()], s.color, w, alpha);
            }
        } else {
            for pair in pts.windows(2) {
                buf.line(pair[0], pair[1], s.color, w, alpha);
            }
        }
        // A shape that carries a number: a dimension on the sheet is its line and its number,
        // and only the line was ever drawn - the label was written only for a shape with one
        // point, which is a word, so every dimension on every sheet had no number at all. The
        // number goes on the part of its line that is on the page, at the height the file
        // gives the text.
        if !s.label.is_empty() {
            let mut best = (0.0f32, [0.0f32, 0.0f32]);
            for pair in pts.windows(2) {
                if let Some((a, b)) = clip_to_page(pair[0], pair[1], v.w, v.h) {
                    let (dx, dy) = (b[0] - a[0], b[1] - a[1]);
                    let l2 = (dx * dx + dy * dy).sqrt();
                    if l2 > best.0 {
                        best = (l2, [(a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0]);
                    }
                }
            }
            // A dimension shorter than six pixels on the page is a tick, not a measurement:
            // its number is noise, and noise hides the numbers that mean something.
            if best.0 / ss as f32 >= 6.0 {
                let text = s.label.clone();
                let size = (s.height * v.s / ss as f32).clamp(7.0, 16.0);
                let w = text.chars().count() as f32 * size * 0.62 + 6.0;
                // Through the same box test as the model's numbers: a sheet has hundreds of
                // dimensions and the short ones crowd each other, so a number is written
                // only where its box meets no other. Longest line first, so the building's
                // own measurements are the ones that survive.
                dim_text.push((
                    best.0 / ss as f32,
                    Label {
                        x: best.1[0] / ss as f32 - w / 2.0,
                        y: best.1[1] / ss as f32 - size - 2.0,
                        text,
                        size,
                        w,
                    },
                ));
            }
        }
    }
}

pub fn plan_frame(width: u32, height: u32, args: &PlanArgs) -> (Frame, Vec<Label>, usize) {
    let ss = args.ss.max(1);
    let w = (width as usize) * ss;
    let h = (height as usize) * ss;
    let mut buf = Buf::new(w, h, false, ss);
    let v = View2::new(args, w as f32, h as f32);
    let mut labels: Vec<Label> = Vec::new();
    // Every box a label already occupies, in logical pixels. A number that would land on
    // one of them is not written: two numbers over each other read as neither.
    let mut placed: Vec<[f32; 4]> = Vec::new();
    // The annotation's numbers wait here with the length of the line they belong to, so the
    // longest can be written first: at a wide view what survives is the building's grid.
    let mut ann_text: Vec<(f32, Label)> = Vec::new();
    // How many dimensions carry a number the page could not write at this zoom: too small to
    // read, or landing on a number already written. Counted, never silent.
    let mut hidden: usize = 0;
    let lw = ss as f32;
    let d = args.details.clamp(0.0, 1.0);
    let centre = [v.w / 2.0, v.h / 2.0, 0.0];

    // The sheet goes down first: covering, facade, dimensions, text, hatch, axis, other.
    draw_sheet(&mut buf, &v, args, ss, 0, 4, &mut labels, &mut ann_text);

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
            // A sheet is lines on the page, not a dark slab under them: the paper is the
            // background, so nothing is filled beneath a drawing that states a sheet. The
            // borders stay; the fill goes.
            PlanKind::Slab if args.sheet.is_empty() => buf.fill_poly(&pts, [0.10, 0.12, 0.16], 0.70 * k),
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
                    placed.push(label_box(cx / ss as f32, cy / ss as f32, w));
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
                // The line stays at every zoom; the number is written only where it is
                // readable. Readable means it fits the dimension it belongs to: a number
                // wider than its own line is a number over its neighbours.
                if !s.label.is_empty() {
                    let mut len: f32 = 0.0;
                    for pair in pts.windows(2) {
                        let (dx, dy) = (pair[1][0] - pair[0][0], pair[1][1] - pair[0][1]);
                        len = len.max((dx * dx + dy * dy).sqrt());
                    }
                    let text = s.label.clone();
                    let w = text.chars().count() as f32 * 6.0 + 10.0;
                    // The number is written at every zoom, on its own line. It used to be
                    // written only when the line was a tenth wider than the number, so a
                    // dimension shorter than its own text lost its number - and the numbers
                    // that survived were the long ones, which read as a column beside the
                    // dimensions rather than as their measurements.
                    if true {
                        // The number sits on the dimension's own line: the middle of its
                        // longest segment, centred on it. It used to sit on the record's
                        // middle *vertex*, which on a dimension with extension lines is an
                        // end of the line, so the numbers lined up in a column beside their
                        // dimensions instead of on them.
                        // Where the number goes is decided on what is on the page, not on the
                        // record: a dimension on a real drawing is metres long, so the middle
                        // of its whole line is usually off the canvas at any zoom a person
                        // reads at, and the number was written off screen. The middle of the
                        // part of the line that is on the page is where it belongs.
                        let mut best = (0.0f32, [0.0f32, 0.0f32]);
                        for pair in pts.windows(2) {
                            if let Some((a, b)) = clip_to_page(pair[0], pair[1], v.w, v.h) {
                                let (dx, dy) = (b[0] - a[0], b[1] - a[1]);
                                let l2 = (dx * dx + dy * dy).sqrt();
                                if l2 > best.0 {
                                    best = (l2, [(a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0]);
                                }
                            }
                        }
                        if best.0 <= 1.0 {
                            continue;
                        }
                        let mid = best.1;
                        ann_text.push((
                            len,
                            Label {
                                x: mid[0] / ss as f32 - w / 2.0,
                                y: mid[1] / ss as f32 - 10.0,
                                text,
                                size: 9.0,
                                w,
                            },
                        ));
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
            let fill = if kind == PlanKind::Wall { 0.546 } else { 0.70 };
            buf.fill_poly(&pts, C_WALL, fill * k);
            buf.outline(&pts, C_EDGE, lw, 0.95);
        }
    }

    // And the sheet's own lines that belong on top: the wall faces and the opening symbols.
    // Above the elements: the wall faces, the opening symbols, and - over everything - the
    // dimensions and the words the drawing is read for.
    draw_sheet(&mut buf, &v, args, ss, 5, 8, &mut labels, &mut ann_text);

    // Longest dimension first, then each number only where its box meets no other box.
    ann_text.sort_by(|a, b| b.0.partial_cmp(&a.0).unwrap_or(std::cmp::Ordering::Equal));
    for (_, l) in ann_text {
        // A dimension's label carries the left edge of its box, because that is where the
        // page draws the word: label_box centres a box on the point it is given, and giving it
        // a left edge put the box half a word to the left of the text - so two numbers that
        // met each other were not seen to meet.
        let r = [l.x - 2.0, l.y - 10.0, l.w + 4.0, 16.0];
        let hits = placed.iter().any(|p| {
            r[0] < p[0] + p[2] && p[0] < r[0] + r[2] && r[1] < p[1] + p[3] && p[1] < r[1] + r[3]
        });
        if hits {
            hidden += 1;
            continue;
        }
        placed.push(r);
        labels.push(l);
    }

    (buf.finish(width, height), labels, hidden)
}

/// The box a label takes on the page, in logical pixels: the renderer centres the words on
/// x and sits them above y. Two pixels of margin, so neighbours do not touch.
fn label_box(x: f32, y: f32, w: f32) -> [f32; 4] {
    [x - w / 2.0 - 2.0, y - 10.0, w + 4.0, 16.0]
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
    cam.distance = (cam.distance * args.zoom).max(1.0);
    cam.target = args.target;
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
    for q in &qs {
        let rgb = shade(q.rgb, q.normal);
        buf.tri(q.pts[0], q.pts[1], q.pts[2], rgb, face_alpha * q.alpha, true);
        buf.tri(q.pts[0], q.pts[2], q.pts[3], rgb, face_alpha * q.alpha, true);
    }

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
            hidden_layers: &[],
            locked_layers: &[],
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
mod lock_tests {
    use super::*;
    use crate::core::geom::SheetShape;

    /// A lock is not an eye. The layer's ink stays on the page and loses its strength, so the two
    /// have to be told apart by measurement: the same shape count drawn, and less light on the
    /// canvas. Both numbers come from the rasteriser the window uses, at the size of a real canvas.
    /// The page's own numbers for one wall on one layer: the pixels its ink covers, and how
    /// strong that ink is. Premultiplied, so strength is the alpha the rasteriser left.
    fn drawn(locked: &[String]) -> (u64, u64) {
        let shape = SheetShape {
            pts: vec![[-5000.0, -5000.0], [5000.0, 5000.0]],
            color: [1.0, 1.0, 1.0],
            weight: 0.0,
            closed: false,
            rank: 5,
            label: String::new(),
            height: 0.0,
            layer: "WALLS".to_string(),
        };
        let sheet = vec![shape];
        let args = PlanArgs {
            ss: 1,
            shapes: &[],
            sheet: &sheet,
            center: [0.0, 0.0],
            span: 20_000.0,
            extents: [20_000.0, 20_000.0],
            zoom: 1.0,
            pan: [0.0, 0.0],
            hover: None,
            details: 0.0,
            hidden_layers: &[],
            locked_layers: locked,
        };
        let (frame, _labels, _hidden) = plan_frame(687, 876, &args);
        let ink: u64 = frame.rgba.chunks(4).map(|p| p[0] as u64 + p[1] as u64 + p[2] as u64).sum();
        let strength: u64 = frame.rgba.chunks(4).map(|p| p[3] as u64).sum();
        (ink, strength)
    }

    #[test]
    fn a_locked_layer_keeps_its_ink_and_loses_its_strength() {
        let (ink_open, strength_open) = drawn(&[]);
        let (ink_locked, strength_locked) = drawn(&["WALLS".to_string()]);
        println!("LOCK ink open={ink_open} locked={ink_locked} | strength open={strength_open} locked={strength_locked}");
        assert_eq!(ink_open, ink_locked, "a lock removes nothing from the sheet");
        assert!(strength_locked > 0, "a locked layer still draws its ink");
        // 0.32 against 1.0: a third of the strength, every pixel of the ink still there.
        let ratio = strength_locked as f64 / strength_open as f64;
        assert!(
            (0.28..0.36).contains(&ratio),
            "a locked layer is faint, not gone: strength ratio {ratio:.2}"
        );
    }

    #[test]
    fn another_layer_is_not_affected_by_the_lock() {
        let (ink_open, strength_open) = drawn(&[]);
        let (ink_other, strength_other) = drawn(&["DIM".to_string()]);
        println!("LOCK other ink={ink_other} strength={strength_other} open={strength_open}");
        assert_eq!(ink_open, ink_other, "a lock touches only the layer it names");
        assert_eq!(strength_open, strength_other, "another layer keeps its strength");
    }
}
