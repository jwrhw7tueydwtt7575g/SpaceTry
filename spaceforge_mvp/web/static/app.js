/* App navigation, training lifecycle, live event stream and reconnects. */
(() => {
  'use strict';
  const { $,all,el,icon,api,label,toast,busy,confirmChange }=SF;
  let socket, pollTimer, requestVersion=0, catalogPromise;
  function disconnect(){
    requestVersion++;
    clearTimeout(pollTimer);
    if(socket){
      socket.onclose=null;socket.onmessage=null;socket.close();socket=null;
    }
  }
  function show(name){
    const before=document.body.dataset.view;
    if(name!=='studio'){
      disconnect();
      if(before==='studio')SF.player.leave();
    }
    if(name==='prompt')SF.player.clear();
    all('video').forEach(video=>video.pause());
    document.body.dataset.view=name;
    for(const view of all('.view'))view.hidden=view.id!==name+'View';
    const focus={params:'paramsTitle',studio:'studioTitle',report:'reportTitle'};
    if(focus[name])$(focus[name]).focus({preventScroll:true});
    window.scrollTo({top:0,behavior:'instant'});
    const step={prompt:0,params:1,studio:2,report:3}[name];
    progress(step);
  }
  function progress(step){
    all('#steps li').forEach((item,i)=>{
      if(i===step)item.setAttribute('aria-current','step');
      else item.removeAttribute('aria-current');
      item.classList.toggle('done',i<step);
      const node=item.querySelector('b');node.textContent=i+1;
      if(i<step)node.replaceChildren(icon('check'));
    });
  }
  async function catalog(){
    if(!catalogPromise){
      catalogPromise=api('/api/avatars').then(result=>SF.avatars=result.avatars).catch(error=>{
        catalogPromise=null;throw error;
      });
    }
    return catalogPromise;
  }
  function stream(id){
    const version=requestVersion;
    const url='/api/sessions/'+encodeURIComponent(id);
    const current=()=>version===requestVersion&&SF.player.session?.id===id;
    const receive=snap=>{
      if(!current())return;
      const player=SF.player;
      const previous=player.session.episodes.length;
      const latest=snap.episodes.at(-1)?.attempt;
      const follow=player.follow;
      player.updateSession(snap);
      if(latest&&(!player.episode?.attempt||(player.running&&follow&&latest>previous))){
        player.choose(latest,player.running);
      }
    };
    const refresh=async()=>{
      if(!current()||!SF.player.running)return;
      try{receive(await api(url));}
      catch{if(current())label('trainStatus','Reconnecting…');}
      if(current()&&SF.player.running)pollTimer=setTimeout(refresh,1200);
    };
    try{
      const ws=socket=new WebSocket((location.protocol==='https:'?'wss://':'ws://')+location.host+url+'/stream');
      ws.onmessage=event=>{
        if(!current())return;
        const data=JSON.parse(event.data);
        switch(data.type){
          case 'hello':receive(data.snapshot);break;
          case 'episode':
            if(data.episode.attempt>SF.player.session.episodes.length+1)api(url).then(receive).catch(()=>ws.close());
            else SF.player.incoming(data.episode);
            break;
          case 'status':label('trainStatus',data.task||'Training');break;
          case 'done':
            receive({...SF.player.session,status:'complete',report:data.report,model_id:id,has_model:true,
              final_replay:data.final_replay,curve:data.curve,progress:1,best:data.best,videos:data.report.videos});
            break;
          case 'error':case 'cancelled':receive({...SF.player.session,status:data.status,error:data.error});break;
        }
      };
      ws.onclose=()=>{if(current()&&SF.player.running)refresh();};
      ws.onerror=()=>ws.close();
    }catch{refresh();}
  }
  async function open(snap,replay=null){
    disconnect();show('studio');
    const player=SF.player;
    await player.openSession(snap,replay);
    if(player.running&&player.session.id===snap.id)stream(snap.id);
  }
  async function replay(snap){
    const data=await api('/api/models/'+encodeURIComponent(snap.id)+'/replay',{seed:1});
    await open(snap,data.result);
  }
  async function cancel(){
    const player=SF.player;
    if(!player.running)return;
    const snap=await api(player.url+'/cancel',{});
    if(player.session?.id===snap.id)player.updateSession(snap);
  }
  async function switchAllowed(nextId=null){
    const {player}=SF;
    if(!player.running||player.session.id===nextId)return true;
    const ok=await confirmChange('Stop this training run?',
      'Finished attempts will stay in Saved runs. The current attempt will be discarded.','Stop and continue');
    if(!ok)return false;
    await cancel();
    return true;
  }
  async function start(event){
    const submit=event.currentTarget;
    if(SF.starting)return;
    SF.starting=true;
    try{
      await busy(submit,'Starting…',async()=>{
        const spec={...SF.player.scene.spec,sound_enabled:SF.player.audio.enabled};
        SF.player.audio.set(spec.sound_enabled);
        SF.save('camera',spec.camera_default);
        const session=await api('/api/sessions',{spec,...SF.product?.selection()});
        await open(session);
      });
    }finally{SF.starting=false;}
  }
  async function home(){
    if(SF.starting||!await switchAllowed())return;
    SF.science.previous={};
    show('prompt');$('promptInput').focus({preventScroll:true});
  }
  Object.assign(SF,{show,progress,catalog,open,replay,switchAllowed});
  SF.init();
  SF.player=new SF.FlightDeck();
  SF.review.bind();SF.results.bind();
  $('startBtn').onclick=$('startMobile').onclick=start;
  $('homeBtn').onclick=$('restartBtn').onclick=$('newMission').onclick=home;
  $('stopBtn').onclick=()=>busy($('stopBtn'),'Stopping…',cancel);
  window.addEventListener('resize',()=>{
    SF.smallScreen=window.innerWidth<=720;
    if(SF.player.active&&SF.player.session)SF.player.trainingMetrics();
  });
  SF.smallScreen=window.innerWidth<=720;
  window.addEventListener('pagehide',()=>{disconnect();SF.player.leave();});
  window.addEventListener('pageshow',event=>{
    if(event.persisted&&SF.player.running)stream(SF.player.session.id);
  });
  api('/api/health').then(status=>{
    label('llmStatus',status.llm_configured?'AI parser ready':'Offline parser ready');
    $('llmStatus').classList.add(status.llm_configured?'ready':'local');
    $('llmStatus').title=status.llm_configured?'CommandCode with local fallback':'No key required for local parsing';
  }).catch(()=>label('llmStatus','Server unavailable'));
})();
