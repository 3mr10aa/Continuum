//! The plan's camera.
//!
//! Five numbers and a stack. The five are the ones the renderer already draws with - the
//! centre of the view, the extent of what is fitted, a span for the case where the extents
//! are degenerate, a zoom on top of the fit, and a pan in pixels - so the point under the
//! cursor is the point the picture shows, not a second guess at it. The stack is what the
//! back arrow walks.
//!
//! Two rules the page keeps here, because they are camera rules and not tool rules:
//! a fit is a fresh start and empties the stack; a wheel notch or a drag is not a place to
//! come back to, so only a committed change of view (a window, a fitted element, a preset)
//! is recorded. Otherwise "previous view" walks back through forty wheel notches.

/// What the back arrow returns to.
#[derive(Debug, Clone, Copy, PartialEq)]
struct Shot {
    zoom: f32,
    pan: [f32; 2],
    center: [f32; 2],
    extents: [f32; 2],
    span: f32,
}

/// How many views back the stack keeps. Deep enough for a session of reading a sheet,
/// shallow enough that the oldest is still a view the person remembers.
const DEPTH: usize = 40;

#[derive(Debug, Clone)]
pub struct View2D {
    pub zoom: f32,
    /// In pixels, on top of the fitted view.
    pub pan: [f32; 2],
    /// The model point in the middle of the window.
    pub center: [f32; 2],
    /// The extent of what is fitted, in millimetres.
    pub extents: [f32; 2],
    /// The span used when the extents say nothing.
    pub span: f32,
    /// The window's own size in pixels, so the camera can be kept inside what is fitted
    /// without the caller passing it on every wheel notch and every drag step.
    pub view: [f32; 2],
    /// The margin the fitted thing gets inside the window: a model gets 0.86 so it is not
    /// edge to edge, a sheet gets 0.99 because the paper is the page.
    pub margin: f32,
    stack: Vec<Shot>,
    redo: Vec<Shot>,
}

impl Default for View2D {
    fn default() -> Self {
        View2D {
            zoom: 1.0,
            pan: [0.0, 0.0],
            center: [0.0, 0.0],
            extents: [1.0, 1.0],
            span: 1.0,
            view: [0.0, 0.0],
            margin: 0.86,
            stack: Vec::new(),
            redo: Vec::new(),
        }
    }
}

impl View2D {
    fn shot(&self) -> Shot {
        Shot {
            zoom: self.zoom,
            pan: self.pan,
            center: self.center,
            extents: self.extents,
            span: self.span,
        }
    }

    fn restore(&mut self, s: Shot) {
        self.zoom = s.zoom;
        self.pan = s.pan;
        self.center = s.center;
        self.extents = s.extents;
        self.span = s.span;
    }

    /// Record the view before a change the person will want to come back to.
    pub fn push(&mut self) {
        let s = self.shot();
        if self.stack.last() == Some(&s) {
            return;
        }
        self.stack.push(s);
        if self.stack.len() > DEPTH {
            self.stack.remove(0);
        }
        self.redo.clear();
    }

    pub fn can_back(&self) -> bool {
        !self.stack.is_empty()
    }

    pub fn can_forward(&self) -> bool {
        !self.redo.is_empty()
    }

    /// Walk back one view. Returns false when there is nowhere to go, so the row that calls
    /// it can say so instead of looking as if it did something.
    pub fn prev(&mut self) -> bool {
        let Some(s) = self.stack.pop() else { return false };
        let now = self.shot();
        self.redo.push(now);
        self.restore(s);
        true
    }

    pub fn next(&mut self) -> bool {
        let Some(s) = self.redo.pop() else { return false };
        let now = self.shot();
        self.stack.push(now);
        self.restore(s);
        true
    }

    /// Fit a box. A fit is a fresh start: the stack is emptied, because "back" from a fit is
    /// a view from before the drawing was fitted, which is not a place anyone wants to be.
    pub fn fit_box(&mut self, min: [f32; 2], max: [f32; 2]) {
        let dx = (max[0] - min[0]).abs();
        let dy = (max[1] - min[1]).abs();
        self.center = [(min[0] + max[0]) * 0.5, (min[1] + max[1]) * 0.5];
        self.extents = [dx.max(1.0), dy.max(1.0)];
        self.span = dx.max(dy).max(1.0);
        self.zoom = 1.0;
        self.pan = [0.0, 0.0];
        self.stack.clear();
        self.redo.clear();
    }

    /// Millimetres per pixel at this window size.
    pub fn scale(&self, w: f32, h: f32) -> f32 {
        let ex = self.extents[0].max(1.0);
        let ey = self.extents[1].max(1.0);
        let base = if self.extents[0] > 0.0 && self.extents[1] > 0.0 {
            (w * self.margin / ex).min(h * self.margin / ey)
        } else {
            w.min(h) * 0.78 / self.span.max(1.0)
        };
        (base * self.zoom).max(1e-9)
    }

    /// A model point -> the pixel it is drawn at.
    pub fn screen_point(&self, p: [f32; 2], w: f32, h: f32) -> [f32; 2] {
        let s = self.scale(w, h);
        [
            w * 0.5 + self.pan[0] + (p[0] - self.center[0]) * s,
            h * 0.5 + self.pan[1] - (p[1] - self.center[1]) * s,
        ]
    }

    /// A pixel -> the model point under it. The same transform, read backwards.
    pub fn model_point(&self, x: f32, y: f32, w: f32, h: f32) -> [f32; 2] {
        let s = self.scale(w, h);
        [
            (x - w * 0.5 - self.pan[0]) / s + self.center[0],
            self.center[1] - (y - h * 0.5 - self.pan[1]) / s,
        ]
    }

    /// Zoom about the pixel the cursor is on: the point under the pointer keeps its place.
    pub fn zoom_at(&mut self, factor: f32, x: f32, y: f32, w: f32, h: f32) {
        if !factor.is_finite() || factor <= 0.0 {
            return;
        }
        let before = self.model_point(x, y, w, h);
        self.zoom = (self.zoom * factor).clamp(0.004, 4000.0);
        let after = self.model_point(x, y, w, h);
        let s = self.scale(w, h);
        self.pan[0] += (after[0] - before[0]) * s;
        self.pan[1] += (before[1] - after[1]) * s;
        // The window's size, so a drag can be kept inside the fitted box. The zoom itself is
        // not clamped: the point under the cursor keeps its place, which is the one rule a
        // wheel has to hold. The drag is where the sheet left the window, and that is where
        // the bound belongs.
        self.view = [w, h];
    }

    /// Keep the view inside what is fitted.
    ///
    /// The pan was unbounded, so the sheet could be dragged off the window and the drawing
    /// read on an empty field with no paper under it. The fitted box is the bound: the view
    /// slides inside it and stops at its edge, and a view wider than the box is centred
    /// rather than pinned to one side. Nothing here changes the zoom.
    pub fn clamp_to_fit(&mut self) {
        let (w, h) = (self.view[0], self.view[1]);
        if w <= 0.0 || h <= 0.0 {
            return;
        }
        let s = self.scale(w, h);
        if !s.is_finite() || s <= 0.0 {
            return;
        }
        let half_x = (w * 0.5) / s;
        let half_y = (h * 0.5) / s;
        let (x0, x1) = (self.center[0] - self.extents[0] * 0.5, self.center[0] + self.extents[0] * 0.5);
        let (y0, y1) = (self.center[1] - self.extents[1] * 0.5, self.center[1] + self.extents[1] * 0.5);
        // pan[0] moves the drawing right, so the view's centre moves left: the two signs are
        // opposite, and the bounds are written from the view's centre, not from the drawing.
        if x1 - x0 <= 2.0 * half_x {
            self.pan[0] = 0.0;
        } else {
            let lo = (self.center[0] - (x1 - half_x)) * s;
            let hi = (self.center[0] - (x0 + half_x)) * s;
            self.pan[0] = self.pan[0].clamp(lo, hi);
        }
        if y1 - y0 <= 2.0 * half_y {
            self.pan[1] = 0.0;
        } else {
            let lo = (y0 + half_y - self.center[1]) * s;
            let hi = (y1 - half_y - self.center[1]) * s;
            self.pan[1] = self.pan[1].clamp(lo, hi);
        }
    }

    /// The wheel, at the middle of the window.
    pub fn zoom_by(&mut self, factor: f32, w: f32, h: f32) {
        self.zoom_at(factor, w * 0.5, h * 0.5, w, h);
    }

    pub fn pan_by(&mut self, dx: f32, dy: f32) {
        self.pan[0] += dx;
        self.pan[1] += dy;
        self.clamp_to_fit();
    }

    /// Fit the box the person dragged a window round.
    pub fn zoom_window(&mut self, a: [f32; 2], b: [f32; 2]) {
        let min = [a[0].min(b[0]), a[1].min(b[1])];
        let max = [a[0].max(b[0]), a[1].max(b[1])];
        if (max[0] - min[0]).abs() < 1.0 || (max[1] - min[1]).abs() < 1.0 {
            return;
        }
        self.push();
        self.center = [(min[0] + max[0]) * 0.5, (min[1] + max[1]) * 0.5];
        self.extents = [max[0] - min[0], max[1] - min[1]];
        self.span = self.extents[0].max(self.extents[1]);
        self.zoom = 1.0;
        self.pan = [0.0, 0.0];
    }

    /// Fit one element's box, with the margin a person expects around a single thing.
    pub fn fit_element(&mut self, min: [f32; 2], max: [f32; 2]) {
        let pad = 0.12;
        let dx = ((max[0] - min[0]).abs() * (1.0 + pad)).max(200.0);
        let dy = ((max[1] - min[1]).abs() * (1.0 + pad)).max(200.0);
        self.push();
        self.center = [(min[0] + max[0]) * 0.5, (min[1] + max[1]) * 0.5];
        self.extents = [dx, dy];
        self.span = dx.max(dy);
        self.zoom = 1.0;
        self.pan = [0.0, 0.0];
    }

    /// The zoom the page prints in the status bar. One is the fitted view, which is what a
    /// person means by 100% on a sheet.
    pub fn zoom_percent(&self) -> i32 {
        (self.zoom * 100.0).round() as i32
    }

    /// The width of the window in millimetres: what an overlay mark is sized against, so a
    /// snap mark is the same size on screen at every zoom.
    pub fn window_mm(&self, w: f32, h: f32) -> f32 {
        w / self.scale(w, h)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::core::geom::SheetShape;
    use crate::core::raster::{self, PlanArgs};

    fn args<'a>(center: [f32; 2], extents: [f32; 2], zoom: f32, pan: [f32; 2], sheet: &'a [SheetShape]) -> PlanArgs<'a> {
        PlanArgs {
            ss: 2,
            shapes: &[],
            sheet,
            center,
            span: extents[0].max(extents[1]),
            extents,
            zoom,
            pan,
            hover: None,
            details: 0.0,
            solid: true,
            text_real: false,
        }
    }

    fn a_sheet_shape() -> SheetShape {
        SheetShape {
            pts: vec![[0.0, 0.0]],
            color: [0.5, 0.5, 0.5],
            weight: 0.0,
            closed: false,
            rank: 8,
            label: "x".to_string(),
            height: 200.0,
            layer: "0".to_string(),
            id: String::new(),
            space: "page".to_string(),
        }
    }

    #[test]
    fn the_transform_matches_the_arithmetic_done_by_hand() {
        // The transform, checked against the sum on paper and not against a second copy of
        // itself. A box 200 x 100 mm, a window 1000 x 1000 px, the page margin 0.86:
        //   scale = min(1000 * 0.86 / 200, 1000 * 0.86 / 100) = min(4.3, 8.6) = 4.3 px per mm
        //   centre (100, 50) -> (500, 500)
        //   corner (0, 0)    -> (500 - 100*4.3, 500 + 50*4.3) = (70, 715)
        //   corner (200, 100)-> (500 + 430, 500 - 215) = (930, 285)
        // The y axis is flipped, because a sheet's y grows up and a window's grows down.
        let (w, h) = (1000.0f32, 1000.0f32);
        let mut v = View2D::default();
        v.fit_box([0.0, 0.0], [200.0, 100.0]);
        assert!((v.scale(w, h) - 4.3).abs() < 1e-4, "scale {}", v.scale(w, h));
        for (p, want) in [
            ([100.0f32, 50.0f32], [500.0f32, 500.0f32]),
            ([0.0, 0.0], [70.0, 715.0]),
            ([200.0, 100.0], [930.0, 285.0]),
        ] {
            let got = v.screen_point(p, w, h);
            assert!((got[0] - want[0]).abs() < 1e-3 && (got[1] - want[1]).abs() < 1e-3,
                    "{p:?} -> {got:?}, by hand {want:?}");
        }
        // And back: the pixel under (70, 715) is the model's (0, 0).
        let back = v.model_point(70.0, 715.0, w, h);
        assert!(back[0].abs() < 1e-3 && back[1].abs() < 1e-3, "back {back:?}");
    }

    #[test]
    fn a_sheet_gets_the_page_margin_by_hand() {
        // The sheet's own numbers: 841 x 594 mm in a 1200 x 800 px window at a 0.99 margin.
        //   scale = min(1200 * 0.99 / 841, 800 * 0.99 / 594) = min(1.4126, 1.3333) = 1.3333
        //   the window's centre is the view's centre, so (600, 400) reads back as the centre.
        let (w, h) = (1200.0f32, 800.0f32);
        let mut v = View2D::default();
        v.margin = 0.99;
        v.fit_box([0.0, 0.0], [841.0, 594.0]);
        let s = v.scale(w, h);
        assert!((s - 1.3333).abs() < 1e-3, "scale {s}");
        let mid = v.model_point(600.0, 400.0, w, h);
        assert!((mid[0] - 420.5).abs() < 1e-2 && (mid[1] - 297.0).abs() < 1e-2, "centre {mid:?}");
    }

    #[test]
    fn a_zoom_at_the_cursor_keeps_the_point_under_it() {
        let (w, h) = (900.0f32, 520.0f32);
        let mut v = View2D::default();
        v.extents = [10000.0, 6000.0];
        v.span = 10000.0;
        let before = v.model_point(300.0, 120.0, w, h);
        v.zoom_at(1.25, 300.0, 120.0, w, h);
        let after = v.model_point(300.0, 120.0, w, h);
        assert!((before[0] - after[0]).abs() < 0.5, "{before:?} vs {after:?}");
        assert!((before[1] - after[1]).abs() < 0.5, "{before:?} vs {after:?}");
        assert_eq!(v.zoom_percent(), 125);
    }

    #[test]
    fn the_back_arrow_walks_a_window_and_a_fit_empties_the_stack() {
        let mut v = View2D::default();
        v.extents = [10000.0, 6000.0];
        v.span = 10000.0;
        let first = v.extents;
        v.zoom_window([0.0, 0.0], [2000.0, 1000.0]);
        assert!(v.can_back());
        assert_eq!(v.extents, [2000.0, 1000.0]);
        assert!(v.prev());
        assert_eq!(v.extents, first);
        assert!(v.can_forward());
        assert!(v.next());
        assert_eq!(v.extents, [2000.0, 1000.0]);
        v.fit_box([0.0, 0.0], [5000.0, 5000.0]);
        assert!(!v.can_back());
        assert!(!v.can_forward());
        assert_eq!(v.zoom, 1.0);
        assert_eq!(v.pan, [0.0, 0.0]);
    }

    #[test]
    fn a_window_narrower_than_a_millimetre_is_not_a_zoom() {
        let mut v = View2D::default();
        v.extents = [10000.0, 6000.0];
        v.zoom_window([10.0, 10.0], [10.2, 10.2]);
        assert_eq!(v.extents, [10000.0, 6000.0]);
        assert!(!v.can_back());
    }

    /// The view cannot be dragged off what is fitted: the sheet stays under the window.
    ///
    /// The pan was unbounded, so a drag took the paper off the screen and the drawing was
    /// read on an empty field. The bound is the fitted box, and a view wider than the box is
    /// centred rather than pinned to one side.
    #[test]
    fn the_view_cannot_be_dragged_off_the_fitted_box() {
        let mut v = View2D::default();
        v.center = [0.0, 0.0];
        v.extents = [100.0, 100.0];
        v.span = 100.0;
        v.zoom = 4.0;
        v.view = [800.0, 600.0];
        v.pan = [1.0e6, -1.0e6];
        v.clamp_to_fit();
        let s = v.scale(800.0, 600.0);
        let half_x = 400.0 / s;
        let half_y = 300.0 / s;
        let vx = v.center[0] - v.pan[0] / s;
        let vy = v.center[1] + v.pan[1] / s;
        assert!(vx + half_x <= 50.0 + 1e-2, "the view's right edge passed the box: {vx} + {half_x}");
        assert!(vx - half_x >= -50.0 - 1e-2, "the view's left edge passed the box: {vx} - {half_x}");
        assert!(vy + half_y <= 50.0 + 1e-2, "the view's top edge passed the box: {vy} + {half_y}");
        assert!(vy - half_y >= -50.0 - 1e-2, "the view's bottom edge passed the box: {vy} - {half_y}");
    }

    /// And a view wider than the box is centred, not pushed to one edge.
    #[test]
    fn a_view_wider_than_the_box_is_centred() {
        let mut v = View2D::default();
        v.center = [0.0, 0.0];
        v.extents = [10.0, 10.0];
        v.span = 10.0;
        v.zoom = 0.5;
        v.view = [800.0, 600.0];
        v.pan = [900.0, -900.0];
        v.clamp_to_fit();
        assert_eq!(v.pan, [0.0, 0.0]);
    }
}
