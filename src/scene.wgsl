struct Uniforms {
    view_proj: mat4x4<f32>,
    eye: vec4<f32>,
    // x = face alpha: .50 at rest, .60 while the model is being turned.
    alpha: vec4<f32>,
};

@group(0) @binding(0) var<uniform> u: Uniforms;

struct VsIn {
    @location(0) pos: vec3<f32>,
    @location(1) normal: vec3<f32>,
    @location(2) color: vec3<f32>,
    @location(3) kind: f32,
    @location(4) alpha: f32,
};

struct VsOut {
    @builtin(position) clip: vec4<f32>,
    @location(0) color: vec3<f32>,
    @location(1) normal: vec3<f32>,
    @location(2) alpha: f32,
    @location(3) world: vec3<f32>,
    @location(4) kind: f32,
};

@vertex
fn vs_main(in: VsIn) -> VsOut {
    var out: VsOut;
    out.clip = u.view_proj * vec4<f32>(in.pos, 1.0);
    out.color = in.color;
    out.normal = in.normal;
    out.alpha = in.alpha;
    out.world = in.pos;
    out.kind = in.kind;
    return out;
}

@fragment
fn fs_main(in: VsOut) -> @location(0) vec4<f32> {
    // one directional light, fixed in world space, plus ambient
    let l = normalize(vec3<f32>(0.45, 0.35, 0.82));
    let lam = abs(dot(normalize(in.normal), l));
    let shade = 0.42 + 0.58 * lam;
    // 50% coverage: the surfaces stay solid-shaded, but what is behind them
    // reads through - the number is Amr's starting point, not a guess.
    return vec4<f32>(in.color * shade, u.alpha.x * in.alpha);
}

// The edges: the frame's own line colours, measured off the drawing. Thin light
// grey for the structure, orange for the columns - opaque in both cases.
@fragment
fn fs_edge(in: VsOut) -> @location(0) vec4<f32> {
    let c = in.color;
    // The selection marker is dashed: a stipple along the world position, so the
    // gaps keep their size whatever the zoom.
    if in.kind > 1.5 {
        let d = (in.world.x + in.world.y) * 0.012;
        if fract(d) > 0.55 {
            discard;
        }
        return vec4<f32>(c, 1.0);
    }
    let is_column = c.r > 0.85 && c.b < 0.55;
    let grey = vec3<f32>(0.36, 0.355, 0.35);
    let orange = vec3<f32>(0.71, 0.16, 0.06);
    return vec4<f32>(select(grey, orange, is_column), 1.0);
}

// ---- blit: our colour target over the shell's surface
@group(0) @binding(0) var src: texture_2d<f32>;
@group(0) @binding(1) var samp: sampler;

struct BlitOut {
    @builtin(position) clip: vec4<f32>,
    @location(0) uv: vec2<f32>,
};

@vertex
fn vs_blit(@builtin(vertex_index) i: u32) -> BlitOut {
    var pos = array<vec2<f32>, 3>(vec2<f32>(-1.0, -1.0), vec2<f32>(3.0, -1.0), vec2<f32>(-1.0, 3.0));
    var uv = array<vec2<f32>, 3>(vec2<f32>(0.0, 1.0), vec2<f32>(2.0, 1.0), vec2<f32>(0.0, -1.0));
    var out: BlitOut;
    out.clip = vec4<f32>(pos[i], 0.0, 1.0);
    out.uv = uv[i];
    return out;
}

@fragment
fn fs_blit(in: BlitOut) -> @location(0) vec4<f32> {
    return textureSample(src, samp, in.uv);
}
