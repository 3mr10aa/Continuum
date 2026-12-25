//! What the page draws on top of the drawing, and takes away again.
//!
//! Two things live here: the marks the snap engine leaves where it caught a point, and the
//! shapes a tool draws before it commits anything - a temporary dimension, the rubber band of
//! a measurement. Both are the page's, not the file's: they are drawn on the sheet's own layer
//! stack at the top, and the first Esc takes every one of them away. Nothing here ever writes
//! into the drawing.

use crate::core::geom::SheetShape;

/// The seven snaps, in the order AutoCAD offers them. The rank is what decides which one wins
/// when two are within reach of the same pixel: an endpoint beats a midpoint, and a node - a
/// point object - beats everything, because a point object exists to be caught.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Snap {
    Node,
    End,
    Int,
    Mid,
    Cen,
    Perp,
    Near,
}

impl Snap {
    pub const ALL: [Snap; 7] = [
        Snap::Node,
        Snap::End,
        Snap::Int,
        Snap::Mid,
        Snap::Cen,
        Snap::Perp,
        Snap::Near,
    ];

    pub fn ar(self) -> &'static str {
        match self {
            Snap::Node => "نقطة",
            Snap::End => "نهاية",
            Snap::Int => "تقاطع",
            Snap::Mid => "منتصف",
            Snap::Cen => "مركز",
            Snap::Perp => "تعامد",
            Snap::Near => "أقرب",
        }
    }

    /// The word the mark carries. The page prints it beside the cross, so a person can see
    /// which snap caught the point instead of trusting that one did.
    pub fn short(self) -> &'static str {
        match self {
            Snap::Node => "NOD",
            Snap::End => "END",
            Snap::Int => "INT",
            Snap::Mid => "MID",
            Snap::Cen => "CEN",
            Snap::Perp => "PERP",
            Snap::Near => "NEAR",
        }
    }

    /// Lower wins.
    pub fn rank(self) -> u8 {
        match self {
            Snap::Node => 0,
            Snap::End => 1,
            Snap::Int => 2,
            Snap::Mid => 3,
            Snap::Cen => 4,
            Snap::Perp => 5,
            Snap::Near => 6,
        }
    }
}

/// One caught point.
#[derive(Debug, Clone, PartialEq)]
pub struct Mark {
    /// The point in the model, in millimetres: the same space the drawing is in, so a mark
    /// does not have to be recomputed when the view moves.
    pub at: [f32; 2],
    pub snap: Snap,
    /// What the mark says. A snap on a named element names it.
    pub label: String,
}

/// The page's own layer.
#[derive(Debug, Clone, Default)]
pub struct Overlay {
    marks: Vec<Mark>,
    temp: Vec<SheetShape>,
    hint: String,
}

/// The colour a mark is drawn in. One colour, the same one the annotation uses, so a mark
/// never reads as part of the drawing.
const MARK: [f32; 3] = [0.35, 0.85, 1.0];

impl Overlay {
    pub fn is_empty(&self) -> bool {
        self.marks.is_empty() && self.temp.is_empty() && self.hint.is_empty()
    }

    /// Take everything back. Returns how many things went, so the row that pressed Esc can
    /// say whether it did anything.
    pub fn clear(&mut self) -> usize {
        let n = self.marks.len() + self.temp.len();
        self.marks.clear();
        self.temp.clear();
        self.hint.clear();
        n
    }

    /// A caught point. One mark per snap: catching twice in the same place moves the mark
    /// rather than stacking a second cross on it.
    pub fn mark(&mut self, at: [f32; 2], snap: Snap, label: impl Into<String>) {
        let label = label.into();
        if let Some(m) = self.marks.iter_mut().find(|m| m.snap == snap && m.at == at) {
            m.label = label;
            return;
        }
        self.marks.push(Mark { at, snap, label });
    }

    pub fn marks(&self) -> &[Mark] {
        &self.marks
    }

    /// The best mark within reach of a pixel, in the model's millimetres. What the snap
    /// engine uses to decide whether it has caught anything at all.
    pub fn nearest(&self, at: [f32; 2], within_mm: f32) -> Option<&Mark> {
        self.marks
            .iter()
            .filter(|m| {
                let dx = m.at[0] - at[0];
                let dy = m.at[1] - at[1];
                dx * dx + dy * dy <= within_mm * within_mm
            })
            .min_by_key(|m| m.snap.rank())
    }

    pub fn hint(&self) -> &str {
        &self.hint
    }

    /// The one line that says what the page is waiting for: "النقطة التانية", "الزاوية".
    pub fn set_hint(&mut self, hint: impl Into<String>) {
        self.hint = hint.into();
    }

    pub fn clear_hint(&mut self) {
        self.hint.clear();
    }

    /// Replace the temporary shapes a tool is drawing.
    pub fn temp(&mut self, shapes: Vec<SheetShape>) {
        self.temp = shapes;
    }

    pub fn temp_shapes(&self) -> &[SheetShape] {
        &self.temp
    }

    /// Everything the renderer draws on top, in the sheet's own shape type: the temporary
    /// shapes as they are, then a cross and a word for every mark. `size_mm` is the width of
    /// the window in millimetres, so a cross is the same size on screen at every zoom.
    pub fn shapes(&self, size_mm: f32) -> Vec<SheetShape> {
        let mut out = self.temp.clone();
        let cross = (size_mm * 0.008).max(20.0);
        let word = (size_mm * 0.016).max(60.0);
        for m in &self.marks {
            let (x, y) = (m.at[0], m.at[1]);
            for (a, b) in [
                ([x - cross, y - cross], [x + cross, y + cross]),
                ([x - cross, y + cross], [x + cross, y - cross]),
            ] {
                out.push(SheetShape {
                    pts: vec![a, b],
                    color: MARK,
                    weight: 1.2,
                    closed: false,
                    rank: 8,
                    label: String::new(),
                    height: 0.0,
                    layer: String::new(),
                    id: String::new(),
                    space: "paper".to_string(),
                });
            }
            let said = if m.label.trim().is_empty() {
                m.snap.short().to_string()
            } else {
                format!("{} {}", m.snap.short(), m.label)
            };
            out.push(SheetShape {
                pts: vec![[x + cross * 1.6, y + cross * 1.6]],
                color: MARK,
                weight: 0.0,
                closed: false,
                rank: 8,
                label: said,
                height: word,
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
    fn an_endpoint_beats_a_near_point_and_a_node_beats_both() {
        let mut o = Overlay::default();
        o.mark([100.0, 100.0], Snap::Near, "");
        o.mark([100.0, 100.0], Snap::End, "W-12");
        o.mark([100.0, 100.0], Snap::Node, "");
        let best = o.nearest([102.0, 99.0], 10.0).expect("something is in reach");
        assert_eq!(best.snap, Snap::Node);
        assert!(o.nearest([500.0, 500.0], 10.0).is_none());
    }

    #[test]
    fn the_first_escape_takes_the_marks_and_the_temporary_shapes_away() {
        let mut o = Overlay::default();
        o.mark([0.0, 0.0], Snap::Mid, "");
        o.temp(vec![SheetShape {
            pts: vec![[0.0, 0.0], [1000.0, 0.0]],
            color: MARK,
            weight: 1.0,
            closed: false,
            rank: 8,
            label: String::new(),
            height: 0.0,
            layer: String::new(),
            id: String::new(),
            space: "paper".to_string(),
        }]);
        o.set_hint("النقطة التانية");
        assert_eq!(o.clear(), 2);
        assert!(o.is_empty());
        assert_eq!(o.clear(), 0, "a second escape has nothing left to take");
    }

    #[test]
    fn a_mark_is_drawn_as_a_cross_and_its_own_word() {
        let mut o = Overlay::default();
        o.mark([0.0, 0.0], Snap::Perp, "W-3");
        let shapes = o.shapes(10000.0);
        assert_eq!(shapes.len(), 3, "two strokes and one word");
        assert_eq!(shapes[2].label, "PERP W-3");
        assert!(shapes[0].pts[0][0] < 0.0 && shapes[0].pts[1][0] > 0.0);
    }
}
