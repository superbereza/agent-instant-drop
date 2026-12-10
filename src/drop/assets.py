"""Frontend string-assets for drop: HTML/CSS/JS templates, drawn SVG icons,
the Share menu and OTP-control inline scripts, and the auth-form template.

Lifted out of server.py so that module stays request/gate logic. These are
pure strings (no Flask, no server imports); server.py imports them. The SVG
icons use SINGLE-quoted attributes so the same markup is safe inside JS
double-quoted string literals (the Share menu embeds them) — a node --check
test guards the inline <script> blocks.
"""

_INDEX_TEMPLATE = """\
<!doctype html>
<html><head><meta charset="utf-8"><title>drop</title>
<style>html{{color-scheme:light dark}}
 body{{font-family:system-ui;padding:2em;background:Canvas;color:CanvasText}}a{{color:CanvasText}}
 .dhd{{display:flex;align-items:center;justify-content:space-between;gap:1em;margin:0 0 1em}}
 .dhd h1{{margin:0}}
 .seg{{display:inline-flex;background:color-mix(in srgb, CanvasText 8%, transparent);border-radius:8px;padding:2px}}
 .seg a{{text-decoration:none;font-size:12.5px;padding:3px 11px;border-radius:6px;color:color-mix(in srgb, CanvasText 62%, transparent)}}
 .seg a.on{{background:Canvas;color:CanvasText;box-shadow:0 1px 2px rgba(0,0,0,.14)}}
</style>
</head><body>
<div class="dhd"><h1>drop</h1><div class="controls">{controls}</div></div>
{listing}
</body></html>
"""

_GALLERY_TEMPLATE = """\
<!doctype html>
<html><head><meta charset="utf-8"><title>drop</title>
<style>
 html{{color-scheme:light dark}}
 body{{font-family:system-ui;margin:0;padding:1.5em 2em;background:Canvas;color:CanvasText}}
 a{{color:CanvasText}}
 h1{{margin:0}}
 .dhd{{display:flex;align-items:center;justify-content:space-between;gap:1em;margin:0 0 1.2em}}
 .controls{{display:flex;gap:8px}}
 .seg{{display:inline-flex;background:color-mix(in srgb, CanvasText 8%, transparent);border-radius:8px;padding:2px}}
 .seg a{{text-decoration:none;font-size:12.5px;padding:3px 11px;border-radius:6px;color:color-mix(in srgb, CanvasText 62%, transparent)}}
 .seg a.on{{background:Canvas;color:CanvasText;box-shadow:0 1px 2px rgba(0,0,0,.14)}}
 ul{{line-height:1.7}}
 .grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(320px,1fr));gap:1.2em}}
 .card{{border:1px solid color-mix(in srgb, CanvasText 16%, transparent);border-radius:10px;overflow:hidden;background:Canvas}}
 .card .head{{padding:.6em .8em;border-bottom:1px solid color-mix(in srgb, CanvasText 11%, transparent)}}
 .card .head .name{{font-weight:600}}
 .card .head .desc{{color:color-mix(in srgb, CanvasText 55%, transparent);font-size:.88em}}
 .thumb{{position:relative;height:220px;background:color-mix(in srgb, CanvasText 5%, transparent)}}
 .thumb iframe{{position:absolute;top:0;left:0;width:200%;height:440px;border:0;
   transform:scale(.5);transform-origin:0 0;background:Canvas}}
 .thumb .thumb-img{{position:absolute;inset:0;width:100%;height:100%;border:0;
   object-fit:cover;object-position:top}}
 .thumb a.open{{position:absolute;inset:0;z-index:2}}
 .thumb .app-tile{{position:absolute;inset:0;display:flex;align-items:center;
   justify-content:center;font-size:1.1em;letter-spacing:.04em;
   color:color-mix(in srgb, CanvasText 55%, transparent)}}
</style>
</head><body>
<div class="dhd"><h1>drop</h1><div class="controls">{controls}</div></div>
{body}
</body></html>
"""

_MD_TEMPLATE = """\
<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
 html{{color-scheme:light dark}}
 body{{background:Canvas;color:CanvasText;
   font:16px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI",system-ui,sans-serif;
   max-width:48rem;margin:0 auto;padding:3.4rem 1.2rem}}
 .md{{word-wrap:break-word}}
 .md a{{color:#0969da}}
 @media (prefers-color-scheme:dark){{.md a{{color:#4493f8}}}}
 .md h1,.md h2,.md h3,.md h4{{margin:1.4em 0 .6em;line-height:1.25}}
 .md h1,.md h2{{border-bottom:1px solid color-mix(in srgb, CanvasText 14%, transparent);padding-bottom:.3em}}
 .md p,.md ul,.md ol,.md blockquote,.md table,.md pre{{margin:0 0 1em}}
 .md img{{max-width:100%}}
 .md code{{font:0.88em ui-monospace,"SF Mono",Menlo,monospace;
   background:color-mix(in srgb, CanvasText 7%, transparent);padding:.15em .35em;border-radius:5px}}
 .md pre{{background:color-mix(in srgb, CanvasText 6%, transparent);padding:1em;border-radius:8px;overflow:auto}}
 .md pre code{{background:none;padding:0}}
 .md blockquote{{margin-left:0;padding:.2em 1em;
   border-left:3px solid color-mix(in srgb, CanvasText 20%, transparent);
   color:color-mix(in srgb, CanvasText 70%, transparent)}}
 .md table{{border-collapse:collapse}}
 .md th,.md td{{border:1px solid color-mix(in srgb, CanvasText 16%, transparent);padding:.4em .7em}}
 .md hr{{border:0;border-top:1px solid color-mix(in srgb, CanvasText 14%, transparent);margin:1.6em 0}}
</style>
</head><body>
<article class="md">
{body}
</article>
</body></html>
"""

_VIEW_SHELL_TMPL = """\
<!doctype html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
 html,body{{margin:0;height:100%;background:Canvas}}
 .ds-view{{position:fixed;inset:0;width:100vw;height:100vh;border:0;display:block}}
 img.ds-view{{object-fit:contain;background:Canvas}}
</style>
</head><body>
{inner}
</body></html>
"""

_SHARE_SVG = (
    "<svg viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='1.7' "
    "stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<path d='M12 15V4'/><path d='M8.5 7.5 12 4l3.5 3.5'/>"
    "<path d='M6 11v8a1 1 0 0 0 1 1h10a1 1 0 0 0 1-1v-8'/></svg>"
)

_DOWNLOAD_SVG = (
    "<svg viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='1.7' "
    "stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<path d='M12 4v11'/><path d='M8.5 11.5 12 15l3.5-3.5'/><path d='M5 20h14'/></svg>"
)

_TRASH_SVG = (
    "<svg viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='1.7' "
    "stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<path d='M4 7h16'/><path d='M10 11v6'/><path d='M14 11v6'/>"
    "<path d='M6 7l1 13a1 1 0 0 0 1 1h8a1 1 0 0 0 1-1l1-13'/><path d='M9 7V4h6v3'/></svg>"
)

_KEY_SVG = (
    "<svg viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='1.7' "
    "stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<circle cx='8' cy='15' r='4.2'/><path d='M11 12 20 3'/><path d='M16.5 6.5 19 9'/>"
    "<path d='M14.5 8.5 16.5 10.5'/></svg>"
)

_LOCK_SVG = (
    "<svg viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='1.7' "
    "stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<rect x='5' y='11' width='14' height='9' rx='2'/><path d='M8 11V8a4 4 0 0 1 8 0v3'/></svg>"
)

_GLOBE_SVG = (
    "<svg viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='1.7' "
    "stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<circle cx='12' cy='12' r='8.5'/><path d='M3.5 12h17'/>"
    "<path d='M12 3.5c2.6 2.6 2.6 14.4 0 17c-2.6-2.6-2.6-14.4 0-17z'/></svg>"
)

_DOTS_SVG = (
    "<svg viewBox='0 0 24 24' fill='currentColor' stroke='none' aria-hidden='true'>"
    "<circle cx='5' cy='12' r='1.5'/><circle cx='12' cy='12' r='1.5'/>"
    "<circle cx='19' cy='12' r='1.5'/></svg>"
)

_SHARE_ASSET = r'''<!--drop-share-asset-->
<style>
 /* --ds-ink / --ds-bg default to the browser theme (system colors); the init
    JS overrides them on <html> to the host page's sampled bg + a contrasting
    ink (#000/#fff) when the page has a solid background. */
 /* Two floating oval pills (not a full-width plank): a '← drop' pill top-left
    and a download+share bubble top-right. Each is fixed to its own corner. */
 /* Both pills share one fixed height (box-sizing + centered content) so the
    text pill and the icon-button pill line up; a light, tight shadow. */
 .ds-pill{position:fixed;top:12px;z-index:2147483646;display:inline-flex;
   align-items:center;gap:2px;height:36px;box-sizing:border-box;padding:0 6px;border-radius:999px;
   font:13.5px/1.4 -apple-system,BlinkMacSystemFont,"SF Pro Text",system-ui,sans-serif;
   background:color-mix(in srgb, var(--ds-bg,Canvas) 80%, transparent);
   -webkit-backdrop-filter:saturate(180%) blur(14px);backdrop-filter:saturate(180%) blur(14px);
   border:0.5px solid color-mix(in srgb, var(--ds-ink,CanvasText) 16%, transparent);
   box-shadow:0 1px 5px rgba(0,0,0,.08);color:var(--ds-ink,CanvasText)}
 .ds-pill-l{left:12px;padding:0 15px}
 .ds-pill-r{right:12px}
 @supports not (background: color-mix(in srgb, red 50%, transparent)){
   .ds-pill{background:rgba(245,245,247,.92)}}
 .ds-pill a.ds-home{color:color-mix(in srgb, var(--ds-ink,CanvasText) 72%, transparent);
   text-decoration:none;font-weight:500}
 .ds-pill a.ds-home:hover{color:var(--ds-ink,CanvasText)}
 .ds-acts{display:inline-flex;align-items:center;gap:2px}
 .ds-share-trigger,.ds-download,.ds-trash,.ds-dots{display:inline-flex;align-items:center;justify-content:center;
   width:30px;height:30px;padding:0;border-radius:8px;cursor:pointer;background:transparent;
   border:0;text-decoration:none;color:color-mix(in srgb, var(--ds-ink,CanvasText) 60%, transparent)}
 .ds-share-trigger svg,.ds-download svg,.ds-trash svg,.ds-dots svg{width:17px;height:17px}
 .ds-share-trigger:hover,.ds-download:hover,.ds-trash:hover,.ds-dots:hover{color:var(--ds-ink,CanvasText);background:color-mix(in srgb, var(--ds-ink,CanvasText) 8%, transparent)}
 .ds-trash.ds-armed{color:#d6362c;background:color-mix(in srgb,#d6362c 12%,transparent)}
 @media (prefers-color-scheme:dark){.ds-trash.ds-armed{color:#ff5248;background:color-mix(in srgb,#ff5248 15%,transparent)}}
 .ds-pop{position:fixed;z-index:2147483647;width:248px;
   font:13.5px/1.45 -apple-system,BlinkMacSystemFont,"SF Pro Text",system-ui,sans-serif;
   color:var(--ds-ink,CanvasText);background:color-mix(in srgb, var(--ds-bg,Canvas) 90%, transparent);
   -webkit-backdrop-filter:saturate(180%) blur(20px);backdrop-filter:saturate(180%) blur(20px);
   border:0.5px solid color-mix(in srgb, var(--ds-ink,CanvasText) 16%, transparent);border-radius:12px;
   box-shadow:0 10px 34px rgba(0,0,0,.22);padding:5px;overflow:hidden}
 @supports not (background: color-mix(in srgb, red 50%, transparent)){
   .ds-pop{background:var(--ds-bg,Canvas)}}
 .ds-head{padding:6px 8px 8px}
 .ds-name{font-weight:600;font-size:13px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
 .ds-state{display:flex;align-items:center;gap:5px;margin-top:2px;
   color:color-mix(in srgb, var(--ds-ink,CanvasText) 55%, transparent);font-size:12px}
 .ds-state svg{width:13px;height:13px;flex:none}
 .ds-state.ds-warn{color:#d6362c}
 @media (prefers-color-scheme:dark){.ds-state.ds-warn{color:#ff6a60}}
 .ds-sep{height:0.5px;background:color-mix(in srgb, var(--ds-ink,CanvasText) 14%, transparent);margin:4px 0}
 .ds-row{display:flex;align-items:center;gap:9px;width:100%;text-align:left;
   background:transparent;border:0;cursor:pointer;color:inherit;font:inherit;
   padding:7px 8px;border-radius:7px}
 .ds-row:hover{background:color-mix(in srgb, var(--ds-ink,CanvasText) 9%, transparent)}
 .ds-row .ds-t{flex:1;min-width:0}
 .ds-row .ds-ic{flex:none;display:inline-flex;align-items:center;color:color-mix(in srgb, var(--ds-ink,CanvasText) 60%, transparent)}
 .ds-row .ds-ic svg{width:16px;height:16px}
 .ds-row .ds-lbl{display:block;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
 .ds-row .ds-sub{display:block;font-size:11px;color:color-mix(in srgb, var(--ds-ink,CanvasText) 50%, transparent)}
 .ds-row.ds-primary .ds-lbl{color:#0a74e6}
 @media (prefers-color-scheme:dark){.ds-row.ds-primary .ds-lbl{color:#4a9bff}}
 .ds-row.ds-danger .ds-lbl{color:#d6362c}
 @media (prefers-color-scheme:dark){.ds-row.ds-danger .ds-lbl{color:#ff5248}}
 .ds-mono{font:12px/1.3 ui-monospace,"SF Mono",Menlo,monospace;
   white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
 .ds-copy{flex:none;color:color-mix(in srgb, var(--ds-ink,CanvasText) 45%, transparent);font-size:14px}
 .ds-toast{position:fixed;left:50%;bottom:28px;transform:translateX(-50%);
   background:color-mix(in srgb, var(--ds-ink,CanvasText) 86%, transparent);color:var(--ds-bg,Canvas);
   padding:7px 14px;border-radius:9px;font:13px -apple-system,system-ui,sans-serif;
   z-index:2147483647;opacity:0;transition:opacity .15s;pointer-events:none}
 .ds-toast.ds-show{opacity:1}
</style>
<script>
(function(){
  if(window.__dropShareInit)return; window.__dropShareInit=1;
  // Theme: sample the host page's solid background and pick a contrasting ink
  // (#000/#fff). Leaves the vars unset — falling back to the browser theme —
  // when the page has no solid background (transparent / image / gradient).
  function dsLum(r,g,b){var a=[r,g,b].map(function(v){v/=255;return v<=0.03928?v/12.92:Math.pow((v+0.055)/1.055,2.4);});return 0.2126*a[0]+0.7152*a[1]+0.0722*a[2];}
  function dsContrast(a,b){return (Math.max(a,b)+0.05)/(Math.min(a,b)+0.05);}
  function dsParse(s){var m=s&&s.match(/rgba?\(([^)]+)\)/);if(!m)return null;var p=m[1].split(",").map(parseFloat);if(p.length>=4&&p[3]===0)return null;return [p[0],p[1],p[2]];}
  function dsSolidBg(){for(var el=document.body;el;el=el.parentElement){var c=dsParse(getComputedStyle(el).backgroundColor);if(c)return c;}return null;}
  function dsApplyTheme(){var c=dsSolidBg();if(!c)return;var L=dsLum(c[0],c[1],c[2]);var ink=dsContrast(L,0)>=dsContrast(L,1)?"#000":"#fff";var de=document.documentElement;de.style.setProperty("--ds-ink",ink);de.style.setProperty("--ds-bg","rgb("+c[0]+","+c[1]+","+c[2]+")");}
  dsApplyTheme();
  function esc(s){return String(s==null?"":s).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/"/g,"&quot;");}
  var toastEl=null,tT=null;
  function toast(m){if(!toastEl){toastEl=document.createElement("div");toastEl.className="ds-toast";document.body.appendChild(toastEl);}toastEl.textContent=m;toastEl.classList.add("ds-show");clearTimeout(tT);tT=setTimeout(function(){toastEl.classList.remove("ds-show");},1500);}
  function copy(v){try{navigator.clipboard&&navigator.clipboard.writeText(v);}catch(e){} toast("Copied");}
  var CHIP={A:["__LOCK_SVG__","Tailnet only",""],B:["__KEY_SVG__","Password-protected",""],C:["__GLOBE_SVG__","Public on the internet","ds-warn"]};
  // Icons as double-quoted JS strings — the SVG markup uses single-quoted attrs,
  // so it must NOT be inlined into a single-quoted string literal (it would end
  // the string early). Concatenate these vars instead.
  var DL_ICON="__DL_ICON__",SHARE_ICON="__SHARE_ICON__";
  function linkRow(label,val){return '<button class="ds-row" data-copy="'+esc(val)+'"><span class="ds-t"><span class="ds-lbl">'+esc(label)+'</span><span class="ds-sub ds-mono">'+esc(val)+'</span></span><span class="ds-copy">⧉</span></button>';}
  function actRow(action,label,cls,sub){return '<button class="ds-row'+(cls?" "+cls:"")+'" data-action="'+action+'"><span class="ds-t"><span class="ds-lbl">'+esc(label)+'</span>'+(sub?'<span class="ds-sub">'+esc(sub)+'</span>':'')+'</span></button>';}
  function miniMenu(dl){
    // The instant three-dots menu (no fetch): Download (when available) + Share…,
    // each with a left-aligned drawn icon.
    var h='';
    if(dl){h+='<a class="ds-row" href="/_download/'+encodeURIComponent(curId)+'" download><span class="ds-ic">'+DL_ICON+'</span><span class="ds-t"><span class="ds-lbl">Download</span></span></a>';}
    h+='<button class="ds-row" data-act="open-share"><span class="ds-ic">'+SHARE_ICON+'</span><span class="ds-t"><span class="ds-lbl">Share…</span></span></button>';
    return h;
  }
  function render(info){
    // 'card' mode (reached via the three-dots Share…): drop the Delete row —
    // on the dashboard delete is the card's own trash button. Download lives in
    // the three-dots menu, so it's not repeated here.
    var card=curMode==="card";
    function del(){return card?"":'<div class="ds-sep"></div>'+actRow("delete","Delete link","ds-danger");}
    var c=CHIP[info.state]||CHIP.A;
    var h='<div class="ds-head"><div class="ds-name">'+esc(info.name)+'</div><div class="ds-state '+c[2]+'">'+c[0]+' <span>'+esc(c[1])+'</span></div></div>';
    if(info.state==="A"){
      h+='<div class="ds-sep"></div>'+linkRow("Tailnet link",info.tailnet_url)+'<div class="ds-sep"></div>'
       +actRow("publish_password","Publish with password","ds-primary")
       +actRow("publish_public","Publish publicly","","Anyone with the link can open it")
       +del();
    }else if(info.state==="B"){
      h+='<div class="ds-sep"></div>'+linkRow("External link",info.external_url);
      if(info.password_known&&info.password){h+=linkRow("Password",info.password);}
      else{h+='<div class="ds-row" style="cursor:default"><span class="ds-t"><span class="ds-sub">Password set earlier — rotate to reveal</span></span></div>';}
      h+=actRow("rotate_password","Rotate password")+'<div class="ds-sep"></div>'
       +actRow("make_public","Make public","","Removes the password")
       +actRow("unshare","Stop external sharing")
       +'<div class="ds-sep"></div>'+linkRow("Tailnet link",info.tailnet_url)
       +del();
    }else{
      h+='<div class="ds-sep"></div>'+linkRow("External link",info.external_url)
       +actRow("enable_password","Add password","ds-primary")
       +actRow("unshare","Stop external sharing")
       +'<div class="ds-sep"></div>'+linkRow("Tailnet link",info.tailnet_url)
       +del();
    }
    return h;
  }
  var pop=null,curId=null,curTrigger=null,curMode=null,confirmDel=false;
  function disarmTrash(){var a=document.querySelectorAll('[data-trash].ds-armed');for(var i=0;i<a.length;i++){a[i].classList.remove("ds-armed");a[i].title="Delete";}}
  function close(){if(pop){pop.remove();pop=null;curId=null;curTrigger=null;curMode=null;confirmDel=false;}if(curTrigger)curTrigger.setAttribute("aria-expanded","false");}
  function place(trigger){var r=trigger.getBoundingClientRect();pop.style.top=(r.bottom+6)+"px";var right=window.innerWidth-r.right;pop.style.right=Math.max(8,right)+"px";}
  function openFor(trigger){
    var id=trigger.getAttribute("data-share-trigger");
    close();curTrigger=trigger;curId=id;curMode=trigger.getAttribute("data-menu");confirmDel=false;
    pop=document.createElement("div");pop.className="ds-pop";pop.setAttribute("role","menu");
    pop.innerHTML='<div class="ds-head"><div class="ds-sub">…</div></div>';
    document.body.appendChild(pop);place(trigger);trigger.setAttribute("aria-expanded","true");
    fetch("/_share/"+encodeURIComponent(id)).then(function(r){return r.json();}).then(function(info){if(pop){pop.innerHTML=render(info);place(trigger);}}).catch(function(){toast("Couldn't load");});
  }
  function openOverflow(trigger){
    // The three-dots menu: render instantly, no network. Share… loads the
    // sharing popover on demand (loadShare).
    var id=trigger.getAttribute("data-overflow");
    close();curTrigger=trigger;curId=id;curMode="card";confirmDel=false;
    pop=document.createElement("div");pop.className="ds-pop";pop.setAttribute("role","menu");
    pop.innerHTML=miniMenu(trigger.hasAttribute("data-dl"));
    document.body.appendChild(pop);place(trigger);trigger.setAttribute("aria-expanded","true");
  }
  function loadShare(){
    if(!pop)return;
    pop.innerHTML='<div class="ds-head"><div class="ds-sub">…</div></div>';
    fetch("/_share/"+encodeURIComponent(curId)).then(function(r){return r.json();})
     .then(function(info){if(pop){pop.innerHTML=render(info);if(curTrigger)place(curTrigger);}})
     .catch(function(){toast("Couldn't load");});
  }
  function post(action){
    fetch("/_share/"+encodeURIComponent(curId),{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({action:action})})
     .then(function(r){if(r.status===503){toast("External sharing unavailable (no tunnel)");return null;}return r.json();})
     .then(function(info){if(!info)return;if(info.deleted){var onBar=curTrigger&&curTrigger.closest(".ds-float");close();if(onBar){var home=document.querySelector(".ds-home");location.href=home?home.getAttribute("href"):"/";}else{location.reload();}return;}confirmDel=false;if(pop){pop.innerHTML=render(info);if(curTrigger)place(curTrigger);}})
     .catch(function(){toast("Action failed");});
  }
  function trashDelete(pid,btn){
    fetch("/_share/"+encodeURIComponent(pid),{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({action:"delete"})})
     .then(function(r){return r.json();}).then(function(info){
       if(info&&info.deleted){var host=btn.closest(".card")||btn.closest("li");if(host){host.remove();}else{location.reload();}toast("Deleted");}
       else{toast("Delete failed");}
     }).catch(function(){toast("Delete failed");});
  }
  document.addEventListener("click",function(e){
    // Card trash: first click arms (turns red), second click deletes with confirm.
    var trash=e.target.closest("[data-trash]");
    if(trash){e.preventDefault();
      if(!trash.classList.contains("ds-armed")){disarmTrash();trash.classList.add("ds-armed");trash.title="Click again to delete";return;}
      var pid=trash.getAttribute("data-trash");trash.classList.remove("ds-armed");trash.title="Delete";trashDelete(pid,trash);return;}
    disarmTrash();
    var ov=e.target.closest("[data-overflow]");
    if(ov){e.preventDefault();if(pop&&curTrigger===ov){close();}else{openOverflow(ov);}return;}
    var trig=e.target.closest("[data-share-trigger]");
    if(trig){e.preventDefault();if(pop&&curTrigger===trig){close();}else{openFor(trig);}return;}
    if(pop&&!e.target.closest(".ds-pop")){close();return;}
    var row=e.target.closest(".ds-row");if(!row||!pop)return;
    if(row.getAttribute("data-act")==="open-share"){loadShare();return;}
    if(row.hasAttribute("data-copy")){confirmDel=false;copy(row.getAttribute("data-copy"));return;}
    var action=row.getAttribute("data-action");if(!action)return;
    if(action==="delete"){if(!confirmDel){confirmDel=true;row.querySelector(".ds-lbl").textContent="Confirm delete?";return;}post("delete");return;}
    confirmDel=false;post(action);
  });
  document.addEventListener("keydown",function(e){if(e.key==="Escape")close();});
  window.addEventListener("resize",function(){if(pop&&curTrigger)place(curTrigger);});
})();
</script>
'''

_SHARE_ASSET = (_SHARE_ASSET
                .replace("__LOCK_SVG__", _LOCK_SVG)
                .replace("__KEY_SVG__", _KEY_SVG)
                .replace("__GLOBE_SVG__", _GLOBE_SVG)
                .replace("__DL_ICON__", _DOWNLOAD_SVG)
                .replace("__SHARE_ICON__", _SHARE_SVG))

_OTP_CONTROL = """\
<style>
 .ds-otpc{position:relative;display:inline-flex;font-family:system-ui}
 .ds-otpc .tgl{font:inherit;font-size:12.5px;cursor:pointer;display:inline-flex;gap:7px;align-items:center;
   padding:4px 12px;border-radius:999px;background:Canvas;color:CanvasText;
   border:0.5px solid color-mix(in srgb, CanvasText 22%, transparent)}
 .ds-otpc .dot{width:8px;height:8px;border-radius:50%;background:color-mix(in srgb, CanvasText 30%, transparent)}
 .ds-otpc.on .dot{background:#1ca45c}
 .ds-otpc .pop{position:absolute;right:0;top:36px;z-index:60;width:300px;max-width:80vw;padding:16px;border-radius:12px;
   background:Canvas;color:CanvasText;border:0.5px solid color-mix(in srgb, CanvasText 18%, transparent);
   box-shadow:0 12px 34px rgba(0,0,0,.22);text-align:center}
 .ds-otpc .pop[hidden]{display:none}
 .ds-otpc .pop .qr{color:CanvasText;line-height:0;margin:2px auto 12px;max-width:180px}
 .ds-otpc .pop .qr svg{width:100%;height:auto}
 .ds-otpc .pop .lbl{font-size:11px;letter-spacing:.05em;text-transform:uppercase;
   color:color-mix(in srgb, CanvasText 45%, transparent);margin:10px 0 2px;text-align:left}
 .ds-otpc .pop code{display:block;font:12px ui-monospace,Menlo,monospace;word-break:break-all;text-align:left;
   background:color-mix(in srgb, CanvasText 6%, transparent);padding:7px 9px;border-radius:7px}
 .ds-otpc .pop .off{margin-top:14px;font:inherit;font-size:12.5px;cursor:pointer;color:#d6362c;
   background:none;border:0;padding:4px}
 .ds-otpc .hint{font-size:12px;color:color-mix(in srgb, CanvasText 55%, transparent);margin:0 0 6px}
 .ds-otpc .pop .code-in{display:block;width:100%;margin:12px 0 0;padding:9px 11px;font:inherit;
   font-size:15px;letter-spacing:.18em;text-align:center;border-radius:8px;background:Canvas;color:CanvasText;
   border:0.5px solid color-mix(in srgb, CanvasText 28%, transparent)}
 .ds-otpc .pop .confirm{margin-top:10px;width:100%;font:inherit;font-size:13px;cursor:pointer;
   padding:8px;border-radius:8px;border:0;background:#1ca45c;color:#fff}
 .ds-otpc .pop .err{color:#d6362c;font-size:12px;margin-top:8px}
 .ds-otpc .pop .err[hidden]{display:none}
 .ds-otpc .pop .link{display:block;font:12px ui-monospace,Menlo,monospace;word-break:break-all;text-align:left;
   color:CanvasText;background:color-mix(in srgb, CanvasText 6%, transparent);padding:7px 9px;border-radius:7px}
</style>
<div class="ds-otpc" id="ds-otpc" data-on="__ON__" data-connect="__CONNECT__">
 <button class="tgl" id="ds-otp-tgl"><span class="dot"></span> External access (OTP)</button>
 <div class="pop" id="ds-otp-pop" hidden></div>
</div>
<script>
(function(){
 var root=document.getElementById("ds-otpc"),
     tgl=document.getElementById("ds-otp-tgl"),
     pop=document.getElementById("ds-otp-pop");
 function enabled(){return root.getAttribute("data-on")==="1";}
 function paint(){root.classList.toggle("on",enabled());}
 // esc() escapes text (< > &) but NOT quotes; only feed it trusted-local values
 // (pyotp output, local tunnel config), never user input, in an attribute context.
 function esc(s){var d=document.createElement("div");d.textContent=(s==null?"":s);return d.innerHTML;}
 function post(action,extra){
  var body={action:action};
  if(extra){for(var k in extra){body[k]=extra[k];}}
  return fetch("/_index-otp",{method:"POST",headers:{"Content-Type":"application/json"},
    body:JSON.stringify(body)}).then(function(r){return r.json();});
 }
 function showEnabled(){
  var url=root.getAttribute("data-connect")||"";
  var top=url
   ? '<div class="lbl">Open externally</div><a class="link" href="'+esc(url)+'" target="_blank" rel="noopener">'+esc(url)+'</a>'
   : '<p class="hint">External access is on. Open your tunnel dashboard URL and enter a 6-digit code.</p>';
  pop.innerHTML=top+
   '<div class="lbl">Disable — enter a current code</div>'+
   '<input class="code-in" id="ds-otp-off-code" inputmode="numeric" autocomplete="one-time-code" placeholder="6-digit code">'+
   '<div class="err" id="ds-otp-off-err" hidden>Invalid code — try again.</div>'+
   '<button class="off" id="ds-otp-off">Disable external access</button>';
  pop.hidden=false;
  var inp=document.getElementById("ds-otp-off-code");
  function off(){
   post("off",{code:inp.value}).then(function(r){
    if(r.enabled===false){root.setAttribute("data-on","");paint();pop.hidden=true;}
    else{document.getElementById("ds-otp-off-err").hidden=false;inp.focus();inp.select();}
   });
  }
  document.getElementById("ds-otp-off").onclick=off;
  inp.addEventListener("keydown",function(e){if(e.key==="Enter"){off();}});
 }
 function showEnroll(info){
  pop.innerHTML='<p class="hint">Scan in 1Password / Google Authenticator, then enter a code to turn it on.</p>'+
   '<div class="qr">'+info.qr_svg+'</div>'+
   '<div class="lbl">otpauth</div><code>'+esc(info.uri)+'</code>'+
   '<div class="lbl">secret</div><code>'+esc(info.secret)+'</code>'+
   '<input class="code-in" id="ds-otp-code" inputmode="numeric" autocomplete="one-time-code" placeholder="6-digit code">'+
   '<div class="err" id="ds-otp-err" hidden>Invalid code — try again.</div>'+
   '<button class="confirm" id="ds-otp-confirm">Turn on</button>';
  pop.hidden=false;
  var inp=document.getElementById("ds-otp-code");
  function submit(){
   post("confirm",{code:inp.value}).then(function(r){
    if(r.enabled){
     root.setAttribute("data-on","1");
     if(r.connect_url){root.setAttribute("data-connect",r.connect_url);}
     paint();showEnabled();
    }else{
     document.getElementById("ds-otp-err").hidden=false;inp.focus();inp.select();
    }
   });
  }
  document.getElementById("ds-otp-confirm").onclick=submit;
  inp.addEventListener("keydown",function(e){if(e.key==="Enter"){submit();}});
  inp.focus();
 }
 tgl.onclick=function(){
  if(!pop.hidden){pop.hidden=true;return;}
  if(enabled()){showEnabled();}
  else{post("begin").then(showEnroll);}
 };
 document.addEventListener("click",function(e){
  if(!root.contains(e.target))pop.hidden=true;
 });
 paint();
})();
</script>
"""

_AUTH_FORM_TMPL = """\
<!doctype html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>drop — __TITLE__</title>
<style>
 html{color-scheme:light dark}
 *{box-sizing:border-box}
 body{margin:0;min-height:100vh;background:Canvas;color:CanvasText;
   font-family:-apple-system,BlinkMacSystemFont,"SF Pro Text",system-ui,sans-serif;
   display:grid;place-items:center;padding:24px}
 .card{width:100%;max-width:20rem;padding:28px 26px 22px;text-align:center;
   border:0.5px solid color-mix(in srgb, CanvasText 16%, transparent);
   border-radius:14px;background:Canvas;box-shadow:0 10px 34px rgba(0,0,0,.14)}
 @media (prefers-color-scheme:dark){.card{box-shadow:0 10px 34px rgba(0,0,0,.4)}}
 .key{line-height:0;margin:2px 0 14px;color:color-mix(in srgb, CanvasText 55%, transparent)}
 .key svg{width:34px;height:34px}
 h1{margin:0 0 4px;font-size:1.25rem;font-weight:600;letter-spacing:-.01em}
 .sub{margin:0 0 20px;font-size:13.5px;line-height:1.45;
   color:color-mix(in srgb, CanvasText 55%, transparent)}
 form{display:grid;gap:9px}
 .cue{font-size:11.5px;letter-spacing:.04em;text-transform:uppercase;text-align:left;
   margin:4px 0 2px;color:color-mix(in srgb, CanvasText 42%, transparent)}
 input[type=password],input[type=text]{width:100%;font:inherit;font-size:1rem;text-align:center;
   padding:12px 14px;color:CanvasText;background:color-mix(in srgb, CanvasText 5%, transparent);
   border:0.5px solid color-mix(in srgb, CanvasText 20%, transparent);border-radius:10px;
   outline:none;transition:border-color .15s, box-shadow .15s}
 input::placeholder{color:color-mix(in srgb, CanvasText 45%, transparent)}
 input[type=password]:focus,input[type=text]:focus{border-color:#0a74e6;box-shadow:0 0 0 3px color-mix(in srgb,#0a74e6 22%,transparent)}
 @media (prefers-color-scheme:dark){
   input[type=password]:focus,input[type=text]:focus{border-color:#4a9bff;box-shadow:0 0 0 3px color-mix(in srgb,#4a9bff 26%,transparent)}}
 button{font:inherit;font-weight:600;font-size:.95rem;color:#fff;background:#0a74e6;
   border:0;border-radius:10px;padding:12px 16px;cursor:pointer;transition:filter .15s,transform .02s}
 @media (prefers-color-scheme:dark){button{background:#4a9bff;color:#06121f}}
 button:hover{filter:brightness(1.06)}
 button:active{transform:translateY(1px)}
 button:focus-visible{outline:2px solid #0a74e6;outline-offset:2px}
 .err{margin:0 0 14px;font-size:12.5px;text-align:left;color:#d6362c;
   background:color-mix(in srgb,#d6362c 9%,transparent);
   border:0.5px solid color-mix(in srgb,#d6362c 32%,transparent);border-radius:9px;padding:8px 11px}
 @media (prefers-color-scheme:dark){.err{color:#ff5248;
   background:color-mix(in srgb,#ff5248 12%,transparent);
   border-color:color-mix(in srgb,#ff5248 34%,transparent)}}
 .foot{margin-top:18px;font-size:12px;color:color-mix(in srgb, CanvasText 45%, transparent)}
 .foot b{color:color-mix(in srgb, CanvasText 72%, transparent);font-weight:600}
 .sr-only{position:absolute;width:1px;height:1px;padding:0;margin:-1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap;border:0}
</style>
</head><body>
 <main class="card">
  <div class="key" aria-hidden="true">__KEY_SVG__</div>
  <h1>__HEADING__</h1>
  <p class="sub">__SUB__</p>
__ERR__
  <form method="post">
__FIELD__
  </form>
  <p class="foot">Shared with <b>drop</b></p>
 </main>
</body></html>
"""

_PW_INPUT = (
    '   <label class="sr-only" for="pw">Password</label>\n'
    '   <input id="pw" type="password" name="password" placeholder="Password" autocomplete="current-password" autofocus>'
)

_VIEW_BTN = '   <button type="submit">View</button>'

_CODE_INPUT = (
    '   <label class="sr-only" for="code">Authenticator code</label>\n'
    '   <input id="code" type="text" name="code" placeholder="000000" inputmode="numeric"\n'
    '          autocomplete="one-time-code" pattern="[0-9 ]*" maxlength="9" autofocus>'
)

_CONTINUE_BTN = '   <button type="submit">Continue</button>'

_OTP_EXTRA = (
    '   <div class="cue">or a code</div>\n'
    '   <label class="sr-only" for="code">Authenticator code</label>\n'
    '   <input id="code" type="text" name="code" placeholder="000000" inputmode="numeric"\n'
    '          autocomplete="one-time-code" pattern="[0-9 ]*" maxlength="9">'
)

# Link-preview (unfurl) card served to known crawler UAs on a public page over
# the public tunnel. Values are pre-escaped by the caller; {image_meta} is empty
# when the page has no thumbnail. No redirect: bots that follow one would skip
# the card. The body is a courtesy for a human who happens to send a bot UA.
_OG_PAGE = """\
<!doctype html>
<html lang="en"><head>
<meta charset="utf-8">
<title>{title}</title>
<meta property="og:type" content="website">
<meta property="og:site_name" content="drop">
<meta property="og:title" content="{title}">
<meta property="og:description" content="{description}">
<meta property="og:url" content="{url}">
{image_meta}<meta name="twitter:card" content="{twitter_card}">
<meta name="twitter:title" content="{title}">
<meta name="twitter:description" content="{description}">
</head><body>
<h1>{title}</h1>
<p>{description}</p>
<p><a href="{url}">Open</a></p>
</body></html>
"""

_OG_IMAGE_META = """\
<meta property="og:image" content="{image}">
<meta name="twitter:image" content="{image}">
"""
