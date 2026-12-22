/* Procedural textures and reusable orbital scenery. All coordinates used for
   display are local to the vehicle so a 0.5 m capture stays visible in orbit. */
(() => {
  'use strict';
  const T=THREE, {part,paint,light,tube,ring,group,box}=SFCraft;
  const TAU=2*Math.PI, {clamp}=T.MathUtils;
  function seeded(seed){
    let a=seed>>>0;
    return ()=>{a=(Math.imul(1664525,a)+1013904223)>>>0;return a/4294967296;};
  }
  function surface(w,h){
    const c=document.createElement('canvas');c.width=w;c.height=h;
    return c.getContext('2d',{willReadFrequently:true});
  }
  function texture(ctx,srgb=true){
    const map=new T.CanvasTexture(ctx.canvas);
    map.wrapS=T.RepeatWrapping;
    if(srgb)map.colorSpace=T.SRGBColorSpace;
    map.anisotropy=4;
    return map;
  }
  // Combine octaves of interpolated value noise using the canvas scaler.
  function noise(w,h,rng,base,ratio=1) {
    const ctx=surface(w,h);
    let opacity=1;
    for(let size=base;size<=w;size*=2){
      const src=surface(size,Math.max(2,Math.floor(size*h/w*ratio)));
      const pixels=src.createImageData(size,src.canvas.height);
      const data=pixels.data;
      for(let i=0;i<data.length;i+=4){
        data[i]=data[i+1]=data[i+2]=rng()*255;
        data[i+3]=255;
      }
      src.putImageData(pixels,0,0);
      ctx.globalAlpha=opacity;
      ctx.drawImage(src.canvas,0,0,w,h);
      opacity*=.60;
    }
    return ctx.getImageData(0,0,w,h).data;
  }
  function planetMaps(key,detail) {
    const w=detail?2048:1024,h=w/2;
    const rng=seeded(key==='earth'?102:key==='mars'?204:62);
    const relief=noise(w,h,rng,13), wisps=noise(w,h,rng,31,2);
    const earth=key==='earth', mars=key==='mars';
    const color=surface(w,h),rock=surface(w,h),cloud=surface(w,h),cities=surface(w,h);
    const albedo=color.createImageData(w,h),height=rock.createImageData(w,h);
    const vapor=cloud.createImageData(w,h),lights=cities.createImageData(w,h);
    for(let row=0;row<h;row++){
      const latitude=Math.abs(2*row/h-1);
      for(let col=0;col<w;col++){
        const i=(row*w+col)*4;
        const g=wisps[i], grain=rng()*16-8;
        const v=relief[i]+.4*(g-128)+grain*.58;
        let r,b,green;
        const ice=latitude>.83+(v-130)/370;
        if(earth){
          const beach=v-143, sand=Math.max(0,1-Math.abs(latitude-.25)*7)*Math.max(0,1-(v-143)/80);
          if(ice){
            r=198+grain+v*.18;green=r+10;b=r+17;
          }else if(beach>0){
            r=52+beach*.67+sand*103+grain;
            green=87+beach*.42+sand*58+grain;
            b=64+beach*.21+sand*21+grain;
            if(beach<27 && g>135 && rng()>.9){
              lights.data[i]=245;lights.data[i+1]=178;lights.data[i+2]=92;
            }
          }else{
            const shelf=clamp(1+beach/20,0,1)**3;
            r=5+v*.031;green=15+v*.19+shelf*43;b=35+v*.38+shelf*64;
          }
          const cover=clamp((g-126)*5+grain*3+Math.sin(row*.13+v*.02)*23,0,234);
          vapor.data[i]=248;vapor.data[i+1]=250;vapor.data[i+2]=255;vapor.data[i+3]=cover;
        }else if(mars){
          r=66+v*.86+grain;green=17+v*.56+grain;b=13+v*.32+grain;
          if(ice){r+=58;green+=92;b+=132;}
        }else{
          r=39+v*.7+grain;green=r+1;b=r+6;
        }
        albedo.data[i]=r;albedo.data[i+1]=green;albedo.data[i+2]=b;albedo.data[i+3]=255;
        height.data[i]=height.data[i+1]=height.data[i+2]=earth&&v<143?57:v+grain;
        height.data[i+3]=lights.data[i+3]=255;
      }
    }
    color.putImageData(albedo,0,0);rock.putImageData(height,0,0);
    if(earth){cloud.putImageData(vapor,0,0);cities.putImageData(lights,0,0);}
    if(!earth){
      for(let i=0;i<(mars?500:3200);i++){
        const x=rng()*w,y=rng()*h,radius=(1+rng()**6*18)*w/1024;
        for(const ctx of [color,rock]){
          const g=ctx.createRadialGradient(x+radius*.17,y+radius*.14,0,x,y,radius);
          g.addColorStop(0,'rgba(9,6,10,.22)');g.addColorStop(.72,'rgba(20,14,12,.42)');
          g.addColorStop(.83,'rgba(255,246,230,.43)');g.addColorStop(1,'rgba(144,144,160,0)');
          ctx.fillStyle=g;ctx.globalAlpha=mars?.42:.92;
          ctx.fillRect(x-radius,y-radius,radius*2,radius*2);
        }
      }
    }
    return {map:texture(color),bump:texture(rock,false),cloud:earth?texture(cloud):null,night:earth?texture(cities):null};
  }
  function planet(parent,key,detailed){
    const body=group(parent), maps=planetMaps(key,detailed);
    const radius=32, sphere=new T.SphereGeometry(radius,128,80);
    const material=paint(0xffffff,.025,key==='earth'?.84:.96,{
      map:maps.map,bumpMap:maps.bump,bumpScale:key==='earth'?.045:.14,
      roughnessMap:key==='earth'?null:maps.bump,emissiveMap:maps.night,emissive:maps.night?0xffffff:0,emissiveIntensity:1.4
    });
    // A tiled micro-surface supplies the higher spatial frequencies lost
    // when a small patch of the global texture fills the whole viewport.
    const rnd=seeded(902), micro=surface(512,512), tile=noise(512,512,rnd,8);
    const data=micro.createImageData(512,512);
    for(let i=0;i<tile.length;i+=4){
      const grain=clamp((tile[i]-125)*1.18+rnd()*42+103,0,255);
      data.data[i]=data.data[i+1]=data.data[i+2]=grain;data.data[i+3]=255;
    }
    micro.putImageData(data,0,0);
    const grain=texture(micro,false);
    grain.wrapT=T.RepeatWrapping;
    material.userData.grain=grain;
    material.onBeforeCompile=shader=>{
      shader.uniforms.grain={value:grain};
      shader.fragmentShader='uniform sampler2D grain;\n'+shader.fragmentShader.replace('#include <map_fragment>',
        '#include <map_fragment>\n float grit=texture2D(grain,vMapUv*vec2(46.,23.)).r; diffuseColor.rgb *= 0.55+grit*0.90;');
      if(!maps.night)return;
      shader.fragmentShader=shader.fragmentShader.replace('#include <emissivemap_fragment>',
        '#include <emissivemap_fragment>\n totalEmissiveRadiance *= 1.0-smoothstep(-.36,.05,dot(normal,normalize(mat3(viewMatrix)*vec3(6.,5.,4.))));');
    };
    const globe=part(body,sphere,material);
    globe.castShadow=globe.receiveShadow=false;
    globe.rotation.z=1.03;globe.rotation.y=.76;
    let clouds;
    if(maps.cloud){
      clouds=part(body,sphere,paint(0xffffff,0,.9,{map:maps.cloud,transparent:true,opacity:.87,depthWrite:false}));
      clouds.scale.setScalar(1.0017);clouds.rotation.z=1.03;clouds.rotation.y=.62;
    }
    if(key!=='moon'){
      const material=new T.ShaderMaterial({
        transparent:true,depthWrite:false,blending:T.AdditiveBlending,
        uniforms:{tint:{value:new T.Color(key==='earth'?0x569eff:0xff743c)}},
        vertexShader:`varying float edge;
          void main(){vec4 pos=modelViewMatrix*vec4(position,1.);
          edge=dot(normalize(normalMatrix*normal),normalize(-pos.xyz));
          gl_Position=projectionMatrix*pos;}`,
        fragmentShader:`uniform vec3 tint; varying float edge;
          void main(){gl_FragColor=vec4(tint*1.4,pow(1.-clamp(edge,0.,1.),4.)*.87);
          #include <tonemapping_fragment>
          #include <colorspace_fragment>
          }`
      });
      part(body,sphere,material).scale.setScalar(1.006);
    }
    return {body,radius,rotate(angle){globe.rotation.y=.76+angle;if(clouds)clouds.rotation.y=.62+angle*1.08;}};
  }

  function glowTexture() {
    const ctx=surface(128,128),g=ctx.createRadialGradient(64,64,1,64,64,64);
    ['#ffffffff','#ffffff96','#ffffff35','#ffffff0c','#ffffff00'].forEach((v,i)=>g.addColorStop([0,.08,.26,.57,1][i],v));
    ctx.fillStyle=g;ctx.fillRect(0,0,128,128);
    return texture(ctx);
  }

  function sky(parent,theme,map) {
    const dome=group(parent), rng=seeded(341);
    const ctx=surface(1024,512), nebula=noise(1024,512,rng,22);
    const pixels=ctx.createImageData(1024,512);
    const tint=({dawn:[100,45,31],realistic:[29,43,73],nebula:[100,62,164],stormy:[34,99,106]})[theme];
    for(let y=0;y<512;y++)for(let x=0;x<1024;x++){
      const i=4*(y*1024+x), n=nebula[i]/255, d=(y-213-71*Math.sin(x*.012)-n*51);
      const v=Math.pow(n,3)*Math.exp(-d*d*.00018)*1.68;
      pixels.data[i]=3+v*tint[0];pixels.data[i+1]=6+v*tint[1];pixels.data[i+2]=15+v*tint[2];pixels.data[i+3]=255;
    }
    ctx.putImageData(pixels,0,0);
    const bg=part(dome,new T.SphereGeometry(380,48,32),new T.MeshBasicMaterial({
      map:texture(ctx),side:T.BackSide,depthWrite:false,fog:false,toneMapped:false}));
    bg.castShadow=false;bg.renderOrder=-10;
    const positions=[],colors=[];
    for(let i=0;i<7500;i++){
      const a=rng()*TAU,u=rng()*2-1,r=Math.sqrt(1-u*u);
      positions.push(320*r*Math.cos(a),320*u,320*r*Math.sin(a));
      const v=.08+rng()**6*2.8;
      colors.push(v*.79,v*.88,v);
    }
    const geo=new T.BufferGeometry();
    geo.setAttribute('position',new T.Float32BufferAttribute(positions,3));
    geo.setAttribute('color',new T.Float32BufferAttribute(colors,3));
    const stars=new T.Points(geo,new T.PointsMaterial({vertexColors:true,size:1.35,sizeAttenuation:false,depthWrite:false}));
    stars.renderOrder=-8;dome.add(stars);
    const sun=part(dome,new T.SphereGeometry(3,24,16),light(0xffecc0,6),102,42,-210);
    sun.castShadow=false;
    const halo=new T.Sprite(new T.SpriteMaterial({map,transparent:true,color:0xffb76e,blending:T.AdditiveBlending,depthWrite:false}));
    halo.scale.set(75,75,1);halo.position.copy(sun.position);dome.add(halo);
    return dome;
  }

  // Bake stationary hardware by material. The independently moving deck,
  // hub and beacon keep their own transforms.
  function batchHardware(root) {
    const grouped=new Map();
    root.updateWorldMatrix(true,true);
    const local=new T.Matrix4().copy(root.matrixWorld).invert();
    root.traverse(mesh=>{
      if(!mesh.isMesh||mesh.material.transparent)return;
      const material=mesh.material;
      if(!grouped.has(material))grouped.set(material,[]);
      grouped.get(material).push(mesh);
    });
    for(const [mat,meshes] of grouped){
      if(meshes.length<2)continue;
      const pieces=meshes.map(mesh=>{
        const geo=mesh.geometry.clone();
        geo.applyMatrix4(new T.Matrix4().multiplyMatrices(local,mesh.matrixWorld));
        return geo.index?geo.toNonIndexed():geo;
      });
      const merged=T.mergeGeometries(pieces);
      pieces.forEach(piece=>piece.dispose());
      if(!merged)continue;
      for(const mesh of meshes){
        mesh.geometry.dispose();mesh.removeFromParent();
      }
      part(root,merged,mat);
    }
  }

  function pad(parent,launch,glow) {
    const deck=group(parent), steel=paint(0x363f53), rim=paint(0x8e9bb4), safety=paint(0xec7a2f);
    const lamps=light(launch?0xff8439:0x4dfcbe,4);
    tube(deck,steel,3.53,3.85,.45,-.23,0,0,12);
    tube(deck,rim,3.27,3.34,.08,-.02,0,0,12);
    tube(deck,steel,3.14,3.22,.06,.019);
    ring(deck,lamps,2.9,.027,.072);
    ring(deck,rim,2.41,.06,.078);
    for(const sign of [-1,1])box(deck,rim,.21,.028,2.9,.83*sign,.065,0);
    box(deck,rim,1.8,.028,.22,0,.065,0);
    for(let i=0;i<12;i++){
      const edge=group(deck);
      edge.rotation.y=i*TAU/12;
      box(edge,lamps,.17,.1,.12,0,.12,3.31);
      box(edge,safety,.21,.03,.44,0,.06,2.68);
    }
    const beacon=new T.Sprite(new T.SpriteMaterial({map:glow,color:0x55ffbb,blending:T.AdditiveBlending,depthWrite:false}));
    beacon.position.set(0,.21,-3);deck.add(beacon);
    batchHardware(deck);
    const serviceArea=group(deck);
    if(launch){
      // The service apron connects the storage tanks to the launch deck.
      const apron=group(serviceArea,0,-.33,0);
      tube(apron,paint(0x1a2435,.35,.8),10.1,10.35,.6,-.31,0,0,18);
      ring(apron,rim,9.91,.052,.02);
      ring(apron,safety,4.25,.042,.02);
      const service=group(apron,0,.015,-6.1);
      box(service,steel,14.2,.2,1.65,0,.1,0);
      for(let i=-7;i<=7;i++)box(service,i%3?rim:lamps,.36,.035,.072,i,.21,.68);
      for(let i=0;i<16;i++){
        const arm=group(apron);
        arm.rotation.y=i*TAU/16;
        box(arm,steel,1.58,.038,4.45,0,.025,6.85);
        box(arm,lamps,.22,.07,.07,.72,.075,8.86);
      }
      const tower=group(serviceArea,-2.48,.02,-1.18);
      for(const x of [-.43,.43])for(const z of [-.42,.42]) box(tower,steel,.1,6,.1,x,3,z);
      for(let i=0;i<7;i++){
        box(tower,rim,1.02,.07,1.04,0,.85*i,0);
        box(tower,safety,.084,1.17,.084,0,i*.85+.425,.425).rotation.z=(i%2?1:-1)*.79;
      }
      box(tower,lamps,.17,.16,.17,0,6,0);
      for(const h of [1.3,3.6,5.15])box(tower,steel,1.8,.16,.27,1,h,.25);
      for(const side of [-1,1]){
        for(let i=0;i<3;i++){
          const tank=group(serviceArea,side*(4.8+i*1.6),-.28,-4.1);
          tube(tank,rim,.52,.52,2.5,1.17);
          part(tank,new T.SphereGeometry(.52,16,10),rim,0,2.41);
          ring(tank,safety,.53,.06,2);ring(tank,steel,.53,.05,.35);
        }
      }
    }
    batchHardware(serviceArea);
    return {deck,beacon};
  }
  function station(parent){
    const hub=group(parent), silver=paint(0xdce2e8), copper=paint(0xbf743e,.7),
          dark=paint(0x273144), cyan=light(0x69faff,3.1), cell=paint(0x1c478a,.56,.24,{emissive:0x09265c});
    tube(hub,silver,.64,.64,4.4,0);
    for(let i=-2;i<=2;i++)ring(hub,copper,.66,.1,i);
    const port=group(hub);
    port.rotation.z=Math.PI/2;
    tube(port,dark,.57,.76,1.24,1.06);
    for(const y of [.75,1.25,1.65])ring(port,silver,.64,.086,y);
    ring(port,cyan,.53,.04,1.72);
    for(const sign of [-1,1]){
      box(hub,copper,.17,.21,4.8,0,0,sign*2.6);
      const array=group(hub,0,0,sign*3.64);
      array.rotation.y=.83;
      for(const y of [-1.34,1.34]){
        box(array,cell,.1,2.36,3.92,0,y,0);
        for(let i=-4;i<=4;i++)box(array,silver,.12,2.38,.021,0,y,i*.49);
        for(let i=-2;i<=2;i++)box(array,copper,.13,.027,3.94,0,y+i*.59,0);
      }
      tube(hub,dark,.34,.34,.55,sign*2.42);
      ring(hub,cyan,.35,.035,sign*2.65);
    }
    batchHardware(hub);
    return hub;
  }
  function hazards(parent,defs){
    const batches=[];
    for(let variant=0;variant<4;variant++){
      const debris=variant===0;
      const items=defs.filter((def,i)=>debris?def.kind==='debris':def.kind==='asteroid'&&i%3===variant-1);
      if(!items.length)continue;
      const geo=debris?new T.OctahedronGeometry(1):new T.IcosahedronGeometry(1,variant===1?1:2);
      const points=geo.attributes.position;
      for(let i=0;i<points.count&&!debris;i++){
        const x=points.getX(i),y=points.getY(i),z=points.getZ(i);
        const s=.94+.12*Math.sin(8*x+variant)*Math.cos(6*y)+.09*Math.sin(z*13+x*6+variant);
        points.setXYZ(i,x*s,y*s*.83,z*s*1.14);
      }
      geo.computeVertexNormals();
      const mat=debris?light(0x64dcff,3):paint([0,0x90847a,0x827771,0xb29d91][variant],.1,.94,{flatShading:true});
      const batch=new T.InstancedMesh(geo,mat,items.length);
      batch.instanceMatrix.setUsage(T.DynamicDrawUsage);batch.frustumCulled=false;
      parent.add(batch);
      const dust=new T.BufferGeometry();
      dust.setAttribute('position',new T.BufferAttribute(new Float32Array(items.length*6),3));
      const streaks=new T.LineSegments(dust,new T.LineBasicMaterial({color:debris?0x67cfff:0xd2ae96,opacity:debris?.8:.28,transparent:true}));
      streaks.frustumCulled=false;parent.add(streaks);
      batches.push({batch,items,debris,streaks});
    }
    const dummy=new T.Object3D();
    return (t,project,events,active,overview)=>{
      for(const {batch,items,debris,streaks} of batches){
        const lines=streaks.geometry.attributes.position;
        let k=0;
        for(let i=0;i<items.length;i++){
          const def=items[i];
          if((debris&&!active)||events.some(e=>e.particle===def.id&&e.t<=t))continue;
          const [vx,vy]=def.vel;
          const pos=project(def.pos0[0]+vx*t,def.pos0[1]+vy*t);
          if(pos.lengthSq()>2500)continue;
          const size=overview?(debris?.045:.115):debris?.075:clamp(def.radius_m*.009,.16,.78);
          dummy.position.copy(pos);
          dummy.rotation.set(t*.05+i,t*.11+i*3,Math.atan2(vy,vx));
          dummy.scale.set(size*(debris?3:1),size,size);
          dummy.updateMatrix();batch.setMatrixAt(k,dummy.matrix);
          const stretch=(debris?.87:size*2)/Math.max(1,Math.hypot(vx,vy));
          lines.setXYZ(k*2,pos.x,pos.y,pos.z);
          lines.setXYZ(k*2+1,pos.x-vx*stretch,pos.y-vy*stretch,pos.z);
          k++;
        }
        batch.count=k;batch.instanceMatrix.needsUpdate=true;
        lines.needsUpdate=true;streaks.geometry.setDrawRange(0,2*k);
      }
    };
  }
  window.SFWorld={seeded,glowTexture,sky,planet,pad,station,hazards};
})();
