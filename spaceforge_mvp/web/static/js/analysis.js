/* Analysis never mutates the training session. All evidence is server-computed. */
(() => {
  'use strict';
  const { $,el,api,number }=SF;
  const dialog=$('analysis'), form=$('aSetup'), fields=form.elements;
  const tabs=[...$('aNav').querySelectorAll('button')];
  const root='/api/analysis/', status=s=>$('aStatus').textContent=s;
  let key,report,source='',busy=false,track=false;
  function pane(id){
    for(const tab of tabs){
      const active=tab.dataset.pane===id;
      tab.setAttribute('aria-pressed',String(active));$(tab.dataset.pane).hidden=!active;
    }
    dialog.scrollTop=0;
    if(id==='aResults')draw();
    if(id==='aResearch')loadTools();
  }
  for(const tab of tabs)tab.onclick=()=>pane(tab.dataset.pane);
  const tool=$('researchTool'), inputs=$('researchInputs'), output=$('researchOutput');
  const runTool=$('researchRun'), toolStatus=$('researchStatus');
  let catalog, pending=false, revision=0;
  function resetTool(){
    revision++;
    output.textContent='';
    toolStatus.textContent='Edit the example values, then calculate.';
  }
  function selectTool(){
    resetTool();
    const entry=catalog[tool.value];
    $('researchBoundary').textContent=entry.boundary;
    inputs.replaceChildren();
    for(const [name,value] of Object.entries(entry.example)){
      const labels={r_rel_m:'Relative position (m)',v_rel_mps:'Relative velocity (m/s)',cov_combined_m2:'Combined covariance (m²)',hbr_m:'Hard-body radius (m)',r_ecef_m:'Earth-fixed position (m)',n:'Draws',cov:'Covariance',xp_arcsec:'Polar x (arcsec)',yp_arcsec:'Polar y (arcsec)',dut1_s:'UT1 minus UTC (s)',dof_per_sample:'Degrees of freedom',epoch:'Epoch (UTC)',alpha:'Significance level'};
      const label=el('label','',labels[name]||name[0].toUpperCase()+name.slice(1).replaceAll('_',' '));
      const field=document.createElement(name==='model'?'select':'input');
      if(name==='model'){
        field.add(new Option('Legacy · no nutation','legacy'));
        field.add(new Option('IAU 2006/2000A · requires ERFA','iau2006'));
      }else if(typeof value==='number'){
        field.type='number';field.step='any';
      }
      if(Array.isArray(value))label.className='researchVector';
      field.required=true;field.name=name;
      field.value=typeof value==='string'?value:JSON.stringify(value);
      label.append(field);inputs.append(label);
    }
  }
  async function loadTools(){
    if(catalog||pending)return;
    pending=true;toolStatus.textContent='Loading engineering tools…';
    try{
      catalog=await api(root+'research');
      for(const [key,entry] of Object.entries(catalog))tool.add(new Option(entry.title,key));
      selectTool();runTool.disabled=false;
    }catch(err){toolStatus.textContent=err.message;}
    finally{pending=false;}
  }
  tool.onchange=selectTool;
  inputs.oninput=resetTool;
  $('aResearch').onsubmit=async e=>{
    e.preventDefault();
    if(runTool.disabled)return;
    const stamp=revision, data={};
    runTool.disabled=true;output.textContent='';toolStatus.textContent='Calculating…';
    try{
      for(const field of inputs.querySelectorAll('input,select')){
        const value=catalog[tool.value].example[field.name];
        data[field.name]=typeof value==='string'?field.value:JSON.parse(field.value);
      }
      const response=await api(root+'research/'+tool.value,data);
      if(stamp!==revision)return;
      output.textContent=JSON.stringify(response.result,null,2);
      toolStatus.textContent='Calculation complete. '+response.notice;
    }catch(err){
      if(stamp===revision)toolStatus.textContent=err instanceof SyntaxError?'Use JSON arrays for vectors and matrices.':err.message;
    }finally{runTool.disabled=false;}
  };
  $('aClose').onclick=()=>dialog.close();
  const fmt=n=>Number(n.toPrecision(6)).toString();
  function checks(data){
    const {PASS,FAIL,SKIPPED}=data.counts;
    $('aTotals').textContent=PASS+' passed · '+FAIL+' failed · '+SKIPPED+' skipped';
    $('aVersion').textContent=data.identity.model+' · '+new Date(data.generated).toLocaleString()+' · '+data.version_hash;
    $('aSources').replaceChildren();
    for(const [name,url] of Object.entries(data.sources)){
      const node=el(url.startsWith('https://')?'a':'p','',name+' · '+url);
      if(node.tagName==='A'){node.href=url;node.rel='noreferrer';node.target='_blank';}
      $('aSources').append(node);
    }
    $('aTable').replaceChildren(...data.checks.map(r=>{
      const row=el('div','atest '+r.status);
      row.append(el('b','',r.status),r.name,el('small','',r.reason||
        fmt(r.measured)+' '+r.unit+' · reference '+fmt(r.reference)+' · Δ '+fmt(r.delta)+' · tolerance '+fmt(r.tolerance)+' · '+r.source));
      return row;
    }));
    if($('aGaps')){
      $('aGaps').replaceChildren(...(data.open_gaps||[]).map(g=>el('p','',g.status+' · '+g.name+' · '+(g.reason||''))));
    }
    if($('aCapabilities')&&data.capabilities){
      $('aCapabilities').replaceChildren(...data.capabilities.items.map(item=>{
        const row=el('div','atest '+(item.support==='implemented'?'PASS':'SKIPPED'));
        row.append(el('b','',item.verification),item.area+' · '+item.id,
          el('small','',item.scope+' · Limitation: '+item.limitation+' · Evidence: '+item.evidence.join('; ')));
        return row;
      }));
    }
  }
  function controls(){
    const value=fields.mission.value,earth=['leo','meo','geo'].includes(value);
    if(earth)fields.body.value='earth';
    fields.body.disabled=earth;

    fields.altitude_km.disabled=earth;
    fields.inclination.disabled=['geo','launch','descent'].includes(value);
    fields.tolerance.disabled=fields.solver.value==='rk4';
    fields.eccentricity.disabled=!['orbit','leo','meo'].includes(value);
  }
  form.onchange=e=>{
    if(e.target===fields.mission){
      const m=fields.mission.value;
      fields.preset.value=({launch:'launcher',descent:'lander'})[m]||'orbiter';
      fields.duration.value=({launch:300,descent:160,dock:120,sil:60,geo:86164})[m]||600;
      fields.altitude_km.value=m==='descent'?1:400;
    }
    controls();
  };
  $('analysisBtn').onclick=async()=>{
    dialog.showModal();pane(busy||!report?'aSetup':'aResults');
    api(root+'validation').then(checks).catch(err=>$('aTotals').textContent=err.message);
    if(busy)return;
    const view=document.body.dataset.view;
    const spec=view==='params'?SF.review.collect():SF.player.session?.spec||SF.player.scene?.spec;
    if(view==='prompt'||!spec||!spec.goal_type)return;
    $('aRun').disabled=true;
    try{
      const scene=await api('/api/preview',{spec});
      if(scene.verification.spec_hash===source)return;
      source=scene.verification.spec_hash;
      const s=scene.spec;
      fields.mission.value=({orbit:'launch',docking:'dock',landing:'descent',orbit_insertion:'insertion'})[s.goal_type]||'orbit';
      fields.preset.value=({orbit:'launcher',landing:'lander'})[s.goal_type]||'orbiter';
      fields.body.value=['moon','mars'].includes(s.target)?s.target:'earth';
      fields.altitude_km.value=s.goal_type==='landing'?1:scene.goal.target_altitude_m/1000||400;
      fields.duration.value=s.time_limit_s||300;fields.seed.value=s.seed;
      fields.srp.checked=!!s.solar_pressure;
      $('aOrigin').textContent='From Studio · goal, body, seed, duration and sunlight pressure copied. Descent starts at 1 km. Review the generic vehicle and force settings. Fuel, payload, pilot, upgrades and obstacle fields are excluded. Source SHA-256 · '+source;
      controls();pane('aSetup');
    }catch(err){status(err.message);}finally{$('aRun').disabled=false;}
  };
  function config(){
    const c={studio_hash:source,dispersions:{}};
    for(const f of form.elements){
      if(!f.name||f.disabled)continue;
      const n=f.name,v=f.type==='checkbox'?f.checked:f.type==='number'||n==='degree'||n==='version'?Number(f.value):f.value;
      if(['dry','speed_mps'].includes(n)){if(v)c.dispersions[n]=n==='dry'?v/100:v;}
      else if(n==='vehicle')c.vehicle=JSON.parse(v);
      else c[n]=n.endsWith('_fault')?v/100:v;
    }
    if(c.samples&&!Object.keys(c.dispersions).length&&!c.sensor_fault&&!c.actuator_fault)throw Error('Choose a nonzero spread or fault probability for Monte Carlo.');
    return c;
  }
  $('aCancel').onclick=()=>api(root+'runs/'+key+'/cancel',{}).then(()=>status('Cancellation requested…')).catch(e=>status(e.message));
  form.onsubmit=async e=>{
    e.preventDefault();
    if(busy)return;
    busy=true;$('aRun').disabled=true;status('Submitting analysis…');dialog.scrollTop=0;
    try{
      const input=config();
      key=(await api(root+'runs',input)).id;
      const url=root+'runs/'+key;
      $('aProgress').hidden=$('aCancel').hidden=false;
      for(;;){
        const s=await api(url);
        status('Analysis '+s.status+' · '+s.progress+'%');$('aProgress').value=s.progress;
        if(s.status==='cancelled')return;
        if(s.status==='error')throw Error(s.detail);
        if(s.status==='complete')break;
        await new Promise(resolve=>setTimeout(resolve,400));
      }
      report=await api(url+'/report');
      render(url);tabs[1].disabled=false;pane('aResults');
      status(report.notice);
    }catch(err){status(err.message);dialog.scrollTop=0;}
    finally{busy=false;$('aRun').disabled=false;$('aProgress').hidden=$('aCancel').hidden=true;}
  };
  function render(url){
    const d=report,s=d.summary,mc=d.monte_carlo;
    checks(d.validation);
    $('aOutcome').textContent=s.success?'Within modeled limits':s.violations.join(' · ');
    $('aMetrics').replaceChildren(...[
      ['Final altitude',number(s.final_altitude_m/1000,2)+' km'],['Propellant used',number(s.fuel_used_kg,3)+' kg'],
      ['Minimum charge',number(s.min_battery_wh,1)+' Wh'],['Temperature',s.temperature_k.map(v=>number(v,1)).join('–')+' K'],
      ['Elapsed time',number(s.elapsed_s,2)+' s'],['Steps / rejected',d.stats.accepted+' / '+d.stats.rejected]
    ].map(([k,v])=>{const n=el('div');n.append(el('small','',k),el('strong','',v));return n;}));
    const dist=$('aDistribution');dist.replaceChildren();
    if(mc){
      const pct=n=>number(n*100,1)+'%',env=mc.altitude_envelope;
      dist.append(el('h3','','Monte Carlo · '+mc.succeeded+' / '+mc.n+' within limits'),el('p','',pct(mc.probability)+(mc.wilson95?' · 95% Wilson interval '+mc.wilson95.map(pct).join(' – '):' · Stratified sample, no binomial interval')),
        el('p','','Altitude P05 / median / P95 at '+number(env.time_s.at(-1),2)+' s · '+[env.p05,env.p50,env.p95].map(x=>number(x.at(-1)/1000,3)).join(' / ')+' km'));
      for(const [k,v] of Object.entries(mc.failure_modes))dist.append(el('p','',k+' · '+v+' trials'));
    }
    for(const [k,v] of Object.entries(d.sensitivity))dist.append(el('p','',k+' · normalized altitude sensitivity '+fmt(v.normalized)));
    $('aEvents').replaceChildren(...(d.events.length?d.events.map(e=>el('p','',number(e.t,3)+' s · '+e.name)): [el('p','','No crossings detected.')]));
    $('aEvidence').replaceChildren(...[...d.assumptions,'Spec SHA-256 · '+d.spec_sha256,'Code SHA-256 · '+d.identity.code_sha256,'Result SHA-256 · '+d.result_sha256,'Save the configuration as config.json, then run '+d.reproduce].map(t=>el('p','',t)));
    $('aCopy').onclick=async()=>{try{await navigator.clipboard.writeText(d.reproduce);status('Command copied.');}catch{status(d.reproduce);}};
    const links={'JSON':'report','HTML':'report?format=html','Certificate':'certificate','CSV':'export?format=csv','Configuration':'export?format=config'};
    if(d.oem)links.OEM='export?format=oem';
    if(d.pdf)links.PDF='report?format=pdf';
    $('aFiles').replaceChildren(...Object.entries(links).map(([k,v])=>{const link=el('a','',k);link.href=url+'/'+v;link.download='';return link;}));
  }
  $('aScenario').onclick=()=>{
    if(!report)return;
    const record={kind:'analysis',key:'analysis-'+report.spec_sha256.slice(0,16),
      title:report.config.body+' · '+report.config.mission,config:report.config,
      description:'Source analysis SHA-256 '+report.spec_sha256,
      assumptions:report.assumptions.join(' '),
      limitations:'Decision support only. Not flight certification. Independent campaign rerun required.',
      expected_evidence:'Campaign metrics and manifest with model identity'};
    const url=URL.createObjectURL(new Blob([JSON.stringify([record],null,2)],{type:'application/json'}));
    const link=el('a');link.href=url;link.download=record.key+'.json';link.click();
    setTimeout(()=>URL.revokeObjectURL(url),1000);
  };
  function draw(){
    const canvas=$('aOrbit'),w=canvas.clientWidth,h=canvas.clientHeight;
    if(!report||!w)return;
    const ctx=canvas.getContext('2d'),ratio=Math.min(2,devicePixelRatio);
    canvas.width=w*ratio;canvas.height=h*ratio;ctx.scale(ratio,ratio);
    const rows=report.history,R=report.body.radius,scale=.41*Math.min(w,h)/Math.max(R,...rows.map(p=>Math.hypot(...p.r)));
    const a=Number($('aAngle').value)*Math.PI/180;
    const project=p=>{
      if(track)return [w*(p.longitude+180)/360,h*(90-p.latitude)/180,1];
      const [x,y,z]=p.r,u=x*Math.cos(a)-y*Math.sin(a),v=x*Math.sin(a)+y*Math.cos(a);
      return [w/2+u*scale,h/2-(z*.83+v*.558)*scale,v*.83-z*.558];
    };
    const points=rows.map(project);
    ctx.strokeStyle='#1e3045';ctx.lineWidth=1;
    for(let j=1;j<12;j++){ctx.beginPath();ctx.moveTo(w*j/12,0);ctx.lineTo(w*j/12,h);ctx.stroke();}
    for(let j=1;j<6;j++){ctx.beginPath();ctx.moveTo(0,h*j/6);ctx.lineTo(w,h*j/6);ctx.stroke();}
    if(!track){
      const rad=R*scale;
      const gradient=ctx.createRadialGradient(w/2-rad*.4,h/2-rad*.5,0,w/2,h/2,rad);
      gradient.addColorStop(0,'#326b81');gradient.addColorStop(1,'#0e2035');
      ctx.fillStyle=gradient;ctx.beginPath();ctx.arc(w/2,h/2,rad,0,Math.PI*2);ctx.fill();
      ctx.strokeStyle='#5587a4';ctx.stroke();
    }
    ctx.lineWidth=2.4;
    points.forEach(([x,y,z],i)=>{
      if(!i||track&&Math.abs(x-points[i-1][0])>w/2)return;
      ctx.strokeStyle=!track&&z<0?'#47848f':'#66ebcf';
      ctx.beginPath();ctx.moveTo(...points[i-1].slice(0,2));ctx.lineTo(x,y);ctx.stroke();
    });
    for(const [p,color] of [[points[0],'white'],[points.at(-1),'#ff873e']]){
      ctx.fillStyle=color;ctx.beginPath();ctx.arc(p[0],p[1],4,0,Math.PI*2);ctx.fill();
    }
    ctx.fillStyle='#c8dbed';ctx.font='12px monospace';ctx.fillText(track?'180°W · 90°N':report.config.body.toUpperCase()+' / INERTIAL',14,20);
    if(track){ctx.fillText('0°',w/2+4,h/2-6);ctx.fillText('180°E · 90°S',w-108,h-10);}
    $('aLegend').textContent='Start · white / End · orange'+(track?' / 30° grid':' / Far side · muted');
  }
  $('aTrack').onclick=()=>{track=!track;$('aTrack').setAttribute('aria-pressed',String(track));$('aRotate').hidden=track;draw();};
  $('aAngle').oninput=draw;
  new ResizeObserver(draw).observe($('aOrbit'));
  controls();
})();
