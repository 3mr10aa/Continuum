//! The 82 tools, as one table.
//!
//! One row per tool, and the row is the only place the page learns three things about it:
//! the shortcut that runs it, the section it sits in, and whether it runs today or waits for
//! the editor - and when it waits, the Arabic sentence the row shows on the page while it
//! waits. A row that runs names the function that executes it. Nothing here draws anything,
//! so the whole table can be checked without a window: the count, the shortcuts, the
//! sentences.
//!
//! The line the whole table is divided by is the page's own rule: a tool either writes into
//! the drawing file or it does not. Reading and annotating the display runs today (39 rows).
//! Writing into the file waits for the editor that does not exist yet (43 rows), and each of
//! those 43 says so in its own row, in Arabic, on the page.

pub mod exec;
pub mod keys;

use super::state::Section;

/// What a row can do right now.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Ready {
    /// It runs: the named function executes it.
    Run { exec: &'static str },
    /// It waits, and this is the sentence the row shows while it waits.
    Declared { why: &'static str },
}

impl Ready {
    pub fn runs(self) -> bool {
        matches!(self, Ready::Run { .. })
    }

    /// The Arabic sentence a declared row carries. Empty for a row that runs: a row that
    /// works has nothing to explain.
    pub fn why(self) -> &'static str {
        match self {
            Ready::Run { .. } => "",
            Ready::Declared { why } => why,
        }
    }

    pub fn exec(self) -> &'static str {
        match self {
            Ready::Run { exec } => exec,
            Ready::Declared { .. } => "",
        }
    }
}

/// One row.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Tool {
    /// The number the page prints beside the row. It is the tool's identity in the log.
    pub n: u8,
    pub section: Section,
    pub ar: &'static str,
    pub en: &'static str,
    /// The shortcut. Every one is typeable: letters, digits, and the two chords the page
    /// answers to.
    pub key: &'static str,
    pub ready: Ready,
    /// Written by this rebuild, rather than rewritten from the page it replaces.
    pub new: bool,
}

/// What a typed line resolved to.
#[derive(Debug, Clone, PartialEq)]
pub enum Resolved {
    Found(&'static Tool),
    /// A prefix that fits more than one row: the page lists them instead of guessing.
    Ambiguous(Vec<&'static str>),
    None,
}

pub const TOOLS: [Tool; 82] = [
    Tool { n: 1, section: Section::Draw, ar: "خط", en: "Line", key: "L", ready: Ready::Declared { why: "محرر الرسم — مش موجود" }, new: false },
    Tool { n: 2, section: Section::Draw, ar: "بولى لاين", en: "Polyline", key: "PL", ready: Ready::Declared { why: "محرر الرسم — مش موجود" }, new: false },
    Tool { n: 3, section: Section::Draw, ar: "مستطيل", en: "Rectangle", key: "REC", ready: Ready::Declared { why: "محرر الرسم — مش موجود" }, new: false },
    Tool { n: 4, section: Section::Draw, ar: "دايرة", en: "Circle", key: "C", ready: Ready::Declared { why: "محرر الرسم — مش موجود" }, new: false },
    Tool { n: 5, section: Section::Draw, ar: "قوس", en: "Arc", key: "A", ready: Ready::Declared { why: "محرر الرسم — مش موجود" }, new: false },
    Tool { n: 6, section: Section::Draw, ar: "منحنى", en: "Spline", key: "SPL", ready: Ready::Declared { why: "محرر الرسم — مش موجود" }, new: false },
    Tool { n: 7, section: Section::Edit, ar: "نقل", en: "Move", key: "M", ready: Ready::Declared { why: "محرر التعديل — مش موجود" }, new: false },
    Tool { n: 8, section: Section::Edit, ar: "نسخ", en: "Copy", key: "CO", ready: Ready::Declared { why: "محرر التعديل — مش موجود" }, new: false },
    Tool { n: 9, section: Section::Edit, ar: "تدوير", en: "Rotate", key: "RO", ready: Ready::Declared { why: "محرر التعديل — مش موجود" }, new: false },
    Tool { n: 10, section: Section::Edit, ar: "تحجيم", en: "Scale", key: "SC", ready: Ready::Declared { why: "محرر التعديل — مش موجود" }, new: false },
    Tool { n: 11, section: Section::Edit, ar: "إزاحة", en: "Offset", key: "O", ready: Ready::Declared { why: "محرر التعديل — مش موجود" }, new: false },
    Tool { n: 12, section: Section::Edit, ar: "قص", en: "Trim", key: "TR", ready: Ready::Declared { why: "محرر التعديل — مش موجود" }, new: false },
    Tool { n: 13, section: Section::Edit, ar: "تمديد", en: "Extend", key: "EX", ready: Ready::Declared { why: "محرر التعديل — مش موجود" }, new: false },
    Tool { n: 14, section: Section::Edit, ar: "مرايا", en: "Mirror", key: "MI", ready: Ready::Declared { why: "محرر التعديل — مش موجود" }, new: false },
    Tool { n: 15, section: Section::Edit, ar: "مصفوفة", en: "Array", key: "AR", ready: Ready::Declared { why: "محرر التعديل — مش موجود" }, new: false },
    Tool { n: 16, section: Section::Edit, ar: "مسح", en: "Erase", key: "E", ready: Ready::Declared { why: "محرر التعديل — مش موجود" }, new: false },
    Tool { n: 17, section: Section::Snap, ar: "نهاية", en: "Endpoint", key: "END", ready: Ready::Run { exec: "ex_snap_end" }, new: true },
    Tool { n: 18, section: Section::Snap, ar: "منتصف", en: "Midpoint", key: "MID", ready: Ready::Run { exec: "ex_snap_mid" }, new: true },
    Tool { n: 19, section: Section::Snap, ar: "تقاطع", en: "Intersection", key: "INT", ready: Ready::Run { exec: "ex_snap_int" }, new: true },
    Tool { n: 20, section: Section::Snap, ar: "تعامد", en: "Perpendicular", key: "PER", ready: Ready::Run { exec: "ex_snap_perp" }, new: true },
    Tool { n: 21, section: Section::Snap, ar: "مركز", en: "Center", key: "CEN", ready: Ready::Run { exec: "ex_snap_cen" }, new: true },
    Tool { n: 22, section: Section::Snap, ar: "أقرب", en: "Nearest", key: "NEA", ready: Ready::Run { exec: "ex_snap_near" }, new: true },
    Tool { n: 23, section: Section::Snap, ar: "نقطة", en: "Node", key: "NOD", ready: Ready::Run { exec: "ex_snap_node" }, new: true },
    Tool { n: 24, section: Section::Layers, ar: "الحالية", en: "Current", key: "CLAYER", ready: Ready::Run { exec: "ex_layer_current" }, new: false },
    Tool { n: 25, section: Section::Layers, ar: "إظهار", en: "Show", key: "LAYON", ready: Ready::Run { exec: "ex_layer_show" }, new: false },
    Tool { n: 26, section: Section::Layers, ar: "إخفاء", en: "Hide", key: "LAYOFF", ready: Ready::Run { exec: "ex_layer_hide" }, new: false },
    Tool { n: 27, section: Section::Layers, ar: "تجميد", en: "Freeze", key: "LAYFRZ", ready: Ready::Run { exec: "ex_layer_freeze" }, new: true },
    Tool { n: 28, section: Section::Layers, ar: "قفل", en: "Lock", key: "LAYLCK", ready: Ready::Run { exec: "ex_layer_lock" }, new: true },
    Tool { n: 29, section: Section::View, ar: "زوم داخل", en: "Zoom in", key: "Z+", ready: Ready::Run { exec: "ex_zoom_in" }, new: false },
    Tool { n: 30, section: Section::View, ar: "زوم خارج", en: "Zoom out", key: "Z-", ready: Ready::Run { exec: "ex_zoom_out" }, new: false },
    Tool { n: 31, section: Section::View, ar: "زوم كل", en: "Zoom all", key: "ZA", ready: Ready::Run { exec: "ex_zoom_all" }, new: false },
    Tool { n: 32, section: Section::View, ar: "زوم نافذة", en: "Zoom window", key: "ZW", ready: Ready::Run { exec: "ex_zoom_window" }, new: false },
    Tool { n: 33, section: Section::View, ar: "زوم سابق", en: "Zoom previous", key: "ZP", ready: Ready::Run { exec: "ex_zoom_prev" }, new: false },
    Tool { n: 34, section: Section::View, ar: "زوم على المختار", en: "Zoom selection", key: "Z", ready: Ready::Run { exec: "ex_zoom_picked" }, new: false },
    Tool { n: 35, section: Section::View, ar: "تحريك", en: "Pan", key: "P", ready: Ready::Run { exec: "ex_pan" }, new: false },
    Tool { n: 36, section: Section::View, ar: "مدار 3D", en: "Orbit 3D", key: "3DO", ready: Ready::Run { exec: "ex_orbit" }, new: false },
    Tool { n: 37, section: Section::View, ar: "أعلى", en: "Top", key: "TOP", ready: Ready::Run { exec: "ex_view_top" }, new: false },
    Tool { n: 38, section: Section::View, ar: "أمام", en: "Front", key: "FRONT", ready: Ready::Run { exec: "ex_view_front" }, new: false },
    Tool { n: 39, section: Section::View, ar: "مجسم", en: "Solid", key: "VS", ready: Ready::Run { exec: "ex_view_solid" }, new: false },
    Tool { n: 40, section: Section::Measure, ar: "مسافة", en: "Distance", key: "DI", ready: Ready::Run { exec: "ex_measure_dist" }, new: true },
    Tool { n: 41, section: Section::Measure, ar: "زاوية", en: "Angle", key: "ANG", ready: Ready::Run { exec: "ex_measure_angle" }, new: true },
    Tool { n: 42, section: Section::Measure, ar: "مساحة", en: "Area", key: "AA", ready: Ready::Run { exec: "ex_measure_area" }, new: true },
    Tool { n: 43, section: Section::Text, ar: "خطي", en: "Linear", key: "DLI", ready: Ready::Run { exec: "ex_dim_linear" }, new: true },
    Tool { n: 44, section: Section::Text, ar: "محاذي", en: "Aligned", key: "DAL", ready: Ready::Run { exec: "ex_dim_aligned" }, new: true },
    Tool { n: 45, section: Section::Text, ar: "زاوي", en: "Angular", key: "DAN", ready: Ready::Run { exec: "ex_dim_angular" }, new: true },
    Tool { n: 46, section: Section::Text, ar: "نصف قطر", en: "Radius", key: "DRA", ready: Ready::Run { exec: "ex_dim_radius" }, new: true },
    Tool { n: 47, section: Section::Text, ar: "سهم", en: "Leader", key: "LE", ready: Ready::Run { exec: "ex_leader" }, new: true },
    Tool { n: 48, section: Section::Text, ar: "نص", en: "Text", key: "T", ready: Ready::Declared { why: "الكتابة على الرسمة محتاجة محرر" }, new: false },
    Tool { n: 49, section: Section::Text, ar: "منسوب نقطة", en: "Spot level", key: "EL", ready: Ready::Declared { why: "الكتابة على الرسمة محتاجة محرر" }, new: false },
    Tool { n: 50, section: Section::Text, ar: "وسم أوضة", en: "Room tag", key: "RT", ready: Ready::Declared { why: "الكتابة على الرسمة محتاجة محرر" }, new: false },
    Tool { n: 51, section: Section::Text, ar: "وسم بالفئة", en: "Category tag", key: "TG", ready: Ready::Declared { why: "الكتابة على الرسمة محتاجة محرر" }, new: false },
    Tool { n: 52, section: Section::Text, ar: "خط تفصيل", en: "Detail line", key: "DL", ready: Ready::Declared { why: "الكتابة على الرسمة محتاجة محرر" }, new: false },
    Tool { n: 53, section: Section::Text, ar: "المقاس الحقيقي", en: "Real text size", key: "TXS", ready: Ready::Run { exec: "ex_text_real" }, new: false },
    Tool { n: 54, section: Section::Back, ar: "رجوع الرؤية", en: "View back", key: "Ctrl+Z", ready: Ready::Run { exec: "ex_view_back" }, new: false },
    Tool { n: 55, section: Section::Back, ar: "تقدّم الرؤية", en: "View forward", key: "Ctrl+Y", ready: Ready::Run { exec: "ex_view_forward" }, new: false },
    Tool { n: 56, section: Section::Aids, ar: "شبكة", en: "Grid", key: "G", ready: Ready::Run { exec: "ex_grid" }, new: true },
    Tool { n: 57, section: Section::Aids, ar: "محاور", en: "Axes", key: "AX", ready: Ready::Run { exec: "ex_axes" }, new: true },
    Tool { n: 58, section: Section::Aids, ar: "مناسيب", en: "Levels", key: "LV", ready: Ready::Run { exec: "ex_levels" }, new: true },
    Tool { n: 59, section: Section::Aids, ar: "هاتش", en: "Hatch", key: "H", ready: Ready::Run { exec: "ex_hatch" }, new: true },
    Tool { n: 60, section: Section::Aids, ar: "وحدة القياس", en: "Units", key: "UN", ready: Ready::Run { exec: "ex_units" }, new: true },
    Tool { n: 61, section: Section::Building, ar: "حيطة", en: "Wall", key: "WA", ready: Ready::Declared { why: "عناصر المبنى محتاجة محرر" }, new: false },
    Tool { n: 62, section: Section::Building, ar: "عمود", en: "Column", key: "CL", ready: Ready::Declared { why: "عناصر المبنى محتاجة محرر" }, new: false },
    Tool { n: 63, section: Section::Building, ar: "باب", en: "Door", key: "DR", ready: Ready::Declared { why: "عناصر المبنى محتاجة محرر" }, new: false },
    Tool { n: 64, section: Section::Building, ar: "شباك", en: "Window", key: "WN", ready: Ready::Declared { why: "عناصر المبنى محتاجة محرر" }, new: false },
    Tool { n: 65, section: Section::Building, ar: "أرضية", en: "Floor", key: "SB", ready: Ready::Declared { why: "عناصر المبنى محتاجة محرر" }, new: false },
    Tool { n: 66, section: Section::Building, ar: "منسوب", en: "Level", key: "LVL", ready: Ready::Declared { why: "عناصر المبنى محتاجة محرر" }, new: false },
    Tool { n: 67, section: Section::Building, ar: "محور", en: "Grid line", key: "GRL", ready: Ready::Declared { why: "الموديل مفيهوش خط محاور — المحاور حبر شيت بس" }, new: false },
    Tool { n: 68, section: Section::Building, ar: "أوضة", en: "Room", key: "RM", ready: Ready::Declared { why: "عناصر المبنى محتاجة محرر" }, new: false },
    Tool { n: 69, section: Section::Rebar, ar: "خط تسليح", en: "Rebar line", key: "RB", ready: Ready::Declared { why: "محتاج طبقة تسليح في الموديل — مش محرر" }, new: false },
    Tool { n: 70, section: Section::Rebar, ar: "علامة سيخ", en: "Bar mark", key: "BM", ready: Ready::Declared { why: "محتاج طبقة تسليح في الموديل — مش محرر" }, new: false },
    Tool { n: 71, section: Section::Rebar, ar: "خطاف 90°", en: "Hook 90", key: "H90", ready: Ready::Declared { why: "محتاج طبقة تسليح في الموديل — مش محرر" }, new: false },
    Tool { n: 72, section: Section::Rebar, ar: "خطاف 135°", en: "Hook 135", key: "H135", ready: Ready::Declared { why: "محتاج طبقة تسليح في الموديل — مش محرر" }, new: false },
    Tool { n: 73, section: Section::Rebar, ar: "كانة", en: "Stirrup", key: "ST", ready: Ready::Declared { why: "محتاج طبقة تسليح في الموديل — مش محرر" }, new: false },
    Tool { n: 74, section: Section::Rebar, ar: "غطاء خرسانة", en: "Concrete cover", key: "CV", ready: Ready::Declared { why: "محتاج طبقة تسليح في الموديل — مش محرر" }, new: false },
    Tool { n: 75, section: Section::Rebar, ar: "تباعد c/c", en: "Spacing", key: "SP", ready: Ready::Declared { why: "محتاج طبقة تسليح في الموديل — مش محرر" }, new: false },
    Tool { n: 76, section: Section::Rebar, ar: "جدول تسليح", en: "Bar schedule", key: "BT", ready: Ready::Declared { why: "محتاج طبقة تسليح في الموديل — مش محرر" }, new: false },
    Tool { n: 77, section: Section::Rebar, ar: "قطر 8", en: "Bar 8", key: "D8", ready: Ready::Declared { why: "محتاج طبقة تسليح في الموديل — مش محرر" }, new: false },
    Tool { n: 78, section: Section::Rebar, ar: "قطر 10", en: "Bar 10", key: "D10", ready: Ready::Declared { why: "محتاج طبقة تسليح في الموديل — مش محرر" }, new: false },
    Tool { n: 79, section: Section::Rebar, ar: "قطر 12", en: "Bar 12", key: "D12", ready: Ready::Declared { why: "محتاج طبقة تسليح في الموديل — مش محرر" }, new: false },
    Tool { n: 80, section: Section::Rebar, ar: "قطر 16", en: "Bar 16", key: "D16", ready: Ready::Declared { why: "محتاج طبقة تسليح في الموديل — مش محرر" }, new: false },
    Tool { n: 81, section: Section::Rebar, ar: "قطر 20", en: "Bar 20", key: "D20", ready: Ready::Declared { why: "محتاج طبقة تسليح في الموديل — مش محرر" }, new: false },
    Tool { n: 82, section: Section::Rebar, ar: "قطر 25", en: "Bar 25", key: "D25", ready: Ready::Declared { why: "محتاج طبقة تسليح في الموديل — مش محرر" }, new: false },
];

/// How many rows run, and how many wait. Counted from the table, never typed.
pub fn runs() -> usize {
    TOOLS.iter().filter(|t| t.ready.runs()).count()
}

pub fn declared() -> usize {
    TOOLS.len() - runs()
}

/// How many rows this rebuild wrote.
pub fn new_count() -> usize {
    TOOLS.iter().filter(|t| t.new).count()
}

/// The line the log prints at every start. Every number in it is counted from the table
/// above at the moment it is asked for, so the log and the page cannot disagree, and a
/// hand-typed number cannot pass the test that reads this back.
pub fn count_line() -> String {
    format!(
        "core tools: {}/{} run · {} declared · {} new this build",
        runs(),
        TOOLS.len(),
        declared(),
        new_count()
    )
}

/// The rows of one section, in table order.
pub fn in_section(section: Section) -> Vec<&'static Tool> {
    TOOLS.iter().filter(|t| t.section == section).collect()
}

/// What a section tab states: how many of its rows run, out of how many it holds. A section
/// whose rows all wait says "0/6" rather than looking as full as the section that works.
pub fn section_counts(section: Section) -> (usize, usize) {
    let rows = in_section(section);
    (rows.iter().filter(|t| t.ready.runs()).count(), rows.len())
}

/// A row by its number.
pub fn by_number(n: u8) -> Option<&'static Tool> {
    TOOLS.iter().find(|t| t.n == n)
}

/// A row by its shortcut, exactly. This is how a chord reaches a tool: Ctrl+Z is a key like
/// any other, it is just pressed with a modifier held.
pub fn by_key(key: &str) -> Option<&'static Tool> {
    let k = key.trim();
    TOOLS.iter().find(|t| t.key.eq_ignore_ascii_case(k))
}

/// Resolve a typed line: a shortcut first, then a name in either language, then a prefix of
/// one. A prefix that fits two rows is refused as ambiguous, never guessed.
pub fn resolve(line: &str) -> Resolved {
    let line = line.trim();
    if line.is_empty() {
        return Resolved::None;
    }
    if let Some(t) = by_key(line) {
        return Resolved::Found(t);
    }
    let lower = line.to_lowercase();
    for t in TOOLS.iter() {
        if t.en.to_lowercase() == lower || t.ar == line {
            return Resolved::Found(t);
        }
    }
    let mut hits: Vec<&'static Tool> = Vec::new();
    for t in TOOLS.iter() {
        if t.en.to_lowercase().starts_with(&lower) || t.ar.starts_with(line) {
            hits.push(t);
        }
    }
    match hits.len() {
        0 => Resolved::None,
        1 => Resolved::Found(hits[0]),
        _ => Resolved::Ambiguous(hits.iter().map(|t| t.key).collect()),
    }
}

/// Two rows with one shortcut is the defect the old page had: the second one can never be
/// reached, and the list looks complete. Empty is the only acceptable answer.
pub fn repeated_keys() -> Vec<&'static str> {
    let mut seen: Vec<&'static str> = Vec::new();
    let mut twice: Vec<&'static str> = Vec::new();
    for t in TOOLS.iter() {
        let k = t.key.to_uppercase();
        if seen.iter().any(|s| s.to_uppercase() == k) {
            twice.push(t.key);
        } else {
            seen.push(t.key);
        }
    }
    twice
}

/// A shortcut nobody can type is a tool with no path. Letters, digits, the two chords and
/// the two zoom keys are what a keyboard has.
pub fn untypeable_keys() -> Vec<&'static str> {
    TOOLS
        .iter()
        .map(|t| t.key)
        .filter(|k| {
            k.is_empty()
                || !k.chars().all(|c| c.is_ascii_alphanumeric() || matches!(c, '+' | '-' | '.' | '_'))
        })
        .collect()
}

// ---------------------------------------------------------------- the scale list

/// The scale section is the one section whose rows are not tools: one row per drawing scale,
/// the list a drafter already knows. It lives here because the section does, and because a
/// scale is a scale on every page: 1:50 is the same 1:50 on a plan, a section and a detail.
pub const SCALES: [&str; 13] = [
    "1:1", "1:2", "1:5", "1:10", "1:20", "1:25", "1:50", "1:75", "1:100", "1:200", "1:250",
    "1:500", "1:1000",
];

/// The ratio a scale label states: paper millimetres to model millimetres.
pub fn scale_ratio(label: &str) -> Option<f32> {
    let (a, b) = label.split_once(':')?;
    let a: f32 = a.trim().parse().ok()?;
    let b: f32 = b.trim().parse().ok()?;
    if a <= 0.0 || b <= 0.0 {
        return None;
    }
    Some(a / b)
}

/// The scale a view is at, as a printed sheet would state it. One pixel is 0.2646 mm of paper
/// at 96 dpi, so the ratio is the paper's millimetres over the model's millimetres per pixel,
/// and the answer is the nearest scale on the list. The status bar prints this instead of a
/// percentage nobody can check against a sheet.
pub fn scale_for(px_per_mm: f32) -> &'static str {
    const PAPER_MM_PER_PX: f32 = 0.264_583;
    let ratio = PAPER_MM_PER_PX * px_per_mm.max(1e-9);
    let mut best = SCALES[0];
    let mut best_d = f32::INFINITY;
    for s in SCALES {
        if let Some(r) = scale_ratio(s) {
            let d = (r / ratio).ln().abs();
            if d < best_d {
                best_d = d;
                best = s;
            }
        }
    }
    best
}

/// The scale line the status bar prints, with the two numbers it was derived from, so anyone
/// can check it: the scale a sheet would state, the pixels per millimetre the view is at, and
/// the millimetres one pixel covers. A number nobody can verify is the defect this line was
/// written to replace.
pub fn scale_line(px_per_mm: f32) -> String {
    let mm_per_px = 1.0 / px_per_mm.max(1e-9);
    format!(
        "{} · {:.4} px/mm · {:.2} مم/بكسل",
        scale_for(px_per_mm),
        px_per_mm.max(1e-9),
        mm_per_px
    )
}

/// A declared row's sentence, and the row it belongs to: what the page prints in the row.
pub fn declared_rows() -> Vec<(u8, &'static str, &'static str)> {
    TOOLS
        .iter()
        .filter(|t| !t.ready.runs())
        .map(|t| (t.n, t.ar, t.ready.why()))
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_table_is_eighty_two_rows_thirty_nine_of_them_running() {
        assert_eq!(TOOLS.len(), 82);
        assert_eq!(runs(), 39);
        assert_eq!(declared(), 43);
        assert_eq!(new_count(), 22);
    }

    #[test]
    fn the_count_line_is_the_tables_own_numbers() {
        assert_eq!(
            count_line(),
            format!(
                "core tools: {}/{} run · {} declared · {} new this build",
                runs(),
                TOOLS.len(),
                declared(),
                new_count()
            )
        );
        assert_eq!(count_line(), "core tools: 39/82 run · 43 declared · 22 new this build");
    }

    #[test]
    fn no_two_rows_share_a_shortcut_and_every_shortcut_can_be_typed() {
        assert!(repeated_keys().is_empty(), "repeated: {:?}", repeated_keys());
        assert!(untypeable_keys().is_empty(), "untypeable: {:?}", untypeable_keys());
    }

    #[test]
    fn every_row_is_reachable_by_its_own_shortcut() {
        for t in TOOLS.iter() {
            match resolve(t.key) {
                Resolved::Found(found) => assert_eq!(found.n, t.n, "{} resolves to another row", t.key),
                other => panic!("{} does not resolve: {:?}", t.key, other),
            }
        }
    }

    #[test]
    fn every_row_is_reachable_by_its_name_in_either_language() {
        for t in TOOLS.iter() {
            for name in [t.en, t.ar] {
                match resolve(name) {
                    Resolved::Found(found) => assert_eq!(found.n, t.n, "{name} resolves to another row"),
                    Resolved::Ambiguous(keys) => assert!(
                        keys.contains(&t.key),
                        "{name} is ambiguous and {} is not among {:?}",
                        t.key,
                        keys
                    ),
                    Resolved::None => panic!("{name} resolves to nothing"),
                }
            }
        }
    }

    #[test]
    fn a_line_nobody_owns_resolves_to_nothing_rather_than_to_the_nearest_row() {
        assert_eq!(resolve("qqqq"), Resolved::None);
        assert_eq!(resolve(""), Resolved::None);
    }

    #[test]
    fn every_declared_row_carries_one_arabic_sentence_and_every_running_row_carries_a_function() {
        for t in TOOLS.iter() {
            match t.ready {
                Ready::Declared { why } => {
                    assert!(!why.trim().is_empty(), "row {} waits with nothing to say", t.n);
                    assert!(
                        why.chars().any(|c| ('\u{0600}'..='\u{06FF}').contains(&c)),
                        "row {} is not in Arabic: {why}",
                        t.n
                    );
                }
                Ready::Run { exec } => {
                    assert!(exec.starts_with("ex_"), "row {} names no executor: {exec}", t.n);
                }
            }
        }
        assert_eq!(declared_rows().len(), 43);
    }

    #[test]
    fn the_scale_line_carries_the_numbers_it_was_derived_from() {
        let line = scale_line(0.0756);
        assert!(line.starts_with("1:50 · "), "{line}");
        assert!(line.contains("0.0756 px/mm"), "{line}");
        assert!(line.contains("13.23 مم/بكسل"), "{line}");
    }

    #[test]
    fn a_view_prints_the_scale_a_sheet_would_state() {
        assert_eq!(scale_ratio("1:50"), Some(0.02));
        assert_eq!(scale_ratio("nonsense"), None);
        assert_eq!(scale_for(0.0756), "1:50");
        assert_eq!(scale_for(0.3780), "1:10");
        assert_eq!(scale_for(3.78), "1:1");
        // A view zoomed past 1:1 states the nearest scale on the list rather than a ratio the
        // list does not carry: the status bar names a sheet scale, and 1:1 is the largest one.
        assert_eq!(scale_for(37.8), "1:1");
        assert_eq!(SCALES.len(), 13);
    }

    #[test]
    fn a_declared_row_says_which_of_the_two_things_it_is_waiting_for() {
        // Two kinds of waiting, and they are not the same promise: a row that waits for the
        // editor gets built when the editor is built; a row that waits for the model to carry
        // its data does not, and must not read as if it will.
        // The discriminator is where the missing thing lives: a row that says the model does
        // not carry it waits for data; every other declared row waits for the editor.
        let data: Vec<&Tool> = TOOLS
            .iter()
            .filter(|t| !t.ready.runs() && t.ready.why().contains("الموديل"))
            .collect();
        let editor: Vec<&Tool> = TOOLS
            .iter()
            .filter(|t| !t.ready.runs() && !t.ready.why().contains("الموديل"))
            .collect();
        assert_eq!(data.len(), 15, "fourteen rebar rows and the grid line");
        assert_eq!(editor.len() + data.len(), 43);
        for t in &data {
            assert!(
                t.ready.why().contains("الموديل"),
                "row {} waits for data and does not say so: {}",
                t.n,
                t.ready.why()
            );
        }
        assert_eq!(TOOLS.iter().filter(|t| t.section == Section::Rebar).count(), 14);
        assert!(TOOLS.iter().filter(|t| t.section == Section::Rebar).all(|t| !t.ready.runs()));
    }

    #[test]
    fn the_sections_hold_the_rows_the_reviewed_table_gave_them() {
        let expect = [
            (Section::Draw, 0, 6),
            (Section::Edit, 0, 10),
            (Section::Snap, 7, 7),
            (Section::Layers, 5, 5),
            (Section::View, 11, 11),
            (Section::Measure, 3, 3),
            (Section::Text, 6, 11),
            (Section::Back, 2, 2),
            (Section::Aids, 5, 5),
            (Section::Building, 0, 8),
            (Section::Rebar, 0, 14),
        ];
        let mut total = 0;
        for (section, run, all) in expect {
            assert_eq!(section_counts(section), (run, all), "{}", section.en());
            total += all;
        }
        assert_eq!(total, 82);
        assert!(in_section(Section::Scale).is_empty(), "the scale section holds a list, not rows");
    }
}
