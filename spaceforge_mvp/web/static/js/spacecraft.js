/* All spacecraft share a local +Y nose and a detachable lower stage. */
(() => {
  'use strict';
  const T = THREE;
  const tau = Math.PI * 2;
  function part(parent, geometry, material, x=0, y=0, z=0) {
    const mesh = new T.Mesh(geometry, material);
    mesh.position.set(x,y,z);
    mesh.castShadow = mesh.receiveShadow = !material.transparent;
    parent.add(mesh);
    return mesh;
  }
  const paint = (color, metalness=.38, roughness=.36, options={}) =>
    new T.MeshStandardMaterial({color, metalness, roughness, ...options});
  const light = (color, power=1) => new T.MeshBasicMaterial({color:new T.Color(color).multiplyScalar(power)});
  const box = (p,m,w,h,d,x,y,z) => part(p,new T.BoxGeometry(w,h,d),m,x,y,z);
  const tube = (p,m,r,rb,h,y,x=0,z=0,n=32) => part(p,new T.CylinderGeometry(r,rb,h,n),m,x,y,z);
  function ring(p,m,r,t,y) {
    const torus = part(p,new T.TorusGeometry(r,t,6,32),m,0,y,0);
    torus.rotation.x = Math.PI/2;
    return torus;
  }
  function group(p,x=0,y=0,z=0) {
    const g = new T.Group();
    g.position.set(x,y,z);
    p.add(g);
    return g;
  }
  function panel(p,m,profile,depth=.045) {
    const shape = new T.Shape(profile.map(([x,y])=>new T.Vector2(x,y)));
    const geo = new T.ExtrudeGeometry(shape,{depth,bevelThickness:.012,bevelSize:.011,bevelSegments:2});
    return part(p,geo,m,0,0,-depth/2);
  }
  function skinTexture(a,index) {
    const canvas=document.createElement('canvas');
    canvas.width=512; canvas.height=256;
    const ctx=canvas.getContext('2d');
    ctx.fillStyle=a.primary;ctx.fillRect(0,0,512,256);
    ctx.fillStyle=a.secondary;
    ctx.fillRect(150,0,212,256);
    // Panel seams, fasteners and service hatches.
    for (let x=0;x<512;x+=32) {
      ctx.fillStyle='rgba(23,31,47,.25)';
      ctx.fillRect(x,0,1,256);
      for (const y of [10,20,226,239]) ctx.fillRect(x+5,y,2,2);
    }
    for(const y of [6,25,143,215,241])ctx.fillRect(0,y,512,1);
    ctx.fillStyle=a.accent;
    if(a.stripe==='checks') {
      for(let i=0;i<32;i++)ctx.fillRect(i*16,30+(i%2)*16,16,16);
    } else if (a.stripe==='chevron') {
      ctx.beginPath();ctx.moveTo(0,124);ctx.lineTo(90,14);ctx.lineTo(123,12);
      ctx.lineTo(0,160);ctx.lineTo(389,12);ctx.lineTo(422,14);ctx.closePath();ctx.fill();
    } else if(a.stripe==='foil'||a.stripe==='bands') {
      ctx.fillRect(0,45,512,a.stripe==='foil'?86:20);ctx.fillRect(0,75,512,6);
    } else {
      for(const x of [24,462])ctx.fillRect(x,0,a.stripe==='race'?19:9,256);
    }
    ctx.fillStyle=a.secondary;ctx.fillRect(0,208,512,5);
    ctx.fillStyle=a.accent;ctx.fillRect(0,213,512,4);
    ctx.fillStyle=a.id==='vesper'?'#fff':'#142135';ctx.font='bold 22px monospace';
    ctx.fillText('SF–0'+(index+1),43,177);
    ctx.fillText('SF–0'+(index+1),394,177);
    for (let i=0;i<7;i++)ctx.fillRect(69+i*5,187,3,8);
    const texture=new T.CanvasTexture(canvas);
    texture.colorSpace=T.SRGBColorSpace;
    texture.anisotropy=4;
    return texture;
  }

  function buildRocket(design,count=2) {
    const a=design, root=new T.Group();
    root.name=a.name;
    const shell=paint(a.primary), contrast=paint(a.secondary,.48,.29);
    const trim=paint(a.accent,.38,.29);
    const alloy=paint(0x778698,.8,.26);
    const graphite=paint(0x222a37,.64,.48);
    const glass=paint(0x132942,.63,.12,{emissive:0x061629,emissiveIntensity:.65});
    const lamp=light(a.accent,2.8);
    const cerulean=light(0x7cffff,2);
    const tank=paint(0x3dbcef,.2,.24,{emissive:0x053854});
    const chamber=paint(0xff9136,.58,.33,{emissive:0xff600d});
    const stages=[], covers=[], interiors=[], tanks=[], jets=[], fins=[], turbines=[];
    const r=({module:.65,freight:.59,blunt:.51,needle:.34,facet:.44,capsule:.51})[a.nose]||.416;
    const neck=1.34, base=-1.84;
    const proportions=a.stage_proportions.slice(0,count);
    const sum=proportions.reduce((s,n)=>s+n,0);
    const nozzleCount={twin:2,quad:4,bell:1,cluster:5}[a.nozzle];
    let bottom=base;

    function engine(parent,x,y,z,size) {
      const motor=group(parent,x,y,z);
      motor.scale.setScalar(size);
      tube(motor,graphite,.8,.61,.42,-.2);
      tube(motor,alloy,.54,.8,.78,-.78);
      tube(motor,graphite,.62,.99,.98,-1.37);
      for(const [rad,at] of [[.57,-.48],[.73,-.88],[.86,-1.4],[1,-1.86]])
        ring(motor,alloy,rad,.045,at);
      tube(motor,light(a.plume,3),.87,.87,.04,-1.88);
      const plume=group(motor,0,-1.9,0);
      for (const [rad,len,color,opacity] of [[1.3,9,a.plume,.28],[.9,7,a.plume,.78],[.66,4.2,'#fffbeb',.94]]) {
        const mat=new T.MeshBasicMaterial({color:new T.Color(color).multiplyScalar(2.6),
          transparent:true,opacity,depthWrite:false,blending:T.AdditiveBlending,side:T.DoubleSide});
        const flame=part(plume,new T.CylinderGeometry(rad,.024,len,20,1,true),mat,0,-len/2,0);
        flame.renderOrder=2;
      }
      jets.push({motor,plume});
    }

    for(let i=0;i<count;i++){
      const height=(neck-base)*proportions[i]/sum, stage=group(root,0,bottom,0);
      stage.name='Stage '+(i+1);
      const cover=group(stage), inside=group(stage);
      const material=paint(0xffffff,.32,.38,{map:skinTexture(a,i)});
      const body=tube(cover,material,r,r,height-.02,height/2);
      const rear=part(inside,new T.CylinderGeometry(r,r,height-.02,32,1,true,Math.PI*.5,Math.PI),
        paint(a.secondary,.45,.46,{side:T.DoubleSide}),0,height/2,0);
      rear.receiveShadow=true;
      stages.push({stage,body,bottom,height});
      covers.push(cover);
      interiors.push(inside);
      ring(stage,alloy,r,.018,height-.025);
      tube(stage,graphite,r*1.01,r*.98,.078,.04);
      tube(stage,trim,r*1.01,r*1.01,.034,.102);
      const n=a.internals.tanks==='single'?1:2;
      const side=a.internals.tanks==='paired';
      const tw=r*(side?.37:.64), th=(height-.27)/(side?1:n);
      for(let j=0;j<n;j++){
        const x=side?(j-.5)*r*.88:0, y=.21+(side?0:j*th);
        const fuel=tube(inside,tank,tw,tw,th*.9,y+th*.45,x);
        tanks.push({fuel,index:i,y,h:th*.9});
        for(const end of [y,y+th*.91]){
          const cap=part(inside,new T.SphereGeometry(tw,20,10),alloy,x,end,0);
          cap.scale.y=.22;
        }
      }
      const core=tube(inside,chamber,r*.45,r*.72,.14,.13);
      turbines.push(core);
      for(let k=0;k<8;k++){
        const blade=box(core,graphite,.05,.13,.07,0,0,0);
        blade.rotation.y=k*Math.PI/4;blade.translateZ(r*.56);
      }
      for (const sign of [-1,1]){
        tube(inside,sign===1?trim:alloy,.021,.021,height-.08,height/2,sign*r*.83,.13,8);
        box(inside,graphite,.12,.18,.13,sign*r*.79,height*.66,.14);
        box(inside,cerulean,.081,.028,.032,sign*r*.79,height*.66,.21);
      }
      bottom+=height;
    }

    const nose=group(root,0,neck,0), capsule=group(root,0,neck,0);
    covers.push(nose);interiors.push(capsule);
    const length=({capsule:.84,module:.68,freight:.54,needle:1.64,blunt:.8,dome:.93})[a.nose]||1.26;
    const power=({capsule:.48,module:.15,blunt:.28,freight:.2,facet:1.1,needle:1.16})[a.nose]||.68;
    const profile=Array.from({length:21},(_,k)=>{
      const t=k/20;
      return new T.Vector2(r*Math.pow(1-Math.pow(t,1.55),power),t*length);
    });
    part(nose,new T.LatheGeometry(profile,a.nose==='facet'?6:a.nose==='module'?8:36),shell);
    ring(nose,trim,r,.03,.015);
    const canopy=part(nose,new T.SphereGeometry(1,32,20),glass,0,length*.31,r*.68);
    canopy.scale.set(.74*r,.43*length,.48*r);
    canopy.rotation.x=-.25;
    const rim=part(nose,new T.TorusGeometry(.74*r,.019,6,36),alloy,0,length*.32,r*.76);
    rim.scale.y=length*.43/(.74*r);rim.rotation.x=-.25;
    for(const sign of [-1,1])box(nose,lamp,.035,.17,.035,r*.88*sign,.125,r*.4);
    tube(capsule,alloy,r*.2,r*.91,length*.63,length*.32);
    const port=part(capsule,new T.SphereGeometry(r*.4,24,16),glass,0,length*.29,r*.56);
    port.scale.z=.58;
    const sensor=part(capsule,new T.SphereGeometry(r*.24,16,12),light(0x55ffc8),0,length*.74,0);
    box(capsule,trim,r*.25,.13,.18,r*.56,length*.31,r*.44);

    const motorMount=group(root);
    for(let k=0;k<nozzleCount;k++){
      const angle=k*tau/nozzleCount;
      const spread=(nozzleCount===1?0:.57)*r;
      engine(motorMount,spread*Math.cos(angle),0,spread*Math.sin(angle),
        r*(nozzleCount===1?.86:nozzleCount===2?.48:.34));
    }

    const wings=group(root);
    for (const sign of [-1,1]) {
      const side=group(wings);
      side.scale.x=sign;
      if (a.fins==='legs') {
        for (const z of [-1,1]) {
          const leg=group(side,.42,.59,z*.32);
          leg.rotation.z=.59;
          leg.rotation.x=-z*.42;
          tube(leg,alloy,.048,.055,1.38,-.65);
          tube(leg,trim,.084,.084,.36,-.67);
          const foot=tube(leg,contrast,.12,.24,.11,-1.32);
          foot.quaternion.copy(leg.quaternion).invert();
        }
        box(side,trim,.24,.65,.66,r,1.22,0);
      } else if(a.fins==='array'){
        box(side,alloy,1.5,.055,.04,1,1.34,0);
        box(side,glass,.87,1.38,.06,1.24,1.34,0);
        for(let y=.7;y<2;y+=.17)box(side,alloy,.88,.012,.08,1.24,y,0);
        for(const x of [.81,1.23,1.67])box(side,trim,.02,1.42,.075,x,1.34,0);
      } else if (a.fins==='pods') {
        box(side,contrast,.47,1.48,.62,r+.12,1.5,0);
        for(const y of [.82,1.36,2.18])box(side,trim,.52,.09,.7,r+.12,y,0);
      } else {
        const wing=group(side,r*.83,.02,0);
        fins.push(wing);
        const span={delta:1.15,swept:.71,canard:.48,cranked:1.34}[a.fins];
        const chord=a.fins==='swept'?.9:a.fins==='canard'?.72:1.85;
        const outline=a.fins==='cranked'?[[0,0],[span,.36],[span,.54],[.6,1],[0,2.3]]:
          [[0,0],[span,-.14],[span,.12],[0,chord]];
        panel(wing,shell,outline,.09);
        panel(wing,trim,[[span*.73,-.09],[span,-.14],[span,.1],[span*.73,.24]],.104);
        panel(wing,contrast,[[0,0],[span*.68,-.088],[span*.68,.03],[0,.17]],.11);
        box(wing,lamp,.04,.12,.043,span,.016,.07);
        if(a.fins==='delta'||a.fins==='cranked'){
          const tail=group(wing,.19,.11,.04);
          tail.rotation.y=-1.13;
          panel(tail,contrast,[[0,0],[.58,-.06],[.58,.18],[0,1.1]]);
          box(tail,trim,.055,.245,.088,.558,.07,0);
        }
      }
      if (count===3) {
        const pod=group(stages[0].stage,sign*(r+.245),.01,-.23);
        tube(pod,contrast,.243,.243,2.15,1.075);
        tube(pod,shell,.218,.243,1.36,1.37);
        tube(pod,shell,.038,.22,.47,2.28);
        for (const y of [.25,.64,1.79,2.054]) ring(pod,trim,.246,.024,y);
        engine(pod,0,0,0,.191);
      }
    }
    const glow=new T.PointLight(a.plume,0,3.2);
    motorMount.add(glow);glow.position.y=-.55;
    const ghost=group(root);
    tube(ghost,contrast,r,r,stages[0].height,0);
    ring(ghost,trim,r,.04,stages[0].height*.34);
    tube(ghost,alloy,r*.45,r*.8,.24,-stages[0].height*.5-.12);
    ghost.visible=false;
    const update=(f,cutaway,t,separation=Infinity)=>{
      const idx=T.MathUtils.clamp((f.stage||1)-1,0,count-1);
      const y0=stages[idx].bottom;
      stages.forEach(({stage},i)=>{stage.visible=i>=idx;});
      covers.forEach(s=>{s.visible=!cutaway;});
      interiors.forEach(s=>{s.visible=cutaway;});
      tanks.forEach(({fuel,index,y,h})=>{
        const fill=T.MathUtils.clamp(f.tanks?.[index]??f.fuel??1,.001,1);
        fuel.scale.y=fill;fuel.position.y=y+h*fill*.5;
      });
      const thrust=f.thrust>0 ? Math.max(.18, f.throttle??1) : 0;
      chamber.emissiveIntensity=.15+thrust*2.8;
      turbines.forEach(core=>{core.rotation.y=t*thrust*3;});
      sensor.material.color.set(f.flags?.[2]?0xff402b:0x55ffc8);
      motorMount.position.y=wings.position.y=y0;
      wings.scale.y=Math.min(1,(neck-y0)/2.4);
      wings.visible=!cutaway||a.fins==='legs'||a.fins==='array';
      const gimbal=Math.sin((f.tilt||0)*.01745)*.12;
      fins.forEach((wing,i)=>{wing.rotation.x=(i?1:-1)*gimbal;});
      glow.intensity=thrust*1.65;
      jets.forEach(({motor,plume},i)=>{
        motor.rotation.z=gimbal;
        plume.visible=thrust>0;
        plume.scale.y=(.6+thrust*.7)*(1+.07*Math.sin(t*32+i));
      });
      ghost.visible=separation>=0 && separation<1 && idx>0 && !cutaway;
      if(ghost.visible){
        ghost.position.set(-separation*2, y0-stages[idx-1].height*.52-separation*6, -separation*1.8);
        ghost.rotation.z=-separation*.9;
        ghost.scale.y=stages[idx-1].height/stages[0].height;
      }
      const center=(neck+length+y0-.3)/2;
      return {center,extent:neck+length-y0+.3,base:y0};
    };
    return {root,stages,tanks,update,radius:r};
  }

  function thumbnail(a,canvas=document.createElement('canvas')){
    canvas.width=240;canvas.height=132;
    const ctx=canvas.getContext('2d');
    ctx.translate(117,68);ctx.rotate(-.38);
    const shape=(fill,points)=>{
      ctx.fillStyle=fill;ctx.beginPath();points.forEach(([x,y])=>ctx.lineTo(x,y));ctx.closePath();ctx.fill();
    };
    const wide=['module','freight','blunt'].includes(a.nose), r=wide?21:14;
    const tip=wide?60:a.nose==='needle'?92:79;
    const span=({delta:49,swept:35,cranked:61,canard:30})[a.fins];
    const hull=ctx.createLinearGradient(0,-r,0,r);
    hull.addColorStop(0,'#ffffff');hull.addColorStop(.25,a.primary);hull.addColorStop(.68,a.primary);hull.addColorStop(1,a.secondary);
    for(const s of [-1,1]){
      ctx.save();ctx.scale(1,s);
      if(span){
        shape(hull,[[-56,5],[-63,span],[-50,span],[15,6]]);
        shape(a.accent,[[-63,span],[-50,span],[-42,span-7],[-61,span-7]]);
      }else if(a.fins==='legs'){
        shape(a.accent,[[0,8],[-61,41],[-61,36],[-18,10]]);
        ctx.fillStyle=a.secondary;ctx.fillRect(-64,29,7,21);
      }else{
        ctx.fillStyle=a.secondary;ctx.fillRect(-35,9,52,37);ctx.fillStyle=a.accent;
        for(let k=0;k<5;k++)ctx.fillRect(-34+12*k,12,2,33);
      }
      if(a.nozzle==='cluster'||a.fins==='pods'){
        ctx.fillStyle=hull;ctx.fillRect(-64,15,84,12);ctx.fillStyle=a.accent;ctx.fillRect(-48,15,9,12);
      }
      ctx.restore();
    }
    shape('#566174',[[-70,-13],[-55,-10],[-55,10],[-70,13]]);
    ctx.fillStyle=a.plume;ctx.fillRect(-73,-12,4,24);
    shape(hull,[[-58,-r],[30,-r],[tip,-3],[tip,3],[30,r],[-58,r]]);
    ctx.fillStyle=a.secondary;ctx.fillRect(-51,-r,5,r*2);
    ctx.fillStyle=a.accent;ctx.fillRect(-42,-r,8,r*2);
    shape(a.accent,[[-29,7],[24,-8],[30,-6],[-8,7]]);
    ctx.fillStyle='#142236';ctx.beginPath();ctx.ellipse(36,-5,wide?12:18,6,.16,0,Math.PI*2);ctx.fill();
    ctx.strokeStyle='#92b8da';ctx.stroke();
    canvas.setAttribute('aria-hidden','true');
    return canvas;
  }
  window.SFCraft={buildRocket,thumbnail,part,paint,light,tube,ring,group,box};
})();
