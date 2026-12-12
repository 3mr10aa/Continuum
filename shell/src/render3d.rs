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
    pub scene: Arc<Scene>,
    pub camera: Camera,
    /// Bumped by the page when the user asks for a refit.
    pub generation: u64,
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
    pub generation: u64,
}

impl State {
    fn camera(&self, base: &Camera, scene: &Scene, bounds: Rectangle) -> Camera {
        let mut c = base.clone();
        c.fit(scene, bounds.width, bounds.height);
        c.yaw += self.yaw;
        c.pitch = (c.pitch + self.pitch).clamp(-1.45, 1.45);
        c.distance = (c.distance * self.zoom).clamp(200.0, 400_000.0);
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
            iced::Event::Mouse(iced::mouse::Event::CursorMoved { position }) => {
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
                if cursor.is_over(bounds) {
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
}

#[repr(C)]
#[derive(Copy, Clone, bytemuck::Pod, bytemuck::Zeroable)]
struct Uniforms {
    view_proj: [[f32; 4]; 4],
    eye: [f32; 4],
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
                        wgpu::VertexAttribute { format: wgpu::VertexFormat::Float32, offset: 36, shader_location: 3 },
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
            }),
        );
        if pipeline.vertex_buffer.is_none() {
            let vertices = bytemuck::cast_slice(&self.scene.vertices);
            let vbuf = device.create_buffer(&wgpu::BufferDescriptor {
                label: Some("continuum-3d-vertices"),
                size: vertices.len() as u64,
                usage: wgpu::BufferUsages::VERTEX | wgpu::BufferUsages::COPY_DST,
                mapped_at_creation: false,
            });
            queue.write_buffer(&vbuf, 0, vertices);
            let indices = bytemuck::cast_slice(&self.scene.indices);
            let ibuf = device.create_buffer(&wgpu::BufferDescriptor {
                label: Some("continuum-3d-indices"),
                size: indices.len() as u64,
                usage: wgpu::BufferUsages::INDEX | wgpu::BufferUsages::COPY_DST,
                mapped_at_creation: false,
            });
            queue.write_buffer(&ibuf, 0, indices);
            pipeline.vertex_buffer = Some(vbuf);
            pipeline.index_buffer = Some(ibuf);
            pipeline.index_count = self.scene.indices.len() as u32;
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
            pass.set_pipeline(&pipeline.scene_pipeline);
            pass.set_bind_group(0, &pipeline.scene_bind, &[]);
            pass.set_vertex_buffer(0, vb.slice(..));
            pass.set_index_buffer(ib.slice(..), wgpu::IndexFormat::Uint32);
            pass.draw_indexed(0..pipeline.index_count, 0, 0..1);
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
