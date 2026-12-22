/* Effects use simulation time so that scrubbing backwards rewinds them too. */
(() => {
  'use strict';
  const T=THREE, {part,group}=SFCraft;
  const {clamp}=T.MathUtils;
  function points(parent,n,material){
    const geometry=new T.BufferGeometry();
    geometry.setAttribute('position',new T.BufferAttribute(new Float32Array(n*3),3).setUsage(T.DynamicDrawUsage));
    const cloud=new T.Points(geometry,new T.PointsMaterial({
      transparent:true,depthWrite:false,...material
    }));
    cloud.frustumCulled=false;
    parent.add(cloud);
    cloud.move=fn=>{
      const positions=geometry.attributes.position;
      for(let i=0;i<n;i++)fn(positions,i);
      positions.needsUpdate=true;
    };
    return cloud;
  }

  function flightFx(parent,pivot,map){
    const rng=SFWorld.seeded(42);
    const seeds=Array.from({length:144},()=>[rng(),rng(),rng(),rng()]);
    const flare=(parent,color)=>{
      const sprite=new T.Sprite(new T.SpriteMaterial({
        map,transparent:true,depthWrite:false,blending:T.AdditiveBlending,color
      }));
      parent.add(sprite);
      return sprite;
    };
    const smoke=points(pivot,88,{size:1.6,color:0xd5d9e6,map,opacity:.28});
    const sparks=points(pivot,58,{size:.048,color:0xffb875,opacity:.9,blending:T.AdditiveBlending});
    const corona=flare(pivot,0xff5115);
    const aurora=group(parent);
    for(let i=0;i<6;i++){
      const veil=flare(aurora,i%2?0x23eba4:0x9083ff);
      veil.scale.set(6+i*1.7,26,1);
      veil.position.set(-11+i*4,-1+rng()*6,-9);
      veil.material.rotation=i*.13-.3;
    }
    const ions=points(aurora,144,{size:.104,color:0x70f8ee,blending:T.AdditiveBlending});
    const windGeometry=new T.BufferGeometry();
    windGeometry.setAttribute('position',new T.BufferAttribute(new Float32Array(48*6),3));
    const gust=new T.LineSegments(windGeometry,new T.LineBasicMaterial({color:0xccedff,opacity:.45,transparent:true}));
    gust.frustumCulled=false;parent.add(gust);
    const burst=group(parent);
    const fragments=points(burst,120,{size:.09,color:0xffb44e,blending:T.AdditiveBlending});
    const flame=flare(burst,0xff8732);
    const wave=part(burst,new T.RingGeometry(.956,1,64),new T.MeshBasicMaterial({
      side:T.DoubleSide,color:0xffbd7b,blending:T.AdditiveBlending,transparent:true,depthWrite:false
    }));
    wave.rotation.x=-1.04;
    return (f,base,sep,age,now,overview)=>{
      const {t,flags=[]}=f;
      const on=f.thrust>0 && !overview;
      const puff=sep>=0 && sep<.75;
      smoke.visible=!overview && (puff || (on && f.alt<5500));
      if(smoke.visible){
        smoke.material.opacity=puff?.42*(1-sep):.22*(1-f.alt/5500);
        smoke.move((b,i)=>{
          const [u,v,w,a]=seeds[i],q=puff?sep:(u+now*.56)%1;
          const r=(.55+q*3)*a;
          b.setXYZ(i,Math.cos(v*6.28)*r,-base-.42-q*(puff?2:5)+w*.3,Math.sin(v*6.28)*r);
        });
      }
      sparks.visible=on;
      if(on)sparks.move((b,i)=>{
        const [u,v,w]=seeds[i],q=(u+now*(1.6+w))%1;
        b.setXYZ(i,(v-.5)*(.32+q*.67),-base-.21-3.7*q,(w-.5)*(.3+q*.73));
      });
      corona.visible=f.vr<0 && f.speed>1000 && f.alt<84000 && !overview;
      if(corona.visible){
        corona.position.set(0,base*.74,.25);
        corona.scale.setScalar(5+Math.sin(t*6));
        corona.material.opacity=clamp(f.speed/5500,.23,1);
      }
      aurora.visible=!!flags[1];
      if(aurora.visible){
        aurora.rotation.z=.15*Math.cos(now*.42);
        ions.move((b,i)=>{
          const [u,v,w]=seeds[i];
          b.setXYZ(i,32*((u+now*.075)%1-.5),22*(w-.5),v*8-6);
        });
      }
      gust.visible=!!flags[3] && !overview;
      if(gust.visible){
        const b=windGeometry.attributes.position;
        for(let i=0;i<48;i++){
          const [u,v,w]=seeds[i],x=24*((u+now*.8)%1-.5),y=15*(v-.5),z=w*7-4;
          b.setXYZ(i*2,x,y,z);b.setXYZ(i*2+1,x+1.26,y+.13,z);
        }
        b.needsUpdate=true;
      }
      burst.visible=age>=0 && age<1;
      if(burst.visible){
        const q=Math.sqrt(age);
        flame.scale.setScalar(10-5*age);flame.material.opacity=1-age;
        wave.scale.setScalar(q*6+.1);wave.material.opacity=.7*(1-age);
        fragments.material.opacity=1-age;
        fragments.move((b,i)=>{
          const [u,v,w,a]=seeds[i],d=q*(4+a*10);
          b.setXYZ(i,d*(u-.5),d*(v-.5)-q*q,d*(w-.5));
        });
      }
    };
  }

  function trajectory(parent){
    // A two-sided, tapered ribbon remains legible on high DPI displays.
    const count=160;
    const geometry=new T.BufferGeometry();
    const verts=new T.BufferAttribute(new Float32Array(count*6),3).setUsage(T.DynamicDrawUsage);
    const colors=new T.BufferAttribute(new Float32Array(count*6),3);
    geometry.setAttribute('position',verts);
    geometry.setAttribute('color',colors);
    const indices=[];
    for(let i=0;i<count*2-2;i+=2)indices.push(i,i+1,i+2,i+1,i+3,i+2);
    geometry.setIndex(indices);
    const trail=part(parent,geometry,new T.MeshBasicMaterial({
      transparent:true,opacity:.88,side:T.DoubleSide,vertexColors:true,depthWrite:false,
      blending:T.AdditiveBlending
    }));
    trail.frustumCulled=false;
    const prediction=new T.BufferGeometry();
    const line=new T.BufferAttribute(new Float32Array(3*count),3);
    const distances=new T.BufferAttribute(new Float32Array(count),1);
    prediction.setAttribute('position',line);
    prediction.setAttribute('lineDistance',distances);
    const guide=new T.Line(prediction,new T.LineDashedMaterial({
      color:0xffc375,dashSize:.22,gapSize:.12,opacity:.9,transparent:true,depthWrite:false
    }));
    parent.add(guide);guide.frustumCulled=false;
    const tangent=new T.Vector3(), normal=new T.Vector3(), color=new T.Color();
    return (history,future,eye,overview)=>{
      const n=Math.min(count,history.length);
      for(let i=0;i<n;i++){
        const p=history[i],q=(i+1)/n;
        tangent.subVectors(history[Math.min(i+1,n-1)],history[Math.max(i-1,0)]).normalize();
        normal.crossVectors(eye,tangent).normalize().multiplyScalar((overview?.083:.057)*q);
        verts.setXYZ(2*i,p.x-normal.x,p.y-normal.y,p.z-normal.z);
        verts.setXYZ(2*i+1,p.x+normal.x,p.y+normal.y,p.z+normal.z);
        color.setRGB(.08*q,.76*q*q,1.55*q*q);
        colors.setXYZ(2*i,color.r,color.g,color.b);
        colors.setXYZ(2*i+1,color.r,color.g,color.b);
      }
      geometry.setDrawRange(0,6*Math.max(0,n-1));
      colors.needsUpdate=verts.needsUpdate=true;
      let distance=0;
      const m=Math.min(future.length,count);
      for(let i=0;i<m;i++){
        const v=future[i];
        if(i)distance+=v.distanceTo(future[i-1]);
        line.setXYZ(i,v.x,v.y,v.z);
        distances.setX(i,distance);
      }
      guide.visible=m>1;
      prediction.setDrawRange(0,m);
      line.needsUpdate=distances.needsUpdate=true;
    };
  }
  window.SFFlight={flightFx,trajectory};
})();
