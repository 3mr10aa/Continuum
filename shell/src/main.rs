#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]
use iced::widget::button::{primary as primary_button, secondary as secondary_button};
use iced::widget::text::Shaping;
use iced::widget::{button, column, container, mouse_area, progress_bar, row, scrollable, text, text_input, Column, Row, Space, Stack, Text};
use iced::gradient::{Gradient, Linear};
use iced::{Alignment, Background, Border, Color, Element, Length, Radians, Shadow, Subscription, Task, Theme, Vector};
use std::sync::atomic::{AtomicU32, Ordering};
use std::sync::{Arc, Mutex};

// ---------------------------------------------------------------------------
// The one place that decides base direction for every string the shell paints.
// The text layer detects paragraph direction from the first strong character,
// which is correct for Arabic-first lines and wrong for a line that starts with
// a Latin name, path or key prefix. Those get an RLM so the line still reads
// right to left. No string is painted without going through emit().
// ---------------------------------------------------------------------------
const RLM: char = '\u{200F}';

fn is_arabic(c: char) -> bool {
    matches!(c as u32,
        0x0600..=0x06FF | 0x0750..=0x077F | 0x08A0..=0x08FF |
        0xFB50..=0xFDFF | 0xFE70..=0xFEFF)
}

fn emit(s: &str) -> String {
    match s.chars().find(|c| c.is_alphabetic()) {
        Some(c) if !is_arabic(c) => format!("{}{}", RLM, s),
        _ => s.to_string(),
    }
}

/// Latin-only runs (paths, sizes, numbers) inside an RTL paragraph: isolated so
/// the first character is not eaten by the paragraph direction.
fn ltr(s: &str) -> String {
    format!("\u{2066}{}\u{2069}", s)
}

fn say(s: &str, size: f32) -> Text<'static> {
    text(emit(s)).size(size).shaping(Shaping::Advanced)
}

fn say_colored(s: &str, size: f32, color: Color) -> Text<'static> {
    let f = text_fade();
    let c = if f < 0.999 {
        with_alpha(color, color.a * f)
    } else {
        color
    };
    say(s, size).color(c)
}

const DIM: Color = Color::from_rgb(0.596, 0.596, 0.596);
const WARN: Color = Color::from_rgb(0.851, 0.631, 0.231);
const OK: Color = Color::from_rgb(0.247, 0.698, 0.498);

// Material step 1: side rail, cards, panels, composer, settings sections.
const PANEL_1: Color = Color::from_rgb(0.102, 0.114, 0.137); // #1A1D23
// Material step 2: anything that covers a step-1 surface (picker, menus, popovers).
const PANEL_2: Color = Color::from_rgb(0.153, 0.169, 0.204); // #272B34

// ---------------------------------------------------------------------------
// Colour semantics, decided once and read everywhere:
//   green  = fine, and only fine;
//   amber  = cannot be called right now (cooling, exhausted, blocked);
//   violet = the model asked for was replaced by another one.
// Those three are the only colours that say anything. Provider hues are a
// separate low-saturation set used on bars and badges only, and never carry
// meaning, so nothing decorative may borrow the three above.
const MEAN_OK: Color = OK;
const MEAN_BLOCKED: Color = WARN;
const MEAN_SUBSTITUTED: Color = VIOLET;
// Past the cap is the person's own overspend: red, never amber. Amber means the key
// cannot be called right now; red means it was spent past what it was meant to.
const MEAN_OVER: Color = Color::from_rgb(0.878, 0.361, 0.361);

/// The one place a state becomes a colour.
fn state_color(avail: elig::Avail, substituted: bool) -> Color {
    if substituted {
        return MEAN_SUBSTITUTED;
    }
    match avail {
        elig::Avail::Ready => MEAN_OK,
        elig::Avail::Cooling | elig::Avail::Exhausted | elig::Avail::NeedsKey => MEAN_BLOCKED,
        elig::Avail::Unknown => Color::from_rgba(G_MUTED_FG, G_MUTED_FG, G_MUTED_FG, 0.85),
    }
}

/// The state a refusal leaves behind, in the same vocabulary the brain uses.
fn avail_of_refusal(r: elig::Refusal) -> elig::Avail {
    match r {
        elig::Refusal::Cooling => elig::Avail::Cooling,
        elig::Refusal::Invalid | elig::Refusal::NoKey => elig::Avail::NeedsKey,
        elig::Refusal::NotCallable => elig::Avail::Exhausted,
        elig::Refusal::UnknownState => elig::Avail::Unknown,
    }
}

// The accent from the design sheet: #7FD8C8 on dark, #12A594 on light.
const ACCENT: Color = Color::from_rgb(0.498, 0.847, 0.784);
// One radius per role, used everywhere: the window is the softest, cards next,
// and every field and button inside a row shares the same one.
// Radii from their scale: buttons and inputs are lg (8), lists and tables 2xl
// (16), cards 3xl (24). The window is a card, so it takes the card radius.
const R_WINDOW: f32 = 24.0;
const R_CARD: f32 = 16.0;
const R_FIELD: f32 = 8.0;
// Their dark ramp, neutral (chroma 0), converted from oklch to sRGB:
// background 0.135 -> 8, card 0.175 -> 16, muted 0.22 -> 27, secondary 0.24 -> 31,
// muted-foreground 0.68 -> 152, foreground 0.98 -> 248.
const G_BG: f32 = 8.0 / 255.0;
const G_CARD: f32 = 16.0 / 255.0;
const G_MUTED: f32 = 27.0 / 255.0;
const G_SECONDARY: f32 = 31.0 / 255.0;
const G_MUTED_FG: f32 = 152.0 / 255.0;
const G_FG: f32 = 248.0 / 255.0;
// About links are data, not sentences, because they change.
const ABOUT_LINKS: [&str; 2] = [
    "github.com/3mr10aa",
    "linkedin.com/in/amr-eg",
];
const BUILD_STAMP: &str = env!("CONTINUUM_BUILD_STAMP");
// The provider list for the Keys screen: 58 rows, each one fetched on the
// provider's own domain with its HTTP status and the page it lands on. It is
// data, not code, so a row can be corrected without a rebuild of the logic.
#[derive(serde::Deserialize, Clone)]
struct KeyRow {
    provider: String,
    #[serde(default)]
    key_page_url: String,
    #[serde(default)]
    base_url: String,
    #[serde(default)]
    base_url_note: String,
    #[serde(default)]
    auth: String,
    #[serde(default)]
    route_cost: String,
    #[serde(default)]
    route_cost_note: String,
    #[serde(default)]
    freellmapi_label: String,
    #[serde(default)]
    source: String,
    #[serde(default)]
    verification: String,
    #[serde(default)]
    landing_detail: String,
    #[serde(default)]
    http_status: String,
    #[serde(default)]
    final_url: String,
    #[serde(default)]
    page_title: String,
    // Which kind of evidence settles the cost on this row: a fetched page, his
    // project's own label, or nothing yet.
    #[serde(default)]
    evidence_kind: String,
    // How the call would be made, and how sure that is: an inferred protocol is
    // fine to try and wrong to promise.
    #[serde(default)]
    protocol: String,
    #[serde(default)]
    endpoint_template: String,
    #[serde(default)]
    protocol_note: String,
    #[serde(default)]
    engine_mode: String,
    #[serde(default)]
    hint: String,
}

fn key_rows() -> &'static Vec<KeyRow> {
    static ROWS: std::sync::OnceLock<Vec<KeyRow>> = std::sync::OnceLock::new();
    ROWS.get_or_init(|| {
        let mut rows: Vec<KeyRow> =
            serde_json::from_str(include_str!("../providers.compile.json")).unwrap_or_default();
        // His order: the free routes first, then the ones nobody has priced,
        // then the paid ones. Inside a tier, by name.
        rows.sort_by_key(|r| {
            let tier = match r.route_cost.as_str() {
                "free" => 0,
                "unknown" => 1,
                "paid" => 2,
                _ => 1,
            };
            (tier, r.provider.to_lowercase())
        });
        rows
    })
}

/// Provider names and engine ids are written differently ("Google AI Studio" vs
/// "gemini"), so both sides are reduced to letters and digits before comparing.
fn same_provider(a: &str, b: &str) -> bool {
    let norm = |x: &str| -> String {
        x.chars()
            .filter(|c| c.is_alphanumeric())
            .flat_map(|c| c.to_lowercase())
            .collect()
    };
    let (a, b) = (norm(a), norm(b));
    if a.is_empty() || b.is_empty() {
        return false;
    }
    a == b || a.contains(&b) || b.contains(&a)
}

fn flat_button(_theme: &Theme, status: button::Status) -> button::Style {
    let (bg, edge, ink) = match status {
        button::Status::Hovered => (
            Some(Background::Color(Color::from_rgb(0.157, 0.184, 0.231))),
            Color::from_rgb(0.310, 0.353, 0.427),
            Color::from_rgb(0.902, 0.914, 0.937),
        ),
        button::Status::Pressed => (
            Some(Background::Color(Color::from_rgb(0.106, 0.125, 0.157))),
            Color::from_rgb(0.239, 0.275, 0.333),
            Color::from_rgb(0.729, 0.749, 0.784),
        ),
        button::Status::Disabled => (
            None,
            Color::from_rgb(0.110, 0.129, 0.157),
            Color::from_rgb(0.420, 0.451, 0.502),
        ),
        _ => (
            None,
            Color::from_rgb(0.141, 0.165, 0.204),
            DIM,
        ),
    };
    button::Style {
        background: bg,
        text_color: ink,
        border: Border {
            radius: 4.0.into(),
            width: 1.0,
            color: edge,
        },
        ..Default::default()
    }
}

fn on_button(_theme: &Theme, status: button::Status) -> button::Style {
    let bg = match status {
        button::Status::Hovered => Color::from_rgb(0.188, 0.251, 0.353),
        button::Status::Pressed => Color::from_rgb(0.122, 0.169, 0.243),
        _ => Color::from_rgb(0.149, 0.204, 0.290),
    };
    button::Style {
        background: Some(Background::Color(bg)),
        text_color: Color::WHITE,
        border: Border {
            radius: 4.0.into(),
            width: 1.0,
            color: Color::from_rgb(0.310, 0.612, 0.976),
        },
        ..Default::default()
    }
}

fn dead_button(_theme: &Theme, _status: button::Status) -> button::Style {
    button::Style {
        background: None,
        text_color: Color::from_rgb(0.35, 0.38, 0.43),
        border: Border {
            radius: 4.0.into(),
            width: 1.0,
            color: Color::from_rgb(0.11, 0.13, 0.16),
        },
        ..Default::default()
    }
}


// ---------------------------------------------------------------------------
// Glass surface. Structure, spacing, order and every string are untouched; only
// the material changes: smoked glass, lit edges, depth, a teal bloom above and
// violet below, echoing the approved program icon.
//
// Measured fact about this renderer (calibration run, PROTO_CAL=1): an opaque
// fill is painted exactly as specified, while a translucent fill is blended in
// linear light and then sRGB-encoded, so white at alpha 0.055 lands on #4D4D4D
// instead of #151515. Every veil below takes the colour it should composite to
// and solves for the alpha, and every opaque surface uses its exact final
// colour. Shadows only render on solid fills here.
// ---------------------------------------------------------------------------
const BG: Color = Color::from_rgb(0.020, 0.024, 0.039); // #05060A
const TEAL: Color = Color::from_rgb(0.176, 0.831, 0.749);
const VIOLET: Color = Color::from_rgb(0.545, 0.361, 0.965);
const BLUE: Color = Color::from_rgb(0.231, 0.510, 0.965); // #3B82F6
const WHITE: Color = Color::from_rgb(1.0, 1.0, 1.0);

fn with_alpha(c: Color, a: f32) -> Color {
    Color { a, ..c }
}

fn lin(c: f32) -> f32 {
    if c <= 0.04045 {
        c / 12.92
    } else {
        ((c + 0.055) / 1.055).powf(2.4)
    }
}

/// Alpha of a white veil over `base` that composites to `target` in linear
/// light, averaged over the channels.
fn veil_alpha(target: Color, base: Color) -> f32 {
    let ch = |t: f32, b: f32| {
        let d = 1.0 - lin(b);
        if d.abs() < 1e-5 {
            0.0
        } else {
            (lin(t) - lin(b)) / d
        }
    };
    let a = (ch(target.r, base.r) + ch(target.g, base.g) + ch(target.b, base.b)) / 3.0;
    a.clamp(0.0, 1.0)
}

/// A white glass veil that reads as `target` over the window backdrop.
fn veil(target: Color) -> Color {
    with_alpha(WHITE, veil_alpha(target, BG))
}

fn mix(a: Color, b: Color, t: f32) -> Color {
    Color {
        r: a.r * t + b.r * (1.0 - t),
        g: a.g * t + b.g * (1.0 - t),
        b: a.b * t + b.b * (1.0 - t),
        a: 1.0,
    }
}

fn hex(r: u8, g: u8, b: u8) -> Color {
    Color::from_rgb(r as f32 / 255.0, g as f32 / 255.0, b as f32 / 255.0)
}


/// A solid colour behind everything, only when PROTO_BACKDROP is set. The window
/// itself stays transparent; this exists because a machine with no compositor
/// renders a transparent window as black, so the layers cannot be judged there.
/// On Windows it is never set and the desktop shows through instead.
fn backdrop_color() -> Option<Color> {
    static C: std::sync::OnceLock<Option<Color>> = std::sync::OnceLock::new();
    *C.get_or_init(|| {
        let v = std::env::var("PROTO_BACKDROP").ok()?;
        let h = v.trim().trim_start_matches('#');
        if h.len() != 6 {
            return None;
        }
        let r = u8::from_str_radix(&h[0..2], 16).ok()? as f32 / 255.0;
        let g = u8::from_str_radix(&h[2..4], 16).ok()? as f32 / 255.0;
        let b = u8::from_str_radix(&h[4..6], 16).ok()? as f32 / 255.0;
        Some(Color::from_rgb(r, g, b))
    })
}

fn bg_base(_t: &Theme) -> container::Style {
    match backdrop_color() {
        Some(c) => container::Style {
            background: Some(Background::Color(c)),
            ..Default::default()
        },
        None => container::Style::default(),
    }
}

/// The only thing that darkens what is behind the window: one translucent tint.
fn bg_tint(_t: &Theme) -> container::Style {
    container::Style {
        background: Some(Background::Color(Color::from_rgba(G_BG, G_BG, G_BG, 0.24))),
        ..Default::default()
    }
}

fn bg_teal(_t: &Theme) -> container::Style {
    container::Style {
        background: Some(Background::Gradient(Gradient::Linear(
            Linear::new(Radians(2.356))
                .add_stop(0.0, Color::from_rgba(0.09, 0.42, 0.38, 0.04))
                .add_stop(0.55, Color::from_rgba(0.09, 0.42, 0.38, 0.0)),
        ))),
        ..Default::default()
    }
}

fn bg_violet(_t: &Theme) -> container::Style {
    container::Style {
        background: Some(Background::Gradient(Gradient::Linear(
            Linear::new(Radians(5.498))
                .add_stop(0.0, Color::from_rgba(0.35, 0.20, 0.72, 0.04))
                .add_stop(0.6, Color::from_rgba(0.35, 0.20, 0.72, 0.0)),
        ))),
        ..Default::default()
    }
}

fn glass(fill: Color, rim: Color, radius: f32, blur: f32, lift: f32) -> container::Style {
    container::Style {
        background: Some(Background::Color(fill)),
        border: Border {
            radius: radius.into(),
            width: 1.0,
            color: rim,
        },
        shadow: Shadow {
            color: Color::from_rgba(0.0, 0.0, 0.0, 0.55),
            offset: Vector::new(0.0, lift),
            blur_radius: blur,
        },
        ..Default::default()
    }
}

fn card(_t: &Theme) -> container::Style {
    glass(
        Color::from_rgba(0.035, 0.043, 0.058, 0.58),
        Color::from_rgba(1.0, 1.0, 1.0, 0.13),
        18.0,
        30.0,
        12.0,
    )
}


/// The list scrolls; its bar has to be visible, or a row cut at the card's edge
/// reads as a defect rather than as more content below.
fn scroll_soft(_t: &Theme, _s: scrollable::Status) -> scrollable::Style {
    let rail = scrollable::Rail {
        background: Some(Background::Color(Color::from_rgba(1.0, 1.0, 1.0, 0.05))),
        border: Border { radius: 3.0.into(), ..Default::default() },
        scroller: scrollable::Scroller {
            background: Background::Color(Color::from_rgba(1.0, 1.0, 1.0, 0.28)),
            border: Border { radius: 3.0.into(), ..Default::default() },
        },
    };
    scrollable::Style {
        container: container::Style::default(),
        vertical_rail: rail,
        horizontal_rail: rail,
        gap: None,
        auto_scroll: scrollable::AutoScroll {
            background: Background::Color(Color::TRANSPARENT),
            border: Border::default(),
            shadow: Default::default(),
            icon: Color::TRANSPARENT,
        },
    }
}

fn card_soft(_t: &Theme) -> container::Style {
    // A solid, not a translucent surface: over a photograph the fill cannot be
    // "lighter than the page", so elevation comes from the edge and the shadow and
    // the fill stays fixed whatever is underneath.
    container::Style {
        background: Some(Background::Color(PANEL_1)),
        border: Border {
            radius: R_CARD.into(),
            width: 1.0,
            color: Color::from_rgba(1.0, 1.0, 1.0, 0.08),
        },
        shadow: iced::Shadow {
            color: Color::from_rgba(0.0, 0.0, 0.0, 0.35),
            offset: iced::Vector::new(0.0, 4.0),
            blur_radius: 18.0,
        },
        ..Default::default()
    }
}

/// A frosted card: lit edge on top, shaded edge on the bottom, content between.
fn card_body<'a>(
    inner: impl Into<Element<'a, Msg>>,
    style: impl Fn(&Theme) -> container::Style + 'a,
) -> Element<'a, Msg> {
    card_frame(inner, style, Length::Shrink)
}

fn card_body_fill<'a>(
    inner: impl Into<Element<'a, Msg>>,
    style: impl Fn(&Theme) -> container::Style + 'a,
) -> Element<'a, Msg> {
    card_frame(inner, style, Length::Fill)
}

fn card_frame<'a>(
    inner: impl Into<Element<'a, Msg>>,
    style: impl Fn(&Theme) -> container::Style + 'a,
    height: Length,
) -> Element<'a, Msg> {
    let fill = height == Length::Fill;
    let content: Element<'a, Msg> = container(inner)
        .width(Length::Fill)
        .height(if fill { Length::Fill } else { Length::Shrink })
        .into();
    let body = column![
        hairline(0.05),
        content,
        container(
            container(Space::new().width(Length::Fill).height(1))
                .width(Length::Fill)
                .style(|_t: &Theme| container::Style {
                    background: Some(Background::Color(hex(0x05, 0x06, 0x08))),
                    ..Default::default()
                })
        )
        .padding([0, 14])
        .width(Length::Fill)
    ]
    .spacing(8)
    .height(if fill { Length::Fill } else { Length::Shrink });
    container(body)
        .width(Length::Fill)
        .height(height)
        .padding([10, 12])
        .style(style)
        .into()
}

// A one pixel light edge that fades out at both ends, so a card reads as a lit
// glass rim instead of a drawn rectangle.
fn hairline<'a>(strength: f32) -> Element<'a, Msg> {
    let line = container(Space::new().width(Length::Fill).height(1))
        .width(Length::Fill)
        .style(move |_t: &Theme| container::Style {
            background: Some(Background::Gradient(Gradient::Linear(
                Linear::new(Radians(1.5708))
                    .add_stop(0.0, with_alpha(WHITE, 0.0))
                    .add_stop(0.5, with_alpha(WHITE, strength))
                    .add_stop(1.0, with_alpha(WHITE, 0.0)),
            ))),
            ..Default::default()
        });
    container(line).padding([0, 14]).width(Length::Fill).into()
}

/// The launcher and the engine write to files beside the session file. With no
/// console window any more, those files are the only place their startup lines
/// exist, so the Logs tab reads them from there.
fn read_startup_log() -> Vec<String> {
    let dir = std::env::var("PROTO_SESSION")
        .ok()
        .and_then(|p| {
            std::path::Path::new(&p)
                .parent()
                .map(|d| d.to_path_buf())
        })
        .or_else(|| std::env::var("CONTINUUM_DATA_DIR").ok().map(std::path::PathBuf::from));
    let Some(dir) = dir else {
        return Vec::new();
    };
    let mut lines: Vec<String> = Vec::new();
    for name in ["launcher.log", "engine.out.log", "engine.err.log"] {
        if let Ok(text) = std::fs::read_to_string(dir.join(name)) {
            for line in text.lines() {
                let line = line.trim_end();
                if !line.trim().is_empty() {
                    lines.push(line.to_string());
                }
            }
        }
    }
    let keep = lines.len().saturating_sub(120);
    lines.split_off(keep)
}

/// One colour per provider, from its id, so the tiles are stable across runs.
fn icon_tint(id: &str) -> Color {
    let mut h: u32 = 2166136261;
    for b in id.bytes() {
        h ^= b as u32;
        h = h.wrapping_mul(16777619);
    }
    let r = 0.16 + ((h & 0xFF) as f32 / 255.0) * 0.22;
    let g = 0.18 + (((h >> 8) & 0xFF) as f32 / 255.0) * 0.24;
    let b = 0.26 + (((h >> 16) & 0xFF) as f32 / 255.0) * 0.26;
    Color::from_rgba(r, g, b, 0.55)
}

/// Opens a provider's key page in the system browser. Nothing is embedded: the
/// person signs in on the provider's own site and pastes the key back here.
fn open_url(url: &str) {
    #[cfg(windows)]
    let _ = std::process::Command::new("cmd")
        .args(["/C", "start", "", url])
        .spawn();
    #[cfg(not(windows))]
    let _ = std::process::Command::new("xdg-open").arg(url).spawn();
}

fn bare(_t: &Theme, _s: button::Status) -> button::Style {
    button::Style::default()
}

/// The five section marks, drawn from rounded rectangles instead of font glyphs:
/// a Unicode mark is a font lottery on Windows and he has called one a broken build.
fn nav_icon(kind: usize, on: bool) -> Element<'static, Msg> {
    let c = if on {
        ACCENT
    } else {
        Color::from_rgba(G_MUTED_FG, G_MUTED_FG, G_MUTED_FG, 0.85)
    };
    let block = move |w: f32, h: f32, r: f32| -> Element<'static, Msg> {
        container(Space::new().width(Length::Fixed(w)).height(Length::Fixed(h)))
            .style(move |_t: &Theme| container::Style {
                background: Some(Background::Color(c)),
                border: Border {
                    radius: r.into(),
                    ..Default::default()
                },
                ..Default::default()
            })
            .into()
    };
    let body: Element<'static, Msg> = match kind {
        // chat: a bubble drawn as an outline with a tail. A filled rounded
        // rectangle reads as a grey rectangle at 16 px, which is what he saw.
        0 => Column::with_children(vec![
            container(Space::new().width(Length::Fixed(13.0)).height(Length::Fixed(9.0)))
                .style(move |_t: &Theme| container::Style {
                    border: Border { radius: 4.0.into(), width: 1.6, color: c },
                    ..Default::default()
                })
                .into(),
            Row::with_children(vec![Space::new().width(3).into(), block(4.0, 3.0, 1.0)]).into(),
        ])
        .into(),
        // workspace: four tiles
        1 => Column::with_children(vec![
            Row::with_children(vec![block(6.0, 6.0, 2.0), Space::new().width(2).into(), block(6.0, 6.0, 2.0)])
                .into(),
            Space::new().height(2).into(),
            Row::with_children(vec![block(6.0, 6.0, 2.0), Space::new().width(2).into(), block(6.0, 6.0, 2.0)])
                .into(),
        ])
        .into(),
        // keys: a keyhole, which reads at 16 px where a ring and a stem read as "o-"
        2 => Column::with_children(vec![
            container(Space::new().width(Length::Fixed(9.0)).height(Length::Fixed(9.0))).style(move |_t: &Theme| {
                container::Style {
                    border: Border {
                        radius: 5.0.into(),
                        width: 2.0,
                        color: c,
                    },
                    ..Default::default()
                }
            })
            .into(),
            Space::new().height(1).into(),
            block(3.0, 5.0, 1.0),
        ])
        .into(),
        // logs: three lines
        3 => Column::with_children(vec![
            block(14.0, 2.0, 1.0),
            Space::new().height(3).into(),
            block(14.0, 2.0, 1.0),
            Space::new().height(3).into(),
            block(9.0, 2.0, 1.0),
        ])
        .into(),
        // settings: sliders
        _ => Column::with_children(vec![
            Row::with_children(vec![block(14.0, 2.0, 1.0)]).into(),
            Space::new().height(3).into(),
            Row::with_children(vec![Space::new().width(4).into(), block(10.0, 2.0, 1.0)]).into(),
            Space::new().height(3).into(),
            Row::with_children(vec![block(7.0, 2.0, 1.0)]).into(),
        ])
        .into(),
    };
    container(body)
        .width(Length::Fixed(16.0))
        .height(Length::Fixed(16.0))
        .align_x(Alignment::Center)
        .align_y(Alignment::Center)
        .into()
}

fn card_row<'a>(inner: impl Into<Element<'a, Msg>>) -> Element<'a, Msg> {
    container(column![hairline(0.05), inner.into()].spacing(3))
        .padding([3, 10])
        .width(Length::Fill)
        .style(card_soft)
        .into()
}

/// A nav row in the side panel: no border, no fill until it is active.
fn nav_row(_t: &Theme, status: button::Status) -> button::Style {
    let bg = match status {
        button::Status::Hovered => Some(Background::Color(Color::from_rgba(1.0, 1.0, 1.0, 0.04))),
        _ => None,
    };
    button::Style {
        background: bg,
        text_color: Color::WHITE,
        border: Border { radius: 8.0.into(), ..Default::default() },
        ..Default::default()
    }
}

/// The active nav row: fill .08, the accent bar is drawn in the row itself.
fn nav_active(_t: &Theme, _status: button::Status) -> button::Style {
    button::Style {
        background: Some(Background::Color(Color::from_rgba(1.0, 1.0, 1.0, 0.08))),
        text_color: Color::WHITE,
        border: Border { radius: 8.0.into(), ..Default::default() },
        ..Default::default()
    }
}

fn tab_pill(_t: &Theme, status: button::Status) -> button::Style {
    let (fill, rim) = match status {
        button::Status::Hovered => (hex(0x27, 0x2B, 0x33), hex(0x4A, 0x50, 0x5C)),
        button::Status::Pressed => (hex(0x1B, 0x1E, 0x24), hex(0x38, 0x3D, 0x47)),
        _ => (hex(0x22, 0x25, 0x2C), hex(0x46, 0x4C, 0x58)),
    };
    button::Style {
        background: Some(Background::Color(fill)),
        text_color: Color::WHITE,
        border: Border {
            radius: 999.0.into(),
            width: 1.0,
            color: rim,
        },
        shadow: Shadow {
            color: Color::from_rgba(0.0, 0.0, 0.0, 0.45),
            offset: Vector::new(0.0, 4.0),
            blur_radius: 14.0,
        },
        ..Default::default()
    }
}

fn ghost_glass(_t: &Theme, status: button::Status) -> button::Style {
    let (fill, rim, ink) = match status {
        button::Status::Hovered => (Some(hex(0x1D, 0x20, 0x27)), hex(0x4A, 0x50, 0x5C), WHITE),
        button::Status::Pressed => (Some(hex(0x14, 0x16, 0x1B)), hex(0x33, 0x38, 0x41), hex(0xD6, 0xD9, 0xDF)),
        button::Status::Disabled => (None, hex(0x33, 0x38, 0x41), hex(0xD6, 0xD9, 0xDF)),
        _ => (None, hex(0x33, 0x38, 0x41), hex(0xD6, 0xD9, 0xDF)),
    };
    button::Style {
        background: fill.map(Background::Color),
        text_color: ink,
        border: Border {
            radius: R_FIELD.into(),
            width: 1.0,
            color: rim,
        },
        ..Default::default()
    }
}

fn primary_glass(_t: &Theme, status: button::Status) -> button::Style {
    let (base, rim, glow) = match status {
        button::Status::Hovered => (hex(0x55, 0x93, 0xF8), hex(0xA8, 0xC8, 0xFD), 0.45),
        button::Status::Pressed => (hex(0x2A, 0x55, 0x9E), hex(0x6E, 0x9C, 0xE8), 0.22),
        button::Status::Disabled => (hex(0x3B, 0x82, 0xF6), hex(0x93, 0xBA, 0xFC), 0.30),
        _ => (hex(0x3B, 0x82, 0xF6), hex(0x93, 0xBA, 0xFC), 0.30),
    };
    button::Style {
        background: Some(Background::Color(base)),
        text_color: Color::WHITE,
        border: Border {
            radius: 12.0.into(),
            width: 1.0,
            color: rim,
        },
        shadow: Shadow {
            color: with_alpha(hex(0x3B, 0x82, 0xF6), glow),
            offset: Vector::new(0.0, 2.0),
            blur_radius: 16.0,
        },
        ..Default::default()
    }
}

fn dead_glass(_t: &Theme, _status: button::Status) -> button::Style {
    button::Style {
        background: Some(Background::Color(hex(0x0C, 0x0E, 0x12))),
        text_color: hex(0x4C, 0x50, 0x59),
        border: Border {
            radius: 12.0.into(),
            width: 1.0,
            color: hex(0x18, 0x1B, 0x21),
        },
        ..Default::default()
    }
}

fn field(_t: &Theme, status: text_input::Status) -> text_input::Style {
    // Their input tokens: a neutral fill with a white border at 14 percent, and the
    // ring (not a blue border) is what says the field has focus. The blue rims we
    // had were what made every row look blue-grey.
    let (fill, rim) = match status {
        text_input::Status::Focused { .. } => (
            Color::from_rgba(G_MUTED, G_MUTED, G_MUTED, 0.85),
            Color::from_rgba(1.0, 1.0, 1.0, 0.30),
        ),
        text_input::Status::Hovered => (
            Color::from_rgba(G_MUTED, G_MUTED, G_MUTED, 0.70),
            Color::from_rgba(1.0, 1.0, 1.0, 0.20),
        ),
        text_input::Status::Disabled => (
            Color::from_rgba(G_BG, G_BG, G_BG, 0.60),
            Color::from_rgba(1.0, 1.0, 1.0, 0.08),
        ),
        _ => (
            Color::from_rgba(G_CARD, G_CARD, G_CARD, 0.70),
            Color::from_rgba(1.0, 1.0, 1.0, 0.14),
        ),
    };
    text_input::Style {
        background: Background::Color(fill),
        border: Border {
            radius: R_FIELD.into(),
            width: 1.0,
            color: rim,
        },
        icon: DIM,
        placeholder: Color::from_rgba(G_MUTED_FG, G_MUTED_FG, G_MUTED_FG, 0.75),
        value: Color::from_rgba(G_FG, G_FG, G_FG, 1.0),
        selection: with_alpha(ACCENT, 0.30),
    }
}


// ---------------------------------------------------------------------------
// Motion. A small fixed set, each with its own duration and easing, stepped by
// the window frame stream only while something is actually moving.
//   tab switch   cross-fade 180 ms + content slide 220 ms   smoothstep
//   panel enter  240 ms                                     smoothstep
//   hover        lift + glow 120 ms                          smoothstep
//   press        depression 90 ms                            smoothstep
//   field focus  rim brightens to the accent 140 ms          smoothstep
// Nothing here gates an action: the message is handled on the click, and the
// animation only repaints the result.
// ---------------------------------------------------------------------------
fn progress_style(_t: &Theme) -> progress_bar::Style {
    progress_bar::Style {
        background: Background::Color(Color::from_rgba(1.0, 1.0, 1.0, 0.08)),
        bar: Background::Color(BLUE),
        border: Border {
            radius: 999.0.into(),
            width: 0.0,
            color: Color::TRANSPARENT,
        },
    }
}

const TAB_FADE_MS: f32 = 180.0;
const TAB_SLIDE_MS: f32 = 220.0;
const PANEL_MS: f32 = 240.0;
const HOVER_MS: f32 = 120.0;
const PRESS_MS: f32 = 90.0;
const FOCUS_MS: f32 = 140.0;

static TEXT_FADE: AtomicU32 = AtomicU32::new(0x3F80_0000);

fn set_text_fade(v: f32) {
    TEXT_FADE.store(v.to_bits(), Ordering::Relaxed);
}

fn text_fade() -> f32 {
    f32::from_bits(TEXT_FADE.load(Ordering::Relaxed))
}

fn ease(t: f32) -> f32 {
    let t = t.clamp(0.0, 1.0);
    t * t * (3.0 - 2.0 * t)
}

#[derive(Clone, Copy)]
struct Anim {
    v: f32,
    target: f32,
}

impl Anim {
    const fn at(v: f32) -> Self {
        Self { v, target: v }
    }
    fn go(&mut self, target: f32) {
        self.target = target;
    }
    fn moving(&self) -> bool {
        (self.v - self.target).abs() > 0.002
    }
    fn step(&mut self, dt_ms: f32, duration_ms: f32) {
        let d = self.target - self.v;
        if d.abs() <= 0.002 {
            self.v = self.target;
            return;
        }
        let inc = (dt_ms / duration_ms.max(1.0)).clamp(0.0, 1.0);
        self.v = (self.v + inc * d.signum()).clamp(0.0, 1.0);
    }
}

/// Primary button with an animated hover lift and press depression.
fn primary_glass_anim(_t: &Theme, status: button::Status, lift: f32, press: f32) -> button::Style {
    let l = ease(lift);
    let p = ease(press);
    let mut st = primary_glass(_t, status);
    let base = match status {
        button::Status::Hovered => hex(0x55, 0x93, 0xF8),
        button::Status::Pressed => hex(0x2A, 0x55, 0x9E),
        _ => hex(0x3B, 0x82, 0xF6),
    };
    st.background = Some(Background::Color(mix(hex(0xFF, 0xFF, 0xFF), mix(hex(0x00, 0x00, 0x00), base, 1.0 - p * 0.30), l * 0.16)));
    st.shadow = Shadow {
        color: with_alpha(hex(0x3B, 0x82, 0xF6), (0.30 + l * 0.55).max(0.30)),
        offset: Vector::new(0.0, 2.0 - p * 3.0),
        blur_radius: 16.0 + l * 24.0 - p * 10.0,
    };
    st
}

/// Field whose rim ramps into the accent while it is focused.
fn field_anim(_t: &Theme, status: text_input::Status, focus: f32) -> text_input::Style {
    let mut st = field(_t, status);
    let f = ease(focus);
    let idle = hex(0x25, 0x30, 0x48);
    let hot = hex(0x5A, 0x93, 0xEE);
    st.border.color = mix(hot, idle, 1.0 - f);
    st
}

/// Card whose fill, rim and shadow fade in as its panel enters.
fn card_anim(_t: &Theme, k: f32) -> container::Style {
    let k = ease(k).clamp(0.0, 1.0);
    container::Style {
        background: Some(Background::Color(Color::from_rgba(0.035, 0.043, 0.058, 0.58 * k))),
        border: Border {
            radius: 18.0.into(),
            width: 1.0,
            color: Color::from_rgba(1.0, 1.0, 1.0, 0.13 * k),
        },
        shadow: Shadow {
            color: Color::from_rgba(0.0, 0.0, 0.0, 0.55 * k),
            offset: Vector::new(0.0, 12.0),
            blur_radius: 30.0,
        },
        ..Default::default()
    }
}


// ---------------------------------------------------------------------------
// Platform client, contract v1 (confirmed). Local HTTP only, bearer token from
// session.json. Nothing here invents a result: a failure is reported with the
// platform's own message, and no key is ever kept, echoed or logged by the shell.
// ---------------------------------------------------------------------------
#[derive(Clone)]
struct Session {
    endpoint: String,
    token: String,
}

fn session_path() -> std::path::PathBuf {
    if let Ok(p) = std::env::var("PROTO_SESSION") {
        return p.into();
    }
    #[cfg(windows)]
    {
        let base = std::env::var("LOCALAPPDATA").unwrap_or_default();
        std::path::PathBuf::from(base).join("Continuum").join("session.json")
    }
    #[cfg(not(windows))]
    {
        let base = std::env::var("XDG_DATA_HOME").unwrap_or_else(|_| {
            format!(
                "{}/.local/share",
                std::env::var("HOME").unwrap_or_default()
            )
        });
        std::path::PathBuf::from(base).join("continuum").join("session.json")
    }
}

fn load_session() -> Result<Session, String> {
    let path = session_path();
    let text = std::fs::read_to_string(&path).map_err(|_| {
        "ملف الجلسة غير موجود، شغّل المنصة المحلية الأول".to_string()
    })?;
    let v: serde_json::Value = serde_json::from_str(&text)
        .map_err(|_| "ملف الجلسة غير صالح".to_string())?;
    let endpoint = v
        .get("endpoint")
        .and_then(|x| x.as_str())
        .map(|x| x.to_string())
        .or_else(|| {
            v.get("port")
                .and_then(|x| x.as_u64())
                .map(|p| format!("http://127.0.0.1:{}", p))
        })
        .ok_or_else(|| "ملف الجلسة بدون endpoint".to_string())?;
    let token = v
        .get("token")
        .and_then(|x| x.as_str())
        .ok_or_else(|| "ملف الجلسة بدون token".to_string())?
        .to_string();
    Ok(Session { endpoint, token })
}

fn api(
    sess: &Session,
    method: &str,
    path: &str,
    body: Option<serde_json::Value>,
) -> Result<serde_json::Value, String> {
    let url = format!("{}/v1{}", sess.endpoint.trim_end_matches('/'), path);
    let auth = format!("Bearer {}", sess.token);
    let req = ureq::request(method, &url)
        .timeout(std::time::Duration::from_secs(4))
        .set("Authorization", &auth);
    let resp = match body {
        Some(b) => req
            .set("Content-Type", "application/json")
            .send_string(&b.to_string()),
        None => req.call(),
    };
    match resp {
        Ok(r) => {
            let text = r.into_string().map_err(|e| e.to_string())?;
            serde_json::from_str(&text).map_err(|_| "رد غير مفهوم من المنصة".to_string())
        }
        Err(ureq::Error::Status(_, r)) => {
            let text = r.into_string().unwrap_or_default();
            let msg = serde_json::from_str::<serde_json::Value>(&text)
                .ok()
                .and_then(|v| {
                    v.pointer("/error/message")
                        .and_then(|m| m.as_str())
                        .map(|m| m.to_string())
                })
                .unwrap_or_else(|| "طلب مرفوض من المنصة".to_string());
            Err(msg)
        }
        Err(_) => Err("تعذّر الوصول للمنصة المحلية".to_string()),
    }
}

#[derive(Debug, Clone, Default)]
struct Prov {
    id: String,
    name: String,
    key_url: String,
    state: String,
    state_alias: String,
    api_base: String,
    configured: bool,
    has_key: bool,
    callable: bool,
    // The registry's own state for this key: what was measured, not predicted.
    key_state: String,
    last_checked: String,
    latency_ms: Option<i64>,
    // The retry time for this key, in ms since the epoch; 0 when there is none.
    cooldown_until_ms: i64,
    // The provider's own refusal, verbatim, shown only behind the row.
    raw_error: String,
}


// ---------------------------------------------------------------------------
// Eligibility. One function answers "can this key serve this model right now",
// and the mark on the row, the models list and the exhaustion message all ask
// it. They cannot disagree, because there is nothing else to ask.
mod elig {
    #[derive(Clone, Copy, PartialEq, Eq, Debug)]
    pub enum KeyState {
        Healthy,
        RateLimited,
        Invalid,
        Error,
        Unknown,
    }

    impl KeyState {
        pub fn parse(measured: &str, has_key: bool) -> Self {
            match measured {
                "verified" | "healthy" => KeyState::Healthy,
                "rate_limited" | "quota" | "throttled" => KeyState::RateLimited,
                "auth_failed" | "invalid" | "forbidden" => KeyState::Invalid,
                "error" | "network_error" => KeyState::Error,
                _ if has_key => KeyState::Unknown,
                _ => KeyState::Unknown,
            }
        }
    }

    #[derive(Clone, Copy, PartialEq, Eq, Debug)]
    pub enum Refusal {
        NoKey,
        Invalid,
        Cooling,
        NotCallable,
        UnknownState,
    }

    impl Refusal {
        /// The reason as the screen says it: a cause and what to do, never a mood.
        pub fn why(&self) -> &'static str {
            match self {
                Refusal::NoKey => "no key stored",
                Refusal::Invalid => "the provider refused the key",
                Refusal::Cooling => "cooling down after a rate limit",
                Refusal::NotCallable => "listed, but this protocol cannot be called",
                Refusal::UnknownState => "stored, never checked",
            }
        }

        pub fn remedy(&self) -> &'static str {
            match self {
                Refusal::NoKey => "paste a key",
                Refusal::Invalid => "replace the key, then verify",
                Refusal::Cooling => "wait for the retry time",
                Refusal::NotCallable => "no action here",
                Refusal::UnknownState => "verify",
            }
        }
    }

    /// The single answer. `cooldown_until_ms` is the retry time the provider
    /// stated or the one our own bench produced; 0 means none.
    pub fn can_serve(
        state: KeyState,
        has_key: bool,
        callable: bool,
        cooldown_until_ms: i64,
        now_ms: i64,
    ) -> Result<(), Refusal> {
        if !has_key {
            return Err(Refusal::NoKey);
        }
        if !callable {
            return Err(Refusal::NotCallable);
        }
        if cooldown_until_ms > now_ms {
            return Err(Refusal::Cooling);
        }
        match state {
            KeyState::Invalid => Err(Refusal::Invalid),
            KeyState::RateLimited => Err(Refusal::Cooling),
            KeyState::Healthy => Ok(()),
            KeyState::Error | KeyState::Unknown => Err(Refusal::UnknownState),
        }
    }

    /// A cooldown we guessed is probed early; one the provider stated is not.
    pub fn probe_early(provider_stated: bool, now_ms: i64, until_ms: i64) -> bool {
        !provider_stated && until_ms - now_ms <= 60_000
    }

    /// A retry is only legal when the provider rejected before it processed
    /// anything. `maybe_sent` means the request may have been handled.
    pub fn retry_legal(maybe_sent: bool) -> bool {
        !maybe_sent
    }

    #[derive(Clone, Copy, PartialEq, Eq, Debug)]
    pub enum Effect {
        Benched,
        Cleared,
        KeyInvalid,
        None,
    }

    #[derive(Clone, Copy, PartialEq, Eq, Debug)]
    pub enum Scope {
        Model,
        Key,
        Provider,
    }

    /// One record per attempt: category, where it came from, what it applies to,
    /// whether a retry is allowed, the one effect, the deadline, and the rule.
    #[derive(Clone, Debug)]
    pub struct Decision {
        pub category: &'static str,
        pub origin: &'static str,
        pub scope: Scope,
        pub retry: bool,
        pub effect: Effect,
        pub deadline_ms: Option<i64>,
        pub rule: &'static str,
    }

    #[derive(Clone, Debug)]
    pub struct Attempt {
        pub model: String,
        pub decision: Option<Decision>,
        pub ms: u128,
    }


    // ---- cooling is an answer, not a failure --------------------------------
    // When every credential for a model is cooling, that is what the caller is
    // told: the model, the provider, a reset time a person can read, the seconds
    // left, the last upstream error with its secrets stripped, and retry-after.
    #[derive(Clone, Debug, PartialEq, Eq)]
    pub struct Cooling {
        pub model: String,
        pub provider: String,
        pub reset_at_ms: i64,
        pub seconds_remaining: i64,
        pub last_error: String,
        pub retry_after_s: i64,
    }

    impl Cooling {
        pub fn new(model: &str, provider: &str, until_ms: i64, now_ms: i64, last_error: &str) -> Self {
            let left = ((until_ms - now_ms).max(0) + 999) / 1000;
            Cooling {
                model: model.to_string(),
                provider: provider.to_string(),
                reset_at_ms: until_ms,
                seconds_remaining: left,
                last_error: last_error.to_string(),
                retry_after_s: left,
            }
        }

        /// The body a 429 carries. Nothing about a key ever enters it.
        pub fn body(&self) -> String {
            serde_json::json!({
                "error": "cooling",
                "status": 429,
                "model": self.model,
                "provider": self.provider,
                "reset_at_ms": self.reset_at_ms,
                "seconds_remaining": self.seconds_remaining,
                "retry_after": self.retry_after_s,
                "last_upstream_error": self.last_error,
            })
            .to_string()
        }

        /// What the screen says: the time left, not a mood.
        pub fn line(&self) -> String {
            format!("{} · {}s · {}", self.provider, self.seconds_remaining, self.model)
        }
    }

    #[derive(Clone, Debug)]
    pub enum Answer {
        Serve,
        Cooling(Cooling),
        Refuse(Refusal),
    }

    /// The one function. It answers with what the caller can act on: serve, a
    /// cooling record with its reset time, or a refusal with its remedy.
    pub fn answer(
        state: KeyState,
        has_key: bool,
        callable: bool,
        cooldown_until_ms: i64,
        now_ms: i64,
        model: &str,
        provider: &str,
        last_error: &str,
    ) -> Answer {
        match can_serve(state, has_key, callable, cooldown_until_ms, now_ms) {
            Ok(()) => Answer::Serve,
            Err(Refusal::Cooling) => Answer::Cooling(Cooling::new(
                model,
                provider,
                cooldown_until_ms,
                now_ms,
                last_error,
            )),
            Err(other) => Answer::Refuse(other),
        }
    }

    // ---- a newer verdict wins ------------------------------------------------
    // Every result carries a sequence number. A success dispatched before a
    // cooldown was recorded cannot clear that cooldown when it lands late.
    pub fn verdict_wins(recorded_seq: u64, incoming_seq: u64) -> bool {
        incoming_seq > recorded_seq
    }

    // ---- the terminal status comes from every attempt ------------------------
    #[derive(Clone, Copy, PartialEq, Eq, Debug)]
    pub enum OutcomeClass {
        Success,
        Auth,
        Quota,
        Timeout,
        Quality,
        Transport,
        Committed,
    }

    /// Quota, credits and auth are durable: a retry of the whole set will hit the
    /// same wall. A timeout is not. Otherwise a retry loop keeps re-trying the one
    /// candidate that is definitively out.
    pub fn durable(class: OutcomeClass) -> bool {
        matches!(class, OutcomeClass::Auth | OutcomeClass::Quota)
    }

    /// A committed response is final and never retried.
    pub fn retry_allowed(classes: &[OutcomeClass], already_retried: bool) -> bool {
        if classes.contains(&OutcomeClass::Committed) {
            return false;
        }
        if classes.iter().any(|c| *c == OutcomeClass::Success) {
            return false;
        }
        // A second identical deterministic rejection is terminal.
        if already_retried && classes.iter().all(|c| *c != OutcomeClass::Timeout) {
            return false;
        }
        !classes.iter().all(|c| durable(*c))
    }

    /// The request's status is derived from every attempt, not from whichever
    /// failed last: a quality failure beside a sibling's 401 is a server error,
    /// because the 401 belongs to one attempt and the request failed elsewhere.
    #[derive(Clone, Copy, PartialEq, Eq, Debug)]
    pub enum Terminal {
        Ok,
        Auth,
        Quota,
        Server,
    }

    pub fn terminal(classes: &[OutcomeClass]) -> Terminal {
        if classes.iter().any(|c| *c == OutcomeClass::Success) {
            return Terminal::Ok;
        }
        if classes.is_empty() {
            return Terminal::Server;
        }
        if classes.iter().all(|c| *c == OutcomeClass::Auth) {
            return Terminal::Auth;
        }
        if classes.iter().all(|c| matches!(c, OutcomeClass::Quota | OutcomeClass::Auth))
            && classes.iter().any(|c| *c == OutcomeClass::Quota)
        {
            return Terminal::Quota;
        }
        Terminal::Server
    }


    // ---- health is per model, not per key -----------------------------------
    // One key can serve one model and fail another, so the question is "can this
    // key serve this model", and the answer aggregates per model across every
    // deployment of it. A model is healthy when any deployment answers.
    #[derive(Clone, Copy, PartialEq, Eq, Debug)]
    pub enum ProbeKind {
        Chat,
        Completion,
        Embedding,
        Image,
        Speech,
        Rerank,
    }

    impl ProbeKind {
        /// The probe matches the API shape the model actually has.
        pub fn of_model(model: &str) -> Self {
            let m = model.to_ascii_lowercase();
            if m.contains("embed") {
                ProbeKind::Embedding
            } else if m.contains("whisper") || m.contains("tts") || m.contains("speech") {
                ProbeKind::Speech
            } else if m.contains("image") || m.contains("dall") || m.contains("flux") {
                ProbeKind::Image
            } else if m.contains("rerank") {
                ProbeKind::Rerank
            } else if m.contains("instruct") || m.contains("completion") {
                ProbeKind::Completion
            } else {
                ProbeKind::Chat
            }
        }
    }

    #[derive(Clone, Debug, Default)]
    pub struct ModelHealth {
        pub model: String,
        pub healthy: u32,
        pub unhealthy: u32,
        pub overridden_probe: Option<ProbeKind>,
    }

    impl ModelHealth {
        pub fn healthy(&self) -> bool {
            self.healthy > 0
        }

        pub fn probe(&self) -> ProbeKind {
            self.overridden_probe
                .unwrap_or_else(|| ProbeKind::of_model(&self.model))
        }

        /// Fold one deployment's result in. A model stays listed while its
        /// credentials are only cooling; it disappears only when every one is out
        /// for a reason that is not quota.
        pub fn fold(&mut self, served: bool, cooling_only: bool) {
            if served {
                self.healthy += 1;
            } else if !cooling_only {
                self.unhealthy += 1;
            }
        }
    }

    // ---- manual and automatic disable are different states -------------------
    #[derive(Clone, Copy, PartialEq, Eq, Debug)]
    pub enum Disable {
        Enabled,
        Manual,
        Auto,
    }

    impl Disable {
        /// An automatic disable never silently overrides a manual one.
        pub fn after_auto(&self, unavailable: bool) -> Disable {
            match self {
                Disable::Manual => Disable::Manual,
                _ if unavailable => Disable::Auto,
                _ => Disable::Enabled,
            }
        }
    }

    // ---- the health loop ----------------------------------------------------
    // Three failures before a token is marked unavailable, one success before it
    // returns, and a lease so only one holder runs the checks at a time.
    #[derive(Clone, Copy, Debug, Default)]
    pub struct Strikes {
        pub failures: u8,
    }

    impl Strikes {
        pub fn record(&mut self, ok: bool) -> bool {
            if ok {
                self.failures = 0;
                false
            } else {
                self.failures = self.failures.saturating_add(1);
                self.failures >= 3
            }
        }
    }

    #[derive(Clone, Debug, Default)]
    pub struct ProbeLease {
        pub holder: Option<String>,
        pub until_ms: i64,
    }

    impl ProbeLease {
        /// Only one holder probes, and a lease that ran out is free again.
        pub fn acquire(&mut self, who: &str, now_ms: i64, ttl_ms: i64) -> bool {
            if self.holder.is_some() && now_ms < self.until_ms {
                return false;
            }
            self.holder = Some(who.to_string());
            self.until_ms = now_ms + ttl_ms;
            true
        }

        pub fn release(&mut self, who: &str) {
            if self.holder.as_deref() == Some(who) {
                self.holder = None;
                self.until_ms = 0;
            }
        }
    }


    // ---- a declared retry boundary -------------------------------------------
    // Stages are named, and a retry re-enters only the ones that belong to the
    // attempt. Introspection and analytics are per request: repeating them would
    // double-count a cost and re-run a guard.
    #[derive(Clone, Copy, PartialEq, Eq, Debug)]
    pub enum Stage {
        Introspect,
        Transform,
        Attempt,
        Stream,
        Response,
    }

    pub fn per_attempt(stage: Stage) -> bool {
        matches!(stage, Stage::Attempt | Stage::Stream)
    }

    /// What a retry re-enters, in order.
    pub fn retry_stages() -> [Stage; 2] {
        [Stage::Attempt, Stage::Stream]
    }

    // ---- the credential as its own typed object ------------------------------
    // A key is not a string on a provider row: it has a kind, and some kinds are
    // sourced per request rather than held in config.
    #[derive(Clone, Copy, PartialEq, Eq, Debug)]
    pub enum CredentialKind {
        ApiKey,
        Aws,
        Azure,
        Gcp,
        WorkloadIdentity,
    }

    impl CredentialKind {
        pub fn per_request(self) -> bool {
            matches!(self, CredentialKind::WorkloadIdentity)
        }
    }

    #[derive(Clone, Debug)]
    pub struct Credential {
        pub name: String,
        pub provider: String,
        pub kind: CredentialKind,
        pub value_ref: String,
    }

    /// A model points at a named credential, so "which key served this model" is
    /// answered rather than inferred from the provider.
    #[derive(Clone, Debug)]
    pub struct ModelBinding {
        pub model: String,
        pub provider: String,
        pub credential: String,
    }

    // ---- never borrow another quota bucket ----------------------------------
    // If the selected bucket is exhausted, that is the answer, even when another
    // bucket has room. Falling back would spend a budget nobody chose.
    pub fn may_borrow_bucket(selected_exhausted: bool) -> bool {
        !selected_exhausted
    }


    // ---- what a model may be asked to do, as the brain states it -------------
    // The shell emits availability; the brain answers with a decision. The rule
    // above both: a missing block, a missing model or an unrecognised state is
    // unknown, and unknown is never ready. Absence of evidence is not permission.
    #[derive(Clone, Copy, PartialEq, Eq, Debug)]
    pub enum Avail {
        Ready,
        NeedsKey,
        Cooling,
        Exhausted,
        Unknown,
    }

    impl Avail {
        pub fn parse(word: &str) -> Self {
            match word {
                "ready" => Avail::Ready,
                "needs_key" => Avail::NeedsKey,
                "cooling" => Avail::Cooling,
                "exhausted" => Avail::Exhausted,
                _ => Avail::Unknown,
            }
        }

        pub fn word(self) -> &'static str {
            match self {
                Avail::Ready => "ready",
                Avail::NeedsKey => "needs_key",
                Avail::Cooling => "cooling",
                Avail::Exhausted => "exhausted",
                Avail::Unknown => "unknown",
            }
        }
    }

    /// Only ready is permission. Nothing else may be read as a yes.
    pub fn may_use(state: Avail) -> bool {
        state == Avail::Ready
    }

    #[derive(Clone, Debug)]
    pub struct ModelAvail {
        pub model: String,
        pub tool: Option<String>,
        pub state: Avail,
        pub reason: String,
        pub until: Option<i64>,
        pub may_wait_until: Option<i64>,
    }

    #[derive(Clone, Debug, Default)]
    pub struct Availability {
        pub as_of: String,
        pub models: Vec<ModelAvail>,
    }

    impl Availability {
        /// Parses the context block. Anything absent stays absent, which reads as
        /// unknown rather than as ready.
        pub fn parse(v: &serde_json::Value) -> Self {
            let block = v.get("availability").unwrap_or(&serde_json::Value::Null);
            let as_of = block
                .get("as_of")
                .and_then(|x| x.as_str())
                .unwrap_or("")
                .to_string();
            let mut models = Vec::new();
            if let Some(arr) = block.get("models").and_then(|x| x.as_array()) {
                for m in arr {
                    models.push(ModelAvail {
                        model: m.get("model").and_then(|x| x.as_str()).unwrap_or("").to_string(),
                        tool: m.get("tool").and_then(|x| x.as_str()).map(|x| x.to_string()),
                        state: Avail::parse(
                            m.get("state").and_then(|x| x.as_str()).unwrap_or("unknown"),
                        ),
                        reason: m.get("reason").and_then(|x| x.as_str()).unwrap_or("").to_string(),
                        until: m.get("until").and_then(|x| x.as_i64()),
                        may_wait_until: m.get("may_wait_until").and_then(|x| x.as_i64()),
                    });
                }
            }
            Availability { as_of, models }
        }

        pub fn of(&self, model: &str) -> Avail {
            self.models
                .iter()
                .find(|m| m.model == model)
                .map(|m| m.state)
                .unwrap_or(Avail::Unknown)
        }
    }

    #[derive(Clone, Copy, PartialEq, Eq, Debug)]
    pub enum DecisionKind {
        Proceed,
        Substitute,
        Wait,
        Abstain,
        Ask,
    }

    /// The brain's answer, kept with the attempt so a person can see why a model
    /// was not used and not only that it was not.
    #[derive(Clone, Debug)]
    pub struct DecisionRec {
        pub kind: DecisionKind,
        pub chosen: Option<String>,
        pub rejected: Vec<(String, Avail, String)>,
    }

    impl DecisionRec {
        pub fn line(&self) -> String {
            let rejected: Vec<String> = self
                .rejected
                .iter()
                .map(|(m, st, why)| format!("{} ({}, {})", m, st.word(), why))
                .collect();
            format!("{:?} · {:?} · {}", self.kind, self.chosen, rejected.join("; "))
        }
    }


    // ---- token and credit accounting ----------------------------------------
    // Every response already carries prompt and completion counts; the counters
    // below are what the sidebar strip and the Keys panel both read. A percentage
    // is only ever drawn when a limit is known, and the state says which case the
    // counter is in, so nothing invents a denominator to make a bar look full.
    #[derive(Clone, Copy, PartialEq, Eq, Debug)]
    pub enum LimitSource {
        Provider,
        Person,
        None,
    }

    #[derive(Clone, Copy, PartialEq, Eq, Debug)]
    pub enum Counter {
        /// A limit is known, with its source.
        KnownLimit,
        /// Usage measured, no limit known: the count shows, no percentage does.
        MeasuredOnly,
        /// Nothing recorded yet.
        NoUsage,
        /// Spent past the cap. No percentage, because 100 percent would be a lie
        /// past the limit; nothing remaining, which is true rather than a clamp;
        /// and the overspend stated.
        PastCap,
    }

    #[derive(Clone, Debug)]
    pub struct Usage {
        pub provider: String,
        pub key: String,
        pub model: String,
        pub day: String,
        pub prompt_tokens: u64,
        pub completion_tokens: u64,
        pub limit: Option<u64>,
        pub limit_source: LimitSource,
        /// Rate-limit and quota headers the provider declared, verbatim.
        pub rate_headers: Vec<(String, String)>,
    }

    impl Usage {
        pub fn used(&self) -> u64 {
            self.prompt_tokens + self.completion_tokens
        }

        /// Used plus remaining is the limit while the limit still holds. Once the
        /// spend goes past the limit, remaining is zero and `over_by` says by how
        /// much: clamping the count would hide real spend.
        pub fn remaining(&self) -> Option<u64> {
            self.limit.map(|l| l.saturating_sub(self.used()))
        }

        pub fn over_by(&self) -> u64 {
            match self.limit {
                Some(l) => self.used().saturating_sub(l),
                None => 0,
            }
        }

        /// None when there is no known limit. Never a stand-in number.
        pub fn percent(&self) -> Option<u32> {
            if self.over_by() > 0 {
                return None;
            }
            match (self.limit, self.used()) {
                (Some(l), used) => pct_half_up(used, l),
                (None, _) => None,
            }
        }

        pub fn counter(&self) -> Counter {
            if self.over_by() > 0 {
                return Counter::PastCap;
            }
            if self.limit.is_some() && self.limit_source != LimitSource::None {
                Counter::KnownLimit
            } else if self.used() > 0 {
                Counter::MeasuredOnly
            } else {
                Counter::NoUsage
            }
        }
    }


    /// The rounded ratio, half up, in whole percent. Integer arithmetic on purpose:
    /// a percentage a person can catch with a calculator is a defect.
    pub fn pct_half_up(used: u64, limit: u64) -> Option<u32> {
        if limit == 0 {
            return None;
        }
        let n = used.saturating_mul(200).saturating_add(limit);
        Some((n / (limit.saturating_mul(2))) as u32)
    }

    #[cfg(test)]
    mod tests {
        use super::*;

        fn row(used: u64, limit: Option<u64>, source: LimitSource) -> Usage {
            Usage {
                provider: "p".into(),
                key: "k".into(),
                model: "m".into(),
                day: "2026-12-12".into(),
                prompt_tokens: used / 2,
                completion_tokens: used - used / 2,
                limit,
                limit_source: source,
                rate_headers: Vec::new(),
            }
        }

        #[test]
        fn used_plus_remaining_is_the_limit() {
            for (used, limit) in [
                (0u64, 1000u64),
                (1, 1000),
                (999, 1000),
                (1000, 1000),
                (1500, 1000),
                (7, 7),
                (3, 8),
            ] {
                let u = row(used, Some(limit), LimitSource::Provider);
                let remaining = u.remaining().expect("limit is known");
                if used <= limit {
                    assert_eq!(
                        u.used() + remaining,
                        limit,
                        "used {used} + remaining {remaining} must equal limit {limit}"
                    );
                    assert_eq!(u.over_by(), 0);
                } else {
                    // Past the cap: nothing remains, and the overspend is stated
                    // rather than clamped away.
                    assert_eq!(remaining, 0);
                    assert_eq!(u.used() + remaining, used);
                    assert_eq!(u.over_by(), used - limit);
                }
            }
        }

        #[test]
        fn percentage_rounds_half_up() {
            assert_eq!(pct_half_up(0, 1000), Some(0));
            assert_eq!(pct_half_up(1000, 1000), Some(100));
            assert_eq!(pct_half_up(1, 3), Some(33));
            assert_eq!(pct_half_up(2, 3), Some(67));
            assert_eq!(pct_half_up(1, 8), Some(13)); // 12.5 rounds up
            assert_eq!(pct_half_up(1, 2), Some(50));
            assert_eq!(pct_half_up(5, 0), None);
            assert_eq!(pct_half_up(5, 1), Some(500)); // over the limit is not clamped away
        }

        #[test]
        fn no_limit_means_no_percentage() {
            let u = row(500, None, LimitSource::None);
            assert_eq!(u.percent(), None);
            assert_eq!(u.counter(), Counter::MeasuredOnly);
            let empty = row(0, None, LimitSource::None);
            assert_eq!(empty.counter(), Counter::NoUsage);
            let known = row(10, Some(100), LimitSource::Person);
            assert_eq!(known.counter(), Counter::KnownLimit);
            assert_eq!(known.percent(), Some(10));
        }

        #[test]
        fn past_the_cap_is_its_own_state() {
            let u = row(1500, Some(1000), LimitSource::Provider);
            assert_eq!(u.counter(), Counter::PastCap);
            assert_eq!(u.remaining(), Some(0));
            assert_eq!(u.over_by(), 500);
            let k = KeyUsage::fold(&[u]);
            assert_eq!(k[0].state, Counter::PastCap);
            assert_eq!(k[0].over_by, 500);
            assert_eq!(k[0].percent, None); // past the cap there is no percentage at all
        }

        #[test]
        fn per_key_fold_keeps_the_invariant() {
            let rows = vec![
                row(100, Some(500), LimitSource::Provider),
                row(50, None, LimitSource::None),
            ];
            let keys = KeyUsage::fold(&rows);
            for k in keys {
                if let Some(limit) = k.limit {
                    assert_eq!(k.used_today + k.remaining.unwrap(), limit);
                } else {
                    assert!(k.remaining.is_none() && k.percent.is_none());
                }
            }
        }
    }

    /// One shape per key: what the strip and the panel both render.
    #[derive(Clone, Debug)]
    pub struct KeyUsage {
        pub provider: String,
        pub used_today: u64,
        pub limit: Option<u64>,
        pub limit_source: LimitSource,
        pub remaining: Option<u64>,
        /// How far past the cap the spend went; zero while under it. Carried in the
        /// same shape the row reads, so the row never recomputes it.
        pub over_by: u64,
        pub percent: Option<u32>,
        pub state: Counter,
    }

    impl KeyUsage {
        pub fn fold(rows: &[Usage]) -> Vec<KeyUsage> {
            let mut out: Vec<KeyUsage> = Vec::new();
            for r in rows {
                match out.iter_mut().find(|k| k.provider == r.provider) {
                    Some(k) => {
                        k.used_today += r.used();
                        if k.limit.is_none() {
                            k.limit = r.limit;
                            k.limit_source = r.limit_source;
                        }
                    }
                    None => out.push(KeyUsage {
                        provider: r.provider.clone(),
                        used_today: r.used(),
                        limit: r.limit,
                        limit_source: r.limit_source,
                        remaining: None,
                        over_by: 0,
                        percent: None,
                        state: Counter::NoUsage,
                    }),
                }
            }
            for k in out.iter_mut() {
                k.remaining = k.limit.map(|l| l.saturating_sub(k.used_today));
                k.over_by = k.limit.map(|l| k.used_today.saturating_sub(l)).unwrap_or(0);
                k.percent = if k.over_by > 0 {
                    None
                } else {
                    match k.limit {
                        Some(l) => pct_half_up(k.used_today, l),
                        None => None,
                    }
                };
                k.state = if k.over_by > 0 {
                    Counter::PastCap
                } else if k.limit.is_some() && k.limit_source != LimitSource::None {
                    Counter::KnownLimit
                } else if k.used_today > 0 {
                    Counter::MeasuredOnly
                } else {
                    Counter::NoUsage
                };
            }
            out
        }
    }

    /// One logical row per request, its attempts under it. A request that failed
    /// twice and then answered reads as healed, not as three errors.
    #[derive(Clone, Debug, Default)]
    pub struct RequestRow {
        pub request_id: String,
        pub served_by: Option<String>,
        pub attempts: Vec<Attempt>,
    }

    impl RequestRow {
        pub fn healed(&self) -> bool {
            self.served_by.is_some() && self.attempts.len() > 1
        }

        pub fn outcome(&self) -> &'static str {
            match (&self.served_by, self.attempts.len()) {
                (Some(_), 1) => "answered",
                (Some(_), _) => "healed",
                (None, _) => "exhausted",
            }
        }
    }
}


// ---------------------------------------------------------------------------
// The decision table. The router reports facts, the table says what each fact
// does to the loop, and nothing else in the app decides routing. A fact kind
// without a row fails the build, which is what keeps the table honest as facts
// are added.
mod route {
    #[derive(Clone, Copy, PartialEq, Eq, Debug)]
    pub enum Fact {
        AuthRejected,
        RateLimited,
        ServerError,
        Transport,
        PayloadRefused,
        Upstream4xx,
        KeyUnusable,
        Success,
    }

    impl Fact {
        pub const COUNT: usize = 8;

        pub fn all() -> [Fact; Fact::COUNT] {
            [
                Fact::AuthRejected,
                Fact::RateLimited,
                Fact::ServerError,
                Fact::Transport,
                Fact::PayloadRefused,
                Fact::Upstream4xx,
                Fact::KeyUnusable,
                Fact::Success,
            ]
        }
    }

    #[derive(Clone, Copy, PartialEq, Eq, Debug)]
    pub enum Effect {
        Continue,
        RetrySame,
        RotateKey,
        NextCandidate,
        Terminate,
        Committed,
    }

    #[derive(Clone, Copy, PartialEq, Eq, Debug)]
    pub enum StatusPolicy {
        None,
        FromPeer,
        FromUpstream,
        Fixed(u16),
    }

    #[derive(Clone, Copy, PartialEq, Eq, Debug)]
    pub enum Circuit {
        None,
        Penalize,
        PenalizeSoft,
        Reset,
    }

    #[derive(Clone, Copy, PartialEq, Eq, Debug)]
    pub enum Budget {
        SpendAttempt,
        SpendProbe,
    }

    #[derive(Clone, Copy, Debug)]
    pub struct Row {
        pub effect: Effect,
        pub status: StatusPolicy,
        pub code: &'static str,
        pub circuit: Circuit,
        pub budget: Budget,
    }

    pub const TABLE: [Row; Fact::COUNT] = [
        // auth rejected rotates the key on the same provider; it does not fail over
        Row { effect: Effect::RotateKey, status: StatusPolicy::Fixed(401), code: "key.auth_rejected", circuit: Circuit::Penalize, budget: Budget::SpendAttempt },
        // rate limited rotates the key and applies a soft penalty
        Row { effect: Effect::RotateKey, status: StatusPolicy::Fixed(429), code: "key.rate_limited", circuit: Circuit::PenalizeSoft, budget: Budget::SpendAttempt },
        // server error and transport fail over to the next candidate, hard penalty
        Row { effect: Effect::NextCandidate, status: StatusPolicy::Fixed(502), code: "upstream.server_error", circuit: Circuit::Penalize, budget: Budget::SpendAttempt },
        Row { effect: Effect::NextCandidate, status: StatusPolicy::Fixed(504), code: "upstream.transport", circuit: Circuit::Penalize, budget: Budget::SpendAttempt },
        // a payload refusal is a verdict on the payload, not an outage: no penalty
        Row { effect: Effect::NextCandidate, status: StatusPolicy::Fixed(422), code: "request.payload_refused", circuit: Circuit::None, budget: Budget::SpendAttempt },
        // an upstream 4xx terminates and forwards the upstream's own status
        Row { effect: Effect::Terminate, status: StatusPolicy::FromUpstream, code: "upstream.client_error", circuit: Circuit::None, budget: Budget::SpendAttempt },
        // a key that cannot be used rotates without spending an attempt
        Row { effect: Effect::RotateKey, status: StatusPolicy::Fixed(409), code: "key.unusable", circuit: Circuit::None, budget: Budget::SpendProbe },
        // a committed response is final
        Row { effect: Effect::Committed, status: StatusPolicy::FromUpstream, code: "ok", circuit: Circuit::Reset, budget: Budget::SpendAttempt },
    ];

    pub fn row(fact: Fact) -> Row {
        TABLE[fact as usize]
    }

    /// The structural check: every fact kind has its row, and the table is exactly
    /// as long as the fact set.
    pub const fn complete() -> bool {
        TABLE.len() == Fact::COUNT
    }

    const _: () = assert!(TABLE.len() == Fact::COUNT);
    const _: () = assert!(Fact::Success as usize + 1 == Fact::COUNT);
}

// ---------------------------------------------------------------------------
// State per endpoint and per model, kept apart, with the transition log and the
// half-open probe that admits exactly one and discards a superseded result.
mod modelstate {
    use super::elig;

    #[derive(Clone, Copy, PartialEq, Eq, Debug)]
    pub enum State {
        Healthy,
        Degraded,
        Benched,
        Off,
    }

    #[derive(Clone, Debug)]
    pub struct Transition {
        pub at_ms: i64,
        pub from: State,
        pub to: State,
        pub reason: String,
    }

    #[derive(Clone, Debug)]
    pub struct ModelState {
        pub provider: String,
        pub model: String,
        pub state: State,
        pub last_change_ms: i64,
        pub last_error: String,
        pub consecutive_failures: u8,
        /// Append-only: what changed, when, and why.
        pub log: Vec<Transition>,
        /// The probe currently admitted, if any. One at a time, and its id is what
        /// decides whether a late result is still the current one.
        pub probe_in_flight: Option<u64>,
        pub probe_seq: u64,
    }

    impl ModelState {
        pub fn new(provider: &str, model: &str) -> Self {
            ModelState {
                provider: provider.to_string(),
                model: model.to_string(),
                state: State::Healthy,
                last_change_ms: 0,
                last_error: String::new(),
                consecutive_failures: 0,
                log: Vec::new(),
                probe_in_flight: None,
                probe_seq: 0,
            }
        }

        fn set(&mut self, to: State, why: &str, now_ms: i64) {
            if to != self.state {
                self.log.push(Transition {
                    at_ms: now_ms,
                    from: self.state,
                    to,
                    reason: why.to_string(),
                });
                self.state = to;
                self.last_change_ms = now_ms;
            }
        }

        /// Soft faults count half: soft-only failures open the breaker at twice the
        /// threshold. Three failures is the threshold, so six soft ones.
        pub fn fail(&mut self, soft: bool, now_ms: i64, why: &str) {
            self.last_error = why.to_string();
            self.consecutive_failures = self.consecutive_failures.saturating_add(if soft { 1 } else { 2 });
            if self.consecutive_failures >= 6 {
                self.set(State::Benched, why, now_ms);
            } else if self.consecutive_failures > 0 {
                self.set(State::Degraded, why, now_ms);
            }
        }

        pub fn succeed(&mut self, now_ms: i64) {
            self.consecutive_failures = 0;
            self.set(State::Healthy, "answered", now_ms);
        }

        /// Admits exactly one probe while benched, and returns its id.
        pub fn admit_probe(&mut self, now_ms: i64) -> Option<u64> {
            if self.state != State::Benched || self.probe_in_flight.is_some() {
                return None;
            }
            self.probe_seq += 1;
            self.probe_in_flight = Some(self.probe_seq);
            self.last_change_ms = now_ms;
            Some(self.probe_seq)
        }

        /// A result from a probe that is no longer current is discarded, not written.
        pub fn settle_probe(&mut self, probe: u64, ok: bool, now_ms: i64) -> bool {
            if self.probe_in_flight != Some(probe) {
                return false;
            }
            self.probe_in_flight = None;
            if ok {
                self.succeed(now_ms);
            } else {
                // A failed half-open probe re-opens immediately.
                self.consecutive_failures = 6;
                self.set(State::Benched, "probe failed", now_ms);
            }
            true
        }

        /// What the row's mark reads, from this state rather than from a key alone.
        pub fn avail(&self) -> elig::Avail {
            match self.state {
                State::Healthy => elig::Avail::Ready,
                State::Degraded => elig::Avail::Cooling,
                State::Benched => elig::Avail::Exhausted,
                State::Off => elig::Avail::NeedsKey,
            }
        }
    }
}

// ---------------------------------------------------------------------------
// A key is a series with versions, and each version names the destination it may
// be sent to. A base_url that changed makes the authorised destination stale and
// the key unusable until it is authorised again.
mod keyseries {
    #[derive(Clone, Debug)]
    pub struct Destination {
        pub host_pattern: String,
        pub path_prefix: String,
        /// Bumped whenever the provider's address changes.
        pub version: u32,
    }

    #[derive(Clone, Debug)]
    pub struct Version {
        pub version: u32,
        pub created_ms: i64,
        pub expires_ms: Option<i64>,
        /// The destination this version was authorised for.
        pub destination: Destination,
    }

    #[derive(Clone, Debug)]
    pub struct Series {
        pub name: String,
        pub provider: String,
        pub current: u32,
        pub versions: Vec<Version>,
        /// Switched off by hand, or tripped by failures. They recover differently.
        pub off: Off,
        pub cooldown_until_ms: i64,
        pub cooldown_reason: String,
        pub next_probe_ms: i64,
    }

    #[derive(Clone, Copy, PartialEq, Eq, Debug)]
    pub enum Off {
        On,
        Manual,
        Tripped,
    }

    /// The refusal names the rule that failed, and never carries the value.
    #[derive(Clone, Debug, PartialEq, Eq)]
    pub struct Refusal {
        pub code: &'static str,
        pub rule: String,
    }

    impl Series {
        pub fn current_version(&self) -> Option<&Version> {
            self.versions.iter().find(|v| v.version == self.current)
        }

        /// Checked before the key is attached, against the resolved URL.
        pub fn allows(&self, url: &str, destination_version: u32) -> Result<(), Refusal> {
            let v = match self.current_version() {
                Some(v) => v,
                None => {
                    return Err(Refusal {
                        code: "key.no_version",
                        rule: "current version".into(),
                    })
                }
            };
            if v.destination.version != destination_version {
                return Err(Refusal {
                    code: "key.destination_stale",
                    rule: format!(
                        "authorised for destination v{}, provider now v{}",
                        v.destination.version, destination_version
                    ),
                });
            }
            let host_ok = url.contains(&v.destination.host_pattern);
            let path_ok = url.contains(&v.destination.path_prefix);
            if !host_ok || !path_ok {
                return Err(Refusal {
                    code: "key.destination_refused",
                    rule: format!(
                        "{} then {}",
                        v.destination.host_pattern, v.destination.path_prefix
                    ),
                });
            }
            Ok(())
        }
    }
}

// ---------------------------------------------------------------------------
// The failover trail: one row per request, with the decision, the selected
// model, the confidence, and every attempt with its verdict and reason.
mod trail {
    use super::elig;

    #[derive(Clone, Debug)]
    pub struct AttemptOutcome {
        pub model: String,
        pub verdict: &'static str,
        pub reason: String,
    }

    #[derive(Clone, Debug)]
    pub struct Row {
        pub request_id: String,
        pub decision: elig::DecisionKind,
        pub selected: Option<String>,
        pub confidence: f32,
        pub outcomes: Vec<AttemptOutcome>,
    }

    impl Row {
        pub fn healed(&self) -> bool {
            self.selected.is_some() && self.outcomes.len() > 1
        }

        /// One line per attempt, in the order they were tried.
        pub fn lines(&self) -> Vec<String> {
            self.outcomes
                .iter()
                .map(|o| format!("{} · {} · {}", o.model, o.verdict, o.reason))
                .collect()
        }
    }
}

fn now_ms() -> i64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_millis() as i64)
        .unwrap_or(0)
}

fn parse_providers(v: &serde_json::Value) -> Vec<Prov> {
    let arr = v
        .get("providers")
        .and_then(|x| x.as_array())
        .or_else(|| v.as_array())
        .cloned()
        .unwrap_or_default();
    arr.iter()
        .map(|p| Prov {
            id: p.get("id").and_then(|x| x.as_str()).unwrap_or("").to_string(),
            name: p.get("name").and_then(|x| x.as_str()).unwrap_or("").to_string(),
            key_url: p.get("key_url").and_then(|x| x.as_str()).unwrap_or("").to_string(),
            state: p.get("state").and_then(|x| x.as_str()).unwrap_or("").to_string(),
            state_alias: p
                .get("state_alias")
                .and_then(|x| x.as_str())
                .unwrap_or("")
                .to_string(),
            api_base: p.get("api_base").and_then(|x| x.as_str()).unwrap_or("").to_string(),
            key_state: p
                .get("key_state")
                .and_then(|x| x.get("state"))
                .and_then(|x| x.as_str())
                .unwrap_or("")
                .to_string(),
            last_checked: p
                .get("key_state")
                .and_then(|x| x.get("last_checked_at"))
                .and_then(|x| x.as_str())
                .unwrap_or("")
                .to_string(),
            latency_ms: p
                .get("key_state")
                .and_then(|x| x.get("latency_ms"))
                .and_then(|x| x.as_i64()),
            configured: p.get("configured").and_then(|x| x.as_bool()).unwrap_or(false),
            has_key: p.get("has_key").and_then(|x| x.as_bool()).unwrap_or(false),
            raw_error: p
                .get("key_state")
                .and_then(|x| x.get("last_error"))
                .map(|e| {
                    e.as_str()
                        .map(|t| t.to_string())
                        .unwrap_or_else(|| e.to_string())
                })
                .unwrap_or_default(),
            cooldown_until_ms: p
                .get("key_state")
                .and_then(|x| x.get("cooldown_until_ms"))
                .and_then(|x| x.as_i64())
                .unwrap_or(0),
            callable: p.get("callable").and_then(|x| x.as_bool()).unwrap_or(false),
        })
        .collect()
}



// ---------------------------------------------------------------------------
// One place where the shell's own state lives on disk. Nothing else in the app
// writes files: settings, window geometry and language come from here, and the
// platform's session.json is only ever read.
// ---------------------------------------------------------------------------
#[derive(Debug, Clone, serde::Serialize, serde::Deserialize)]
#[serde(default)]
struct Prefs {
    lang: String,
    width: f32,
    height: f32,
    x: f32,
    y: f32,
    tab: usize,
    // Provider defaults: what a chat or an arena slot is sent as when the person
    // has not named a model in the screen itself. Saved, so it survives a restart.
    provider: String,
    model: String,
    base_url: String,
    keyless: bool,
}

impl Default for Prefs {
    fn default() -> Self {
        Self {
            lang: String::from("ar"),
            // A modest window: chic, not a wall.
            width: 880.0,
            height: 560.0,
            x: 200.0,
            y: 120.0,
            tab: 0,
            provider: String::new(),
            model: String::new(),
            base_url: String::new(),
            keyless: false,
        }
    }
}

fn prefs_path() -> std::path::PathBuf {
    if let Ok(p) = std::env::var("PROTO_PREFS") {
        return p.into();
    }
    session_path().with_file_name("shell-prefs.json")
}

fn load_prefs() -> Prefs {
    load_prefs_reported().0
}

/// Reads the settings file and says what it found. A missing file, an unreadable
/// file and a broken file are three different things, and only the first one is
/// normal. A file that parses but carries a wrong type in one field keeps every
/// other field instead of throwing the lot away - that silent reset is what
/// emptied the provider and the base_url without a word.
fn load_prefs_reported() -> (Prefs, String, bool) {
    let path = prefs_path();
    let text = match std::fs::read_to_string(&path) {
        Ok(t) => t,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => {
            return (
                Prefs::default(),
                format!(
                    "مفيش ملف إعدادات لسه في {} — بنبدأ بالافتراضي.\nno settings file yet at {} — starting from defaults.",
                    path.display(),
                    path.display()
                ),
                false,
            )
        }
        Err(e) => {
            return (
                Prefs::default(),
                format!(
                    "ملف الإعدادات مش مقروء ({e}) — بنبدأ بالافتراضي.\nthe settings file could not be read ({e}) — starting from defaults."
                ),
                true,
            )
        }
    };
    let v: serde_json::Value = match serde_json::from_str(&text) {
        Ok(v) => v,
        Err(e) => {
            return (
                Prefs::default(),
                format!(
                    "ملف الإعدادات مكسور ({e}) — بنبدأ بالافتراضي، والملف زي ما هو ما اتغيّرش.\nthe settings file is broken ({e}) — starting from defaults; the file is left untouched."
                ),
                true,
            )
        }
    };
    let mut p = Prefs::default();
    let mut bad: Vec<String> = Vec::new();
    macro_rules! take {
        ($k:literal, $f:expr) => {
            if let Some(x) = v.get($k) {
                match serde_json::from_value(x.clone()) {
                    Ok(val) => $f = val,
                    Err(_) => bad.push(String::from($k)),
                }
            }
        };
    }
    take!("lang", p.lang);
    take!("width", p.width);
    take!("height", p.height);
    take!("x", p.x);
    take!("y", p.y);
    take!("tab", p.tab);
    take!("provider", p.provider);
    take!("model", p.model);
    take!("base_url", p.base_url);
    take!("keyless", p.keyless);
    if bad.is_empty() {
        (p, String::new(), false)
    } else {
        (
            p,
            format!(
                "الإعدادات دي مش مقروءة من {} وبقيت على الافتراضي: {}. باقي الإعدادات اتقرأ عادي.\nthese settings could not be read from {} and fell back to their defaults: {}. Everything else was read normally.",
                path.display(),
                bad.join(" · "),
                path.display(),
                bad.join(" · ")
            ),
            true,
        )
    }
}

fn save_prefs(p: &Prefs) {
    let path = prefs_path();
    if let Some(dir) = path.parent() {
        let _ = std::fs::create_dir_all(dir);
    }
    let tmp = path.with_extension("json.tmp");
    let body = serde_json::to_string_pretty(p).unwrap_or_default();
    if std::fs::write(&tmp, body).is_ok() {
        let _ = std::fs::rename(&tmp, &path);
    }
}

fn providers_blocking() -> Result<(Session, Vec<Prov>, String), String> {
    let s = load_session()?;
    let v = api(&s, "GET", "/providers", None)?;
    let list = parse_providers(&v);
    Ok((s.clone(), list, s.endpoint.clone()))
}

async fn do_providers() -> Result<(String, Vec<Prov>), String> {
    let join = tokio::task::spawn_blocking(|| {
        let s = load_session()?;
        let v = api(&s, "GET", "/providers", None)?;
        Ok::<(String, Vec<Prov>), String>((s.endpoint.clone(), parse_providers(&v)))
    })
    .await;
    match join {
        Ok(r) => r,
        Err(_) => Err("تعذّر تنفيذ الطلب".to_string()),
    }
}

async fn do_check(prov: String) -> (String, Result<serde_json::Value, String>) {
    let id = prov.clone();
    let out = tokio::task::spawn_blocking(move || {
        let s = load_session()?;
        api(&s, "POST", &format!("/providers/{}/check", prov), Some(serde_json::json!({})))
    })
    .await;
    let res = match out {
        Ok(r) => r,
        Err(e) => Err(e.to_string()),
    };
    (id, res)
}

async fn do_delete(prov: String) -> Result<String, String> {
    let id = prov.clone();
    tokio::task::spawn_blocking(move || {
        let s = load_session()?;
        let _ = api(&s, "POST", &format!("/providers/{}/delete", prov), Some(serde_json::json!({})))?;
        Ok::<String, String>(id)
    })
    .await
    .map_err(|e| e.to_string())?
}

async fn do_save(prov: String, key: String) -> Result<String, String> {
    let join = tokio::task::spawn_blocking(move || {
        let s = load_session()?;
        let v = api(
            &s,
            "POST",
            &format!("/providers/{}/key", prov),
            // The engine reads `api_key`; the contract's own name for the same field
            // is `key`. Send both, so a build that knows only one of the two still
            // stores the key instead of an empty string.
            Some(serde_json::json!({ "api_key": key, "key": key })),
        )?;
        let fp = v.get("fingerprint").and_then(|x| x.as_str()).unwrap_or("");
        let prot = v.get("protection").and_then(|x| x.as_str()).unwrap_or("");
        Ok::<String, String>(format!("{} · {}", fp, prot))
    })
    .await;
    match join {
        Ok(r) => r,
        Err(_) => Err("تعذّر تنفيذ الطلب".to_string()),
    }
}

fn sse_field<'v>(v: &'v serde_json::Value, keys: &[&str]) -> Option<&'v str> {
    keys.iter()
        .find_map(|k| v.get(*k).and_then(|x| x.as_str()))
}

async fn do_test(prov: String, base_url: String, model_id: String, keyless: bool) -> Result<String, String> {
    let join = tokio::task::spawn_blocking(move || {
        let s = load_session()?;
        let url = format!("{}/v1/chat", s.endpoint.trim_end_matches('/'));
        // The engine refuses a request that names only a provider: it will not pick a
        // model and spend a key nobody chose. A test needs the same {provider, model}
        // object a chat sends, taken from the saved provider defaults.
        let body = serde_json::json!({
            "model": {
                "provider": prov,
                "base_url": base_url,
                "model": model_id,
                "keyless": keyless
            },
            "messages": [{ "role": "user", "content": "Reply with one word: ready" }]
        });
        let started = std::time::Instant::now();
        let resp = ureq::request("POST", &url)
            .timeout(std::time::Duration::from_secs(120))
            .set("Authorization", &format!("Bearer {}", s.token))
            .set("Content-Type", "application/json")
            .set("Accept", "text/event-stream")
            .send_string(&body.to_string());
        let resp = match resp {
            Ok(r) => r,
            Err(ureq::Error::Status(_, r)) => {
                let text = r.into_string().unwrap_or_default();
                let m = serde_json::from_str::<serde_json::Value>(&text)
                    .ok()
                    .and_then(|v| {
                        v.pointer("/error/message")
                            .and_then(|x| x.as_str())
                            .map(|x| x.to_string())
                    })
                    .unwrap_or_else(|| "الطلب مرفوض من المنصة".to_string());
                return Err(m);
            }
            Err(_) => return Err("تعذّر الوصول للمنصة المحلية".to_string()),
        };
        use std::io::BufRead;
        let reader = std::io::BufReader::new(resp.into_reader());
        let mut reply = String::new();
        let mut tokens: Option<i64> = None;
        let mut last_event = String::new();
        for line in reader.lines() {
            let line = match line {
                Ok(l) => l,
                Err(_) => break,
            };
            // The engine may name the event on its own `event:` line with the
            // payload carrying no name at all. Remember that line and fall back
            // to it, so this reader works whichever framing arrives.
            if let Some(rest) = line.strip_prefix("event:") {
                last_event = rest.trim().to_string();
                continue;
            }
            let payload = match line.strip_prefix("data:") {
                Some(p) => p.trim(),
                None => continue,
            };
            if payload.is_empty() || payload == "[DONE]" {
                continue;
            }
            let v: serde_json::Value = match serde_json::from_str(payload) {
                Ok(v) => v,
                Err(_) => continue,
            };
            let kind = sse_field(&v, &["event", "type"])
                .or(if last_event.is_empty() { None } else { Some(last_event.as_str()) })
                .unwrap_or("");
            match kind {
                "delta" => {
                    if let Some(d) = sse_field(&v, &["text", "delta", "content"]) {
                        reply.push_str(d);
                    }
                }
                "error" => {
                    let m = sse_field(&v, &["message", "error"])
                        .unwrap_or("خطأ من المزوّد");
                    return Err(m.to_string());
                }
                "done" => {
                    if reply.is_empty() {
                        if let Some(t) = sse_field(&v, &["text", "content"]) {
                            reply.push_str(t);
                        }
                    }
                    tokens = v
                        .get("tokens")
                        .and_then(|x| x.as_i64())
                        .or_else(|| {
                            v.pointer("/usage/total_tokens")
                                .and_then(|x| x.as_i64())
                        })
                        .or(tokens);
                }
                _ => {}
            }
        }
        let ms = started.elapsed().as_millis();
        let tok = match tokens {
            Some(t) => format!("{} توكن", t),
            None => String::from("التوكنز غير مُبلَّغة"),
        };
        let shown: String = reply.trim().chars().take(240).collect();
        if shown.is_empty() {
            return Err("رد فارغ من المزوّد".to_string());
        }
        Ok(format!("{} · {} مللي · {}", shown, ms, tok))
    })
    .await;
    match join {
        Ok(r) => r,
        Err(_) => Err("تعذّر تنفيذ الطلب".to_string()),
    }
}


async fn do_chat(history: Vec<(bool, String)>, attachments: Vec<String>) -> Result<String, String> {
    let join = tokio::task::spawn_blocking(move || {
        let s = load_session()?;
        let mut msgs: Vec<serde_json::Value> = Vec::new();
        for (mine, text) in history.iter() {
            msgs.push(serde_json::json!({
                "role": if *mine { "user" } else { "assistant" },
                "content": text
            }));
        }
        let body = serde_json::json!({ "messages": msgs, "attachments": attachments });
        let url = format!("{}/v1/chat", s.endpoint.trim_end_matches('/'));
        let resp = ureq::request("POST", &url)
            .timeout(std::time::Duration::from_secs(120))
            .set("Authorization", &format!("Bearer {}", s.token))
            .set("Content-Type", "application/json")
            .set("Accept", "text/event-stream")
            .send_string(&body.to_string());
        let resp = match resp {
            Ok(r) => r,
            Err(ureq::Error::Status(_, r)) => {
                let text = r.into_string().unwrap_or_default();
                let m = serde_json::from_str::<serde_json::Value>(&text)
                    .ok()
                    .and_then(|v| {
                        v.pointer("/error/message")
                            .and_then(|x| x.as_str())
                            .map(|x| x.to_string())
                    })
                    .unwrap_or_else(|| "الطلب مرفوض من المنصة".to_string());
                return Err(m);
            }
            Err(_) => return Err("تعذّر الوصول للمنصة المحلية".to_string()),
        };
        use std::io::BufRead;
        let reader = std::io::BufReader::new(resp.into_reader());
        let mut reply = String::new();
        let mut last_event = String::new();
        for line in reader.lines() {
            let line = match line {
                Ok(l) => l,
                Err(_) => break,
            };
            // The engine may name the event on its own `event:` line with the
            // payload carrying no name at all. Remember that line and fall back
            // to it, so this reader works whichever framing arrives.
            if let Some(rest) = line.strip_prefix("event:") {
                last_event = rest.trim().to_string();
                continue;
            }
            let payload = match line.strip_prefix("data:") {
                Some(p) => p.trim(),
                None => continue,
            };
            if payload.is_empty() || payload == "[DONE]" {
                continue;
            }
            let v: serde_json::Value = match serde_json::from_str(payload) {
                Ok(v) => v,
                Err(_) => continue,
            };
            match sse_field(&v, &["event", "type"])
                .or(if last_event.is_empty() { None } else { Some(last_event.as_str()) })
                .unwrap_or("")
            {
                "delta" => {
                    if let Some(d) = sse_field(&v, &["text", "delta", "content"]) {
                        reply.push_str(d);
                    }
                }
                "error" => {
                    return Err(sse_field(&v, &["message", "error"])
                        .unwrap_or("خطأ من المزوّد")
                        .to_string())
                }
                "done" => {
                    if reply.is_empty() {
                        if let Some(t) = sse_field(&v, &["text", "content"]) {
                            reply.push_str(t);
                        }
                    }
                }
                _ => {}
            }
        }
        if reply.trim().is_empty() {
            return Err("رد فارغ".to_string());
        }
        Ok(reply)
    })
    .await;
    match join {
        Ok(r) => r,
        Err(_) => Err("تعذّر تنفيذ الطلب".to_string()),
    }
}

#[derive(Clone)]
struct Bubble {
    mine: bool,
    text: String,
    failed: bool,
    /// Files this message carried. They stay visible in the transcript after the
    /// send, so the staged list can be cleared without losing what was sent.
    files: Vec<String>,
    /// A reply that is still arriving. The bubble grows as the deltas land, so
    /// the words appear as they come instead of all at once at the end.
    streaming: bool,
}

// ---------------------------------------------------------------------------
// Attachments: the bytes, not a path. The platform's contract takes a list of
// items, each an image (data_b64 + mime) or text (inlined with its own name),
// and refuses any other kind by name. Nothing is guessed here: a drawing is
// sent as its own kind and the platform's refusal is what the person reads.
// ---------------------------------------------------------------------------
#[derive(Clone, PartialEq)]
enum AttKind {
    Image,
    Text,
    Other,
}

#[derive(Clone)]
struct Att {
    path: String,
    name: String,
    kind: AttKind,
    mime: String,
    ext: String,
    size: u64,
}

const MAX_ATT: usize = 10;
const MAX_ATT_BYTES: u64 = 8 * 1024 * 1024;

fn human_size(n: u64) -> String {
    if n >= 1024 * 1024 {
        format!("{:.1} MB", n as f64 / (1024.0 * 1024.0))
    } else if n >= 1024 {
        format!("{:.0} KB", n as f64 / 1024.0)
    } else {
        format!("{} B", n)
    }
}

fn image_ext(ext: &str) -> bool {
    matches!(ext, "png" | "jpg" | "jpeg" | "webp" | "gif" | "bmp" | "tif" | "tiff")
}

fn text_ext(ext: &str) -> bool {
    matches!(
        ext,
        "txt" | "md" | "csv" | "json" | "log" | "ini" | "yaml" | "yml" | "xml" | "html"
            | "css" | "js" | "ts" | "rs" | "py" | "sql" | "toml" | "sh" | "cfg"
    )
}

fn drawing_ext(ext: &str) -> bool {
    matches!(
        ext,
        "dwg" | "dxf" | "dwf" | "rvt" | "rfa" | "ifc" | "step" | "stp" | "iges" | "igs"
            | "pdf" | "nwc" | "skp"
    )
}

fn att_of(path: &str) -> Option<Att> {
    let p = std::path::Path::new(path);
    let meta = std::fs::metadata(p).ok()?;
    if !meta.is_file() {
        return None;
    }
    let name = p
        .file_name()
        .map(|x| x.to_string_lossy().to_string())
        .unwrap_or_else(|| path.to_string());
    let ext = p
        .extension()
        .map(|x| x.to_string_lossy().to_lowercase())
        .unwrap_or_default();
    let (kind, mime) = if image_ext(&ext) {
        let m = match ext.as_str() {
            "jpg" | "jpeg" => "image/jpeg",
            "webp" => "image/webp",
            "gif" => "image/gif",
            "bmp" => "image/bmp",
            "tif" | "tiff" => "image/tiff",
            _ => "image/png",
        };
        (AttKind::Image, m)
    } else if text_ext(&ext) {
        (AttKind::Text, "text/plain")
    } else {
        (AttKind::Other, "application/octet-stream")
    };
    Some(Att {
        path: path.to_string(),
        name,
        kind,
        mime: mime.to_string(),
        ext,
        size: meta.len(),
    })
}

/// Base64, standard alphabet with padding. Written here so the shell carries the
/// bytes without a new dependency for one encoding.
fn b64(data: &[u8]) -> String {
    const T: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::with_capacity((data.len() + 2) / 3 * 4);
    for chunk in data.chunks(3) {
        let b0 = chunk[0] as u32;
        let b1 = *chunk.get(1).unwrap_or(&0) as u32;
        let b2 = *chunk.get(2).unwrap_or(&0) as u32;
        let n = (b0 << 16) | (b1 << 8) | b2;
        out.push(T[(n >> 18) as usize & 63] as char);
        out.push(T[(n >> 12) as usize & 63] as char);
        out.push(if chunk.len() > 1 { T[(n >> 6) as usize & 63] as char } else { '=' });
        out.push(if chunk.len() > 2 { T[n as usize & 63] as char } else { '=' });
    }
    out
}

/// The contract's `attachments` array, built from the files themselves.
fn build_attachments(att: &[Att]) -> Result<Vec<serde_json::Value>, String> {
    if att.len() > MAX_ATT {
        return Err(format!("المرفقات {} — الحد {} ملف", att.len(), MAX_ATT));
    }
    let total: u64 = att.iter().map(|a| a.size).sum();
    if total > MAX_ATT_BYTES {
        return Err(format!(
            "المرفقات {} — الحد 8 ميجا. شيل واحد أو صغّر الملفات",
            human_size(total)
        ));
    }
    let mut out = Vec::new();
    for a in att.iter() {
        match a.kind {
            AttKind::Image => {
                let data = std::fs::read(&a.path).map_err(|e| format!("{}: {}", a.name, e))?;
                out.push(serde_json::json!({
                    "kind": "image", "name": a.name, "mime": a.mime, "data_b64": b64(&data)
                }));
            }
            AttKind::Text => {
                let data = std::fs::read(&a.path).map_err(|e| format!("{}: {}", a.name, e))?;
                let text = String::from_utf8_lossy(&data).to_string();
                out.push(serde_json::json!({"kind": "text", "name": a.name, "text": text}));
            }
            AttKind::Other => {
                // Its own kind, by its own extension. The platform decides, and its
                // refusal names the file. Deciding here instead would hide the answer.
                out.push(serde_json::json!({"kind": a.ext, "name": a.name}));
            }
        }
    }
    Ok(out)
}

/// A file picker that lives inside the window. There is no native dialog here on
/// purpose: a portal dialog under a bare X server is a screen nobody can photograph
/// or drive, and this shell has to be checkable.
#[derive(Clone)]
struct Picker {
    open: bool,
    dir: String,
    entries: Vec<(String, bool)>,
    err: Option<String>,
    filter: usize,
}

impl Default for Picker {
    fn default() -> Self {
        let home = home_dir();
        Self {
            open: false,
            dir: home,
            entries: Vec::new(),
            err: None,
            filter: 0,
        }
    }
}

fn picker_accepts(name: &str, filter: usize) -> bool {
    let ext = std::path::Path::new(name)
        .extension()
        .map(|x| x.to_string_lossy().to_lowercase())
        .unwrap_or_default();
    match filter {
        1 => image_ext(&ext),
        2 => text_ext(&ext),
        3 => drawing_ext(&ext),
        _ => image_ext(&ext) || text_ext(&ext) || drawing_ext(&ext) || !ext.is_empty(),
    }
}

impl Picker {
    fn read(&mut self) {
        let mut out: Vec<(String, bool)> = Vec::new();
        match std::fs::read_dir(&self.dir) {
            Ok(rd) => {
                for e in rd.flatten() {
                    let name = e.file_name().to_string_lossy().to_string();
                    if name.starts_with('.') {
                        continue;
                    }
                    let is_dir = e.path().is_dir();
                    if !is_dir && !picker_accepts(&name, self.filter) {
                        continue;
                    }
                    out.push((name, is_dir));
                }
                out.sort_by(|a, b| {
                    b.1.cmp(&a.1)
                        .then(a.0.to_lowercase().cmp(&b.0.to_lowercase()))
                });
                self.err = None;
            }
            Err(e) => self.err = Some(e.to_string()),
        }
        self.entries = out;
    }
}

/// One column of the arena: a model, and where the engine should send it.
#[derive(Clone, Default)]
struct ArenaSlot {
    provider: String,
    base_url: String,
    model: String,
}

/// The catalogue call, with a timeout long enough for several models to answer.
fn api_slow(
    sess: &Session,
    method: &str,
    path: &str,
    body: Option<serde_json::Value>,
    secs: u64,
) -> Result<serde_json::Value, String> {
    let url = format!("{}/v1{}", sess.endpoint.trim_end_matches('/'), path);
    let auth = format!("Bearer {}", sess.token);
    let req = ureq::request(method, &url)
        .timeout(std::time::Duration::from_secs(secs))
        .set("Authorization", &auth);
    let resp = match body {
        Some(b) => req
            .set("Content-Type", "application/json")
            .send_string(&b.to_string()),
        None => req.call(),
    };
    match resp {
        Ok(r) => {
            let text = r.into_string().map_err(|e| e.to_string())?;
            serde_json::from_str(&text).map_err(|_| "رد غير مفهوم من المنصة".to_string())
        }
        Err(ureq::Error::Status(code, r)) => {
            let text = r.into_string().unwrap_or_default();
            let m = serde_json::from_str::<serde_json::Value>(&text)
                .ok()
                .and_then(|v| {
                    v.pointer("/error/message")
                        .and_then(|x| x.as_str())
                        .map(|x| x.to_string())
                })
                .unwrap_or_else(|| format!("الطلب مرفوض ({})", code));
            Err(m)
        }
        Err(_) => Err("تعذّر الوصول للمنصة المحلية".to_string()),
    }
}

async fn do_arena(models: Vec<serde_json::Value>, request: String) -> Result<serde_json::Value, String> {
    let join = tokio::task::spawn_blocking(move || {
        let s = load_session()?;
        let body = serde_json::json!({
            "arena": true,
            "purpose": "arena",
            "models": models,
            "messages": [{ "role": "user", "content": request }]
        });
        let v = api_slow(&s, "POST", "/runs", Some(body), 300)?;
        // The engine answers `{ok, run: {run_id, models, ...}}`. The run id and the
        // per-model results live one level down, so the envelope is opened here and
        // every reader above sees the run itself.
        if let Some(run) = v.get("run") {
            if run.is_object() {
                return Ok(run.clone());
            }
        }
        Ok(v)
    })
    .await;
    match join {
        Ok(r) => r,
        Err(_) => Err("تعذّر تنفيذ الطلب".to_string()),
    }
}

/// /health sits at the root, not under /v1, and it is the only place the engine
/// says which key store directory it is really reading.
fn api_root(sess: &Session, path: &str) -> Result<serde_json::Value, String> {
    let url = format!("{}{}", sess.endpoint.trim_end_matches('/'), path);
    let resp = ureq::request("GET", &url)
        .timeout(std::time::Duration::from_secs(10))
        .set("Authorization", &format!("Bearer {}", sess.token))
        .call();
    match resp {
        Ok(r) => {
            let text = r.into_string().map_err(|e| e.to_string())?;
            serde_json::from_str(&text).map_err(|_| "رد غير مفهوم من المنصة".to_string())
        }
        Err(ureq::Error::Status(code, _)) => Err(format!("المنصة رفضت ({})", code)),
        Err(_) => Err("تعذّر الوصول للمنصة المحلية".to_string()),
    }
}

async fn do_settings() -> Result<serde_json::Value, String> {
    let join = tokio::task::spawn_blocking(|| {
        let s = load_session()?;
        let health = api_root(&s, "/health")?;
        let automation = api_slow(&s, "GET", "/settings/automation", None, 15)?;
        Ok::<serde_json::Value, String>(serde_json::json!({
            "health": health,
            "automation": automation.get("automation").cloned().unwrap_or(serde_json::Value::Null)
        }))
    })
    .await;
    match join {
        Ok(r) => r,
        Err(_) => Err("تعذّر تنفيذ الطلب".to_string()),
    }
}

async fn do_auto(on: bool) -> Result<serde_json::Value, String> {
    let join = tokio::task::spawn_blocking(move || {
        let s = load_session()?;
        let body = serde_json::json!({ "automatic": on });
        api_slow(&s, "POST", "/settings/automation", Some(body), 15)
    })
    .await;
    match join {
        Ok(r) => r,
        Err(_) => Err("تعذّر تنفيذ الطلب".to_string()),
    }
}

async fn do_logs(session_id: String) -> Result<serde_json::Value, String> {
    let join = tokio::task::spawn_blocking(move || {
        let s = load_session()?;
        let path = if session_id.is_empty() {
            String::from("/history")
        } else {
            format!("/history?session_id={}", session_id)
        };
        api_slow(&s, "GET", &path, None, 30)
    })
    .await;
    match join {
        Ok(r) => r,
        Err(_) => Err("تعذّر تنفيذ الطلب".to_string()),
    }
}

/// What a running reply has received so far. The reader thread appends, the UI
/// drains on the frame timer, so text appears while the request is still open.
#[derive(Default)]
struct Stream {
    open: bool,
    deltas: Vec<String>,
    done: bool,
    error: Option<String>,
    session_id: String,
    chars: usize,
    started: Option<std::time::Instant>,
    finished: Option<std::time::Instant>,
    /// When the last piece landed. A long gap between pieces is normal once the
    /// engine streams at the model's own pace, so the line reports the silence
    /// instead of looking stuck.
    last: Option<std::time::Instant>,
}

fn spawn_chat(stream: Arc<Mutex<Stream>>, sess: Session, body: serde_json::Value) {
    std::thread::spawn(move || {
        {
            let mut st = stream.lock().unwrap();
            st.open = true;
            st.done = false;
            st.error = None;
            st.deltas.clear();
            st.chars = 0;
            st.session_id.clear();
            st.finished = None;
            st.started = Some(std::time::Instant::now());
        }
        let url = format!("{}/v1/chat", sess.endpoint.trim_end_matches('/'));
        let resp = ureq::request("POST", &url)
            .timeout(std::time::Duration::from_secs(300))
            .set("Authorization", &format!("Bearer {}", sess.token))
            .set("Content-Type", "application/json")
            .set("Accept", "text/event-stream")
            .send_string(&body.to_string());
        let resp = match resp {
            Ok(r) => r,
            Err(ureq::Error::Status(status, r)) => {
                let text = r.into_string().unwrap_or_default();
                let parsed = serde_json::from_str::<serde_json::Value>(&text).ok();
                let raw = parsed
                    .as_ref()
                    .and_then(|v| {
                        v.pointer("/error/message")
                            .and_then(|m| m.as_str())
                            .map(|m| m.to_string())
                    })
                    .unwrap_or_else(|| format!("الطلب مرفوض ({})", status));
                let code = parsed
                    .as_ref()
                    .and_then(|v| v.pointer("/error/code").and_then(|m| m.as_str()))
                    .unwrap_or("")
                    .to_string();
                let configured = parsed
                    .as_ref()
                    .and_then(|v| v.get("configured"))
                    .and_then(|c| c.as_array())
                    .map(|a| a.len())
                    .unwrap_or(0);
                // A refused request is read, not guessed: the platform's own code
                // decides what the person is told.
                let msg = if code == "model_required" {
                    if configured == 0 {
                        String::from(
                            "المحرك رفض الطلب: مفيش مزوّد مهيّأ. سجّل مفتاح من تبويب المفاتيح، وبعدها اختار النموذج.",
                        )
                    } else {
                        format!("المحرك رفض الطلب: اختار نموذج. فيه {} مزوّد مهيّأ.", configured)
                    }
                } else {
                    raw.clone()
                };
                let mut st = stream.lock().unwrap();
                // The engine's own sentence, once. The shell's line is added only
                // when it says something the engine did not.
                st.error = Some(if msg == raw {
                    msg
                } else {
                    format!("{}\n{}", msg, raw)
                });
                st.done = true;
                st.finished = Some(std::time::Instant::now());
                return;
            }
            Err(e) => {
                let mut st = stream.lock().unwrap();
                st.error = Some(format!("تعذّر الوصول للمنصة المحلية ({})", e));
                st.done = true;
                st.finished = Some(std::time::Instant::now());
                return;
            }
        };
        // Two framings are read on purpose: the platform's own `event:` line and
        // the contract's `data: {"event":...}` shape. Whichever arrives, the
        // reply is the same reply.
        use std::io::BufRead;
        let reader = std::io::BufReader::new(resp.into_reader());
        let mut last_event = String::new();
        for line in reader.lines() {
            let line = match line {
                Ok(l) => l,
                Err(_) => break,
            };
            if let Some(rest) = line.strip_prefix("event:") {
                last_event = rest.trim().to_string();
                continue;
            }
            let payload = match line.strip_prefix("data:") {
                Some(p) => p.trim(),
                None => continue,
            };
            if payload.is_empty() || payload == "[DONE]" {
                continue;
            }
            let v: serde_json::Value = match serde_json::from_str(payload) {
                Ok(v) => v,
                Err(_) => continue,
            };
            let kind = sse_field(&v, &["event", "type"])
                .map(|s| s.to_string())
                .unwrap_or_else(|| last_event.clone());
            match kind.as_str() {
                "delta" | "question" => {
                    if let Some(d) = sse_field(&v, &["text", "delta", "content"]) {
                        let mut st = stream.lock().unwrap();
                        st.chars += d.chars().count();
                        st.last = Some(std::time::Instant::now());
                        st.deltas.push(d.to_string());
                    }
                }
                "error" => {
                    let m = sse_field(&v, &["message", "error"])
                        .unwrap_or("خطأ من المزوّد")
                        .to_string();
                    let mut st = stream.lock().unwrap();
                    st.error = Some(m);
                }
                "done" => {
                    let mut st = stream.lock().unwrap();
                    if let Some(sid) = sse_field(&v, &["session_id"]) {
                        st.session_id = sid.to_string();
                    }
                    if st.chars == 0 {
                        if let Some(t) = sse_field(&v, &["text", "content"]) {
                            st.chars += t.chars().count();
                            st.last = Some(std::time::Instant::now());
                            st.deltas.push(t.to_string());
                        }
                    }
                }
                _ => {}
            }
        }
        let mut st = stream.lock().unwrap();
        st.done = true;
        st.finished = Some(std::time::Instant::now());
    });
}


// ---------------------------------------------------------------------------
// The provider catalogue as delivered (446 rows, one per provider, nothing
// dropped). It is read from the bundled pack, never from a hand-written list,
// and every row carries its own state and, when dead, the reason in a sentence.
// ---------------------------------------------------------------------------
#[derive(Debug, Clone, serde::Deserialize)]
struct KeyLink {
    #[serde(default)]
    url: Option<String>,
    #[serde(default)]
    final_url: Option<String>,
    #[serde(default)]
    http_status: Option<serde_json::Value>,
    #[serde(default)]
    doc_confirmed: Option<bool>,
    /// Present only where the key page sits on the provider's platform domain
    /// rather than the exact domain the row lists. Shown, never dropped.
    #[serde(default)]
    domain_note: Option<String>,
    #[serde(default)]
    page_title: Option<String>,
    #[serde(default)]
    page_type: Option<String>,
    #[serde(default)]
    evidence_sentence: Option<String>,
    /// key_surface or one_step_short: what the link actually lands on.
    #[serde(default)]
    lands_on: Option<String>,
    #[serde(default)]
    route_probe: Option<RouteProbe>,
}

/// A route that answers today but is not a key page, with the date it was checked.
#[derive(Debug, Clone, serde::Deserialize)]
struct RouteProbe {
    #[serde(default)]
    url: Option<String>,
    #[serde(default)]
    date_checked: Option<String>,
    #[serde(default)]
    note: Option<String>,
}

/// The provider's own documentation about creating keys. Explicitly not a key
/// page: it never makes a row usable and never makes it selectable.
#[derive(Debug, Clone, serde::Deserialize)]
struct KeyDocs {
    #[serde(default)]
    url: Option<String>,
    #[serde(default)]
    page_title: Option<String>,
}

#[derive(Debug, Clone, serde::Deserialize)]
struct Cat {
    id: String,
    display_name: String,
    #[serde(default)]
    category: Option<String>,
    #[serde(default)]
    provider_site_url: Option<String>,
    link_state: String,
    #[serde(default)]
    link_state_label: Option<String>,
    /// Authoritative from rev 10 on: the link opens a verified key page.
    #[serde(default)]
    has_verified_key_page: Option<bool>,
    /// Deprecated alias, identical boolean, kept so an older pack still parses.
    #[serde(default)]
    usable_today: Option<bool>,
    #[serde(default)]
    not_usable_reason: Option<String>,
    #[serde(default)]
    key_link: Option<KeyLink>,
    #[serde(default)]
    key_docs: Option<KeyDocs>,
    #[serde(default)]
    route_probe: Option<RouteProbe>,
    #[serde(default)]
    evidence: Option<Evidence>,
    #[serde(default)]
    verification_tier: Option<i64>,
}

#[derive(Debug, Clone, serde::Deserialize)]
struct Evidence {
    #[serde(default)]
    documented: bool,
    #[serde(default)]
    adapter_support: Option<String>,
    #[serde(default)]
    live_tested: bool,
    #[serde(default)]
    live_tested_note: Option<String>,
}

impl Cat {
    /// Page evidence only: a verified key page. Never a claim that a call works.
    fn verified_page(&self) -> bool {
        self.has_verified_key_page
            .or(self.usable_today)
            .unwrap_or(false)
    }
}

/// The three states, in plain Egyptian Arabic. Nothing else may appear here.
fn link_state_ar(state: &str) -> &'static str {
    match state {
        "verified_key_link" => "لينك مفاتيح متأكد",
        "key_route_one_step_short" => "طريق حقيقي، ناقص خطوة للمفتاح",
        "homepage_only" => "الموقع الرسمي بس",
        "no_link" => "مفيش لينك",
        _ => "حالة غير معروفة",
    }
}

fn link_state_en(state: &str) -> &'static str {
    match state {
        "verified_key_link" => "verified key link",
        "key_route_one_step_short" => "real route, one step short of the key page",
        "homepage_only" => "homepage only",
        "no_link" => "no link",
        _ => "unknown state",
    }
}

fn state_ar(s: &str) -> String {
    match s {
        "verified" => "مُتحقَّق".to_string(),
        "gated" => "وراء تسجيل دخول".to_string(),
        "homepage_only" => "صفحة رسمية بس".to_string(),
        "" => "بلا حالة".to_string(),
        other => other.to_string(),
    }
}


// ---------------------------------------------------------------------------
// Windows compositing. The window is undecorated and transparent; these calls
// hand it to DWM as an acrylic surface so the desktop behind is blurred instead
// of covered. Win11 path: DWMWA_SYSTEMBACKDROP_TYPE = 3 (acrylic). Win10 path:
// SetWindowCompositionAttribute with ACCENT_ENABLE_ACRYLICBLURBEHIND. Both are
// made unconditionally; the one the OS does not know is ignored by it.
// ---------------------------------------------------------------------------
#[cfg(windows)]
mod dwm {
    use core::ffi::c_void;
    #[repr(C)]
    pub struct Margins {
        pub l: i32,
        pub r: i32,
        pub t: i32,
        pub b: i32,
    }
    #[repr(C)]
    pub struct AccentPolicy {
        pub state: u32,
        pub flags: u32,
        pub color: u32,
        pub animation: u32,
    }
    #[repr(C)]
    pub struct WindowCompositionAttribData {
        pub attr: u32,
        pub data: *mut c_void,
        pub size: usize,
    }
    #[link(name = "dwmapi")]
    extern "system" {
        pub fn DwmSetWindowAttribute(
            hwnd: isize,
            attr: u32,
            pv: *const c_void,
            cb: u32,
        ) -> i32;
        pub fn DwmExtendFrameIntoClientArea(hwnd: isize, margins: *const Margins) -> i32;
    }
    #[link(name = "kernel32")]
    extern "system" {
        pub fn GetModuleHandleA(name: *const u8) -> *mut c_void;
        pub fn GetProcAddress(module: *mut c_void, name: *const u8) -> *mut c_void;
    }

    /// SetWindowCompositionAttribute is not in the Windows SDK's user32.lib, only in
    /// mingw's import library: linking it directly builds under mingw and fails under
    /// MSVC. It is resolved at run time instead, and if it is not there the painted
    /// tint is what the window keeps.
    pub type Swca = unsafe extern "system" fn(isize, *mut WindowCompositionAttribData) -> i32;

    pub fn set_window_composition_attribute() -> Option<Swca> {
        static RESOLVED: std::sync::OnceLock<Option<Swca>> = std::sync::OnceLock::new();
        *RESOLVED.get_or_init(|| unsafe {
            let user32 = GetModuleHandleA(b"user32.dll\0".as_ptr());
            if user32.is_null() {
                eprintln!("continuum: user32.dll is not loaded; keeping the painted tint");
                return None;
            }
            let proc = GetProcAddress(user32, b"SetWindowCompositionAttribute\0".as_ptr());
            if proc.is_null() {
                eprintln!(
                    "continuum: SetWindowCompositionAttribute is not exported here; keeping the painted tint"
                );
                return None;
            }
            Some(std::mem::transmute::<*mut c_void, Swca>(proc))
        })
    }
}

/// Apply the acrylic backdrop. Called once the window exists and again after a
/// resize or maximise, because DWM resets the frame extent on those.
#[cfg(windows)]
fn apply_backdrop(hwnd: isize) {
    if hwnd == 0 {
        return;
    }
    unsafe {
        let one: i32 = 1;
        // Immersive dark mode, so DWM draws the light border dark.
        dwm::DwmSetWindowAttribute(hwnd, 20, &one as *const i32 as *const _, 4);
        // Win11: rounded corners.
        let round: i32 = 2;
        dwm::DwmSetWindowAttribute(hwnd, 33, &round as *const i32 as *const _, 4);
        // Caption text and border colours, so the native caption matches the
        // glass instead of being painted over. 0x00BBGGRR.
        let text: u32 = 0x00F2_EDE6;
        dwm::DwmSetWindowAttribute(hwnd, 36, &text as *const u32 as *const _, 4);
        let border: u32 = 0x0020_1814;
        dwm::DwmSetWindowAttribute(hwnd, 34, &border as *const u32 as *const _, 4);
        // Let DWM composite the whole client area, not just the frame.
        let m = dwm::Margins { l: -1, r: -1, t: -1, b: -1 };
        dwm::DwmExtendFrameIntoClientArea(hwnd, &m);
        // Win11 22H2+: 3 = acrylic (transient), 2 = mica.
        let backdrop: i32 = 3;
        dwm::DwmSetWindowAttribute(hwnd, 38, &backdrop as *const i32 as *const _, 4);
        // Win10 1803+: acrylic blur behind. Colour is AABBGGRR; keep it light so
        // the tint in the UI is what darkens the surface, not this.
        let mut policy = dwm::AccentPolicy {
            state: 4,
            flags: 2,
            color: 0x40_14_10_0C,
            animation: 0,
        };
        let mut data = dwm::WindowCompositionAttribData {
            attr: 19,
            data: &mut policy as *mut _ as *mut core::ffi::c_void,
            size: std::mem::size_of::<dwm::AccentPolicy>(),
        };
        if let Some(swca) = dwm::set_window_composition_attribute() {
            swca(hwnd, &mut data);
        }
    }
}

#[cfg(not(windows))]
fn apply_backdrop(_hwnd: isize) {}

fn app_icon() -> iced::window::Icon {
    // The user's own program icon (app-icon-256.png), 256x256 RGBA, unmodified.
    iced::window::icon::from_rgba(include_bytes!("../icon256.rgba").to_vec(), 256, 256)
        .expect("icon")
}

fn dark_theme(_app: &App) -> Theme {
    Theme::Dark
}

fn main() -> iced::Result {
    iced::application(App::default, App::update, App::view)
        .title("Continuum")
        .font(include_bytes!("../NotoSansArabic-Regular.ttf").as_slice())
        .font(include_bytes!("../DejaVuSans.ttf").as_slice())
        .theme(dark_theme)
        .subscription(App::subscription)
        .window({
            let p = load_prefs();
            iced::window::Settings {
            size: iced::Size::new(p.width, p.height),
            position: iced::window::Position::Specific(iced::Point::new(p.x, p.y)),
            min_size: Some(iced::Size::new(680.0, 460.0)),
            icon: Some(app_icon()),
            // The window itself paints no opaque fill: on Windows this is the
            // window a DWM acrylic/mica backdrop is applied to. PROTO_OPAQUE=1
            // forces an opaque surface for stills, because this sandbox has no
            // compositor and a transparent window presents nothing here.
            transparent: std::env::var("PROTO_OPAQUE").is_err(),
            // Full bleed: the page owns the window. No native caption - the app
            // draws its own minimise, maximise and close in the header - and the
            // DWM calls in apply_backdrop extend the frame to all four edges.
            // `resizable` stays true, so Windows still gives the invisible resize
            // border on every edge.
            decorations: false,
            ..Default::default()
            }
        })
        .run()
}

struct App {
    tab: usize,
    sub: usize,
    note: String,
    path: String,
    projects: String,
    lang: String,
    dwg: String,
    command: String,
    chatbox: String,
    emit_test: bool,
    // Placeholders, emitted once through the same path as every other string.
    hints: [String; 8],
    // Motion state.
    fade: Anim,
    slide: Anim,
    panel: Anim,
    hover: Anim,
    press: Anim,
    focus: Anim,
    last_tick: Option<std::time::Instant>,
    frames: u32,
    frame_ms: f64,
    // Live platform state.
    sess: Option<Session>,
    platform_line: String,
    providers: Vec<Prov>,
    sel: Option<String>,
    keyin: String,
    keyline: String,
    testline: String,
    busy: bool,
    win: Option<iced::window::Id>,
    prefs: Prefs,
    search: String,
    msgs: Vec<Bubble>,
    att: Vec<Att>,
    attach_in: String,
    attach_err: String,
    chat_busy: bool,
    picker: Picker,
    /// Where the OS file dialog drops its answer. The dialog runs on its own
    /// thread, so the result comes back here and the frame timer collects it.
    native_pick: Arc<Mutex<Option<Option<String>>>>,
    /// The update check runs on its own thread too, and drops its answer here.
    update_rx: Arc<Mutex<Option<Result<UpdateInfo, String>>>>,
    /// Where the audio chooser drops its answer, and whether a transcription is
    /// running. Both are needed because a whisper run takes seconds, not frames.
    voice_pick: Arc<Mutex<Option<Option<String>>>>,
    voice_busy: bool,
    // Startup lines read from the launcher and engine logs, shown in Logs.
    startup: Vec<String>,
    hover_row: Option<usize>,
    key_draft: Option<(String, String)>,
    confirm_delete: Option<String>,
    // The one provider whose detail is open. Everything else is marks and names.
    open_row: Option<String>,
    // The add control's picker: the providers that hold no key yet.
    add_open: bool,
    // The picker's filter, typed by the person to narrow the rows.
    add_query: String,
    // Microphone: the stream lives on its own thread (a cpal Stream is not Send),
    // so the app holds only the stop switch and the slot the result lands in.
    panel_open: bool,
    panel_k: Anim,
    mic_on: bool,
    mic_started: Option<std::time::Instant>,
    mic_stop: Option<std::sync::mpsc::Sender<()>>,
    mic_done: std::sync::Arc<std::sync::Mutex<Option<Result<String, String>>>>,
    /// Bytes done / bytes expected for the model download, and its result.
    model_prog: Arc<Mutex<(u64, u64)>>,
    model_dl: Arc<Mutex<Option<Result<String, String>>>>,
    model_busy: bool,
    model_line: String,
    upd: UpdateState,
    stream: Arc<Mutex<Stream>>,
    session_id: String,
    dirty: bool,
    // Arena: the same request to 3 or 5 models, each answer in its own column.
    arena_count: usize,
    arena_slots: Vec<ArenaSlot>,
    arena_req: String,
    arena_busy: bool,
    arena_status: String,
    arena_run: Option<serde_json::Value>,
    // Logs: the engine's own collector, sessions and records.
    log_sessions: Vec<serde_json::Value>,
    log_records: Vec<serde_json::Value>,
    log_sel: String,
    log_busy: bool,
    log_line: String,
    // Settings: what the engine says about itself, read not guessed.
    // Where each scrolling region sits, and whether there is more of it. The
    // scrollbar is gone: a dot marks the position and lights under the pointer.
    scroll: Vec<(f32, bool)>,
    dot_hot: usize,
    health: Option<serde_json::Value>,
    automation: Option<serde_json::Value>,
    set_line: String,
    /// What reading the settings file produced: empty when it read cleanly.
    prefs_note: String,
    prefs_bad: bool,
}

impl Default for App {
    fn default() -> Self {
        let tab = std::env::var("PROTO_TAB").ok().and_then(|v| v.trim().parse().ok()).unwrap_or(0);
        let (sess, platform_line, providers) = match providers_blocking() {
            Ok((s, list, endpoint)) => {
                let callable = list.iter().filter(|p| p.callable).count();
                (
                    Some(s),
                    format!(
                        "المنصة: {} · {} مزوّد · {} قابل للاستدعاء بمفتاح",
                        endpoint,
                        list.len(),
                        callable
                    ),
                    list,
                )
            }
            Err(e) => (None, format!("المنصة غير متاحة: {}", e), Vec::new()),
        };
        // The arena's slots start from the saved provider default, numbered, so a
        // run is one click away instead of five fields of typing.
        let (p0, prefs_note, prefs_bad) = load_prefs_reported();
        if !prefs_note.is_empty() {
            eprintln!("settings: {}", prefs_note.replace('\n', " | "));
        }
        let arena_slots: Vec<ArenaSlot> = (0..5)
            .map(|i| ArenaSlot {
                provider: p0.provider.clone(),
                base_url: p0.base_url.clone(),
                model: if p0.model.is_empty() {
                    String::new()
                } else if i == 0 {
                    p0.model.clone()
                } else {
                    format!("{}-{}", p0.model, i + 1)
                },
            })
            .collect();
        Self {
            tab,
            sub: 0,
            note: String::new(),
            path: String::new(),
            projects: String::new(),
            lang: String::from("العربية"),
            dwg: String::new(),
            command: String::new(),
            chatbox: String::new(),
            emit_test: std::env::var("PROTO_EMIT_TEST").is_ok(),
            fade: Anim::at(1.0),
            slide: Anim::at(1.0),
            panel: Anim::at(1.0),
            hover: Anim::at(0.0),
            press: Anim::at(0.0),
            focus: Anim::at(0.0),
            last_tick: None,
            frames: 0,
            frame_ms: 0.0,
            sess,
            platform_line,
            providers,
            sel: None,
            keyin: String::new(),
            keyline: String::from("لا مفتاح محفوظ"),
            testline: String::new(),
            busy: false,
            win: None,
            prefs: p0.clone(),
            prefs_note,
            prefs_bad,
            search: String::new(),
            msgs: Vec::new(),
            att: Vec::new(),
            attach_in: String::new(),
            attach_err: String::new(),
            chat_busy: false,
            picker: Picker::default(),
            native_pick: Arc::new(Mutex::new(None)),
            update_rx: Arc::new(Mutex::new(None)),
            voice_pick: Arc::new(Mutex::new(None)),
            voice_busy: false,
            startup: Vec::new(),
            hover_row: None,
            key_draft: None,
            confirm_delete: None,
            open_row: None,
            add_open: false,
            add_query: String::new(),
            panel_open: false,
            panel_k: Anim::at(0.0),
            mic_on: false,
            mic_started: None,
            mic_stop: None,
            mic_done: std::sync::Arc::new(std::sync::Mutex::new(None)),
            model_prog: Arc::new(Mutex::new((0, 0))),
            model_dl: Arc::new(Mutex::new(None)),
            model_busy: false,
            model_line: String::new(),
            upd: UpdateState::Idle,
            stream: Arc::new(Mutex::new(Stream::default())),
            session_id: format!(
                "shell-{}",
                std::time::SystemTime::now()
                    .duration_since(std::time::UNIX_EPOCH)
                    .map(|d| d.as_millis())
                    .unwrap_or(0)
            ),
            dirty: false,
            arena_count: 3,
            arena_slots,
            arena_req: String::new(),
            arena_busy: false,
            arena_status: String::new(),
            arena_run: None,
            log_sessions: Vec::new(),
            log_records: Vec::new(),
            log_sel: String::new(),
            log_busy: false,
            log_line: String::new(),
            scroll: vec![(0.0, false); 12],
            dot_hot: usize::MAX,
            health: None,
            automation: None,
            set_line: String::new(),
            hints: [
                emit(&ltr("C:\\Projects\\plan.dwg")),
                emit("ارسم خط من 0,0 إلى 100,100"),
                emit("اكتب السؤال هنا"),
                emit("العربية"),
                emit(&ltr(if cfg!(windows) {
                    "C:\\Continuum\\secrets\\tokens.bin"
                } else {
                    "~/.local/share/continuum/secrets/tokens.bin"
                })),
                emit(&ltr(if cfg!(windows) {
                    "C:\\Continuum\\projects"
                } else {
                    "~/Continuum/projects"
                })),
                emit("ابحث بالاسم"),
                emit("مسار صورة أو رسم أو ملف"),
            ],
        }
    }
}

#[derive(Debug, Clone)]
enum Msg {
    Tick(std::time::Instant),
    PrimaryEnter,
    PrimaryExit,
    PrimaryPress(bool),
    FieldFocus(bool),
    Tab(usize),
    Sub(usize),
    Note(String),
    Path(String),
    Projects(String),
    Lang(String),
    Dwg(String),
    Command(String),
    Chat(String),
    Platform,
    Providers(Result<(String, Vec<Prov>), String>),
    Pick(String),
    // Opens one provider's key row from the settings page.
    OpenKey(String),
    // Which list row the pointer is over, so the row can answer the mouse.
    HoverRow(Option<usize>),
    // The key being typed into one provider's row on the settings page.
    KeyDraft(String, String),
    KeySaveFor(String),
    // Opens a provider's key page in the system browser.
    OpenUrl(String),
    // Delete a stored key. The first press asks, the second removes.
    KeyDeleteAsk(String),
    KeyDeleteCancel,
    KeyDelete(String),
    // Ask the engine to check this key for real.
    KeyVerify(String),
    ToggleRow(String),
    // The toolbar's add control, and the provider chosen from it.
    AddToggle,
    AddPick(String),
    AddQuery(String),
    AddClose,
    AddNoop,
    KeyChecked(String, Result<serde_json::Value, String>),
    KeyIn(String),
    SaveKey,
    KeySaved(Result<String, String>),
    KeyDeleted(Result<String, String>),
    TestCall,
    TestDone(Result<String, String>),
    Drag,
    Min,
    Max,
    WinReset,
    Close,
    Win(iced::window::Id, iced::window::Event),
    Hwnd(isize),
    Search(String),
    AttachIn(String),
    AddAttach,
    DropAttach(usize),
    PickerOpen,
    PickerGo(String),
    PickerUp,
    PickerClose,
    PickerFilter(usize),
    PickerPick(String),
    ModelProvider(String),
    ModelName(String),
    BaseUrl(String),
    KeylessToggle,
    Send,
    ArenaCount(usize),
    ArenaReq(String),
    ArenaModel(usize, String),
    ArenaProvider(usize, String),
    ArenaGo,
    ArenaDone(Result<serde_json::Value, String>),
    LogsLoad,
    LogsDone(Result<serde_json::Value, String>),
    LogOpen(String),
    SettingsLoad,
    SettingsDone(Result<serde_json::Value, String>),
    AutoSet(bool),
    Scrolled(usize, f32, bool),
    DotHover(usize, bool),
    AutoDone(Result<serde_json::Value, String>),
    NativePick(Option<String>),
    UpdateCheck,
    VoicePick,
    MicToggle,
    PanelToggle,
    Resize(iced::window::Direction),
    Key(iced::keyboard::Event),
    MicDone(Result<String, String>),
    VoiceDone(Result<String, String>),
    ModelGet(usize),
    ModelDone(Result<String, String>),
}

impl App {
    /// Frames are requested only while something is moving, so an idle window
    /// costs nothing.
    fn subscription(&self) -> Subscription<Msg> {
        let wins = iced::window::events().map(|(id, ev)| Msg::Win(id, ev));
        let keys = iced::keyboard::listen().map(Msg::Key);
        if self.fade.moving()
            || self.slide.moving()
            || self.panel.moving()
            || self.panel_k.moving()
            || self.hover.moving()
            || self.press.moving()
            || self.focus.moving()
            || self.chat_busy
            || self.arena_busy
            || matches!(self.upd, UpdateState::Checking)
            || self.voice_busy
            || self.model_busy
        {
            Subscription::batch(vec![
                keys,
                iced::time::every(std::time::Duration::from_millis(16)).map(Msg::Tick),
                wins,
            ])
        } else {
            wins
        }
    }

    fn update(&mut self, msg: Msg) -> Task<Msg> {
        match msg {
            Msg::Platform => {
                self.busy = true;
                self.platform_line = String::from("المنصة المحلية: أقرأ القائمة…");
                return Task::perform(do_providers(), Msg::Providers);
            }
            Msg::Providers(res) => {
                self.busy = false;
                match res {
                    Ok((endpoint, list)) => {
                        self.sess = load_session().ok();
                        let callable = list.iter().filter(|p| p.callable).count();
                        self.platform_line = format!(
                            "المنصة: {} · {} مزوّد · {} قابل للاستدعاء بمفتاح",
                            endpoint,
                            list.len(),
                            callable
                        );
                        self.providers = list;
                    }
                    Err(e) => {
                        self.sess = None;
                        self.platform_line = format!("المنصة غير متاحة: {}", e);
                        self.providers.clear();
                    }
                }
            }
            Msg::HoverRow(i) => {
                self.hover_row = i;
                if i.is_some() {
                    self.hover.v = 0.0;
                    self.hover.go(1.0);
                } else {
                    self.hover.go(0.0);
                }
            }
            Msg::KeyDraft(id, v) => self.key_draft = Some((id, v)),
            Msg::ToggleRow(id) => {
                self.open_row = if self.open_row.as_deref() == Some(id.as_str()) {
                    None
                } else {
                    Some(id)
                };
            }
            Msg::KeyVerify(id) => {
                return Task::perform(do_check(id), |(id, r)| Msg::KeyChecked(id, r));
            }
            Msg::KeyChecked(id, res) => match res {
                Ok(v) => {
                    if let Some(p) = self.providers.iter_mut().find(|p| p.id == id) {
                        if let Some(st) = v.get("key_state") {
                            p.key_state = st
                                .get("state")
                                .and_then(|x| x.as_str())
                                .unwrap_or("")
                                .to_string();
                            p.last_checked = st
                                .get("last_checked_at")
                                .and_then(|x| x.as_str())
                                .unwrap_or("")
                                .to_string();
                            p.latency_ms = st.get("latency_ms").and_then(|x| x.as_i64());
                            p.callable = p.key_state == "verified";
                        }
                    }
                }
                Err(e) => self.keyline = format!("ما اتفحصش: {}", e),
            },
            Msg::KeyDeleteAsk(id) => self.confirm_delete = Some(id),
            Msg::KeyDeleteCancel => self.confirm_delete = None,
            Msg::KeyDelete(id) => {
                self.confirm_delete = None;
                self.busy = true;
                self.keyline = String::from("أمسح المفتاح…");
                return Task::perform(do_delete(id), Msg::KeyDeleted);
            }
            Msg::KeyDeleted(res) => {
                self.busy = false;
                match res {
                    Ok(id) => {
                        if let Some(p) = self.providers.iter_mut().find(|p| p.id == id) {
                            p.has_key = false;
                            p.callable = false;
                            p.key_state = String::from("not_configured");
                        }
                        self.keyline = String::from("اتمسح");
                    }
                    Err(e) => self.keyline = format!("ما اتمسحش: {}", e),
                }
            }
            Msg::OpenUrl(u) => {
                open_url(&u);
            }
            Msg::KeySaveFor(id) => {
                let key = self
                    .key_draft
                    .take()
                    .filter(|(i, _)| *i == id)
                    .map(|(_, k)| k)
                    .unwrap_or_default();
                if key.trim().is_empty() {
                    return Task::none();
                }
                self.sel = Some(id.clone());
                self.busy = true;
                self.keyline = String::from("أحفظ المفتاح…");
                return Task::perform(do_save(id, key), Msg::KeySaved);
            }
            Msg::AddToggle => {
                self.add_open = !self.add_open;
                self.add_query.clear();
            }
            Msg::AddClose => self.add_open = false,
            Msg::AddNoop => {}
            Msg::AddQuery(v) => self.add_query = v,
            Msg::AddPick(id) => {
                self.open_row = Some(id);
                self.add_open = false;
            }
            Msg::OpenKey(id) => {
                self.sel = Some(id);
                self.tab = 1;
            }
            Msg::Pick(id) => {
                self.keyline = match self.providers.iter().find(|p| p.id == id) {
                    Some(p) if p.has_key => String::from("مفتاح محفوظ لهذا المزوّد، البصمة تحت."),
                    _ => String::from("لا مفتاح محفوظ لهذا المزوّد"),
                };
                self.testline.clear();
                self.sel = Some(id);
            }
            Msg::KeyIn(v) => self.keyin = v,
            Msg::SaveKey => {
                let key = std::mem::take(&mut self.keyin);
                match self.sel.clone() {
                    Some(id) if !key.trim().is_empty() => {
                        self.busy = true;
                        self.keyline = String::from("أحفظ المفتاح…");
                        return Task::perform(do_save(id, key), Msg::KeySaved);
                    }
                    Some(_) => {
                        self.keyline = String::from("أدخل المفتاح الأول")
                    }
                    None => self.keyline = String::from("اختر مزوّد الأول"),
                }
            }
            Msg::KeySaved(res) => {
                self.busy = false;
                match res {
                    Ok(info) => {
                        if let Some(id) = self.sel.clone() {
                            if let Some(p) = self.providers.iter_mut().find(|p| p.id == id) {
                                p.has_key = true;
                                // A saved key is unverified until a real call answers;
                                // the chip says exactly that rather than going blank.
                                p.key_state = String::from("stored_unverified");
                                p.callable = false;
                            }
                        }
                        self.keyline = format!("محفوظ · {}", info);
                    }
                    Err(e) => self.keyline = format!("لم يُحفظ: {}", e),
                }
            }
            Msg::TestCall => match self.sel.clone() {
                Some(id) if self.prefs.model.trim().is_empty() => {
                    self.testline = self
                        .t(
                            "اكتب اسم الموديل في افتراضيات المزوّد الأول — المحرك مش بيختار موديل بدالك.",
                            "type a model id in the provider defaults first - the engine will not pick one for you.",
                        )
                        .to_string();
                }
                Some(id) => {
                    self.busy = true;
                    self.testline = String::from("أستدعي المزوّد…");
                    return Task::perform(
                        do_test(
                            id,
                            self.prefs.base_url.clone(),
                            self.prefs.model.clone(),
                            self.prefs.keyless,
                        ),
                        Msg::TestDone,
                    );
                }
                None => self.testline = String::from("اختر مزوّد الأول"),
            },
            Msg::Drag => match self.win {
                Some(id) => return iced::window::drag(id),
                None => {}
            },
            Msg::Min => {
                if let Some(id) = self.win {
                    return iced::window::minimize(id, true);
                }
            }
            Msg::Max => {
                if let Some(id) = self.win {
                    return iced::window::toggle_maximize(id);
                }
            }
            Msg::WinReset => {
                // The window geometry is saved, so it has to be resettable from the
                // screen that shows it. Default size and the default corner.
                self.prefs.width = 880.0;
                self.prefs.height = 560.0;
                self.prefs.x = 200.0;
                self.prefs.y = 120.0;
                save_prefs(&self.prefs);
                if let Some(id) = self.win {
                    return iced::window::resize(id, iced::Size::new(880.0, 560.0));
                }
            }
            Msg::Close => {
                if let Some(id) = self.win {
                    return iced::window::close(id);
                }
            }
            Msg::Win(id, ev) => {
                if let iced::window::Event::Resized(size) = &ev {
                    self.prefs.width = size.width;
                    self.prefs.height = size.height;
                    save_prefs(&self.prefs);
                }
                match ev {
                iced::window::Event::Opened { .. } | iced::window::Event::Resized(_) => {
                    self.win = Some(id);
                    // The native handle, taken from the live window itself rather
                    // than from an id, so the DWM calls cannot target a wrong value.
                    return iced::window::run(id, |w| {
                        #[cfg(windows)]
                        {
                            use iced::window::raw_window_handle::{
                                HasWindowHandle, RawWindowHandle,
                            };
                            if let Ok(h) = w.window_handle() {
                                if let RawWindowHandle::Win32(x) = h.as_raw() {
                                    return x.hwnd.get();
                                }
                            }
                        }
                        let _ = w;
                        0isize
                    })
                    .map(Msg::Hwnd);
                }
                iced::window::Event::Moved(pt) => {
                    if (self.prefs.x - pt.x).abs() > 1.0 || (self.prefs.y - pt.y).abs() > 1.0 {
                        self.prefs.x = pt.x;
                        self.prefs.y = pt.y;
                        save_prefs(&self.prefs);
                    }
                }
                _ => {}
                }
            }
            Msg::Hwnd(h) => apply_backdrop(h),
            Msg::TestDone(res) => {
                self.busy = false;
                self.testline = match res {
                    Ok(t) => t,
                    Err(e) => format!("فشل الاتصال: {}", e),
                };
            }
            Msg::Tick(now) => {
                let dt = self
                    .last_tick
                    .map(|l| now.duration_since(l).as_secs_f32() * 1000.0)
                    .unwrap_or(16.7)
                    .clamp(0.0, 80.0);
                self.last_tick = Some(now);
                self.frames += 1;
                self.frame_ms += dt as f64;
                if self.frames % 20 == 0 {
                    eprintln!(
                        "tick avg {:.2} ms over {} frames (target 16.7)",
                        self.frame_ms / self.frames as f64,
                        self.frames
                    );
                }
                self.fade.step(dt, TAB_FADE_MS);
                self.slide.step(dt, TAB_SLIDE_MS);
                self.panel.step(dt, PANEL_MS);
                self.panel_k.step(dt, if self.panel_open { 260.0 } else { 200.0 });
                self.hover.step(dt, HOVER_MS);
                self.press.step(dt, PRESS_MS);
                self.focus.step(dt, FOCUS_MS);
                if self.chat_busy {
                    self.poll_stream();
                }
                let picked = self.native_pick.lock().unwrap().take();
                if let Some(p) = picked {
                    return Task::perform(async move { Msg::NativePick(p) }, |m| m);
                }
                if self.model_busy {
                    let (done, total) = *self.model_prog.lock().unwrap();
                    if total > 0 {
                        let pct = (done as f64 / total as f64 * 100.0).min(100.0);
                        self.model_line = format!(
                            "{} {:.0}%",
                            self.t("بنزّل الموديل…", "downloading the model…"),
                            pct
                        );
                    }
                }
                if let Some(r) = self.model_dl.lock().unwrap().take() {
                    return Task::perform(async move { Msg::ModelDone(r) }, |m| m);
                }
                let mic = self.mic_done.lock().unwrap().take();
                if let Some(r) = mic {
                    return Task::perform(async move { Msg::MicDone(r) }, |m| m);
                }
                let vp = self.voice_pick.lock().unwrap().take();
                if let Some(None) = vp {
                    self.voice_busy = false;
                    self.attach_err.clear();
                }
                if let Some(Some(path)) = vp {
                    self.voice_busy = true;
                    self.attach_err = self
                        .t("بفرّغ الصوت على الجهاز…", "transcribing on this machine…")
                        .to_string();
                    return Task::perform(
                        async move {
                            match tokio::task::spawn_blocking(move || transcribe(path)).await {
                                Ok(r) => r,
                                Err(e) => Err(format!("{e}")),
                            }
                        },
                        Msg::VoiceDone,
                    );
                }
                let upd = self.update_rx.lock().unwrap().take();
                if let Some(r) = upd {
                    self.upd = match r {
                        Ok(i) => UpdateState::Ready(i),
                        Err(e) => UpdateState::Failed(e),
                    };
                }
            }
            Msg::NativePick(path) => {
                match path {
                    Some(p) => self.add_att(p),
                    // The OS dialog was dismissed or could not open. Show the in-app
                    // list rather than leaving the person with a button that did nothing.
                    None => {
                        self.picker.open = true;
                        if self.picker.dir.is_empty()
                            || !std::path::Path::new(&self.picker.dir).is_dir()
                        {
                            self.picker.dir = home_dir();
                        }
                        self.picker.read();
                    }
                }
            }
            Msg::ModelGet(i) => {
                let choice = LADDER[i];
                self.model_busy = true;
                self.model_line = self
                    .t("بنزّل الموديل… 0%", "downloading the model… 0%")
                    .to_string();
                *self.model_prog.lock().unwrap() = (0, choice.bytes);
                let prog = self.model_prog.clone();
                let slot = self.model_dl.clone();
                std::thread::spawn(move || {
                    let r = download_model(&choice, &prog);
                    *slot.lock().unwrap() = Some(r);
                });
                return Task::none();
            }
            Msg::ModelDone(r) => {
                self.model_busy = false;
                match r {
                    Ok(path) => {
                        self.model_line = format!(
                            "{} {}",
                            self.t("الموديل نزل واتأكد بالهاش:", "model downloaded and hash-checked:"),
                            ltr(&path)
                        );
                    }
                    Err(e) => {
                        self.model_line = format!(
                            "{} {}",
                            self.t("النزول فشل:", "download failed:"),
                            ltr(&e)
                        );
                    }
                }
            }
            Msg::VoicePick => {
                if !model_state().0 {
                    self.testline = String::new();
                    self.attach_err = self
                        .t(
                            "مفيش موديل صوت متحمّل على الجهاز لسه، فمفيش تفريغ.",
                            "no voice model on this machine yet, so nothing to transcribe with.",
                        )
                        .to_string();
                    return Task::none();
                }
                // PROTO_VOICE_FILE is a test hook: it stands in for the OS chooser
                // so the transcription path can be exercised where no chooser exists.
                // Frames only run while something is moving, so the pick has to make
                // the app busy before the tick can collect it.
                self.voice_busy = true;
                self.attach_err = self
                    .t("بفرّغ الصوت على الجهاز…", "transcribing on this machine…")
                    .to_string();
                if let Ok(f) = std::env::var("PROTO_VOICE_FILE") {
                    *self.voice_pick.lock().unwrap() = Some(Some(f));
                    return Task::none();
                }
                let slot = self.voice_pick.clone();
                std::thread::spawn(move || {
                    let picked = rfd::FileDialog::new()
                        .add_filter("Audio", &["wav"])
                        .pick_file()
                        .map(|p| p.to_string_lossy().to_string());
                    *slot.lock().unwrap() = Some(picked);
                });
                return Task::none();
            }
            Msg::Resize(dir) => match self.win {
                Some(id) => return iced::window::drag_resize(id, dir),
                None => {}
            },
            Msg::PanelToggle => {
                self.panel_open = !self.panel_open;
                // 260 ms opening, 200 ms closing: the sheet's numbers, driven by the
                // same tick that moves every other animation in the app.
                self.panel_k.go(if self.panel_open { 1.0 } else { 0.0 });
            }
            Msg::Key(iced::keyboard::Event::KeyPressed {
                key: iced::keyboard::Key::Named(iced::keyboard::key::Named::Escape),
                ..
            }) => {
                if self.add_open {
                    self.add_open = false;
                } else if self.panel_open {
                    self.panel_open = false;
                }
            }
            Msg::Key(_) => {}
            Msg::MicToggle => {
                if self.mic_on {
                    // Second press stops it; the thread writes the WAV and puts the
                    // path in mic_done, which Tick picks up.
                    if let Some(tx) = self.mic_stop.take() {
                        let _ = tx.send(());
                    }
                    self.mic_on = false;
                    self.attach_err = self
                        .t("بجهّز الصوت اللي اتسجل…", "preparing the recording…")
                        .to_string();
                    return Task::none();
                }
                if !model_state().0 {
                    self.attach_err = self
                        .t(
                            "مفيش موديل صوت متحمّل على الجهاز لسه، فمفيش تفريغ.",
                            "no voice model on this machine yet, so nothing to transcribe with.",
                        )
                        .to_string();
                    return Task::none();
                }
                let (tx, rx) = std::sync::mpsc::channel::<()>();
                let slot = self.mic_done.clone();
                start_capture(rx, slot, 120);
                self.mic_stop = Some(tx);
                self.mic_on = true;
                self.mic_started = Some(std::time::Instant::now());
                self.attach_err = self
                    .t("بسجّل من الميكروفون… دوس تاني لما تخلص.", "recording from the microphone… press again to stop.")
                    .to_string();
            }
            Msg::MicDone(res) => {
                match res {
                    Ok(path) => {
                        self.voice_busy = true;
                        self.attach_err = self
                            .t("بفرّغ الصوت على الجهاز…", "transcribing on this machine…")
                            .to_string();
                        return Task::perform(
                            async move {
                                let p = path.clone();
                                let r = match tokio::task::spawn_blocking(move || transcribe(p)).await
                                {
                                    Ok(r) => r,
                                    Err(e) => Err(format!("{e}")),
                                };
                                // The recording is a temporary: the text is what stays.
                                let _ = std::fs::remove_file(&path);
                                r
                            },
                            Msg::VoiceDone,
                        );
                    }
                    Err(e) => {
                        self.attach_err = e;
                        self.mic_on = false;
                    }
                }
            }
            Msg::VoiceDone(res) => {
                self.voice_busy = false;
                match res {
                    Ok(text) => {
                        self.chatbox = text;
                        self.dirty = true;
                        self.attach_err.clear();
                    }
                    Err(e) => {
                        self.attach_err =
                            format!("{}: {}", self.t("التفريغ فشل", "transcription failed"), e)
                    }
                }
            }
            Msg::UpdateCheck => {
                self.upd = UpdateState::Checking;
                let slot = self.update_rx.clone();
                std::thread::spawn(move || {
                    let r = fetch_latest_commit();
                    *slot.lock().unwrap() = Some(r);
                });
                return Task::none();
            }
            Msg::PrimaryEnter => self.hover.go(1.0),
            Msg::PrimaryExit => self.hover.go(0.0),
            Msg::PrimaryPress(down) => {
                self.press.go(if down { 1.0 } else { 0.0 });
                self.hover.go(if down { 0.0 } else { 1.0 });
            }
            Msg::FieldFocus(on) => self.focus.go(if on { 1.0 } else { 0.0 }),
            Msg::Tab(i) => {
                self.tab = i;
                if i == 3 {
                    // Logs is where the startup chatter lives now that it has no window.
                    self.startup = read_startup_log();
                }
                self.sub = 0;
                self.fade.v = 0.0;
                self.fade.go(1.0);
                self.slide.v = 0.0;
                self.slide.go(1.0);
                self.panel.v = 0.0;
                self.panel.go(1.0);
            }
            Msg::Sub(i) => self.sub = i,
            Msg::Note(s) => self.note = s,
            Msg::Path(s) => self.path = s,
            Msg::Projects(s) => self.projects = s,
            Msg::Lang(s) => {
                self.lang = s.clone();
                self.prefs.lang = s;
                save_prefs(&self.prefs);
            }
            Msg::Search(q) => self.search = q,
            Msg::AttachIn(v) => self.attach_in = v,
            Msg::Chat(v) => {
                self.chatbox = v;
                self.dirty = true;
            }
            Msg::AddAttach => {
                let path = std::mem::take(&mut self.attach_in);
                let path = path.trim().to_string();
                if !path.is_empty() {
                    self.add_att(path);
                }
            }
            Msg::DropAttach(i) => {
                if i < self.att.len() {
                    self.att.remove(i);
                }
                self.attach_err.clear();
            }
            Msg::PickerOpen => {
                if native_dialog_available() {
                    let slot = self.native_pick.clone();
                    std::thread::spawn(move || {
                        let picked = rfd::FileDialog::new()
                            .add_filter("All files", &["*"])
                            .add_filter("Images", &["png", "jpg", "jpeg", "gif", "bmp", "webp"])
                            .add_filter("Documents", &["pdf", "txt", "md", "csv", "dwg", "dxf"])
                            .pick_file()
                            .map(|p| p.to_string_lossy().to_string());
                        *slot.lock().unwrap() = Some(picked);
                    });
                    return Task::none();
                }
                self.picker.open = true;
                if self.picker.dir.is_empty() || !std::path::Path::new(&self.picker.dir).is_dir() {
                    self.picker.dir = home_dir();
                }
                self.picker.read();
            }
            Msg::PickerClose => self.picker.open = false,
            Msg::PickerFilter(i) => {
                self.picker.filter = i;
                self.picker.read();
            }
            Msg::PickerGo(name) => {
                let next = std::path::Path::new(&self.picker.dir).join(&name);
                if next.is_dir() {
                    self.picker.dir = next.to_string_lossy().to_string();
                    self.picker.read();
                }
            }
            Msg::PickerUp => {
                let up = std::path::Path::new(&self.picker.dir)
                    .parent()
                    .map(|p| p.to_string_lossy().to_string());
                if let Some(p) = up {
                    self.picker.dir = p;
                    self.picker.read();
                }
            }
            Msg::PickerPick(name) => {
                let full = std::path::Path::new(&self.picker.dir).join(&name);
                let full = full.to_string_lossy().to_string();
                self.add_att(full);
                self.picker.open = false;
            }
            Msg::ModelProvider(id) => {
                self.prefs.provider = id.clone();
                // The base url comes from the engine's own row, not from a guess.
                if let Some(p) = self.providers.iter().find(|p| p.id == id) {
                    if !p.api_base.is_empty() {
                        self.prefs.base_url = p.api_base.clone();
                    }
                }
                save_prefs(&self.prefs);
            }
            Msg::ModelName(v) => {
                self.prefs.model = v;
                save_prefs(&self.prefs);
            }
            Msg::BaseUrl(v) => {
                // The address the provider is called at is saved, so it has to be
                // something the person can see and change, not only something the
                // engine filled in behind the screen.
                self.prefs.base_url = v;
                save_prefs(&self.prefs);
            }
            Msg::KeylessToggle => {
                self.prefs.keyless = !self.prefs.keyless;
                save_prefs(&self.prefs);
            }
            Msg::ArenaCount(n) => self.arena_count = n,
            Msg::ArenaReq(v) => self.arena_req = v,
            Msg::ArenaModel(i, v) => {
                if i < self.arena_slots.len() {
                    self.arena_slots[i].model = v;
                }
            }
            Msg::ArenaProvider(i, v) => {
                if i < self.arena_slots.len() {
                    self.arena_slots[i].provider = v;
                }
            }
            Msg::ArenaGo => {
                if self.arena_busy {
                    return Task::none();
                }
                let req = self.arena_req.trim().to_string();
                if req.is_empty() {
                    self.arena_status = self
                        .t("اكتب الطلب الأول", "write the request first")
                        .to_string();
                    return Task::none();
                }
                if self.arena_count != 3 && self.arena_count != 5 {
                    self.arena_status = self
                        .t("المحرك يقبل 3 أو 5 بس", "the engine takes 3 or 5 only")
                        .to_string();
                    return Task::none();
                }
                let mut models = Vec::new();
                for i in 0..self.arena_count {
                    let sl = &self.arena_slots[i];
                    if sl.model.trim().is_empty() {
                        self.arena_status = format!("{} {}", self.t("نموذج فاضي في العمود", "empty model in column"), i + 1);
                        return Task::none();
                    }
                    models.push(serde_json::json!({
                        "name": sl.model,
                        "provider": if sl.provider.is_empty() { self.prefs.provider.clone() } else { sl.provider.clone() },
                        "base_url": if sl.base_url.is_empty() { self.prefs.base_url.clone() } else { sl.base_url.clone() },
                        "model": sl.model,
                        "keyless": self.prefs.keyless
                    }));
                }
                self.arena_busy = true;
                self.arena_run = None;
                self.arena_status = self
                    .t("بشغّل الجولة، كل نموذج بيسأل وبيتراجع…", "running: every model answers, then reviews…")
                    .to_string();
                return Task::perform(do_arena(models, req), Msg::ArenaDone);
            }
            Msg::ArenaDone(res) => {
                self.arena_busy = false;
                match res {
                    Ok(v) => {
                        let run_id = v
                            .get("run_id")
                            .and_then(|x| x.as_str())
                            .unwrap_or("")
                            .to_string();
                        let ok = v
                            .get("models")
                            .and_then(|x| x.as_array())
                            .map(|a| a.iter().filter(|m| m.get("error").map(|e| !e.is_null()).unwrap_or(false)).count())
                            .unwrap_or(0);
                        self.arena_status = format!(
                            "{} {} · {} {}",
                            self.t("الجولة اتسجلت:", "run recorded:"),
                            ltr(&run_id),
                            ok,
                            self.t("موديل فشل", "models failed")
                        );
                        self.arena_run = Some(v);
                    }
                    Err(e) => self.arena_status = format!("{}: {}", self.t("الجولة لم تتم", "the run did not happen"), e),
                }
            }
            Msg::LogsLoad => {
                self.log_busy = true;
                self.log_line = self.t("بقرأ سجل المحرك…", "reading the engine's log…").to_string();
                return Task::perform(do_logs(self.log_sel.clone()), Msg::LogsDone);
            }
            Msg::LogsDone(res) => {
                self.log_busy = false;
                match res {
                    Ok(v) => {
                        self.log_records = v
                            .get("records")
                            .and_then(|x| x.as_array())
                            .cloned()
                            .unwrap_or_default();
                        let sessions = v
                            .get("sessions")
                            .and_then(|x| x.as_array())
                            .cloned()
                            .unwrap_or_default();
                        if !sessions.is_empty() {
                            self.log_sessions = sessions;
                        }
                        self.log_line = format!(
                            "{} {} · {} {}",
                            self.t("سجلات:", "records:"),
                            self.log_records.len(),
                            self.t("جلسات:", "sessions:"),
                            self.log_sessions.len()
                        );
                    }
                    Err(e) => self.log_line = format!("{}: {}", self.t("السجل لم يُقرأ", "the log was not read"), e),
                }
            }
            Msg::SettingsLoad => {
                self.set_line = self.t("بقرأ إعدادات المحرك…", "reading the engine's settings…").to_string();
                return Task::perform(do_settings(), Msg::SettingsDone);
            }
            Msg::SettingsDone(res) => {
                match res {
                    Ok(v) => {
                        self.health = v.get("health").cloned();
                        self.automation = v.get("automation").cloned();
                        self.set_line = self.t("مقروء من المحرك الآن", "read from the engine just now").to_string();
                    }
                    Err(e) => self.set_line = format!("{}: {}", self.t("الإعدادات لم تُقرأ", "settings were not read"), e),
                }
            }
            Msg::Scrolled(id, frac, more) => {
                if let Some(slot) = self.scroll.get_mut(id) {
                    *slot = (frac, more);
                }
            }
            Msg::DotHover(id, on) => {
                self.dot_hot = if on { id } else { usize::MAX };
            }
            Msg::AutoSet(on) => {
                return Task::perform(do_auto(on), Msg::AutoDone);
            }
            Msg::AutoDone(res) => {
                match res {
                    Ok(v) => {
                        self.automation = v.get("automation").cloned();
                        self.set_line = self.t("الاتوماتيك اتغيّر في المحرك", "automation changed in the engine").to_string();
                    }
                    Err(e) => self.set_line = format!("{}: {}", self.t("لم يتغيّر", "not changed"), e),
                }
            }
            Msg::LogOpen(id) => {
                self.log_sel = id;
                self.log_busy = true;
                return Task::perform(do_logs(self.log_sel.clone()), Msg::LogsDone);
            }
            Msg::Send => {
                // Idempotent per keystroke, not per clock: a submit only acts on
                // text the user typed since the last send, so a second or held
                // Enter cannot queue the same message twice.
                if !self.dirty {
                    return Task::none();
                }
                let text = std::mem::take(&mut self.chatbox);
                let text = text.trim().to_string();
                if text.is_empty() || self.chat_busy {
                    return Task::none();
                }
                if self.prefs.provider.trim().is_empty() {
                    self.msgs.push(Bubble {
                        mine: false,
                        text: String::from(
                            "مفيش مزوّد افتراضي محفوظ. اختار مزوّد ونموذج من الإعدادات الأول.",
                        ),
                        failed: true,
                        streaming: false,
                        files: Vec::new(),
                    });
                    return Task::none();
                }
                let files = match build_attachments(&self.att) {
                    Ok(f) => f,
                    Err(e) => {
                        self.msgs.push(Bubble {
                            mine: false,
                            text: e,
                            failed: true,
                            streaming: false,
                            files: Vec::new(),
                        });
                        return Task::none();
                    }
                };
                self.dirty = false;
                let sent_names: Vec<String> = self.att.iter().map(|a| a.name.clone()).collect();
                self.msgs.push(Bubble {
                    mine: true,
                    text: text.clone(),
                    failed: false,
                    streaming: false,
                    files: sent_names,
                });
                // The answer's bubble is created empty and filled as it arrives.
                self.msgs.push(Bubble {
                    mine: false,
                    text: String::new(),
                    failed: false,
                    streaming: true,
                    files: Vec::new(),
                });
                let history: Vec<serde_json::Value> = self
                    .msgs
                    .iter()
                    .filter(|b| !b.failed && !(b.streaming && b.text.is_empty()))
                    .map(|b| {
                        serde_json::json!({
                            "role": if b.mine { "user" } else { "assistant" },
                            "content": b.text
                        })
                    })
                    .collect();
                let body = serde_json::json!({
                    "model": {
                        "provider": self.prefs.provider,
                        "base_url": self.prefs.base_url,
                        "model": self.prefs.model,
                        "keyless": self.prefs.keyless
                    },
                    "messages": history,
                    "attachments": files,
                    "session_id": self.session_id
                });
                self.chat_busy = true;
                self.attach_err.clear();
                match load_session() {
                    Ok(sess) => spawn_chat(self.stream.clone(), sess, body),
                    Err(e) => {
                        self.chat_busy = false;
                        if let Some(b) = self.msgs.last_mut() {
                            b.streaming = false;
                            b.text = e;
                            b.failed = true;
                        }
                    }
                }
            }
            Msg::Dwg(s) => self.dwg = s,
            Msg::Command(s) => self.command = s,
        }
        Task::none()
    }

    /// Take one file into the attachment list, or say why it was not taken.
    fn add_att(&mut self, path: String) {
        if self.att.len() >= MAX_ATT {
            self.attach_err = format!("الحد {} ملف — شيل واحد الأول", MAX_ATT);
            return;
        }
        match att_of(&path) {
            Some(a) => {
                if self.att.iter().any(|x| x.path == a.path) {
                    self.attach_err = format!("{} مرفق بالفعل", a.name);
                } else {
                    self.attach_err.clear();
                    self.att.push(a);
                }
            }
            None => self.attach_err = format!("مش قادر أقرأ الملف: {}", path),
        }
    }

    /// Move whatever the reader thread has received into the open bubble.
    fn poll_stream(&mut self) {
        let mut add = String::new();
        let mut done = false;
        let mut err: Option<String> = None;
        {
            let mut st = self.stream.lock().unwrap();
            for d in st.deltas.drain(..) {
                add.push_str(&d);
            }
            done = st.done;
            err = st.error.take();
        }
        if !add.is_empty() {
            if let Some(b) = self.msgs.last_mut() {
                if b.streaming {
                    b.text.push_str(&add);
                }
            }
        }
        if !done && err.is_none() {
            return;
        }
        self.chat_busy = false;
        if let Some(b) = self.msgs.last_mut() {
            if b.streaming {
                b.streaming = false;
                if let Some(e) = err.clone() {
                    b.failed = true;
                    if b.text.is_empty() {
                        b.text = e;
                    } else {
                        b.text.push_str(&format!("\n[{}]", e));
                    }
                } else if b.text.trim().is_empty() {
                    b.text = String::from("رد فارغ من المزوّد");
                    b.failed = true;
                }
            }
        }
        if err.is_none() {
            // A reply that landed takes its attachments with it. A failure keeps
            // them, so the next try is one keystroke away.
            self.att.clear();
        }
        self.stream.lock().unwrap().open = false;
    }

    fn tab_button<'a>(&'a self, label: &str, i: usize) -> Element<'a, Msg> {
        let on = self.tab == i;
        let b = if on {
            button(say_colored(label, 15.5, Color::WHITE))
                .padding([5, 14])
                .style(tab_pill)
        } else {
            button(say_colored(label, 15.0, DIM))
                .padding([5, 14])
                .style(ghost_glass)
        };
        b.on_press(Msg::Tab(i)).into()
    }

    fn sub_button<'a>(&'a self, label: &str, i: usize) -> Element<'a, Msg> {
        let on = self.sub == i;
        let t = say_colored(label, 13.5, if on { Color::WHITE } else { DIM });
        let b = button(t).padding([3, 8]);
        let b = if on { b.style(tab_pill) } else { b.style(ghost_glass) };
        b.on_press(Msg::Sub(i)).into()
    }

    fn input<'a>(&'a self, hint: usize, value: &'a str, on: fn(String) -> Msg, width: f32) -> Element<'a, Msg> {
        let h: &'a str = &self.hints[hint];
        let focus = self.focus.v;
        let field = text_input(h, value)
            .on_input(on)
            .style(move |t: &Theme, s: text_input::Status| field_anim(t, s, focus))
            .width(Length::Fixed(width));
        iced::widget::mouse_area(field)
            .on_press(Msg::FieldFocus(true))
            .on_release(Msg::FieldFocus(false))
            .into()
    }
    fn right<'a>(content: impl Into<Element<'a, Msg>>) -> Element<'a, Msg> {
        container(content)
            .width(Length::Fill)
            .align_x(Alignment::End)
            .into()
    }



    fn rtl(&self) -> bool {
        self.prefs.lang != "en"
    }

    fn align(&self) -> Alignment {
        if self.rtl() {
            Alignment::End
        } else {
            Alignment::Start
        }
    }

    /// One string, two languages. Every label the shell draws goes through this.
    fn t(&self, ar: &str, en: &str) -> String {
        if self.rtl() {
            ar.to_string()
        } else {
            en.to_string()
        }
    }

    fn side<'a>(&self, content: impl Into<Element<'a, Msg>>) -> Element<'a, Msg> {
        container(content)
            .width(Length::Fill)
            .align_x(self.align())
            .into()
    }

    /// Real vertical movement on hover and press, not just a colour change: the
    /// control rises 2px under the pointer and sinks 1px while held.
    fn lifted<'a>(&self, el: Element<'a, Msg>) -> Element<'a, Msg> {
        let up = ease(self.hover.v) * 2.0 - ease(self.press.v) * 1.0;
        let top = (3.0 - up).max(0.0);
        let bottom = up.max(0.0);
        column![
            Space::new().height(Length::Fixed(top)),
            el,
            Space::new().height(Length::Fixed(bottom))
        ]
        .align_x(self.align())
        .into()
    }

    fn matches(&self, c: &Cat) -> bool {
        let q = self.search.trim().to_lowercase();
        if q.is_empty() {
            return true;
        }
        c.display_name.to_lowercase().contains(&q)
            || c.id.to_lowercase().contains(&q)
            || c.category
                .as_deref()
                .unwrap_or("")
                .to_lowercase()
                .contains(&q)
    }

    /// The surface he named is the surface the key link opens, so the google row
    /// reads "Google AI Studio" with Gemini as its second line. Its id stays
    /// `google`; the data contract does not move.
    fn shown_name(&self, c: &Cat) -> (String, Option<String>) {
        if c.id == "google" {
            (String::from("Google AI Studio"), Some(String::from("Gemini")))
        } else {
            (c.display_name.clone(), None)
        }
    }

    fn plat(&self, id: &str) -> Option<&Prov> {
        self.providers.iter().find(|p| p.id == id)
    }

    fn sel_prov(&self) -> Option<&Prov> {
        let id = self.sel.as_ref()?;
        self.providers.iter().find(|p| &p.id == id)
    }

    fn cat_row<'a>(&'a self, c: &'a Cat) -> Element<'a, Msg> {
        let state_ok = c.link_state == "verified_key_link";
        let one_step = c.link_state == "key_route_one_step_short";
        let colour = if c.verified_page() {
            OK
        } else if one_step {
            WARN
        } else if state_ok {
            BLUE
        } else {
            DIM
        };
        let label = if self.rtl() {
            link_state_ar(&c.link_state)
        } else {
            link_state_en(&c.link_state)
        };
        let chip = container(say_colored(label, 11.0, colour))
            .padding([3, 9])
            .style(move |_t: &Theme| container::Style {
                background: Some(Background::Color(mix(colour, hex(0x17, 0x1A, 0x20), 0.20))),
                border: Border {
                    radius: 999.0.into(),
                    width: 1.0,
                    color: mix(colour, hex(0x17, 0x1A, 0x20), 0.62),
                },
                ..Default::default()
            });
        let platform_ok = self.plat(&c.id).map(|p| p.callable).unwrap_or(false);
        let picked = self.sel.as_deref() == Some(c.id.as_str());
        let pick = button(say_colored(
            &self.t("اختر", "Select"),
            11.0,
            if picked {
                Color::WHITE
            } else {
                Color::from_rgb(0.310, 0.612, 0.976)
            },
        ))
        .padding([2, 6])
        .style(if picked { tab_pill } else { ghost_glass });
        // A row can be selected when the engine knows the provider, because that is
        // what saving a key needs. It used to require the provider to be callable,
        // which required a key, so no row could ever be selected to receive its
        // first key. Callable still gates the test call, not the selection.
        // Select always works. Gating it on the engine knowing the provider meant that
        // when the platform's list and the catalogue disagreed - which is most rows -
        // the control did nothing at all. Saving still needs the engine row, and the
        // line under the row says so instead of the button being dead.
        let known = self.plat(&c.id).is_some();
        let pick = pick.on_press(Msg::Pick(c.id.clone()));
        let reason = match (&c.not_usable_reason, c.verified_page()) {
            (Some(r), false) => r.clone(),
            _ => {
                if c.verified_page() && !known {
                    self.t(
                        "متاح في الكتالوج، لكن المنصة مش عارفة تستقبل مفتاحه دلوقتي",
                        "usable in the catalogue, but the platform cannot take its key right now",
                    )
                } else {
                    String::new()
                }
            }
        };
        let link = c
            .key_link
            .as_ref()
            .and_then(|k| k.url.clone().or_else(|| k.final_url.clone()))
            .unwrap_or_default();
        let mut bits: Vec<Element<'a, Msg>> = Vec::new();
        bits.push(pick.into());
        bits.push(Space::new().width(8).into());
        bits.push(chip.into());
        bits.push(Space::new().width(8).into());
        let (shown, secondary) = self.shown_name(c);
        bits.push(say(&shown, 12.5).into());
        if let Some(sub) = secondary {
            bits.push(Space::new().width(6).into());
            bits.push(say_colored(&sub, 10.5, DIM).into());
        }
        if let Some(p) = self.plat(&c.id) {
            if p.has_key {
                bits.push(Space::new().width(8).into());
                bits.push(say_colored(&self.t("مفتاح محفوظ", "key stored"), 10.5, OK).into());
            }
        }
        if !link.is_empty() && c.verified_page() {
            bits.push(Space::new().width(8).into());
            bits.push(say_colored(&link, 10.5, hex(0x4F, 0x9C, 0xF9)).into());
        }
        let row1 = Row::with_children(bits)
            .spacing(0)
            .align_y(Alignment::Center);
        let mut lines: Vec<Element<'a, Msg>> = vec![row1.into()];
        if c.verified_page() {
            // Page evidence, not integration evidence. Said on the row itself.
            let tested = c.evidence.as_ref().map(|e| e.live_tested).unwrap_or(false);
            let note = if tested {
                self.t("اتجرّب نداء حقيقي", "a real call was tested")
            } else {
                self.t(
                    "الصفحة متأكدة، لكن النداء نفسه لسه ما اتجربش",
                    "page confirmed, the call itself has not been tested",
                )
            };
            lines.push(say_colored(&note, 10.5, if tested { OK } else { WARN }).into());
        }
        if let Some(note) = c.key_link.as_ref().and_then(|k| k.domain_note.clone()) {
            lines.push(say_colored(&note, 10.5, DIM).into());
        }
        // What was actually seen at the key link, in the pack's own words. A
        // gated login is shown as a gated login, never as a keys screen.
        if let Some(k) = c.key_link.as_ref() {
            if c.verified_page() || one_step {
                let title = k.page_title.clone().unwrap_or_default();
                let kind = k.page_type.clone().unwrap_or_default();
                if !title.is_empty() || !kind.is_empty() {
                    lines.push(say_colored(&format!("{} · {}", kind, title), 10.5, DIM).into());
                }
                if k.page_type.as_deref() == Some("key_page_gated") {
                    if let Some(ev) = &k.evidence_sentence {
                        let short: String = ev.chars().take(190).collect();
                        lines.push(say_colored(&short, 10.0, hex(0x7C, 0x86, 0x99)).into());
                    }
                }
            }
        }
        if !reason.is_empty() {
            lines.push(say_colored(&reason, 10.5, DIM).into());
        }
        // Documented key process, but no confirmed key page: one honest line of
        // context, and the row stays exactly as unusable as it was.
        if !c.verified_page() {
            if let Some(d) = &c.key_docs {
                let url = d.url.clone().unwrap_or_default();
                let line = if self.rtl() {
                    format!("فيه توثيق لإنشاء المفاتيح (مش صفحة مفاتيح متأكدة): {}", url)
                } else {
                    format!("documented key process, not a confirmed key page: {}", url)
                };
                lines.push(say_colored(&line, 10.5, hex(0x8A, 0x93, 0xA6)).into());
            }
        }
        let probe = c
            .route_probe
            .clone()
            .or_else(|| c.key_link.as_ref().and_then(|k| k.route_probe.clone()));
        if let Some(pr) = probe {
            let url = pr.url.clone().unwrap_or_default();
            let date = pr.date_checked.clone().unwrap_or_default();
            let note = pr.note.clone().unwrap_or_default();
            let head = if self.rtl() {
                format!("الطريق ده اتفحص \u{2066}{}\u{2069}: مش صفحة مفاتيح", date)
            } else {
                format!("route checked {}: not a key page", date)
            };
            lines.push(say_colored(&head, 10.5, WARN).into());
            if !url.is_empty() {
                lines.push(say_colored(&url, 10.0, hex(0x8A, 0x93, 0xA6)).into());
            }
            if !note.is_empty() {
                let short: String = note.chars().take(200).collect();
                lines.push(say_colored(&short, 10.0, hex(0x7C, 0x86, 0x99)).into());
            }
        }
        card_row(
            Column::with_children(lines)
                .spacing(3)
                .align_x(self.align()),
        )
    }



    fn bubble<'a>(&'a self, b: &'a Bubble) -> Element<'a, Msg> {
        let mine = b.mine;
        let colour = if b.failed {
            hex(0xF8, 0x71, 0x71)
        } else if mine {
            hex(0xE6, 0xEE, 0xFF)
        } else {
            hex(0xE7, 0xEA, 0xEF)
        };
        let fill = if mine {
            Color::from_rgba(0.231, 0.510, 0.965, 0.30)
        } else {
            Color::from_rgba(1.0, 1.0, 1.0, 0.07)
        };
        let shown = if b.streaming {
            format!("{}▍", b.text)
        } else {
            b.text.clone()
        };
        // The reply is markdown, so it is laid out as blocks rather than one
        // run of raw text. A user's own message is painted as typed.
        let mut inner: Vec<Element<'a, Msg>> = vec![if mine {
            say_colored(&shown, 12.5, colour).into()
        } else {
            self.md_view(shown.clone(), colour)
        }];
        if !b.files.is_empty() {
            inner.push(
                say_colored(
                    &format!("{} {}", self.t("مرفق:", "attached:"), ltr(&b.files.join("، "))),
                    10.0,
                    DIM,
                )
                .into(),
            );
        }
        let card = container(Column::with_children(inner).spacing(2).align_x(self.align()))
            .padding([8, 11])
            .max_width(520.0)
            .style(move |_t: &Theme| container::Style {
                background: Some(Background::Color(fill)),
                border: Border {
                    radius: 10.0.into(),
                    width: 1.0,
                    color: if mine {
                        Color::from_rgba(0.231, 0.510, 0.965, 0.45)
                    } else {
                        Color::from_rgba(1.0, 1.0, 1.0, 0.10)
                    },
                },
                ..Default::default()
            });
        // The user's own words sit on the reading side of the window, the
        // model's on the other, and that swaps with the language direction.
        let at_end = if self.rtl() { mine } else { !mine };
        container(card).width(Length::Fill).align_x(if at_end {
            Alignment::End
        } else {
            Alignment::Start
        }).into()
    }

    fn workspace_tab<'a>(&'a self) -> Vec<Element<'a, Msg>> {
        let mut items: Vec<Element<'a, Msg>> = Vec::new();


        // Transcript.
        let mut lines: Vec<Element<'a, Msg>> = Vec::new();
        for b in self.msgs.iter() {
            lines.push(self.bubble(b));
        }
        // Empty state: with no messages the surface says what it is for, once,
        // quietly, instead of being a blank rectangle.
        // Centred in the surface, not pinned under the band: this is the first thing
        // anyone sees when the app opens.
        let empty = self.msgs.is_empty();
        let lines_col = Column::with_children(lines)
            .spacing(7)
            .width(Length::Fill)
            .align_x(self.align());
        // The transcript is not a card: one surface, edge to edge, from the band to the
        // toolbar, with the 640 wide reading column centred inside it.
        let transcript_body: Element<'a, Msg> = if empty {
            container(say_colored(
                &self.t(
                    "اكتب رسالة، أو سجّل بصوتك، أو ارفق ملف من زر الإضافة",
                    "Type a message, record with the microphone, or attach a file with the plus button",
                ),
                13.0,
                DIM,
            ))
            .width(Length::Fill)
            .height(Length::Fill)
            .align_x(Alignment::Center)
            .align_y(Alignment::Center)
            .into()
        } else {
            self.scrolled_dot(0, lines_col.into())
        };
        items.push(
            container(
                container(transcript_body)
                    .width(Length::Fixed(640.0))
                    .height(Length::Fill)
                    .align_x(Alignment::Center),
            )
                .width(Length::Fill)
                .height(Length::Fill)
                .align_x(Alignment::Center)
                .padding([8, 10])
                .into(),
        );

        if !self.att.is_empty() {
            let mut cards: Vec<Element<'a, Msg>> = Vec::new();
            for (i, a) in self.att.iter().enumerate() {
                let thumb: Element<'a, Msg> = match a.kind {
                    AttKind::Image => {
                        // A plan drawing is thin coloured lines on a dark sheet, so a
                        // 36px crop of it reads as an empty box. The plate and Contain
                        // show the whole sheet instead.
                        container(
                            iced::widget::image(iced::widget::image::Handle::from_path(&a.path))
                                .width(32)
                                .height(32)
                                .content_fit(iced::ContentFit::Contain),
                        )
                        .padding(2)
                        .style(|_t: &Theme| container::Style {
                            background: Some(Background::Color(Color::from_rgba(0.85, 0.88, 0.95, 0.92))),
                            border: Border {
                                radius: 4.0.into(),
                                width: 1.0,
                                color: Color::from_rgba(1.0, 1.0, 1.0, 0.18),
                            },
                            ..Default::default()
                        })
                        .into()
                    }
                    _ => container(say_colored(&a.ext.to_uppercase(), 10.0, DIM))
                        .width(36)
                        .height(36)
                        .align_x(Alignment::Center)
                        .align_y(Alignment::Center)
                        .style(card_soft)
                        .into(),
                };
                cards.push(
                    container(
                        row![
                            button(say_colored("✕", 12.0, Color::WHITE))
                                .padding([2, 7])
                                .style(ghost_glass)
                                .on_press(Msg::DropAttach(i)),
                            Space::new().width(8),
                            column![
                                say(&a.name, 11.5),
                                say_colored(
                                    &format!("{} · {}", a.ext.to_uppercase(), human_size(a.size)),
                                    10.0,
                                    DIM
                                )
                            ]
                            .spacing(1)
                            .align_x(self.align()),
                            Space::new().width(8),
                            thumb,
                        ]
                        .align_y(Alignment::Center),
                    )
                    .width(Length::Shrink)
                    .padding([4, 8])
                    .style(card_soft)
                    .into(),
                );
            }
            items.push(self.side(
                Column::with_children(cards).spacing(3).align_x(self.align()),
            ));
        }
        if !self.attach_err.is_empty() {
            items.push(self.side(say_colored(&self.attach_err, 11.0, WARN)));
        }

        // Composer.
        let focus_k = self.focus.v;
        let lift_k = self.hover.v;
        let press_k = self.press.v;
        let composer_field = text_input("", &self.chatbox)
        .on_input(Msg::Chat)
        .on_submit(Msg::Send)
        .style(move |t: &Theme, st: text_input::Status| field_anim(t, st, focus_k))
        .width(Length::Fill);
        // No send button and no words: Enter sends, and the microphone takes the
        // place the send control used to hold.
        let _ = (lift_k, press_k);
        let mic_label = if self.mic_on {
            let secs = self.mic_started.map(|t| t.elapsed().as_secs()).unwrap_or(0);
            format!("● {}:{:02}", secs / 60, secs % 60)
        } else {
            String::from("◉")
        };
        let mic = button(say_colored(
            &mic_label,
            14.0,
            if self.mic_on { WARN } else { Color::WHITE },
        ))
        .padding([5, 10])
        .style(ghost_glass);
        let mic = if self.voice_busy { mic } else { mic.on_press(Msg::MicToggle) };
        // One composer, one box: the field, the send and the plus live inside the
        // same border, so it cannot read as two message boxes.
        items.push(self.side(
            container(
                row![
                    iced::widget::mouse_area(composer_field)
                        .on_press(Msg::FieldFocus(true))
                        .on_release(Msg::FieldFocus(false)),
                    Space::new().width(6),
                    mic,
                    Space::new().width(6),
                    button(say("+", 17.0))
                        .padding([4, 10])
                        .style(ghost_glass)
                        .on_press(Msg::PickerOpen)
                ]
                .align_y(Alignment::Center),
            )
            .padding([4, 6])
            .width(Length::Fill)
            .style(move |_t: &Theme| container::Style {
                background: Some(Background::Color(Color::from_rgba(1.0, 1.0, 1.0, 0.05))),
                border: Border {
                    radius: 10.0.into(),
                    width: 1.0,
                    color: Color::from_rgba(1.0, 1.0, 1.0, if focus_k > 0.5 { 0.28 } else { 0.12 }),
                },
                ..Default::default()
            }),
        ));
        if self.chat_busy {
            let (secs, chars, gap) = {
                let st = self.stream.lock().unwrap();
                let now = std::time::Instant::now();
                (
                    st.started.map(|t| now.duration_since(t).as_secs_f32()).unwrap_or(0.0),
                    st.chars,
                    st.last.map(|t| now.duration_since(t).as_secs_f32()),
                )
            };
            // The bar moves on time as well as on text. Once the engine streams
            // at the model's pace, a long wait with no deltas would otherwise
            // leave the bar frozen and read as a hang.
            let by_text = 0.10 + chars as f32 / 4000.0;
            let by_time = 0.10 + secs / 45.0;
            let val = by_text.max(by_time).min(0.94);
            let line: String = match (chars, gap) {
                (0, _) => format!(
                    "{} {}",
                    self.t(
                        "اتبعت، مستني أول حرف…",
                        "Sent, waiting for the first character…"
                    ),
                    ltr(&format!("{:.0}ث", secs))
                ),
                (_, Some(g)) if g >= 3.0 => format!(
                    "{} {}",
                    self.t(
                        "المزوّد ساكت شوية، لسه مستني…",
                        "quiet for a moment, still waiting…"
                    ),
                    ltr(&format!("{:.0}ث", g))
                ),
                _ => self.t("بيوصل دلوقتي", "arriving now").to_string(),
            };
            items.push(self.side(
                row![
                    progress_bar(0.0..=1.0, val)
                        .length(Length::Fixed(200.0))
                        .girth(5.0)
                        .style(progress_style),
                    Space::new().width(10),
                    say_colored(
                        &format!("{} {} ث · {} حرف", line, ltr(&format!("{:.1}", secs)), ltr(&chars.to_string())),
                        11.0,
                        DIM
                    ),
                ]
                .align_y(Alignment::Center),
            ));
        }
        items
    }

    fn keys_tab_live<'a>(&'a self) -> Vec<Element<'a, Msg>> {
        // The Keys page as the picture has it: a toolbar row with the counter, then one
        // card holding every provider, filling the column.
        let mut rows: Vec<Element<'a, Msg>> = Vec::new();
        let stored = self.providers.iter().filter(|p| p.has_key).count();
        // One add control, at the far end of the toolbar. It opens the providers
        // that hold no key yet, so it is never a button that does nothing.
        rows.push(self.side(
            row![
                say_colored(&self.t("المفاتيح", "Keys"), 15.0, Color::WHITE),
                Space::new().width(10),
                say_colored(
                    &format!("{}/{}", stored, key_rows().len()),
                    11.5,
                    Color::from_rgba(G_MUTED_FG, G_MUTED_FG, G_MUTED_FG, 0.9),
                ),
                Space::new().width(Length::Fill),
                button(say_colored(if self.add_open { "×" } else { "+" }, 15.0, Color::WHITE))
                    .padding([2, 12])
                    .style(if self.add_open { tab_pill } else { ghost_glass })
                    .on_press(Msg::AddToggle),
            ]
            .align_y(Alignment::Center),
        ));
        // The picker is a popover: it floats over the list, the list stays where it
        // was, and a press anywhere outside it or escape closes it.
        let mut picks: Vec<Element<'a, Msg>> = Vec::new();
        if self.add_open {
            let q = self.add_query.trim().to_lowercase();
            for r in key_rows() {
                let known = self
                    .providers
                    .iter()
                    .find(|p| same_provider(&p.id, &r.provider) || same_provider(&p.name, &r.provider));
                if known.map(|p| p.has_key).unwrap_or(false) {
                    continue;
                }
                if !q.is_empty() && !r.provider.to_lowercase().contains(&q) {
                    continue;
                }
                let id = known
                    .map(|p| p.id.clone())
                    .unwrap_or_else(|| r.provider.to_lowercase().replace(' ', "-"));
                // The same join rule the row itself uses, so the picker never offers a
                // provider that would refuse the moment it arrived.
                let callable = !r.base_url.trim().is_empty() && r.protocol != "other";
                let (mark, bg, col) = if callable {
                    ("+", Color::from_rgba(0.247, 0.698, 0.498, 0.22), OK)
                } else {
                    ("–", Color::from_rgba(0.45, 0.47, 0.52, 0.18), DIM)
                };
                let tile = container(say_colored(mark, 11.0, col))
                    .width(Length::Fixed(22.0))
                    .height(Length::Fixed(22.0))
                    .align_x(Alignment::Center)
                    .align_y(Alignment::Center)
                    .style(move |_t: &Theme| container::Style {
                        background: Some(Background::Color(bg)),
                        border: Border { radius: 11.0.into(), ..Default::default() },
                        ..Default::default()
                    });
                let mut cells: Vec<Element<'a, Msg>> = vec![tile.into(), Space::new().width(8).into()];
                cells.push(say_colored(&r.provider, 11.5, Color::WHITE).into());
                if !callable {
                    cells.push(Space::new().width(8).into());
                    cells.push(
                        say_colored(
                            &self.t("مش قابل للنداء", "cannot be called"),
                            9.5,
                            DIM,
                        )
                        .into(),
                    );
                }
                picks.push(
                    button(
                        Row::with_children(cells)
                            .align_y(Alignment::Center)
                            .width(Length::Fill),
                    )
                    .width(Length::Fill)
                    .padding([3, 6])
                    .style(ghost_glass)
                    .on_press(Msg::AddPick(id))
                    .into(),
                );
            }
        }

        let mut list: Vec<Element<'a, Msg>> = Vec::new();
        for (k, r) in key_rows().iter().enumerate() {
            // The engine's own row for this provider, if it has one.
            let known = self
                .providers
                .iter()
                .find(|p| same_provider(&p.id, &r.provider) || same_provider(&p.name, &r.provider));
            let id = known
                .map(|p| p.id.clone())
                .unwrap_or_else(|| r.provider.to_lowercase().replace(' ', "-"));
            let has_key = known.map(|p| p.has_key).unwrap_or(false);
            let initial: String = r.provider.chars().take(1).collect();
            let state_now = known.map(|p| p.key_state.as_str()).unwrap_or("");
            // Three facts on the tile and no sentence anywhere: what the route costs
            // (the fill), and what has been measured about the key (the mark).
            // free teal, unknown neutral, paid grey. Unknown is never drawn as free.
            let tint = match r.route_cost.as_str() {
                "free" => Color::from_rgba(0.247, 0.698, 0.498, 0.20),
                "paid" => Color::from_rgba(0.45, 0.47, 0.52, 0.16),
                _ => Color::from_rgba(0.55, 0.58, 0.64, 0.14),
            };
            // What the tile shows is the verdict of the one eligibility function,
            // not a second opinion about the same facts.
            let ks = elig::KeyState::parse(state_now, has_key);
            // The join rule: base_url + endpoint_template, always. A row with an empty
            // base URL is not callable however its protocol is labelled.
            let callable_here = !r.base_url.trim().is_empty()
                && r.protocol != "other"
                && known.map(|p| p.callable).unwrap_or(true);
            let verdict = elig::can_serve(
                ks,
                has_key,
                callable_here,
                known.map(|p| p.cooldown_until_ms).unwrap_or(0),
                now_ms(),
            );
            let verdict_detail = elig::answer(
                ks,
                has_key,
                callable_here,
                known.map(|p| p.cooldown_until_ms).unwrap_or(0),
                now_ms(),
                &r.provider,
                &r.provider,
                "",
            );
            let (tile_bg, mark, mark_col) = match verdict {
                Ok(()) if ks == elig::KeyState::Healthy => {
                    (with_alpha(MEAN_OK, 0.30), "✓".to_string(), MEAN_OK)
                }
                Ok(()) => (tint, initial, Color::WHITE),
                Err(elig::Refusal::Invalid) => (
                    with_alpha(MEAN_BLOCKED, 0.26),
                    "✕".to_string(),
                    MEAN_BLOCKED,
                ),
                Err(elig::Refusal::Cooling) => (
                    with_alpha(MEAN_BLOCKED, 0.22),
                    "!".to_string(),
                    MEAN_BLOCKED,
                ),
                Err(elig::Refusal::NotCallable) => (
                    with_alpha(MEAN_BLOCKED, 0.14),
                    "–".to_string(),
                    MEAN_BLOCKED,
                ),
                // Unconfirmed is a real route that was not independently fetched: a
                // dot, not an error and not a blank.
                Err(_) if r.verification == "unconfirmed" => (tint, "•".to_string(), DIM),
                Err(_) => (tint, initial, Color::WHITE),
            };
            let draft = match &self.key_draft {
                Some((i, v)) if *i == id => v.clone(),
                _ => String::new(),
            };
            let placeholder = if has_key {
                self.t("مفتاح محفوظ", "key saved")
            } else {
                self.t("ألصق المفتاح", "paste the key")
            };
            let mut cells: Vec<Element<'a, Msg>> = Vec::new();
            cells.push(
                button(
                    container(say_colored(&r.provider, 12.0, Color::WHITE))
                        .width(Length::Fixed(190.0))
                        .align_x(Alignment::Start),
                )
                .padding([2, 2])
                .style(bare)
                .on_press(Msg::ToggleRow(id.clone()))
                .into(),
            );
            cells.push(Space::new().width(10).into());
            let id_in = id.clone();
            let id_add = id.clone();
            let id_ctl = id.clone();
            if has_key {
                // The value never comes back to the screen; the dots say one is stored.
                cells.push(
                    container(say_colored("••••••••••••", 11.0, Color::from_rgba(G_MUTED_FG, G_MUTED_FG, G_MUTED_FG, 0.9)))
                        .width(Length::Fill)
                        .height(Length::Fixed(28.0))
                        .padding([5, 10])
                        .align_y(Alignment::Center)
                        .style(|_t: &Theme| container::Style {
                            background: Some(Background::Color(Color::from_rgba(G_CARD, G_CARD, G_CARD, 0.70))),
                            border: Border {
                                radius: R_FIELD.into(),
                                width: 1.0,
                                color: Color::from_rgba(1.0, 1.0, 1.0, 0.14),
                            },
                            ..Default::default()
                        })
                        .into(),
                );
            } else {
                cells.push(
                    text_input(&placeholder, &draft)
                        .on_input(move |v| Msg::KeyDraft(id_in.clone(), v))
                        .padding([5, 9])
                        .style(field)
                        .width(Length::Fill)
                        .into(),
                );
            }
            cells.push(Space::new().width(8).into());
            cells.push(
                button(say(&self.t("إضافة", "Add"), 11.5))
                    .padding([4, 12])
                    .style(ghost_glass)
                    .on_press(Msg::KeySaveFor(id_add))
                    .into(),
            );
            if has_key {
                cells.push(Space::new().width(6).into());
                cells.push(
                    button(say_colored(&self.t("افحص", "Verify"), 10.5, Color::WHITE))
                        .padding([3, 8])
                        .style(ghost_glass)
                        .on_press(Msg::KeyVerify(id_ctl.clone()))
                        .into(),
                );
                cells.push(Space::new().width(6).into());
                if self.confirm_delete.as_deref() == Some(id.as_str()) {
                    cells.push(
                        say_colored(&format!("{}؟", self.t("أمسح مفتاح", "delete the key for")), 10.5, WARN)
                            .into(),
                    );
                    cells.push(Space::new().width(6).into());
                    cells.push(
                        button(say_colored(&self.t("أكيد", "yes"), 11.0, WARN))
                            .padding([3, 9])
                            .style(ghost_glass)
                            .on_press(Msg::KeyDelete(id_ctl.clone()))
                            .into(),
                    );
                    cells.push(Space::new().width(4).into());
                    cells.push(
                        button(say_colored(&self.t("لأ", "no"), 11.0, DIM))
                            .padding([3, 9])
                            .style(ghost_glass)
                            .on_press(Msg::KeyDeleteCancel)
                            .into(),
                    );
                } else {
                    cells.push(
                        button(say_colored("✕", 11.0, DIM))
                            .padding([3, 8])
                            .style(bare)
                            .on_press(Msg::KeyDeleteAsk(id_ctl.clone()))
                            .into(),
                    );
                }
            }
            let _ = k;
            // The mark sits at the far end of the row: tick when a call answered,
            // cross when the provider refused, dot while a key is unverified, and
            // the initial otherwise. A tile, never a status sentence.
            cells.push(Space::new().width(10).into());
            cells.push(
                button(
                    container(say_colored(&mark, 11.5, mark_col))
                        .width(Length::Fixed(26.0))
                        .height(Length::Fixed(26.0))
                        .align_x(Alignment::Center)
                        .align_y(Alignment::Center)
                        .style(move |_t: &Theme| container::Style {
                            background: Some(Background::Color(tile_bg)),
                            border: Border { radius: 13.0.into(), ..Default::default() },
                            ..Default::default()
                        }),
                )
                .padding(0)
                .style(bare)
                .on_press(Msg::OpenUrl(r.key_page_url.clone()))
                .into(),
            );
            list.push(card_row(
                Row::with_children(cells)
                    .spacing(0)
                    .align_y(Alignment::Center),
            ));
            if self.open_row.as_deref() == Some(id.as_str()) {
                // Everything held about this provider, on demand and nowhere else:
                // the key page, the endpoint, what the route costs, and what the
                // verification actually found.
                let mut det: Vec<Element<'a, Msg>> = Vec::new();
                // One fixed label column, so every value starts on the same line
                // down the block instead of drifting with the label's length.
                let line = |det: &mut Vec<Element<'a, Msg>>, label: String, value: String, col: Color| {
                    det.push(
                        row![
                            container(say_colored(&label, 10.0, DIM))
                                .width(Length::Fixed(72.0)),
                            Space::new().width(10),
                            say_colored(&value, 10.5, col),
                        ]
                        .align_y(Alignment::Center)
                        .into(),
                    );
                };
                line(
                    &mut det, self.t("الصفحة", "page"),
                    r.key_page_url.clone(),
                    BLUE,
                );
                if !r.base_url.is_empty() {
                    line(&mut det, self.t("الطرف", "endpoint"), r.base_url.clone(), DIM);
                } else if !r.base_url_note.is_empty() {
                    line(&mut det, self.t("الطرف", "endpoint"), r.base_url_note.clone(), DIM);
                }
                let cost = match r.route_cost.as_str() {
                    "free" => self.t("مجاني", "free"),
                    "paid" => self.t("مدفوع", "paid"),
                    _ => self.t("مش معروف", "unknown"),
                };
                let cost_txt = if r.route_cost_note.is_empty() {
                    cost
                } else {
                    format!("{} · {}", cost, r.route_cost_note)
                };
                line(&mut det, self.t("التكلفة", "cost"), cost_txt, DIM);
                let ver = match r.verification.as_str() {
                    "verified" => format!(
                        "{} {}{}",
                        self.t("متأكد", "verified"),
                        r.http_status,
                        if r.page_title.is_empty() {
                            String::new()
                        } else {
                            format!(" · {}", r.page_title)
                        }
                    ),
                    "failed" => format!("{} · {}", self.t("فشل", "failed"), r.landing_detail),
                    _ => self.t("مش متأكد", "unconfirmed"),
                };
                line(&mut det, self.t("التحقق", "check"), ver, DIM);
                // One short line, in the detail only: what settles the cost here.
                let evidence = match r.evidence_kind.as_str() {
                    "fetched" => Some(self.t("متحقق من الصفحة", "checked")),
                    "project_label" => Some(self.t("من مشروعك", "from your project")),
                    _ => None,
                };
                if let Some(e) = evidence {
                    line(&mut det, self.t("الدليل", "evidence"), e, DIM);
                }
                // The call path, and whether it was set on purpose or inferred.
                if !r.protocol.is_empty() && r.protocol != "other" {
                    let mode = match r.engine_mode.as_str() {
                        "explicit" => self.t("محدد", "explicit"),
                        _ => self.t("مستنتج", "inferred"),
                    };
                    let path = if r.endpoint_template.is_empty() {
                        r.protocol.clone()
                    } else {
                        format!("{} · {}", r.protocol, r.endpoint_template)
                    };
                    line(&mut det, self.t("البروتوكول", "protocol"), format!("{} · {}", path, mode), DIM);
                } else if !r.protocol_note.is_empty() {
                    line(&mut det, self.t("البروتوكول", "protocol"), r.protocol_note.clone(), WARN);
                }
                // A base URL carrying anything that is not a URL character is broken,
                // not merely wrong, so the row says so instead of trying it.
                if !r.base_url.is_empty()
                    && r.base_url
                        .chars()
                        .any(|c| c == '`' || c.is_whitespace() || c == '"')
                {
                    line(
                        &mut det, self.t("الطرف", "endpoint"),
                        self.t("الرابط فيه حرف غلط، الصف مش صالح للنداء", "the URL has a bad character; the row cannot be called"),
                        WARN,
                    );
                }
                if !r.hint.is_empty() {
                    line(&mut det, self.t("منين", "where"), r.hint.clone(), DIM);
                }
                // Cooling is an answer: the row says how long, not that it failed.
                if let elig::Answer::Cooling(c) = verdict_detail {
                    line(
                        &mut det,
                        self.t("التبريد", "cooling"),
                        format!("{} · {}s", c.provider, c.seconds_remaining),
                        WARN,
                    );
                }
                // The provider's own words about a failed check, verbatim and only
                // here: a paraphrase is never as useful as the refusal itself.
                if let Some(p) = known {
                    if !p.raw_error.trim().is_empty() {
                        det.push(say_colored(&self.t("رد المزوّد", "the provider's answer"), 10.0, DIM).into());
                        det.push(
                            container(
                                say_colored(&p.raw_error, 10.5, Color::from_rgba(0.95, 0.75, 0.72, 1.0)),
                            )
                            .width(Length::Fill)
                            .padding([6, 8])
                            .style(|_t: &Theme| container::Style {
                                background: Some(Background::Color(Color::from_rgba(0.0, 0.0, 0.0, 0.35))),
                                border: Border {
                                    radius: R_FIELD.into(),
                                    width: 1.0,
                                    color: Color::from_rgba(1.0, 1.0, 1.0, 0.08),
                                },
                                ..Default::default()
                            })
                            .into(),
                        );
                    }
                }
                list.push(
                    container(
                        Column::with_children(det)
                            .spacing(3)
                            .width(Length::Fill)
                            .align_x(Alignment::Start),
                    )
                    .padding(iced::Padding { top: 8.0, right: 14.0, bottom: 10.0, left: 44.0 })
                    .width(Length::Fill)
                    .style(card_soft)
                    .into(),
                );
            }
        }
        // The list scrolls inside its own card, so the sections below it never move
        // and the page itself does not scroll.
        let list_card: Element<'a, Msg> = container(
            scrollable(Column::with_children(list).spacing(4).width(Length::Fill))
                .height(Length::Fill)
                .style(scroll_soft)
                .direction(scrollable::Direction::Vertical(
                    scrollable::Scrollbar::new().width(7).scroller_width(7),
                )),
        )
        .width(Length::Fill)
        .height(Length::Fill)
        .padding([6, 6])
        .style(card_soft)
        .into();

        if !self.add_open {
            rows.push(list_card);
            return rows;
        }

        // The popover: filter at the top, rows with the mark they will carry, a capped
        // height that scrolls inside itself.
        let filter = text_input(&self.t("ابحث عن مزوّد", "filter providers"), &self.add_query)
            .on_input(Msg::AddQuery)
            .padding([5, 9])
            .style(field)
            .width(Length::Fill);
        let sheet = container(
            Column::with_children(vec![
                filter.into(),
                scrollable(Column::with_children(picks).spacing(1).width(Length::Fill))
                    .height(Length::Fixed(236.0))
                    .style(scroll_soft)
                    .direction(scrollable::Direction::Vertical(
                        scrollable::Scrollbar::new().width(7).scroller_width(7),
                    ))
                    .into(),
            ])
            .spacing(6)
            .width(Length::Fill),
        )
        .width(Length::Fixed(320.0))
        .padding([10, 10])
        .style(|_t: &Theme| container::Style {
            // A popover has to sit on top of what it covers, or the list behind it
            // reads through the rows.
            background: Some(Background::Color(PANEL_2)),
            border: Border {
                radius: R_CARD.into(),
                width: 1.0,
                color: Color::from_rgba(1.0, 1.0, 1.0, 0.20),
            },
            shadow: iced::Shadow {
                color: Color::from_rgba(0.0, 0.0, 0.0, 0.5),
                offset: iced::Vector::new(0.0, 8.0),
                blur_radius: 26.0,
            },
            ..Default::default()
        });
        let sheet: Element<'a, Msg> = mouse_area(sheet).on_press(Msg::AddNoop).into();
        let overlay: Element<'a, Msg> = container(sheet)
            .width(Length::Fill)
            .height(Length::Fill)
            .align_x(Alignment::End)
            .align_y(Alignment::Start)
            .padding(iced::Padding { top: 4.0, right: 4.0, bottom: 0.0, left: 0.0 })
            .into();
        let behind: Element<'a, Msg> = mouse_area(list_card).on_press(Msg::AddClose).into();
        rows.push(Stack::with_children(vec![behind, overlay]).into());

        rows
    }

    fn arena_tab<'a>(&'a self) -> Vec<Element<'a, Msg>> {
        let mut items: Vec<Element<'a, Msg>> = Vec::new();
        // Honest state: the contestant-judge fix is not in this build, so the
        // screen says so instead of pretending the arena is ready to judge.
        items.push(self.side(say_colored(
            &self.t(
                "الساحة متوقفة في النسخة دي: إصلاح الحكم المنافس لسه ماوصلش، وساحة بتقدر تحكم لنفسها أسوأ من ساحة مقفولة.",
                "Arena is disabled in this build: the contestant-judge fix is not in yet, and an arena that can award itself the win is worse than a closed one.",
            ),
            11.0,
            WARN,
        )));
        items.push(self.side(say_colored(
            &self.t(
                "نفس الطلب لكل النماذج، كل جواب في عموده، والجولة بتتسجل عند المحرك.",
                "One request to every model, each answer in its own column, and the run is recorded by the engine.",
            ),
            12.5,
            DIM,
        )));
        let mut crow: Vec<Element<'a, Msg>> = Vec::new();
        crow.push(say_colored(&self.t("عدد النماذج:", "models:"), 12.0, DIM).into());
        for n in [3usize, 5] {
            let on = self.arena_count == n;
            crow.push(Space::new().width(6).into());
            crow.push(
                button(say_colored(&n.to_string(), 12.5, if on { Color::WHITE } else { DIM }))
                    .padding([3, 12])
                    .style(if on { tab_pill } else { ghost_glass })
                    .on_press(Msg::ArenaCount(n))
                    .into(),
            );
        }
        crow.push(Space::new().width(12).into());
        crow.push(
            say_colored(
                &self.t(
                    "المحرك يرفض أي عدد غير 3 أو 5",
                    "the engine refuses any count other than 3 or 5",
                ),
                10.5,
                DIM,
            )
            .into(),
        );
        crow.push(Space::new().width(10).into());
        crow.push(
            say_colored(
                &format!(
                    "{} {}",
                    self.t("مهيّأ في المحرك:", "configured in the engine:"),
                    self.providers
                        .iter()
                        .filter(|p| p.has_key || p.configured)
                        .count()
                ),
                10.5,
                DIM,
            )
            .into(),
        );
        items.push(self.side(Row::with_children(crow).align_y(Alignment::Center)));

        // The slots. Each is a model name and the provider it goes to.
        let mut slots: Vec<Element<'a, Msg>> = Vec::new();
        for i in 0..self.arena_count {
            let sl = &self.arena_slots[i];
            let mut r: Vec<Element<'a, Msg>> = Vec::new();
            r.push(say_colored(&format!("{}.", i + 1), 11.5, DIM).into());
            r.push(Space::new().width(6).into());
            let f1 = self.focus.v;
            r.push(
                text_input("model", &sl.model)
                    .on_input(move |v| Msg::ArenaModel(i, v))
                    .style(move |t: &Theme, st: text_input::Status| field_anim(t, st, f1))
                    .width(Length::Fixed(220.0))
                    .into(),
            );
            r.push(Space::new().width(6).into());
            let f2 = self.focus.v;
            r.push(
                text_input(
                    &self.t("المزوّد", "provider"),
                    &sl.provider,
                )
                .on_input(move |v| Msg::ArenaProvider(i, v))
                .style(move |t: &Theme, st: text_input::Status| field_anim(t, st, f2))
                .width(Length::Fixed(130.0))
                .into(),
            );
            slots.push(self.side(Row::with_children(r).align_y(Alignment::Center)));
        }
        items.extend(slots);

        let f3 = self.focus.v;
        items.push(self.side(
            row![
                // The arena is off in this build, so the button is off too: a live
                // control on a screen that says "stopped" is worse than a warning.
                button(say_colored(
                    &self.t("الساحة متوقفة", "Arena is off"),
                    12.5,
                    DIM,
                ))
                .padding([5, 14])
                .style(ghost_glass),
                Space::new().width(8),
                text_input(
                    &self.t("الطلب اللي هيتبعت لكل النماذج", "the request every model gets"),
                    &self.arena_req,
                )
                .on_input(Msg::ArenaReq)
                .on_submit(Msg::ArenaGo)
                .style(move |t: &Theme, st: text_input::Status| field_anim(t, st, f3))
                .width(Length::Fill),
            ]
            .align_y(Alignment::Center),
        ));
        if !self.arena_status.is_empty() {
            items.push(self.side(say_colored(
                &self.arena_status,
                11.0,
                if self.arena_busy { DIM } else { WARN },
            )));
        }
        if self.arena_busy {
            items.push(self.side(
                row![
                    progress_bar(0.0..=1.0, 0.35)
                        .length(Length::Fixed(180.0))
                        .girth(5.0)
                        .style(progress_style),
                    Space::new().width(8),
                    say_colored(
                        &self.t(
                            "كل نموذج بيجاوب، وبعدها بيراجع جواب التاني",
                            "each model answers, then reviews the others",
                        ),
                        10.5,
                        DIM,
                    ),
                ]
                .align_y(Alignment::Center),
            ));
        }

        // Results: one column per model, in the engine's own order.
        if let Some(run) = &self.arena_run {
            if let Some(arena) = run.get("arena") {
                let strongest = arena
                    .get("strongest")
                    .and_then(|x| x.as_str())
                    .unwrap_or("");
                let winner = arena
                    .pointer("/judge/winner")
                    .and_then(|x| x.as_str())
                    .unwrap_or(strongest);
                let why = arena
                    .pointer("/judge/reasons")
                    .and_then(|x| x.as_str())
                    .unwrap_or("");
                let short: String = why.chars().take(160).collect();
                items.push(self.side(say_colored(
                    &format!(
                        "{} {} — {}",
                        self.t("الأقوى:", "strongest:"),
                        winner,
                        short
                    ),
                    11.0,
                    OK,
                )));
            }
            let mut cols: Vec<Element<'a, Msg>> = Vec::new();
            if let Some(models) = run.get("models").and_then(|x| x.as_array()) {
                for (idx, m) in models.iter().enumerate() {
                    let name = m.get("name").and_then(|x| x.as_str()).unwrap_or("");
                    let out = m.get("output").and_then(|x| x.as_str()).unwrap_or("");
                    let err = m
                        .get("error")
                        .and_then(|x| x.as_str())
                        .unwrap_or("")
                        .to_string();
                    let mut body: Vec<Element<'a, Msg>> = vec![say(&name.to_string(), 12.0).into()];
                    if !err.is_empty() {
                        body.push(say_colored(&err, 10.5, hex(0xF8, 0x71, 0x71)).into());
                    } else {
                        body.push(
                            self.scrolled_dot(5 + idx, say_colored(out, 11.0, hex(0xE7, 0xEA, 0xEF)).into()),
                        );
                    }
                    cols.push(
                        container(Column::with_children(body).spacing(4))
                            .width(Length::Fill)
                            .height(Length::Fill)
                            .padding([8, 10])
                            .style(card_soft)
                            .into(),
                    );
                    cols.push(Space::new().width(6).into());
                }
            }
            items.push(
                container(
                    Row::with_children(cols)
                        .height(Length::Fill)
                        .align_y(Alignment::Start),
                )
                .width(Length::Fill)
                .height(Length::Fill)
                .into(),
            );
        }
        items
    }

    // -----------------------------------------------------------------------
    // Logs and memory: the engine's own collector. Sessions on one side, every
    // record of the chosen one on the other, with what ran, when, on which
    // model, and what came back.
    // -----------------------------------------------------------------------
    fn logs_tab<'a>(&'a self) -> Vec<Element<'a, Msg>> {
        let mut items: Vec<Element<'a, Msg>> = Vec::new();
        // One bar: the read button, what it said, and which session is shown.
        items.push(self.side(
            row![
                button(say(&self.t("اقرأ السجل", "Read the log"), 12.0))
                    .padding([4, 12])
                    .style(ghost_glass)
                    .on_press(Msg::LogsLoad),
                Space::new().width(10),
                say_colored(&self.log_line, 11.0, DIM),
                Space::new().width(Length::Fill),
                say_colored(
                    &format!(
                        "{} {}",
                        self.t("الجلسة:", "session:"),
                        if self.log_sel.is_empty() {
                            self.t("الكل", "all")
                        } else {
                            ltr(&self.log_sel)
                        }
                    ),
                    10.5,
                    DIM,
                ),
            ]
            .align_y(Alignment::Center),
        ));

        // Sessions are pills above the list, not a second card: one surface only.
        let mut sess: Vec<Element<'a, Msg>> = Vec::new();
        sess.push(
            button(say_colored(
                &self.t("كل الجلسات", "all sessions"),
                11.0,
                Color::WHITE,
            ))
            .padding([3, 9])
            .style(if self.log_sel.is_empty() { tab_pill } else { ghost_glass })
            .on_press(Msg::LogOpen(String::new()))
            .into(),
        );
        for s in self.log_sessions.iter() {
            let id = s.get("session_id").and_then(|x| x.as_str()).unwrap_or("");
            let replies = s.get("replies").and_then(|x| x.as_u64()).unwrap_or(0);
            let records = s.get("records").and_then(|x| x.as_u64()).unwrap_or(0);
            let on = self.log_sel == id;
            sess.push(
                button(say_colored(
                    &format!("{} · {} · {}", ltr(id), replies, records),
                    10.5,
                    if on { Color::WHITE } else { DIM },
                ))
                .padding([2, 8])
                .style(if on { tab_pill } else { ghost_glass })
                .on_press(Msg::LogOpen(id.to_string()))
                .into(),
            );
        }
        items.push(self.side(
            Row::with_children(sess).spacing(4).align_y(Alignment::Center),
        ));

        let mut rows: Vec<Element<'a, Msg>> = Vec::new();
        if !self.startup.is_empty() {
            // What the launcher and the engine printed while starting. It used to be a
            // console window; now it is here and nowhere else.
            let mut cell: Vec<Element<'a, Msg>> =
                vec![say_colored(&self.t("بداية التشغيل", "startup"), 10.5, BLUE).into()];
            for line in self.startup.iter() {
                cell.push(say_colored(line, 10.0, DIM).into());
            }
            rows.push(card_row(
                Column::with_children(cell).spacing(1).align_x(self.align()),
            ));
        }
        if self.log_records.is_empty() {
            rows.push(card_row(Column::with_children(vec![Element::from(
                say_colored(
                    &self.t(
                        "مفيش سجلات لسه. أول محادثة أو جولة بتظهر هنا.",
                        "No records yet. The first chat or arena run appears here.",
                    ),
                    11.0,
                    DIM,
                ),
            )])
            .spacing(2)
            .align_x(self.align())));
        }
        for r in self.log_records.iter().rev().take(120) {
            let ts = r.get("ts").and_then(|x| x.as_str()).unwrap_or("");
            let kind = r.get("kind").and_then(|x| x.as_str()).unwrap_or("");
            let model = r.get("model").and_then(|x| x.as_str()).unwrap_or("");
            let provider = r.get("provider").and_then(|x| x.as_str()).unwrap_or("");
            let text = r.get("text").and_then(|x| x.as_str()).unwrap_or("");
            let short: String = text.chars().take(220).collect();
            let colour = match kind {
                "reply" => OK,
                "chat_request" => BLUE,
                _ => DIM,
            };
            let head = format!(
                "{} · {} · {}{}",
                ltr(ts),
                kind,
                provider,
                if model.is_empty() {
                    String::new()
                } else {
                    format!(" / {}", model)
                }
            );
            let mut cell: Vec<Element<'a, Msg>> = vec![say_colored(&head, 10.5, colour).into()];
            if !short.is_empty() {
                cell.push(say_colored(&short, 10.5, hex(0xC8, 0xCE, 0xD8)).into());
            }
            rows.push(card_row(
                Column::with_children(cell).spacing(2).align_x(self.align()),
            ));
        }
        items.push(
            container(self.scrolled_dot(3, Column::with_children(rows).spacing(4).into()))
                .width(Length::Fill)
                .height(Length::Fill)
                .padding([8, 8])
                .style(card_soft)
                .into(),
        );
        items
    }

    fn settings_tab<'a>(&'a self) -> Vec<Element<'a, Msg>> {
        // One card, one grid. Every row is a label column and a control column at
        // the same x, and nothing runs wider than the card. Keys is not a setting
        // any more: it is a page, and this row reads the count and opens it.
        const LABEL_W: f32 = 108.0;
        let dim_label = Color::from_rgba(G_MUTED_FG, G_MUTED_FG, G_MUTED_FG, 0.85);
        let label = |txt: String| -> Element<'a, Msg> {
            container(say_colored(&txt, 12.5, dim_label))
                .width(Length::Fixed(LABEL_W))
                .align_x(Alignment::End)
                .into()
        };
        let line_row = |txt: String, ctrl: Element<'a, Msg>| -> Element<'a, Msg> {
            // The label holds the row's right edge; the value hugs its left, so the
            // two columns are the same in every row whatever the value's width.
            row![
                container(ctrl)
                    .width(Length::Fill)
                    .align_x(Alignment::End),
                label(txt),
            ]
            .spacing(10)
                .align_y(Alignment::Center)
                .width(Length::Fill)
                .into()
        };
        let mut grid: Vec<Element<'a, Msg>> = Vec::new();

        let stored = self.providers.iter().filter(|p| p.has_key).count();
        grid.push(line_row(
            self.t("المفاتيح", "Keys"),
            row![
                say_colored(
                    &format!("{}/{}", stored, key_rows().len()),
                    12.0,
                    Color::WHITE,
                ),
                Space::new().width(8),
                button(say(&self.t("افتح", "Open"), 12.0))
                    .padding([4, 12])
                    .style(ghost_glass)
                    .on_press(Msg::Tab(1)),
            ]
            .spacing(8)
            .align_y(Alignment::Center)
            .into(),
        ));
        grid.push(hairline(0.06));

        // ---- language ----
        let mut lang: Vec<Element<'a, Msg>> = Vec::new();
        for (code, text) in [
            ("ar", self.t("العربية", "Arabic")),
            ("en", self.t("English", "English")),
        ] {
            let on = self.lang == code;
            lang.push(
                button(say_colored(
                    text.as_str(),
                    12.5,
                    if on { Color::WHITE } else { DIM },
                ))
                .padding([4, 14])
                .style(if on { tab_pill } else { ghost_glass })
                .on_press(Msg::Lang(code.to_string()))
                .into(),
            );
        }
        grid.push(line_row(
            self.t("اللغة", "Language"),
            Row::with_children(lang)
                .spacing(6)
                .align_y(Alignment::Center)
                .into(),
        ));
        grid.push(hairline(0.06));

        // ---- voice: one label, and the value carries the state ----
        grid.push(line_row(
            self.t("الصوت", "Voice"),
            row![
                say_colored(
                    &if self.mic_on {
                        self.t("الميكروفون شغّال", "microphone recording")
                    } else {
                        self.t("الميكروفون واقف", "microphone idle")
                    },
                    12.0,
                    if self.mic_on { OK } else { Color::WHITE },
                ),
                Space::new().width(8),
                say_colored(
                    &self.t(
                        "· التفريغ large-v3-turbo q5_0",
                        "· transcription large-v3-turbo q5_0",
                    ),
                    11.0,
                    DIM,
                ),
            ]
            .spacing(4)
            .align_y(Alignment::Center)
            .into(),
        ));
        grid.push(hairline(0.06));

        // ---- window: what it is now, and the way back ----
        grid.push(line_row(
            self.t("النافذة", "Window"),
            row![
                say_colored(
                    &format!(
                        "{} × {} · {} {}, {}",
                        self.prefs.width.round() as i64,
                        self.prefs.height.round() as i64,
                        self.t("الموضع", "at"),
                        self.prefs.x.round() as i64,
                        self.prefs.y.round() as i64
                    ),
                    12.0,
                    Color::WHITE,
                ),
                Space::new().width(8),
                button(say(&self.t("أرجّع الحجم", "Reset size"), 12.0))
                    .padding([4, 12])
                    .style(ghost_glass)
                    .on_press(Msg::WinReset),
            ]
            .spacing(8)
            .align_y(Alignment::Center)
            .into(),
        ));
        grid.push(hairline(0.06));

        // ---- about: inside the same column, so its lines never run past the card ----
        let mut about: Vec<Element<'a, Msg>> = Vec::new();
        about.push(say_colored(
            &self.t(
                "كونتينيوم مشروع عمرو أحمد.",
                "Continuum is Amr Ahmed's own project.",
            ),
            12.0,
            Color::WHITE,
        ).into());
        about.push(say_colored(
            &self.t(
                "طالب هندسة مدنية في سنة التخرج، معهد MET، بيتخرّج 2027.",
                "Final-year civil engineering student at MET, graduating 2027.",
            ),
            11.5,
            DIM,
        ).into());
        about.push(say_colored(
            &self.t(
                "بيانات المزوّدين من models.dev و freeLLMAPI، الاتنين MIT.",
                "Provider data from models.dev and freeLLMAPI, both MIT.",
            ),
            10.5,
            DIM,
        ).into());
        about.push(
            row![
                say_colored(ABOUT_LINKS[0], 11.5, BLUE),
                Space::new().width(12),
                say_colored(ABOUT_LINKS[1], 11.5, BLUE),
                Space::new().width(8),
                say_colored(&format!("build {}", BUILD_STAMP), 10.5, DIM),
            ]
            .align_y(Alignment::Center)
            .into(),
        );
        grid.push(line_row(
            self.t("عن Continuum", "About"),
            Column::with_children(about)
                .spacing(5)
                .width(Length::Fill)
                .align_x(Alignment::Start)
                .into(),
        ));

        vec![
            container(
                Column::with_children(grid)
                    .spacing(10)
                    .width(Length::Fill)
                    .align_x(Alignment::Start),
            )
            .width(Length::Fill)
            .padding(iced::Padding { top: 12.0, right: 16.0, bottom: 12.0, left: 16.0 })
            .style(card_soft)
            .into(),
        ]
    }

    fn cal_view(&self) -> Element<'_, Msg> {
        fn patch(c: Color) -> Element<'static, Msg> {
            container(Space::new().width(130).height(46))
                .style(move |_t: &Theme| container::Style {
                    background: Some(Background::Color(c)),
                    ..Default::default()
                })
                .into()
        }
        fn grad(stops: [Color; 2], angle: f32) -> Element<'static, Msg> {
            container(Space::new().width(130).height(46))
                .style(move |_t: &Theme| container::Style {
                    background: Some(Background::Gradient(Gradient::Linear(
                        Linear::new(Radians(angle))
                            .add_stop(0.0, stops[0])
                            .add_stop(1.0, stops[1]),
                    ))),
                    ..Default::default()
                })
                .into()
        }
        let row1 = Row::with_children(vec![
            patch(with_alpha(WHITE, 0.002)),
            patch(with_alpha(WHITE, 0.004)),
            patch(with_alpha(WHITE, 0.008)),
            patch(with_alpha(WHITE, 0.016)),
            patch(with_alpha(WHITE, 0.032)),
            patch(with_alpha(WHITE, 0.064)),
            patch(with_alpha(WHITE, 0.128)),
        ])
        .spacing(10);
        let row2 = Row::with_children(vec![
            patch(with_alpha(TEAL, 0.004)),
            patch(with_alpha(TEAL, 0.012)),
            patch(with_alpha(TEAL, 0.03)),
            patch(with_alpha(VIOLET, 0.03)),
            patch(Color::from_rgb(0.09, 0.10, 0.125)),
            patch(Color::from_rgb(0.16, 0.18, 0.22)),
            patch(Color::from_rgb(0.055, 0.075, 0.085)),
        ])
        .spacing(10);
        let glow = container(Space::new().width(130).height(46)).style(|_t: &Theme| container::Style {
            background: Some(Background::Color(Color::from_rgb(0.28, 0.52, 0.94))),
            border: Border { radius: 12.0.into(), width: 1.0, color: with_alpha(BLUE, 0.85) },
            shadow: Shadow { color: with_alpha(BLUE, 0.38), offset: Vector::new(0.0, 3.0), blur_radius: 18.0 },
            ..Default::default()
        });
        let row3 = Row::with_children(vec![
            glow.into(),
            container(Space::new().width(130).height(46)).style(card).into(),
        ])
        .spacing(10);
        container(column![row1, row2, row3].spacing(14))
            .padding(20)
            .style(bg_base)
            .width(Length::Fill)
            .height(Length::Fill)
            .into()
    }

    fn emit_test_view<'a>(&'a self) -> Element<'a, Msg> {
        let blocks: [(&str, &[&str]); 4] = [
            (
                "الرسم",
                &[
                    "DWG مش مدعوم في النسخة دي، والطلب بيترفض بالاسم مش بيتنفّذ.",
                    "C:\\Projects\\plan.dwg",
                    "100,100 إلى 0,0",
                ],
            ),
            (
                "المحادثة",
                &[
                    "llama-3.3-70b-versatile و C:\\Continuum\\secrets\\tokens.bin",
                    "Groq — آخر مزوّد مختار",
                ],
            ),
            (
                "المفاتيح",
                &[
                    "Groq — صفحة مفاتيح موثَّقة",
                    "gsk_ ••••••••••••••••••••••••••••••••",
                    "a1b2c3d4 · لم يُفحص بعد",
                ],
            ),
            (
                "الإعدادات",
                &[
                    "C:\\Continuum\\secrets\\tokens.bin",
                    "C:\\Continuum\\projects",
                ],
            ),
        ];
        let mut col = column![].spacing(8).width(Length::Fill).align_x(Alignment::End);
        col = col.push(self.side(say_colored("اختبار اتجاه السطر لكل قسم", 15.0, WARN)));
        for (tab, lines) in blocks {
            col = col.push(self.side(say_colored(tab, 13.0, DIM)));
            for l in lines {
                col = col.push(self.side(say(l, 14.0)));
            }
        }
        container(col)
            .width(Length::Fill)
            .height(Length::Fill)
            .padding([10, 18])
            .into()
    }


    /// A scrolling region with no bar at all: the content scrolls exactly as it
    /// did, and a small dot on the right shows where in it you are. The dot is
    /// grey, brightens under the pointer, and is absent when everything fits.
    fn scrolled_dot<'a>(
        &'a self,
        id: usize,
        content: Element<'a, Msg>,
    ) -> Element<'a, Msg> {
        let body = scrollable(container(content).padding(iced::Padding {
            top: 0.0,
            right: 12.0,
            bottom: 0.0,
            left: 0.0,
        }))
            .height(Length::Fill)
            .width(Length::Fill)
            .direction(scrollable::Direction::Vertical(
                scrollable::Scrollbar::new()
                    .width(0.0)
                    .scroller_width(0.0)
                    .margin(0.0),
            ))
            .on_scroll(move |v: scrollable::Viewport| {
                let view_h = v.bounds().height;
                let content_h = v.content_bounds().height;
                let off = v.absolute_offset().y;
                let max = (content_h - view_h).max(0.0);
                let frac = if max > 0.5 {
                    (off / max).clamp(0.0, 1.0)
                } else {
                    0.0
                };
                Msg::Scrolled(id, frac, max > 0.5)
            });
        let (frac, more) = self.scroll.get(id).copied().unwrap_or((0.0, false));
        if !more {
            return body.into();
        }
        let hot = self.dot_hot == id;
        let dot = container(Space::new().width(8).height(8)).style(move |_t: &Theme| {
            container::Style {
                background: Some(Background::Color(if hot {
                    hex(0xD3, 0xDA, 0xE6)
                } else {
                    hex(0x6B, 0x74, 0x84)
                })),
                border: Border {
                    radius: 4.0.into(),
                    ..Default::default()
                },
                ..Default::default()
            }
        });
        let hot_dot = iced::widget::mouse_area(dot)
            .on_enter(Msg::DotHover(id, true))
            .on_exit(Msg::DotHover(id, false));
        let top = ((frac * 1000.0) as u16).max(1);
        let bottom = (((1.0 - frac) * 1000.0) as u16).max(1);
        let rail = column![
            Space::new().height(Length::FillPortion(top)),
            hot_dot,
            Space::new().height(Length::FillPortion(bottom)),
        ]
        .align_x(Alignment::Center);
        Stack::with_children(vec![
            body.into(),
            container(
                container(rail)
                    .width(Length::Fixed(14.0))
                    .height(Length::Fill)
                    .align_x(Alignment::Center)
                    .padding([2, 0]),
            )
            .width(Length::Fill)
            .height(Length::Fill)
            .align_x(Alignment::End)
            .into(),
        ])
        .width(Length::Fill)
        .height(Length::Fill)
        .into()
    }

    /// The picker as a layer over the window: a scrim, and a list that opens folders
    /// and takes a file. Every entry is a real path the process can read.
    fn picker_overlay<'a>(&'a self) -> Element<'a, Msg> {
        let mut list: Vec<Element<'a, Msg>> = Vec::new();
        list.push(
            button(say("..", 12.5))
                .padding([2, 10])
                .style(ghost_glass)
                .on_press(Msg::PickerUp)
                .into(),
        );
        if self.picker.entries.is_empty() {
            list.push(say_colored(&self.t("مفيش ملفات هنا", "nothing here"), 11.5, DIM).into());
        }
        for (name, is_dir) in self.picker.entries.iter() {
            let label = if *is_dir {
                format!("{}/", name)
            } else {
                name.clone()
            };
            let b = button(say(&label, 12.0)).padding([4, 10]).style(ghost_glass);
            let b = if *is_dir {
                b.on_press(Msg::PickerGo(name.clone()))
            } else {
                b.on_press(Msg::PickerPick(name.clone()))
            };
            list.push(b.into());
        }
        let filters = [
            self.t("الكل", "all"),
            self.t("صور", "images"),
            self.t("نصوص", "text"),
            self.t("رسومات", "drawings"),
        ];
        let mut frow: Vec<Element<'a, Msg>> = Vec::new();
        for (i, f) in filters.iter().enumerate() {
            let on = self.picker.filter == i;
            frow.push(
                button(say_colored(f, 11.5, if on { Color::WHITE } else { DIM }))
                    .padding([2, 9])
                    .style(if on { tab_pill } else { ghost_glass })
                    .on_press(Msg::PickerFilter(i))
                    .into(),
            );
        }
        let mut head: Vec<Element<'a, Msg>> =
            vec![say(&self.t("اختار ملف", "Choose a file"), 14.5).into()];
        head.push(Space::new().width(Length::Fill).into());
        head.push(
            button(say("✕", 13.0))
                .padding([2, 9])
                .style(ghost_glass)
                .on_press(Msg::PickerClose)
                .into(),
        );
        let mut body: Vec<Element<'a, Msg>> = Vec::new();
        body.push(Row::with_children(head).align_y(Alignment::Center).into());
        body.push(Row::with_children(frow).spacing(5).into());
        body.push(say_colored(&ltr(&self.picker.dir), 10.5, DIM).into());
        body.push(
            container(
                scrollable(Column::with_children(list).spacing(4))
                    .height(Length::Fixed(250.0))
                    .direction(scrollable::Direction::Vertical(
                        scrollable::Scrollbar::new()
                            .width(0.0)
                            .scroller_width(0.0)
                            .margin(0.0),
                    )),
            )
            .width(Length::Fill)
            .padding(6)
            .style(card_soft)
            .into(),
        );
        if let Some(e) = &self.picker.err {
            body.push(say_colored(e, 10.5, WARN).into());
        }
        body.push(
            say_colored(
                &self.t(
                    "الملف بيتقرأ ويتيعدت بايتاته، مش مساره.",
                    "The file is read and its bytes are sent, not its path.",
                ),
                10.5,
                DIM,
            )
            .into(),
        );
        let card = container(Column::with_children(body).spacing(7))
            .width(Length::Fixed(560.0))
            .padding([14, 16])
            .style(|t: &Theme| {
                let mut st = card(t);
                st.background = Some(Background::Color(hex(0x0A, 0x0D, 0x15)));
                st
            });
        let scrim = iced::widget::mouse_area(
            container(Space::new().width(Length::Fill).height(Length::Fill)).style(
                |_t: &Theme| container::Style {
                    background: Some(Background::Color(Color::from_rgba(0.0, 0.0, 0.0, 0.62))),
                    ..Default::default()
                },
            ),
        )
        .on_press(Msg::PickerClose);
        Stack::with_children(vec![
            scrim.into(),
            container(card)
                .width(Length::Fill)
                .height(Length::Fill)
                .center_x(Length::Fill)
                .center_y(Length::Fill)
                .into(),
        ])
        .width(Length::Fill)
        .height(Length::Fill)
        .into()
    }

    /// The side panel: the app's own sections, plus a new-conversation row. Its
    /// width, radii and spacing come from the design sheet; the structure is here.
    /// 8 px grab strips on the four edges and 12 px at the corners, mapped to
    /// window::drag_resize. With no caption the window has no visible frame, so
    /// without these the edges feel dead even though Windows still resizes them.
    fn resize_layer<'a>(&'a self) -> Element<'a, Msg> {
        use iced::window::Direction;
        let strip = |w: Length, h: Length, d: Direction| -> Element<'a, Msg> {
            iced::widget::mouse_area(Space::new().width(w).height(h))
                .on_press(Msg::Resize(d))
                .into()
        };
        let fill = Length::Fill;
        let col = column![
            row![
                strip(Length::Fixed(12.0), Length::Fixed(12.0), Direction::NorthWest),
                strip(fill, Length::Fixed(8.0), Direction::North),
                strip(Length::Fixed(12.0), Length::Fixed(12.0), Direction::NorthEast),
            ]
            .height(Length::Fixed(12.0)),
            row![
                strip(Length::Fixed(8.0), fill, Direction::West),
                Space::new().width(fill).height(fill),
                strip(Length::Fixed(8.0), fill, Direction::East),
            ]
            .height(fill),
            row![
                strip(Length::Fixed(12.0), Length::Fixed(12.0), Direction::SouthWest),
                strip(fill, Length::Fixed(8.0), Direction::South),
                strip(Length::Fixed(12.0), Length::Fixed(12.0), Direction::SouthEast),
            ]
            .height(Length::Fixed(12.0)),
        ]
        .width(fill)
        .height(fill);
        col.into()
    }

    fn side_panel<'a>(&'a self) -> Element<'a, Msg> {
        // The panel as the picture has it: a floating card with its own header, rows
        // whose mark sits at the far edge, and one chip at the bottom. No search until
        // search is real, and the chip names where the data lives, not who he is.
        let rtl = self.align() == Alignment::End;
        let names = [
            (0usize, self.t("المحادثة", "Chat"), 0usize),
            (1, self.t("مساحة العمل", "Workspace"), 0usize),
            (2, self.t("المفاتيح", "Keys"), 1),
            (3, self.t("السجل", "Logs"), 3),
            (4, self.t("الإعدادات", "Settings"), 4),
        ];
        let mut rows: Vec<Element<'a, Msg>> = Vec::new();

        // Header: the mark, the name, and the way out.
        let logo = container(say_colored("C", 11.0, Color::WHITE))
            .width(Length::Fixed(20.0))
            .height(Length::Fixed(20.0))
            .align_x(Alignment::Center)
            .align_y(Alignment::Center)
            .style(|_t: &Theme| container::Style {
                background: Some(Background::Color(Color::from_rgba(0.498, 0.847, 0.784, 0.22))),
                border: Border { radius: 10.0.into(), ..Default::default() },
                ..Default::default()
            });
        let title = say_colored("Continuum", 14.5, Color::WHITE);
        let close = button(say_colored("✕", 12.0, DIM))
            .padding([4, 8])
            .style(bare)
            .on_press(Msg::PanelToggle);
        let head: Element<'a, Msg> = if rtl {
            row![close, Space::new().width(Length::Fill), title, Space::new().width(8), logo]
                .align_y(Alignment::Center)
                .into()
        } else {
            row![logo, Space::new().width(8), title, Space::new().width(Length::Fill), close]
                .align_y(Alignment::Center)
                .into()
        };
        rows.push(container(head).height(Length::Fixed(36.0)).into());

        // Five rows, 38 tall, mark at the far edge.
        for (k, (mark, name, idx)) in names.iter().enumerate() {
            let on = self.tab == *idx && k > 0;
            let icon = nav_icon(*mark, on);
            let label = say_colored(name, 14.5, if on { Color::WHITE } else { DIM });
            let inner: Element<'a, Msg> = if rtl {
                row![
                    Space::new().width(Length::Fill),
                    label,
                    Space::new().width(10),
                    icon,
                ]
                .align_y(Alignment::Center)
                .into()
            } else {
                row![
                    icon,
                    Space::new().width(10),
                    label,
                    Space::new().width(Length::Fill),
                ]
                .align_y(Alignment::Center)
                .into()
            };
            rows.push(
                button(inner)
                    .padding([7, 10])
                    .width(Length::Fill)
                    .height(Length::Fixed(38.0))
                    .style(if on { nav_active } else { nav_row })
                    .on_press(Msg::Tab(*idx))
                    .into(),
            );
        }

        // The chip: where the data lives, inside the card's foot. No name in it.
        rows.push(Space::new().height(Length::Fill).into());
        rows.push(hairline(0.06));
        rows.push(
            container(
                row![
                    container(Space::new().width(18.0).height(18.0)).style(|_t: &Theme| {
                        container::Style {
                            background: Some(Background::Color(Color::from_rgba(0.31, 0.61, 0.98, 0.45))),
                            border: Border { radius: 9.0.into(), ..Default::default() },
                            ..Default::default()
                        }
                    }),
                    Space::new().width(8),
                    say_colored(&self.t("محلي", "Local"), 12.0, DIM),
                ]
                .align_y(Alignment::Center),
            )
            .width(Length::Fill)
            .align_x(if rtl { Alignment::End } else { Alignment::Start })
            .into(),
        );

        let col = Column::with_children(rows)
            .spacing(3)
            .width(Length::Fill)
            .height(Length::Fill)
            .align_x(self.align());
        container(col)
            .width(Length::Fixed(300.0 * ease(self.panel_k.v)))
            .height(Length::Fill)
            .max_height(f32::INFINITY)
            .padding(iced::Padding { top: 12.0, right: 12.0, bottom: 12.0, left: 12.0 })
            .style(|_t: &Theme| container::Style {
                background: Some(Background::Color(PANEL_1)),
                border: Border {
                    radius: R_CARD.into(),
                    width: 1.0,
                    color: Color::from_rgba(1.0, 1.0, 1.0, 0.08),
                },
                shadow: iced::Shadow {
                    color: Color::from_rgba(0.0, 0.0, 0.0, 0.45),
                    offset: iced::Vector::new(0.0, 6.0),
                    blur_radius: 24.0,
                },
                ..Default::default()
            })
            .into()
    }

    fn view(&self) -> Element<'_, Msg> {
        set_text_fade(ease(self.fade.v));
        if std::env::var("PROTO_CAL").is_ok() {
            return self.cal_view();
        }
        if self.emit_test {
            return self.emit_test_view();
        }
        // The approved shell runs right to left: الرسم is rightmost, so the
        // buttons are pushed left to right in reverse order.
        // Tab order mirrors with the language: Arabic starts at the right,
        // English at the left, and the whole strip moves with it.
        let names = [
            (self.t("المساحة", "Workspace"), 0usize),
            (self.t("المفاتيح", "Keys"), 1),
            (self.t("الساحة", "Arena"), 2),
            (self.t("السجل", "Logs"), 3),
            (self.t("الإعدادات", "Settings"), 4),
        ];
        let mut ordered: Vec<(String, usize)> = names.to_vec();
        if !self.rtl() {
            ordered.reverse();
        }
        // No tab strip: navigation lives in the side panel. The band is the panel
        // control, the mark as the drag handle, and the window controls at the right.
        let bar_count = if self.panel_open { 2 } else { 3 };
        let mut bars: Vec<Element<'_, Msg>> = Vec::new();
        for _ in 0..bar_count {
            bars.push(
                container(Space::new().width(15).height(1.6))
                    .style(|_t: &Theme| container::Style {
                        background: Some(Background::Color(Color::WHITE)),
                        ..Default::default()
                    })
                    .into(),
            );
        }
        let panel_icon = Column::with_children(bars)
            .spacing(3)
            .width(Length::Fixed(15.0))
            .align_x(Alignment::Center);
        let panel_btn = button(panel_icon)
            .padding([6, 9])
            .style(ghost_glass)
            .on_press(Msg::PanelToggle);

        let mark = iced::widget::mouse_area(say("Continuum", 17.0))
            .on_press(Msg::Drag)
            .on_double_click(Msg::Max);

        let mut controls: Vec<Element<'_, Msg>> = Vec::new();
        controls.push(
            button(say("—", 13.0))
                .padding([2, 9])
                .style(ghost_glass)
                .on_press(Msg::Min)
                .into(),
        );
        controls.push(
            button(say("▢", 12.0))
                .padding([2, 9])
                .style(ghost_glass)
                .on_press(Msg::Max)
                .into(),
        );
        controls.push(
            button(say_colored("✕", 13.0, Color::from_rgb(0.95, 0.45, 0.45)))
                .padding([2, 9])
                .style(ghost_glass)
                .on_press(Msg::Close)
                .into(),
        );
        let control_row = Row::with_children(controls)
            .spacing(4)
            .align_y(Alignment::Center);
        let header = row![
            panel_btn,
            Space::new().width(10),
            mark,
            Space::new().width(Length::Fill),
            control_row
        ]
        .align_y(Alignment::Center);

        let items = match self.tab {
            0 => self.workspace_tab(),
            1 => self.keys_tab_live(),
            2 => self.arena_tab(),
            3 => self.logs_tab(),
            _ => self.settings_tab(),
        };
        let form = Column::with_children(items)
            .spacing(7)
            .width(Length::Fill)
            .align_x(Alignment::End);
        // Settings is the longest screen in the app. A form that runs past the
        // panel edge leaves its last row half-readable, so this tab scrolls and
        // every row can be reached at the smallest window the app allows.
        // Settings fits on the page now that the key list scrolls inside its own
        // card, so the page itself does not scroll and nothing clips at the edge.
        let body: Element<'_, Msg> = form.into();

        // The footer line was removed on his instruction: it said nothing and took a row.
        let footer = self.side(Space::new().height(0));

        let panel_k = self.panel.v;
        // The 44 px band is an overlay: content scrolls under it, it reserves no strip.
        let header_card = container(header)
            .height(Length::Fixed(44.0))
            .width(Length::Fill)
            .padding([0, 14])
            .align_y(iced::Alignment::Center);
        let enter = (1.0 - ease(self.slide.v)) * 26.0;
        // No second card: the window edge is the only frame. Content sits on the
        // same surface as the band and the glass shows in the margins.
        // The drawer pushes the page body, not the header: the composer must never
        // sit under it, and the panel toggle must stay where the pointer left it.
        let drawer_shift = 344.0 * ease(self.panel_k.v);
        let body_card = container(column![Space::new().height(enter), body])
            .width(Length::Fill)
            .height(Length::Fill)
            .padding(iced::Padding {
                top: 0.0,
                right: 0.0,
                bottom: 0.0,
                left: drawer_shift,
            });
        let shell = column![header_card, body_card, footer]
            .spacing(10)
            .width(Length::Fill)
            .height(Length::Fill)
            .padding(iced::Padding { top: 0.0, right: 0.0, bottom: 24.0, left: 0.0 });
        // The side panel. The structure is here and the content is the app's own
        // sections; the design sheet fills in widths, radii and spacing.
        // The panel is an overlay: it comes out of the control's edge, pushes nothing
        // and dims nothing. Left in Arabic, right in English.
        let shell: Element<'_, Msg> = if self.panel_open {
            let anchor = Alignment::Start;
            // The drawer starts under the header so it never paints over the title.
            let overlay = container(
                Column::with_children(vec![
                    Space::new().height(Length::Fixed(48.0)).into(),
                    self.side_panel(),
                ])
                .width(Length::Fill)
                .height(Length::Fill),
            )
                .width(Length::Fill)
                .height(Length::Fill)
                .align_x(anchor)
                .align_y(iced::Alignment::Start)
                .padding(iced::Padding {
                    top: 8.0,
                    right: 8.0,
                    bottom: 8.0,
                    left: 8.0,
                });
            // The stack measures to its largest child; the base is forced to fill so
            // the overlay is measured against the window, not against the content.
            iced::widget::Stack::new()
                .push(container(shell).width(Length::Fill).height(Length::Fill))
                .push(self.resize_layer())
                .push(overlay)
                .into()
        } else {
            iced::widget::Stack::new()
                .push(shell)
                .push(self.resize_layer())
                .into()
        };

        let base = container(Space::new().width(Length::Fill).height(Length::Fill)).style(bg_base);
        let tint = container(Space::new().width(Length::Fill).height(Length::Fill)).style(bg_tint);
        let teal = container(Space::new().width(Length::Fill).height(Length::Fill)).style(bg_teal);
        let violet = container(Space::new().width(Length::Fill).height(Length::Fill)).style(bg_violet);
        // Full bleed: 0 inset on all four sides. The only things at the boundary
        // are the 1 px hairline and the 10 px radius the app clips itself.
        // 16 px of gutter on every side, the same on every page: Logs set the
        // standard, so the rest match it. The surface paints its own base so no
        // bare window colour can show as a strip at the bottom.
        let content = container(shell)
            .width(Length::Fill)
            .height(Length::Fill)
            .padding(16)
            .style(|_t: &Theme| container::Style {
                background: Some(Background::Color(Color::from_rgba(G_BG, G_BG, G_BG, 0.76))),
                border: Border {
                    radius: 10.0.into(),
                    width: 1.0,
                    color: Color::from_rgba(1.0, 1.0, 1.0, 0.10),
                },
                ..Default::default()
            });

        let mut layers: Vec<Element<'_, Msg>> = Vec::new();
        layers.push(base.into());
        layers.push(tint.into());
        layers.push(teal.into());
        layers.push(violet.into());
        layers.push(content.into());
        if self.picker.open {
            layers.push(self.picker_overlay());
        }
        Stack::with_children(layers)
        .width(Length::Fill)
        .height(Length::Fill)
        .into()
    }
}

// ---------------------------------------------------------------------------
// Markdown, rendered in the file rather than by a library.
//
// The model answers in headings, lists, tables and fenced code. Painting that
// as raw text is unreadable, so the reply is parsed into blocks here and each
// block is laid out as its own widget. Anything the parser does not recognise
// falls through as a plain paragraph, so a malformed answer still reads.
// ---------------------------------------------------------------------------

#[derive(Clone)]
enum MdBlock {
    Head(usize, String),
    Para(String),
    Code(String),
    Items(Vec<(String, String, usize)>),
    Quote(String),
    Table(Vec<String>, Vec<Vec<String>>),
    Rule,
}

fn md_is_table_sep(line: &str) -> bool {
    let t = line.trim();
    if !t.contains('-') || !t.contains('|') {
        return false;
    }
    t.chars()
        .all(|c| c == '|' || c == '-' || c == ':' || c == ' ' || c == '\t')
}

fn md_cells(line: &str) -> Vec<String> {
    let t = line.trim();
    let t = t.strip_prefix('|').unwrap_or(t);
    let t = t.strip_suffix('|').unwrap_or(t);
    t.split('|').map(|c| c.trim().to_string()).collect()
}

fn md_parse(src: &str) -> Vec<MdBlock> {
    let norm = src.replace("\r\n", "\n");
    let lines: Vec<&str> = norm.split('\n').collect();
    let mut out: Vec<MdBlock> = Vec::new();
    let mut i = 0usize;
    let mut para: Vec<String> = Vec::new();

    fn flush(para: &mut Vec<String>, out: &mut Vec<MdBlock>) {
        if !para.is_empty() {
            out.push(MdBlock::Para(para.join(" ")));
            para.clear();
        }
    }

    while i < lines.len() {
        let raw = lines[i];
        let line = raw.trim_end();
        let t = line.trim();

        // fenced code
        if t.starts_with("```") {
            flush(&mut para, &mut out);
            let mut body: Vec<String> = Vec::new();
            i += 1;
            while i < lines.len() && !lines[i].trim().starts_with("```") {
                body.push(lines[i].trim_end().to_string());
                i += 1;
            }
            i += 1;
            out.push(MdBlock::Code(body.join("\n")));
            continue;
        }

        if t.is_empty() {
            flush(&mut para, &mut out);
            i += 1;
            continue;
        }

        // rule
        let only = |c: char| t.chars().all(|x| x == c || x == ' ');
        if t.len() >= 3 && (only('-') || only('*') || only('_')) && !t.contains('|') {
            flush(&mut para, &mut out);
            out.push(MdBlock::Rule);
            i += 1;
            continue;
        }

        // heading
        if t.starts_with('#') {
            let level = t.chars().take_while(|c| *c == '#').count();
            let rest = t[level..].trim();
            if level <= 6 && !rest.is_empty() {
                flush(&mut para, &mut out);
                out.push(MdBlock::Head(level, rest.trim_end_matches('#').trim().to_string()));
                i += 1;
                continue;
            }
        }

        // table: a header line with pipes, then a separator line
        if t.contains('|') && i + 1 < lines.len() && md_is_table_sep(lines[i + 1]) {
            flush(&mut para, &mut out);
            let header = md_cells(t);
            let mut rows: Vec<Vec<String>> = Vec::new();
            i += 2;
            while i < lines.len() && lines[i].contains('|') && !lines[i].trim().is_empty() {
                let mut cells = md_cells(lines[i]);
                cells.resize(header.len(), String::new());
                rows.push(cells);
                i += 1;
            }
            out.push(MdBlock::Table(header, rows));
            continue;
        }

        // quote
        if t.starts_with('>') {
            flush(&mut para, &mut out);
            let mut body: Vec<String> = Vec::new();
            while i < lines.len() && lines[i].trim().starts_with('>') {
                body.push(lines[i].trim().trim_start_matches('>').trim().to_string());
                i += 1;
            }
            out.push(MdBlock::Quote(body.join(" ")));
            continue;
        }

        // list item (bullet or number)
        let bullet = t.starts_with("- ") || t.starts_with("* ") || t.starts_with("+ ");
        let numbered = {
            let digits: String = t.chars().take_while(|c| c.is_ascii_digit()).collect();
            !digits.is_empty()
                && (t[digits.len()..].starts_with(". ") || t[digits.len()..].starts_with(") "))
        };
        if bullet || numbered {
            flush(&mut para, &mut out);
            let mut items: Vec<(String, String, usize)> = Vec::new();
            let mut n = 1usize;
            while i < lines.len() {
                let raw_lt = lines[i];
                let indent = raw_lt.len() - raw_lt.trim_start().len();
                let depth = (indent / 2).min(3);
                let lt = lines[i].trim();
                let b = lt.starts_with("- ") || lt.starts_with("* ") || lt.starts_with("+ ");
                let digits: String = lt.chars().take_while(|c| c.is_ascii_digit()).collect();
                let num = !digits.is_empty()
                    && (lt[digits.len()..].starts_with(". ") || lt[digits.len()..].starts_with(") "));
                if b {
                    items.push((String::from("•"), lt[2..].trim().to_string(), depth));
                } else if num {
                    let mark = digits.clone();
                    items.push((format!("{}.", mark), lt[digits.len() + 2..].trim().to_string(), depth));
                } else if lt.is_empty() {
                    break;
                } else if let Some(last) = items.last_mut() {
                    // a wrapped line belongs to the item above it
                    last.1.push(' ');
                    last.1.push_str(lt);
                }
                n += 1;
                i += 1;
            }
            let _ = n;
            out.push(MdBlock::Items(items));
            continue;
        }

        para.push(t.to_string());
        i += 1;
    }
    flush(&mut para, &mut out);
    out
}

/// One column separator: a hairline that runs the full height of the row it
/// sits in. Drawn inside the row, so it can never widen the table.
fn col_rule(alpha: f32) -> Element<'static, Msg> {
    container(Space::new().width(1).height(Length::Fill))
        .width(Length::Fixed(1.0))
        .height(Length::Fill)
        .style(move |_t: &Theme| container::Style {
            background: Some(Background::Color(Color::from_rgba(1.0, 1.0, 1.0, alpha))),
            ..Default::default()
        })
        .into()
}

/// Whether this desktop can show a real file dialog. On Windows it always can.
/// On Linux the dialog goes through the desktop portal, so the portal has to be
/// there; without it the shell keeps its own file list rather than opening a
/// button that does nothing.

// ---- Update check --------------------------------------------------------
// The repo publishes no releases and no tags, so there is no version number to
// compare against. What can be said honestly: this binary carries the time it
// was built, the repo's newest commit on main carries its own time, and the
// screen compares the two. It never says "up to date", because nothing here can
// prove that.
const UPDATE_URL: &str = "https://api.github.com/repos/3mr10aa/Continuum/commits?per_page=1";

#[derive(Clone, Debug)]
struct UpdateInfo {
    sha: String,
    when_iso: String,
    when_epoch: i64,
    subject: String,
}

#[derive(Clone, Debug)]
enum UpdateState {
    Idle,
    Checking,
    Ready(UpdateInfo),
    Failed(String),
}

fn build_stamp() -> i64 {
    option_env!("CONTINUUM_BUILD_STAMP")
        .and_then(|s| s.trim().parse::<i64>().ok())
        .unwrap_or(0)
}

fn days_from_civil(y: i64, m: i64, d: i64) -> i64 {
    let y = if m <= 2 { y - 1 } else { y };
    let era = if y >= 0 { y } else { y - 399 } / 400;
    let yoe = y - era * 400;
    let mp = (m + 9) % 12;
    let doy = (153 * mp + 2) / 5 + d - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    era * 146097 + doe - 719468
}

fn civil_from_days(z: i64) -> (i64, i64, i64) {
    let z = z + 719468;
    let era = if z >= 0 { z } else { z - 146096 } / 146097;
    let doe = z - era * 146097;
    let yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365;
    let y = yoe + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    (if m <= 2 { y + 1 } else { y }, m, d)
}

/// Seconds since the epoch for `2026-12-11T12:48:22Z`. Anything else is None,
/// which the screen reports rather than guessing.
fn iso_to_epoch(s: &str) -> Option<i64> {
    let s = s.trim();
    if s.len() < 19 {
        return None;
    }
    let y: i64 = s.get(0..4)?.parse().ok()?;
    let mo: i64 = s.get(5..7)?.parse().ok()?;
    let d: i64 = s.get(8..10)?.parse().ok()?;
    let h: i64 = s.get(11..13)?.parse().ok()?;
    let mi: i64 = s.get(14..16)?.parse().ok()?;
    let se: i64 = s.get(17..19)?.parse().ok()?;
    Some(days_from_civil(y, mo, d) * 86400 + h * 3600 + mi * 60 + se)
}

fn epoch_label(e: i64) -> String {
    let days = e.div_euclid(86400);
    let rem = e.rem_euclid(86400);
    let (y, m, d) = civil_from_days(days);
    format!(
        "{:04}-{:02}-{:02} {:02}:{:02} UTC",
        y,
        m,
        d,
        rem / 3600,
        (rem % 3600) / 60
    )
}

/// One GET to the repo's commits endpoint. Every failure comes back as a string
/// the screen shows as-is, because "could not check" must never look like "ok".
fn fetch_latest_commit() -> Result<UpdateInfo, String> {
    let agent = ureq::AgentBuilder::new()
        .timeout_connect(std::time::Duration::from_secs(6))
        .timeout_read(std::time::Duration::from_secs(10))
        .user_agent("continuum-shell")
        .build();
    let resp = agent
        .get(UPDATE_URL)
        .set("Accept", "application/vnd.github+json")
        .call();
    match resp {
        Ok(r) => {
            let body = r
                .into_string()
                .map_err(|e| format!("read failed: {e}"))?;
            parse_commit(&body)
        }
        Err(ureq::Error::Status(code, r)) => {
            let left = r.header("x-ratelimit-remaining").unwrap_or("-");
            let reset = r
                .header("x-ratelimit-reset")
                .and_then(|v| v.parse::<i64>().ok())
                .map(epoch_label)
                .unwrap_or_else(|| String::from("-"));
            Err(format!(
                "HTTP {code} · rate limit left {left} · resets {reset}"
            ))
        }
        Err(ureq::Error::Transport(t)) => Err(format!("network: {t}")),
    }
}

fn parse_commit(body: &str) -> Result<UpdateInfo, String> {
    let v: serde_json::Value =
        serde_json::from_str(body).map_err(|e| format!("not JSON: {e}"))?;
    let first = v
        .as_array()
        .and_then(|a| a.first())
        .ok_or_else(|| String::from("no commits came back"))?;
    let sha = first
        .get("sha")
        .and_then(|x| x.as_str())
        .unwrap_or("")
        .to_string();
    let when_iso = first
        .get("commit")
        .and_then(|c| c.get("committer"))
        .and_then(|c| c.get("date"))
        .and_then(|x| x.as_str())
        .unwrap_or("")
        .to_string();
    let full = first
        .get("commit")
        .and_then(|c| c.get("message"))
        .and_then(|x| x.as_str())
        .unwrap_or("");
    let subject = full.lines().next().unwrap_or("").to_string();
    let when_epoch =
        iso_to_epoch(&when_iso).ok_or_else(|| format!("unreadable date: {when_iso}"))?;
    Ok(UpdateInfo {
        sha,
        when_iso,
        when_epoch,
        subject,
    })
}


// ---- Local voice: whisper.cpp compiled into this binary ------------------
// No key, no network, no provider. The model file is the only thing that has to
// be on the machine, and Settings says which one is loaded and how big it is.

// ---- The model file: fetched once, hash-checked, kept on the machine ------
// Two sizes are offered. q8_0 is the default because accuracy is the binding
// constraint on his Arabic; q5_0 is the low-memory choice and the line next to it
// says it may cost accuracy.
const MODEL_BASE: &str = "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/";
#[derive(Clone, Copy)]
struct ModelChoice {
    file: &'static str,
    sha256: &'static str,
    bytes: u64,
    label_ar: &'static str,
    label_en: &'static str,
}
const LADDER: [ModelChoice; 1] = [
    // One model, the one measured on his own clips: q5_0, 574 MB, 21.6% pooled
    // word error. q8_0 is 300 MB bigger and measured worse (36.1% at q4_0, 21.6%
    // at q5_0, and the bigger file buys nothing he can hear).
    ModelChoice {
        file: "ggml-large-v3-turbo-q5_0.bin",
        sha256: "394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2",
        bytes: 574_041_195,
        label_ar: "q5_0",
        label_en: "q5_0",
    },
];

/// Word error measured on Amr's own clips, read from `models/measurements.json`,
/// which `tools/measure-voice.sh` writes. A rung with no entry says "not measured"
/// - it never borrows another rung's number.
fn measured_wer(file: &str) -> Option<f64> {
    let path = model_dir().join("measurements.json");
    let text = std::fs::read_to_string(path).ok()?;
    let v: serde_json::Value = serde_json::from_str(&text).ok()?;
    v.get(file)?.get("wer")?.as_f64()
}

fn model_dir() -> std::path::PathBuf {
    prefs_path().with_file_name("models")
}

/// Fetches one model into the model directory, hashing as it writes. The file is
/// written as `.part` and only renamed when the hash matches, so a truncated or
/// tampered download can never be picked up as a model.
fn download_model(c: &ModelChoice, prog: &std::sync::Arc<std::sync::Mutex<(u64, u64)>>) -> Result<String, String> {
    use sha2::Digest;
    let dir = model_dir();
    std::fs::create_dir_all(&dir).map_err(|e| format!("could not make {}: {e}", dir.display()))?;
    let dest = dir.join(c.file);
    let part = dir.join(format!("{}.part", c.file));
    let url = format!("{MODEL_BASE}{}", c.file);
    let agent = ureq::AgentBuilder::new()
        .timeout_connect(std::time::Duration::from_secs(15))
        .timeout_read(std::time::Duration::from_secs(60))
        .build();
    let resp = agent
        .get(&url)
        .call()
        .map_err(|e| format!("download failed: {e}"))?;
    let mut hasher = sha2::Sha256::new();
    let mut out = std::fs::File::create(&part).map_err(|e| format!("{e}"))?;
    let mut reader = resp.into_reader();
    let mut buf = vec![0u8; 65536];
    let mut done: u64 = 0;
    loop {
        let n = std::io::Read::read(&mut reader, &mut buf).map_err(|e| format!("{e}"))?;
        if n == 0 {
            break;
        }
        use std::io::Write;
        out.write_all(&buf[..n]).map_err(|e| format!("{e}"))?;
        hasher.update(&buf[..n]);
        done += n as u64;
        *prog.lock().unwrap() = (done, c.bytes);
    }
    use std::io::Write;
    out.flush().ok();
    drop(out);
    let got: String = hasher
        .finalize()
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect();
    if got != c.sha256 {
        let _ = std::fs::remove_file(&part);
        return Err(format!("hash mismatch: expected {}, got {}", c.sha256, got));
    }
    std::fs::rename(&part, &dest).map_err(|e| format!("{e}"))?;
    Ok(dest.to_string_lossy().to_string())
}

fn whisper_model_path() -> std::path::PathBuf {
    if let Ok(p) = std::env::var("CONTINUUM_WHISPER_MODEL") {
        return p.into();
    }
    if let Ok(p) = std::env::var("CONTINUUM_WHISPER_MODEL_FILE") {
        return model_dir().join(p);
    }
    model_dir().join(LADDER[0].file)
}

fn model_state() -> (bool, u64, String) {
    let path = whisper_model_path();
    match std::fs::metadata(&path) {
        Ok(m) if m.is_file() => (true, m.len(), path.to_string_lossy().to_string()),
        _ => (false, 0, path.to_string_lossy().to_string()),
    }
}

/// Reads a 16 kHz mono-ish WAV into the f32 samples whisper wants. Anything else
/// is refused with the reason rather than guessed at.
fn wav_to_pcm(path: &std::path::Path) -> Result<Vec<f32>, String> {
    let b = std::fs::read(path).map_err(|e| format!("read failed: {e}"))?;
    if b.len() < 44 || &b[0..4] != b"RIFF" || &b[8..12] != b"WAVE" {
        return Err(String::from("not a WAV file (convert to 16 kHz mono WAV)"));
    }
    let mut i = 12usize;
    let mut channels = 1u16;
    let mut rate = 16000u32;
    let mut bits = 16u16;
    let mut data: Option<(usize, usize)> = None;
    while i + 8 <= b.len() {
        let id = &b[i..i + 4];
        let sz = u32::from_le_bytes([b[i + 4], b[i + 5], b[i + 6], b[i + 7]]) as usize;
        let body = i + 8;
        if id == b"fmt " && body + 16 <= b.len() {
            channels = u16::from_le_bytes([b[body + 2], b[body + 3]]);
            rate = u32::from_le_bytes([b[body + 4], b[body + 5], b[body + 6], b[body + 7]]);
            bits = u16::from_le_bytes([b[body + 14], b[body + 15]]);
        } else if id == b"data" {
            data = Some((body, sz.min(b.len().saturating_sub(body))));
            break;
        }
        i = body + sz + (sz & 1);
    }
    let (start, len) = data.ok_or_else(|| String::from("no data chunk in the WAV"))?;
    if bits != 16 {
        return Err(format!("{bits}-bit WAV; 16-bit PCM only"));
    }
    let ch = channels.max(1) as usize;
    let mut mono: Vec<f32> = Vec::with_capacity(len / 2 / ch);
    let mut k = start;
    while k + 2 * ch <= start + len {
        let mut acc = 0f32;
        for c in 0..ch {
            let o = k + c * 2;
            acc += i16::from_le_bytes([b[o], b[o + 1]]) as f32 / 32768.0;
        }
        mono.push(acc / ch as f32);
        k += 2 * ch;
    }
    if rate == 16000 {
        return Ok(mono);
    }
    // Linear resample to 16 kHz. Good enough to be understood; not a filter.
    let ratio = rate as f64 / 16000.0;
    let out_len = ((mono.len() as f64) / ratio) as usize;
    let mut out = Vec::with_capacity(out_len);
    for n in 0..out_len {
        let x = n as f64 * ratio;
        let i0 = x.floor() as usize;
        let frac = (x - i0 as f64) as f32;
        let a = mono.get(i0).copied().unwrap_or(0.0);
        let bb = mono.get(i0 + 1).copied().unwrap_or(a);
        out.push(a + (bb - a) * frac);
    }
    Ok(out)
}

// ---- Microphone capture ---------------------------------------------------
// A cpal Stream is not Send, so it never enters the app state: a thread owns the
// device, collects samples, and writes a 16 kHz mono WAV when it is told to stop
// or when it hits the maximum length. The path (or the reason it failed) lands in
// the shared slot the app polls.

fn rec_dir() -> std::path::PathBuf {
    let dir = prefs_path().with_file_name("data");
    let _ = std::fs::create_dir_all(&dir);
    dir
}

fn start_capture(
    stop: std::sync::mpsc::Receiver<()>,
    out: std::sync::Arc<std::sync::Mutex<Option<Result<String, String>>>>,
    max_secs: u64,
) {
    std::thread::spawn(move || {
        let r = capture_blocking(stop, max_secs);
        *out.lock().unwrap() = Some(r);
    });
}

fn capture_blocking(
    stop: std::sync::mpsc::Receiver<()>,
    max_secs: u64,
) -> Result<String, String> {
    use cpal::traits::{DeviceTrait, HostTrait, StreamTrait};
    let host = cpal::default_host();
    let device = host
        .default_input_device()
        .ok_or_else(|| String::from("مفيش ميكروفون على الجهاز. / no microphone on this machine."))?;
    let supported = device
        .default_input_config()
        .map_err(|e| format!("could not read the microphone's format: {e}"))?;
    let rate = supported.sample_rate().0;
    let channels = supported.channels() as usize;
    let format = supported.sample_format();
    let cfg: cpal::StreamConfig = supported.into();

    let buf: std::sync::Arc<std::sync::Mutex<Vec<f32>>> =
        std::sync::Arc::new(std::sync::Mutex::new(Vec::new()));
    let err_slot: std::sync::Arc<std::sync::Mutex<Option<String>>> =
        std::sync::Arc::new(std::sync::Mutex::new(None));

    let b = buf.clone();
    let e = err_slot.clone();
    let on_err = move |err: cpal::StreamError| {
        *e.lock().unwrap() = Some(format!("{err}"));
    };
    let stream = match format {
        cpal::SampleFormat::F32 => {
            let b = b.clone();
            device.build_input_stream(
                &cfg,
                move |data: &[f32], _: &cpal::InputCallbackInfo| {
                    b.lock().unwrap().extend_from_slice(data);
                },
                on_err,
                None,
            )
        }
        cpal::SampleFormat::I16 => {
            let b = b.clone();
            device.build_input_stream(
                &cfg,
                move |data: &[i16], _: &cpal::InputCallbackInfo| {
                    let mut v = b.lock().unwrap();
                    v.extend(data.iter().map(|s| *s as f32 / 32768.0));
                },
                on_err,
                None,
            )
        }
        cpal::SampleFormat::U16 => {
            let b = b.clone();
            device.build_input_stream(
                &cfg,
                move |data: &[u16], _: &cpal::InputCallbackInfo| {
                    let mut v = b.lock().unwrap();
                    v.extend(data.iter().map(|s| (*s as f32 - 32768.0) / 32768.0));
                },
                on_err,
                None,
            )
        }
        other => return Err(format!("the microphone's sample format is not supported: {other:?}")),
    }
    .map_err(|e| format!("could not open the microphone: {e}"))?;
    stream
        .play()
        .map_err(|e| format!("could not start the microphone: {e}"))?;

    let started = std::time::Instant::now();
    loop {
        if stop.recv_timeout(std::time::Duration::from_millis(80)).is_ok() {
            break;
        }
        if started.elapsed().as_secs() >= max_secs {
            break;
        }
        if err_slot.lock().unwrap().is_some() {
            break;
        }
    }
    drop(stream);
    if let Some(e) = err_slot.lock().unwrap().take() {
        return Err(format!("the microphone stopped: {e}"));
    }
    let raw = buf.lock().unwrap().clone();
    if raw.is_empty() {
        return Err(String::from(
            "الميكروفون مالوش صوت. / the microphone produced no sound.",
        ));
    }
    let mono: Vec<f32> = if channels > 1 {
        raw.chunks(channels)
            .map(|c| c.iter().sum::<f32>() / channels as f32)
            .collect()
    } else {
        raw
    };
    let pcm = resample_to_16k(&mono, rate);
    let path = rec_dir().join(format!(
        "rec-{}.wav",
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_secs())
            .unwrap_or(0)
    ));
    write_wav_16k(&path, &pcm)?;
    Ok(path.to_string_lossy().to_string())
}

/// Linear resampling to the 16 kHz whisper wants. The device usually runs at
/// 44.1 or 48 kHz; the arithmetic is a few samples of error, which the model
/// does not notice and which is honest about what it is.
fn resample_to_16k(input: &[f32], from: u32) -> Vec<f32> {
    if from == 16_000 {
        return input.to_vec();
    }
    let ratio = 16_000.0f32 / from as f32;
    let n = (input.len() as f32 * ratio) as usize;
    let mut out = Vec::with_capacity(n);
    for i in 0..n {
        let src = i as f32 / ratio;
        let i0 = src.floor() as usize;
        let frac = src - i0 as f32;
        let a = *input.get(i0).unwrap_or(&0.0);
        let b = *input.get(i0 + 1).unwrap_or(&a);
        out.push(a + (b - a) * frac);
    }
    out
}

/// 44-byte RIFF header, mono, 16-bit, 16 kHz - the shape wav_to_pcm accepts.
fn write_wav_16k(path: &std::path::Path, samples: &[f32]) -> Result<(), String> {
    use std::io::Write;
    let data_len = samples.len() * 2;
    let mut f = std::fs::File::create(path).map_err(|e| format!("could not write the recording: {e}"))?;
    let mut h: Vec<u8> = Vec::with_capacity(44);
    h.extend_from_slice(b"RIFF");
    h.extend_from_slice(&((36 + data_len) as u32).to_le_bytes());
    h.extend_from_slice(b"WAVEfmt ");
    h.extend_from_slice(&16u32.to_le_bytes());
    h.extend_from_slice(&1u16.to_le_bytes()); // PCM
    h.extend_from_slice(&1u16.to_le_bytes()); // mono
    h.extend_from_slice(&16_000u32.to_le_bytes());
    h.extend_from_slice(&(16_000u32 * 2).to_le_bytes());
    h.extend_from_slice(&2u16.to_le_bytes());
    h.extend_from_slice(&16u16.to_le_bytes());
    h.extend_from_slice(b"data");
    h.extend_from_slice(&(data_len as u32).to_le_bytes());
    f.write_all(&h).map_err(|e| format!("{e}"))?;
    let mut bytes = Vec::with_capacity(data_len);
    for s in samples {
        let v = (s.clamp(-1.0, 1.0) * 32767.0) as i16;
        bytes.extend_from_slice(&v.to_le_bytes());
    }
    f.write_all(&bytes).map_err(|e| format!("{e}"))?;
    Ok(())
}

fn transcribe(path: String) -> Result<String, String> {
    let (ok, _, model) = model_state();
    if !ok {
        return Err(String::from("no model yet"));
    }
    let pcm = wav_to_pcm(std::path::Path::new(&path))?;
    let ctx = whisper_rs::WhisperContext::new_with_params(
        &model,
        whisper_rs::WhisperContextParameters::default(),
    )
    .map_err(|e| format!("model did not load: {e}"))?;
    let mut state = ctx.create_state().map_err(|e| format!("{e}"))?;
    let mut params = whisper_rs::FullParams::new(whisper_rs::SamplingStrategy::Greedy { best_of: 1 });
    params.set_language(Some("ar"));
    params.set_n_threads(1);
    params.set_print_special(false);
    params.set_print_progress(false);
    params.set_print_realtime(false);
    params.set_print_timestamps(false);
    state.full(params, &pcm).map_err(|e| format!("{e}"))?;
    let n = state.full_n_segments();
    let mut out = String::new();
    for i in 0..n {
        let seg = state
            .get_segment(i)
            .ok_or_else(|| format!("segment {i} missing"))?;
        out.push_str(&seg.to_str().map_err(|e| format!("{e}"))?);
    }
    let out = out.trim().to_string();
    if out.is_empty() {
        return Err(String::from("heard nothing"));
    }
    Ok(out)
}

/// The folder the file list starts in. Windows sets USERPROFILE, not HOME, so a
/// HOME-only fallback landed on "/" and the list came up empty.
fn home_dir() -> String {
    for key in ["HOME", "USERPROFILE"] {
        if let Ok(v) = std::env::var(key) {
            if !v.is_empty() && std::path::Path::new(&v).is_dir() {
                return v;
            }
        }
    }
    if let (Ok(d), Ok(p)) = (std::env::var("HOMEDRIVE"), std::env::var("HOMEPATH")) {
        let full = format!("{d}{p}");
        if std::path::Path::new(&full).is_dir() {
            return full;
        }
    }
    std::env::current_dir()
        .map(|p| p.to_string_lossy().to_string())
        .unwrap_or_else(|_| String::from("."))
}

fn native_dialog_available() -> bool {
    if cfg!(windows) {
        return true;
    }
    std::path::Path::new("/usr/libexec/xdg-desktop-portal").exists()
        || std::path::Path::new("/usr/lib/xdg-desktop-portal").exists()
        || std::path::Path::new("/usr/share/dbus-1/services/org.freedesktop.portal.Desktop.service").exists()
}

fn md_arabic_share(s: &str) -> f32 {
    let mut ar = 0usize;
    let mut all = 0usize;
    for c in s.chars() {
        if c.is_alphabetic() {
            all += 1;
            if is_arabic(c) {
                ar += 1;
            }
        }
    }
    if all == 0 { 0.0 } else { ar as f32 / all as f32 }
}

/// Inline spans: **bold**, *italic*, `code`, [text](url). Anything else is
/// literal, so a stray asterisk costs nothing.
fn md_spans(s: &str, base: Color, size: f32) -> Vec<iced::widget::text::Span<'static, (), iced::Font>> {
    use iced::widget::text::Span;
    let bright = Color::from_rgb(
        (base.r + (1.0 - base.r) * 0.55).min(1.0),
        (base.g + (1.0 - base.g) * 0.55).min(1.0),
        (base.b + (1.0 - base.b) * 0.55).min(1.0),
    );
    let code_col = hex(0x9C, 0xDC, 0xFE);
    let link_col = hex(0x6E, 0xA8, 0xFF);
    let cs: Vec<char> = emit(s).chars().collect();
    let mut out: Vec<Span<'static, (), iced::Font>> = Vec::new();
    let mut buf = String::new();
    let push_buf = |buf: &mut String, out: &mut Vec<Span<'static, (), iced::Font>>| {
        if !buf.is_empty() {
            out.push(Span::new(std::mem::take(buf)).color(base));
        }
    };
    let mut i = 0usize;
    let find = |from: usize, needle: &[char]| -> Option<usize> {
        let mut k = from;
        while k + needle.len() <= cs.len() {
            if &cs[k..k + needle.len()] == needle {
                return Some(k);
            }
            k += 1;
        }
        None
    };
    while i < cs.len() {
        let c = cs[i];
        if c == '`' {
            if let Some(end) = find(i + 1, &['`']) {
                push_buf(&mut buf, &mut out);
                let body: String = cs[i + 1..end].iter().collect();
                out.push(
                    Span::new(body)
                        .color(code_col)
                        .font(iced::Font::MONOSPACE),
                );
                i = end + 1;
                continue;
            }
        }
        if c == '*' && i + 1 < cs.len() && cs[i + 1] == '*' {
            if let Some(end) = find(i + 2, &['*', '*']) {
                push_buf(&mut buf, &mut out);
                let body: String = cs[i + 2..end].iter().collect();
                out.push(
                    Span::new(body)
                        .color(bright)
                        .font(iced::Font {
                            weight: iced::font::Weight::Bold,
                            ..iced::Font::DEFAULT
                        })
                        .size(size),
                );
                i = end + 2;
                continue;
            }
        }
        if c == '*' {
            if let Some(end) = find(i + 1, &['*']) {
                push_buf(&mut buf, &mut out);
                let body: String = cs[i + 1..end].iter().collect();
                out.push(
                    Span::new(body).color(base).font(iced::Font {
                        style: iced::font::Style::Italic,
                        ..iced::Font::DEFAULT
                    }),
                );
                i = end + 1;
                continue;
            }
        }
        if c == '[' {
            if let Some(close) = cs[i + 1..].iter().position(|x| *x == ']') {
                let close = i + 1 + close;
                if close + 1 < cs.len() && cs[close + 1] == '(' {
                    if let Some(par) = cs[close + 2..].iter().position(|x| *x == ')') {
                        let par = close + 2 + par;
                        push_buf(&mut buf, &mut out);
                        let label: String = cs[i + 1..close].iter().collect();
                        let url: String = cs[close + 2..par].iter().collect();
                        out.push(Span::new(label).color(link_col));
                        out.push(
                            Span::new(format!(" {}", url))
                                .color(DIM)
                                .size(size - 1.0),
                        );
                        i = par + 1;
                        continue;
                    }
                }
            }
        }
        buf.push(c);
        i += 1;
    }
    push_buf(&mut buf, &mut out);
    out
}

impl App {
    fn md_inline(&self, s: String, base: Color, size: f32) -> Element<'static, Msg> {
        let spans = md_spans(&s, base, size);
        iced::widget::rich_text(spans)
            .size(size)
            .width(Length::Fill)
            .wrapping(iced::widget::text::Wrapping::WordOrGlyph)
            .into()
    }

    /// One reply, laid out. The width is capped by the bubble, so a table that
    /// is too wide scrolls inside its own container rather than pushing the
    /// column sideways.
    fn md_view(&self, src: String, base: Color) -> Element<'static, Msg> {
        let blocks = md_parse(&src);
        if blocks.is_empty() {
            return self.md_inline(src, base, 12.5);
        }
        let mut col: Vec<Element<'static, Msg>> = Vec::new();
        let align = self.align();
        for b in blocks {
            match b {
                MdBlock::Head(level, t) => {
                    let size = match level {
                        1 => 16.5,
                        2 => 15.0,
                        3 => 14.0,
                        4 => 13.2,
                        5 => 12.8,
                        _ => 12.5,
                    };
                    if !col.is_empty() {
                        col.push(Space::new().height(4).into());
                    }
                    col.push(self.md_inline(t, WHITE, size));
                }
                MdBlock::Para(t) => {
                    if !col.is_empty() {
                        col.push(Space::new().height(2).into());
                    }
                    col.push(self.md_inline(t, base, 12.5));
                }
                MdBlock::Code(t) => {
                    if !col.is_empty() {
                        col.push(Space::new().height(2).into());
                    }
                    let body = iced::widget::rich_text(md_spans(&t, hex(0xD7, 0xE3, 0xF4), 11.5))
                        .size(11.5)
                        .font(iced::Font::MONOSPACE)
                        .width(Length::Fill)
                        .wrapping(iced::widget::text::Wrapping::Glyph);
                    col.push(
                        container(body)
                            .padding([7, 9])
                            .width(Length::Fill)
                            .style(|_t: &Theme| container::Style {
                                background: Some(Background::Color(Color::from_rgba(
                                    0.0, 0.0, 0.0, 0.28,
                                ))),
                                border: Border {
                                    radius: 7.0.into(),
                                    width: 1.0,
                                    color: Color::from_rgba(1.0, 1.0, 1.0, 0.08),
                                },
                                ..Default::default()
                            })
                            .into(),
                    );
                }
                MdBlock::Items(items) => {
                    if !col.is_empty() {
                        col.push(Space::new().height(2).into());
                    }
                    for (mark, text, depth) in items {
                        let indent = 16.0 * depth as f32;
                        let mut r: Vec<Element<'static, Msg>> = Vec::new();
                        // The marker sits on the reading side: right of the text
                        // in Arabic, left of it in English.
                        let marker = container(say_colored(&mark, 12.5, DIM))
                            .width(Length::Fixed(20.0))
                            .align_x(if self.rtl() {
                                Alignment::End
                            } else {
                                Alignment::Start
                            });
                        // A nested item is indented from the reading side, and the
                        // marker follows the direction of the text at its own level.
                        let gap = Space::new().width(Length::Fixed(indent));
                        if self.rtl() {
                            r.push(self.md_inline(text, base, 12.5));
                            r.push(marker.into());
                            r.push(gap.into());
                        } else {
                            r.push(gap.into());
                            r.push(marker.into());
                            r.push(self.md_inline(text, base, 12.5));
                        }
                        let mut row = Row::with_children(r).spacing(2);
                        if self.rtl() {
                            row = row.align_y(Alignment::Start);
                        }
                        col.push(row.into());
                    }
                }
                MdBlock::Quote(t) => {
                    if !col.is_empty() {
                        col.push(Space::new().height(2).into());
                    }
                    let body = self.md_inline(t, DIM, 12.0);
                    col.push(
                        container(body)
                            .padding([4, 8])
                            .width(Length::Fill)
                            .style(|_t: &Theme| container::Style {
                                border: Border {
                                    width: 2.0,
                                    radius: 3.0.into(),
                                    color: Color::from_rgba(1.0, 1.0, 1.0, 0.18),
                                },
                                ..Default::default()
                            })
                            .into(),
                    );
                }
                MdBlock::Rule => {
                    col.push(Space::new().height(4).into());
                    col.push(
                        container(Space::new().height(1).width(Length::Fill)).style(
                            |_t: &Theme| container::Style {
                                background: Some(Background::Color(Color::from_rgba(
                                    1.0, 1.0, 1.0, 0.14,
                                ))),
                                ..Default::default()
                            },
                        ).into(),
                    );
                }
                MdBlock::Table(header, rows) => {
                    if !col.is_empty() {
                        col.push(Space::new().height(3).into());
                    }
                    col.push(self.md_table(header, rows, base));
                    col.push(Space::new().height(3).into());
                }
            }
        }
        // The reply is laid out at the bubble's measure, not the window's. A Fill
        // column inside a shrink-wrapping card resolves against the transcript
        // column instead, which is what pushed the table outside its own bubble.
        Column::with_children(col)
            .spacing(2)
            .align_x(align)
            .width(Length::Fill)
            .into()
    }

    /// A table laid out as a table: one cell per column, header distinct, cells
    /// wrapping instead of clipping. An Arabic table reads right to left, so its
    /// columns are reversed and each cell is aligned to the reading side.
    fn md_table(&self, header: Vec<String>, rows: Vec<Vec<String>>, base: Color) -> Element<'static, Msg> {
        let cols = header.len().max(1);
        let mut all_text = header.join(" ");
        for r in &rows {
            all_text.push(' ');
            all_text.push_str(&r.join(" "));
        }
        let table_rtl = md_arabic_share(&all_text) >= 0.5;
        let wide = cols > 4;
        let cell_w = if wide { 150.0 } else { 0.0 };

        let mut body: Vec<Element<'static, Msg>> = Vec::new();
        let mut hcells: Vec<Element<'static, Msg>> = Vec::new();
        let mut hs: Vec<String> = header.clone();
        hs.resize(cols, String::new());
        if table_rtl {
            hs.reverse();
        }
        let n_h = hs.len();
        for (i, h) in hs.into_iter().enumerate() {
            let inner = self.md_inline(h, WHITE, 12.0);
            let c = container(inner).padding([5, 7]);
            let c = if wide { c.width(Length::Fixed(cell_w)) } else { c.width(Length::FillPortion(1)) };
            hcells.push(c.into());
            if i + 1 < n_h {
                hcells.push(col_rule(0.20));
            }
        }
        body.push(
            container(Row::with_children(hcells).width(Length::Fill))
                .width(if wide { Length::Shrink } else { Length::Fill })
                .style(|_t: &Theme| container::Style {
                    background: Some(Background::Color(Color::from_rgba(1.0, 1.0, 1.0, 0.07))),
                    border: Border {
                        radius: 5.0.into(),
                        width: 1.0,
                        color: Color::from_rgba(1.0, 1.0, 1.0, 0.12),
                    },
                    ..Default::default()
                })
                .into(),
        );
        for (ri, r) in rows.iter().enumerate() {
            let mut cells: Vec<Element<'static, Msg>> = Vec::new();
            let mut cs = r.clone();
            cs.resize(cols, String::new());
            if table_rtl {
                cs.reverse();
            }
            let n_c = cs.len();
            for (i, c) in cs.into_iter().enumerate() {
                let inner = self.md_inline(c, base, 12.0);
                let c = container(inner).padding([4, 7]);
                let c = if wide { c.width(Length::Fixed(cell_w)) } else { c.width(Length::FillPortion(1)) };
                cells.push(c.into());
                if i + 1 < n_c {
                    cells.push(col_rule(0.14));
                }
            }
            body.push(
                container(Row::with_children(cells).width(Length::Fill))
                    .width(if wide { Length::Shrink } else { Length::Fill })
                    .style(move |_t: &Theme| container::Style {
                        background: if ri % 2 == 1 {
                            Some(Background::Color(Color::from_rgba(1.0, 1.0, 1.0, 0.035)))
                        } else {
                            None
                        },
                        ..Default::default()
                    })
                    .into(),
            );
        }
        let table = Column::with_children(body).spacing(1);
        if wide {
            scrollable(table)
                .direction(scrollable::Direction::Horizontal(
                    scrollable::Scrollbar::new().width(0.0).scroller_width(0.0).margin(0.0),
                ))
                .width(Length::Fill)
                .into()
        } else {
            table.width(Length::Fill).into()
        }
    }
}
