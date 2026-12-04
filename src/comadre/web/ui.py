"""What every page shares: the page shell (inline CSS and JS, no fonts or libraries, so it loads fast on 3G inside
WhatsApp's browser), the icons drawn inline, and small HTML helpers.

Every action is a POST of JSON to the page's own path; the answer is {ok, msg}. On success the page fetches itself
again and swaps <main>, so what she sees is what is stored. Without signal nothing is lost: the form stays as she
left it and the message says so.
"""

from __future__ import annotations

import html
from dataclasses import dataclass, field

e = html.escape

PATHS = {
    "fire": '<path d="M12 3c.6 3 4.5 5 4.5 9.5a4.5 4.5 0 0 1-9 0c0-2.2 1-3.6 2.2-4.6.1 2 1 3.1 2.3 3.1-.2-3.3-1-5.3 0-8z"/>',
    "drop": '<path d="M12 3.5c3.5 4.5 6 7.6 6 10.5a6 6 0 0 1-12 0c0-2.9 2.5-6 6-10.5z"/>',
    "phone": '<path d="M5 4h4l2 5-2.5 1.5a11 11 0 0 0 5 5L15 13l5 2v4a2 2 0 0 1-2 2A16 16 0 0 1 3 6a2 2 0 0 1 2-2z"/>',
    "child": '<circle cx="12" cy="5.5" r="2.5"/><path d="M8 21v-5.5L6 12l3.5-2.5h5L18 12l-2 3.5V21M12 15v6"/>',
    "sprout": '<path d="M12 21v-9"/><path d="M12 12C12 8 9.5 5 4.5 5c0 4.5 3 7 7.5 7z"/>'
              '<path d="M12 14c0-4 2.5-7 7.5-7 0 4.5-3 7-7.5 7z"/>',
    "coin": '<circle cx="12" cy="12" r="9"/><path d="M15 9.2c-.6-.9-1.7-1.4-3-1.4-1.7 0-2.8.9-2.8 2.1 0 2.9 6 1.5 6 4.3 '
            '0 1.2-1.2 2.1-3 2.1-1.4 0-2.6-.6-3.2-1.6M12 6v12"/>',
    "check": '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
    "x": '<path d="M6.5 6.5l11 11M17.5 6.5l-11 11"/>',
    "bell": '<path d="M6 16.5V11a6 6 0 0 1 12 0v5.5l1.5 1.5h-15z"/><path d="M10 20.5a2 2 0 0 0 4 0"/>',
    "scale": '<path d="M12 4v16M7.5 20h9M4.5 7.5h15M12 4.5"/><path d="M4.5 7.5L2 13.5a2.6 2.6 0 0 0 5 0zM19.5 7.5L17 13.5a2.6 '
             '2.6 0 0 0 5 0z"/>',
    "camera": '<path d="M3.5 8h3.5l1.8-2.5h6.4L17 8h3.5v11h-17z"/><circle cx="12" cy="13.3" r="3.4"/>',
    "clock": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3.2 2"/>',
    "moon": '<path d="M19.5 14.5A8 8 0 1 1 9.5 4.5a6.3 6.3 0 0 0 10 10z"/>',
    "pot": '<path d="M4 10.5h16v2.5a6 6 0 0 1-6 6h-4a6 6 0 0 1-6-6z"/><path d="M2.5 10.5h19M9 7.5c0-1.2 1.2-1.2 1.2-2.5'
           'M13.8 7.5c0-1.2 1.2-1.2 1.2-2.5"/>',
    "heart": '<path d="M12 20s-7.5-4.6-7.5-10.2A4.2 4.2 0 0 1 12 7.3a4.2 4.2 0 0 1 7.5 2.5C19.5 15.4 12 20 12 20z"/>',
    "cacao": '<path d="M12 2.8c4 2.6 6 6.2 6 9.2s-2 7.4-6 9.2c-4-1.8-6-6.2-6-9.2s2-6.6 6-9.2z"/><path d="M12 3.5v17M9 6.5'
             'c-.8 3.5-.8 7.5 0 11M15 6.5c.8 3.5.8 7.5 0 11"/>',
    "work": '<rect x="3" y="7.5" width="18" height="12" rx="2"/><path d="M9 7.5V5.2h6v2.3M3 12.5h18"/>',
    "home": '<path d="M3 11.2l9-7.2 9 7.2"/><path d="M5.5 9.5V20h13V9.5M10 20v-5.5h4V20"/>',
    "people": '<circle cx="8" cy="8" r="3"/><circle cx="16.5" cy="8.5" r="2.5"/><path d="M2.5 20c0-3.6 2.4-6 5.5-6s5.5 '
              '2.4 5.5 6M14 14.4c.8-.3 1.6-.4 2.5-.4 2.9 0 5 2.2 5 5.5"/>',
    "sun": '<circle cx="12" cy="12" r="4"/><path d="M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.3 5.3l1.4 1.4M17.3 17.3l1.4 '
           '1.4M5.3 18.7l1.4-1.4M17.3 6.7l1.4-1.4"/>',
    "rest": '<path d="M3 17.5c3-4 15-4 18 0M5 17.5V20M19 17.5V20M12 4v3"/><path d="M8 10.5h8l-1 3.5H9z"/>',
    "flag": '<path d="M5.5 21V3.5M5.5 4h11.5l-2.2 4.2L17 12.5H5.5"/>',
    "play": '<path d="M8 5l11 7-11 7z"/>',
    "search": '<circle cx="10.5" cy="10.5" r="6"/><path d="M20 20l-5-5"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "minus": '<path d="M5 12h14"/>',
    "back": '<path d="M15 5l-7 7 7 7"/>',
    "next": '<path d="M9 5l7 7-7 7"/>',
    "alert": '<path d="M12 3.5l9.5 17h-19z"/><path d="M12 10v4.5M12 17.5v.3"/>',
    "truck": '<path d="M2.5 6.5h11.5v10H2.5zM14 10h4l3.5 3.5v3H14"/><circle cx="6.5" cy="17.5" r="2"/>'
             '<circle cx="17.5" cy="17.5" r="2"/>',
    "receipt": '<path d="M6 3h12v18l-3-1.8-3 1.8-3-1.8L6 21z"/><path d="M9 8h6M9 11.5h6M9 15h3.5"/>',
    "wait": '<path d="M6.5 3h11M6.5 21h11M7.5 3c0 5.5 9 5.5 9 9s-9 3.5-9 9M16.5 3c0 5.5-9 5.5-9 9s9 3.5 9 9"/>',
    "door": '<path d="M13.5 3.5h6v17h-6M10 8l-4 4 4 4M6 12h10"/>',
    "in": '<path d="M10.5 3.5h-6v17h6M14 8l4 4-4 4M18 12H8"/>',
    "lock": '<rect x="5" y="10.5" width="14" height="10" rx="2"/><path d="M8.5 10.5V7.5a3.5 3.5 0 0 1 7 0v3"/>',
    "calendar": '<rect x="3.5" y="5" width="17" height="15.5" rx="2"/><path d="M3.5 10h17M8 3v4M16 3v4"/>',
    "chart": '<path d="M4 20.5h16.5M7 17v-5M12 17V7M17 17v-8"/>',
    "send": '<path d="M3.5 11.5L20.5 4l-6.5 16.5-3-6.5z"/><path d="M11 14l9.5-10"/>',
}

LOGO = ('<svg class="logo" viewBox="0 0 100 100" aria-hidden="true"><circle cx="40" cy="28" r="17" fill="currentColor"/>'
        '<path fill="currentColor" d="M27 43c-7 4-13 15-12 28 2 18 23 27 45 22 14-3 23-12 26-22 2-6-5-10-9-5-7 8-17 '
        '12-29 10-10-2-16-10-18-20-1-6-1-11-3-13z"/><circle cx="58" cy="58" r="12" fill="#C4603A"/></svg>')

CSS = """
:root{--f:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;--bg:#F6E7CF;--card:#FFFAF1;--ink:#3A1E17;--brown:#55291F;--soft:#7B5C4F;--line:#E9D4B6;--terra:#B4502E;
--terra-d:#94401F;--ok:#4C7432;--ok-bg:#E6EFD8;--wait:#9A6510;--wait-bg:#FAE9C4;--bad:#A3321F;--bad-bg:#F8DCD2;
--shadow:0 1px 0 #E2C9A6,0 6px 18px -12px #55291F66}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--ink);font:18px/1.4 var(--f)}
.top{background:var(--brown);color:#FBEAD2;padding:14px 16px 22px;border-radius:0 0 26px 26px}
.top .row{display:flex;align-items:center;gap:12px;max-width:640px;margin:auto}
.logo{width:44px;height:44px;flex:none;color:#F6E3C6}
.top h1{margin:0;font-size:24px;line-height:1.15}.top p{margin:2px 0 0;color:#E9CBA8;font-size:16px}
main{max-width:640px;margin:auto;padding:4px 16px 120px}
.card{background:var(--card);border-radius:20px;padding:16px;margin:14px 0;box-shadow:var(--shadow)}
h2{font-size:20px;margin:0 0 10px;display:flex;align-items:center;gap:10px}
h3{font-size:18px;margin:14px 0 6px}
.i{width:26px;height:26px;flex:none;fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round;
stroke-linejoin:round;vertical-align:middle}
.i.s{width:20px;height:20px}.i.l{width:34px;height:34px}
h2 .i{color:var(--terra)}
.muted{color:var(--soft)}.small{font-size:15px}
.big{font-size:44px;font-weight:800;line-height:1.05;letter-spacing:-.5px}
.hero{background:var(--terra);color:#fff;border-radius:22px;padding:18px;margin:-12px 0 14px;box-shadow:var(--shadow)}
.hero .big{color:#fff}.hero p{margin:4px 0 0;color:#FCE3D4}
.split{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.stat{background:var(--card);border-radius:18px;padding:12px 14px;box-shadow:var(--shadow)}
.stat b{display:block;font-size:30px;line-height:1.1;color:var(--terra)}.stat span{font-size:15px;color:var(--soft)}
.btn{display:flex;align-items:center;justify-content:center;gap:10px;width:100%;min-height:56px;padding:10px 18px;
border:0;border-radius:16px;font:700 18px/1.2 var(--f);color:#fff;background:var(--terra);cursor:pointer;
text-decoration:none;touch-action:manipulation}
.btn:active{transform:translateY(1px);filter:brightness(.95)}
.btn.ok{background:var(--ok)}.btn.no{background:#fff;color:var(--bad);box-shadow:inset 0 0 0 2px var(--bad)}
.btn.ghost{background:#fff;color:var(--brown);box-shadow:inset 0 0 0 2px var(--line)}
.btn.dark{background:var(--brown)}
.btn.sm{min-height:48px;font-size:16px;padding:8px 12px;border-radius:14px}
.btn[disabled]{opacity:.55}.btn.busy{position:relative;color:transparent}
.btn.busy::after{content:"";position:absolute;width:22px;height:22px;border:3px solid #fff8;border-top-color:#fff;
border-radius:50%;animation:spin .8s linear infinite}.btn.ghost.busy::after,.btn.no.busy::after{border-color:#0002;
border-top-color:var(--brown)}
@keyframes spin{to{transform:rotate(360deg)}}
.btns{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-top:12px}
.list{list-style:none;margin:0;padding:0}
.list>li{padding:12px 0;border-top:1px solid var(--line)}.list>li:first-child{border-top:0;padding-top:2px}
.line{display:flex;align-items:center;gap:12px}.line .grow{flex:1;min-width:0}
.pill{display:inline-flex;align-items:center;justify-content:center;gap:6px;border-radius:99px;padding:4px 12px;font-size:15px;
font-weight:700;white-space:nowrap}
.pill.ok{background:var(--ok-bg);color:var(--ok)}.pill.wait{background:var(--wait-bg);color:var(--wait)}
.pill.bad{background:var(--bad-bg);color:var(--bad)}.pill.off{background:#EFE3D1;color:var(--soft)}
.amount{font-size:24px;font-weight:800}
.empty{color:var(--soft);margin:4px 0}
.av{width:52px;height:52px;border-radius:50%;flex:none;display:grid;place-items:center;font-weight:800;
font-size:19px;color:#fff;background:var(--terra);object-fit:cover}
label.f{display:block;font-weight:700;margin:16px 0 8px}
input[type=text],input[type=search],input[type=date],input:not([type]),input[inputmode],select{width:100%;
min-height:56px;border:2px solid var(--line);border-radius:14px;background:#fff;padding:10px 14px;
font:600 19px var(--f);color:var(--ink)}
input:focus,select:focus{outline:3px solid #B4502E55;border-color:var(--terra)}
.seg{display:flex;gap:8px;flex-wrap:wrap}.seg label{flex:1;min-width:120px}
.seg input{position:absolute;opacity:0;pointer-events:none}
.seg span{display:flex;align-items:center;justify-content:center;gap:8px;min-height:56px;border-radius:14px;
background:#fff;box-shadow:inset 0 0 0 2px var(--line);font-weight:700;padding:6px 10px;text-align:center}
.seg input:checked+span{background:var(--brown);color:#fff;box-shadow:none}
.seg input:focus-visible+span{outline:3px solid #B4502E88}
.step{display:grid;grid-template-columns:72px 1fr 72px;gap:10px;align-items:center}
.step button{height:72px;border-radius:18px;border:0;background:var(--brown);color:#fff;display:grid;
place-items:center;touch-action:manipulation}
.step button .i{width:34px;height:34px;stroke-width:2.6}
.step input{text-align:center;font-size:36px;font-weight:800;min-height:72px}
.photo{display:flex;align-items:center;gap:12px;min-height:56px;border:2px dashed #CDAE88;border-radius:14px;
padding:10px 14px;color:var(--brown);font-weight:700;cursor:pointer}
.photo input{display:none}.preview{max-width:100%;max-height:220px;border-radius:12px;margin-top:10px;display:block}
.tabs{display:grid;grid-template-columns:1fr 1fr;background:#EAD5B5;border-radius:16px;padding:4px;margin:14px 0}
.tabs a,.tabs button{min-height:50px;border:0;border-radius:13px;display:flex;align-items:center;justify-content:center;
gap:8px;font:700 17px var(--f);color:var(--brown);background:none;text-decoration:none}
.tabs .on{background:var(--card);box-shadow:var(--shadow)}
.nav{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.nav a{display:flex;flex-direction:column;gap:6px;background:var(--card);border-radius:18px;padding:14px;
color:var(--brown);text-decoration:none;font-weight:700;box-shadow:var(--shadow);min-height:84px}
.nav a .i{color:var(--terra);width:30px;height:30px}
.bar{height:12px;border-radius:99px;background:#EAD9C2;overflow:hidden}.bar i{display:block;height:100%;
background:var(--ok);border-radius:99px}
.toast{position:fixed;left:12px;right:12px;bottom:14px;z-index:9;max-width:616px;margin:auto;border-radius:18px;
padding:16px 18px;font-weight:700;display:flex;gap:12px;align-items:flex-start;color:#fff;background:var(--ok);
box-shadow:0 10px 30px -8px #0007}
.toast.bad{background:var(--bad)}.toast[hidden]{display:none}
.sheet{position:fixed;inset:0;z-index:8;background:#2A140E99;display:flex;align-items:flex-end}
.sheet[hidden]{display:none}
.sheet>div{background:var(--bg);width:100%;max-width:640px;margin:auto auto 0;border-radius:24px 24px 0 0;
padding:18px 16px 28px;max-height:88vh;overflow:auto}
.sheet .btn{margin-top:10px}
details>summary{cursor:pointer;color:var(--soft);font-weight:700;min-height:44px;display:flex;align-items:center}
.foot{text-align:center;color:var(--soft);font-size:14px;margin-top:24px}
.legend{list-style:none;padding:0;margin:8px 0 0;display:grid;grid-template-columns:1fr 1fr;gap:4px 12px}
.legend li{display:flex;align-items:center;gap:8px;font-size:15px}.legend b{margin-left:auto;white-space:nowrap}
.dot{width:14px;height:14px;border-radius:5px;flex:none}
.cmp{display:grid;grid-template-columns:96px 1fr;gap:6px 10px;align-items:center;font-size:15px}
.cmp .bars{display:grid;gap:3px}.cmp .b{display:flex;align-items:center;gap:6px}
.cmp .b span{display:block;height:14px;border-radius:6px;min-width:3px;max-width:78%}
.cmp .b em{font-style:normal;font-size:13px;font-weight:700;color:var(--soft);white-space:nowrap}
"""

JS = """
var $=function(s,r){return (r||document).querySelector(s)};
function toast(msg,bad){var t=$('#toast');t.querySelector('span').textContent=msg;t.className='toast'+(bad?' bad':'');
t.hidden=false;clearTimeout(t._h);t._h=setTimeout(function(){t.hidden=true},bad?10000:5000)}
function fields(el){var d={};var f=el.closest('form');if(f){new FormData(f).forEach(function(v,k){
if(typeof v==='string')d[k]=v})}for(var k in el.dataset)d[k]=el.dataset[k];return d}
async function refresh(){try{var r=await fetch(location.href,{cache:'no-store'});var d=new DOMParser()
.parseFromString(await r.text(),'text/html');var m=d.getElementById('m');if(m){$('#m').replaceWith(m);
document.dispatchEvent(new Event('swap'))}}catch(e){}}
async function send(data,btn){if(btn){if(btn.disabled)return null;btn.disabled=true;btn.classList.add('busy')}
try{var r=await fetch(location.pathname,{method:'POST',headers:{'Content-Type':'application/json'},
body:JSON.stringify(data)});var j=await r.json().catch(function(){return{}});
if(!r.ok||!j.ok){toast(j.msg||'No se pudo guardar. Prueba otra vez.',true);return null}
var sheet=btn&&btn.closest('.sheet');if(sheet)sheet.hidden=true;
var f=btn&&btn.closest('form[data-reset]');if(f)f.reset();toast(j.msg);if(!j.keep)await refresh();return j}
catch(e){toast('No hay señal y no se guardó. Lo que pusiste sigue aquí: prueba otra vez cuando haya señal.',true);
return null}finally{if(btn){btn.disabled=false;btn.classList.remove('busy')}}}
document.addEventListener('click',function(ev){var b=ev.target.closest('[data-act]');if(b){ev.preventDefault();
var f=b.closest('form');if(f&&!f.reportValidity())return;send(fields(b),b);return}
var o=ev.target.closest('[data-open]');if(o){ev.preventDefault();$('#'+o.dataset.open).hidden=false;return}
var c=ev.target.closest('[data-close]');if(c||ev.target.classList.contains('sheet')){ev.preventDefault();
(c?c.closest('.sheet'):ev.target).hidden=true;return}
var s=ev.target.closest('[data-step]');if(s){ev.preventDefault();var i=s.parentNode.querySelector('input');
var v=Math.max(+(i.min||0),Math.round(((parseFloat((i.value||'0').replace(',','.'))||0)+(+s.dataset.step))*2)/2);
i.value=v;i.dispatchEvent(new Event('input',{bubbles:true}))}});
document.addEventListener('change',function(ev){var i=ev.target;if(!i.matches('input[type=file][data-photo]'))return;
var file=i.files&&i.files[0];if(!file)return;var img=new Image(),u=URL.createObjectURL(file);img.onload=function(){
var m=+(i.dataset.max||1024),k=Math.min(1,m/Math.max(img.width,img.height)),c=document.createElement('canvas');
c.width=Math.round(img.width*k);c.height=Math.round(img.height*k);c.getContext('2d').drawImage(img,0,0,c.width,c.height);
var data=c.toDataURL('image/jpeg',.72);URL.revokeObjectURL(u);var box=i.closest('form')||i.parentNode.parentNode;
var h=box.querySelector('[name="'+i.dataset.photo+'"]');if(h)h.value=data;var p=box.querySelector('.preview');
if(p){p.src=data;p.hidden=false}if(i.dataset.auto){var d={};for(var k2 in i.dataset)d[k2]=i.dataset[k2];
d.act=i.dataset.auto;d.photo=data;send(d,null)}};img.src=u});
"""


def icon(name: str, cls: str = "") -> str:
    return f'<svg class="i {cls}" viewBox="0 0 24 24" aria-hidden="true">{PATHS[name]}</svg>'


@dataclass
class Ctx:
    """Who opened the page and under which path: /v/<token> for a person's link, /p/<PANEL_KEY> for the panel."""
    app: object
    who: object
    prefix: str
    query: dict = field(default_factory=dict)

    def href(self, slug: str) -> str:
        return f"{self.prefix}/{slug}"

    @property
    def actor_id(self) -> int | None:
        return self.who["id"] if hasattr(self.who, "keys") else None


def page(title: str, subtitle: str, body: str, *, script: str = "") -> str:
    return f"""<!doctype html><html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#55291F"><meta name="robots" content="noindex">
<title>{e(title)} · Comadre</title><style>{CSS}</style></head><body>
<header class="top"><div class="row">{LOGO}<div><h1>{e(title)}</h1><p>{e(subtitle)}</p></div></div></header>
<main id="m">{body}</main>
<div id="toast" class="toast" role="status" aria-live="polite" hidden>{icon("check")}<span></span></div>
<script>{JS}{script}</script></body></html>"""


def card(title: str, icon_name: str, body: str, cls: str = "") -> str:
    return f'<section class="card {cls}"><h2>{icon(icon_name)}{e(title)}</h2>{body}</section>'


def initials(name: str) -> str:
    words = [w for w in name.split() if w[:1].isalpha()]
    return "".join(w[0] for w in words[:2]).upper() or "?"


AVATAR_COLORS = ["#B4502E", "#55291F", "#7A8B3C", "#C27C2C", "#8A4B6E", "#3F6E73", "#A0522D", "#6B4F2A"]


def avatar(name: str, seed: int) -> str:
    color = AVATAR_COLORS[seed % len(AVATAR_COLORS)]
    return f'<span class="av" style="background:{color}" aria-hidden="true">{e(initials(name))}</span>'


def pill(kind: str, text: str, icon_name: str = "") -> str:
    return f'<span class="pill {kind}">{icon(icon_name, "s") if icon_name else ""}{e(text)}</span>'

