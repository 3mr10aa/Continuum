//! The model page: one scene, two views, one toolbar. Everything the shell
//! needs from the render engine is here; main.rs only places `view()`.

use crate::geom::{self, Camera, PlanShape, Scene};
use crate::render2d::{self, Plan};
use crate::render3d;
use iced::widget::shader::Shader;
use iced::widget::{button, column, container, row, text, Space};
use iced::{Element, Length};
use std::sync::Arc;

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Mode {
    Plan,
    Three,
}

#[derive(Debug)]
pub struct ModelView {
    pub scene: Option<Arc<Scene>>,
    pub plan: Vec<PlanShape>,
    pub camera: Camera,
    pub plan_center: [f32; 2],
    pub plan_span: f32,
    pub plan_extents: [f32; 2],
    /// Bumped by "fit" so the 3D view refits on the next frame.
    pub generation: u64,
    pub mode: Mode,
    pub plan_zoom: f32,
    pub status: String,
    pub loading: bool,
    /// The model's own levels, id and elevation, in the order the engine gave them.
    pub levels: Vec<(String, f32)>,
    /// Every element as the file carries it, for the details panel.
    pub elements: Vec<geom::ElementRec>,
    /// The parsed model itself, so the plan can be rebuilt for another level.
    pub parsed: Option<geom::Model>,
    /// The level the plan is drawn at.
    pub plan_level: String,
}

impl Default for ModelView {
    fn default() -> Self {
        let mut v = Self {
            scene: None,
            plan: Vec::new(),
            camera: Camera {
                target: [0.0; 3],
                distance: 20000.0,
                yaw: -1.05,
                pitch: 0.55,
                fov_deg: 42.0,
            },
            plan_center: [0.0, 0.0],
            plan_span: 1.0,
            plan_extents: [1.0, 1.0],
            generation: 0,
            mode: Mode::Three,
            plan_zoom: 1.0,
            status: String::new(),
            loading: false,
            levels: Vec::new(),
            elements: Vec::new(),
            parsed: None,
            plan_level: String::new(),
        };
        // Test hook: PROTO_MODEL=<canonical json> opens a model at start so the
        // renderer can be checked without a click. Harmless when unset.
        if let Ok(path) = std::env::var("PROTO_MODEL") {
            if let Ok(text) = std::fs::read_to_string(&path) {
                if let Ok(value) = serde_json::from_str::<serde_json::Value>(&text) {
                    let _ = v.load(&value);
                }
            }
        }
        v
    }
}

#[derive(Debug, Clone)]
pub enum Msg {
    Mode(Mode),
    Fit,
    Zoom(f32),
    Loaded(Result<serde_json::Value, String>),
}

impl ModelView {
    /// canonical-bim/1 JSON (the geometry route's body) -> one scene + one plan.
    pub fn load(&mut self, value: &serde_json::Value) -> Result<(), String> {
        let model = crate::model_json::parse(value)?;
        let scene = geom::build_scene(&model);
        if scene.indices.is_empty() {
            return Err("النموذج وصل فاضي: مفيش حوائط ولا أعمدة".to_string());
        }
        self.status = format!(
            "{} حائط · {} فتحة · {} عمود · {} مثلث",
            model.walls.len(),
            model.openings.len(),
            model.columns.len(),
            scene.triangles()
        );
        self.camera = Camera::for_scene(&scene);
        // The plan is one level, not all of them: the lowest by default.
        self.plan_level = model
            .levels
            .iter()
            .min_by(|a, b| a.elevation.partial_cmp(&b.elevation).unwrap_or(std::cmp::Ordering::Equal))
            .map(|l| l.id.clone())
            .unwrap_or_default();
        self.plan = geom::build_plan(&model, &self.plan_level);
        self.parsed = Some(model.clone());
        self.plan_center = [scene.center()[0], scene.center()[1]];
        self.plan_span = scene.span().max(1.0);
        self.plan_extents = [
            (scene.bbox_max[0] - scene.bbox_min[0]).max(1.0),
            (scene.bbox_max[1] - scene.bbox_min[1]).max(1.0),
        ];
        self.generation += 1;
        self.levels = model.levels.iter().map(|l| (l.name.clone(), l.elevation)).collect();
        self.elements = model.elements.clone();
        self.plan_zoom = 1.0;
        self.scene = Some(Arc::new(scene));
        Ok(())
    }

    pub fn update(&mut self, msg: Msg) {
        match msg {
            Msg::Mode(m) => self.mode = m,
            Msg::Fit => {
                if let Some(s) = &self.scene {
                    self.camera = Camera::for_scene(s);
                    self.plan_zoom = 1.0;
                    self.generation += 1;
                }
            }
            Msg::Zoom(z) => self.plan_zoom = (self.plan_zoom * z).clamp(0.2, 40.0),
            Msg::Loaded(Ok(v)) => {
                self.loading = false;
                match self.load(&v) {
                    Ok(()) => {}
                    Err(e) => self.status = e,
                }
            }
            Msg::Loaded(Err(e)) => {
                self.loading = false;
                self.status = e;
            }
        }
    }

    pub fn view(&self) -> Element<'_, Msg> {
        let Some(scene) = self.scene.clone() else {
            return container(text("لا نموذج مفتوح").size(12.0))
                .padding(12)
                .into();
        };

        let tab = |label: &'static str, mode: Mode| {
            let on = self.mode == mode;
            button(text(label).size(12.0))
                .padding([4, 12])
                .style(if on { iced::widget::button::primary } else { iced::widget::button::secondary })
                .on_press(Msg::Mode(mode))
        };
        let bar = row![
            tab("3D", Mode::Three),
            tab("2D", Mode::Plan),
            Space::new().width(8.0),
            button(text("ملاءمة").size(12.0))
                .padding([4, 10])
                .style(iced::widget::button::secondary)
                .on_press(Msg::Fit),
            Space::new().width(Length::Fill),
            text(self.status.clone()).size(11.0),
        ]
        .spacing(6)
        .align_y(iced::Alignment::Center);

        let body: Element<'_, Msg> = match self.mode {
            Mode::Three => Shader::new(render3d::View {
                // The engine's own view keeps the frame's solid look.
                solid: true,
                hidden: Vec::new(),
                elevs: self.levels.iter().map(|(_, e)| *e).collect(),
                sel: 0,
                scene,
                camera: self.camera.clone(),
                generation: self.generation,
            })
            .width(Length::Fill)
            .height(Length::Fill)
            .into(),
            Mode::Plan => render2d::silent_widget(Plan {
                hover: None,
                // The silent widget is the pre-model placeholder; it has no
                // control, so it never shows the extra layers.
                details: 0.0,
                shapes: self.plan.clone(),
                center: self.plan_center,
                span: self.plan_span,
                extents: self.plan_extents,
                zoom: self.plan_zoom,
                pan: [0.0, 0.0],
            })
            .into(),
        };

        container(column![bar, body].spacing(6))
            .width(Length::Fill)
            .height(Length::Fill)
            .padding(8)
            .into()
    }
}
