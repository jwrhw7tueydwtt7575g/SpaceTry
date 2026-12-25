/* The review form owns a working copy. Only a server-validated preview can
   become a run. Swapping designs and paint never edits the propulsion class. */
(() => {
  'use strict';
  const { $,all,el,button,label,pressed,titleCase,pref,api,busy }=SF;
  const hazards={engine_failure:'Engine failure',solar_storm:'Solar storm',fuel_leak:'Fuel leak',
    sensor_failure:'Sensor failure',wind:'Wind',debris:'Debris'};
  const kinds={orbit:'launch',orbit_insertion:'transfer',landing:'landing',docking:'docking'};
  const countFor={light:1,medium:2,heavy:3};
  const fields={arrival:'arrival_profile',ecc:'target_eccentricity',engineProfile:'engine_profile',goal:'goal_type',rocketType:'rocket_type',fuel:'fuel_pct',payload:'payload_kg',limit:'time_limit_s',
    episodes:'episodes',difficulty:'difficulty',seed:'seed',theme:'skybox_theme',cameraDefault:'camera_default'};
  const colors=all('[data-livery]');
  const destination=()=>['mars','moon'].includes($('body').value)?$('body').value:
    ({docking:'station',landing:'landing'}[$('goal').value]||'orbit');
  const form=$('settings');
  let base,design,plan;
  const selected=()=>({
    ...design,...Object.fromEntries(colors.map(control=>[control.id,control.value]))
  });
  const num=id=>$(id).valueAsNumber;

  function paintCraft(){
    const count=countFor[$('rocketType').value];
    label('vehicleClass',titleCase($('rocketType').value)+' · '+count+' stage'+(count===1?'':'s'));
    label('craftName',design.name);label('craftTagline',design.tagline);
    SF.player.renderer?.setCraft(selected(),count);
  }
  function choose(id,livery={}){
    design=SF.avatars.find(item=>item.id===id)||SF.avatars[0];
    all('.choice').forEach(card=>pressed(card,card.dataset.avatar===design.id));
    colors.forEach(input=>input.value=livery[input.id]||design[input.id]);
    paintCraft();
  }
  function picker(){
    const cards=SF.avatars.map(avatar=>{
      const card=button(avatar.name,()=>choose(avatar.id),'choice');
      card.title=avatar.tagline;card.dataset.avatar=avatar.id;
      card.setAttribute('aria-label',avatar.name+', '+avatar.tagline);
      const art=SFCraft.thumbnail(avatar);
      art.setAttribute('aria-hidden','true');card.prepend(art);
      return card;
    });
    $('picker').replaceChildren(...cards);
  }
  function updateGoal(defaults=false){
    const goal=$('goal').value;
    if(goal==='orbit')$('body').value='earth';
    $('arrivalSetting').hidden=goal!=='orbit_insertion'||$('body').value==='earth';
    $('pressureSetting').hidden=goal==='docking';
    $('eccSetting').hidden=['landing','docking'].includes(goal);
    $('body').disabled=goal==='orbit';
    $('altitudeSetting').hidden=goal==='landing';
    $('precisionSetting').hidden=goal!=='landing';
    $('altitude').disabled=goal==='landing';
    $('precision').disabled=goal!=='landing';
    if(defaults){
      const body=$('body').value;
      $('altitude').value={earth:200,moon:100,mars:150}[body];
      $('precision').value=body==='moon'?1200:1500;
      $('limit').value={orbit:500,orbit_insertion:body==='mars'?300:240,
        landing:{earth:130,moon:120,mars:140}[body],docking:180}[goal];
    }
    updateHazards();
  }

  function editor(field,row){
    const [title,key,values]=field,wrap=el('label','',title);
    let input;
    if(Array.isArray(values)){
      input=el('input');input.type='number';input.required=true;
      [input.min,input.max,input.step]=values;
    }else{
      input=el('select');
      for(const [val,text] of Object.entries(values))input.add(new Option(text,val));
    }
    input.dataset.field=key;input.value=row[key];wrap.append(input);
    return wrap;
  }
  function addRow(kind,record){
    const asteroids=kind==='asteroidRows';
    const columns=asteroids?
      [['Count','count',[1,60,1]],['Size','size',{small:'Small',medium:'Medium',large:'Large'}],
       ['Speed (m/s)','speed_mps',[10,1000,'any']]]:
      [['Hazard','type',hazards],['Start (s)','start_s',[0,1199,'any']],['End (s)','end_s',[1,1200,'any']]];
    const row=el('div','editor-row');
    const del=button('',()=>{row.remove();updateHazards();},'icon-btn','trash');
    del.setAttribute('aria-label',asteroids?'Remove asteroid field':'Remove timed hazard');
    row.append(...columns.map(field=>editor(field,record)),del);
    $(kind).append(row);
  }
  const rows=kind=>all('.editor-row',$(kind)).map(row=>
    Object.fromEntries(all('[data-field]',row).map(i=>[i.dataset.field,i.type==='number'?i.valueAsNumber:i.value])));
  function updateHazards(){
    const limit=Number($('limit').value)||1200;
    const custom=new Set(rows('windowRows').map(event=>event.type));
    for(const key of Object.keys(hazards)){
      const toggle=$('hz-'+key);
      toggle.disabled=custom.has(key);
      if(toggle.disabled)toggle.checked=true;
    }
    for(const row of all('.editor-row',$('windowRows'))){
      const [start,end]=all('input',row);
      start.max=limit-1;end.max=limit;end.min=Number(start.value)+1;
    }
    $('engineSetting').hidden=!$('hz-engine_failure').checked||custom.has('engine_failure');
    $('engineTime').disabled=$('engineSetting').hidden;$('engineTime').max=limit-1;
    $('stormSetting').hidden=!$('hz-solar_storm').checked||custom.has('solar_storm');
    const fields=$('asteroidRows').childElementCount;
    const n=all('input:checked',$('hazardToggles')).length;
    label('hazardCount',[fields?(fields+' field'+(fields===1?'':'s')):'',n?n+' active':''].filter(Boolean).join(' · ')||'None');
    $('addField').disabled=fields>=8;
    $('addWindow').disabled=$('windowRows').childElementCount>=32;
  }
  function collect(){
    const spec=structuredClone(base);
    for(const [id,key] of Object.entries(fields))spec[key]=$(id).type==='number'?num(id):$(id).value;
    spec.mission_type=kinds[spec.goal_type];spec.target=destination();
    spec.target_altitude_km=$('altitude').disabled?null:num('altitude')||null;
    spec.landing_precision_m=$('precision').disabled?null:num('precision')||null;
    spec.sound_enabled=$('soundDefault').checked;
    spec.avatar=design.id;
    spec.solar_pressure=$('pressure').value==='on';
    spec.rocket_livery=Object.fromEntries(colors.filter(c=>c.value!==design[c.id]).map(c=>[c.id,c.value]));
    spec.hazards.asteroids=rows('asteroidRows');
    for(const key of Object.keys(hazards))spec.hazards[key]=$('hz-'+key).checked;
    spec.hazards.engine_failure_time_s=spec.hazards.engine_failure?num('engineTime')||0:null;
    spec.hazards.solar_storm_timing=$('stormTiming').value;
    spec.hazard_timeline=rows('windowRows');
    for(const [k,meta] of Object.entries(spec.provenance||{})){
      if(JSON.stringify(meta.value)!==JSON.stringify(spec[k]))meta.source='User';
      if(SF.science.locks.has(k))meta.source='User-locked';
      meta.value=spec[k];
    }
    return spec;
  }
  async function load(parsed){
    base=parsed.params;
    SF.product?.select(parsed);
    SF.science.locks.clear();
    for(const [key,v] of Object.entries(base.provenance||{}))if(v.source==='User-locked')SF.science.locks.add(key);
    const [,scene]=await Promise.all([SF.catalog(),api('/api/preview',{spec:base})]);
    plan=scene;
    $('settings').reset();
    label('originalPrompt',base.prompt);
    label('parserTag',parsed.provider==='offline-fallback'?'Offline parser':parsed.provider?.startsWith('commandcode')?'CommandCode':'Mission preset');
    $('assumptions').replaceChildren(...base.assumptions.map(s=>el('li','',s)));
    $('assumptionsBox').hidden=!base.assumptions.length;
    for(const [id,key] of Object.entries(fields))$(id).value=base[key];
    $('body').value=scene.body.key;
    $('pressure').value=base.solar_pressure?'on':'off';
    $('altitude').value=scene.goal.target_altitude_m/1000||200;
    $('precision').value=scene.goal.pad_radius_m;
    $('soundDefault').checked=base.sound_enabled||pref('audio')==='true';
    if(base.camera_default==='chase')$('cameraDefault').value=pref('camera','chase');
    const hz=base.hazards;
    for(const key of Object.keys(hazards))$('hz-'+key).checked=hz[key];
    $('engineTime').value=hz.engine_failure_time_s??Math.min(60,base.time_limit_s-1);
    $('stormTiming').value=hz.solar_storm_timing;
    $('asteroidRows').replaceChildren();$('windowRows').replaceChildren();
    for(const field of hz.asteroids)if(field.count)addRow('asteroidRows',field);
    for(const window of base.hazard_timeline)addRow('windowRows',window);
    $('hazardsPanel').open=hz.asteroids.length>0||Object.keys(hazards).some(key=>hz[key]);
    picker();updateGoal();SF.show('params');
    SF.player.hangar(plan);
    choose(base.avatar,base.rocket_livery);
    SF.science.review(scene,collect,fields);
  }
  function bind(){
    const buttons=all('.destination');
    const use=description=>{
      $('promptError').hidden=true;$('promptInput').value=description;
      $('promptInput').focus({preventScroll:true});
      $('promptInput').scrollIntoView({block:'nearest'});
    };
    buttons.forEach(btn=>btn.onclick=()=>use(btn.dataset.example));
    $('surpriseBtn').onclick=()=>{
      const examples=[...buttons.map(b=>b.dataset.example),
        'Fly a stealth cruiser into orbit at 300 km. A solar storm starts at 180 seconds. Train for 48 flights.',
        'Land a retro capsule on Earth with wind and a sensor failure at 65 seconds. Try 36 approaches.',
        'Dock a racing rocket with a station above Mars. Try 24 times and use a nebula sky.'];
      const candidates=examples.filter(d=>d!==$('promptInput').value);
      use(candidates[Math.floor(Math.random()*candidates.length)]);
    };
    $('promptForm').onsubmit=async event=>{
      event.preventDefault();
      const prompt=$('promptInput').value.trim();
      $('promptError').hidden=!!prompt;
      if(!prompt){
        label('promptError','Describe a flight or choose a quick start below.');
        $('promptInput').focus();return;
      }
      if(/\b(?:apophis|99942)\b/i.test(prompt)){await SF.openEncounter();return;}
      await busy($('parseBtn'),'Building mission',async()=>{
        $('promptInput').readOnly=true;
        for(const node of [...buttons,$('surpriseBtn')])node.disabled=true;
        const controller=new AbortController();
        const local=$('useLocal');
        $('surpriseBtn').hidden=true;local.hidden=false;
        local.onclick=()=>controller.abort();
        try{
          const inputs={prompt,offline:$('localOnly').checked,...SF.science.previous};
          const parsed=await api('/api/parse',inputs,{signal:controller.signal}).catch(error=>{
            if(controller.signal.aborted)return api('/api/parse',{...inputs,offline:true});
            throw error;
          });
          local.hidden=true;await load(parsed);
        }
        catch(error){label('promptError',error.message);$('promptError').hidden=false;}
        finally{
          local.hidden=true;$('surpriseBtn').hidden=false;
          $('promptInput').readOnly=false;
          for(const node of [...buttons,$('surpriseBtn')])node.disabled=false;
        }
      });
    };
    $('promptInput').addEventListener('keydown',e=>{
      if((e.ctrlKey||e.metaKey)&&e.key==='Enter'){e.preventDefault();$('promptForm').requestSubmit();}
    });
    $('backToPrompt').onclick=()=>{SF.science.previous={previous:collect(),locked:[...SF.science.locks]};SF.show('prompt');};
    $('backEdit').onclick=()=>{
      SF.show('params');SF.player.hangar(plan);paintCraft();
    };
    for(const [key,text] of Object.entries(hazards)){
      const check=el('label','check',text),input=el('input');
      input.type='checkbox';input.id='hz-'+key;check.prepend(input);$('hazardToggles').append(check);
    }
    $('addField').onclick=()=>{addRow('asteroidRows',{count:8,size:'medium',speed_mps:120});updateHazards();};
    $('addWindow').onclick=()=>{
      const end=Math.min(75,Number($('limit').value)||15);
      addRow('windowRows',{type:'engine_failure',start_s:Math.max(0,end-15),end_s:end});updateHazards();
    };
    form.addEventListener('input',event=>{
      if(['body','goal'].includes(event.target.id))updateGoal(true);
      else if(event.target.id==='rocketType')paintCraft();
      else if(event.target.id==='theme'){
        const sky={...plan,spec:{...plan.spec,skybox_theme:$('theme').value}};
        SF.player.hangar(sky);paintCraft();
      }else updateHazards();
    });
    form.addEventListener('invalid',event=>{
      const fold=event.target.closest('details');if(fold)fold.open=true;
    },true);
    form.onsubmit=event=>{
      event.preventDefault();
      const button=event.submitter||$('previewBtn');
      busy(button,'Preparing 3D scene',async()=>{
        const preview=await api('/api/preview',{spec:collect()});
        plan=preview;
        SF.show('studio');SF.player.preview(preview);
      });
    };
    colors.forEach(color=>color.oninput=paintCraft);
    $('resetPaint').onclick=()=>choose(design.id);
  }
  SF.review={bind,load,collect};
})();
