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
  function panel(host,label,render){const p=el('div',null,'cq-panel');p.setAttribute('aria-label',label);p.hidden=true;let toggle=button(label,()=>{p.hidden=!p.hidden;toggle.setAttribute('aria-expanded',String(!p.hidden));if(!p.hidden)render(p);});toggle.setAttribute('aria-expanded','false');host.append(toggle,p);return p;}
  function fileTools(section){const nav=section.querySelector('nav[aria-label="文件目录"]');if(!nav||section.querySelector('[data-cq-addon]'))return;
    const host=tools('文件快捷导航');
    panel(host,'本目录查找',p=>{p.replaceChildren();const input=el('input',null,'cq-input');input.placeholder='输入文件或文件夹名';input.setAttribute('aria-label','查找当前目录');const results=el('div',null,'cq-results');const update=()=>{results.replaceChildren();const rows=[...section.querySelectorAll('button[data-file-path]')].filter(b=>b.getAttribute('aria-label')?.toLowerCase().includes(input.value.trim().toLowerCase()));if(!rows.length){results.append(el('span','没有匹配项','cq-note'));return;}for(const row of rows.slice(0,30)){const b=button(row.getAttribute('aria-label'),()=>{p.hidden=true;host.querySelector('button').setAttribute('aria-expanded','false');row.click();});b.classList.add('cq-result');results.append(b);}if(rows.length>30)results.append(el('span','请继续输入以缩小范围','cq-note'));};input.addEventListener('input',update);p.append(input,results);update();input.focus();});
    const status=el('span',null,'cq-note');status.setAttribute('role','status');host.append(button('复制目录路径',async()=>{const path=[...nav.querySelectorAll('button')].slice(1).map(x=>x.textContent.trim()).join('/')||'.';try{await navigator.clipboard.writeText(path);status.textContent='已复制';}catch{status.textContent='请复制：'+path;}}),status);nav.after(host);
  }
  function searchTools(section){const input=section.querySelector('input[placeholder="搜索"]');if(!input||section.querySelector('[data-cq-addon]'))return;const host=tools('搜索快捷入口');
    const save=()=>remember(input.value);input.addEventListener('blur',save);input.addEventListener('keydown',e=>{if(e.key==='Enter'&&!e.isComposing)save();});
    panel(host,'最近搜索',p=>{p.replaceChildren();if(!recent.length){p.append(el('span','本次打开后暂无搜索记录','cq-note'));return;}for(const q of recent){const b=button(q,()=>{setInput(input,q);p.hidden=true;host.querySelector('button').setAttribute('aria-expanded','false');input.focus();});b.classList.add('cq-result');p.append(b);}p.append(button('清空最近搜索',()=>{recent.length=0;p.replaceChildren(el('span','已清空','cq-note'));}));});
    section.append(host);
  }
  let pending=false;function scan(){pending=false;document.querySelectorAll('section[aria-label="工作区文件"]').forEach(fileTools);document.querySelectorAll('section[aria-label="查找聊天记录"]').forEach(searchTools);}
  const observer=new MutationObserver(()=>{if(!pending){pending=true;requestAnimationFrame(scan);}});observer.observe(document.getElementById('root')||document.body,{childList:true,subtree:true});scan();
})();
