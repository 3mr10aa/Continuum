//! The five drawing aids: grid, axes, levels, hatch, units.
//!
//! An aid is ink the page adds to help read the sheet, and every one of them is the page's:
//! a grid is not in the drawing file, and a hatch the page draws is not a hatch the file
//! states. They sit under the drawing in the stack, and they can be switched off.
//!
//! The units aid is the odd one out: it changes what the page says, not what it draws.

use crate::core::geom::SheetShape;

const AID: [f32; 3] = [0.30, 0.34, 0.42];
const AXIS: [f32; 3] = [0.95, 0.45, 0.45];
const HATCH: [f32; 3] = [0.55, 0.62, 0.72];

/// The aids, as the person has them switched.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Aids {
    pub grid: bool,
    pub axes: bool,
    pub levels: bool,
    pub hatch: bool,
    /// Metres in everything the page prints. Off is millimetres, which is what the model is in.
    pub units_m: bool,
}

impl Default for Aids {
    fn default() -> Self {
        Aids { grid: false, axes: false, levels: false, hatch: false, units_m: false }
    }
}

impl Aids {
    pub fn any_ink(&self) -> bool {
        self.grid || self.axes || self.levels || self.hatch
    }

    pub fn units_line(&self) -> String {
        if self.units_m {
            "الوحدات: متر".to_string()
        } else {
            "الوحدات: ملليمتر".to_string()
        }
    }
}

fn line(a: [f32; 2], b: [f32; 2], colour: [f32; 3], weight: f32, rank: u8) -> SheetShape {
    SheetShape {
        pts: vec![a, b],
        color: colour,
        weight,
        closed: false,
        rank,
        label: String::new(),
        height: 0.0,
        layer: String::new(),
        id: String::new(),
        space: "paper".to_string(),
    }
}

/// A grid over the box at the spacing given. Capped: a grid of ten thousand lines is a grey
/// page, not a grid.
pub fn grid(min: [f32; 2], max: [f32; 2], step: f32) -> Vec<SheetShape> {
    const CAP: usize = 400;
    let step = if step.is_finite() && step >= 1.0 { step } else { 1000.0 };
    let mut out = Vec::new();
    let mut x = (min[0] / step).floor() * step;
    while x <= max[0] && out.len() < CAP {
        out.push(line([x, min[1]], [x, max[1]], AID, 0.12, 3));
        x += step;
    }
    let mut y = (min[1] / step).floor() * step;
    while y <= max[1] && out.len() < CAP {
        out.push(line([min[0], y], [max[0], y], AID, 0.12, 3));
        y += step;
    }
    out
}

/// The two axes through the model's own origin, run out to the box.
pub fn axes(min: [f32; 2], max: [f32; 2]) -> Vec<SheetShape> {
    vec![
        line([0.0, min[1]], [0.0, max[1]], AXIS, 0.30, 4),
        line([min[0], 0.0], [max[0], 0.0], AXIS, 0.30, 4),
    ]
}

/// One tick and one word per level, down the left edge of the box.
pub fn levels(min: [f32; 2], max: [f32; 2], levels: &[(String, f32)]) -> Vec<SheetShape> {
    let mut out = Vec::new();
    let x = min[0] - (max[0] - min[0]).abs() * 0.04;
    let step = ((max[1] - min[1]).abs() / (levels.len().max(1) as f32 + 1.0)).max(200.0);
    let mut y = min[1];
    for (name, elevation) in levels {
        out.push(line([x - 400.0, y], [x + 400.0, y], AXIS, 0.30, 4));
        let said = if name.trim().is_empty() {
            format!("{:.2}", elevation / 1000.0)
        } else {
            format!("{name} · {:.2}", elevation / 1000.0)
        };
        out.push(SheetShape {
            pts: vec![[x, y + step * 0.15]],
            color: AXIS,
            weight: 0.0,
            closed: false,
            rank: 8,
            label: said,
            height: 320.0,
            layer: String::new(),
            id: String::new(),
            space: "paper".to_string(),
        });
        y += step;
    }
    out
}

/// A hatch inside a closed polygon: parallel lines at forty-five degrees, clipped to it. The
/// standard scanline, which is what a drafter means by a hatch - fill the shape with lines,
/// do not paint it solid.
pub fn hatch(poly: &[[f32; 2]], step: f32) -> Vec<SheetShape> {
    if poly.len() < 3 {
        return Vec::new();
    }
    let step = if step.is_finite() && step >= 10.0 { step } else { 200.0 };
    let mut lo = [f32::INFINITY, f32::INFINITY];
    let mut hi = [f32::NEG_INFINITY, f32::NEG_INFINITY];
    for p in poly {
        lo[0] = lo[0].min(p[0]);
        lo[1] = lo[1].min(p[1]);
        hi[0] = hi[0].max(p[0]);
        hi[1] = hi[1].max(p[1]);
    }
    if !lo[0].is_finite() || !hi[0].is_finite() {
        return Vec::new();
    }
    let c0 = lo[0] - hi[1];
    let c1 = hi[0] - lo[1];
    let span = (c1 - c0).abs();
    if !span.is_finite() || span <= 0.0 {
        return Vec::new();
    }
    let count = ((span / step).ceil() as usize).min(600);
    let mut out = Vec::new();
    let mut c = c0;
    for _ in 0..count {
        let mut hits: Vec<[f32; 2]> = Vec::new();
        let n = poly.len();
        for i in 0..n {
            let a = poly[i];
            let b = poly[(i + 1) % n];
            let d1 = a[0] - a[1] - c;
            let d2 = b[0] - b[1] - c;
            if (d1 > 0.0) == (d2 > 0.0) {
                continue;
            }
            let t = d1 / (d1 - d2);
            hits.push([a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t]);
        }
        hits.sort_by(|p, q| p[0].partial_cmp(&q[0]).unwrap_or(std::cmp::Ordering::Equal));
        for pair in hits.chunks_exact(2) {
            out.push(line(pair[0], pair[1], HATCH, 0.15, 1));
        }
        c += step;
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    fn square() -> Vec<[f32; 2]> {
        vec![[0.0, 0.0], [6000.0, 0.0], [6000.0, 4000.0], [0.0, 4000.0]]
    }

    #[test]
    fn a_grid_covers_the_box_at_its_spacing_and_stops_at_the_cap() {
        let g = grid([0.0, 0.0], [5000.0, 3000.0], 1000.0);
        assert_eq!(g.len(), 10, "six vertical lines and four horizontal ones");
        assert!(g.iter().all(|s| s.rank == 3));
        let huge = grid([0.0, 0.0], [1_000_000.0, 1_000_000.0], 100.0);
        assert!(huge.len() <= 400, "a grid is never a grey page");
    }

    #[test]
    fn the_axes_are_the_two_lines_through_the_origin() {
        let a = axes([-1000.0, -2000.0], [7000.0, 5000.0]);
        assert_eq!(a.len(), 2);
        assert_eq!(a[0].pts[0][0], 0.0);
        assert_eq!(a[1].pts[0][1], 0.0);
        assert!(a.iter().all(|s| s.rank == 4));
    }

    #[test]
    fn every_level_gets_a_tick_and_a_word_with_its_elevation() {
        let l = levels(
            [0.0, 0.0],
            [6000.0, 4000.0],
            &[("الأرضي".to_string(), 0.0), ("الأول".to_string(), 3200.0)],
        );
        assert_eq!(l.len(), 4, "a tick and a word per level");
        assert!(l[1].label.contains("الأرضي"));
        assert!(l[3].label.contains("3.20"), "{}", l[3].label);
    }

    #[test]
    fn a_hatch_fills_a_square_with_lines_and_nothing_outside_it() {
        let h = hatch(&square(), 200.0);
        assert!(!h.is_empty(), "a square gets a hatch");
        for s in &h {
            for p in &s.pts {
                assert!(
                    p[0] >= -1.0 && p[0] <= 6001.0 && p[1] >= -1.0 && p[1] <= 4001.0,
                    "a hatch line left the polygon: {p:?}"
                );
            }
        }
        assert!(h.iter().all(|s| s.rank == 1), "a hatch sits above the covering and under the drawing");
        assert!(hatch(&[[0.0, 0.0], [1.0, 0.0]], 200.0).is_empty(), "a line is not an area");
    }

    #[test]
    fn an_l_shaped_polygon_is_hatched_in_its_own_shape_and_not_in_its_box() {
        // An L: the top-right quarter is not part of it. A hatch that filled the bounding box
        // would draw lines there, and that is the difference between a hatch and a fill.
        let l = vec![
            [0.0, 0.0],
            [6000.0, 0.0],
            [6000.0, 2000.0],
            [2000.0, 2000.0],
            [2000.0, 6000.0],
            [0.0, 6000.0],
        ];
        let h = hatch(&l, 200.0);
        assert!(!h.is_empty());
        for s in &h {
            for p in &s.pts {
                let in_notch = p[0] > 2100.0 && p[1] > 2100.0;
                assert!(!in_notch, "a hatch line fell in the notch: {p:?}");
            }
        }
        // What is drawn is the L's ink, not the box's: the same spacing over the box would
        // lay down more line than the L can hold.
        let total = |v: &[SheetShape]| -> f32 {
            v.iter()
                .map(|s| {
                    let (a, b) = (s.pts[0], s.pts[1]);
                    ((b[0] - a[0]).powi(2) + (b[1] - a[1]).powi(2)).sqrt()
                })
                .sum()
        };
        let box_poly = vec![[0.0, 0.0], [6000.0, 0.0], [6000.0, 6000.0], [0.0, 6000.0]];
        let box_len = total(&hatch(&box_poly, 200.0));
        let l_len = total(&h);
        assert!(
            l_len < box_len * 0.92,
            "the L holds less ink than its box: {l_len:.0} vs {box_len:.0}"
        );
    }

    #[test]
    fn the_units_aid_changes_what_the_page_says_not_what_it_draws() {
        let mut a = Aids::default();
        assert!(!a.any_ink());
        assert_eq!(a.units_line(), "الوحدات: ملليمتر");
        a.units_m = true;
        assert_eq!(a.units_line(), "الوحدات: متر");
        assert!(!a.any_ink(), "a unit is not ink");
    }
}
