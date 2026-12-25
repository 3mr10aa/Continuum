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
}

impl Controller {
    pub fn new() -> Self { Self::default() }

    /// Open exactly the reader answer supplied by the engine or the bundled demo.
    pub fn open(&mut self, answer: &Value, sheet: &str) -> Result<(), PageError> {
        self.page.open(answer, sheet)?;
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
        let mut ink = self.page.page_ink();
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
    pub fn profile_rows_for_shell(&self) -> Vec<crate::core::Row> {
        // The record is one element, not a dump of every field of every element: Amr's
        // decision of 12 December - a double click opens the element in Profile. The rows are
        // the selected element's own fields, grouped the way an engineer reads them, and a
        // field that is the program's own bookkeeping (`source`, `prims`) is not shown here.
        let Some(sheet) = self.page.sheet.as_ref() else { return Vec::new() };
        let all = super::record::rows(sheet);
        // The first element, not the first row: the record opens with a level heading, and a
        // heading is not an element with fields.
        let Some(sel) = all
            .iter()
            .find(|r| !r.kind_en.is_empty() && !r.kind_en.eq_ignore_ascii_case("level"))
        else {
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
        let groups: [(&str, &[&str]); 4] = [
            ("الهوية", &["id", "kind", "level", "type", "form"]),
            ("الهندسة", &["length", "span_mm", "thickness", "width", "height", "axis", "path", "bbox", "area_mm2"]),
            ("الطبقة", &["layer", "الطبقة"]),
            ("التظليل والأوجه", &["hatched", "face_left", "face_right", "face_span_mm", "الأرقام"]),
        ];
        // The program's own bookkeeping, not the engineer's reading: a list of primitive ids
        // and a reader expression belong in the log, not on the element.
        let hidden = ["source", "prims", "certainty", "hatch_prims"];
        let mut shown = 0usize;
        // One length, one name. `length` and `span_mm` both said 10650 on this wall, and the
        // axis said 8400: the same wall read as two different lengths. The axis is the wall's
        // own line and the path is where it runs; the second copy of the same number is dropped
        // and the count of dropped repeats is printed rather than left to be noticed.
        let mut seen_values: std::collections::BTreeSet<String> = std::collections::BTreeSet::new();
        let mut repeats = 0usize;
        for (title, keys) in groups {
            let fields: Vec<&(String, String)> = sel
                .fields
                .iter()
                .filter(|(k, _)| keys.iter().any(|want| want.eq_ignore_ascii_case(k)))
                .filter(|(k, v)| {
                    if k == "length" || k == "span_mm" {
                        if seen_values.contains(v) { repeats += 1; return false; }
                        seen_values.insert(v.clone());
                    }
                    true
                })
                .collect();
            if fields.is_empty() {
                continue;
            }
            out.push(section(title));
            for (k, v) in fields {
                let (name, value) = engineer_text(k, v);
                out.push(crate::core::Row {
                    kind: 1,
                    a: name,
                    b: value,
                    c: String::new(),
                    tint: 0,
                });
                shown += 1;
            }
        }
        let skipped: usize = sel.fields.iter().filter(|(k, _)| hidden.iter().any(|h| h.eq_ignore_ascii_case(k))).count();
        if std::env::var("PROTO_GATE_COUNTERS").is_ok() {
            eprintln!(
                "page-profile: elements={} selected={:?} sections={} fields_shown={} fields_total={} not_shown={} repeats_dropped={}",
                all.len(), sel.id, groups.len(), shown, sel.fields.len(), skipped, repeats
            );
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
                let shapes = self.page.plan_shapes();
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
        "hatched" => "مظلّل",
        "face_left" => "الوجه الأيسر",
        "face_right" => "الوجه الأيمن",
        "axis" => "المحور (طوله محسوب من نقطتيه)",
        "path" => "المسار",
        "الأرقام" => "الأرقام",
        "bbox" => "الحدود",
        other => other,
    };
    let nums: Vec<f32> = value
        .split_whitespace()
        .filter_map(|t| t.parse::<f32>().ok())
        .collect();
    let out = if (key == "axis" || key == "path" || key == "bbox" || key == "face_left" || key == "face_right") && nums.len() >= 4 {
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
            Ok(mm) => format!("{:.2} م ({:.0} مم)", mm / 1000.0, mm),
            Err(_) => value.to_string(),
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

    /// A length is read in metres first, with the millimetre it came from beside it.
    #[test]
    fn a_length_carries_its_unit() {
        let (_, text) = engineer_text("span_mm", "10650");
        assert_eq!(text, "10.65 م (10650 مم)");
    }
}
