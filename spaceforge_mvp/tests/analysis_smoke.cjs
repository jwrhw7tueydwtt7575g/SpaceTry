'use strict';
const {chromium}=require('playwright');
const fs=require('node:fs');
const assert=require('node:assert/strict');
const crypto=require('node:crypto');
async function main(){
  const out='runs/analysis-browser';
  fs.mkdirSync(out,{recursive:true});
  const browser=await chromium.launch({executablePath:process.env.CHROMIUM_PATH||undefined,args:['--enable-unsafe-swiftshader']});
  const page=await browser.newPage({viewport:{width:1440,height:900}});
  const errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  page.on('console',m=>{if(m.type()==='error')errors.push(m.text());});
  page.setDefaultTimeout(25000);
  async function shot(name){
    await page.waitForTimeout(150);
    assert.ok(await page.evaluate(()=>['analysis','aSetup','aResults','aChecks'].every(id=>{const el=document.getElementById(id);return el.scrollWidth<=el.clientWidth+1;})),name);
    await page.screenshot({path:out+'/'+name+'.jpg',quality:88});
  }
  try{
    await page.goto('http://127.0.0.1:8000');
    await page.click('#analysisBtn');
    await shot('setup');
    await page.click('#aTrials summary');
    await page.fill('#aSetup [name=samples]','4');
    await page.fill('#aSetup [name=speed_mps]','2');
    await page.selectOption('#aSetup [name=degree]','2');
    await page.click('#aRun');
    await page.waitForSelector('#aMetrics strong');
    assert.match(await page.innerText('#aDistribution'),/4 trials|\/ 4 within/);
    await shot('results');
    async function download(label){
      const ready=page.waitForEvent('download');
      await page.locator('#aFiles a').getByText(label,{exact:true}).click();
      const file=await ready;
      await file.saveAs(out+'/'+file.suggestedFilename());
      return fs.readFileSync(await file.path());
    }
    const json=await download('JSON');
    const cert=JSON.parse(await download('Certificate'));
    assert.equal(cert.sha256['report.json'],crypto.createHash('sha256').update(json).digest('hex'));
    assert.ok((await download('OEM')).toString().startsWith('CCSDS_OEM_VERS'));
    assert.match((await download('HTML')).toString(),/Not flight certification/);
    if(JSON.parse(json).pdf)assert.equal((await download('PDF')).subarray(0,4).toString(),'%PDF');
    await page.setViewportSize({width:390,height:844});
    await page.click('[data-pane=aResults]');
    await page.click('#aTrack');await shot('mobile');
    await page.click('[data-pane=aChecks]');
    await page.waitForSelector('.atest.SKIPPED');
    assert.equal(await page.locator('.atest.FAIL').count(),0);
    await shot('checks-mobile');
    await page.click('[data-pane=aSetup]');await shot('setup-mobile');
    await page.click('#aClose');
    for(const width of [320,390,535,600,950,1024,1120,1200,1280,1440]){
      await page.setViewportSize({width,height:844});
      const bounds=await page.evaluate(()=>['homeBtn','steps','analysisBtn','savedBtn'].map(id=>document.getElementById(id).getBoundingClientRect().toJSON()));
      const [brand,steps,first,last]=bounds;
      assert.ok(last.right<=width && brand.right<=first.left && (steps.top>=first.bottom || steps.right<=first.left),JSON.stringify({width,bounds}));
    }
    await page.fill('#promptInput','Dock with a station above Earth for 12 attempts.');
    await page.click('#parseBtn');await page.waitForSelector('#picker .choice');
    await page.click('#analysisBtn');
    await page.waitForFunction(()=>document.querySelector('#aOrigin').textContent.includes('From Studio'));
    assert.equal(await page.inputValue('#aSetup [name=mission]'),'dock');
    assert.deepEqual(errors,[]);
    console.log('Desktop and mobile, evidence downloads and verification passed.',cert.validation);
  }catch(e){console.error(errors,await page.textContent('#aStatus'));throw e;}
  finally{await browser.close();}
}
main().catch(e=>{console.error(e);process.exitCode=1;});
