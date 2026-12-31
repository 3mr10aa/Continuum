//! What the page is showing right now.
//!
//! One value holds the whole page: the drawing, the layers, the two cameras, which of the
//! twelve sections is open, whether the column is on screen, which inner tab is showing, and
//! the one status line. Everything the page shows is answered from here, so a question like
//! "why is the canvas empty" has one place to look.
//!
//! The three states of the page are the three states a drafting program has had since
//! AutoCAD's clean screen: everything on, the drawing alone, and the element you picked.
//! One button walks between them, and it never leaves a person on a page with no way back.

use serde_json::Value;

use super::aids::{self, Aids};
use super::annotate::DimKind;
use super::layers::LayerTable;
use super::measure::Measure;
use super::snap::Modes;
use super::sheet::Sheet;
use super::view2d::View2D;
use super::view3d::View3D;
use super::PageError;
use crate::core::geom::{PlanShape, Scene, SheetShape};
use crate::core::raster::{PlanArgs, SolidArgs};

/// The twelve sections of the column, in the order they are stacked.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Section {
    Draw,
    Edit,
    Snap,
    Layers,
    View,
    Measure,
    Text,
    Back,
    Scale,
    Aids,
    Building,
    Rebar,
}

impl Section {
    /// The column's order, top to bottom. The twelve are the twelve the design drew and the
    /// review accepted: the five that draw and edit, the three that place, the two that look,
    /// the scale, and the two libraries of building elements and reinforcement.
    pub const ALL: [Section; 12] = [
        Section::Draw,
        Section::Edit,
        Section::Snap,
        Section::Layers,
        Section::View,
        Section::Measure,
        Section::Text,
        Section::Back,
        Section::Scale,
        Section::Aids,
        Section::Building,
        Section::Rebar,
    ];

    pub fn index(self) -> usize {
        Section::ALL.iter().position(|s| *s == self).unwrap_or(0)
    }

    pub fn ar(self) -> &'static str {
        match self {
            Section::View => "عرض",
            Section::Layers => "طبقات",
            Section::Snap => "التقاط",
            Section::Measure => "قياس",
            Section::Text => "نص وأبعاد",
            Section::Aids => "أدوات",
            Section::Back => "رجوع الرؤية",
            Section::Draw => "رسم",
            Section::Edit => "تعديل",
            Section::Scale => "سكيل",
            Section::Building => "عناصر",
            Section::Rebar => "حديد",
        }
    }

    pub fn en(self) -> &'static str {
        match self {
            Section::View => "view",
            Section::Layers => "layers",
            Section::Snap => "snap",
            Section::Measure => "measure",
            Section::Text => "text",
            Section::Aids => "aids",
            Section::Back => "back",
            Section::Draw => "draw",
            Section::Edit => "edit",
            Section::Scale => "scale",
            Section::Building => "building",
            Section::Rebar => "rebar",
        }
    }

    pub fn from_index(i: usize) -> Option<Section> {
        Section::ALL.get(i).copied()
    }
}

/// The inner tabs: the plan, the solid, the log, the profile.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Tab {
    Plan,
    Solid,
    Log,
    Profile,
}

impl Tab {
    pub const ALL: [Tab; 4] = [Tab::Plan, Tab::Solid, Tab::Log, Tab::Profile];

    pub fn ar(self) -> &'static str {
        match self {
            Tab::Plan => "البلان",
            Tab::Solid => "المجسم",
            Tab::Log => "السجل",
            Tab::Profile => "البروفايل",
        }
    }
}

/// The three states of the page.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Panel {
    /// Column, status band, everything.
    Full,
    /// The drawing alone. What Ctrl+0 gives a drafter in AutoCAD, and the state the toolbar
    /// button walks to first.
    Clean,
    /// The element card, and the drawing around it.
    Selection,
}

impl Panel {
    pub fn ar(self) -> &'static str {
        match self {
            Panel::Full => "كامل",
            Panel::Clean => "الشيت لوحده",
            Panel::Selection => "العنصر",
        }
    }
}

/// What the person picked. One element at a time: a page that answers "what is this" for two
/// things at once answers neither.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Selection {
    pub id: String,
    pub kind_ar: String,
    pub label: String,
}

#[derive(Debug, Clone)]
pub struct PageState {
    pub sheet: Option<Sheet>,
    pub layers: LayerTable,
    /// The Details button previews all layers without editing any layer state.
    pub reveal_layers: bool,
    pub view2d: View2D,
    pub view3d: View3D,
    pub tab: Tab,
    pub panel: Panel,
    /// The open section. One at a time: a column with two sections open is a list, not a
    /// column.
    pub section: Option<Section>,
    pub selection: Option<Selection>,
    /// The last refusal, kept beside the drawing it did not replace.
    pub refusal: Option<PageError>,
    /// The one line at the bottom of the page.
    pub status: String,
    /// What the person is typing in the command line.
    pub command: String,
    /// The window the page is drawn in, in logical pixels. The cameras fit against it.
    pub view: (f32, f32),
    /// How long the last read took, when the page measured it.
    pub read_ms: Option<u128>,
    /// The demo, shown when the page is entered with nothing open. Never presented as a file.
    pub demo: bool,
    /// Write every word at the size the file gives it, even when that is two pixels on the
    /// screen. Off by default: a sheet on a screen is read, and a word smaller than nine
    /// pixels is not read. The numbers keep their own values either way - that is what
    /// annotative scaling means, and it is the one thing this switch changes.
    pub text_real: bool,
    /// The declared switch, not yet a row: whether the width a file states is the width it is
    /// drawn at. Off, the way a drawing program opens.
    pub honour_weights: bool,
    /// The drawing's hidden detail - stairs, beams, the raft - shown or hidden. Off by
    /// default, as the 12 December spec says: the page opens on the building, not on its
    /// construction details.
    pub details: bool,
    /// Solid or edges, as the page draws it: the same flag `Core` holds, and the same
    /// meaning - filled elements at the agreed transparency, or their outlines only.
    pub solid: bool,
    /// The drawing's own lines - dimensions, hatches, words - as a layer over the model.
    ///
    /// On by default: the axes, the dimensions and the words are what makes a drawing a
    /// drawing, and hiding them is the person's choice from the rail, not the page's opening
    /// state. The model is under them, and the two are drawn together.
    pub show_sheet_ink: bool,
    /// Which of the seven snaps are on.
    pub snaps: Modes,
    /// The measure being taken, when one is open. One at a time: a second measure replaces
    /// the first rather than running beside it, because two open measures share one pointer.
    pub measure: Option<Measure>,
    /// The drawing aids, as the person has them switched.
    pub aids: Aids,
    /// The ink the aids draw. Rebuilt whenever an aid is switched, never appended to.
    pub aid_shapes: Vec<SheetShape>,
    /// The dimensions the page has placed. These stay until the person takes them away: a
    /// dimension that vanishes on the next click is not a dimension.
    pub dim_shapes: Vec<SheetShape>,
    /// The dimension being placed: which kind, and the points so far.
    pub dim_kind: Option<DimKind>,
    pub dim_points: Vec<[f32; 2]>,
}

impl Default for PageState {
    fn default() -> Self {
        PageState {
            sheet: None,
            layers: LayerTable::default(),
            reveal_layers: false,
            view2d: View2D::default(),
            view3d: View3D::new(&crate::core::geom::Scene::default(), 0),
            tab: Tab::Plan,
            panel: Panel::Full,
            section: Some(Section::View),
            selection: None,
            refusal: None,
            status: String::new(),
            command: String::new(),
            view: (900.0, 520.0),
            read_ms: None,
            demo: false,
            text_real: false,
            honour_weights: false,
            details: false,
            solid: true,
            show_sheet_ink: true,
            snaps: Modes::all(),
            measure: None,
            aids: Aids::default(),
            aid_shapes: Vec::new(),
            dim_shapes: Vec::new(),
            dim_kind: None,
            dim_points: Vec::new(),
        }
    }
}

impl PageState {
    pub fn new() -> Self {
        PageState::default()
    }

    pub fn has_drawing(&self) -> bool {
        self.sheet.is_some()
    }

    /// One read -> one page. The layers, both cameras and the plan's level all come from the
    /// sheet that was just read, so nothing on the page can describe a drawing that is not
    /// the one on it.
    pub fn open(&mut self, answer: &Value, sheet_name: &str) -> Result<(), PageError> {
        let sheet = Sheet::from_answer(answer, sheet_name)?;
        let mut layers = LayerTable::from_ink(&sheet.ink, &sheet.roles);
        // A blanket off flag is not a useful default view. Compare explicit off flags to
        // the layer table size, and do not conflate `off` with `frozen`.
        let ignored = ignore_off_flags(sheet.file_off_count, sheet.file_layer_count);
        if ignored {
            layers.show_all();
            if std::env::var("PROTO_GATE_COUNTERS").is_ok() {
                eprintln!("layer_off_flag_ignored: {} of {} layers read off; treated as a possible converter artifact; all layers drawn unless explicitly frozen",
                    sheet.file_off_count, sheet.file_layer_count);
            }
        }
        for row in &mut layers.rows {
            if let Some(&(off, frozen)) = sheet.file_hidden_layers.get(&row.name.to_ascii_lowercase()) {
                row.on &= ignored || !off;
                row.frozen = frozen;
            }
        }
        if std::env::var("PROTO_GATE_COUNTERS").is_ok() && !sheet.file_hidden_layers.is_empty() {
            let names: Vec<_> = sheet.file_hidden_layers.iter()
                .filter(|(_, flags)| flags.1 || (flags.0 && !ignored))
                .map(|(name, &(off, frozen))| format!("{name}[off={off},frozen={frozen}]"))
                .collect();
            eprintln!("layers_off: count={} names={}", names.len(), names.join(", "));
        }
        if std::env::var("PROTO_GATE_COUNTERS").is_ok() {
            use super::sheet::SpaceSource;
            let mut counts = [0usize; 4];
            for source in &sheet.space_sources {
                counts[match source {
                    SpaceSource::Read => 0, SpaceSource::Default => 1,
                    SpaceSource::Unreported => 2, SpaceSource::Generated => 3,
                }] += 1;
            }
            eprintln!("sheet_space_source: ink={} read={} default={} unreported={} generated={}",
                sheet.ink.len(), counts[0], counts[1], counts[2], counts[3]);
        }
        let solid = View3D::new(&sheet.scene, sheet.levels.len());
        let margin = if sheet.ink.is_empty() { 0.86 } else { 0.99 };
        self.view2d = View2D::default();
        self.view2d.margin = margin;
        self.view3d = solid;
        self.layers = layers;
        self.reveal_layers = false;
        self.demo = answer.get("name").and_then(|x| x.as_str()) == Some("تجريبي");
        self.sheet = Some(sheet);
        self.refusal = None;
        self.selection = None;
        self.tab = Tab::Plan;
        self.panel = Panel::Full;
        self.section = Some(Section::View);
        self.command.clear();
        self.measure = None;
        self.dim_kind = None;
        self.dim_points.clear();
        self.fit_plan();
        self.fit_solid();
        self.status = self.counts_line();
        Ok(())
    }

    /// A refusal is shown beside the drawing it did not replace: the engine remembers only a
    /// read that worked, and so does the page.
    pub fn fail(&mut self, err: PageError) {
        self.status = err.line();
        self.refusal = Some(err);
    }

    pub fn clear_refusal(&mut self) {
        self.refusal = None;
    }

    /// Close the drawing. The page keeps its shape - the column, the section, the panel - so
    /// opening the next drawing does not move everything the person just arranged.
    pub fn close(&mut self) {
        self.sheet = None;
        self.layers = LayerTable::default();
        self.view2d = View2D::default();
        self.view3d = View3D::new(&crate::core::geom::Scene::default(), 0);
        self.selection = None;
        self.demo = false;
        self.read_ms = None;
        self.status = "مفيش رسمة".to_string();
    }

    pub fn say(&mut self, line: impl Into<String>) {
        self.status = line.into();
    }

    /// The window the page is drawn in. The fit is a fit of this window, so a view that is still
    /// the fitted one is re-fitted when the window changes size: 900x520 was the page's default
    /// and the element is 1000x876, and a fit computed against the old size is wrong from the
    /// first number. A view the person has zoomed or panned is left exactly where they put it.
    pub fn set_view(&mut self, w: f32, h: f32) {
        let (w, h) = (w.max(1.0), h.max(1.0));
        let changed = (self.view.0 - w).abs() > 0.5 || (self.view.1 - h).abs() > 0.5;
        self.view = (w, h);
        self.view2d.view = [w, h];
        if changed && self.sheet.is_some() && (self.view2d.zoom - 1.0).abs() < 1e-4 {
            self.fit_plan();
        }
    }

    // ---------------------------------------------------------------- the panel

    /// The toolbar button: everything -> the drawing alone -> everything.
    pub fn toggle_panel(&mut self) -> Panel {
        self.panel = match self.panel {
            Panel::Full => Panel::Clean,
            _ => Panel::Full,
        };
        if self.panel != Panel::Selection {
            self.selection = None;
        }
        self.panel
    }

    pub fn set_panel(&mut self, panel: Panel) {
        self.panel = panel;
    }

    pub fn panel_shows_column(&self) -> bool {
        self.panel != Panel::Clean
    }

    /// Open a section, or close it when it is the one already open.
    /// The storey height a person states for this project, applied to every wall at once.
    ///
    /// The number is theirs and the page keeps it in the project's own store, not in the
    /// settings: "clear local data" removes the settings, and a measurement a person typed about
    /// a drawing is not a setting. `None` clears it and the page goes back to saying the drawing
    /// states no height.
    pub fn set_storey_height(&mut self, mm: Option<f32>) -> bool {
        let Some(sheet) = self.sheet.as_mut() else { return false };
        sheet.set_storey_height(mm)
    }

    /// What the page needs before it can build a body: the walls it refused for want of a height.
    ///
    /// The scene names the state once and puts the number of walls it covers in `element` - one
    /// line for a hundred walls, not a hundred lines. So the count is that number, and a line
    /// that cannot be read counts as the one wall it at least is.
    pub fn walls_waiting_for_a_height(&self) -> usize {
        self.sheet
            .as_ref()
            .map(|s| {
                s.scene
                    .refusals
                    .iter()
                    .filter(|r| r.code == "storey_height_not_declared")
                    .map(|r| r.element.trim().parse::<usize>().unwrap_or(1))
                    .sum()
            })
            .unwrap_or(0)
    }

    pub fn open_section(&mut self, section: Section) -> bool {
        if self.section == Some(section) {
            self.section = None;
            false
        } else {
            self.section = Some(section);
            true
        }
    }

    pub fn set_tab(&mut self, tab: Tab) {
        self.tab = tab;
    }

    // ---------------------------------------------------------------- the drawing

    pub fn select(&mut self, id: impl Into<String>, kind_ar: impl Into<String>, label: impl Into<String>) {
        self.selection = Some(Selection {
            id: id.into(),
            kind_ar: kind_ar.into(),
            label: label.into(),
        });
        self.panel = Panel::Selection;
    }

    pub fn clear_selection(&mut self) -> bool {
        let had = self.selection.is_some();
        self.selection = None;
        if self.panel == Panel::Selection {
            self.panel = Panel::Full;
        }
        had
    }

    pub fn plan_level(&self) -> &str {
        self.sheet.as_ref().map(|s| s.level.as_str()).unwrap_or("")
    }

    pub fn levels(&self) -> &[(String, String, f32)] {
        self.sheet.as_ref().map(|s| s.levels.as_slice()).unwrap_or(&[])
    }

    /// Draw another floor's plan.
    pub fn set_plan_level(&mut self, id: &str) -> bool {
        let Some(sheet) = self.sheet.as_mut() else { return false };
        if !sheet.set_level(id) {
            return false;
        }
        let name = sheet.level_name(id);
        self.fit_plan();
        self.status = format!("البلان على {name} · {} شكل", self.sheet.as_ref().map(|s| s.plan.len()).unwrap_or(0));
        true
    }

    pub fn toggle_level(&mut self, i: usize) -> Option<bool> {
        let now = self.view3d.toggle_level(i)?;
        let name = self
            .levels()
            .get(i)
            .map(|l| if l.1.trim().is_empty() { l.0.clone() } else { l.1.clone() })
            .unwrap_or_else(|| i.to_string());
        self.status = format!("{name} · {}", if now { "مخفي" } else { "ظاهر" });
        Some(now)
    }

    /// The ink the renderer draws: the drawing's primitives, minus the layers switched off.
    pub fn visible_ink(&self) -> Vec<SheetShape> {
        match self.sheet.as_ref() {
            Some(s) if self.reveal_layers => s.ink.clone(),
            Some(s) => self.layers.drawable(&s.ink),
            None => Vec::new(),
        }
    }

    /// A populated sheet with no visible layers is not an empty or unread file.
    pub fn all_ink_hidden(&self) -> bool {
        !self.reveal_layers && self.sheet.as_ref().is_some_and(|s| !s.ink.is_empty())
            && self.layers.counts().0 == 0
    }

    /// After a layer changes: the box everything drawable occupies is the box a fit fits.
    pub fn after_layers(&mut self) {
        let visible = match self.sheet.as_ref() {
            Some(s) => self.layers.drawable(&s.ink),
            None => return,
        };
        if let Some(sheet) = self.sheet.as_mut() {
            sheet.refresh_box(&visible);
        }
    }

    pub fn fit_plan(&mut self) {
        // The rule, decided on 25 December and written here so the next reader knows which box
        // is which:
        //   * the fit is the DRAWN sheet frame x 1.02, and the centre is that same box;
        //   * the drawn frame is the primitive in the paper set whose own size equals
        //     `paper_box_mm`'s size within a millimetre - on 26-3 that is a closed rectangle
        //     841 x 594 at (978.4, -85.8), which is the number the old Core screen shows
        //     (841 x 1.02 = 857.82);
        //   * `paper_box_mm` is the fallback when no such primitive is drawn, and the log says
        //     so when it is taken;
        //   * `frame_box_mm` (796 x 558) is the inner frame the drawing draws inside the paper
        //     and never feeds the fit; `paper_ink` holds both outlines and is a diagnostic.
        let Some(sheet) = self.sheet.as_ref() else { return };
        // The frame the drawing draws inside the paper, not the paper: the old screen fits
        // `frame_box_mm` (796 x 558 on 26-3) and the paper runs a little past the window.
        let paper = sheet.frame_box.or(sheet.paper_box);
        let target = paper.map(|(a, b)| ((b[0] - a[0]).abs(), (b[1] - a[1]).abs()));
        let mut frame: Option<([f32; 2], [f32; 2])> = None;
        if let Some((tw, th)) = target {
            for shape in &sheet.paper_ink {
                if shape.pts.len() < 3 {
                    continue;
                }
                let mut lo = [f32::INFINITY, f32::INFINITY];
                let mut hi = [f32::NEG_INFINITY, f32::NEG_INFINITY];
                for q in &shape.pts {
                    lo[0] = lo[0].min(q[0]); lo[1] = lo[1].min(q[1]);
                    hi[0] = hi[0].max(q[0]); hi[1] = hi[1].max(q[1]);
                }
                let (w, h) = (hi[0] - lo[0], hi[1] - lo[1]);
                if (w - tw).abs() <= 1.0 && (h - th).abs() <= 1.0 {
                    frame = Some((lo, hi));
                    break;
                }
            }
        }
        // Main's order of 25 December: the drawing is fitted at the element's own size, so what
        // fills the page is the building, not the paper it was plotted on. On 26-3 the paper frame
        // is 796 x 558 mm and the plan inside it is a 1:100 plot of a building that covers less
        // than half of it: fitting the frame left the building at 45% of the canvas width, which
        // is the "third of the screen" Amr saw. The building's own box comes first; the paper
        // frame is the fallback for a file whose model holds no geometry, and the log says which.
        // The plan's own box is the drawing's size in the space it is drawn in. `model_box` is
        // the solid's box, and it is empty whenever the drawing has no bodies - which is the
        // honest state of a plan with no height, and was the state on 26-3: the fallback to the
        // paper frame was taken and the building stayed at 45% of the width.
        // The box of what is actually drawn, in the space it is drawn in. The ink is mapped into
        // the drawing's own space before it reaches here (`plan-ink: mapped_box=(1097.7,-57.4)..
        // (1565.1,479.7)` on 26-3), so this box and the paper frame are the same space. The plan's
        // model box is NOT: it is 93 m across against a 467 mm drawing, and fitting it zoomed the
        // page inside the building - a fit in the wrong space is worse than no fit at all.
        // The box of the ink the page draws, in the space it draws it in. Main's order of
        // 25 December: the fit box is stored with the sheet, not computed here, and it is the
        // box of what is drawn - the plan's model box is 93.3 m across against a 467 mm drawing,
        // and fitting that zoomed the page inside the building.
        // What is fitted is what is drawn. The model is the page now, so the box is the plan's
        // own box in millimetres; the ink's box is in the paper's space and fitting it would
        // frame a drawing that is no longer on the screen. With the ink layer switched on, the
        // ink's box is the one that fills the page, because the ink is what a person is reading.
        let building = if self.show_sheet_ink { sheet.ink_box } else { sheet.plan_box };
        let has_building = (building.1[0] - building.0[0]).abs() > 1.0
            && (building.1[1] - building.0[1]).abs() > 1.0;
        let mut took_fallback = false;
        let (min, max, source) = if has_building {
            (building.0, building.1, "the box of what is drawn")
        } else {
            match (frame, paper) {
                (Some(b), _) => (b.0, b.1, "the drawn frame (no building box)"),
                (None, Some(b)) => {
                    took_fallback = true;
                    (b.0, b.1, "paper_box_mm (no building, no drawn frame)")
                }
                (None, None) => (sheet.draw_box.0, sheet.draw_box.1, "draw_box (fallback)"),
            }
        };
        let _ = took_fallback;
        if std::env::var("PROTO_GATE_COUNTERS").is_ok() {
            eprintln!(
                "plan-frame page=new source={} box=({:.1},{:.1})..({:.1},{:.1}) size=({:.1},{:.1})",
                source, min[0], min[1], max[0], max[1], max[0] - min[0], max[1] - min[1]);
        }
        self.view2d.fit_box(min, max);
        // Two per cent past the box: the old screen's own number, not a new one.
        self.view2d.extents = [self.view2d.extents[0] * 1.02, self.view2d.extents[1] * 1.02];
        self.view2d.span *= 1.02;
        // The two ratios, from the view the page will draw with: how much of the canvas the
        // drawing's box takes across and down. One number cannot say it - the fit takes the
        // smaller ratio, so the other side is short by exactly the aspect difference, and that
        // short side is what a person sees as empty space.
        if std::env::var("PROTO_GATE_COUNTERS").is_ok() {
            let (cw, ch) = self.view;
            let s = self.view2d.scale(cw, ch);
            eprintln!(
                "fit2d: box=({:.1},{:.1}) canvas=({:.0},{:.0}) drawn=({:.0},{:.0}) ratio_x={:.2} ratio_y={:.2}",
                self.view2d.extents[0], self.view2d.extents[1], cw, ch,
                self.view2d.extents[0] * s, self.view2d.extents[1] * s,
                self.view2d.extents[0] * s / cw.max(1.0), self.view2d.extents[1] * s / ch.max(1.0));
        }
    }

    pub fn fit_solid(&mut self) {
        let Some(sheet) = self.sheet.as_ref() else { return };
        let (w, h) = self.view;
        self.view3d.fit(&sheet.scene, w, h);
    }

    pub fn has_solid(&self) -> bool {
        self.sheet.as_ref().map(|s| s.has_solid()).unwrap_or(false)
    }

    pub fn drawing_name(&self) -> String {
        self.sheet
            .as_ref()
            .map(|s| {
                if s.name.trim().is_empty() {
                    "نموذج".to_string()
                } else {
                    s.name.clone()
                }
            })
            .unwrap_or_else(|| "مفيش رسمة".to_string())
    }

    // ---------------------------------------------------------------- the page's own ink

    /// The polygon the person has selected, when the plan draws one. What a hatch fills.
    pub fn selected_polygon(&self) -> Option<Vec<[f32; 2]>> {
        let sel = self.selection.as_ref()?;
        let sheet = self.sheet.as_ref()?;
        sheet
            .plan
            .iter()
            .filter(|s| s.id == sel.id && s.points.len() >= 3)
            .map(|s| s.points.clone())
            .next()
    }

    /// Rebuild the aids' ink from the switches. A grid that is switched off leaves nothing
    /// behind: the aids are rebuilt, never appended to.
    pub fn rebuild_aids(&mut self) {
        self.aid_shapes.clear();
        let Some(sheet) = self.sheet.as_ref() else { return };
        let (min, max) = sheet.draw_box;
        let mut out: Vec<SheetShape> = Vec::new();
        if self.aids.grid {
            out.extend(aids::grid(min, max, 1000.0));
        }
        if self.aids.axes {
            out.extend(aids::axes(min, max));
        }
        if self.aids.levels {
            let rows: Vec<(String, f32)> = self.levels().iter().map(|l| (l.1.clone(), l.2)).collect();
            out.extend(aids::levels(min, max, &rows));
        }
        if self.aids.hatch {
            if let Some(poly) = self.selected_polygon() {
                out.extend(aids::hatch(&poly, 200.0));
                // The boundary is drawn with the fill. A hatch whose edge is not on the page
                // is a grey patch: the person cannot see what was filled or whether it closed.
                out.push(SheetShape {
                    pts: poly.clone(),
                    color: [0.55, 0.62, 0.72],
                    weight: 0.35,
                    closed: true,
                    rank: 7,
                    label: String::new(),
                    height: 0.0,
                    layer: String::new(),
                    id: String::new(),
                    space: "page".to_string(),
                });
            }
        }
        self.aid_shapes = out;
    }

    /// Everything the plan draws on top of the drawing: the aids, then the dimensions placed.
    pub fn page_ink(&self) -> Vec<SheetShape> {
        let mut ink = self.visible_ink();
        ink.extend(self.aid_shapes.iter().cloned());
        ink.extend(self.dim_shapes.iter().cloned());
        ink
    }

    /// The ink as the pen hands it to the renderer: every stroke at the width the file states,
    /// a stroke under a pixel drawn one pixel wide at its own coverage. This is the only way a
    /// frame should get ink - `page_ink` is the raw list, and handing that to the renderer is
    /// what drew a 2.8 pixel wall over a file that states a quarter of a millimetre.
    pub fn pen_ink(&self) -> super::pen::Pen {
        let s = super::pen::px_per_mm(
            self.view.0,
            self.view.1,
            self.view2d.extents,
            self.view2d.span,
            self.view2d.zoom,
        );
        super::pen::pen(&self.page_ink(), s, super::pen::PAPER, self.honour_weights)
    }

    // ---------------------------------------------------------------- the renderer's view

    /// What the plan renderer is handed, from the page and nothing else. The page never keeps
    /// a second copy of the camera or the switches: this is the one place they become the
    /// numbers a frame is drawn with, so a frame and a click cannot disagree about them.
    pub fn plan_args<'a>(&'a self, shapes: &'a [PlanShape], ink: &'a [SheetShape]) -> PlanArgs<'a> {
        if std::env::var("PROTO_GATE_COUNTERS").is_ok() {
            let mut lo = [f32::INFINITY, f32::INFINITY];
            let mut hi = [f32::NEG_INFINITY, f32::NEG_INFINITY];
            for sh in shapes {
                for q in &sh.points {
                    lo[0] = lo[0].min(q[0]); lo[1] = lo[1].min(q[1]);
                    hi[0] = hi[0].max(q[0]); hi[1] = hi[1].max(q[1]);
                }
            }
            eprintln!(
                "plan-shapes page=new count={} first=({:.1},{:.1}) bbox=({:.1},{:.1})..({:.1},{:.1})",
                shapes.len(),
                shapes.first().and_then(|s| s.points.first()).map(|q| q[0]).unwrap_or(0.0),
                shapes.first().and_then(|s| s.points.first()).map(|q| q[1]).unwrap_or(0.0),
                lo[0], lo[1], hi[0], hi[1]);
            // The four numbers that decide where every word on the sheet lands. The page and
            // the old screen are compared on these, not on how the frame looks: the words are
            // the same count in both, so only the transform can put them on top of each other.
            eprintln!(
                "plan-transform page=new span={:.3} zoom={:.6} center=({:.3},{:.3}) extents=({:.3},{:.3})",
                self.view2d.span, self.view2d.zoom, self.view2d.center[0], self.view2d.center[1],
                self.view2d.extents[0], self.view2d.extents[1]);
        }
        PlanArgs {
            ss: crate::core::raster::QUALITY,
            shapes,
            sheet: ink,
            center: self.view2d.center,
            span: self.view2d.span,
            extents: self.view2d.extents,
            zoom: self.view2d.zoom,
            pan: self.view2d.pan,
            hover: None,
            details: if self.details { 1.0 } else { 0.0 },
            solid: self.solid,
            text_real: self.text_real,
        }
    }

    /// The same for the solid. The levels are the sheet's own, in the order the page lists
    /// them, and the hidden ones are the indices the person switched off.
    pub fn solid_args<'a>(
        &'a self,
        scene: &'a Scene,
        elevs: &'a [f32],
        hidden: &'a [usize],
    ) -> SolidArgs<'a> {
        SolidArgs {
            fit_ratio: None,
            ss: crate::core::raster::QUALITY,
            zoom: self.view3d.zoom,
            target: self.view3d.cam.target,
            scene,
            cam: &self.view3d.cam,
            elevs,
            hidden,
            solid: self.view3d.solid,
            dragging: false,
        }
    }

    /// The level elevations in the order the page lists them, for the solid's own level test.
    pub fn elevations(&self) -> Vec<f32> {
        self.levels().iter().map(|l| l.2).collect()
    }

    /// The shapes the plan draws, and the rule that decides which ones.
    ///
    /// A file that carries its own drawing draws its own drawing. The model's plan is a
    /// reconstruction of that file - walls as boxes, rooms as regions - and drawing it under
    /// the real thing buries the real thing: a DXF of 13,000 lines disappears under a few
    /// filled rectangles. A file that states geometry and no drawing at all - an IFC, the
    /// demo asset - draws the reconstruction, because there is nothing else to draw.
    ///
    /// One or the other, never both. That is a decision, not an accident of what happens to
    /// be in two lists.
    pub fn draws_model_plan(&self) -> bool {
        match self.sheet.as_ref() {
            Some(s) => s.ink.is_empty(),
            None => false,
        }
    }

    /// The model's plan: the page draws the building, and the paper is a layer over it.
    ///
    /// This used to answer with the plan only while the sheet had no ink of its own, so a file
    /// that states a sheet - and 26-3 states one - was drawn as 25,867 ink lines and zero model
    /// shapes. A drawing of a building is read as a building: the walls, the columns and the
    /// slabs are what is on the page, and the sheet's own lines are a layer a person can switch
    /// on, not the page itself.
    pub fn plan_shapes(&self) -> Vec<PlanShape> {
        match self.sheet.as_ref() {
            Some(s) => s.plan.clone(),
            None => Vec::new(),
        }
    }

    /// The plan the page holds, whatever else the sheet carries. `plan_shapes()` answers with
    /// the plan only while the sheet has no ink of its own, which is a rule about drawing; a
    /// pick is not drawing, and asking it through that rule made every click miss.
    pub fn plan_for_pick(&self) -> Vec<crate::core::geom::PlanShape> {
        if self.all_ink_hidden() { return Vec::new(); }
        self.sheet.as_ref().map(|s| s.plan.clone()).unwrap_or_default()
    }

    /// Whether the page's record holds this element. A pick on the drawing is only a pick of
    /// something the page can show: an id that is not in the record is said out loud instead of
    /// opening a panel about an element nobody can find.
    pub fn has_element(&self, id: &str) -> bool {
        let Some(sheet) = self.sheet.as_ref() else { return false };
        super::record::rows(sheet).iter().any(|r| r.id == id)
    }

    /// The element a primitive belongs to, for a click on the drawing's own ink. The two
    /// lists are built together and are always the same length.
    pub fn element_at(&self, prim: usize) -> Option<&str> {
        let sheet = self.sheet.as_ref()?;
        sheet.eid.get(prim).map(|s| s.as_str()).filter(|s| !s.is_empty())
    }

    /// The box the selected element occupies in the plan, when the plan draws it. What
    /// "zoom to selection" fits, and nothing else: a selection that is not on this floor has
    /// no box here, and the tool says so instead of fitting the whole drawing.
    pub fn selected_box(&self) -> Option<([f32; 2], [f32; 2])> {
        let sel = self.selection.as_ref()?;
        let sheet = self.sheet.as_ref()?;
        let mut lo = [f32::INFINITY, f32::INFINITY];
        let mut hi = [f32::NEG_INFINITY, f32::NEG_INFINITY];
        let mut any = false;
        for s in sheet.plan.iter().filter(|s| s.id == sel.id) {
            for p in &s.points {
                if !p[0].is_finite() || !p[1].is_finite() {
                    continue;
                }
                any = true;
                lo[0] = lo[0].min(p[0]);
                lo[1] = lo[1].min(p[1]);
                hi[0] = hi[0].max(p[0]);
                hi[1] = hi[1].max(p[1]);
            }
        }
        if any { Some((lo, hi)) } else { None }
    }

    // ---------------------------------------------------------------- the lines

    /// What may stand between two numbers of one expression: the multiplication sign the sizes
    /// are written with, and the signs a dimension is written with elsewhere. One definition,
    /// because the pass that writes the runs and the gate that reads them must agree about where
    /// an expression ends - a gate with its own list would refuse lines the pass wrote.
    fn separates_numbers(c: char) -> bool {
        matches!(c, '×' | 'x' | 'X' | '*' | '/' | ':' | '–' | '—')
    }

    /// A number on an Arabic line, isolated left-to-right.
    ///
    /// A bare number inside a right-to-left sentence is reordered by the text layout: the
    /// header said "5104 بداية مش على الصفحة 1509" for four labelled counts, and the numbers
    /// landed on words that were not theirs. U+2066 (LRI) and U+2069 (PDI) put each number in
    /// its own left-to-right run, so the line reads in the order it was written.
    pub fn isolated<T: std::fmt::Display>(value: T) -> String {
        format!("\u{2066}{value}\u{2069}")
    }

    /// How wide one character is at a size, in pixels, for the wrap the gate measures with.
    ///
    /// The strip is drawn by the window's own text layout, which cannot be asked for its
    /// height before it draws. So the height is computed here from the same sentence the strip
    /// is given, and a sentence that needs more room than the row has is refused instead of
    /// being cut. An estimate that is a little wide is the safe direction: it can refuse a
    /// line that would have fitted, and it can never pass one that is cut.
    fn char_px(ch: char, font_px: f32) -> f32 {
        let em = match ch {
            '\u{2066}' | '\u{2069}' | '\u{200f}' | '\u{200e}' => 0.0,
            ' ' => 0.30,
            '.' | ',' | ':' | ';' | '·' | '|' | '(' | ')' => 0.34,
            '0'..='9' => 0.60,
            _ if ch.is_ascii() => 0.58,
            // 0.54 was a mean over a script whose letters run wider than their mean: the strip
            // passed the gate at 0.54 and was cut on screen, and the numbers the file needed
            // explaining most were the ones past the edge. An Arabic letter here is measured at
            // the width of the wide ones, which is the direction an estimate has to err in.
            _ => 0.62,
        };
        em * font_px
    }

    /// A word's width, measured at its widest letter rather than at an average one.
    ///
    /// A line is as wide as its widest word, not as wide as its letters average out: a mean is
    /// how a strip that did not fit was measured as fitting, and the last words of the line -
    /// the ones that explain the drawing - went past the window's edge.
    fn word_px(word: &str, font_px: f32) -> f32 {
        // The isolation marks are not drawn: they cost no width, and counting them made every
        // isolated line half again as wide as the same line unisolated, so `strip_fits` refused
        // lines that had fitted before the isolation was added.
        let mut n = 0.0f32;
        let mut widest = 0.0f32;
        for c in word.chars() {
            let w = Self::char_px(c, font_px);
            if w <= 0.0 {
                continue;
            }
            n += 1.0;
            widest = widest.max(w);
        }
        n * widest
    }

    /// How many lines a sentence takes in a box, wrapped at spaces.
    pub fn wrapped_lines(text: &str, width_px: f32, font_px: f32) -> usize {
        let width = width_px.max(1.0);
        let mut lines = 1usize;
        let mut used = 0.0f32;
        for word in text.split(' ').filter(|w| !w.is_empty()) {
            let w: f32 = Self::word_px(word, font_px);
            let space = Self::char_px(' ', font_px);
            if used > 0.0 && used + space + w > width {
                lines += 1;
                used = w;
            } else {
                used += if used > 0.0 { space } else { 0.0 } + w;
            }
        }
        lines
    }

    /// A strip line that is cut is refused.
    ///
    /// Main's rule of 25 December: the strip is as tall as what it says, and a line that is
    /// cut or that runs into a control is a refusal, not a cosmetic defect. The numbers a cut
    /// line loses are the ones the file needed explaining most - "5104 بداية مش على الصفحة
    /// 1509" was the whole line, with the end of it off the window.
    pub fn strip_fits(text: &str, width_px: f32, font_px: f32, height_px: f32) -> Result<usize, String> {
        let lines = Self::wrapped_lines(text, width_px, font_px);
        let line_h = (font_px * 1.36).ceil();
        let needed = lines as f32 * line_h;
        if needed > height_px + 0.5 {
            return Err(format!(
                "سطر مقطوع: {} سطور ({} بكسل) في {} بكسل: {text}",
                Self::isolated(lines),
                Self::isolated(needed as i64),
                Self::isolated(height_px as i64)
            ));
        }
        Ok(lines)
    }

    /// The two defects that put a right-to-left line on screen reading as a different line.
    ///
    /// A Latin full stop between two Arabic letters is the shape of a word that came apart:
    /// `مظلّل` was drawn as `مطا.ًا.`. A number inside an Arabic sentence without its own
    /// left-to-right run is how four labelled counts came out as "5104 بداية مش على الصفحة
    /// 1509". Both are checked on the string before it is shown, so neither can come back
    /// quietly after a change.
    /// The same line with every number in it isolated left-to-right.
    ///
    /// A Latin digit inside an Arabic sentence takes the sentence's direction, and a size reads
    /// backwards - which is why the gate refuses one. Writing the isolation at every place a
    /// sentence is built is a rule nobody keeps: this is the one place that applies it to a whole
    /// line, and the gate stays as the check that it happened.
    ///
    /// Arabic-Indic digits (٠-٩), extended Arabic-Indic (۰-۹) and Latin digits are all isolated,
    /// and a run carries its sign, its decimal point, its thousands comma and the multiplication
    /// sign, so "40.31 × 0.23 × 3.00 م" and "حيطة W001" and "v0.8.0" all come out as runs a
    /// reader sees in the order they were written.
    pub fn isolate_numbers(line: &str) -> String {
        let digit = |c: char| c.is_ascii_digit() || matches!(c as u32, 0x0660..=0x0669 | 0x06F0..=0x06F9);
        // A number is not only its digits: "W001" and "v0.8.0" and "26-3.dwg" are one reading
        // each, and isolating only the digits inside them leaves the run split at the letter and
        // still refused. The token is the whole identifier, and it carries the typographic minus
        // (U+2212) as its sign because a size can be written with one.
        let token_char = |c: char| c.is_ascii_alphanumeric() || digit(c)
            || matches!(c, '.' | '_' | '-' | '/' | '+' | '\u{2212}');
        let chars: Vec<char> = line.chars().collect();
        // A comma is part of a number only between two digits: "27,028" is one number, and the
        // comma that separates two counts is a separator. Reading every comma as part of the
        // token put the separator inside a left-to-right run, and reading none of them split
        // "27,028" into "27" and "028".
        let joins = |i: usize| -> bool {
            chars[i] == ','
                && i > 0
                && i + 1 < chars.len()
                && digit(chars[i - 1])
                && digit(chars[i + 1])
        };
        let mut out = String::with_capacity(line.len() + 8);
        // The isolation this line already has. Running the pass over its own output used to give
        // "W001" -> "W001", and a line the page rebuilt from a line it had already
        // isolated grew a second pair of marks every time.
        let mut depth = 0usize;
        let mut i = 0usize;
        while i < chars.len() {
            let c = chars[i];
            if c == '\u{2066}' {
                depth += 1;
                out.push(c);
                i += 1;
                continue;
            }
            if c == '\u{2069}' {
                // A close with nothing open closes nothing: keeping it would make the next
                // token come out as "\u{2069}\u{2066}W001\u{2069}", a string whose meaning
                // depends on damage in its input.
                if depth > 0 {
                    depth -= 1;
                    out.push(c);
                }
                i += 1;
                continue;
            }
            if !(token_char(c) || joins(i)) {
                out.push(c);
                i += 1;
                continue;
            }
            let mut end = i;
            while end < chars.len() && (token_char(chars[end]) || joins(end)) {
                end += 1;
            }
            // An expression is one run, not one run per number. "40.31 × 0.23 × 3.00 م" is a
            // length, a thickness and a height in that order, and three separate left-to-right
            // runs in a right-to-left line are laid out right to left: the table read
            // "3.00 × 0.23 × 40.31" - the height first and the length last - on the frame of run
            // 52938795343 while the gate counted zero, because the gate counts marks and the
            // eye reads order. So a number, then any number of (separator, number) pairs, is one
            // run: the numbers keep the order they were written in, and everything outside the
            // expression still takes the line's own direction.
            let mut stop = end;
            loop {
                let mut k = stop;
                while k < chars.len() && chars[k] == ' ' {
                    k += 1;
                }
                if k == stop || k >= chars.len() || !Self::separates_numbers(chars[k]) {
                    break;
                }
                let mut m = k + 1;
                while m < chars.len() && chars[m] == ' ' {
                    m += 1;
                }
                if m >= chars.len() || !token_char(chars[m]) {
                    break;
                }
                let mut e2 = m;
                while e2 < chars.len() && token_char(chars[e2]) {
                    e2 += 1;
                }
                if !chars[m..e2].iter().any(|c| digit(*c)) {
                    break;
                }
                stop = e2;
            }
            let token: String = chars[i..stop].iter().collect();
            if token.chars().any(digit) && depth == 0 {
                out.push('\u{2066}');
                out.push_str(&token);
                out.push('\u{2069}');
            } else {
                out.push_str(&token);
            }
            i = stop;
        }
        // A run this pass opened is closed before it returns. An unclosed LRI would leave every
        // later number on the line inside it - and the gate counts depth too, so a line with one
        // missing close mark would pass any number after it. One missing mark must not be able
        // to turn the gate green, so the pass never returns with an open run.
        for _ in 0..depth {
            out.push('\u{2069}');
        }
        out
    }

    pub fn display_gate(line: &str) -> Result<(), String> {
        let chars: Vec<char> = line.chars().collect();
        let arabic = |c: char| matches!(c as u32, 0x0600..=0x06FF | 0x0750..=0x077F);
        // A number is safe when it is inside an isolation that is open around it. The check
        // used to be "the character before the digit is an LRI", which refused "W001" and
        // "26-3.dwg" after they had been isolated correctly - the mark is before the W and
        // before the 2, not before the first digit - and refused a sign in front of a number
        // for the same reason. The depth says what the rule actually is.
        let mut depth = 0usize;
        for (i, ch) in chars.iter().enumerate() {
            if *ch == '\u{2066}' {
                depth += 1;
                continue;
            }
            if *ch == '\u{2069}' {
                depth = depth.saturating_sub(1);
                continue;
            }
            if *ch == '.' {
                let before = i.checked_sub(1).map(|j| chars[j]);
                let after = chars.get(i + 1).copied();
                if before.map_or(false, arabic) && after.map_or(false, arabic) {
                    return Err(format!("نقطة لاتينية جوّه كلمة عربية: {line}"));
                }
            }
            // Every Latin digit on a line the page draws sits inside an isolation, and the
            // depth is where it sits that says so. Reading the character before the digit was
            // the wrong question: it refused "W001" and "26-3.dwg" after they had been
            // isolated correctly, and it let a number whose isolation closed at the comma
            // through. There is no case where a digit outside an open isolation is wanted.
            if ch.is_ascii_digit() && depth == 0 {
                return Err(format!("رقم في سطر عربي من غير عزل: {line}"));
            }
        }
        // A separator between two numbers has to be inside one run with both of them. Two runs
        // with a "×" between them are laid out right to left in a right-to-left line, so the
        // numbers swap ends: "40.31 × 0.23 × 3.00" was drawn as "3.00 × 0.23 × 40.31" on the frame
        // of run 52938795343 while this gate counted zero. The gate counted marks; this is the
        // rule that measures the order they make.
        let mut i = 0usize;
        while i < chars.len() {
            if chars[i] != '\u{2069}' {
                i += 1;
                continue;
            }
            let mut k = i + 1;
            while k < chars.len() && chars[k] == ' ' {
                k += 1;
            }
            if k > i + 1 && k < chars.len() && Self::separates_numbers(chars[k]) {
                let mut m = k + 1;
                while m < chars.len() && chars[m] == ' ' {
                    m += 1;
                }
                if m + 1 < chars.len() && chars[m] == '\u{2066}' && chars[m + 1].is_ascii_digit() {
                    return Err(format!("تعبير مقسوم: رقم قبل الفاصل ورقم بعده في رنّين: {line}"));
                }
            }
            i += 1;
        }
        // A run left open covers every number after it, so a line can read as isolated while
        // nothing after the missing mark is. One missing close mark is a green gate over the
        // rest of the line; it is a defect of its own and it is named.
        if depth != 0 {
            return Err(format!("عزل مفتوح من غير قفل ({}): {line}", Self::isolated(depth)));
        }
        Ok(())
    }

    /// A count as an engineer reads it: grouped in thousands, and isolated left-to-right.
    fn counted<T: std::fmt::Display>(value: T) -> String {
        let digits = value.to_string();
        let mut out = String::new();
        for (i, ch) in digits.chars().rev().enumerate() {
            if i > 0 && i % 3 == 0 && ch.is_ascii_digit() { out.push(','); }
            out.push(ch);
        }
        let grouped: String = out.chars().rev().collect();
        format!("\u{2066}{grouped}\u{2069}")
    }

    /// The numbers the page states about what it is showing: counters with names, not a
    /// sentence. Main's order of 25 December - the line read "5104 بداية مش على الصفحة 1509"
    /// and said nothing to an engineer. Every number here is counted from what the page holds,
    /// every one carries its name, and a name that is not in the record is not written: there
    /// is no opening count and no level count on this page yet, so neither is claimed.
    pub fn file_off_exception(&self) -> Option<(usize, usize)> {
        let s = self.sheet.as_ref()?;
        ignore_off_flags(s.file_off_count, s.file_layer_count)
            .then_some((s.file_off_count, s.file_layer_count))
    }

    pub fn counts_line(&self) -> String {
        let Some(s) = self.sheet.as_ref() else { return "مفيش رسمة".to_string() };
        let c = s.counts;
        // Each number carries the name of what it counted. A number whose thing is not in the
        // record is not written at all: this page holds no opening count yet, so it claims none
        // instead of writing "0 فتحات", which reads as "the drawing has no openings".
        // The two numbers are counted from the two lists that are drawn, not from the reader's
        // own census: `counts.ink` said 27,021 while `sheet.ink` held 27,022 primitives, and a
        // counter that disagrees with the list it describes by one is a counter nobody can use.
        let mut parts = vec![
            format!("{} خط", Self::counted(self.sheet.as_ref().map(|s| s.ink.len()).unwrap_or(0))),
            format!("{} عنصر", Self::counted(self.sheet.as_ref().map(|s| s.plan.len()).unwrap_or(0))),
            // "بعد" alone is the name of two different numbers: this one counts every
            // dimension the drawing states, and the reason line counts the 560 of them whose
            // number is readable at this zoom. Two numbers with one name is the defect that
            // keeps coming back, so each one says what it counted.
            format!("{} بعد في الملف", Self::counted(c.dims)),
            format!("{} كلمة", Self::counted(c.words)),
            format!("{} طبقة", Self::counted(c.layers)),
            format!("{} مستوى", Self::counted(self.levels().len())),
        ];
        // A hatch is a fill and is not drawn as lines here, so its lines are the reader's count
        // and are named as one. Each line is in exactly one bucket, and the total is printed
        // beside them so the three can be added up on the screen.
        if c.hatch_lines > 0 {
            // counted() already isolates its number: wrapping it again put two marks round
            // every digit and the line read "\u{2066}\u{2066}960\u{2069}\u{2069}" in the log.
            parts.push(format!(
                "{} خط تظليل ({} في عنصر · {} ملتبس · {} مش عنصر)",
                Self::counted(c.hatch_lines),
                Self::counted(c.hatch_in_element),
                Self::counted(c.hatch_ambiguous),
                Self::counted(c.hatch_no_element)
            ));
        }
        // The bodies the solid view has, counted from the scene the page holds - and when there
        // are none, the reason on the same line. A page that read a drawing and built nothing
        // used to leave the reader to work out why; "مفيش رسمة" was worse than wrong, it said the
        // file was never opened when it was opened and refused. Main's order of 25 December.
        let bodies = {
            let mut ids: Vec<&str> = s
                .scene
                .quad_ids
                .iter()
                .map(|id| id.as_str())
                .filter(|id| !id.is_empty() && *id != "curved")
                .collect();
            ids.sort_unstable();
            ids.dedup();
            ids.len()
        };
        parts.push(format!("{} جسم", Self::counted(bodies)));
        if bodies == 0 {
            // Which refusals made it zero, by name and by count, and the candidates the sheet
            // writes for the storey it does not declare. The line says what is missing; it does
            // not say the drawing is missing.
            // The scene's own refusals, not the reader's: the reader refused elements it could not
            // read, and the scene refuses the ones it could not build. Two different lists, and
            // the one that explains a zero body is the second.
            let refused = |code: &str| s.scene.refusals.iter().filter(|r| r.code == code).count();
            let walls = refused("wall_height_unknown");
            let columns = refused("column_height_unknown");
            let facades = refused("facade_height_unknown") + refused("facade_detail_no_window_band");
            let candidates: Vec<String> = crate::core::geom::candidate_levels(&s.model)
                .iter()
                .map(|mm| Self::counted(format!("{mm:.0}")))
                .collect();
            let mut why = String::from("مفيش جسم: ");
            let mut said: Vec<String> = Vec::new();
            if walls > 0 { said.push(format!("{} حيطة ارتفاعها مش مقروء", Self::counted(walls))); }
            if columns > 0 { said.push(format!("{} عمود ارتفاعه مش مقروء", Self::counted(columns))); }
            if facades > 0 { said.push(format!("{} واجهة ارتفاعها مش مقروء", Self::counted(facades))); }
            if said.is_empty() { said.push("مفيش عنصر اتبنى".to_string()); }
            why.push_str(&said.join(" · "));
            if !candidates.is_empty() {
                why.push_str(&format!(
                    " — الرسمة مفيهاش مستوى بلان فوق المستوى ده، والمرشّحين {}: {} — وولا واحد منهم مستوى",
                    Self::counted(candidates.len()),
                    candidates.join(" · ")
                ));
            }
            parts.push(why);
        }
        if c.mismatch > 0 {
            parts.push(format!("{} بعد مش مطابق", Self::counted(c.mismatch)));
        }
        if let Some(ms) = self.read_ms {
            parts.push(format!("قرأ في {} مللي", Self::counted(ms)));
        }
        // Main's order of 25 December: a value outside its type's range is not that type. The
        // reader checks every element against the range its type has, and this line states the
        // ones that failed - the count is the reader's own, not recounted here. A type with
        // nothing out of range says nothing: a zero would read as "the drawing has no such
        // element", which is a different and false sentence.
        let kind = s.model.drawing_kind_ar();
        if !kind.is_empty() {
            parts.push(format!("نوع الرسمة: {kind}"));
        }
        // One part, not one part per type. The per-type row already says how many of that type
        // are outside their range, next to the type's own heading and its own count; three
        // "out of range (of N)" clauses on this line repeated those numbers in a second place
        // and made the line long enough that the wrap fell inside one of them - "35 باب بره
        // المدى (من 77)" was read on screen as two broken fragments. The strip names the types
        // that have any, and the count of each; the denominator stays on the type's own row.
        let outside: Vec<String> = s
            .model
            .ranges
            .iter()
            .filter(|r| r.out_of_range > 0)
            .map(|r| format!("{} {}", Self::counted(r.out_of_range), r.kind_ar()))
            .collect();
        if !outside.is_empty() {
            parts.push(format!("بره المدى: {}", outside.join(" · ")));
        }
        parts.join(" · ")
    }

    /// What the layers are doing, when they are doing something.
    pub fn layers_line(&self) -> String {
        let (visible, hidden, on, frozen) = self.layers.counts();
        let n = |v: usize| Self::isolated(v);
        let mut line = format!("{} ظاهر · {} مخفي · {} طبقة شغالة", n(visible), n(hidden), n(on));
        if frozen > 0 {
            line.push_str(&format!(" · {} مجمّد", n(frozen)));
        }
        let names = self.layers.hidden_names();
        if !names.is_empty() {
            line.push_str(&format!(" ({})", names.join(" · ")));
        }
        line
    }

    /// The line the command line shows before anything is typed into it.
    pub fn hint_line(&self) -> String {
        if self.command.is_empty() {
            "اكتب الأمر".to_string()
        } else {
            self.command.clone()
        }
    }

    pub fn take_command(&mut self) -> String {
        std::mem::take(&mut self.command)
    }
}

fn ignore_off_flags(off: usize, stated: usize) -> bool {
    stated > 0 && (off as u128) * 100 > (stated as u128) * 90
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The gate against its own output: a grouped count inside an isolated run is one number,
    /// not a number that starts after the comma. It refused every strip line this page printed.
    /// The gate asks where the digit is, not what character stands before it. Reading the
    /// character refused every identifier and every file name once they had been isolated
    /// correctly, because the mark sits before the letter, not before the first digit.
    #[test]
    fn the_gate_accepts_an_identifier_isolated_as_a_whole_and_refuses_a_split_number() {
        for line in ["\u{2066}W001\u{2069} حيطة", "\u{2066}26-3.dwg\u{2069}", "\u{2066}-29.70\u{2069} م"] {
            assert!(PageState::display_gate(line).is_ok(), "{line}");
        }
        assert!(PageState::display_gate("227 حيطة").is_err());
        // The isolation closed at the comma and the rest of the number is outside it.
        assert!(PageState::display_gate("\u{2066}27\u{2069},028").is_err());
    }

    /// The isolation and the gate agree: what the pass writes, the gate accepts.
    #[test]
    fn what_the_isolation_writes_the_gate_accepts() {
        for raw in ["حيطة W001", "26-3.dwg", "227 حيطة", "40.31 × 0.23 × 3.00 م", "-29.70 م"] {
            let line = PageState::isolate_numbers(raw);
            assert!(PageState::display_gate(&line).is_ok(), "{raw} -> {line:?}");
        }
    }

    /// One pass, and a second pass over its own output changes nothing: the page rebuilds some
    /// lines from lines it has already isolated, and every rebuild added another pair of marks.
    #[test]
    fn the_isolation_is_one_pass_and_a_comma_belongs_to_its_number() {
        assert_eq!(PageState::isolate_numbers("حيطة W001"), "حيطة \u{2066}W001\u{2069}");
        assert_eq!(PageState::isolate_numbers("27,028 عنصر"), "\u{2066}27,028\u{2069} عنصر");
        // A comma between two counts is a separator, not part of either number.
        let separated = "\u{2066}22909\u{2069}, \u{2066}359\u{2069}";
        assert_eq!(PageState::isolate_numbers(separated), separated);
        for raw in ["حيطة W001", "27,028 عنصر", separated, "26-3.dwg · 40.31 × 0.23"] {
            let once = PageState::isolate_numbers(raw);
            assert_eq!(PageState::isolate_numbers(&once), once, "{raw}");
        }
        // The typographic minus is a sign, so it travels inside the same run.
        assert_eq!(PageState::isolate_numbers("-29.70 م"), "\u{2066}-29.70\u{2069} م");
    }

    /// The isolation marks are not drawn, so they cost no width. Counting them made every
    /// isolated line half again as wide as the line it came from, and the height gate refused
    /// lines that had fitted before the isolation was added.
    /// An expression is one run. Three numbers and two multiplication signs written as three
    /// runs are laid out right to left in a right-to-left line, and the size reads backwards:
    /// the frame of run 52938795343 drew "40.31 × 0.23 × 3.00 م" as "3.00 × 0.23 × 40.31 م".
    #[test]
    fn a_size_is_one_run_so_the_numbers_keep_the_order_they_were_written_in() {
        assert_eq!(
            PageState::isolate_numbers("40.31 × 0.23 × 3.00 م"),
            "\u{2066}40.31 × 0.23 × 3.00\u{2069} م"
        );
        // Two counts that are not one expression stay two runs.
        assert_eq!(
            PageState::isolate_numbers("22909 عنصر · 359 كلمة"),
            "\u{2066}22909\u{2069} عنصر · \u{2066}359\u{2069} كلمة"
        );
        // And the gate refuses the shape that reads backwards, by name, so a builder that
        // writes the three runs itself cannot get past it.
        let split = "\u{2066}40.31\u{2069} × \u{2066}0.23\u{2069} × \u{2066}3.00\u{2069} م";
        assert!(PageState::display_gate(split).is_err());
        assert!(PageState::display_gate(&PageState::isolate_numbers(split)).is_ok());
    }

    #[test]
    fn the_isolation_marks_cost_no_width() {
        let plain = "22909 عنصر · 359 كلمة · 5 طبقة";
        let marked = PageState::isolate_numbers(plain);
        assert!((PageState::word_px(plain, 10.5) - PageState::word_px(&marked, 10.5)).abs() < 0.01);
        assert_eq!(
            PageState::wrapped_lines(plain, 200.0, 10.5),
            PageState::wrapped_lines(&marked, 200.0, 10.5)
        );
    }

    /// One missing close mark used to be able to turn the gate green for the rest of the line:
    /// the depth stayed above zero, so every number after the mark counted as isolated.
    #[test]
    fn an_isolation_that_was_never_closed_is_its_own_refusal() {
        let line = "\u{2066}W001 حيطة 227 م";
        assert!(PageState::display_gate(line).is_err());
        let repaired = PageState::isolate_numbers(line);
        assert!(PageState::display_gate(&repaired).is_ok(), "{repaired:?}");
        assert_eq!(repaired.matches('\u{2066}').count(), repaired.matches('\u{2069}').count());
    }

    /// A close with nothing open closes nothing, and keeping it put the next number outside a
    /// run that had already ended: "\u{2069}\u{2066}W001\u{2069}".
    #[test]
    fn a_close_with_nothing_open_is_dropped_and_the_next_number_is_still_isolated() {
        let fixed = PageState::isolate_numbers("\u{2069}W001");
        assert_eq!(fixed, "\u{2066}W001\u{2069}");
        assert!(PageState::display_gate(&fixed).is_ok());
        assert_eq!(PageState::isolate_numbers(&fixed), fixed);
    }

    #[test]
    fn a_grouped_count_inside_its_own_run_passes_the_gate() {
        let line = format!("{} خط · {} عنصر", PageState::counted(27028usize), PageState::counted(497usize));
        assert!(PageState::display_gate(&line).is_ok(), "{line}");
        // A bare number in an Arabic sentence is still refused.
        assert!(PageState::display_gate("227 حيطة").is_err());
    }

    #[test]
    fn only_more_than_ninety_percent_off_triggers_the_reported_exception() {
        assert!(!ignore_off_flags(0, 0));
        assert!(!ignore_off_flags(2, 50));
        assert!(!ignore_off_flags(45, 50));
        assert!(ignore_off_flags(46, 50));
        assert!(ignore_off_flags(55, 55));
    }

    #[test]
    fn file_visibility_is_a_default_and_details_is_a_reversible_preview() {
        let mut value = serde_json::json!({"model": demo(), "draw": [
            {"t":"line", "lay":"Off", "p":[[0,0],[10,0]]},
            {"t":"line", "lay":"Frozen", "p":[[0,1],[10,1]]},
            {"t":"line", "lay":"Unknown", "p":[[0,2],[10,2]]}
        ]});
        value["model"]["layers"] = serde_json::json!({
            "off":{"off":true}, "Frozen":{"off":false,"frozen":true}
        });
        let mut page = PageState::default();
        page.open(&value, "").unwrap();
        assert_eq!(page.visible_ink().iter().map(|s| s.layer.as_str()).collect::<Vec<_>>(), ["Unknown"]);
        page.reveal_layers = true;
        assert_eq!(page.visible_ink().len(), 3);
        page.reveal_layers = false;
        assert_eq!(page.visible_ink().len(), 1);
    }

    fn demo() -> Value {
        serde_json::from_str(crate::core::DEMO_JSON).unwrap_or(Value::Null)
    }

    /// Main's rule of 25 December: a strip line that is cut is a refusal, and the height comes
    /// from the sentence. The line that was cut on screen is the line this test refuses.
    #[test]
    fn a_strip_line_that_is_cut_is_refused_and_the_height_comes_from_the_sentence() {
        let short = "5,104 كيان · 1,509 شكل بلان · 560 بعد · 40 طبقة";
        assert!(PageState::strip_fits(short, 1176.0, 10.5, 30.0).is_ok());
        // The line that was drawn on one row on 25 December: the counters and the whole reason
        // shared a single row, so the end of the sentence was off the window.
        let long = "5104 بداية مش على الصفحة (1509 مرجع بلوك بيترسم بمحتواه، 769 نص مش هندسة، 2826 من نوع مش مسمّى) · 560 مقروءة · 0 مش مرسومة · مخطط · معماري · الوحدة من الملف: 1000 mm — الوحدة من الوحدة · 5104 بداية مش على الصفحة (1509 مرجع بلوك بيترسم بمحتواه، 769 نص مش هندسة، 2826 من نوع مش مسمّى) · 560 مقروءة · 0 مش مرسومة";
        let lines = PageState::wrapped_lines(long, 1176.0, 10.5);
        assert!(lines >= 2, "the line that was cut needs more than one line: {lines}");
        // One line's height cannot hold it: that is the frame 16 defect, and it is refused.
        assert!(PageState::strip_fits(long, 1176.0, 10.5, 14.0).is_err());
        // The height the sentence asks for holds it, and the refusal names the line it refused.
        assert!(PageState::strip_fits(long, 1176.0, 10.5, lines as f32 * 15.0).is_ok());
        let err = PageState::strip_fits(long, 1176.0, 10.5, 14.0).unwrap_err();
        assert!(err.contains("سطر مقطوع"), "{err}");
    }

    #[test]
    fn opening_a_drawing_fits_both_cameras_and_states_its_numbers() {
        let mut p = PageState::default();
        assert!(!p.has_drawing());
        p.open(&demo(), "").expect("the demo opens");
        assert!(p.has_drawing());
        assert_eq!(p.tab, Tab::Plan);
        assert_eq!(p.panel, Panel::Full);
        assert_eq!(p.section, Some(Section::View));
        assert!(p.view2d.extents[0] > 1.0);
        assert_eq!(p.view3d.hidden.len(), p.levels().len());
        // The strip states named counters, and each number is the field it names - not a
        // sentence about them. The wording changed by Main's order of 25 December, so this
        // assertion changed with the decision; the numbers are read back from the counts.
        let c = p.sheet.as_ref().expect("the demo is a sheet").counts;
        for want in [
            // The strip's first counter is named "خط" - the wording moved with Main's order of
            // 25 December and this assertion did not, so it was asking for a word the line no
            // longer carries and could never match.
            format!("{} خط", PageState::counted(c.ink)),
            format!("{} عنصر", PageState::counted(c.plan)),
            format!("{} بعد في الملف", PageState::counted(c.dims)),
            format!("{} طبقة", PageState::counted(c.layers)),
        ] {
            assert!(p.status.contains(&want), "the strip names {want}: {}", p.status);
        }
    }

    /// Main's order of 25 December: a sheet the page took with no body says the sheet's own name,
    /// "0 جسم" and the reason, and it never says "مفيش رسمة" - that sentence says the file was
    /// never opened, when the truth is that it was opened and refused.
    #[test]
    fn a_sheet_with_no_body_says_so_and_never_says_there_is_no_drawing() {
        let mut v = demo();
        // One level and no stated height anywhere: the drawing is there and nothing is built.
        if let Some(o) = v.as_object_mut() {
            o.insert("levels".into(), serde_json::json!([
                {"id": "L1", "name": "الدور الأرضي", "elevation": 0.0}
            ]));
            o.insert("storeys".into(), serde_json::json!([]));
            // Every element that could stand on its own height is removed too: the point of the
            // test is a drawing whose bodies are all refused for want of a storey, not a drawing
            // with a floor and two beams still standing.
            for key in ["columns", "beams", "foundations", "facades", "curved_walls", "stairs",
                        "plates", "hatch_areas", "hatch_fills"] {
                o.remove(key);
            }
            if let Some(walls) = o.get_mut("walls").and_then(|w| w.as_array_mut()) {
                for w in walls {
                    if let Some(w) = w.as_object_mut() {
                        w.insert("height".into(), Value::Null);
                        w.insert("level".into(), Value::String("L1".into()));
                    }
                }
            }
        }
        let mut p = PageState::default();
        p.open(&v, "").expect("the drawing opens");
        assert!(p.has_drawing(), "the page took the sheet");
        let line = p.counts_line();
        assert!(!line.contains("مفيش رسمة"), "the page says there is no drawing: {line}");
        assert!(
            line.contains(&format!("{} جسم", PageState::counted(0))),
            "the line counts the bodies it has: {line}"
        );
        assert!(line.contains("مفيش جسم"), "the line says why nothing was built: {line}");
        assert_ne!(p.drawing_name(), "مفيش رسمة", "the sheet's own name is shown");
    }

    #[test]
    fn a_refused_read_leaves_the_drawing_that_was_already_open() {
        let mut p = PageState::default();
        p.open(&demo(), "").expect("the demo opens");
        let before = p.status.clone();
        p.fail(PageError::from_reader("not_found", "there is no file at C:/x.dwg"));
        assert!(p.has_drawing());
        assert!(p.refusal.is_some());
        assert!(p.status.starts_with("not_found"));
        assert_ne!(p.status, before);
    }

    #[test]
    fn the_panel_button_walks_between_the_drawing_alone_and_everything() {
        let mut p = PageState::default();
        assert_eq!(p.toggle_panel(), Panel::Clean);
        assert!(!p.panel_shows_column());
        assert_eq!(p.toggle_panel(), Panel::Full);
        p.select("w1", "حائط", "W-1");
        assert_eq!(p.panel, Panel::Selection);
        assert!(p.clear_selection());
        assert_eq!(p.panel, Panel::Full);
    }

    #[test]
    fn one_section_is_open_at_a_time_and_pressing_it_again_closes_it() {
        let mut p = PageState::default();
        assert!(p.open_section(Section::Layers));
        assert_eq!(p.section, Some(Section::Layers));
        assert!(!p.open_section(Section::Layers));
        assert_eq!(p.section, None);
        assert!(p.open_section(Section::Measure));
        assert_eq!(p.section, Some(Section::Measure));
    }

    #[test]
    fn closing_the_page_keeps_its_shape_for_the_next_drawing() {
        let mut p = PageState::default();
        p.open(&demo(), "").expect("opens");
        p.open_section(Section::Layers);
        p.set_tab(Tab::Solid);
        p.close();
        assert!(!p.has_drawing());
        assert_eq!(p.section, Some(Section::Layers));
        assert_eq!(p.tab, Tab::Solid);
        assert_eq!(p.status, "مفيش رسمة");
    }

    #[test]
    fn every_section_has_a_name_in_both_languages_and_an_index_that_comes_back() {
        for (i, s) in Section::ALL.iter().enumerate() {
            assert_eq!(s.index(), i);
            assert_eq!(Section::from_index(i), Some(*s));
            assert!(!s.ar().is_empty() && !s.en().is_empty());
        }
        assert_eq!(Section::from_index(12), None);
    }
}
