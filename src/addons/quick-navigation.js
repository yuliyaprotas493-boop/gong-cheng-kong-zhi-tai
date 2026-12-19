// Optional enhancement; no changes to existing React components or backend.
(() => {
  if (window.__consoleQuickNavigation) return;
  window.__consoleQuickNavigation = true;
  const recent = [];
  const el = (tag, text, cls) => {const node=document.createElement(tag); if(text)node.textContent=text;if(cls)node.className=cls;return node;};
  const button = (text,fn) => {const b=el('button',text,'cq-button');b.type='button';b.addEventListener('click',fn);return b;};
  const remember = (v) => {v=v.trim();if(!v)return;const i=recent.indexOf(v);if(i>=0)recent.splice(i,1);recent.unshift(v);recent.splice(6);};
  const setInput=(input,v)=>{Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(input,v);input.dispatchEvent(new Event('input',{bubbles:true}));};
  function tools(label){const host=el('div',null,'cq-tools');host.dataset.cqAddon='true';host.setAttribute('role','group');host.setAttribute('aria-label',label);return host;}
  let panelSeq=0;
  // 回焦兜底（刑部条件4a）：目标被 React 刷新卸载/禁用/隐藏时 focus() 静默失败、焦点落 body；
  // 先判 isConnected、聚焦后验 activeElement，失效落所在 section 内第一个标题（补 tabIndex=-1）或可聚焦元素，
  // section 也已卸载时落全页第一个标题/可聚焦元素，总之不落 body。
  const focusOrFallback=(target,scope)=>{if(target?.isConnected){target.focus();if(document.activeElement===target)return;}const root=scope?.isConnected?scope:document;const next=root.querySelector('h1,h2,h3,button:not([disabled]),input:not([disabled]),a[href],[tabindex="-1"]');if(!next)return;if(!next.matches('button,input,a,[tabindex]'))next.tabIndex=-1;next.focus();};
  function panel(host,label,render,scope){const p=el('div',null,'cq-panel');p.id='cq-panel-'+(++panelSeq);p.setAttribute('aria-label',label);p.hidden=true;const close=()=>{p.hidden=true;toggle.setAttribute('aria-expanded','false');};let toggle=button(label,()=>{p.hidden=!p.hidden;toggle.setAttribute('aria-expanded',String(!p.hidden));if(!p.hidden)render(p);});toggle.setAttribute('aria-expanded','false');toggle.setAttribute('aria-controls',p.id);host.addEventListener('keydown',e=>{if(e.key!=='Escape'||p.hidden)return;// 内层确认框/抽屉（dialog/alertdialog/确认组）先关：本监听是原生监听、冒泡早于 React 根监听，
    // 若抢先关面板会关错层；让行后事件继续冒泡到内层处理器，面板保持打开，下一次 Esc 才关面板。
    if(e.target instanceof Element&&e.target.closest('[role="dialog"],[role="alertdialog"],[role="group"][aria-label^="确认"]'))return;
    e.stopPropagation();close();focusOrFallback(toggle,scope);
    // 关闭引发的同批刷新若随后卸载 toggle，焦点掉 body；下一帧只在掉 body 时补落兜底，不抢用户已移走的焦点。
    requestAnimationFrame(()=>{if(document.activeElement===document.body)focusOrFallback(toggle,scope);});});host.append(toggle,p);return p;}
  function fileTools(section){const nav=section.querySelector('nav[aria-label="文件目录"]');if(!nav||section.querySelector('[data-cq-addon]'))return;
    const host=tools('文件快捷导航');
    panel(host,'本目录查找',p=>{p.replaceChildren();const input=el('input',null,'cq-input');input.type='search';input.autocomplete='off';input.enterKeyHint='search';input.placeholder='输入文件或文件夹名';input.setAttribute('aria-label','查找当前目录');const results=el('div',null,'cq-results');const update=()=>{results.replaceChildren();const rows=[...section.querySelectorAll('button[data-file-path]')].filter(b=>b.getAttribute('aria-label')?.toLowerCase().includes(input.value.trim().toLowerCase()));if(!rows.length){const n=el('span','没有匹配项','cq-note');n.setAttribute('role','status');results.append(n);return;}for(const row of rows.slice(0,30)){const b=button(row.getAttribute('aria-label'),()=>{p.hidden=true;host.querySelector('button').setAttribute('aria-expanded','false');row.click();// click 触发的导航刷新可能换掉 row，下一帧再判 isConnected 回焦，失效落 section 兜底不落 body。
        requestAnimationFrame(()=>focusOrFallback(row,section));});b.classList.add('cq-result');results.append(b);}if(rows.length>30)results.append(el('span','请继续输入以缩小范围','cq-note'));};input.addEventListener('input',update);p.append(input,results);update();focusOrFallback(input,section);},section);
    const status=el('span',null,'cq-note');status.setAttribute('role','status');host.append(button('复制目录路径',async()=>{const path=[...nav.querySelectorAll('button')].slice(1).map(x=>x.textContent.trim()).join('/')||'.';try{await navigator.clipboard.writeText(path);status.textContent='已复制';}catch{status.textContent='请复制：'+path;}}),status);nav.after(host);
  }
  function searchTools(section){const input=section.querySelector('input[placeholder="搜索"]');if(!input||section.querySelector('[data-cq-addon]'))return;const host=tools('搜索快捷入口');
    const save=()=>remember(input.value);input.addEventListener('blur',save);input.addEventListener('keydown',e=>{if(e.key==='Enter'&&!e.isComposing)save();});
    panel(host,'最近搜索',p=>{p.replaceChildren();if(!recent.length){p.append(el('span','本次打开后暂无搜索记录','cq-note'));return;}for(const q of recent){const b=button(q,()=>{setInput(input,q);p.hidden=true;host.querySelector('button').setAttribute('aria-expanded','false');focusOrFallback(input,section);});b.classList.add('cq-result');p.append(b);}p.append(button('清空最近搜索',()=>{recent.length=0;const n=el('span','已清空','cq-note');n.setAttribute('role','status');p.replaceChildren(n);focusOrFallback(host.querySelector('button'),section);}));},section);
    section.append(host);
  }
  let pending=false;function scan(){pending=false;document.querySelectorAll('section[aria-label="工作区文件"]').forEach(fileTools);document.querySelectorAll('section[aria-label="查找聊天记录"]').forEach(searchTools);}
  const observer=new MutationObserver(()=>{if(!pending){pending=true;requestAnimationFrame(scan);}});observer.observe(document.getElementById('root')||document.body,{childList:true,subtree:true});scan();
})();

// 使本文件成为 ES 模块供动态 import（IIFE 副作用不变，加载入口见 src/App.tsx）。
export {};
