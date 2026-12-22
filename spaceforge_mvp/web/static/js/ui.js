/* Shared accessible controls. Text from prompts, reports and saved runs is
   inserted as text nodes, including option labels and notices. */
(() => {
  'use strict';
  const paths={
    book:'M12 6C9 3 5 3 2 4v15c3-1 7-1 10 2 3-3 7-3 10-2V4c-3-1-7-1-10 2Zm0 0v15',
    folder:'M2 7v-2a2 2 0 0 1 2-2h5l3 3h8a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2Zm0 2h20',
    arrow:'M4 12h16m-7-7 7 7-7 7',left:'M20 12H4m7-7-7 7 7 7',diagonal:'M5 19 19 5M6 5h13v13',
    check:'m4 12 5 5 11-11',close:'M5 5l14 14M5 19 19 5',
    dice:'M4 5 16 2a2 2 0 0 1 2.5 1.5l3.2 12a2.4 2.4 0 0 1-1.5 3L8 22a2 2 0 0 1-2.6-1.5L2.2 8A2.4 2.4 0 0 1 4 5Zm3.3 3.7h.15m4.4 3.4H12m4.4 3.3h.15',
    plus:'M5 12h14M12 5v14',orbit:'M2 13a10 6 0 1 0 4-6m0-4v4H2M12 9a3 3 0 1 0 .01 0',
    rocket:'M8 14c3-8 7-11 14-12-1 7-4 11-12 14L8 14ZM7 12H2l4-5 5 .5M12 17v5l5-4-.5-5M6 17l-3 4 4-2m9-13a1.4 1.4 0 1 0 .01 0',
    stop:'M6 5h12a1 1 0 0 1 1 1v12a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1Z',
    mute:'M11 4 6 9H2v6h4l5 5Zm5 5 6 6m0-6-6 6',
    sound:'M11 4 6 9H2v6h4l5 5Zm4 4q4 4 0 8m3-11q7 7 0 14',
    expand:'M9 3H3v6m12-6h6v6M3 15v6h6m6 0h6v-6',collapse:'M3 9h6V3m6 0v6h6M9 21v-6H3m18 0h-6v6',
    next:'M5 5v14l11-7Zm14 0v14',previous:'M19 5v14L8 12ZM5 5v14',
    play:'M6 4v16l13-8Z',pause:'M8 5v14m8-14v14',loop:'M20 11V9a3 3 0 0 0-3-3H5m3-3L5 6l3 3m-4 4v2a3 3 0 0 0 3 3h12m-3-3 3 3-3 3',
    scan:'M8 3H3v5m13-5h5v5M3 16v5h5m8 0h5v-5M12 8a4 4 0 1 0 .01 0',
    rec:'M12 4a8 8 0 1 0 .01 0m0 5a3 3 0 1 0 .01 0',
    dots:'M5 12h.1m6.9 0h.1m6.9 0h.1',download:'M12 3v12l5-5m-5 5-5-5M3 15v5h18v-5',
    screen:'M3 4h18v13H3Zm5 17h8m-4-4v4',signal:'M5 5a10 10 0 0 0 0 14m3-11a6 6 0 0 0 0 8m11-11a10 10 0 0 1 0 14m-3-11a6 6 0 0 1 0 8m-4-6a2 2 0 1 0 .01 0',
    grid:'M3 3h7v7H3Zm11 0h7v7h-7ZM3 14h7v7H3Zm11 0h7v7h-7Z',
    replay:'M4 6v6h6m-6 0a8.5 8.5 0 1 1 3 6',trash:'M3 6h18M9 6V3h6v3m4 0-1 15H6L5 6m5 4v7m4-7v7'
  };
  const $=id=>document.getElementById(id);
  const all=(sel,node=document)=>Array.from(node.querySelectorAll(sel));
  const el=(tag,cls='',text='')=>{
    const node=document.createElement(tag);node.className=cls;node.textContent=text;return node;
  };
  function icon(name,node=el('i')){
    node.dataset.icon=name;node.setAttribute('aria-hidden','true');
    const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');
    svg.setAttribute('viewBox','0 0 24 24');svg.setAttribute('class','ico');
    const path=document.createElementNS(svg.namespaceURI,'path');
    path.setAttribute('d',paths[name]);
    if(['next','previous','play'].includes(name))path.setAttribute('fill','currentColor');
    if(['dots','pause'].includes(name))path.setAttribute('stroke-width',4);
    if(name==='dice')path.setAttribute('stroke-width',2.1);
    svg.append(path);node.replaceChildren(svg);
    return node;
  }
  const label=(id,value)=>{const s=String(value);if($(id).textContent!==s)$(id).textContent=s;};
  function button(caption,action,cls='',symbol){
    const btn=el('button',cls,caption);btn.type='button';
    if(symbol)btn.prepend(icon(symbol));
    btn.addEventListener('click',action);return btn;
  }
  const pressed=(item,value)=>item.setAttribute('aria-pressed',String(!!value));
  const pct=value=>Math.round(100*value)+'%';
  const titleCase=s=>s.charAt(0).toUpperCase()+s.slice(1).replaceAll('_',' ');
  const number=(n,d=0)=>Number(n).toLocaleString('en-US',{minimumFractionDigits:d,maximumFractionDigits:d});
  const clock=t=>Math.floor(t/60)+':'+String(Math.floor(t%60)).padStart(2,'0');
  const altitude=n=>n>=1000?number(n/1000,1)+' km':number(n)+' m';
  const speed=n=>number(n,n<1?3:n<100?1:0)+' m/s';
  const pref=(key,defaultValue='')=>{
    try{return localStorage.getItem('studio.'+key)??defaultValue;}catch{return defaultValue;}
  };
  const save=(key,value)=>{try{localStorage.setItem('studio.'+key,value);}catch{/* Private browsing */}};
  const toast=(message,kind='')=>{
    const target=$('toast'),dialog=document.querySelector('dialog[open]')||document.fullscreenElement;
    (dialog||document.body).append(target);
    target.textContent=message;target.className=kind;target.hidden=false;
    clearTimeout(toast.timer);toast.timer=setTimeout(()=>target.hidden=true,kind==='error'?6200:3500);
  };
  async function api(url,body,options={}){
    const method=body===undefined?'GET':'POST';
    const response=await fetch(url,{method,...(method==='POST'?{
      body:JSON.stringify(body),headers:{'Content-Type':'application/json'}}:{}),...options});
    if(!response.ok){
      const error=await response.json().catch(()=>({}));
      throw new Error(typeof error.detail==='string'?error.detail:'The server could not finish that request.');
    }
    return response.json();
  }
  async function busy(node,message,task){
    if(node.disabled)return;
    const original=[...node.childNodes];
    node.disabled=true;node.setAttribute('aria-busy','true');
    node.replaceChildren(el('span','spin'),message);
    try{return await task();}catch(error){toast(error.message,'error');}
    finally{node.replaceChildren(...original);node.disabled=false;node.removeAttribute('aria-busy');}
  }
  function confirmChange(title,text,yesLabel){
    const dlg=$('confirmDialog');
    label('confirmTitle',title);label('confirmText',text);label('confirmYes',yesLabel);
    dlg.returnValue='';dlg.showModal();
    return new Promise(resolve=>dlg.addEventListener('close',()=>resolve(dlg.returnValue==='yes'),{once:true}));
  }
  function init(){
    all('[data-icon]').forEach(node=>icon(node.dataset.icon,node));
    all('[data-tip]').forEach((container,i)=>{
      const field=container.parentElement.querySelector('input,select');
      const hint=el('span','tip',container.dataset.tip);hint.id='hint'+i;
      field.setAttribute('aria-describedby',hint.id);
      const target=button('?',e=>{e.preventDefault();container.classList.toggle('open');},'help');
      target.setAttribute('aria-label','Explain '+container.parentNode.firstChild.textContent.trim());
      target.setAttribute('aria-describedby',hint.id);
      target.addEventListener('blur',()=>container.classList.remove('open'));
      container.append(target,hint);
    });
    all('[data-close]').forEach(b=>b.onclick=()=>b.closest('dialog').close());
    all('dialog').forEach(d=>d.addEventListener('click',e=>{
      if(e.target!==d)return;
      const box=d.getBoundingClientRect();
      if(e.clientX<box.x||e.clientX>box.right||e.clientY<box.y||e.clientY>box.bottom)d.close();
    }));
    $('guideBtn').onclick=()=>$('guideDialog').showModal();
    document.addEventListener('keydown',e=>{
      if(e.key==='Escape'){
        $('clipTools').open=false;
        all('[data-tip]').forEach(node=>node.classList.remove('open'));
      }
    });
  }
  window.SF={$,all,el,icon,label,button,pressed,pct,titleCase,number,clock,altitude,speed,pref,save,toast,api,busy,confirmChange,init};
})();
