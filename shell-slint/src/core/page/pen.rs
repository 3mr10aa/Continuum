//! The pen: the width a stroke is drawn at, and how much ink it puts down.
//!
//! Two rules, both the user's, and both about never drawing a drawing the file does not have:
//!
//! * A pen never drops below one pixel. A stroke that measures 0.59 px is drawn one pixel wide
//!   at 59% density - not dropped, and not thickened until it is a stroke the file never had.
//! * The weight the file states is the width. The role's floor in the renderer is for a stroke
//!   that states no weight at all. A floor that overrules the file is an invented thickness.
//!
//! The switch is not shipped yet: it is declared, and it is off. `HONOUR_STATED_WEIGHTS` is the
//! name the switch will flip, and the palette carries it as a declared row with its own reason.
//!
//! Density needs no change in the renderer. The paper is one colour and the page knows it, so a
//! stroke drawn at full alpha in a colour mixed that far towards the paper is the same pixel as
//! the same stroke drawn at that alpha - and the renderer's own alpha stays per rank.

use crate::core::geom::SheetShape;

/// The page's paper, as the composite draws it.
pub const PAPER: [f32; 3] = [0.9686, 0.9765, 0.9882];

/// The switch: whether the width a file states is the width it is drawn at. Off, the way a
/// drawing program opens - a screen at a sheet's scale cannot show a quarter-millimetre pen.
/// Declared and not yet shipped. Its place is the header of the عرض section, beside the other
/// switches of that section, and it is not a row of the eighty-two: those commands act on the
/// drawing, and this one changes how the drawing is shown. The table stays eighty-two.
pub const HONOUR_STATED_WEIGHTS: bool = false;

/// The least ink a stroke puts down. A stroke that measures a fiftieth of a pixel is still a
/// stroke the file has, and drawing it at two per cent is drawing nothing: at a readable floor
/// it is faint and present, which is what a fine pen looks like on paper.
pub const MIN_DENSITY: f32 = 0.4;

/// Past this a stated width is a broken file, not a pen. A hundred millimetres is ten
/// centimetres of ink on a sheet: it is ignored, and the count of ignored strokes is reported
/// rather than swallowed.
pub const ABSURD_MM: f32 = 100.0;

/// One logical pixel, in the renderer's unit: it reads a stroke's weight as twice its width in
/// pixels (`stated = weight * 0.5`), and then multiplies by the supersample factor itself.
const ONE_PX: f32 = 2.0;

/// What a frame's ink looks like once the pen has decided it.
pub struct Pen {
    pub ink: Vec<SheetShape>,
    /// Strokes whose stated width was past `ABSURD_MM` and were drawn at the role's floor.
    pub absurd: usize,
    /// Strokes that measured under a pixel and were drawn one pixel wide, lighter.
    pub sub_pixel: usize,
}

/// The scale a frame is drawn at, from the same numbers the renderer uses: the fitted extent,
/// the margin a sheet gets, and the zoom on top of it. Kept here so the pen and the frame
/// cannot disagree about how many pixels a millimetre is.
pub fn px_per_mm(w: f32, h: f32, extents: [f32; 2], span: f32, zoom: f32) -> f32 {
    const SHEET_MARGIN: f32 = 0.99;
    let base = if extents[0] > 0.0 && extents[1] > 0.0 {
        (w * SHEET_MARGIN / extents[0].max(1.0)).min(h * SHEET_MARGIN / extents[1].max(1.0))
    } else {
        w.min(h) * 0.78 / span.max(1.0)
    };
    base * zoom
}

fn mix(paper: [f32; 3], ink: [f32; 3], c: f32) -> [f32; 3] {
    let c = c.clamp(0.0, 1.0);
    [
        paper[0] + (ink[0] - paper[0]) * c,
        paper[1] + (ink[1] - paper[1]) * c,
        paper[2] + (ink[2] - paper[2]) * c,
    ]
}

/// Hand the pen every stroke of a frame, at the frame's own scale.
pub fn pen(ink: &[SheetShape], px_per_mm: f32, paper: [f32; 3], honour: bool) -> Pen {
    let mut out = Vec::with_capacity(ink.len());
    let mut absurd = 0usize;
    let mut sub_pixel = 0usize;
    if !honour {
        // The drawing program's default: every stroke at its role's floor. The file's weight is
        // kept where it is - the page still knows it - but it is not what draws the line.
        return Pen { ink: ink.to_vec(), absurd: 0, sub_pixel: 0 };
    }
    for s in ink {
        let mut t = s.clone();
        if t.pts.len() < 2 || t.weight <= 0.0 {
            // A word, or a stroke that states no width: the renderer's role floor draws it.
            out.push(t);
            continue;
        }
        if t.weight > ABSURD_MM {
            absurd += 1;
            t.weight = 0.0;
            out.push(t);
            continue;
        }
        let px = t.weight * px_per_mm;
        if px < 1.0 {
            sub_pixel += 1;
            t.weight = ONE_PX;
            t.color = mix(paper, s.color, px.max(MIN_DENSITY));
        } else {
            t.weight = px * ONE_PX;
        }
        out.push(t);
    }
    Pen { ink: out, absurd, sub_pixel }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn stroke(mm: f32) -> SheetShape {
        SheetShape {
            pts: vec![[0.0, 0.0], [10.0, 0.0]],
            color: [0.16, 0.16, 0.16],
            weight: mm,
            closed: false,
            rank: 5,
            layer: String::new(),
            id: String::new(),
            space: "paper".to_string(),
            label: String::new(),
            height: 0.0,
        }
    }

    fn light(c: [f32; 3]) -> f32 {
        // How far the colour is from the paper: 0 is invisible, 1 is the ink's own colour.
        let paper = PAPER;
        ((paper[0] - c[0]) / (paper[0] - 0.16)).max(0.0)
    }

    #[test]
    fn a_sub_pixel_stroke_is_one_pixel_wide_and_lighter() {
        // 0.25 mm on a sheet at 2.36 px/mm is 0.59 px: the number that started this.
        let p = pen(&[stroke(0.25)], 2.35681, PAPER, true);
        assert_eq!(p.sub_pixel, 1);
        assert!((p.ink[0].weight - ONE_PX).abs() < 1e-6, "one pixel wide, not 2.8");
        let d = light(p.ink[0].color);
        assert!((d - 0.59).abs() < 0.02, "density is the coverage, got {d}");
    }

    #[test]
    fn a_stated_weight_is_the_width_the_file_states() {
        let p = pen(&[stroke(5.0)], 2.35681, PAPER, true);
        let px = 5.0 * 2.35681;
        assert!((p.ink[0].weight - px * ONE_PX).abs() < 1e-3, "5 mm is {px} px, not a clamped 3");
        assert!((light(p.ink[0].color) - 1.0).abs() < 1e-6, "a thick stroke is solid");
    }

    #[test]
    fn a_stroke_that_states_no_weight_keeps_the_role_floor() {
        let p = pen(&[stroke(0.0)], 2.35681, PAPER, true);
        assert_eq!(p.ink[0].weight, 0.0, "the renderer's floor is left to the renderer");
        assert_eq!(p.sub_pixel, 0);
    }

    #[test]
    fn an_absurd_weight_is_counted_not_drawn() {
        let p = pen(&[stroke(500.0), stroke(0.25)], 2.35681, PAPER, true);
        assert_eq!(p.absurd, 1, "a 500 mm stroke is a broken file, and it is reported");
        assert_eq!(p.ink[0].weight, 0.0);
        assert_eq!(p.sub_pixel, 1);
    }

    #[test]
    fn density_is_the_ratio_not_the_width() {
        // Two strokes the same width in pixels, one covering half its pixel: same width,
        // different darkness. This is the test that fails if the pen thickens instead of fades.
        let a = pen(&[stroke(0.5 / 2.35681)], 2.35681, PAPER, true);
        let b = pen(&[stroke(2.0 / 2.35681)], 2.35681, PAPER, true);
        assert!((a.ink[0].weight - ONE_PX).abs() < 1e-6);
        assert!((b.ink[0].weight - 2.0 * ONE_PX).abs() < 1e-6);
        assert!(light(a.ink[0].color) < light(b.ink[0].color) - 0.4);
    }

    #[test]
    fn the_same_stroke_in_the_two_modes_differs_by_measurement() {
        // One stroke, one file: off it is the role's floor and solid, on it is the file's own
        // width at its coverage. This is the pair the switch exists for.
        let off = pen(&[stroke(0.25)], 2.35681, PAPER, false);
        let on = pen(&[stroke(0.25)], 2.35681, PAPER, true);
        assert_eq!(off.ink[0].weight, 0.25, "off, the weight is left to the renderer's floor");
        assert!((light(off.ink[0].color) - 1.0).abs() < 1e-6, "off, the stroke is solid");
        assert!((on.ink[0].weight - ONE_PX).abs() < 1e-6, "on, it is one pixel wide");
        assert!((light(on.ink[0].color) - 0.59).abs() < 0.02, "on, it is 59 per cent ink");
    }

    #[test]
    fn a_fine_pen_is_faint_and_present_not_invisible() {
        // 0.01 mm on a twelve metre sheet: 0.0008 px. Below the floor it would be nothing.
        let p = pen(&[stroke(0.01)], 0.07875, PAPER, true);
        assert!((p.ink[0].weight - ONE_PX).abs() < 1e-6);
        let d = light(p.ink[0].color);
        assert!((d - MIN_DENSITY).abs() < 1e-6, "the floor is what keeps it visible, got {d}");
    }

    #[test]
    fn zero_point_zero_one_millimetres_and_five_millimetres_are_not_the_same_line() {
        let thin = pen(&[stroke(0.01)], 2.35681, PAPER, true);
        let thick = pen(&[stroke(5.0)], 2.35681, PAPER, true);
        let (a, b) = (thin.ink[0].weight, thick.ink[0].weight);
        assert!((b / a - 5.0 * 2.35681).abs() < 1e-2, "5 mm is {:.1} times the 0.01 mm line", b / a);
        assert!(light(thick.ink[0].color) > light(thin.ink[0].color) + 0.5);
    }

    #[test]
    fn the_scale_is_the_renderers_own() {
        // The same numbers a frame printed: 12200 x 8200 mm padded to 12200 x 8800 on a
        // 1100 x 700 window at zoom 1 is 0.07875 px/mm.
        let s = px_per_mm(1100.0, 700.0, [12200.0, 8800.0], 12800.0, 1.0);
        assert!((s - 0.07875).abs() < 1e-4, "got {s}");
    }
}
