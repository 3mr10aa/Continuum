//! The four dimensions and the leader.
//!
//! A dimension is a measurement written on the sheet. It is drawn, not stored: the line, its
//! extension lines, and the number, at the annotation's rank. Nothing here writes into the
//! drawing file - these are annotations on what the page shows.
//!
//! * **Linear** - the horizontal or the vertical distance, whichever is longer.
//! * **Aligned** - the true distance along the line between the two points.
//! * **Angular** - the angle at a vertex, between the two arms.
//! * **Radius** - the radius of a circle, from its centre to a point on it.
//! * **Leader** - a line from the thing being named to the name.

use crate::core::geom::SheetShape;

/// The ink an annotation is drawn in: the same blue the reader's own dimensions use, so a
/// dimension the page draws and a dimension the file states look like the same kind of thing.
const INK: [f32; 3] = [0.60, 0.84, 0.97];
/// How tall the number is written, in millimetres of the model.
const WORD: f32 = 320.0;
/// How far a dimension's line sits off the thing it measures, unless told otherwise.
pub const OFFSET: f32 = 600.0;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum DimKind {
    Linear,
    Aligned,
    Angular,
    Radius,
    Leader,
}

impl DimKind {
    pub fn ar(self) -> &'static str {
        match self {
            DimKind::Linear => "خطي",
            DimKind::Aligned => "محاذي",
            DimKind::Angular => "زاوي",
            DimKind::Radius => "نصف قطر",
            DimKind::Leader => "سهم",
        }
    }

    pub fn needs(self) -> usize {
        match self {
            DimKind::Angular => 3,
            _ => 2,
        }
    }
}

/// A dimension being placed.
#[derive(Debug, Clone)]
pub struct Dim {
    pub kind: DimKind,
    pub a: [f32; 2],
    pub b: [f32; 2],
    /// The third point: the vertex of an angle.
    pub c: Option<[f32; 2]>,
    pub offset: f32,
}

impl Dim {
    pub fn new(kind: DimKind, a: [f32; 2], b: [f32; 2]) -> Self {
        Dim { kind, a, b, c: None, offset: OFFSET }
    }

    pub fn with_vertex(mut self, c: [f32; 2]) -> Self {
        self.c = Some(c);
        self
    }

    pub fn with_offset(mut self, offset: f32) -> Self {
        self.offset = offset;
        self
    }

    pub fn value(&self) -> Option<f32> {
        match self.kind {
            DimKind::Linear => {
                let v = (self.b[0] - self.a[0]).abs().max((self.b[1] - self.a[1]).abs());
                if v <= 0.0 { None } else { Some(v) }
            }
            DimKind::Aligned | DimKind::Radius => {
                let dx = self.b[0] - self.a[0];
                let dy = self.b[1] - self.a[1];
                let v = (dx * dx + dy * dy).sqrt();
                if v <= 0.0 { None } else { Some(v) }
            }
            DimKind::Angular => {
                let v = self.c.unwrap_or(self.b);
                let u = [self.a[0] - v[0], self.a[1] - v[1]];
                let w = [self.b[0] - v[0], self.b[1] - v[1]];
                let lu = (u[0] * u[0] + u[1] * u[1]).sqrt();
                let lw = (w[0] * w[0] + w[1] * w[1]).sqrt();
                if lu <= 1e-9 || lw <= 1e-9 {
                    return None;
                }
                let cos = ((u[0] * w[0] + u[1] * w[1]) / (lu * lw)).clamp(-1.0, 1.0);
                Some(cos.acos().to_degrees())
            }
            DimKind::Leader => None,
        }
    }

    pub fn text(&self) -> String {
        match self.kind {
            DimKind::Linear | DimKind::Aligned => self.value().map(|mm| format!("{mm:.0}")).unwrap_or_default(),
            DimKind::Angular => self.value().map(|deg| format!("{deg:.1}°")).unwrap_or_default(),
            DimKind::Radius => self.value().map(|mm| format!("R {mm:.0}")).unwrap_or_default(),
            DimKind::Leader => String::new(),
        }
    }

    pub fn shapes(&self) -> Vec<SheetShape> {
        let mut out = Vec::new();
        let line = |a: [f32; 2], b: [f32; 2], w: f32| SheetShape {
            pts: vec![a, b],
            color: INK,
            weight: w,
            closed: false,
            rank: 7,
            label: String::new(),
            height: 0.0,
            layer: String::new(),
            id: String::new(),
            space: "paper".to_string(),
        };
        let word = |at: [f32; 2], said: String| SheetShape {
            pts: vec![at],
            color: INK,
            weight: 0.0,
            closed: false,
            rank: 8,
            label: said,
            height: WORD,
            layer: String::new(),
            id: String::new(),
            space: "paper".to_string(),
        };
        match self.kind {
            DimKind::Linear | DimKind::Aligned => {
                let (a, b) = (self.a, self.b);
                let dx = b[0] - a[0];
                let dy = b[1] - a[1];
                let len = (dx * dx + dy * dy).sqrt();
                if len <= 1e-6 {
                    return out;
                }
                let dir = if self.kind == DimKind::Linear {
                    if dx.abs() >= dy.abs() { [1.0, 0.0] } else { [0.0, 1.0] }
                } else {
                    [dx / len, dy / len]
                };
                let n = [-dir[1], dir[0]];
                let off = self.offset;
                let a2 = [a[0] + n[0] * off, a[1] + n[1] * off];
                let b2 = [b[0] + n[0] * off, b[1] + n[1] * off];
                out.push(line(a, a2, 0.18));
                out.push(line(b, b2, 0.18));
                out.push(line(a2, b2, 0.35));
                let mid = [(a2[0] + b2[0]) * 0.5, (a2[1] + b2[1]) * 0.5];
                let said = self.text();
                if !said.is_empty() {
                    out.push(word([mid[0] + n[0] * WORD * 0.8, mid[1] + n[1] * WORD * 0.8], said));
                }
            }
            DimKind::Angular => {
                // An angle dimension is the two arms, an arc between them, an arrow at each end
                // of the arc, and the number outside it.
                let v = self.c.unwrap_or(self.b);
                out.push(line(v, self.a, 0.35));
                out.push(line(v, self.b, 0.35));
                let ua = [self.a[0] - v[0], self.a[1] - v[1]];
                let ub = [self.b[0] - v[0], self.b[1] - v[1]];
                let a0 = ua[1].atan2(ua[0]);
                let a1 = ub[1].atan2(ub[0]);
                let mut sweep = a1 - a0;
                while sweep > std::f32::consts::PI {
                    sweep -= std::f32::consts::TAU;
                }
                while sweep < -std::f32::consts::PI {
                    sweep += std::f32::consts::TAU;
                }
                let r = self.offset.max(WORD * 2.0);
                out.push(SheetShape {
                    pts: arc_points(v, r, a0, a0 + sweep),
                    color: INK,
                    weight: 0.35,
                    closed: false,
                    rank: 7,
                    label: String::new(),
                    height: 0.0,
                    layer: String::new(),
                    id: String::new(),
                    space: "paper".to_string(),
                });
                let end0 = [v[0] + r * a0.cos(), v[1] + r * a0.sin()];
                let end1 = [v[0] + r * (a0 + sweep).cos(), v[1] + r * (a0 + sweep).sin()];
                // The arrowhead's strokes trail back from the point they sit on, so the
                // direction handed over points OUT of the wedge: the strokes then lie inside
                // the arc, where the angle is. Pointing them the other way drew the lower
                // arrow thirty degrees below the arm, and the angle read wider than it is.
                let turn = if sweep >= 0.0 { 1.0 } else { -1.0 };
                let a_end = a0 + sweep;
                out.extend(arrowhead(end0, [a0.sin() * turn, -a0.cos() * turn], WORD * 0.9, INK));
                out.extend(arrowhead(end1, [-a_end.sin() * turn, a_end.cos() * turn], WORD * 0.9, INK));
                let said = self.text();
                if !said.is_empty() {
                    let mid = a0 + sweep * 0.5;
                    out.push(word([v[0] + r * 1.25 * mid.cos(), v[1] + r * 1.25 * mid.sin()], said));
                }
            }
            DimKind::Radius => {
                // A radius dimension is the radius line, an arc across the corner it measures,
                // an arrow on the arc, and the number on a leader outside it. The number alone
                // would be a label, not a dimension.
                let c = self.a;
                let dx = self.b[0] - c[0];
                let dy = self.b[1] - c[1];
                let r = (dx * dx + dy * dy).sqrt();
                if r <= 1e-6 {
                    return out;
                }
                let a0 = dy.atan2(dx);
                let a1 = a0 + std::f32::consts::FRAC_PI_2;
                let arc_r = r * 0.35;
                out.push(line(c, self.b, 0.35));
                out.push(SheetShape {
                    pts: arc_points(c, arc_r, a0, a1),
                    color: INK,
                    weight: 0.35,
                    closed: false,
                    rank: 7,
                    label: String::new(),
                    height: 0.0,
                    layer: String::new(),
                    id: String::new(),
                    space: "paper".to_string(),
                });
                let end = [c[0] + arc_r * a1.cos(), c[1] + arc_r * a1.sin()];
                out.extend(arrowhead(end, [-a1.sin(), a1.cos()], WORD * 0.9, INK));
                let mid = [
                    c[0] + arc_r * 1.35 * ((a0 + a1) * 0.5).cos(),
                    c[1] + arc_r * 1.35 * ((a0 + a1) * 0.5).sin(),
                ];
                let said = self.text();
                if !said.is_empty() {
                    out.push(line(end, mid, 0.18));
                    out.push(word([mid[0] + WORD * 0.4, mid[1] + WORD * 0.4], said));
                }
            }
            DimKind::Leader => {
                out.push(line(self.a, self.b, 0.35));
                let dx = self.b[0] - self.a[0];
                let dy = self.b[1] - self.a[1];
                let len = (dx * dx + dy * dy).sqrt();
                if len > 1e-6 {
                    let back = WORD * 1.4;
                    let (ux, uy) = (dx / len, dy / len);
                    let (px, py) = (-uy, ux);
                    for s in [-1.0f32, 1.0] {
                        out.push(line(
                            self.a,
                            [self.a[0] + (ux + px * s * 0.55) * back, self.a[1] + (uy + py * s * 0.55) * back],
                            0.35,
                        ));
                    }
                }
            }
        }
        out
    }
}

/// An arc as a polyline: enough segments that it reads as a curve at any zoom the page has.
fn arc_points(centre: [f32; 2], r: f32, from: f32, to: f32) -> Vec<[f32; 2]> {
    let sweep = to - from;
    let steps = ((sweep.abs() / 0.12).ceil() as usize).clamp(6, 64);
    let mut out = Vec::with_capacity(steps + 1);
    for i in 0..=steps {
        let a = from + sweep * (i as f32 / steps as f32);
        out.push([centre[0] + r * a.cos(), centre[1] + r * a.sin()]);
    }
    out
}

/// An arrowhead at `at`, pointing along `dir`: two strokes back from the point. A dimension
/// that ends in nothing is a line with a number beside it, which is not a dimension.
fn arrowhead(at: [f32; 2], dir: [f32; 2], size: f32, ink: [f32; 3]) -> Vec<SheetShape> {
    let len = (dir[0] * dir[0] + dir[1] * dir[1]).sqrt().max(1e-6);
    let (ux, uy) = (dir[0] / len, dir[1] / len);
    let (px, py) = (-uy, ux);
    let mut out = Vec::new();
    for s in [-1.0f32, 1.0] {
        out.push(SheetShape {
            pts: vec![at, [at[0] - (ux + px * s * 0.5) * size, at[1] - (uy + py * s * 0.5) * size]],
            color: ink,
            weight: 0.35,
            closed: false,
            rank: 7,
            label: String::new(),
            height: 0.0,
            layer: String::new(),
            id: String::new(),
            space: "paper".to_string(),
        });
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_linear_dimension_measures_one_axis_and_an_aligned_one_measures_the_line() {
        let a = [0.0, 0.0];
        let b = [3000.0, 4000.0];
        assert_eq!(Dim::new(DimKind::Linear, a, b).text(), "4000");
        assert_eq!(Dim::new(DimKind::Aligned, a, b).text(), "5000");
    }

    #[test]
    fn an_angular_dimension_is_measured_at_its_vertex() {
        let d = Dim::new(DimKind::Angular, [1000.0, 0.0], [0.0, 1000.0]).with_vertex([0.0, 0.0]);
        assert_eq!(d.text(), "90.0°");
    }

    #[test]
    fn a_radius_is_written_with_its_r_and_a_leader_carries_no_number() {
        assert_eq!(Dim::new(DimKind::Radius, [0.0, 0.0], [1200.0, 0.0]).text(), "R 1200");
        let leader = Dim::new(DimKind::Leader, [0.0, 0.0], [2000.0, 2000.0]);
        assert_eq!(leader.text(), "");
        assert_eq!(leader.shapes().len(), 3, "the line and the two strokes of the arrowhead");
    }

    #[test]
    fn a_radius_dimension_is_an_arc_an_arrow_and_a_leader_not_a_number_on_a_line() {
        let d = Dim::new(DimKind::Radius, [0.0, 0.0], [1200.0, 0.0]);
        let shapes = d.shapes();
        let arcs = shapes.iter().filter(|s| s.pts.len() > 3).count();
        assert_eq!(arcs, 1, "one arc, as a polyline");
        assert!(shapes.len() >= 5, "line, arc, two arrow strokes, leader, word: {}", shapes.len());
        assert!(shapes.iter().any(|s| s.label == "R 1200"));
        let arc = shapes.iter().find(|s| s.pts.len() > 3).unwrap();
        let r = (arc.pts[0][0] * arc.pts[0][0] + arc.pts[0][1] * arc.pts[0][1]).sqrt();
        assert!((r - 420.0).abs() < 1.0, "the arc is drawn at 35% of the radius: {r}");
    }

    #[test]
    fn an_angular_dimension_draws_the_arc_between_its_arms() {
        let d = Dim::new(DimKind::Angular, [1000.0, 0.0], [0.0, 1000.0]).with_vertex([0.0, 0.0]);
        let shapes = d.shapes();
        let arcs = shapes.iter().filter(|s| s.pts.len() > 3).count();
        assert_eq!(arcs, 1, "one arc between the arms");
        assert!(shapes.iter().any(|s| s.label == "90.0°"));
        let arc = shapes.iter().find(|s| s.pts.len() > 3).unwrap();
        let ang = |p: &[f32; 2]| p[1].atan2(p[0]).to_degrees();
        let swept = (ang(arc.pts.last().unwrap()) - ang(&arc.pts[0])).abs();
        assert!((swept - 90.0).abs() < 1.0, "the arc sweeps the angle itself: {swept}");
    }

    #[test]
    fn an_angles_arrowheads_sit_on_the_arc_and_inside_the_wedge_never_past_an_arm() {
        // The one way an angle dimension lies: an arrowhead that starts outside the arc makes
        // the angle read wider than it is, even by a pixel.
        let d = Dim::new(DimKind::Angular, [1000.0, 0.0], [0.0, 1000.0]).with_vertex([0.0, 0.0]);
        let shapes = d.shapes();
        let arc = shapes.iter().find(|s| s.pts.len() > 3).expect("the arc");
        let r = (arc.pts[0][0] * arc.pts[0][0] + arc.pts[0][1] * arc.pts[0][1]).sqrt();
        let ang = |p: &[f32; 2]| p[1].atan2(p[0]).to_degrees();
        let (a0, a1) = (ang(&arc.pts[0]), ang(arc.pts.last().unwrap()));
        let (lo, hi) = (a0.min(a1) - 0.01, a0.max(a1) + 0.01);
        let mut checked = 0;
        for s in shapes.iter().filter(|s| s.pts.len() == 2 && s.label.is_empty()) {
            let tip = s.pts[0];
            let back = s.pts[1];
            let tip_r = (tip[0] * tip[0] + tip[1] * tip[1]).sqrt();
            if (tip_r - r).abs() > 1.0 {
                continue; // an arm, not an arrowhead: its tip is the far point of the arm
            }
            checked += 1;
            let tip_a = ang(&tip);
            assert!(tip_a >= lo && tip_a <= hi, "an arrowhead tip is off the arc: {tip_a} not in {lo}..{hi}");
            let back_a = ang(&back);
            assert!(
                back_a >= lo - 0.5 && back_a <= hi + 0.5,
                "an arrowhead stroke points out of the wedge: {back_a} not in {lo}..{hi}"
            );
            // A stroke leans off the tangent by half its length, so it reaches a little
            // outside the arc radially. What must hold is that it is the arrowhead's own
            // length and that it stays inside the wedge, which the angle check above states.
            let dx = back[0] - tip[0];
            let dy = back[1] - tip[1];
            let stroke = (dx * dx + dy * dy).sqrt();
            assert!(
                stroke <= WORD * 1.2,
                "an arrowhead stroke is longer than an arrowhead: {stroke} vs {}",
                WORD * 1.2
            );
        }
        assert_eq!(checked, 4, "two arrowheads, two strokes each");
    }

    #[test]
    fn a_dimension_of_nothing_has_no_number() {
        let d = Dim::new(DimKind::Aligned, [10.0, 10.0], [10.0, 10.0]);
        assert_eq!(d.value(), None);
        assert!(d.shapes().is_empty());
    }

    #[test]
    fn a_linear_dimension_draws_two_extension_lines_the_dimension_line_and_its_number() {
        let d = Dim::new(DimKind::Linear, [0.0, 0.0], [6000.0, 0.0]);
        let shapes = d.shapes();
        assert_eq!(shapes.len(), 4, "two extensions, one line, one word");
        assert_eq!(shapes[3].label, "6000");
        assert_eq!(shapes[3].rank, 8);
        assert_eq!(shapes[2].pts[0][1], OFFSET);
    }
}
