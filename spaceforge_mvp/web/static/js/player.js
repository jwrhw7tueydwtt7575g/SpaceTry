/* Playback and controls shared across the editable preview and every run. */
(() => {
  'use strict';
  const { $,all,button,el,label,pressed,icon,pct,clock,number,altitude,speed,titleCase,pref,save,toast,busy }=SF;
  const { Vision,Recorder,FlightAudio,download }=SF.media;
  const warnings=['Engine offline','Solar storm','Sensor fault','Wind','Fuel leak'];
  const hazardKeys=['engine_failure','solar_storm','sensor_failure','wind','fuel_leak'];
  const recoveries=['engine_restart','solar_storm_end','sensor_failure_end'];
  const cameras=all('#cams [data-cam]');
  const stopText='Training stopped. Finished attempts are saved.';
  const complete=status=>['complete','error','cancelled'].includes(status);
  const trim=episode=>{
    const {frames,...summary}=episode;
    return summary;
  };

  class FlightDeck {
    constructor(){
      this.cache=new Map();this.framesByPane=[];this.layout='single';
      this.rec=new Recorder();this.vision=new Vision();this.audio=new FlightAudio();
      this.loop=false;this.camera='control';this.speed=1;this.seekID=0;
      this.bind();
      requestAnimationFrame(time=>this.tick(time));
    }
    get running(){return !!this.session&&!complete(this.session.status);}
    get active(){return document.body.dataset.view==='studio';}
    get duration(){return this.episode?.frames?.at(-1)?.t||0;}
    get url(){return '/api/sessions/'+this.session.id;}
    get replay(){return !!this.session&&!this.follow;}
    get design(){return this.scene.avatar.name;}
    renderScene(scene){
      try{
        if(!this.renderer){
          this.renderer=new SFScene3D($('gl'),$('quality').value);
          this.renderer.onOrbit=()=>this.setCamera('free');
          $('visionBtn').disabled=$('quality').disabled=false;
          $('recordBtn').disabled=!this.rec.mime;
        }
        this.scene=scene;
        if(this.renderer.data!==scene)this.renderer.load(scene);
        $('stageMsg').hidden=true;
      }catch(error){this.unavailable(error.message);}
    }
    unavailable(message){
      label('stageMsg',message||'3D is unavailable here. Flight readings and saved highlights still work.');
      $('stageMsg').hidden=false;
      for(const id of ['visionBtn','recordBtn','recordReplay','quality'])$(id).disabled=true;
      this.vision.toggle(false);this.rec.stop();
      this.renderer?.dispose();this.renderer=null;
    }
    clear(){
      this.seekID++;this.rec.stop();this.audio.silence();this.vision.clear();
      this.layout='single';this.session=null;this.episode=null;this.pending=null;
      this.cache.clear();this.framesByPane=[];
      this.play(false);this.position=0;
      this.follow=false;this.renderer?.resetOrbit();
      document.body.classList.remove('feed');
      $('clipTools').open=false;
      $('stage').classList.remove('glitch','hit','storm');
      $('parallelOverlay').hidden=true;$('parallelOverlay').replaceChildren();
      $('cockpit').hidden=true;
      label('warnings','');label('hOutcome','');label('tankReadout','');
    }
    leave(){
      this.rec.stop();this.audio.silence();this.vision.clear();
      if(this.layout==='feed')this.setLayout('single');
      if(document.fullscreenElement)document.exitFullscreen().catch(()=>{});
      $('player').classList.remove('maximized');
    }
    hangar(scene){
      this.clear();
      $('hangar').prepend($('stage'));
      this.renderScene(scene);
    }
    mount(scene,preview){
      this.clear();this.scene=scene;
      $('studioView').classList.toggle('preview',preview);
      $('flightScreen').append($('stage'));
      $('stopBtn').hidden=$('viewReportBtn').hidden=true;
      this.renderScene(scene);
      this.audio.set(preview?scene.spec.sound_enabled:pref('audio',String(scene.spec.sound_enabled))==='true',false);
      this.setCamera(preview?'control':pref('camera',scene.spec.camera_default),false);
      this.setLayout('single');
      this.setFollow(false);
      $('eventsBar').replaceChildren();
      $('cockpit').dataset.style=scene.avatar.cockpit;
      $('cockpit').style.setProperty('--glass',scene.avatar.accent);
      label('altLabel',scene.station?'Port range':'Altitude');
      this.timeline=null;
      this.scrubbing=false;
    }
    preview(scene){
      this.mount(scene,true);SF.progress(1);
      const {rocket,avatar,mission,goal,body}=scene;
      label('studioTitle',body.name+' · '+titleCase(goal.type));
      label('planGoal',goal.description);
      SF.science.show($('planCheck'),scene,true);
      SFCraft.thumbnail(avatar,$('planCraft'));label('planName',avatar.name);
      label('planDetails',titleCase(rocket.key)+' · '+rocket.stage_count+' stage'+(rocket.stage_count===1?'':'s'));
      label('planTarget',(goal.type==='landing'?'Pad radius '+number(goal.pad_radius_m)+' m':
        'Orbit '+altitude(goal.target_altitude_m))+' · '+number(scene.time_limit_s)+' s limit · '+mission.episodes+' attempts');
      const cues=scene.camera_cues.map(cue=>{
        const item=button('',()=>{
          this.setCamera(cue.camera,false);this.seek(cue.t);
        },'cue');
        const planned=cue.t<=scene.nominal_duration_s;
        item.disabled=!planned;
        if(!planned)item.title='Outside the reference flight';
        const kind=scene.hazard_schedule.timeline.some(h=>h.type===cue.key)?'warning':'';
        item.append(el('span','cue-time',clock(cue.t)),el('span',kind,cue.label),icon('diagonal'));
        return item;
      });
      $('blueprint').replaceChildren(...cues);
      const frames=scene.nominal_path.map(frame=>{
        const range_m=scene.station?Math.hypot(...frame.pos.map((x,i)=>x-scene.station.pos[i])):null;
        return {...frame,range_m,health:1};
      });
      const events=scene.phases.filter(p=>p.key==='staging').map(p=>({...p,type:'staging'}));
      this.openEpisode({frames,events},false);
    }
    async openSession(snap,replay=null){
      this.mount(snap.scene,false);
      this.session=snap;
      this.setFollow(this.running);
      label('studioTitle',this.design+' · '+snap.scene.body.name+' '+snap.spec.goal_type.replace('_',' '));
      label('studioKicker',this.running?'Training studio':'Replay studio');
      this.updateSession(snap);
      if(replay){
        this.openEpisode(replay,true);label('studioKicker','Saved pilot');
      }else if(snap.episodes.length){
        const attempt=this.running?snap.episodes.at(-1).attempt:snap.best?.attempt||1;
        await this.choose(attempt,this.running);
      }else{
        const pad=snap.scene.nominal_path[0];
        this.openEpisode({frames:[{...pad,phase:'Ready',health:1}],events:[]},false);
        if(!this.running)label('hOutcome',snap.error||'No completed attempts');
      }
    }
    updateSession(snap){
      const previous=this.session;
      this.session=snap;
      const {episodes,report,status}=snap;
      if(!this.running){
        this.setFollow(false);this.pending=null;
        if(previous?.status!==status){
          if(status==='complete')toast('Training complete. Your report and highlights are ready.');
          if(status==='cancelled')toast(stopText);
          if(status==='error')toast(snap.error,'error');
        }
      }
      label('trainStatus',this.running?'Training':titleCase(status));
      $('stopBtn').hidden=!this.running;$('viewReportBtn').hidden=!report;
      $('downloadAttempt').disabled=this.running||!episodes.length;
      $('replayBestBtn').disabled=!episodes.length;
      this.trainingMetrics();this.attemptList();
    }
    remember(ep){
      this.cache.set(ep.attempt,ep);
      if(this.cache.size>12)this.cache.delete(this.cache.keys().next().value);
    }
    incoming(ep){
      if(!this.session||!ep.attempt)return;
      this.remember(ep);
      const episodes=this.session.episodes;
      if(episodes.length>=ep.attempt)return;
      episodes.push(trim(ep));
      this.session.best={attempt:ep.best_attempt,success:ep.best_success,reward:ep.best_reward};
      this.trainingMetrics();this.attemptList(ep);
      if(!this.follow||this.rec.active)return;
      if(!this.episode?.attempt||this.position>=this.duration||this.layout==='feed'){
        const position=this.layout==='feed'&&this.playing?this.progress():0;
        this.openEpisode(ep,true,position);
      }else this.pending=ep;
      if(this.layout==='parallel'&&this.pending)this.parallel(ep.attempt);
    }
    trainingMetrics(){
      const {episodes,episodes_total:total,best}=this.session;
      const n=episodes.length;
      label('tAttempt',n+' / '+total);label('tSuccess',n?pct(episodes.filter(ep=>ep.success).length/n):'—');
      label('tMean',n?number(episodes.reduce((s,e)=>s+e.reward,0)/n,1):'—');
      label('tBest',best?number(best.reward,1):'—');
      $('trainProgress').style.width=pct(n/total);
      $('replayBestBtn').disabled=!n;
      SFCharts.drawMiniChart($('miniChart'),episodes,best?.attempt);
    }

    attemptList(latest){
      const list=$('attemptList');
      const row=ep=>{
        const btn=button('',()=>this.choose(ep.attempt),'attempt-row');
        btn.dataset.attempt=ep.attempt;
        btn.append(el('span','digits','#'+ep.attempt),el('span',ep.success?'good':'',ep.outcome_label),
                   el('span','attempt-score',number(ep.reward,1)));
        btn.setAttribute('aria-label','Replay attempt '+ep.attempt+' · '+ep.outcome_label+' · '+ep.reward+' points');
        return btn;
      };
      if(latest&&latest.attempt>1)list.prepend(row(latest));
      else{
        const items=this.session.episodes.slice().reverse().map(row);
        if(!items.length)items.push(el('p',this.running?'loading':'small',this.running?'Waiting for the first flight…':'No finished flights.'));
        list.replaceChildren(...items);
      }
      this.highlightAttempt();
    }
    highlightAttempt(){
      for(const b of all('.attempt-row',$('attemptList'))){
        if(+b.dataset.attempt===this.episode?.attempt)b.setAttribute('aria-current','true');
        else b.removeAttribute('aria-current');
      }
    }
    async fetch(attempt){
      if(this.cache.has(attempt))return this.cache.get(attempt);
      const id=this.session.id;
      const ep=await SF.api(this.url+'/episodes/'+attempt);
      if(this.session?.id===id&&ep.frames?.length)this.remember(ep);
      return ep;
    }
    async choose(attempt,live=false){
      if(!this.session||!attempt)return;
      const request=++this.seekID;
      this.setFollow(live);
      try{
        const ep=await this.fetch(attempt);
        if(request!==this.seekID)return;
        if(!ep.frames?.length){
          if(attempt===this.session.best?.attempt&&this.session.has_model)return SF.replay(this.session);
          toast('This older run only saved its trained pilot. Select Replay best.');return;
        }
        label('studioKicker',live?'Training studio':'Replay studio');
        this.openEpisode(ep,true);
      }catch(error){if(request===this.seekID)toast(error.message,'error');}
    }
    openEpisode(ep,play,progress=0){
      if(!ep?.frames?.length)return;
      if(this.rec.whole)this.rec.stop();
      this.vision.clear();
      this.episode=ep;this.position=this.duration*progress;this.pending=null;
      this.audio.finished=false;this.audio.health=1;
      this.highlightAttempt();
      if(this.layout==='parallel')this.parallel(ep.attempt);
      this.timelineFor(ep);
      this.play(play);
      label('hAttempt',ep.attempt?'Attempt '+ep.attempt:this.design);
      label('hReward',ep.attempt?number(ep.reward,1)+' pts':'');
      $('recordReplay').disabled=!this.renderer||!this.rec.mime||!ep.attempt;
      for(const key of ['prevFrame','nextFrame','playBtn','scrub','speed','loopBtn'])$(key).disabled=!this.duration;
    }
    progress(){return this.duration?this.position/this.duration:0;}
    timelineFor(ep){
      $('scrub').max=this.duration||1;
      const {phases,hazard_schedule:{timeline}}=this.scene;
      const markers=[],ticks=[];
      const left=t=>100*t/(this.duration||1)+'%';
      let phase='';
      const stages=this.session?ep.frames.filter(point=>{
        if(point.phase===phase)return false;
        phase=point.phase;return true;
      }):phases;
      for(const p of stages){
        if(p.t<=0||p.t>=this.duration)continue;
        const tick=el('i');tick.style.left=left(p.t);ticks.push(tick);
      }
      for(const entry of timeline){
        if(entry.start_s>this.duration)continue;
        const btn=button('',()=>this.seek(entry.start_s),'marker');
        btn.style.left=left(entry.start_s);btn.title=entry.label+' at '+clock(entry.start_s);
        btn.setAttribute('aria-label','Jump to '+btn.title);markers.push(btn);
      }
      $('phaseTicks').replaceChildren(...ticks);$('markers').replaceChildren(...markers);
      const events=ep.attempt?ep.events:[...timeline.map(h=>({...h,t:h.start_s}))];
      const tags=events.map(event=>{
        const btn=button(clock(event.t)+'  '+event.label,()=>this.seek(event.t),'compact');
        btn.disabled=event.t>this.duration;
        return btn;
      });
      $('eventsBar').replaceChildren(...tags);
      label('timelineType',ep.attempt?'':'Reference flight');
    }
    setCamera(mode,persist=true){
      if(!cameras.some(node=>node.dataset.cam===mode))mode='chase';
      this.camera=mode;
      for(const btn of cameras)pressed(btn,btn.dataset.cam===mode);
      $('cameraSmall').value=mode;
      $('cockpit').hidden=mode!=='cockpit'||this.layout==='parallel';
      this.vision.clear();
      if(persist)save('camera',mode);
    }
    setFollow(value){
      this.follow=value&&this.running;
      if(!this.follow)this.pending=null;
      pressed($('followBtn'),this.follow);$('followBtn').hidden=!this.running;
      label('liveBadge',this.session?(this.follow?'Live':'Replay'):'Preview');
      $('liveBadge').classList.toggle('live',this.follow);
    }
    setLayout(layout){
      const wasFeed=this.layout==='feed';
      this.layout=layout;
      $('player').dataset.layout=layout;
      document.body.classList.toggle('feed',layout==='feed');
      all('#layouts [data-layout]').forEach(node=>pressed(node,node.dataset.layout===layout));
      if(wasFeed&&layout!=='feed'&&this.session)this.trainingMetrics();
      const multi=layout==='parallel';
      $('parallelOverlay').hidden=!multi;
      $('cockpit').hidden=this.camera!=='cockpit'||multi;
      this.vision.clear();
      if(multi&&this.session)this.parallel(this.follow?this.session.episodes.length:this.episode?.attempt);
      if(layout==='feed'&&this.running){
        this.setFollow(true);
        if(this.session.episodes.length)this.choose(this.session.episodes.length,true);
      }
      if(layout!=='parallel'){this.gridID=null;this.framesByPane=[];}
    }
    async parallel(attempt){
      this.gridID=Symbol();
      const gridID=this.gridID;
      const start=Math.max(1,Math.min((attempt||1)-(this.follow?3:0),this.session.episodes.length-3));
      const count=this.session.episodes.length;
      const panes=await Promise.all(Array.from({length:4},(_,i)=>
        start+i<=count?this.fetch(start+i).catch(()=>null):null));
      if(this.gridID!==gridID||this.layout!=='parallel')return;
      this.framesByPane=panes;
      $('parallelOverlay').replaceChildren(...panes.map(ep=>{
        const div=el('div');
        const item=ep?.frames?.length?'#'+ep.attempt+'   '+ep.outcome_label:'No flight yet';
        const badge=el('span',ep?.success?'good':'',item);
        div.append(badge);return div;
      }));
    }
    play(value){
      this.playing=value;icon(value?'pause':'play',$('playBtn').firstElementChild);
      $('playBtn').setAttribute('aria-label',value?'Pause':'Play');
      if(!value)this.audio.silence();
    }
    playPause(){
      if(!this.duration)return;
      this.setFollow(false);
      if(this.position>=this.duration)this.position=0;
      this.play(!this.playing);
    }
    seek(t,play=false){
      this.vision.clear();this.setFollow(false);this.position=Math.max(0,Math.min(this.duration,t));this.play(play);
    }
    step(direction){
      if(!this.episode)return;
      const frames=this.episode.frames;
      const point=direction>0?frames.find(f=>f.t>this.position+.001):frames.findLast(f=>f.t<this.position-.001);
      this.seek(point?.t??(direction>0?this.duration:0));
    }

    frameAt(episode,t){
      // Markers may fall between stored samples. Resolve discrete changes
      // against the blueprint in preview and recorded event times in replay.
      const f={...SFScene3D.sample(episode.frames,t)};
      if(!this.session){
        f.phase=this.scene.phases.findLast(p=>p.t<=t)?.label||'Approach';
        f.flags=hazardKeys.map(key=>Number(this.scene.hazard_schedule.timeline.some(
          e=>e.type===key && e.start_s<=t && t<e.end_s)));
        if(!this.scene.body.has_atmosphere||f.alt>=35000)f.flags[3]=0;
      }else if(episode.events?.length){
        f.flags=[...(f.flags||[])];
        recoveries.forEach((end,i)=>{
          const start=hazardKeys[i];
          const event=episode.events.findLast(e=>e.t<=t&&(e.type===start||e.type===end));
          if(event)f.flags[i]=Number(event.type===start);
        });
      }
      if(f.flags?.[0]&&!this.scene.spec.mods?.redundant_engines)f.thrust=0;
      return f;
    }
    hud(f,finished){
      const {phase,t,range_m,alt,health=1,thrust,flags=[],fuel,stage}=f;
      const alert=warnings.map((label,i)=>i===0&&this.scene.spec.mods?.redundant_engines?'Backup engine':label)
        .filter((_,i)=>flags[i]).join(' · ');
      const {outcome_label:outcome,success,attempt}=this.episode;
      const recent=this.episode.events.findLast(e=>e.t<=t&&e.particle&&e.t>t-3);
      const warning=recent?.label||alert;
      label('warnings',warning);
      $('stage').classList.toggle('glitch',!!flags[2]);$('stage').classList.toggle('storm',!!flags[1]);
      $('stage').classList.toggle('hit',!!recent);
      label('phasePill',phase||'Flight');label('elapsed',clock(t)+' / '+clock(this.duration));
      label('hAlt',range_m!=null?number(range_m,2)+' m':altitude(alt));
      label('hSpeed',speed(f.speed||0));label('hFuel',pct(fuel));label('hHull',pct(health));
      for(const [id,fraction] of [['hHullBar',health],['hFuelBar',fuel]]){
        $(id).style.transform='scaleX('+Math.max(0,Math.min(1,fraction))+')';
        $(id).classList.toggle('critical',fraction<.24);
      }
      label('hThrust',thrust<1000?number(thrust)+' N':number(thrust/1000,1)+' kN');
      label('hStage',Math.min(stage,this.scene.rocket.stage_count)+' / '+this.scene.rocket.stage_count);
      if(attempt){
        label('hOutcome',finished?outcome:'');
        $('hOutcome').className=success?'good':'bad';
      }
      label('tankReadout',this.camera==='cutaway'&&f.tanks?'Tanks  '+f.tanks.map(pct).join(' · '):'');
      $('scrub').value=this.position;
      $('timeline').style.setProperty('--elapsed',100*this.progress()+'%');
      return warning;
    }
    record(whole=false){
      $('clipTools').open=false;
      if(this.rec.active)return this.rec.stop();
      if(!this.duration||!this.renderer)return;
      this.setFollow(false);
      if(whole||this.position>=this.duration)this.seek(0,true);
      else if(!this.playing)this.play(true);
      this.rec.begin((this.session?.id||'preview')+'-'+(this.episode.attempt||'plan'),whole);
    }
    async exportVideo(){
      const url=this.url,attempt=this.episode.attempt;
      await busy($('downloadAttempt'),'Rendering…',async()=>{
        const item=await SF.api(url+'/episodes/'+attempt+'/video',{});
        download(url+'/videos/'+encodeURIComponent(item.name),item.name);
        $('clipTools').open=false;
      });
    }
    tick(ms){
      requestAnimationFrame(time=>this.tick(time));
      const now=ms/1000;
      const delta=Math.max(0,now-(this.lastTime||now));this.lastTime=now;
      if(document.hidden)return;
      if(document.body.dataset.view==='params'){
        if(!this.renderer||!this.scene)return;
        if(now-(this.lastHangar||0)<1/35)return;
        this.lastHangar=now;
        try{this.renderer.render([{frame:this.scene.nominal_path[0],mode:'hangar'}],now);}
        catch(error){this.unavailable(error.message);}
        return;
      }
      if(!this.active||!this.episode)return;
      if(this.playing){
        // Wall-clock based seeking keeps 4× playback correct even when frames are dropped.
        this.position=Math.min(this.duration,this.position+Math.min(delta,1)*this.duration*this.speed/12);
      }
      const f=this.frameAt(this.episode,this.position);
      const finished=this.position>=this.duration;
      const pane={frame:f,episode:this.episode,mode:this.camera,preview:!this.session};
      let panes=[pane];
      if(this.layout==='parallel'&&this.framesByPane.length){
        panes=this.framesByPane.map(ep=>{
          if(!ep?.frames?.length)return null;
          return {frame:this.frameAt(ep,this.progress()*ep.frames.at(-1).t),mode:this.camera,episode:ep};
        });
      }
      if(this.renderer){
        try{
          this.renderer.render(panes,now);
          this.vision.capture(now,this.follow?'live':'replay',this.camera==='cockpit');
        }catch(error){this.unavailable(error.message);}
      }
      if(this.rec.active||now-(this.lastHud||0)>.055||finished!==this.wasFinished){
        this.lastHud=now;this.wasFinished=finished;
        const warning=this.hud(f,finished);
        this.rec.composite(panes,warning,this.vision);
        this.audio.update(f,this.playing,finished&&!!this.episode.attempt,this.episode.success);
      }
      if(finished&&this.playing){
        if(this.rec.whole)this.rec.stop();
        if(this.pending&&this.follow)this.openEpisode(this.pending,true);
        else if(this.loop)this.position=0;
        else this.play(false);
      }
    }
    bind(){
      const quality=pref('quality','auto');
      $('quality').value=['low','balanced','high'].includes(quality)?quality:'auto';
      $('quality').onchange=()=>{
        save('quality',$('quality').value);this.renderer?.setQuality($('quality').value);
      };
      for(const [i,btn] of cameras.entries()){
        const id=btn.dataset.cam;
        btn.title=btn.textContent+' ('+(i+1)+')';btn.onclick=()=>this.setCamera(id);
        for(const name of ['cameraSmall','cameraDefault'])$(name).add(new Option(btn.textContent,id));
      }
      $('cameraSmall').onchange=()=>this.setCamera($('cameraSmall').value);
      $('playBtn').onclick=()=>this.playPause();
      $('prevFrame').onclick=()=>this.step(-1);$('nextFrame').onclick=()=>this.step(1);
      $('speed').onchange=()=>this.speed=Number($('speed').value);
      $('loopBtn').onclick=()=>{this.loop=!this.loop;pressed($('loopBtn'),this.loop);};
      $('scrub').oninput=e=>this.seek(Number(e.target.value));
      $('replayBestBtn').onclick=()=>this.choose(this.session.best?.attempt);
      $('recordBtn').onclick=()=>this.record();$('recordReplay').onclick=()=>this.record(true);
      $('downloadAttempt').onclick=()=>this.exportVideo();
      $('followBtn').onclick=()=>{
        if(this.follow)this.setFollow(false);
        else if(this.session.episodes.length)this.choose(this.session.episodes.length,true);
        else this.setFollow(true);
      };
      all('#layouts button').forEach(node=>node.onclick=()=>this.setLayout(node.dataset.layout));
      const full=$('player');
      const fullscreenState=()=>{
        const on=!!document.fullscreenElement||full.classList.contains('maximized');
        pressed($('fullBtn'),on);icon(on?'collapse':'expand',$('fullBtn').firstElementChild);
      };
      $('fullBtn').onclick=async()=>{
        if(document.fullscreenElement)await document.exitFullscreen();
        else if(full.classList.contains('maximized'))full.classList.remove('maximized');
        else{
          try{await full.requestFullscreen();}catch{full.classList.add('maximized');}
        }
        fullscreenState();
      };
      document.addEventListener('fullscreenchange',fullscreenState);
      document.addEventListener('visibilitychange',()=>{this.lastTime=performance.now()/1000;});
      document.addEventListener('click',e=>{if(!e.target.closest('#clipTools'))$('clipTools').open=false;});
      document.addEventListener('keydown',e=>{
        if(!this.active||e.repeat||e.altKey||e.metaKey||e.ctrlKey||document.querySelector('dialog[open]'))return;
        if(e.target.closest('select,input,textarea,[contenteditable]'))return;
        const key=e.key.toLowerCase();
        if(key==='escape'){
          if(full.classList.contains('maximized')){full.classList.remove('maximized');fullscreenState();}
          else if(this.layout==='feed')this.setLayout('single');
          return;
        }
        if(key===' '){
          if(e.target.closest('button,summary')&&e.target.matches(':focus-visible'))return;
          this.playPause();
        }else if(key==='v')$('visionBtn').click();
        else if(key==='r')this.seek(0,true);
        else if(/^[1-6]$/.test(key))this.setCamera(cameras[Number(key)-1].dataset.cam);
        else return;
        e.preventDefault();
      });
      $('gl').addEventListener('webglcontextlost',e=>{
        e.preventDefault();this.unavailable('Graphics context lost. Flight results remain available.');
      });
    }
  }
  SF.FlightDeck=FlightDeck;
})();
