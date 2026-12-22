/* One renderer shared by the hangar, preview and flight deck. Simulation
   coordinates are metres. The display compresses altitude for readability. */
(() => {
  'use strict';
  const T=THREE, V=T.Vector3, {clamp,degToRad,lerp}=T.MathUtils;
  const crash=new Set(['station_collision','crashed','crash_landing','engine_failure','asteroid_collision','debris_hit']);

  function disposeTree(object){
    const resources=new Set();
    object.traverse(o=>{
      if(o.geometry)resources.add(o.geometry);
      if(o.isInstancedMesh)resources.add(o);
      if(o.shadow)resources.add(o.shadow);
      for(const m of [o.material].flat()){
        if(!m||resources.has(m))continue;
        if(m.userData.grain)resources.add(m.userData.grain);
        resources.add(m);
        for(const texture of Object.values(m))if(texture?.isTexture)resources.add(texture);
      }
    });
    object.removeFromParent();
    resources.forEach(resource=>resource.dispose());
  }
  function orbitRing(parent){
    const points=[];
    for(let i=0;i<=560;i++){
      const a=i*Math.PI/280;
      points.push(new V(Math.sin(a),Math.cos(a),0));
    }
    const curve=new T.BufferGeometry().setFromPoints(points);
    const mat=new T.LineDashedMaterial({color:0x63f6ff,dashSize:.016,gapSize:.009,transparent:true,opacity:.92});
    const ring=new T.Line(curve,mat);
    ring.computeLineDistances();parent.add(ring);
    const glow=SFCraft.part(ring,new T.RingGeometry(.999,1.001,560),
      new T.MeshBasicMaterial({color:0x33e7ff,transparent:true,depthWrite:false,opacity:.17,side:T.DoubleSide,blending:T.AdditiveBlending}));
    glow.position.z=-.006;
    return ring;
  }

  // Binary search avoids a camera lag even at high playback speed. Discrete
  // values (flags, phase and stage) switch at the sample timestamp.
  function sample(frames,t){
    if(!frames?.length)return null;
    if(t<=frames[0].t)return frames[0];
    if(t>=frames.at(-1).t)return frames.at(-1);
    let lo=0,hi=frames.length-1;
    while(hi>lo+1){
      const i=(lo+hi)>>1;
      if(frames[i].t>t)hi=i;else lo=i;
    }
    const a=frames[lo],b=frames[hi],u=(t-a.t)/(b.t-a.t);
    const frame={...a,t};
    for(const key of ['alt','speed','fuel','throttle','thrust','vr','vt','range_m']){
      if(Number.isFinite(a[key])&&Number.isFinite(b[key]))frame[key]=lerp(a[key],b[key],u);
    }
    for(const key of ['pos','vel','tanks']){
      if(a[key]&&b[key])frame[key]=a[key].map((v,i)=>lerp(v,b[key][i],u));
    }
    frame.tilt=a.tilt+((b.tilt-a.tilt+540)%360-180)*u;
    return frame;
  }

  class SFScene3D {
    constructor(canvas,quality='auto'){
      this.canvas=canvas;
      const options={alpha:false,antialias:true,powerPreference:'high-performance',preserveDrawingBuffer:false};
      const context=canvas.getContext('webgl2',options);
      if(!context)throw new Error('WebGL 2 is unavailable. Check hardware acceleration or try another browser.');
      this.renderer=new T.WebGLRenderer({canvas,context,...options});
      this.renderer.toneMapping=T.ACESFilmicToneMapping;
      this.renderer.toneMappingExposure=1.12;
      this.renderer.outputColorSpace=T.SRGBColorSpace;
      this.renderer.shadowMap.type=T.PCFSoftShadowMap;
      this.renderer.autoClear=false;
      this.renderer.info.autoReset=false;
      this.renderer.setClearColor(0x040812);
      this.camera=new T.PerspectiveCamera(47,1,.045,550);
      const pmrem=new T.PMREMGenerator(this.renderer);
      const room=new T.RoomEnvironment();
      this.roomMap=pmrem.fromScene(room,.035);
      room.dispose();pmrem.dispose();
      this.eye=new V();this.aim=new V();this.mode='';
      this.resetOrbit();
      this.interactions();
      this.setQuality(quality);
    }

    setQuality(name){
      this.quality=name;
      this.autoRatio=Math.min(window.devicePixelRatio||1,1.18);
      this.measure={at:0,n:0};
      this.resize(true);
      this.pipeline();
    }
    pipeline(){
      if(this.pipelinePasses){
        this.pipelinePasses.forEach(p=>p.dispose());
        this.composer.dispose();
        this.composer=null;this.pipelinePasses=null;
      }
      if(this.quality!=='high'||!this.stage)return;
      this.composer=new T.EffectComposer(this.renderer);
      const render=new T.RenderPass(this.stage,this.camera);
      const bloom=new T.UnrealBloomPass(new T.Vector2(this.w,this.h),.25,.37,1.05);
      const output=new T.OutputPass();
      const fxaa=new T.ShaderPass(T.FXAAShader);
      this.fxaa=fxaa;
      this.pipelinePasses=[render,bloom,output,fxaa];
      this.pipelinePasses.forEach(p=>this.composer.addPass(p));
      this.resize(true);
    }
    resize(force=false,parallel=false){
      const {clientWidth:w,clientHeight:h}=this.canvas;
      if(!w||!h)return false;
      const limit={auto:this.autoRatio,low:.76,balanced:1.2,high:1.65}[this.quality]||1;
      const ratio=Math.min(window.devicePixelRatio||1,limit,parallel?1:1.65,Math.sqrt(3600000/(w*h)));
      if(!force&&this.w===w&&this.h===h&&this.ratio===ratio)return true;
      this.w=w;this.h=h;this.ratio=ratio;
      this.renderer.setPixelRatio(ratio);
      this.renderer.setSize(w,h,false);
      this.renderer.shadowMap.enabled=!parallel&&this.quality!=='low'&&ratio>=.89;
      if(this.composer){
        this.composer.setPixelRatio(ratio);this.composer.setSize(w,h);
        this.fxaa.material.uniforms.resolution.value.set(1/(w*ratio),1/(h*ratio));
      }
      return true;
    }
    resetOrbit(){
      this.orbit={yaw:.42,pitch:.32,zoom:1,spin:0,rise:0};
    }
    interactions(){
      const c=this.canvas,touches=new Map();
      let gap=0;
      const distance=()=>{
        const [a,b]=Array.from(touches.values());
        return Math.hypot(a.x-b.x,a.y-b.y);
      };
      const start=()=>{
        if(this.mode!=='free'&&this.mode!=='hangar')this.onOrbit?.();
      };
      const zoom=ratio=>{this.orbit.zoom=clamp(this.orbit.zoom*ratio,.72,2.75);};
      this.abort=new AbortController();
      const signal=this.abort.signal;
      c.addEventListener('pointerdown',e=>{
        if(e.button!==0||this.parallel)return;
        c.setPointerCapture(e.pointerId);
        touches.set(e.pointerId,{x:e.clientX,y:e.clientY});
        if(touches.size>1)gap=distance();
        this.orbit.spin=this.orbit.rise=0;
      },{signal});
      c.addEventListener('pointermove',e=>{
        const p=touches.get(e.pointerId);
        if(!p)return;
        const dx=e.clientX-p.x,dy=e.clientY-p.y;
        p.x=e.clientX;p.y=e.clientY;
        start();
        if(touches.size>1){
          const next=distance();
          if(next>0&&gap>0)zoom(gap/next);
          gap=next;return;
        }
        const o=this.orbit;
        o.yaw-=dx*.008;o.pitch=clamp(o.pitch+dy*.007,-1.36,1.36);
        o.spin=clamp(-dx*.12,-1.6,1.6);o.rise=clamp(dy*.12,-1,1);
      },{signal});
      c.addEventListener('lostpointercapture',e=>touches.delete(e.pointerId),{signal});
      c.addEventListener('dblclick',()=>this.resetOrbit(),{signal});
      c.addEventListener('wheel',e=>{
        if(this.parallel||!['free','hangar'].includes(this.mode))return;
        e.preventDefault();zoom(Math.exp(clamp(e.deltaY,-180,180)*.0015));
      },{signal,passive:false});
      c.addEventListener('keydown',e=>{
        const o=this.orbit;
        if(!['free','hangar'].includes(this.mode))return;
        if(e.key==='ArrowLeft')o.yaw+=.14;
        else if(e.key==='ArrowRight')o.yaw-=.14;
        else if(e.key==='ArrowUp')o.pitch=clamp(o.pitch+.12,-1.36,1.36);
        else if(e.key==='ArrowDown')o.pitch=clamp(o.pitch-.12,-1.36,1.36);
        else if(e.key==='Home')this.resetOrbit();
        else if(e.key==='+'||e.key==='=')zoom(.87);
        else if(e.key==='-')zoom(1.15);
        else return;
        e.preventDefault();
      },{signal});
      this.coast=dt=>{
        const o=this.orbit;
        if(touches.size)return;
        o.yaw+=o.spin*dt;o.pitch=clamp(o.pitch+o.rise*dt,-1.36,1.36);
        o.spin*=Math.exp(-8*dt);o.rise*=Math.exp(-8*dt);
      };
    }

    setCraft(design,stages){
      if(this.craft)disposeTree(this.craft.root);
      this.craft=SFCraft.buildRocket(design,stages);
      this.pivot.add(this.craft.root);this.design=design;
    }
    load(data){
      if(this.stage)disposeTree(this.stage);
      this.data=data;this.mode='';this.fromEye=null;this.resetOrbit();
      this.craft=null;
      const stage=this.stage=new T.Scene();
      stage.environment=this.roomMap.texture;stage.environmentIntensity=.26;
      stage.add(new T.HemisphereLight(0xc0e1ff,0x7284ac,.63));
      const sun=new T.DirectionalLight(0xffe2bc,3.3);
      sun.position.set(6,5,4);sun.castShadow=true;
      Object.assign(sun.shadow.camera,{left:-7,right:7,top:7,bottom:-7,near:.2,far:23});
      sun.shadow.camera.updateProjectionMatrix();
      sun.shadow.mapSize.set(1024,1024);sun.shadow.normalBias=.009;sun.shadow.bias=-.00038;
      stage.add(sun);
      const rim=new T.DirectionalLight(0x7fcaff,2.47);
      rim.position.set(-4,3,-6);stage.add(rim);
      const map=SFWorld.glowTexture();
      this.dome=SFWorld.sky(stage,data.spec.skybox_theme,map);
      this.globe=SFWorld.planet(stage,data.body.key,this.quality!=='low');
      this.kind=data.mission.resolved_kind;
      this.pad=['landing','launch'].includes(this.kind)?SFWorld.pad(stage,this.kind==='launch',map):null;
      this.hub=data.station?SFWorld.station(stage):null;
      this.orbitRing=data.goal.target_altitude_m>0?orbitRing(stage):null;
      this.updateField=SFWorld.hazards(stage,[...data.asteroids,...data.debris]);
      this.pivot=SFCraft.group(stage);
      this.setCraft(data.avatar,data.rocket.stage_count);
      this.updateTrail=SFFlight.trajectory(stage);
      this.updateFx=SFFlight.flightFx(stage,this.pivot,map);
      this.pipeline();
      this.renderer.renderLists.dispose();
    }
    dispose(){
      this.abort.abort();this.quality='low';this.pipeline();
      if(this.stage)disposeTree(this.stage);
      this.roomMap.dispose();this.renderer.dispose();
    }

    render(panes,now=performance.now()/1000){
      const parallel=panes.length>1;
      if(!this.stage||!this.resize(false,parallel))return;
      const dt=clamp(now-(this.now||now),0,.12);
      this.now=now;this.coast(dt);
      if(this.parallel!==parallel){this.mode='';this.resize(true,parallel);}
      this.parallel=parallel;
      const r=this.renderer;
      r.info.reset();
      r.setScissorTest(false);
      r.setViewport(0,0,this.w,this.h);
      r.clear();
      if(parallel)r.setScissorTest(true);
      const w=this.w/(parallel?2:1),h=this.h/(parallel?2:1);
      this.camera.aspect=w/h;
      for(const [i,pane] of panes.entries()){
        if(!pane?.frame)continue;
        if(parallel){
          const x=(i%2)*w,y=i<2?h:0;
          r.setViewport(x,y,w,h);r.setScissor(x,y,w,h);
        }
        this.arrange(pane,dt);
        if(this.composer&&!parallel)this.composer.render(dt);
        else r.render(this.stage,this.camera);
      }
      if(parallel)r.setScissorTest(false);
      if(this.quality==='auto'){
        const m=this.measure;
        if(!m.at||now-m.at>4){m.n=0;m.at=now;}
        else if(++m.n>=50||now-m.at>=2.5){
          const fps=m.n/(now-m.at);
          this.autoRatio=clamp(this.autoRatio+(fps<43?-.12:fps>57?.065:0),.65,1.28);
          m.n=0;m.at=now;
        }
      }
    }

    // The camera follows the local tangent at the vehicle. Compress large
    // distances continuously while keeping the docking approach in metres.
    arrange({frame:f,episode={},mode='chase',preview=false},dt){
      const {data,kind,now,camera}=this;
      const hangar=mode==='hangar',overview=mode==='control';
      const docking=kind==='docking',landing=kind==='landing',launch=kind==='launch';
      const events=episode.events||[];
      const ageOf=e=>e&&e.t<=f.t ? f.t-e.t : Infinity;
      const latest=test=>events.findLast(e=>e.t<=f.t&&test(e));
      const sep=ageOf(latest(e=>e.type==='staging'))/6;
      const hit=ageOf(latest(e=>e.particle))/4;
      const finalTime=episode.frames?.at(-1)?.t??Infinity;
      const destroyed=crash.has(episode.outcome)&&f.t>=finalTime;
      let age=hit;
      if(!destroyed)this.lastCrash=null;
      else {
        if(this.lastCrash!==episode){this.lastCrash=episode;this.crashAt=now;}
        age=clamp((now-this.crashAt)*.8,.05,.92);
      }
      const ship=hangar?{...f,stage:1,thrust:0}:f;
      const {center,extent,base}=this.craft.update(ship,mode==='cutaway',now,sep);
      const half=extent*.5;
      this.craft.root.position.y=-center;
      const tilt=hangar?.21:degToRad(f.tilt);
      this.pivot.rotation.z=-tilt;
      this.pivot.scale.setScalar(overview?.60:1);
      const radius=this.globe.radius;
      const angle=docking?0:Math.atan2(f.pos[0],f.pos[1]);
      const spacing=overview?.60:1;
      const ground=spacing*(center-base+.51);
      const toHeight=alt=>Math.log1p(Math.max(0,alt)/(landing?460:3800))*(landing?2.46:2.15);
      const height=hangar?8.8:toHeight(f.alt);
      const local=(x,y)=>{
        if(docking)return new V((x-f.pos[0])*.44,(y-f.pos[1])*.84,0);
        const theta=Math.atan2(x,y)-angle;
        const h=toHeight(Math.hypot(x,y)-data.body.radius_m);
        const r=radius+ground+h;
        // The pad is small relative to the body. Enlarge cross-range near it.
        const spread=landing?1550:1;
        return new V(Math.sin(theta)*r*spread,Math.cos(theta)*r-radius-ground-height,0);
      };
      this.globe.body.position.set(0,-radius-height-ground-(launch?.56:.19),0);
      this.globe.rotate(angle*.36+f.t*.0006+now*.001);
      if(this.orbitRing){
        const ring=this.orbitRing;
        ring.visible=!hangar;ring.position.copy(this.globe.body.position);
        ring.scale.setScalar(radius+ground+toHeight(data.goal.target_altitude_m));
        ring.rotation.z=now*.011;
      }
      if(this.pad){
        const {deck,beacon}=this.pad;
        deck.visible=!hangar;
        deck.position.copy(local(...data.pad.pos));
        deck.position.y-=ground;
        deck.rotation.z=angle;
        deck.scale.setScalar(spacing*(launch?1/(1+height*height*.13):1));
        deck.position.y-=launch?.56*(1-deck.scale.x):0;
        beacon.scale.setScalar(1.4+Math.sin(now*4)*.5);
      }
      if(this.hub){
        this.hub.visible=!hangar;
        this.hub.scale.setScalar(spacing);
        this.hub.position.copy(local(...data.station.pos));
        this.hub.position.x+=spacing*(half+1.72)-data.station.capture_radius_m*.44;
      }
      const active=data.hazard_schedule.timeline.some(e=>e.type==='debris'&&f.t>=e.start_s&&f.t<e.end_s);
      // Around the camera keep the rocks spread out, even if their entire
      // field occupies only a few pixels at planetary scale.
      const project=(x,y)=>{
        const p=local(x,y);
        if(hangar)return p.set(100,0,0);
        if(!overview){
          const dx=x-f.pos[0],dy=y-f.pos[1],d=Math.hypot(dx,dy);
          if(d>150000)return p.set(100,0,0);
          const scale=Math.log1p(d/(docking?12:1200))*4/Math.max(d,.001);
          p.set((dx*Math.cos(angle)-dy*Math.sin(angle))*scale,
                (dy*Math.cos(angle)+dx*Math.sin(angle))*scale,-.65);
        }
        return p;
      };
      this.updateField(f.t,project,events,active,overview);
      const path=data.nominal_path;
      const history=[],future=[];
      if(!hangar&&mode!=='cutaway'){
        const source=episode.frames||path;
        for(const point of source){
          if(point.t>=f.t)break;
          history.push(local(...point.pos));
        }
        history.push(new V());
        if(overview||preview){
          future.push(new V());
          for(const point of path)if(point.t>f.t)future.push(local(...point.pos));
          if(docking)future.push(local(...data.station.pos));
        }else if(f.vel&&!destroyed){
          // Short ballistic extrapolation. No future policy actions are used.
          const horizon=docking?10:landing?8:30;
          const r=Math.hypot(...f.pos),g=docking?0:data.body.mu_m3_s2/(r*r*r);
          for(let i=0;i<=12;i++){
            const dt=horizon*i/12;
            future.push(local(...f.pos.map((v,j)=>v+f.vel[j]*dt-.5*g*v*dt*dt)));
          }
        }
      }
      const eye=new V(),aim=new V();
      const orbit=this.orbit;
      const span=Math.max(extent,3.55);
      const aspect=camera.aspect;

      const horizontal=Math.max(1,Math.abs(Math.sin(tilt))/aspect);
      const distance=span*horizontal;
      const targetScale=this.design.fins==='array'?1.09:1;
      if(overview){
        const bounds=new T.Box3().setFromPoints([new V(),...history,...future]);
        if(this.hub)bounds.expandByPoint(this.hub.position);
        if(landing)bounds.expandByPoint(this.pad.deck.position);
        bounds.getCenter(aim);
        const size=bounds.getSize(new V());
        const d=Math.max(14,(size.x+7)/aspect*1.38,(size.y+5)*1.48);
        eye.copy(aim).add(new V(.18,.26,1).normalize().multiplyScalar(d));
      }else if(mode==='free'||hangar){
        let pitch=orbit.pitch;
        const d=orbit.zoom*distance*(hangar?1.68:2.28)*targetScale;
        if(this.pad&&!hangar)pitch=Math.max(pitch,-Math.asin(Math.min(.94,(height+ground*.7)/d)));
        eye.set(Math.sin(orbit.yaw)*Math.cos(pitch),Math.sin(pitch),Math.cos(orbit.yaw)*Math.cos(pitch)).multiplyScalar(d);
      }else if(mode==='top'){
        eye.set(.12,.90,.42).normalize().multiplyScalar(2.22*distance);
      }else if(mode==='cutaway'){
        eye.set(.1,0,1).normalize().multiplyScalar(distance*1.70);
      }else if(mode==='cockpit'){
        // Elevated stern camera aligned to the nose, with the canopy and
        // tracking HUD painted in screen space by the flight deck.
        const forward=new V(Math.sin(tilt),Math.cos(tilt),0);
        eye.copy(forward).multiplyScalar(-half*.95).add(new V(0,0,span*.91*horizontal));
        if(this.pad)eye.y=Math.max(eye.y,-height-ground*.68);
        aim.copy(forward).multiplyScalar(half*1.1);
      }else{
        const d=2.08*distance*targetScale;
        if(docking){
          // Include the port on narrow displays without clipping the stern.
          const reach=this.hub.position.x;
          aim.x=reach*.36;
          const fit=(reach+half+3.6)*1.38/aspect;
          eye.set(-.58,.31,1).normalize().multiplyScalar(Math.max(d*1.22,fit)).add(aim);
        }else{
          const elevation=.23+.42*clamp(height/8,0,1);
          eye.set(.39,elevation,1).normalize().multiplyScalar(d);
          aim.y=-.14;
        }
      }
      if(!this.parallel&&this.mode&&this.mode!==mode&&!window.matchMedia('(prefers-reduced-motion: reduce)').matches){
        this.fromEye=this.eye.clone();this.fromAim=this.aim.clone();this.switched=now;
      }
      this.mode=mode;
      this.eye.copy(eye);this.aim.copy(aim);
      if(!this.parallel&&this.fromEye&&now-this.switched<.36){
        const k=(1-(now-this.switched)/.36)**3;
        this.eye.lerp(this.fromEye,k);this.aim.lerp(this.fromAim,k);
      }
      camera.position.copy(this.eye);
      if(age<.7&&!window.matchMedia('(prefers-reduced-motion: reduce)').matches){
        camera.position.x+=Math.sin(now*84)*(.7-age)*.22;
        camera.position.y+=Math.cos(now*62)*(.7-age)*.17;
      }
      camera.lookAt(this.aim);camera.updateProjectionMatrix();
      this.dome.position.copy(camera.position);
      this.updateTrail(history.slice(-160),future,camera.position,overview);
      this.updateFx(ship,center-base,sep,age,now,overview||hangar);
    }
  }
  SFScene3D.sample=sample;
  window.SFScene3D=SFScene3D;
})();
