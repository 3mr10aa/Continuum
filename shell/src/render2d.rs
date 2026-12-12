//! 2D plan: the same model, cut at plan height, drawn as vectors on the canvas
//! widget. Crisp at any zoom because the lines are re-tessellated, not scaled.

use crate::geom::{PlanKind, PlanShape};
use iced::mouse;
use iced::widget::canvas::{self, Canvas, Frame, Geometry, Path, Program, Stroke, Text};
use iced::{Color, Point, Rectangle, Size};

pub const C_WALL: Color = Color::from_rgb(0.78, 0.82, 0.90);
pub const C_EDGE: Color = Color::from_rgb(0.47, 0.52, 0.61);
pub const C_COL: Color = Color::from_rgb(0.95, 0.72, 0.35);
pub const C_DOOR: Color = Color::from_rgb(0.35, 0.72, 0.68);
pub const C_WIN: Color = Color::from_rgb(0.40, 0.62, 0.95);
pub const C_INK: Color = Color::from_rgb(0.47, 0.52, 0.61);

#[derive(Debug)]
pub struct Plan {
    pub shapes: Vec<PlanShape>,
    pub center: [f32; 2],
    pub span: f32,
    /// model width and height in mm, so the plan fills a wide view too
    pub extents: [f32; 2],
    pub zoom: f32,
    pub pan: [f32; 2],
}

#[derive(Debug, Default)]
pub struct State {
    pub last: Option<Point>,
    pub dragging: bool,
}

impl Plan {
    fn to_screen(&self, p: [f32; 2], bounds: Rectangle) -> Point {
        let sx = bounds.width * 0.86 / self.extents[0].max(1.0);
        let sy = bounds.height * 0.86 / self.extents[1].max(1.0);
        let base = if self.extents[0] > 0.0 && self.extents[1] > 0.0 { sx.min(sy) } else { bounds.width.min(bounds.height) * 0.78 / self.span.max(1.0) };
        let s = base * self.zoom;
        Point::new(
            bounds.width / 2.0 + self.pan[0] + (p[0] - self.center[0]) * s,
            bounds.height / 2.0 + self.pan[1] - (p[1] - self.center[1]) * s,
        )
    }
}

impl<Message> Program<Message> for Plan {
    type State = State;

    fn update(
        &self,
        state: &mut Self::State,
        event: &canvas::Event,
        bounds: Rectangle,
        cursor: mouse::Cursor,
    ) -> Option<canvas::Action<Message>> {
        match event {
            canvas::Event::Mouse(iced::mouse::Event::ButtonPressed(mouse::Button::Left)) => {
                if cursor.is_over(bounds) {
                    state.dragging = true;
                    state.last = cursor.position();
                    return Some(canvas::Action::capture());
                }
            }
            canvas::Event::Mouse(iced::mouse::Event::ButtonReleased(mouse::Button::Left)) => {
                state.dragging = false;
                state.last = None;
                return Some(canvas::Action::capture());
            }
            canvas::Event::Mouse(iced::mouse::Event::CursorMoved { position }) => {
                if state.dragging {
                    if let Some(last) = state.last {
                        let _ = (position.x - last.x, position.y - last.y);
                    }
                    state.last = Some(*position);
                    return Some(canvas::Action::request_redraw().and_capture());
                }
            }
            _ => {}
        }
        None
    }

    fn draw(
        &self,
        _state: &Self::State,
        _renderer: &iced::Renderer,
        _theme: &iced::Theme,
        bounds: Rectangle,
        _cursor: mouse::Cursor,
    ) -> Vec<Geometry> {
        let mut frame = Frame::new(_renderer, bounds.size());
        for s in &self.shapes {
            if s.points.len() < 2 {
                continue;
            }
            let pts: Vec<Point> = s.points.iter().map(|p| self.to_screen(*p, bounds)).collect();
            let path = Path::new(|b| {
                b.move_to(pts[0]);
                for p in &pts[1..] {
                    b.line_to(*p);
                }
                b.close();
            });
            match s.kind {
                PlanKind::Wall => {
                    frame.fill(&path, C_WALL);
                    frame.stroke(&path, Stroke::default().with_color(C_EDGE).with_width(1.0));
                }
                PlanKind::Column => {
                    frame.fill(&path, C_COL);
                    frame.stroke(&path, Stroke::default().with_color(C_EDGE).with_width(1.0));
                }
                PlanKind::Door => {
                    frame.fill(&path, Color::from_rgb(0.05, 0.06, 0.09));
                    frame.stroke(&path, Stroke::default().with_color(C_DOOR).with_width(1.0));
                }
                PlanKind::Window => {
                    frame.fill(&path, Color::from_rgb(0.05, 0.06, 0.09));
                    frame.stroke(&path, Stroke::default().with_color(C_WIN).with_width(1.0));
                }
                PlanKind::Slab => frame.fill(&path, Color::from_rgb(0.10, 0.12, 0.16)),
            }
        }
        frame.fill_text(Text {
            content: "plan · section 1.2 m".to_string(),
            position: Point::new(12.0, bounds.height - 16.0),
            color: C_INK,
            size: 12.0.into(),
            ..Text::default()
        });
        vec![frame.into_geometry()]
    }

    fn mouse_interaction(&self, state: &Self::State, bounds: Rectangle, cursor: mouse::Cursor) -> mouse::Interaction {
        if state.dragging {
            mouse::Interaction::Grabbing
        } else if cursor.is_over(bounds) {
            mouse::Interaction::Grab
        } else {
            mouse::Interaction::default()
        }
    }
}

pub fn canvas_widget<Message>(plan: Plan) -> Canvas<Plan, Message> {
    Canvas::new(plan).width(iced::Length::Fill).height(iced::Length::Fill)
}
