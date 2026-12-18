//! 2D plan: the same model, cut at plan height, drawn as vectors on the canvas
//! widget. Crisp at any zoom because the lines are re-tessellated, not scaled.

use crate::geom::{PlanKind, PlanShape};
use iced::mouse;
use iced::widget::canvas::{self, Canvas, Frame, Geometry, Path, Program, Stroke, Text};
use iced::{Color, Point, Rectangle, Size};

/// The alpha harness: a fill's alpha can be set from the environment so the same
/// frozen scene can be shot at several alphas without a rebuild, and the measured
/// pixel difference between two shots is the change the eye actually gets.
/// Unset means the token, so a normal run is unaffected.
fn alpha_env(key: &str, dflt: f32) -> f32 {
    std::env::var(key)
        .ok()
        .and_then(|v| v.trim().parse::<f32>().ok())
        .unwrap_or(dflt)
}

/// The wall's fill. The alpha is set so the fill reads 30% lighter than the token's
/// 0.78 **on the pixel**, which is the only measure that means anything on a screen.
/// Measured on the plan at 2x (pixel 2937,423; backdrop at alpha 0 = (26,24,26);
/// 0.78 = (209,211,218)):
///   0.78  -> (209,211,218)  the token's own weight
///   0.546 -> (179,181,187)  -16% on the pixel (this is exactly -30% in linear light,
///                           which is not what the eye gets: see the note below)
///   0.46  -> (166,168,173)  -23.5%
///   0.385 -> (154,156,161)  -30%  <- what is used here
/// An alpha here is a LINEAR blend weight and the framebuffer is gamma-encoded, so
/// multiplying an alpha by k moves the encoded pixel by k^(1/2.2) at best and by less
/// near white. Never derive a "30% lighter" alpha by multiplying the token: measure it.
/// Faint surfaces (the 3D faces at 0.049 and below) are a different case and are left
/// alone on purpose: at that level what the eye reads is the difference against the
/// backdrop, not coverage, and darkening them further flattens the 3D into a wash.
pub fn c_wall() -> Color {
    Color::from_rgba(0.914, 0.925, 0.953, alpha_env("PROTO_WALL_A", 0.385))
}
pub fn c_col() -> Color {
    Color::from_rgba(0.914, 0.925, 0.953, alpha_env("PROTO_COL_A", 0.70))
}
pub const C_WALL: Color = Color::from_rgba(0.914, 0.925, 0.953, 0.546); // #E9ECF3, 0.78 less 30%
pub const C_EDGE: Color = Color::from_rgb(0.949, 0.957, 0.973); // #F2F4F8 ink
pub const C_COL: Color = Color::from_rgba(0.914, 0.925, 0.953, 0.70);
pub const C_DOOR: Color = Color::from_rgb(0.35, 0.72, 0.68);
pub const C_WIN: Color = Color::from_rgb(0.40, 0.62, 0.95);
pub const C_STAIR: Color = Color::from_rgb(0.45, 0.78, 0.95);
pub const C_HIDDEN: Color = Color::from_rgba(0.62, 0.66, 0.74, 0.75);
pub const C_INK: Color = Color::from_rgb(0.949, 0.957, 0.973); // #F2F4F8 at 32%

#[derive(Debug)]
pub struct Plan {
    pub shapes: Vec<PlanShape>,
    pub center: [f32; 2],
    pub span: f32,
    /// model width and height in mm, so the plan fills a wide view too
    pub extents: [f32; 2],
    pub zoom: f32,
    pub pan: [f32; 2],
    /// The shape under the cursor, carried by the page so a change repaints.
    pub hover: Option<usize>,
    /// THE RULE: detail is hidden until it is asked for. 0 is closed, 1 is open,
    /// and the page eases between them so the layer fades instead of jumping.
    /// Stairs, beams, the raft and anything else that is not basic design work
    /// are drawn only while this is above zero.
    pub details: f32,
}

#[derive(Debug, Default)]
pub struct State {
    pub last: Option<Point>,
    pub dragging: bool,
    /// The shape under the cursor, so a fill can lighten while it is pointed at.
    pub hover: Option<usize>,
}

/// A fill's alpha scaled: every interior fill sits 30% lighter than it used to,
/// and the shape under the cursor another 10% on top of that. Lines are untouched.
fn lighter(c: Color, k: f32) -> Color {
    Color { a: c.a * k, ..c }
}

/// A closed ring cut into dashes, in screen points.
fn dashes_of(pts: &[Point], dash: f32, gap: f32) -> Vec<(Point, Point)> {
    let mut out = Vec::new();
    for i in 0..pts.len() {
        let a = pts[i];
        let b = pts[(i + 1) % pts.len()];
        let (dx, dy) = (b.x - a.x, b.y - a.y);
        let len = (dx * dx + dy * dy).sqrt();
        if len < 0.5 {
            continue;
        }
        let (ux, uy) = (dx / len, dy / len);
        let mut t = 0.0;
        while t < len {
            let t1 = (t + dash).min(len);
            out.push((
                Point::new(a.x + ux * t, a.y + uy * t),
                Point::new(a.x + ux * t1, a.y + uy * t1),
            ));
            t = t1 + gap;
        }
    }
    out
}

/// Point in polygon, in the model's own millimetres.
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
        if ((yi > p[1]) != (yj > p[1])) && (p[0] < (xj - xi) * (p[1] - yi) / (yj - yi) + xi) {
            inside = !inside;
        }
        j = i;
    }
    inside
}

impl Plan {
    fn to_screen(&self, p: [f32; 2], bounds: Rectangle) -> Point {
        let sx = bounds.width * 0.86 / self.extents[0].max(1.0);
        let sy = bounds.height * 0.86 / self.extents[1].max(1.0);
        let base = if self.extents[0] > 0.0 && self.extents[1] > 0.0 { sx.min(sy) } else { bounds.width.min(bounds.height) * 0.78 / self.span.max(1.0) };
        let s = base * self.zoom;
        Point::new(
            bounds.width / 2.0 + self.pan[0] + (p[0] - self.center[0]) * s,
            bounds.height / 2.0 + self.pan[1] - (p[1] - self.center[1]) * s,
        )
    }
}

impl Plan {
    /// Screen -> model, the inverse of `to_screen`, so a click can be answered
    /// in the model's own millimetres.
    fn to_model(&self, p: Point, bounds: Rectangle) -> [f32; 2] {
        let sx = bounds.width * 0.86 / self.extents[0].max(1.0);
        let sy = bounds.height * 0.86 / self.extents[1].max(1.0);
        let base = if self.extents[0] > 0.0 && self.extents[1] > 0.0 {
            sx.min(sy)
        } else {
            bounds.width.min(bounds.height) * 0.78 / self.span.max(1.0)
        };
        let s = (base * self.zoom).max(1e-9);
        [
            self.center[0] + (p.x - bounds.width / 2.0 - self.pan[0]) / s,
            self.center[1] - (p.y - bounds.height / 2.0 - self.pan[1]) / s,
        ]
    }
}

impl Plan {
    /// One path holding every rectangle of a group, wound the same way, so the
    /// whole run fills once at one alpha.
    fn batch(&self, ids: &[usize], bounds: Rectangle) -> Path {
        let rings: Vec<Vec<Point>> = ids
            .iter()
            .filter(|i| self.shapes[**i].points.len() >= 3)
            .map(|i| {
                let mut pts: Vec<Point> =
                    self.shapes[*i].points.iter().map(|p| self.to_screen(*p, bounds)).collect();
                let mut area = 0.0;
                for j in 0..pts.len() {
                    let k = (j + 1) % pts.len();
                    area += pts[j].x * pts[k].y - pts[k].x * pts[j].y;
                }
                if area < 0.0 {
                    pts.reverse();
                }
                pts
            })
            .collect();
        Path::new(|b| {
            for ring in &rings {
                b.move_to(ring[0]);
                for p in &ring[1..] {
                    b.line_to(*p);
                }
                b.close();
            }
        })
    }

    /// The poché: fill the group as one, then draw only the edges that face the
    /// void - any edge running inside a neighbour's rectangle is cut out.
    fn poche(
        &self,
        frame: &mut Frame,
        bounds: Rectangle,
        ids: &[usize],
        colour: Color,
        hover: Option<usize>,
    ) {
        let hov = hover.filter(|h| ids.contains(h));
        let rest: Vec<usize> = ids.iter().cloned().filter(|i| Some(*i) != hov).collect();
        if !rest.is_empty() {
            frame.fill(&self.batch(&rest, bounds), colour);
            self.outline(frame, bounds, &rest, &ids[..]);
        }
        if let Some(h) = hov {
            frame.fill(&self.batch(&[h], bounds), lighter(colour, 0.90));
            let others: Vec<usize> = ids.iter().cloned().filter(|i| *i != h).collect();
            self.outline(frame, bounds, &[h], &others);
        }
    }

    /// Every rectangle's four edges, each cut into the parts that lie outside
    /// every other rectangle in the group, stroked as one path.
    fn outline(&self, frame: &mut Frame, bounds: Rectangle, mine: &[usize], others: &[usize]) {
        let mut segs: Vec<(Point, Point)> = Vec::new();
        for i in mine {
            let s = &self.shapes[*i];
            if s.points.len() < 3 {
                continue;
            }
            for e in 0..s.points.len() {
                let a = self.to_screen(s.points[e], bounds);
                let b = self.to_screen(s.points[(e + 1) % s.points.len()], bounds);
                let mut parts = vec![(a, b)];
                for o in others.iter().filter(|o| *o != i) {
                    let poly: Vec<[f32; 2]> = self.shapes[*o].points.clone();
                    if poly.len() < 3 {
                        continue;
                    }
                    let mut next = Vec::new();
                    for (p0, p1) in parts {
                        let m0 = self.to_model(p0, bounds);
                        let m1 = self.to_model(p1, bounds);
                        for (q0, q1) in outside_parts(m0, m1, &poly) {
                            next.push((self.to_screen(q0, bounds), self.to_screen(q1, bounds)));
                        }
                    }
                    parts = next;
                }
                segs.extend(parts);
            }
        }
        if segs.is_empty() {
            return;
        }
        let path = Path::new(|b| {
            for (p0, p1) in &segs {
                b.move_to(*p0);
                b.line_to(*p1);
            }
        });
        frame.stroke(&path, Stroke::default().with_color(C_EDGE).with_width(1.0));
    }
}

/// The parts of the segment a-b that lie outside the convex polygon, in model
/// units. Anything inside is cut away; a segment fully inside yields nothing.
fn outside_parts(a: [f32; 2], b: [f32; 2], poly: &[[f32; 2]]) -> Vec<([f32; 2], [f32; 2])> {
    let n = poly.len() as f32;
    let c = [
        poly.iter().map(|p| p[0]).sum::<f32>() / n,
        poly.iter().map(|p| p[1]).sum::<f32>() / n,
    ];
    let (mut t0, mut t1) = (0.0f32, 1.0f32);
    for i in 0..poly.len() {
        let p0 = poly[i];
        let p1 = poly[(i + 1) % poly.len()];
        let (ex, ey) = (p1[0] - p0[0], p1[1] - p0[1]);
        let (nx, ny) = (-ey, ex);
        let sc = nx * (c[0] - p0[0]) + ny * (c[1] - p0[1]);
        if sc.abs() < 1e-9 {
            continue;
        }
        let flip = if sc < 0.0 { -1.0 } else { 1.0 };
        let sa = (nx * (a[0] - p0[0]) + ny * (a[1] - p0[1])) * flip;
        let sb = (nx * (b[0] - p0[0]) + ny * (b[1] - p0[1])) * flip;
        let den = sb - sa;
        if den.abs() < 1e-12 {
            if sa < 0.0 {
                return Vec::new();
            }
            continue;
        }
        let t = -sa / den;
        if den > 0.0 {
            if t > t0 {
                t0 = t;
            }
        } else if t < t1 {
            t1 = t;
        }
    }
    if t1 <= t0 {
        return vec![(a, b)];
    }
    let lerp = |t: f32| [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t];
    let mut out = Vec::new();
    if t0 > 0.0 {
        out.push((a, lerp(t0)));
    }
    if t1 < 1.0 {
        out.push((lerp(t1), b));
    }
    out
}

impl Program<crate::Msg> for Plan {
    type State = State;

    fn update(
        &self,
        state: &mut Self::State,
        event: &canvas::Event,
        bounds: Rectangle,
        cursor: mouse::Cursor,
    ) -> Option<canvas::Action<crate::Msg>> {
        if std::env::var("PROTO_DEBUG_EVENTS").is_ok() {
            use std::io::Write;
            if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open("/tmp/events.log") {
                let _ = writeln!(f, "canvas update bounds {}x{} event {:?}", bounds.width, bounds.height, event);
            }
        }
        match event {
            canvas::Event::Mouse(iced::mouse::Event::ButtonPressed(mouse::Button::Left)) => {
                if cursor.is_over(bounds) {
                    state.dragging = true;
                    state.last = cursor.position();
                    // A press names what it landed on; the page decides what that
                    // means. The canvas only says where in the model it happened.
                    if let Some(p) = cursor.position() {
                        // The event carries window coordinates; the plan answers in
                        // its own box's, so the offset is taken off first.
                        let local = Point::new(p.x - bounds.x, p.y - bounds.y);
                        return Some(
                            canvas::Action::publish(crate::Msg::PlanPick(self.to_model(local, bounds)))
                                .and_capture(),
                        );
                    }
                    return Some(canvas::Action::capture());
                }
            }
            canvas::Event::Mouse(iced::mouse::Event::ButtonReleased(mouse::Button::Left)) => {
                state.dragging = false;
                state.last = None;
                return Some(canvas::Action::capture());
            }
            canvas::Event::Mouse(iced::mouse::Event::CursorMoved { position }) => {
                if !state.dragging {
                    let hit = if cursor.is_over(bounds) {
                        let local = Point::new(position.x - bounds.x, position.y - bounds.y);
                        let m = self.to_model(local, bounds);
                        self.shapes.iter().rposition(|s| s.points.len() >= 3 && point_in(&s.points, m))
                    } else {
                        None
                    };
                    if std::env::var("PROTO_DEBUG_EVENTS").is_ok() {
                        use std::io::Write;
                        if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open("/tmp/events.log") {
                            let _ = writeln!(f, "hover pos {:?} bounds {:?} hit {:?}", position, bounds, hit);
                        }
                    }
                    if hit != state.hover {
                        state.hover = hit;
                        return Some(
                            canvas::Action::publish(crate::Msg::PlanHover(hit)).and_capture(),
                        );
                    }
                    return None;
                }
                if state.dragging {
                    if let Some(last) = state.last {
                        let _ = (position.x - last.x, position.y - last.y);
                    }
                    state.last = Some(*position);
                    return Some(canvas::Action::request_redraw().and_capture());
                }
            }
            _ => {}
        }
        None
    }

    fn draw(
        &self,
        _state: &Self::State,
        _renderer: &iced::Renderer,
        _theme: &iced::Theme,
        bounds: Rectangle,
        _cursor: mouse::Cursor,
    ) -> Vec<Geometry> {
        self.geometry(_renderer, bounds, self.hover)
    }
    fn mouse_interaction(&self, state: &Self::State, bounds: Rectangle, cursor: mouse::Cursor) -> mouse::Interaction {
        if state.dragging {
            mouse::Interaction::Grabbing
        } else if cursor.is_over(bounds) {
            mouse::Interaction::Grab
        } else {
            mouse::Interaction::default()
        }
    }
}

impl Plan {
    fn geometry(&self, _renderer: &iced::Renderer, bounds: Rectangle, hover: Option<usize>) -> Vec<Geometry> {
        let mut frame = Frame::new(_renderer, bounds.size());
        // The plate, the rooms and their names, the gaps a door or a window
        // leaves. Drawn in that order, each on its own.
        // Every name is collected here and drawn after the geometry, with a halo.
        // Drawn inline it was crossed by the beam dashes and by the stair, and a
        // name with a line through it is the clutter this screen is meant to lose.
        let mut labels: Vec<(Point, String, Color, f32)> = Vec::new();
        for (si, s) in self.shapes.iter().enumerate() {
            if s.points.len() < 2 || matches!(s.kind, PlanKind::Wall | PlanKind::Column) {
                continue;
            }
            let k = if hover == Some(si) { 0.90 } else { 1.0 };
            let pts: Vec<Point> = s.points.iter().map(|p| self.to_screen(*p, bounds)).collect();
            let path = Path::new(|b| {
                b.move_to(pts[0]);
                for p in &pts[1..] {
                    b.line_to(*p);
                }
                b.close();
            });
            match s.kind {
                PlanKind::Door => {
                    // A plan door is a leaf and the arc it sweeps, not a bar in the
                    // opening: the bar said "coloured block", which is not a door.
                    let a = pts[0];
                    let b = pts[1];
                    let (dx, dy) = (b.x - a.x, b.y - a.y);
                    let w = (dx * dx + dy * dy).sqrt().max(1.0);
                    let (ux, uy) = (dx / w, dy / w);
                    // The leaf swings into the room, i.e. across the wall's thickness.
                    let (nx, ny) = (-uy, ux);
                    // Which way the leaf swings: toward the plan's own centre. The
                    // quad's point order is not a reliable "inside", and reading it
                    // that way swung one door out through the wall.
                    let c = self.to_screen(self.center, bounds);
                    let cand = [
                        Point::new(a.x + nx * w, a.y + ny * w),
                        Point::new(a.x - nx * w, a.y - ny * w),
                    ];
                    let d0 = (cand[0].x - c.x).powi(2) + (cand[0].y - c.y).powi(2);
                    let d1 = (cand[1].x - c.x).powi(2) + (cand[1].y - c.y).powi(2);
                    let inward = if d0 <= d1 { 1.0 } else { -1.0 };
                    let (nx, ny) = (nx * inward, ny * inward);
                    let leaf_end = Point::new(a.x + nx * w, a.y + ny * w);
                    let leaf = Path::new(|p| {
                        p.move_to(a);
                        p.line_to(leaf_end);
                    });
                    frame.stroke(
                        &leaf,
                        Stroke::default().with_color(C_DOOR).with_width(1.2),
                    );
                    // The quarter arc from the leaf's end back to the far jamb.
                    let arc = Path::new(|p| {
                        let steps = 16;
                        for i in 0..=steps {
                            let t = i as f32 / steps as f32;
                            let ang = t * std::f32::consts::FRAC_PI_2;
                            let (c, s2) = (ang.cos(), ang.sin());
                            // from the leaf end, rotating toward the jamb
                            let vx = nx * c + ux * s2;
                            let vy = ny * c + uy * s2;
                            let q = Point::new(a.x + vx * w, a.y + vy * w);
                            if i == 0 {
                                p.move_to(q);
                            } else {
                                p.line_to(q);
                            }
                        }
                    });
                    frame.stroke(
                        &arc,
                        Stroke::default().with_color(lighter(C_DOOR, 0.55)).with_width(1.0),
                    );
                }
                PlanKind::Window => {
                    // A window is glazing lines inside the wall's opening: two thin
                    // strokes at a third and two thirds of the thickness, never a
                    // filled block - a filled opening reads as a hole in the plan.
                    if pts.len() > 3 {
                        let a = pts[0];
                        let b = pts[1];
                        let t3 = pts[3];
                        for f in [1.0f32 / 3.0, 2.0 / 3.0] {
                            let p0 = Point::new(a.x + (t3.x - a.x) * f, a.y + (t3.y - a.y) * f);
                            let p1 = Point::new(b.x + (t3.x - a.x) * f, b.y + (t3.y - a.y) * f);
                            let g = Path::new(|p| {
                                p.move_to(p0);
                                p.line_to(p1);
                            });
                            frame.stroke(
                                &g,
                                Stroke::default().with_color(C_WIN).with_width(1.0),
                            );
                        }
                    }
                    frame.stroke(&path, Stroke::default().with_color(lighter(C_WIN, 0.45)).with_width(1.0));
                }
                PlanKind::Room => {
                    // The floor reads as the frame's #161518, and the room's own
                    // name and computed area sit at its middle.
                    frame.fill(&path, lighter(Color::from_rgba(0.086, 0.082, 0.094, 0.385), k));
                    if !s.label.is_empty() {
                        let cx = pts.iter().map(|p| p.x).sum::<f32>() / pts.len() as f32;
                        let cy = pts.iter().map(|p| p.y).sum::<f32>() / pts.len() as f32;
                        // The name sits above every line: collected here, drawn last.
                        labels.push((Point::new(cx, cy), s.label.clone(), C_EDGE, 19.0));
                    }
                }
                PlanKind::Slab => frame.fill(&path, lighter(Color::from_rgba(0.10, 0.12, 0.16, 0.70), k)),
                PlanKind::Stair => {
                    // Behind the details control. A stair is cut by the plan, so it
                    // is drawn solid: the flight's own rectangle, a line for every
                    // going, and the arrow that says which way it climbs.
                    let d = self.details;
                    if d <= 0.01 {
                        continue;
                    }
                    // The flight is clipped to the room it stands in. The model's
                    // rectangle is 1200 wide where only 1000 is clear before the
                    // wall, so drawn as given the stair runs into the wall and into
                    // the room next door.
                    let (mut x0, mut y0, mut x1, mut y1) = (
                        s.points.iter().map(|p| p[0]).fold(f32::MAX, f32::min),
                        s.points.iter().map(|p| p[1]).fold(f32::MAX, f32::min),
                        s.points.iter().map(|p| p[0]).fold(f32::MIN, f32::max),
                        s.points.iter().map(|p| p[1]).fold(f32::MIN, f32::max),
                    );
                    let (cx0, cy0) = ((x0 + x1) / 2.0, (y0 + y1) / 2.0);
                    for r in self.shapes.iter().filter(|r| r.kind == PlanKind::Room) {
                        let rx0 = r.points.iter().map(|p| p[0]).fold(f32::MAX, f32::min);
                        let ry0 = r.points.iter().map(|p| p[1]).fold(f32::MAX, f32::min);
                        let rx1 = r.points.iter().map(|p| p[0]).fold(f32::MIN, f32::max);
                        let ry1 = r.points.iter().map(|p| p[1]).fold(f32::MIN, f32::max);
                        if cx0 >= rx0 && cx0 <= rx1 && cy0 >= ry0 && cy0 <= ry1 {
                            x0 = x0.max(rx0);
                            y0 = y0.max(ry0);
                            x1 = x1.min(rx1);
                            y1 = y1.min(ry1);
                        }
                    }
                    let clip = [
                        self.to_screen([x0, y0], bounds),
                        self.to_screen([x1, y0], bounds),
                        self.to_screen([x1, y1], bounds),
                        self.to_screen([x0, y1], bounds),
                    ];
                    let path = Path::new(|b| {
                        b.move_to(clip[0]);
                        for q in &clip[1..] {
                            b.line_to(*q);
                        }
                        b.close();
                    });
                    let pts = clip;
                    frame.fill(&path, lighter(Color::from_rgba(0.45, 0.78, 0.95, 0.10 * d), k));
                    frame.stroke(
                        &path,
                        Stroke::default().with_color(lighter(C_STAIR, d)).with_width(1.0),
                    );
                    let p0 = [x0, y0];
                    let p2 = [x1, y1];
                    let (w, h) = ((p2[0] - p0[0]).abs(), (p2[1] - p0[1]).abs());
                    let mut segs: Vec<(Point, Point)> = Vec::new();
                    if s.step > 1.0 {
                        if h >= w {
                            let mut y = p0[1] + s.step;
                            while y < p0[1] + h - 1.0 {
                                segs.push((
                                    self.to_screen([p0[0], y], bounds),
                                    self.to_screen([p0[0] + w, y], bounds),
                                ));
                                y += s.step;
                            }
                        } else {
                            let mut x = p0[0] + s.step;
                            while x < p0[0] + w - 1.0 {
                                segs.push((
                                    self.to_screen([x, p0[1]], bounds),
                                    self.to_screen([x, p0[1] + h], bounds),
                                ));
                                x += s.step;
                            }
                        }
                        // The going line and its head.
                        let mid = if h >= w { p0[0] + w * 0.5 } else { p0[1] + h * 0.5 };
                        let (a, b) = if h >= w {
                            (self.to_screen([mid, p0[1] + h * 0.85], bounds), self.to_screen([mid, p0[1] + h * 0.15], bounds))
                        } else {
                            (self.to_screen([p0[0] + w * 0.15, mid], bounds), self.to_screen([p0[0] + w * 0.85, mid], bounds))
                        };
                        segs.push((a, b));
                        let head = Path::new(|p| {
                            p.move_to(a);
                            p.line_to(b);
                        });
                        let _ = head;
                        let (dx, dy) = (b.x - a.x, b.y - a.y);
                        let l = (dx * dx + dy * dy).sqrt().max(1.0);
                        let (ux, uy) = (dx / l, dy / l);
                        for sgn in [-1.0f32, 1.0] {
                            segs.push((
                                b,
                                Point::new(b.x - ux * 7.0 + sgn * uy * 4.0, b.y - uy * 7.0 - sgn * ux * 4.0),
                            ));
                        }
                    }
                    let lines = Path::new(|p| {
                        for (q0, q1) in &segs {
                            p.move_to(*q0);
                            p.line_to(*q1);
                        }
                    });
                    frame.stroke(
                        &lines,
                        Stroke::default().with_color(lighter(C_STAIR, d)).with_width(1.0),
                    );
                    if !s.label.is_empty() {
                        // Under the flight's own foot, not across its middle: the
                        // going lines run through the centre and the label drowned
                        // in them. 14 px and a halo, and it is readable.
                        let xs: Vec<f32> = pts.iter().map(|p| p.x).collect();
                        let ys: Vec<f32> = pts.iter().map(|p| p.y).collect();
                        let cx = (xs.iter().cloned().fold(f32::MIN, f32::max)
                            + xs.iter().cloned().fold(f32::MAX, f32::min))
                            / 2.0;
                        let by = ys.iter().cloned().fold(f32::MIN, f32::max);
                        labels.push((
                            Point::new(cx, by + 16.0),
                            s.label.clone(),
                            lighter(C_STAIR, d),
                            14.0,
                        ));
                    }
                }
                PlanKind::Beam | PlanKind::Foundation => {
                    // Above the cut, or under the slab: hidden work, drawn dashed,
                    // and behind the same control as the stairs.
                    let d = self.details;
                    if d <= 0.01 {
                        continue;
                    }
                    let dashes = dashes_of(&pts, 6.0, 4.0);
                    let dpath = Path::new(|p| {
                        for (q0, q1) in &dashes {
                            p.move_to(*q0);
                            p.line_to(*q1);
                        }
                    });
                    frame.stroke(
                        &dpath,
                        Stroke::default().with_color(lighter(C_HIDDEN, d)).with_width(1.0),
                    );
                }
                _ => {}
            }
        }

        // The poché is one fill for the whole run of walls, not one per wall: two
        // walls meeting must not stack their alphas into a lighter square at the
        // corner. The outline is each rectangle's edges with the part inside a
        // neighbour cut away, so a corner closes as one clean L and a T is cut at
        // the host's face - the joint is the walls, not a cap drawn over them.
        let mut walls: Vec<usize> = Vec::new();
        let mut cols: Vec<usize> = Vec::new();
        for (i, s) in self.shapes.iter().enumerate() {
            match s.kind {
                PlanKind::Wall => walls.push(i),
                PlanKind::Column => cols.push(i),
                _ => {}
            }
        }
        self.poche(&mut frame, bounds, &walls, c_wall(), hover);
        self.poche(&mut frame, bounds, &cols, c_col(), hover);

if std::env::var("PROTO_DEBUG_EVENTS").is_ok() {
            // Step 1 of the label hunt: a plain string, default font, known spot.
            frame.fill_text(Text {
                content: "TEST".to_string(),
                position: Point::new(60.0, 60.0),
                color: Color::WHITE,
                size: 16.0.into(),
                ..Text::default()
            });
            use std::io::Write;
            if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open("/tmp/events.log") {
                for s2 in &self.shapes {
                    if s2.kind == PlanKind::Room {
                        let pts: Vec<Point> = s2.points.iter().map(|p| self.to_screen(*p, bounds)).collect();
                        let cx = pts.iter().map(|p| p.x).sum::<f32>() / pts.len() as f32;
                        let cy = pts.iter().map(|p| p.y).sum::<f32>() / pts.len() as f32;
                        let _ = writeln!(f, "room {} label {:?} at {:.1},{:.1} canvas {}x{}", s2.id, s2.label, cx, cy, bounds.width, bounds.height);
                    }
                }
            }
        }
        // Names last, each on a halo: a name is never cut by a line, and a line
        // that runs under a name is broken by the halo instead of the name.
        for (p, text, color, size) in &labels {
            let w = text.chars().count() as f32 * size * 0.46;
            let h = size * 1.02;
            let halo = Path::rounded_rectangle(
                Point::new(p.x - w / 2.0, p.y - h / 2.0),
                Size::new(w, h),
                3.0.into(),
            );
            // Just enough to lift the name off a line under it: a heavier halo
            // reads as a black bar across the room, which is worse than the line.
            // Opaque, in the plan's own dark, not a translucent wash: at 50% the
            // beam dashes still read through the letters, which is exactly the
            // clutter this is meant to remove.
            frame.fill(&halo, Color::from_rgb(0.055, 0.062, 0.075));
            frame.fill_text(Text {
                content: text.clone(),
                position: Point::new(p.x - w / 2.0 + 2.0, p.y - h / 2.0 + 1.0),
                color: *color,
                size: (*size).into(),
                font: iced::Font::with_name("Noto Sans Arabic"),
                ..Text::default()
            });
        }
        frame.fill_text(Text {
            content: "plan · section 1.2 m".to_string(),
            position: Point::new(12.0, bounds.height - 16.0),
            color: C_INK,
            size: 12.0.into(),
            ..Text::default()
        });
        vec![frame.into_geometry()]
    }

}


pub fn canvas_widget(plan: Plan) -> Canvas<Plan, crate::Msg> {
    Canvas::new(plan).width(iced::Length::Fill).height(iced::Length::Fill)
}

/// The same plan for a view that has nothing to publish: the engine's own view
/// inside an arena. It draws identically and answers no clicks.
pub struct SilentPlan(pub Plan);

impl canvas::Program<crate::model_view::Msg> for SilentPlan {
    type State = ();

    fn draw(
        &self,
        _state: &(),
        renderer: &iced::Renderer,
        _theme: &iced::Theme,
        bounds: Rectangle,
        _cursor: mouse::Cursor,
    ) -> Vec<Geometry> {
        self.0.geometry(renderer, bounds, None)
    }
}

pub fn silent_widget(plan: Plan) -> Canvas<SilentPlan, crate::model_view::Msg> {
    Canvas::new(SilentPlan(plan))
        .width(iced::Length::Fill)
        .height(iced::Length::Fill)
}

// ------------------------------------------------------------------- icons
//
// The tab glyphs are drawn, not typed: a font glyph at 14px carries its own
// weight and shape, and the design calls for 1.25px strokes at a fixed size.

/// Which glyph a tab carries.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Glyph {
    Clock,
    Slides,
}

pub struct Icon {
    pub glyph: Glyph,
    pub colour: Color,
}

impl canvas::Program<crate::Msg> for Icon {
    type State = ();

    fn draw(
        &self,
        _state: &(),
        renderer: &iced::Renderer,
        _theme: &iced::Theme,
        bounds: Rectangle,
        _cursor: mouse::Cursor,
    ) -> Vec<Geometry> {
        let mut frame = Frame::new(renderer, bounds.size());
        let w = Stroke::default().with_color(self.colour).with_width(1.25);
        match self.glyph {
            Glyph::Clock => {
                // A 12px dial with its two hands, the frame's history mark.
                let c = Point::new(bounds.width / 2.0, bounds.height / 2.0);
                let dial = Path::circle(c, 6.0);
                frame.stroke(&dial, w);
                let hands = Path::new(|b| {
                    b.move_to(Point::new(c.x, c.y - 3.4));
                    b.line_to(c);
                    b.line_to(Point::new(c.x + 2.8, c.y + 0.6));
                });
                frame.stroke(&hands, w);
            }
            Glyph::Slides => {
                // A stack of sheets, seen at an angle: each bar slanted the same
                // way and stepped right of the one under it, so it reads as a
                // bundle of paper and not as a menu.
                for i in 0..3 {
                    let y = 3.2 + i as f32 * 3.4;
                    let x = 1.6 + i as f32 * 1.1;
                    let bar = Path::new(|b| {
                        b.move_to(Point::new(x, y + 1.7));
                        b.line_to(Point::new(x + 8.6, y - 1.7));
                    });
                    frame.stroke(&bar, w);
                }
            }
        }
        vec![frame.into_geometry()]
    }
}

pub fn icon(glyph: Glyph, colour: Color) -> Canvas<Icon, crate::Msg> {
    Canvas::new(Icon { glyph, colour })
        .width(iced::Length::Fixed(14.0))
        .height(iced::Length::Fixed(14.0))
}
