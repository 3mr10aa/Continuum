//! The solid's camera.
//!
//! The model's own camera (`geom::Camera`) plus the four things a page adds on top: a zoom
//! that sits over the fitted distance, a pivot the model turns around, a switch for the
//! faces, and a row of levels the person can take off one by one.
//!
//! The four presets are the four a drafter presses and expects to be exact, not approximate:
//! top looks straight down, front and back look along the building's own axes, and solid is
//! the axonometric the project has drawn since the first frame (-1.05 yaw, 0.55 pitch). A
//! preset that lands "near" front is a preset nobody can use to check a wall against a plan.

use crate::core::geom::{Camera, Scene};

#[derive(Debug, Clone, Copy, PartialEq)]
struct Shot3 {
    target: [f32; 3],
    distance: f32,
    yaw: f32,
    pitch: f32,
    zoom: f32,
}

const DEPTH: usize = 40;

/// Straight down, a hair off the pole so the camera's own right and up axes stay defined.
const PITCH_TOP: f32 = 1.5707;
const YAW_SOLID: f32 = -1.05;
const PITCH_SOLID: f32 = 0.55;

#[derive(Debug, Clone)]
pub struct View3D {
    pub cam: Camera,
    /// On top of the fitted distance: one is the view the fit gave.
    pub zoom: f32,
    /// Levels the person switched off, by index into the sheet's own level list.
    pub hidden: Vec<bool>,
    /// Faces, or only the edges. The toggle is Shift+S on the page.
    pub solid: bool,
    stack: Vec<Shot3>,
    redo: Vec<Shot3>,
}

impl View3D {
    pub fn new(scene: &Scene, levels: usize) -> Self {
        View3D {
            cam: Camera::for_scene(scene),
            zoom: 1.0,
            hidden: vec![false; levels],
            solid: true,
            stack: Vec::new(),
            redo: Vec::new(),
        }
    }

    /// The distance the eye really sits at: the fitted distance, divided by the zoom.
    pub fn distance(&self) -> f32 {
        self.cam.distance / self.zoom.max(1e-4)
    }

    fn shot(&self) -> Shot3 {
        Shot3 {
            target: self.cam.target,
            distance: self.cam.distance,
            yaw: self.cam.yaw,
            pitch: self.cam.pitch,
            zoom: self.zoom,
        }
    }

    fn restore(&mut self, s: Shot3) {
        self.cam.target = s.target;
        self.cam.distance = s.distance;
        self.cam.yaw = s.yaw;
        self.cam.pitch = s.pitch;
        self.zoom = s.zoom;
    }

    pub fn push(&mut self) {
        let s = self.shot();
        if self.stack.last() == Some(&s) {
            return;
        }
        self.stack.push(s);
        if self.stack.len() > DEPTH {
            self.stack.remove(0);
        }
        self.redo.clear();
    }

    pub fn can_back(&self) -> bool {
        !self.stack.is_empty()
    }

    pub fn can_forward(&self) -> bool {
        !self.redo.is_empty()
    }

    pub fn prev(&mut self) -> bool {
        let Some(s) = self.stack.pop() else { return false };
        let now = self.shot();
        self.redo.push(now);
        self.restore(s);
        true
    }

    pub fn next(&mut self) -> bool {
        let Some(s) = self.redo.pop() else { return false };
        let now = self.shot();
        self.stack.push(now);
        self.restore(s);
        true
    }

    /// Fit the whole model in this window. A fit is a fresh start, so the stack empties.
    pub fn fit(&mut self, scene: &Scene, w: f32, h: f32) {
        self.cam.target = scene.center();
        self.cam.fit(scene, w.max(1.0), h.max(1.0));
        self.zoom = 1.0;
        self.stack.clear();
        self.redo.clear();
    }

    /// Turn the model. Ten pixels a hundredth of a radian: a drag across the window is about
    /// a quarter turn, which is what a hand expects.
    pub fn orbit(&mut self, dx: f32, dy: f32) {
        self.cam.yaw += dx * 0.01;
        self.cam.pitch = (self.cam.pitch + dy * 0.01).clamp(-1.5533, 1.5533);
    }

    /// Slide the pivot across the screen: the world moves with the hand, so the target moves
    /// against it.
    pub fn pan_by(&mut self, dx: f32, dy: f32, h: f32) {
        let world_per_px = 2.0 * self.distance() * (self.cam.fov_deg.to_radians() * 0.5).tan()
            / h.max(1.0);
        let (right, up) = self.cam.right_up();
        for k in 0..3 {
            self.cam.target[k] += (-dx * right[k] + dy * up[k]) * world_per_px;
        }
    }

    /// Zoom with the cursor as the anchor: the point of the pivot plane under the pointer
    /// stays under the pointer. The pivot moves toward it as the eye moves in, which is what
    /// makes a zoom on a column end on that column.
    pub fn zoom_at(&mut self, factor: f32, x: f32, y: f32, w: f32, h: f32) {
        if !factor.is_finite() || factor <= 0.0 {
            return;
        }
        let (right, up) = self.cam.right_up();
        let eye = self.cam.eye();
        let mut forward = [0.0f32; 3];
        for k in 0..3 {
            forward[k] = self.cam.target[k] - eye[k];
        }
        let len = (forward[0] * forward[0] + forward[1] * forward[1] + forward[2] * forward[2])
            .sqrt()
            .max(1e-6);
        for k in 0..3 {
            forward[k] /= len;
        }
        let tan = (self.cam.fov_deg.to_radians() * 0.5).tan();
        let nx = (x - w * 0.5) / (w * 0.5).max(1.0) * tan * (w / h.max(1.0));
        let ny = (h * 0.5 - y) / (h * 0.5).max(1.0) * tan;
        let mut dir = [0.0f32; 3];
        for k in 0..3 {
            dir[k] = forward[k] + right[k] * nx + up[k] * ny;
        }
        let dl = (dir[0] * dir[0] + dir[1] * dir[1] + dir[2] * dir[2]).sqrt().max(1e-6);
        for k in 0..3 {
            dir[k] /= dl;
        }
        let cos = (dir[0] * forward[0] + dir[1] * forward[1] + dir[2] * forward[2]).max(0.2);
        let t = self.distance() / cos;
        let before = self.zoom;
        self.zoom = (self.zoom * factor).clamp(0.01, 2000.0);
        let moved = 1.0 - before / self.zoom;
        for k in 0..3 {
            let p = eye[k] + dir[k] * t;
            self.cam.target[k] += (p - self.cam.target[k]) * moved;
        }
    }

    pub fn zoom_by(&mut self, factor: f32, w: f32, h: f32) {
        self.zoom_at(factor, w * 0.5, h * 0.5, w, h);
    }

    /// The four presets. Each one is a place to come back to, so each one is recorded.
    pub fn preset(&mut self, preset: Preset) {
        self.push();
        match preset {
            Preset::Top => {
                self.cam.yaw = 0.0;
                self.cam.pitch = PITCH_TOP;
            }
            Preset::Front => {
                self.cam.yaw = -std::f32::consts::FRAC_PI_2;
                self.cam.pitch = 0.0;
            }
            Preset::Back => {
                self.cam.yaw = std::f32::consts::FRAC_PI_2;
                self.cam.pitch = 0.0;
            }
            Preset::Solid => {
                self.cam.yaw = YAW_SOLID;
                self.cam.pitch = PITCH_SOLID;
            }
        }
    }

    pub fn top(&mut self) {
        self.preset(Preset::Top);
    }

    pub fn front(&mut self) {
        self.preset(Preset::Front);
    }

    pub fn back(&mut self) {
        self.preset(Preset::Back);
    }

    pub fn solid_view(&mut self) {
        self.preset(Preset::Solid);
    }

    /// Faces on, or edges only.
    pub fn toggle_solid(&mut self) -> bool {
        self.solid = !self.solid;
        self.solid
    }

    /// One level on or off. Returns the new state, or None when there is no such level.
    pub fn toggle_level(&mut self, i: usize) -> Option<bool> {
        let h = self.hidden.get_mut(i)?;
        *h = !*h;
        Some(*h)
    }

    pub fn show_levels(&mut self) -> usize {
        let n = self.hidden.iter().filter(|h| **h).count();
        for h in self.hidden.iter_mut() {
            *h = false;
        }
        n
    }

    /// The levels the renderer leaves out, as the indices it takes.
    pub fn hidden_indices(&self) -> Vec<usize> {
        self.hidden
            .iter()
            .enumerate()
            .filter(|(_, h)| **h)
            .map(|(i, _)| i)
            .collect()
    }

    pub fn eye(&self) -> [f32; 3] {
        self.cam.eye()
    }
}

/// The four places a drafter presses for.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Preset {
    Top,
    Front,
    Back,
    Solid,
}

impl Preset {
    pub fn ar(self) -> &'static str {
        match self {
            Preset::Top => "أعلى",
            Preset::Front => "أمام",
            Preset::Back => "خلف",
            Preset::Solid => "مجسم",
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::core::geom;

    fn a_scene() -> Scene {
        let model = geom::Model {
            levels: vec![geom::Level {
                id: "L1".to_string(),
                name: "الدور الأرضي".to_string(),
                elevation: 0.0,
            }],
            walls: vec![geom::Wall {
                id: "w1".to_string(),
                level: "L1".to_string(),
                start: [0.0, 0.0],
                end: [6000.0, 0.0],
                thickness: 200.0,
                height: Some(3000.0),
            }],
            ..Default::default()
        };
        geom::build_scene(&model)
    }

    #[test]
    fn top_front_and_back_are_the_angles_a_drafter_expects() {
        let s = a_scene();
        let mut v = View3D::new(&s, 2);
        v.top();
        assert_eq!(v.cam.pitch, PITCH_TOP);
        assert_eq!(v.cam.yaw, 0.0);
        v.front();
        assert!((v.cam.pitch - 0.0).abs() < 1e-6);
        assert!((v.cam.yaw + std::f32::consts::FRAC_PI_2).abs() < 1e-6);
        v.back();
        assert!((v.cam.yaw - std::f32::consts::FRAC_PI_2).abs() < 1e-6);
        v.solid_view();
        assert_eq!((v.cam.yaw, v.cam.pitch), (YAW_SOLID, PITCH_SOLID));
        assert!(v.can_back());
    }

    #[test]
    fn an_orbit_cannot_go_over_the_pole() {
        let s = a_scene();
        let mut v = View3D::new(&s, 1);
        v.orbit(0.0, 1000.0);
        assert!(v.cam.pitch <= 1.5533);
        v.orbit(0.0, -2000.0);
        assert!(v.cam.pitch >= -1.5533);
    }

    #[test]
    fn a_level_switched_off_is_an_index_the_renderer_leaves_out() {
        let s = a_scene();
        let mut v = View3D::new(&s, 3);
        assert_eq!(v.toggle_level(1), Some(true));
        assert_eq!(v.hidden_indices(), vec![1]);
        assert_eq!(v.show_levels(), 1);
        assert!(v.hidden_indices().is_empty());
        assert_eq!(v.toggle_level(9), None);
    }

    #[test]
    fn zooming_at_the_cursor_moves_the_pivot_toward_the_pointer() {
        let s = a_scene();
        let mut v = View3D::new(&s, 1);
        v.fit(&s, 900.0, 520.0);
        let before = v.cam.target;
        v.zoom_at(2.0, 800.0, 60.0, 900.0, 520.0);
        assert_eq!(v.zoom, 2.0);
        assert!(v.cam.target != before, "the pivot follows the cursor in");
    }

    #[test]
    fn a_fit_empties_the_stack_and_returns_to_one() {
        let s = a_scene();
        let mut v = View3D::new(&s, 1);
        v.top();
        v.zoom_by(3.0, 900.0, 520.0);
        assert_eq!(v.zoom, 3.0);
        v.fit(&s, 900.0, 520.0);
        assert_eq!(v.zoom, 1.0);
        assert!(!v.can_back());
    }
}
