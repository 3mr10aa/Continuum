//! 3D view: one custom wgpu pipeline inside the existing window.
//!
//! iced 0.14 already links wgpu (the app asks for the `wgpu` feature), and its
//! `shader` widget hands a `Program` a device, a queue and a render target. So
//! a real 3D view needs no new crate, no second window and no second renderer.
//!
//! Depth is ours: the widget's own pass carries no depth attachment, so the
//! scene is drawn into our own colour+depth target at the widget's size and
//! then blitted over the shell's surface. That keeps the depth test exact
//! instead of sorting triangles on the CPU.

use crate::geom::{Camera, Scene, Vertex};
use iced::wgpu;
use iced::mouse;
use iced::widget::shader::{self, Primitive};
use iced::{Rectangle, Size};
use std::sync::Arc;

const DEPTH_FORMAT: wgpu::TextureFormat = wgpu::TextureFormat::Depth32Float;

#[derive(Debug)]
pub struct View {
    /// The frame's solid look: faces at ~50%, edges darker and opaque.
    pub solid: bool,
    pub scene: Arc<Scene>,
    pub camera: Camera,
    /// Bumped by the page when the user asks for a refit.
    pub generation: u64,
    /// The levels the user switched off with the eyes, by index into `elevs`.
    pub hidden: Vec<usize>,
    /// The model's level elevations, in the order the page lists them.
    pub elevs: Vec<f32>,
    /// The level the selection marker sits on, by index into `elevs`.
    pub sel: usize,
}

#[derive(Debug, Default)]
pub struct State {
    /// User deltas on top of the fitted camera, so a resize or a refit never
    /// loses the frame: the fit is recomputed every frame from the live size.
    pub yaw: f32,
    pub pitch: f32,
    pub zoom: f32,
    pub last: Option<iced::Point>,
    pub dragging: bool,
    pub panning: bool,
    /// Pan in screen pixels, applied to the camera's target after the fit.
    pub pan: [f32; 2],
    pub ctrl: bool,
    pub generation: u64,
}

impl State {
    fn camera(&self, base: &Camera, scene: &Scene, bounds: Rectangle) -> Camera {
        let mut c = base.clone();
        c.fit(scene, bounds.width, bounds.height);
        c.yaw += self.yaw;
        c.pitch = (c.pitch + self.pitch).clamp(-1.45, 1.45);
        c.distance = (c.distance * self.zoom).clamp(200.0, 400_000.0);
        // Pan: move the target along the camera's own right and up axes, so a
        // middle-drag moves the drawing with the hand at any orbit angle.
        if self.pan != [0.0, 0.0] {
            let (sy, cy) = (c.yaw.sin(), c.yaw.cos());
            let (sp, cp) = (c.pitch.sin(), c.pitch.cos());
            let dir = [cp * cy, cp * sy, sp];
            let f = [-dir[0], -dir[1], -dir[2]];
            let mut right = [
                f[1] * 1.0 - f[2] * 0.0,
                f[2] * 0.0 - f[0] * 1.0,
                f[0] * 0.0 - f[1] * 0.0,
            ];
            let rl = (right[0] * right[0] + right[1] * right[1] + right[2] * right[2])
                .sqrt()
                .max(1e-6);
            right = [right[0] / rl, right[1] / rl, right[2] / rl];
            let up = [
                right[1] * f[2] - right[2] * f[1],
                right[2] * f[0] - right[0] * f[2],
                right[0] * f[1] - right[1] * f[0],
            ];
            let k = c.distance * 0.0016;
            for i in 0..3 {
                c.target[i] -= right[i] * self.pan[0] * k;
                c.target[i] += up[i] * self.pan[1] * k;
            }
        }
        // The frame's drawing sits 31 px above the view's centre
        // (model centre 529 in a 822-high view whose centre is 560), so the
        // fit is shifted up by that much instead of the layout being bent.
        {
            let (sy, cy) = (c.yaw.sin(), c.yaw.cos());
            let (sp, cp) = (c.pitch.sin(), c.pitch.cos());
            let dir = [cp * cy, cp * sy, sp];
            let f = [-dir[0], -dir[1], -dir[2]];
            let mut right = [f[1], -f[0], 0.0];
            let rl = (right[0] * right[0] + right[1] * right[1]).sqrt().max(1e-6);
            right = [right[0] / rl, right[1] / rl, 0.0];
            let up = [
                right[1] * f[2] - right[2] * f[1],
                right[2] * f[0] - right[0] * f[2],
                right[0] * f[1] - right[1] * f[0],
            ];
            let k = c.distance * 0.0016;
            for i in 0..3 {
                c.target[i] -= up[i] * 44.0 * k;
            }
        }
        c
    }
}

impl<Message> shader::Program<Message> for View {
    type State = State;
    type Primitive = ScenePrimitive;

    fn update(
        &self,
        state: &mut Self::State,
        event: &iced::Event,
        bounds: Rectangle,
        cursor: mouse::Cursor,
    ) -> Option<shader::Action<Message>> {
        if state.generation != self.generation {
            state.yaw = 0.0;
            state.pitch = 0.0;
            state.zoom = 1.0;
            state.pan = [0.0, 0.0];
            state.generation = self.generation;
        }
        match event {
            iced::Event::Mouse(iced::mouse::Event::ButtonPressed(mouse::Button::Left)) => {
                if cursor.is_over(bounds) {
                    state.dragging = true;
                    state.last = cursor.position();
                    return Some(shader::Action::capture());
                }
            }
            iced::Event::Mouse(iced::mouse::Event::ButtonReleased(mouse::Button::Left)) => {
                state.dragging = false;
                state.last = None;
                return Some(shader::Action::capture());
            }
            // The middle button pans; it does not turn the model.
            iced::Event::Mouse(iced::mouse::Event::ButtonPressed(mouse::Button::Middle)) => {
                if cursor.is_over(bounds) {
                    state.panning = true;
                    state.last = cursor.position();
                    return Some(shader::Action::capture());
                }
            }
            iced::Event::Mouse(iced::mouse::Event::ButtonReleased(mouse::Button::Middle)) => {
                state.panning = false;
                state.last = None;
                return Some(shader::Action::capture());
            }
            iced::Event::Keyboard(iced::keyboard::Event::ModifiersChanged(m)) => {
                state.ctrl = m.control();
            }
            iced::Event::Mouse(iced::mouse::Event::CursorMoved { position }) => {
                if state.panning {
                    if let Some(last) = state.last {
                        state.pan[0] += position.x - last.x;
                        state.pan[1] += position.y - last.y;
                    }
                    state.last = Some(*position);
                    return Some(shader::Action::request_redraw().and_capture());
                }
                if state.dragging {
                    if let Some(last) = state.last {
                        state.yaw -= (position.x - last.x) * 0.008;
                        state.pitch = (state.pitch + (position.y - last.y) * 0.008).clamp(-1.45, 1.45);
                    }
                    state.last = Some(*position);
                    return Some(shader::Action::request_redraw().and_capture());
                }
            }
            iced::Event::Mouse(iced::mouse::Event::WheelScrolled { delta }) => {
                // Zoom is Ctrl+wheel, the rule Amr set; the bare wheel is left alone.
                if cursor.is_over(bounds) && state.ctrl {
                    let steps = match delta {
                        mouse::ScrollDelta::Lines { y, .. } => *y,
                        mouse::ScrollDelta::Pixels { y, .. } => *y / 40.0,
                    };
                    state.zoom = (state.zoom * 0.88f32.powf(steps)).clamp(0.02, 60.0);
                    return Some(shader::Action::request_redraw());
                }
            }
            _ => {}
        }
        None
    }

    fn draw(&self, state: &Self::State, _cursor: mouse::Cursor, bounds: Rectangle) -> ScenePrimitive {
        let cam = state.camera(&self.camera, &self.scene, bounds);
        if std::env::var("PROTO_DEBUG_VIEW").is_ok() {
            eprintln!("view bounds {}x{} dist {:.1} yaw {:.2} pitch {:.2} zoom {:.2}", bounds.width, bounds.height, cam.distance, cam.yaw, cam.pitch, state.zoom);
        }
        ScenePrimitive {
            scene: self.scene.clone(),
            view_proj: cam.view_proj(bounds.width, bounds.height),
            eye: cam.eye(),
            // Every interior face sits 30% lighter than before: 7% -> 4.9%,
            // 15% while turning -> 10.5%. Edges are not touched.
            face_alpha: if state.dragging {
                0.105
            } else if self.solid {
                // The frame's faces: flat white, no depth gradient.
                0.049
            } else {
                0.035
            },
            hidden: self.hidden.clone(),
            elevs: self.elevs.clone(),
            sel: self.sel,
        }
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

#[derive(Debug)]
pub struct ScenePrimitive {
    scene: Arc<Scene>,
    view_proj: [[f32; 4]; 4],
    eye: [f32; 3],
    /// .50 at rest, .60 while the model is being turned - the rule's ten points.
    face_alpha: f32,
    hidden: Vec<usize>,
    elevs: Vec<f32>,
    sel: usize,
}

#[repr(C)]
#[derive(Copy, Clone, bytemuck::Pod, bytemuck::Zeroable)]
struct Uniforms {
    view_proj: [[f32; 4]; 4],
    eye: [f32; 4],
    alpha: [f32; 4],
}

unsafe impl bytemuck::Zeroable for Vertex {}
unsafe impl bytemuck::Pod for Vertex {}

pub struct Pipeline {
    // scene pass
    scene_pipeline: wgpu::RenderPipeline,
    uniforms: wgpu::Buffer,
    scene_bind: wgpu::BindGroup,
    // blit pass
    blit_pipeline: wgpu::RenderPipeline,
    blit_layout: wgpu::BindGroupLayout,
    sampler: wgpu::Sampler,
    blit_bind: Option<wgpu::BindGroup>,
    // targets
    color: Option<wgpu::TextureView>,
    depth: Option<wgpu::TextureView>,
    size: (u32, u32),
    format: wgpu::TextureFormat,
    // geometry
    vertex_buffer: Option<wgpu::Buffer>,
    index_buffer: Option<wgpu::Buffer>,
    index_count: u32,
    edge_pipeline: wgpu::RenderPipeline,
    edge_buffer: Option<wgpu::Buffer>,
    edge_count: u32,
    /// The hidden-level set the current buffers were built for.
    hidden_key: Vec<usize>,
}

impl shader::Pipeline for Pipeline {
    fn new(device: &wgpu::Device, _queue: &wgpu::Queue, format: wgpu::TextureFormat) -> Self {
        let shader = device.create_shader_module(wgpu::ShaderModuleDescriptor {
            label: Some("continuum-3d"),
            source: wgpu::ShaderSource::Wgsl(include_str!("scene.wgsl").into()),
        });
        let uniforms = device.create_buffer(&wgpu::BufferDescriptor {
            label: Some("continuum-3d-uniforms"),
            size: std::mem::size_of::<Uniforms>() as u64,
            usage: wgpu::BufferUsages::UNIFORM | wgpu::BufferUsages::COPY_DST,
            mapped_at_creation: false,
        });
        let scene_layout = device.create_bind_group_layout(&wgpu::BindGroupLayoutDescriptor {
            label: Some("continuum-3d-scene-bgl"),
            entries: &[wgpu::BindGroupLayoutEntry {
                binding: 0,
                visibility: wgpu::ShaderStages::VERTEX_FRAGMENT,
                ty: wgpu::BindingType::Buffer {
                    ty: wgpu::BufferBindingType::Uniform,
                    has_dynamic_offset: false,
                    min_binding_size: None,
                },
                count: None,
            }],
        });
        let scene_bind = device.create_bind_group(&wgpu::BindGroupDescriptor {
            label: Some("continuum-3d-scene-bg"),
            layout: &scene_layout,
            entries: &[wgpu::BindGroupEntry {
                binding: 0,
                resource: uniforms.as_entire_binding(),
            }],
        });
        let scene_pipeline_layout = device.create_pipeline_layout(&wgpu::PipelineLayoutDescriptor {
            label: Some("continuum-3d-scene-layout"),
            bind_group_layouts: &[&scene_layout],
            push_constant_ranges: &[],
        });
        let scene_pipeline = device.create_render_pipeline(&wgpu::RenderPipelineDescriptor {
            label: Some("continuum-3d-scene-pipeline"),
            layout: Some(&scene_pipeline_layout),
            vertex: wgpu::VertexState {
                module: &shader,
                entry_point: Some("vs_main"),
                compilation_options: Default::default(),
                buffers: &[wgpu::VertexBufferLayout {
                    array_stride: std::mem::size_of::<Vertex>() as u64,
                    step_mode: wgpu::VertexStepMode::Vertex,
                    attributes: &[
                        wgpu::VertexAttribute { format: wgpu::VertexFormat::Float32x3, offset: 0, shader_location: 0 },
                        wgpu::VertexAttribute { format: wgpu::VertexFormat::Float32x3, offset: 12, shader_location: 1 },
                        wgpu::VertexAttribute { format: wgpu::VertexFormat::Float32x3, offset: 24, shader_location: 2 },
                        // The struct's order is pos, normal, color, alpha, kind - the
                        // alpha sits at 36 and kind at 40. Swapping them made every
                        // face transparent (alpha read as kind = 0).
                        wgpu::VertexAttribute { format: wgpu::VertexFormat::Float32, offset: 40, shader_location: 3 },
                        wgpu::VertexAttribute { format: wgpu::VertexFormat::Float32, offset: 36, shader_location: 4 },
                    ],
                }],
            },
            fragment: Some(wgpu::FragmentState {
                module: &shader,
                entry_point: Some("fs_main"),
                compilation_options: Default::default(),
                targets: &[Some(wgpu::ColorTargetState {
                    format,
                    blend: Some(wgpu::BlendState::ALPHA_BLENDING),
                    write_mask: wgpu::ColorWrites::ALL,
                })],
            }),
            primitive: wgpu::PrimitiveState {
                topology: wgpu::PrimitiveTopology::TriangleList,
                cull_mode: Some(wgpu::Face::Back),
                ..Default::default()
            },
            depth_stencil: Some(wgpu::DepthStencilState {
                format: DEPTH_FORMAT,
                depth_write_enabled: true,
                depth_compare: wgpu::CompareFunction::Less,
                stencil: wgpu::StencilState::default(),
                bias: wgpu::DepthBiasState::default(),
            }),
            multisample: wgpu::MultisampleState::default(),
            multiview: None,
            cache: None,
        });

        // The edge pass: the same vertices, line topology, C_EDGE, no depth write and
        // a small bias so an edge sits on its own face instead of fighting it.
        let edge_pipeline = device.create_render_pipeline(&wgpu::RenderPipelineDescriptor {
            label: Some("continuum-3d-edge-pipeline"),
            layout: Some(&scene_pipeline_layout),
            vertex: wgpu::VertexState {
                module: &shader,
                entry_point: Some("vs_main"),
                compilation_options: Default::default(),
                buffers: &[wgpu::VertexBufferLayout {
                    array_stride: std::mem::size_of::<Vertex>() as u64,
                    step_mode: wgpu::VertexStepMode::Vertex,
                    attributes: &[
                        wgpu::VertexAttribute { format: wgpu::VertexFormat::Float32x3, offset: 0, shader_location: 0 },
                        wgpu::VertexAttribute { format: wgpu::VertexFormat::Float32x3, offset: 12, shader_location: 1 },
                        wgpu::VertexAttribute { format: wgpu::VertexFormat::Float32x3, offset: 24, shader_location: 2 },
                        // The struct's order is pos, normal, color, alpha, kind - the
                        // alpha sits at 36 and kind at 40. Swapping them made every
                        // face transparent (alpha read as kind = 0).
                        wgpu::VertexAttribute { format: wgpu::VertexFormat::Float32, offset: 40, shader_location: 3 },
                        wgpu::VertexAttribute { format: wgpu::VertexFormat::Float32, offset: 36, shader_location: 4 },
                    ],
                }],
            },
            fragment: Some(wgpu::FragmentState {
                module: &shader,
                entry_point: Some("fs_edge"),
                compilation_options: Default::default(),
                targets: &[Some(wgpu::ColorTargetState {
                    format,
                    blend: Some(wgpu::BlendState::ALPHA_BLENDING),
                    write_mask: wgpu::ColorWrites::ALL,
                })],
            }),
            primitive: wgpu::PrimitiveState {
                topology: wgpu::PrimitiveTopology::LineList,
                ..Default::default()
            },
            depth_stencil: Some(wgpu::DepthStencilState {
                format: DEPTH_FORMAT,
                depth_write_enabled: false,
                // Always: the frame's drawing is a full wireframe - the far edges
                // show through - and a depth-tested line against a coplanar face
                // comes out dotted.
                depth_compare: wgpu::CompareFunction::Always,
                stencil: wgpu::StencilState::default(),
                bias: wgpu::DepthBiasState { constant: -2, slope_scale: -1.0, clamp: 0.0 },
            }),
            multisample: wgpu::MultisampleState::default(),
            multiview: None,
            cache: None,
        });

        // blit: our colour target -> the shell's surface, straight over it
        let blit_layout = device.create_bind_group_layout(&wgpu::BindGroupLayoutDescriptor {
            label: Some("continuum-3d-blit-bgl"),
            entries: &[
                wgpu::BindGroupLayoutEntry {
                    binding: 0,
                    visibility: wgpu::ShaderStages::FRAGMENT,
                    ty: wgpu::BindingType::Texture {
                        sample_type: wgpu::TextureSampleType::Float { filterable: true },
                        view_dimension: wgpu::TextureViewDimension::D2,
                        multisampled: false,
                    },
                    count: None,
                },
                wgpu::BindGroupLayoutEntry {
                    binding: 1,
                    visibility: wgpu::ShaderStages::FRAGMENT,
                    ty: wgpu::BindingType::Sampler(wgpu::SamplerBindingType::Filtering),
                    count: None,
                },
            ],
        });
        let sampler = device.create_sampler(&wgpu::SamplerDescriptor {
            label: Some("continuum-3d-sampler"),
            mag_filter: wgpu::FilterMode::Linear,
            min_filter: wgpu::FilterMode::Linear,
            ..Default::default()
        });
        let blit_pipeline_layout = device.create_pipeline_layout(&wgpu::PipelineLayoutDescriptor {
            label: Some("continuum-3d-blit-layout"),
            bind_group_layouts: &[&blit_layout],
            push_constant_ranges: &[],
        });
        let blit_pipeline = device.create_render_pipeline(&wgpu::RenderPipelineDescriptor {
            label: Some("continuum-3d-blit-pipeline"),
            layout: Some(&blit_pipeline_layout),
            vertex: wgpu::VertexState {
                module: &shader,
                entry_point: Some("vs_blit"),
                compilation_options: Default::default(),
                buffers: &[],
            },
            fragment: Some(wgpu::FragmentState {
                module: &shader,
                entry_point: Some("fs_blit"),
                compilation_options: Default::default(),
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
            scene_pipeline,
            uniforms,
            scene_bind,
            blit_pipeline,
            blit_layout,
            sampler,
            blit_bind: None,
            color: None,
            depth: None,
            size: (0, 0),
            format,
            vertex_buffer: None,
            index_buffer: None,
            index_count: 0,
            edge_pipeline,
            edge_buffer: None,
            edge_count: 0,
            hidden_key: Vec::new(),
        }
    }
}

impl Primitive for ScenePrimitive {
    type Pipeline = Pipeline;

    fn prepare(
        &self,
        pipeline: &mut Pipeline,
        device: &wgpu::Device,
        queue: &wgpu::Queue,
        _bounds: &Rectangle,
        viewport: &shader::Viewport,
    ) {
        let w = viewport.physical_width().max(1);
        let h = viewport.physical_height().max(1);
        if pipeline.size != (w, h) || pipeline.color.is_none() {
            let color = device.create_texture(&wgpu::TextureDescriptor {
                label: Some("continuum-3d-color"),
                size: wgpu::Extent3d { width: w, height: h, depth_or_array_layers: 1 },
                mip_level_count: 1,
                sample_count: 1,
                dimension: wgpu::TextureDimension::D2,
                format: pipeline.format,
                usage: wgpu::TextureUsages::RENDER_ATTACHMENT | wgpu::TextureUsages::TEXTURE_BINDING,
                view_formats: &[],
            });
            let color_view = color.create_view(&wgpu::TextureViewDescriptor::default());
            let depth = device.create_texture(&wgpu::TextureDescriptor {
                label: Some("continuum-3d-depth"),
                size: wgpu::Extent3d { width: w, height: h, depth_or_array_layers: 1 },
                mip_level_count: 1,
                sample_count: 1,
                dimension: wgpu::TextureDimension::D2,
                format: DEPTH_FORMAT,
                usage: wgpu::TextureUsages::RENDER_ATTACHMENT,
                view_formats: &[],
            });
            pipeline.depth = Some(depth.create_view(&wgpu::TextureViewDescriptor::default()));
            pipeline.blit_bind = Some(device.create_bind_group(&wgpu::BindGroupDescriptor {
                label: Some("continuum-3d-blit-bg"),
                layout: &pipeline.blit_layout,
                entries: &[
                    wgpu::BindGroupEntry { binding: 0, resource: wgpu::BindingResource::TextureView(&color_view) },
                    wgpu::BindGroupEntry { binding: 1, resource: wgpu::BindingResource::Sampler(&pipeline.sampler) },
                ],
            }));
            pipeline.color = Some(color_view);
            pipeline.size = (w, h);
        }

        queue.write_buffer(
            &pipeline.uniforms,
            0,
            bytemuck::bytes_of(&Uniforms {
                view_proj: self.view_proj,
                eye: [self.eye[0], self.eye[1], self.eye[2], 1.0],
                alpha: [self.face_alpha, 0.0, 0.0, 0.0],
            }),
        );
        if pipeline.vertex_buffer.is_none() || pipeline.hidden_key != self.hidden {
            pipeline.hidden_key = self.hidden.clone();
            let vertices = bytemuck::cast_slice(&self.scene.vertices);
            let vbuf = device.create_buffer(&wgpu::BufferDescriptor {
                label: Some("continuum-3d-vertices"),
                size: vertices.len() as u64,
                usage: wgpu::BufferUsages::VERTEX | wgpu::BufferUsages::COPY_DST,
                mapped_at_creation: false,
            });
            queue.write_buffer(&vbuf, 0, vertices);
            // A triangle belongs to the highest level whose elevation it starts
            // at or above; a level switched off takes its triangles with it.
            let level_of = |t: &[u32]| -> usize {
                let mut min_y = f32::INFINITY;
                for i in t.iter() {
                    min_y = min_y.min(self.scene.vertices[*i as usize].pos[2]);
                }
                // The highest level at or below the triangle, whatever order the
                // file lists the levels in (the demo lists the roof first).
                let mut pick = 0usize;
                let mut best = f32::NEG_INFINITY;
                for (k, e) in self.elevs.iter().enumerate() {
                    if min_y + 1.0 >= *e && *e > best {
                        best = *e;
                        pick = k;
                    }
                }
                pick
            };
            let kept: Vec<u32> = self
                .scene
                .indices
                .chunks_exact(3)
                .filter(|t| {
                    let lv = level_of(t);
                    if self.hidden.contains(&lv) {
                        return false;
                    }
                    // The selection marker: only the selected level's, and only
                    // its edges - the quad itself has no fill.
                    let marker = self.scene.vertices[t[0] as usize].kind > 1.5;
                    !marker || lv == self.sel
                })
                .flatten()
                .copied()
                .collect();
            let indices = bytemuck::cast_slice(&kept);
            let ibuf = device.create_buffer(&wgpu::BufferDescriptor {
                label: Some("continuum-3d-indices"),
                size: indices.len() as u64,
                usage: wgpu::BufferUsages::INDEX | wgpu::BufferUsages::COPY_DST,
                mapped_at_creation: false,
            });
            queue.write_buffer(&ibuf, 0, indices);
            // Every triangle edge as a line: the drawing reads as faces with their
            // own edges, which is what the rule asks for.
            // Only the edges that are really edges: an edge two triangles share with the
            // same facing is a triangulation diagonal, and drawing it would put lines
            // across flat walls that the drawing does not have.
            let verts = &self.scene.vertices;
            let pos = |i: u32| verts[i as usize].pos;
            // Keyed by POSITION, not by vertex index: the geometry gives every triangle its
            // own vertices, so two triangles of the same quad never share an index.
            let key_of = |p: [f32; 3]| {
                [
                    (p[0] * 1000.0).round() as i32,
                    (p[1] * 1000.0).round() as i32,
                    (p[2] * 1000.0).round() as i32,
                ]
            };
            // Collect first, emit after: an edge is drawn when it is a boundary
            // (only one triangle has it) or when the two triangles that share it
            // face different ways. A quad's diagonal is neither, so it stays out.
            let mut seen: std::collections::HashMap<
                ([i32; 3], [i32; 3]),
                ([f32; 3], u32, u32, bool),
            > = std::collections::HashMap::new();
            for tri in kept.chunks_exact(3) {
                let (a, b, c) = (pos(tri[0]), pos(tri[1]), pos(tri[2]));
                let u1 = [b[0] - a[0], b[1] - a[1], b[2] - a[2]];
                let v1 = [c[0] - a[0], c[1] - a[1], c[2] - a[2]];
                let mut n = [
                    u1[1] * v1[2] - u1[2] * v1[1],
                    u1[2] * v1[0] - u1[0] * v1[2],
                    u1[0] * v1[1] - u1[1] * v1[0],
                ];
                let len = (n[0] * n[0] + n[1] * n[1] + n[2] * n[2]).sqrt().max(1e-6);
                n = [n[0] / len, n[1] / len, n[2] / len];
                for (i, j) in [(tri[0], tri[1]), (tri[1], tri[2]), (tri[2], tri[0])] {
                    let (ka, kb) = (key_of(pos(i)), key_of(pos(j)));
                    let key = if ka <= kb { (ka, kb) } else { (kb, ka) };
                    let slot = seen.entry(key).or_insert((n, i, j, false));
                    let dot = (slot.0[0] * n[0] + slot.0[1] * n[1] + slot.0[2] * n[2]).abs();
                    if dot < 0.995 {
                        slot.3 = true;
                    }
                }
            }
            let mut edges: Vec<u32> = Vec::new();
            for (_, (_, i, j, crease)) in seen.iter() {
                if *crease {
                    edges.extend_from_slice(&[*i, *j]);
                }
            }
            let ebytes = bytemuck::cast_slice(&edges);
            let ebuf = device.create_buffer(&wgpu::BufferDescriptor {
                label: Some("continuum-3d-edges"),
                size: ebytes.len() as u64,
                usage: wgpu::BufferUsages::INDEX | wgpu::BufferUsages::COPY_DST,
                mapped_at_creation: false,
            });
            queue.write_buffer(&ebuf, 0, ebytes);
            pipeline.edge_buffer = Some(ebuf);
            pipeline.edge_count = edges.len() as u32;
            if std::env::var("PROTO_DEBUG_VIEW").is_ok() {
                eprintln!("edges {} of {} indices", edges.len(), kept.len());
            }
            pipeline.vertex_buffer = Some(vbuf);
            pipeline.index_buffer = Some(ibuf);
            pipeline.index_count = kept.len() as u32;
        }
    }

    fn render(
        &self,
        pipeline: &Pipeline,
        encoder: &mut wgpu::CommandEncoder,
        target: &wgpu::TextureView,
        clip_bounds: &Rectangle<u32>,
    ) {
        if std::env::var("PROTO_DEBUG_VIEW").is_ok() {
            eprintln!("render clip {:?} size {:?}", clip_bounds, pipeline.size);
        }
        let (Some(vb), Some(ib), Some(color), Some(depth), Some(blit)) = (
            pipeline.vertex_buffer.as_ref(),
            pipeline.index_buffer.as_ref(),
            pipeline.color.as_ref(),
            pipeline.depth.as_ref(),
            pipeline.blit_bind.as_ref(),
        ) else {
            return;
        };

        {
            let mut pass = encoder.begin_render_pass(&wgpu::RenderPassDescriptor {
                label: Some("continuum-3d-scene-pass"),
                color_attachments: &[Some(wgpu::RenderPassColorAttachment {
                    view: color,
                    resolve_target: None,
                    ops: wgpu::Operations {
                        load: wgpu::LoadOp::Clear(wgpu::Color::TRANSPARENT),
                        store: wgpu::StoreOp::Store,
                    },
                    depth_slice: None,
                })],
                depth_stencil_attachment: Some(wgpu::RenderPassDepthStencilAttachment {
                    view: depth,
                    depth_ops: Some(wgpu::Operations {
                        load: wgpu::LoadOp::Clear(1.0),
                        store: wgpu::StoreOp::Discard,
                    }),
                    stencil_ops: None,
                }),
                timestamp_writes: None,
                occlusion_query_set: None,
            });
            pass.set_viewport(
                clip_bounds.x as f32,
                clip_bounds.y as f32,
                clip_bounds.width.max(1) as f32,
                clip_bounds.height.max(1) as f32,
                0.0,
                1.0,
            );
            pass.set_scissor_rect(clip_bounds.x, clip_bounds.y, clip_bounds.width.max(1), clip_bounds.height.max(1));
            // Every level can be switched off, and an empty slice is a panic in
            // wgpu: no geometry means no draw, not a zero-length one.
            if pipeline.index_count > 0 {
                pass.set_pipeline(&pipeline.scene_pipeline);
                pass.set_bind_group(0, &pipeline.scene_bind, &[]);
                pass.set_vertex_buffer(0, vb.slice(..));
                pass.set_index_buffer(ib.slice(..), wgpu::IndexFormat::Uint32);
                pass.draw_indexed(0..pipeline.index_count, 0, 0..1);
            }
            if let Some(eb) = &pipeline.edge_buffer {
                if pipeline.edge_count > 0 {
                    pass.set_pipeline(&pipeline.edge_pipeline);
                    pass.set_index_buffer(eb.slice(..), wgpu::IndexFormat::Uint32);
                    pass.draw_indexed(0..pipeline.edge_count, 0, 0..1);
                }
            }
        }

        {
            let mut pass = encoder.begin_render_pass(&wgpu::RenderPassDescriptor {
                label: Some("continuum-3d-blit-pass"),
                color_attachments: &[Some(wgpu::RenderPassColorAttachment {
                    view: target,
                    resolve_target: None,
                    ops: wgpu::Operations {
                        load: wgpu::LoadOp::Load,
                        store: wgpu::StoreOp::Store,
                    },
                    depth_slice: None,
                })],
                depth_stencil_attachment: None,
                timestamp_writes: None,
                occlusion_query_set: None,
            });
            pass.set_pipeline(&pipeline.blit_pipeline);
            pass.set_bind_group(0, blit, &[]);
            pass.draw(0..3, 0..1);
        }
    }
}
