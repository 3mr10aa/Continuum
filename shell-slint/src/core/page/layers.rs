//! The drawing's layers, as the person works them.
//!
//! A layer is the only handle the page has for hiding part of a sheet: the file puts every
//! primitive on one, and an eye on a layer removes that layer's ink and nothing else. The
//! four states are AutoCAD's, because they are the four a drafter already knows:
//!
//! * **on**    - drawn.
//! * **off**   - not drawn, and not there to be clicked.
//! * **frozen**- not drawn, not there to be clicked, and left out of the fit, so a fit on a
//!               drawing with a survey layer switched off fits the building and not the site.
//! * **locked**- drawn, and not there to be clicked: you can see it and you cannot move it.
//!
//! The current layer is where new ink goes. It is one row, always, and the page never has
//! "no current layer".

use std::collections::BTreeMap;

use crate::core::geom::SheetShape;

/// The name a layer has when the drawing names none. AutoCAD calls it 0, and a row called
/// nothing on a list of layers reads as a bug.
pub const DEFAULT_LAYER: &str = "0";

fn key(name: &str) -> &str {
    if name.trim().is_empty() {
        DEFAULT_LAYER
    } else {
        name
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct Layer {
    pub name: String,
    /// The role the reader gave the layer, when its rules named one. Empty when the layer
    /// is ink the reader could not place: those primitives are drawn and are not elements.
    pub role: String,
    pub on: bool,
    pub frozen: bool,
    pub locked: bool,
    /// How many primitives of the drawing sit on this layer.
    pub ink: usize,
    /// The colour the drawing gives this layer's ink, taken from its own first primitive.
    pub colour: [f32; 3],
}

impl Layer {
    pub fn visible(&self) -> bool {
        self.on && !self.frozen
    }

    pub fn touchable(&self) -> bool {
        self.visible() && !self.locked
    }
}

/// The roles a drawing shows by default: the structure and the things cut into it.
///
/// Everything else the file carries - dimensions, notes, the legend, the detail block, the
/// helper construction lines, the axes - is drawn when it is asked for. Amr's standing rule of
/// 12 December is that stairs, beams, the raft, the details and the dimensions table sit behind
/// one button; a frame that draws them all at once is not a drawing of a building, it is the
/// file. The roles are the reader's own names for what a layer carries, not a guess at the
/// layer's spelling.
/// The roles a drawing names as not-structure: they sit behind the one button. Every other
/// layer shows - including a layer whose role nobody read.
///
/// Main's rule of 25 December, and it is a rule about evidence: **the absence of a role is not
/// evidence. Unknown is not helper.** Hiding the unknown is the same family as the hidden
/// default: showing a layer cannot hide the drawing, hiding it can. Written as a list of what is
/// hidden rather than a list of what is shown, because a list of what is shown turns every role
/// this build has not met yet into a hidden layer.
pub const HIDDEN_ROLES: [&str; 6] = ["dimension", "text", "frame", "detail", "reference", "axis"];

#[derive(Debug, Clone, Default)]
pub struct LayerTable {
    pub rows: Vec<Layer>,
    current: usize,
}

impl LayerTable {
    /// The layers the drawing's own ink states, in the order a drafter reads them: 0 first,
    /// then the file's names.
    pub fn from_ink(ink: &[SheetShape], roles: &[(String, String)]) -> LayerTable {
        let mut found: BTreeMap<String, (usize, [f32; 3])> = BTreeMap::new();
        for s in ink {
            let entry = found
                .entry(key(&s.layer).to_string())
                .or_insert((0, s.color));
            entry.0 += 1;
        }
        let mut rows: Vec<Layer> = found
            .into_iter()
            .map(|(name, (count, colour))| {
                let role = roles
                    .iter()
                    .find(|(n, _)| *n == name)
                    .map(|(_, r)| r.clone())
                    .unwrap_or_default();
                // Decided before `name` moves into the row: layer 0 always shows, and so does
                // every role this list does not name as a helper.
                let shown = name == DEFAULT_LAYER || !HIDDEN_ROLES.contains(&role.as_str());
                Layer {
                role: role.clone(),
                name,
                // What a drawing shows by default is the structure and its openings, not every
                // line the file carries. Amr's verdict on 25 December: the frame he was shown was
                // a mix of elements inside each other with unreadable text - because the helper
                // layers, the dimensions, the legend and the detail block were all drawn on top of
                // the building. His standing rule is that stairs, beams, the raft, the details and
                // the dimensions table sit behind one button; this is that rule at the layer.
                on: shown,
                frozen: false,
                locked: false,
                ink: count,
                colour,
                }
            })
            .collect();
        rows.sort_by(|a, b| {
            let rank = |n: &str| if n == DEFAULT_LAYER { 0 } else { 1 };
            rank(&a.name).cmp(&rank(&b.name)).then_with(|| a.name.cmp(&b.name))
        });
        let current = rows.iter().position(|l| l.name == DEFAULT_LAYER).unwrap_or(0);
        LayerTable { rows, current }
    }

    pub fn is_empty(&self) -> bool {
        self.rows.is_empty()
    }

    pub fn len(&self) -> usize {
        self.rows.len()
    }

    pub fn current(&self) -> usize {
        self.current.min(self.rows.len().saturating_sub(1))
    }

    pub fn current_name(&self) -> &str {
        self.rows.get(self.current()).map(|l| l.name.as_str()).unwrap_or(DEFAULT_LAYER)
    }

    pub fn find(&self, name: &str) -> Option<usize> {
        let name = key(name);
        self.rows.iter().position(|l| l.name == name)
    }

    pub fn get(&self, i: usize) -> Option<&Layer> {
        self.rows.get(i)
    }

    /// Make a layer current. A frozen layer cannot be made current: new ink would go
    /// somewhere nothing is drawn, which is the one state a drafter cannot see their work in.
    pub fn set_current(&mut self, i: usize) -> bool {
        match self.rows.get(i) {
            Some(l) if !l.frozen => {
                self.current = i;
                true
            }
            _ => false,
        }
    }

    /// The eye on a row. The current layer can be switched off like any other, and it stays
    /// current: moving the person's current layer behind their back is worse than drawing
    /// nothing on it, and the status line says where the ink is going.
    pub fn toggle_on(&mut self, i: usize) -> Option<bool> {
        let l = self.rows.get_mut(i)?;
        l.on = !l.on;
        Some(l.on)
    }

    pub fn freeze(&mut self, i: usize) -> Option<bool> {
        let l = self.rows.get_mut(i)?;
        l.frozen = !l.frozen;
        Some(l.frozen)
    }

    pub fn lock(&mut self, i: usize) -> Option<bool> {
        let l = self.rows.get_mut(i)?;
        l.locked = !l.locked;
        Some(l.locked)
    }

    /// The layer tool's two halves: show the current layer, hide it.
    pub fn show_current(&mut self) -> bool {
        let i = self.current();
        match self.rows.get_mut(i) {
            Some(l) => {
                l.on = true;
                l.frozen = false;
                true
            }
            None => false,
        }
    }

    pub fn hide_current(&mut self) -> bool {
        let i = self.current();
        match self.rows.get_mut(i) {
            Some(l) => {
                l.on = false;
                true
            }
            None => false,
        }
    }

    /// Everything off but this one, which is how a drafter reads one discipline of a sheet.
    pub fn isolate(&mut self, i: usize) -> bool {
        if self.rows.get(i).is_none() {
            return false;
        }
        for (k, l) in self.rows.iter_mut().enumerate() {
            l.on = k == i;
        }
        true
    }

    pub fn show_all(&mut self) -> usize {
        let mut changed = 0;
        for l in self.rows.iter_mut() {
            if !l.on || l.frozen {
                changed += 1;
            }
            l.on = true;
            l.frozen = false;
        }
        changed
    }

    /// Whether a primitive is drawn: its layer is on and not frozen. A primitive with no
    /// layer name belongs to 0.
    pub fn keep(&self, s: &SheetShape) -> bool {
        match self.find(&s.layer) {
            Some(i) => self.rows[i].visible(),
            None => true,
        }
    }

    /// Whether a primitive can be clicked. Locked ink is drawn and is not a target.
    pub fn touchable(&self, s: &SheetShape) -> bool {
        match self.find(&s.layer) {
            Some(i) => self.rows[i].touchable(),
            None => true,
        }
    }

    /// The ink the renderer gets: the same primitives, minus the layers that are off.
    pub fn drawable(&self, ink: &[SheetShape]) -> Vec<SheetShape> {
        ink.iter().filter(|s| self.keep(s)).cloned().collect()
    }

    /// Visible primitives, hidden primitives, layers on, layers frozen. Four numbers the
    /// header states, so "the drawing looks empty" is answerable without opening a panel.
    pub fn counts(&self) -> (usize, usize, usize, usize) {
        let mut visible = 0;
        let mut hidden = 0;
        let mut on = 0;
        let mut frozen = 0;
        for l in &self.rows {
            if l.visible() {
                visible += l.ink;
                on += 1;
            } else {
                hidden += l.ink;
            }
            if l.frozen {
                frozen += 1;
            }
        }
        (visible, hidden, on, frozen)
    }

    /// The names of the layers the person has switched off or frozen, for the status line.
    pub fn hidden_names(&self) -> Vec<&str> {
        self.rows
            .iter()
            .filter(|l| !l.visible())
            .map(|l| l.name.as_str())
            .collect()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn shape(layer: &str) -> SheetShape {
        SheetShape {
            pts: vec![[0.0, 0.0], [10.0, 0.0]],
            color: [0.5, 0.5, 0.5],
            weight: 0.25,
            closed: false,
            rank: 3,
            label: String::new(),
            height: 0.0,
            layer: layer.to_string(),
            id: String::new(),
            space: "page".to_string(),
        }
    }

    fn table() -> LayerTable {
        let ink = vec![
            shape(""),
            shape(""),
            shape("A-WALL"),
            shape("A-DIMS"),
        ];
        let roles = vec![
            ("A-WALL".to_string(), "wall".to_string()),
            ("A-DIMS".to_string(), "dimension".to_string()),
        ];
        LayerTable::from_ink(&ink, &roles)
    }

    #[test]
    fn the_layers_are_the_ones_the_ink_states_with_zero_first() {
        let t = table();
        assert_eq!(t.len(), 3);
        assert_eq!(t.rows[0].name, DEFAULT_LAYER);
        assert_eq!(t.rows[0].ink, 2);
        assert_eq!(t.current_name(), DEFAULT_LAYER);
        assert_eq!(t.rows[1].role, "dimension");
    }

    #[test]
    fn switching_a_layer_off_removes_its_ink_and_nothing_else() {
        // This test measures the toggle, not the default: it turns every layer on first, because
        // the default is a separate decision with its own test. Written against the old
        // "everything starts on" assumption it read a hidden-by-default layer as a broken toggle.
        let mut t = table();
        t.show_all();
        let i = t.find("A-WALL").expect("the wall layer exists");
        assert_eq!(t.toggle_on(i), Some(false));
        let ink = vec![shape(""), shape("A-WALL"), shape("A-DIMS")];
        assert_eq!(t.drawable(&ink).len(), 2);
        let (visible, hidden, on, frozen) = t.counts();
        // The table's own ink: two shapes on layer 0 and one on A-DIMS stay, A-WALL's one goes.
        assert_eq!((visible, hidden, on, frozen), (3, 1, 2, 0));
    }

    #[test]
    fn a_locked_layer_is_drawn_and_is_not_a_target() {
        // A-WALL, not A-DIMS: a dimension layer waits behind the button by default, and locking a
        // layer that is not drawn would prove nothing about drawing. The lock is measured on a
        // layer the default shows.
        let mut t = table();
        let i = t.find("A-WALL").unwrap();
        t.lock(i);
        let s = shape("A-WALL");
        assert!(t.keep(&s));
        assert!(!t.touchable(&s));
    }

    /// Main's rule of 25 December: unknown is not helper. A layer whose role nobody read is
    /// shown; only a layer whose role is named as a helper waits behind the button; layer 0 always
    /// shows. The three assertions are the three halves of that rule, and the failure they refuse
    /// is the one that happened on 26-3: 55 layers, no roles read, the whole drawing hidden.
    #[test]
    fn an_unknown_role_is_shown_and_only_a_named_helper_is_hidden() {
        let ink = vec![shape(""), shape("A-WALL"), shape("A-DIMS"), shape("X-NOBODY-KNOWS")];
        let roles = vec![
            ("A-WALL".to_string(), "wall".to_string()),
            ("A-DIMS".to_string(), "dimension".to_string()),
        ];
        let t = LayerTable::from_ink(&ink, &roles);
        assert_eq!(t.rows[0].name, DEFAULT_LAYER);
        assert!(t.rows[0].on, "layer 0 always shows");
        let unknown = t.find("X-NOBODY-KNOWS").expect("the unread layer is a row");
        assert!(t.rows[unknown].on, "a layer with no role is not a helper: it is unknown");
        let dims = t.find("A-DIMS").expect("the dimension layer is a row");
        assert!(!t.rows[dims].on, "a dimension layer is a helper: it waits behind the button");
        let wall = t.find("A-WALL").expect("the wall layer is a row");
        assert!(t.rows[wall].on, "a structural layer shows");
    }

    #[test]
    fn a_frozen_layer_cannot_be_made_current() {
        let mut t = table();
        let i = t.find("A-WALL").unwrap();
        t.freeze(i);
        assert!(!t.set_current(i));
        assert_eq!(t.current_name(), DEFAULT_LAYER);
        t.show_all();
        assert!(t.set_current(i));
    }

    #[test]
    fn isolating_one_layer_leaves_exactly_that_layer_drawn() {
        let mut t = table();
        let i = t.find("A-WALL").unwrap();
        t.isolate(i);
        let ink = vec![shape(""), shape("A-WALL"), shape("A-DIMS")];
        let drawn = t.drawable(&ink);
        assert_eq!(drawn.len(), 1);
        assert_eq!(drawn[0].layer, "A-WALL");
        assert_eq!(t.hidden_names(), vec![DEFAULT_LAYER, "A-DIMS"]);
    }
}
