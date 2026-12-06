# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 The Lux Acris authors
"""Upscale and Downscale for the browser."""
import json

HEADER = '// SPDX-' 'License-Identifier: GPL-3.0-only\n// Copyright 2026 The Lux Acris authors\n'

_COMMON = """
@group(0) @binding(0) var a0: @SOURCE@;
@group(0) @binding(1) var a1: texture_storage_2d<rgba16float, write>;
@group(0) @binding(2) var<storage, read> a2: array<f32>;
@group(0) @binding(3) var a3: texture_2d<f32>;
@group(0) @binding(4) var<uniform> u: vec4u;
fn f0(p: vec2i) -> vec3f {
  let q = clamp(p, vec2i(0), vec2i(u.xy) - 1);
  return @LOAD@.rgb;
}
fn f1(t: f32) -> f32 {
  let z = abs(t) * (@N@.0 - 1.0) / @R@;
  let i = u32(z);
  if (i >= @N@u - 1u) { return 0.0; }
  return mix(a2[i], a2[i+1u], fract(z));
}
"""

_UP = """
@compute @workgroup_size(8, 8) fn main(@builtin(global_invocation_id) id: vec3u) {
  let p = vec2i(id.xy);
  if (any(id.xy >= textureDimensions(a1))) { return; }
  let s = vec2f(u.xy) / vec2f(u.zw);
  let b = (vec2f(p) + 0.5) * s - 0.5;
  var c = vec3f(0.0);
  var v = 0.0;
  let q = vec2i(floor(b));
  if (@FIRST@) {
    if (u.x == u.z) { textureStore(a1, p, vec4f(f0(p), 1.0)); return; }
    for (var j = 1 - @I@; j <= @I@; j++) {
      let w = f1(f32(q.x+j)-b.x);
      c += w * f0(vec2i(q.x+j,p.y)); v += w;
    }
  } else {
    if (u.y == u.w) {
      c = textureLoad(a3,p,0).rgb; v = 1.0;
    } else {
      for (var j = 1 - @I@; j <= @I@; j++) {
        let w = f1(f32(q.y+j)-b.y);
        c += w * textureLoad(a3,vec2i(p.x,clamp(q.y+j,0,i32(u.y)-1)),0).rgb; v += w;
      }
    }
  }
  c /= v;
@X@@Y@  if (!@FIRST@) {
    var l = vec3f(1e30); var h = -l; var m = l; var n = h;
    for (var j = select(-1,0,u.y == u.w); j <= select(2,0,u.y == u.w); j++) {
      for (var i = select(-1,0,u.x == u.z); i <= select(2,0,u.x == u.z); i++) {
        let t = f0(q + vec2i(i,j)); m = min(m,t); n = max(n,t);
        if (i >= 0 && i <= 1 && j >= 0 && j <= 1) { l = min(l,t); h = max(h,t); }
      }
    }
    let r = vec2f(u.zw) / vec2f(u.xy);
    let g = select(select(min(r.x,r.y), r.x, u.y == u.w), r.y, u.x == u.z);
    let a = @P8@ + (@P7@ - @P8@) * clamp((@P10@ - g) / (@P10@ - 1.0),0.0,1.0);
    let d = clamp(1.0 - (h-l)/max(n-m,vec3f(1e-6)),vec3f(0.0),vec3f(1.0));
    c = mix(c,clamp(c,l,h),a + (@P7@ - a)*pow(d,vec3f(@P9@)));
  }
  textureStore(a1,p,vec4f(c,1.0));
}
"""

_DOWN = """
fn f2(t: vec3f) -> vec3f {
  let v = max(t, vec3f(0.0));
  return select(v / 12.92, pow((v + 0.055) / 1.055, vec3f(2.4)), v > vec3f(0.04045));
}
fn f3(t: vec3f) -> vec3f {
  let v = max(t, vec3f(0.0));
  return select(v * 12.92, 1.055 * pow(v, vec3f(1.0/2.4)) - 0.055, v > vec3f(0.0031308));
}
@compute @workgroup_size(8,8) fn main(@builtin(global_invocation_id) id: vec3u) {
  let p = vec2i(id.xy);
  if (any(id.xy >= textureDimensions(a1))) { return; }
  let s = vec2f(u.xy) / vec2f(u.zw);
  let b = (vec2f(p) + 0.5)*s - 0.5;
  let t = select(b.y,b.x,@FIRST@);
  let a = select(s.y,s.x,@FIRST@);
  var c = vec3f(0.0); var v = 0.0;
  for (var i = i32(floor(t-@R@*a)); i <= i32(ceil(t+@R@*a)); i++) {
    let w = f1((f32(i)-t)/a);
    if (@FIRST@) { c += w * quantizeToF16(f2(f0(vec2i(i,p.y)))); }
    else { c += w * textureLoad(a3,vec2i(p.x,clamp(i,0,i32(u.y)-1)),0).rgb; }
    v += w;
  }
  c /= v;
  if (!@FIRST@) {
    let d = @A@*s + 1e-4;
    let q = vec2i(ceil(b-d)); let e = vec2i(floor(b+d));
    var l = vec3f(1e9); var h = -l;
    for (var j=q.y; j<=e.y; j++) {
      for (var i=q.x; i<=e.x; i++) {
        let k = f0(vec2i(i,j)); l = min(l,k); h = max(h,k);
      }
    }
    c = f3(clamp(c,f2(l),f2(h)));
  }
  textureStore(a1,p,vec4f(c,1.0));
}
"""

_HOST = """
globalThis.LuxAcris@NAME@ = (() => {
  const code = @CODE@;
  const compiled = new WeakMap();
  async function create(device) {
    let shared = compiled.get(device);
    if (!shared) {
      const t = new Float32Array(@V@);
      const data = device.createBuffer({size:t.byteLength, usage:GPUBufferUsage.STORAGE | GPUBufferUsage.COPY_DST});
      device.queue.writeBuffer(data,0,t);
      const pipes = {};
      for (const kind of ['external','texture']) {
        const ext = kind === 'external';
        const layout = device.createBindGroupLayout({entries:[
          {binding:0, visibility:GPUShaderStage.COMPUTE, ...(ext ? {externalTexture:{}} : {texture:{}})},
          {binding:1, visibility:GPUShaderStage.COMPUTE, storageTexture:{access:'write-only',format:'rgba16float'}},
          {binding:2, visibility:GPUShaderStage.COMPUTE, buffer:{type:'read-only-storage'}},
          {binding:3, visibility:GPUShaderStage.COMPUTE, texture:{}},
          {binding:4, visibility:GPUShaderStage.COMPUTE, buffer:{type:'uniform'}}
        ]});
        const pl = device.createPipelineLayout({bindGroupLayouts:[layout]});
        pipes[kind] = [true,false].map(first => device.createComputePipelineAsync({layout:pl, compute:{
          module:device.createShaderModule({code:code.replaceAll('@FIRST@',String(first))
            .replace('@SOURCE@', ext ? 'texture_external' : 'texture_2d<f32>')
            .replace('@LOAD@', ext ? 'textureLoad(a0,q)' : 'textureLoad(a0,q,0)')}),
          entryPoint:'main'}}));
      }
      shared = {data, ready:Promise.all([...pipes.external,...pipes.texture])};
      compiled.set(device,shared);
    }
    const pipes = await shared.ready;
    const u = device.createBuffer({size:16,usage:GPUBufferUsage.UNIFORM | GPUBufferUsage.COPY_DST});
    const make = (w,h) => device.createTexture({size:[w,h],format:'rgba16float',
      usage:GPUTextureUsage.TEXTURE_BINDING | GPUTextureUsage.STORAGE_BINDING});
    const spare = make(1,1);
    const spareView = spare.createView();
    let key = '', textures = [], views = [];
    function encode(pass,src,kind,w,h,x,y) {
      const next = [w,h,x,y].join(',');
      if (key !== next) {
        textures.forEach(t => t.destroy());
        textures = [make(x,h),make(x,y)];
        views = textures.map(t => t.createView());
        device.queue.writeBuffer(u,0,new Uint32Array([w,h,x,y]));
        key = next;
      }
      for (let i=0; i<2; i++) {
        const pipe = pipes[(kind === 'external' ? 0 : 2)+i];
        const resources = [src,views[i],{buffer:shared.data},i ? views[0] : spareView,{buffer:u}];
        pass.setPipeline(pipe);
        pass.setBindGroup(0,device.createBindGroup({layout:pipe.getBindGroupLayout(0),
          entries:resources.map((resource,binding) => ({resource,binding}))}));
        pass.dispatchWorkgroups(Math.ceil(x/8),Math.ceil((i ? y : h)/8));
      }
      return views[1];
    }
    return {resizes:true,encode,destroy() { u.destroy(); spare.destroy(); textures.forEach(t => t.destroy()); }};
  }
  return {create@EXTRA@};
})();
"""


def script(gen):
    up = gen.__name__.endswith('.upscale')
    d = gen.DESIGN
    if up:
        n, r = gen.N0, d['p5']
        t = gen.t0(*(d[f'p{i}'] for i in range(7)))
        code = _UP.replace('@I@', str(r))
        x = """  if (@FIRST@ && u.x != u.z && u.y != u.w) {
    let a = f0(vec2i(q.x,p.y)); let b1 = f0(vec2i(q.x+1,p.y));
    c = mix(c,clamp(c,min(a,b1),max(a,b1)),@K@);
  }
"""
        y = """  if (!@FIRST@ && u.x != u.z && u.y != u.w) {
    let a = textureLoad(a3,vec2i(p.x,clamp(q.y,0,i32(u.y)-1)),0).rgb;
    let b1 = textureLoad(a3,vec2i(p.x,clamp(q.y+1,0,i32(u.y)-1)),0).rgb;
    c = mix(c,clamp(c,min(a,b1),max(a,b1)),@K@);
  }
"""
        for token, key, body in (('@X@', 'p11', x), ('@Y@', 'p12', y)):
            code = code.replace(token, body.replace('@K@', str(float(d[key]))) if d.get(key) else '')
        for i in (7, 8, 9, 10):
            code = code.replace(f'@P{i}@', str(float(d[f'p{i}'])))
    else:
        n, r = gen.A6, d['p3']
        t = [gen.t0(r * k / (n - 1)) for k in range(n)]
        code = _DOWN.replace('@A@', str(float(gen.A5)))
    code = (_COMMON + code).replace('@N@', str(n)).replace('@R@', str(float(r)))
    return (HEADER + _HOST.lstrip().replace('@NAME@', 'Upscale' if up else 'Downscale')
            .replace('@CODE@', json.dumps(code)).replace('@V@', json.dumps(t, separators=(',', ':')))
            .replace('@EXTRA@', '' if up else f', minimum:{gen.R_MIN}'))
