// Optional training-only data generator. Run against a local Studio server.
// Labels come from projecting the visible meshes, never from model predictions.
'use strict';
const { chromium } = require('playwright');
const fs = require('node:fs');
const path = require('node:path');
const out = process.argv[2] || 'runs/vision-frames';
const count = Number(process.argv[3] || 3600);
const seed = Number(process.argv[4] || 9182);
const scenes = [
  ['orbit','orbit'], ['docking','orbit'], ['landing','moon'],
  ['orbit_insertion','mars'], ['landing','mars'], ['docking','moon'],
  ['orbit','orbit'], ['landing','landing'], ['docking','orbit'],
  ['orbit_insertion','moon'], ['orbit','orbit'], ['docking','mars']
];

function configure({avatars,seed}){
  const T=THREE;
  const canvas=document.createElement('canvas');document.body.append(canvas);
  const view=new SFScene3D(canvas,'balanced');
  const rng=SFWorld.seeded(seed);
  const choose=a=>a[Math.floor(rng()*a.length)];
  const p=new T.Vector3(), tmp=new T.Matrix4(), vp=new T.Matrix4();
  // Label the solid hull, excluding exhaust, flares and the service tower.
  function box(label,root,labels,instance){
    let x0=1,y0=1,x1=0,y1=0;
    root.traverseVisible(o=>{
      if(!o.isMesh||o.material.transparent)return;
      if(label===3&&o.parent!==root)return;
      tmp.multiplyMatrices(vp,o.matrixWorld);
      if(instance)tmp.multiply(instance);
      const vertices=o.geometry.attributes.position;
      for(let i=0;i<vertices.count;i+=Math.max(1,Math.floor(vertices.count/600))){
        p.fromBufferAttribute(vertices,i).applyMatrix4(tmp);
        if(p.z<-1||p.z>1)continue;
        const x=p.x*.5+.5,y=.5-p.y*.5;
        x0=Math.min(x0,x);x1=Math.max(x1,x);y0=Math.min(y0,y);y1=Math.max(y1,y);
      }
    });
    const left=Math.max(0,x0),right=Math.min(1,x1),top=Math.max(0,y0),bottom=Math.min(1,y1);
    const w=right-left,h=bottom-top;
    if(w<.007||h<.012||w*h<(x1-x0)*(y1-y0)*.27||Math.max(w,h*view.h/320)<.031)return;
    labels.push([label,(left+right)*.5,(top+bottom)*.5,w,h]);
  }
  window.setup=data=>{
    view.load(data);
    const debris=Array.from({length:5},(_,i)=>({kind:'debris',id:'d'+i,vel:[2*rng()-1,2*rng()-1],pos0:[i,0]}));
    const rocks=Array.from({length:6},(_,i)=>({kind:'asteroid',id:'a'+i,vel:[1,0],pos0:[i+5,0],radius_m:18+56*rng()}));
    view.field=SFWorld.hazards(view.stage,[...debris,...rocks]);
  };
  window.capture=index=>{
    const data=view.data;
    const duration=data.nominal_duration_s;
    const t=choose([rng(),rng(),rng(),0,1,rng()*.08])*duration;
    const frame=SFScene3D.sample(data.nominal_path,t);
    const mode=choose(['chase','chase','chase','cockpit','control','control','top','free','free','cutaway']);
    if(index%4===0||!view.design){
      const design={...choose(avatars)};
      if(rng()<.15)design.primary='#'+Math.floor(rng()*16777216).toString(16).padStart(6,'0');
      view.setCraft(design,choose([1,2,2,3]));
    }
    const h=choose([168,180,200,224,260,Math.floor(135+rng()*184)]);
    canvas.style.cssText='width:320px;height:'+h+'px';
    view.resize();
    view.mode=mode;view.now=rng()*64;
    view.orbit={yaw:(rng()-.5)*5.8,pitch:(rng()-.3)*1.6,zoom:.82+rng()*1.36};
    view.camera.aspect=320/h;
    view.arrange({mode,frame},0);
    view.camera.updateMatrixWorld();
    const at=Array.from({length:11},(_,i)=>{
      if(rng()>.32)return new T.Vector3(100,0,0);
      const x=(.28+.61*rng())*(rng()<.5?-1:1);
      const v=new T.Vector3(x,.8-1.6*rng(),0).unproject(view.camera).sub(view.camera.position).normalize();
      return v.multiplyScalar(view.camera.position.length()*(i<5?.52+rng()*.26:.68+rng()*.48)).add(view.camera.position);
    });
    view.field(0,i=>at[i],[],true,false);
    view.renderer.toneMappingExposure=.87+rng()*.52;
    view.renderer.clear();view.renderer.render(view.stage,view.camera);
    vp.multiplyMatrices(view.camera.projectionMatrix,view.camera.matrixWorldInverse);
    const labels=[];
    const instance=new T.Matrix4();
    view.stage.traverseVisible(o=>{
      if(!o.isInstancedMesh)return;
      for(let j=0;j<o.count;j++){
        o.getMatrixAt(j,instance);
        box(o.material.isMeshBasicMaterial?1:0,o,labels,instance);
      }
    });
    if(view.hub)box(4,view.hub,labels);
    if(view.pad)box(3,view.pad.deck,labels);
    box(2,view.craft.root,labels);
    return {labels,mode,image:canvas.toDataURL('image/jpeg',.7+rng()*.26).split(',')[1]};
  };
}

async function main(){
  const browser=await chromium.launch({executablePath:process.env.CHROMIUM_PATH||undefined,
    args:['--enable-unsafe-swiftshader']});
  try{
    const page=await browser.newPage();
    page.on('pageerror',err=>{throw err;});
    page.on('console',m=>{if(m.type()==='error')console.error(m.text());});
    const base='http://127.0.0.1:8000';
    const {avatars}=await (await fetch(base+'/api/avatars')).json();
    const data=[];
    for(const [i,[goal_type,target]] of scenes.entries()){
      const spec={goal_type,target,seed:i+seed,skybox_theme:['realistic','nebula','dawn','stormy'][i%4]};
      const result=await fetch(base+'/api/preview',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({spec})});
      if(!result.ok)throw Error(await result.text());
      data.push(await result.json());
    }
    for(const item of ['vendor/three-bundle','js/spacecraft','js/environment','js/flight-fx','scene3d']){
      await page.addScriptTag({path:path.resolve(__dirname,'../../web/static',item+'.js')});
    }
    await page.evaluate(configure,{avatars,seed});
    fs.mkdirSync(out,{recursive:true});
    const items=[];
    let current=-1;
    for(let i=0;i<count;i++){
      const scene=Math.floor(i*data.length/count);
      if(current!==scene){
        await page.evaluate(d=>window.setup(d),data[scene]);current=scene;
      }
      const {image,labels,mode}=await page.evaluate(i=>window.capture(i),i);
      fs.writeFileSync(path.join(out,i+'.jpg'),Buffer.from(image,'base64'));
      items.push({index:i,mode,labels});
      if(i%100===0)console.log('Frame',i,'of',count,mode,labels.map(o=>o[0]));
    }
    fs.writeFileSync(path.join(out,'labels.json'),JSON.stringify({seed,items}));
  }finally{await browser.close();}
}

main().catch(e=>{console.error(e);process.exitCode=1;});
