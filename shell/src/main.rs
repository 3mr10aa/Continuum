#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]
mod geom;
mod rail;
mod model_json;
mod model_view;
mod render2d;
mod render3d;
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
        // A Latin run inside an Arabic page is isolated, not flipped: the isolate
        // keeps the run's own direction, so its full stop stays at its end. The
        // RLM this used to prepend made the whole line right-to-left, and every
        // English sentence on the page opened with its own full stop.
        Some(c) if !is_arabic(c) => ltr(s),
        _ => s.to_string(),
    }
}

/// Latin-only runs (paths, sizes, numbers) inside an RTL paragraph: isolated so
/// the first character is not eaten by the paragraph direction.
fn ltr(s: &str) -> String {
    format!("\u{2066}{}\u{2069}", s)
}

/// A control that is only its glyph: no fill, no border, white ink. The plus and
/// the microphone live inside the send bar, so they must not paint boxes inside it.
fn flat_icon(_t: &Theme, st: button::Status) -> button::Style {
    button::Style {
        background: Some(iced::Background::Color(match st {
            button::Status::Hovered => Color::from_rgba(1.0, 1.0, 1.0, 0.07),
            button::Status::Pressed => Color::from_rgba(1.0, 1.0, 1.0, 0.11),
            _ => Color::TRANSPARENT,
        })),
        border: Border { radius: 8.0.into(), width: 0.0, color: Color::TRANSPARENT },
        text_color: Color::WHITE,
        ..Default::default()
    }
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

/// A value set in the mono face when it is only digits and separators. Geist Mono's
/// figures are fixed width, which is the only way to keep a column of numbers still
/// here: the text pipeline exposes no `tnum` feature, and the proportional face
/// moves a column by a pixel between a 1-digit and a 2-digit row. Anything with a
/// letter in it stays in the Arabic face, which the mono face cannot draw.
fn say_val(s: &str, size: f32, color: Color) -> Text<'static> {
    let t = say_colored(s, size, color);
    if !s.is_empty()
        && s.chars()
            .all(|c| c.is_ascii_digit() || matches!(c, '.' | '-' | '+' | '·' | '×' | ' '))
    {
        t.font(iced::Font::MONOSPACE)
    } else {
        t
    }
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
// The sheet's radii, in CSS px at 1x: window 18, sidebar card 22, cards 20,
// field 11. Nothing below rounds these to a scale.
const R_WINDOW: f32 = 18.0;
// Row grammar, from the v0.3.6 sheet. Horizontal padding is 32 in both forms;
// only the vertical padding follows the form. The one-line row is 56 tall with no
// vertical padding, so its text sits on the 56; the two-line row pads 8 above and
// below. The name's budget is the row's content width minus what the rest of the
// row occupies: 32 of padding + 28 of badge + 24 of gaps + the 200 field = 284 in
// the one-line form, and 70 in the two-line form where the field has moved below
// the name and the badge is the only thing beside it.
const ROW_PAD_X: f32 = 32.0;
// f_keys2 runs its provider rows at an 86 px pitch (name at 145, next at 230,
// measured on the frame); the row is 85 and its hairline makes 86.
const ROW_H_ONE: f32 = 44.0;
const ROW_PAD_Y_TWO: f32 = 8.0;
const NAME_RESERVE_ONE: f32 = 284.0;
const NAME_RESERVE_TWO: f32 = 70.0;
const FIELD_W: f32 = 200.0;
// The field is a surface, not a signal: .05 against .03 is three units per channel
// and nobody reads it. The sheet gives the fills as white alpha over the panel base
// #1A1D23; this renderer blends in linear space, so a live alpha lands lighter than
// the sheet does, so the values are resolved here and painted opaque:
//   keyed   white .05 over #1A1D23 = #252830
//   unkeyed white .03 over #1A1D23 = #212429
//   hover   white .06 over #1A1D23 = #272A30
//   edge    white .11 over the field
const FIELD_KEYED: Color = Color::from_rgb(37.0 / 255.0, 40.0 / 255.0, 46.0 / 255.0);
const FIELD_UNKEYED: Color = Color::from_rgb(33.0 / 255.0, 36.0 / 255.0, 41.0 / 255.0);
const FIELD_EDGE: Color = Color::from_rgb(61.0 / 255.0, 64.0 / 255.0, 70.0 / 255.0);
const FIELD_INSET_TWO: f32 = 32.0;
const R_CARD: f32 = 20.0;
const R_RAIL: f32 = 22.0;
const R_FIELD: f32 = 11.0;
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
// The installer ships one version file at {app}, above the shell directory.
// Cargo's package metadata is not the release version, and is never a fallback.
fn product_version() -> Option<&'static str> {
    static VERSION: std::sync::OnceLock<Option<String>> = std::sync::OnceLock::new();
    VERSION.get_or_init(|| {
        let exe = std::env::current_exe().ok()?;
        let path = exe.parent()?.parent()?.join("version.txt");
        let raw = std::fs::read_to_string(path).ok()?;
        let version = raw.trim();
        let fields: Vec<_> = version.split('.').collect();
        (fields.len() == 3 && fields.iter().all(|n| n.parse::<u32>().is_ok())).then(|| version.to_owned())
    }).as_deref()
}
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

// ---- Provider marks ------------------------------------------------------
// Each row shows the provider's own mark, taken once from the provider's own
// domain and kept on disk beside the app's data. Nothing here is bundled, and
// nothing here is invented: a fetch that fails leaves the coloured letter in
// place and is not tried again in the same session, so no page ever waits on a
// network call it did not ask for.

fn logos_dir() -> std::path::PathBuf {
    let dir = prefs_path().with_file_name("data").join("logos");
    let _ = std::fs::create_dir_all(&dir);
    dir
}

fn logo_slug(name: &str) -> String {
    name.to_lowercase()
        .chars()
        .map(|c| if c.is_ascii_alphanumeric() { c } else { '-' })
        .collect::<String>()
        .trim_matches('-')
        .to_string()
}

fn logo_path(slug: &str) -> Option<std::path::PathBuf> {
    let p = logos_dir().join(format!("{}.png", slug));
    if p.is_file() {
        Some(p)
    } else {
        None
    }
}

fn logo_handle(slug: &str) -> Option<iced::widget::image::Handle> {
    use std::collections::HashMap;
    use std::sync::{Mutex, OnceLock};
    static CACHE: OnceLock<Mutex<HashMap<String, Option<iced::widget::image::Handle>>>> =
        OnceLock::new();
    let m = CACHE.get_or_init(|| Mutex::new(HashMap::new()));
    let mut g = match m.lock() {
        Ok(g) => g,
        Err(_) => return None,
    };
    if let Some(h) = g.get(slug) {
        return h.clone();
    }
    let h = logo_path(slug).map(iced::widget::image::Handle::from_path);
    g.insert(slug.to_string(), h.clone());
    h
}

fn logo_host(url: &str) -> Option<String> {
    let s = url.trim();
    let rest = s
        .strip_prefix("https://")
        .or_else(|| s.strip_prefix("http://"))?;
    let host = rest.split(['/', '?', '#']).next().unwrap_or("");
    let host = host.rsplit('@').next().unwrap_or(host);
    let host = host.split(':').next().unwrap_or(host);
    if host.contains('.') {
        Some(host.to_string())
    } else {
        None
    }
}

// A PNG inside an .ico: most sites serve one, and the shell decodes PNG without
// carrying an icon decoder of its own.
fn png_from_ico(bytes: &[u8]) -> Option<Vec<u8>> {
    if bytes.len() < 22 || bytes[0..4] != [0, 0, 1, 0] {
        return None;
    }
    let n = u16::from_le_bytes([bytes[4], bytes[5]]) as usize;
    let mut best: Option<(u32, usize, usize)> = None;
    for i in 0..n {
        let e = 6 + i * 16;
        if e + 16 > bytes.len() {
            break;
        }
        let w = if bytes[e] == 0 { 256u32 } else { bytes[e] as u32 };
        let h = if bytes[e + 1] == 0 { 256u32 } else { bytes[e + 1] as u32 };
        let len = u32::from_le_bytes([bytes[e + 8], bytes[e + 9], bytes[e + 10], bytes[e + 11]]) as usize;
        let off = u32::from_le_bytes([bytes[e + 12], bytes[e + 13], bytes[e + 14], bytes[e + 15]]) as usize;
        if off + len > bytes.len() || len < 8 {
            continue;
        }
        if &bytes[off..off + 4] == b"\x89PNG" && best.map(|(a, _, _)| w * h > a).unwrap_or(true) {
            best = Some((w * h, off, len));
        }
    }
    best.map(|(_, off, len)| bytes[off..off + len].to_vec())
}

fn fetch_logo(host: &str) -> Option<Vec<u8>> {
    use std::io::Read;
    for path in ["/favicon.ico", "/apple-touch-icon.png", "/favicon.png"] {
        let url = format!("https://{}{}", host, path);
        let resp = ureq::request("GET", &url)
            .timeout(std::time::Duration::from_secs(6))
            .set("User-Agent", "Mozilla/5.0 (compatible; Continuum)")
            .call();
        let resp = match resp {
            Ok(r) => r,
            Err(_) => continue,
        };
        let mut buf: Vec<u8> = Vec::new();
        if resp
            .into_reader()
            .take(400_000)
            .read_to_end(&mut buf)
            .is_err()
        {
            continue;
        }
        if buf.len() < 70 {
            continue;
        }
        if buf.starts_with(&[0x89, b'P', b'N', b'G']) {
            return Some(buf);
        }
        if let Some(p) = png_from_ico(&buf) {
            return Some(p);
        }
    }
    None
}

fn ensure_logos() {
    use std::collections::HashSet;
    use std::sync::Mutex;
    static TRIED: Mutex<Option<HashSet<String>>> = Mutex::new(None);
    let mut guard = match TRIED.lock() {
        Ok(g) => g,
        Err(_) => return,
    };
    let set = guard.get_or_insert_with(HashSet::new);
    let started = std::time::Instant::now();
    for r in key_rows() {
        // One slow host must not hold the whole list: past the deadline the rest
        // keep their letter this session and are tried on the next start.
        if started.elapsed() > std::time::Duration::from_secs(45) {
            return;
        }
        let slug = logo_slug(&r.provider);
        if slug.is_empty() || logo_path(&slug).is_some() || !set.insert(slug.clone()) {
            continue;
        }
        let host = logo_host(&r.key_page_url).or_else(|| logo_host(&r.base_url));
        let host = match host {
            Some(h) => h,
            None => continue,
        };
        if let Some(bytes) = fetch_logo(&host) {
            let _ = std::fs::write(logos_dir().join(format!("{}.png", slug)), bytes);
        }
    }
}

// How a provider is reached, from the row's own data: a loopback base URL is on
// this machine, a verified direct source is direct, anything else is a broker.
// One function, so the panel's groups, the list's groups and the ordering cannot
// disagree.
fn group_of(r: &KeyRow) -> u8 {
    let base = r.base_url.to_lowercase();
    if base.contains("localhost") || base.contains("127.0.0.1") {
        2
    } else if r.source == "verified" {
        0
    } else {
        1
    }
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

/// A photograph behind everything, when one is named. This is the capture path
/// and the honest fallback on a machine with no compositor, where a transparent
/// window renders black. It is never the shipped default on Windows: there the
/// desktop itself is the backdrop and the window stays transparent over it.
fn backdrop_image() -> Option<iced::widget::image::Handle> {
    static H: std::sync::OnceLock<Option<iced::widget::image::Handle>> = std::sync::OnceLock::new();
    H.get_or_init(|| {
        let p = std::env::var("PROTO_BACKDROP_IMAGE").ok()?;
        if p.trim().is_empty() {
            return None;
        }
        Some(iced::widget::image::Handle::from_path(p.trim()))
    })
    .clone()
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

/// Behind the message column only: a soft vertical darkening, no edge and no
/// box. It exists for one reason - glass lets a bright desktop through, and
/// words on a bright sky are unreadable. The numbers were measured on the
/// backdrop photograph this window carried in an earlier build, at its lightest
/// point inside the reading column: luminance 0.145. Through this scrim (0.22 at
/// the top edge, 0.34 below) and the bubble's
/// .30 glass, that point lands at 0.123, and white text on it measures 6.1:1 -
/// above the 4.5:1 floor with room to spare. Raise the scrim, never the bubble,
/// if that number ever drops.
fn transcript_scrim(_t: &Theme) -> container::Style {
    // His instruction, and the spec's: the page is one flat fill, #141519, with no
    // edge anywhere. The gradient that used to sit here was measured against a
    // photograph, and its own boundary inside the window read as a box - the box he
    // called the frame. Flat, full bleed, nothing to see.
    // No fill at all: a solid #141519 here painted the page body opaque inside the
    // content panel, and that is exactly what made 0.2.3 read as solid glass on
    // Windows. The page now sits on the panel's own translucency, which sits on the
    // window's, which sits on the desktop.
    container::Style::default()
}

fn transcript_scrim_old(_t: &Theme) -> container::Style {
    container::Style {
        background: Some(Background::Gradient(Gradient::Linear(
            Linear::new(Radians(1.5708))
                // Measured: 0.42 and 0.44 both fell under 4.5:1; 0.46 at the top is
                // the lightest start that holds 4.63:1 at the worst point of the
                // backdrop. The foot is heavier because the photograph is brighter
                // there.
                .add_stop(0.0, Color::from_rgba(0.0, 0.0, 0.0, ((0.46 + 0.055) / 1.055f32).powf(2.4)))
                .add_stop(0.55, Color::from_rgba(0.0, 0.0, 0.0, ((0.52 + 0.055) / 1.055f32).powf(2.4)))
                .add_stop(1.0, Color::from_rgba(0.0, 0.0, 0.0, ((0.58 + 0.055) / 1.055f32).powf(2.4))),
        ))),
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
    // The approved frames' card: #1C2026, one hairline rim, and a gradient that
    // starts a step lighter at the top and lands on the card tone at the foot.
    // The flat fill without a rim was read as a hole in the page; the rim is what
    // makes it read as a panel of glass.
    container::Style {
        background: Some(Background::Gradient(Gradient::Linear(
            Linear::new(Radians(1.5708))
                .add_stop(0.0, hex(0x24, 0x29, 0x31))
                .add_stop(1.0, hex(0x1C, 0x20, 0x26)),
        ))),
        border: Border {
            radius: 14.0.into(),
            width: 1.0,
            color: over_white(0.07),
        },
        ..Default::default()
    }
}


/// The list scrolls; its bar has to be visible, or a row cut at the card's edge
/// reads as a defect rather than as more content below.
/// The scroll surface: no track at all, and a 4 px pill for a thumb. Amr's rule is
/// one indicator for the whole app - a dot, not a bar - so every scrollable in the
/// shell uses this and nothing draws a rail behind it.
fn scroll_soft_at(lit_now: bool, _t: &Theme, s: scrollable::Status) -> scrollable::Style {
    // Lit while the person is scrolling or holding the thumb, and dark a second
    // after they stop: the indicator is a cue, not furniture.
    let lit = lit_now
        || matches!(
            s,
            scrollable::Status::Hovered { .. } | scrollable::Status::Dragged { .. }
        );
    let rail = scrollable::Rail {
        background: None,
        border: Border { radius: 2.0.into(), ..Default::default() },
        scroller: scrollable::Scroller {
            background: Background::Color(Color::from_rgba(
                1.0,
                1.0,
                1.0,
                if lit { 0.34 } else { 0.0 },
            )),
            border: Border { radius: 2.0.into(), ..Default::default() },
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

fn scroll_soft(t: &Theme, s: scrollable::Status) -> scrollable::Style {
    scroll_soft_at(true, t, s)
}

/// The surface alpha, derived rather than chosen. Interior spread is (1 - a) times
/// the backdrop's spread; the backdrop under these panels moves 43 units at the
/// frame's 30 px blur, and the design's own surfaces move about 6, which puts the
/// alpha at .915. The blur stays 30 px: a harder blur would turn the photograph
/// into a wash, and the photograph staying legible behind the glass is the point.
/// Every surface composites over what is under it - the rail and the list panel over
/// the card, the popover over the panel - so the stack darkens by construction.
// The glass set, from design's v0.2 table (screens.py). Every surface is an alpha
// over the backdrop, never a hex: the rail .60, the keys card .46 (painted by the
// card itself because the runtime blends in linear space), the composer .70 and the
// picker the rail's own .60, so it composites over the card and lands darker.
const INK: Color = Color::from_rgb(18.0 / 255.0, 19.0 / 255.0, 22.0 / 255.0);
// The rail's .60 is an sRGB .60; this runtime blends in linear space, where an
// sRGB .60 is about .96 of the range. Measured against the approved frame's rail
// face ((19,19,22) at its top, (22,21,24) at its foot, swing 3), .60 linear read
// as sRGB .40 and let the photograph through: our face swung 17.
const SURFACE_A: f32 = 0.96;

/// A white overlay whose alpha is an sRGB alpha, converted to the linear alpha
/// this runtime actually blends with. The token table's "fill .05" is five per
/// cent in sRGB; used directly as a linear alpha it reads as about a quarter,
/// which is why a .05 field came out as a grey block.
fn over_white(a: f32) -> Color {
    let lin = ((a + 0.055) / 1.055).powf(2.4);
    Color::from_rgba(1.0, 1.0, 1.0, lin)
}

fn surface(fill: Color) -> Background {
    Background::Color(Color::from_rgba(fill.r, fill.g, fill.b, SURFACE_A))
}

fn card_soft(_t: &Theme) -> container::Style {
    // The page-level block (settings rows, the log list, the workspace list): the
    // same rim and gradient as `card`, one step quieter, because it holds rows
    // rather than a whole panel.
    container::Style {
        background: Some(Background::Gradient(Gradient::Linear(
            Linear::new(Radians(1.5708))
                .add_stop(0.0, hex(0x20, 0x24, 0x2B))
                .add_stop(1.0, hex(0x19, 0x1C, 0x22)),
        ))),
        border: Border {
            radius: 14.0.into(),
            width: 1.0,
            color: over_white(0.055),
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
    let card = container(body)
        .width(Length::Fill)
        .height(height)
        .padding([10, 12])
        .style(style);
    iced::widget::Stack::new()
        .push(card)
        .push(
            container(top_glint(0.08, 16.0))
                .width(Length::Fill)
                .height(Length::Fill)
                .align_y(iced::alignment::Vertical::Top),
        )
        .into()
}

// A one pixel light edge that fades out at both ends, so a card reads as a lit
// glass rim instead of a drawn rectangle.
/// The 2px highlight the glass carries on its top edge only: white 8%, fading
/// out at both ends so it clears the rounded corner. It sits on the card's own
/// edge, above the padding; there is none on the bottom or the sides.
/// A glass panel with the 2px highlight laid on its own top edge.
fn with_glint<'a>(panel: Element<'a, Msg>, inset: f32) -> Element<'a, Msg> {
    iced::widget::Stack::new()
        .push(panel)
        .push(
            container(top_glint(0.08, inset))
                .width(Length::Fill)
                .height(Length::Fill)
                .align_y(iced::alignment::Vertical::Top),
        )
        .into()
}

fn top_glint<'a>(strength: f32, inset: f32) -> Element<'a, Msg> {
    let line = container(Space::new().width(Length::Fill).height(2))
        .width(Length::Fill)
        .style(move |_t: &Theme| container::Style {
            background: Some(Background::Gradient(Gradient::Linear(
                Linear::new(Radians(1.5708))
                    // The token is an sRGB alpha; this runtime blends in linear
                    // space, so it goes through the same conversion as every other
                    // white token. Used raw it read as a 33% line, four times the
                    // 8% the design asks for.
                    .add_stop(0.0, with_alpha(WHITE, 0.0))
                    .add_stop(0.35, over_white(strength))
                    .add_stop(0.65, over_white(strength))
                    .add_stop(1.0, with_alpha(WHITE, 0.0)),
            ))),
            border: Border { radius: 1.0.into(), ..Default::default() },
            ..Default::default()
        });
    container(line)
        .width(Length::Fill)
        .padding(iced::Padding { top: 1.0, right: inset, bottom: 0.0, left: inset })
        .into()
}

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
        // core: a cube read at 16 px - a small top face and the body under it
        4 => Column::with_children(vec![
            Row::with_children(vec![Space::new().width(6).into(), block(5.0, 5.0, 1.5)]).into(),
            container(Space::new().width(Length::Fixed(11.0)).height(Length::Fixed(11.0)))
                .style(move |_t: &Theme| container::Style {
                    border: Border { radius: 2.0.into(), width: 1.4, color: c },
                    ..Default::default()
                })
                .into(),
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

/// A row in a list, drawn by alignment rather than by a box: no fill, no frame,
/// no radius, and one divider under it. The only object in a list that may carry a
/// frame is the expanded detail.
fn list_row<'a>(inner: impl Into<Element<'a, Msg>>) -> Element<'a, Msg> {
    container(
        column![inner.into(), hairline(0.08)]
            .spacing(0)
            .width(Length::Fill),
    )
    .padding(iced::Padding {
        top: 0.0,
        right: ROW_PAD_X,
        bottom: 0.0,
        left: ROW_PAD_X,
    })
    .width(Length::Fill)
    .style(|_t: &Theme| container::Style::default())
    .into()
}

fn host_of(url: &str) -> String {
    let u = url.trim();
    let u = u.split("://").nth(1).unwrap_or(u);
    let host = u.split('/').next().unwrap_or("");
    host.split(':').next().unwrap_or("").to_string()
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
        background: Some(Background::Color(over_white(0.08))),
        text_color: Color::WHITE,
        border: Border { radius: 8.0.into(), ..Default::default() },
        ..Default::default()
    }
}

/// A level row: the frame's own surface, and the level the plan is on marked.
/// The tab segment's own motion: a fixed 180ms on the design's curve. The
/// shell's shared Slide is an exponential approach and is left alone, so nothing
/// else in the app changes pace.
struct TabTween {
    from: f32,
    to: f32,
    t: f32,
}

const TAB_MS: f32 = 180.0;

impl TabTween {
    const fn at(v: f32) -> Self {
        Self { from: v, to: v, t: TAB_MS }
    }
    fn go(&mut self, to: f32) {
        if (to - self.to).abs() > 1e-6 {
            self.from = self.v();
            self.to = to;
            self.t = 0.0;
        }
    }
    fn v(&self) -> f32 {
        if self.t >= TAB_MS {
            return self.to;
        }
        let x = (self.t / TAB_MS).clamp(0.0, 1.0);
        self.from + (self.to - self.from) * bezier(0.2, 0.7, 0.2, 1.0, x)
    }
    fn step(&mut self, dt_ms: f32) {
        if self.t < TAB_MS {
            self.t = (self.t + dt_ms).min(TAB_MS);
        }
    }
    fn moving(&self) -> bool {
        self.t < TAB_MS
    }
}

/// cubic-bezier(p1x,p1y,p2x,p2y) as an easing: solve x for t, read y.
fn bezier(p1x: f32, p1y: f32, p2x: f32, p2y: f32, x: f32) -> f32 {
    let bx = |t: f32| {
        3.0 * (1.0 - t) * (1.0 - t) * t * p1x + 3.0 * (1.0 - t) * t * t * p2x + t * t * t
    };
    let by = |t: f32| {
        3.0 * (1.0 - t) * (1.0 - t) * t * p1y + 3.0 * (1.0 - t) * t * t * p2y + t * t * t
    };
    let mut t = x;
    for _ in 0..8 {
        let e = bx(t) - x;
        if e.abs() < 1e-4 {
            break;
        }
        let d = 3.0 * (1.0 - t) * (1.0 - t) * p1x
            + 6.0 * (1.0 - t) * t * (p2x - p1x)
            + 3.0 * t * t * (1.0 - p2x);
        if d.abs() < 1e-6 {
            break;
        }
        t = (t - e / d).clamp(0.0, 1.0);
    }
    by(t)
}

/// One colour per element kind, so the record reads by kind at a glance.
fn kind_tint(kind: &str) -> Color {
    match kind {
        "Wall" => hex(0xE9, 0xEC, 0xF3),
        "Column" => hex(0x9A, 0xA6, 0xBD),
        "Beam" => hex(0x4F, 0x8E, 0xF7),
        "Stair" => hex(0x5F, 0xC8, 0xA8),
        "Foundation" => hex(0xC8, 0x9A, 0x5F),
        "Room" => hex(0xA8, 0x7F, 0xF0),
        "Opening" => hex(0x66, 0x9E, 0xE0),
        _ => hex(0x8A, 0x8F, 0x98),
    }
}

fn level_row_pick(_t: &Theme, status: button::Status) -> button::Style {
    let fill = match status {
        button::Status::Hovered => over_white(0.05),
        button::Status::Pressed => over_white(0.09),
        _ => Color::TRANSPARENT,
    };
    button::Style {
        background: Some(Background::Color(fill)),
        text_color: Color::WHITE,
        border: Border { radius: 8.0.into(), ..Default::default() },
        ..Default::default()
    }
}

fn level_row(_t: &Theme, status: button::Status, active: bool) -> button::Style {
    let fill = match status {
        button::Status::Hovered => over_white(0.05),
        button::Status::Pressed => over_white(0.09),
        _ => {
            if active {
                over_white(0.075)
            } else {
                Color::TRANSPARENT
            }
        }
    };
    button::Style {
        background: Some(Background::Color(fill)),
        text_color: Color::WHITE,
        border: Border {
            radius: 8.0.into(),
            width: 1.0,
            color: if active { over_white(0.13) } else { Color::TRANSPARENT },
        },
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
            over_white(0.08),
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
        background: Background::Color(over_white(0.08)),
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

// ---------------------------------------------------------------------------
// The round ledger. Every turn the person sends is one row here, written by the
// shell that made the call: it knows how the turn ended even when the engine's
// own log only has the request. A turn that failed is a row too - a log that
// records only successes lies by omission. It sits beside session.json, is
// append-only, and holds no key and no token.
// ---------------------------------------------------------------------------
fn rounds_path() -> std::path::PathBuf {
    if let Ok(p) = std::env::var("PROTO_ROUNDS") {
        return p.into();
    }
    session_path().with_file_name("rounds.jsonl")
}

/// The folder the workspace page reads. The setting wins; with nothing set, the
/// folder the open model came from is the honest default, and if that is empty
/// too there is nothing to list and the page says so.
fn projects_dir(pref: &str) -> std::path::PathBuf {
    if let Ok(p) = std::env::var("PROTO_PROJECTS") {
        if !p.trim().is_empty() {
            return std::path::PathBuf::from(p);
        }
    }
    if !pref.trim().is_empty() {
        return std::path::PathBuf::from(pref.trim());
    }
    if let Ok(m) = std::env::var("PROTO_MODEL") {
        if let Some(d) = std::path::Path::new(&m).parent() {
            if !d.as_os_str().is_empty() {
                return d.to_path_buf();
            }
        }
    }
    prefs_path().with_file_name("projects")
}

/// One row per `.json` in the folder, carrying what the file says about itself:
/// element count, levels, units. A file that will not parse is a row too, with
/// the parser's own reason - a folder that hides its broken files is lying.
fn scan_projects(dir: String) -> Result<Vec<serde_json::Value>, String> {
    let d = std::path::PathBuf::from(&dir);
    if !d.is_dir() {
        return Err(format!("{} {}", "المجلد مش موجود:", dir));
    }
    let mut rows: Vec<serde_json::Value> = Vec::new();
    let mut seen = 0usize;
    for e in std::fs::read_dir(&d).map_err(|e| e.to_string())? {
        let e = match e {
            Ok(e) => e,
            Err(_) => continue,
        };
        let path = e.path();
        if !path.is_file() {
            continue;
        }
        let is_json = path
            .extension()
            .and_then(|x| x.to_str())
            .map(|x| x.eq_ignore_ascii_case("json"))
            .unwrap_or(false);
        if !is_json {
            continue;
        }
        seen += 1;
        if seen > 80 {
            break;
        }
        let bytes = e.metadata().map(|m| m.len()).unwrap_or(0);
        let name = path
            .file_name()
            .map(|x| x.to_string_lossy().to_string())
            .unwrap_or_default();
        let text = std::fs::read_to_string(&path).unwrap_or_default();
        let row = match serde_json::from_str::<serde_json::Value>(&text) {
            Ok(v) => match model_json::parse(&v) {
                Ok(m) => serde_json::json!({
                    "path": path.to_string_lossy(),
                    "name": name,
                    "bytes": bytes,
                    "ok": true,
                    "elements": m.elements.len(),
                    "levels": m.levels.len(),
                    "units": m.units,
                }),
                Err(why) => serde_json::json!({
                    "path": path.to_string_lossy(),
                    "name": name,
                    "bytes": bytes,
                    "ok": false,
                    "why": why,
                }),
            },
            Err(why) => serde_json::json!({
                "path": path.to_string_lossy(),
                "name": name,
                "bytes": bytes,
                "ok": false,
                "why": why.to_string(),
            }),
        };
        rows.push(row);
    }
    rows.sort_by(|a, b| {
        let ea = a.get("elements").and_then(|x| x.as_u64()).unwrap_or(0);
        let eb = b.get("elements").and_then(|x| x.as_u64()).unwrap_or(0);
        eb.cmp(&ea)
    });
    Ok(rows)
}

/// The full log on disk: one line per thing that happened, appended as it
/// happens. A person can open it and read what the application did, and a
/// failure keeps its own sentence instead of a summary of it. It rotates at
/// 8 MB so a long-running machine never fills its disk with one file.
fn events_path() -> std::path::PathBuf {
    session_path().with_file_name("events.jsonl")
}

fn event(kind: &str, payload: serde_json::Value) {
    use std::io::Write;
    let path = events_path();
    if let Some(dir) = path.parent() {
        let _ = std::fs::create_dir_all(dir);
    }
    if let Ok(m) = std::fs::metadata(&path) {
        if m.len() > 8 * 1024 * 1024 {
            let old = path.with_extension("jsonl.1");
            let _ = std::fs::rename(&path, old);
        }
    }
    if let Ok(mut f) = std::fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(&path)
    {
        let mut row = match payload {
            serde_json::Value::Object(m) => m,
            other => {
                let mut m = serde_json::Map::new();
                m.insert("value".into(), other);
                m
            }
        };
        row.insert("ts".into(), serde_json::Value::String(now_iso()));
        row.insert("kind".into(), serde_json::Value::String(kind.to_string()));
        let _ = writeln!(f, "{}", serde_json::Value::Object(row));
        let _ = f.flush();
    }
}

/// Reports are written by a real turn, never by a screen. One file per turn, in
/// the reports folder beside the prefs, so the page can show what actually ran
/// and nothing else.
fn reports_dir() -> std::path::PathBuf {
    prefs_path().with_file_name("reports")
}

fn report_write(v: serde_json::Value) {
    use std::io::Write;
    let dir = reports_dir();
    let _ = std::fs::create_dir_all(&dir);
    let ts = v
        .get("ts")
        .and_then(|x| x.as_str())
        .unwrap_or("")
        .replace(':', "-");
    let path = dir.join(format!("{}.json", ts));
    if let Ok(mut f) = std::fs::File::create(&path) {
        let _ = f.write_all(serde_json::to_string_pretty(&v).unwrap_or_default().as_bytes());
        let _ = f.flush();
    }
}

fn reports_read() -> Vec<serde_json::Value> {
    let dir = reports_dir();
    let mut out: Vec<serde_json::Value> = Vec::new();
    let rd = match std::fs::read_dir(&dir) {
        Ok(r) => r,
        Err(_) => return out,
    };
    for e in rd.flatten() {
        let p = e.path();
        if p.extension().and_then(|x| x.to_str()) != Some("json") {
            continue;
        }
        if let Ok(t) = std::fs::read_to_string(&p) {
            if let Ok(v) = serde_json::from_str::<serde_json::Value>(&t) {
                out.push(v);
            }
        }
    }
    out.sort_by_key(|r| {
        r.get("ts")
            .and_then(|x| x.as_str())
            .unwrap_or("")
            .to_string()
    });
    out.reverse();
    out
}

fn round_append(row: serde_json::Value) {
    use std::io::Write;
    let path = rounds_path();
    if let Some(dir) = path.parent() {
        let _ = std::fs::create_dir_all(dir);
    }
    if let Ok(mut f) = std::fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(&path)
    {
        let _ = writeln!(f, "{}", row);
        let _ = f.flush();
    }
}

fn rounds_read() -> Vec<serde_json::Value> {
    let text = std::fs::read_to_string(rounds_path()).unwrap_or_default();
    let mut out: Vec<serde_json::Value> = text
        .lines()
        .filter(|l| !l.trim().is_empty())
        .filter_map(|l| serde_json::from_str::<serde_json::Value>(l).ok())
        .collect();
    // Newest last, the same order the engine's own reader uses.
    out.sort_by_key(|r| {
        r.get("ts")
            .and_then(|x| x.as_str())
            .unwrap_or("")
            .to_string()
    });
    let len = out.len();
    if len > 400 {
        out.drain(..len - 400);
    }
    out
}

/// Seconds since the epoch for a row's `ts`. The ledger writes UTC ISO-8601 and
/// the engine writes its own local stamp; both start `YYYY-MM-DDTHH:MM:SS`, so a
/// string compare orders each source but not the two against each other. This
/// turns either into one number so the merged list is in real order.
fn ts_epoch(ts: &str) -> i64 {
    let b = ts.as_bytes();
    if b.len() < 19 {
        return 0;
    }
    let num = |a: usize, z: usize| -> i64 {
        ts.get(a..z).and_then(|s| s.parse::<i64>().ok()).unwrap_or(0)
    };
    let (y, mo, d) = (num(0, 4), num(5, 7), num(8, 10));
    let (h, mi, s) = (num(11, 13), num(14, 16), num(17, 19));
    if y < 1970 || mo < 1 || mo > 12 || d < 1 || d > 31 {
        return 0;
    }
    // Days from the civil calendar, then the clock.
    let y2 = if mo <= 2 { y - 1 } else { y };
    let era = y2.div_euclid(400);
    let yoe = y2 - era * 400;
    let mp = (mo + 9) % 12;
    let doy = (153 * mp + 2) / 5 + d - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    let days = era * 146097 + doe - 719468;
    days * 86400 + h * 3600 + mi * 60 + s
}

fn api(
    sess: &Session,
    method: &str,
    path: &str,
    body: Option<serde_json::Value>,
) -> Result<serde_json::Value, String> {
    let started = std::time::Instant::now();
    let r = api_inner(sess, method, path, body);
    event(
        "http",
        serde_json::json!({
            "method": method,
            "path": path,
            "ms": started.elapsed().as_millis() as u64,
            "ok": r.is_ok(),
            "error": r.as_ref().err().cloned().unwrap_or_default(),
        }),
    );
    r
}

fn api_inner(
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
    fingerprint: String,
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
                // The engine's own name for a key that answered a real call is
                // `key_authenticated`; without it here a verified key drew its
                // letter and never a tick, which is the missing green light.
                "verified" | "healthy" | "key_authenticated" | "authenticated" => {
                    KeyState::Healthy
                }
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
            fingerprint: key_fingerprint(p),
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
    // Whether the drawing shows its faces (solid) or only its edges. Saved, so
    // the state a person left it in is the state it opens in next time.
    core_solid: bool,
    // The folder the workspace page reads. Saved, because a folder someone chose
    // once is not a thing to ask for again on every start.
    #[serde(default)]
    projects: String,
    /// One model per arena card. An empty entry means that card is automatic:
    /// the engine picks, and picks a different model for each card.
    #[serde(default)]
    arena: Vec<String>,
    /// How many models the arena asks for. Zero is automatic, and it stays
    /// automatic across restarts and updates.
    #[serde(default)]
    arena_count: usize,
}

impl Default for Prefs {
    fn default() -> Self {
        Self {
            lang: String::from("ar"),
            // A modest window: chic, not a wall.
            width: 1440.0,
            height: 900.0,
            x: 200.0,
            y: 120.0,
            tab: 0,
            provider: String::new(),
            model: String::new(),
            base_url: String::new(),
            keyless: false,
            core_solid: true,
            projects: String::new(),
            arena: Vec::new(),
            arena_count: 0,
        }
    }
}

fn prefs_path() -> std::path::PathBuf {
    if let Ok(p) = std::env::var("PROTO_PREFS") {
        return p.into();
    }
    session_path().with_file_name("shell-prefs.json")
}

static LEGACY_CLEANUP_ERROR: std::sync::OnceLock<String> = std::sync::OnceLock::new();

/// The old shell kept a sealed copy of every key beside its preferences. Two
/// install layouts produced two paths for it: with the launcher the preferences
/// sit in {app}\data and the file is {app}\data\data\keys.bin; standalone the
/// preferences sit one level up and the file is {app}\data\keys.bin. Both are
/// removed here, by exact name, before anything reads preferences. Nothing else
/// in those folders is touched: {app}\data holds the person's files and
/// {app}\data\secrets belongs to the engine.
fn clean_legacy_shell_credentials() -> std::io::Result<()> {
    let prefs = prefs_path();
    // The launch method must not decide which file is deleted. The launcher sets
    // PROTO_PREFS to {app}\data\prefs.json, so deriving the folder from it lands on
    // {app}\data\data and never reaches {app}\data\keys.bin. session_path() is the
    // one location both launch methods share: {app}\data with the launcher,
    // %LOCALAPPDATA%\Continuum without it. Its parent holds both layouts.
    let base = session_path()
        .parent()
        .map(|p| p.to_path_buf())
        .unwrap_or_else(|| prefs.with_file_name("data"));
    let mut paths = vec![base.join("keys.bin"), base.join("keys.bin.tmp"),
                         base.join("data").join("keys.bin"), base.join("data").join("keys.bin.tmp"),
                         prefs.with_extension("json.tmp")];
    // The third layout the two above miss: started without the launcher, base is
    // %LOCALAPPDATA%\Continuum, so {app}\data\data\keys.bin is under neither it
    // nor the launcher's base. The app folder itself does not depend on how the
    // shell was started, so the file is named from there.
    // The app root does not depend on how the shell was started, so the files are
    // named from there. The exe is installed at {app}\shell\continuum-shell.exe,
    // which makes the root the folder above the exe's own; a flat layout puts the
    // exe at the root itself. Both are covered, and nothing already on the list is
    // taken off it.
    if let Ok(exe) = std::env::current_exe() {
        let mut roots: Vec<std::path::PathBuf> = Vec::new();
        if let Some(here) = exe.parent() {
            roots.push(here.to_path_buf());
            if let Some(above) = here.parent() {
                roots.push(above.to_path_buf());
            }
        }
        for root in roots {
            for rel in ["keys.bin", "data/keys.bin", "data/data/keys.bin"] {
                paths.push(root.join(rel));
                paths.push(root.join(format!("{rel}.tmp")));
            }
        }
    }
    paths.dedup();
    for path in paths {
        match std::fs::remove_file(&path) {
            Ok(()) => {},
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => {},
            Err(e) => return Err(std::io::Error::new(e.kind(), format!("{}: {e}", path.display()))),
        }
    }
    match std::fs::read(&prefs) {
        Ok(bytes) => {
            if let Ok(serde_json::Value::Object(mut fields)) = serde_json::from_slice(&bytes) {
                if fields.remove("key_tails").is_some() {
                    let tmp = prefs.with_extension("json.tmp");
                    std::fs::write(&tmp, serde_json::to_vec_pretty(&fields)?)?;
                    std::fs::rename(&tmp, &prefs)?;
                }
            }
        }
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => {},
        Err(e) => return Err(e),
    }
    Ok(())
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
    take!("core_solid", p.core_solid);
    // These three were written to the file and never read back: the workspace
    // folder and the arena's own choices were saved and then ignored on the next
    // start.
    take!("projects", p.projects);
    take!("arena", p.arena);
    take!("arena_count", p.arena_count);
    // A saved size under the window's floor would open the window at a size the
    // layout cannot hold - the four arena cards stop fitting below 1180x760 - so
    // it is raised to the floor here and written back, once, rather than opening
    // small and leaving the person to resize it.
    // The window must fit the machine it is opening on. A saved size below the
    // layout's floor, or larger than this screen's work area, becomes the window
    // this machine should get: min(1440x900, work area less the margin), centred.
    // Clipping a saved size to the floor left people on the smallest window the
    // design survives; clipping it to the work area left it off the edge.
    const FLOOR: (f32, f32) = (1180.0, 760.0);
    let (bw, bh, bx, by) = window_box();
    if p.width < FLOOR.0 || p.height < FLOOR.1 || p.width > bw || p.height > bh {
        p.width = bw;
        p.height = bh;
        p.x = bx;
        p.y = by;
        let _ = write_prefs(&p);
    }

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
    let _ = write_prefs(p);
}

fn write_prefs(p: &Prefs) -> std::io::Result<()> {
    let path = prefs_path();
    if let Some(dir) = path.parent() {
        std::fs::create_dir_all(dir)?;
    }
    let tmp = path.with_extension("json.tmp");
    let body = serde_json::to_vec_pretty(p)?;
    std::fs::write(&tmp, body)?;
    std::fs::rename(&tmp, &path)
}

async fn fetch_provider_models(id: String) -> Result<Vec<String>, String> {
    tokio::task::spawn_blocking(move || {
        if id.is_empty() || !id.bytes().all(|c| c.is_ascii_alphanumeric() || b"-_.".contains(&c)) {
            return Err("invalid_provider".to_string());
        }
        let sess = load_session().map_err(|_| "engine_unavailable".to_string())?;
        let url = format!("{}/v1/providers/{}/models", sess.endpoint.trim_end_matches('/'), id);
        let response = ureq::get(&url)
            .timeout(std::time::Duration::from_secs(25))
            .set("Authorization", &format!("Bearer {}", sess.token))
            .call().map_err(|_| "engine_request_failed".to_string())?;
        let body = response.into_string().map_err(|_| "invalid_response".to_string())?;
        let reply: serde_json::Value = serde_json::from_str(&body).map_err(|_| "invalid_response".to_string())?;
        let mut items: Vec<String> = reply["models"].as_array().into_iter().flatten()
            .filter_map(|row| row["id"].as_str()).filter(|id| !id.is_empty()).map(str::to_owned).collect();
        items.sort();
        items.dedup();
        if items.is_empty() {
            let code = reply["error"].as_str().filter(|v| !v.is_empty() && v.len() <= 48 && v.bytes().all(|x| x.is_ascii_alphanumeric() || x == b'_'));
            return Err(code.unwrap_or("no_models").to_owned());
        }
        Ok(items)
    }).await.map_err(|_| "engine_request_failed".to_string())?
}

fn providers_blocking() -> Result<(Session, Vec<Prov>, String), String> {
    let s = load_session()?;
    let v = api(&s, "GET", "/providers", None)?;
    let list = parse_providers(&v);
    Ok((s.clone(), list, s.endpoint.clone()))
}

/// Where new builds are published. Fixed: the shell never guesses a release URL.
const UPDATE_FEED: &str =
    "https://github.com/3mr10aa/Continuum/releases/latest/download/latest.json";

/// Where the updater the installer shipped actually is, and the folder it belongs
/// to. The executable lives in `{app}\shell` and the installer puts `update.ps1`
/// in `{app}`, so looking only beside the executable found nothing on every real
/// install and the check could never run. The script is looked for beside the
/// executable and then in its parent folders, and the folder it is found in is the
/// one the updater is told to work on.
fn find_updater() -> Option<(std::path::PathBuf, std::path::PathBuf)> {
    let mut dir = std::env::current_exe()
        .ok()
        .and_then(|p| p.parent().map(|d| d.to_path_buf()))?;
    for _ in 0..3 {
        let script = dir.join("update.ps1");
        if script.is_file() {
            return Some((script, dir));
        }
        dir = dir.parent().map(|p| p.to_path_buf())?;
    }
    None
}

/// The folders the search covered, so a failure names all of them instead of one.
fn updater_search_paths() -> Vec<String> {
    let mut out: Vec<String> = Vec::new();
    if let Some(mut dir) = std::env::current_exe()
        .ok()
        .and_then(|p| p.parent().map(|d| d.to_path_buf()))
    {
        for _ in 0..3 {
            out.push(dir.join("update.ps1").display().to_string());
            match dir.parent().map(|p| p.to_path_buf()) {
                Some(p) => dir = p,
                None => break,
            }
        }
    }
    out
}

/// Run the shipped updater in check mode and report what it said.
/// The contract: exit 0 = up to date, 10 = a newer version exists, 2 = error.
/// Nothing here downloads anything; the updater owns that.
async fn do_update_check(apply: bool) -> (i32, String, String) {
    let join = tokio::task::spawn_blocking(move || {
        let (script, dir) = match find_updater() {
            Some(found) => found,
            None => {
                return (
                    -1,
                    String::new(),
                    format!(
                        "مفيش update.ps1 جنب البرنامج ولا في الفولدر اللي فوقه ({})",
                        updater_search_paths().join(" · ")
                    ),
                )
            }
        };
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            let out = std::process::Command::new("powershell")
                .arg("-NoProfile")
                .arg("-ExecutionPolicy")
                .arg("Bypass")
                .arg("-File")
                .arg(&script)
                .arg("-AppDir")
                .arg(&dir)
                .arg(if apply { "-Apply" } else { "-Check" })
                .arg("-Force")
                .creation_flags(0x08000000)
                .output();
            return match out {
                Ok(o) => (
                    o.status.code().unwrap_or(-1),
                    String::from_utf8_lossy(&o.stdout).trim().to_string(),
                    String::from_utf8_lossy(&o.stderr).trim().to_string(),
                ),
                Err(e) => (-1, String::new(), format!("{e}")),
            };
        }
        #[cfg(not(windows))]
        {
            (
                -1,
                String::new(),
                String::from("المحدّث بيشتغل على ويندوز بس"),
            )
        }
    })
    .await;
    match join {
        Ok(r) => r,
        Err(_) => (-1, String::new(), String::from("الفحص ما قدرش يقوم")),
    }
}

async fn do_providers() -> Result<(String, Vec<Prov>), String> {
    static LOGO_WORKER: std::sync::Once = std::sync::Once::new();
    LOGO_WORKER.call_once(|| { std::thread::spawn(ensure_logos); });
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

fn key_fingerprint(reply: &serde_json::Value) -> String {
    reply.get("fingerprint").and_then(|v| v.as_str())
        .filter(|v| v.len() == 8 && v.bytes().all(|b| b.is_ascii_hexdigit()))
        .unwrap_or("").to_owned()
}

#[derive(Debug, Clone)]
enum SaveKeyError { Offline, Refused }

async fn do_save(prov: String, key: String) -> Result<String, SaveKeyError> {
    tokio::task::spawn_blocking(move || {
        let s = load_session().map_err(|_| SaveKeyError::Offline)?;
        let url = format!("{}/v1/providers/{}/key", s.endpoint.trim_end_matches('/'), prov);
        let result = ureq::post(&url).timeout(std::time::Duration::from_secs(4))
            .set("Authorization", &format!("Bearer {}", s.token))
            .set("Content-Type", "application/json")
            .send_string(&serde_json::json!({"key": key}).to_string());
        let response = match result {
            Ok(response) => response,
            Err(ureq::Error::Transport(_)) => return Err(SaveKeyError::Offline),
            Err(ureq::Error::Status(401 | 403 | 503, _)) => return Err(SaveKeyError::Offline),
            Err(_) => return Err(SaveKeyError::Refused),
        };
        let body = response.into_string().map_err(|_| SaveKeyError::Refused)?;
        let reply: serde_json::Value = serde_json::from_str(&body).map_err(|_| SaveKeyError::Refused)?;
        if reply["ok"].as_bool() != Some(true) || reply["provider"].as_str() != Some(prov.as_str()) {
            return Err(SaveKeyError::Refused);
        }
        Ok(key_fingerprint(&reply))
    }).await.unwrap_or(Err(SaveKeyError::Refused))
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


/// Start the local engine from beside the executable. Nothing is installed, no
/// service is created, and the engine's own code is untouched: this only runs
/// the command that already exists, in the folder that already holds it, and
/// returns the process's own sentence when it fails.
async fn start_engine() -> String {
    tokio::task::spawn_blocking(move || {
        let exe = std::env::current_exe().ok();
        let dir = exe
            .as_ref()
            .and_then(|p| p.parent().map(|d| d.to_path_buf()))
            .unwrap_or_else(|| std::path::PathBuf::from("."));
        // The engine ships inside the package: `runtime\python.exe` sits beside
        // this executable with the engine and its libraries already in it, so the
        // machine needs no Python of its own. A Python found on the machine is the
        // fallback, tried in the order Windows and Linux spell it.
        let data = session_path()
            .parent()
            .map(|d| d.to_path_buf())
            .unwrap_or_else(|| dir.clone());
        let mut candidates: Vec<std::path::PathBuf> = Vec::new();
        let bundled = if cfg!(windows) {
            dir.join("runtime").join("python.exe")
        } else {
            dir.join("runtime").join("bin").join("python3")
        };
        candidates.push(bundled);
        for name in ["python", "python3", "py"] {
            candidates.push(std::path::PathBuf::from(name));
        }
        let mut last = String::new();
        // The engine's own output goes to a file that stays: stdout and the whole
        // stderr, not the last line of it. A failure nobody can read is a failure
        // nobody can fix.
        let log_path = data.join("engine.log");
        for py_path in candidates {
            let py = py_path.to_string_lossy().to_string();
            let log = std::fs::OpenOptions::new()
                .create(true)
                .append(true)
                .open(&log_path)
                .ok();
            let mut cmd = std::process::Command::new(&py_path);
            cmd.args(["-m", "continuum_mcp"])
                .current_dir(&dir)
                .env("CONTINUUM_ALLOW_PLAINTEXT_KEYS", "1")
                // The engine's own session file is the one the shell reads: one
                // file, one endpoint, no guessing between two defaults.
                .env("CONTINUUM_API_SESSION_PATH", session_path())
                .env("CONTINUUM_DATA_DIR", &data)
                .stdin(std::process::Stdio::null())
                .stdout(match &log {
                    Some(f) => match f.try_clone() {
                        Ok(handle) => std::process::Stdio::from(handle),
                        Err(_) => std::process::Stdio::null(),
                    },
                    None => std::process::Stdio::null(),
                })
                .stderr(std::process::Stdio::piped());
            #[cfg(windows)]
            {
                // No console window: the engine's output is read from its stderr
                // pipe and shown in the application, not in a black box that
                // flashes and disappears.
                use std::os::windows::process::CommandExt;
                cmd.creation_flags(0x08000000);
            }
            let out = cmd.spawn();
            match out {
                Ok(mut child) => {
                    // Give it a moment: a package that is not installed exits at
                    // once, and that exit is the answer the person needs.
                    std::thread::sleep(std::time::Duration::from_millis(1200));
                    match child.try_wait() {
                        Ok(Some(st)) => {
                            let mut buf = String::new();
                            if let Some(mut e) = child.stderr.take() {
                                use std::io::Read;
                                let _ = e.read_to_string(&mut buf);
                            }
                            // Everything it said goes to the log; the person sees
                            // the last three lines and the path to the rest.
                            if let Some(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(&log_path).ok() {
                                use std::io::Write;
                                let _ = writeln!(
                                    f,
                                    "--- {} exited ({}) ---\n{}",
                                    py,
                                    st,
                                    if buf.trim().is_empty() { "(no output)" } else { buf.trim_end() }
                                );
                            }
                            let tail: Vec<&str> = buf
                                .lines()
                                .filter(|l| !l.trim().is_empty())
                                .collect();
                            let shown = if tail.is_empty() {
                                st.to_string()
                            } else {
                                tail[tail.len().saturating_sub(3)..].join(" | ")
                            };
                            last = format!(
                                "exited\u{1}{}\u{1}{}\u{1}{}",
                                py,
                                shown,
                                log_path.display()
                            );
                            continue;
                        }
                        _ => {
                            return format!("running\u{1}{}\u{1}{}", py, dir.display());
                        }
                    }
                }
                Err(e) => {
                    event(
                        "engine_start",
                        serde_json::json!({
                            "interpreter": py,
                            "result": "not_started",
                            "error": e.to_string(),
                        }),
                    );
                    // The diagnosis comes from the error's own kind, never from a
                    // guess: "not found" and "found but refused" are different
                    // problems and send the person to different places.
                    let kind = match e.kind() {
                        std::io::ErrorKind::NotFound => "missing",
                        std::io::ErrorKind::PermissionDenied => "denied",
                        _ => "failed",
                    };
                    last = format!("{}\u{1}{}\u{1}{}", kind, py, e);
                }
            }
        }
        last
    })
    .await
    .unwrap_or_else(|e| format!("تعذّر تشغيل العملية ({})", e))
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

#[derive(Clone, Default)]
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
    /// The answer's meta line: which model wrote it, when, and how many tokens.
    /// Empty on the person's own messages and on anything the engine did not
    /// report - an invented number there would be a lie about what ran.
    model: String,
    at: String,
    tokens: u32,
    /// A line the engine asked rather than a model's answer: it carries no model
    /// and no tokens, so it is never drawn as an answer.
    asked: bool,
    /// A line that came out of a seed file rather than out of a conversation.
    /// It says so on its face: a still taken with a seed must never be mistaken
    /// for a still of a real exchange.
    seeded: bool,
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

// ---------------------------------------------------------------------------
// The arena's contest, headless.
//
// A round is a parameter: four models by default, and a second round may run
// with four different ones. Every answer is kept attributed to its round and
// slot, and that attribution stops here - the judge receives the request and
// the answers under bare letters, in an order that carries no authorship, and
// nothing else. A judge that cannot answer, or that names a letter nobody wore,
// records no winner rather than awarding one: the page must never be able to
// say the arena picked something when it did not.
// ---------------------------------------------------------------------------

#[derive(Clone, Default)]
struct ArenaAnswer {
    round: usize,
    slot: usize,
    model: String,
    provider: String,
    text: String,
    error: Option<String>,
    /// The engine's own timestamp for the call, so the log line and the answer
    /// agree about when it happened.
    at: String,
}

impl ArenaAnswer {
    /// An answer counts only if the call came back with text in it.
    fn ok(&self) -> bool {
        self.error.is_none() && !self.text.trim().is_empty()
    }
}

#[derive(Clone, Default)]
struct ArenaVerdict {
    /// The number the judge chose, as it wrote it.
    label: String,
    reason: String,
    /// Index into the answer list, resolved from the number. Never the model.
    winner: Option<usize>,
    /// Every answer the judge ranked, best first, as answer indices. This is the
    /// verdict's object: it is keyed by answer, and the attribution of who wrote
    /// which answer lives in the log, not here.
    rank: Vec<usize>,
    judged: bool,
    /// Why there is no verdict, when there is none. Shown instead of a winner.
    note: String,
}

/// Answer numbers, and only numbers: no model, no round, no position in the
/// block. The judge ranks answers by number and never learns who wrote them.
fn arena_labels(n: usize) -> Vec<String> {
    (1..=n).map(|i| i.to_string()).collect()
}

/// The order the judge reads in. Sorting by a hash of the answer text is stable
/// for a rerun of the same answers and carries no authorship: two answers from
/// the same model do not sit together, and a round's first answer is not first
/// in the block.
fn arena_blind_order(answers: &[ArenaAnswer]) -> Vec<usize> {
    let mut idx: Vec<usize> = answers
        .iter()
        .enumerate()
        .filter(|(_, a)| a.ok())
        .map(|(i, _)| i)
        .collect();
    idx.sort_by_key(|&i| {
        let mut h: u64 = 1469598103934665603;
        for b in answers[i].text.as_bytes() {
            h ^= *b as u64;
            h = h.wrapping_mul(1099511628211);
        }
        (h, i)
    });
    idx
}

/// What the judge receives. `pairs` maps each letter to the answer index it
/// stands for; that mapping never leaves this process as part of the prompt.
fn arena_blind_block(prompt: &str, answers: &[ArenaAnswer]) -> (String, Vec<(String, usize)>) {
    let order = arena_blind_order(answers);
    let labels = arena_labels(order.len());
    let mut out = String::new();
    out.push_str(&format!("الطلب:\n{}\n\nالإجابات:\n", prompt.trim()));
    let mut pairs = Vec::new();
    for (n, &i) in order.iter().enumerate() {
        out.push_str(&format!(
            "\n--- إجابة {} ---\n{}\n",
            labels[n],
            answers[i].text.trim()
        ));
        pairs.push((labels[n].clone(), i));
    }
    out.push_str("\n--- نهاية الإجابات ---\n");
    (out, pairs)
}

fn arena_verdict_prompt(block: &str) -> String {
    format!(
        "{}\n\nرتّب الإجابات من الأفضل للأسوأ. ردّ بثلاث سطور فقط، وبنفس الشكل:\nWINNER: <رقم>\nRANK: <أرقام مفصولة بفاصلة، الأفضل الأول>\nREASON: <سبب قصير>",
        block
    )
}

/// Read the judge's reply. A reply that names nothing, or names a letter that
/// is not in the contest, is recorded as no verdict with the reason - never as
/// a win for whoever happened to be first.
fn arena_parse_verdict(raw: &str, pairs: &[(String, usize)]) -> ArenaVerdict {
    let mut v = ArenaVerdict::default();
    let mut rank_raw: Vec<String> = Vec::new();
    for line in raw.lines() {
        let l = line.trim();
        if let Some(rest) = l.strip_prefix("WINNER:") {
            v.label = rest
                .trim()
                .trim_matches(|c: char| !c.is_ascii_digit())
                .to_string();
        } else if let Some(rest) = l.strip_prefix("RANK:") {
            rank_raw = rest
                .split(|c: char| c == ',' || c == '،' || c.is_whitespace())
                .map(|x| x.trim_matches(|c: char| !c.is_ascii_digit()).to_string())
                .filter(|x| !x.is_empty())
                .collect();
        } else if let Some(rest) = l.strip_prefix("REASON:") {
            v.reason = rest.trim().to_string();
        }
    }
    for lab in rank_raw.iter() {
        if let Some((_, i)) = pairs.iter().find(|(l, _)| l == lab) {
            if !v.rank.contains(i) {
                v.rank.push(*i);
            }
        }
    }
    if v.label.is_empty() {
        v.note = "المحكّم مردّش باختيار".to_string();
        return v;
    }
    match pairs.iter().find(|(lab, _)| *lab == v.label) {
        Some((_, i)) => {
            v.winner = Some(*i);
            v.judged = true;
        }
        None => {
            v.note = format!("المحكّم اختار {} ومفيش إجابة بالرقم ده", v.label);
        }
    }
    v
}

/// Every answering key contests; a key that fails keeps its place with the
/// error in it, so the contest's shape does not depend on which keys worked.
fn arena_collect(rounds: &[(usize, Vec<ArenaAnswer>)]) -> Vec<ArenaAnswer> {
    let mut all = Vec::new();
    for (r, rows) in rounds.iter() {
        for a in rows.iter() {
            let mut a = a.clone();
            a.round = *r;
            all.push(a);
        }
    }
    all
}

/// A verdict needs at least two answers to compare and a judge that answered.
fn arena_verdict(answers: &[ArenaAnswer], raw: Option<&str>) -> ArenaVerdict {
    let live = answers.iter().filter(|a| a.ok()).count();
    if live < 2 {
        let mut v = ArenaVerdict::default();
        v.note = format!("مفيش حكم: {} إجابة سليمة بس", live);
        return v;
    }
    let (_block, pairs) = arena_blind_block("", answers);
    match raw {
        None => {
            let mut v = ArenaVerdict::default();
            v.note = "مفيش حكم: المحكّم ماوصلش".to_string();
            v
        }
        Some(raw) => arena_parse_verdict(raw, &pairs),
    }
}

/// GET /v1/geometry?path= - the engine's geometry route. It answers with the
/// canonical model and its verify, or with a refusal that says why. A DWG the
/// engine will not read is not an empty model, so the refusal is carried up as
/// text and the page prints it rather than drawing nothing.
fn percent_encode(raw: &str) -> String {
    let mut out = String::new();
    for b in raw.as_bytes() {
        match *b {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'-' | b'_' | b'.' | b'~' | b'/' | b':' => {
                out.push(*b as char)
            }
            _ => out.push_str(&format!("%{:02X}", b)),
        }
    }
    out
}

async fn do_geometry(path: String) -> Result<serde_json::Value, String> {
    let join = tokio::task::spawn_blocking(move || {
        let s = load_session()?;
        api_slow(
            &s,
            "GET",
            &format!("/geometry?path={}", percent_encode(&path)),
            None,
            120,
        )
    })
    .await;
    match join {
        Ok(r) => r,
        Err(_) => Err("تعذّر تنفيذ الطلب".to_string()),
    }
}

/// Where the app writes its own log lines: beside the session file, the same
/// directory the Logs page already reads.
fn arena_log_dir() -> Option<std::path::PathBuf> {
    std::env::var("PROTO_SESSION")
        .ok()
        .and_then(|p| std::path::Path::new(&p).parent().map(|d| d.to_path_buf()))
        .or_else(|| std::env::var("CONTINUUM_DATA_DIR").ok().map(std::path::PathBuf::from))
}

/// Which model produced which answer, and when, is written here on the way past.
/// This file is the only place that attribution exists: the judge never sees it.
fn arena_log_answer(a: &ArenaAnswer) {
    let Some(dir) = arena_log_dir() else {
        if std::env::var("PROTO_ARENA_DEBUG").is_ok() {
            eprintln!("arena log: no dir");
        }
        return;
    };
    use std::io::Write;
    if let Ok(mut f) = std::fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(dir.join("arena.log"))
    {
        let line = serde_json::json!({
            "at": a.at,
            "round": a.round,
            "column": a.slot + 1,
            "model": a.model,
            "provider": a.provider,
            "answered": a.ok(),
            "error": a.error,
        });
        let _ = writeln!(f, "{}", line);
        if std::env::var("PROTO_ARENA_DEBUG").is_ok() {
            eprintln!("arena log: wrote {} to {}", line, dir.display());
        }
    } else if std::env::var("PROTO_ARENA_DEBUG").is_ok() {
        eprintln!("arena log: open failed in {}", dir.display());
    }
}

/// One round against the engine: the round's specs, one request, every model's
/// own answer. `arena: false` - the engine's own arena judges with a provider,
/// and the verdict here is ours, formed after the answers are collected.
fn arena_round_call(specs: &[serde_json::Value], request: &str, purpose: &str) -> Result<Vec<serde_json::Value>, String> {
    let s = load_session()?;
    let body = serde_json::json!({
        "purpose": purpose,
        "models": specs,
        "messages": [{ "role": "user", "content": request }]
    });
    let v = api_slow(&s, "POST", "/runs", Some(body), 300)?;
    let run = v.get("run").cloned().unwrap_or(v);
    Ok(run
        .get("models")
        .and_then(|x| x.as_array())
        .cloned()
        .unwrap_or_default())
}

/// The whole contest, headless: every round in order, then one blind verdict.
/// `judge` is a single spec. If it is one of the contestants, that is recorded
/// in the verdict's note rather than hidden, because a contest judged by one of
/// its own entries is not a contest.
fn arena_contest(
    prompt: &str,
    rounds: Vec<Vec<serde_json::Value>>,
    judge: serde_json::Value,
) -> Result<(Vec<ArenaAnswer>, ArenaVerdict), String> {
    let judge_name = judge.get("model").and_then(|x| x.as_str()).unwrap_or("").to_string();
    let mut answers: Vec<ArenaAnswer> = Vec::new();
    let mut contestant_names: Vec<String> = Vec::new();
    for (r, specs) in rounds.iter().enumerate() {
        let names: Vec<String> = specs
            .iter()
            .map(|sp| sp.get("model").and_then(|x| x.as_str()).unwrap_or("").to_string())
            .collect();
        let rows = match arena_round_call(specs, prompt, &format!("arena round {}", r + 1)) {
            Ok(rows) => rows,
            // A round that never reached the engine still keeps its columns, with
            // the reason in them: the page's shape cannot depend on the network.
            Err(e) => {
                for (sl, name) in names.iter().enumerate() {
                    answers.push(ArenaAnswer {
                        round: r + 1,
                        slot: sl,
                        model: name.clone(),
                        provider: specs[sl].get("provider").and_then(|x| x.as_str()).unwrap_or("").to_string(),
                        text: String::new(),
                        error: Some(e.clone()),
                        at: String::new(),
                    });
                }
                continue;
            }
        };
        for (sl, row) in rows.iter().enumerate() {
            let model = row
                .get("name")
                .and_then(|x| x.as_str())
                .map(|x| x.to_string())
                .or_else(|| names.get(sl).cloned())
                .unwrap_or_default();
            let err = row.get("error").and_then(|x| x.as_str()).map(|x| x.to_string());
            answers.push(ArenaAnswer {
                round: r + 1,
                slot: sl,
                model: model.clone(),
                provider: specs
                    .get(sl)
                    .and_then(|sp| sp.get("provider"))
                    .and_then(|x| x.as_str())
                    .unwrap_or("")
                    .to_string(),
                text: row
                    .get("output")
                    .and_then(|x| x.as_str())
                    .unwrap_or("")
                    .to_string(),
                error: err,
                at: row
                    .get("started_at")
                    .and_then(|x| x.as_str())
                    .unwrap_or("")
                    .to_string(),
            });
            arena_log_answer(answers.last().unwrap());
            contestant_names.push(model);
        }
    }
    let (block, pairs) = arena_blind_block(prompt, &answers);
    let live = answers.iter().filter(|a| a.ok()).count();
    if live < 2 {
        let mut v = ArenaVerdict::default();
        v.note = format!("مفيش حكم: {} إجابة سليمة بس", live);
        return Ok((answers, v));
    }
    // The judge is called with the blind block and nothing else: no model name,
    // no round, no table. `pairs` stays here.
    let raw = arena_round_call(&[judge], &arena_verdict_prompt(&block), "arena verdict")?
        .first()
        .cloned();
    let mut v = match raw {
        None => ArenaVerdict {
            note: "مفيش حكم: المحكّم مارجعش".to_string(),
            ..Default::default()
        },
        Some(row) => {
            if let Some(e) = row.get("error").and_then(|x| x.as_str()) {
                ArenaVerdict {
                    note: format!("مفيش حكم: المحكّم فشل ({})", e),
                    ..Default::default()
                }
            } else {
                let text = row.get("output").and_then(|x| x.as_str()).unwrap_or("");
                arena_parse_verdict(text, &pairs)
            }
        }
    };
    if !judge_name.is_empty() && contestant_names.iter().any(|n| *n == judge_name) {
        let extra = format!("المحكّم {} كان من المتنافسين", judge_name);
        v.note = if v.note.is_empty() { extra } else { format!("{} · {}", v.note, extra) };
    }
    Ok((answers, v))
}

/// Headless run of the whole contest, PROTO_ARENA_RUN=<file>. The file is
/// `{prompt, rounds: [[spec, ...], ...], judge: spec}`. It prints every answer
/// with its round and slot, then the blind block, then the verdict.
fn arena_headless(path: &str) -> Result<(), String> {
    let raw = std::fs::read_to_string(path).map_err(|e| e.to_string())?;
    let v: serde_json::Value = serde_json::from_str(&raw).map_err(|e| e.to_string())?;
    let prompt = v.get("prompt").and_then(|x| x.as_str()).unwrap_or("").to_string();
    let rounds: Vec<Vec<serde_json::Value>> = v
        .get("rounds")
        .and_then(|x| x.as_array())
        .map(|rs| {
            rs.iter()
                .map(|r| r.as_array().cloned().unwrap_or_default())
                .collect()
        })
        .unwrap_or_default();
    let judge = v.get("judge").cloned().unwrap_or(serde_json::json!({}));
    let (answers, verdict) = arena_contest(&prompt, rounds, judge)?;
    println!("=== ANSWERS ===");
    for a in answers.iter() {
        println!(
            "round {} slot {} · {} · {}",
            a.round,
            a.slot + 1,
            a.model,
            if a.ok() { "answered" } else { "no answer" }
        );
        if let Some(e) = a.error.as_ref() {
            println!("   error: {}", e);
        }
    }
    let (block, _pairs) = arena_blind_block(&prompt, &answers);
    println!("=== BLIND BLOCK ===\n{}\n=== END ===", block);
    println!(
        "=== VERDICT ===\njudged: {}\nlabel: {}\nreason: {}\nnote: {}\nwinner: {:?}",
        verdict.judged, verdict.label, verdict.reason, verdict.note, verdict.winner
    );
    if let Some(i) = verdict.winner {
        let a = &answers[i];
        println!("winner is round {} slot {} ({})", a.round, a.slot + 1, a.model);
    }
    Ok(())
}

/// Headless proof of the contest's rules, run with PROTO_ARENA_SELFTEST=1.
/// It prints what the judge would receive and the three ways a verdict can be
/// read, so the blindness and the honest degradation are visible without a
/// window or a key.
fn arena_selftest() {
    let mk = |r: usize, sl: usize, m: &str, t: &str, e: Option<&str>| ArenaAnswer {
        round: r,
        slot: sl,
        model: m.to_string(),
        provider: "p".to_string(),
        text: t.to_string(),
        error: e.map(|x| x.to_string()),
        at: "2026-12-12T04:40:00+0200".to_string(),
    };
    let answers = vec![
        mk(1, 0, "model-alpha", "الجواب الأول: استخدم الترتيب.", None),
        mk(1, 1, "model-beta", "الجواب الثاني: ابدأ بالمدخلات.", None),
        mk(2, 0, "model-gamma", "الجواب الثالث: الحل الأنسب هو التحقق أولاً.", None),
        mk(2, 1, "model-delta", "", Some("HTTP 429")),
    ];
    let (block, pairs) = arena_blind_block("اشرح إزاي تراجع كود", &answers);
    println!("=== BLOCK ===\n{}\n=== END ===", block);
    let leak: Vec<&str> = answers
        .iter()
        .map(|a| a.model.as_str())
        .filter(|m| block.contains(m))
        .collect();
    println!("model names in the block: {:?}", leak);
    println!("letters: {:?}", pairs.iter().map(|(l, _)| l.clone()).collect::<Vec<_>>());
    let good = arena_parse_verdict("WINNER: 2\nRANK: 2,1,3\nREASON: أوضح", &pairs);
    println!("good  -> judged={} label={} winner={:?} rank={:?} note={:?}", good.judged, good.label, good.winner, good.rank, good.note);
    let bad = arena_parse_verdict("WINNER: 9\nREASON: لا", &pairs);
    println!("bad   -> judged={} label={} winner={:?} note={:?}", bad.judged, bad.label, bad.winner, bad.note);
    let none = arena_verdict(&answers, None);
    println!("none  -> judged={} note={:?}", none.judged, none.note);
    let one = arena_verdict(&answers[3..], Some("WINNER: A\nREASON: x"));
    println!("one   -> judged={} note={:?}", one.judged, one.note);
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
    let started = std::time::Instant::now();
    let r = api_slow_inner(sess, method, path, body, secs);
    event(
        "http",
        serde_json::json!({
            "method": method,
            "path": path,
            "ms": started.elapsed().as_millis() as u64,
            "ok": r.is_ok(),
            "error": r.as_ref().err().cloned().unwrap_or_default(),
        }),
    );
    r
}

fn api_slow_inner(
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

/// The arena's entrants. The engine is meant to choose the model, and the arena
/// endpoint takes a list of fully named specs, so the shell resolves one id per
/// provider from that provider's own model list and records that it did: this is
/// a fallback, and the line it writes says so.
async fn do_arena(
    ready: Vec<(String, String, String, String)>,
    count: usize,
    request: String,
) -> Result<serde_json::Value, String> {
    let mut models: Vec<serde_json::Value> = Vec::new();
    let mut missing: Vec<String> = Vec::new();
    // Every card takes a different model. Before this every card was handed the
    // first id its provider listed, so five cards on one provider were five copies
    // of the same model - an arena of one contestant.
    let mut used: Vec<String> = Vec::new();
    for (id, name, base_url, chosen) in ready.into_iter().take(count) {
        match fetch_provider_models(id.clone()).await {
            Ok(list) if !list.is_empty() => {
                let pick = if !chosen.is_empty() && list.iter().any(|m| *m == chosen) {
                    chosen
                } else {
                    list.iter()
                        .find(|m| !used.contains(m))
                        .cloned()
                        .unwrap_or_else(|| list[0].clone())
                };
                used.push(pick.clone());
                models.push(serde_json::json!({
                    "name": name,
                    "provider": id,
                    "base_url": base_url,
                    "model": pick,
                    "keyless": false
                }));
            }
            _ => missing.push(name),
        }
    }
    if !missing.is_empty() {
        return Err(format!(
            "مفيش قايمة موديلات من: {}",
            missing.join(" · ")
        ));
    }
    // One line every run: which model id was sent for each provider, and why.
    event(
        "arena_models",
        serde_json::json!({
            "note": "first listed model per provider; the engine is meant to choose",
            "models": models.iter().map(|m| m["model"].clone()).collect::<Vec<_>>(),
        }),
    );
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
    /// What the engine said about the call itself: which model answered, how
    /// long it took and how many tokens it spent. Empty when it said nothing -
    /// a number nobody reported would be a number nobody measured.
    model: String,
    ms: u64,
    tokens: u64,
    /// The engine asked a question of its own instead of answering: the line is
    /// the application talking, not a model, and it is drawn as such.
    asked: bool,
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
            st.model.clear();
            st.ms = 0;
            st.tokens = 0;
            st.asked = false;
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
                let msg = if code == "no_verified_key" {
                    String::from(
                        "مفيش مفتاح اتأكد إنه شغال لسه، فمش هبعت لمزوّد من غير ما أعرف. افتح المفاتيح، دوس تحقق على مزوّد، وبعدها ابعت تاني.",
                    )
                } else if code == "model_required" {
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
                        if kind == "question" {
                            st.asked = true;
                        }
                        st.chars += d.chars().count();
                        st.last = Some(std::time::Instant::now());
                        st.deltas.push(d.to_string());
                    }
                }
                "model_call" => {
                    // The call's own facts: the model that answered, its latency
                    // and what it spent. Read from the event, never assumed.
                    let mut st = stream.lock().unwrap();
                    let prov = sse_field(&v, &["provider"]).unwrap_or("");
                    let mdl = sse_field(&v, &["model"]).unwrap_or("");
                    if !mdl.is_empty() {
                        st.model = if prov.is_empty() {
                            mdl.to_string()
                        } else {
                            format!("{}/{}", prov, mdl)
                        };
                    }
                    if let Some(ms) = v.get("latency_ms").and_then(|x| x.as_u64()) {
                        st.ms = ms;
                    }
                    if let Some(t) = v.pointer("/usage/total_tokens").and_then(|x| x.as_u64()) {
                        st.tokens = t;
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
                    // A clarifying question can arrive with the done frame alone:
                    // the frame says so itself, and a question that is drawn as an
                    // answer is the one thing this screen must never do.
                    let asked_flag = v
                        .get("asked")
                        .and_then(|b| b.as_bool())
                        .or_else(|| {
                            v.get("model")
                                .map(|m| m.is_null())
                                .filter(|_| v.get("asked").is_some())
                        })
                        .unwrap_or(false);
                    if asked_flag {
                        st.asked = true;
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
// النواة's display stage.
//
// The drawing on النواة is not painted by iced's own primitives: it is a surface
// of our own, drawn by a wgpu pipeline inside this window. iced 0.14 hosts that
// with `shader::Shader`, which hands a widget's rect to a `shader::Primitive`
// and lets it draw into the same render pass as the rest of the shell - no
// second window, no separate swapchain, nothing to composite afterwards.
//
// What is here today is the host, not the renderer: a primitive that fills its
// own rect through a pipeline of its own, so the road from the widget tree to
// wgpu is real and can be photographed. The render engine replaces `Probe`'s
// pipeline and its `draw`; the seam is this module and nothing else in the
// shell knows what is inside it.
// ---------------------------------------------------------------------------
mod stage {
    use iced::widget::shader::{self, Primitive, Program};
    use iced::{Length, Rectangle};

    // The wgpu the shell already renders with, reached through iced's own
    // re-export. Naming the crate here would let cargo resolve a second copy of
    // it, and types from two copies of wgpu do not mix.
    use iced::wgpu;

    const SRC: &str = r#"
struct Fill { color: vec4<f32> };
@group(0) @binding(0) var<uniform> fill: Fill;

struct Out { @builtin(position) pos: vec4<f32> };

@vertex
fn vs(@builtin(vertex_index) i: u32) -> Out {
    var p = array<vec2<f32>, 3>(
        vec2<f32>(-1.0, -1.0),
        vec2<f32>( 3.0, -1.0),
        vec2<f32>(-1.0,  3.0),
    );
    var o: Out;
    o.pos = vec4<f32>(p[i], 0.0, 1.0);
    return o;
}

@fragment
fn fs() -> @location(0) vec4<f32> {
    return fill.color;
}
"#;

    /// What the stage is asked to draw. Straight alpha, linear colour.
    #[derive(Debug, Clone, Copy)]
    pub struct Probe {
        pub fill: [f32; 4],
    }

    /// The pipeline is shared by every instance of the primitive, which is why
    /// the colour travels in a uniform written per frame rather than in here.
    pub struct Pipe {
        pipeline: wgpu::RenderPipeline,
        uniform: wgpu::Buffer,
        bind: wgpu::BindGroup,
    }

    #[derive(Debug)]
    pub struct ProbePrim {
        fill: [f32; 4],
    }

    impl Program<crate::Msg> for Probe {
        type State = ();
        type Primitive = ProbePrim;

        fn draw(
            &self,
            _state: &(),
            _cursor: iced::mouse::Cursor,
            _bounds: Rectangle,
        ) -> ProbePrim {
            ProbePrim { fill: self.fill }
        }
    }

    impl shader::Pipeline for Pipe {
        fn new(
            device: &wgpu::Device,
            _queue: &wgpu::Queue,
            format: wgpu::TextureFormat,
        ) -> Self {
            let module = device.create_shader_module(wgpu::ShaderModuleDescriptor {
                label: Some("continuum-stage"),
                source: wgpu::ShaderSource::Wgsl(SRC.into()),
            });
            let bgl = device.create_bind_group_layout(&wgpu::BindGroupLayoutDescriptor {
                label: Some("continuum-stage"),
                entries: &[wgpu::BindGroupLayoutEntry {
                    binding: 0,
                    visibility: wgpu::ShaderStages::FRAGMENT,
                    ty: wgpu::BindingType::Buffer {
                        ty: wgpu::BufferBindingType::Uniform,
                        has_dynamic_offset: false,
                        min_binding_size: None,
                    },
                    count: None,
                }],
            });
            let uniform = device.create_buffer(&wgpu::BufferDescriptor {
                label: Some("continuum-stage"),
                size: 16,
                usage: wgpu::BufferUsages::UNIFORM | wgpu::BufferUsages::COPY_DST,
                mapped_at_creation: false,
            });
            let bind = device.create_bind_group(&wgpu::BindGroupDescriptor {
                label: Some("continuum-stage"),
                layout: &bgl,
                entries: &[wgpu::BindGroupEntry {
                    binding: 0,
                    resource: uniform.as_entire_binding(),
                }],
            });
            let layout = device.create_pipeline_layout(&wgpu::PipelineLayoutDescriptor {
                label: Some("continuum-stage"),
                bind_group_layouts: &[&bgl],
                push_constant_ranges: &[],
            });
            let pipeline = device.create_render_pipeline(&wgpu::RenderPipelineDescriptor {
                label: Some("continuum-stage"),
                layout: Some(&layout),
                vertex: wgpu::VertexState {
                    module: &module,
                    entry_point: Some("vs"),
                    compilation_options: wgpu::PipelineCompilationOptions::default(),
                    buffers: &[],
                },
                fragment: Some(wgpu::FragmentState {
                    module: &module,
                    entry_point: Some("fs"),
                    compilation_options: wgpu::PipelineCompilationOptions::default(),
                    targets: &[Some(wgpu::ColorTargetState {
                        format,
                        blend: Some(wgpu::BlendState::ALPHA_BLENDING),
                        write_mask: wgpu::ColorWrites::ALL,
                    })],
                }),
                primitive: wgpu::PrimitiveState::default(),
                depth_stencil: None,
                multisample: wgpu::MultisampleState::default(),
                multiview: None,
                cache: None,
            });
            Self {
                pipeline,
                uniform,
                bind,
            }
        }
    }

    impl Primitive for ProbePrim {
        type Pipeline = Pipe;

        fn prepare(
            &self,
            pipe: &mut Pipe,
            _device: &wgpu::Device,
            queue: &wgpu::Queue,
            _bounds: &Rectangle,
            _viewport: &shader::Viewport,
        ) {
            let mut bytes = [0u8; 16];
            for (i, v) in self.fill.iter().enumerate() {
                bytes[i * 4..i * 4 + 4].copy_from_slice(&v.to_le_bytes());
            }
            queue.write_buffer(&pipe.uniform, 0, &bytes);
        }

        fn draw(&self, pipe: &Pipe, pass: &mut wgpu::RenderPass<'_>) -> bool {
            pass.set_pipeline(&pipe.pipeline);
            pass.set_bind_group(0, &pipe.bind, &[]);
            pass.draw(0..3, 0..1);
            true
        }
    }

    /// The stage as the page places it: a widget that owns the whole rect it is
    /// given. `fill` is straight-alpha; alpha 0 draws nothing.
    pub fn view(fill: [f32; 4]) -> iced::Element<'static, crate::Msg> {
        shader::Shader::new(Probe { fill })
            .width(Length::Fill)
            .height(Length::Fill)
            .into()
    }
}

// ---------------------------------------------------------------------------
// Windows compositing. The window is undecorated and transparent; these calls
// hand it to DWM as an acrylic surface so the desktop behind is blurred instead
// of covered. Win11 path: DWMWA_SYSTEMBACKDROP_TYPE = 3 (acrylic). Win10 path:
// SetWindowCompositionAttribute with ACCENT_ENABLE_ACRYLICBLURBEHIND. Both are
// made unconditionally; the one the OS does not know is ignored by it.
// ---------------------------------------------------------------------------
/// The two structs SetWindowCompositionAttribute takes. They are declared here,
/// outside the Windows-only module, so their byte layout can be asserted by a
/// test that runs anywhere: the API is undocumented and a single padded field
/// makes the call return success while nothing happens.
pub mod accent {
    use core::ffi::c_void;

    /// WCA_ACCENT_POLICY: the one attribute this app sets.
    pub const WCA_ACCENT_POLICY: u32 = 19;
    /// Blur the desktop behind the window. Ignores the "Transparency effects"
    /// setting, which is the whole reason it is tried before the DWM backdrop.
    pub const ACCENT_ENABLE_BLURBEHIND: u32 = 3;

    /// ACCENT_POLICY: four DWORDs, no padding, 16 bytes.
    #[repr(C)]
    pub struct AccentPolicy {
        pub state: u32,
        pub flags: u32,
        pub color: u32,
        pub animation: u32,
    }

    /// WINDOWCOMPOSITIONATTRIBDATA: DWORD, pointer, SIZE_T.
    #[repr(C)]
    pub struct WindowCompositionAttribData {
        pub attr: u32,
        pub data: *mut c_void,
        pub size: usize,
    }
}

#[cfg(test)]
mod accent_layout {
    use super::accent::*;

    /// The call has no HRESULT to read: it returns a BOOL, and a wrong layout is
    /// the one way it says yes and does nothing. This pins the bytes.
    #[test]
    fn accent_structs_match_the_win32_layout() {
        assert_eq!(core::mem::size_of::<AccentPolicy>(), 16);
        assert_eq!(core::mem::align_of::<AccentPolicy>(), 4);

        let wide = cfg!(target_pointer_width = "64");
        assert_eq!(
            core::mem::size_of::<WindowCompositionAttribData>(),
            if wide { 24 } else { 12 }
        );
        let d = WindowCompositionAttribData {
            attr: WCA_ACCENT_POLICY,
            data: core::ptr::null_mut(),
            size: core::mem::size_of::<AccentPolicy>(),
        };
        let base = &d as *const _ as usize;
        assert_eq!(&d.attr as *const _ as usize - base, 0);
        assert_eq!(&d.data as *const _ as usize - base, if wide { 8 } else { 4 });
        assert_eq!(&d.size as *const _ as usize - base, if wide { 16 } else { 8 });
    }
}

#[cfg(windows)]
mod dwm {
    use crate::accent::{AccentPolicy, WindowCompositionAttribData};
    use core::ffi::c_void;
    #[repr(C)]
    pub struct Margins {
        pub l: i32,
        pub r: i32,
        pub t: i32,
        pub b: i32,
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

/// Whether the DWM glass was actually applied, and why not when it was not.
/// One place records it, and the run log carries the answer: a window that fell
/// back must say so, because a flat window and a broken window look alike.
/// The window's own colour when there is no glass behind it. The same value the
/// baked photograph carried, so a flat window and a glassed one read as the same
/// program.
const FLAT_SOLID: Color = Color {
    r: 25.0 / 255.0,
    g: 27.0 / 255.0,
    b: 32.0 / 255.0,
    a: 1.0,
};

/// Which route actually put a blurred desktop behind the window. Recorded, not
/// assumed: the three paths look identical until the desktop behind them moves.
#[derive(Clone, Copy, PartialEq, Eq)]
pub enum GlassPath {
    /// SetWindowCompositionAttribute, ACCENT_ENABLE_BLURBEHIND.
    BlurBehind,
    /// DwmSetWindowAttribute 38 = 3, the Win11 22H2+ acrylic backdrop.
    DwmAcrylic,
}

impl GlassPath {
    fn name(self) -> &'static str {
        match self {
            GlassPath::BlurBehind => "accent_blur_behind",
            GlassPath::DwmAcrylic => "dwm_system_backdrop",
        }
    }
}

static GLASS: std::sync::OnceLock<Result<GlassPath, String>> = std::sync::OnceLock::new();

fn glass_applied() -> bool {
    matches!(GLASS.get(), Some(Ok(_)))
}

/// The path in force, for the run log and for anything that has to say which
/// one is on screen. `None` means the solid fallback.
#[allow(dead_code)]
fn glass_path() -> Option<GlassPath> {
    GLASS.get().and_then(|r| r.as_ref().ok()).copied()
}

/// Put a blurred desktop behind the window, cheapest route first.
///
/// 1. SetWindowCompositionAttribute with ACCENT_ENABLE_BLURBEHIND. It is the
///    oldest blur path and the only one that does not consult the "Transparency
///    effects" setting, so it is tried first.
/// 2. DwmSetWindowAttribute 38 = 3 (acrylic), Win11 22H2 and later.
/// 3. Neither: the caller paints FLAT_SOLID, and the run log says so.
///
/// Each call's own return value decides, not the absence of a crash. The
/// composition call returns a BOOL (non-zero = applied); the DWM call returns
/// an HRESULT (0 = S_OK).
#[cfg(windows)]
fn apply_backdrop(hwnd: isize) -> Result<GlassPath, String> {
    if hwnd == 0 {
        return Err("no window handle".to_string());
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

        // 1. Blur behind, ignoring the transparency setting. Colour is AABBGGRR
        // and only tints: the page's own fills still do the darkening.
        let mut swca_error = "SetWindowCompositionAttribute is not exported".to_string();
        if let Some(swca) = dwm::set_window_composition_attribute() {
            let mut policy = accent::AccentPolicy {
                state: accent::ACCENT_ENABLE_BLURBEHIND,
                flags: 2,
                color: 0x40_14_10_0C,
                animation: 0,
            };
            let mut data = accent::WindowCompositionAttribData {
                attr: accent::WCA_ACCENT_POLICY,
                data: &mut policy as *mut _ as *mut core::ffi::c_void,
                size: std::mem::size_of::<accent::AccentPolicy>(),
            };
            let ok = swca(hwnd, &mut data);
            if ok != 0 {
                return Ok(GlassPath::BlurBehind);
            }
            swca_error = "accent policy returned FALSE".to_string();
        }

        // 2. The Win11 backdrop. Anything but S_OK means it will not show the
        // desktop through, and this path must not claim it did.
        let backdrop: i32 = 3;
        let hr = dwm::DwmSetWindowAttribute(hwnd, 38, &backdrop as *const i32 as *const _, 4);
        if hr == 0 {
            return Ok(GlassPath::DwmAcrylic);
        }
        Err(format!("{swca_error}; dwm 38 returned 0x{hr:08X}"))
    }
}

#[cfg(not(windows))]
fn apply_backdrop(_hwnd: isize) -> Result<GlassPath, String> {
    // No DWM here. The caller logs this as the flat path, never as acrylic.
    Err("no DWM on this platform".to_string())
}

fn app_icon() -> iced::window::Icon {
    // The user's own program icon (app-icon-256.png), 256x256 RGBA, unmodified.
    iced::window::icon::from_rgba(include_bytes!("../icon256.rgba").to_vec(), 256, 256)
        .expect("icon")
}

// ---------------------------------------------------------------------------
// The blurred desktop.
//
// The window's surface is opaque: DXGI only carries alpha on a composition
// swapchain, and wgpu-hal asks for a window swapchain (adapter.rs:1007 returns
// Opaque for every WndHandle). So the desktop behind the window is fetched,
// blurred here, and painted under the window's translucent face. Windows' own
// blur stays switched on as well - where it can show, it shows.
// ---------------------------------------------------------------------------

#[cfg(windows)]
mod desk {
    use std::ffi::c_void;

    pub const SPI_GETDESKWALLPAPER: u32 = 0x0073;
    pub const COLOR_DESKTOP: i32 = 1;
    pub const SPI_GETWORKAREA: u32 = 0x0030;

    extern "system" {
        pub fn SystemParametersInfoW(action: u32, param: u32, data: *mut c_void, winini: u32) -> i32;
        pub fn GetSysColor(index: i32) -> u32;
    }
}

/// The usable desktop: the screen minus the taskbar and any docked bars, in
/// screen coordinates. SPI_GETWORKAREA, not the screen size - a window sized to
/// the full screen opens under the taskbar.
#[cfg(windows)]
fn work_area() -> Option<(f32, f32, f32, f32)> {
    #[repr(C)]
    struct Rect {
        l: i32,
        t: i32,
        r: i32,
        b: i32,
    }
    let mut r = Rect { l: 0, t: 0, r: 0, b: 0 };
    let ok = unsafe {
        desk::SystemParametersInfoW(
            desk::SPI_GETWORKAREA,
            0,
            &mut r as *mut Rect as *mut core::ffi::c_void,
            0,
        )
    };
    if ok == 0 {
        return None;
    }
    let w = (r.r - r.l) as f32;
    let h = (r.b - r.t) as f32;
    (w > 0.0 && h > 0.0).then(|| (r.l as f32, r.t as f32, w, h))
}

#[cfg(not(windows))]
fn work_area() -> Option<(f32, f32, f32, f32)> {
    None
}

/// The window this machine should open: min(1440x900, work area less an 80 px
/// margin on every side), centred in the work area. A screen smaller than the
/// layout's own floor wins over the floor - a window that hangs off the edge is
/// worse than a tight one - so this is also the floor for `min_size`.
fn window_box() -> (f32, f32, f32, f32) {
    let d = Prefs::default();
    match work_area() {
        Some((ax, ay, aw, ah)) => {
            let w = d.width.min((aw - 160.0).max(320.0));
            let h = d.height.min((ah - 160.0).max(240.0));
            (w, h, ax + (aw - w) / 2.0, ay + (ah - h) / 2.0)
        }
        None => (d.width, d.height, d.x, d.y),
    }
}

/// The wallpaper file Windows is using, if it is using one. A slideshow or a
/// solid colour leaves this empty, which is the caller's cue to fall back.
#[cfg(windows)]
fn wallpaper_path() -> Option<std::path::PathBuf> {
    let mut buf = [0u16; 1024];
    let ok = unsafe {
        desk::SystemParametersInfoW(
            desk::SPI_GETDESKWALLPAPER,
            buf.len() as u32,
            buf.as_mut_ptr() as *mut core::ffi::c_void,
            0,
        )
    };
    if ok == 0 {
        return None;
    }
    let end = buf.iter().position(|c| *c == 0).unwrap_or(buf.len());
    if end == 0 {
        return None;
    }
    let path = String::from_utf16_lossy(&buf[..end]);
    let p = std::path::PathBuf::from(path);
    p.is_file().then_some(p)
}

/// The desktop's own colour, for a machine with no wallpaper picture: a solid
/// fill of that colour is what the desktop actually is, and it is not black.
#[cfg(windows)]
fn solid_desktop(w: u32, h: u32) -> Vec<u8> {
    let colorref = unsafe { desk::GetSysColor(desk::COLOR_DESKTOP) };
    let b = (colorref & 0xFF) as u8;
    let g = ((colorref >> 8) & 0xFF) as u8;
    let r = ((colorref >> 16) & 0xFF) as u8;
    let mut v = Vec::with_capacity((w * h * 4) as usize);
    for _ in 0..(w * h) {
        v.extend_from_slice(&[r, g, b, 255]);
    }
    v
}

/// One separable box pass, clamped at the edges so the border does not darken.
fn box_blur(px: &mut [u8], w: usize, h: usize, r: usize) {
    if w == 0 || h == 0 || r == 0 {
        return;
    }
    let mut tmp = vec![0u8; px.len()];
    for y in 0..h {
        for c in 0..4 {
            let mut sum: u32 = 0;
            for i in 0..=r {
                let x = i.min(w - 1);
                sum += px[(y * w + x) * 4 + c] as u32;
            }
            for x in 0..w {
                // Divide by the window that actually exists at this x. Dividing
                // the first r columns by the full span darkens a band along every
                // edge - a vignette nobody asked for.
                let lo = x.saturating_sub(r);
                let hi = (x + r).min(w - 1);
                let count = (hi - lo + 1) as u32;
                tmp[(y * w + x) * 4 + c] = (sum / count) as u8;
                // Slide the window to x+1: a pixel joins at the right if there is
                // one, and leaves at the left only once the window has actually
                // passed it. Subtracting before that point drives the sum under
                // zero, and a u32 underflow is what turned the backdrop black.
                if x + r + 1 < w {
                    sum += px[(y * w + x + r + 1) * 4 + c] as u32;
                }
                if x >= r {
                    sum -= px[(y * w + x - r) * 4 + c] as u32;
                }
            }
        }
    }
    for x in 0..w {
        for c in 0..4 {
            let mut sum: u32 = 0;
            for i in 0..=r {
                let y = i.min(h - 1);
                sum += tmp[(y * w + x) * 4 + c] as u32;
            }
            for y in 0..h {
                let lo = y.saturating_sub(r);
                let hi = (y + r).min(h - 1);
                let count = (hi - lo + 1) as u32;
                px[(y * w + x) * 4 + c] = (sum / count) as u8;
                if y + r + 1 < h {
                    sum += tmp[((y + r + 1) * w + x) * 4 + c] as u32;
                }
                if y >= r {
                    sum -= tmp[((y - r) * w + x) * 4 + c] as u32;
                }
            }
        }
    }
}

#[cfg(windows)]
fn desktop_backdrop(w: u32, h: u32) -> Option<iced::widget::image::Handle> {
    if std::env::var("PROTO_FLAT").is_ok() {
        return None;
    }
    let (tw, th) = (w.max(320), h.max(240));
    // Blur at a quarter of the window and scale up: the cost of the blur is a
    // sixteenth of the pixels, and a backdrop has no detail to lose.
    let (bw, bh) = ((tw / 4).max(16), (th / 4).max(16));
    let (pixels, source) = match wallpaper_pixels(bw, bh) {
        Some(p) => (p, "wallpaper"),
        None => (solid_desktop(bw, bh), "desktop colour"),
    };
    let mut px = pixels;
    // The reference's blur is heavy: a wide radius, three passes. One pass is a
    // smear, three read as glass.
    let radius = ((bw.min(bh) as f32 * 0.07) as usize).max(6);
    for _ in 0..3 {
        box_blur(&mut px, bw as usize, bh as usize, radius);
    }
    let small = image::RgbaImage::from_raw(bw, bh, px)?;
    let full = image::imageops::resize(&small, tw, th, image::imageops::FilterType::Triangle);
    // A harness hook: the computed backdrop, full size, so a runner can measure
    // what the pipeline produced instead of describing it.
    if let Ok(path) = std::env::var("PROTO_BACKDROP_DUMP") {
        let _ = image::save_buffer(
            &path,
            &full,
            tw,
            th,
            image::ExtendedColorType::Rgba8,
        );
    }
    event(
        "backdrop",
        serde_json::json!({
            "source": source,
            "size": format!("{tw}x{th}"),
            "blur_radius": radius,
            "passes": 3,
        }),
    );
    Some(iced::widget::image::Handle::from_rgba(tw, th, full.into_raw()))
}

#[cfg(windows)]
fn wallpaper_pixels(w: u32, h: u32) -> Option<Vec<u8>> {
    let path = wallpaper_path()?;
    let img = image::open(&path).ok()?;
    // Cover, not fit: the wallpaper fills the window the way Windows fills the
    // desktop, cropping rather than leaving bands.
    let (iw, ih) = (img.width().max(1), img.height().max(1));
    let scale = (w as f32 / iw as f32).max(h as f32 / ih as f32);
    let cw = ((w as f32 / scale) as u32).clamp(1, iw);
    let ch = ((h as f32 / scale) as u32).clamp(1, ih);
    let x = (iw - cw) / 2;
    let y = (ih - ch) / 2;
    let crop = img.crop_imm(x, y, cw, ch).to_rgba8();
    Some(image::imageops::resize(&crop, w, h, image::imageops::FilterType::Triangle).into_raw())
}

#[cfg(not(windows))]
fn desktop_backdrop(_w: u32, _h: u32) -> Option<iced::widget::image::Handle> {
    // No desktop to blur here: the sandbox has no compositor, and a Linux still
    // must not pretend to be Windows glass.
    None
}

fn dark_theme(_app: &App) -> Theme {
    // The window's own background is transparent, not the theme's dark fill: iced
    // clears the surface with the palette's background, and an opaque clear is what
    // stood between the DWM acrylic and the screen. Every surface inside the app
    // still paints its own colour and its own alpha, so the layout is untouched.
    Theme::custom(
        "continuum",
        iced::theme::Palette {
            background: Color::TRANSPARENT,
            text: Color::from_rgba(0.95, 0.93, 0.90, 1.0),
            primary: Color::from_rgba(0.36, 0.62, 0.98, 1.0),
            success: Color::from_rgba(0.42, 0.78, 0.55, 1.0),
            warning: Color::from_rgba(0.95, 0.75, 0.35, 1.0),
            danger: Color::from_rgba(0.92, 0.42, 0.42, 1.0),
        },
    )
}

/// A seeded transcript, for photographing a page that has content in it.
/// `CONTINUUM_SEED_TRANSCRIPT=/path.json`, read once at startup, off unless the
/// variable is set. The file is a JSON array of message objects:
///   [{"role": "user", "text": "...", "at": "2026-12-12T10:31:00"},
///    {"role": "assistant", "text": "...", "model": "...", "at": "..."}]
/// It writes nothing to the store and changes nothing else: without the
/// variable the app behaves exactly as it does now.
fn load_seeded_transcript() -> Vec<Bubble> {
    let Ok(path) = std::env::var("CONTINUUM_SEED_TRANSCRIPT") else {
        return Vec::new();
    };
    let Ok(raw) = std::fs::read_to_string(&path) else {
        return Vec::new();
    };
    let Ok(rows) = serde_json::from_str::<serde_json::Value>(&raw) else {
        return Vec::new();
    };
    let Some(list) = rows.as_array() else {
        return Vec::new();
    };
    list.iter()
        .filter_map(|r| {
            let text = r.get("text").and_then(|x| x.as_str())?.to_string();
            let role = r.get("role").and_then(|x| x.as_str()).unwrap_or("assistant");
            Some(Bubble {
                mine: role == "user",
                text,
                failed: r.get("failed").and_then(|x| x.as_bool()).unwrap_or(false),
                files: r
                    .get("files")
                    .and_then(|x| x.as_array())
                    .map(|a| {
                        a.iter()
                            .filter_map(|f| f.as_str().map(|x| x.to_string()))
                            .collect()
                    })
                    .unwrap_or_default(),
                streaming: false,
                seeded: true,
                model: r.get("model").and_then(|x| x.as_str()).unwrap_or("").to_string(),
                at: r.get("at").and_then(|x| x.as_str()).unwrap_or("").to_string(),
                tokens: r.get("tokens").and_then(|x| x.as_u64()).unwrap_or(0) as u32,
                asked: r.get("asked").and_then(|x| x.as_bool()).unwrap_or(false),
            })
        })
        .collect()
}


/// A position that eases toward a target, for the segmented control's
/// indicator. `Anim` is a 0..1 progress; this one carries the cell index, so the
/// pill can be drawn between two cells while it moves.
#[derive(Clone, Copy)]
struct Slide {
    v: f32,
    target: f32,
}

impl Slide {
    const fn at(v: f32) -> Self {
        Self { v, target: v }
    }
    fn go(&mut self, target: f32) {
        self.target = target;
    }
    fn moving(&self) -> bool {
        (self.v - self.target).abs() > 0.002
    }
    fn step(&mut self, dt_ms: f32) {
        let d = self.target - self.v;
        if d.abs() <= 0.002 {
            self.v = self.target;
            return;
        }
        self.v += d * (dt_ms / 140.0).clamp(0.0, 1.0);
    }
}

/// The moment the model was last read, as the page writes it. UTC: the app has
/// no timezone of its own, and a wrong local time would be worse than a stated
/// one.
fn iso_now() -> String {
    let secs = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0) as i64;
    let days = secs.div_euclid(86_400);
    let rem = secs.rem_euclid(86_400);
    // Days from civil, inverted (Hinnant).
    let z = days + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z - era * 146_097;
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let y = yoe + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    let y = if m <= 2 { y + 1 } else { y };
    format!(
        "{:04}-{:02}-{:02}T{:02}:{:02}:00",
        y,
        m,
        d,
        rem / 3600,
        (rem % 3600) / 60
    )
}

/// The history panel's rows until the engine has a route for them: a file in the
/// shape the route will return, read once at startup, off by default.
fn load_seeded_history() -> Vec<serde_json::Value> {
    let Ok(path) = std::env::var("CONTINUUM_SEED_HISTORY") else {
        return Vec::new();
    };
    let Ok(raw) = std::fs::read_to_string(&path) else {
        return Vec::new();
    };
    let Ok(v) = serde_json::from_str::<serde_json::Value>(&raw) else {
        return Vec::new();
    };
    v.get("events")
        .and_then(|x| x.as_array())
        .cloned()
        .unwrap_or_default()
}

/// "2026-12-12T10:33:00" -> "12 Dec 10:33", which is how the frames write a
/// time. Anything that does not parse comes back untouched: a date is not
/// something to guess at.
/// Now, as the ISO-8601 stamp the answer's meta line formats, in UTC. The shell
/// keeps no timezone of its own: a local time it guessed would be wrong twice a
/// year, and a wrong clock on a reply is worse than none.
/// One message's own reading direction, taken from its first strong character.
/// A sentence written in Latin letters reads left to right even inside an Arabic
/// window, and a period that jumps to the front of it is a misread sentence.
fn msg_rtl(text: &str) -> bool {
    for c in text.chars() {
        if c.is_alphabetic() {
            return !c.is_ascii_alphabetic();
        }
    }
    true
}

fn now_iso() -> String {
    let secs = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0);
    let days = (secs / 86400) as i64;
    let rem = (secs % 86400) as u32;
    let (h, mi, sec) = (rem / 3600, (rem % 3600) / 60, rem % 60);
    let z = days + 719468;
    let era = z.div_euclid(146097);
    let doe = z - era * 146097;
    let yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365;
    let y = yoe + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    let y = if m <= 2 { y + 1 } else { y };
    format!("{:04}-{:02}-{:02}T{:02}:{:02}:{:02}Z", y, m, d, h, mi, sec)
}

fn stamp(iso: &str) -> String {
    let (date, time) = match iso.split_once('T') {
        Some((d, t)) => (d, t),
        None => return iso.to_string(),
    };
    let parts: Vec<&str> = date.split('-').collect();
    if parts.len() < 3 {
        return iso.to_string();
    }
    let mon = match parts[1] {
        "01" => "Jan",
        "02" => "Feb",
        "03" => "Mar",
        "04" => "Apr",
        "05" => "May",
        "06" => "Jun",
        "07" => "Jul",
        "08" => "Aug",
        "09" => "Sep",
        "10" => "Oct",
        "11" => "Nov",
        "12" => "Dec",
        _ => return iso.to_string(),
    };
    let day: u32 = match parts[2].parse() {
        Ok(d) => d,
        Err(_) => return iso.to_string(),
    };
    let hhmm: String = time.chars().take(5).collect();
    format!("{} {} {}", day, mon, hhmm)
}

fn main() -> iced::Result {
    if let Err(e) = clean_legacy_shell_credentials() {
        eprintln!("legacy credential file could not be removed: {e}");
        // The path and the system error go to the run log above, where they belong.
        // The window says the one true thing a person needs and nothing internal.
        let _ = LEGACY_CLEANUP_ERROR.set(String::new());
    }
    // The update check the settings page runs, without the window: the same code
    // path the button takes, so a test can prove the app finds the updater the
    // installer shipped instead of calling the script by its path.
    if std::env::var("PROTO_UPDATE_CHECK").is_ok() {
        let (code, out, err) = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .map(|rt| rt.block_on(do_update_check(false)))
            .unwrap_or((-1, String::new(), String::from("the check could not start")));
        println!("update check exit {code}");
        if !out.is_empty() {
            println!("{out}");
        }
        if !err.is_empty() {
            eprintln!("{err}");
        }
        std::process::exit(if code == 0 || code == 10 { 0 } else { 2 });
    }
    if std::env::var("PROTO_ARENA_SELFTEST").is_ok() {
        arena_selftest();
        std::process::exit(0);
    }
    if let Ok(path) = std::env::var("PROTO_ARENA_RUN") {
        match arena_headless(&path) {
            Ok(()) => std::process::exit(0),
            Err(e) => {
                eprintln!("arena: {}", e);
                std::process::exit(2);
            }
        }
    }
    iced::application(App::default, App::update, App::view)
        .title("Continuum")
        .font(include_bytes!("../NotoSansArabic-Regular.ttf").as_slice())
        // The sheet's families: Geist for Latin and numerals, Geist Mono for a
        // key, a host and a model id, Noto Sans Arabic for Arabic. The stand-in
        // DejaVu is gone from the Latin side because the sheet says anything else
        // changes every width.
        .font(include_bytes!("../assets/Geist-Regular.ttf").as_slice())
        .font(include_bytes!("../assets/Geist-Medium.ttf").as_slice())
        .font(include_bytes!("../assets/Geist-Bold.ttf").as_slice())
        .font(include_bytes!("../assets/GeistMono-Regular.ttf").as_slice())
        .font(include_bytes!("../assets/GeistMono-Medium.ttf").as_slice())
        .font(include_bytes!("../assets/NotoSansArabic-Medium.ttf").as_slice())
        .font(include_bytes!("../assets/NotoSansArabic-Bold.ttf").as_slice())
        .default_font(iced::Font::with_name("Geist"))
        .theme(dark_theme)
        .subscription(App::subscription)
        .window({
            let p = load_prefs();
            iced::window::Settings {
            size: iced::Size::new(p.width, p.height),
            // No saved place yet: the window opens centred, not at the corner.
            position: if p.x > 0.0 && p.y > 0.0 {
                iced::window::Position::Specific(iced::Point::new(p.x, p.y))
            } else {
                iced::window::Position::Centered
            },
            // The spec's floor: below 1180 the four arena cards stop fitting. On a
            // screen smaller than that, the screen wins - a window cannot be
            // wider than the desktop it opens on.
            min_size: Some(iced::Size::new(1180.0_f32.min(p.width), 760.0_f32.min(p.height))),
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
    /// The desktop behind the window, blurred by us and drawn under every
    /// surface. Windows' own blur cannot show through an opaque swapchain
    /// (wgpu-hal-27.0.4/src/dx12/adapter.rs:1007 offers Opaque and nothing else
    /// for a window surface), so the blur is computed here instead of asked for.
    bg: Option<iced::widget::image::Handle>,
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
    /// The engine's own sentence when starting it failed, and when the shell last
    /// tried. Empty note means nothing has been tried yet.
    engine_note: String,
    engine_try: Option<std::time::Instant>,
    engine_starting: bool,
    providers: Vec<Prov>,
    model_source: Option<String>,
    model_choices: Vec<String>,
    model_status: Option<String>,
    model_request: u64,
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
    // The revealed key and when the reveal ends. The value lives here only while
    // the eye is open, and is cleared when the five seconds are up.
    // The search panel under the field: it opens on a press and closes on a press
    // anywhere else, as the frame's dropdown does.
    // When the last scroll happened, in ms since start, and a counter so a stale
    // settle message cannot darken a newer scroll.
    scroll_at: u64,
    scroll_seq: u64,
    keys_q_open: bool,
    draft_visible: Option<String>,
    // The provider whose key was just copied, so the row can say so once.
    copied: Option<String>,
    // The updater's own answer, kept so the page can say what happened and when.
    upd_busy: bool,
    upd_apply: bool,
    upd_code: i32,
    upd_out: String,
    upd_err: String,
    upd_at: String,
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
    // The refusal, kept with the provider that produced it: shown under that
    // row's field, in the words the engine or the provider used, and nowhere else.
    key_err: Option<(String, String)>,
    // The save in flight: provider, the key as typed, and whether it came from the
    // panel rather than a row, so a refusal can put it back where it came from
    // instead of throwing the typing away.
    pending_save: Option<(String, String, bool)>,
    save_waiting: bool,
    confirm_delete: Option<String>,
    // The one provider whose detail is open. Everything else is marks and names.
    open_row: Option<String>,
    // The add control's picker: the providers that hold no key yet.
    add_open: bool,
    // The picker's filter, typed by the person to narrow the rows.
    add_query: String,
    // The status strip is also the filter: 0 all, 1 ready, 2 needs attention,
    // 3 not checked.
    keys_filter: usize,
    /// The providers page's own filter text. It narrows the list and nothing else.
    keys_q: String,
    /// The log's own filter text: narrows the records by kind, provider or text.
    log_q: String,
    // Microphone: the stream lives on its own thread (a cpal Stream is not Send),
    // so the app holds only the stop switch and the slot the result lands in.
    panel_open: bool,
    // The window's own controls live on a strip at the window's top edge and are
    // drawn only while the pointer is on that strip: no button ever sits over a
    // word.
    strip_hover: bool,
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
    /// The model ids each card may be set to, loaded from that card's provider.
    arena_choices: Vec<Vec<String>>,
    arena_req: String,
    arena_busy: bool,
    arena_status: String,
    arena_run: Option<serde_json::Value>,
    /// The rail's search text. It filters the rail's own rows; it searches nothing
    /// else, and it says so by only ever narrowing that list.
    rail_q: String,
    /// النواة: the path whose geometry the page shows, the fetch's state, and the
    /// two things the engine returns - the canonical model and its verify.
    core_path: String,
    core_busy: bool,
    core_err: Option<String>,
    core_model: Option<serde_json::Value>,
    core_verify: Option<serde_json::Value>,
    core_summary: Option<serde_json::Value>,
    core_tried: bool,
    /// التقارير: the arenas the judge has written about, as the seed file
    /// gives them, and which one is open. Empty is a real state, not an error.
    reports: Vec<serde_json::Value>,
    report_open: Option<usize>,
    /// النواة's model: the render engine's scene, plan and camera. It is fed
    /// the geometry route's own body and draws nothing it was not given.
    model: model_view::ModelView,
    /// The rail as a unit: items, selection, its own query.
    rail: rail::Rail,
    /// النواة's own chrome: the segmented control's position, whether the clock
    /// is showing the history, that history, and when the model was last read.
    core_seg: TabTween,
    /// THE RULE: the plan's extra layers (stairs, beams, the raft, any note or
    /// hatch) are hidden by default. One labelled control opens them, it stays
    /// where it is, and its state survives leaving the page and coming back.
    details_on: bool,
    detail_tween: TabTween,
    core_profile: bool,
    plan_hover: Option<usize>,
    core_hist: bool,
    core_events: Vec<serde_json::Value>,
    core_synced: String,
    /// Levels switched off with the eyes, by index into the model's level list.
    core_hidden: Vec<usize>,
    /// Solid shows the faces at the frame's ~50%; off leaves the edges only.
    core_solid: bool,
    /// The element the details panel is showing, by its own id.
    picked: Option<String>,
    /// The level the selection marker sits on; MAX means "the last one", which is
    /// the ground floor, the level the frame marks.
    core_sel: usize,
    // Logs: the engine's own collector, sessions and records.
    log_sessions: Vec<serde_json::Value>,
    log_records: Vec<serde_json::Value>,
    log_sel: String,
    log_busy: bool,
    log_line: String,
    // True when the last read failed because the engine is not running: the page
    // then offers to start it and names the log file on disk.
    log_engine_down: bool,
    /// The window this interface is drawing into, so the controls in the band can
    /// minimise, maximise and close the window they belong to.
    win_id: Option<iced::window::Id>,
    /// The project folder as it was read: one row per model file on disk, with
    /// what the file itself says. Nothing here is remembered between reads.
    space_rows: Vec<serde_json::Value>,
    space_line: String,
    space_busy: bool,
    /// One row per turn the person sent, written by the shell that made the call.
    /// Read from the ledger beside session.json, so a turn survives a restart.
    rounds: Vec<serde_json::Value>,
    /// Set when a turn ends, so the open log page refreshes itself instead of
    /// waiting for a press it cannot ask for.
    log_reload: bool,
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
        // Computed once, at the size the window opens at, never per frame: a
        // backdrop that costs frames is worse than no backdrop.
        let prefs_now = load_prefs();
        let bg = desktop_backdrop(prefs_now.width as u32, prefs_now.height as u32);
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
        // No invented ids. The cards used to be filled with `<model>-2`, `-3` ...
        // which are not models any provider has: four of the five cards could only
        // ever fail. A card with no saved model is automatic.
        // Ten, not five: the arena takes up to ten models now, and a card without
        // a slot of its own could never be set by hand.
        let arena_slots: Vec<ArenaSlot> = (0..10)
            .map(|i| ArenaSlot {
                provider: p0.provider.clone(),
                base_url: p0.base_url.clone(),
                model: p0.arena.get(i).cloned().unwrap_or_default(),
            })
            .collect();
        let rail = rail::Rail::new(
            vec![
                rail::Item { label: "المحادثة".into(), icon: rail::Icon::Chat },
                rail::Item { label: "مساحة العمل".into(), icon: rail::Icon::Grid },
                rail::Item { label: "النواة".into(), icon: rail::Icon::Core },
                rail::Item { label: "التقارير".into(), icon: rail::Icon::Report },
                rail::Item { label: "المفاتيح".into(), icon: rail::Icon::Key },
                rail::Item { label: "الساحة".into(), icon: rail::Icon::Cols },
                rail::Item { label: "السجل".into(), icon: rail::Icon::Log },
                rail::Item { label: "الإعدادات".into(), icon: rail::Icon::Sliders },
            ],
            2,
        );
        let model = model_view::ModelView::default();
        let core_synced = if model.scene.is_some() { iso_now() } else { String::new() };
        Self {
            tab,
            bg,
            sub: 0,
            note: String::new(),
            path: String::new(),
            projects: load_prefs().projects,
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
            engine_note: String::new(),
            engine_try: None,
            engine_starting: false,
            providers,
            model_source: None,
            model_choices: Vec::new(),
            model_status: None,
            model_request: 0,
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
            msgs: load_seeded_transcript(),
            att: Vec::new(),
            scroll_at: 0,
            scroll_seq: 0,
            // The stills harness opens the field's panel, which a press cannot do
            // on a machine with no window manager.
            keys_q_open: std::env::var("PROTO_KEYSQ").is_ok(),
            draft_visible: None,
            copied: None,
            upd_busy: false,
            upd_apply: false,
            upd_code: 99,
            upd_out: String::new(),
            upd_err: String::new(),
            upd_at: String::new(),
            attach_in: String::new(),
            attach_err: String::new(),
            // The thinking state exists only while a request is in flight. There is
            // no switch that holds it open: a bar with nothing behind it is a lie
            // about what the application is doing.
            chat_busy: false,
            picker: Picker::default(),
            native_pick: Arc::new(Mutex::new(None)),
            update_rx: Arc::new(Mutex::new(None)),
            voice_pick: Arc::new(Mutex::new(None)),
            voice_busy: false,
            startup: Vec::new(),
            hover_row: None,
            key_draft: None,
            key_err: None,
            pending_save: None,
            save_waiting: false,
            confirm_delete: None,
            open_row: None,
            add_open: false,
            add_query: String::new(),
            // The page opens on what can serve. With no key stored at all it opens
            // on everything, because an empty page teaches nothing; the moment one
            // key exists, the 147 providers that hold none go behind «الكل».
            // 0 is the unfiltered list. A non-zero default hid every row the
            // moment one key was stored, which is the empty page he saw.
            keys_filter: 0,
            // The stills harness can open the page on one provider: a press in the
            // field cannot be made on a machine with no window manager.
            keys_q: std::env::var("PROTO_KEYS").unwrap_or_default(),
            log_q: String::new(),
            panel_open: true,
            strip_hover: false,
            // The rail is part of the window now, so it starts out, not tucked away.
            panel_k: Anim::at(1.0),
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
            arena_slots,
            arena_choices: if std::env::var("PROTO_ARENA_PREVIEW").is_ok() {
                // The design still: the lists are the preview's own names, and the
                // banner at the top of the page says the data is not a live run.
                let names: Vec<String> = ["Claude Sonnet 4.5", "DeepSeek V3.2", "Qwen 3 32B",
                                          "Llama 3.3 70B", "Kimi K2", "Gemma 3 27B"]
                    .iter().map(|s| s.to_string()).collect();
                vec![names; 10]
            } else {
                vec![Vec::new(); 10]
            },
            arena_count: p0.arena_count,
            arena_req: String::new(),
            arena_busy: false,
            arena_status: String::new(),
            arena_run: None,
            rail_q: String::new(),
            core_path: std::env::var("PROTO_CORE_PATH").unwrap_or_default(),
            core_busy: false,
            core_err: None,
            core_model: None,
            core_verify: None,
            core_summary: None,
            core_tried: false,
            reports: reports_read(),
            report_open: None,
            model,
            rail,
            core_seg: TabTween::at(2.0),
            // The default is closed; PROTO_DETAILS=1 opens it for a still, so a
            // screenshot of the open layer needs no click.
            details_on: std::env::var("PROTO_DETAILS").is_ok(),
            detail_tween: TabTween::at(if std::env::var("PROTO_DETAILS").is_ok() {
                1.0
            } else {
                0.0
            }),
            core_profile: false,
            plan_hover: None,
            core_hist: false,
            core_events: load_seeded_history(),
            core_synced,
            core_hidden: Vec::new(),
            core_solid: load_prefs().core_solid,
            picked: None,
            core_sel: usize::MAX,
            log_sessions: Vec::new(),
            log_records: Vec::new(),
            log_sel: String::new(),
            win_id: None,
            space_rows: Vec::new(),
            space_line: String::new(),
            space_busy: false,
            rounds: rounds_read(),
            log_reload: false,
            log_busy: false,
            log_line: String::new(),
            log_engine_down: false,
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
    // The render engine's own messages, as they come from its view.
    Model(model_view::Msg),
    // The clock cell: the drawing box swaps to the model's history.
    CoreClock,
    CoreEye(usize),
    CoreLevel(usize),
    CoreProfile,
    PickId(String),
    PlanHover(Option<usize>),
    ToggleDetails,
    /// Try to start the local engine from a folder beside the executable.
    EngineStart,
    /// What starting it said, in the process's own words.
    EngineNote(String),
    /// Solid / edges-only for the drawing. Shift+S does the same thing.
    CoreSolid,
    /// A press in the 2D plan, in the model's own millimetres.
    PlanPick([f32; 2]),
    /// Clear the selection from the details panel.
    ClearPick,
    // Copy one history line.
    CopyLine(String),
    CopyReply(String),
    ArenaModels(usize, Result<Vec<String>, String>),
    ArenaPick(usize, String),
    RetryReply(usize),
    EditReply(usize),
    // التقارير: open one arena's report, and come back to the list.
    ReportOpen(usize),
    ReportBack,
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
    KeysFilter(usize),
    KeysQuery(String),
    LogQuery(String),
    AddClose,
    StripHover(bool),
    AddNoop,
    KeyChecked(String, Result<serde_json::Value, String>),
    KeyIn(String),
    SaveKey,
    KeySaved(Result<String, SaveKeyError>),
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
    ModelChoices(u64, Result<Vec<String>, String>),
    ModelName(String),
    BaseUrl(String),
    KeylessToggle,
    Send,
    RailQuery(String),
    CoreLoad,
    CoreDone(Result<serde_json::Value, String>),
    ArenaCount(usize),
    ArenaReq(String),
    ArenaModel(usize, String),
    ArenaProvider(usize, String),
    ArenaGo,
    ArenaDone(Result<serde_json::Value, String>),
    WinCtl(u8),
    ReportsScan,
    ReportsScanned(Vec<serde_json::Value>),
    SpaceScan,
    SpaceScanned(Result<Vec<serde_json::Value>, String>),
    SpaceOpen(String),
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
    ScrollHot,
    ScrollSettled(u64),
    KeysQOpen(bool),
    KeysPick(String),
    DraftReveal(String),
    DraftCopy(String),
    UpdCheck,
    UpdApply,
    UpdDone(i32, String, String),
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
            || self.core_seg.moving()
            || self.detail_tween.moving()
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
            // A page that reads a source reads it on arrival. The tick is the only
            // thing that runs on its own, so it stays subscribed until that first
            // read has happened; without this an idle page never asks.
            || (self.tab == 3 && self.log_line.is_empty())
            || (self.tab == 9 && self.space_line.is_empty())
            || (self.tab == 7 && self.reports.is_empty())
        {
            Subscription::batch(vec![
                keys,
                iced::time::every(std::time::Duration::from_millis(16)).map(Msg::Tick),
                wins,
            ])
        } else {
            // Keys stay subscribed when nothing is moving. Without this the app went
            // deaf once it settled: a field could be focused and typing did nothing,
            // which is the one failure that makes a screen look broken.
            Subscription::batch(vec![keys, wins])
        }
    }

    fn update(&mut self, msg: Msg) -> Task<Msg> {
        match msg {
            Msg::Platform => {
                self.busy = true;
                self.platform_line = String::from("المنصة المحلية: أقرأ القائمة…");
                return Task::perform(do_providers(), Msg::Providers);
            }
            Msg::EngineStart => {
                if self.engine_starting {
                    return Task::none();
                }
                self.engine_starting = true;
                event("engine_start", serde_json::json!({ "note": self.engine_note }));
                self.engine_note = String::from("بجرّب أشغّله…");
                return Task::perform(start_engine(), Msg::EngineNote);
            }
            Msg::EngineNote(note) => {
                self.engine_starting = false;
                self.engine_note = note;
                // The attempt is in the run log as well, so a failure is traceable
                // after the fact and not only while the window is open.
                self.log_line = self.engine_note.clone();
                self.engine_try = None;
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
            Msg::KeyDraft(id, v) => {
                self.copied = None;
                // Typing is the answer to a refusal, so the refusal goes away with it.
                if self.key_err.as_ref().map(|(i, _)| i.as_str()) == Some(id.as_str()) {
                    self.key_err = None;
                }
                self.key_draft = Some((id, v));
            }
            Msg::ToggleRow(id) => {
                self.draft_visible = None;
                self.copied = None;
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
                            p.fingerprint.clear();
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
                if self.pending_save.is_some() { return Task::none(); }
                self.draft_visible = None;
                self.copied = None;
                let key = self
                    .key_draft
                    .take()
                    .filter(|(i, _)| *i == id)
                    .map(|(_, k)| k)
                    .unwrap_or_default();
                if key.trim().is_empty() {
                    // A press on an empty field says so under the field rather than
                    // doing nothing, and the control stays live.
                    let msg = self.t("المفتاح فاضي", "the key is empty").to_string();
                    self.key_err = Some((id, msg));
                    return Task::none();
                }
                self.sel = Some(id.clone());
                self.busy = true;
                self.keyline = String::from("أحفظ المفتاح…");
                self.key_err = None;
                self.pending_save = Some((id.clone(), key.clone(), false));
                return Task::perform(do_save(id, key), Msg::KeySaved);
            }
            Msg::AddToggle => {
                self.add_open = !self.add_open;
                self.add_query.clear();
            }
            Msg::AddClose => self.add_open = false,
            Msg::StripHover(v) => {
                if self.strip_hover != v {
                    self.strip_hover = v;
                }
            }
            Msg::AddNoop => {}
            Msg::AddQuery(v) => self.add_query = v,
            Msg::KeysFilter(i) => self.keys_filter = i,
            Msg::KeysQuery(q) => self.keys_q = q,
            Msg::LogQuery(q) => self.log_q = q,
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
                if self.pending_save.is_some() { return Task::none(); }
                let key = std::mem::take(&mut self.keyin);
                match self.sel.clone() {
                    Some(id) if !key.trim().is_empty() => {
                        self.busy = true;
                        self.keyline = String::from("أحفظ المفتاح…");
                        self.pending_save = Some((id.clone(), key.clone(), true));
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
                    Ok(_) => {
                        self.pending_save = None;
                        self.save_waiting = false;
                        self.key_err = None;
                        self.keyline = self.t("المحرّك حفظ المفتاح", "Engine saved the key");
                        return Task::perform(do_providers(), Msg::Providers);
                    }
                    Err(SaveKeyError::Offline) => {
                        self.sess = None;
                        self.save_waiting = false;
                        let message = self.t("ما اتحفظش. المحرّك مش بيرد. دوس إضافة تاني لما يشتغل.", "Not saved. The engine is not answering. Press Add again once it runs.");
                        // Nothing is left in flight. The draft goes back into the field
                        // and the row says the save did not happen, so the next press on
                        // Add is a real attempt instead of a silent no-op.
                        if let Some((id, key, legacy)) = self.pending_save.take() {
                            if legacy { self.keyin = key; }
                            else { self.key_draft = Some((id.clone(), key)); }
                            self.key_err = Some((id, message));
                        }
                        self.keyline = String::new();
                    }
                    Err(SaveKeyError::Refused) => {
                        self.save_waiting = false;
                        if let Some((id, key, legacy)) = self.pending_save.take() {
                            let message = self.t("المحرّك ما أكّدش الحفظ", "The engine did not confirm the save");
                            if legacy { self.keyin = key; }
                            else { self.key_draft = Some((id.clone(), key)); }
                            self.key_err = Some((id, message));
                            self.keyline = String::new();
                        }
                    }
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
            Msg::WinCtl(which) => {
                if let Some(id) = self.win_id {
                    return match which {
                        0 => iced::window::minimize(id, true),
                        1 => iced::window::toggle_maximize(id),
                        _ => iced::window::close(id),
                    };
                }
                return Task::none();
            }
            Msg::Win(id, ev) => {
                self.win_id = Some(id);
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
            Msg::Hwnd(h) => {
                let result = apply_backdrop(h);
                if GLASS.set(result.clone()).is_ok() {
                    // One explicit line every run: applied, or the solid fallback and
                    // why. Without it a window that never got its glass is
                    // indistinguishable from one that did and was painted flat.
                    event("glass", match &result {
                        Ok(path) => serde_json::json!({"path": path.name(), "hwnd": h}),
                        Err(code) => serde_json::json!({"path": "flat_solid", "error": code, "hwnd": h}),
                    });
                }
            }
            Msg::TestDone(res) => {
                self.busy = false;
                self.testline = match res {
                    Ok(t) => t,
                    Err(e) => format!("فشل الاتصال: {}", e),
                };
            }
            Msg::Tick(now) => {
                // A page that reads a source reads it on arrival. These come first,
                // before the engine retry below: that retry returns every two
                // seconds while the engine is down, and anything after it would only
                // run when the engine happened to be up.
                if self.tab == 3 && !self.log_busy && self.log_line.is_empty() {
                    return self.update(Msg::LogsLoad);
                }
                if self.tab == 9 && !self.space_busy && self.space_line.is_empty() {
                    return self.update(Msg::SpaceScan);
                }
                if self.tab == 7 && self.reports.is_empty() {
                    return self.update(Msg::ReportsScan);
                }
                // While the engine is not there, ask again every two seconds: when
                // it comes up the window notices by itself, with nothing to press.
                if self.sess.is_none() && !self.engine_starting {
                    let due = self
                        .engine_try
                        .map(|t| now.duration_since(t).as_secs_f32() >= 2.0)
                        .unwrap_or(true);
                    if due {
                        self.engine_try = Some(now);
                        return Task::perform(do_providers(), Msg::Providers);
                    }
                }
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
                let seg_target = if self.core_profile {
                    0.0
                } else if self.core_hist {
                    1.0
                } else {
                    match self.model.mode {
                        model_view::Mode::Three => 2.0,
                        model_view::Mode::Plan => 3.0,
                    }
                };
                self.core_seg.go(seg_target);
                self.core_seg.step(dt);
                self.detail_tween.step(dt);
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
                if self.log_reload {
                    self.log_reload = false;
                    self.rounds = rounds_read();
                    if self.tab == 3 {
                        return Task::perform(do_logs(self.log_sel.clone()), Msg::LogsDone);
                    }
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
            Msg::ScrollHot => {
                self.scroll_seq += 1;
                let seq = self.scroll_seq;
                return Task::perform(
                    async move {
                        tokio::time::sleep(std::time::Duration::from_millis(1000)).await;
                        seq
                    },
                    Msg::ScrollSettled,
                );
            }
            Msg::ScrollSettled(seq) => {
                if seq == self.scroll_seq {
                    self.scroll_at = 0;
                }
            }
            Msg::KeysQOpen(open) => {
                self.keys_q_open = open;
            }
            Msg::KeysPick(name) => {
                self.keys_q = name;
                self.keys_q_open = false;
            }
            Msg::DraftReveal(id) => {
                if self.open_row.as_deref() == Some(id.as_str())
                    && self.key_draft.as_ref().is_some_and(|(p, text)| p == &id && !text.is_empty()) {
                    self.draft_visible = if self.draft_visible.as_ref() == Some(&id) { None } else { Some(id) };
                }
            }
            Msg::DraftCopy(id) => {
                if self.open_row.as_deref() == Some(id.as_str()) {
                    if let Some((_, text)) = self.key_draft.as_ref().filter(|(p, text)| p == &id && !text.is_empty()) {
                        self.copied = Some(id);
                        return iced::clipboard::write(text.clone());
                    }
                }
            }
            Msg::UpdCheck | Msg::UpdApply => {
                let apply = matches!(msg, Msg::UpdApply);
                self.upd_busy = true;
                self.upd_apply = apply;
                self.upd_code = 99;
                self.upd_out.clear();
                self.upd_err.clear();
                return Task::perform(do_update_check(apply), |(c, o, e)| Msg::UpdDone(c, o, e));
            }
            Msg::UpdDone(code, out, err) => {
                self.upd_busy = false;
                self.upd_code = code;
                self.upd_out = out;
                self.upd_err = err;
                self.upd_at = now_iso();
            }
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
            Msg::Key(iced::keyboard::Event::KeyPressed {
                key: iced::keyboard::Key::Character(ref c),
                modifiers,
                ..
            }) if modifiers.shift() && c.eq_ignore_ascii_case("s") => {
                self.core_solid = !self.core_solid;
                let mut p = load_prefs();
                p.core_solid = self.core_solid;
                save_prefs(&p);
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
            Msg::Model(m) => {
                self.model.update(m);
                self.seg_sync();
            }
            Msg::ClearPick => self.picked = None,
            Msg::PickId(id) => self.picked = Some(id),
            Msg::PlanHover(h) => self.plan_hover = h,
            Msg::ToggleDetails => {
                self.details_on = !self.details_on;
                self.detail_tween.go(if self.details_on { 1.0 } else { 0.0 });
            }
            Msg::PlanPick(pt) => {
                // Topmost shape that contains the point wins; later shapes are
                // drawn over earlier ones, so the search runs backwards.
                let mut hit = None;
                for sh in self.model.plan.iter().rev() {
                    if sh.points.len() >= 3 && Self::point_in_poly(pt, &sh.points) {
                        hit = Some(sh.id.clone());
                        break;
                    }
                }
                self.picked = hit;
            }
            Msg::CoreSolid => {
                self.core_solid = !self.core_solid;
                // Saved on the spot: the state survives closing the window.
                let mut p = load_prefs();
                p.core_solid = self.core_solid;
                save_prefs(&p);
            }
            Msg::CoreLevel(i) => {
                // The plan follows the level the page is on: one floor at a time.
                if let Some(m) = self.model.parsed.clone() {
                    if let Some(l) = m.levels.get(i) {
                        self.model.plan_level = l.id.clone();
                        self.model.plan = geom::build_plan(&m, &l.id);
                    }
                }
                self.core_sel = i;
            }
            Msg::CoreEye(i) => {
                if let Some(at) = self.core_hidden.iter().position(|x| *x == i) {
                    self.core_hidden.remove(at);
                } else {
                    self.core_hidden.push(i);
                }
            }
            Msg::CoreProfile => {
                self.core_profile = !self.core_profile;
                if self.core_profile {
                    self.core_hist = false;
                }
                self.seg_sync();
            }
            Msg::CoreClock => {
                self.core_hist = !self.core_hist;
                if self.core_hist {
                    self.core_profile = false;
                }
                self.seg_sync();
            }
            Msg::CopyLine(t) => return iced::clipboard::write(t),
            Msg::CopyReply(t) => return iced::clipboard::write(t),
            Msg::RetryReply(i) => {
                // Ask the same question again: the answer under it is replaced by a
                // new one, which is what "retry" means to the person who pressed it.
                let question = self
                    .msgs
                    .iter()
                    .take(i)
                    .rev()
                    .find(|m| m.mine)
                    .map(|m| m.text.clone());
                if let Some(q) = question {
                    self.chatbox = q;
                    self.dirty = true;
                    return self.update(Msg::Send);
                }
                return Task::none();
            }
            Msg::EditReply(i) => {
                // The question goes back into the field to be changed, not sent as
                // it was: an edit that resends before the person edits is a retry.
                let question = self
                    .msgs
                    .iter()
                    .take(i)
                    .rev()
                    .find(|m| m.mine)
                    .map(|m| m.text.clone());
                if let Some(q) = question {
                    self.chatbox = q;
                    self.dirty = true;
                    return self.update(Msg::FieldFocus(true));
                }
                return Task::none();
            }
            Msg::ReportOpen(i) => {
                self.report_open = Some(i);
                self.fade.v = 0.0;
            }
            Msg::ReportBack => {
                self.report_open = None;
                self.fade.v = 0.0;
            }
            Msg::ArenaModels(i, r) => {
                if let Ok(list) = r {
                    if let Some(cell) = self.arena_choices.get_mut(i) {
                        *cell = list;
                    }
                }
                return Task::none();
            }
            Msg::ArenaPick(i, v) => {
                // "تلقائي" is the empty id: automatic, and the engine picks a
                // different model for each card.
                let chosen = if v == self.t("تلقائي", "automatic") { String::new() } else { v };
                if let Some(slot) = self.arena_slots.get_mut(i) {
                    slot.model = chosen.clone();
                }
                while self.prefs.arena.len() < 5 {
                    self.prefs.arena.push(String::new());
                }
                if let Some(cell) = self.prefs.arena.get_mut(i) {
                    *cell = chosen;
                }
                save_prefs(&self.prefs);
                return Task::none();
            }
            Msg::Tab(i) => {
                self.draft_visible = None;
                self.copied = None;
                self.tab = i;
                if i == 2 {
                    // Opening the arena loads each card's model list once, from the
                    // provider that card will be sent to.
                    let mut jobs = Vec::new();
                    for k in 0..self.arena_slots.len() {
                        if !self.arena_choices.get(k).map(|c| c.is_empty()).unwrap_or(false) {
                            continue;
                        }
                        let provider = self.arena_slots[k].provider.clone();
                        if provider.is_empty() {
                            continue;
                        }
                        jobs.push(Task::perform(fetch_provider_models(provider), move |r| {
                            Msg::ArenaModels(k, r)
                        }));
                    }
                    if !jobs.is_empty() {
                        return Task::batch(jobs);
                    }
                }
                let want_logs = i == 3;
                let want_space = i == 9;
                if want_logs {
                    // Logs is where the startup chatter lives now that it has no window.
                    self.startup = read_startup_log();
                    // Opening the page is the request: the ledger and the engine's
                    // own records are read on the way in, so the page is never a
                    // stale picture of a turn that already happened.
                    self.rounds = rounds_read();
                }
                if i == 8 && !self.core_tried && !self.core_path.trim().is_empty() {
                    // Opening النواة is what asks the engine for the geometry; the
                    // page does not fetch on a timer it cannot see.
                    return self.update(Msg::CoreLoad);
                }
                self.sub = 0;
                self.fade.v = 0.0;
                self.fade.go(1.0);
                self.slide.v = 0.0;
                self.slide.go(1.0);
                self.panel.v = 0.0;
                self.panel.go(1.0);
                if want_logs {
                    return self.update(Msg::LogsLoad);
                }
                if want_space && self.space_rows.is_empty() && !self.space_busy {
                    return self.update(Msg::SpaceScan);
                }
            }
            Msg::Sub(i) => self.sub = i,
            Msg::Note(s) => self.note = s,
            Msg::Path(s) => self.path = s,
            Msg::Projects(s) => {
                self.projects = s.clone();
                let mut p = load_prefs();
                p.projects = s;
                save_prefs(&p);
            }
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
                self.model_source = Some(id.clone());
                self.model_choices.clear();
                self.model_status = Some(self.t("بجيب الموديلات…", "Loading models…"));
                self.model_request = self.model_request.wrapping_add(1);
                let sequence = self.model_request;
                return Task::perform(fetch_provider_models(id), move |r| Msg::ModelChoices(sequence, r));
            }
            Msg::ModelChoices(sequence, result) => {
                if sequence == self.model_request {
                    match result {
                        Ok(items) => {
                            self.model_choices = items;
                            self.model_status = None;
                        }
                        Err(reason) => self.model_status = Some(format!("{} ({})", self.t("ماقدرتش أجيب الموديلات", "Could not load models"), reason)),
                    }
                }
            }
            Msg::ModelName(model) => {
                if let Some(id) = self.model_source.as_ref().filter(|_| self.model_choices.contains(&model)) {
                    if let Some(provider) = self.providers.iter().find(|p| &p.id == id) {
                        let mut next = self.prefs.clone();
                        next.provider = id.clone();
                        next.model = model;
                        next.base_url = provider.api_base.clone();
                        if write_prefs(&next).is_ok() {
                            self.prefs = next;
                            self.model_status = None;
                        } else {
                            self.model_status = Some(self.t("ماقدرتش أحفظ الاختيار", "Could not save the default"));
                        }
                    }
                }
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
            Msg::RailQuery(q) => self.rail_q = q,
            Msg::CoreLoad => {
                if self.core_busy || self.core_path.trim().is_empty() {
                    return Task::none();
                }
                self.core_busy = true;
                self.core_tried = true;
                self.core_err = None;
                return Task::perform(do_geometry(self.core_path.clone()), Msg::CoreDone);
            }
            Msg::CoreDone(res) => {
                self.core_busy = false;
                match res {
                    Ok(v) => {
                        // The route's contract: success is 200 with ok true AND a
                        // model in it. Anything else is a refusal, whatever status
                        // it came with, and the refusal's message is printed as the
                        // engine wrote it. A refusal never arrives as a 200.
                        let ok = v.get("ok").and_then(|x| x.as_bool()).unwrap_or(false);
                        let model = v.get("model").filter(|m| m.is_object()).cloned();
                        self.core_verify = v.get("verify").cloned();
                        self.core_summary = v.get("summary").cloned();
                        match (ok, model) {
                            (true, Some(m)) => {
                                self.core_model = Some(m);
                                self.core_err = None;
                            }
                            _ => {
                                self.core_model = None;
                                self.core_err = Some(
                                    v.pointer("/error/message")
                                        .and_then(|x| x.as_str())
                                        .or_else(|| v.get("error").and_then(|x| x.as_str()))
                                        .unwrap_or("رد غير متوقع من مسار الهندسة")
                                        .to_string(),
                                );
                            }
                        }
                    }
                    Err(e) => self.core_err = Some(e),
                }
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
                if self.arena_count > 10 {
                    self.arena_status = self
                        .t("الحد الأقصى ١٠ نماذج", "ten models is the maximum")
                        .to_string();
                    return Task::none();
                }
                // The entrants come from the saved keys, not from anything typed
                // here: every provider holding a key is a candidate, and the engine
                // picks which of them answer.
                let ready: Vec<Prov> = self
                    .providers
                    .iter()
                    .filter(|p| p.has_key || p.configured)
                    .cloned()
                    .collect();
                if ready.len() < self.arena_count {
                    self.arena_status = format!(
                        "{} {} {} {}",
                        self.t("الساحة محتاجة", "the arena needs"),
                        self.arena_count,
                        self.t("مزوّد بمفتاح، والمحفوظ", "providers with a key, and saved"),
                        ready.len(),
                    );
                    return Task::none();
                }
                // The provider's display name is never a model id: the model is
                // resolved from the provider's own list inside the run.
                if self.arena_count == 0 {
                    // Automatic: as many as the keys can supply, capped at ten. The
                    // judge then compares whatever ran.
                    self.arena_count = ready.len().min(10).max(1);
                }
                let picks: Vec<(String, String, String, String)> = ready
                    .iter()
                    .enumerate()
                    .map(|(i, p)| {
                        (
                            p.id.clone(),
                            p.name.clone(),
                            p.api_base.clone(),
                            self.arena_slots.get(i).map(|s| s.model.clone()).unwrap_or_default(),
                        )
                    })
                    .collect();
                self.arena_busy = true;
                self.arena_run = None;
                self.arena_status = self
                    .t("بشغّل الجولة، كل نموذج بيسأل وبيتراجع…", "running: every model answers, then reviews…")
                    .to_string();
                return Task::perform(do_arena(picks, self.arena_count, req), Msg::ArenaDone);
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
            Msg::ReportsScan => {
                return Task::perform(async { reports_read() }, Msg::ReportsScanned);
            }
            Msg::ReportsScanned(rows) => {
                self.reports = rows;
                self.report_open = None;
            }
            Msg::SpaceScan => {
                self.space_busy = true;
                let dir = projects_dir(&self.projects);
                self.space_line = format!(
                    "{} {}",
                    self.t("بقرأ المجلد:", "reading the folder:"),
                    ltr(&dir.to_string_lossy())
                );
                let d = dir.to_string_lossy().to_string();
                return Task::perform(
                    async move {
                        tokio::task::spawn_blocking(move || scan_projects(d))
                            .await
                            .unwrap_or_else(|e| Err(format!("{e}")))
                    },
                    Msg::SpaceScanned,
                );
            }
            Msg::SpaceScanned(res) => {
                self.space_busy = false;
                match res {
                    Ok(rows) => {
                        let ok = rows
                            .iter()
                            .filter(|r| r.get("ok").and_then(|x| x.as_bool()).unwrap_or(false))
                            .count();
                        self.space_line = format!(
                            "{} {} · {} {}",
                            self.t("ملفات:", "files:"),
                            rows.len(),
                            self.t("مقروءة كنموذج:", "read as a model:"),
                            ok
                        );
                        self.space_rows = rows;
                    }
                    Err(e) => self.space_line = format!("{}: {}", self.t("المجلد لم يُقرأ", "the folder was not read"), e),
                }
            }
            Msg::SpaceOpen(path) => {
                // Opening a project is the same act as opening it from النواة: the
                // path is set and the engine is asked for its geometry.
                self.core_path = path;
                self.core_tried = false;
                self.core_model = None;
                self.core_err = None;
                return self.update(Msg::Tab(8));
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
                            "{} {} · {} {} · {} {}",
                            self.t("جولات:", "turns:"),
                            self.rounds.len(),
                            self.t("سجلات المحرّك:", "engine records:"),
                            self.log_records.len(),
                            self.t("جلسات:", "sessions:"),
                            self.log_sessions.len()
                        );
                    }
                    // The session-file line is an internal one: it names a file the
                    // person never chose and blames them for it. Say what is true and
                    // what can be done about it.
                    Err(e) if e.contains("ملف الجلسة") || e.contains("المنصة المحلية") => {
                        self.log_line = self
                            .t(
                                "المحرّك مش شغّال، فمفيش سجل يتقرا",
                                "the engine is not running, so there is no log to read",
                            )
                            .to_string();
                        self.log_engine_down = true;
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
                let files = match build_attachments(&self.att) {
                    Ok(f) => f,
                    Err(e) => {
                        self.msgs.push(Bubble {
                            mine: false,
                            text: e,
                            failed: true,
                            streaming: false,
                            files: Vec::new(),
                            model: String::new(),
                            at: String::new(),
                            tokens: 0,
                    ..Default::default()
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
                    model: String::new(),
                    at: String::new(),
                    tokens: 0,
                    ..Default::default()
                });
                // The answer's bubble is created empty and filled as it arrives.
                self.msgs.push(Bubble {
                    mine: false,
                    text: String::new(),
                    failed: false,
                    streaming: true,
                    files: Vec::new(),
                    model: String::new(),
                    at: String::new(),
                    tokens: 0,
                    ..Default::default()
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
                // The project goes to the model ahead of the conversation, so the
                // answer is about the file that is open and not about BIM in general.
                let mut messages = history;
                if let Some(brief) = self.model_brief() {
                    messages.insert(0, serde_json::json!({ "role": "system", "content": brief }));
                }
                // A model goes in the request only when the person named one. Empty
                // settings mean automatic: the engine chooses and says which. Sending
                // empty strings made a working app look like a refused one.
                let mut body = serde_json::json!({
                    "messages": messages,
                    "attachments": files,
                    "session_id": self.session_id
                });
                if !self.prefs.provider.trim().is_empty() && !self.prefs.model.trim().is_empty() {
                    body["model"] = serde_json::json!({
                        "provider": self.prefs.provider,
                        "base_url": self.prefs.base_url,
                        "model": self.prefs.model,
                        "keyless": self.prefs.keyless
                    });
                }
                self.chat_busy = true;
                self.attach_err.clear();
                match load_session() {
                    Ok(sess) => spawn_chat(self.stream.clone(), sess, body),
                    Err(e) => {
                        self.chat_busy = false;
                        if let Some(b) = self.msgs.last_mut() {
                            b.streaming = false;
                            b.text = e.clone();
                            b.failed = true;
                        }
                        // Never reached the engine, so the engine has no record of
                        // it. The shell does, and a turn that failed is a row.
                        round_append(serde_json::json!({
                            "ts": now_iso(),
                            "provider": self.prefs.provider,
                            "model": self.prefs.model,
                            "status": "failed",
                            "chars": 0,
                            "latency_ms": 0,
                            "tokens": 0,
                            "session_id": self.session_id,
                            "text": e,
                        }));
                        self.rounds = rounds_read();
                        self.log_reload = true;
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

    /// What the model is told about the project before it answers. Everything here
    /// comes from the file the engine read - the counts, the levels and their
    /// elevations - so an answer about this project can be answered from the
    /// project rather than from general knowledge. When no model is open there is
    /// no brief, and the assistant is told nothing it could mistake for one.
    fn model_brief(&self) -> Option<String> {
        if self.model.scene.is_none() {
            return None;
        }
        let read_path = if self.core_path.trim().is_empty() {
            std::env::var("PROTO_MODEL").unwrap_or_default()
        } else {
            self.core_path.clone()
        };
        event(
            "file_read",
            serde_json::json!({
                "path": read_path,
                "elements": self.model.elements.len(),
                "levels": self.model.levels.len(),
                "units": self.model.parsed.as_ref().map(|m| m.units.clone()).unwrap_or_default(),
            }),
        );
        let path = std::env::var("PROTO_CORE_PATH")
            .ok()
            .filter(|p| !p.trim().is_empty())
            .or_else(|| if self.core_path.trim().is_empty() { None } else { Some(self.core_path.clone()) })
            .or_else(|| std::env::var("PROTO_MODEL").ok())
            .unwrap_or_default();
        let name = if path.trim().is_empty() {
            String::from("—")
        } else {
            std::path::Path::new(&path)
                .file_stem()
                .map(|x| x.to_string_lossy().to_string())
                .unwrap_or_default()
        };
        let units = self.model.parsed.as_ref().map(|m| m.units.clone()).unwrap_or_default();
        let mut kinds: std::collections::BTreeMap<&str, usize> = std::collections::BTreeMap::new();
        for e in self.model.elements.iter() {
            let k = if e.kind_ar.trim().is_empty() { e.kind_en.as_str() } else { e.kind_ar.as_str() };
            *kinds.entry(k).or_insert(0) += 1;
        }
        let mut out = String::new();
        out.push_str("المشروع المفتوح في التطبيق الآن (كل الأرقام دي من الملف نفسه):\n");
        out.push_str(&format!("- الملف: {}\n", name));
        if !units.trim().is_empty() {
            out.push_str(&format!("- الوحدة: {}\n", units));
        }
        out.push_str(&format!("- عدد العناصر: {}\n", self.model.elements.len()));
        if !kinds.is_empty() {
            let list: Vec<String> = kinds.iter().map(|(k, n)| format!("{} {}", k, n)).collect();
            out.push_str(&format!("- العناصر حسب النوع: {}\n", list.join(" · ")));
        }
        if !self.model.levels.is_empty() {
            let list: Vec<String> = self
                .model
                .levels
                .iter()
                .map(|(n, e)| format!("{} ({:.0})", n, e))
                .collect();
            out.push_str(&format!("- المستويات ومناسيبها: {}\n", list.join(" · ")));
        }
        out.push_str(
            "قواعد الإجابة:\n             1) ما تكتبش رقم على إنه من الملف وهو مش في القائمة اللي فوق.\n             2) أي رقم تحسبه بنفسك اكتب جنبه «(محسوب)»، وأي رقم منقول من الملف اكتب جنبه «(من الملف)».\n             3) لو البيانات المطلوبة مش في الملف، قول إنها مش موجودة فيه، ومتخترعش.\n",
        );
        Some(out)
    }

    /// Move whatever the reader thread has received into the open bubble.
    fn poll_stream(&mut self) {
        let mut add = String::new();
        let mut done = false;
        let mut err: Option<String> = None;
        let mut meta: (String, u32) = (String::new(), 0);
        let mut asked = false;
        let mut lat: u64 = 0;
        let mut toks: u64 = 0;
        let mut sid = String::new();
        let mut streamed = 0usize;
        {
            let mut st = self.stream.lock().unwrap();
            for d in st.deltas.drain(..) {
                add.push_str(&d);
            }
            done = st.done;
            asked = st.asked;
            err = st.error.take();
            // The call's own numbers, kept even when it failed: a failed call still
            // spent time, and the ledger says so instead of leaving the cell blank.
            lat = st.ms;
            toks = st.tokens;
            sid = st.session_id.clone();
            streamed = st.chars;
            if done && err.is_none() {
                let mut m = st.model.clone();
                if st.ms > 0 {
                    if m.is_empty() {
                        m = format!("{} ms", st.ms);
                    } else {
                        m.push_str(&format!(" · {} ms", st.ms));
                    }
                }
                meta = (m, st.tokens as u32);
            }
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
                b.asked = asked;
                if err.is_none() && !asked {
                    b.model = meta.0.clone();
                    b.tokens = meta.1;
                    b.at = now_iso();
                }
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
        // One row per turn, written here because here is where the turn ended. The
        // status is the outcome the shell saw, not a hope: failed turns are rows.
        let (chars, reply) = self
            .msgs
            .last()
            .map(|b| (b.text.chars().count(), b.text.clone()))
            .unwrap_or((0, String::new()));
        // What counts is what the stream actually carried, not the sentence the
        // shell puts in the bubble afterwards: a model that answered with nothing
        // is a failed turn, and the ledger must not call it ok.
        let status = if err.is_some() {
            "failed"
        } else if asked {
            "asked"
        } else if streamed == 0 || reply.trim().is_empty() {
            "failed"
        } else {
            "ok"
        };
        let failure = err.clone().unwrap_or_else(|| {
            if status == "failed" {
                String::from("رد فارغ من المزوّد")
            } else {
                String::new()
            }
        });
        round_append(serde_json::json!({
            "ts": now_iso(),
            "provider": self.prefs.provider,
            "model": self.prefs.model,
            "status": status,
            "chars": chars,
            "latency_ms": lat,
            "tokens": toks,
            "session_id": if sid.is_empty() { self.session_id.clone() } else { sid },
            "text": if status == "failed" { failure.clone() } else { reply.clone() },
        }));
        event(
            "round",
            serde_json::json!({
                "provider": self.prefs.provider,
                "model": self.prefs.model,
                "status": status,
                "chars": chars,
                "latency_ms": lat,
                "tokens": toks,
                "error": if status == "failed" { failure.clone() } else { String::new() },
            }),
        );
        self.rounds = rounds_read();
        self.log_reload = true;
        // The same turn becomes a report on disk: what was asked, what came back,
        // which model, how long, how many tokens, and whether it failed. The
        // reports page lists these and nothing invented.
        let question = self
            .msgs
            .iter()
            .rev()
            .skip(1)
            .find(|b| b.mine)
            .map(|b| b.text.clone())
            .unwrap_or_default();
        let ts = now_iso();
        let status_word = match status {
            "ok" => self.t("تمّ", "ok"),
            "asked" => self.t("سؤال من التطبيق", "app question"),
            _ => self.t("فشل", "failed"),
        };
        report_write(serde_json::json!({
            "ts": ts,
            "title": format!("{} · {}/{}", status_word, self.prefs.provider, self.prefs.model),
            "updated_at": ts,
            "status": status_word,
            "status_tone": if status == "ok" { "ok" } else { "warn" },
            "question": question,
            "answer": if status == "failed" { failure } else { reply },
            "answers": [{
                "model": format!("{}/{}", self.prefs.provider, self.prefs.model),
                "at": ts.get(11..19).unwrap_or(""),
                "line": format!("{} · {} {} · {} ms", status_word, toks, self.t("توكن", "tokens"), lat),
            }],
        }));
        self.reports = reports_read();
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



    fn bubble<'a>(&'a self, b: &'a Bubble, idx: usize) -> Element<'a, Msg> {
        let mine = b.mine;
        let colour = if b.failed {
            hex(0xF8, 0x71, 0x71)
        } else if mine {
            hex(0xE6, 0xEE, 0xFF)
        } else {
            hex(0xE7, 0xEA, 0xEF)
        };
        // The bubble from the tokens: .50 fill, radius 16, ring .07, padding 8 14.
        // The alpha is converted to the runtime's linear blend like every other.
        // The bubble is the sheet's: INK at .50, radius 16, ring .07. Both sides
        // are the same surface and are told apart by where they sit, not by hue -
        // the accent belongs to controls, not to a message.
        // The bubble is glass, not a card: the photograph has to pass through it.
        // The .30 token is a linear blend of 0.074, so on its own it would leave
        // the words lying on a bright sky; the reading column carries a scrim
        // behind it (see `transcript_scrim`) and the pair is what makes the text
        // legible. Measured contrast at the worst point of the backdrop is
        // recorded beside the scrim.
        // A question the engine asked is not an answer: it takes a lighter surface
        // and a broken ring, so nobody reads the application's own words as a
        // model's reply.
        // Measured from the approved frame: base #242424 at .76, no border, radius
        // 10. The sidebar's glass is a different surface (#181818 at .78) and is
        // not reused here; the two were measured separately and they differ.
        // A question from the application has no surface at all: it is marked by a
        // 2px blue edge on its reading side and a label above its words. Nothing
        // else separates it from an answer, so the edge has to be unmistakable.
        let fill = if b.asked {
            Color::TRANSPARENT
        } else {
            Color::from_rgba(36.0 / 255.0, 36.0 / 255.0, 36.0 / 255.0, ((0.76 + 0.055) / 1.055f32).powf(2.4))
        };
        let shown = if b.streaming {
            format!("{}▍", b.text)
        } else {
            b.text.clone()
        };
        // The reply is markdown, so it is laid out as blocks rather than one
        // run of raw text. A user's own message is painted as typed.
        // The person's own line is painted as typed, in its own direction.
        let mine_text: String = if msg_rtl(&shown) { shown.clone() } else { ltr(&shown) };
        let mut inner: Vec<Element<'a, Msg>> = vec![if mine {
            say_colored(&mine_text, 13.0, colour).into()
        } else {
            self.md_view(shown.clone(), colour)
        }];
        // What the line is, before its words are read: both marks sit at the top of
        // the bubble, in the same place, in the same order, for every message.
        // A reader who looks at a still has to know what he is looking at before
        // he reads it, not after.
        let mut marks: Vec<Element<'a, Msg>> = Vec::new();
        if b.seeded {
            marks.push(
                say_colored(
                    &self.t("بيانات محفوظة · مش رد حي", "saved data · not a live reply"),
                    12.0,
                    Color::from_rgba(0.98, 0.80, 0.45, 1.0),
                )
                .into(),
            );
        }
        if !marks.is_empty() {
            inner.insert(0, Column::with_children(marks).spacing(2).align_x(self.align()).into());
        }
        // The line under the words. An answer draws it only when a model actually
        // answered - a time alone is not evidence of anything. A question says what
        // it is instead.
        if !b.mine && b.asked {
            inner.push(
                say_colored(
                    &self.t(
                        "سؤال من التطبيق · بدون موديل",
                        "a question from the application · no model",
                    ),
                    12.0,
                    Color::from_rgba(1.0, 1.0, 1.0, 0.78),
                )
                .into(),
            );
        }
        if !b.mine && !b.asked && !b.model.is_empty() {
            let mut bits: Vec<String> = Vec::new();
            if !b.model.is_empty() {
                bits.push(b.model.clone());
            }
            if !b.at.is_empty() {
                // The stamp is UTC. It says so: the shell keeps no timezone of its
                // own, and an unlabelled clock reads as the reader's own and is
                // then wrong by the offset.
                bits.push(format!("{} UTC", stamp(&b.at)));
            }
            if b.tokens > 0 {
                bits.push(format!("{} {}", b.tokens, self.t("توكن", "tokens")));
            }
            inner.push(
                say_colored(&bits.join(" · "), 10.5, Color::from_rgba(1.0, 1.0, 1.0, 0.46)).into(),
            );
            // What a person does with an answer: take it, ask again, or change the
            // question. Three words under the reply, on the reply's own side.
            inner.push(
                Row::with_children(vec![
                    button(say_colored(&self.t("نسخ", "copy"), 10.5, Color::from_rgba(1.0, 1.0, 1.0, 0.62)))
                        .padding([2, 8])
                        .style(ghost_glass)
                        .on_press(Msg::CopyReply(b.text.clone()))
                        .into(),
                    button(say_colored(&self.t("إعادة", "retry"), 10.5, Color::from_rgba(1.0, 1.0, 1.0, 0.62)))
                        .padding([2, 8])
                        .style(ghost_glass)
                        .on_press(Msg::RetryReply(idx))
                        .into(),
                    button(say_colored(&self.t("تعديل", "edit"), 10.5, Color::from_rgba(1.0, 1.0, 1.0, 0.62)))
                        .padding([2, 8])
                        .style(ghost_glass)
                        .on_press(Msg::EditReply(idx))
                        .into(),
                ])
                .spacing(6)
                .align_y(Alignment::Center)
                .into(),
            );
        }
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
        // A question is the application speaking, not the person: it sits on the
        // assistant's side, and its own words start from that side so the two can
        // never be read as one message from the person.
        let inner_align = if b.asked { Alignment::Start } else { self.align() };
        let ring = if b.asked { Color::TRANSPARENT } else { Color::TRANSPARENT };
        let radius = 10.0;
        let body: Element<'a, Msg> = if b.asked {
            // The bar sits on the reading edge: right in Arabic, left in English.
            let bar = container(Space::new().width(2.0).height(Length::Fixed(44.0))).style(|_t: &Theme| {
                container::Style {
                    // The measured blue, at the alpha the spec names. On a dark
                    // surface 40% is faint, so the bar is 2px of solid hue rather
                    // than a tint: it has to be seen from a metre away.
                    background: Some(Background::Color(Color::from_rgba(0.31, 0.56, 0.97, 0.90))),
                    ..Default::default()
                }
            });
            let col: Element<'a, Msg> =
                Column::with_children(inner).spacing(2).align_x(inner_align).width(Length::Fill).into();
            let r = if self.rtl() {
                row![bar, Space::new().width(10), col]
            } else {
                row![col, Space::new().width(10), bar]
            };
            r.width(Length::Fill).into()
        } else {
            Column::with_children(inner).spacing(2).align_x(inner_align).into()
        };
        let card = container(body)
            .padding([8, 14])
            .max_width(if b.asked { f32::INFINITY } else { 620.0 })
            .style(move |_t: &Theme| container::Style {
                background: Some(Background::Color(fill)),
                border: Border {
                    radius: radius.into(),
                    width: 0.0,
                    color: ring,
                },
                ..Default::default()
            });
        // The user's own words sit on the reading side of the window, the
        // model's on the other, and that swaps with the language direction.
        let at_end = if b.asked {
            false
        } else if self.rtl() {
            mine
        } else {
            !mine
        };
        container(card).width(Length::Fill).align_x(if at_end {
            Alignment::End
        } else {
            Alignment::Start
        }).into()
    }

    /// One arena's row in التقارير: what it is, where it stands, when it last
    /// moved, and the one line that says what is waiting. Everything in it is
    /// the report's own fields; a missing field leaves its piece out rather than
    /// filling it in.
    fn report_row<'a>(&'a self, i: usize) -> Element<'a, Msg> {
        let a = &self.reports[i];
        let get = |k: &str| a.get(k).and_then(|x| x.as_str()).unwrap_or("");
        let tone = match get("status_tone") {
            "ok" => OK,
            "warn" => WARN,
            _ => Color::from_rgba(1.0, 1.0, 1.0, 0.55),
        };
        let pill: Element<'a, Msg> = container(
            row![
                container(Space::new().width(5.0).height(5.0)).style(move |_t: &Theme| {
                    container::Style {
                        background: Some(Background::Color(tone)),
                        border: Border { radius: 3.0.into(), ..Default::default() },
                        ..Default::default()
                    }
                }),
                Space::new().width(5.0),
                say_colored(get("status"), 10.0, DIM),
            ]
            .align_y(Alignment::Center),
        )
        .padding([3, 8])
        .style(|_t: &Theme| container::Style {
            background: Some(Background::Color(over_white(0.04))),
            border: Border { radius: 20.0.into(), width: 1.0, color: over_white(0.09) },
            ..Default::default()
        })
        .into();
        let text = Column::with_children(vec![
            row![
                say_colored(get("title"), 13.0, Color::WHITE),
                Space::new().width(8.0),
                pill,
            ]
            .align_y(Alignment::Center)
            .into(),
            Space::new().height(3.0).into(),
            say_colored(get("line"), 11.0, DIM).into(),
        ])
        .width(Length::Fill)
        .align_x(self.align());
        let date = Column::with_children(vec![
            say_colored(
                &self.t("آخر تحديث", "last update"),
                9.5,
                Color::from_rgba(1.0, 1.0, 1.0, 0.38),
            )
            .into(),
            say_colored(&stamp(if get("updated_at").is_empty() { get("ts") } else { get("updated_at") }), 10.5, Color::from_rgba(1.0, 1.0, 1.0, 0.62))
                .into(),
        ])
        .spacing(2)
        .align_x(self.align());
        button(
            row![date, Space::new().width(16.0), text]
                .align_y(Alignment::Center)
                .padding([11, 14]),
        )
        .padding(0)
        .width(Length::Fill)
        .style(|_t: &Theme, s: button::Status| button::Style {
            background: match s {
                button::Status::Hovered | button::Status::Pressed => {
                    Some(Background::Color(over_white(0.04)))
                }
                _ => None,
            },
            border: Border { radius: 12.0.into(), ..Default::default() },
            ..Default::default()
        })
        .on_press(Msg::ReportOpen(i))
        .into()
    }

    /// One opened report. The order is his: a line per model for what it did and
    /// what it left, then the judge's critique underneath - always drawn, brief
    /// when the work is fine, because a report that only appears on failure
    /// teaches nobody anything. The status lives in the header, not in the body.
    fn report_detail<'a>(&'a self, i: usize) -> Vec<Element<'a, Msg>> {
        let a = &self.reports[i];
        let get = |k: &str| a.get(k).and_then(|x| x.as_str()).unwrap_or("");
        let mut col: Vec<Element<'a, Msg>> = Vec::new();
        col.push(
            button(say_colored(&format!("{} ›", self.t("التقارير", "Reports")), 10.5, DIM))
                .padding(0)
                .style(|_t: &Theme, _s: button::Status| button::Style {
                    background: None,
                    ..Default::default()
                })
                .on_press(Msg::ReportBack)
                .into(),
        );
        col.push(
            container(say_colored(get("title"), 12.5, Color::from_rgb(0.70, 0.71, 0.73)))
                .width(Length::Fill)
                .align_x(self.align())
                .into(),
        );
        for (field, heading) in [
            ("question", self.t("السؤال", "Question")),
            ("answer", self.t("النتيجة", "Result")),
        ] {
            let value = get(field);
            if !value.is_empty() {
                col.push(self.side(say_colored(&heading, 11.0, DIM)));
                col.push(self.side(say_colored(value, 13.0, Color::WHITE)));
            }
        }

        // The models' card.
        let mut rows: Vec<Element<'a, Msg>> = Vec::new();
        let answers = a
            .get("answers")
            .and_then(|x| x.as_array())
            .cloned()
            .unwrap_or_default();
        for (k, ans) in answers.iter().enumerate() {
            let g = |key: &str| ans.get(key).and_then(|x| x.as_str()).unwrap_or("");
            let text = Column::with_children(vec![
                say_colored(g("model"), 13.0, Color::WHITE).into(),
                Space::new().height(3.0).into(),
                say_colored(g("line"), 11.0, DIM).into(),
            ])
            .width(Length::Fill)
            .align_x(self.align());
            if k > 0 {
                rows.push(hairline(0.05));
            }
            rows.push(
                row![
                    say_colored(&stamp(g("at")), 10.5, DIM),
                    Space::new().width(14.0),
                    text,
                ]
                .align_y(Alignment::Center)
                .padding([11, 14])
                .into(),
            );
        }
        if !rows.is_empty() {
            col.push(hairline(0.06));
            col.push(Column::with_children(rows).width(Length::Fill).into());
        }

        // The judge's card.
        if let Some(j) = a.get("judge").filter(|j| j.as_object().is_some_and(|v| !v.is_empty())) {
            let jl = |k: &str| j.get(k).and_then(|x| x.as_str()).unwrap_or("");
            let pill: Element<'a, Msg> = container(say_colored(jl("label"), 10.0, WARN))
                .padding([3, 8])
                .style(|_t: &Theme| container::Style {
                    background: Some(Background::Color(over_white(0.04))),
                    border: Border { radius: 20.0.into(), width: 1.0, color: over_white(0.09) },
                    ..Default::default()
                })
                .into();
            let mut inner: Vec<Element<'a, Msg>> = Vec::new();
            inner.push(
                row![
                    pill,
                    Space::new().width(Length::Fill),
                    say_colored(&self.t("نقد الحكم", "the judge's critique"), 10.5, DIM),
                ]
                .width(Length::Fill)
                .align_y(Alignment::Center)
                .into(),
            );
            inner.push(Space::new().height(8.0).into());
            inner.push(
                container(say_colored(jl("verdict"), 12.5, Color::WHITE))
                    .width(Length::Fill)
                    .align_x(self.align())
                    .into(),
            );
            inner.push(Space::new().height(5.0).into());
            inner.push(
                container(say_colored(jl("body"), 11.5, Color::from_rgba(1.0, 1.0, 1.0, 0.62)))
                    .width(Length::Fill)
                    .align_x(self.align())
                    .into(),
            );
            col.push(Space::new().height(10.0).into());
            col.push(
                with_glint(
                    container(
                        Column::with_children(inner)
                            .spacing(0)
                            .width(Length::Fill)
                            .align_x(self.align()),
                    )
                    .width(Length::Fill)
                    .padding([12, 14])
                    .style(card)
                    .into(),
                    14.0,
                ),
            );
        }
        col
    }

    /// التقارير. A list of the arenas the judge has written about, and the
    /// opened report behind a row. Without reports the page says so in one line
    /// instead of showing an empty table with headers over nothing.
    fn reports_tab<'a>(&'a self) -> Vec<Element<'a, Msg>> {
        let mut col: Vec<Element<'a, Msg>> = Vec::new();
        if let Some(i) = self.report_open {
            if i < self.reports.len() {
                col = self.report_detail(i);
            }
        }
        if col.is_empty() {
            col.push(
                container(say_colored(&self.t("التقارير", "Reports"), 12.5, Color::from_rgb(0.70, 0.71, 0.73)))
                    .width(Length::Fill)
                    .align_x(self.align())
                    .into(),
            );
            // The frame carries one short line under the title: what the page holds.
            col.push(self.side(say_colored(
                &format!(
                    "{} {}",
                    self.reports.len(),
                    self.t("تقارير محفوظة", "saved reports")
                ),
                10.5,
                DIM,
            )));
            if self.reports.is_empty() {
                col.push(Space::new().height(14.0).into());
                col.push(
                    with_glint(
                        container(
                            container(say_colored(
                                &self.t(
                                    "لسه مفيش تقارير محفوظة. بعد ما المحادثة ترد، هتلاقي النتيجة هنا.",
                                    "No saved reports yet. A completed chat turn will appear here.",
                                ),
                                11.5,
                                DIM,
                            ))
                            .width(Length::Fill)
                            .align_x(Alignment::Center)
                            .padding([22, 16]),
                        )
                        .width(Length::Fill)
                        .style(card)
                        .into(),
                        14.0,
                    ),
                );
            } else {
                col.push(
                    container(say_colored(
                        &format!("{} {}", self.reports.len(), self.t("تقارير محفوظة", "saved reports")),
                        10.5,
                        DIM,
                    ))
                    .width(Length::Fill)
                    .align_x(self.align())
                    .into(),
                );
                col.push(Space::new().height(6.0).into());
                let mut rows: Vec<Element<'a, Msg>> = Vec::new();
                for i in 0..self.reports.len() {
                    if i > 0 {
                        rows.push(hairline(0.05));
                    }
                    rows.push(self.report_row(i));
                }
                col.push(
                    with_glint(
                        container(Column::with_children(rows).width(Length::Fill))
                            .width(Length::Fill)
                            .style(card)
                            .into(),
                        14.0,
                    ),
                );
            }
        }
        // The page is one column 900 wide, centred in the content box, which is
        // where the frame puts the card: its left edge is not the content box's.
        vec![container(
            container(Column::with_children(col).spacing(7).width(Length::Fill))
                .width(Length::Fixed(900.0)),
        )
        .width(Length::Fill)
        .center_x(Length::Fill)
        .into()]
    }

    /// النواة. The drawing is the page: the model's own name over it, when it was
    /// last read on the far side, the control that switches what the box shows,
    /// the legend under the drawing, and the log line at the end. Nothing else
    /// is drawn on it - the counts are the frame's, not a strip of our own.
    fn core_tab<'a>(&'a self) -> Vec<Element<'a, Msg>> {
        let mut items: Vec<Element<'a, Msg>> = Vec::new();
        let has_model = self.model.scene.is_some();

        // The model's name, and when it was last read.
        // The model's own name: the file it was read from, whichever way it
        // arrived. A loaded model is never called "no model".
        let from = std::env::var("PROTO_CORE_PATH")
            .ok()
            .filter(|p| !p.trim().is_empty())
            .or_else(|| std::env::var("PROTO_MODEL").ok());
        let name = match from {
            Some(p) => {
                let stem = std::path::Path::new(&p)
                    .file_stem()
                    .map(|x| x.to_string_lossy().to_string())
                    .unwrap_or_default();
                ltr(&stem)
            }
            None => self.t("مفيش ملف موديل مفتوح", "no model file open"),
        };
        // The stamp is UTC and says so: the shell has no timezone of its own,
        // and a local time it guessed would be wrong twice a year.
        let when = if self.core_synced.is_empty() {
            "—".to_string()
        } else {
            format!("{} UTC", stamp(&self.core_synced))
        };
        let head = row![
            // The two views the frame's centre has no room for: the record and the
            // history sit at the head's own end, and the centre keeps only 3D/2D.
            self.seg_icon(render2d::Glyph::Slides, Msg::CoreProfile, self.core_profile, 26.0),
            Space::new().width(4.0),
            self.seg_icon(
                render2d::Glyph::Clock,
                Msg::CoreClock,
                !self.core_profile && self.core_hist,
                26.0
            ),
            Space::new().width(10.0),
            say_colored(&self.t("آخر مزامنة", "last sync"), 10.5, DIM),
            Space::new().width(6.0),
            say_colored(&when, 10.5, Color::from_rgba(1.0, 1.0, 1.0, 0.62)),
            Space::new().width(Length::Fill),
            Column::with_children(vec![
                // The small label lives in the band now; this row is the name.
                say_colored(&name, 13.0, Color::WHITE).into(),
            ])
            .width(Length::Shrink)
            .align_x(self.align()),
        ]
        .width(Length::Fill)
        .align_y(Alignment::Start);
        items.push(head.into());

        // The control, centred over the box it switches.
        // The mode switch, and beside it in the plan the one control that opens
        // the extra layers. Small, labelled, and in the same place whether the
        // layers are showing or not: nothing moves when it is pressed.
        let mut controls: Vec<Element<'a, Msg>> = vec![self.core_switch()];
        if matches!(self.model.mode, model_view::Mode::Plan) {
            controls.push(Space::new().width(8.0).into());
            controls.push(self.details_button());
        }
        items.push(
            container(
                Row::with_children(controls)
                    .align_y(Alignment::Center)
                    .width(Length::Shrink),
            )
            .width(Length::Fill)
            .center_x(Length::Fill)
            .into(),
        );

        // The element a click landed on, under the drawing: the same panel in
        // both modes, built from the element's own fields.
        if let Some(id) = self.picked.clone() {
            // The record tab draws its own 300 panel beside the list (s2), so the
            // shell does not draw a second one above the body while it is up.
            if !self.core_profile {
                items.push(
                    container(self.details_panel(&id))
                        .width(Length::Fill)
                        .align_x(self.align())
                        .into(),
                );
            }
        }

        // The box: the drawing, the plan, or the history in the same place.
        if self.core_hist {
            items.push(self.core_history());
        } else if has_model {
            // The levels live in their own strip beside the drawing, never on it:
            // fixed while the plan zooms and pans under it, one row per level.
            let body: Element<'a, Msg> = if self.core_profile {
                self.core_profile_page()
            } else {
                self.core_body()
            };
            if self.model.levels.is_empty() {
                items.push(body);
            } else {
                items.push(
                    row![self.levels_bar(), body]
                        .width(Length::Fill)
                        .height(Length::Fill)
                        .align_y(Alignment::Start)
                        .spacing(10.0)
                        .into(),
                );
            }
        } else {
            let fill = match std::env::var("PROTO_STAGE_TEST") {
                Ok(v) if v == "1" => [1.0, 1.0, 1.0, 0.12],
                _ => [0.0, 0.0, 0.0, 0.0],
            };
            items.push(stage::view(fill));
            // With no model the page says why, in one line, under the empty box.
            let line = if self.core_busy {
                self.t("بقرأ النموذج من المحرك…", "Reading the model from the engine…")
            } else if let Some(e) = self.core_err.as_ref() {
                e.clone()
            } else if self.core_path.trim().is_empty() {
                self.t(
                    "مفيش رسمة تتعرض: الصفحة محتاجة مسار النموذج.",
                    "No drawing to show: the page needs the model's path.",
                )
            } else {
                self.t(
                    "المسار متسجل ومفيش قراءة لسه.",
                    "The path is set and nothing has been read yet.",
                )
            };
            items.push(
                container(say_colored(&line, 11.0, if self.core_err.is_some() { WARN } else { DIM }))
                    .width(Length::Fill)
                    .align_x(Alignment::Center)
                    .into(),
            );
        }

        // The legend, under the drawing.
        if has_model && !self.core_hist {
            if let Some(l) = self.core_legend() {
                items.push(l);
            }
        }
        items
    }

    /// The segmented control: one frame, fully rounded, three cells - 2D, 3D and
    /// the clock - with the indicator sliding between them. The order is the
    /// frame's, left to right, and it does not mirror with the language.
    /// The one control that opens the plan's extra layers. Labelled, small, and it
    /// says its own state, because the rule is that detail is hidden until asked
    /// for and a closed layer must not look like a missing one.
    fn details_button<'a>(&'a self) -> Element<'a, Msg> {
        let on = self.details_on;
        let label = if on {
            self.t("التفاصيل", "Details")
        } else {
            self.t("التفاصيل", "Details")
        };
        button(
            row![
                say_colored(
                    if on { "▾" } else { "▸" },
                    10.0,
                    Color::from_rgba(1.0, 1.0, 1.0, if on { 0.86 } else { 0.55 })
                ),
                Space::new().width(5),
                say_colored(
                    &label,
                    11.0,
                    Color::from_rgba(1.0, 1.0, 1.0, if on { 0.92 } else { 0.62 })
                ),
            ]
            .align_y(Alignment::Center),
        )
        .padding([5, 9])
        .style(if on { tab_pill } else { ghost_glass })
        .on_press(Msg::ToggleDetails)
        .into()
    }

    fn core_switch<'a>(&'a self) -> Element<'a, Msg> {
        // s5: 152 wide, 32 tall, radius 16, padding 3, gap 2. From the right the
        // order reads 2D · 3D · clock · record; the row runs left to right, so
        // the record sits first here.
        // One capsule, two halves, the chosen half filled - the frame's control.
        // It used to hold four: the record and the history now sit at the head's
        // end, so the middle reads as the frame's own 3D/2D switch.
        const H: f32 = 32.0;
        const SEG_H: f32 = 26.0;
        const SEG_W: f32 = 42.0;
        let on2 = !self.core_profile && !self.core_hist && self.model.mode == model_view::Mode::Plan;
        let on3 = !self.core_profile && !self.core_hist && !on2;
        let k = if on2 { 1.0 } else { 0.0 };
        let (ix, iw) = (3.0 + k * (SEG_W + 2.0), SEG_W);
        let indicator = row![
            Space::new().width(Length::Fixed(ix)),
            container(Space::new().width(Length::Fixed(iw)).height(Length::Fixed(SEG_H)))
                .style(|_t: &Theme| container::Style {
                    background: Some(Background::Color(over_white(0.14))),
                    border: Border { radius: 13.0.into(), ..Default::default() },
                    ..Default::default()
                }),
            Space::new().width(Length::Fill),
        ]
        .width(Length::Fill)
        .height(Length::Fill)
        .align_y(Alignment::Center);

        let labels = row![
            self.seg_text(
                "3D",
                Msg::Model(model_view::Msg::Mode(model_view::Mode::Three)),
                on3,
                SEG_W
            ),
            self.seg_text(
                "2D",
                Msg::Model(model_view::Msg::Mode(model_view::Mode::Plan)),
                on2,
                SEG_W
            ),
        ]
        .height(Length::Fill)
        .align_y(Alignment::Center)
        .spacing(2.0);
        container(Stack::with_children(vec![indicator.into(), labels.into()]))
            .width(Length::Fixed(3.0 * 2.0 + SEG_W * 2.0 + 2.0))
            .height(Length::Fixed(H))
            .padding(3)
            .style(|_t: &Theme| container::Style {
                background: Some(Background::Color(over_white(0.046))),
                border: Border { radius: (H / 2.0).into(), width: 1.0, color: over_white(0.06) },
                ..Default::default()
            })
            .into()
    }

    /// A text segment: 11px/500, full white when it is the page, 62% otherwise.
    fn seg_text<'a>(&'a self, label: &str, msg: Msg, on: bool, w: f32) -> Element<'a, Msg> {
        let ink = if on {
            Color::WHITE
        } else {
            Color::from_rgba(1.0, 1.0, 1.0, 0.62)
        };
        button(
            container(say_colored(label, 11.0, ink))
                .width(Length::Fill)
                .height(Length::Fill)
                .center_x(Length::Fill)
                .center_y(Length::Fill),
        )
        .padding(0)
        .width(Length::Fixed(w))
        .height(Length::Fixed(26.0))
        .style(|_t: &Theme, _s: button::Status| button::Style {
            background: None,
            ..Default::default()
        })
        .on_press(msg)
        .into()
    }

    /// An icon segment: the glyph at 14px, 1.25 stroke, same two inks.
    fn seg_icon<'a>(&'a self, glyph: render2d::Glyph, msg: Msg, on: bool, w: f32) -> Element<'a, Msg> {
        let ink = if on {
            Color::WHITE
        } else {
            Color::from_rgba(1.0, 1.0, 1.0, 0.62)
        };
        button(
            container(render2d::icon(glyph, ink))
                .width(Length::Fill)
                .height(Length::Fill)
                .center_x(Length::Fill)
                .center_y(Length::Fill),
        )
        .padding(0)
        .width(Length::Fixed(w))
        .height(Length::Fixed(26.0))
        .style(|_t: &Theme, _s: button::Status| button::Style {
            background: None,
            ..Default::default()
        })
        .on_press(msg)
        .into()
    }

    fn seg_cell<'a>(&'a self, label: &str, msg: Msg, on: bool) -> Element<'a, Msg> {
        button(
            container(say_colored(label, 10.5, if on { Color::WHITE } else { DIM }))
                .width(Length::Fill)
                .height(Length::Fill)
                .center_x(Length::Fill)
                .center_y(Length::Fill),
        )
        .padding(0)
        .width(Length::Fixed(47.0))
        .height(Length::Fixed(25.0))
        .style(|_t: &Theme, _s: button::Status| button::Style {
            background: None,
            ..Default::default()
        })
        .on_press(msg)
        .into()
    }


/// Where the moving segment sits, and how wide it is, for a fractional tab
/// position: 30 wide at each icon, 40 at each word, 2 between.
/// Point the moving segment at the page that is actually open. The tick loop
/// only runs while something is moving, so a click has to set the target itself.
fn seg_sync(&mut self) {
    let t = if self.core_profile {
        0.0
    } else if self.core_hist {
        1.0
    } else {
        match self.model.mode {
            model_view::Mode::Three => 2.0,
            model_view::Mode::Plan => 3.0,
        }
    };
    self.core_seg.go(t);
}

fn seg_geom(k: f32) -> (f32, f32) {
    const X: [f32; 4] = [0.0, 32.0, 64.0, 106.0];
    const W: [f32; 4] = [30.0, 30.0, 40.0, 40.0];
    let i = k.floor().clamp(0.0, 2.0) as usize;
    let t = (k - i as f32).clamp(0.0, 1.0);
    (X[i] + (X[i + 1] - X[i]) * t, W[i] + (W[i + 1] - W[i]) * t)
}

/// Point in polygon, even-odd: what the plan needs to answer a click.
fn point_in_poly(p: [f32; 2], poly: &[[f32; 2]]) -> bool {
    let mut inside = false;
    let n = poly.len();
    if n < 3 {
        return false;
    }
    let mut j = n - 1;
    for i in 0..n {
        let (xi, yi) = (poly[i][0], poly[i][1]);
        let (xj, yj) = (poly[j][0], poly[j][1]);
        if (yi > p[1]) != (yj > p[1]) && p[0] < (xj - xi) * (p[1] - yi) / (yj - yi) + xi {
            inside = !inside;
        }
        j = i;
    }
    inside
}

/// The Arabic name of a field. A key that is not in this list is shown as it is
/// written in the file - a new field never disappears from the panel.
fn field_ar(k: &str) -> &str {
    match k {
        "id" => "المعرّف",
        "level" => "المستوى",
        "start" => "البداية",
        "end" => "النهاية",
        "center" => "المركز",
        "width" => "العرض",
        "depth" => "العمق",
        "height" => "الارتفاع",
        "thickness" => "السماكة",
        "offset" => "الإزاحة",
        "sill" => "منسوب العتب",
        "host" => "المستضيف",
        "kind" => "النوع",
        "boundary" => "الحدود",
        "riser" => "القائمة",
        "tread" => "النائمة",
        "steps" => "عدد القوائم",
        "rise" => "الارتفاع الكلي",
        "direction" => "الاتجاه",
        "top_offset" => "إزاحة الأعلى",
        "to_level" => "المستوى اللي يوصل له",
        "top_elevation" => "منسوب الأعلى",
        "elevation" => "المنسوب",
        "name" => "الاسم",
        "number" => "الرقم",
        "elevation" => "المنسوب",
        "units" => "الوحدات",
        "schema" => "الصيغة",
        _ => k,
    }
}

fn field_val(v: &serde_json::Value) -> String {
    match v {
        serde_json::Value::Null => "مش معروف".to_string(),
        serde_json::Value::Number(n) => {
            let f = n.as_f64().unwrap_or(0.0);
            if (f - f.round()).abs() < 1e-6 {
                format!("{}", f.round() as i64)
            } else {
                format!("{:.1}", f)
            }
        }
        serde_json::Value::String(s) => s.clone(),
        serde_json::Value::Bool(b) => if *b { "أيوه" } else { "لأ" }.to_string(),
        serde_json::Value::Array(a) => {
            // A list of numbers is a point, and a comma-space inside it reads as a
            // broken decimal. Coordinates separate with a middle dot; anything else
            // stays a list of words.
            let nums = a.iter().all(|x| x.is_number());
            let sep = if nums { " · " } else { "، " };
            a.iter().map(Self::field_val).collect::<Vec<_>>().join(sep)
        }
        serde_json::Value::Object(o) => o
            .iter()
            .map(|(k, v)| format!("{}: {}", Self::field_ar(k), Self::field_val(v)))
            .collect::<Vec<_>>()
            .join(" · "),
    }
}

    /// The drawing itself, in whichever of the two the control is on. The
    /// engine's own view brings its own bar; the page places the body only.

    /// The details of the element a click landed on. Every row is a key the
    /// element itself carries - there is no per-type list here, and a field the
    /// file does not have is simply not shown; a field the file has as null says
    /// «مش معروف» rather than a guessed number.
    fn details_panel<'a>(&'a self, id: &str) -> Element<'a, Msg> {
        // The floor plate is derived, not stored: it has no record in the file, so
        // its panel says so and shows only what the derivation itself knows.
        if id == "slab" && !self.model.elements.iter().any(|e| e.id == id) {
            let w = self.model.plan_extents[0];
            let d = self.model.plan_extents[1];
            let rows: Vec<Element<'a, Msg>> = vec![
                row![
                    say_colored(&self.t("بلاطة", "Slab"), 13.0, Color::WHITE),
                    Space::new().width(8),
                    say_colored("Slab", 10.5, DIM),
                    Space::new().width(Length::Fill),
                    say_colored(&self.t("هندسة مشتقة", "derived"), 10.0, DIM),
                    Space::new().width(10),
                    button(say_colored("✕", 11.0, DIM))
                        .padding([2, 7])
                        .style(ghost_glass)
                        .on_press(Msg::ClearPick),
                ]
                .align_y(Alignment::Center)
                .into(),
                row![
                    say_colored(&self.t("من حدود الحيطان", "from the walls"), 10.5, DIM),
                    Space::new().width(Length::Fill),
                    say_colored(&format!("{:.0} × {:.0} mm", w, d), 11.0, Color::from_rgba(1.0, 1.0, 1.0, 0.86)),
                ]
                .align_y(Alignment::Center)
                .into(),
                row![
                    say_colored(&self.t("السماكة", "thickness"), 10.5, DIM),
                    Space::new().width(Length::Fill),
                    say_colored(&self.t("مش معروف", "unknown"), 11.0, Color::from_rgba(1.0, 1.0, 1.0, 0.6)),
                ]
                .align_y(Alignment::Center)
                .into(),
            ];
            return container(Column::with_children(rows).spacing(4).width(Length::Fill))
                .width(Length::Fill)
                .padding([10, 14])
                .style(card)
                .into();
        }
        let Some(el) = self.model.elements.iter().find(|e| e.id == id) else {
            return Space::new().height(0).into();
        };
        let mut rows: Vec<Element<'a, Msg>> = Vec::new();
        rows.push(
            row![
                say_colored(&el.kind_ar, 13.0, Color::WHITE),
                Space::new().width(8),
                say_colored(&el.kind_en, 10.5, DIM),
                Space::new().width(Length::Fill),
                say_colored(&el.id, 10.5, Color::from_rgba(1.0, 1.0, 1.0, 0.62)),
                Space::new().width(10),
                button(say_colored("✕", 11.0, DIM))
                    .padding([2, 7])
                    .style(ghost_glass)
                    .on_press(Msg::ClearPick),
            ]
            .align_y(Alignment::Center)
            .into(),
        );
        // The unit is said once, here, not on every row.
        let units = self
            .model
            .parsed
            .as_ref()
            .map(|m| m.units.clone())
            .unwrap_or_default();
        if !units.is_empty() {
            rows.push(
                row![
                    say_colored(&self.t("المقاسات", "sizes"), 10.0, DIM),
                    Space::new().width(6),
                    say_val(&units, 10.0, DIM),
                ]
                .align_y(Alignment::Center)
                .into(),
            );
        }
        let obj = el.data.as_object();
        if let Some(o) = obj {
            for (k, v) in o.iter() {
                if k == "id" || k == "source" {
                    continue;
                }
                rows.push(
                    row![
                        say_colored(Self::field_ar(k), 10.5, DIM),
                        Space::new().width(Length::Fill),
                        container(say_val(
                            &Self::field_val(v),
                            11.0,
                            Color::from_rgba(1.0, 1.0, 1.0, 0.86)
                        ))
                        .width(Length::Fixed(132.0))
                        .align_x(Alignment::End),
                    ]
                    .align_y(Alignment::Center)
                    .into(),
                );
            }
        }
        if rows.len() == 1 {
            rows.push(say_colored(&self.t("مفيش حقول غير المعرّف", "no fields but the id"), 10.5, DIM).into());
        }
        let panel: Element<'a, Msg> =
            container(Column::with_children(rows).spacing(4).width(Length::Fill))
                .width(Length::Fixed(340.0))
                .padding([10, 14])
                .style(card)
                .into();
        with_glint(panel, 16.0)
    }

    /// The level strip: beside the drawing's own bounds, so no level name is
    /// ever drawn over the plan. One row per level; a row filters the plan to it.
    fn levels_bar<'a>(&'a self) -> Element<'a, Msg> {
        // The s1 numbers: a 168 wide panel, 6 padding, 34 tall rows, radius 12,
        // rgba(22,21,24,.90), text 12 at 72% white. The row the plan is on takes
        // a 6% wash, full-white text and a 2px accent on its reading edge.
        let mut rows: Vec<Element<'a, Msg>> = Vec::new();
        for (i, (name, elev)) in self.model.levels.iter().enumerate() {
            let active = self
                .model
                .parsed
                .as_ref()
                .and_then(|m| m.levels.get(i).map(|l| l.id == self.model.plan_level))
                .unwrap_or(false);
            let on = !self.core_hidden.contains(&i);
            let ink = if active {
                Color::WHITE
            } else {
                Color::from_rgba(1.0, 1.0, 1.0, 0.72)
            };
            let mut lines: Vec<Element<'a, Msg>> = vec![say_colored(name, 12.0, ink).into()];
            if elev.abs() > 0.5 {
                lines.push(
                    say_colored(
                        &format!("{:.2} م", elev / 1000.0),
                        9.0,
                        Color::from_rgba(1.0, 1.0, 1.0, 0.49),
                    )
                    .into(),
                );
            }
            let accent: Element<'a, Msg> =
                container(Space::new().width(Length::Fixed(2.0)).height(Length::Fixed(18.0)))
                    .style(move |_t: &Theme| container::Style {
                        background: Some(Background::Color(if active {
                            hex(0x4F, 0x8E, 0xF7)
                        } else {
                            Color::TRANSPARENT
                        })),
                        border: Border { radius: 1.0.into(), ..Default::default() },
                        ..Default::default()
                    })
                    .into();
            rows.push(
                button(
                    // s1: the name on the reading side, the eye at the far edge,
                    // and the 2px accent on the edge itself when this is the level.
                    row![
                        Column::with_children(lines)
                            .width(Length::Shrink)
                            .spacing(1.0),
                        Space::new().width(Length::Fill),
                        Self::eye_glyph(i, on, active),
                        Space::new().width(6.0),
                        accent,
                    ]
                    .height(Length::Fixed(34.0))
                    .align_y(Alignment::Center),
                )
                .on_press(Msg::CoreLevel(i))
                .width(Length::Fill)
                .padding([0, 8])
                .style(move |t: &Theme, s| level_row(t, s, active))
                .into(),
            );
        }
        let mut inner: Vec<Element<'a, Msg>> = vec![container(
            Space::new().width(Length::Fill).height(Length::Fixed(2.0)),
        )
        .style(|_t: &Theme| container::Style {
            background: Some(Background::Color(over_white(0.08))),
            border: Border { radius: 2.0.into(), ..Default::default() },
            ..Default::default()
        })
        .into()];
        inner.push(Column::with_children(rows).width(Length::Fill).spacing(2.0).into());
        container(Column::with_children(inner).width(Length::Fill).spacing(4.0))
            .width(Length::Fixed(168.0))
            .height(Length::Shrink)
            .padding(6)
            .style(|_t: &Theme| container::Style {
                background: Some(Background::Color(Color::from_rgba(0.094, 0.094, 0.094, 0.78))),
                border: Border {
                    radius: 12.0.into(),
                    width: 1.0,
                    color: over_white(0.06),
                },
                ..Default::default()
            })
            .into()
    }

    /// The record tab: every element the model carries, by level, each with its
    /// number, its kind's colour and its type. A row opens that element's own
    /// fields in the same panel a plan click uses.
    fn core_profile_page<'a>(&'a self) -> Element<'a, Msg> {
        let Some(m) = self.model.parsed.as_ref() else {
            return Space::new().width(Length::Fill).height(Length::Fill).into();
        };
        let mut rows: Vec<Element<'a, Msg>> = Vec::new();
        let mut n = 0usize;
        for (li, (lname, elev)) in self.model.levels.iter().enumerate() {
            let lid = m.levels.get(li).map(|l| l.id.clone()).unwrap_or_default();
            let here: Vec<&geom::ElementRec> =
                m.elements.iter().filter(|e| e.level == lid).collect();
            rows.push(
                container(
                    row![
                        say_colored(lname, 11.0, Color::from_rgba(1.0, 1.0, 1.0, 0.55)),
                        Space::new().width(8.0),
                        say_colored(
                            &format!("{:.2} م", elev / 1000.0),
                            10.0,
                            Color::from_rgba(1.0, 1.0, 1.0, 0.40)
                        ),
                        Space::new().width(Length::Fill),
                        container(say_val(
                            &format!("{}", here.len()),
                            10.0,
                            Color::from_rgba(1.0, 1.0, 1.0, 0.40)
                        ))
                        .width(Length::Fixed(24.0))
                        .align_x(Alignment::End),
                    ]
                    .align_y(Alignment::Center),
                )
                .width(Length::Fill)
                .height(Length::Fixed(32.0))
                .padding([0, 10])
                .into(),
            );
            for el in here {
                n += 1;
                let tint = kind_tint(&el.kind_en);
                let ink = Color::from_rgba(1.0, 1.0, 1.0, 0.72);
                rows.push(
                    button(
                        row![
                            container(say_val(&format!("{}", n), 10.0, ink))
                                .width(Length::Fixed(20.0))
                                .height(Length::Fixed(20.0))
                                .center_x(Length::Fixed(20.0))
                                .center_y(Length::Fixed(20.0))
                                .style(|_t: &Theme| container::Style {
                                    border: Border {
                                        radius: 10.0.into(),
                                        width: 1.0,
                                        color: over_white(0.22)
                                    },
                                    ..Default::default()
                                }),
                            Space::new().width(8.0),
                            container(Space::new().width(Length::Fixed(8.0)).height(Length::Fixed(8.0)))
                                .style(move |_t: &Theme| container::Style {
                                    background: Some(Background::Color(tint)),
                                    border: Border { radius: 4.0.into(), ..Default::default() },
                                    ..Default::default()
                                }),
                            Space::new().width(8.0),
                            say_colored(&el.id, 12.0, ink),
                            Space::new().width(8.0),
                            say_colored(
                                &el.kind_ar,
                                11.0,
                                Color::from_rgba(1.0, 1.0, 1.0, 0.49)
                            ),
                            Space::new().width(Length::Fill),
                        ]
                        .width(Length::Fill)
                        .align_y(Alignment::Center),
                    )
                    .on_press(Msg::PickId(el.id.clone()))
                    .width(Length::Fill)
                    .height(Length::Fixed(40.0))
                    .padding([0, 10])
                    .style(level_row_pick)
                    .into(),
                );
            }
        }
        if rows.is_empty() {
            rows.push(
                container(say_colored(
                    &self.t("النموذج مفيهوش عناصر.", "the model carries no elements."),
                    11.0,
                    Color::from_rgba(1.0, 1.0, 1.0, 0.49),
                ))
                .padding(16)
                .into(),
            );
        }
        // s2: the list is a 288 wide column on the reading edge, and the element's
        // own panel sits 300 wide beside it, 12 apart.
        let panel: Element<'a, Msg> = container(
            scrollable(Column::with_children(rows).width(Length::Fill).spacing(2.0))
                .style(scroll_soft)
                .height(Length::Fill),
        )
        .width(Length::Fixed(288.0))
        .height(Length::Fill)
        .padding(8)
        .style(|_t: &Theme| container::Style {
            background: Some(Background::Color(Color::from_rgba(0.094, 0.094, 0.094, 0.78))),
            border: Border { radius: 12.0.into(), width: 1.0, color: over_white(0.06) },
            ..Default::default()
        })
        .into();
        let mut side: Vec<Element<'a, Msg>> = Vec::new();
        if let Some(id) = self.picked.clone() {
            side.push(
                container(self.details_panel(&id))
                    .width(Length::Fixed(300.0))
                    .into(),
            );
            side.push(Space::new().width(12.0).into());
        }
        side.push(
            container(with_glint(panel, 14.0))
                .width(Length::Fixed(288.0))
                .height(Length::Fill)
                .into(),
        );
        container(row(side).height(Length::Fill).align_y(Alignment::Start))
            .width(Length::Fill)
            .height(Length::Fill)
            .align_x(self.align())
            .into()
    }

    fn core_body<'a>(&'a self) -> Element<'a, Msg> {
        let Some(scene) = self.model.scene.clone() else {
            return Space::new().width(Length::Fill).height(Length::Fill).into();
        };
        match self.model.mode {
            model_view::Mode::Three => {
                let view = iced::widget::shader::Shader::new(render3d::View {
                solid: self.core_solid,
                scene,
                camera: self.model.camera.clone(),
                generation: self.model.generation,
                hidden: self.core_hidden.clone(),
                elevs: self.model.levels.iter().map(|(_, e)| *e).collect(),
                sel: if self.core_sel == usize::MAX {
                    self.model.levels.len().saturating_sub(1)
                } else {
                    self.core_sel.min(self.model.levels.len().saturating_sub(1))
                },
            })
            .width(Length::Fill)
            .height(Length::Fill);
            // The switch sits in the drawing's own corner, not in the rail and not
            // in the chrome: one small control that says which state it is in.
            let label = if self.core_solid {
                self.t("سوليد", "solid")
            } else {
                self.t("حواف", "edges")
            };
            let glyph = if self.core_solid { "▣" } else { "▢" };
            let toggle = button(
                row![
                    say_colored(glyph, 12.0, Color::WHITE),
                    Space::new().width(6),
                    say_colored(&label, 10.0, Color::from_rgba(1.0, 1.0, 1.0, 0.72)),
                ]
                .align_y(Alignment::Center),
            )
            .padding([4, 9])
            .style(ghost_glass)
            .on_press(Msg::CoreSolid);
            let corner: Element<'a, Msg> = container(toggle)
                .width(Length::Fill)
                .height(Length::Fill)
                .align_x(self.align())
                // Amr put it at the top, under the model's name.
                .align_y(iced::alignment::Vertical::Top)
                .padding(12)
                .into();
            iced::widget::Stack::new()
                .push(view)
                .push(corner)
                .into()
            }
            model_view::Mode::Plan => render2d::canvas_widget(render2d::Plan {
                shapes: self.model.plan.clone(),
                center: self.model.plan_center,
                span: self.model.plan_span,
                extents: self.model.plan_extents,
                zoom: self.model.plan_zoom,
                pan: [0.0, 0.0],
                hover: self.plan_hover,
                details: self.detail_tween.v(),
            })
            .into(),
        }
    }

    /// The legend under the drawing: who changed what, one entry per model. It
    /// is drawn from the answers the arena recorded, and it is left out when
    /// there are none rather than filled with a guess.
    /// The eye beside a level: a ring with a pupil, the frame's icon, and the
    /// control that switches that level's geometry off.
    fn eye_glyph<'a>(index: usize, on: bool, active: bool) -> Element<'a, Msg> {
        button(Self::eye_visual(on, active))
            .on_press(Msg::CoreEye(index))
            .padding(2)
            .style(|_t: &Theme, _s| button::Style {
                background: None,
                text_color: Color::WHITE,
                ..Default::default()
            })
            .into()
    }

    fn eye_visual<'a>(on: bool, active: bool) -> Element<'a, Msg> {
        // 45% at rest, full on the level the plan is on; off is dimmer still.
        let ink = if !on {
            Color::from_rgba(1.0, 1.0, 1.0, 0.22)
        } else if active {
            Color::WHITE
        } else {
            Color::from_rgba(1.0, 1.0, 1.0, 0.45)
        };
        let ring = container(Space::new().width(Length::Fixed(13.0)).height(Length::Fixed(13.0)))
            .style(move |_t: &Theme| container::Style {
                border: Border { radius: 7.0.into(), width: 1.25, color: ink },
                ..Default::default()
            });
        let pupil = container(Space::new().width(Length::Fixed(3.0)).height(Length::Fixed(3.0)))
            .style(move |_t: &Theme| container::Style {
                background: Some(Background::Color(ink)),
                border: Border { radius: 2.0.into(), ..Default::default() },
                ..Default::default()
            });
        container(Stack::with_children(vec![ring.into(), pupil.into()]))
            .width(Length::Fixed(13.0))
            .height(Length::Fixed(8.0))
            .align_x(Alignment::Center)
            .align_y(iced::alignment::Vertical::Center)
            .into()
    }

    fn core_legend<'a>(&'a self) -> Option<Element<'a, Msg>> {
        let mut bits: Vec<Element<'a, Msg>> = Vec::new();
        for (k, ev) in self.core_events.iter().take(3).enumerate() {
            let who = ev.get("model").and_then(|x| x.as_str()).unwrap_or("");
            let what = ev.get("title").and_then(|x| x.as_str()).unwrap_or("");
            if who.is_empty() {
                continue;
            }
            let colour = match k % 4 {
                0 => Color::from_rgb(0.886, 0.435, 0.216),
                1 => Color::from_rgb(0.545, 0.361, 0.965),
                2 => Color::from_rgb(0.231, 0.510, 0.965),
                _ => Color::from_rgb(0.960, 0.620, 0.043),
            };
            if k > 0 {
                bits.push(Space::new().width(14.0).into());
            }
            bits.push(say_colored(who, 10.0, Color::from_rgba(1.0, 1.0, 1.0, 0.62)).into());
            bits.push(Space::new().width(5.0).into());
            bits.push(
                container(Space::new().width(5.0).height(5.0)).style(move |_t: &Theme| {
                    container::Style {
                        background: Some(Background::Color(colour)),
                        border: Border { radius: 3.0.into(), ..Default::default() },
                        ..Default::default()
                    }
                })
                .into(),
            );
            if !what.is_empty() {
                bits.push(Space::new().width(8.0).into());
                bits.push(say_colored(what, 10.0, DIM).into());
            }
        }
        if bits.is_empty() {
            return None;
        }
        Some(
            container(Row::with_children(bits).align_y(Alignment::Center))
                .width(Length::Fill)
                .center_x(Length::Fill)
                .into(),
        )
    }

    /// The clock's box: the model's own history, newest first, in the place the
    /// drawing was. Every line carries a copy control.
    fn core_history<'a>(&'a self) -> Element<'a, Msg> {
        let mut rows: Vec<Element<'a, Msg>> = Vec::new();
        for ev in self.core_events.iter() {
            let title = ev.get("title").and_then(|x| x.as_str()).unwrap_or("");
            let at = ev.get("at").and_then(|x| x.as_str()).unwrap_or("");
            let by = ev.get("model").and_then(|x| x.as_str()).unwrap_or("");
            rows.push(
                row![
                    button(say_colored("⧉", 11.0, DIM))
                        .padding([3, 7])
                        .style(ghost_glass)
                        .on_press(Msg::CopyLine(title.to_string())),
                    Space::new().width(10.0),
                    Column::with_children(vec![
                        container(say_colored(title, 12.0, Color::WHITE))
                            .width(Length::Fill)
                            .align_x(self.align())
                            .into(),
                        Space::new().height(2.0).into(),
                        container(say_colored(
                            &format!(
                                "{}{}",
                                stamp(at),
                                if by.is_empty() { String::new() } else { format!(" · {}", by) }
                            ),
                            10.0,
                            DIM,
                        ))
                        .width(Length::Fill)
                        .align_x(self.align())
                        .into(),
                    ])
                    .width(Length::Fill)
                    .align_x(self.align()),
                ]
                .width(Length::Fill)
                .align_y(Alignment::Center)
                .padding([9, 6])
                .into(),
            );
            rows.push(hairline(0.05));
        }
        if rows.is_empty() {
            rows.push(
                container(say_colored(
                    &self.t("مفيش أحداث على النموذج لسه.", "No events on this model yet."),
                    11.5,
                    DIM,
                ))
                .width(Length::Fill)
                .center_x(Length::Fill)
                .padding([20, 0])
                .into(),
            );
        }
        Column::with_children(rows).width(Length::Fill).into()
    }

    fn workspace_tab<'a>(&'a self) -> Vec<Element<'a, Msg>> {
        let mut items: Vec<Element<'a, Msg>> = Vec::new();


        // Transcript.
        let mut lines: Vec<Element<'a, Msg>> = Vec::new();
        for (i, b) in self.msgs.iter().enumerate() {
            lines.push(self.bubble(b, i));
        }
        // Empty state: with no messages the surface says what it is for, once,
        // quietly, instead of being a blank rectangle.
        // Centred in the surface, not pinned under the band: this is the first thing
        // anyone sees when the app opens.
        let empty = self.msgs.is_empty();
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
            lines.push(self.side(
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
        let lines_col = Column::with_children(lines)
            .spacing(7)
            .width(Length::Fill)
            .align_x(self.align());
        // The transcript is not a card: one surface, edge to edge, from the band to the
        // toolbar, with the 640 wide reading column centred inside it.
        let transcript_body: Element<'a, Msg> = if empty {
            // One line, as Amr has it. No invented welcome and no invented shortcuts.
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
                    .width(Length::Fixed(900.0))
                    .height(Length::Fill)
                    .align_x(Alignment::Center),
            )
                .width(Length::Fill)
                .height(Length::Fill)
                .align_x(Alignment::Center)
                // Room above the first line: a message glued to the band reads
                // as if the window cut it off.
                .padding([18, 10])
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
        let composer_field = text_input(&self.t("اكتب رسالة…", "Write a message…"), &self.chatbox)
        .on_input(Msg::Chat)
        .on_submit(Msg::Send)
        // Arabic field: the placeholder, the text and the cursor all start at the
        // right edge, next to the controls, as every RTL input does.
        .align_x(iced::alignment::Horizontal::Right)
        // The composer's field from the tokens: fill .05, ring .08, and no accent
        // on focus - the surface says where the cursor is, not a colour.
        // The bar itself is the frame now: the field draws no border of its own,
        // so the microphone and the plus sit inside the same rectangle instead of
        // reading as two circles outside it.
        .style(move |_t: &Theme, _st: text_input::Status| text_input::Style {
            background: Background::Color(Color::TRANSPARENT),
            border: Border {
                radius: 0.0.into(),
                width: 0.0,
                color: Color::TRANSPARENT,
            },
            icon: Color::from_rgba(1.0, 1.0, 1.0, 0.40),
            placeholder: Color::from_rgba(1.0, 1.0, 1.0, 0.34),
            value: Color::from_rgba(1.0, 1.0, 1.0, 0.95),
            selection: Color::from_rgba(1.0, 1.0, 1.0, 0.16),
        })
        .width(Length::Fill);
        // No send button and no words: Enter sends, and the microphone takes the
        // place the send control used to hold.
        let _ = (lift_k, press_k);
        let mic_face: Element<'a, Msg> = if self.mic_on {
            let secs = self.mic_started.map(|t| t.elapsed().as_secs()).unwrap_or(0);
            say_colored(&format!("● {}:{:02}", secs / 60, secs % 60), 12.0, WARN).into()
        } else {
            rail::glyph(rail::Icon::Mic, Color::from_rgba(1.0, 1.0, 1.0, 0.92), 16.0)
        };
        let mic = button(mic_face).padding([4, 4]).style(flat_icon);
        let mic = if self.voice_busy { mic } else { mic.on_press(Msg::MicToggle) };
        // One composer, one box: the field, the send and the plus live inside the
        // same border, so it cannot read as two message boxes.
        // The composer from the tokens: 640 x 56, radius 20, padding 15 vertical
        // and 18 horizontal, centred on the message measure at x 842 and 24 above
        // the card's inner bottom edge. One line grows upward as the text wraps.
        // One frame only. The bar's own container used to draw a second rounded
        // rectangle around the field; the field's own border is the one frame the
        // composer keeps, and nothing is put in the outer one's place.
        // The bar sits in the middle of the content column, not against its edge:
        // 510 wide, centred, with the window's own measure either side of it.
        let bar = container(
            row![
                iced::widget::mouse_area(composer_field)
                    .on_press(Msg::FieldFocus(true))
                    .on_release(Msg::FieldFocus(false)),
                Space::new().width(12),
                // Inside the capsule: the microphone, the plus, and the key that
                // sends. One bar, one border; nothing sits outside it.
                // The microphone is the only control inside the capsule. The plus
                // is outside it, and no key legend is drawn: Enter sends, and a
                // word for the key was one more thing in the field's way.
                mic,
            ]
            .align_y(Alignment::Center)
            .width(Length::Fill),
        )
        .width(Length::Fixed(510.0))
        .height(48.0)
        .align_y(Alignment::Center)
        .padding(iced::Padding { top: 0.0, right: 14.0, bottom: 0.0, left: 14.0 })
        .style(|_t: &Theme| container::Style {
            background: Some(Background::Color(over_white(0.05))),
            // A capsule: the radius is half the height, so both ends are half
            // circles, and the border stays a hairline.
            border: Border {
                radius: 24.0.into(),
                width: 1.0,
                color: Color::from_rgba(1.0, 1.0, 1.0, 0.07),
            },
            ..Default::default()
        });
        // The plus lives outside the capsule, on its right, 12 away from its edge
        // and centred on it. The 36 on the left is 12 + the plus's own 24, so the
        // capsule keeps its centre at the middle of the content column.
        let plus = button(rail::glyph(rail::Icon::Plus, Color::from_rgba(1.0, 1.0, 1.0, 0.9), 16.0))
            .padding([6, 6])
            .style(flat_icon)
            .on_press(Msg::PickerOpen);
        items.push(
            container(
                row![
                    Space::new().width(Length::Fill),
                    plus,
                    Space::new().width(12),
                    bar,
                    Space::new().width(Length::Fill),
                ]
                .align_y(Alignment::Center)
                .width(Length::Fill),
            )
            .width(Length::Fill)
            .padding(iced::Padding { top: 0.0, right: 0.0, bottom: 24.0, left: 0.0 })
            .into(),
        );
        items
    }

    fn keys_tab_live<'a>(&'a self) -> Vec<Element<'a, Msg>> {
        // The Keys page as the picture has it: a toolbar row with the counter, then one
        // card holding every provider, filling the column.
        let mut rows: Vec<Element<'a, Msg>> = Vec::new();
        if LEGACY_CLEANUP_ERROR.get().is_some() {
            let problem = self.t(
                "ملف المفاتيح القديم ما اتمسحش، فالمفتاح لسه على الجهاز. المسار في السجل. اقفل البرنامج، امسح الملف، وافتحه تاني.",
                "The old key file could not be removed, so the key is still on this machine. The path is in Logs. Close the app, delete that file, then reopen.",
            ).to_string();
            rows.push(self.side(say_colored(&problem, 11.0, WARN)));
        }
        // The not-saved state speaks once, under the key row where the action is.
        // Saying it again at the top of the panel is the same sentence twice.
        if (self.pending_save.is_some() || !self.keyline.is_empty()) && !self.save_waiting {
            rows.push(self.side(say_colored(&self.keyline, 11.0, if self.save_waiting { WARN } else { DIM })));
        }
        let stored = self.providers.iter().filter(|p| p.has_key).count();

        // One add control, at the far end of the toolbar. It opens the providers
        // that hold no key yet, so it is never a button that does nothing.
        // The page head is set in the reading direction: the Arabic title at the
        // right edge, the page's actions at the left, as every frame has it.
        // f_keys2 sets this page's own head word: the rail says المفاتيح and the
        // page's content head says المزوّدون (providers), at 13.5 and at y=68.
        let title_el = say_colored(&self.t("المزوّدون", "Providers"), 13.5, Color::WHITE);
        // No denominator: the shell cannot explain the total, so it does not print one.
        let count_el = say_colored(
            &if self.rtl() {
                format!("{} مفتاح مضاف", stored)
            } else {
                format!("{} keys added", stored)
            },
            11.5,
            Color::from_rgba(G_MUTED_FG, G_MUTED_FG, G_MUTED_FG, 0.9),
        );
        let add_el = button(
            row![
                say_colored(if self.add_open { "×" } else { "+" }, 14.0, Color::WHITE),
                Space::new().width(7),
                say_colored(&self.t("أضف مفتاح", "add a key"), 12.0, Color::WHITE),
            ]
            .align_y(Alignment::Center),
        )
        .padding([5, 14])
        .style(if self.add_open { tab_pill } else { ghost_glass })
        .on_press(Msg::AddToggle);
        // The count the frame carries beside the add control: how many keys are
        // stored over how many providers the page lists. Both numbers are counted
        // here from the list itself; neither is written by hand.
        let total_providers = if self.providers.is_empty() {
            key_rows().len()
        } else {
            self.providers.len()
        };
        let counter_chip: Element<'a, Msg> = container(say_colored(
            &format!("{} / {}", stored, total_providers),
            11.0,
            Color::from_rgba(G_MUTED_FG, G_MUTED_FG, G_MUTED_FG, 0.95),
        ))
        .padding([4, 10])
        .style(|_t: &Theme| container::Style {
            background: Some(Background::Color(over_white(0.05))),
            border: Border {
                radius: 8.0.into(),
                width: 1.0,
                color: over_white(0.09),
            },
            ..Default::default()
        })
        .into();
        let head: Element<'a, Msg> = if self.align() == Alignment::End {
            row![
                add_el,
                Space::new().width(8),
                counter_chip,
                Space::new().width(Length::Fill),
                title_el
            ]
            .align_y(Alignment::Start)
            .into()
        } else {
            row![
                title_el,
                Space::new().width(Length::Fill),
                counter_chip,
                Space::new().width(8),
                add_el
            ]
            .align_y(Alignment::Start)
            .into()
        };
        // The head first, then the field under it: the frame's order, and the
        // field belongs to the control above it, not to the list.
        rows.push(self.side(head));
        // The filter: 147 rows are a list, not a surface. The field narrows by
        // name and the strip below narrows by state; both are above the list.
        let q = self.keys_q.trim().to_lowercase();
        rows.push(self.side(
            row![
                iced::widget::mouse_area(container(
                    text_input(&self.t("ابحث عن مزوّد", "find a provider"), &self.keys_q)
                        .on_input(Msg::KeysQuery)
                        .size(12.0)
                        .padding([5, 9])
                        .style(|_t: &Theme, _st| text_input::Style {
                            background: Background::Color(over_white(0.06)),
                            border: Border {
                                radius: 9.0.into(),
                                width: 1.0,
                                color: over_white(0.07),
                            },
                            icon: Color::from_rgba(1.0, 1.0, 1.0, 0.40),
                            placeholder: Color::from_rgba(1.0, 1.0, 1.0, 0.40),
                            value: Color::from_rgba(1.0, 1.0, 1.0, 0.86),
                            selection: Color::from_rgba(0.65, 0.55, 0.98, 0.30),
                        }),
                )
                .width(Length::Fixed(400.0)))
                .on_press(Msg::KeysQOpen(true)),
                Space::new().width(Length::Fill),
                say_colored(
                    &if q.is_empty() {
                        String::new()
                    } else {
                        format!("{} {}", self.t("نتيجة", "matches"), ltr(&"…"))
                    },
                    10.5,
                    DIM,
                ),
            ]
            .align_y(Alignment::Center),
        ));
        // The panel of matches: it opens on a press in the field and closes on a
        // press anywhere else. Picking a name fills the field and closes it.
        if self.keys_q_open {
            // The field's panel, as his frame has it: grouped by how the provider
            // is reached, each row the name with its own domain under it, the
            // provider's letter at the row's end, and a tick where a key is stored.
            let mut hits: Vec<Element<'a, Msg>> = Vec::new();
            let mut last_g: Option<u8> = None;
            let mut shown = 0usize;
            // Grouped, not interleaved: the same rule the list uses, so the panel
            // reads as three blocks instead of a stripe.
            let mut matches: Vec<&KeyRow> = key_rows()
                .iter()
                .filter(|r| q.is_empty() || r.provider.to_lowercase().contains(&q))
                .collect();
            matches.sort_by_key(|r| (group_of(r), r.provider.to_lowercase()));
            for r in matches {
                if shown >= 14 {
                    break;
                }
                shown += 1;
                let g = group_of(r);
                if last_g != Some(g) {
                    last_g = Some(g);
                    let name = match g {
                        0 => self.t("مباشر", "direct"),
                        2 => self.t("على الجهاز", "on this machine"),
                        _ => self.t("وسيط", "through a broker"),
                    };
                    hits.push(
                        container(say_colored(&name, 10.5, Color::from_rgba(1.0, 1.0, 1.0, 0.42)))
                            .width(Length::Fill)
                            .padding(iced::Padding {
                                top: 10.0,
                                right: 10.0,
                                bottom: 6.0,
                                left: 10.0,
                            })
                            .align_x(self.align())
                            .into(),
                    );
                }
                let known = self.providers.iter().find(|p| {
                    same_provider(&p.id, &r.provider) || same_provider(&p.name, &r.provider)
                });
                let has_key = known.map(|p| p.has_key).unwrap_or(false);
                let initial: String = r.provider.chars().take(1).collect();
                let tile: Element<'a, Msg> = container(say_colored(&initial, 10.0, Color::WHITE))
                    .width(Length::Fixed(20.0))
                    .height(Length::Fixed(20.0))
                    .align_x(Alignment::Center)
                    .align_y(Alignment::Center)
                    .style(|_t: &Theme| container::Style {
                        background: Some(Background::Color(over_white(0.10))),
                        border: Border { radius: 10.0.into(), ..Default::default() },
                        ..Default::default()
                    })
                    .into();
                let domain = logo_host(&r.key_page_url)
                    .or_else(|| logo_host(&r.base_url))
                    .unwrap_or_default();
                let body: Element<'a, Msg> = Column::with_children(vec![
                    say_colored(&r.provider, 11.5, Color::WHITE).into(),
                    say_colored(
                        &ltr(&domain),
                        9.5,
                        Color::from_rgba(G_MUTED_FG, G_MUTED_FG, G_MUTED_FG, 0.75),
                    )
                    .into(),
                ])
                .spacing(1)
                .align_x(self.align())
                .into();
                let check: Element<'a, Msg> = if has_key {
                    say_colored("\u{2713}", 11.0, MEAN_OK).into()
                } else {
                    Space::new().width(10).into()
                };
                let name = r.provider.clone();
                // The same reading order as the list below it: the letter at the
                // row's far end, the name and its domain beside it, the tick at the
                // other end. Flat rows, a hairline between them, no cards.
                let line: Element<'a, Msg> = if self.align() == Alignment::End {
                    row![check, Space::new().width(Length::Fill), body, Space::new().width(8), tile]
                        .align_y(Alignment::Center)
                        .into()
                } else {
                    row![tile, Space::new().width(8), body, Space::new().width(Length::Fill), check]
                        .align_y(Alignment::Center)
                        .into()
                };
                hits.push(
                    button(line)
                        .width(Length::Fill)
                        .padding([6, 10])
                        .style(bare)
                        .on_press(Msg::KeysPick(name))
                        .into(),
                );
                hits.push(hairline(0.06));
            }
            if hits.is_empty() {
                hits.push(
                    say_colored(
                        &self.t("\u{645}\u{641}\u{64a}\u{634} \u{645}\u{632}\u{648}\u{651}\u{62f} \u{628}\u{627}\u{644}\u{627}\u{633}\u{645} \u{62f}\u{647}", "no provider by that name"),
                        11.0,
                        DIM,
                    )
                    .into(),
                );
            }
            // The panel sits under the field that opened it, in the same column.
            let panel: Element<'a, Msg> = container(
                    Column::with_children(hits)
                        .spacing(2)
                        .width(Length::Fill)
                        .align_x(self.align()),
                )
                .width(Length::Fixed(400.0))
                .padding(6)
                .style(card_soft)
                .into();
            // Under the field, at the field's own end of the line: the panel
            // belongs to that column, not to the page's far edge.
            rows.push(
                row![panel, Space::new().width(Length::Fill)]
                    .align_y(Alignment::Start)
                    .into(),
            );
        }
        // The status strip, which is also the filter. Every count comes from the
        // same eligibility function the rows use, so a number cannot disagree with
        // the rows it filters.
        let mut n_ready = 0usize;
        let mut n_attention = 0usize;
        let mut n_unchecked = 0usize;
        for r in key_rows() {
            let known = self
                .providers
                .iter()
                .find(|p| same_provider(&p.id, &r.provider) || same_provider(&p.name, &r.provider));
            let has_key = known.map(|p| p.has_key).unwrap_or(false);
            let ks = elig::KeyState::parse(known.map(|p| p.key_state.as_str()).unwrap_or(""), has_key);
            let callable = !r.base_url.trim().is_empty()
                && r.protocol != "other"
                && known.map(|p| p.callable).unwrap_or(true);
            match elig::can_serve(
                ks,
                has_key,
                callable,
                known.map(|p| p.cooldown_until_ms).unwrap_or(0),
                now_ms(),
            ) {
                Ok(()) if ks == elig::KeyState::Healthy => n_ready += 1,
                Err(elig::Refusal::Invalid) | Err(elig::Refusal::Cooling) => n_attention += 1,
                _ => n_unchecked += 1,
            }
        }
        let counts = [
            (0usize, self.t("الكل", "all"), key_rows().len()),
            (1, self.t("جاهز", "ready"), n_ready),
            (2, self.t("محتاج نظر", "needs attention"), n_attention),
            (3, self.t("مش متحقق", "not checked"), n_unchecked),
        ];
        // The four chips and the status sentence are gone. The design's head is one
        // pill and one counter; a count that the list already shows, and a warning
        // that is always present, are furniture nobody reads.
        let _ = &counts;

        // When nothing can serve, the screen says so and says why, rather than
        // showing a list of rows that all refuse for different reasons.
        // The standing warning line is gone too. A sentence that is always on the
        // screen is a sentence nobody reads; the rows already say which keys answer.
        let _ = (n_ready, n_attention, n_unchecked);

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
                // The picker asks the same function the row will ask, on the
                // hypothetical that a key is added: it is the only thing that decides
                // whether the row it becomes could be called.
                let pick_verdict = elig::answer(
                    elig::KeyState::parse("", true),
                    true,
                    callable,
                    0,
                    now_ms(),
                    &r.provider,
                    &r.provider,
                    "",
                );
                let (mark, bg, col) = match pick_verdict {
                    elig::Answer::Serve => ("+", with_alpha(MEAN_OK, 0.22), MEAN_OK),
                    elig::Answer::Cooling(_) => ("!", with_alpha(MEAN_BLOCKED, 0.22), MEAN_BLOCKED),
                    elig::Answer::Refuse(_) => ("–", with_alpha(MEAN_BLOCKED, 0.16), MEAN_BLOCKED),
                };
                // The frame's picker row: the tick at the far left, the name
                // centred with the provider's domain on a second line under it, and
                // the coloured mark at the far right.
                let tick: Element<'a, Msg> = container(
                    say_colored(
                        if callable { "✓" } else { "" },
                        11.0,
                        if callable { MEAN_OK } else { DIM },
                    ),
                )
                .width(Length::Fixed(18.0))
                .align_x(Alignment::Center)
                .into();
                let domain = host_of(&r.base_url);
                let mid: Element<'a, Msg> = container(
                    Column::with_children(vec![
                        say_colored(&r.provider, 11.5, Color::WHITE).into(),
                        say_colored(&domain, 9.5, Color::from_rgba(G_MUTED_FG, G_MUTED_FG, G_MUTED_FG, 0.85)).into(),
                    ])
                    .spacing(1)
                    .width(Length::Fill)
                    .align_x(Alignment::Center),
                )
                .width(Length::Fill)
                .align_x(Alignment::Center)
                .into();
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
                picks.push(
                    button(
                        Row::with_children(vec![
                            tick,
                            mid,
                            Space::new().width(8).into(),
                            tile.into(),
                        ])
                        .align_y(Alignment::Center)
                        .width(Length::Fill),
                    )
                    .width(Length::Fill)
                    .padding([4, 6])
                    .style(ghost_glass)
                    .on_press(Msg::AddPick(id))
                    .into(),
                );
            }
        }

        let mut list: Vec<Element<'a, Msg>> = Vec::new();
        // His order inside the page: grouped by how the call is routed, and inside
        // each group the providers that already hold a key come first, then by name.
        // The group comes from the row's own data: a loopback base URL is on this
        // machine, a verified direct source is direct, anything else is a broker.
        let has = |r: &KeyRow| -> bool {
            self.providers
                .iter()
                .find(|p| same_provider(&p.id, &r.provider) || same_provider(&p.name, &r.provider))
                .map(|p| p.has_key)
                .unwrap_or(false)
        };
        let mut order: Vec<&KeyRow> = key_rows().iter().collect();
        order.sort_by_key(|r| (group_of(r), !has(r), r.provider.to_lowercase()));
        let mut last_group: Option<u8> = None;
        for (k, r) in order.into_iter().enumerate() {
            // The strip filters the list it counts. With nothing stored the filter
            // is not applied: a first run has to show what there is to choose.
            if !q.is_empty()
                && !r.provider.to_lowercase().contains(&q)
                && !r.page_title.to_lowercase().contains(&q)
            {
                continue;
            }
            let active_filter = if stored == 0 { 0 } else { self.keys_filter };
            if active_filter != 0 {
                let known_f = self
                    .providers
                    .iter()
                    .find(|p| same_provider(&p.id, &r.provider) || same_provider(&p.name, &r.provider));
                let has_key_f = known_f.map(|p| p.has_key).unwrap_or(false);
                let ks_f = elig::KeyState::parse(
                    known_f.map(|p| p.key_state.as_str()).unwrap_or(""),
                    has_key_f,
                );
                let callable_f = !r.base_url.trim().is_empty()
                    && r.protocol != "other"
                    && known_f.map(|p| p.callable).unwrap_or(true);
                let bucket = match elig::can_serve(
                    ks_f,
                    has_key_f,
                    callable_f,
                    known_f.map(|p| p.cooldown_until_ms).unwrap_or(0),
                    now_ms(),
                ) {
                    Ok(()) if ks_f == elig::KeyState::Healthy => 1usize,
                    Err(elig::Refusal::Invalid) | Err(elig::Refusal::Cooling) => 2,
                    _ => 3,
                };
                if bucket != active_filter {
                    continue;
                }
            }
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
            // The tile answers one question and only one: what has been measured
            // about the key. A route that has not answered a call yet is a second,
            // separate fact, and it is written under the name - never on this tile,
            // because a verified key must keep its tick.
            let (tile_bg, mark, mark_col) = match ks {
                elig::KeyState::Healthy if has_key => {
                    (with_alpha(MEAN_OK, 0.30), "✓".to_string(), MEAN_OK)
                }
                elig::KeyState::Invalid if has_key => (
                    with_alpha(MEAN_BLOCKED, 0.26),
                    "✕".to_string(),
                    MEAN_BLOCKED,
                ),
                elig::KeyState::RateLimited if has_key => (
                    with_alpha(MEAN_BLOCKED, 0.22),
                    "!".to_string(),
                    MEAN_BLOCKED,
                ),
                // Unconfirmed is a real route that was not independently fetched: a
                // dot, not an error and not a blank.
                _ if r.verification == "unconfirmed" => (tint, "•".to_string(), DIM),
                _ => (tint, initial, Color::WHITE),
            };
            let _ = &verdict;
            // The second fact, in its own place: the route has a key but no call has
            // answered yet, so the shell says so instead of dimming the key's tick.
            let no_answer_yet = has_key && !callable_here;
            let draft = match &self.key_draft {
                Some((i, v)) if *i == id => v.clone(),
                _ => String::new(),
            };
            let placeholder = if has_key {
                self.t("مفتاح محفوظ", "key saved")
            } else {
                self.t("ألصق المفتاح", "paste the key")
            };
            let rtl_row = self.align() == Alignment::End;
            // The frame's row, read right to left: the badge at the far right, the
            // name beside it, and the value field taking the left of the line.
            let name_inner: Element<'a, Msg> = if no_answer_yet {
                Column::with_children(vec![
                    say_colored(&r.provider, 12.0, Color::WHITE)
                        .wrapping(iced::widget::text::Wrapping::None)
                        .into(),
                    say_colored(
                        &self.t("لسه ما اتجربش", "not tried yet"),
                        9.5,
                        Color::from_rgba(G_MUTED_FG, G_MUTED_FG, G_MUTED_FG, 0.75),
                    )
                    .into(),
                ])
                .spacing(1)
                .align_x(if rtl_row { Alignment::End } else { Alignment::Start })
                .into()
            } else {
                say_colored(&r.provider, 12.0, Color::WHITE)
                    .wrapping(iced::widget::text::Wrapping::None)
                    .into()
            };
            let name_cell: Element<'a, Msg> = button(
                container(name_inner)
                .width(Length::Shrink)
                .align_x(if rtl_row { Alignment::End } else { Alignment::Start })
                .clip(true),
            )
            .padding([2, 2])
            .width(Length::Shrink)
            .style(bare)
            .on_press(Msg::ToggleRow(id.clone()))
            .into();
            let mut cells: Vec<Element<'a, Msg>> = Vec::new();
            let id_in = id.clone();
            let id_add = id.clone();
            let id_ctl = id.clone();
            let field_cell: Element<'a, Msg> = if has_key {
                let fingerprint = known.map(|p| p.fingerprint.as_str()).unwrap_or("");
                let masked = if fingerprint.is_empty() { "••••••••".to_owned() } else { ltr(&format!("{} ••••••••", fingerprint)) };
                container(say_colored(&masked, 11.0, DIM))
                    .width(Length::Fill)
                    .height(Length::Fixed(28.0))
                    .padding([2, 4])
                    .align_y(Alignment::Center)
                    .style(|_t: &Theme| container::Style {
                        background: Some(Background::Color(Color::from_rgba(0.0, 0.0, 0.0, 0.28))),
                        border: Border {
                            radius: R_FIELD.into(),
                            width: 1.0,
                            color: FIELD_EDGE,
                        },
                        ..Default::default()
                    })
                    .into()
            } else if self.open_row.as_deref() == Some(id.as_str()) {
                let input = text_input(&placeholder, &draft)
                    .secure(self.draft_visible.as_deref() != Some(id.as_str()))
                    .on_input(move |v| Msg::KeyDraft(id_in.clone(), v))
                    .padding([5, 9]).style(field).width(Length::Fill);
                // The row keeps its shape whether or not there is text yet. Adding
                // the eye and Copy only once the draft was non-empty rebuilt the
                // widget tree, and the field lost focus after the first character.
                let (eye_fg, copy_fg) = if draft.is_empty() {
                    (Color::TRANSPARENT, Color::TRANSPARENT)
                } else {
                    (DIM, Color::WHITE)
                };
                // With nothing typed there is nothing to reveal and nothing to
                // copy, so both controls take no room at all: an empty box beside
                // a field is a control that opens and offers nothing. Same two
                // widgets either way, so the field keeps its focus when the first
                // character arrives and they appear.
                let empty = draft.is_empty();
                let copy_label = if empty {
                    String::new()
                } else {
                    self.t("نسخ", "Copy").to_string()
                };
                let eye = button(rail::glyph(
                    rail::Icon::Eye,
                    eye_fg,
                    if empty { 0.0 } else { 12.0 },
                ))
                .padding(if empty { [0, 0] } else { [2, 4] })
                .style(flat_icon)
                .on_press(Msg::DraftReveal(id_ctl.clone()));
                let copy = button(say_colored(&copy_label, 10.0, copy_fg))
                    .padding(if empty { [0, 0] } else { [2, 5] })
                    .style(ghost_glass)
                    .on_press(Msg::DraftCopy(id_ctl.clone()));
                row![input, eye, copy].align_y(Alignment::Center).spacing(4).into()
            } else {
                let id_open = id.clone();
                // A field, not a button: the row's left end is the key's own place
                // whether or not one is stored, and the faint line is the same
                // invitation the stored value's dots occupy.
                (
                    button(
                        container(say_colored(
                            &self.t("الصق المفتاح", "paste the key"),
                            11.0,
                            Color::from_rgba(G_MUTED_FG, G_MUTED_FG, G_MUTED_FG, 0.55),
                        ))
                        .width(Length::Fill)
                        .height(Length::Fixed(28.0))
                        .padding([5, 10])
                        .align_y(Alignment::Center)
                        .style(|_t: &Theme| container::Style {
                            background: Some(Background::Color(Color::from_rgba(0.0, 0.0, 0.0, 0.28))),
                            border: Border {
                                radius: R_FIELD.into(),
                                width: 1.0,
                                color: FIELD_EDGE,
                            },
                            ..Default::default()
                        }),
                    )
                    .padding(0)
                    .width(Length::Fill)
                    .style(bare)
                    .on_press(Msg::AddPick(id_open))
                    .into()
                )
            };
            let mut ctl: Vec<Element<'a, Msg>> = Vec::new();
            // The save control belongs to the field beside it, so it is there when
            // the field has something to save: a typed key puts it on the row
            // without the row having to be opened first.
            let typed = self
                .key_draft
                .as_ref()
                .is_some_and(|(p, t)| p == &id && !t.trim().is_empty());
            if !has_key && (self.open_row.as_deref() == Some(id.as_str()) || typed) {
                // A fixed cell: the row measured the control at its padding alone
                // and the label was clipped away, so the box is sized here and the
                // button sits inside it.
                ctl.push(
                    container(
                        button(say(&self.t("حفظ", "Save"), 11.5))
                            .padding([5, 12])
                            .style(ghost_glass)
                            .on_press(Msg::KeySaveFor(id_add)),
                    )
                    .width(Length::Fixed(70.0))
                    .height(Length::Fixed(30.0))
                    .align_x(Alignment::Center)
                    .align_y(Alignment::Center)
                    .into(),
                );
            }
            if !has_key {
                if self.copied.as_deref() == Some(id.as_str()) {
                    ctl.push(Space::new().width(6).into());
                    ctl.push(
                        say_colored(&self.t("اتنسخ", "copied"), 10.0, MEAN_OK).into(),
                    );
                }
            }
            if has_key {
                ctl.push(Space::new().width(6).into());
                ctl.push(
                    button(say_colored(&self.t("افحص", "Verify"), 10.5, Color::WHITE))
                        .padding([3, 8])
                        .style(ghost_glass)
                        .on_press(Msg::KeyVerify(id_ctl.clone()))
                        .into(),
                );
                ctl.push(Space::new().width(6).into());
                if self.confirm_delete.as_deref() == Some(id.as_str()) {
                    ctl.push(
                        say_colored(&format!("{}؟", self.t("أمسح مفتاح", "delete the key for")), 10.5, WARN)
                            .into(),
                    );
                    ctl.push(Space::new().width(6).into());
                    ctl.push(
                        button(say_colored(&self.t("أكيد", "yes"), 11.0, WARN))
                            .padding([3, 9])
                            .style(ghost_glass)
                            .on_press(Msg::KeyDelete(id_ctl.clone()))
                            .into(),
                    );
                    ctl.push(Space::new().width(4).into());
                    ctl.push(
                        button(say_colored(&self.t("لأ", "no"), 11.0, DIM))
                            .padding([3, 9])
                            .style(ghost_glass)
                            .on_press(Msg::KeyDeleteCancel)
                            .into(),
                    );
                } else {
                    ctl.push(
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
            // The mark on the tile is the provider's own, when one was fetched;
            // otherwise the letter it has always shown.
            let tile_style = move |_t: &Theme| container::Style {
                background: Some(Background::Color(tile_bg)),
                border: Border { radius: 13.0.into(), ..Default::default() },
                ..Default::default()
            };
            let mark_el: Element<'a, Msg> = match logo_handle(&logo_slug(&r.provider)) {
                Some(h) => container(
                    iced::widget::image(h)
                        .width(Length::Fixed(16.0))
                        .height(Length::Fixed(16.0)),
                )
                .width(Length::Fixed(26.0))
                .height(Length::Fixed(26.0))
                .align_x(Alignment::Center)
                .align_y(Alignment::Center)
                .style(tile_style)
                .into(),
                None => container(say_colored(&mark, 11.5, mark_col))
                    .width(Length::Fixed(26.0))
                    .height(Length::Fixed(26.0))
                    .align_x(Alignment::Center)
                    .align_y(Alignment::Center)
                    .style(tile_style)
                    .into(),
            };
            let badge_cell: Element<'a, Msg> = (
                button(mark_el)
                .padding(0)
                .style(bare)
                .on_press(Msg::OpenUrl(r.key_page_url.clone()))
                .into()
            );
            // Reading order: in Arabic the badge is the last thing on the line, the
            // name sits beside it, and the field takes the left; in English the line
            // is the same row mirrored.
            // One column width for every row's key field, so the fields line up.
            let field_cell: Element<'a, Msg> = container(field_cell)
                .width(Length::Fixed(300.0))
                .into();
            let line: Vec<Element<'a, Msg>> = if rtl_row {
                // Right to left: the badge at the far right, the name beside it, the
                // action pushed to the far left of the row.
                vec![
                    field_cell,
                    Space::new().width(Length::Fill).into(),
                    name_cell,
                    Space::new().width(12).into(),
                    badge_cell,
                ]
            } else {
                vec![
                    badge_cell,
                    Space::new().width(12).into(),
                    name_cell,
                    Space::new().width(Length::Fill).into(),
                    field_cell,
                ]
            };
            let mut row_col: Vec<Element<'a, Msg>> = Vec::new();
            row_col.push(
                Row::with_children(line)
                    .spacing(0)
                    .align_y(Alignment::Center)
                    .into(),
            );
            if let Some((eid, emsg)) = self.key_err.as_ref() {
                if eid == id.as_str() {
                    row_col.push(
                        row![
                            Space::new().width(200),
                            say_colored(emsg, 10.5, MEAN_OVER),
                        ]
                        .align_y(Alignment::Center)
                        .into(),
                    );
                }
            }
            // A group heading the first time the group changes: the page says how
            // each provider is reached instead of leaving 147 rows undifferentiated.
            let g = group_of(r);
            if last_group != Some(g) {
                last_group = Some(g);
                let name = match g {
                    0 => self.t("مباشر", "direct"),
                    2 => self.t("على الجهاز", "on this machine"),
                    _ => self.t("وسيط", "through a broker"),
                };
                list.push(
                    container(say_colored(&name, 10.5, Color::from_rgba(1.0, 1.0, 1.0, 0.42)))
                        .width(Length::Fill)
                        // Aligned with the row's own text, not with the card's edge.
                        .padding(iced::Padding {
                            top: 20.0,
                            right: ROW_PAD_X,
                            bottom: 8.0,
                            left: ROW_PAD_X,
                        })
                        .align_x(self.align())
                        .into(),
                );
            }
            list.push(
                container(
                    Column::with_children(row_col)
                        .spacing(0)
                        .width(Length::Fill),
                )
                .height(Length::Fixed(ROW_H_ONE))
                .width(Length::Fill)
                .align_y(Alignment::Center)
                .padding(iced::Padding { top: 0.0, right: ROW_PAD_X, bottom: 0.0, left: ROW_PAD_X })
                .style(|_t: &Theme| container::Style::default())
                .into(),
            );
            list.push(hairline(0.08));
            if self.open_row.as_deref() == Some(id.as_str()) {
                // Everything held about this provider, on demand and nowhere else:
                // the key page, the endpoint, what the route costs, and what the
                // verification actually found.
                let mut det: Vec<Element<'a, Msg>> = Vec::new();
                // Reveal and copy stay inside the key field. This line keeps
                // the save/verify/delete actions and clipboard status.
                det.push(Row::with_children(ctl).spacing(0).align_y(Alignment::Center).into());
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
                    // The table's own note here was an English sentence about the
                    // table. What it means for the person is one thing: there is no
                    // address to call, so no key can be used with this provider.
                    line(
                        &mut det,
                        self.t("الطرف", "endpoint"),
                        self.t(
                            "مفيش عنوان خدمة مسجّل للمزوّد ده، فالمحرك مش هيقدر يبعتله.",
                            "no service address is recorded for this provider, so the engine cannot call it.",
                        ),
                        DIM,
                    );
                }
                let cost = match r.route_cost.as_str() {
                    "free" => self.t("مجاني", "free"),
                    "paid" => self.t("مدفوع", "paid"),
                    _ => self.t("مش معروف", "unknown"),
                };
                // The cost word only. The table's note beside it was its own
                // reasoning, in English, about how the row was classified.
                line(&mut det, self.t("التكلفة", "cost"), cost.to_string(), DIM);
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
                    "failed" => self.t("الصفحة مردّتش", "the page did not answer").to_string(),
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
                    line(
                        &mut det,
                        self.t("البروتوكول", "protocol"),
                        self.t("مش معروف", "unknown"),
                        DIM,
                    );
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
                // No hint paragraph: it was an English instruction written for the
                // table's reader, and the page it names is the block's first line.
                let _ = &r.hint;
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
                                    color: over_white(0.08),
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
        // An empty list says what it is empty of and gives the way back, rather
        // than leaving a blank card that reads as a failure to load.
        if list.is_empty() {
            list.push(
                container(
                    Column::with_children(vec![
                        say_colored(
                            &self.t(
                                "مفيش صف في الفلتر ده",
                                "nothing matches this filter",
                            ),
                            12.0,
                            DIM,
                        )
                        .into(),
                        Space::new().height(8).into(),
                        button(say(&self.t("وريهم كلهم", "show all"), 11.5))
                            .padding([4, 12])
                            .style(ghost_glass)
                            .on_press(Msg::KeysFilter(0))
                            .into(),
                    ])
                    .align_x(Alignment::Center)
                    .spacing(2),
                )
                .width(Length::Fill)
                .padding([30, 10])
                .align_x(Alignment::Center)
                .into(),
            );
        }

        // The list scrolls inside its own card, so the sections below it never move
        // and the page itself does not scroll.
        // The list is one panel of its own, and it is the only framed object on the
        // page: fill #1A1D23, measured off screen-2 at (700,300) and (1200,300),
        // where the frame reads 26,29,35 across the whole width. The rows inside it
        // are drawn by alignment and carry no fill of their own.
        let list_card: Element<'a, Msg> = container(
            scrollable(
                container(Column::with_children(list).spacing(0).width(Length::Fill))
                    // 12 px at the foot, so the last row clears the card's edge.
                    .padding(iced::Padding { top: 0.0, right: 0.0, bottom: 12.0, left: 0.0 }),
            )
                .height(Length::Fill)
                .style(scroll_soft)
                .direction(scrollable::Direction::Vertical(
                    scrollable::Scrollbar::new().width(6).scroller_width(4).margin(2),
                )),
        )
        .width(Length::Fill)
        // The panel ends after its rows. It only fills when the rows need it.
        .height(Length::Shrink)
        // The sheet's own arithmetic: the content column runs from 56 to the window's
        // 20 px margin, the head above the card is 70, so the cap is the height minus
        // 146. At 1000 that is 854 - fifteen rows of 56 and 14 px of the sixteenth,
        // which is the scroll cue. No fade: a fade would be a third material.
        .max_height((self.prefs.height - 146.0).max(160.0))
        .padding([6, 8])
        .style(card_soft)
        .into();

        // The list is always pushed; the picker sheet is the only part that needs
        // the picker to be open. (This used to return early, which meant the two
        // halves below never ran unless a picker was open.)
        if self.add_open {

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
                    // The frame's picker runs from under the search field almost to
                    // the card's foot; a short one reads as a dropdown.
                    .height(Length::Fixed((self.prefs.height - 380.0).max(240.0)))
                    .style(scroll_soft)
                    .direction(scrollable::Direction::Vertical(
                        scrollable::Scrollbar::new().width(6).scroller_width(4).margin(2),
                    ))
                    .into(),
                // The footer the frame closes with: how many providers, how many
                // groups. The count is the catalogue's, read from the same list.
                say_colored(
                    &format!(
                        "{} {} · {} {}",
                        key_rows().len(),
                        self.t("مزود", "providers"),
                        self.t("٤", "4"),
                        self.t("مجموعات", "groups"),
                    ),
                    9.5,
                    Color::from_rgba(G_MUTED_FG, G_MUTED_FG, G_MUTED_FG, 0.85),
                )
                .into(),
            ])
            .spacing(6)
            .width(Length::Fill)
            .align_x(Alignment::Center),
        )
        .width(Length::Fixed(320.0))
        .padding([10, 10])
        .style(|_t: &Theme| container::Style {
            // The picker is a layer of its own: the rail's material, but opaque enough
            // that the list behind it does not read through its rows. A .60 fill over
            // a list of rows superimposed both of them, which reads as a render fault.
            // It gets its own baked backdrop when the picker's blur is in the asset.
            background: Some(Background::Color(Color::from_rgba(
                18.0 / 255.0,
                19.0 / 255.0,
                22.0 / 255.0,
                1.0,
            ))),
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
        } else {
            rows.push(iced::widget::mouse_area(list_card).on_press(Msg::KeysQOpen(false)).into());
        }

        // Two halves, as the frame has them: the providers take the room, the usage
        // panel is a fixed 440 on the other side. Anything the engine does not
        // report is a dash with its reason, never a made-up number.
        let callable = self
            .providers
            .iter()
            .filter(|p| p.has_key && p.callable && p.key_state.eq_ignore_ascii_case("healthy"))
            .count();
        let line = |label: String, value: String, why: String| -> Element<'a, Msg> {
            Column::with_children(vec![
                row![
                    say_colored(&value, 15.0, Color::WHITE),
                    Space::new().width(Length::Fill),
                    say_colored(&label, 11.0, Color::from_rgba(G_MUTED_FG, G_MUTED_FG, G_MUTED_FG, 0.95)),
                ]
                .align_y(Alignment::Center)
                .width(Length::Fill)
                .into(),
                say_colored(&why, 9.0, Color::from_rgba(1.0, 1.0, 1.0, 0.34)).into(),
            ])
            .spacing(2)
            .width(Length::Fill)
            .align_x(Alignment::End)
            .into()
        };
        let dash = self.t("—", "—").to_string();
        let no_usage = self
            .t("المحرّك مش بيرجّع استهلاك يومي", "the engine does not report daily usage")
            .to_string();
        let usage: Element<'a, Msg> = Element::new(container(
            Column::with_children(vec![
                say_colored(&self.t("الاستخدام", "Usage"), 13.0, Color::WHITE).into(),
                Space::new().height(10).into(),
                line(
                    self.t("إجمالي المفاتيح", "keys stored"),
                    ltr(&stored.to_string()),
                    String::new(),
                ),
                Space::new().height(10).into(),
                line(
                    self.t("متصل الآن", "serving now"),
                    ltr(&callable.to_string()),
                    String::new(),
                ),
                Space::new().height(10).into(),
                line(self.t("توكنز اليوم", "tokens today"), dash.clone(), String::new()),
                Space::new().height(10).into(),
                line(self.t("تكلفة تقديرية", "estimated cost"), dash, String::new()),
                Space::new().height(8).into(),
                // Said once, for both figures: the same sentence under two rows read
                // as two separate problems.
                say_colored(&no_usage, 9.0, Color::from_rgba(1.0, 1.0, 1.0, 0.34)).into(),
            ])
            .spacing(0)
            .width(Length::Fill)
            .align_x(Alignment::End),
        )
        .width(Length::Fixed(440.0))
        .height(Length::Shrink)
        .padding(iced::Padding { top: 14.0, right: 14.0, bottom: 14.0, left: 14.0 })
        .style(card));

        vec![
            // The usage panel is the first child so it is measured first: a Fill
            // column before it can take the whole row and push the panel out.
            row![
                usage,
                Space::new().width(14),
                Column::with_children(rows)
                    .spacing(7)
                    .width(Length::Fill)
                    .align_x(self.align()),
            ]
            .align_y(Alignment::Start)
            .width(Length::Fill)
            .into(),
        ]
    }

    /// The arena page's one numeral system: Arabic-Indic digits, the way the
    /// reference writes every number on it. Latin digits stay for what is not a
    /// count on this page - a URL, a model id - because those are names.
    fn ar(n: impl std::fmt::Display) -> String {
        n.to_string()
            .chars()
            .map(|c| match c {
                '0'..='9' => char::from_u32('\u{0660}' as u32 + (c as u32 - '0' as u32)).unwrap_or(c),
                '.' => '\u{066B}',
                _ => c,
            })
            .collect()
    }

    /// The arena page's plural: one answer, two answers, or n.
    fn answers(&self, n: usize) -> String {
        match n {
            1 => self.t("إجابة واحدة", "one answer").to_string(),
            2 => self.t("إجابتين", "two answers").to_string(),
            _ => format!("{} {}", Self::ar(n), self.t("إجابات", "answers")),
        }
    }

    fn arena_tab<'a>(&'a self) -> Vec<Element<'a, Msg>> {
        let mut items: Vec<Element<'a, Msg>> = Vec::new();
        // Who can enter: the providers that already hold a key. Nothing on this
        // page is typed by hand - the entrants are the keys the person saved, and
        // the engine picks which of them answer.
        let ready: Vec<&Prov> = self
            .providers
            .iter()
            .filter(|p| p.has_key || p.configured)
            .collect();
        // A design preview, for judging the layout before a real run exists. It is
        // built only when PROTO_ARENA_PREVIEW is set, and the page says on its face
        // that the data is an example: nothing here can be mistaken for a run.
        let preview = std::env::var("PROTO_ARENA_PREVIEW").is_ok();
        let preview_run: serde_json::Value = serde_json::json!({
            "table": [
                {"model": "Claude Sonnet 4.5", "latency_ms": 67900, "tokens": {"total_tokens": 47},
                 "reviews_received": 4, "review_average": 8.4, "error": null},
                {"model": "DeepSeek V3.2", "latency_ms": 80000, "tokens": {"total_tokens": 267},
                 "reviews_received": 4, "review_average": 7.9, "error": null},
                {"model": "Llama 3.3 70B", "latency_ms": 31000, "tokens": {"total_tokens": 92},
                 "reviews_received": 4, "review_average": 7.2, "error": null},
                {"model": "Kimi K2", "latency_ms": 26400, "tokens": {"total_tokens": 228},
                 "reviews_received": 4, "review_average": 6.8, "error": null},
                {"model": "Qwen 3 32B", "latency_ms": 35400, "tokens": {"total_tokens": 176},
                 "reviews_received": 4, "review_average": 7.4, "error": null},
                {"model": "Gemma 3 27B", "latency_ms": 41200, "tokens": {"total_tokens": 131},
                 "reviews_received": 4, "review_average": 6.1, "error": null}
            ],
            "models": [
                {"name": "Claude Sonnet 4.5", "output": "في سببين متضاربين، والأرجح: سماكة الطبقة الخرسانية نفسها، ثم وجود فراغات هوائية في الخلطة أثناء الصب. الفحص النقطي على ١٤ نقطة أظهر تفاوتاً ٦ مم في السماكة، وده أكبر من السماحية المسموح بها في المواصفة. الحل المقترح: إعادة التسوية على الطبقة السفلية، ثم صب جديد بخلطة أقل ماءً وأكثر لدونة، مع رشّ ماء للعلاج ٧ أيام. لو السبب مختلف، فالحل ده مش نافع."},
                {"name": "DeepSeek V3.2", "output": "العرق ١١ في التحديد، وسبب سماكة الطبقة الأعلى في الأول، لأنه يفسّر توزّع النتوء كله. لو العدّاد مضبوط، ده يعني أن إحنا مش بنقيس السماكة الحقيقية، فالتشخيص هيفضل تخمين. أرفض الحكم قبل ما حد يتحقق من معايرة الجهاز وعدد القراءات."},
                {"name": "Llama 3.3 70B", "output": "السبب الأقرب: تفاوت في الرصّ، مش في الخلطة. لو المكان اللي فيه النتوء هو نفسه اللي اتصبّ فيه آخر النهار، فالتأخر في التسوية هو الأرجح. أنصح بإعادة القياس على ٣ مقاطع عرضية قبل أي إصلاح."},
                {"name": "Kimi K2", "output": "المسألة محتاجة بيانات أكتر: تاريخ الصب، ودرجة الحرارة، وسجل الدمك لكل طبقة. من غيرها، أي رقم هو تخمين. اللي أقدر أقوله إن الفرق ٦ مم يستاهل إعادة فحص."},
                {"name": "Qwen 3 32B", "output": "الفرق ٦ مم في السماكة مش من الخلطة: الخلطة اتسجلت بنسبة ماء ٠٫٤٨ وهي سليمة. الأقرب أن الفحص اتعمل على نقط مش موزعة، فالمتوسط طلع مضلل. محتاج شبكة قياس ٣×٣ قبل أي حكم."},
                {"name": "Gemma 3 27B", "output": "الخلطة نفسها مش المشكلة: نسبة الماء للأسمنت ٠٫٤٨، وهي في الحدود. الأقرب أن الدمك كان أقل من المطلوب في الطبقة اللي تحت، والنتوء ظهر بعد الجفاف."}
            ],
            "arena": {
                "ranking": ["Claude Sonnet 4.5", "DeepSeek V3.2", "Qwen 3 32B", "Llama 3.3 70B", "Kimi K2", "Gemma 3 27B"],
                "judge": {"winner": "", "reasons": "خمس إجابات، أربع منها اتفقت على أن السبب في الطبقة وليس في الخلطة، وواحدة رفضت الحكم قبل التحقق من المعايرة. الفرق بين الأولى والثانية في السبب، مش في التوصية، فمفيش فايز واضح."}
            }
        });
        let run = if preview {
            Some(&preview_run)
        } else {
            self.arena_run.as_ref()
        };
        // The engine's own shapes, used as they are: `table` is one row per model
        // with its latency, its tokens and the average of the reviews it received,
        // and `results` carries the answer text. The judge's ranking is its own
        // list, so the numbers in the judge's table are the engine's order, not an
        // order this page invents.
        let table: Vec<&serde_json::Value> = run
            .and_then(|r| r.get("table").and_then(|x| x.as_array()))
            .map(|a| a.iter().collect())
            .unwrap_or_default();
        // The HTTP layer sends the per-model rows under `models` (name, output,
        // error); there is no `results` key in the reply at all.
        let results: Vec<&serde_json::Value> = run
            .and_then(|r| r.get("models").and_then(|x| x.as_array()))
            .map(|a| a.iter().collect())
            .unwrap_or_default();
        let answer_of = |model: &str| -> String {
            // The reply's per-model rows carry the name under "name"; the engine's
            // internal record calls the same field "model". Either is accepted.
            results
                .iter()
                .find(|r| {
                    r.get("name")
                        .or_else(|| r.get("model"))
                        .and_then(|x| x.as_str())
                        == Some(model)
                })
                .and_then(|r| r.get("output").and_then(|x| x.as_str()))
                .unwrap_or("")
                .to_string()
        };
        let ranking: Vec<String> = run
            .and_then(|r| r.pointer("/arena/ranking").and_then(|x| x.as_array()))
            .map(|a| {
                a.iter()
                    .filter_map(|x| x.as_str().map(|s| s.to_string()))
                    .collect()
            })
            .unwrap_or_default();
        // Tokens arrive as the provider's usage object; the number is inside it.
        let tokens_of = |row: &serde_json::Value| -> i64 {
            match row.get("tokens") {
                Some(serde_json::Value::Number(n)) => n.as_i64().unwrap_or(0),
                Some(serde_json::Value::Object(o)) => o
                    .get("total_tokens")
                    .and_then(|x| x.as_i64())
                    .unwrap_or(0),
                _ => 0,
            }
        };
        let answered = table
            .iter()
            .filter(|r| r.get("error").map(|e| e.is_null()).unwrap_or(true))
            .count();
        if preview {
            items.push(self.side(
                container(say_colored(
                    &self.t(
                        "معاينة تصميم — البيانات تحت تجريبية، مش جولة حقيقية ومش من أي موديل.",
                        "Design preview - the data below is an example, not a real run and not from any model.",
                    ),
                    10.5,
                    WARN,
                ))
                .width(Length::Fill)
                .padding([5, 9])
                .style(|_t: &Theme| container::Style {
                    background: Some(Background::Color(Color::from_rgba(0.95, 0.75, 0.35, 0.10))),
                    border: Border {
                        radius: 8.0.into(),
                        width: 1.0,
                        color: Color::from_rgba(0.95, 0.75, 0.35, 0.28),
                    },
                    ..Default::default()
                }),
            ));
        }
        // The head says what the page holds, and the way to the keys that feed it.
        items.push(self.side(
            row![
                say_colored(
                    &format!(
                        "{} {} · {}",
                        Self::ar(ready.len()),
                        self.t("مزوّد جاهز", "providers ready"),
                        self.answers(answered),
                    ),
                    11.0,
                    DIM,
                ),
                Space::new().width(Length::Fill),
                button(say(&self.t("كل النماذج", "all models"), 11.5))
                    .padding([4, 12])
                    .style(ghost_glass)
                    .on_press(Msg::Tab(1)),
            ]
            .align_y(Alignment::Center),
        ));
        // The honest state of judging, in the person's words. It stays whatever
        // the run shows, because a winner the engine cannot defend is not a winner.
        items.push(self.side(say_colored(
            &self.t(
                "الحكم بيقارن الإجابات ويقول السبب. لو الإجابات اتساوت ومفيش سبب واضح، بيقول كده وميدّيش فايز.",
                "The judge compares the answers and gives its reasons. When they tie and there is no clear reason, it says so and names no winner.",
            ),
            11.0,
            DIM,
        )));

        if ready.is_empty() {
            // One line, not a card: the page keeps the reference's shape, and the
            // fact that there is nothing to run yet is said without replacing it.
            items.push(self.side(
                row![
                    say_colored(
                        &self.t(
                            "مفيش مفتاح محفوظ، فمفيش موديل يدخل الساحة.",
                            "No key is saved, so no model can enter the arena.",
                        ),
                        10.5,
                        Color::from_rgba(1.0, 1.0, 1.0, 0.42),
                    ),
                    Space::new().width(8),
                    button(say(&self.t("افتح المفاتيح", "Open Keys"), 10.5))
                        .padding([2, 9])
                        .style(ghost_glass)
                        .on_press(Msg::Tab(1)),
                ]
                .align_y(Alignment::Center),
            ));
        }

        // How many models run: one to ten, chosen from a list, or automatic - and
        // automatic means the judge decides how many it needs to compare.
        let auto_label = self.t("أوتوماتيك", "automatic").to_string();
        let mut count_options: Vec<String> = vec![auto_label.clone()];
        for n in 1..=10usize {
            count_options.push(Self::ar(n));
        }
        let count_selected = if self.arena_count == 0 {
            auto_label.clone()
        } else {
            Self::ar(self.arena_count)
        };
        let mut crow: Vec<Element<'a, Msg>> = Vec::new();
        crow.push(say_colored(&self.t("عدد النماذج:", "models:"), 11.0, DIM).into());
        crow.push(Space::new().width(8).into());
        let count_pick: Element<'a, Msg> =
            iced::widget::pick_list(count_options, Some(count_selected), move |v| {
                if v == auto_label {
                    Msg::ArenaCount(0)
                } else {
                    // The list is drawn in Arabic-Indic digits; the value is the
                    // index of that digit in the same list.
                    let n = v
                        .chars()
                        .map(|c| c.to_digit(10).unwrap_or_else(|| {
                            ('٠'..='٩').contains(&c).then(|| (c as u32 - '٠' as u32)).unwrap_or(0)
                        }) as usize)
                        .fold(0usize, |acc, d| acc * 10 + d);
                    Msg::ArenaCount(n)
                }
            })
            .text_size(11.5)
            .padding([3, 10])
            .width(Length::Fixed(150.0))
            .into();
        crow.push(count_pick);
        crow.push(Space::new().width(12).into());
        crow.push(
            say_colored(
                &self.t(
                    "من ١ لـ١٠، أو أوتوماتيك والحكم يقرر العدد",
                    "one to ten, or automatic and the judge decides",
                ),
                10.5,
                DIM,
            )
            .into(),
        );
        items.push(self.side(Row::with_children(crow).align_y(Alignment::Center)));

        // The row, as the reference has it: the judge's panel at the left end of
        // the content, then one card per model running to its right, nearest the
        // judge first. The frames are always drawn, so the page has its shape
        // before any run and after one; only what is inside them changes.
        // The frames are drawn before any run, and the person asked for a number:
        // ten means ten frames, not six because six models answered.
        // The chosen number is the number of frames. It used to be
        // `max(chosen, table.len())`, so asking for one card still drew six when
        // the table happened to hold six rows.
        let cards = if self.arena_count == 0 {
            if table.is_empty() { 5 } else { table.len() }
        } else {
            self.arena_count
        };
        let palette = [
            (0.98, 0.42, 0.30),
            (0.36, 0.62, 0.98),
            (0.45, 0.80, 0.55),
            (0.85, 0.55, 0.95),
            (0.95, 0.75, 0.35),
        ];
        let badge = |i: usize, letter: String| -> Element<'a, Msg> {
            let c = palette[i % palette.len()];
            container(say_colored(&letter, 11.0, Color::WHITE))
                .width(Length::Fixed(22.0))
                .height(Length::Fixed(22.0))
                .align_x(Alignment::Center)
                .align_y(Alignment::Center)
                .style(move |_t: &Theme| container::Style {
                    background: Some(Background::Color(Color::from_rgba(c.0, c.1, c.2, 0.85))),
                    border: Border {
                        radius: 11.0.into(),
                        ..Default::default()
                    },
                    ..Default::default()
                })
                .into()
        };
        let mut cols: Vec<Element<'a, Msg>> = Vec::new();

        // ---- the judge ----
        let winner = run
            .and_then(|r| r.pointer("/arena/judge/winner"))
            .and_then(|x| x.as_str())
            .unwrap_or("");
        let reasons = run
            .and_then(|r| r.pointer("/arena/judge/reasons"))
            .and_then(|x| x.as_str())
            .unwrap_or("");
        let rounds = run
            .and_then(|r| r.get("arena"))
            .and_then(|a| a.get("calls"))
            .and_then(|x| x.as_i64())
            .unwrap_or(0);
        let mut jcol: Vec<Element<'a, Msg>> = Vec::new();
        jcol.push(
            row![
                say_colored(&self.t("الحكم", "judge"), 12.5, Color::WHITE),
                Space::new().width(8),
                say_colored(
                    &format!(
                        "{} · {}:",
                        self.answers(table.len()),
                        self.t("جولات", "rounds"),
                    ),
                    9.5,
                    DIM,
                ),
            ]
            .align_y(Alignment::Center)
            .into(),
        );
        jcol.push(Space::new().height(6).into());
        if reasons.is_empty() {
            jcol.push(
                say_colored(
                    &self.t(
                        "الحكم بيقارن الإجابات ويقول السبب. لو مفيش سبب واضح، بيقول كده وميدّيش فايز.",
                        "The judge compares the answers and gives its reasons. With no clear reason, it says so and names no winner.",
                    ),
                    10.0,
                    DIM,
                )
                .into(),
            );
        } else {
            jcol.push(
                say_colored(&reasons, 10.5, Color::from_rgba(1.0, 1.0, 1.0, 0.78)).into(),
            );
        }
        if !winner.is_empty() {
            jcol.push(Space::new().height(4).into());
            jcol.push(
                say_colored(
                    &format!("{}: {}", self.t("الأقرب للفوز", "closest to winning"), winner),
                    10.0,
                    MEAN_OK,
                )
                .into(),
            );
        }
        jcol.push(Space::new().height(8).into());
        // The score table: one numbered line per answer, the review average and
        // how many reviews it came from, in the engine's ranking order.
        let order: Vec<String> = if !ranking.is_empty() {
            ranking.clone()
        } else {
            table
                .iter()
                .filter_map(|r| r.get("model").and_then(|x| x.as_str()).map(|s| s.to_string()))
                .collect()
        };
        if order.is_empty() {
            jcol.push(
                container(
                    say_colored(
                        &self.t("الجدول بيتملا بعد أول جولة.", "the table fills after the first run."),
                        10.0,
                        Color::from_rgba(1.0, 1.0, 1.0, 0.35),
                    ),
                )
                .width(Length::Fill)
                .height(Length::Fixed(120.0))
                .align_y(Alignment::Center)
                .style(card_soft)
                .into(),
            );
        }
        for (i, name) in order.iter().enumerate() {
            let row_ref = table
                .iter()
                .find(|r| r.get("model").and_then(|x| x.as_str()) == Some(name.as_str()));
            let avg = row_ref
                .and_then(|r| r.get("review_average"))
                .and_then(|x| x.as_f64());
            let got = row_ref
                .and_then(|r| r.get("reviews_received"))
                .and_then(|x| x.as_i64())
                .unwrap_or(0);
            jcol.push(
                row![
                    say_colored(&format!("{}.", Self::ar(i + 1)), 10.0, DIM),
                    Space::new().width(6),
                    say_colored(name, 10.5, Color::from_rgba(1.0, 1.0, 1.0, 0.80)),
                    Space::new().width(Length::Fill),
                    say_colored(
                        &match avg {
                            Some(v) => Self::ar(format!("{:.1}", v)),
                            None => self.t("—", "—").to_string(),
                        },
                        10.5,
                        DIM,
                    ),
                    Space::new().width(8),
                    say_colored(&Self::ar(got), 9.5, Color::from_rgba(1.0, 1.0, 1.0, 0.35)),
                ]
                .align_y(Alignment::Center)
                .into(),
            );
        }
        jcol.push(Space::new().height(10).into());
        // The reference's wide "pick the best" control is not drawn: choosing a
        // winner is an approval the engine records through run_approve, and the
        // shell has no approval step yet. A control that does nothing is worse
        // than a sentence that says what is missing.
        jcol.push(
            container(
                say_colored(
                    &self.t(
                        "اختيار الفايز بيتسجل في المحرك بموافقة، والخطوة دي لسه مش مبنية هنا.",
                        "Picking the winner is an approval the engine records, and that step is not built here yet.",
                    ),
                    9.5,
                    Color::from_rgba(1.0, 1.0, 1.0, 0.42),
                ),
            )
            .width(Length::Fill)
            .padding([6, 8])
            .style(|_t: &Theme| container::Style {
                background: Some(Background::Color(over_white(0.03))),
                border: Border {
                    radius: 8.0.into(),
                    width: 1.0,
                    color: over_white(0.05),
                },
                ..Default::default()
            })
            .into(),
        );
        jcol.push(Space::new().height(8).into());
        // The judge's own field, with its microphone inside it.
        let f4 = self.focus.v;
        jcol.push(
            container(
                row![
                    Element::from(
                        text_input(&self.t("اسأل الحكم…", "ask the judge…"), &self.arena_req)
                            .on_input(Msg::ArenaReq)
                            .size(10.5)
                            .padding([4, 6])
                            .style(move |t: &Theme, st: text_input::Status| field_anim(t, st, f4))
                            .width(Length::Fill),
                    ),
                    Element::from(
                        button(rail::glyph(
                            rail::Icon::Mic,
                            Color::from_rgba(1.0, 1.0, 1.0, 0.75),
                            13.0,
                        ))
                        .padding([3, 3])
                        .style(flat_icon),
                    ),
                ]
                .align_y(Alignment::Center),
            )
            .width(Length::Fill)
            .padding([2, 4])
            .style(|_t: &Theme| container::Style {
                background: Some(Background::Color(over_white(0.05))),
                border: Border {
                    radius: 16.0.into(),
                    width: 1.0,
                    color: over_white(0.07),
                },
                ..Default::default()
            })
            .into(),
        );
        cols.push(
            container(Column::with_children(jcol).spacing(3).align_x(self.align()))
                .width(Length::Fixed(300.0))
                .height(Length::Fixed(400.0))
                .padding(12)
                .style(card)
                .into(),
        );
        cols.push(Space::new().width(8).into());

        // ---- the cards, nearest the judge first ----
        let mut card_row: Vec<Element<'a, Msg>> = Vec::new();
        let mut card_rows: Vec<Vec<Element<'a, Msg>>> = vec![Vec::new()];
        for i in 0..cards {
            // The table arrives in the order the models were sent; the reference
            // reads right to left, so the last one sent stands nearest the judge.
            let r = if table.is_empty() {
                None
            } else {
                table.get(table.len() - 1 - i).copied()
            };
            let name = r
                .and_then(|x| x.get("model"))
                .and_then(|x| x.as_str())
                .unwrap_or("");
            let err = r
                .and_then(|x| x.get("error"))
                .and_then(|x| x.as_str())
                .unwrap_or("");
            let ms = r
                .and_then(|x| x.get("latency_ms"))
                .and_then(|x| x.as_i64())
                .unwrap_or(0);
            let tok = r.map(tokens_of).unwrap_or(0);
            let mut c: Vec<Element<'a, Msg>> = Vec::new();
            let letter = name
                .chars()
                .next()
                .map(|ch| ch.to_uppercase().to_string())
                .unwrap_or_else(|| self.t("—", "—").to_string());
            c.push(
                row![
                    badge(i, letter),
                    Space::new().width(6),
                    say_colored(
                        &Self::ar(cards.saturating_sub(i)),
                        9.5,
                        Color::from_rgba(1.0, 1.0, 1.0, 0.40),
                    ),
                    Space::new().width(Length::Fill),
                    // The card's model, chosen here. "تلقائي" leaves the id empty
                    // and the engine picks a different model for each card.
                    {
                        let auto = self.t("تلقائي", "automatic").to_string();
                        let mut options: Vec<String> = vec![auto.clone()];
                        if let Some(list) = self.arena_choices.get(i) {
                            options.extend(list.iter().cloned());
                        }
                        let current = self
                            .arena_slots
                            .get(i)
                            .map(|s| s.model.clone())
                            .unwrap_or_default();
                        let selected = if current.is_empty() { Some(auto.clone()) } else { Some(current.clone()) };
                        if !options.contains(&current) && !current.is_empty() {
                            options.push(current.clone());
                        }
                        let picker: Element<'a, Msg> =
                            iced::widget::pick_list(options, selected, move |v| Msg::ArenaPick(i, v))
                                .text_size(10.5)
                                .padding([2, 6])
                                // Fill, not a fixed 210: ten fixed cards cannot fit
                                // and the last one ran off the window's edge.
                                .width(Length::Fill)
                                .into();
                        picker
                    },
                ]
                .align_y(Alignment::Center)
                .into(),
            );
            c.push(Space::new().height(4).into());
            // Two labelled figures, not one run of numbers: the time it took and
            // the tokens it spent are different facts and each gets its own name.
            c.push(
                row![
                    say_colored(
                        &format!("{}: {}", self.t("الزمن", "time"), Self::ar(format!("{} ث", ms / 1000))),
                        9.0,
                        Color::from_rgba(1.0, 1.0, 1.0, 0.42),
                    ),
                    Space::new().width(10),
                    say_colored(
                        &format!("{}: {}", self.t("التوكنز", "tokens"), Self::ar(tok)),
                        9.0,
                        Color::from_rgba(1.0, 1.0, 1.0, 0.42),
                    ),
                ]
                .align_y(Alignment::Center)
                .into(),
            );
            c.push(Space::new().height(6).into());
            if !err.is_empty() {
                c.push(say_colored(&ltr(err), 9.5, MEAN_OVER).into());
            } else if !name.is_empty() {
                c.push(
                    say_colored(&answer_of(name), 10.0, Color::from_rgba(1.0, 1.0, 1.0, 0.84))
                        .into(),
                );
            } else {
                c.push(
                    say_colored(
                        &self.t("المكان ده بيتملا لما الجولة تشتغل.", "this fills when a run starts."),
                        9.5,
                        Color::from_rgba(1.0, 1.0, 1.0, 0.30),
                    )
                    .into(),
                );
            }
            let avg = r
                .and_then(|x| x.get("review_average"))
                .and_then(|x| x.as_f64());
            c.push(Space::new().height(6).into());
            c.push(
                say_colored(
                    &match avg {
                        Some(v) => format!("{} {}", self.t("الحكم:", "verdict:"), Self::ar(format!("{:.1}", v))),
                        None => self.t("لسه مفيش تقييم", "no review yet").to_string(),
                    },
                    9.0,
                    DIM,
                )
                .into(),
            );
            let card_el: Element<'a, Msg> =
                container(Column::with_children(c).spacing(2).align_x(self.align()))
                    .width(Length::Fill)
                    .padding(if cards > 5 { 6 } else { 10 })
                    .style(card_soft)
                    .into();
            if cards > 5 {
                // Ten cards beside a 300-wide judge cannot fit: the last ones ran
                // off the window. Above five, the judge takes its own line and the
                // cards get the whole width.
                // Five to a line: ten cards on one line is narrower than the
                // model names they carry, and the last ones fell off the window.
                if i > 0 && i % 5 == 0 {
                    card_rows.push(Vec::new());
                }
                if let Some(line) = card_rows.last_mut() {
                    line.push(card_el);
                    line.push(Space::new().width(6).into());
                }
            } else {
                cols.push(card_el);
                cols.push(Space::new().width(8).into());
            }
        }
        if cards > 5 {
            let judge_only: Vec<Element<'a, Msg>> = cols.drain(..cols.len().min(2)).collect();
            if self.rtl() {
                let mut j = judge_only;
                j.reverse();
                items.push(
                    container(Row::with_children(j).align_y(Alignment::Start))
                        .width(Length::Fill)
                        .into(),
                );
            } else {
                items.push(
                    container(Row::with_children(judge_only).align_y(Alignment::Start))
                        .width(Length::Fill)
                        .into(),
                );
            }
            for line in card_rows {
                let mut line = line;
                if self.rtl() {
                    line.reverse();
                }
                items.push(
                    container(Row::with_children(line).align_y(Alignment::Start))
                        .width(Length::Fill)
                        .into(),
                );
            }
            let _ = &card_row;
            return items;
        }
        // The reference puts the judge at the reading start: the right in Arabic.
        // The row lays its children out literally, so the order is reversed here
        // rather than assumed.
        if self.rtl() {
            cols.reverse();
        }
        items.push(
            container(Row::with_children(cols).align_y(Alignment::Start))
                .width(Length::Fill)
                .into(),
        );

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

        // The page keeps its shape when there is nothing to draw: the columns own
        // the middle, and the composer stays at the foot where it lives, instead of
        // riding up beside the title and leaving the page cut in half.
        items.push(
            container(Space::new().width(Length::Fill).height(Length::Fill))
                .width(Length::Fill)
                .height(Length::Fill)
                .into(),
        );
        // One composer, like the chat's: the field, the plus, the microphone and
        // the key that sends, inside a single capsule.
        let f3 = self.focus.v;
        // The composer asks in words, not in a digit: "ask the four" is what a
        // person reads, "ask 4" is what a form prints.
        let ask = match self.arena_count {
            4 => self.t("اسأل الأربعة…", "ask the four…").to_string(),
            5 => self.t("اسأل الخمسة…", "ask the five…").to_string(),
            _ => self.t("اسأل التلاتة…", "ask the three…").to_string(),
        };
        let bar = container(
            row![
                Element::from(
                    text_input(&ask, &self.arena_req)
                        .on_input(Msg::ArenaReq)
                        .on_submit(Msg::ArenaGo)
                        .size(12.0)
                        .padding([4, 4])
                        .style(move |t: &Theme, st: text_input::Status| field_anim(t, st, f3))
                        .width(Length::Fill),
                ),
                Element::from(Space::new().width(8)),
                Element::from(
                    button(rail::glyph(rail::Icon::Mic, Color::from_rgba(1.0, 1.0, 1.0, 0.9), 15.0))
                        .padding([4, 4])
                        .style(flat_icon),
                ),
                Element::from(Space::new().width(4)),
                Element::from(button(rail::glyph(rail::Icon::Plus, Color::from_rgba(1.0, 1.0, 1.0, 0.9), 15.0))
                    .padding([4, 4])
                    .style(flat_icon)
                    .on_press(Msg::PickerOpen)),
                Element::from(Space::new().width(6)),
                Element::from(
                    // Not a key legend: this is the control that runs the round, so
                    // it says what it does.
                    button(say_colored(&self.t("شغّل", "run"), 10.0, Color::WHITE))
                        .padding([3, 10])
                        .style(ghost_glass)
                        .on_press(Msg::ArenaGo),
                ),
            ]
            .align_y(Alignment::Center)
            .width(Length::Fill),
        )
        .width(Length::Fixed(640.0))
        .height(46.0)
        .align_y(Alignment::Center)
        .padding(iced::Padding { top: 0.0, right: 12.0, bottom: 0.0, left: 12.0 })
        .style(|_t: &Theme| container::Style {
            background: Some(Background::Color(over_white(0.05))),
            border: Border {
                radius: 23.0.into(),
                width: 1.0,
                color: Color::from_rgba(1.0, 1.0, 1.0, 0.07),
            },
            ..Default::default()
        });
        items.push(
            container(row![Space::new().width(Length::Fill), bar, Space::new().width(Length::Fill)])
                .width(Length::Fill)
                .into(),
        );
        items
    }

    fn space_tab<'a>(&'a self) -> Vec<Element<'a, Msg>> {
        let mut items: Vec<Element<'a, Msg>> = Vec::new();
        // The projects themselves: what is on the disk, read from the disk. This
        // page used to describe the one open model and call itself a workspace.
        let dir = projects_dir(&self.projects);
        // A path is not a place, and the engine's own scratch directory is not a
        // folder the person chose. Until one is chosen the page says so, and once
        // one is chosen it shows the folder's name, not the road to it.
        let chosen = !self.projects.trim().is_empty()
            || std::env::var("PROTO_PROJECTS")
                .map(|v| !v.trim().is_empty())
                .unwrap_or(false);
        let where_label = if chosen {
            let raw = dir.to_string_lossy().to_string();
            let name = raw
                .trim_end_matches(['/', '\\'])
                .rsplit(['/', '\\'])
                .next()
                .unwrap_or("")
                .to_string();
            if name.is_empty() {
                self.t("مفيش مجلد مختار", "no folder chosen").to_string()
            } else {
                name
            }
        } else {
            self.t("مفيش مجلد مختار", "no folder chosen").to_string()
        };
        // The engine's line about the scan can carry its own path; a path is
        // never printed, so that line is dropped when it holds one.
        let space_status = if self.space_line.contains('/') || self.space_line.contains('\\') {
            String::new()
        } else {
            self.space_line.clone()
        };
        items.push(self.side(
            row![
                say_colored(&self.t("المشاريع", "Projects"), 11.0, DIM),
                Space::new().width(10),
                say_colored(&where_label, 10.0, Color::from_rgba(1.0, 1.0, 1.0, 0.40)),
                Space::new().width(Length::Fill),
                say_colored(&space_status, 10.5, DIM),
                Space::new().width(10),
                button(say(&self.t("اقرأ المجلد", "Read the folder"), 12.0))
                    .padding([4, 12])
                    .style(ghost_glass)
                    .on_press(Msg::SpaceScan),
            ]
            .align_y(Alignment::Center),
        ));
        let mut prows: Vec<Element<'a, Msg>> = Vec::new();
        for r in self.space_rows.iter() {
            let name = r.get("name").and_then(|x| x.as_str()).unwrap_or("");
            let path = r.get("path").and_then(|x| x.as_str()).unwrap_or("");
            let bytes = r.get("bytes").and_then(|x| x.as_u64()).unwrap_or(0);
            let ok = r.get("ok").and_then(|x| x.as_bool()).unwrap_or(false);
            let mut line: Vec<Element<'a, Msg>> = vec![say_colored(name, 12.5, Color::WHITE).into()];
            if ok {
                let el = r.get("elements").and_then(|x| x.as_u64()).unwrap_or(0);
                let lv = r.get("levels").and_then(|x| x.as_u64()).unwrap_or(0);
                let units = r.get("units").and_then(|x| x.as_str()).unwrap_or("");
                line.push(
                    say_colored(
                        &format!(
                            "{} {} · {} {} · {} {} · {} KB",
                            ltr(&el.to_string()),
                            self.t("عنصر", "elements"),
                            ltr(&lv.to_string()),
                            self.t("مستوى", "levels"),
                            self.t("الوحدة", "units"),
                            ltr(if units.is_empty() { "—" } else { units }),
                            bytes / 1024
                        ),
                        10.5,
                        hex(0xC8, 0xCE, 0xD8),
                    )
                    .into(),
                );
            } else {
                let why = r.get("why").and_then(|x| x.as_str()).unwrap_or("");
                let short: String = why.chars().take(120).collect();
                line.push(
                    say_colored(
                        &format!("{} {}", self.t("مش نموذج:", "not a model:"), ltr(&short)),
                        10.5,
                        hex(0xF8, 0x71, 0x71),
                    )
                    .into(),
                );
            }
            prows.push(
                row![
                    button(say_colored(
                        &if ok {
                            self.t("افتح", "Open")
                        } else {
                            self.t("—", "—")
                        },
                        11.0,
                        if ok { Color::WHITE } else { DIM },
                    ))
                    .padding([3, 10])
                    .style(ghost_glass)
                    .on_press_maybe(if ok { Some(Msg::SpaceOpen(path.to_string())) } else { None }),
                    Space::new().width(10),
                    container(Column::with_children(line).spacing(2).align_x(self.align()))
                        .width(Length::Fill)
                        .align_x(Alignment::End),
                ]
                .width(Length::Fill)
                .align_y(Alignment::Center)
                .into(),
            );
        }
        if self.space_rows.is_empty() {
            prows.push(self.side(say_colored(
                &if self.space_busy {
                    self.t("بقرأ المجلد…", "reading the folder…").to_string()
                } else {
                    self.t(
                        "مفيش ملفات .json في المجلد ده. حدّد مجلد المشاريع من الإعدادات أو حط ملف نموذج فيه.",
                        "No .json files in this folder. Set the projects folder in Settings, or put a model file in it.",
                    )
                    .to_string()
                },
                11.0,
                DIM,
            )));
        }
        items.push(
            container(Column::with_children(prows).spacing(6).width(Length::Fill))
                .width(Length::Fill)
                .padding([10, 10])
                .style(card_soft)
                .into(),
        );
        // The model arrives either as a path the engine read or as a file the shell
        // was pointed at, so the name comes from whichever one is set - the same
        // order النواة uses, so the two pages can never name the same model
        // differently.
        let path = std::env::var("PROTO_CORE_PATH")
            .ok()
            .filter(|p| !p.trim().is_empty())
            .or_else(|| {
                if self.core_path.trim().is_empty() {
                    None
                } else {
                    Some(self.core_path.clone())
                }
            })
            .or_else(|| std::env::var("PROTO_MODEL").ok())
            .unwrap_or_default();
        let name = if path.trim().is_empty() {
            self.t("مفيش نموذج", "no model").to_string()
        } else {
            std::path::Path::new(&path)
                .file_stem()
                .map(|x| x.to_string_lossy().to_string())
                .unwrap_or_default()
        };
        let units = self
            .model
            .parsed
            .as_ref()
            .map(|m| m.units.clone())
            .filter(|u| !u.trim().is_empty())
            .unwrap_or_else(|| "—".to_string());
        // Same rule as the about page: the label holds the right in this direction,
        // in a fixed column, and the value sits on the left. Built the other way
        // round the label began at the card's left edge, under the rail.
        const KV_LABEL_W: f32 = 108.0;
        let kv = |k: String, v: String| -> Element<'a, Msg> {
            row![
                say_colored(&ltr(&v), 12.0, Color::from_rgba(1.0, 1.0, 1.0, 0.78)),
                Space::new().width(Length::Fill),
                container(say_colored(&k, 11.0, DIM))
                    .width(Length::Fixed(KV_LABEL_W))
                    .align_x(Alignment::End),
            ]
            .width(Length::Fill)
            .align_y(Alignment::Center)
            .into()
        };
        items.push(self.side(kv(self.t("الملف", "file").to_string(), name)));
        items.push(self.side(kv(self.t("الوحدات", "units").to_string(), units)));
        items.push(self.side(kv(
            self.t("العناصر", "elements").to_string(),
            ltr(&self.model.elements.len().to_string()),
        )));
        items.push(self.side(kv(
            self.t("المستويات", "levels").to_string(),
            ltr(&self.model.levels.len().to_string()),
        )));

        // The levels themselves: the name the file gives, and its elevation in
        // the model's own units. The one the plan is drawn at is the bright one.
        let mut lv: Vec<Element<'a, Msg>> = Vec::new();
        lv.push(self.side(
            row![
                // Not the same word as the count row above it: that row counts
                // levels, this one lists them with their elevations.
                say_colored(&self.t("المستويات ومناسيبها", "levels and elevations"), 11.0, DIM),
                Space::new().width(Length::Fill),
                say_colored(&self.t("المنسوب", "elevation"), 10.5, DIM),
            ]
            .width(Length::Fill)
            .align_y(Alignment::Center),
        ));
        for (n, e) in self.model.levels.iter() {
            let here = *n == self.model.plan_level;
            let ink = if here { Color::WHITE } else { Color::from_rgba(1.0, 1.0, 1.0, 0.62) };
            lv.push(self.side(
                row![
                    say_colored(n, 12.0, ink),
                    Space::new().width(Length::Fill),
                    say_colored(&ltr(&format!("{:.0}", e)), 11.5, ink),
                ]
                .width(Length::Fill)
                .align_y(Alignment::Center),
            ));
        }
        if self.model.levels.is_empty() {
            lv.push(self.side(say_colored(&self.t("مفيش مستويات", "no levels"), 11.0, DIM)));
        }
        items.push(
            container(Column::with_children(lv).spacing(6).width(Length::Fill))
                .width(Length::Fill)
                .padding(iced::Padding { top: 10.0, right: 0.0, bottom: 10.0, left: 0.0 })
                .into(),
        );

        items.push(self.side(
            row![
                button(say(&self.t("افتح النواة", "Open Core"), 12.0))
                    .padding([4, 12])
                    .style(ghost_glass)
                    .on_press(Msg::Tab(8)),
                Space::new().width(Length::Fill),
                say_colored(
                    &if self.core_synced.is_empty() {
                        self.t("لسه ما اتقراش", "not read yet").to_string()
                    } else {
                        format!("{} UTC", stamp(&self.core_synced))
                    },
                    10.5,
                    DIM,
                ),
            ]
            .align_y(Alignment::Center),
        ));
        items
    }

    /// One list from two honest sources: the shell's round ledger, which knows how
    /// each turn ended, and the engine's own collector, which knows what it was
    /// asked. Merged and ordered by the stamp on each row; an engine record of a
    /// turn the ledger already holds is dropped rather than shown twice.
    fn log_entries(&self) -> Vec<serde_json::Value> {
        let mut out: Vec<serde_json::Value> = Vec::new();
        for r in self.rounds.iter() {
            out.push(serde_json::json!({
                "ts": r.get("ts").and_then(|x| x.as_str()).unwrap_or(""),
                "src": "round",
                "kind": "round",
                "status": r.get("status").and_then(|x| x.as_str()).unwrap_or(""),
                "provider": r.get("provider").and_then(|x| x.as_str()).unwrap_or(""),
                "model": r.get("model").and_then(|x| x.as_str()).unwrap_or(""),
                "tokens": r.get("tokens").and_then(|x| x.as_u64()).unwrap_or(0),
                "ms": r.get("latency_ms").and_then(|x| x.as_u64()).unwrap_or(0),
                "text": r.get("text").and_then(|x| x.as_str()).unwrap_or(""),
                "session": r.get("session_id").and_then(|x| x.as_str()).unwrap_or(""),
            }));
        }
        for r in self.log_records.iter() {
            let kind = r.get("kind").and_then(|x| x.as_str()).unwrap_or("");
            let provider = r.get("provider").and_then(|x| x.as_str()).unwrap_or("");
            let model = r.get("model").and_then(|x| x.as_str()).unwrap_or("");
            let ts = r.get("ts").and_then(|x| x.as_str()).unwrap_or("");
            if kind == "reply" || kind == "chat_request" {
                let t = ts_epoch(ts);
                let already = self.rounds.iter().any(|q| {
                    let qs = q.get("ts").and_then(|x| x.as_str()).unwrap_or("");
                    let qp = q.get("provider").and_then(|x| x.as_str()).unwrap_or("");
                    let qm = q.get("model").and_then(|x| x.as_str()).unwrap_or("");
                    (qp == provider || provider.is_empty())
                        && (qm == model || model.is_empty())
                        && (ts_epoch(qs) - t).abs() <= 180
                });
                if already {
                    continue;
                }
            }
            let status = match kind {
                "reply" => {
                    let fr = r
                        .get("finish_reason")
                        .and_then(|x| x.as_str())
                        .unwrap_or("");
                    if fr == "length" || fr == "max_tokens" {
                        "cut"
                    } else {
                        "ok"
                    }
                }
                "chat_request" => "sent",
                _ => "",
            };
            out.push(serde_json::json!({
                "ts": ts,
                "src": "engine",
                "kind": kind,
                "status": status,
                "provider": provider,
                "model": model,
                "tokens": r.pointer("/usage/total_tokens").and_then(|x| x.as_u64()).unwrap_or(0),
                "ms": r.get("latency_ms").and_then(|x| x.as_u64()).unwrap_or(0),
                "text": r.get("text").and_then(|x| x.as_str()).unwrap_or(""),
                "session": r.get("session_id").and_then(|x| x.as_str()).unwrap_or(""),
            }));
        }
        out.sort_by_key(|r| ts_epoch(r.get("ts").and_then(|x| x.as_str()).unwrap_or("")));
        out.reverse();
        out
    }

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
                Space::new().width(10),
                if self.log_engine_down {
                    button(say_colored(&self.t("شغّل المحرّك", "start the engine"), 11.5, Color::WHITE))
                        .padding([4, 10])
                        .style(ghost_glass)
                        .on_press(Msg::EngineStart)
                        .into()
                } else {
                    // An unstyled button falls back to the theme's primary fill, so
                    // an empty one drew as a solid blue tile in the middle of the
                    // bar. Nothing is drawn when the engine is up.
                    Element::from(Space::new().width(0).height(0))
                },
                if self.log_engine_down {
                    say_colored(&ltr("data/engine.out.log"), 9.5, Color::from_rgba(1.0, 1.0, 1.0, 0.40))
                } else {
                    say("", 9.5)
                },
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

        // One bar: the filter text and the session pills. The list below shows what
        // the bar says it shows.
        // The bar's second line is a chip row, not a full-width field: the filter
        // sits in it as one control among the counts, and the counts say what the
        // list below actually holds. Every number here is the read's own length,
        // not a figure written into the page.
        let chip = |label: String| -> Element<'a, Msg> {
            container(say_colored(&label, 10.5, Color::from_rgba(1.0, 1.0, 1.0, 0.62)))
                .padding(iced::Padding {
                    top: 4.0,
                    right: 10.0,
                    bottom: 4.0,
                    left: 10.0,
                })
                .style(|_t: &Theme| container::Style {
                    background: Some(Background::Color(over_white(0.05))),
                    border: Border {
                        radius: 999.0.into(),
                        width: 1.0,
                        color: over_white(0.07),
                    },
                    ..Default::default()
                })
                .into()
        };
        items.push(self.side(
            row![
                container(
                    text_input(&self.t("فلتر السجل", "filter the log"), &self.log_q)
                        .on_input(Msg::LogQuery)
                        .size(12.0)
                        .padding([5, 9])
                        .style(|_t: &Theme, _st| text_input::Style {
                            background: Background::Color(over_white(0.06)),
                            border: Border {
                                radius: 999.0.into(),
                                width: 1.0,
                                color: over_white(0.07),
                            },
                            icon: Color::from_rgba(1.0, 1.0, 1.0, 0.40),
                            placeholder: Color::from_rgba(1.0, 1.0, 1.0, 0.40),
                            value: Color::from_rgba(1.0, 1.0, 1.0, 0.86),
                            selection: Color::from_rgba(0.65, 0.55, 0.98, 0.30),
                        }),
                )
                .width(Length::Fixed(230.0)),
                Space::new().width(8),
                chip(format!(
                    "{} {}",
                    self.log_records.len(),
                    self.t("سجل", "records")
                )),
                Space::new().width(6),
                chip(format!(
                    "{} {}",
                    self.log_sessions.len(),
                    self.t("جلسات", "sessions")
                )),
                Space::new().width(6),
                chip(self.t("كل السجل", "the whole log").to_string()),
                Space::new().width(Length::Fill),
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
        let entries = self.log_entries();
        let lq = self.log_q.trim().to_lowercase();
        let matching: Vec<&serde_json::Value> = entries
            .iter()
            .filter(|r| {
                if lq.is_empty() {
                    return true;
                }
                let hay = format!(
                    "{} {} {} {} {}",
                    r.get("kind").and_then(|x| x.as_str()).unwrap_or(""),
                    r.get("status").and_then(|x| x.as_str()).unwrap_or(""),
                    r.get("provider").and_then(|x| x.as_str()).unwrap_or(""),
                    r.get("model").and_then(|x| x.as_str()).unwrap_or(""),
                    r.get("text").and_then(|x| x.as_str()).unwrap_or(""),
                )
                .to_lowercase();
                hay.contains(&lq)
            })
            .collect();
        // An empty page has to say which empty it is: no turns on this engine at
        // all, or turns the filter is hiding. The two need different answers.
        if entries.is_empty() {
            let mut cell: Vec<Element<'a, Msg>> = Vec::new();
            if self.rounds.is_empty() && self.log_records.is_empty() {
                cell.push(say_colored(
                    &self.t(
                        "مفيش جولات على المحرّك ده. أول رسالة أو جولة بتظهر هنا.",
                        "No turns on this engine. The first chat or arena run appears here.",
                    ),
                    11.0,
                    DIM,
                )
                .into());
            } else {
                cell.push(say_colored(
                    &self.t(
                        "في بيانات في السجل، ومفيش سطر ظاهر منها.",
                        "The log holds data and none of it is on screen.",
                    ),
                    11.0,
                    WARN,
                )
                .into());
            }
            rows.push(card_row(
                Column::with_children(cell).spacing(2).align_x(self.align()),
            ));
        } else if matching.is_empty() {
            rows.push(card_row(
                Column::with_children(vec![Element::from(say_colored(
                    &format!(
                        "{} {} · {}",
                        entries.len(),
                        self.t("سطر في السجل", "rows in the log"),
                        self.t("والفلتر مخفي الكل", "the filter hides all of them"),
                    ),
                    11.0,
                    WARN,
                ))])
                .spacing(2)
                .align_x(self.align()),
            ));
        }
        for r in matching.iter().take(160) {
            let ts = r.get("ts").and_then(|x| x.as_str()).unwrap_or("");
            let kind = r.get("kind").and_then(|x| x.as_str()).unwrap_or("");
            let status = r.get("status").and_then(|x| x.as_str()).unwrap_or("");
            let model = r.get("model").and_then(|x| x.as_str()).unwrap_or("");
            let provider = r.get("provider").and_then(|x| x.as_str()).unwrap_or("");
            let text = r.get("text").and_then(|x| x.as_str()).unwrap_or("");
            let tokens = r.get("tokens").and_then(|x| x.as_u64()).unwrap_or(0);
            let ms = r.get("ms").and_then(|x| x.as_u64()).unwrap_or(0);
            let short: String = text.chars().take(220).collect();
            // The status is the outcome, in the person's language: a turn that failed
            // says so on its own line, it is not a blank where the answer should be.
            let (label, colour) = match status {
                "ok" => (self.t("تمّ", "ok"), OK),
                "failed" => (self.t("فشل", "failed"), hex(0xF8, 0x71, 0x71)),
                "asked" => (self.t("سؤال من التطبيق", "app question"), BLUE),
                "cut" => (self.t("مقطوع", "cut short"), WARN),
                "sent" => (self.t("طلب", "request"), BLUE),
                _ => (kind.to_string(), DIM),
            };
            let clock = ts.get(11..19).unwrap_or(ts);
            let mut head = format!("{} · {}", ltr(clock), label);
            let who = if model.is_empty() {
                provider.to_string()
            } else if provider.is_empty() {
                model.to_string()
            } else {
                format!("{}/{}", provider, model)
            };
            if !who.is_empty() {
                head.push_str(&format!(" · {}", ltr(&who)));
            }
            if tokens > 0 {
                head.push_str(&format!(
                    " · {} {}",
                    ltr(&tokens.to_string()),
                    self.t("توكن", "tokens")
                ));
            }
            if ms > 0 {
                head.push_str(&format!(" · {} ms", ltr(&ms.to_string())));
            }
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

    /// The engine's state and the one action that can change it. It lives in
    /// Settings on his instruction: the chat page stays clean, and the state is
    /// still live, because the window asks the engine again every two seconds.
    /// When the engine is there it says so quietly; when it is not, it says what
    /// is missing in the process's own words.
    fn engine_block<'a>(&'a self) -> Element<'a, Msg> {
        // The band says whether the local engine is there, in the application's
        // own voice, and offers the one action that can change it. A window that
        // looks fine while nothing behind it is running is the worst state to be
        // in: the person types and nothing answers.
        if self.sess.is_some() {
            return say_colored(&self.t("شغّال", "running"), 12.0, DIM).into();
        }
            row![
                say_colored(
                    &self.t("مش شغّال", "not running"),
                    12.0,
                    Color::from_rgba(0.98, 0.78, 0.42, 0.95),
                ),
                Space::new().width(8),
                button(say_colored(&self.t("شغّله", "start it"), 11.0, Color::WHITE))
                    .padding([3, 10])
                    .style(ghost_glass)
                    .on_press(Msg::EngineStart),
                Space::new().width(10),
                {
                    let parts: Vec<&str> = self.engine_note.split('\u{1}').collect();
                    let (say_line, raw) = if self.engine_note.is_empty() {
                        (self.t("محتاج المحرّك جنب البرنامج", "the engine has to sit beside the app").to_string(), String::new())
                    } else {
                        let kind = parts.first().copied().unwrap_or("");
                        let raw = parts.get(2).copied().unwrap_or("").to_string();
                        let line = match kind {
                            "missing" => self.t("مفيش بايثون على الجهاز", "no Python on this machine").to_string(),
                            "denied" => self.t("لقيت بايثون بس التشغيل اترفض (صلاحيات)", "Python is there but running it was refused (permissions)").to_string(),
                            "exited" => self.t("المحرّك بدأ ووقف", "the engine started and stopped").to_string(),
                            "running" => self.t("المحرّك بيقوم", "the engine is starting").to_string(),
                            _ => self.engine_note.clone(),
                        };
                        (line, raw)
                    };
                    // The raw text is a command or an English error: it stays on its
                    // own line, in its own direction, cut with an ellipsis instead of
                    // running off the edge.
                    let first: Element<'_, Msg> = say_colored(&say_line, 10.5, DIM).into();
                    let mut col: Column<'_, Msg> = Column::with_children(vec![first])
                        .width(Length::Shrink)
                        .align_x(Alignment::End);
                    if !raw.is_empty() {
                        let short: String = if raw.chars().count() > 72 {
                            format!("{}…", raw.chars().take(72).collect::<String>())
                        } else {
                            raw.clone()
                        };
                        col = col.push(say_colored(&ltr(&short), 9.5, Color::from_rgba(1.0, 1.0, 1.0, 0.42)));
                    }
                    let col_el: Element<'_, Msg> = col.into();
                    col_el
                },
            ]
            .align_y(Alignment::Center)
            .into()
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

        // The engine first: it is the thing the whole application depends on, and
        // this is the page that owns starting it.
        grid.push(line_row(self.t("المحرّك", "Engine"), self.engine_block()));
        let mut provider_ids: Vec<String> = self.providers.iter()
            .filter(|p| p.configured).map(|p| p.id.clone()).collect();
        provider_ids.sort();
        let source = self.model_source.as_ref().or_else(|| provider_ids.iter().find(|id| *id == &self.prefs.provider));
        // The two pickers share one placeholder, and that text is wider than the
        // narrow one's box: drawn at the widget's own text size it overflowed the
        // box, ran over the other picker's text, and the row read as two lines on
        // top of each other. The size is the page's, not the widget's default, and
        // each box is wide enough for its own placeholder, so nothing is drawn
        // outside its control.
        let provider_picker = iced::widget::pick_list(provider_ids.clone(), source.cloned(), Msg::ModelProvider)
            .placeholder(self.t("تلقائي — سيبها فاضية", "Automatic — leave empty"))
            .text_size(12.0)
            .width(Length::Fixed(190.0));
        let selected_model = (source == Some(&self.prefs.provider) && !self.prefs.model.is_empty()).then(|| self.prefs.model.clone());
        let picker = iced::widget::pick_list(self.model_choices.clone(), selected_model, Msg::ModelName)
            .placeholder(self.t("تلقائي — سيبها فاضية", "Automatic — leave empty"))
            .text_size(12.0)
            .width(Length::Fixed(290.0));
        let mut control = column![row![provider_picker, picker].spacing(8)].spacing(4);
        if let Some(id) = source {
            control = control.push(button(say(&self.t("حمّل قائمة الموديلات", "Load model list"), 11.0))
                .style(ghost_glass).on_press(Msg::ModelProvider(id.clone())));
        }
        if !self.prefs.provider.is_empty() && !self.prefs.model.is_empty() {
            control = control.push(say(&format!("{}: {} / {}", self.t("الافتراضي المحفوظ", "Saved default"), self.prefs.provider, self.prefs.model), 11.0));
        }
        if let Some(status) = &self.model_status {
            control = control.push(say(status, 11.0));
        } else if provider_ids.is_empty() {
            control = control.push(say(&self.t("ضيف مفتاح لمزوّد الأول", "Save a provider key first"), 11.0));
        }
        grid.push(line_row(self.t("تجاوز يدوي (اختياري)", "Manual override (optional)"), control.into()));

        grid.push(hairline(0.06));

        // ---- update: the shipped updater's own answer, nothing invented ----
        let (upd_line, upd_col) = if self.upd_busy {
            (
                if self.upd_apply {
                    self.t("بينزّل…", "downloading…").to_string()
                } else {
                    self.t("بيفحص…", "checking…").to_string()
                },
                DIM,
            )
        } else {
            match self.upd_code {
                0 if self.upd_apply => (
                    self.t(
                        "اتسطّب · اقفل البرنامج وافتحه من الاختصار",
                        "installed · close the app and open it from the shortcut",
                    )
                    .to_string(),
                    Color::from_rgba(0.62, 0.86, 0.66, 1.0),
                ),
                0 => (
                    self.t("أنت على أحدث إصدار", "you are on the latest version").to_string(),
                    Color::from_rgba(0.62, 0.86, 0.66, 1.0),
                ),
                10 => (
                    self.t("فيه نسخة أحدث", "a newer version exists").to_string(),
                    BLUE,
                ),
                2 => (
                    self.t("الفحص رجع خطأ", "the check returned an error").to_string(),
                    WARN,
                ),
                -1 => (
                    self.t("الفحص ما اشتغلش", "the check could not run").to_string(),
                    WARN,
                ),
                _ => (
                    self.t("لسه ما فحصتش", "not checked yet").to_string(),
                    DIM,
                ),
            }
        };
        let detail = if !self.upd_err.is_empty() {
            self.upd_err.clone()
        } else {
            self.upd_out.clone()
        };
        let mut upd_col: Vec<Element<'a, Msg>> = vec![
            say_colored(
                &format!(
                    "{} {}",
                    self.t("الإصدار الحالي", "current version"),
                    ltr(product_version().unwrap_or(&self.t("مش متاح", "unavailable")))
                ),
                11.5,
                Color::WHITE,
            )
            .into(),
            say_colored(
                &format!(
                    "{} {}",
                    self.t("آخر فحص", "last check"),
                    if self.upd_at.is_empty() {
                        self.t("—", "—").to_string()
                    } else {
                        self.upd_at.clone()
                    }
                ),
                10.5,
                DIM,
            )
            .into(),
            row![
                say_colored(&upd_line, 11.5, upd_col),
                Space::new().width(10),
                button(say(&self.t("افحص التحديثات", "check for updates"), 12.0))
                    .padding([4, 12])
                    .style(ghost_glass)
                    .on_press(Msg::UpdCheck),
                Space::new().width(8),
                // The updater closes the app while it writes, so this one says so.
                button(say(&self.t("نزّل التحديث", "download the update"), 12.0))
                    .padding([4, 12])
                    .style(ghost_glass)
                    .on_press(Msg::UpdApply),
            ]
            .align_y(Alignment::Center)
            .into(),
            // The feed is a fixed address: a short label opens it, and the address
            // itself sits under it small and dim so it can be read, not scrolled.
            button(say_colored(&self.t("فيد التحديثات", "update feed"), 11.0, BLUE))
                .padding(0)
                .style(flat_icon)
                .on_press(Msg::OpenUrl(UPDATE_FEED.to_string()))
                .into(),
        ];
        if !detail.is_empty() {
            upd_col.push(say_colored(&ltr(&detail), 9.5, Color::from_rgba(1.0, 1.0, 1.0, 0.45)).into());
        }
        grid.push(line_row(
            self.t("التحديث", "Update"),
            Column::with_children(upd_col)
                .spacing(5)
                .width(Length::Fill)
                .align_x(Alignment::End)
                .into(),
        ));
        grid.push(hairline(0.06));

        let stored = self.providers.iter().filter(|p| p.has_key).count();
        grid.push(line_row(
            self.t("المفاتيح", "Keys"),
            row![
                say_colored(
                    // No denominator until the provider count has one source: a
                    // total the shell cannot explain is a number waiting to be caught.
                    &if self.rtl() {
                        format!("{} مفتاح مضاف", stored)
                    } else {
                        format!("{} keys added", stored)
                    },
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

        // ---- voice: the row says what is actually on the machine ----
        // The transcription engine is compiled into this binary, but the model
        // file is 547 MB and only exists once it has been downloaded. Printing the
        // model's name before that file is there would be a value with nothing
        // behind it, so the row reads the file and says which of the two it is.
        let (voice_ready, voice_bytes, _voice_path) = model_state();
        let voice_ctrl: Element<'a, Msg> = if self.model_busy {
            row![say_colored(&self.model_line, 11.0, DIM)]
                .align_y(Alignment::Center)
                .into()
        } else if voice_ready {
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
                    &format!(
                        "{} · {} · {} MB",
                        self.t("الموديل موجود", "model present"),
                        ltr(LADDER[0].label_ar),
                        voice_bytes / 1_048_576
                    ),
                    11.0,
                    DIM,
                ),
            ]
            .spacing(4)
            .align_y(Alignment::Center)
            .into()
        } else {
            row![
                say_colored(
                    &self.t(
                        "محرّك الصوت مش منزّل (الموديل 547 MB)",
                        "voice engine not downloaded (the model is 547 MB)",
                    ),
                    12.0,
                    WARN,
                ),
                Space::new().width(8),
                button(say_colored(
                    &self.t("نزّل", "download"),
                    11.0,
                    Color::WHITE,
                ))
                .padding([3, 10])
                .style(ghost_glass)
                .on_press(Msg::ModelGet(0)),
            ]
            .spacing(6)
            .align_y(Alignment::Center)
            .into()
        };
        grid.push(line_row(self.t("الصوت", "Voice"), voice_ctrl));
        grid.push(hairline(0.06));

        // ---- window: what it is now, and the way back ----
        grid.push(line_row(
            self.t("النافذة", "Window"),
            row![
                say_colored(
                    &format!(
                        "{} {}",
                        ltr(&format!(
                            "{} × {}",
                            self.prefs.width.round() as i64,
                            self.prefs.height.round() as i64
                        )),
                        self.t("بكسل", "px")
                    ),
                    12.0,
                    Color::WHITE,
                ),
                Space::new().width(8),
                button(say(&self.t("رجّع حجم النافذة الافتراضي", "Restore default window size"), 12.0))
                    .padding([4, 12])
                    .style(ghost_glass)
                    .on_press(Msg::WinReset),
            ]
            .spacing(8)
            .align_y(Alignment::Center)
            .into(),
        ));
        // The page is one column 900 wide, centred in the content box, as the
        // approved frame has it: the card's left edge is not the content box's.
        vec![container(
            container(
                Column::with_children(grid)
                    .spacing(10)
                    .width(Length::Fill)
                    .align_x(Alignment::Start),
            )
            .width(Length::Fill)
            .padding(iced::Padding { top: 12.0, right: 16.0, bottom: 12.0, left: 16.0 })
            .style(card_soft),
        )
        .width(Length::Fixed(900.0))
        .center_x(Length::Fill)
        .into()]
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

    fn side_panel_old<'a>(&'a self) -> Element<'a, Msg> {
        // The rail from the approved tokens: 200 wide, padding 12 10, content
        // height, header 36, search pill 30, seven rows of 38, foot with the rule
        // and the account row. Nothing here is invented; every number is the
        // table's.
        let rtl = self.align() == Alignment::End;
        let names: [(usize, String, usize); 9] = [
            (0, self.t("المحادثة", "Chat"), 0),
            (1, self.t("مساحة العمل", "Workspace"), 9),
            (2, self.t("النواة", "Core"), 8),
            (3, self.t("التقارير", "Reports"), 7),
            (4, self.t("المفاتيح", "Keys"), 1),
            (5, self.t("الساحة", "Arena"), 2),
            (6, self.t("السجل", "Logs"), 3),
            (7, self.t("الإعدادات", "Settings"), 4),
            (8, self.t("حول", "About"), 6),
        ];
        let q = self.rail_q.trim().to_lowercase();
        let mut rows: Vec<Element<'a, Msg>> = Vec::new();

        // Header 36: the mark 18, the wordmark 14/22, the way out 26x26.
        let logo = container(Space::new().width(18.0).height(18.0)).style(|_t: &Theme| {
            container::Style {
                background: Some(Background::Color(Color::from_rgba(0.498, 0.847, 0.784, 0.85))),
                border: Border { radius: 5.0.into(), ..Default::default() },
                ..Default::default()
            }
        });
        let title = say_colored("Continuum", 14.0, Color::from_rgb(0.949, 0.953, 0.961));
        let close = button(say_colored("✕", 12.0, DIM))
            .padding([4, 8])
            .width(Length::Fixed(26.0))
            .height(Length::Fixed(26.0))
            .style(bare)
            .on_press(Msg::Close);
        let head: Element<'a, Msg> = if rtl {
            row![close, Space::new().width(Length::Fill), title, Space::new().width(8), logo]
                .align_y(Alignment::Center)
                .into()
        } else {
            row![logo, Space::new().width(8), title, Space::new().width(Length::Fill), close]
                .align_y(Alignment::Center)
                .into()
        };
        rows.push(
            // Width Fill, not shrink: the row inside carries a Fill spacer, and a
            // shrinking parent resolves that spacer to zero and clips the whole
            // header to nothing - which is exactly what it did.
            container(head)
                .width(Length::Fill)
                .height(Length::Fixed(36.0))
                .padding(iced::Padding { top: 0.0, right: 6.0, bottom: 0.0, left: 6.0 })
                .into(),
        );

        // Search pill: 30 tall, radius 9, fill .06, ring .07. It narrows the seven
        // rows and nothing else, which is what it says it does.
        rows.push(
            Column::with_children(vec![
                Space::new().height(Length::Fixed(4.0)).into(),
                container(
                text_input(&self.t("ابحث…", "Search…"), &self.rail_q)
                    .on_input(Msg::RailQuery)
                    .size(12.0)
                    .padding([6, 9])
                    .style(|_t: &Theme, _st| text_input::Style {
                        background: Background::Color(over_white(0.06)),
                        border: Border {
                            radius: 9.0.into(),
                            width: 1.0,
                            color: over_white(0.07),
                        },
                        icon: Color::from_rgba(1.0, 1.0, 1.0, 0.40),
                        placeholder: Color::from_rgba(1.0, 1.0, 1.0, 0.40),
                        value: Color::from_rgba(1.0, 1.0, 1.0, 0.86),
                        selection: Color::from_rgba(0.65, 0.55, 0.98, 0.30),
                    }),
            )
            // 30 for the field, with the 4 above and 10 below as real spacers: a
            // Fixed height in iced includes padding, so padding here clipped the
            // field to 16 and the text sat at the top of the box.
            .height(Length::Fixed(30.0))
            .align_y(Alignment::Center)
            .into(),
                Space::new().height(Length::Fixed(10.0)).into(),
            ])
            .spacing(0)
            .width(Length::Fill)
            .into(),
        );

        // Seven rows, 38 tall, radius 12, padding 0 10, gap 10, margin-bottom 2.
        for (mark, name, idx) in names.iter() {
            if !q.is_empty() && !name.to_lowercase().contains(&q) {
                continue;
            }
            // Two rows carry mark 0 (المحادثة and مساحة العمل), so the active
            // test cannot lean on the mark alone: the chat row is active on its own tab.
            let on = self.tab == *idx && (*mark != 0 || *idx == 0);
            let icon = nav_icon(*mark, on);
            let label = say_colored(
                name,
                14.0,
                if on { Color::from_rgb(0.949, 0.953, 0.961) } else { Color::from_rgba(1.0, 1.0, 1.0, 0.66) },
            );
            let inner: Element<'a, Msg> = if rtl {
                row![Space::new().width(Length::Fill), label, Space::new().width(10), icon]
                    .align_y(Alignment::Center)
                    .into()
            } else {
                row![icon, Space::new().width(10), label, Space::new().width(Length::Fill)]
                    .align_y(Alignment::Center)
                    .into()
            };
            rows.push(
                container(
                    button(inner)
                        .padding([0, 10])
                        .width(Length::Fill)
                        .height(Length::Fixed(38.0))
                        .style(if on { nav_active } else { nav_row })
                        .on_press(Msg::Tab(*idx)),
                )
                .padding(iced::Padding { top: 0.0, right: 0.0, bottom: 2.0, left: 0.0 })
                .into(),
            );
        }

        // Foot: 10 above, a rule at .09, 10 below, the account row 36 with a 24
        // avatar and an 11.5 label.
        rows.push(Space::new().height(Length::Fixed(10.0)).into());
        rows.push(hairline(0.09));
        rows.push(Space::new().height(Length::Fixed(10.0)).into());
        let avatar = container(Space::new().width(24.0).height(24.0)).style(|_t: &Theme| {
            container::Style {
                background: Some(Background::Color(Color::from_rgba(0.62, 0.78, 0.94, 0.85))),
                border: Border { radius: 999.0.into(), ..Default::default() },
                ..Default::default()
            }
        });
        let who = say_colored(&self.t("محلي", "Local"), 11.5, Color::from_rgba(1.0, 1.0, 1.0, 0.56));
        let foot: Element<'a, Msg> = if rtl {
            row![who, Space::new().width(Length::Fill), avatar]
                .align_y(Alignment::Center)
                .into()
        } else {
            row![avatar, Space::new().width(Length::Fill), who]
                .align_y(Alignment::Center)
                .into()
        };
        rows.push(container(foot).height(Length::Fixed(36.0)).into());

        let col = Column::with_children(rows)
            .spacing(0)
            .width(Length::Fill)
            .height(Length::Shrink)
            .align_x(self.align());
        container(col)
            .width(Length::Fixed((200.0 * ease(self.panel_k.v)).max(1.0)))
            .height(Length::Shrink)
            .max_height(f32::INFINITY)
            .padding(iced::Padding { top: 12.0, right: 10.0, bottom: 12.0, left: 10.0 })
            .style(|_t: &Theme| container::Style {
                background: Some(surface(INK)),
                border: Border {
                    radius: R_RAIL.into(),
                    width: 1.0,
                    color: Color::from_rgba(1.0, 1.0, 1.0, 0.09),
                },
                shadow: iced::Shadow {
                    color: Color::from_rgba(0.0, 0.0, 0.0, 0.65),
                    offset: iced::Vector::new(0.0, 36.0),
                    blur_radius: 96.0,
                },
                ..Default::default()
            })
            .into()
    }


    /// حول: what this program is, what it is built on, and which build is in the
    /// person's hand. Its own page - a rail row that opens the settings page is a
    /// row that lies about where it goes.
    fn about_tab<'a>(&'a self) -> Vec<Element<'a, Msg>> {
        let mut items: Vec<Element<'a, Msg>> = Vec::new();
        // The label belongs on the right in this direction, in the same 108 px
        // column the settings page uses, and the value on the left. Built the other
        // way round the label sat at the card's left edge, which is where the rail
        // is drawn, so its first letters were covered by the rail.
        const ABOUT_LABEL_W: f32 = 108.0;
        let kv = |k: String, v: String| -> Element<'a, Msg> {
            row![
                say_colored(&ltr(&v), 12.0, Color::from_rgba(1.0, 1.0, 1.0, 0.78)),
                Space::new().width(Length::Fill),
                container(say_colored(&k, 11.0, DIM))
                    .width(Length::Fixed(ABOUT_LABEL_W))
                    .align_x(Alignment::End),
            ]
            .width(Length::Fill)
            .align_y(Alignment::Center)
            .into()
        };
        items.push(self.side(say_colored(
            &self.t("كونتينيوم — مشروع عمرو أحمد", "Continuum — Amr Ahmed's project"),
            13.0,
            Color::WHITE,
        )));
        // A version, not the build's unix stamp: a number like 1797061932 in a
        // licence page reads as something that was rushed out. The stamp stays,
        // on its own line, for tracing a build back to its moment.
        items.push(self.side(kv(
            self.t("الإصدار", "version").to_string(),
            product_version().map(str::to_owned).unwrap_or_else(|| self.t("مش متاح", "unavailable")),
        )));
        items.push(self.side(kv(
            self.t("البناء", "build").to_string(),
            BUILD_STAMP.to_string(),
        )));
        // There is no LICENSE file in the tree, so the program's own licence is not
        // claimed here. Only what is true is written: the provider data's licence.
        items.push(self.side(kv(
            self.t("الترخيص", "licence").to_string(),
            self.t("MIT · رخصة البرنامج لسه ما اتحددتش", "MIT · the program's licence is not chosen yet").to_string(),
        )));
        items.push(self.side(kv(
            self.t("بيانات المزوّدين", "provider data").to_string(),
            "models.dev · freeLLMAPI".to_string(),
        )));
        items.push(self.side(kv(
            self.t("المحرّك", "engine").to_string(),
            if self.sess.is_some() {
                self.t("متصل", "connected").to_string()
            } else {
                self.t("مش متصل", "not connected").to_string()
            },
        )));
        items.push(self.side(
            row![
                button(say_colored(ABOUT_LINKS[0], 11.5, BLUE))
                    .padding([2, 4])
                    .style(bare)
                    .on_press(Msg::OpenUrl(ABOUT_LINKS[0].to_string())),
                Space::new().width(12),
                button(say_colored(ABOUT_LINKS[1], 11.5, BLUE))
                    .padding([2, 4])
                    .style(bare)
                    .on_press(Msg::OpenUrl(ABOUT_LINKS[1].to_string())),
            ]
            .align_y(Alignment::Center),
        ));
        items
    }

    fn side_panel<'a>(&'a self) -> Element<'a, Msg> {
        // (label, icon, tab id, may be selected). The chat and the workspace are two
        // pages and two lights: the chat owns tab 0, the workspace owns tab 9. These
        // are the old rail's own triples - the icon index and the tab id are
        // different numbers.
        let rows: [(String, rail::Icon, usize, bool); 9] = [
            (self.t("المحادثة", "Chat"), rail::Icon::Chat, 0, true),
            (self.t("مساحة العمل", "Workspace"), rail::Icon::Grid, 9, true),
            (self.t("النواة", "Core"), rail::Icon::Core, 8, true),
            (self.t("التقارير", "Reports"), rail::Icon::Report, 7, true),
            (self.t("المفاتيح", "Keys"), rail::Icon::Key, 1, true),
            (self.t("الساحة", "Arena"), rail::Icon::Cols, 2, true),
            (self.t("السجل", "Logs"), rail::Icon::Log, 3, true),
            (self.t("الإعدادات", "Settings"), rail::Icon::Sliders, 4, true),
            (self.t("حول", "About"), rail::Icon::Info, 6, true),
        ];
        let q = self.rail_q.trim().to_lowercase();
        let mut items: Vec<rail::Item> = Vec::new();
        let mut tabs: Vec<usize> = Vec::new();
        let mut selected: Option<usize> = None;
        for (label, icon, tab, selectable) in rows {
            if !q.is_empty() && !label.to_lowercase().contains(&q) {
                continue;
            }
            if selectable && selected.is_none() && tab == self.tab {
                selected = Some(items.len());
            }
            tabs.push(tab);
            items.push(rail::Item { label, icon });
        }
        let rtl = self.align() == Alignment::End;
        let unit = rail::Rail {
            items,
            selected: selected.unwrap_or(usize::MAX),
            query: self.rail_q.clone(),
            rtl,
            account: String::from("amr"),
        };
        // The panel is rail::BOX_W wide, measured off the approved frame: the rail's
        // own content is narrower and would otherwise size the glass to itself.
        container(unit.view().map(move |m| match m {
            rail::Msg::Select(i) => Msg::Tab(*tabs.get(i).unwrap_or(&0)),
            rail::Msg::Query(q) => Msg::RailQuery(q),
            rail::Msg::Close => Msg::PanelToggle,
            rail::Msg::Quit => Msg::Close,
        }))
        .width(Length::Fixed(rail::BOX_W))
        .height(Length::Shrink)
        .into()
    }

    fn view(&self) -> Element<'_, Msg> {
        set_text_fade(ease(self.fade.v));
        // The rail on its own, over the frame's own backdrop at 1600x1000, so it
        // can be photographed and diffed against the frame without the rest of
        // the app in the way. A measuring harness, not a screen.
        if std::env::var("PROTO_RAIL_ONLY").is_ok() {
            let items = vec![
                rail::Item { label: self.t("المحادثة", "Chat"), icon: rail::Icon::Chat },
                rail::Item { label: self.t("مساحة العمل", "Workspace"), icon: rail::Icon::Grid },
                rail::Item { label: self.t("النواة", "Core"), icon: rail::Icon::Core },
                rail::Item { label: self.t("التقارير", "Reports"), icon: rail::Icon::Report },
                rail::Item { label: self.t("المفاتيح", "Keys"), icon: rail::Icon::Key },
                rail::Item { label: self.t("الساحة", "Arena"), icon: rail::Icon::Cols },
                rail::Item { label: self.t("السجل", "Logs"), icon: rail::Icon::Log },
                rail::Item { label: self.t("الإعدادات", "Settings"), icon: rail::Icon::Sliders },
                rail::Item { label: self.t("حول", "About"), icon: rail::Icon::Info },
            ];
            let _ = items;
            // Two flat backgrounds let the rail's own alpha be solved out of the
            // pair, so it can be composited over the frame's own pixels and the
            // difference then measures the rail and nothing else.
            let bg: Element<'_, Msg> = match std::env::var("PROTO_RAIL_BG").as_deref() {
                Ok("black") => container(Space::new().width(Length::Fill).height(Length::Fill))
                    .style(|_t: &Theme| container::Style {
                        background: Some(Background::Color(Color::BLACK)),
                        ..Default::default()
                    })
                    .into(),
                Ok("white") => container(Space::new().width(Length::Fill).height(Length::Fill))
                    .style(|_t: &Theme| container::Style {
                        background: Some(Background::Color(Color::WHITE)),
                        ..Default::default()
                    })
                    .into(),
                _ => container(Space::new().width(Length::Fill).height(Length::Fill))
                    .style(|_t: &Theme| container::Style {
                        background: Some(Background::Color(FLAT_SOLID)),
                        ..Default::default()
                    })
                    .into(),
            };
            let unit = rail::Rail {
                items: self.rail.items.clone(),
                selected: self.rail.selected,
                query: self.rail.query.clone(),
                rtl: self.rail.rtl,
                account: String::from("amr"),
            };
            let placed = container(unit.view().map(|m| match m {
                rail::Msg::Select(_) => Msg::Tab(0),
                rail::Msg::Query(q) => Msg::RailQuery(q),
                rail::Msg::Close => Msg::PanelToggle,
                rail::Msg::Quit => Msg::Close,
            }))
            .width(Length::Fill)
            .height(Length::Fill)
            .padding(iced::Padding { top: 8.0, right: 0.0, bottom: 0.0, left: 8.0 })
            .align_x(Alignment::Start)
            .align_y(iced::alignment::Vertical::Top);
            return Stack::with_children(vec![bg, placed.into()])
                .width(Length::Fill)
                .height(Length::Fill)
                .into();
        }
        if std::env::var("PROTO_BLUR_TEST").is_ok() {
            // The smallest case that can draw: the blurred file, full window, and
            // nothing else at all. If this is empty the handle is the problem.
            return container(Space::new().width(Length::Fill).height(Length::Fill))
                .style(|_t: &Theme| container::Style {
                    background: Some(Background::Color(FLAT_SOLID)),
                    ..Default::default()
                })
                .into();
        }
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
        // No title bar. The window is undecorated and the design puts its only
        // chrome inside the sidebar head, so the band is a drag strip with the
        // panel toggle at the leading edge and nothing else painted on it.
        // The frame has no hamburger: the rail is part of the window, and the way
        // out of the window is the rail's own close control. The band stays as the
        // drag strip.
        let _ = panel_btn;
        // The band carries the window's own controls, because the window has no
        // title bar of its own: minimise, maximise, close, at the edge Windows puts
        // them. The page's name is gone - the rail already says where the person is.
        let win_btn = |glyph: &'static str, which: u8| -> Element<'_, Msg> {
            button(
                say_colored(glyph, 12.0, Color::from_rgba(1.0, 1.0, 1.0, 0.72))
                    .font(iced::Font::MONOSPACE),
            )
            .padding([2, 10])
            .style(ghost_glass)
            .on_press(Msg::WinCtl(which))
            .into()
        };
        // Right-hand edge, Windows order from the right: minimise, maximise, close.
        // The row is right-to-left, so the first child is the rightmost.
        // Rightmost is minimise, then maximise, then close. The row lays its
        // children out left to right, so the order here is the reverse of what the
        // eye reads at the window's right edge.
        let header = row![
            Space::new().width(Length::Fill),
            if self.strip_hover {
                win_btn("✕", 2)
            } else {
                Space::new().width(0).into()
            },
            if self.strip_hover {
                win_btn("□", 1)
            } else {
                Space::new().width(0).into()
            },
            if self.strip_hover {
                win_btn("—", 0)
            } else {
                Space::new().width(0).into()
            },
        ]
        .spacing(2)
        .align_y(Alignment::Center);

        let mut items = match self.tab {
            0 => self.workspace_tab(),
            1 => self.keys_tab_live(),
            2 => self.arena_tab(),
            3 => self.logs_tab(),
            7 => self.reports_tab(),
            8 => self.core_tab(),
            9 => self.space_tab(),
            6 => self.about_tab(),
            _ => self.settings_tab(),
        };
        // Every page names itself at its top-right, with one short line under it,
        // as the reference frames do. The rail says where you are; the page says
        // what it holds.
        let head: Option<(&str, &str)> = match self.tab {
            // The chat names itself too, in the frame's own small grey: it is the
            // page you land on, but it is not a page without a name.
            0 => Some(("المحادثة", "")),
            9 => None,
            1 => Some((
                "المفاتيح",
                "المفاتيح المتصلة · البحث في المزوّدين · المحلي",
            )),
            2 => Some(("الساحة", "أربعة موديلات وحكم واحد على نفس السؤال")),
            3 => Some(("السجل", "كل حدث في الجلسة · الأحدث فوق")),
            7 => None,
            8 => Some(("النواة", "الملخص والمسقط والطبقات وسجل التغييرات")),
            // Settings carries its title but no line under it.
            4 => Some(("الإعدادات", "")),
            // About has its own name. Before this it borrowed Settings' title, so
            // the licence page was headed "الإعدادات".
            6 => Some(("حول", "")),
            // No page, no title. A fallback that hands out another page's name is
            // worse than no name at all.
            _ => None,
        };
        if let Some((title, desc)) = head {
            let mut head_col: Vec<Element<'_, Msg>> =
                vec![say_colored(title, 12.5, Color::from_rgb(0.70, 0.71, 0.73)).into()];
            if !desc.is_empty() {
                head_col.push(Space::new().height(2).into());
                head_col.push(say_colored(desc, 10.5, DIM).into());
            }
            items.insert(
                0,
                Column::with_children(head_col)
                .spacing(0)
                .width(Length::Fill)
                .align_x(Alignment::End)
                .into(),
            );
        }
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
        // 28 tall, the window's full width, at the window's top edge: the drag
        // strip and, while the pointer is on it, the window's own three buttons.
        let header_card = iced::widget::mouse_area(
            container(header)
                .height(Length::Fixed(28.0))
                .width(Length::Fill)
                .padding([0, 14])
                .align_y(iced::alignment::Vertical::Center),
        )
        .on_press(Msg::Drag)
        .on_double_click(Msg::Max)
        .on_enter(Msg::StripHover(true))
        .on_exit(Msg::StripHover(false));
        let enter = (1.0 - ease(self.slide.v)) * 26.0;
        // No second card: the window edge is the only frame. Content sits on the
        // same surface as the band and the glass shows in the margins.
        // The drawer pushes the page body, not the header: the composer must never
        // sit under it, and the panel toggle must stay where the pointer left it.
        let drawer_shift = 0.0;
        // The scrim covers the page body itself - under the band, to the window's
        // foot, from the rail to the edge - so every one of its edges lands on a
        // boundary that already exists. A layer whose edge is inside the surface
        // reads as a box, and a box is what this is not.
        let body_card = container(column![Space::new().height(enter), body])
            .style(transcript_scrim)
            .width(Length::Fill)
            .height(Length::Fill)
            .padding(iced::Padding {
                top: 0.0,
                right: 0.0,
                bottom: 0.0,
                left: drawer_shift,
            });
        // The band is an overlay, as its own comment says: it used to sit in the
        // column and push every page down by its 44 plus the 10 spacing. Both the
        // Core and the Reports frames put their title at y=12, inside the band, so
        // the body starts at the card's own padding and the band floats over it.
        // The band is not in this column: it is an overlay on the window, so it
        // does not push the body down. The body keeps the inset it was measured
        // at, and the band floats at the frames' y=12 over it.
        let shell = column![body_card, footer]
            .spacing(10)
            .width(Length::Fill)
            .height(Length::Fill)
            .padding(iced::Padding { top: 0.0, right: 0.0, bottom: 24.0, left: 0.0 });
        // The side panel. The structure is here and the content is the app's own
        // sections; the design sheet fills in widths, radii and spacing.
        // The panel is an overlay: it comes out of the control's edge, pushes nothing
        // and dims nothing. Left in Arabic, right in English.
        // The rail is a layer of the window now, drawn after the card, so the shell
        // carries no copy of it. Two rails were visible when both existed.
        let band_layer: Element<'_, Msg> = container(header_card)
            .width(Length::Fill)
            .height(Length::Fill)
            // The card's own left inset, the same expression it uses below.
            .padding(iced::Padding {
                top: 0.0,
                right: 0.0,
                bottom: 0.0,
                left: 0.0,
            })
            .align_y(iced::alignment::Vertical::Top)
            .into();
        // The band is not in the card's Stack: the card's container is padded 60
        // at the top, so a layer inside it can never reach the frames' y=12. It
        // goes on the window's own Stack below, over the card.
        let shell: Element<'_, Msg> = iced::widget::Stack::new()
            .push(shell)
            .push(self.resize_layer())
            .into();

        // One photograph, one transform. The sharp file is the whole window rect,
        // full bleed; the window card is inset 22 with radius 18 and shows the
        // pre-blurred copy of the same file, cropped to exactly the region the
        // sharp one shows under the card, so the 22 px margin has no seam.
        // iced cannot blur what is behind it, which is why the blur is a file.
        // The window's glass is the whole window: the blurred copy full bleed, so
        // no sharp pixel exists anywhere inside the window rect. The sharp file
        // stays in assets for the bake; drawing it here made the margin read as
        // the desktop behind the window, which is what made the card look outside.

        let (win_w, win_h) = (self.prefs.width.max(200.0), self.prefs.height.max(200.0));
        // The rail's column is outside the card. The card begins after it, so its
        // width is the window minus the left inset minus the right margin - not
        // win_w - 44, which drew the card's face underneath the rail.
        // The content box from the tokens: left 232 (the rail is 8 + 200 wide),
        // right 24, top 60, bottom 24. The card slides in as the rail comes out.
        // Measured off his stills at 1600x1000: 22 margin, a 348 rail, a 10 gap,
        // and the content panel to 1578. The panels float; the window is the glass.
        let rail_w = rail::BOX_W * ease(self.panel_k.v);
        let card_left = 22.0 + rail_w;
        let card_w = (win_w - 22.0 - card_left).max(1.0);
        let card_h = (win_h - 22.0 - 22.0).max(1.0);
        let sc = (win_w / 1920.0).max(win_h / 1200.0);
        let off_x = (1920.0 * sc - win_w) / 2.0;
        let off_y = (1200.0 * sc - win_h) / 2.0;
        let sx = ((22.0 + off_x) / sc).clamp(0.0, 1919.0);
        let sy = ((22.0 + off_y) / sc).clamp(0.0, 1199.0);
        let sw = (card_w / sc).min(1920.0 - sx).max(1.0);
        let sh = (card_h / sc).min(1200.0 - sy).max(1.0);
        // `Image::crop` does not draw in this build (tested twice: with and without
        // the radius, and with the sharp file's own bytes), so the blurred copy is
        // drawn cover-fit into the card instead. The residual is the difference
        // between the card's cover scale and the window's: measured at the card
        // edge, and reported rather than hidden.
        // The card's interior is a fixed composition - the blurred photograph with
        // rgba(14,15,19,.62) over it - so it is baked as one image in `assets/`
        // rather than composited at runtime. Baked in sRGB: the runtime blends in
        // linear space, which measured brighter than the frame at every sampled
        // point (alpha read back at .34-.47 where the sheet says .62).
        // One cover transform, from the full window rect; the card only crops its
        // own copy of it, so the blurred photo never re-fits to the card and the
        // sharp margin stays continuous with it.
        // The card's face is painted by the content container's own fill, not by an
        // image: an image child of this Stack does not paint in this build (crop and
        // Fill both drew nothing; measured across the card's left edge, the face and
        // the margin were the same three values). The fill is translucent, and the
        // runtime blends in linear space, so the alpha is a linear alpha - the card's
        // .46 in sRGB came back as .34-.47 before, which is why this number is .47.

        // The only translucent surface in the app: the card's scrim over the
        // photograph. Every panel inside it is solid.
        // Full bleed: 0 inset on all four sides. The only things at the boundary
        // are the 1 px hairline and the 10 px radius the app clips itself.
        // 16 px of gutter on every side, the same on every page: Logs set the
        // standard, so the rest match it. The surface paints its own base so no
        // bare window colour can show as a strip at the bottom.
        // The content sits on the scrim, not on a fill of its own: a second
        // translucent surface would make the photograph read as wallpaper.
        // المحادثة has no card: design's answer is that its content sits straight
        // on the glass, and the only surfaces on it are the bubbles, the one table
        // fill and the composer. So the card's face and ring are a switch on the
        // page, not something woven into the layout - one value, as asked.
        // المحادثة sits straight on the glass, and التقارير carries its own
        // card at the width and place the frame gives it - so neither takes
        // the page-wide one.
        // No card face on any page. The translucent card with its own edge was the
        // frame he asked to have removed from every tab: on every page but three it
        // painted a rounded rectangle inside the window, and its edge was the thing
        // he could see. The page is one flat fill now, and the panels inside it are
        // separated by their own tone and hairlines.
        let card_on = false;
        let content = container(shell)
            .width(Length::Fill)
            .height(Length::Fill)
            .padding(if card_on { 8 } else { 0 })
            .style(move |_t: &Theme| container::Style {
                // The card's scrim: the only translucent surface in the app, and it
                // sits on the content container because that is the layer that
                // provably paints the whole card rect.
                // The scrim is in the baked image now; a second translucent fill
                // here would compose to .14 of the photograph.
                background: if card_on {
                    Some(Color::from_rgba(18.0 / 255.0, 19.0 / 255.0, 22.0 / 255.0, 0.47).into())
                } else if true {
                    // The page paints nothing of its own: the window's glass is the
                    // base, and the two panels are the only surfaces on it. A solid
                    // page fill here covered the glass edge to edge and made the
                    // panels read as cards on a dark page instead of panes on the
                    // desktop.
                    None
                } else {
                    None
                },
                // The card's ring, on the card's own rect, and not on المحادثة.
                border: Border {
                    radius: R_WINDOW.into(),
                    width: if card_on { 1.0 } else { 0.0 },
                    color: Color::from_rgba(1.0, 1.0, 1.0, 0.16),
                },
                ..Default::default()
            });

        let mut card_layers: Vec<Element<'_, Msg>> = Vec::new();
        // Exactly one scrim, and it lives on the content container. Two would
        // compose to .14 of the photograph, which is what made the card read flat.
        card_layers.push(content.into());
        if self.picker.open {
            card_layers.push(self.picker_overlay());
        }
        // The card is the inset rect; the margin around it is the sharp photo.
        // The rail is not inside the card. In the frame it sits at x 30 to 298 on the
        // window's glass and the card starts at 315, so the card's left inset is 315
        // when the rail is out and 22 when it is not. The rail composites over the
        // window's photograph at full strength, which is why its face swings 34 in the
        // frame where a rail inside the card could only swing 13.
        // The rail is 320 wide and sits at x 30, so the card must start clear of it:
        // 30 + 320 + 17. The earlier 268 was the frame's rail width, not ours, and the
        // card overlapped the rail and cast its shadow across it.
        let card = container(
            Stack::with_children(card_layers)
                .width(Length::Fill)
                .height(Length::Fill),
        )
        .width(Length::Fill)
        .height(Length::Fill)
        .padding(iced::Padding {
            // The band is an overlay now, so this is the body's own inset and it
            // stays where it was: the frames put the drawing where it is, and
            // moving the body up grew the box and the model with it.
            top: 40.0,
            right: 22.0,
            bottom: 22.0,
            left: card_left,
        })
        .style(|_t: &Theme| {
            if std::env::var("PROTO_FLAT").is_ok() {
                return container::Style::default();
            }
            container::Style {
                background: Some(Background::Color(Color::from_rgba(
                    25.0 / 255.0,
                    27.0 / 255.0,
                    32.0 / 255.0,
                    0.35,
                ))),
                border: Border { radius: 18.0.into(), ..Default::default() },
                ..Default::default()
            }
        });

        let mut layers: Vec<Element<'_, Msg>> = Vec::new();
        // The photograph is gone. His instruction: the window is one flat fill, no
        // glass and nothing standing in for it - a picture behind the page left a
        // lighter strip at every margin, and a strip at a margin is a frame. The
        // sharp and baked layers stay built but are not pushed.
        // The photograph is not pushed: the page's own fill is the window. The
        // content container is what carries the page, so it is pushed as before.
        // No photograph anywhere: the window is either real acrylic over the desktop
        // or a solid colour from the theme. A transparent window with no glass behind
        // it renders black on Windows, so the solid fill is the guarantee - not an
        // image, and not black. An opaque window (PROTO_OPAQUE, the harness) keeps the
        // flat fill it already had.
        let transparent = std::env::var("PROTO_OPAQUE").is_err();
        if transparent && !glass_applied() {
            layers.push(
                container(Space::new().width(Length::Fill).height(Length::Fill))
                    .style(|_t: &Theme| container::Style {
                        background: Some(Background::Color(FLAT_SOLID)),
                        ..Default::default()
                    })
                    .into(),
            );
        }
        layers.push(card.into());
        // The band, over the card: it is the window's strip, so it is a layer of
        // the window, not a child of the padded card.
        layers.push(band_layer);
        if self.panel_open {
            // The rail's own column, exactly as wide as the panel draws. A Fill
            // container with Start alignment still let the panel be squeezed, and
            // every label was cut at the card's right edge.
            let rail = container(self.side_panel())
                // The panel's own rect: 348 wide, its content's height, floating
                // 22 in from the window's edge.
                .width(Length::Fixed(22.0 + rail::BOX_W))
                .height(Length::Shrink)
                .align_x(Alignment::Start)
                .align_y(Alignment::Start)
                // No face of its own. This container is a column and a clip, not a
                // surface: it paints the whole padded box, so its fill showed as a
                // second, wider panel behind the rail's own - a 22 px lip on the
                // window's edge and a 10 px one on the rail's right. The rail draws
                // the only panel (rail.rs, the measured glass).
                .clip(true)
                .padding(iced::Padding {
                    top: 22.0,
                    right: 0.0,
                    bottom: 0.0,
                    left: 22.0,
                });
            layers.push(rail.into());
        }
        let root: Element<'_, Msg> = Stack::with_children(layers)
            .width(Length::Fill)
            .height(Length::Fill)
            .into();
        self.window_fill(root)
    }

    /// The window's own face. Everything else is drawn over it, so no gutter, margin
    /// or corner can show anything that is not the page's fill - a lighter strip at
    /// an edge is what reads as a frame.
    fn window_fill<'a>(&self, inner: Element<'a, Msg>) -> Element<'a, Msg> {
        // The blurred desktop goes under the window's own face, and the face is
        // already translucent (rgba(18,19,22,.62)), so the blur shows through it
        // exactly as the reference's wallpaper shows through the sheets.
        if let Some(handle) = &self.bg {
            if std::env::var("PROTO_FLAT").is_err() {
                let photo = iced::widget::image(handle.clone())
                    .content_fit(iced::ContentFit::Cover)
                    .width(Length::Fill)
                    .height(Length::Fill);
                let face = container(inner)
                    .width(Length::Fill)
                    .height(Length::Fill)
                    .style(|_t: &Theme| container::Style {
                        background: Some(Background::Color(Color::from_rgba(
                            18.0 / 255.0,
                            19.0 / 255.0,
                            22.0 / 255.0,
                            0.25,
                        ))),
                        ..Default::default()
                    });
                return Stack::with_children(vec![photo.into(), face.into()])
                    .width(Length::Fill)
                    .height(Length::Fill)
                    .into();
            }
        }
        container(inner)
            .width(Length::Fill)
            .height(Length::Fill)
            .style(|_t: &Theme| container::Style {
                // The window is the glass: the frame's own rgba(18,19,22,.62). The
                // stills harness forces an opaque surface, and there the same colour
                // is painted solid so a screenshot has something to show.
                // The window is the glass: rgba(18,19,22,.62). PROTO_FLAT paints it
                // solid, which is the pre-glass look, one variable away.
                background: Some(Background::Color(if std::env::var("PROTO_FLAT").is_ok() {
                    hex(0x14, 0x15, 0x19)
                } else {
                    Color::from_rgba(18.0 / 255.0, 19.0 / 255.0, 22.0 / 255.0, 0.25)
                })),
                ..Default::default()
            })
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
                                    color: over_white(0.08),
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
        // A table wider than four columns used to switch to fixed 150 px cells
        // inside a horizontal scroller, which opened showing columns 2..n and put
        // column 1 off the edge - a comparison table missing its first column.
        // Every table now shares the width it has and wraps inside its cells.
        let wide = cols > 4;

        let mut body: Vec<Element<'static, Msg>> = Vec::new();
        let mut hcells: Vec<Element<'static, Msg>> = Vec::new();
        let mut hs: Vec<String> = header.clone();
        hs.resize(cols, String::new());
        if table_rtl {
            hs.reverse();
        }
        let n_h = hs.len();
        for (i, h) in hs.into_iter().enumerate() {
            let inner = self.md_inline(h, Color::from_rgba(1.0, 1.0, 1.0, 0.60), 11.0);
            // No fixed height: the header cell takes the height its own words need,
            // and the row takes the height of its tallest cell.
            let c = container(inner)
                .padding([8, 7])
                .align_y(iced::alignment::Vertical::Center);
            let c = c.width(Length::FillPortion(1));
            hcells.push(c.into());
            let _ = (i, n_h);
        }
        body.push(
            container(Row::with_children(hcells).width(Length::Fill))
                .width(Length::Fill)
                .style(|_t: &Theme| container::Style {
                    // Measured: the light panel read 2.92:1 over the plan's own
                    // lines and the lines cut through the numbers; .72 still let the
                    // plan's white lines through as a grey ghost, because a .76
                    // bubble under a .72 panel covers only .93. At .90 the worst
                    // pixel is 15.5:1 and the ghost is gone. Never lighter than .85.
                    background: Some(Background::Color(Color::from_rgba(
                        20.0 / 255.0,
                        20.0 / 255.0,
                        20.0 / 255.0,
                        ((0.90 + 0.055) / 1.055f32).powf(2.4),
                    ))),
                    border: Border {
                        radius: 10.0.into(),
                        width: 0.0,
                        color: Color::TRANSPARENT,
                    },
                    ..Default::default()
                })
                .into(),
        );
        // One rule under the header, full width: the spec's separator, not a box
        // around every cell.
        body.push(
            container(Space::new().height(1.0))
                .width(Length::Fill)
                .style(|_t: &Theme| container::Style {
                    background: Some(Background::Color(Color::from_rgba(1.0, 1.0, 1.0, 0.08))),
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
                let inner = self.md_inline(c, base, 13.0);
                // The 36 px box every cell used to sit in is what made a wrapped
                // cell overflow onto the row below: the text grew, the box did not.
                // The cell now sizes to its words, and the row to its tallest cell.
                let c = container(inner)
                    .padding([8, 7])
                    .align_y(iced::alignment::Vertical::Center);
                let c = c.width(Length::FillPortion(1));
                cells.push(c.into());
                let _ = (i, n_c);
            }
            body.push(
                container(
                    Row::with_children(cells)
                        .width(Length::Fill)
                        .align_y(Alignment::Start),
                )
                .width(Length::Fill)
                .into(),
            );
            // Between rows, never after the last one.
            if ri + 1 < rows.len() {
                body.push(
                    container(Space::new().height(1.0))
                        .width(Length::Fill)
                        .style(|_t: &Theme| container::Style {
                            background: Some(Background::Color(Color::from_rgba(
                                1.0, 1.0, 1.0, 0.05,
                            ))),
                            ..Default::default()
                        })
                        .into(),
                );
            }
        }
        // No horizontal scroller: a table that hides a column behind a scroll is a
        // table that answers with the wrong number for the wrong heading.
        Column::with_children(body).spacing(1).width(Length::Fill).into()
    }
}
