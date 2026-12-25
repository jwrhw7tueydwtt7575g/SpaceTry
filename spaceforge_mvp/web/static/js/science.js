(() => {
  'use strict';
  const {$,el,number,button,api}=SF;
  const locks=new Set();
  const value=v=>typeof v==='object'?JSON.stringify(v):String(v);
  const rounded=v=>Number(v.toPrecision(6)).toString();
  function show(target,data,plan=false){
    const {feasibility:f,verification:v}=data;
    target.replaceChildren();target.hidden=!v;
    if(!v)return;
    if(plan)for(const id of ['startBtn','startMobile'])$(id).lastChild.textContent=f.warnings.length?'Try anyway':'Start training';
    const head=el('div','section-head');
    head.append(el('h3','',f.warnings.length?'Flight risks':'Flight check'),el('span','tag',v.passed?'Model checks passed':'Model checks failed'));
    const metrics=el('div','checks');
    for(const [key,x] of [['Available Δv',number(f.available_mps,1)+' m/s'],['Estimated need',number(f.required_mps,1)+' m/s'],['Thrust / weight',number(f.twr,2)],['Reference flight',number(f.reference_s,1)+' s']]){
      const node=el('div');node.append(el('small','',key),el('strong','',x));metrics.append(node);
    }
    target.append(head,metrics,el('p','small',f.outcome+' · '+number(f.time_remaining_s,1)+' s remaining'));
    target.append(el('p','small',data.notice||'Decision support only. Not flight certification.'));
    const scan=data.screening;
    if(scan?.generated){
      const tray=el('details','flight-science screening');
      const nearest=scan.closest[0];
      tray.append(el('summary','', 'Reference encounters · '+scan.impacts+' impacts'),
        el('p','small',scan.screened+' of '+scan.generated+' objects screened. '+scan.boundary),
        el('p','small',scan.method));
      if(nearest)target.append(el('p',scan.impacts?'risk':'small','Minimum reference clearance '+number(nearest.clearance_m,2)+' m at '+number(nearest.tca_s,2)+' s'));
      for(const row of scan.closest){
        tray.append(el('p',row.impact?'risk':'small',row.kind+' '+row.object_id+' · '+number(row.tca_s,2)+' s · '+number(row.clearance_m,2)+' m clearance · '+(row.relative_speed_mps===null?'unknown speed':number(row.relative_speed_mps,1)+' m/s relative')));
      }
      target.append(tray);
    }
    for(const warning of f.warnings)target.append(el('p','risk',warning));
    const detail=el('details','flight-science');
    detail.append(el('summary','','Show the physics'),el('p','small',f.method),
      el('p','small','Scheduled exposure on reference flight · '+(f.exposure.join(', ')||'None')+'. Hazards follow assumed distributions.'),
      el('p','small','Planar flight · '+v.model_version+' · seed '+v.seed+' · max relative drift '+v.max_drift.toExponential(2)),
      el('p','small','Specification SHA-256 · '+v.spec_hash));
    if(f.atmosphere_clearance_m!==null)detail.append(el('p','small','Above atmosphere boundary · '+number(f.atmosphere_clearance_m/1000,1)+' km'));
    if(data.model_hash)detail.append(el('p','small','Policy SHA-256 · '+data.model_hash));
    if(data.vision?.sha256)detail.append(el('p','small','Detector SHA-256 · '+data.vision.sha256));
    detail.append(el('b','','Computed / reference ± tolerance'));
    for(const c of v.checks){
      const row=el('div','check-line');
      row.append(el('span','',c.label),el('span',c.passed?'good':'bad',rounded(c.actual)+' / '+c.reference+' ± '+c.tolerance+' '+c.unit));
      detail.append(row);
    }
    if(data.provenance){
      const list=el('details');list.append(el('summary','','Parameter sources'));
      for(const [key,m] of Object.entries(data.provenance))list.append(el('p','small',key+' · '+value(m.value)+' · '+m.unit+' · '+m.source));
      detail.append(list);
    }
    target.append(detail);
  }
  let timer,seq=0;
  function review(scene,collect,fields){
    ++seq;clearTimeout(timer);
    const controls={...fields,altitude:'target_altitude_km',precision:'landing_precision_m',soundDefault:'sound_enabled'};
    const sources=$('sources');
    function render(plan){
      show($('preflight'),plan);
      sources.replaceChildren();
      for(const [key,meta] of Object.entries(plan.spec.provenance)){
        const id=Object.keys(controls).find(k=>controls[k]===key);
        const block=el('div','source-row');
        const title=el('div');
        title.append(el('b','',key.replaceAll('_',' ')),el('p','small',meta.source+' · '+meta.unit+' · '+(Array.isArray(meta.range)?meta.range.join(' / '):meta.range)),
          el('p','small','Reference · '+value(meta.reference)+' · '+meta.basis));
        block.append(title);
        if(id){
          const input=$(id);
          input.title=meta.source+' · '+meta.basis+' · '+value(meta.range);
          const lock=button(locks.has(key)?'Unlock':'Lock',()=>{
            if(locks.has(key))locks.delete(key);else locks.add(key);
            lock.textContent=locks.has(key)?'Unlock':'Lock';SF.pressed(lock,locks.has(key));
            meta.source=locks.has(key)?'User-locked':'User';
            title.querySelector('p').textContent=meta.source+' · '+meta.unit+' · '+value(meta.range);
          },'compact');
          SF.pressed(lock,locks.has(key));
          block.append(lock,button('Reset',()=>{
            locks.delete(key);
            if(input.type==='checkbox')input.checked=meta.reference;else input.value=meta.reference;
            input.dispatchEvent(new Event('input',{bubbles:true}));
          },'compact'));
        }
        sources.append(block);
      }
    }
    render(scene);
    const update=()=>{
      const id=++seq;
      clearTimeout(timer);
      const invalid=Array.from($('settings').elements).find(x=>x.willValidate&&!x.validity.valid);
      if(invalid){$('preflight').textContent=invalid.validationMessage;return;}
      $('preflight').textContent='Calculating reference flight…';
      timer=setTimeout(async()=>{
        try{
          const plan=await api('/api/preview',{spec:collect()});
          if(seq===id)render(plan);
        }catch(e){if(seq===id)$('preflight').textContent=e.message;}
      },480);
    };
    $('settings').oninput=e=>{if(!sources.contains(e.target))update();};
    $('hazardsPanel').onclick=e=>{if(e.target.closest('button'))queueMicrotask(update);};
  }
  SF.science={show,review,locks,previous:{}};
})();
