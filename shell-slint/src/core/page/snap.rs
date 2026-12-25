//! The seven snaps.
//!
//! A snap is what turns a pointer into a point a drawing can use. Without them a click lands
//! where the hand was, and a wall drawn to the nearest pixel is a wall that does not meet the
//! one beside it. With them the click lands on the corner the file actually states, and the
//! page says which corner it caught.
//!
//! Two rules decide which one wins when several are in reach, and both are AutoCAD's:
//! a point object beats a corner, and a corner beats a midpoint. The order is
//! [`Snap::rank`], and it is the only tie-break here - a snap never falls back to "the
//! nearest thing", because a snap that guesses is worse than a click that lands plainly.
//!
//! The tolerance is given in millimetres by the caller, who knows the zoom: ten pixels at
//! this zoom is so many millimetres, and a snap that reaches half a screen away is not a snap.

use super::overlay::Snap;
use crate::core::geom::{PlanKind, PlanShape, SheetShape};

/// What the pointer caught.
#[derive(Debug, Clone, PartialEq)]
pub struct Caught {
    pub snap: Snap,
    /// The exact point in the model, in millimetres: not the pointer, the thing it caught.
    pub at: [f32; 2],
    /// What it caught, when it caught something with a name: the element's id, or the layer.
    pub label: String,
}

/// Which snaps are switched on. All seven by default, the way a drafting program arrives: a
/// snap that is off is one the person switched off, not one the page forgot to wire.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Modes {
    on: [bool; 7],
}

impl Default for Modes {
    fn default() -> Self {
        Modes { on: [true; 7] }
    }
}

impl Modes {
    pub fn all() -> Self {
        Modes::default()
    }

    pub fn none() -> Self {
        Modes { on: [false; 7] }
    }

    fn slot(snap: Snap) -> usize {
        Snap::ALL.iter().position(|s| *s == snap).unwrap_or(0)
    }

    pub fn is_on(&self, snap: Snap) -> bool {
        self.on[Modes::slot(snap)]
    }

    /// Switch one on or off. Returns its new state.
    pub fn toggle(&mut self, snap: Snap) -> bool {
        let i = Modes::slot(snap);
        self.on[i] = !self.on[i];
        self.on[i]
    }

    pub fn set(&mut self, snap: Snap, on: bool) {
        self.on[Modes::slot(snap)] = on;
    }

    pub fn any(&self) -> bool {
        self.on.iter().any(|x| *x)
    }

    pub fn count(&self) -> usize {
        self.on.iter().filter(|x| **x).count()
    }
}

/// One straight piece of the sheet, with what it belongs to.
#[derive(Debug, Clone)]
struct Seg {
    a: [f32; 2],
    b: [f32; 2],
    id: String,
}

/// Every straight piece the plan and the ink state. Capped: a drawing with fifty thousand
/// primitives must not make one click cost a second.
fn segments(plan: &[PlanShape], ink: &[SheetShape]) -> Vec<Seg> {
    const CAP: usize = 6000;
    let mut out: Vec<Seg> = Vec::new();
    for s in plan.iter() {
        if s.kind == PlanKind::Room || s.kind == PlanKind::Annotation {
            continue;
        }
        let n = s.points.len();
        for i in 0..n {
            if out.len() >= CAP {
                return out;
            }
            let a = s.points[i];
            let b = s.points[(i + 1) % n];
            out.push(Seg { a, b, id: s.id.clone() });
        }
    }
    for s in ink.iter() {
        if s.pts.len() < 2 {
            continue;
        }
        for w in s.pts.windows(2) {
            if out.len() >= CAP {
                return out;
            }
            out.push(Seg { a: w[0], b: w[1], id: s.layer.clone() });
        }
    }
    out
}

fn dist(a: [f32; 2], b: [f32; 2]) -> f32 {
    let dx = a[0] - b[0];
    let dy = a[1] - b[1];
    (dx * dx + dy * dy).sqrt()
}

/// Where a point projects onto a segment, clamped to the segment's own ends.
fn on_segment(p: [f32; 2], s: &Seg) -> [f32; 2] {
    let vx = s.b[0] - s.a[0];
    let vy = s.b[1] - s.a[1];
    let len2 = vx * vx + vy * vy;
    if len2 <= 1e-9 {
        return s.a;
    }
    let t = ((p[0] - s.a[0]) * vx + (p[1] - s.a[1]) * vy) / len2;
    let t = t.clamp(0.0, 1.0);
    [s.a[0] + vx * t, s.a[1] + vy * t]
}

/// Where two segments cross, when they cross at all.
fn crossing(s: &Seg, t: &Seg) -> Option<[f32; 2]> {
    let (x1, y1, x2, y2) = (s.a[0], s.a[1], s.b[0], s.b[1]);
    let (x3, y3, x4, y4) = (t.a[0], t.a[1], t.b[0], t.b[1]);
    let d = (x2 - x1) * (y4 - y3) - (y2 - y1) * (x4 - x3);
    if d.abs() < 1e-9 {
        return None;
    }
    let ua = ((x4 - x3) * (y1 - y3) - (y4 - y3) * (x1 - x3)) / d;
    let ub = ((x2 - x1) * (y1 - y3) - (y2 - y1) * (x1 - x3)) / d;
    if !(0.0..=1.0).contains(&ua) || !(0.0..=1.0).contains(&ub) {
        return None;
    }
    Some([x1 + ua * (x2 - x1), y1 + ua * (y2 - y1)])
}

/// The point the pointer caught, if it caught one.
///
/// `from` is the point a perpendicular is measured from: the last point placed. Without it
/// there is no perpendicular, and the page says so rather than inventing a foot.
pub fn resolve(
    plan: &[PlanShape],
    ink: &[SheetShape],
    at: [f32; 2],
    tol: f32,
    modes: &Modes,
    from: Option<[f32; 2]>,
) -> Option<Caught> {
    if !modes.any() || !at[0].is_finite() || !at[1].is_finite() {
        return None;
    }
    let tol = tol.max(0.0);
    let segs = segments(plan, ink);

    // A point object first: it exists to be caught.
    if modes.is_on(Snap::Node) {
        for s in ink.iter().filter(|s| s.pts.len() == 1 && s.label.is_empty()) {
            if dist(s.pts[0], at) <= tol {
                return Some(Caught { snap: Snap::Node, at: s.pts[0], label: s.layer.clone() });
            }
        }
    }

    // Corners: every end of every piece, and every vertex of a plan shape.
    if modes.is_on(Snap::End) {
        let mut best: Option<(f32, [f32; 2], String)> = None;
        for s in segs.iter() {
            for p in [s.a, s.b] {
                let d = dist(p, at);
                if d <= tol && best.as_ref().map(|b| d < b.0).unwrap_or(true) {
                    best = Some((d, p, s.id.clone()));
                }
            }
        }
        if let Some((_, p, id)) = best {
            return Some(Caught { snap: Snap::End, at: p, label: id });
        }
    }

    // Crossings, only among pieces whose boxes are near the pointer.
    if modes.is_on(Snap::Int) {
        let near: Vec<&Seg> = segs
            .iter()
            .filter(|s| {
                let lo = [s.a[0].min(s.b[0]), s.a[1].min(s.b[1])];
                let hi = [s.a[0].max(s.b[0]), s.a[1].max(s.b[1])];
                at[0] >= lo[0] - tol && at[0] <= hi[0] + tol && at[1] >= lo[1] - tol && at[1] <= hi[1] + tol
            })
            .take(64)
            .collect();
        for (i, s) in near.iter().enumerate() {
            for t in near.iter().skip(i + 1) {
                if let Some(p) = crossing(s, t) {
                    if dist(p, at) <= tol {
                        return Some(Caught { snap: Snap::Int, at: p, label: format!("{} × {}", s.id, t.id) });
                    }
                }
            }
        }
    }

    // Midpoints.
    if modes.is_on(Snap::Mid) {
        let mut best: Option<(f32, [f32; 2], String)> = None;
        for s in segs.iter() {
            let m = [(s.a[0] + s.b[0]) * 0.5, (s.a[1] + s.b[1]) * 0.5];
            let d = dist(m, at);
            if d <= tol && best.as_ref().map(|b| d < b.0).unwrap_or(true) {
                best = Some((d, m, s.id.clone()));
            }
        }
        if let Some((_, p, id)) = best {
            return Some(Caught { snap: Snap::Mid, at: p, label: id });
        }
    }

    // A column's centre: the middle of the rectangle the plan draws for it.
    if modes.is_on(Snap::Cen) {
        for s in plan.iter().filter(|s| s.kind == PlanKind::Column && !s.points.is_empty()) {
            let n = s.points.len() as f32;
            let c = [
                s.points.iter().map(|p| p[0]).sum::<f32>() / n,
                s.points.iter().map(|p| p[1]).sum::<f32>() / n,
            ];
            if dist(c, at) <= tol {
                return Some(Caught { snap: Snap::Cen, at: c, label: s.id.clone() });
            }
        }
    }

    // The foot of a perpendicular from the last point placed.
    if modes.is_on(Snap::Perp) {
        if let Some(from) = from {
            let mut best: Option<(f32, [f32; 2], String)> = None;
            for s in segs.iter() {
                let f = on_segment(from, s);
                let d = dist(f, at);
                if d <= tol && best.as_ref().map(|b| d < b.0).unwrap_or(true) {
                    best = Some((d, f, s.id.clone()));
                }
            }
            if let Some((_, p, id)) = best {
                return Some(Caught { snap: Snap::Perp, at: p, label: id });
            }
        }
    }

    // The nearest point on the nearest piece.
    if modes.is_on(Snap::Near) {
        let mut best: Option<(f32, [f32; 2], String)> = None;
        for s in segs.iter() {
            let f = on_segment(at, s);
            let d = dist(f, at);
            if d <= tol && best.as_ref().map(|b| d < b.0).unwrap_or(true) {
                best = Some((d, f, s.id.clone()));
            }
        }
        if let Some((_, p, id)) = best {
            return Some(Caught { snap: Snap::Near, at: p, label: id });
        }
    }

    None
}

#[cfg(test)]
mod tests {
    use super::*;

    fn wall(id: &str, a: [f32; 2], b: [f32; 2]) -> PlanShape {
        PlanShape {
            kind: PlanKind::Wall,
            points: vec![a, b, [b[0], b[1] + 200.0], [a[0], a[1] + 200.0]],
            id: id.to_string(),
            label: String::new(),
            step: 0.0,
            closed: true,
        }
    }

    fn column(id: &str, c: [f32; 2]) -> PlanShape {
        PlanShape {
            kind: PlanKind::Column,
            points: vec![
                [c[0] - 200.0, c[1] - 200.0],
                [c[0] + 200.0, c[1] - 200.0],
                [c[0] + 200.0, c[1] + 200.0],
                [c[0] - 200.0, c[1] + 200.0],
            ],
            id: id.to_string(),
            label: String::new(),
            step: 0.0,
            closed: true,
        }
    }

    fn mark(at: [f32; 2]) -> SheetShape {
        SheetShape {
            pts: vec![at],
            color: [0.5, 0.5, 0.5],
            weight: 0.0,
            closed: false,
            rank: 3,
            label: String::new(),
            height: 0.0,
            layer: "A-MARK".to_string(),
            id: String::new(),
            space: "page".to_string(),
        }
    }

    fn sheet() -> (Vec<PlanShape>, Vec<SheetShape>) {
        (vec![wall("W-1", [0.0, 0.0], [6000.0, 0.0]), column("C-1", [3000.0, 4000.0])], vec![])
    }

    #[test]
    fn a_corner_is_caught_exactly_not_nearly() {
        let (plan, ink) = sheet();
        let caught = resolve(&plan, &ink, [6012.0, 4.0], 20.0, &Modes::all(), None).expect("caught");
        assert_eq!(caught.snap, Snap::End);
        assert_eq!(caught.at, [6000.0, 0.0]);
        assert_eq!(caught.label, "W-1");
    }

    #[test]
    fn nothing_within_reach_is_nothing_caught() {
        let (plan, ink) = sheet();
        assert!(resolve(&plan, &ink, [6012.0, 400.0], 20.0, &Modes::all(), None).is_none());
    }

    #[test]
    fn a_point_object_beats_a_corner_and_a_corner_beats_a_midpoint() {
        let (plan, mut ink) = sheet();
        // A mark sitting on the wall's corner: the node wins.
        ink.push(mark([6000.0, 0.0]));
        let caught = resolve(&plan, &ink, [5995.0, 3.0], 30.0, &Modes::all(), None).expect("caught");
        assert_eq!(caught.snap, Snap::Node);
        // Take the mark away and the same click is the corner, not the midpoint of the wall.
        let (plan2, ink2) = sheet();
        let caught = resolve(&plan2, &ink2, [10.0, 5.0], 60.0, &Modes::all(), None).expect("caught");
        assert_eq!(caught.snap, Snap::End);
        // The midpoint is caught only when no corner is in reach.
        let caught = resolve(&plan2, &ink2, [3000.0, 4.0], 30.0, &Modes::all(), None).expect("caught");
        assert_eq!(caught.snap, Snap::Mid);
        assert_eq!(caught.at, [3000.0, 0.0]);
    }

    #[test]
    fn a_mode_switched_off_is_never_caught() {
        let (plan, ink) = sheet();
        // One mode on, and only that one can answer.
        let mut modes = Modes::none();
        modes.set(Snap::Near, true);
        let caught = resolve(&plan, &ink, [6000.0, 2.0], 30.0, &modes, None).expect("near catches it");
        assert_eq!(caught.snap, Snap::Near);
        assert_eq!(caught.at, [6000.0, 2.0], "the nearest point on the wall, not its corner");
        // Switch that one off and the same click catches nothing: a mode that is off is off,
        // it never falls through to the next one.
        modes.set(Snap::Near, false);
        assert!(
            resolve(&plan, &ink, [6000.0, 2.0], 30.0, &modes, None).is_none(),
            "with every mode off a click lands where it lands"
        );
        assert_eq!(Modes::none().count(), 0);
        assert_eq!(Modes::all().count(), 7);
    }

    #[test]
    fn a_centre_is_the_middle_of_the_column_and_a_perpendicular_needs_a_point_to_measure_from() {
        let (plan, ink) = sheet();
        let caught = resolve(&plan, &ink, [3005.0, 3995.0], 40.0, &Modes::all(), None).expect("caught");
        assert_eq!(caught.snap, Snap::Cen);
        assert_eq!(caught.at, [3000.0, 4000.0]);

        // Perpendicular from a point above the wall: the foot is at x = 2000, and no other
        // mode is in reach of it.
        let mut modes = Modes::none();
        modes.set(Snap::Perp, true);
        let from = [2000.0, 3000.0];
        let caught = resolve(&plan, &ink, [2004.0, 6.0], 30.0, &modes, Some(from)).expect("caught");
        assert_eq!(caught.snap, Snap::Perp);
        // The foot is measured from the point placed, not from the pointer: (2000, 3000)
        // dropped onto the wall is (2000, 0), however far the pointer wandered.
        assert_eq!(caught.at, [2000.0, 0.0]);
        assert!(resolve(&plan, &ink, [2004.0, 6.0], 30.0, &modes, None).is_none(), "no point to measure from");
    }

    #[test]
    fn two_pieces_that_cross_are_caught_where_they_cross() {
        let plan = vec![
            wall("W-1", [0.0, 0.0], [6000.0, 0.0]),
            PlanShape {
                kind: PlanKind::Beam,
                points: vec![[2000.0, -1000.0], [2000.0, 1000.0]],
                id: "B-1".to_string(),
                label: String::new(),
                step: 0.0,
                closed: false,
            },
        ];
        let mut modes = Modes::none();
        modes.set(Snap::Int, true);
        let caught = resolve(&plan, &[], [2003.0, 4.0], 25.0, &modes, None).expect("caught");
        assert_eq!(caught.snap, Snap::Int);
        assert!((caught.at[0] - 2000.0).abs() < 0.01);
        assert!((caught.at[1] - 0.0).abs() < 0.01);
    }
}
