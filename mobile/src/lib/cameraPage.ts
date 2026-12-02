// Full-screen camera page (2026-12-02): one HTML page for Android (WebView) and the web app (iframe).
// Shows the live MJPEG stream or still images refreshed in the page, with pinch zoom, double tap (3x at the spot,
// again = back), dragging while zoomed, mouse wheel on the desktop, and a rotate button that turns the picture to
// landscape inside the page (no native screen rotation needed). A single tap shows/hides the buttons.
// Cameras mounted turned (`#rotate=90` on the server) arrive turned already.
// The page tells the app {type: "close"} through ReactNativeWebView.postMessage or parent.postMessage.

export type CameraPageOptions = {
  /** stream URL (live) or snapshot URL (still images; its `t` parameter is renewed for every picture) */
  url: string;
  live: boolean;
  intervalMs: number;
  title: string;
  texts: { offline: string; exit: string; rotate: string; hint: string };
};

export function cameraPage(o: CameraPageOptions): string {
  // `<` escaped so a printer name can't end the script block
  const cfg = JSON.stringify(o).replace(/</g, "\\u003c");
  return `<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no,viewport-fit=cover">
<style>
html,body{margin:0;height:100%;background:#000;overflow:hidden;font-family:-apple-system,system-ui,Roboto,sans-serif}
#frame{position:absolute;left:50%;top:50%}
#stage{position:absolute;inset:0;overflow:hidden;touch-action:none;user-select:none;-webkit-user-select:none}
#pic{position:absolute;left:0;top:0;width:100%;height:100%;object-fit:contain;transform-origin:50% 50%;
  will-change:transform;-webkit-user-drag:none;pointer-events:none}
#msg{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;color:#ddd;font-size:15px;
  pointer-events:none;text-align:center;padding:24px}
.bar{position:absolute;left:0;right:0;display:flex;align-items:center;gap:12px;padding:16px;
  padding-top:max(16px,env(safe-area-inset-top));transition:opacity .2s;pointer-events:none}
.bar button{pointer-events:auto}
#top{top:0}
#title{flex:1;color:#fff;font-weight:600;font-size:17px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;
  text-shadow:0 1px 3px rgba(0,0,0,.7)}
button{width:44px;height:44px;border-radius:22px;border:0;background:rgba(0,0,0,.55);color:#fff;font-size:20px;
  display:flex;align-items:center;justify-content:center;cursor:pointer;padding:0}
button svg{width:22px;height:22px;stroke:#fff;fill:none;stroke-width:2;stroke-linecap:round;stroke-linejoin:round}
#hint{position:absolute;left:50%;bottom:max(24px,env(safe-area-inset-bottom));transform:translateX(-50%);
  background:rgba(0,0,0,.55);color:#fff;font-size:13px;padding:6px 12px;border-radius:14px;white-space:nowrap;
  transition:opacity .6s;pointer-events:none}
.hidden,.hidden button{opacity:0;pointer-events:none}
</style></head><body>
<div id="frame"><div id="stage"><img id="pic" alt=""><div id="msg"></div></div>
<div id="top" class="bar"><div id="title"></div>
<button id="rot"><svg viewBox="0 0 24 24"><rect x="7" y="3" width="10" height="16" rx="2"/><path d="M3 14a9 9 0 0 0 7 7"/><path d="M3 18v-4h4"/></svg></button>
<button id="exit"><svg viewBox="0 0 24 24"><path d="M4 14h6v6M20 10h-6V4M14 10l7-7M3 21l7-7"/></svg></button></div>
<div id="hint"></div></div>
<script>
(function(){
var C=${cfg};
var frame=document.getElementById("frame"),stage=document.getElementById("stage"),pic=document.getElementById("pic"),msg=document.getElementById("msg");
var top_=document.getElementById("top"),hint=document.getElementById("hint");
document.getElementById("title").textContent=C.title;
hint.textContent=C.texts.hint;
document.getElementById("rot").setAttribute("aria-label",C.texts.rotate);
document.getElementById("exit").setAttribute("aria-label",C.texts.exit);
setTimeout(function(){hint.classList.add("hidden")},4000);

function send(m){var s=JSON.stringify(m);
  if(window.ReactNativeWebView)window.ReactNativeWebView.postMessage(s);else if(window.parent!==window)window.parent.postMessage(s,"*");}
document.getElementById("exit").onclick=function(e){e.stopPropagation();send({type:"close"})};

// --- layout: the frame (picture + buttons) is the screen, or the screen turned by 90 degrees ---
var rot=0,W=0,H=0,s=1,tx=0,ty=0;
function layout(){
  var vw=window.innerWidth,vh=window.innerHeight;
  W=rot?vh:vw;H=rot?vw:vh;
  frame.style.width=W+"px";frame.style.height=H+"px";
  frame.style.transform="translate(-50%,-50%) rotate("+rot+"deg)";
  reset();
}
document.getElementById("rot").onclick=function(e){e.stopPropagation();rot=rot?0:90;layout()};
window.addEventListener("resize",layout);

// size of the picture fitted into the stage at zoom 1
function fit(){
  var iw=pic.naturalWidth,ih=pic.naturalHeight;
  if(!iw||!ih)return {w:W,h:H};
  var k=Math.min(W/iw,H/ih);return {w:iw*k,h:ih*k};
}
function clamp(){
  var f=fit(),mx=Math.max(0,(f.w*s-W)/2),my=Math.max(0,(f.h*s-H)/2);
  tx=Math.max(-mx,Math.min(mx,tx));ty=Math.max(-my,Math.min(my,ty));
}
function apply(anim){
  clamp();
  pic.style.transition=anim?"transform .25s ease":"none";
  pic.style.transform="translate("+tx+"px,"+ty+"px) scale("+s+")";
}
function reset(){s=1;tx=0;ty=0;apply(false)}

// screen point -> stage coordinates relative to its centre (undoes the stage's rotation)
function local(x,y){
  var r=stage.getBoundingClientRect(),dx=x-(r.left+r.width/2),dy=y-(r.top+r.height/2);
  return rot?{x:dy,y:-dx}:{x:dx,y:dy};
}
// zoom to scale n keeping the stage point p where it is
function zoomAt(p,n,anim){
  n=Math.max(1,Math.min(8,n));
  tx=p.x-(n/s)*(p.x-tx);ty=p.y-(n/s)*(p.y-ty);s=n;
  if(s===1){tx=0;ty=0}
  apply(anim);
}

// --- gestures (pointer events: touch and mouse alike) ---
var pts={},start=null,moved=false,lastTap=0,lastTapP=null,tapTimer=null;
function list(){return Object.keys(pts).map(function(k){return pts[k]})}
function snapshot(){
  var l=list();
  if(l.length>=2){var a=local(l[0].x,l[0].y),b=local(l[1].x,l[1].y);
    return {two:true,d:Math.hypot(a.x-b.x,a.y-b.y)||1,m:{x:(a.x+b.x)/2,y:(a.y+b.y)/2},s:s,tx:tx,ty:ty};}
  if(l.length===1){return {two:false,p:local(l[0].x,l[0].y),tx:tx,ty:ty};}
  return null;
}
stage.addEventListener("pointerdown",function(e){
  stage.setPointerCapture&&stage.setPointerCapture(e.pointerId);
  pts[e.pointerId]={x:e.clientX,y:e.clientY};
  if(list().length===1){moved=false}
  start=snapshot();
});
stage.addEventListener("pointermove",function(e){
  if(!pts[e.pointerId])return;
  pts[e.pointerId]={x:e.clientX,y:e.clientY};
  var now=snapshot();if(!start||!now)return;
  if(start.two&&now.two){
    var n=Math.max(1,Math.min(8,start.s*now.d/start.d));
    // the pinch's midpoint stays under the fingers (and moves with them)
    tx=now.m.x-(n/start.s)*(start.m.x-start.tx);ty=now.m.y-(n/start.s)*(start.m.y-start.ty);s=n;
    moved=true;apply(false);
  }else if(!start.two&&!now.two){
    var dx=now.p.x-start.p.x,dy=now.p.y-start.p.y;
    if(Math.abs(dx)+Math.abs(dy)>6)moved=true;
    if(s>1){tx=start.tx+dx;ty=start.ty+dy;apply(false)}
  }
});
function up(e){
  if(!pts[e.pointerId])return;
  var p=local(e.clientX,e.clientY);
  delete pts[e.pointerId];
  if(list().length===0&&!moved&&!(start&&start.two)){
    var t=Date.now();
    if(t-lastTap<300&&lastTapP&&Math.hypot(p.x-lastTapP.x,p.y-lastTapP.y)<40){
      clearTimeout(tapTimer);lastTap=0;
      if(s>1.01){s=1;tx=0;ty=0;apply(true)}else zoomAt(p,3,true);
    }else{
      lastTap=t;lastTapP=p;
      tapTimer=setTimeout(function(){top_.classList.toggle("hidden")},300);
    }
  }
  start=snapshot();
  if(list().length===0)start=null;
}
stage.addEventListener("pointerup",up);
stage.addEventListener("pointercancel",up);
stage.addEventListener("wheel",function(e){
  e.preventDefault();zoomAt(local(e.clientX,e.clientY),s*Math.exp(-e.deltaY/300),false);
},{passive:false});

// --- pictures ---
var lastSize="";
function shown(){msg.textContent="";
  var k=pic.naturalWidth+"x"+pic.naturalHeight;if(k!==lastSize){lastSize=k;reset()}else apply(false);}
function failed(){if(!pic.getAttribute("src")||!pic.naturalWidth)msg.textContent=C.texts.offline}
if(C.live){
  pic.onload=shown;pic.onerror=failed;pic.src=C.url;
  // MJPEG in an <img> fires onload late or never in some browsers: measure as soon as a size is known
  var iv=setInterval(function(){if(pic.naturalWidth){clearInterval(iv);shown()}},300);
}else{
  var next=function(){
    if(document.hidden){setTimeout(next,C.intervalMs);return}
    var u;try{u=new URL(C.url);u.searchParams.set("t",String(Date.now()));u=u.toString()}catch(e){u=C.url}
    var im=new Image();
    // the old picture stays until the next one has loaded: no flicker
    im.onload=function(){pic.src=u;shown();setTimeout(next,C.intervalMs)};
    im.onerror=function(){failed();setTimeout(next,C.intervalMs)};
    im.src=u;
  };
  next();
}
layout();
})();
</script></body></html>`;
}
