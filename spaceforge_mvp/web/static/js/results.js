/* Saved runs and reports only display data from the chosen session. */
(() => {
  'use strict';
  const { $,all,el,button,icon,label,titleCase,pct,number,api,busy,confirmChange }=SF;
  const url=id=>'/api/sessions/'+encodeURIComponent(id);
  const clipUrl=(id,file)=>url(id)+'/videos/'+encodeURIComponent(file);
  const loaded=run=>run.status==='complete';
  function metric(name,value){
    const block=el('div');block.append(el('dt','',name),el('dd','',value));return block;
  }
  function videoCard(clip,run){
    const card=el('article','video-card');
    const animated=clip.mime_type==='image/gif';
    const preview=clipUrl(run.id,clip.thumbnail);
    const src=clipUrl(run.id,clip.name);
    const caption=el('div','section-head');
    const name=el('div');
    name.append(el('h4','',clip.label+' · #'+clip.attempt),el('span','small',clip.outcome+' · '+number(clip.reward,1)+' pts'));
    const link=el('a','button compact','Download');link.prepend(icon('download'));
    link.href=src;link.download=clip.name;
    link.setAttribute('aria-label','Download '+clip.label.toLowerCase()+' video');
    caption.append(name,link);
    if(animated){
      const animation=el('img');animation.alt=clip.label+' animated flight map';animation.src=preview;
      const toggle=button('Play animation',()=>{
        const on=toggle.getAttribute('aria-pressed')!=='true';
        SF.pressed(toggle,on);animation.src=on?src:preview;
        toggle.textContent=on?'Stop animation':'Play animation';
      },'compact');
      card.append(animation,toggle);
    }else{
      const video=el('video');video.controls=true;video.playsInline=true;video.preload='metadata';
      video.setAttribute('aria-label',clip.label+', attempt '+clip.attempt);
      video.poster=preview;video.src=src;
      video.addEventListener('play',()=>all('video').forEach(v=>{if(v!==video)v.pause();}));
      card.append(video);
    }
    card.append(caption);
    return card;
  }
  function failures(report){
    const rows=report.failure_breakdown.map(row=>{
      const block=el('div','failure');
      const title=el('div','section-head');
      title.append(el('span','',row.label),el('b','',row.count+' · '+pct(row.share)));
      const meter=el('div','progress'),bar=el('i');bar.style.width=pct(row.share);
      meter.append(bar);block.append(title,meter);return block;
    });
    $('failureList').replaceChildren(...rows);
    if(!rows.length)$('failureList').append(el('p','good','Every attempt reached the goal.'));
    else $('failureList').append(el('p','small','Percentages are shares of all attempts.'));
  }
  function improvements(items){
    const button=$('applyImproveBtn');
    button.disabled=true;button.hidden=!items.length;
    const rows=items.map(item=>{
      const text=el('span'),row=el('label','change');
      text.append(el('b','',item.title),el('span','small',item.reason),el('span','change-desc',item.summary));
      if(item.evidence)text.append(el('span','small',item.evidence));
      const input=el('input');input.type='checkbox';input.value=item.id;
      input.onchange=()=>button.disabled=!$('improveList').querySelector('input:checked');
      row.append(input,text);return row;
    });
    if(!rows.length)rows.push(el('p','small','No more design changes to suggest. Try a new target or harder hazards.'));
    $('improveList').replaceChildren(...rows);
  }
  function draw(){
    if(document.body.dataset.view!=='report'||!SF.player.session?.report)return;
    const curve=SF.player.session.report.curves;
    SFCharts.drawRewardChart($('rewardChart'),curve);SFCharts.drawSuccessChart($('successChart'),curve);
    if(SF.before?.report)SFCharts.drawCompareChart($('compareChart'),[
      {curve:SF.before.report.curves,color:'#75c9ff'},{curve,color:'#ff903d'}]);
  }
  async function compare(run){
    $('compareCard').hidden=true;SF.before=null;
    if(!run.parent_id)return;
    const record=await api(url(run.parent_id)).catch(()=>null);
    if(run.id!==SF.player.session?.id||!record?.report)return;
    SF.before=record;
    const prev=record.report.final_performance,current=run.report.final_performance;
    const rows=el('div','comparison');
    rows.append(metric('Before',pct(prev.success_rate)),metric('After',pct(current.success_rate)),
                metric('Best reward',number(prev.best_reward,1)+' → '+number(current.best_reward,1)),
                metric('Mean reward',number(prev.mean_reward,1)+' → '+number(current.mean_reward,1)));
    const selected=record.report.improvements.filter(rec=>run.applied_improvements.includes(rec.id)).map(r=>r.title);
    $('compareContent').replaceChildren(el('p','small',selected.join(' · ')),rows);
    $('compareCard').hidden=false;draw();
  }
  function report(run){
    const {scene,report}=run;
    const stats=report.final_performance;
    SF.show('report');
    SF.science.show($('verification'),report);
    const comparison=report.obstacle_comparison;
    if(comparison?.rows.length>1){
      const panel=el('section','pilot-comparison');
      panel.append(el('h3','','Fixed pilot · obstacle comparison'),
        el('p','small','Same saved pilot and observation noise seed. Goal completion and impacts are scored separately.'));
      for(const row of comparison.rows){
        const card=el('div','pilot-case');
        card.append(el('strong','',row.label+(row.layout_seed===null?'':' · seed '+row.layout_seed)),
          el('p',row.goal_reached?'good':'risk',row.outcome+' · '+number(row.elapsed_s,2)+' s'),
          el('p',row.impacts?'risk':'small',row.status+' · '+row.screened+' / '+row.generated+' objects screened'));
        if(row.closest)card.append(el('p','small','Minimum clearance '+number(row.closest.clearance_m,2)+' m at '+number(row.closest.tca_s,2)+' s'));
        panel.append(card);
      }
      panel.append(el('p','small',comparison.limitation));
      $('verification').append(panel);
    }
    SF.product?.debrief(run);
    SFCraft.thumbnail(scene.avatar,$('reportCraft'));
    label('reportTitle',scene.body.name+' · '+titleCase(run.spec.goal_type));
    label('reportName',scene.avatar.name+'  /  '+titleCase(run.spec.rocket_type));
    label('reportSub','Best flight #'+stats.best_attempt+' · '+stats.final_replay.outcome_label);
    $('replayModelBtn').disabled=!run.has_model;
    $('finalPerf').replaceChildren(
      metric('Successful flights',stats.successes+' / '+stats.attempts),metric('Success rate',pct(stats.success_rate)),
      metric('Best reward',number(stats.best_reward,1)),metric('Mean reward',number(stats.mean_reward,1)));
    $('learnedList').replaceChildren(...report.what_learned.map(s=>el('li','',s)));
    failures(report);improvements(report.improvements);
    const automatic=(report.videos||[]).filter(v=>!v.label.startsWith('Attempt '));
    $('highlightList').replaceChildren(...automatic.map(clip=>videoCard(clip,run)));
    if(!automatic.length||report.video_error)$('highlightList').append(el('p','small',report.video_error||
      'This older run has no saved clips. Replay the trained pilot to record one.'));
    const vision=report.vision;
    label('visionSummary',vision?'Vision · '+(vision.backend==='onnx'?(vision.model||'ONNX'):vision.backend)+' · '+vision.purpose:'');
    compare(run);draw();
  }
  function savedCard(run){
    const row=el('article','saved-card');
    const image=el('div','saved-art');
    if(run.thumbnail){
      const photo=el('img');photo.loading='lazy';photo.src=clipUrl(run.id,run.thumbnail);photo.alt='';
      image.append(photo);
    }
    const design=SF.avatars.find(a=>a.id===run.avatar);
    if(design)image.append(SFCraft.thumbnail({...design,...run.rocket_livery}));
    const info=el('div','saved-info');
    const date=new Date(run.created_at).toLocaleString(undefined,{dateStyle:'medium',timeStyle:'short'});
    const success=run.success_rate==null?titleCase(run.status):pct(run.success_rate)+' success';
    const body=['mars','moon'].includes(run.target)?titleCase(run.target):'Earth';
    const kind={launch:'orbit',transfer:'insertion',landing:'landing',docking:'docking'}[run.mission];
    info.append(el('h3','',(design?.name||'Pilot')+' · '+body+' '+kind),
      el('div','saved-data',date+' · '+success),el('p','small',run.summary));
    const actions=el('div','btn-row');
    function open(title,mode,cls){
      const btn=button(title,()=>busy(btn,'Opening…',async()=>{
        const session=await api(url(run.id));
        if(!await SF.switchAllowed(session.id))return;
        $('savedDialog').close();
        if(mode==='replay')await SF.replay(session);
        else if(mode==='report'){SF.player.session=session;report(session);}
        else await SF.open(session);
      }),cls);
      actions.append(btn);
    }
    if(loaded(run))open('Report','report','compact');
    if(run.has_model)open('Replay pilot','replay','compact');
    open(loaded(run)?'Attempts':run.status==='cancelled'?'Replays':'Open run','studio','compact');
    if(!['queued','training'].includes(run.status)){
      const del=button('',async()=>{
        const ok=await confirmChange('Delete saved run?','Remove '+(design?.name||'this run')+' from '+date+
          ', including its pilot, report, replays and videos. This cannot be undone.','Delete run');
        if(!ok)return;
        await busy(del,'Deleting',async()=>{
          await api(url(run.id),undefined,{method:'DELETE'});
          if(SF.player.session?.id===run.id){SF.player.clear();SF.show('prompt');}
          row.remove();
          if(!$('savedList').children.length)emptySaved();
        });
      },'icon-btn remove','trash');
      del.setAttribute('aria-label','Delete run from '+date);actions.append(del);
    }
    info.append(actions);row.append(image,info);return row;
  }

  function emptySaved(){
    $('savedList').replaceChildren(el('h3','','No saved runs yet'),
      el('p','small','Start training to save each flight on this machine.'));
  }
  async function saved(){
    const dialog=$('savedDialog'),list=$('savedList');
    list.replaceChildren(el('p','loading','Loading saved runs…'));dialog.showModal();
    try{
      const [data]=await Promise.all([api('/api/sessions'),SF.catalog()]);
      if(data.sessions.length)list.replaceChildren(...data.sessions.map(savedCard));
      else emptySaved();
    }catch(error){list.replaceChildren(el('p','notice',error.message));}
  }
  function bind(){
    $('savedBtn').onclick=saved;
    $('viewReportBtn').onclick=()=>report(SF.player.session);
    $('backToStudioBtn').onclick=()=>SF.open(SF.player.session);
    $('replayModelBtn').onclick=()=>busy($('replayModelBtn'),'Flying…',()=>SF.replay(SF.player.session));
    $('applyImproveBtn').onclick=()=>busy($('applyImproveBtn'),'Starting…',async()=>{
      const ids=all('#improveList input:checked').map(input=>input.value);
      const snap=await api(SF.player.url+'/improvements',{ids});
      await SF.open(snap);
    });
    window.addEventListener('resize',draw);
  }
  SF.results={bind,report};
})();
