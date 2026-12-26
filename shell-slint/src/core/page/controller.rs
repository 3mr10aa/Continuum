//! Runtime bridge between the 82-row palette, the page state, the rasteriser and the log.
//!
//! This module deliberately owns no Slint types. The shell calls one controller for a row,
//! a typed command, a pointer gesture or a render; the same row and executor are used by every
//! entry path. Declared rows stay visible and return their authored reason without attempting
//! to mutate a drawing. A running executor remains active only while it explicitly asks for
//! more input.

use serde_json::Value;

use super::history::{Kind as LogKind, Log};
use super::overlay::Overlay;
use super::palette::exec::{self, Input, Outcome};
use super::palette::keys::{Did, Keys};
use super::palette::{self, Ready, Resolved, Tool};
use super::state::{PageState, Section, Tab};
use super::PageError;
use crate::core::raster::{self, Frame, Label};

/// The visible answer returned to the shell after a command or an input gesture.
#[derive(Debug, Clone, PartialEq)]
pub enum CommandResult {
    Done { number: u8, name: &'static str, line: String },
    Needs { number: u8, name: &'static str, line: String },
    Blocked { number: u8, name: &'static str, reason: &'static str },
    Ambiguous { input: String, keys: Vec<&'static str> },
    Unknown { input: String },
    Refused { number: u8, name: &'static str, line: String },
}

impl CommandResult {
    pub fn line(&self) -> String {
        match self {
            Self::Done { line, .. } | Self::Needs { line, .. } | Self::Refused { line, .. } => line.clone(),
            Self::Blocked { reason, .. } => (*reason).to_string(),
            Self::Ambiguous { keys, .. } => format!("أكتر من أمر: {}", keys.join(" · ")),
            Self::Unknown { input } => format!("مش أمر: {input}"),
        }
    }

    pub fn is_done(&self) -> bool {
        matches!(self, Self::Done { .. })
    }
}

/// The controller is the one mutable owner of the new Core page's runtime state.
#[derive(Debug, Clone, Default)]
pub struct Controller {
    pub page: PageState,
    pub overlay: Overlay,
    pub log: Log,
    pub keys: Keys,
    /// Executor that is waiting for a point, drag or row selection.
    active_exec: Option<&'static str>,
    active_tool: Option<u8>,
    gesture_start: Option<[f32; 2]>,
    /// The plan shapes the last render drew, kept so the picker is asked about the drawing that
    /// is on screen. `plan_shapes()` answers with the plan only while the sheet has no ink of
    /// its own, so on every frame after the first it answered with an empty list and every
    /// click missed - the picker was asked about a drawing that was not the one being shown.
    pub last_shapes: Vec<crate::core::geom::PlanShape>,
}

impl Controller {
    pub fn new() -> Self { Self::default() }

    /// Open exactly the reader answer supplied by the engine or the bundled demo.
    pub fn open(&mut self, answer: &Value, sheet: &str) -> Result<(), PageError> {
        self.page.open(answer, sheet)?;
        // The frame harness opens the record by name rather than by clicking: the table is a
        // screen, and a screen that can only be reached by a mouse is a screen no photograph
        // proves.
        if std::env::var("PROTO_CORE_PROFILE").is_ok() {
            self.page.set_tab(super::Tab::Profile);
        }
        self.active_exec = None;
        self.active_tool = None;
        self.gesture_start = None;
        self.overlay.clear();
        self.keys.clear();
        self.log.push(String::new(), LogKind::Read, self.page.counts_line());
        self.log.take_engine(answer);
        Ok(())
    }

    pub fn fail(&mut self, error: PageError) {
        self.page.fail(error.clone());
        self.log.push(String::new(), LogKind::Refusal, error.line());
        self.active_exec = None;
        self.active_tool = None;
        self.overlay.clear();
    }

    pub fn active_tool(&self) -> Option<u8> { self.active_tool }
    pub fn active_exec(&self) -> Option<&'static str> { self.active_exec }
    pub fn tool_rows(&self, section: Section) -> Vec<&'static Tool> { palette::in_section(section) }
    pub fn tools() -> &'static [Tool; 82] { &palette::TOOLS }

    pub fn set_view(&mut self, width: f32, height: f32) {
        self.page.set_view(width, height);
    }

    pub fn set_tab(&mut self, tab: Tab) {
        self.page.set_tab(tab);
        self.page.say(tab.ar());
    }

    pub fn toggle_section(&mut self, section: Section) -> bool {
        self.page.open_section(section)
    }

    pub fn toggle_panel(&mut self) -> super::state::Panel { self.page.toggle_panel() }

    /// Execute the selected row by its stable table number. The number, not a display label,
    /// is the identity passed from a UI row; the executor comes only from that table row.
    pub fn run_tool(&mut self, number: u8) -> CommandResult {
        let Some(tool) = palette::by_number(number) else {
            let input = number.to_string();
            self.log.push(String::new(), LogKind::Refusal, format!("أداة غير موجودة: {input}"));
            return CommandResult::Unknown { input };
        };
        // A command press selects its owning section; it must not close that section when
        // the same tool is pressed twice in a row.
        self.page.section = Some(tool.section);
        match tool.ready {
            Ready::Declared { why } => {
                self.active_exec = None;
                self.active_tool = None;
                self.overlay.clear_hint();
                self.page.say(why);
                self.log.push(String::new(), LogKind::Refusal, format!("{} · {why}", tool.ar));
                CommandResult::Blocked { number: tool.n, name: tool.en, reason: why }
            }
            Ready::Run { exec: executor } => {
                self.active_exec = Some(executor);
                self.active_tool = Some(tool.n);
                self.execute(Input::default(), tool)
            }
        }
    }

    /// Submit a command from the command line. Resolution uses the table's exact/unique-prefix
    /// rules; ambiguous prefixes are always shown to the user and never guessed.
    pub fn submit(&mut self, line: &str) -> CommandResult {
        let entered = line.trim().to_string();
        if entered.is_empty() {
            return CommandResult::Unknown { input: entered };
        }
        let resolved = palette::resolve(&entered);
        for c in entered.chars() { self.keys.type_char(c); }
        let _did = self.keys.enter();
        self.page.command.clear();
        match resolved {
            Resolved::Found(tool) => self.run_tool(tool.n),
            Resolved::Ambiguous(keys) => {
                self.active_exec = None;
                self.active_tool = None;
                let msg = format!("أكتر من أمر: {}", keys.join(" · "));
                self.page.say(msg);
                self.log.push(String::new(), LogKind::Refusal, format!("بادئة ملتبسة: {entered}"));
                CommandResult::Ambiguous { input: entered, keys }
            }
            Resolved::None => {
                self.active_exec = None;
                self.active_tool = None;
                self.page.say(format!("مش أمر: {entered}"));
                self.log.push(String::new(), LogKind::Refusal, format!("أمر غير معروف: {entered}"));
                CommandResult::Unknown { input: entered }
            }
        }
    }

    /// Handle a shortcut exactly as authored in the 82-row table.
    pub fn shortcut(&mut self, chord: &str) -> CommandResult {
        match palette::resolve(chord) {
            Resolved::Found(tool) => self.run_tool(tool.n),
            Resolved::Ambiguous(keys) => CommandResult::Ambiguous { input: chord.to_string(), keys },
            Resolved::None => CommandResult::Unknown { input: chord.to_string() },
        }
    }

    /// Continue a tool that explicitly asked for input. Coordinates are in logical pixels;
    /// this function converts them to model millimetres using the active 2D camera.
    pub fn pointer_pixels(
        &mut self,
        at_px: Option<[f32; 2]>,
        drag_px: Option<([f32; 2], [f32; 2])>,
        delta_px: [f32; 2],
        index: Option<usize>,
    ) -> Option<CommandResult> {
        let executor = self.active_exec?;
        let number = self.active_tool?;
        let tool = palette::by_number(number)?;
        let (w, h) = self.page.view;
        let at = at_px.map(|p| self.page.view2d.model_point(p[0], p[1], w, h));
        let drag = drag_px.map(|(a, b)| (
            self.page.view2d.model_point(a[0], a[1], w, h),
            self.page.view2d.model_point(b[0], b[1], w, h),
        ));
        let input = Input { at, drag, delta: delta_px, index };
        debug_assert_eq!(tool.ready.exec(), executor);
        Some(self.execute(input, tool))
    }

    /// A wheel gesture is routed through the same executor that owns the active row. For a
    /// regular page zoom, the shell should invoke ZI/ZO or use the camera wheel API itself.
    pub fn cancel_active(&mut self) -> String {
        self.active_exec = None;
        self.active_tool = None;
        self.keys.escape();
        self.page.measure = None;
        self.page.dim_kind = None;
        self.page.dim_points.clear();
        let removed = self.overlay.clear();
        let line = if removed > 0 { format!("اتلغى الأمر واتشالت {removed} علامة/شكل مؤقت") } else { "اتلغى الأمر".to_string() };
        self.page.say(line.clone());
        line
    }

    fn execute(&mut self, input: Input, tool: &'static Tool) -> CommandResult {
        let Ready::Run { exec: executor } = tool.ready else {
            unreachable!("declared rows never reach execute")
        };
        let outcome = exec::run(executor, &mut self.page, &mut self.overlay, input);
        let line = outcome.line();
        self.page.say(line.clone());
        match outcome {
            Outcome::Done(line) => {
                self.active_exec = None;
                self.active_tool = None;
                self.overlay.clear_hint();
                self.log.push(String::new(), LogKind::Tool, format!("{} [{}] · {line}", tool.ar, tool.key));
                CommandResult::Done { number: tool.n, name: tool.en, line }
            }
            Outcome::Needs(waiting) => {
                self.overlay.set_hint(waiting);
                self.log.push(String::new(), LogKind::Tool, format!("{} [{}] · مستني · {waiting}", tool.ar, tool.key));
                CommandResult::Needs { number: tool.n, name: tool.en, line }
            }
            Outcome::Refused(reason) => {
                self.active_exec = None;
                self.active_tool = None;
                self.overlay.clear_hint();
                self.log.push(String::new(), LogKind::Refusal, format!("{} [{}] · {reason}", tool.ar, tool.key));
                CommandResult::Refused { number: tool.n, name: tool.en, line }
            }
            Outcome::Missing(name) => {
                self.active_exec = None;
                self.active_tool = None;
                self.log.push(String::new(), LogKind::Refusal, format!("{} · executor missing: {name}", tool.en));
                CommandResult::Refused { number: tool.n, name: tool.en, line }
            }
        }
    }

    /// Render the page's own model plan and its actual drawing ink.
    pub fn render_plan(&mut self, width: u32, height: u32) -> Option<(Frame, Vec<Label>)> {
        if !self.page.has_drawing() || width == 0 || height == 0 { return None; }
        self.page.set_view(width as f32, height as f32);
        #[cfg(feature = "frames")]
        {
            // The gate's own zoom, once, where the view has a size: the text on a sheet comes
            // back when the person zooms, and the frame that proves it needs the zoom applied
            // before the first render, not after it.
            static ZOOMED: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);
            if let Ok(z) = std::env::var("PROTO_CORE_ZOOM") {
                if !ZOOMED.swap(true, std::sync::atomic::Ordering::Relaxed) {
                    if let Ok(f) = z.trim().parse::<f32>() {
                        let (w, h) = (width as f32, height as f32);
                        self.page.view2d.zoom_at(f, w / 2.0, h / 2.0, w, h);
                    }
                }
            }
        }
        self.page.rebuild_aids();
        let shapes = self.page.plan_shapes();
        self.last_shapes = shapes.clone();
        let mut ink = if self.page.show_sheet_ink { self.page.page_ink() } else { Vec::new() };
        ink.extend(self.overlay.shapes(self.page.view2d.span));
        // No word is drawn wider than the canvas. A word whose height in the file makes it
        // larger than the whole view is not a label, it is a slab over the drawing - 580 of
        // them were drawn at 2048 px on a 1000 px canvas. The height is capped at the view's
        // own span, the widest a word can be and still be a word, and the count is printed
        // rather than left to be noticed.
        let mut capped = 0usize;
        {
            let span = self.page.view2d.span.max(1e-6);
            for sh in ink.iter_mut() {
                if sh.label.is_empty() || sh.height <= 0.0 { continue; }
                if sh.height > span { sh.height = span; capped += 1; }
            }
        }
        if capped > 0 && std::env::var("PROTO_GATE_COUNTERS").is_ok() {
            eprintln!("page-cap: {capped} words taller than the view, capped to its span {:.1} mm", self.page.view2d.span);
        }
        let args = self.page.plan_args(&shapes, &ink);
        if std::env::var("PROTO_GATE_COUNTERS").is_ok() {
            // The height at the boundary: what the page hands the renderer, word by word.
            // A word drawn 2048 px wide is either a double multiply inside the renderer or a
            // word the file states as enormous; the height here says which, before the frame.
            let mut hs: Vec<f32> = args.sheet.iter().filter(|s| !s.label.is_empty() && s.height > 0.0).map(|s| s.height).collect();
            hs.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
            let pick = |q: f32| if hs.is_empty() { 0.0 } else { hs[((hs.len() - 1) as f32 * q) as usize] };
            eprintln!(
                "page-hand: words={} height_mm p50={:.2} p99={:.2} max={:.2} over_50mm={} span={:.1} px_per_mm={:.3}",
                hs.len(), pick(0.5), pick(0.99), pick(1.0),
                hs.iter().filter(|h| **h > 50.0).count(),
                self.page.view2d.span,
                if self.page.view2d.span > 0.0 { width as f32 / self.page.view2d.span } else { 0.0 },
            );
        }
        let (frame, labels, outside, kept, hidden) = raster::plan_frame(width, height, &args);
        // A label larger than the canvas is not a label: it is a slab drawn over the sheet.
        // It is dropped here, where the page decides what it hands to the shell, and counted -
        // a rule that removes something and says nothing is the kind of silence this project
        // refuses. 580 words came back at 2048 px on a 1000 px canvas.
        let labels = {
            let cw = frame.width as f32;
            let before = labels.len();
            let kept_labels: Vec<Label> = labels.into_iter().filter(|l| l.size <= cw).collect();
            let dropped = before - kept_labels.len();
            if dropped > 0 && std::env::var("PROTO_GATE_COUNTERS").is_ok() {
                eprintln!("page-drop: {dropped} labels larger than the {cw:.0} px canvas, dropped (of {before})");
            }
            kept_labels
        };
        // The words, counted where they are decided: how many the frame wrote, how many it
        // left out because at this scale they are under six pixels, and the shapes in and out
        // of the sheet. The old screen's frame on this file was 769 words of 5104 - the same
        // three numbers have to come out of here or the difference gets explained line by line.
        if std::env::var("PROTO_GATE_COUNTERS").is_ok() {
            // Is the word drawn at the height the file gives it, or is there a pixel floor?
            // The file's own height times this frame's own millimetres-per-pixel is what the
            // word should measure; the label's size is what is drawn. A constant size, or a
            // size that never falls below some number, is a floor - and a floor is what makes
            // every word wider than its own place and draws it into its neighbour.
            let px_per_mm = if self.page.view2d.span > 0.0 {
                width as f32 / self.page.view2d.span
            } else { 0.0 };
            let mut sizes: Vec<f32> = labels.iter().map(|l| l.size).collect();
            sizes.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
            let pick = |q: f32| -> f32 {
                if sizes.is_empty() { 0.0 } else { sizes[((sizes.len() - 1) as f32 * q) as usize] }
            };
            eprintln!(
                "page-size: px_per_mm={px_per_mm:.4} label_size min={:.2} p50={:.2} p99={:.2} max={:.2} at_9={} at_6={}",
                pick(0.0), pick(0.5), pick(0.99), pick(1.0),
                labels.iter().filter(|l| (l.size - 9.0).abs() < 0.01).count(),
                labels.iter().filter(|l| (l.size - 6.0).abs() < 0.01).count(),
            );
            for sh in ink.iter().filter(|s| !s.label.is_empty()).take(10) {
                eprintln!(
                    "page-word: {:?} height_mm={:.3} expected_px={:.3}",
                    sh.label.chars().take(18).collect::<String>(),
                    sh.height,
                    sh.height * px_per_mm,
                );
            }
            for l in labels.iter().take(10) {
                eprintln!("page-label: {:?} drawn_px={:.3}", l.text.chars().take(18).collect::<String>(), l.size);
            }
            // A word is drawn only when its shape is one point: `draw_sheet` treats a shape
            // with two or more points as a line. If the words carry a label and two points,
            // they are drawn as lines and never as words - the page holds 769 words and writes
            // four. This line says which it is.
            let mut with_label = 0usize;
            let mut label_one_pt = 0usize;
            let mut label_many_pt = 0usize;
            let mut label_no_h = 0usize;
            for sh in ink.iter().filter(|s| !s.label.is_empty()) {
                with_label += 1;
                if sh.pts.len() == 1 { label_one_pt += 1; } else { label_many_pt += 1; }
                if sh.height <= 0.0 { label_no_h += 1; }
            }
            let one_model = ink.iter().filter(|s| !s.label.is_empty() && s.pts.len() == 1 && s.space == "model").count();
            let one_paper = ink.iter().filter(|s| !s.label.is_empty() && s.pts.len() == 1 && s.space == "paper").count();
            // A word bigger than the screen is not a word, it is a slab over the drawing.
            // How many cross the canvas, which ones, and the height the file states for them.
            let (cw, chh) = (frame.width as f32, frame.height as f32);
            let big: Vec<&Label> = labels.iter().filter(|l| l.size > cw).collect();
            eprintln!(
                "page-big: over_canvas={} canvas={:.0}x{:.0}",
                big.len(), cw, chh
            );
            for l in big.iter().take(5) {
                let src = ink.iter().find(|s| !s.label.is_empty() && s.label == l.text);
                match src {
                    Some(s) => eprintln!(
                        "page-big-word: {:?} drawn_px={:.1} file_height_mm={:.3} space={} rank={} pts={}",
                        l.text.chars().take(24).collect::<String>(), l.size, s.height, s.space, s.rank, s.pts.len()
                    ),
                    None => eprintln!(
                        "page-big-word: {:?} drawn_px={:.1} (no source shape found)",
                        l.text.chars().take(24).collect::<String>(), l.size
                    ),
                }
            }
            eprintln!(
                "page-text: labelled={with_label} one_point={label_one_pt} model={one_model} paper={one_paper} many_points={label_many_pt} no_height={label_no_h} ink={}",
                ink.len(),
            );
            eprintln!(
                "page-words: written={} of={} too_small={} labels={} shapes_in={} shapes_out={}",
                labels.len(),
                labels.len() + hidden,
                hidden,
                labels.len(),
                kept,
                outside,
            );
        }
        if std::env::var("PROTO_GATE_COUNTERS").is_ok() {
            // The paper: is it drawn at all, and does it reach a pixel? A shape in the list is
            // not a pixel. The band is the outer edge of the frame the page is fitted to, where
            // the sheet's own border sits; ink there is the border, and zero there is a border
            // that never drew.
            let mut ranks = [0usize; 9];
            for sh in ink.iter().filter(|s| s.space == "paper") {
                ranks[(sh.rank as usize).min(8)] += 1;
            }
            let (w, h) = (frame.width as usize, frame.height as usize);
            let mut ink_px = 0usize;
            for i in (0..frame.rgba.len()).step_by(4) {
                if frame.rgba[i + 3] > 150 { ink_px += 1; }
            }
            let band = (w / 40).max(2);
            let mut band_px = 0usize;
            for y in 0..h {
                for x in 0..w {
                    let edge = x < band || x + band >= w || y < band || y + band >= h;
                    if edge && frame.rgba[(y * w + x) * 4 + 3] > 150 { band_px += 1; }
                }
            }
            for sh in ink.iter().filter(|s| s.space == "paper").take(10) {
                let p = sh.pts.first().copied().unwrap_or([0.0, 0.0]);
                let q = self.page.view2d.screen_point(p, width as f32, height as f32);
                eprintln!(
                    "page-paper-word: file=({:.1},{:.1}) screen=({:.1},{:.1}) rank={} colour=({:.2},{:.2},{:.2})",
                    p[0], p[1], q[0], q[1], sh.rank, sh.color[0], sh.color[1], sh.color[2],
                );
            }
            eprintln!(
                "page-paper: paper_shapes={} ranks={:?} closed={} ink_px={} band_px={} frame={}x{}",
                ink.iter().filter(|s| s.space == "paper").count(),
                ranks,
                ink.iter().filter(|s| s.space == "paper" && s.closed).count(),
                ink_px, band_px, w, h,
            );
        }
        Some((frame, labels))
    }

    /// Render the 3D scene from the same Sheet the plan reads; hidden levels are passed as
    /// indices rather than copied geometry.
    pub fn render_solid(&mut self, width: u32, height: u32) -> Option<Frame> {
        if !self.page.has_drawing() || width == 0 || height == 0 { return None; }
        self.page.set_view(width as f32, height as f32);
        let sheet = self.page.sheet.as_ref()?;
        let scene = &sheet.scene;
        let elevs = self.page.elevations();
        let hidden = self.page.view3d.hidden.iter().enumerate()
            .filter_map(|(i, hidden)| if *hidden { Some(i) } else { None })
            .collect::<Vec<_>>();
        let args = self.page.solid_args(scene, &elevs, &hidden);
        let started = std::time::Instant::now();
        let frame = raster::solid_frame(width, height, &args);
        if std::env::var("PROTO_GATE_COUNTERS").is_ok() {
            // Every element the model states, against the quads that came back with its id.
            // An element that goes into the renderer and never reaches a face is a silent
            // zero: four stairs were handed over and none was drawn, and nothing said so.
            // Counted per kind, by name, for every kind - not only the stairs.
            {
                let mut by_kind: std::collections::BTreeMap<String, (usize, usize)> =
                    std::collections::BTreeMap::new();
                let mut silent: Vec<String> = Vec::new();
                for el in &self.page.sheet.as_ref().map(|s| &s.model.elements).cloned().unwrap_or_default() {
                    let quads = scene.quad_ids.iter().filter(|q| **q == el.id).count();
                    let key = if el.kind_ar.is_empty() { el.kind_en.clone() } else { el.kind_ar.clone() };
                    let e = by_kind.entry(key).or_insert((0, 0));
                    e.0 += 1;
                    if quads > 0 { e.1 += 1; } else if silent.len() < 12 { silent.push(el.id.clone()); }
                }
                let total: usize = by_kind.values().map(|v| v.0).sum();
                let drawn: usize = by_kind.values().map(|v| v.1).sum();
                eprintln!(
                    "page-solid-elements: total={total} drawn={drawn} silent={} by_kind={:?} first_silent={:?}",
                    total - drawn, by_kind, silent
                );
                // An opening with no face of its own is not silent when the wall that hosts it
                // is cut around it: the hole is in the wall's own face. The count says which
                // ones are represented that way, and how many walls carry a hole at all.
                if let Some(sheet) = self.page.sheet.as_ref() {
                    let wall_ids: std::collections::BTreeSet<&str> =
                        sheet.model.walls.iter().map(|w| w.id.as_str()).collect();
                    let hosted: Vec<&crate::core::geom::Opening> = sheet
                        .model
                        .openings
                        .iter()
                        .filter(|o| wall_ids.contains(o.host.as_str()))
                        .collect();
                    let mut hosts: std::collections::BTreeSet<&str> = std::collections::BTreeSet::new();
                    for o in &hosted {
                        hosts.insert(o.host.as_str());
                    }
                    // The ones that are neither in a wall nor have a face of their own: named,
                    // with the wall they say hosts them and whether that wall is one of the
                    // model's own. One reason written once beats eight unexplained zeros.
                    let mut lonely: Vec<String> = Vec::new();
                    for o in &sheet.model.openings {
                        let own = scene.quad_ids.iter().filter(|q| **q == o.id).count();
                        let in_wall = wall_ids.contains(o.host.as_str());
                        if own == 0 && !in_wall && lonely.len() < 10 {
                            lonely.push(format!(
                                "{} host={:?} host_is_a_model_wall={} offset={:.0}",
                                o.id, o.host, in_wall, o.offset
                            ));
                        }
                    }
                    eprintln!("page-openings-lonely: {:?}", lonely);
                    eprintln!(
                        "page-openings: total={} represented_in_wall={} walls_with_holes={} of {} walls · silent={}",
                        sheet.model.openings.len(),
                        hosted.len(),
                        hosts.len(),
                        sheet.model.walls.len(),
                        sheet.model.openings.len() - hosted.len(),
                    );
                }
            }
            // What the solid drew, from the things themselves: the groups in the scene, the
            // faces they hold, the levels, and how long the frame took. A number that says
            // "3D works" is not a number; these are.
            let verts = scene.vertices.len();
            let quads = scene.quad_face.len();
            let ids: usize = scene.quad_ids.iter().filter(|s| !s.is_empty()).count();
            let hidden_n = hidden.len();
            let mut ink_px = 0usize;
            for i in (0..frame.rgba.len()).step_by(4) {
                if frame.rgba[i + 3] > 8 { ink_px += 1; }
            }
            eprintln!(
                "page-solid: vertices={verts} quads={quads} named={ids} levels={} hidden={hidden_n} px={ink_px} ms={} frame={}x{}",
                elevs.len(),
                started.elapsed().as_millis(),
                frame.width, frame.height,
            );
        }
        Some(frame)
    }

    /// The record the shell draws, from the page's own sheet: every element by number, kind
    /// and level, with its fields under it. The shell's panel already exists; what changes is
    /// where the rows come from - the page's model, not a second copy of it in the old Core.
    /// The engineering table: every element the model holds, grouped by the type the reader gave
    /// it, with the numbers the record carries and a mark on every element the reader found
    /// outside its type's range.
    ///
    /// Main's order of 25 December: the table lives in the page, not in a file beside it, and Amr
    /// reads it before he looks at the drawing. Every number here is a field of the record; a type
    /// with no element in the file is not printed as a zero, it is not printed at all.
    pub fn table_rows(&self) -> Vec<crate::core::Row> {
        let Some(sheet) = self.page.sheet.as_ref() else { return Vec::new() };
        let all = super::record::rows(sheet);
        let range_of = |kind: &str| sheet.model.ranges.iter().find(|r| r.kind_en == kind);
        // The height each wall body was actually built from, kept by the scene: the table's
        // volume reads this and not the element record's own field, so one number has one source.
        let built: std::collections::HashMap<&str, (f32, f32, &str, &str)> = sheet
            .scene
            .wall_heights
            .iter()
            .map(|(id, base, top, from, to)| (id.as_str(), (*base, *top, from.as_str(), to.as_str())))
            .collect();
        let outside: std::collections::HashMap<&str, &str> = sheet
            .model
            .range_rows
            .iter()
            .map(|r| (r.id.as_str(), r.suggested.as_str()))
            .collect();
        let order: [(&str, &str, &str); 8] = [
            ("Wall", "حيطة", "wall"),
            ("Column", "عمود", "column"),
            ("Beam", "كمرة", "beam"),
            ("Opening", "فتحة", ""),
            ("Slab", "بلاطة", ""),
            ("Stair", "سلم", ""),
            ("Foundation", "أساس", ""),
            ("Room", "غرفة", ""),
        ];
        let mut out: Vec<crate::core::Row> = Vec::new();
        let mut elements = 0usize;
        // The types are the groups this loop printed, not every header-coloured row: the two
        // explanation lines above a group are not types, and counting them as one was a second
        // number wearing the name of the first.
        let mut types = 0usize;
        // Why a size is missing, said once above the table. A dash repeated on 227 rows is not an
        // explanation, and a volume filled in with an invented height is the defect this whole
        // round exists to remove: a size the drawing does not state is "مش ممكن" with its reason.
        let unread = |code: &str| {
            sheet.scene.refusals.iter().filter(|r| r.code == code).count()
        };
        let walls_h = unread("wall_height_unknown");
        let cols_h = unread("column_height_unknown");
        let openings_h = unread("opening_height_unstated");
        if walls_h + cols_h + openings_h > 0 {
            let mut said: Vec<String> = Vec::new();
            if walls_h > 0 {
                // The walls that need the height are counted by the two names the rows below
                // already use: an interior wall and a facade are not one number, and this line
                // said "227 walls" over a table whose interior row said 187 - the 40 facades
                // were inside the count and outside its name. The reader's own two counts are
                // the source; the record's rows are the fallback for a model that has neither.
                let lengths = |name: &str| {
                    sheet
                        .model
                        .wall_lengths
                        .iter()
                        .find(|(n, ..)| n == name)
                        .map(|(_, walls, ..)| *walls)
                        .unwrap_or(0)
                };
                let (interior, facade, curved) =
                    (lengths("interior"), lengths("facade"), lengths("curved"));
                if interior > 0 && facade > 0 && curved > 0 {
                    // The total, and nothing else: this row's own column holds one line, and the
                    // three names written here ran into the sentence beside it. The names are on
                    // the wall line above, in the same order, with the same numbers.
                    said.push(format!("{} حيطة", interior + facade + curved));
                } else if interior > 0 && facade > 0 {
                    // One number with both names, not two numbers in a column that holds one:
                    // "187 walls . 40 facades" ran past the row's own column and the sentence
                    // beside it was drawn over the tail of it. The rows below break the total
                    // down; this line only has to stop calling 227 "walls".
                    said.push(format!("{} حيطة وواجهة", interior + facade));
                    // "خانة واحدة:" left the row for the sentence beside it, which already says
                    // the value is written once and applies to the whole project. The row's own
                    // column is one line wide, and the longer it got the closer its last word sat
                    // to the first word of the sentence - two sentences reading as one.
                } else if interior > 0 {
                    said.push(format!("{interior} حيطة"));
                } else {
                    let counted = all.iter().filter(|r| r.kind_en == "Wall" && r.fields.iter()
                        .any(|(k, v)| k == "الشكل" && v == "wall")).count();
                    said.push(format!("{} حيطة", if counted == 0 { walls_h } else { counted }));
                }
            }
            if cols_h > 0 {
                said.push(format!("{cols_h} عمود"));
            }
            if openings_h > 0 {
                said.push(format!("{openings_h} فتحة"));
            }
            out.push(crate::core::Row {
                kind: 0,
                a: format!("محتاج ارتفاع الدور — {}", said.join(" · ")),
                b: "الرسمة مفيهاش ارتفاع دور، فمفيش جسم بيتبنى؛ اكتبه مرة واحدة ويتطبق على المشروع كله — والمساحة محسوبة من السماكة × الطول"
                    .to_string(),
                c: String::new(),
                // 9: a sentence that needs two lines and takes a number in the row itself.
                tint: 9,
            });
        }
        // The four rows the reader states, printed as it states them: a wall, a facade and an arc
        // are not one number, and a total nobody summed in code is how two people added the same
        // column wrong in the same hour. `solid` is the ink, `through` is the wall.
        let iso = super::state::PageState::isolated;
        let mut totals: Option<(f32, f32)> = None;
        for (name, walls, solid, through, openings, opening_len) in sheet.model.wall_lengths.iter() {
            // The total the rows are added up to, summed by the reader, printed as its own row:
            // the line below says the total includes all three, and a sentence that points at a
            // number nobody drew is a sentence pointing at nothing.
            if name == "totals" {
                totals = Some((*solid, *through));
                continue;
            }
            if *walls == 0 {
                continue;
            }
            // A facade's glazing is not its openings: the 32 panels are 87,680 mm, and the bands
            // between them are another 27,760 mm of the same glass. "32 openings . 115,440" paired
            // a count of panels with a length that covers 36 bays.
            let bays = sheet.model.facade_glazed_bays;
            let b = if name == "curved" {
                format!("خلال الفتحات {} مم · مفيش صلب: القوس طول واحد", iso(*through as usize))
            } else if name == "facade" && bays > 0.5 {
                format!(
                    "صلب {} مم · خلال الفتحات {} مم · {} شباك {} مم · بيّات من غير شباك {} مم",
                    iso(*solid as usize), iso(*through as usize), iso(*openings),
                    iso((*opening_len - bays) as usize), iso(bays as usize)
                )
            } else if name == "interior" && sheet.model.openings_without_a_host > 0 {
                // A count of 66 where the file states 77 doors is not a count that does not add
                // up: 11 doors are drawn with no wall carrying them, and the reader does not put
                // a width into a wall that is not there. The number stays the count of what was
                // measured, and the reason sits beside it instead of being left to be guessed.
                format!(
                    "صلب {} مم · خلال الفتحات {} مم · {} فتحة {} مم · {} فتحة بلا مضيف مش محسوبة",
                    iso(*solid as usize), iso(*through as usize), iso(*openings),
                    iso(*opening_len as usize), iso(sheet.model.openings_without_a_host)
                )
            } else {
                format!(
                    "صلب {} مم · خلال الفتحات {} مم · {} فتحة {} مم",
                    iso(*solid as usize), iso(*through as usize), iso(*openings), iso(*opening_len as usize)
                )
            };
            out.push(crate::core::Row {
                kind: 0,
                a: format!("{} · {}", name, iso(*walls)),
                b,
                c: String::new(),
                tint: 9,
            });
        }
        if let Some((solid, through)) = totals {
            out.push(crate::core::Row {
                kind: 0,
                a: "المجموع".to_string(),
                b: format!(
                    "صلب {} مم · خلال الفتحات {} مم · التلاتة مع بعض، والمنحنية مرة واحدة",
                    iso(solid as usize), iso(through as usize)
                ),
                c: String::new(),
                tint: 9,
            });
        }
        if !sheet.model.openings_are.is_empty() {
            out.push(crate::core::Row {
                kind: 0,
                a: format!("الفتحات ممثّلة: {}", sheet.model.openings_are),
                b: "الصلب = الحبر بعد خصم الفتحات المستضافة · خلال الفتحات = الحيطة كاملة"
                    .to_string(),
                c: String::new(),
                tint: 9,
            });
        }
        for (en, ar, key) in order {
            let group: Vec<&super::record::ElementRow> =
                all.iter().filter(|r| r.kind_en == en).collect();
            if group.is_empty() {
                continue;
            }
            types += 1;
            // The heading says how many, and how many of those are not what they were called.
            // The summary block: what an engineer reads before any element row. A count alone is
            // not a quantity, so the block carries the spread, the total length, the area the
            // elements actually cover, and the volume - or the reason there is no volume.
            let num = |e: &super::record::ElementRow, k: &str| -> Option<f32> {
                e.fields
                    .iter()
                    .find(|(kk, _)| kk == k)
                    .and_then(|(_, v)| v.trim().parse::<f32>().ok())
            };
            let mut parts: Vec<String> = vec![format!("{} عنصر", group.len())];
            let thick: Vec<f32> = group.iter().filter_map(|e| num(e, "السماكة")).collect();
            let lens: Vec<f32> = group.iter().filter_map(|e| num(e, "الطول")).collect();
            let heights: Vec<f32> = group.iter().filter_map(|e| num(e, "الارتفاع")).collect();
            if !thick.is_empty() {
                let lo = thick.iter().cloned().fold(f32::INFINITY, f32::min);
                let hi = thick.iter().cloned().fold(0.0f32, f32::max);
                parts.push(format!("سماكة {lo:.0}–{hi:.0} مم"));
            }
            if !lens.is_empty() {
                parts.push(format!("مجموع الأطوال {:.0} مم", lens.iter().sum::<f32>()));
            }
            let pairs: Vec<(f32, f32)> = group
                .iter()
                .filter_map(|e| Some((num(e, "السماكة")?, num(e, "الطول")?)))
                .collect();
            if !pairs.is_empty() {
                let area: f32 = pairs.iter().map(|(t, l)| t * l).sum();
                parts.push(format!("المساحة {:.2} م² (سماكة × طول)", area / 1_000_000.0));
                // The volume is the bodies' volume: each wall's own height from the scene, and
                // the two levels that height was measured between, said on the row. A wall with
                // no body has no height, and the row names how many rather than printing a zero.
                let mut vol = 0.0f64;
                let mut without = 0usize;
                let mut pairs: Vec<(String, String)> = Vec::new();
                for e in &group {
                    match (built.get(e.id.as_str()), num(e, "السماكة"), num(e, "الطول")) {
                        (Some((base, top, from, to)), Some(t), Some(l)) => {
                            vol += (t as f64) * (l as f64) * ((*top - *base) as f64);
                            let pair = (from.to_string(), to.to_string());
                            if !pairs.contains(&pair) { pairs.push(pair); }
                        }
                        _ => without += 1,
                    }
                }
                if without > 0 {
                    parts.push(format!("الحجم مش ممكن: {without} حيطة بلا جسم"));
                } else if !pairs.is_empty() {
                    let said: Vec<String> = pairs.iter()
                        .map(|(from, to)| format!("{from} → {to}"))
                        .collect();
                    parts.push(format!("الحجم {:.2} م³ (الارتفاع من منسوبين: {})",
                        vol / 1_000_000_000.0, said.join(" · ")));
                } else if heights.is_empty() {
                    parts.push("الحجم مش ممكن: الارتفاع مش مقروء".to_string());
                }
            }
            // How many of them are not what they were called, from the reader's own count.
            let mut outside_said = String::new();
            if en == "Opening" {
                for (k, name) in [("door", "باب"), ("window", "شباك")] {
                    if let Some(r) = range_of(k) {
                        outside_said.push_str(&format!("{name} {} · ", r.out_of_range));
                    }
                }
            } else if !key.is_empty() {
                if let Some(r) = range_of(key) {
                    outside_said = format!("{}", r.out_of_range);
                }
            }
            if en == "Wall" && !sheet.model.curved_walls.is_empty() {
                // A line of its own, above the header: the wall summary already fills the panel,
                // and the extra clause pushed its last words off the left edge. Nothing the row
                // said is lost, and nothing is added to a count that is not a wall.
                let iso = super::state::PageState::isolated;
                // The three names, from the same rows the quantities below are printed from.
                let named = |name: &str| {
                    sheet.model.wall_lengths.iter()
                        .find(|(n, ..)| n == name)
                        .map(|(_, walls, ..)| *walls)
                        .unwrap_or(0)
                };
                out.push(crate::core::Row {
                    kind: 0,
                    a: format!(
                        "حيطة: {} داخلية · {} واجهة · {} منحنية",
                        iso(named("interior")), iso(named("facade")),
                        iso(sheet.model.curved_walls.len())
                    ),
                    b: "الكميات تحت بالاسم: داخلية · واجهة · منحنية — والمجموع بيجمع التلاتة، والمنحنية مرة واحدة فيه"
                        .to_string(),
                    c: String::new(),
                    tint: 7,
                });
                if std::env::var("PROTO_GATE_COUNTERS").is_ok() {
                    eprintln!("wall_table_scope: straight={} curved_excluded={}",
                        group.len(), sheet.model.curved_walls.len());
                }
            }
            if en == "Wall" && !sheet.model.wall_lengths.is_empty() {
                // The four rows above carry the wall length in its two senses; the mixed summary
                // that added the facade into "walls" is gone with them.
                continue;
            }
            out.push(crate::core::Row {
                kind: 0,
                a: format!("{ar} · {}", group.len()),
                b: parts.join(" · "),
                c: if outside_said.is_empty() {
                    String::new()
                } else {
                    format!("بره المدى {outside_said}")
                },
                tint: 8,
            });
            if en == "Wall" && std::env::var("PROTO_GATE_COUNTERS").is_ok() {
                // Print the exact row supplied to the UI, not another calculation.
                let row = out.last().expect("wall heading just added");
                eprintln!("wall_table_row: {} | {} | {}", row.a, row.b, row.c);
            }
            for e in group {
                // The numbers an engineer reads, each with its label. Not the element's whole
                // field set: the first version printed the first three fields whatever they were,
                // so a wall's row read "axis -29700 -21000 -21000 · certainty observed" - the
                // program's bookkeeping where the measurement belongs. A field is a number here
                // only when its label is one a person reads a size from, and a field the element
                // does not state is left out instead of being printed as a dash.
                // The height is not one of them: the line above the table already says the
                // drawing states none, and a dash on every row repeats it 227 times.
                const SIZES: [&str; 5] = ["السماكة", "العرض", "العمق", "الطول", "المساحة"];
                let b = {
                    let mut parts: Vec<String> = Vec::new();
                    for want in SIZES {
                        if let Some((_, v)) = e.fields.iter().find(|(k, _)| k == want) {
                            parts.push(format!("{want} {v}"));
                        }
                        if parts.len() == 3 {
                            break;
                        }
                    }
                    if parts.is_empty() {
                        // Nothing measured on it: the row says so rather than looking blank.
                        "مفيش مقاس مكتوب".to_string()
                    } else {
                        parts.join(" · ")
                    }
                };
                let c = match outside.get(e.id.as_str()) {
                    Some(sug) => format!("بره المدى ← {sug}"),
                    None => e.level.clone(),
                };
                out.push(crate::core::Row { kind: 1, a: e.id.clone(), b, c, tint: 1 });
                elements += 1;
            }
        }
        if std::env::var("PROTO_GATE_COUNTERS").is_ok() {
            eprintln!(
                "page-table: rows={} elements={} types={} outside_rows={}",
                out.len(),
                elements,
                types,
                sheet.model.range_rows.len()
            );
        }
        out
    }

    pub fn profile_rows_for_shell(&self) -> Vec<crate::core::Row> {
        // The record is one element, not a dump of every field of every element: Amr's
        // decision of 12 December - a double click opens the element in Profile. The rows are
        // the selected element's own fields, grouped the way an engineer reads them, and a
        // field that is the program's own bookkeeping (`source`, `prims`) is not shown here.
        let Some(sheet) = self.page.sheet.as_ref() else { return Vec::new() };
        let all = super::record::rows(sheet);
        // The element the person picked, not always the first one. Amr's decision of 12
        // December: a double click opens that element in Profile. The panel used to open on the
        // first element of the record whatever was picked, so a pick changed the drawing and
        // nothing else.
        let wanted = self.page.selection.as_ref().map(|s| s.id.clone());
        let is_element = |r: &&super::record::ElementRow| !r.kind_en.is_empty() && !r.kind_en.eq_ignore_ascii_case("level");
        let picked = wanted
            .as_ref()
            .and_then(|id| all.iter().find(|r| &r.id == id && is_element(&r)));
        // A picked id that has no record row is named on the panel instead of being replaced
        // by the first element: a profile of W001 under the name of another element is a panel
        // that lies about what is on it.
        if picked.is_none() {
            if let Some(id) = wanted.as_ref() {
                // The counters are printed here too, with profile_elements=0: a missing line
                // would read as a frame the harness never checked, and this is a frame with a
                // real answer on it - the element exists, its profile does not.
                if std::env::var("PROTO_GATE_COUNTERS").is_ok() {
                    eprintln!(
                        "page-profile: model_elements={} profile_elements=0 list_rows={} selected={:?} no_profile=true",
                        all.len(),
                        all.iter().filter(|r| !r.id.is_empty()).count(),
                        id
                    );
                }
                return vec![crate::core::Row {
                    kind: 0,
                    a: format!("{id} · مفيش بروفايل للعنصر ده"),
                    b: "العنصر مش في جسم الموديل، فمفيش حقول تتكتب عنه".to_string(),
                    c: String::new(),
                    tint: 3,
                }];
            }
        }
        // No element picked: the card is the whole table. The card used to open on the first
        // element of the record whatever was picked, which is a profile of something nobody
        // chose; Main's order of 25 December puts the table here instead.
        if wanted.is_none() {
            return self.table_rows();
        }
        let Some(sel) = picked.or_else(|| all.iter().find(is_element)) else {
            return Vec::new();
        };
        let section = |name: &str| crate::core::Row {
            kind: 0,
            a: name.to_string(),
            b: String::new(),
            c: String::new(),
            tint: 8,
        };
        let mut out = vec![crate::core::Row {
            kind: 0,
            a: format!("{} · {} · {}", sel.id, sel.kind_ar, sel.level),
            b: String::new(),
            c: String::new(),
            tint: 8,
        }];
        let groups: [(&str, &[&str]); 5] = [
            ("الهوية", &["id", "kind", "level", "type", "form"]),
            // What an opening is, in the terms a person sets it out with: its clear width, its
            // height, the level of its sill, the wall that holds it and what kind of opening it
            // is. A door read as "layer: a_bu_door_s" and nothing else is a row, not a profile -
            // and a door the reader could not put in a wall says so here instead of leaving the
            // host blank, because a blank host reads as "no host needed".
            ("الفتحة", &["width", "العرض", "width_source", "height", "الارتفاع",
                        "height_source", "sill", "sill_source", "leaf_mm", "leaf_source",
                        "host", "host_type", "cut_by", "opening_source", "station_mm",
                        "lateral_mm", "inside_wall", "gap_between", "symbol", "leaves",
                        "النوع"]),
            // `length` and `span_mm` are not in this group. On 26-3-b the reader's `length`
            // is 10650 and the one primitive that is W001 is a 600 x 8400 rectangle: 10650 is
            // the merged body, and the wall that is drawn is 8.40. The drawn length comes from
            // the faces and the merged span gets its own name below, so the panel shows the
            // wall that exists and not the body it was merged from.
            // `path` is not here either: the path is the merged body's line, the same span as
            // `length`, and a third row about it read as a third fact about the wall. Its place
            // is the log. What the panel keeps is the axis with its two points, the length of the
            // faces that are drawn, and one line naming the merged span.
            // The record reaches the panel with some fields named in Arabic and some in the
            // reader's own keys: `height` and «الارتفاع» are one fact, and a section that knows
            // only the English name leaves the fact out while counting it as ungrouped. Both
            // names are listed, and the label a person sees is one.
            ("الهندسة", &["thickness", "السماكة", "width", "height", "الارتفاع", "axis", "bbox",
                         "area_mm2", "البداية", "النهاية", "المنسوب", "الكود", "المركز",
                         "axis_point", "axis_coordinate_mm"]),
            ("الطبقة", &["layer", "الطبقة"]),
            ("التظليل والأوجه", &["hatched", "face_left", "face_right", "face_span_mm", "الأرقام"]),
        ];
        // The program's own bookkeeping, not the engineer's reading: a list of primitive ids
        // and a reader expression belong in the log, not on the element.
        let hidden = ["source", "prims", "certainty", "hatch_prims", "level_source"];
        let mut shown = 0usize;
        // A row this panel worked out from the record is not a field of the record, and the two
        // are counted apart: a counter that adds them together says the reader sent a field it
        // never sent, and then the counters cannot be closed against the record.
        let mut derived = 0usize;
        // Sections that were actually drawn, not sections that were declared: an empty group is
        // skipped, so `groups.len()` would print four over a picture with three.
        let mut sections_drawn = 0usize;
        // One number, one name. A length field that repeats a number already on the panel is
        // dropped and counted, not shown twice under two words.
        let mut repeats = 0usize;
        // The labels this profile has already shown, so a fact cannot appear twice under the
        // same word.
        let mut shown_names: Vec<String> = Vec::new();
        for (title, keys) in groups {
            let fields: Vec<&(String, String)> = sel
                .fields
                .iter()
                .filter(|(k, _)| keys.iter().any(|want| want.eq_ignore_ascii_case(k)))
                .collect();
            if fields.is_empty() {
                continue;
            }
            out.push(section(title));
            sections_drawn += 1;
            for (k, v) in fields {
                let (name, value) = engineer_text(k, v);
                // The opening's width is the clear width between its two jambs: on a door it is
                // «العرض الصافي», and «العرض» alone is a wall's own measurement.
                let name = if title == "الفتحة" && k.eq_ignore_ascii_case("width") {
                    "العرض الصافي".to_string()
                } else {
                    name
                };
                // One label, one row. The same fact written under two keys - `layer` and
                // «الطبقة» - was drawn twice on the door's profile, and a duplicated label
                // reads as two facts about the element.
                if shown_names.iter().any(|n| n == &name) {
                    repeats += 1;
                    continue;
                }
                shown_names.push(name.clone());
                out.push(crate::core::Row {
                    kind: 1,
                    a: name,
                    b: value,
                    c: String::new(),
                    tint: 0,
                });
                shown += 1;
            }
            // The wall's two endpoint readings, side by side, when they disagree. `axis` and
            // `path` are both the line between the wall's two points and on this file they are
            // 8.40 m and 10.65 m: the length field agrees with the path and the face span
            // agrees with the axis. Showing one of them and dropping the other would turn a
            // contradiction in the reading into a decision of this panel, so both stay and the
            // gap is said out loud, in one line, until the reader says which one is the wall.
            if title == "الهندسة" {
                // The length of the wall that is drawn: the faces' own span.
                let field = |key: &str| sel.fields.iter()
                    .find(|(k, _)| k.eq_ignore_ascii_case(key))
                    .map(|(_, v)| v.trim().to_string());
                let faces = field("face_span_mm");
                let merged = field("length");
                let span = field("span_mm");
                if let Some(faces) = faces.as_deref() {
                    out.push(crate::core::Row {
                        kind: 1,
                        a: "طول الحيطة (من الوجوه)".to_string(),
                        b: length_text(faces),
                        c: String::new(),
                        tint: 0,
                    });
                    shown += 1;
                }
                if let Some(merged) = merged.as_deref() {
                    if Some(merged) == faces.as_deref() || Some(merged) == span.as_deref() {
                        repeats += 1;
                    } else {
                        // Named for what it is: the body the element was merged from, not the
                        // length of the wall on the drawing.
                        out.push(crate::core::Row {
                            kind: 1,
                            a: "المدى المدمج".to_string(),
                            b: length_text(merged),
                            c: String::new(),
                            tint: 0,
                        });
                        shown += 1;
                    }
                }
                if let Some(span) = span.as_deref() {
                    if Some(span) == faces.as_deref() || Some(span) == merged.as_deref() {
                        repeats += 1;
                    } else {
                        out.push(crate::core::Row {
                            kind: 1,
                            a: "بحر الحيطة".to_string(),
                            b: length_text(span),
                            c: String::new(),
                            tint: 0,
                        });
                        shown += 1;
                    }
                }
                if let Some(line) = endpoints_disagree(&sel.fields) {
                    out.push(crate::core::Row {
                        kind: 1,
                        a: "المدى المدمج".to_string(),
                        b: line,
                        c: String::new(),
                        tint: 0,
                    });
                    derived += 1;
                }
            }
        }
        let skipped: usize = sel.fields.iter().filter(|(k, _)| hidden.iter().any(|h| h.eq_ignore_ascii_case(k))).count();
        // Every field of the record lands in exactly one of these, and the guard in the shot
        // script refuses the frame when they do not add up to the record. A field that is in
        // none of them is a field nobody can account for, which is how a counter lies.
        let ungrouped = sel.fields.len().saturating_sub(shown + skipped + repeats);
        // The names of the fields no section took, so "13 ungrouped" is a list a person can act
        // on and not a number to wonder about. Behind the same gate as the other counters.
        if std::env::var("PROTO_GATE_COUNTERS").is_ok() {
            let taken: Vec<&str> = groups.iter().flat_map(|(_, keys)| keys.iter().copied()).collect();
            let loose: Vec<&str> = sel
                .fields
                .iter()
                .map(|(k, _)| k.as_str())
                .filter(|k| !taken.iter().any(|want| want.eq_ignore_ascii_case(k)))
                .filter(|k| !hidden.iter().any(|want| want.eq_ignore_ascii_case(k)))
                .collect();
            if !loose.is_empty() {
                eprintln!("page-profile ungrouped: {:?}", loose);
            }
        }
        // The element list and its count. `list_rows` is the number of rows the list will
        // actually show, computed from the same rows the list is built from - so when a search
        // narrows it, the number narrows with it. When it differs from the model's own count the
        // difference is written to the log in one line, because a list that quietly shows fewer
        // elements than the model holds is a number nobody can check.
        let list_rows = all.iter().filter(|r| !r.id.is_empty()).count();
        if list_rows != all.len() && std::env::var("PROTO_GATE_COUNTERS").is_ok() {
            eprintln!(
                "page-list: list_rows={} model_elements={} hidden={}",
                list_rows, all.len(), all.len() - list_rows
            );
        }
        if std::env::var("PROTO_GATE_COUNTERS").is_ok() {
            eprintln!(
                "page-profile: model_elements={} profile_elements={} list_rows={} selected={:?} sections_planned={} sections_drawn={} rows={} fields_shown={} fields_total={} not_shown={} repeats_dropped={} ungrouped={} derived={}",
                all.len(),
                1,
                list_rows,
                sel.id, groups.len(), sections_drawn, out.len(), shown, sel.fields.len(), skipped, repeats, ungrouped, derived
            );
        }
        if std::env::var("PROTO_GATE_ROWS").is_ok() {
            for r in &out {
                eprintln!("page-row: kind={} a={:?} b={:?}", r.kind, r.a, r.b);
            }
        }
        out
    }

    /// Pick a model element on the active view. The 2D picker is the renderer's own plan
    /// geometry picker; source-only drawing ink is not assigned an invented hit-test here.
    pub fn pick_pixels(&mut self, x: f32, y: f32) -> bool {
        let (w, h) = self.page.view;
        if w <= 0.0 || h <= 0.0 { return false; }
        match self.page.tab {
            Tab::Solid => {
                let Some(sheet) = self.page.sheet.as_ref() else { return false };
                let elevs = self.page.elevations();
                let hidden = self.page.view3d.hidden.iter().enumerate()
                    .filter_map(|(i, hidden)| if *hidden { Some(i) } else { None })
                    .collect::<Vec<_>>();
                let args = self.page.solid_args(&sheet.scene, &elevs, &hidden);
                let Some(id) = raster::pick_solid(&args, x, y, w as u32, h as u32) else { return false };
                self.page.select(id.clone(), "عنصر", id);
                true
            }
            _ => {
                // The drawing's own lines first: they are what the page draws, and each one
                // names its element through `eid`. A press on a line that belongs to no element
                // falls through to the plan, and a press on nothing returns false.
                if let Some(id) = self.pick_ink_pixels(x, y) {
                    self.page.select(id.clone(), "عنصر", id);
                    return true;
                }
                // The shapes the last frame actually drew, not the page's conditional answer.
                let shapes = if self.last_shapes.is_empty() {
                    self.page.plan_for_pick()
                } else {
                    self.last_shapes.clone()
                };
                let ink = self.page.page_ink();
                let args = self.page.plan_args(&shapes, &ink);
                let Some(index) = raster::pick_plan(&args, x, y, w as u32, h as u32) else { return false };
                let Some(shape) = shapes.get(index) else { return false };
                if shape.id.is_empty() { return false; }
                let id = shape.id.clone();
                self.page.select(id.clone(), "عنصر", id);
                true
            }
        }
    }

    /// The element under a press on the drawing's own ink, by the line's own index.
    ///
    /// The args are built exactly as the frame built them, so the transform is the frame's:
    /// `sheet.eid[index]` is the element that line was read for, and an empty entry is a line
    /// the reader could not name - which the caller reports rather than inventing an element.
    pub fn pick_ink_pixels(&mut self, x: f32, y: f32) -> Option<String> {
        let (w, h) = self.page.view;
        if w <= 0.0 || h <= 0.0 { return None; }
        let shapes = self.page.plan_shapes();
        let sheet = self.page.sheet.as_ref()?;
        let (sheet_indices, ink): (Vec<usize>, Vec<_>) = sheet.ink.iter().enumerate()
            .filter(|(_, shape)| self.page.reveal_layers || self.page.layers.keep(shape))
            .map(|(index, shape)| (index, shape.clone())).unzip();
        // The class of every line, decided from the element it belongs to: geometry first, then
        // any element, then a line nobody claimed, then the dimensions and the words.
        let class: Vec<u8> = ink
            .iter()
            .enumerate()
            .map(|(i, sh)| {
                let id = self.page.element_at(sheet_indices[i]).unwrap_or("");
                if !id.is_empty() {
                    // `DM0282` is a dimension, not a door: a structural id is a wall, a
                    // column or a slab, and an opening's id is D or WD followed by digits.
                    let structural = id.starts_with('W') && !id.starts_with("WD")
                        || id.starts_with('C')
                        || id.starts_with("SL")
                        || (id.starts_with('D') && id[1..].chars().next().map_or(false, |c| c.is_ascii_digit()));
                    if structural { 0 } else { 1 }
                } else if sh.rank >= 7 {
                    3
                } else {
                    2
                }
            })
            .collect();
        let args = self.page.plan_args(&shapes, &ink);
        let (index, distance, tol) = raster::pick_ink(&args, &class, x, y, w as u32, h as u32)?;
        let named = self.page.element_at(sheet_indices[index]).map(str::to_string);
        if std::env::var("PROTO_GATE_COUNTERS").is_ok() {
            eprintln!(
                "pick-ink: point ({}, {}) distance {:.2} mm tol {:.2} mm index {} id {:?} class {}",
                x, y, distance, tol, index, named, class.get(index).copied().unwrap_or(9)
            );
        }
        named
    }

    /// Execute the exact tool that a key resolves to. Kept public for tests and shell adapters.
    pub fn run_executor(&mut self, executor: &'static str) -> Option<Outcome> {
        let tool = palette::TOOLS.iter().find(|t| t.ready.exec() == executor)?;
        self.active_exec = Some(executor);
        self.active_tool = Some(tool.n);
        let outcome = exec::run(executor, &mut self.page, &mut self.overlay, Input::default());
        match &outcome {
            Outcome::Done(line) => {
                self.active_exec = None;
                self.active_tool = None;
                self.page.say(line.clone());
                self.log.push(String::new(), LogKind::Tool, format!("{} [{}] · {line}", tool.ar, tool.key));
            }
            Outcome::Needs(line) => {
                self.overlay.set_hint(*line);
                self.page.say(*line);
            }
            Outcome::Refused(line) => {
                self.active_exec = None;
                self.active_tool = None;
                self.page.say(*line);
                self.log.push(String::new(), LogKind::Refusal, format!("{} · {line}", tool.ar));
            }
            Outcome::Missing(name) => {
                self.active_exec = None;
                self.active_tool = None;
                self.log.push(String::new(), LogKind::Refusal, format!("executor missing: {name}"));
            }
        }
        Some(outcome)
    }

    /// Feed a key from Slint's keyboard callback. Enter resolves the current buffer; Ctrl
    /// chords go through the same table as mouse-palette presses; Escape cancels a pending tool.
    pub fn key_press(&mut self, text: &str, ctrl: bool) -> Option<CommandResult> {
        if ctrl {
            let key = text.trim().to_ascii_uppercase();
            let chord = format!("Ctrl+{key}");
            return Some(self.shortcut(&chord));
        }
        match text {
            "\r" | "\n" | "Enter" => {
                let line = self.keys.line().to_string();
                if line.is_empty() { return None; }
                self.keys.clear();
                Some(self.submit(&line))
            }
            "\u{8}" | "Backspace" => { self.keys.backspace(); None }
            "\u{1b}" | "Escape" => { self.cancel_active(); None }
            _ => {
                for c in text.chars() { self.keys.type_char(c); }
                None
            }
        }
    }

    /// Translate the canvas's down/move/up events into a click or drag for the active tool.
    /// A tool requiring points receives one point per release; a window/pan/orbit receives the
    /// full drag gesture. No active executor means the legacy canvas remains in control.
    pub fn pointer_event(&mut self, x: f32, y: f32, kind: i32) -> Option<CommandResult> {
        let executor = self.active_exec?;
        match kind {
            1 => { self.gesture_start = Some([x, y]); None }
            2 => None,
            _ => {
                let start = self.gesture_start.take().unwrap_or([x, y]);
                match executor {
                    "ex_zoom_window" => self.pointer_pixels(None, Some((start, [x, y])), [0.0, 0.0], None),
                    "ex_pan" | "ex_orbit" => self.pointer_pixels(None, None, [x - start[0], y - start[1]], None),
                    _ => self.pointer_pixels(Some([x, y]), None, [0.0, 0.0], None),
                }
            }
        }
    }

    pub fn command_buffer(&self) -> &str { self.keys.line() }

    /// Expose the most recent keyboard decision for a shell that wants to paint exact state.
    pub fn last_key_result(&self) -> &Did { &self.keys.did }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn demo() -> Value {
        serde_json::from_str(crate::core::DEMO_JSON).expect("bundled demo JSON must parse")
    }

    #[test]
    fn controller_uses_the_82_row_table_and_never_exposes_a_fake_executor() {
        assert_eq!(Controller::tools().len(), 82);
        let running = Controller::tools().iter().filter(|t| t.ready.runs()).count();
        let blocked = Controller::tools().len() - running;
        assert_eq!((running, blocked), (39, 43));
        for tool in Controller::tools().iter().filter(|t| t.ready.runs()) {
            assert!(tool.ready.exec().starts_with("ex_"));
            assert!(tool.ready.why().is_empty());
        }
        for tool in Controller::tools().iter().filter(|t| !t.ready.runs()) {
            assert!(!tool.ready.why().trim().is_empty());
        }
    }

    #[test]
    fn opening_the_bundled_demo_creates_a_real_page_and_a_read_log_entry() {
        let mut c = Controller::new();
        c.open(&demo(), "").expect("the bundled canonical model is readable");
        assert!(c.page.has_drawing());
        assert_eq!(c.log.counts().0, 1);
        assert!(!c.page.counts_line().is_empty());
    }

    #[test]
    fn shortcut_and_palette_number_resolve_to_the_same_executor() {
        let mut by_shortcut = Controller::new();
        by_shortcut.open(&demo(), "").unwrap();
        let tool = Controller::tools().iter().find(|t| t.ready.exec() == "ex_zoom_in").unwrap();
        let a = by_shortcut.shortcut(tool.key);
        let mut by_number = Controller::new();
        by_number.open(&demo(), "").unwrap();
        let b = by_number.run_tool(tool.n);
        assert_eq!(a, b);
        assert!(matches!(a, CommandResult::Done { .. }));
    }

    #[test]
    fn pressing_the_same_palette_tool_twice_does_not_close_its_section() {
        let mut c = Controller::new();
        c.open(&demo(), "").unwrap();
        let tool = Controller::tools().iter().find(|t| t.ready.exec() == "ex_zoom_in").unwrap();
        c.run_tool(tool.n);
        assert_eq!(c.page.section, Some(tool.section));
        c.run_tool(tool.n);
        assert_eq!(c.page.section, Some(tool.section));
    }

    #[test]
    fn a_zoom_command_changes_the_camera_and_writes_a_log_line() {
        let mut c = Controller::new();
        c.open(&demo(), "").unwrap();
        let before = c.page.view2d.zoom;
        let tool = Controller::tools().iter().find(|t| t.ready.exec() == "ex_zoom_in").unwrap();
        let result = c.run_tool(tool.n);
        assert!(result.is_done());
        assert!(c.page.view2d.zoom > before);
        assert_eq!(c.log.counts().1, 1);
    }

    #[test]
    fn blocked_rows_return_their_exact_reason_and_do_not_activate_an_executor() {
        let mut c = Controller::new();
        c.open(&demo(), "").unwrap();
        let line = Controller::tools().iter().find(|t| t.en == "Line").unwrap();
        let expected = line.ready.why();
        let result = c.run_tool(line.n);
        assert_eq!(result, CommandResult::Blocked { number: line.n, name: line.en, reason: expected });
        assert_eq!(c.active_exec(), None);
        assert_eq!(c.log.counts().2, 1);
    }

    #[test]
    fn ambiguous_command_prefix_is_reported_without_running_a_nearby_tool() {
        let mut c = Controller::new();
        c.open(&demo(), "").unwrap();
        let result = c.submit("zo");
        match result {
            CommandResult::Ambiguous { keys, .. } => assert!(keys.len() > 1),
            other => panic!("expected explicit ambiguous choices, got {other:?}"),
        }
        assert_eq!(c.log.counts().1, 0);
    }

    #[test]
    fn every_declared_executor_has_a_real_dispatch_arm_and_never_falls_through_to_missing() {
        let mut c = Controller::new();
        c.open(&demo(), "").unwrap();
        for tool in Controller::tools().iter().filter(|t| t.ready.runs()) {
            let result = c.run_executor(tool.ready.exec()).expect("executor must be in the table");
            assert!(!matches!(result, Outcome::Missing(_)), "{} / {} has no dispatch", tool.n, tool.en);
        }
    }

    #[test]
    fn rasterizer_returns_nonempty_rgba_from_the_opened_model_in_both_views() {
        let mut c = Controller::new();
        c.open(&demo(), "").unwrap();
        let (plan, _labels) = c.render_plan(640, 420).expect("plan frame");
        assert_eq!(plan.rgba.len(), 640 * 420 * 4);
        assert!(plan.rgba.iter().any(|byte| *byte != 0));
        let solid = c.render_solid(640, 420).expect("solid frame");
        assert_eq!(solid.rgba.len(), 640 * 420 * 4);
        assert!(solid.rgba.iter().any(|byte| *byte != 0));
    }
}

/// A length in millimetres as an engineer reads it: metres first, the millimetre it came from
/// beside it, and both numbers in their own left-to-right run so neither lands on a word.
fn length_text(mm: &str) -> String {
    match mm.trim().parse::<f32>() {
        Ok(mm) => format!(
            "{} م ({} مم)",
            super::state::PageState::isolated(format!("{:.2}", mm / 1000.0)),
            super::state::PageState::isolated(format!("{:.0}", mm))
        ),
        Err(_) => mm.to_string(),
    }
}

/// The two endpoint readings of the same wall, said in one line, when they disagree.
///
/// `axis` and `path` are both "the line between the wall's two points". On this file the axis
/// is 8.40 m and the path is 10.65 m, and each agrees with a different field: the length with
/// the path, the face span with the axis. Picking one and hiding the other would make the
/// panel look decided about a wall the reader has not decided. The gap is stated instead, so
/// the contradiction is visible until the reader answers which one is the wall.
fn endpoints_disagree(fields: &[(String, String)]) -> Option<String> {
    let value = |key: &str| fields.iter().find(|(k, _)| k.eq_ignore_ascii_case(key)).map(|(_, v)| v.clone());
    let length_m = |text: &str| -> Option<f64> {
        let n: Vec<f64> = text.split_whitespace().filter_map(|t| t.parse::<f64>().ok()).collect();
        if n.len() < 4 { return None; }
        Some(((n[2] - n[0]).powi(2) + (n[3] - n[1]).powi(2)).sqrt() / 1000.0)
    };
    let axis = length_m(&value("axis")?)?;
    let path = length_m(&value("path")?)?;
    if (axis - path).abs() < 0.005 { return None; }
    let n = super::state::PageState::isolated;
    Some(format!(
        "المدى المدمج {} م (منه {} مش مرسومة)",
        n(format!("{:.2}", path)),
        n(format!("{:.2}", (path - axis).abs()))
    ))
}

/// A field as an engineer reads it: the Arabic term, and the value with its unit. The key
/// stays in the log; this is the panel. A number without a unit in a geometry panel is a
/// defect, and four bare numbers in a row are two points, not a list.
fn engineer_text(key: &str, value: &str) -> (String, String) {
    let name = match key {
        "length" => "طول الحيطة",
        "span_mm" => "بحر الحيطة",
        "face_span_mm" => "بحر الوجه",
        "thickness" => "السمك",
        "width" => "العرض",
        "height" => "الارتفاع",
        "area_mm2" => "المساحة",
        "form" => "الشكل",
        "type" => "النوع",
        "layer" | "الطبقة" => "الطبقة",
        "hatched" => "مظلل",
        "face_left" => "الوجه الأيسر",
        "face_right" => "الوجه الأيمن",
        "axis" => "المحور (طوله محسوب من نقطتيه)",
        "path" => "المسار",
        "الأرقام" => "الأرقام",
        "bbox" => "الحدود",
        // The opening's own fields: a door's profile is its width, height, sill, host and what
        // kind of opening it is - not the reader's key names in English.
        // A width and the name of the measurement it came from are two facts, and the second is
        // what says whether the first is a gap between two walls, the distance between two
        // reveals, or a symbol's own drawn extent.
        "width_source" => "مصدر العرض",
        "height_source" => "مصدر الارتفاع",
        "sill_source" => "مصدر منسوب العتبة",
        // The leaf is the door that hangs in the opening, and its radius is the second number
        // about the same opening - never the opening's own width under another word.
        "leaf_mm" => "عرض المصراع",
        "leaf_source" => "مصدر عرض المصراع",
        "sill" => "منسوب العتبة",
        "host" => "الحيطة المضيفة",
        "host_type" => "نوع المضيف",
        "cut_by" => "القص",
        "opening_source" => "مصدر الفتحة",
        "station_mm" => "الموقع على الحيطة",
        "lateral_mm" => "الإزاحة الجانبية",
        "inside_wall" => "داخل الحيطة",
        "leaves" => "المصراع",
        "symbol" => "الرمز",
        "axis_point" => "نقطة المحور",
        "axis_coordinate_mm" => "الإحداثي على المحور",
        "gap_between" => "الفتحة بين الحياط",
        other => other,
    };
    let nums: Vec<f32> = value
        .split_whitespace()
        .filter_map(|t| t.parse::<f32>().ok())
        .collect();
    // A number the drawing does not state is said as unread, by name - never left as a dash
    // that reads like a field nobody filled in, and never replaced by a default.
    let unread = matches!(key, "height" | "sill" | "leaf_mm" | "width") && value.trim() == "—";
    let out = if unread {
        "مش مقروء من الرسمة".to_string()
    } else if (key == "axis" || key == "path" || key == "bbox" || key == "face_left" || key == "face_right") && nums.len() >= 4 {
        // Each axis with its own name, and each number isolated left-to-right. A pair in
        // parentheses on an Arabic line is reordered by bidi: the payload said
        // `-29700 -21000` and the screen said (-21.00, -29.70) - the number read wrong while
        // the code was right, which is worse than a wrong number. Named axes cannot be read in
        // the wrong order, and the isolation marks keep each one left-to-right.
        let n = |v: f32| format!("\u{2066}{:.2}\u{2069}", v / 1000.0);
        format!(
            "من س {}، ص {} إلى س {}، ص {} م",
            n(nums[0]), n(nums[1]), n(nums[2]), n(nums[3])
        )
    } else if key.ends_with("_mm") || key == "length" || key == "thickness" || key == "width" || key == "height" {
        match value.trim().parse::<f32>() {
            Ok(mm) => format!(
                "{} م ({} مم)",
                super::state::PageState::isolated(format!("{:.2}", mm / 1000.0)),
                super::state::PageState::isolated(format!("{:.0}", mm))
            ),
            Err(_) => value.to_string(),
        }
    } else if key == "type" || key == "النوع" || key == "kind" {
        // The kind of an element is written in the file's own word. A door is «باب» on the
        // screen; `door` is a value a program reads, not a word a person is shown.
        match value.trim() {
            "door" => "باب".to_string(),
            "window" => "شباك".to_string(),
            "wall" => "حيطة".to_string(),
            "column" => "عمود".to_string(),
            "slab" => "بلاطة".to_string(),
            "stair" => "سلّم".to_string(),
            "pier" => "دعامة".to_string(),
            "space" => "فراغ".to_string(),
            "" => "—".to_string(),
            other => other.to_string(),
        }
    } else if key == "cut_by" {
        // What happened to this opening in its wall, in a sentence: a token like `no_gap` is a
        // variable name, and a person reading his own door should not have to learn one.
        match value.trim() {
            "no_gap" => "الحيطة اللي شايلاها مالها فتحة في وشها".to_string(),
            "gap" => "مقصوصة في الحيطة".to_string(),
            "" => "—".to_string(),
            other => other.to_string(),
        }
    } else if key.ends_with("_source") {
        // The name of a measurement, in the words the drawing is read by. A width from a gap is
        // not a width from two reveals, and a width nobody measured is not a width at all.
        match value.trim() {
            "gap" => "الفتحة بين حياطين: الحيطة وقفت وبدأت تاني".to_string(),
            "jambs" => "بين العضادتين: المسافة بين الضلعين اللي بيقطعوا الحيطة".to_string(),
            "symbol_extent" => "امتداد الرمز نفسه (مفيش حيطة تتقاس جوّاها)".to_string(),
            "jamb_pair_not_found" => "فشل قياس: العضادتين مش مرسومتين".to_string(),
            "unstated" => "unstated (مش مقروء من الرسمة)".to_string(),
            "arc_radius" => "نصف قطر قوس المصراع".to_string(),
            "no_arc" => "مفيش قوس مرسوم للمصراع".to_string(),
            // `opening_source` ends in `_source` too, so it lands in this branch: the reader's
            // token is not a word a person reads, and the opening's own origin is said here.
            "symbol_without_a_wall" => "رمز من غير حيطة مضيفة".to_string(),
            "symbol_in_wall" => "رمز جوّه حيطة".to_string(),
            "gap_between_walls" => "فتحة بين حياطين".to_string(),
            "" => "—".to_string(),
            other => other.to_string(),
        }
    } else if key == "opening_source" {
        match value.trim() {
            "symbol_without_a_wall" => "رمز من غير حيطة مضيفة".to_string(),
            "symbol_with_a_wall" => "رمز جوّه حيطة".to_string(),
            "" => "—".to_string(),
            other => other.to_string(),
        }
    } else if key == "form" {
        match value.trim() {
            "wall" => "حيطة".to_string(),
            "column" => "عمود".to_string(),
            "beam" => "كمرة".to_string(),
            "slab" => "بلاطة".to_string(),
            "opening" => "فتحة".to_string(),
            "stair" => "سلم".to_string(),
            "room" => "غرفة".to_string(),
            "foundation" => "قاعدة".to_string(),
            other => other.to_string(),
        }
    } else if key == "hatched" {
        match value.trim() {
            "نعم" | "true" | "1" => "نعم".to_string(),
            _ => "لا".to_string(),
        }
    } else {
        value.to_string()
    };
    (name.to_string(), out)
}

#[cfg(test)]
mod the_record_reads_the_numbers_it_was_given {
    use super::engineer_text;

    /// The payload said `-29700 -21000 -21300 -21000`; the screen said (-21.00, -29.70) because
    /// a pair in parentheses on an Arabic line is reordered by bidi. The number was right and
    /// read wrong, which is worse than a wrong number. The axes are named now, and this holds
    /// the order: the first x is -29.70, the first y is -21.00, and no pair sits in parentheses.
    #[test]
    fn a_wall_axis_starts_where_the_file_starts() {
        let (name, text) = engineer_text("axis", "-29700 -21000 -21300 -21000");
        assert!(name.starts_with("المحور"), "{name}");
        let x_first = text.find("-29.70").expect("the first x is in the line");
        let y_first = text.find("-21.00").expect("the first y is in the line");
        assert!(x_first < y_first, "x before y: {text}");
        assert!(text.contains("س") && text.contains("ص"), "axes are named: {text}");
        assert!(!text.contains("(") && !text.contains(")"), "no pair in parentheses: {text}");
    }

    /// A length is read in metres first, with the millimetre it came from beside it, and both
    /// numbers carry their own left-to-right run so neither can be reordered onto a word.
    #[test]
    fn a_length_carries_its_unit() {
        let (_, text) = engineer_text("span_mm", "10650");
        assert_eq!(text, "\u{2066}10.65\u{2069} م (\u{2066}10650\u{2069} مم)");
    }

    /// Main's gate: no line this panel writes may carry a Latin full stop inside an Arabic
    /// word, and no number may sit in an Arabic line without its own left-to-right run.
    ///
    /// Both defects were on screen on frame 10. `مظلّل` was drawn as `مطا.ًا.` because of the
    /// shadda, so the name lost its diacritic; and the header's four labelled counts were
    /// reordered into "5104 بداية مش على الصفحة 1509". A gate on the string is what keeps
    /// either from coming back after the next change.
    #[test]
    fn no_line_puts_a_latin_dot_inside_an_arabic_word() {
        let cases: [(&str, &str); 8] = [
            ("axis", "-29700 -21000 -21300 -21000"),
            ("path", "-29700 -21000 -19050 -21000"),
            ("length", "10650"),
            ("face_span_mm", "8400"),
            ("hatched", "نعم"),
            ("face_left", "-29700 -21300 -21300 -21300"),
            ("layer", "a_bu_concrete_s"),
            ("form", "wall"),
        ];
        for (key, value) in cases {
            let (name, text) = engineer_text(key, value);
            super::super::state::PageState::display_gate(&name).unwrap_or_else(|why| panic!("{key}: {why}"));
            super::super::state::PageState::display_gate(&text).unwrap_or_else(|why| panic!("{key}: {why}"));
            assert!(!name.contains('ّ'), "a shadda in a name is what broke the shaping: {name}");
        }
        for title in ["الهوية", "الهندسة", "الطبقة", "التظليل والأوجه"] {
            super::super::state::PageState::display_gate(title).unwrap();
        }
    }

    /// The gate has to be able to fail, or it is a line that always passes.
    #[test]
    fn the_gate_catches_the_two_lines_that_were_on_screen() {
        let gate = super::super::state::PageState::display_gate;
        assert!(gate("مطا.ًا. نعم").is_err(), "a latin dot inside an arabic word passes");
        assert!(gate("5104 بدائي · 1509 شكل بلان").is_err(), "a bare number passes");
        assert!(gate("\u{2066}5104\u{2069} بدائي · \u{2066}1509\u{2069} شكل بلان").is_ok());
        assert!(gate("مظلل: نعم").is_ok());
    }

    /// The wall's two endpoint readings disagree on this file, and the panel says so in one
    /// line instead of choosing one of them.
    #[test]
    fn the_two_endpoint_readings_are_stated_when_they_disagree() {
        let fields = vec![
            ("axis".to_string(), "-29700 -21000 -21300 -21000".to_string()),
            ("path".to_string(), "-29700 -21000 -19050 -21000".to_string()),
        ];
        let line = super::endpoints_disagree(&fields).expect("8.40 against 10.65 is a disagreement");
        assert!(line.contains("10.65") && line.contains("2.25"), "{line}");
        assert!(line.contains("المدى المدمج"), "the merged span is named for what it is: {line}");
        assert!(line.contains("مش مرسومة"), "the part that is not drawn is said: {line}");
        super::super::state::PageState::display_gate(&line).unwrap();
        let same = vec![
            ("axis".to_string(), "-29700 -21000 -21300 -21000".to_string()),
            ("path".to_string(), "-29700 -21000 -21300 -21000".to_string()),
        ];
        assert!(super::endpoints_disagree(&same).is_none(), "one reading is not a disagreement");
    }
}
