//! The side rail, as a unit that knows nothing about the app.
//!
//! Every number here is from `continuum-rail-spec.md`, measured off the approved
//! frame: box 8/8, 200 wide, 519 of content, radius 22; header 36; search 30;
//! nine rows of 38 with 2 between; a rule; the account row 36. The icons are the
//! spec's own SVG geometry, stroked at 1.6 in a 24 box and drawn at 18 - not a
//! glyph from a font, which is what made them read wrong.
//!
//! The rail takes its items and which one is selected. It holds no page state and
//! knows no page names: a host builds `Rail`, maps `Msg`, and that is all.

use iced::widget::canvas::{self, Frame, Path, Stroke};
use iced::widget::{button, canvas as canvas_widget, container, row, text, text_input, Column, Space};
use iced::{Alignment, Border, Color, Element, Length, Point, Rectangle, Renderer, Theme};

/// The runtime blends in linear space and the spec's alphas are sRGB, so every
/// alpha that means "this much white over the backdrop" is converted once here.
/// Without it a .06 field reads as a bright grey block - which is exactly what
/// it did.
pub fn white(a: f32) -> Color {
    let lin = ((a + 0.055) / 1.055).powf(2.4);
    Color::from_rgba(1.0, 1.0, 1.0, lin)
}

// ---- the spec's numbers, in CSS px -----------------------------------------
pub const BOX_TOP: f32 = 8.0;
pub const BOX_LEFT: f32 = 8.0;
// The panel's own width, measured off the approved frame at 1600x1000: the panel
// runs from 19 to 203, so 184 wide. It used to be 348, which was read off the
// wrong edge and made the rail twice the width of the frame's own.
pub const BOX_W: f32 = 184.0;
pub const BOX_H: f32 = 519.0;
pub const BOX_RADIUS: f32 = 16.0;
pub const PAD_Y: f32 = 12.0;
pub const PAD_X: f32 = 10.0;
pub const HEADER_H: f32 = 36.0;
pub const SEARCH_H: f32 = 26.0;
pub const ROW_H: f32 = 38.0;
pub const ROW_GAP: f32 = 2.0;
pub const ROW_RADIUS: f32 = 10.0;
pub const ROW_PAD_X: f32 = 9.0;
pub const ICON: f32 = 15.0;
pub const ICON_GAP: f32 = 8.0;
pub const ACCOUNT_H: f32 = 32.0;
pub const ICON_OPACITY: f32 = 0.88;

/// The nine icons, as the spec draws them: a 24-unit box, stroked, no fill.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Icon {
    Search,
    Chat,
    Grid,
    Core,
    Report,
    Key,
    Cols,
    Log,
    Sliders,
    Info,
    // The send bar's two controls, drawn here so they are real glyphs and not
    // characters standing in for them.
    Mic,
    Plus,
    Eye,
    // The rail's way out. It was the character U+2715, and the face the shell
    // loads has no such glyph, so the button drew as an empty tile and the
    // window had no visible way to close. Drawn, it cannot go missing again.
    Close,
}

/// A 16 px icon for the send bar: the same 24-unit grid the rail uses.
pub fn glyph(icon: Icon, ink: Color, size: f32) -> Element<'static, crate::Msg> {
    // The canvas never emits, so the mapping is only what the type needs.
    let canvas = canvas_widget(IconCanvas { icon, ink })
        .width(Length::Fixed(size))
        .height(Length::Fixed(size));
    Element::new(canvas).map(|m: Msg| match m {
            Msg::Select(i) => crate::Msg::Tab(i),
            Msg::Query(q) => crate::Msg::RailQuery(q),
        Msg::Close => crate::Msg::PanelToggle,
        Msg::Quit => crate::Msg::Close,
    })
}

/// One row: its name and its mark. The rail never asks what the row opens.
#[derive(Clone, Debug)]
pub struct Item {
    pub label: String,
    pub icon: Icon,
}

#[derive(Clone, Debug)]
pub enum Msg {
    Select(usize),
    Query(String),
    Close,
    /// The way out of the window, from the header's ✕.
    Quit,
}

pub struct Rail {
    pub items: Vec<Item>,
    pub selected: usize,
    pub query: String,
    pub rtl: bool,
    /// Who is signed in, printed after «محلي» in the account row.
    pub account: String,
}

impl Rail {
    pub fn new(items: Vec<Item>, selected: usize) -> Self {
        Self {
            items,
            selected,
            query: String::new(),
            rtl: true,
            account: String::new(),
        }
    }

    pub fn view(self) -> Element<'static, Msg> {
        let mut rows: Vec<Element<'_, Msg>> = Vec::new();

        // Header 36: the mark, the wordmark, the way out.
        // The real mark: the designer's SVG, rasterised at 256 and drawn at the
        // size the rail had, so the row's geometry does not move.
        let mark = iced::widget::image(iced::widget::image::Handle::from_bytes(
            include_bytes!("../assets/mark.png").as_slice().to_vec(),
        ))
        .width(Length::Fixed(15.0))
        .height(Length::Fixed(15.0))
        .content_fit(iced::ContentFit::Contain);
        let word = text("كونتينيوم").size(12.5).color(Color::from_rgb(0.949, 0.953, 0.961));
        // The frame keeps the mark and the wordmark at the start of the header and
        // the way out at the far end, in both directions: nothing is mirrored.
        // The way out is drawn, not typed: an older header used the character
        // U+2715 and the face the shell loads has no such glyph, so the tile came
        // out empty. The window draws its own chrome, so this is the only visible
        // way out and it cannot depend on a font.
        let close = button(
            container(canvas_widget(IconCanvas { icon: Icon::Close, ink: white(0.70) }))
                .width(Length::Fill)
                .height(Length::Fill)
                .center_x(Length::Fill)
                .center_y(Length::Fill),
        )
        .padding(0)
        .width(Length::Fixed(22.0))
        .height(Length::Fixed(22.0))
        .style(|_t: &Theme, s: button::Status| button::Style {
            background: Some(iced::Background::Color(if matches!(s, button::Status::Hovered) {
                white(0.055)
            } else {
                white(0.030)
            })),
            border: Border { radius: 7.0.into(), ..Default::default() },
            ..Default::default()
        })
        .on_press(Msg::Quit);
        let head_row = row![
            mark,
            Space::new().width(8.0),
            word,
            Space::new().width(Length::Fill),
            close
        ];
        rows.push(
            container(head_row.align_y(Alignment::Center))
                .width(Length::Fill)
                .height(Length::Fixed(HEADER_H))
                .padding([0.0, 6.0])
                .align_y(iced::alignment::Vertical::Center)
                .into(),
        );

        // Search 30, LTR: the lens sits on the left and the text after it.
        // LTR, and the lens sits on the left with the text after it - the frame's
        // order, which mirrors nothing.
        let lens = canvas_widget(IconCanvas { icon: Icon::Search, ink: white(0.58) })
            .width(Length::Fixed(12.0))
            .height(Length::Fixed(12.0));
        let field = text_input("ابحث…", &self.query)
            .on_input(Msg::Query)
            .size(12.0)
            .padding(0)
            .style(|_t: &Theme, _s| text_input::Style {
                background: iced::Background::Color(Color::TRANSPARENT),
                border: Border { radius: 0.0.into(), width: 0.0, color: Color::TRANSPARENT },
                icon: white(0.58),
                placeholder: white(0.58),
                value: white(0.86),
                selection: Color::from_rgba(0.65, 0.55, 0.98, 0.30),
            });
        let search = container(
            row![lens, Space::new().width(6.0), field]
                .align_y(Alignment::Center)
                .width(Length::Fill),
        )
        .width(Length::Fill)
        .height(Length::Fixed(SEARCH_H))
        .align_y(iced::alignment::Vertical::Center)
        .padding([0.0, 9.0])
        .style(|_t: &Theme| container::Style {
            background: Some(iced::Background::Color(white(0.070))),
            border: Border {
                radius: 8.0.into(),
                width: 1.0,
                color: white(0.080),
            },
            ..Default::default()
        });
        rows.push(Space::new().height(Length::Fixed(4.0)).into());
        rows.push(search.into());
        rows.push(Space::new().height(Length::Fixed(10.0)).into());

        // Rows: 38 tall, 12 radius, 10 of side padding, 2 between.
        for (i, item) in self.items.iter().enumerate() {
            let on = i == self.selected;
            let ink = if on {
                Color::from_rgb(0.88, 0.89, 0.91)
            } else {
                white(0.44)
            };
            // The icons carry more light than the labels: measured off the frame,
            // the clock and the sliders peak at 128 where the label ink peaks at 112.
            let icon_ink = if on {
                Color::from_rgb(0.88, 0.89, 0.91)
            } else {
                white(0.70)
            };
            let icon = canvas_widget(IconCanvas { icon: item.icon, ink: icon_ink })
                .width(Length::Fixed(ICON))
                .height(Length::Fixed(ICON));
            let label = text(item.label.clone()).size(13.0).color(ink);
            let inner: Element<'_, Msg> = if self.rtl {
                row![Space::new().width(Length::Fill), label, Space::new().width(ICON_GAP), icon]
                    .align_y(Alignment::Center)
                    .into()
            } else {
                row![icon, Space::new().width(ICON_GAP), label, Space::new().width(Length::Fill)]
                    .align_y(Alignment::Center)
                    .into()
            };
            rows.push(
                button(
                    container(inner)
                        .width(Length::Fill)
                        .height(Length::Fill)
                        .align_y(iced::alignment::Vertical::Center)
                        .padding([0.0, ROW_PAD_X]),
                )
                    .padding(0)
                    .width(Length::Fill)
                    .height(Length::Fixed(ROW_H))
                    .style(move |_t: &Theme, s: button::Status| button::Style {
                        background: if on {
                            Some(iced::Background::Gradient(iced::Gradient::Linear(
                                iced::gradient::Linear::new(iced::Radians(1.5708))
                                    .add_stop(0.0, white(0.130))
                                    .add_stop(1.0, white(0.080)),
                            )))
                        } else if matches!(s, button::Status::Hovered) {
                            Some(iced::Background::Color(white(0.04)))
                        } else {
                            None
                        },
                        border: Border {
                            radius: ROW_RADIUS.into(),
                            width: if on { 1.0 } else { 0.0 },
                            color: white(0.090),
                        },
                        ..Default::default()
                    })
                    .on_press(Msg::Select(i))
                    .into(),
            );
            if i + 1 < self.items.len() {
                rows.push(Space::new().height(Length::Fixed(ROW_GAP)).into());
            }
        }

        // The rule, then the account row: the dot before the name, on the left.
        rows.push(Space::new().height(Length::Fixed(10.0)).into());
        rows.push(
            container(Space::new().width(Length::Fill).height(1))
                .style(|_t: &Theme| container::Style {
                    background: Some(iced::Background::Color(white(0.035))),
                    ..Default::default()
                })
                .into(),
        );
        rows.push(Space::new().height(Length::Fixed(10.0)).into());
        // One avatar, 24 across, blue at the top and periwinkle at the bottom, with
        // the name after it - the frame's own reading of who is signed in.
        // The sweep is drawn in a canvas: a container gradient background comes out black
        // in this renderer, and Handle::from_pixels does not exist in this iced version.
        let dot = canvas_widget(AvatarCanvas)
            .width(Length::Fixed(23.0))
            .height(Length::Fixed(23.0));
        // The dot comes first in the row, so it reads on the left before the name
        // in both directions - which is where the frame puts it.
        // Three runs, not one string: shaped together, the Latin name and the Arabic
        // sit on top of each other, and the frame has them apart.
        let account = row![
            dot,
            Space::new().width(10.0),
            text("محلي").size(11.0).color(white(0.55)),
            Space::new().width(5.0),
            text("·").size(11.0).color(white(0.26)),
            Space::new().width(5.0),
            text(self.account.clone()).size(11.0).color(white(0.34)),
            Space::new().width(Length::Fill)
        ];
        rows.push(
            container(account.align_y(Alignment::Center))
                .width(Length::Fill)
                .height(Length::Fixed(ACCOUNT_H))
                .align_y(iced::alignment::Vertical::Center)
                .padding([0.0, 6.0])
                .into(),
        );

        let boxed = container(Column::with_children(rows).width(Length::Fill))
            .width(Length::Fixed(BOX_W))
            .padding([PAD_Y, PAD_X])
            .style(|_t: &Theme| container::Style {
                // The measured glass: rgba(24,24,24,.78), and no shadow at all.
                // No rim and no glint: Amr's rule. The panel is a fill, and the line
                // on its top edge read as a white bar over the sidebar.
                // The frame's panel: the measured glass, a hairline rim, and a
                // gradient that is a touch lighter at the top. Without the rim the
                // panel's edge dissolved into the page.
                background: Some(iced::Background::Gradient(iced::Gradient::Linear(
                    iced::gradient::Linear::new(iced::Radians(1.5708))
                        .add_stop(0.0, Color::from_rgba(0.118, 0.118, 0.118, 0.74))
                        .add_stop(1.0, Color::from_rgba(0.086, 0.086, 0.086, 0.72)),
                ))),
                border: Border {
                    radius: BOX_RADIUS.into(),
                    width: 1.0,
                    color: white(0.07),
                },
                // No shadow: the measured glass has none.
                shadow: iced::Shadow {
                    color: Color::from_rgba(0.0, 0.0, 0.0, 0.0),
                    offset: iced::Vector::new(0.0, 0.0),
                    blur_radius: 0.0,
                },
                ..Default::default()
            });
        // The 2px highlight the glass carries on its top edge only, inset past
        // the corner radius. Nothing on the sides and nothing on the bottom.
        let glint: Element<'_, Msg> =
            container(Space::new().width(Length::Fill).height(Length::Fixed(2.0)))
                .width(Length::Fill)
                .padding(iced::Padding {
                    top: 1.0,
                    right: BOX_RADIUS,
                    bottom: 0.0,
                    left: BOX_RADIUS,
                })
                .style(|_t: &Theme| container::Style {
                    background: Some(iced::Background::Color(white(0.08))),
                    border: Border { radius: 1.0.into(), ..Default::default() },
                    ..Default::default()
                })
                .into();
        let _ = &glint;
        iced::widget::Stack::new()
            .push(boxed)
            .push(
                container(Space::new().width(0).height(0))
                    .width(Length::Fill)
                    .height(Length::Fill)
                    .align_y(iced::alignment::Vertical::Top),
            )
            .into()
    }
}

/// The signed-in avatar: a disc filled with a vertical sweep, blue at the top and
/// periwinkle at the bottom. A container background gradient comes out black in
/// this renderer, so the disc is drawn row by row here instead.
struct AvatarCanvas;

impl canvas::Program<Msg> for AvatarCanvas {
    type State = ();

    fn draw(
        &self,
        _state: &Self::State,
        renderer: &Renderer,
        _theme: &Theme,
        bounds: Rectangle,
        _cursor: iced::mouse::Cursor,
    ) -> Vec<canvas::Geometry> {
        let mut frame = Frame::new(renderer, bounds.size());
        // One pixel at a time, with coverage from a 4x4 sample, and the colour taken
        // from the frame's own sweep: it runs on the diagonal (top-left cyan, bottom-
        // right periwinkle), which is why a vertical gradient measured 10-25 off
        // across the width. Constants are the least-squares fit of the frame's disc.
        let n = 23usize;
        let r = n as f32 / 2.0;
        for j in 0..n {
            for i in 0..n {
                let mut cov = 0.0f32;
                for sy in 0..4 {
                    for sx in 0..4 {
                        let px = i as f32 + (sx as f32 + 0.5) / 4.0 - r;
                        let py = j as f32 + (sy as f32 + 0.5) / 4.0 - r;
                        if px * px + py * py <= r * r {
                            cov += 1.0 / 16.0;
                        }
                    }
                }
                if cov <= 0.0 {
                    continue;
                }
                let cx = i as f32 + 0.5 - r;
                let cy = j as f32 + 0.5 - r;
                let col = Color {
                    r: ((120.1 + 0.98 * cx + 0.98 * cy) / 255.0).clamp(0.0, 1.0),
                    g: ((158.7 - 1.57 * cx - 1.58 * cy) / 255.0).clamp(0.0, 1.0),
                    b: ((209.2 + 0.18 * cx + 0.16 * cy) / 255.0).clamp(0.0, 1.0),
                    a: cov,
                };
                frame.fill_rectangle(
                    Point::new(i as f32, j as f32),
                    iced::Size::new(1.0, 1.0),
                    col,
                );
            }
        }
        vec![frame.into_geometry()]
    }
}

/// The product mark: a C, drawn as short arcs so the stroke can sweep from the
/// cyan at its top to the violet at its foot. The frame carries the real artwork
/// as an asset; this is the closest a drawn shape gets to it.
#[allow(dead_code)]
struct MarkCanvas;

impl canvas::Program<Msg> for MarkCanvas {
    type State = ();

    fn draw(
        &self,
        _state: &Self::State,
        renderer: &Renderer,
        _theme: &Theme,
        bounds: Rectangle,
        _cursor: iced::mouse::Cursor,
    ) -> Vec<canvas::Geometry> {
        let mut frame = Frame::new(renderer, bounds.size());
        let s = bounds.width / 18.0;
        let c = Point::new(9.0 * s, 9.0 * s);
        let r = 5.6 * s;
        let w = 3.1 * s;
        let (a0, a1) = (55.0f32.to_radians(), 305.0f32.to_radians());
        let stops = [
            (0.0, Color::from_rgb(0.435, 0.847, 0.894)), // cyan, at the top
            (0.5, Color::from_rgb(0.306, 0.561, 0.902)), // blue, on the way round
            (1.0, Color::from_rgb(0.545, 0.373, 0.878)), // violet, at the foot
        ];
        let colour = |t: f32| -> Color {
            let mut out = stops[0].1;
            for pair in stops.windows(2) {
                let (t0, c0) = pair[0];
                let (t1, c1) = pair[1];
                if t >= t0 && t <= t1 {
                    let k = ((t - t0) / (t1 - t0)).clamp(0.0, 1.0);
                    out = Color {
                        r: c0.r + (c1.r - c0.r) * k,
                        g: c0.g + (c1.g - c0.g) * k,
                        b: c0.b + (c1.b - c0.b) * k,
                        a: 1.0,
                    };
                }
            }
            out
        };
        let n = 28;
        for i in 0..n {
            let t0 = i as f32 / n as f32;
            let t1 = (i + 1) as f32 / n as f32;
            let p0 = Point::new(
                c.x + r * (a0 + (a1 - a0) * t0).cos(),
                c.y + r * (a0 + (a1 - a0) * t0).sin(),
            );
            let p1 = Point::new(
                c.x + r * (a0 + (a1 - a0) * t1).cos(),
                c.y + r * (a0 + (a1 - a0) * t1).sin(),
            );
            frame.stroke(
                &Path::line(p0, p1),
                Stroke {
                    width: w,
                    style: canvas::Style::Solid(colour(t0)),
                    line_cap: iced::widget::canvas::LineCap::Round,
                    line_join: iced::widget::canvas::LineJoin::Round,
                    line_dash: canvas::LineDash::default(),
                },
            );
        }
        vec![frame.into_geometry()]
    }
}

/// One icon: the spec's geometry in a 24-unit box, stroked at 1.6 and scaled to
/// whatever box the widget is given.
struct IconCanvas {
    icon: Icon,
    ink: Color,
}

impl canvas::Program<Msg> for IconCanvas {
    type State = ();

    fn draw(
        &self,
        _state: &Self::State,
        renderer: &Renderer,
        _theme: &Theme,
        bounds: Rectangle,
        _cursor: iced::mouse::Cursor,
    ) -> Vec<canvas::Geometry> {
        let mut frame = Frame::new(renderer, bounds.size());
        let s = bounds.width / 24.0;
        let stroke = Stroke {
            // The frame's icon strokes are a touch heavier than the spec's 1.3.
            width: 1.55 * s,
            style: canvas::Style::Solid(self.ink),
            line_cap: iced::widget::canvas::LineCap::Round,
            line_join: iced::widget::canvas::LineJoin::Round,
            line_dash: canvas::LineDash::default(),
        };
        let p = |x: f32, y: f32| Point::new(x * s, y * s);
        fn line(frame: &mut Frame, s: f32, st: &Stroke, a: (f32, f32), b: (f32, f32)) {
            frame.stroke(
                &Path::line(Point::new(a.0 * s, a.1 * s), Point::new(b.0 * s, b.1 * s)),
                st.clone(),
            );
        }
        fn poly(frame: &mut Frame, s: f32, st: &Stroke, pts: &[(f32, f32)], closed: bool) {
            let path = Path::new(|b| {
                if let Some((x, y)) = pts.first() {
                    b.move_to(Point::new(x * s, y * s));
                }
                for (x, y) in pts.iter().skip(1) {
                    b.line_to(Point::new(x * s, y * s));
                }
                if closed {
                    b.close();
                }
            });
            frame.stroke(&path, st.clone());
        }
        fn rounded(frame: &mut Frame, s: f32, st: &Stroke, x: f32, y: f32, w: f32, h: f32, r: f32) {
            let path = Path::rounded_rectangle(
                Point::new(x * s, y * s),
                iced::Size::new(w * s, h * s),
                r.into(),
            );
            frame.stroke(&path, st.clone());
        }
        fn circle(frame: &mut Frame, s: f32, st: &Stroke, cx: f32, cy: f32, r: f32) {
            frame.stroke(&Path::circle(Point::new(cx * s, cy * s), r * s), st.clone());
        }

        match self.icon {
            // A microphone: the capsule body, the yoke, the stem and the foot.
            Icon::Mic => {
                rounded(&mut frame, s, &stroke, 9.0, 3.0, 6.0, 11.0, 3.0);
                let yoke = Path::new(|b| {
                    b.move_to(p(5.5, 11.0));
                    b.line_to(p(5.5, 12.0));
                    b.arc(iced::widget::canvas::path::Arc {
                        center: p(12.0, 12.0),
                        radius: 6.5 * s,
                        start_angle: iced::Radians(std::f32::consts::PI),
                        end_angle: iced::Radians(0.0),
                    });
                    b.line_to(p(18.5, 11.0));
                });
                frame.stroke(&yoke, stroke.clone());
                line(&mut frame, s, &stroke, (12.0, 18.5), (12.0, 21.0));
                line(&mut frame, s, &stroke, (9.0, 21.0), (15.0, 21.0));
            }
            // An eye: two arcs meeting at the corners, and the pupil.
            Icon::Eye => {
                let lid = Path::new(|b| {
                    b.move_to(p(3.0, 12.0));
                    b.arc(iced::widget::canvas::path::Arc {
                        center: p(12.0, 12.0),
                        radius: 9.0 * s,
                        start_angle: iced::Radians(std::f32::consts::PI),
                        end_angle: iced::Radians(0.0),
                    });
                    b.arc(iced::widget::canvas::path::Arc {
                        center: p(12.0, 12.0),
                        radius: 9.0 * s,
                        start_angle: iced::Radians(0.0),
                        end_angle: iced::Radians(std::f32::consts::PI),
                    });
                });
                frame.stroke(&lid, stroke.clone());
                circle(&mut frame, s, &stroke, 12.0, 12.0, 3.2);
            }
            // A plus: two strokes of the same length, meeting at the centre.
            Icon::Plus => {
                line(&mut frame, s, &stroke, (12.0, 4.5), (12.0, 19.5));
                line(&mut frame, s, &stroke, (4.5, 12.0), (19.5, 12.0));
            }
            // A bubble with a tail; the tail is the one place the spec uses a
            // curve, and it is drawn as the same two segments the path names.
            Icon::Search => {
                circle(&mut frame, s, &stroke, 10.5, 10.5, 6.2);
                line(&mut frame, s, &stroke, (15.2, 15.2), (20.0, 20.0));
            }
            Icon::Chat => {
                rounded(&mut frame, s, &stroke, 4.0, 4.0, 16.0, 12.0, 3.0);
                poly(&mut frame, s, &stroke, &[(8.0, 16.0), (8.0, 20.0), (12.5, 16.0)], false);
            }
            Icon::Grid => {
                rounded(&mut frame, s, &stroke, 3.5, 3.5, 7.0, 7.0, 2.0);
                rounded(&mut frame, s, &stroke, 13.5, 3.5, 7.0, 7.0, 2.0);
                rounded(&mut frame, s, &stroke, 3.5, 13.5, 7.0, 7.0, 2.0);
                rounded(&mut frame, s, &stroke, 13.5, 13.5, 7.0, 7.0, 2.0);
            }
            Icon::Core => {
                poly(
                    &mut frame,
                    s,
                    &stroke,
                    &[
                        (12.0, 2.8),
                        (20.2, 7.5),
                        (20.2, 16.9),
                        (12.0, 21.2),
                        (3.8, 16.9),
                        (3.8, 7.5),
                    ],
                    true,
                );
                line(&mut frame, s, &stroke, (12.0, 12.2), (12.0, 21.2));
                line(&mut frame, s, &stroke, (3.8, 7.5), (12.0, 12.2));
                line(&mut frame, s, &stroke, (12.0, 12.2), (20.2, 7.5));
            }
            Icon::Report => {
                rounded(&mut frame, s, &stroke, 5.0, 3.4, 14.0, 17.2, 2.6);
                line(&mut frame, s, &stroke, (8.6, 8.4), (15.4, 8.4));
                line(&mut frame, s, &stroke, (8.6, 12.0), (15.4, 12.0));
                line(&mut frame, s, &stroke, (8.6, 15.6), (12.8, 15.6));
            }
            Icon::Key => {
                circle(&mut frame, s, &stroke, 8.0, 12.0, 3.4);
                line(&mut frame, s, &stroke, (11.4, 12.0), (20.5, 12.0));
                line(&mut frame, s, &stroke, (17.4, 12.0), (17.4, 15.0));
                line(&mut frame, s, &stroke, (20.0, 12.0), (20.0, 14.2));
            }
            Icon::Cols => {
                rounded(&mut frame, s, &stroke, 3.4, 4.2, 4.6, 15.6, 1.7);
                rounded(&mut frame, s, &stroke, 9.7, 4.2, 4.6, 15.6, 1.7);
                rounded(&mut frame, s, &stroke, 16.0, 4.2, 4.6, 15.6, 1.7);
            }
            Icon::Log => {
                circle(&mut frame, s, &stroke, 12.0, 12.0, 8.4);
                line(&mut frame, s, &stroke, (12.0, 7.4), (12.0, 12.0));
                line(&mut frame, s, &stroke, (12.0, 12.0), (15.3, 13.9));
            }
            Icon::Sliders => {
                line(&mut frame, s, &stroke, (4.0, 8.2), (13.6, 8.2));
                line(&mut frame, s, &stroke, (18.2, 8.2), (20.5, 8.2));
                circle(&mut frame, s, &stroke, 15.8, 8.2, 2.2);
                line(&mut frame, s, &stroke, (4.0, 15.8), (7.2, 15.8));
                line(&mut frame, s, &stroke, (11.6, 15.8), (20.5, 15.8));
                circle(&mut frame, s, &stroke, 9.2, 15.8, 2.2);
            }
            Icon::Info => {
                circle(&mut frame, s, &stroke, 12.0, 12.0, 8.6);
                line(&mut frame, s, &stroke, (12.0, 11.2), (12.0, 16.4));
                frame.fill(&Path::circle(p(12.0, 7.9), 0.95 * s), self.ink);
            }
            Icon::Close => {
                line(&mut frame, s, &stroke, (7.8, 7.8), (16.2, 16.2));
                line(&mut frame, s, &stroke, (16.2, 7.8), (7.8, 16.2));
            }
        }
        vec![frame.into_geometry()]
    }
}
