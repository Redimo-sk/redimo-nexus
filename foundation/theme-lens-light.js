// Optional local illumination for an existing theme button. Rendering, preference and focus belong to the host.
const selector='button[data-rd-theme-optical]',flag='data-rd-optical-light';
const root=document.documentElement,reduced=matchMedia('(prefers-reduced-motion: reduce)'),forced=matchMedia('(forced-colors: active)');
let elements=[],point=null,frame=0,enabled=true;
function clear(el){el.removeAttribute(flag);for(const k of ['--rd-lx','--rd-ly'])el.style.removeProperty(k);}
function sync(){
  const next=Array.from(document.querySelectorAll(selector));for(const el of elements)if(!next.includes(el))clear(el);
  elements=next;
  // Keep the full native page's controller in sole charge when present.
  const allowed=enabled&&!document.hidden&&!forced.matches&&!reduced.matches&&root.dataset.theme!=='hc'&&root.dataset.redimoMotion!=='off'&&!document.querySelector('redimo-svetlo');
  for(const el of elements){if(allowed)el.setAttribute(flag,'');else clear(el);}
  if(allowed)wake();
}
function render(){
  frame=0; const lit=elements.filter(el=>el.hasAttribute(flag)&&el.isConnected);
  if(!point){for(const el of lit){el.style.removeProperty('--rd-lx');el.style.removeProperty('--rd-ly')}return;}
  const [x,y]=point;
  for(const [el,box] of lit.map(el=>[el,el.getBoundingClientRect()])){
    if(!box.width)continue;
    const dx = x - (box.left + box.width / 2), dy = y - (box.top + box.height / 2);
const reach = Math.max(box.width, box.height) / 2, far = Math.hypot(dx, dy);
const k = 1 / Math.hypot(far, reach * .55);       // a unit direction from afar, easing to zero over the surface itself
const next = (dx * k).toFixed(2) + ' ' + (dy * k).toFixed(2) + ' ' + (1 / (1 + (Math.max(0, far - reach) / 280) ** 2)).toFixed(2);
    const [lx,ly]=next.split(' ');
    if(el.style.getPropertyValue('--rd-lx')!==lx)el.style.setProperty('--rd-lx',lx);
    if(el.style.getPropertyValue('--rd-ly')!==ly)el.style.setProperty('--rd-ly',ly);
  }
}
function wake(){if(!frame&&elements.some(el=>el.hasAttribute(flag)))frame=requestAnimationFrame(render);}
const move=e=>{if(e.pointerType==='touch'&&!e.buttons)return;point=[e.clientX,e.clientY];wake();};
const leave=()=>{point=null;wake();};
for(const name of ['pointermove','pointerdown'])window.addEventListener(name,move,{passive:true});
window.addEventListener('pointerup',e=>{if(e.pointerType==='touch')leave()},{passive:true});
window.addEventListener('blur',leave);root.addEventListener('pointerleave',leave);
window.addEventListener('scroll',wake,{capture:true,passive:true});window.addEventListener('resize',wake,{passive:true});
window.addEventListener('redimo:motion',e=>{if(typeof e.detail?.enabled==='boolean'){enabled=e.detail.enabled;sync();}});
for(const m of [reduced,forced])m.addEventListener('change',sync);
document.addEventListener('visibilitychange',sync);
const observer=new MutationObserver(records=>{
  if(records.some(r=>r.type==='attributes'||[...r.addedNodes,...r.removedNodes].some(n=>n.nodeType===1&&(n.matches(selector+',redimo-svetlo')||n.querySelector(selector+',redimo-svetlo')))))sync();
});
observer.observe(root,{childList:true,subtree:true,attributes:true,attributeFilter:['data-theme','data-redimo-motion','data-rd-theme-optical']});
sync();
