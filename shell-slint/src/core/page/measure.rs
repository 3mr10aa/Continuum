//! The three measures, and the machine that collects their points.
//!
//! A measure is a question asked with the pointer: how far, at what angle, how much area.
//! Each one is answered from the points the person placed, never from the drawing's own
//! claims - that is what makes a measurement worth taking. The machine collects the points
//! and says what it is still waiting for, so a half-finished measure is a sentence on the
//! page rather than a silent mode.
//!
//! Units: the model is in millimetres, so a distance is millimetres and an area is square
//! millimetres turned into square metres. Both are printed with the unit they are in.

use crate::core::geom::{polygon_area, SheetShape};

/// Which measure is being taken.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    Distance,
    Angle,
    Area,
}

impl Kind {
    pub fn ar(self) -> &'static str {
        match self {
            Kind::Distance => "مسافة",
            Kind::Angle => "زاوية",
            Kind::Area => "مساحة",
        }
    }

    /// How many points the measure needs. A distance is two, an angle is three (the vertex is
    /// the second), and an area is a closed run of at least three.
    pub fn needs(self) -> usize {
        match self {
            Kind::Distance => 2,
            Kind::Angle => 3,
            Kind::Area => 3,
        }
    }
}

/// What a finished measure says.
#[derive(Debug, Clone, PartialEq)]
pub enum Measured {
    /// Millimetres.
    Distance(f32),
    /// Degrees, 0 to 180.
    Angle(f32),
    /// Square millimetres, as measured.
    Area(f32),
}

impl Measured {
    /// The line the page prints. A distance carries both units a drafter reads it in; an area
    /// is always square metres, because a square millimetre is never what anyone wanted.
    pub fn line(&self) -> String {
        match self {
            Measured::Distance(mm) => format!("{mm:.0} مم · {:.3} م", mm / 1000.0),
            Measured::Angle(deg) => format!("{deg:.1}°"),
            Measured::Area(mm2) => format!("{:.2} م²", mm2 / 1_000_000.0),
        }
    }
}

/// A measure being taken.
#[derive(Debug, Clone)]
pub struct Measure {
    kind: Kind,
    points: Vec<[f32; 2]>,
}

impl Measure {
    pub fn start(kind: Kind) -> Self {
        Measure { kind, points: Vec::new() }
    }

    pub fn kind(&self) -> Kind {
        self.kind
    }

    pub fn points(&self) -> &[[f32; 2]] {
        &self.points
    }

    /// Place a point. Returns the answer when the measure is finished, and nothing while it
    /// is still collecting. An area keeps collecting past its third point, so it answers only
    /// when asked through `result`.
    pub fn push(&mut self, p: [f32; 2]) -> Option<Measured> {
        if !p[0].is_finite() || !p[1].is_finite() {
            return None;
        }
        self.points.push(p);
        if self.points.len() >= self.kind.needs() && self.kind != Kind::Area {
            return self.result();
        }
        None
    }

    pub fn is_complete(&self) -> bool {
        self.points.len() >= self.kind.needs()
    }

    /// What the page says while the machine is open.
    pub fn waiting_for(&self) -> &'static str {
        match self.kind {
            Kind::Distance => {
                if self.points.is_empty() {
                    "النقطة الأولى"
                } else {
                    "النقطة التانية"
                }
            }
            Kind::Angle => match self.points.len() {
                0 => "النقطة الأولى",
                1 => "رأس الزاوية",
                _ => "النقطة التالتة",
            },
            Kind::Area => match self.points.len() {
                0 => "النقطة الأولى",
                1 => "النقطة التانية",
                2 => "النقطة التالتة",
                _ => "نقطة زيادة، أو Enter للقفل",
            },
        }
    }

    /// The answer, when there are enough points for one.
    pub fn result(&self) -> Option<Measured> {
        if !self.is_complete() {
            return None;
        }
        match self.kind {
            Kind::Distance => {
                let (a, b) = (self.points[0], self.points[1]);
                let dx = b[0] - a[0];
                let dy = b[1] - a[1];
                Some(Measured::Distance((dx * dx + dy * dy).sqrt()))
            }
            Kind::Angle => {
                let (a, v, b) = (self.points[0], self.points[1], self.points[2]);
                let u = [a[0] - v[0], a[1] - v[1]];
                let w = [b[0] - v[0], b[1] - v[1]];
                let lu = (u[0] * u[0] + u[1] * u[1]).sqrt();
                let lw = (w[0] * w[0] + w[1] * w[1]).sqrt();
                if lu <= 1e-9 || lw <= 1e-9 {
                    return None;
                }
                let cos = ((u[0] * w[0] + u[1] * w[1]) / (lu * lw)).clamp(-1.0, 1.0);
                Some(Measured::Angle(cos.acos().to_degrees()))
            }
            Kind::Area => Some(Measured::Area(polygon_area(&self.points))),
        }
    }

    /// The shapes the page draws while the measure is open: the points placed and the line
    /// between them. Drawn on the overlay, taken away by the first Escape.
    pub fn shapes(&self) -> Vec<SheetShape> {
        let mut out = Vec::new();
        if self.points.len() >= 2 {
            out.push(SheetShape {
                pts: self.points.clone(),
                color: [0.35, 0.85, 1.0],
                weight: 1.2,
                closed: self.kind == Kind::Area && self.points.len() >= 3,
                rank: 8,
                label: String::new(),
                height: 0.0,
                layer: String::new(),
                id: String::new(),
                space: "paper".to_string(),
            });
        }
        for p in &self.points {
            out.push(SheetShape {
                pts: vec![*p],
                color: [0.35, 0.85, 1.0],
                weight: 0.0,
                closed: false,
                rank: 8,
                label: String::new(),
                height: 0.0,
                layer: String::new(),
                id: String::new(),
                space: "paper".to_string(),
            });
        }
        out
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_distance_is_the_three_four_five_triangle() {
        let mut m = Measure::start(Kind::Distance);
        assert!(m.push([0.0, 0.0]).is_none());
        let done = m.push([3000.0, 4000.0]).expect("finished");
        assert_eq!(done, Measured::Distance(5000.0));
        assert_eq!(done.line(), "5000 مم · 5.000 م");
    }

    #[test]
    fn an_angle_is_measured_at_the_second_point() {
        let mut m = Measure::start(Kind::Angle);
        m.push([1000.0, 0.0]);
        m.push([0.0, 0.0]);
        let done = m.push([0.0, 1000.0]).expect("finished");
        match done {
            Measured::Angle(d) => assert!((d - 90.0).abs() < 0.01, "{d}"),
            other => panic!("{other:?}"),
        }
    }

    #[test]
    fn an_area_is_the_polygon_the_points_close() {
        let mut m = Measure::start(Kind::Area);
        for p in [[0.0, 0.0], [6000.0, 0.0], [6000.0, 1000.0], [0.0, 1000.0]] {
            assert!(m.push(p).is_none(), "an area keeps collecting");
        }
        assert!(m.is_complete());
        let done = m.result().expect("an answer");
        assert_eq!(done, Measured::Area(6_000_000.0));
        assert_eq!(done.line(), "6.00 م²");
    }

    #[test]
    fn the_machine_says_what_it_is_waiting_for_at_every_step() {
        let mut m = Measure::start(Kind::Distance);
        assert_eq!(m.waiting_for(), "النقطة الأولى");
        m.push([0.0, 0.0]);
        assert_eq!(m.waiting_for(), "النقطة التانية");
        let mut a = Measure::start(Kind::Angle);
        a.push([1.0, 0.0]);
        assert_eq!(a.waiting_for(), "رأس الزاوية");
        a.push([0.0, 0.0]);
        assert_eq!(a.waiting_for(), "النقطة التالتة");
    }

    #[test]
    fn a_measure_that_is_not_finished_has_no_answer() {
        let mut m = Measure::start(Kind::Distance);
        m.push([0.0, 0.0]);
        assert_eq!(m.result(), None);
        assert!(!m.is_complete());
        let mut z = Measure::start(Kind::Angle);
        z.push([0.0, 0.0]);
        z.push([0.0, 0.0]);
        z.push([10.0, 0.0]);
        assert_eq!(z.result(), None, "a zero-length arm has no angle");
    }

    #[test]
    fn the_open_measure_draws_its_points_and_the_line_between_them() {
        let mut m = Measure::start(Kind::Distance);
        assert_eq!(m.shapes().len(), 0);
        m.push([0.0, 0.0]);
        assert_eq!(m.shapes().len(), 1);
        m.push([1000.0, 0.0]);
        let shapes = m.shapes();
        assert_eq!(shapes.len(), 3, "one line and two points");
        assert_eq!(shapes[0].pts.len(), 2);
    }
}
