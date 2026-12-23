// Starts a fresh SQLite sandbox. Never points at an existing account or payment provider.
'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const {spawn,execFileSync}=require('node:child_process');
const {randomBytes}=require('node:crypto');
const {chromium}=require('playwright');
fs.mkdirSync("runs", {recursive:true});
const folder=fs.mkdtempSync(path.resolve('runs/product-smoke-'));
const env={...process.env,SPACEFORGE_CLOUD:'0',DATABASE_URL:'sqlite:///'+folder+'/db',
  MISSION_RUNS_DIR:folder+'/runs',MAIL_OUTBOX:folder+'/mail',PAYMENT_MODE:'sandbox',
  SANDBOX_WEBHOOK_SECRET:randomBytes(32).toString('hex'),MISSION_TRAIN_PACE:'0',PUBLIC_ORIGIN:''};
const server=spawn('python3',['-m','spaceforge_mvp.web.server','--port','18181'],{env,stdio:'inherit'});
const url='http://127.0.0.1:18181';
const errors=[];
const desktop={width:1440,height:900},mobile={width:390,height:844};
const manage=(...args)=>execFileSync('python3',['-m','spaceforge_mvp.product.manage',...args],{env});
async function main(){
  const gpu=process.env.STUDIO_TEST_VULKAN==='1';
  const browser=await chromium.launch({executablePath:process.env.CHROMIUM_PATH||undefined,args:gpu?
    ['--enable-gpu','--use-angle=vulkan','--enable-features=Vulkan','--disable-vulkan-surface']:['--enable-unsafe-swiftshader']});
  const button=(page,name)=>page.getByRole('button',{name,exact:true});
  const click=async(page,name)=>button(page,name).click();
  const nav=(page,name)=>page.locator('#hubNav').getByRole('button',{name,exact:true}).click();
  const shot=async(page,file,size=desktop)=>{
    await page.setViewportSize(size);await page.waitForTimeout(330);
    assert.ok(await page.evaluate(()=>['hub','hubBody'].every(id=>document.getElementById(id).scrollWidth<=document.getElementById(id).clientWidth+1)));
    await page.screenshot({path:path.join(folder,file+'.jpg'),quality:89});
  };
  async function login(name){
    const page=await browser.newPage({viewport:desktop});
    page.setDefaultTimeout(15000);
    page.on('pageerror',e=>errors.push(e.message));
    page.on('console',m=>{if(m.type()==='error')errors.push(m.text());});
    await page.goto(url);
    await click(page,'Sign up');
    await page.locator('#hubBody form').waitFor();
    const email=name+'@example.test';
    await page.getByLabel('Email',{exact:true}).fill(email);
    const password=randomBytes(15).toString('hex');
    await page.getByLabel('Password',{exact:true}).fill(password);
    await page.getByLabel('Pilot name').fill(name);
    await click(page,'Create account');
    await page.getByLabel('Verification code',{exact:true}).waitFor();
    assert.equal(await page.getByLabel('Password',{exact:true}).count(),0);
    const mail=fs.readdirSync(env.MAIL_OUTBOX).map(f=>JSON.parse(fs.readFileSync(path.join(env.MAIL_OUTBOX,f)))).find(m=>m.email===email);
    assert.ok(manage('mail',email.toUpperCase()).toString().includes(mail.token));
    await page.getByLabel('Verification code',{exact:true}).fill(mail.token);
    await click(page,'Verify and sign in');
    await page.locator('#saveMode').filter({hasText:name}).waitFor();
    if(name==='author'){
      await click(page,'My account');await click(page,'Sign out');
      await page.setViewportSize(mobile);
      await click(page,'Sign in');
      await page.getByLabel('Email',{exact:true}).fill(email.toUpperCase());
      const pw=page.getByLabel('Password',{exact:true});
      await pw.fill('short');await pw.press('Enter');
      await page.locator('#hubBody [role=alert]').filter({hasText:'10 characters'}).waitFor();
      await pw.fill(password);await pw.press('Enter');
      await page.locator('#saveMode').filter({hasText:name}).waitFor();
      await page.setViewportSize(desktop);
    }
    if(name==='operator')manage('admin',email);
    await click(page,'Explore');
    return page;
  }
  try{
    console.log('Evidence',folder);
    for(let i=0;i<80;i++){
      if(await fetch(url+'/ready').then(r=>r.ok).catch(()=>false))break;
      await new Promise(resolve=>setTimeout(resolve,200));
    }
    manage('seed');manage('seed');
    const seller=await login('author');
    await button(seller,'Review Dock Master').waitFor();
    await shot(seller,'missions');await shot(seller,'missions-mobile',mobile);
    await seller.setViewportSize(desktop);
    await nav(seller,'Create');
    await seller.getByLabel('Public creator profile').fill('I make planetary approach challenges.');
    await click(seller,'Accept terms and become a creator');
    await seller.getByLabel('Release title').fill('Precision in orbit');
    await seller.getByLabel('Description',{exact:true}).fill('A fixed launch exercise with 24 tries.');
    await seller.getByLabel('Price in INR',{exact:false}).fill('15000');
    await click(seller,'Submit for review');
    await seller.getByText('pending',{exact:true}).waitFor();
    console.log('Submission queued');
    const admin=await login('operator');
    await nav(admin,'Admin');await click(admin,'Approve release');
    await admin.getByText('No submissions awaiting review.').waitFor();
    const buyer=await login('buyer');
    await nav(buyer,'Store');
    await buyer.getByText('Precision in orbit',{exact:true}).waitFor();
    assert.equal(await buyer.locator('#hubBody article').count(),5);
    await shot(buyer,'store');await shot(buyer,'store-mobile',mobile);
    await buyer.setViewportSize(desktop);
    await buyer.locator('article').filter({hasText:'Precision in orbit'}).getByText('View release').click();
    await buyer.locator('#hubBody button').filter({hasText:'Test checkout'}).click();
    await click(buyer,'Continue');
    await buyer.getByText(/Confirm test payment/).click();
    await click(buyer,'Open release');await click(buyer,'Open in Studio');
    await buyer.locator('#picker .choice').first().waitFor();
    console.log('Signed payment and licensed asset verified');
    await click(buyer,'Explore');
    await click(buyer,'Review Dock Master');
    await buyer.locator('#goal').evaluate(e=>e.value);
    await buyer.locator('#hub').waitFor({state:'hidden'});
    await buyer.waitForFunction(()=>document.querySelector('#goal').value==='docking');
    await buyer.locator('#previewBtn').click();
    await buyer.locator('#startBtn').click();
    await buyer.locator('#viewReportBtn').click({timeout:75000});
    await buyer.locator('#awards .pilot').waitFor();
    await shot(buyer,'debrief');
    await click(buyer,'Explore');await buyer.locator('#hubBody').getByText('buyer',{exact:true}).waitFor();
    await nav(admin,'Admin');await click(admin,'Refund test order');await click(admin,'Refund');
    await admin.locator('#hubBody').getByText(/Precision in orbit.*refunded/).first().waitFor();
    await nav(buyer,'Library');await buyer.getByText('Your library is empty.').waitFor();
    assert.deepEqual(errors,[]);
    console.log('Passed. Verified XP, leaderboard, refund and revoked access.');
  }catch(e){
    console.error(errors);
    for(const [i,ctx] of browser.contexts().entries())await ctx.pages()[0]?.screenshot({path:path.join(folder,'error-'+i+'.jpg')});
    throw e;
  }finally{await browser.close();}
}
main().catch(e=>{console.error(e);process.exitCode=1;}).finally(()=>server.kill());
