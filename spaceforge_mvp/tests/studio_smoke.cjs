// Optional browser integration check. Run against a fresh local Studio server.
// See docs/mission_studio.md for setup. Leaves the two runs available for inspection.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require('playwright');

const out = 'runs/studio-smoke';
const desktop = {width:1440,height:900};
const mobile = {width:390,height:844};

async function main(){
  fs.mkdirSync(out,{recursive:true});
  const gpu = process.env.STUDIO_TEST_VULKAN==='1';
  const args = gpu ? ['--enable-gpu','--use-angle=vulkan','--enable-features=Vulkan','--disable-vulkan-surface']
                   : ['--enable-unsafe-swiftshader'];
  const browser = await chromium.launch({executablePath:process.env.CHROMIUM_PATH||undefined,args});
  const page = await browser.newPage({viewport:desktop});
  const errors = [], events = [], vision = [];
  page.on('pageerror',e=>errors.push(e.message));
  page.on('console',m=>{if(m.type()==='error')errors.push(m.text());});
  page.on('websocket',ws=>ws.on('framereceived',frame=>events.push(JSON.parse(frame.payload).type)));
  page.on('response',async r=>{
    if(r.url().endsWith('/api/vision/detect') && r.ok()){
      const body = await r.json().catch(()=>null);
      if(body)vision.push(body);
    }
  });
  if(process.env.STUDIO_TEST_LLM!=='1'){
    await page.route('**/api/parse',route=>route.continue({
      postData:JSON.stringify({...route.request().postDataJSON(),offline:true})
    }));
  }
  const click = selector=>page.locator(selector).first().click();
  const wait = selector=>page.locator(selector).first().waitFor({timeout:60000});
  async function screenshot(name,size=desktop){
    await page.setViewportSize(size);
    await page.evaluate(()=>window.scrollTo(0,0));
    await page.waitForTimeout(450);
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),size.width,name+' overflow');
    await page.screenshot({path:path.join(out,name+'.jpg'),quality:90});
  }
  async function download(button){
    await click('#clipTools summary');
    const pending = page.waitForEvent('download',{timeout:45000});
    await click(button);
    const item = await pending;
    const file = path.join(out,item.suggestedFilename());
    await item.saveAs(file);
    assert.ok(fs.statSync(file).size>1000,file);
    console.log('Downloaded',file);
  }
  try{
    await page.goto('http://127.0.0.1:8000');
    await screenshot('home-mobile',mobile);
    await screenshot('home');
    await click('#guideBtn');
    await page.keyboard.press('Escape');
    await page.fill('#promptInput','Dock a sleek white medium rocket with a station above Earth. Train for 12 attempts.');
    await click('#parseBtn');
    await wait('#picker .choice');
    console.log('Parser',await page.textContent('#parserTag'));
    assert.equal(await page.inputValue('#goal'),'docking');
    assert.ok(await page.locator('.choice').count()>=8);
    await click('[data-avatar="farwake"]');
    await page.fill('#episodes','12');
    await page.evaluate(()=>{
      for(const a of SF.avatars){
        for(const n of a.stage_counts){
          SF.player.renderer.setCraft(a,n);
          const craft=SF.player.renderer.craft;
          if(craft.stages.length!==n||craft.stages.some(s=>!s.body.geometry.attributes.position.count)){
            throw Error('Missing stage geometry for '+a.id);
          }
        }
      }
    });
    await click('[data-avatar="vesper"]');
    await screenshot('review-mobile',mobile);
    await screenshot('review');
    await click('#previewBtn');
    await wait('#startBtn');
    await page.selectOption('#quality','balanced');
    await click('#blueprint .cue:last-child');
    await page.waitForFunction(()=>SF.player.position===SF.player.duration);
    await click('#blueprint .cue:first-child');
    await click('[data-cam="control"]');
    await screenshot('preview');
    if(!gpu)await page.selectOption('#quality','low');
    await click('#startBtn');
    await wait('.attempt-row');
    const parent=await page.evaluate(()=>SF.player.session.id);
    await click('#visionBtn');
    await wait('#visionCanvas[data-backend="onnx"]');
    await click('#liveBtn');
    await wait('#visionCanvas[data-backend="onnx"]');
    await screenshot('feed');
    await click('#visionBtn');
    await click('#singleBtn');
    await wait('#viewReportBtn');
    assert.ok(events.includes('episode'),'missing live stream');
    assert.equal(await page.locator('.attempt-row').count(),12);
    await click('#replayBestBtn');
    await page.waitForFunction(()=>SF.player.episode.attempt===SF.player.session.best.attempt);
    await page.evaluate(()=>SF.player.seek(SF.player.duration*.25));
    for(const [i,mode] of ['chase','cockpit','cutaway','control','free','top'].entries()){
      await page.keyboard.press(String(i+1));
      await page.waitForFunction(m=>SF.player.renderer?.mode===m,mode);
      await screenshot(mode);
    }
    await click('[data-cam="chase"]');
    if(gpu){
      await page.selectOption('#quality','high');
      await screenshot('high');
      await page.selectOption('#quality','balanced');
    }
    await click('#parallelBtn');
    await page.waitForFunction(()=>SF.player.framesByPane.filter(Boolean).length===4);
    await screenshot('parallel');
    await click('#singleBtn');
    await screenshot('flight-mobile',mobile);
    await screenshot('flight-tablet',{width:768,height:1024});
    await page.setViewportSize(desktop);
    await page.selectOption('#speed','4');
    await download('#recordReplay');
    await download('#downloadAttempt');
    await click('#viewReportBtn');
    await wait('.video-card');
    await screenshot('report-mobile',mobile);
    await screenshot('report');
    console.log('Highlights',await page.locator('.video-card h4').allTextContents());
    assert.equal(await page.locator('.video-card').count(),2);
    if(await page.locator('video').count()){
      await page.locator('video').first().evaluate(v=>v.play());
      await page.waitForFunction(()=>document.querySelector('video').currentTime>0);
    }
    await click('#improveList input');
    await click('#applyImproveBtn');
    await page.waitForFunction(id=>SF.player.session?.parent_id===id,parent);
    await wait('#viewReportBtn');
    await click('#viewReportBtn');
    await wait('#compareCard');
    await screenshot('comparison');
    await page.reload();
    await click('#savedBtn');
    await wait('.saved-card');
    await screenshot('saved');
    await page.locator('.saved-card').first().getByText('Replay pilot').click();
    await wait('#studioView');
    await page.waitForFunction(()=>SF.player.episode?.frames.length>1);
    assert.equal(await page.evaluate(()=>SF.player.session.parent_id),parent);
    await click('#visionBtn');
    await page.waitForFunction(()=>SF.player.vision.boxes.length>0,null,{timeout:15000});
    await screenshot('saved-vision');
    console.log('Classes',Array.from(new Set(vision.flatMap(frame=>frame.detections.map(box=>box.label)))));
    await click('#visionBtn');
    await page.waitForTimeout(400);
    const frames=vision.length;
    await page.waitForTimeout(800);
    assert.equal(vision.length,frames,'vision continued after switching off');
    assert.ok(await page.isHidden('#stageMsg'));
    const hazards=await page.evaluate(async()=>{
      const spec={goal_type:'orbit',hazard_timeline:[
        {type:'solar_storm',start_s:40,end_s:65},
        {type:'engine_failure',start_s:60,end_s:62}
      ]};
      const player=SF.player;
      player.preview(await SF.api('/api/preview',{spec}));
      return [59.9,60,61.9,62,65].map(t=>{
        const f=player.frameAt(player.episode,t);
        return [f.flags[0],f.flags[1],f.thrust];
      });
    });
    assert.deepEqual(hazards.map(row=>row.slice(0,2)),[[0,1],[1,1],[1,1],[0,1],[0,0]]);
    assert.equal(hazards[1][2],0,'plume still firing at engine failure marker');
    // Simulate disabled graphics acceleration while reopening a saved flight.
    await page.addInitScript(()=>{
      const original=HTMLCanvasElement.prototype.getContext;
      HTMLCanvasElement.prototype.getContext=function(type,...options){
        return type==='webgl2'?null:original.call(this,type,...options);
      };
    });
    await page.reload();
    await click('#savedBtn');
    await page.locator('.saved-card').first().getByText('Replay pilot').click();
    await wait('#stageMsg');
    assert.match(await page.textContent('#stageMsg'),/WebGL 2 is unavailable/);
    assert.ok(await page.isDisabled('#visionBtn') && await page.isDisabled('#recordBtn'));
    await page.waitForFunction(()=>SF.player.position>0);
    await click('#viewReportBtn');
    await wait('.video-card');
    assert.deepEqual(errors,[]);
    console.log('Passed. Vision frames:',vision.length,'with boxes:',vision.filter(x=>x.detections.length).length);
  }catch(error){
    console.error(errors);
    await page.screenshot({path:path.join(out,'error.jpg')});
    throw error;
  }finally{await browser.close();}
}
main().catch(error=>{console.error(error);process.exitCode=1;});
