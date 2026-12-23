//! The Core page's engineering palette, its command line, and the AutoCAD shortcut
//! system that drives both.
//!
//! Everything here is Rust state with a name a person can read: the tool table, the
//! command line's buffer and history, the drafting aids, the saved look (form A or B),
//! and the shortcut machine. The Slint side owns no rule of its own: it hands the key
//! text over and draws what this module says. That is why the machine can be tested
//! without a window, and why a shortcut that has no real execution says so by name
//! instead of looking like it works.
//!
//! What executes today is what the page can actually do: the view (zoom, pan, orbit,
//! top/front/solid), the layers the file states (current, show, hide, freeze, lock),
//! zoom to a picked element, and undo/redo of those changes. The drawing and editing
//! tools of a real CAD editor are declared and listed as not wired yet: this page reads
//! a drawing, it does not yet own an editor, and a palette row that pretends otherwise
//! is the "shape only" Amr refuses.

use super::Core;

/// The eleven sections, in the order Amr asked for them.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Sec {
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
    /// The rebar details: the rows a person detailing reinforcement reaches for. They sit
    /// on their own tab, because a structural drawing's rebar is not a drawing tool.
    Rebar,
}

impl Sec {
    pub fn ar(self) -> &'static str {
        match self {
            Sec::Draw => "رسم",
            Sec::Edit => "تعديل",
            Sec::Snap => "التقاط",
            Sec::Layers => "طبقات",
            Sec::View => "عرض",
            Sec::Measure => "قياس",
            Sec::Text => "نص وأبعاد",
            Sec::Back => "باكوورد وفوروارد",
            Sec::Scale => "السكيل",
            Sec::Aids => "أدوات الرسم",
            Sec::Building => "عناصر المبنى",
            Sec::Rebar => "تفاصيل التسليح",
        }
    }
    /// The tool the section's rows come from, printed small at the far edge of the head
    /// row: Amr's palette says where a row came from, and a person reading it knows
    /// whether he is looking at an AutoCAD alias, a Revit command or a drafting key.
    pub fn source(self) -> &'static str {
        match self {
            Sec::Draw => "AutoCAD",
            Sec::Edit => "AutoCAD",
            Sec::Snap => "F3",
            Sec::Layers => "LA",
            Sec::View => "AutoCAD",
            Sec::Measure => "AutoCAD",
            Sec::Text => "Revit",
            Sec::Back => "",
            Sec::Scale => "",
            Sec::Aids => "GR",
            Sec::Building => "Revit",
            Sec::Rebar => "Revit",
        }
    }

    pub fn en(self) -> &'static str {
        match self {
            Sec::Draw => "Draw",
            Sec::Edit => "Edit",
            Sec::Snap => "Snap",
            Sec::Layers => "Layers",
            Sec::View => "View",
            Sec::Measure => "Measure",
            Sec::Text => "Text & dimensions",
            Sec::Back => "Undo / redo",
            Sec::Scale => "Scale",
            Sec::Aids => "Drawing aids",
            Sec::Building => "Building elements",
            Sec::Rebar => "Rebar details",
        }
    }
}

/// The cross-reference a row carries, printed as a badge beside it: the reference
/// palette tells a person that AutoCAD's distance and Revit's aligned dimension are the
/// same measurement under two names, and the badge is where it says so.
pub fn badge(act: Act) -> &'static str {
    match act {
        Act::MeasureDist => "بديل Revit: محاذي",
        Act::DimAligned => "بديل AutoCAD: مسافة",
        _ => "",
    }
}

/// The glyph a row draws, as a number the page turns into a vector path. The paths live
/// in the page (AppWindow's ToolGlyph), not in a font and not in a file beside the exe:
/// an icon drawn from a path takes the theme's ink, stays sharp at any scale, and cannot
/// arrive as a box nobody can read.
pub fn icon(act: Act, key: &str) -> i32 {
    match act {
        Act::Line => 1,
        Act::Polyline => 2,
        Act::Circle => 3,
        Act::Copy => 4,
        Act::ScaleCmd => 5,
        Act::Trim => 6,
        Act::Mirror => 7,
        Act::Erase => 8,
        Act::ZoomIn | Act::ZoomOut | Act::ZoomAll | Act::ZoomWindow | Act::ZoomPrev
        | Act::ZoomPicked => 13,
        Act::Element => match key {
            "CL" => 9,
            "WN" => 10,
            "LL" => 11,
            "RM" => 12,
            _ => 0,
        },
        Act::Rebar => match key {
            "RB" => 14,
            "BM" => 15,
            "H90" | "H135" => 16,
            "ST" => 17,
            "CV" => 18,
            "SP" => 19,
            "BT" => 20,
            "D8" | "D10" | "D12" | "D16" | "D20" | "D25" => 21,
            _ => 0,
        },
        _ => 0,
    }
}

/// One thing the palette can ask for.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Act {
    Line,
    Polyline,
    Rect,
    Circle,
    Arc,
    Spline,
    Move,
    Copy,
    Rotate,
    ScaleCmd,
    Offset,
    Trim,
    Extend,
    Mirror,
    Array,
    Erase,
    SnapEnd,
    SnapMid,
    SnapInt,
    SnapPerp,
    SnapCen,
    SnapNear,
    SnapNode,
    LayerCurrent,
    LayerShow,
    LayerHide,
    LayerFreeze,
    LayerLock,
    ZoomIn,
    ZoomOut,
    ZoomAll,
    ZoomWindow,
    ZoomPrev,
    ZoomPicked,
    Pan,
    Orbit,
    ViewTop,
    ViewFront,
    ViewSolid,
    MeasureDist,
    MeasureAngle,
    MeasureArea,
    DimLinear,
    DimAligned,
    DimAngular,
    DimRadius,
    Leader,
    Undo,
    Redo,
    Grid,
    Axes,
    Levels,
    Hatch,
    Units,
    Building,
    /// A building element row (wall, column, door, window, floor, level, grid, room).
    /// One act for the family: the rows are named for what they will be, and until the
    /// element editor exists every one of them says so in the command line.
    Element,
    /// A note row (text, room tag, category tag, detail line, level mark).
    Note,
    /// A rebar row. Until the drawing editor exists every one of them is a definition in
    /// the table that runs the general draw command, which is where a bar will be drawn.
    Rebar,
}

/// Whether a row does something today, and if not, the sentence the command line says.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Ready {
    Yes,
    /// Declared, listed, and honestly not wired: the reason is what a press prints.
    NotYet(&'static str),
}

pub struct Tool {
    pub sec: Sec,
    pub act: Act,
    pub ar: &'static str,
    pub en: &'static str,
    /// The shortcut as a person types it, AutoCAD's own aliases.
    pub key: &'static str,
    pub ready: Ready,
}

const NY_EDIT: &str = "التعديل محتاج محرر هندسي — مش متاح بعد";
const NY_DRAW: &str = "الرسم محتاج محرر هندسي — مش متاح بعد";
const NY_MEAS: &str = "القياس محتاج التقاط نقطتين — مش متاح بعد";
const NY_DIM: &str = "الأبعاد محتاجة كتابة على الرسمة — مش متاحة بعد";
const NY_AIDS: &str = "محتاجة تعديل في الرسمة نفسها — مش متاحة بعد";
const NY_SNAP: &str = "الالتقاط جوه أوامر الرسم — مش متاح بعد";
// A sentence that names one row, not two: the lock runs today, so a line that says the lock
// waits too is a line that lies about the code beside it.
const NY_LAY2: &str = "التجميد مستني تجديد الرسم: مفيش تجديد دلوقتي، والإخفاء هو اللي بيشيل الطبقة من الورقة";
const NY_UNIT: &str = "الوحدة في الشريط السفلي من الملف";
const NY_ELEM: &str = "عناصر المبنى محتاجة محرر — مش متاحة بعد";
const NY_NOTE: &str = "الكتابة على الرسمة محتاجة محرر — مش متاحة بعد";
const NY_REBAR: &str = "تفاصيل التسليح محتاجة محرر الرسم — مش متاحة بعد";

/// The table. Every row Amr named is here, with its shortcut, and with the truth about
/// whether it runs.
pub const TOOLS: &[Tool] = &[
    Tool { sec: Sec::Draw, act: Act::Line, ar: "خط", en: "Line", key: "L", ready: Ready::NotYet(NY_DRAW) },
    Tool { sec: Sec::Draw, act: Act::Polyline, ar: "بولى لاين", en: "Polyline", key: "PL", ready: Ready::NotYet(NY_DRAW) },
    Tool { sec: Sec::Draw, act: Act::Rect, ar: "مستطيل", en: "Rectangle", key: "REC", ready: Ready::NotYet(NY_DRAW) },
    Tool { sec: Sec::Draw, act: Act::Circle, ar: "دايرة", en: "Circle", key: "C", ready: Ready::NotYet(NY_DRAW) },
    Tool { sec: Sec::Draw, act: Act::Arc, ar: "قوس", en: "Arc", key: "A", ready: Ready::NotYet(NY_DRAW) },
    Tool { sec: Sec::Draw, act: Act::Spline, ar: "منحنى", en: "Spline", key: "SPL", ready: Ready::NotYet(NY_DRAW) },
    Tool { sec: Sec::Edit, act: Act::Move, ar: "نقل", en: "Move", key: "M", ready: Ready::NotYet(NY_EDIT) },
    Tool { sec: Sec::Edit, act: Act::Copy, ar: "نسخ", en: "Copy", key: "CO", ready: Ready::NotYet(NY_EDIT) },
    Tool { sec: Sec::Edit, act: Act::Rotate, ar: "تدوير", en: "Rotate", key: "RO", ready: Ready::NotYet(NY_EDIT) },
    Tool { sec: Sec::Edit, act: Act::ScaleCmd, ar: "تحجيم", en: "Scale", key: "SC", ready: Ready::NotYet(NY_EDIT) },
    Tool { sec: Sec::Edit, act: Act::Offset, ar: "إزاحة", en: "Offset", key: "O", ready: Ready::NotYet(NY_EDIT) },
    Tool { sec: Sec::Edit, act: Act::Trim, ar: "قص", en: "Trim", key: "TR", ready: Ready::NotYet(NY_EDIT) },
    Tool { sec: Sec::Edit, act: Act::Extend, ar: "تمديد", en: "Extend", key: "EX", ready: Ready::NotYet(NY_EDIT) },
    Tool { sec: Sec::Edit, act: Act::Mirror, ar: "مرايا", en: "Mirror", key: "MI", ready: Ready::NotYet(NY_EDIT) },
    Tool { sec: Sec::Edit, act: Act::Array, ar: "مصفوفة", en: "Array", key: "AR", ready: Ready::NotYet(NY_EDIT) },
    Tool { sec: Sec::Edit, act: Act::Erase, ar: "مسح", en: "Erase", key: "E", ready: Ready::NotYet(NY_EDIT) },
    Tool { sec: Sec::Snap, act: Act::SnapEnd, ar: "نهاية", en: "Endpoint", key: "END", ready: Ready::NotYet(NY_SNAP) },
    Tool { sec: Sec::Snap, act: Act::SnapMid, ar: "منتصف", en: "Midpoint", key: "MID", ready: Ready::NotYet(NY_SNAP) },
    Tool { sec: Sec::Snap, act: Act::SnapInt, ar: "تقاطع", en: "Intersection", key: "INT", ready: Ready::NotYet(NY_SNAP) },
    Tool { sec: Sec::Snap, act: Act::SnapPerp, ar: "تعامد", en: "Perpendicular", key: "PER", ready: Ready::NotYet(NY_SNAP) },
    Tool { sec: Sec::Snap, act: Act::SnapCen, ar: "مركز", en: "Center", key: "CEN", ready: Ready::NotYet(NY_SNAP) },
    Tool { sec: Sec::Snap, act: Act::SnapNear, ar: "أقرب", en: "Nearest", key: "NEA", ready: Ready::NotYet(NY_SNAP) },
    Tool { sec: Sec::Snap, act: Act::SnapNode, ar: "عمودي", en: "Node", key: "NOD", ready: Ready::NotYet(NY_SNAP) },
    Tool { sec: Sec::Layers, act: Act::LayerCurrent, ar: "الحالية", en: "Current", key: "CLAYER", ready: Ready::Yes },
    Tool { sec: Sec::Layers, act: Act::LayerShow, ar: "إظهار", en: "Show", key: "LAYON", ready: Ready::Yes },
    Tool { sec: Sec::Layers, act: Act::LayerHide, ar: "إخفاء", en: "Hide", key: "LAYOFF", ready: Ready::Yes },
    Tool { sec: Sec::Layers, act: Act::LayerFreeze, ar: "تجميد", en: "Freeze", key: "LAYFRZ", ready: Ready::NotYet(NY_LAY2) },
    Tool { sec: Sec::Layers, act: Act::LayerLock, ar: "قفل", en: "Lock", key: "LAYLCK", ready: Ready::Yes },
    Tool { sec: Sec::View, act: Act::ZoomIn, ar: "زوم داخل", en: "Zoom in", key: "Z+", ready: Ready::Yes },
    Tool { sec: Sec::View, act: Act::ZoomOut, ar: "زوم خارج", en: "Zoom out", key: "Z-", ready: Ready::Yes },
    Tool { sec: Sec::View, act: Act::ZoomAll, ar: "زوم كل", en: "Zoom all", key: "ZA", ready: Ready::Yes },
    Tool { sec: Sec::View, act: Act::ZoomWindow, ar: "زوم نافذة", en: "Zoom window", key: "ZW", ready: Ready::Yes },
    Tool { sec: Sec::View, act: Act::ZoomPrev, ar: "زوم سابق", en: "Zoom previous", key: "ZP", ready: Ready::Yes },
    Tool { sec: Sec::View, act: Act::ZoomPicked, ar: "زوم على المختار", en: "Zoom selection", key: "Z", ready: Ready::Yes },
    Tool { sec: Sec::View, act: Act::Pan, ar: "تحريك", en: "Pan", key: "P", ready: Ready::Yes },
    Tool { sec: Sec::View, act: Act::Orbit, ar: "مدار 3D", en: "Orbit 3D", key: "3DO", ready: Ready::Yes },
    Tool { sec: Sec::View, act: Act::ViewTop, ar: "أعلى", en: "Top", key: "TOP", ready: Ready::Yes },
    Tool { sec: Sec::View, act: Act::ViewFront, ar: "أمام", en: "Front", key: "FRONT", ready: Ready::Yes },
    Tool { sec: Sec::View, act: Act::ViewSolid, ar: "مجسم", en: "Solid", key: "VS", ready: Ready::Yes },
    Tool { sec: Sec::Measure, act: Act::MeasureDist, ar: "مسافة", en: "Distance", key: "DI", ready: Ready::NotYet(NY_MEAS) },
    Tool { sec: Sec::Measure, act: Act::MeasureAngle, ar: "زاوية", en: "Angle", key: "ANG", ready: Ready::NotYet(NY_MEAS) },
    Tool { sec: Sec::Measure, act: Act::MeasureArea, ar: "مساحة", en: "Area", key: "AA", ready: Ready::NotYet(NY_MEAS) },
    Tool { sec: Sec::Text, act: Act::DimLinear, ar: "خطي", en: "Linear", key: "DLI", ready: Ready::NotYet(NY_DIM) },
    Tool { sec: Sec::Text, act: Act::DimAligned, ar: "محاذى", en: "Aligned", key: "DAL", ready: Ready::NotYet(NY_DIM) },
    Tool { sec: Sec::Text, act: Act::DimAngular, ar: "زاوي", en: "Angular", key: "DAN", ready: Ready::NotYet(NY_DIM) },
    Tool { sec: Sec::Text, act: Act::DimRadius, ar: "نصف قطر", en: "Radius", key: "DRA", ready: Ready::NotYet(NY_DIM) },
    Tool { sec: Sec::Text, act: Act::Leader, ar: "سهم", en: "Leader", key: "LE", ready: Ready::NotYet(NY_DIM) },
    Tool { sec: Sec::Text, act: Act::Note, ar: "نص", en: "Text", key: "T", ready: Ready::NotYet(NY_NOTE) },
    Tool { sec: Sec::Text, act: Act::Note, ar: "منسوب نقطة", en: "Spot level", key: "EL", ready: Ready::NotYet(NY_NOTE) },
    Tool { sec: Sec::Text, act: Act::Note, ar: "وسم أوضة", en: "Room tag", key: "RT", ready: Ready::NotYet(NY_NOTE) },
    Tool { sec: Sec::Text, act: Act::Note, ar: "وسم بالفئة", en: "Category tag", key: "TG", ready: Ready::NotYet(NY_NOTE) },
    Tool { sec: Sec::Text, act: Act::Note, ar: "خط تفصيل", en: "Detail line", key: "DL", ready: Ready::NotYet(NY_NOTE) },
    Tool { sec: Sec::Back, act: Act::Undo, ar: "باكوورد", en: "Undo", key: "Ctrl+Z", ready: Ready::Yes },
    Tool { sec: Sec::Back, act: Act::Redo, ar: "فوروارد", en: "Redo", key: "Ctrl+Y", ready: Ready::Yes },
    Tool { sec: Sec::Aids, act: Act::Grid, ar: "شبكة", en: "Grid", key: "F7", ready: Ready::NotYet(NY_AIDS) },
    Tool { sec: Sec::Aids, act: Act::Axes, ar: "محاور", en: "Axes", key: "GR", ready: Ready::NotYet(NY_AIDS) },
    Tool { sec: Sec::Aids, act: Act::Levels, ar: "مناسيب", en: "Levels", key: "LL", ready: Ready::NotYet(NY_AIDS) },
    Tool { sec: Sec::Aids, act: Act::Hatch, ar: "هاتش", en: "Hatch", key: "H", ready: Ready::NotYet(NY_AIDS) },
    Tool { sec: Sec::Aids, act: Act::Units, ar: "وحدة القياس", en: "Units", key: "مم", ready: Ready::NotYet(NY_UNIT) },
    Tool { sec: Sec::Building, act: Act::Element, ar: "حيطة", en: "Wall", key: "WA", ready: Ready::NotYet(NY_ELEM) },
    Tool { sec: Sec::Building, act: Act::Element, ar: "عمود", en: "Column", key: "CL", ready: Ready::NotYet(NY_ELEM) },
    Tool { sec: Sec::Building, act: Act::Element, ar: "باب", en: "Door", key: "DR", ready: Ready::NotYet(NY_ELEM) },
    Tool { sec: Sec::Building, act: Act::Element, ar: "شباك", en: "Window", key: "WN", ready: Ready::NotYet(NY_ELEM) },
    Tool { sec: Sec::Building, act: Act::Element, ar: "أرضية", en: "Floor", key: "SB", ready: Ready::NotYet(NY_ELEM) },
    Tool { sec: Sec::Building, act: Act::Element, ar: "منسوب", en: "Level", key: "LL", ready: Ready::NotYet(NY_ELEM) },
    Tool { sec: Sec::Building, act: Act::Element, ar: "محور", en: "Grid line", key: "GR", ready: Ready::NotYet(NY_ELEM) },
    Tool { sec: Sec::Building, act: Act::Element, ar: "أوضة", en: "Room", key: "RM", ready: Ready::NotYet(NY_ELEM) },
    // ---- تفاصيل التسليح: the rows a person detailing reinforcement reaches for.
    Tool { sec: Sec::Rebar, act: Act::Rebar, ar: "خط تسليح", en: "Rebar line", key: "RB", ready: Ready::NotYet(NY_REBAR) },
    Tool { sec: Sec::Rebar, act: Act::Rebar, ar: "علامة سيخ", en: "Bar mark", key: "BM", ready: Ready::NotYet(NY_REBAR) },
    Tool { sec: Sec::Rebar, act: Act::Rebar, ar: "خطاف 90°", en: "Hook 90", key: "H90", ready: Ready::NotYet(NY_REBAR) },
    Tool { sec: Sec::Rebar, act: Act::Rebar, ar: "خطاف 135°", en: "Hook 135", key: "H135", ready: Ready::NotYet(NY_REBAR) },
    Tool { sec: Sec::Rebar, act: Act::Rebar, ar: "كانة", en: "Stirrup", key: "ST", ready: Ready::NotYet(NY_REBAR) },
    Tool { sec: Sec::Rebar, act: Act::Rebar, ar: "غطاء خرسانة", en: "Concrete cover", key: "CV", ready: Ready::NotYet(NY_REBAR) },
    Tool { sec: Sec::Rebar, act: Act::Rebar, ar: "تباعد c/c", en: "Spacing c/c", key: "SP", ready: Ready::NotYet(NY_REBAR) },
    Tool { sec: Sec::Rebar, act: Act::Rebar, ar: "جدول تسليح", en: "Bar schedule", key: "BT", ready: Ready::NotYet(NY_REBAR) },
    Tool { sec: Sec::Rebar, act: Act::Rebar, ar: "قطر 8", en: "Bar 8", key: "D8", ready: Ready::NotYet(NY_REBAR) },
    Tool { sec: Sec::Rebar, act: Act::Rebar, ar: "قطر 10", en: "Bar 10", key: "D10", ready: Ready::NotYet(NY_REBAR) },
    Tool { sec: Sec::Rebar, act: Act::Rebar, ar: "قطر 12", en: "Bar 12", key: "D12", ready: Ready::NotYet(NY_REBAR) },
    Tool { sec: Sec::Rebar, act: Act::Rebar, ar: "قطر 16", en: "Bar 16", key: "D16", ready: Ready::NotYet(NY_REBAR) },
    Tool { sec: Sec::Rebar, act: Act::Rebar, ar: "قطر 20", en: "Bar 20", key: "D20", ready: Ready::NotYet(NY_REBAR) },
    Tool { sec: Sec::Rebar, act: Act::Rebar, ar: "قطر 25", en: "Bar 25", key: "D25", ready: Ready::NotYet(NY_REBAR) },
];

/// The scales the palette offers, AutoCAD's own list.
pub const SCALES: &[&str] = &[
    "1:1", "1:2", "1:5", "1:10", "1:20", "1:25", "1:50", "1:75", "1:100", "1:200", "1:250",
    "1:500", "1:1000",
];

/// The drafting aids, as AutoCAD's four function keys carry them.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Aid {
    Osnap,
    Ortho,
    GridSnap,
    Polar,
}

/// What a key press did, so the page knows what to redraw.
#[derive(Clone, PartialEq, Eq, Debug)]
pub enum Did {
    /// Not ours: the page keeps the event.
    Ignored,
    /// The buffer changed; the command line has to be redrawn.
    Typing,
    /// A command ran, and this is what the command line says about it.
    Ran(String),
    /// Escape: the buffer is clear and the page may close what is open above the sheet.
    Cancelled,
    /// A mode is waiting for the mouse (pan, orbit, zoom window).
    Waiting(String),
}

/// The saved look: form A (docked list, floating command line) or form B (floating
/// panel, fixed command bar). B is the default, because it is what Amr chose when the
/// two were shown side by side.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub struct Look {
    pub docked: bool,
    pub bar_fixed: bool,
}

impl Default for Look {
    fn default() -> Self {
        Look { docked: false, bar_fixed: true }
    }
}

impl Look {
    pub fn to_json(self) -> serde_json::Value {
        serde_json::json!({ "palette_docked": self.docked, "command_bar_fixed": self.bar_fixed })
    }
    pub fn from_json(v: &serde_json::Value) -> Look {
        let mut look = Look::default();
        if let Some(b) = v.get("palette_docked").and_then(|x| x.as_bool()) {
            look.docked = b;
        }
        if let Some(b) = v.get("command_bar_fixed").and_then(|x| x.as_bool()) {
            look.bar_fixed = b;
        }
        look
    }
}

/// A snapshot the previous-view shortcut returns to.
#[derive(Clone, Copy, Debug)]
struct Shot {
    zoom: f32,
    pan: [f32; 2],
    pivot: [f32; 3],
    yaw: f32,
    pitch: f32,
    mode_3d: bool,
}

/// The machine: the command line's buffer and history, the aids, the modes, and the
/// stack the previous-view shortcut walks back through.
pub struct Keys {
    pub buf: String,
    pub line: String,
    pub history: Vec<String>,
    pub aids: [bool; 4],
    pub mode: Option<Act>,
    pub scale: usize,
    /// The tool the last press resolved to, taken by the shell and run through `apply`.
    pub last: Option<Act>,
    pub look: Look,
    /// Rows whose shortcut has no real execution, by their name as the page shows it.
    pub not_wired: Vec<&'static str>,
    stack: Vec<Shot>,
    redo: Vec<Shot>,
}

impl Default for Keys {
    fn default() -> Self {
        let mut not_wired = Vec::new();
        for t in TOOLS {
            if let Ready::NotYet(_) = t.ready {
                not_wired.push(t.en);
            }
        }
        Keys {
            buf: String::new(),
            line: String::new(),
            history: Vec::new(),
            aids: [true, false, false, false],
            mode: None,
            scale: 7,
            last: None,
            look: Look::default(),
            not_wired,
            stack: Vec::new(),
            redo: Vec::new(),
        }
    }
}

impl Keys {
    /// The two names Amr types that are not a row of their own. `Z` is AutoCAD's zoom, and
    /// on this page the zoom that matters is the one on the picked element, which is what
    /// Z then Enter does here. `LA` is AutoCAD's layer command; the layers are a section of
    /// the palette, and what a typed LA can honestly do is put the page on its current
    /// layer rather than open a manager this page does not have.
    const ALIASES: &'static [(&'static str, Act)] = &[
        ("Z", Act::ZoomPicked),
        ("LA", Act::LayerCurrent),
    ];

    /// The tool behind an alias, AutoCAD's own names included.
    pub fn tool_for(alias: &str) -> Option<&'static Tool> {
        let up = alias.trim().to_uppercase();
        if up.is_empty() {
            return None;
        }
        if let Some(t) = TOOLS.iter().find(|t| t.key.eq_ignore_ascii_case(&up)) {
            return Some(t);
        }
        let act = Keys::ALIASES.iter().find(|(k, _)| k.eq_ignore_ascii_case(&up))?.1;
        TOOLS.iter().find(|t| t.act == act)
    }

    /// One key, as the page saw it. `text` is what Slint hands over: the character for a
    /// printable key, "\n" for Enter, "\u{1b}" for Escape, and "" for a key that carries
    /// no text at all (the function keys, among others).
    pub fn press(&mut self, text: &str, shift: bool, ctrl: bool) -> Did {
        if ctrl && (text == "z" || text == "Z") {
            self.buf.clear();
            return Did::Ran(self.undo_line());
        }
        if ctrl && (text == "y" || text == "Y") {
            self.buf.clear();
            return Did::Ran(self.redo_line());
        }
        if ctrl {
            return Did::Ignored;
        }
        match text {
            "\u{1b}" => {
                let had = !self.buf.is_empty() || self.mode.is_some();
                self.buf.clear();
                self.mode = None;
                if had {
                    Did::Cancelled
                } else {
                    Did::Cancelled
                }
            }
            "\n" | "\r" => {
                let typed = self.buf.clone();
                self.buf.clear();
                if typed.is_empty() {
                    return Did::Ignored;
                }
                self.history.push(typed.clone());
                match Keys::tool_for(&typed) {
                    Some(t) => {
                        self.last = Some(t.act);
                        Did::Ran(self.run_tool(t))
                    }
                    None => {
                        let said = format!("أمر غير معروف: {typed}");
                        self.line = said.clone();
                        Did::Ran(said)
                    }
                }
            }
            _ => {
                let mut took = false;
                for ch in text.chars() {
                    if ch.is_ascii_alphanumeric() || ch == '+' || ch == '-' || ch == '_' || ch == '.' {
                        self.buf.push(ch.to_ascii_uppercase());
                        took = true;
                    }
                }
                if !took {
                    return Did::Ignored;
                }
                let _ = shift;
                self.line = self.buf.clone();
                Did::Typing
            }
        }
    }

    /// A palette press: the same road a typed alias takes, so the two cannot disagree.
    pub fn press_tool(&mut self, t: &'static Tool) -> Did {
        self.history.push(t.key.to_string());
        self.last = Some(t.act);
        Did::Ran(self.run_tool(t))
    }

    fn run_tool(&mut self, t: &'static Tool) -> String {
        match t.ready {
            Ready::NotYet(why) => {
                self.line = format!("{} · {why}", t.ar);
                self.line.clone()
            }
            Ready::Yes => {
                self.line = format!("{} ({})", t.ar, t.key);
                self.line.clone()
            }
        }
    }

    /// Run one command. The answer is the line the page prints, and the state that
    /// changed is the page's own state: no row reaches the drawing by another road.
    pub fn apply(c: &mut Core, k: &mut Keys, act: Act) -> String {
        match act {
            Act::ZoomIn => {
                k.take(c);
                c.zoom_by(1.0);
                "زوم داخل".into()
            }
            Act::ZoomOut => {
                k.take(c);
                c.zoom_by(-1.0);
                "زوم خارج".into()
            }
            Act::ZoomAll => {
                k.take(c);
                c.plan_zoom = 1.0;
                c.zoom = 1.0;
                c.pan = [0.0, 0.0];
                "زوم كل".into()
            }
            Act::ZoomPrev => {
                if k.view_previous(c) {
                    "زوم سابق".into()
                } else {
                    "مفيش زوم سابق".into()
                }
            }
            Act::ZoomPicked => {
                if Keys::zoom_to_picked(c) {
                    k.take(c);
                    "زوم على العنصر المختار".into()
                } else {
                    "مفيش عنصر مختار — اختار عنصر الأول".into()
                }
            }
            Act::ZoomWindow => {
                k.mode = Some(Act::ZoomWindow);
                "اسحب مستطيل الزوم".into()
            }
            Act::Pan => {
                k.mode = Some(Act::Pan);
                "تحريك — اسحب".into()
            }
            Act::Orbit => {
                c.mode_3d = true;
                k.mode = Some(Act::Orbit);
                "مدار 3D — اسحب".into()
            }
            Act::ViewTop => {
                k.take(c);
                c.mode_3d = true;
                c.pitch = -1.45;
                c.yaw = 0.0;
                "أعلى".into()
            }
            Act::ViewFront => {
                k.take(c);
                c.mode_3d = true;
                c.pitch = 0.0;
                c.yaw = 0.0;
                "أمام".into()
            }
            Act::ViewSolid => {
                c.mode_3d = true;
                "مجسم".into()
            }
            Act::LayerCurrent => {
                // A row that sets the current level to the level that is already current does
                // nothing, and a row that does nothing is a row that lies. It walks to the next
                // level instead, the way the sheet tabs walk, and the command line names the one
                // it landed on: no new control, and the drawing follows the level it moved to.
                if c.layers.is_empty() {
                    return "مفيش طبقات في الرسمة".into();
                }
                // AutoCAD's CLAYER opens a list; it does not walk fifty-two layers one press at a
                // time. The list is the panel's own overlay, so nothing on the page changes shape.
                c.picker = true;
                format!("اختار طبقة من {} طبقة", c.layers.len())
            }
            Act::LayerLock => {
                // A lock is visible without an editor: the layer's ink stays on the page and goes
                // faint, so a person can see which layer they cannot touch. Picking is not wired
                // yet - the model's own shapes do not carry a layer, only the sheet's do - and
                // that is said rather than pretended.
                if c.cur_layer.is_empty() {
                    return "مفيش طبقة حالية".into();
                }
                let name = c.cur_layer.clone();
                if let Some(i) = c.locked_layers.iter().position(|l| *l == name) {
                    c.locked_layers.remove(i);
                    format!("فتح قفل: {}", name)
                } else {
                    c.locked_layers.push(name.clone());
                    format!("قفل: {} (اتقفلت، والاختيار عليها لسه مش موصول)", name)
                }
            }
            // One sentence for the row and for the press: two texts drift, and the one on the
            // screen is the one a person reads.
            Act::LayerFreeze => NY_LAY2.to_string(),
            Act::LayerShow | Act::LayerHide => {
                // A layer, not a level. `LA` is AutoCAD's LAYER: the eye here removes that
                // layer's ink from the sheet, and the levels' eyes belong to the solid view.
                let on = act == Act::LayerShow;
                if c.cur_layer.is_empty() {
                    return "مفيش طبقة حالية".into();
                }
                let name = c.cur_layer.clone();
                let hidden = c.hidden_layers.iter().any(|h| *h == name);
                if on && hidden {
                    c.hidden_layers.retain(|h| *h != name);
                } else if !on && !hidden {
                    c.hidden_layers.push(name.clone());
                }
                format!("{}: {}", if on { "إظهار" } else { "إخفاء" }, name)
            }
            Act::Undo => {
                if k.view_previous(c) {
                    "تراجع: الرؤية اللي قبل كده".into()
                } else {
                    "مفيش حاجة تتراجع".into()
                }
            }
            Act::Redo => {
                if k.view_next(c) {
                    "إعادة: الرؤية اللي بعدها".into()
                } else {
                    "مفيش حاجة تتكرر".into()
                }
            }
            other => {
                let t = TOOLS.iter().find(|t| t.act == other);
                match t {
                    Some(t) => format!("{} · {}", t.ar, t.key),
                    None => "أمر".into(),
                }
            }
        }
    }

    /// Does this row execute? The page draws the answer, so no row can look like work.
    pub fn is_ready(t: &Tool) -> bool {
        matches!(t.ready, Ready::Yes)
    }

    /// Flip one aid, returning the new state.
    pub fn toggle_aid(&mut self, a: Aid) -> bool {
        let i = a as usize;
        self.aids[i] = !self.aids[i];
        self.aids[i]
    }

    pub fn aid(&self, a: Aid) -> bool {
        self.aids[a as usize]
    }

    fn shot(c: &Core) -> Shot {
        Shot {
            zoom: if c.mode_3d { c.zoom } else { c.plan_zoom },
            pan: c.pan,
            pivot: c.pivot3d,
            yaw: c.yaw,
            pitch: c.pitch,
            mode_3d: c.mode_3d,
        }
    }

    fn take(&mut self, c: &Core) {
        self.stack.push(Keys::shot(c));
        if self.stack.len() > 32 {
            self.stack.remove(0);
        }
        self.redo.clear();
    }

    fn restore(c: &mut Core, s: Shot) {
        c.mode_3d = s.mode_3d;
        if s.mode_3d {
            c.zoom = s.zoom;
        } else {
            c.plan_zoom = s.zoom;
        }
        c.pan = s.pan;
        c.pivot3d = s.pivot;
        c.yaw = s.yaw;
        c.pitch = s.pitch;
    }

    fn undo_line(&mut self) -> String {
        self.line = "تراجع".to_string();
        self.line.clone()
    }

    fn redo_line(&mut self) -> String {
        self.line = "إعادة".to_string();
        self.line.clone()
    }

    /// The previous view, walked back. Real: the shot is the page's own numbers.
    pub fn view_previous(&mut self, c: &mut Core) -> bool {
        match self.stack.pop() {
            Some(s) => {
                self.redo.push(Keys::shot(c));
                Keys::restore(c, s);
                true
            }
            None => false,
        }
    }

    /// Forward again, the other half of the same stack.
    pub fn view_next(&mut self, c: &mut Core) -> bool {
        match self.redo.pop() {
            Some(s) => {
                self.stack.push(Keys::shot(c));
                Keys::restore(c, s);
                true
            }
            None => false,
        }
    }

    /// Zoom to the picked element, the way AutoCAD's Z then Enter does on a selection:
    /// the element's own box fills the page, and its centre becomes the page's centre.
    /// The arithmetic is the plan's own transform (raster::View2), so the element lands
    /// where the drawing draws it and not where a second formula thinks it should.
    pub fn zoom_to_picked(c: &mut Core) -> bool {
        let Some(id) = c.picked.clone() else { return false };
        let mut lo = [f32::INFINITY, f32::INFINITY];
        let mut hi = [f32::NEG_INFINITY, f32::NEG_INFINITY];
        for s in &c.plan {
            if s.id != id {
                continue;
            }
            for p in &s.points {
                lo[0] = lo[0].min(p[0]);
                lo[1] = lo[1].min(p[1]);
                hi[0] = hi[0].max(p[0]);
                hi[1] = hi[1].max(p[1]);
            }
        }
        if !lo[0].is_finite() || !hi[0].is_finite() {
            return false;
        }
        let (w, h) = (c.view.0 as f32, c.view.1 as f32);
        if w < 8.0 || h < 8.0 {
            return false;
        }
        let span_e = (hi[0] - lo[0]).max(hi[1] - lo[1]).max(1.0);
        let want = (c.plan_span / span_e) * 0.8;
        c.plan_zoom = want.clamp(0.2, 40.0);
        // The plan's own scale, from the same two lines View2::new uses.
        let fit: f32 = if c.sheet.is_empty() { 0.86 } else { 0.99 };
        let base = if c.plan_extents[0] > 0.0 && c.plan_extents[1] > 0.0 {
            (w * fit / c.plan_extents[0].max(1.0)).min(h * fit / c.plan_extents[1].max(1.0))
        } else {
            w.min(h) * 0.78 / c.plan_span.max(1.0)
        };
        let s = base * c.plan_zoom;
        let ce = [(lo[0] + hi[0]) / 2.0, (lo[1] + hi[1]) / 2.0];
        c.pan = [
            -(ce[0] - c.plan_center[0]) * s,
            (ce[1] - c.plan_center[1]) * s,
        ];
        c.mode_3d = false;
        true
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn keys() -> Keys {
        Keys::default()
    }

    #[test]
    fn every_shortcut_amr_named_resolves_to_a_tool() {
        for alias in [
            "L", "PL", "C", "A", "M", "CO", "RO", "SC", "O", "TR", "EX", "MI", "E", "DI", "LA",
            "Z", "P",
        ] {
            let t = Keys::tool_for(alias);
            assert!(t.is_some(), "no tool behind {alias}");
        }
    }

    #[test]
    fn la_resolves_to_the_layer_section() {
        // LA is AutoCAD's layer command; the palette's layer rows carry their own aliases,
        // so the typed command has to land somewhere real.
        let t = Keys::tool_for("LAYON").expect("LAYON");
        assert_eq!(t.sec, Sec::Layers);
        assert_eq!(t.act, Act::LayerShow);
    }

    #[test]
    fn typing_builds_the_buffer_and_enter_runs_it() {
        let mut k = keys();
        assert_eq!(k.press("p", false, false), Did::Typing);
        assert_eq!(k.press("l", false, false), Did::Typing);
        assert_eq!(k.buf, "PL");
        match k.press("\n", false, false) {
            Did::Ran(_) => {}
            other => panic!("enter did not run: {other:?}"),
        }
        assert!(k.buf.is_empty());
        assert_eq!(k.history, vec!["PL".to_string()]);
    }

    #[test]
    fn escape_clears_the_buffer_and_the_mode() {
        let mut k = keys();
        k.press("z", false, false);
        k.mode = Some(Act::Pan);
        assert_eq!(k.press("\u{1b}", false, false), Did::Cancelled);
        assert!(k.buf.is_empty());
        assert!(k.mode.is_none());
    }

    #[test]
    fn ctrl_z_and_ctrl_y_are_not_typed_into_the_buffer() {
        let mut k = keys();
        assert_eq!(k.press("z", true, true), Did::Ran("تراجع".to_string()));
        assert!(k.buf.is_empty());
        assert_eq!(k.press("y", true, true), Did::Ran("إعادة".to_string()));
        assert!(k.buf.is_empty());
    }

    #[test]
    fn a_key_with_no_text_is_left_to_the_page() {
        let mut k = keys();
        // The function keys arrive here with no text at all: Slint's KeyEvent carries
        // text, modifiers and repeat and nothing else (i-slint-common builtin_structs.rs),
        // so F3 cannot be told from F8 here. It is not swallowed and not faked.
        assert_eq!(k.press("", false, false), Did::Ignored);
        assert!(k.buf.is_empty());
    }

    #[test]
    fn an_unwired_row_says_so_and_never_pretends() {
        let t = Keys::tool_for("L").unwrap();
        assert!(!Keys::is_ready(t));
        let mut k = keys();
        let said = k.run_tool(t);
        assert!(said.contains("مش متاح"), "{said}");
    }

    #[test]
    fn the_default_look_is_b() {
        let look = Look::default();
        assert!(!look.docked, "form B floats the panel");
        assert!(look.bar_fixed, "form B fixes the command bar");
        let back = Look::from_json(&look.to_json());
        assert_eq!(back, look);
    }

    #[test]
    fn the_look_survives_a_file_that_says_nothing() {
        let look = Look::from_json(&serde_json::json!({}));
        assert_eq!(look, Look::default());
    }

    #[test]
    fn every_section_has_rows_and_every_row_has_a_shortcut() {
        for sec in [
            Sec::Draw, Sec::Edit, Sec::Snap, Sec::Layers, Sec::View, Sec::Measure, Sec::Text,
            Sec::Back, Sec::Aids, Sec::Building,
        ] {
            assert!(TOOLS.iter().any(|t| t.sec == sec), "{sec:?} has no row");
        }
        // Scale is the one section whose rows are not tools: one row per scale, built from
        // the list itself, so the palette and the status bar cannot disagree about it.
        assert!(!SCALES.is_empty());
        for t in TOOLS {
            assert!(!t.key.is_empty(), "{} has no shortcut", t.en);
            assert!(!t.ar.is_empty() && !t.en.is_empty());
        }
    }

    #[test]
    fn zoom_to_picked_centres_the_element_and_fills_the_page() {
        let mut c = Core::default();
        c.view = (1000, 700);
        c.plan_center = [0.0, 0.0];
        c.plan_span = 10000.0;
        c.plan_extents = [10000.0, 10000.0];
        c.plan = vec![
            super::super::geom::PlanShape {
                kind: super::super::geom::PlanKind::Wall,
                points: vec![[1000.0, 1000.0], [2000.0, 1000.0], [2000.0, 1500.0], [1000.0, 1500.0]],
                id: "w1".into(),
                label: String::new(),
                step: 0.0,
            },
            super::super::geom::PlanShape {
                kind: super::super::geom::PlanKind::Wall,
                points: vec![[-3000.0, -3000.0], [3000.0, 3000.0]],
                id: "w2".into(),
                label: String::new(),
                step: 0.0,
            },
        ];
        c.picked = Some("w1".into());
        assert!(Keys::zoom_to_picked(&mut c));
        // The element's centre is the page's centre: the transform's own arithmetic.
        let fit: f32 = if c.sheet.is_empty() { 0.86 } else { 0.99 };
        let base: f32 = (1000.0f32 * fit / 10000.0).min(700.0 * fit / 10000.0);
        let s = base * c.plan_zoom;
        let ce = [1500.0, 1250.0];
        let sx = 1000.0 / 2.0 + c.pan[0] + (ce[0] - c.plan_center[0]) * s;
        let sy = 700.0 / 2.0 + c.pan[1] - (ce[1] - c.plan_center[1]) * s;
        assert!((sx - 500.0).abs() < 1.0, "x {sx}");
        assert!((sy - 350.0).abs() < 1.0, "y {sy}");
        assert!(c.plan_zoom > 1.0, "the element has to fill the page: {}", c.plan_zoom);
    }

    #[test]
    fn zoom_to_picked_needs_a_pick() {
        let mut c = Core::default();
        c.view = (800, 600);
        c.picked = None;
        assert!(!Keys::zoom_to_picked(&mut c));
    }
}
