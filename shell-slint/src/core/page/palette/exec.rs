//! What each running row does.
//!
//! One function per row, and the row's own name is the only way in: `run("ex_zoom_in", ..)`.
//! Every function takes the page and returns a sentence, so the page always has something
//! true to say about what just happened - "زوم 125%" when it zoomed, "مفيش رؤية سابقة" when
//! the back arrow has nowhere to go, and the row's own Arabic sentence when the row waits for
//! the editor. Nothing here is silent, and nothing here writes into the drawing: the tools
//! that do are exactly the 43 rows that are declared.
//!
//! Slice 4a: the seventeen rows that look at the sheet and at its layers - the eleven view
//! rows, the three layer rows, the two back rows, and the real-text-size switch.

use super::super::annotate::{Dim, DimKind};
use super::super::measure::{Kind as MeasureKind, Measure};
use super::super::overlay::{Overlay, Snap};
use super::super::state::{PageState, Tab};

/// The one input the person just gave. A tool that needs none of it ignores it; a tool that
/// needs one and does not have it says what it is waiting for instead of doing something
/// plausible with a zero.
#[derive(Debug, Clone, Copy, Default)]
pub struct Input {
    /// The model point under the pointer, in millimetres.
    pub at: Option<[f32; 2]>,
    /// A window dragged on the drawing, in model points: the two corners.
    pub drag: Option<([f32; 2], [f32; 2])>,
    /// A drag or a wheel, in pixels: the pan and the orbit.
    pub delta: [f32; 2],
    /// Which row of a list was pressed: a layer, a level.
    pub index: Option<usize>,
}

/// What running a row did.
#[derive(Debug, Clone, PartialEq)]
pub enum Outcome {
    /// It ran, and this is the line the page says.
    Done(String),
    /// It is waiting for the person: the line says what for.
    Needs(&'static str),
    /// The page has nothing for it to act on.
    Refused(&'static str),
    /// No executor yet. A build state, never a shipped one: the test at the bottom of this
    /// file lists every row in it, so a row that runs and does nothing cannot reach a person
    /// without the test saying so first.
    Missing(&'static str),
}

impl Outcome {
    pub fn line(&self) -> String {
        match self {
            Outcome::Done(s) => s.clone(),
            Outcome::Needs(s) | Outcome::Refused(s) => (*s).to_string(),
            Outcome::Missing(name) => format!("{name}: لسه مش متوصّل"),
        }
    }

    pub fn did_something(&self) -> bool {
        matches!(self, Outcome::Done(_))
    }
}

/// Run the row named by its executor.
pub fn run(exec: &'static str, page: &mut PageState, overlay: &mut Overlay, input: Input) -> Outcome {
    match exec {
        "ex_zoom_in" => ex_zoom_in(page, overlay, input),
        "ex_zoom_out" => ex_zoom_out(page, overlay, input),
        "ex_zoom_all" => ex_zoom_all(page, overlay, input),
        "ex_zoom_window" => ex_zoom_window(page, overlay, input),
        "ex_zoom_prev" => ex_zoom_prev(page, overlay, input),
        "ex_zoom_picked" => ex_zoom_picked(page, overlay, input),
        "ex_pan" => ex_pan(page, overlay, input),
        "ex_orbit" => ex_orbit(page, overlay, input),
        "ex_view_top" => ex_view_top(page, overlay, input),
        "ex_view_front" => ex_view_front(page, overlay, input),
        "ex_view_solid" => ex_view_solid(page, overlay, input),
        "ex_layer_current" => ex_layer_current(page, overlay, input),
        "ex_layer_show" => ex_layer_show(page, overlay, input),
        "ex_layer_hide" => ex_layer_hide(page, overlay, input),
        "ex_text_real" => ex_text_real(page, overlay, input),
        "ex_snap_end" => ex_snap_end(page, overlay, input),
        "ex_snap_mid" => ex_snap_mid(page, overlay, input),
        "ex_snap_int" => ex_snap_int(page, overlay, input),
        "ex_snap_perp" => ex_snap_perp(page, overlay, input),
        "ex_snap_cen" => ex_snap_cen(page, overlay, input),
        "ex_snap_near" => ex_snap_near(page, overlay, input),
        "ex_snap_node" => ex_snap_node(page, overlay, input),
        "ex_layer_freeze" => ex_layer_freeze(page, overlay, input),
        "ex_layer_lock" => ex_layer_lock(page, overlay, input),
        "ex_measure_dist" => ex_measure_dist(page, overlay, input),
        "ex_measure_angle" => ex_measure_angle(page, overlay, input),
        "ex_measure_area" => ex_measure_area(page, overlay, input),
        "ex_dim_linear" => ex_dim_linear(page, overlay, input),
        "ex_dim_aligned" => ex_dim_aligned(page, overlay, input),
        "ex_dim_angular" => ex_dim_angular(page, overlay, input),
        "ex_dim_radius" => ex_dim_radius(page, overlay, input),
        "ex_leader" => ex_leader(page, overlay, input),
        "ex_grid" => ex_grid(page, overlay, input),
        "ex_axes" => ex_axes(page, overlay, input),
        "ex_levels" => ex_levels(page, overlay, input),
        "ex_hatch" => ex_hatch(page, overlay, input),
        "ex_units" => ex_units(page, overlay, input),
        "ex_view_back" => ex_view_back(page, overlay, input),
        "ex_view_forward" => ex_view_forward(page, overlay, input),
        other => Outcome::Missing(other),
    }
}

// ---------------------------------------------------------------- view

fn zoom_line(page: &PageState) -> String {
    if page.tab == Tab::Solid {
        format!("زوم المجسم {}%", (page.view3d.zoom * 100.0).round() as i32)
    } else {
        format!("زوم {}%", page.view2d.zoom_percent())
    }
}

fn ex_zoom_in(page: &mut PageState, _o: &mut Overlay, _i: Input) -> Outcome {
    if !page.has_drawing() {
        return Outcome::Refused("مفيش رسمة مفتوحة");
    }
    let (w, h) = page.view;
    match page.tab {
        Tab::Solid => page.view3d.zoom_by(1.25, w, h),
        _ => page.view2d.zoom_by(1.25, w, h),
    }
    Outcome::Done(zoom_line(page))
}

fn ex_zoom_out(page: &mut PageState, _o: &mut Overlay, _i: Input) -> Outcome {
    if !page.has_drawing() {
        return Outcome::Refused("مفيش رسمة مفتوحة");
    }
    let (w, h) = page.view;
    match page.tab {
        Tab::Solid => page.view3d.zoom_by(0.8, w, h),
        _ => page.view2d.zoom_by(0.8, w, h),
    }
    Outcome::Done(zoom_line(page))
}

fn ex_zoom_all(page: &mut PageState, _o: &mut Overlay, _i: Input) -> Outcome {
    if !page.has_drawing() {
        return Outcome::Refused("مفيش رسمة مفتوحة");
    }
    match page.tab {
        Tab::Solid => page.fit_solid(),
        _ => page.fit_plan(),
    }
    Outcome::Done(format!("الكل · {}", zoom_line(page)))
}

fn ex_zoom_window(page: &mut PageState, _o: &mut Overlay, input: Input) -> Outcome {
    if !page.has_drawing() {
        return Outcome::Refused("مفيش رسمة مفتوحة");
    }
    if page.tab == Tab::Solid {
        // A window is a box on a sheet. In the solid there is nothing to drag a box on: the
        // page says where the row works rather than doing something else and calling it the
        // same thing.
        return Outcome::Refused("زوم النافذة في البلان — حوّل للبلان");
    }
    let Some((a, b)) = input.drag else {
        return Outcome::Needs("اسحب نافذة على الرسمة");
    };
    page.view2d.zoom_window(a, b);
    Outcome::Done(format!("نافذة · {}", zoom_line(page)))
}

fn ex_zoom_prev(page: &mut PageState, _o: &mut Overlay, _i: Input) -> Outcome {
    if !page.has_drawing() {
        return Outcome::Refused("مفيش رسمة مفتوحة");
    }
    let back = match page.tab {
        Tab::Solid => page.view3d.prev(),
        _ => page.view2d.prev(),
    };
    if back {
        Outcome::Done(format!("الرؤية اللي قبلها · {}", zoom_line(page)))
    } else {
        Outcome::Refused("مفيش رؤية سابقة")
    }
}

fn ex_zoom_picked(page: &mut PageState, _o: &mut Overlay, _i: Input) -> Outcome {
    if !page.has_drawing() {
        return Outcome::Refused("مفيش رسمة مفتوحة");
    }
    if page.tab == Tab::Solid {
        return Outcome::Refused("زوم على المختار في البلان — المجسم ملوش اختيار لسه");
    }
    let Some((min, max)) = page.selected_box() else {
        return Outcome::Refused("مفيش عنصر مختار على البلان");
    };
    page.view2d.fit_element(min, max);
    Outcome::Done(format!("زوم على المختار · {}", zoom_line(page)))
}

fn ex_pan(page: &mut PageState, _o: &mut Overlay, input: Input) -> Outcome {
    if !page.has_drawing() {
        return Outcome::Refused("مفيش رسمة مفتوحة");
    }
    if input.delta[0] == 0.0 && input.delta[1] == 0.0 {
        return Outcome::Needs("اسحب الرسمة بإيدك");
    }
    let (_, h) = page.view;
    match page.tab {
        Tab::Solid => page.view3d.pan_by(input.delta[0], input.delta[1], h),
        _ => page.view2d.pan_by(input.delta[0], input.delta[1]),
    }
    Outcome::Done("تحريك".to_string())
}

fn ex_orbit(page: &mut PageState, _o: &mut Overlay, input: Input) -> Outcome {
    if !page.has_drawing() {
        return Outcome::Refused("مفيش رسمة مفتوحة");
    }
    if !page.has_solid() {
        return Outcome::Refused("الرسمة دي ملهاش مجسم — بلان بس");
    }
    // Orbiting is leaving the plan for the solid: a turn on a flat sheet is not a turn.
    page.tab = Tab::Solid;
    if input.delta[0] != 0.0 || input.delta[1] != 0.0 {
        page.view3d.orbit(input.delta[0], input.delta[1]);
    }
    Outcome::Done(format!(
        "مدار · سمت {:.0}° · ميل {:.0}°",
        page.view3d.cam.yaw.to_degrees(),
        page.view3d.cam.pitch.to_degrees()
    ))
}

fn preset(page: &mut PageState, which: super::super::view3d::Preset) -> Outcome {
    if !page.has_drawing() {
        return Outcome::Refused("مفيش رسمة مفتوحة");
    }
    if !page.has_solid() {
        return Outcome::Refused("الرسمة دي ملهاش مجسم — بلان بس");
    }
    page.tab = Tab::Solid;
    page.view3d.preset(which);
    Outcome::Done(which.ar().to_string())
}

fn ex_view_top(page: &mut PageState, _o: &mut Overlay, _i: Input) -> Outcome {
    preset(page, super::super::view3d::Preset::Top)
}

fn ex_view_front(page: &mut PageState, _o: &mut Overlay, _i: Input) -> Outcome {
    preset(page, super::super::view3d::Preset::Front)
}

fn ex_view_solid(page: &mut PageState, _o: &mut Overlay, _i: Input) -> Outcome {
    preset(page, super::super::view3d::Preset::Solid)
}

// ---------------------------------------------------------------- layers

fn ex_layer_current(page: &mut PageState, _o: &mut Overlay, input: Input) -> Outcome {
    if page.layers.is_empty() {
        return Outcome::Refused("الرسمة ملهاش طبقات");
    }
    let Some(i) = input.index else {
        return Outcome::Needs("اختار طبقة من القايمة");
    };
    if !page.layers.set_current(i) {
        return Outcome::Refused("الطبقة مجمّدة — فك التجميد الأول");
    }
    Outcome::Done(format!("الطبقة الحالية: {}", page.layers.current_name()))
}

fn ex_layer_show(page: &mut PageState, _o: &mut Overlay, _i: Input) -> Outcome {
    if page.layers.is_empty() {
        return Outcome::Refused("الرسمة ملهاش طبقات");
    }
    let name = page.layers.current_name().to_string();
    page.layers.show_current();
    page.after_layers();
    Outcome::Done(format!("{name} ظاهرة"))
}

fn ex_layer_hide(page: &mut PageState, _o: &mut Overlay, _i: Input) -> Outcome {
    if page.layers.is_empty() {
        return Outcome::Refused("الرسمة ملهاش طبقات");
    }
    let name = page.layers.current_name().to_string();
    page.layers.hide_current();
    page.after_layers();
    let (visible, hidden, _, _) = page.layers.counts();
    Outcome::Done(format!("{name} مخفية · {visible} ظاهر · {hidden} مخفي"))
}

// ---------------------------------------------------------------- text

fn ex_text_real(page: &mut PageState, _o: &mut Overlay, _i: Input) -> Outcome {
    if !page.has_drawing() {
        return Outcome::Refused("مفيش رسمة مفتوحة");
    }
    page.text_real = !page.text_real;
    Outcome::Done(if page.text_real {
        "المقاس الحقيقي: شغال — الكلام بمقاس الملف".to_string()
    } else {
        "المقاس الحقيقي: مقفول — الكلام بمقاس يتقري".to_string()
    })
}

// ---------------------------------------------------------------- snaps

/// One snap switched on or off. The row is a switch and says which way it went, because a
/// switch that does not say is a switch nobody trusts.
fn snap_toggle(page: &mut PageState, snap: Snap) -> Outcome {
    let on = page.snaps.toggle(snap);
    Outcome::Done(format!(
        "التقاط {}: {} · {} من ٧ شغالين",
        snap.ar(),
        if on { "شغال" } else { "مقفول" },
        page.snaps.count()
    ))
}

fn ex_snap_end(page: &mut PageState, _o: &mut Overlay, _i: Input) -> Outcome {
    snap_toggle(page, Snap::End)
}

fn ex_snap_mid(page: &mut PageState, _o: &mut Overlay, _i: Input) -> Outcome {
    snap_toggle(page, Snap::Mid)
}

fn ex_snap_int(page: &mut PageState, _o: &mut Overlay, _i: Input) -> Outcome {
    snap_toggle(page, Snap::Int)
}

fn ex_snap_perp(page: &mut PageState, _o: &mut Overlay, _i: Input) -> Outcome {
    snap_toggle(page, Snap::Perp)
}

fn ex_snap_cen(page: &mut PageState, _o: &mut Overlay, _i: Input) -> Outcome {
    snap_toggle(page, Snap::Cen)
}

fn ex_snap_near(page: &mut PageState, _o: &mut Overlay, _i: Input) -> Outcome {
    snap_toggle(page, Snap::Near)
}

fn ex_snap_node(page: &mut PageState, _o: &mut Overlay, _i: Input) -> Outcome {
    snap_toggle(page, Snap::Node)
}

// ---------------------------------------------------------------- freeze and lock

fn ex_layer_freeze(page: &mut PageState, _o: &mut Overlay, input: Input) -> Outcome {
    if page.layers.is_empty() {
        return Outcome::Refused("الرسمة ملهاش طبقات");
    }
    let i = input.index.unwrap_or_else(|| page.layers.current());
    if i == page.layers.current() {
        // The current layer is where new ink goes. Freezing it would send the next line
        // somewhere nothing is drawn, so the page refuses and says what to do first.
        return Outcome::Refused("مش هينفع تجمّد الطبقة الحالية — خلي طبقة تانية حالية الأول");
    }
    let Some(frozen) = page.layers.freeze(i) else {
        return Outcome::Refused("مفيش طبقة بالرقم ده");
    };
    let name = page.layers.rows[i].name.clone();
    page.after_layers();
    Outcome::Done(format!("{name}: {}", if frozen { "مجمّدة" } else { "فك التجميد" }))
}

fn ex_layer_lock(page: &mut PageState, _o: &mut Overlay, input: Input) -> Outcome {
    if page.layers.is_empty() {
        return Outcome::Refused("الرسمة ملهاش طبقات");
    }
    let i = input.index.unwrap_or_else(|| page.layers.current());
    let Some(locked) = page.layers.lock(i) else {
        return Outcome::Refused("مفيش طبقة بالرقم ده");
    };
    let name = page.layers.rows[i].name.clone();
    Outcome::Done(format!("{name}: {}", if locked { "مقفولة" } else { "مفتوحة" }))
}

// ---------------------------------------------------------------- the three measures

/// A measure's point. The row starts the measure when none is open, adds a point when one is,
/// and answers when the measure is finished - so pressing the row twice with no point on the
/// drawing is "done", never a second measure quietly replacing the first.
fn measure_point(page: &mut PageState, kind: MeasureKind, input: Input) -> Outcome {
    if !page.has_drawing() {
        return Outcome::Refused("مفيش رسمة مفتوحة");
    }
    let open = matches!(page.measure.as_ref().map(|m| m.kind()), Some(k) if k == kind);
    let mut m = if open {
        page.measure.take().unwrap_or_else(|| Measure::start(kind))
    } else {
        Measure::start(kind)
    };

    let Some(at) = input.at else {
        if let Some(answer) = m.result() {
            page.measure = None;
            return Outcome::Done(format!("{}: {}", kind.ar(), answer.line()));
        }
        let hint = m.waiting_for();
        page.measure = Some(m);
        return Outcome::Needs(hint);
    };

    let answer = m.push(at);
    match answer {
        Some(a) => {
            page.measure = None;
            Outcome::Done(format!("{}: {}", kind.ar(), a.line()))
        }
        None => {
            let hint = m.waiting_for();
            page.measure = Some(m);
            Outcome::Needs(hint)
        }
    }
}

fn ex_measure_dist(page: &mut PageState, _o: &mut Overlay, input: Input) -> Outcome {
    measure_point(page, MeasureKind::Distance, input)
}

fn ex_measure_angle(page: &mut PageState, _o: &mut Overlay, input: Input) -> Outcome {
    measure_point(page, MeasureKind::Angle, input)
}

fn ex_measure_area(page: &mut PageState, _o: &mut Overlay, input: Input) -> Outcome {
    measure_point(page, MeasureKind::Area, input)
}

// ---------------------------------------------------------------- dimensions

fn dim_hint(kind: DimKind, placed: usize) -> &'static str {
    match (kind, placed) {
        (_, 0) => "النقطة الأولى",
        (DimKind::Angular, 1) => "رأس الزاوية",
        (DimKind::Angular, 2) => "النقطة التالتة",
        _ => "النقطة التانية",
    }
}

/// Place a dimension's point, and draw it when it has enough. A placed dimension stays on the
/// page: it goes into the page's own ink, not the overlay the first Escape clears.
fn dim_point(page: &mut PageState, kind: DimKind, input: Input) -> Outcome {
    if !page.has_drawing() {
        return Outcome::Refused("مفيش رسمة مفتوحة");
    }
    if page.dim_kind != Some(kind) {
        page.dim_kind = Some(kind);
        page.dim_points.clear();
    }
    if let Some(at) = input.at {
        page.dim_points.push(at);
    } else if page.dim_points.len() < kind.needs() {
        return Outcome::Needs(dim_hint(kind, page.dim_points.len()));
    }

    if page.dim_points.len() < kind.needs() {
        return Outcome::Needs(dim_hint(kind, page.dim_points.len()));
    }

    let p = page.dim_points.clone();
    let d = match kind {
        DimKind::Angular => Dim::new(kind, p[0], p[1]).with_vertex(p[2]),
        _ => Dim::new(kind, p[0], p[1]),
    };
    let shapes = d.shapes();
    let said = d.text();
    page.dim_shapes.extend(shapes);
    page.dim_points.clear();
    page.dim_kind = None;
    if said.is_empty() {
        Outcome::Done(format!("{}: مرسوم", kind.ar()))
    } else {
        Outcome::Done(format!("{}: {}", kind.ar(), said))
    }
}

fn ex_dim_linear(page: &mut PageState, _o: &mut Overlay, input: Input) -> Outcome {
    dim_point(page, DimKind::Linear, input)
}

fn ex_dim_aligned(page: &mut PageState, _o: &mut Overlay, input: Input) -> Outcome {
    dim_point(page, DimKind::Aligned, input)
}

fn ex_dim_angular(page: &mut PageState, _o: &mut Overlay, input: Input) -> Outcome {
    dim_point(page, DimKind::Angular, input)
}

fn ex_dim_radius(page: &mut PageState, _o: &mut Overlay, input: Input) -> Outcome {
    dim_point(page, DimKind::Radius, input)
}

fn ex_leader(page: &mut PageState, _o: &mut Overlay, input: Input) -> Outcome {
    dim_point(page, DimKind::Leader, input)
}

// ---------------------------------------------------------------- the aids

fn ex_grid(page: &mut PageState, _o: &mut Overlay, _i: Input) -> Outcome {
    if !page.has_drawing() {
        return Outcome::Refused("مفيش رسمة مفتوحة");
    }
    page.aids.grid = !page.aids.grid;
    page.rebuild_aids();
    Outcome::Done(format!(
        "الشبكة: {} · {} خط",
        if page.aids.grid { "شغالة" } else { "مقفولة" },
        page.aid_shapes.iter().filter(|s| s.rank == 3).count()
    ))
}

fn ex_axes(page: &mut PageState, _o: &mut Overlay, _i: Input) -> Outcome {
    if !page.has_drawing() {
        return Outcome::Refused("مفيش رسمة مفتوحة");
    }
    page.aids.axes = !page.aids.axes;
    page.rebuild_aids();
    Outcome::Done(format!("المحاور: {}", if page.aids.axes { "ظاهرة" } else { "مخفية" }))
}

fn ex_levels(page: &mut PageState, _o: &mut Overlay, _i: Input) -> Outcome {
    if !page.has_drawing() {
        return Outcome::Refused("مفيش رسمة مفتوحة");
    }
    page.aids.levels = !page.aids.levels;
    page.rebuild_aids();
    let n = page.levels().len();
    Outcome::Done(format!(
        "المناسيب: {} · {n} منسوب",
        if page.aids.levels { "ظاهرة" } else { "مخفية" }
    ))
}

fn ex_hatch(page: &mut PageState, _o: &mut Overlay, _i: Input) -> Outcome {
    if !page.has_drawing() {
        return Outcome::Refused("مفيش رسمة مفتوحة");
    }
    if !page.aids.hatch && page.selected_polygon().is_none() {
        // A hatch fills a closed area. With nothing selected there is no area, and hatching
        // the whole drawing would be a fill of everything, which is not a hatch.
        return Outcome::Refused("اختار أوضة أو أرضية الأول، وبعدين هاتش");
    }
    page.aids.hatch = !page.aids.hatch;
    page.rebuild_aids();
    let n = page.aid_shapes.iter().filter(|s| s.rank == 1).count();
    Outcome::Done(format!(
        "الهاتش: {} · {n} خط",
        if page.aids.hatch { "شغال" } else { "مقفول" }
    ))
}

fn ex_units(page: &mut PageState, _o: &mut Overlay, _i: Input) -> Outcome {
    page.aids.units_m = !page.aids.units_m;
    Outcome::Done(page.aids.units_line())
}

// ---------------------------------------------------------------- back and forward

fn ex_view_back(page: &mut PageState, _o: &mut Overlay, _i: Input) -> Outcome {
    if !page.has_drawing() {
        return Outcome::Refused("مفيش رسمة مفتوحة");
    }
    let back = match page.tab {
        Tab::Solid => page.view3d.prev(),
        _ => page.view2d.prev(),
    };
    if back {
        Outcome::Done("رجوع الرؤية".to_string())
    } else {
        Outcome::Refused("مفيش رؤية تترجع ليها")
    }
}

fn ex_view_forward(page: &mut PageState, _o: &mut Overlay, _i: Input) -> Outcome {
    if !page.has_drawing() {
        return Outcome::Refused("مفيش رسمة مفتوحة");
    }
    let forward = match page.tab {
        Tab::Solid => page.view3d.next(),
        _ => page.view2d.next(),
    };
    if forward {
        Outcome::Done("تقدّم الرؤية".to_string())
    } else {
        Outcome::Refused("مفيش رؤية قدام")
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::core::page::palette::{self, Ready};

    fn page() -> PageState {
        let value: serde_json::Value =
            serde_json::from_str(crate::core::DEMO_JSON).unwrap_or(serde_json::Value::Null);
        let mut p = PageState::default();
        p.set_view(900.0, 520.0);
        p.open(&value, "").expect("the demo opens");
        p
    }

    fn overlay() -> Overlay {
        Overlay::default()
    }

    /// The demo plus the drawing's own ink on three layers: what the layer rows act on.
    fn page_with_ink() -> PageState {
        let mut v: serde_json::Value =
            serde_json::from_str(crate::core::DEMO_JSON).unwrap_or(serde_json::Value::Null);
        v["draw"] = serde_json::json!([
            {"k": "wall_face", "t": "line", "lay": "A-WALL", "c": "#28c8c8", "w": 0.35, "p": [[0, 0], [6000, 0]]},
            {"k": "wall_face", "t": "line", "lay": "A-WALL", "c": "#28c8c8", "w": 0.35, "p": [[6000, 0], [6000, 4000]]},
            {"k": "axis", "t": "line", "lay": "A-AXIS", "c": "#ff0000", "w": 0.2, "p": [[-1000, -1000], [7000, -1000]]},
            {"k": "text", "t": "text", "lay": "A-TEXT", "c": "#282828", "w": 0.0, "p": [[0, 5000, 300, 0]], "s": "غرفة"}
        ]);
        let mut p = PageState::default();
        p.set_view(900.0, 520.0);
        p.open(&v, "").expect("the demo with ink opens");
        p
    }

    /// Every row that says it runs, and the executor it names.
    fn running() -> Vec<(&'static str, &'static str)> {
        palette::TOOLS
            .iter()
            .filter_map(|t| match t.ready {
                Ready::Run { exec } => Some((t.en, exec)),
                Ready::Declared { .. } => None,
            })
            .collect()
    }

    #[test]
    fn slice_4a_runs_the_seventeen_rows_it_names() {
        let names = [
            "ex_zoom_in",
            "ex_zoom_out",
            "ex_zoom_all",
            "ex_zoom_window",
            "ex_zoom_prev",
            "ex_zoom_picked",
            "ex_pan",
            "ex_orbit",
            "ex_view_top",
            "ex_view_front",
            "ex_view_solid",
            "ex_layer_current",
            "ex_layer_show",
            "ex_layer_hide",
            "ex_text_real",
            "ex_view_back",
            "ex_view_forward",
        ];
        let mut p = page();
        let mut o = overlay();
        for name in names {
            let out = run(name, &mut p, &mut o, Input::default());
            assert_ne!(out, Outcome::Missing(name), "{name} is not wired");
        }
    }

    #[test]
    fn no_pressable_row_is_without_an_executor() {
        // The rule, in the words it was asked for: a row the page shows with a button behind
        // it, and nothing behind the button, is a failure. Not a note, not a list - a failure.
        let mut p = page_with_ink();
        let mut o = overlay();
        let missing: Vec<&'static str> = running()
            .into_iter()
            .filter(|(_, exec)| run(exec, &mut p, &mut o, Input::default()) == Outcome::Missing(exec))
            .map(|(name, _)| name)
            .collect();
        assert!(missing.is_empty(), "rows with a button and nothing behind it: {missing:?}");
    }

    #[test]
    fn a_placed_dimension_stays_on_the_page_and_carries_its_number() {
        let mut p = page();
        let mut o = overlay();
        let first = run("ex_dim_linear", &mut p, &mut o, Input { at: Some([0.0, 0.0]), ..Input::default() });
        assert_eq!(first, Outcome::Needs("النقطة التانية"));
        let done = run("ex_dim_linear", &mut p, &mut o, Input { at: Some([6000.0, 0.0]), ..Input::default() });
        assert!(done.line().contains("6000"), "{done:?}");
        assert!(!p.dim_shapes.is_empty(), "the dimension is on the page");
        assert!(p.dim_shapes.iter().any(|s| s.label == "6000"));
        assert!(p.page_ink().len() > p.visible_ink().len(), "the page draws it");
    }

    #[test]
    fn an_angular_dimension_asks_for_its_vertex_and_measures_there() {
        let mut p = page();
        let mut o = overlay();
        run("ex_dim_angular", &mut p, &mut o, Input { at: Some([1000.0, 0.0]), ..Input::default() });
        let second = run("ex_dim_angular", &mut p, &mut o, Input { at: Some([0.0, 1000.0]), ..Input::default() });
        assert_eq!(second, Outcome::Needs("النقطة التالتة"));
        let done = run("ex_dim_angular", &mut p, &mut o, Input { at: Some([0.0, 0.0]), ..Input::default() });
        assert!(done.line().contains("90.0°"), "{done:?}");
    }

    #[test]
    fn the_aids_are_ink_the_page_adds_and_removes_and_the_grid_says_how_many_lines() {
        let mut p = page();
        let mut o = overlay();
        let on = run("ex_grid", &mut p, &mut o, Input::default());
        assert!(on.line().contains("شغالة"), "{on:?}");
        let lines = p.aid_shapes.len();
        assert!(lines > 0);
        let off = run("ex_grid", &mut p, &mut o, Input::default());
        assert!(off.line().contains("مقفولة"), "{off:?}");
        assert_eq!(p.aid_shapes.len(), 0, "a grid switched off leaves nothing behind");
    }

    #[test]
    fn a_hatch_needs_an_area_and_says_so_before_it_fills_anything() {
        let mut p = page();
        let mut o = overlay();
        let refused = run("ex_hatch", &mut p, &mut o, Input::default());
        assert!(matches!(refused, Outcome::Refused(_)), "{refused:?}");
        assert!(!p.aids.hatch);
        let room = p
            .sheet
            .as_ref()
            .and_then(|s| s.plan.iter().find(|sh| sh.points.len() >= 3).map(|sh| sh.id.clone()));
        if let Some(room) = room {
            p.select(room, "أوضة", "");
            let on = run("ex_hatch", &mut p, &mut o, Input::default());
            assert!(on.line().contains("شغال"), "{on:?}");
            assert!(p.aid_shapes.iter().any(|s| s.rank == 1));
        }
    }

    #[test]
    fn the_units_row_changes_what_the_page_says_and_draws_nothing() {
        let mut p = page();
        let mut o = overlay();
        let before = p.aid_shapes.len();
        let out = run("ex_units", &mut p, &mut o, Input::default());
        assert!(out.line().contains("متر"), "{out:?}");
        assert_eq!(p.aid_shapes.len(), before);
    }

    #[test]
    fn every_snap_row_is_a_switch_that_says_which_way_it_went() {
        let mut p = page();
        let mut o = overlay();
        let before = p.snaps.count();
        let out = run("ex_snap_mid", &mut p, &mut o, Input::default());
        assert!(out.did_something());
        assert_eq!(p.snaps.count(), before - 1);
        assert!(out.line().contains("مقفول"));
        let back = run("ex_snap_mid", &mut p, &mut o, Input::default());
        assert!(back.line().contains("شغال"));
        assert_eq!(p.snaps.count(), before);
    }

    #[test]
    fn a_distance_measure_asks_for_the_second_point_then_answers() {
        let mut p = page();
        let mut o = overlay();
        let first = run("ex_measure_dist", &mut p, &mut o, Input { at: Some([0.0, 0.0]), ..Input::default() });
        assert_eq!(first, Outcome::Needs("النقطة التانية"));
        let done = run("ex_measure_dist", &mut p, &mut o, Input { at: Some([3000.0, 4000.0]), ..Input::default() });
        assert!(done.line().contains("5000 مم"), "{done:?}");
        assert!(p.measure.is_none(), "a finished measure is closed");
    }

    #[test]
    fn an_area_keeps_collecting_and_closes_when_the_row_is_pressed_with_no_point() {
        let mut p = page();
        let mut o = overlay();
        for at in [[0.0, 0.0], [6000.0, 0.0], [6000.0, 1000.0], [0.0, 1000.0]] {
            let out = run("ex_measure_area", &mut p, &mut o, Input { at: Some(at), ..Input::default() });
            assert!(!out.line().contains("م²"), "an area is not closed by its third point");
        }
        let done = run("ex_measure_area", &mut p, &mut o, Input::default());
        assert!(done.line().contains("6.00 م²"), "{done:?}");
    }

    #[test]
    fn a_measure_on_an_empty_page_refuses_instead_of_collecting_points_in_nowhere() {
        let mut p = PageState::default();
        p.set_view(900.0, 520.0);
        let mut o = overlay();
        let out = run("ex_measure_dist", &mut p, &mut o, Input { at: Some([0.0, 0.0]), ..Input::default() });
        assert!(matches!(out, Outcome::Refused(_)), "{out:?}");
        assert!(p.measure.is_none());
    }

    #[test]
    fn the_current_layer_cannot_be_frozen_and_the_page_says_what_to_do_first() {
        let mut p = page_with_ink();
        let mut o = overlay();
        let out = run("ex_layer_freeze", &mut p, &mut o, Input::default());
        assert_eq!(
            out,
            Outcome::Refused("مش هينفع تجمّد الطبقة الحالية — خلي طبقة تانية حالية الأول")
        );
        let other = p.layers.find("A-WALL").expect("the wall layer");
        assert!(p.layers.set_current(other));
        let out = run("ex_layer_freeze", &mut p, &mut o, Input { index: Some(0), ..Input::default() });
        assert!(out.line().contains("مجمّدة"), "{out:?}");
        assert!(!p.visible_ink().is_empty(), "the frozen layer's ink is gone, the rest stays");
    }

    #[test]
    fn a_locked_layer_is_still_drawn_and_is_not_a_target() {
        let mut p = page_with_ink();
        let mut o = overlay();
        let wall = p.layers.find("A-WALL").expect("the wall layer");
        let before = p.visible_ink().len();
        let out = run("ex_layer_lock", &mut p, &mut o, Input { index: Some(wall), ..Input::default() });
        assert!(out.line().contains("مقفولة"), "{out:?}");
        assert_eq!(p.visible_ink().len(), before, "locking does not hide");
        let probe = crate::core::geom::SheetShape {
            pts: vec![[0.0, 0.0], [1.0, 0.0]],
            color: [0.0, 0.0, 0.0],
            weight: 0.0,
            id: String::new(),
            space: "page".to_string(),
            closed: false,
            rank: 3,
            label: String::new(),
            height: 0.0,
            layer: "A-WALL".to_string(),
        };
        assert!(!p.layers.touchable(&probe));
    }

    #[test]
    fn zoom_in_moves_the_camera_and_says_the_number_it_reached() {
        let mut p = page();
        let mut o = overlay();
        let before = p.view2d.zoom;
        let out = run("ex_zoom_in", &mut p, &mut o, Input::default());
        assert!(p.view2d.zoom > before);
        assert_eq!(out, Outcome::Done(format!("زوم {}%", p.view2d.zoom_percent())));
        assert!(out.line().contains("125"));
    }

    #[test]
    fn zoom_all_returns_to_the_fitted_view_and_empties_the_back_stack() {
        let mut p = page();
        let mut o = overlay();
        run("ex_zoom_in", &mut p, &mut o, Input::default());
        run("ex_zoom_window", &mut p, &mut o, Input { drag: Some(([0.0, 0.0], [3000.0, 2000.0])), ..Input::default() });
        assert!(p.view2d.can_back());
        let out = run("ex_zoom_all", &mut p, &mut o, Input::default());
        assert!(out.did_something());
        assert_eq!(p.view2d.zoom, 1.0);
        assert!(!p.view2d.can_back());
    }

    #[test]
    fn a_row_that_needs_a_window_says_so_instead_of_zooming_somewhere() {
        let mut p = page();
        let mut o = overlay();
        let before = (p.view2d.center, p.view2d.extents);
        let out = run("ex_zoom_window", &mut p, &mut o, Input::default());
        assert_eq!(out, Outcome::Needs("اسحب نافذة على الرسمة"));
        assert_eq!((p.view2d.center, p.view2d.extents), before, "nothing moved");
    }

    #[test]
    fn the_back_arrow_says_there_is_nothing_to_go_back_to() {
        let mut p = page();
        let mut o = overlay();
        assert_eq!(run("ex_view_back", &mut p, &mut o, Input::default()), Outcome::Refused("مفيش رؤية تترجع ليها"));
    }

    #[test]
    fn top_takes_the_page_to_the_solid_looking_straight_down() {
        let mut p = page();
        let mut o = overlay();
        let out = run("ex_view_top", &mut p, &mut o, Input::default());
        assert_eq!(p.tab, Tab::Solid);
        assert!((p.view3d.cam.pitch - std::f32::consts::FRAC_PI_2).abs() < 0.001);
        assert_eq!(out.line(), "أعلى");
    }

    #[test]
    fn hiding_the_current_layer_takes_its_ink_off_the_page() {
        let mut p = page_with_ink();
        let mut o = overlay();
        let before = p.visible_ink().len();
        assert!(before >= 4, "the ink is on the page to begin with: {before}");
        // The current layer is 0, which carries none of the ink, so hide the layer that does.
        let wall = p.layers.find("A-WALL").expect("the wall layer exists");
        assert!(p.layers.set_current(wall));
        let out = run("ex_layer_hide", &mut p, &mut o, Input::default());
        assert!(out.did_something(), "{out:?}");
        assert_eq!(p.visible_ink().len(), before - 2, "the two wall strokes went");
        let shown = run("ex_layer_show", &mut p, &mut o, Input::default());
        assert!(shown.did_something());
        assert_eq!(p.visible_ink().len(), before);
    }

    #[test]
    fn making_a_layer_current_without_naming_one_asks_which() {
        let mut p = page_with_ink();
        let mut o = overlay();
        assert!(!p.layers.is_empty(), "the page has layers");
        assert_eq!(run("ex_layer_current", &mut p, &mut o, Input::default()), Outcome::Needs("اختار طبقة من القايمة"));
        let out = run("ex_layer_current", &mut p, &mut o, Input { index: Some(0), ..Input::default() });
        assert!(out.did_something());
    }

    #[test]
    fn real_text_size_is_a_switch_that_says_which_way_it_went() {
        let mut p = page();
        let mut o = overlay();
        assert!(!p.text_real);
        let on = run("ex_text_real", &mut p, &mut o, Input::default());
        assert!(p.text_real);
        assert!(on.line().contains("شغال"));
        let off = run("ex_text_real", &mut p, &mut o, Input::default());
        assert!(!p.text_real);
        assert!(off.line().contains("مقفول"));
    }

    #[test]
    fn every_row_that_needs_the_sheet_refuses_on_an_empty_page() {
        let mut p = PageState::default();
        p.set_view(900.0, 520.0);
        let mut o = overlay();
        for name in ["ex_zoom_in", "ex_zoom_all", "ex_pan", "ex_orbit", "ex_view_top", "ex_text_real"] {
            let out = run(name, &mut p, &mut o, Input::default());
            assert!(matches!(out, Outcome::Refused(_)), "{name} on an empty page: {out:?}");
        }
    }
}
