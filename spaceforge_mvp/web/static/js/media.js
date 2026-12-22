/* Capture immediately after rendering. WebGL's drawing buffer is transient. */
(() => {
  'use strict';
  const { $,label,number,speed,altitude,pct,clock,icon,pressed,toast,save }=SF;
  const boxColor=k=>k==='rocket'?'#78e7ff':['station','landing_pad'].includes(k)?'#6affbe':'#ff9657';
  const hazard=k=>k==='asteroid'||k==='debris';

  function drawBoxes(ctx,width,height,boxes,cockpit=false){
    ctx.save();
    const size=SF.smallScreen?11:12;
    ctx.font='bold '+size+'px ui-monospace,monospace';ctx.textBaseline='middle';ctx.lineWidth=1.5;
    for(const item of boxes.slice(0,12)){
      const x=item.x*width,y=item.y*height,w=item.w*width,h=item.h*height;
      const color=boxColor(item.label);
      ctx.strokeStyle=color;ctx.fillStyle=color+'12';
      ctx.fillRect(x,y,w,h);ctx.strokeRect(x,y,w,h);
      const text=(cockpit&&hazard(item.label)?'THREAT · ':'')+item.label.replace('_',' ').toUpperCase()+' '+pct(item.confidence);
      const tw=ctx.measureText(text).width+12;
      const left=Math.max(0,Math.min(x,width-tw)),top=y>26?y-21:y;
      ctx.fillStyle='#08121cee';ctx.fillRect(left,top,tw,20);
      ctx.fillStyle=color;ctx.fillText(text,left+6,top+11);
    }
    ctx.restore();
  }
  function jpeg(canvas){
    return new Promise((resolve,reject)=>canvas.toBlob(blob=>{
      if(!blob)return reject(new Error('Frame unavailable'));
      const reader=new FileReader();
      reader.onload=()=>resolve(reader.result.split(',')[1]);reader.onerror=()=>reject(reader.error);
      reader.readAsDataURL(blob);
    },'image/jpeg',.84));
  }

  class Vision {
    constructor(){
      this.surface=document.createElement('canvas');
      this.ctx=this.surface.getContext('2d',{alpha:false});
      this.overlay=$('visionCanvas');
      this.enabled=false;this.next=0;this.clear();
      document.addEventListener('visibilitychange',()=>{if(document.hidden)this.clear();});
      $('visionBtn').onclick=()=>this.toggle();
    }
    clear(){
      this.request?.abort();this.request=null;this.boxes=[];
      delete this.overlay.dataset.backend;
      delete this.overlay.dataset.count;
      this.overlay.getContext('2d').clearRect(0,0,this.overlay.width,this.overlay.height);
      $('visionStatus').hidden=$('visionLegend').hidden=!this.enabled;
      if(this.enabled)label('visionStatus','Scanning…');
    }
    toggle(value=!this.enabled){
      this.enabled=value;this.next=0;this.clear();pressed($('visionBtn'),value);
      $('visionBtn').querySelector('span').textContent=value?'Vision on':'Vision off';
    }
    async capture(now,source,cockpit){
      if(!this.enabled||document.hidden||now<this.next||this.request)return;
      this.next=now+.25;
      const controller=this.request=new AbortController();
      const {signal}=controller;
      let timeout;
      const canvas=$('gl'), ratio=400/Math.max(canvas.width,canvas.height);
      const w=Math.max(1,Math.round(canvas.width*ratio)),h=Math.max(1,Math.round(canvas.height*ratio));
      if(this.surface.width!==w||this.surface.height!==h){
        this.surface.width=w;this.surface.height=h;
      }
      try{
        this.ctx.drawImage(canvas,0,0,w,h);
        const data=await jpeg(this.surface);
        if(signal.aborted||document.hidden||!this.enabled)return;
        // Start the network deadline after the GPU readback and JPEG encoding.
        timeout=setTimeout(()=>controller.abort(),3000);
        const result=await SF.api('/api/vision/detect',{image_jpeg_base64:data,width:w,height:h,source},{signal});
        if(signal.aborted||document.hidden||!this.enabled)return;
        // Thin fins and engine plumes can resemble faint debris. Reserve threat
        // labels for stronger detections, including in recorded onboard footage.
        this.boxes=result.detections.filter(box=>
          result.backend!=='onnx'||!hazard(box.label)||box.confidence>=.50);
        const name=result.backend==='onnx'?'AI vision':'OpenCV';
        label('visionStatus',name+' · '+this.boxes.length+' found · '+Math.round(result.inference_ms)+' ms');
        this.overlay.dataset.backend=result.backend;
        this.overlay.dataset.count=this.boxes.length;
        const width=canvas.clientWidth,height=canvas.clientHeight;
        const scale=Math.min(window.devicePixelRatio||1,2);
        this.overlay.width=Math.round(width*scale);this.overlay.height=Math.round(height*scale);
        const ctx=this.overlay.getContext('2d');
        ctx.scale(scale,scale);drawBoxes(ctx,width,height,this.boxes,cockpit);
      }catch{
        if(this.request===controller){
          this.clear();label('visionStatus','Vision unavailable');
          this.next=now+3;
        }
      }finally{
        clearTimeout(timeout);
        if(this.request===controller)this.request=null;
      }
    }
  }

  class FlightAudio {
    constructor(){
      this.enabled=false;
      $('audioBtn').onclick=()=>this.set(!this.enabled);
      document.addEventListener('visibilitychange',()=>{if(document.hidden)this.silence();});
    }
    set(value,persist=true){
      this.enabled=value;
      if(value&&!this.ctx){
        try{
          const ctx=this.ctx=new AudioContext();
          const engine=this.engine=ctx.createOscillator();
          const gain=this.gain=ctx.createGain();
          engine.type='triangle';engine.frequency.value=53;gain.gain.value=0;
          engine.connect(gain);gain.connect(ctx.destination);engine.start();
        }catch{this.enabled=false;toast('Audio is unavailable on this device.');}
      }
      if(this.enabled)this.ctx.resume().catch(()=>{this.set(false);});
      else this.silence();
      if(persist)save('audio',this.enabled);
      icon(this.enabled?'sound':'mute',$('audioBtn').firstElementChild);
      pressed($('audioBtn'),this.enabled);
    }
    silence(){
      this.power=0;
      if(this.gain)this.gain.gain.setTargetAtTime(0,this.ctx.currentTime,.04);
    }
    note(hz,end,duration,strength){
      if(!this.enabled||!this.ctx||document.hidden)return;
      const ctx=this.ctx,osc=ctx.createOscillator(),gain=ctx.createGain(),start=ctx.currentTime;
      osc.frequency.setValueAtTime(hz,start);osc.frequency.exponentialRampToValueAtTime(end,start+duration);
      gain.gain.setValueAtTime(strength,start);gain.gain.exponentialRampToValueAtTime(.0001,start+duration);
      osc.connect(gain);gain.connect(ctx.destination);osc.start();osc.stop(start+duration);
    }
    update(f,playing,finished,success){
      if(!this.enabled||!this.gain)return;
      const power=playing&&f.thrust?Math.max(.1,f.throttle??1):0;
      if(this.power!==power){
        this.gain.gain.setTargetAtTime(power*.033,this.ctx.currentTime,.08);
        this.engine.frequency.setTargetAtTime(42+power*27,this.ctx.currentTime,.06);
        if(!this.power&&power&&f.t<4)this.note(36,150,.54,.07);
        this.power=power;
      }
      if(this.health>f.health+.03)this.note(175,32,.26,.12);
      if(finished&&!this.finished){
        if(success)this.note(620,930,.44,.045);
        else this.note(137,38,.56,.08);
      }
      this.finished=finished;this.health=f.health;
    }
  }
  function download(href,filename){
    const link=document.createElement('a');
    link.href=href;link.download=filename;document.body.append(link);
    link.click();link.remove();
  }
  class Recorder {
    constructor(){
      this.supported=!!(window.MediaRecorder&&HTMLCanvasElement.prototype.captureStream);
      this.mime=this.supported&&['video/webm;codecs=vp9','video/webm;codecs=vp8','video/webm']
        .find(s=>MediaRecorder.isTypeSupported(s));
      if(!this.mime){
        for(const btn of [$('recordBtn'),$('recordReplay')]){
          btn.disabled=true;btn.title='WebM recording unavailable. Use Download video after training.';
        }
      }
    }
    begin(name,whole=false){
      if(!this.mime||this.active)return;
      const screen=$('gl'),ratio=screen.width/screen.height;
      const composition=this.surface=document.createElement('canvas');
      composition.width=2*Math.ceil(Math.min(1280,1080*ratio)/2);
      composition.height=2*Math.ceil(composition.width/ratio/2);
      this.draw=composition.getContext('2d',{alpha:false});
      try{
        const chunks=[];
        const stream=this.stream=composition.captureStream(30);
        const recorder=this.recorder=new MediaRecorder(stream,{mimeType:this.mime,videoBitsPerSecond:4700000});
        recorder.ondataavailable=event=>{if(event.data.size)chunks.push(event.data);};
        recorder.onerror=()=>{this.stop();toast('Recording stopped. Try the saved flight video.','error');};
        recorder.onstop=()=>{
          stream.getTracks().forEach(track=>track.stop());
          if(!chunks.length){toast('The recorder received no frames.','error');return;}
          const url=URL.createObjectURL(new Blob(chunks,{type:'video/webm'}));
          download(url,'spaceforge-'+name+'.webm');
          setTimeout(()=>URL.revokeObjectURL(url),60000);
          toast('Clip saved to your downloads.');
        };
        recorder.start(500);
        this.whole=whole;this.active=true;this.began=performance.now();
        $('recordBtn').querySelector('span').textContent='Stop recording';
        pressed($('recordBtn'),true);$('recordReplay').disabled=true;
        $('stage').classList.add('recording');
      }catch{
        this.stream?.getTracks().forEach(track=>track.stop());
        toast('Recording is unavailable. Saved flight videos still work.','error');
      }
    }
    stop(){
      if(!this.active)return;
      if(this.recorder.state!=='inactive')this.recorder.stop();
      this.active=false;this.whole=false;this.draw=null;this.surface=null;
      $('recordBtn').querySelector('span').textContent='Record clip';
      $('recordReplay').disabled=!this.mime;
      pressed($('recordBtn'),false);$('stage').classList.remove('recording');
    }
    composite(panes,warning,vision){
      if(!this.active)return;
      if(performance.now()-this.began>600000){this.stop();return;}
      const c=this.draw,W=this.surface.width,H=this.surface.height;
      const screen=$('gl');
      const scale=Math.min(W/screen.width,H/screen.height);
      const w=screen.width*scale,h=screen.height*scale;
      c.fillStyle='#050815';c.fillRect(0,0,W,H);
      c.save();c.translate((W-w)/2,(H-h)/2);
      c.drawImage(screen,0,0,w,h);
      if(vision.enabled)drawBoxes(c,w,h,vision.boxes,panes[0]?.mode==='cockpit');
      const multi=panes.length>1;
      const width=w/(multi?2:1),height=h/(multi?2:1);
      const size=Math.max(11,Math.min(width/40,height/21,21));
      c.font='600 '+size+'px system-ui,sans-serif';c.textBaseline='middle';
      panes.forEach((pane,i)=>{
        if(!pane)return;
        const {frame:f,episode:ep}=pane;
        c.save();c.translate((i%2)*width,Math.floor(i/2)*height);
        c.fillStyle='#070f1ace';
        c.fillRect(0,0,width,size*2.5);c.fillRect(0,height-size*2.55,width,size*2.55);
        c.fillStyle='#ffad72';c.textAlign='left';
        c.fillText((ep.attempt?'Attempt '+ep.attempt+'   '+number(ep.reward,1)+' pts':'Preview')+'   '+(f.phase||''),size,size*1.28,width*.74);
        c.fillStyle='#fff';c.textAlign='right';
        c.fillText('T+ '+clock(f.t),width-size,size*1.28);
        c.textAlign='center';
        c.fillText([f.range_m!=null?'Range '+number(f.range_m,2)+' m':altitude(f.alt),speed(f.speed),'Fuel '+pct(f.fuel),'Hull '+pct(f.health??1)].join('     '),
          width*.5,height-size*1.28,width-2*size);
        if(warning&&!multi){c.fillStyle='#ff9761';c.fillText(warning,width/2,size*3.7,width-size);}
        c.restore();
      });
      c.restore();
    }
  }
  SF.media={Vision,Recorder,FlightAudio,download};
})();
