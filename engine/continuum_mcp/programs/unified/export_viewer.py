# SPDX-License-Identifier: GPL-3.0-or-later
"""A single offline HTML 3D viewer (canvas, no CDN, no library) and an OBJ export."""
from __future__ import annotations

import json
from pathlib import Path

from . import geometry as g

TEMPLATE = r"""<!doctype html>
<html lang="ar" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>نموذج 3D</title>
<style>
*{box-sizing:border-box}body{margin:0;height:100vh;display:flex;background:#11151b;color:#e6e9ee;
font:14px/1.5 system-ui,"Segoe UI",Tahoma,sans-serif}
aside{width:340px;max-width:45vw;overflow:auto;padding:12px 16px;border-inline-end:1px solid #2a313c}
canvas{flex:1;min-width:0;touch-action:none;cursor:grab;direction:ltr}
h1{font-size:16px;margin:4px 0 10px}label{display:inline-flex;gap:4px;align-items:center;margin:0 0 6px 10px}
i{width:10px;height:10px;border-radius:2px;display:inline-block}
button{display:block;width:100%;text-align:right;background:#1a2029;color:inherit;border:1px solid #2a313c;
border-radius:6px;padding:7px 9px;margin:6px 0;font:inherit;cursor:pointer}
button.on{border-color:#ff5d5d;background:#2a1b1e}.critical b{color:#ff6b6b}.major b{color:#ffb454}
.minor b{color:#8ecbff}small{color:#9aa4b2;display:block}
@media(max-width:700px){body{flex-direction:column}aside{width:auto;max-width:none;height:45vh;order:2}}
</style></head><body>
<aside><h1 id="title"></h1><div id="layers"></div><button id="reset">رجّع المنظر الكامل</button><div id="issues"></div></aside>
<canvas id="c"></canvas>
<script>
const D=__DATA__;
const COLORS={wall:'#8b93a1',column:'#d97757',beam:'#c9a227',slab:'#4b5563',door:'#8a5a3b',window:'#4aa8c9',
pipe:'#3fbf7f',duct:'#4f8ef7',tray:'#b07cf0'};
const NAMES={wall:'حوائط',column:'أعمدة',beam:'كمرات',slab:'بلاطات',door:'أبواب',window:'شبابيك',pipe:'مواسير',
duct:'دكت',tray:'كابلات'};
const cv=document.getElementById('c'),ctx=cv.getContext('2d');
let yaw=-0.7,pitch=0.9,zoom=1,target,focus=new Set(),marker=null,hidden=new Set(['slab']);
const all=D.elements.flatMap(e=>e.f.map(p=>[p[0],p[1],e.z0]));
const lo=[0,1,2].map(i=>Math.min(...all.map(p=>p[i]))),hi=[0,1,2].map(i=>Math.max(...all.map(p=>p[i])));
const home=lo.map((v,i)=>(v+hi[i])/2),span=Math.max(hi[0]-lo[0],hi[1]-lo[1],4000);target=home;
function project(p){const x=p[0]-target[0],y=p[1]-target[1],z=p[2]-target[2];
 const a=x*Math.cos(yaw)-y*Math.sin(yaw),b=x*Math.sin(yaw)+y*Math.cos(yaw);
 const s=Math.min(cv.clientWidth,cv.clientHeight)/span*0.85*zoom;
 return [cv.clientWidth/2+a*s, cv.clientHeight/2-(b*Math.sin(pitch)+z*Math.cos(pitch))*s,
         b*Math.cos(pitch)-z*Math.sin(pitch)];}
function draw(){const dpr=window.devicePixelRatio||1;cv.width=cv.clientWidth*dpr;cv.height=cv.clientHeight*dpr;
 ctx.setTransform(dpr,0,0,dpr,0,0);ctx.clearRect(0,0,cv.clientWidth,cv.clientHeight);
 const faces=[];
 for(const e of D.elements){if(hidden.has(e.c))continue;const n=e.f.length;
  const top=e.f.map(p=>project([p[0],p[1],e.z1])),bot=e.f.map(p=>project([p[0],p[1],e.z0]));
  const push=(pts,shade)=>faces.push({pts,shade,e,d:pts.reduce((s,q)=>s+q[2],0)/pts.length});
  push(top,1.15);for(let i=0;i<n;i++){const j=(i+1)%n;push([bot[i],bot[j],top[j],top[i]],i%2?0.8:0.95);}}
 faces.sort((a,b)=>b.d-a.d);
 for(const f of faces){const hot=focus.has(f.e.id),dim=focus.size&&!hot;
  const c=hot?'#ff4d4d':COLORS[f.e.c];const n=parseInt(c.slice(1),16);
  const ch=s=>Math.min(255,Math.round(((n>>s)&255)*f.shade));
  ctx.globalAlpha=dim?0.18:(f.e.c==='wall'?0.55:0.95);ctx.fillStyle=`rgb(${ch(16)},${ch(8)},${ch(0)})`;
  ctx.beginPath();f.pts.forEach((q,i)=>i?ctx.lineTo(q[0],q[1]):ctx.moveTo(q[0],q[1]));ctx.closePath();ctx.fill();
  ctx.strokeStyle='rgba(0,0,0,.35)';ctx.lineWidth=.6;ctx.stroke();}
 ctx.globalAlpha=1;
 if(marker){const m=project(marker);ctx.strokeStyle='#fff';ctx.lineWidth=2;ctx.beginPath();
  ctx.arc(m[0],m[1],14,0,7);ctx.stroke();}}
document.getElementById('title').textContent=D.project+' | '+D.issues.length+' مشكلة';
for(const c of [...new Set(D.elements.map(e=>e.c))]){const l=document.createElement('label');
 const box=document.createElement('input');box.type='checkbox';box.checked=!hidden.has(c);
 box.onchange=()=>{box.checked?hidden.delete(c):hidden.add(c);draw()};
 const sw=document.createElement('i');sw.style.background=COLORS[c];
 l.append(box,sw,document.createTextNode(NAMES[c]||c));document.getElementById('layers').append(l);}
const list=document.getElementById('issues');
for(const s of D.issues){const b=document.createElement('button');b.className=s.severity;
 const t=document.createElement('b');t.textContent=s.title;const d=document.createElement('small');
 d.textContent=s.id+' · '+s.level+(s.grid?' محور '+s.grid:'')+' · '+s.detail;b.append(t,d);
 b.onclick=()=>{document.querySelectorAll('button.on').forEach(x=>x.classList.remove('on'));b.classList.add('on');
  focus=new Set(s.elements);marker=s.location;target=s.location;zoom=2.5;
  D.elements.filter(e=>focus.has(e.id)).forEach(e=>hidden.delete(e.c));draw()};
 list.append(b);}
document.getElementById('reset').onclick=()=>{focus=new Set();marker=null;target=home;zoom=1;yaw=-0.7;pitch=0.9;
 document.querySelectorAll('button.on').forEach(x=>x.classList.remove('on'));draw()};
let drag=null;cv.onpointerdown=e=>{drag=[e.clientX,e.clientY];cv.setPointerCapture(e.pointerId)};
cv.onpointerup=()=>drag=null;cv.onpointermove=e=>{if(!drag)return;yaw+=(e.clientX-drag[0])*0.008;
 pitch=Math.max(0.05,Math.min(1.57,pitch+(e.clientY-drag[1])*0.008));drag=[e.clientX,e.clientY];draw()};
cv.onwheel=e=>{e.preventDefault();zoom=Math.max(0.3,Math.min(20,zoom*(e.deltaY<0?1.12:0.89)));draw()};
window.onresize=draw;draw();
</script></body></html>
"""


def write_viewer(model: dict, issues: list, path) -> dict:
    data = {"project": model["project"]["name"],
            "elements": [{"id": e["id"], "c": e["category"], "f": e["footprint"], "z0": e["z0"], "z1": e["z1"]}
                         for e in model["elements"]
                         if e["category"] != "space" and not e["props"].get("reference")],
            "issues": [{k: i[k] for k in ("id", "title", "detail", "severity", "elements", "location",
                                          "level", "grid")} for i in issues]}
    # "<" is escaped so that text taken from a drawing can never close the script block.
    blob = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
    Path(path).write_text(TEMPLATE.replace("__DATA__", blob), encoding="utf-8")
    return {"path": str(path), "elements": len(data["elements"])}


def write_obj(model: dict, path) -> dict:
    """Wavefront OBJ in metres, Z up, one group per element (Blender, Unreal, any viewer)."""
    lines, offset, count = ["# unified_bim, metres, Z up"], 0, 0
    for e in model["elements"]:
        if e["category"] == "space" or e["props"].get("reference"):
            continue
        ring = g.ccw(e["footprint"])
        n = len(ring)
        lines.append(f"g {e['category']}_{count}")
        for z in (e["z0"], e["z1"]):
            lines += [f"v {x / 1000:.4f} {y / 1000:.4f} {z / 1000:.4f}" for x, y in ring]
        lines.append("f " + " ".join(str(offset + i + 1) for i in reversed(range(n))))
        lines.append("f " + " ".join(str(offset + n + i + 1) for i in range(n)))
        for i in range(n):
            j = (i + 1) % n
            lines.append(f"f {offset + i + 1} {offset + j + 1} {offset + n + j + 1} {offset + n + i + 1}")
        offset += 2 * n
        count += 1
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"path": str(path), "elements": count}
