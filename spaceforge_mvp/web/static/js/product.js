/* The server owns all prices, grants, scores and achievements. */
(() => {
  'use strict';
  const {$,el,api,button,toast,busy,confirmChange}=SF;
  const dlg=$('hub'),root=$('hubBody');
  const note=text=>el('p','small',text);
  const title=text=>el('h3','',text);
  const row=(...nodes)=>{const e=el('div','hub-row');e.append(...nodes);return e;};
  const card=(...nodes)=>{const e=el('article','hub-card');e.append(...nodes);return e;};
  const grid=()=>el('div','hub-grid');
  const tag=text=>el('span','tag',text);
  const date=timestamp=>new Date(timestamp*1000).toLocaleDateString();
  const btn=(text,action,style='secondary')=>button(text,e=>busy(e.currentTarget,'Working…',action),style);
  const link=(label,url)=>{const a=el('a','button',label);a.href=url;return a;};
  const field=(name,value='',type='text')=>{
    const wrap=el('label','hub-field',name),input=el(type==='textarea'?'textarea':'input');
    if(type!=='textarea')input.type=type;
    input.value=value;wrap.append(input);wrap.input=input;
    return wrap;
  };
  function select(label,choices,initial){
    const wrap=el('label','hub-field',label),input=el('select');
    for(const [k,v] of Object.entries(choices))input.add(new Option(v,k));
    if(initial)input.value=initial;
    wrap.append(input);wrap.input=input;return wrap;
  }
  function art(spec){
    const id=spec.avatar;
    return SFCraft.thumbnail({...SF.avatars.find(x=>x.id===id),...spec.rocket_livery,...spec.livery});
  }
  let me,selection={},request=0,paint=false;
  const money=n=>new Intl.NumberFormat('en-IN',{style:'currency',currency:me.pricing.currency}).format(n/100);
  const navigation={Flights:flights,Store:store,Create:create,Library:library,Account:account,Admin:admin};
  async function refresh(){
    me=await api('/api/me');
    $('accountEntry').textContent=me.account?'My account':'Sign in';
    $('signupEntry').hidden=!!me.account;
    $('saveMode').textContent=(me.cloud?'Cloud studio':'Local studio')+' · '+(me.account?.name||'Guest')+' · '+me.progress.xp+' XP';
    $('hubNotice').textContent=me.payment==='disabled'?'Checkout disabled':(me.payment==='sandbox'?'Local sandbox':'Stripe test mode')+' · No real payments';
    $('hubNotice').classList.toggle('test',me.payment!=='disabled');
  }
  async function open(page='Flights',...params){
    const seq=++request;
    if(!dlg.open)dlg.showModal();
    dlg.scrollTop=0;
    root.replaceChildren(el('p','loading','Loading '+page.toLowerCase()+'…'));
    try{
      await Promise.all([refresh(),SF.catalog()]);
      if(request!==seq)return;
      const pages=Object.keys(navigation).filter(k=>k!=='Admin'||['admin','moderator'].includes(me.account?.role));
      $('hubNav').replaceChildren(...pages.map(k=>{
        const item=button(k,()=>open(k),'quiet');
        if(k===page)item.setAttribute('aria-current','page');return item;
      }));
      const body=el('div','hub-stack');
      if(!me.account&&['Library','Create'].includes(page))body.append(card(title('Sign in to '+(page==='Create'?'publish':'open your library')),btn('Account',()=>open('Account'))));
      else await navigation[page](body,...params);
      if(request===seq){root.replaceChildren(body);dlg.scrollTop=0;}
    }catch(e){if(request===seq)root.replaceChildren(note(e.message),btn('Retry',()=>open(page,...params)));}
  }
  async function load(spec,extra={}){
    if(!await SF.switchAllowed())return;
    dlg.close();
    await SF.review.load({params:structuredClone(spec),provider:'preset',...extra});
  }
  function pilot(p){
    const bar=el('progress');bar.value=p.xp%100;bar.max=100;bar.setAttribute('aria-label','Progress to next level');
    const badges=row(...p.badges.map(tag));
    const circle=el('div','level',p.level);circle.style.setProperty('--progress',(p.xp%100)*3.6+'deg');
    circle.setAttribute('aria-label','Level '+p.level);
    const stats=el('div','pilot-stats');
    stats.append(title(p.rank+' · '+p.xp+' XP'),bar,note((100-p.xp%100)+' XP to level '+(p.level+1)+' · '+p.streak+' day streak'));
    const panel=card(row(circle,stats),badges);
    panel.classList.add('pilot');return panel;
  }
  async function debrief(run){
    const target=$('awards');target.hidden=true;
    if(!run.report?.verification)return;
    const id=run.id;
    target.dataset.id=id;
    try{
      const award=await api('/api/sessions/'+id+'/claim',{});
      if(target.dataset.id!==id)return;
      target.hidden=false;
      target.replaceChildren(pilot(award.progress),btn('Explore challenges',()=>open()));
      const text=award.earned?'+'+award.earned+' XP':award.awarded?award.awarded+' XP already earned':'Daily XP cap reached';
      target.prepend(title(text));
      target.classList.toggle('earned',award.earned>0);
      if(award.earned){
        const p=award.progress;
        const level=p.xp%100<award.earned?'Level '+p.level+' unlocked':'';
        toast([text,level,...award.unlocked,p.streak+' day streak'].filter(Boolean).join(' · '));
        await refresh();
      }
    }catch(e){target.hidden=false;target.replaceChildren(note(e.message));}
  }
  async function flights(body){
    const {missions}=await api('/api/campaign'),p=me.progress;
    const quests=card(title('First steps'));
    for(const [test,caption] of [['Flight logged','Open a completed report'],['Mission complete','Finish a successful flight'],['Gold paint','Earn 50 XP for gold paint']]){
      quests.append(el('p',p.badges.includes(test)?'good':'small',(p.badges.includes(test)?'✓ ':'○ ')+caption));
    }
    if(p.livery)quests.append(btn('Use gold paint on next flight',()=>{paint=true;toast('Select a flight below.');}));
    const top=grid();top.append(pilot(p),quests);
    body.append(top,title('Flight school'),note('24 attempts per challenge. Difficulty is an estimate from a reference flight. Changing flight settings makes a custom run. Only unchanged successful challenges qualify for ranking.'));
    const cards=grid();
    for(const m of missions){
      const spec=m.spec;
      const item=card(row(art(spec),tag(m.group)),title(m.name),note('Difficulty '+m.difficulty+'/100 · '+m.outcome),
        btn('Review '+m.name,()=>{if(paint)spec.rocket_livery=p.livery;paint=false;return load(spec,{challenge:m.id});}));
      cards.append(item);
    }
    body.append(cards,title('Verified flights'));
    const mode=select('Board',{global:'All pilots',friends:'Following',weekly:'Last seven days'});
    const challenge=select('Challenge',Object.fromEntries(missions.map(m=>[m.id,m.name])),'dock');
    const results=el('div','hub-stack');
    const update=async()=>{
      const res=await api('/api/leaderboard?scope='+mode.input.value+'&challenge='+encodeURIComponent(challenge.input.value));
      results.replaceChildren();
      if(!res.entries.length)results.append(note('No verified successes for this selection yet.'));
      res.entries.forEach((e,i)=>{
        const entry=row(tag('#'+(i+1)),el('b','',e.name),note((e.score/1000).toFixed(3)+' reward · '+date(e.created)));
        if(me.account&&e.owner!==me.account.id)entry.append(btn('Toggle follow',async()=>{
          const res=await api('/api/me/friends',{id:e.owner});toast(res.following?'Following pilot':'Unfollowed pilot');await update();
        },'compact'));
        results.append(entry);
      });
    };
    mode.input.onchange=challenge.input.onchange=()=>update().catch(e=>toast(e.message,'error'));
    body.append(row(mode,challenge),results);
    await update();
  }
  const kinds={mission:'Mission',avatar_skin:'Spacecraft paint',challenge:'Challenge',scenario_pack:'Scenario pack'};
  function preview(item){
    const panel=card(row(art(item.preview[0]),tag(kinds[item.kind])),title(item.title),note(item.creator+' · '+item.category+' · v'+item.version),
      note(item.description),note(item.preview[0].summary),note(item.owned?'In library':item.price_minor?money(item.price_minor):'Free'));
    return panel;
  }
  async function checkout(item,coupon=''){
    if(!me.account)return open('Account');
    const order=await api('/api/billing/checkout',{item,coupon});
    if(await confirmChange('Test checkout',money(order.amount)+' · No real payment will be made.','Continue'))location.assign(order.url);
  }
  async function store(body,key){
    if(key){
      const base='/api/listings/'+key;
      const data=await api(base);
      const panel=preview(data);
      body.append(btn('Back to store',()=>open('Store'),'quiet'),panel);
      panel.append(note(data.license+' license · '+data.tags.join(' · ')),note(data.bio));
      for(const p of data.preview)panel.append(note('Reference flight · '+p.reference+' · '+p.margin_mps+' m/s margin · Difficulty '+p.difficulty+'/100'));
      if(data.owned||!data.price_minor){
        const asset=await api(base+'/asset');
        asset.specs.forEach((spec,i)=>panel.append(btn('Open in Studio'+(asset.specs.length>1?' · '+(i+1):''),()=>{
          if(data.kind==='avatar_skin'){
            const prior=SF.player.scene?.spec||spec;
            spec={...prior,avatar:spec.avatar,rocket_livery:spec.rocket_livery};
          }
          return load(spec,{listing:key});
        },'primary')));
        const download=link('Download specification',base+'/asset');download.download=key+'.json';panel.append(download);
      }else if(me.payment!=='disabled'){
        const coupon=field('Coupon (optional)');
        panel.append(coupon,btn('Test checkout · '+money(data.price_minor),()=>checkout(key,coupon.input.value),'primary'));
      }
      body.append(title('Verified buyer reviews'));
      if(!data.reviews.length)body.append(note('No reviews yet.'));
      for(const v of data.reviews)body.append(card(tag(v.rating+'/5'),note(v.body)));
      if(data.owned&&data.owner!==me.account?.id){
        const score=select('Rating',{1:'1',2:'2',3:'3',4:'4',5:'5'}),text=field('Your review','','textarea');
        body.append(score,text,btn('Save review',async()=>{await api(base+'/reviews',{rating:+score.input.value,body:text.input.value});await open('Store',key);}));
      }
      if(me.account){
        const reason=field('Report content or request a takedown','','textarea');
        body.append(reason,btn('Send to moderators',async()=>{await api(base+'/report',{body:reason.input.value});toast('Report submitted.');}));
      }
      return;
    }
    const query=field('Search titles and descriptions'),type=select('Type',{'':'All types',...kinds}),category=field('Category');
    const filter=select('Show',{all:'All releases',free:'Free',featured:'Featured'});
    const cards=grid();
    const search=async()=>{
      const params=new URLSearchParams({q:query.input.value,kind:type.input.value,category:category.input.value,free:filter.input.value==='free',featured:filter.input.value==='featured'});
      const {listings}=await api('/api/listings?'+params);
      cards.replaceChildren();
      for(const item of listings){
        const panel=preview(item);panel.append(btn('View release',()=>open('Store',item.id)));cards.append(panel);
      }
      if(!listings.length)cards.append(note('No approved releases match your search.'));
    };
    body.append(title('Mission store'),note('Preview flight plans, community challenges and cosmetic paint. All pilots use the same physics.'),row(query,type),row(category,filter,btn('Search',search,'primary')),cards);
    await search();
  }
  async function create(body,edit){
    if(!['creator','admin'].includes(me.account.role)){
      const bio=field('Public creator profile','','textarea');
      body.append(title('Become a creator'),note('Publish only original work or material you may distribute. Use accurate titles, disclose assumptions and keep paint cosmetic. Refunds reverse creator earnings. All sales here are tests.'),
        note('Platform commission · '+me.pricing.commission_bps/100+'% of discounted price'),bio,
        btn('Accept terms and become a creator',async()=>{await api('/api/creator',{body:bio.input.value});await open('Create');},'primary'));
      return;
    }
    const {missions}=await api('/api/campaign');
    const specs=edit?structuredClone(edit.physics_spec):[document.body.dataset.view==='params'?SF.review.collect():SF.player.scene?.spec||missions[0].spec];
    const label=field('Release title',edit?.title),description=field('Description',edit?.description,'textarea');
    const type=select('Content type',kinds,edit?.kind),category=field('Category',edit?.category||'Spaceflight');
    const license=select('License',{personal:'Personal',commercial:'Commercial'},edit?.license);
    const price=field('Price in '+me.pricing.currency+' minor units · 0 is free',edit?.price_minor||0,'number');
    price.input.min=0;price.input.step=1;
    const tags=field('Tags, separated by commas',edit?.tags.join(', '));
    const previews=el('div','hub-stack');
    const display=async()=>{
      previews.replaceChildren();
      for(const spec of specs){
        const plan=await api('/api/preview',{spec});
        previews.append(card(row(art(spec),title(plan.mission.summary)),note('Reference · '+plan.feasibility.outcome+' · '+plan.feasibility.margin_mps+' m/s margin'),
          ...plan.feasibility.warnings.map(note)));
      }
    };
    const pick=select('Add to scenario pack',Object.fromEntries(missions.map(m=>[m.id,m.name])));
    const pack=row(pick,btn('Add flight',async()=>{if(specs.length<6)specs.push(missions.find(x=>x.id===pick.input.value).spec);await display();}),
      btn('Remove last',async()=>{if(specs.length>1)specs.pop();await display();}));
    type.input.onchange=()=>pack.hidden=type.input.value!=='scenario_pack';type.input.onchange();
    const save=async submit=>{
      const response=await api('/api/listings',{kind:type.input.value,title:label.input.value,description:description.input.value,category:category.input.value,
        license:license.input.value,price_minor:Number(price.input.value),tags:tags.input.value.split(',').map(x=>x.trim()).filter(Boolean),
        specs:type.input.value==='scenario_pack'?specs:[specs[0]],previous:edit?.id||'',submit});
      toast(response.status==='draft'?'Draft saved':'Sent for moderator review');await open('Library');
    };
    body.append(title(edit?'Update your release':'Publish a flight'),note('Customize a flight in Studio, then open Create to use those settings. Without a flight selected, the starting plan is First Orbit. Paint releases use only design and colors.'),
      previews,pack,row(type,license),label,description,row(category,tags),price,note('Creator share · '+(100-me.pricing.commission_bps/100)+'% before taxes. No real charges or payouts.'),
      row(btn('Save draft',()=>save(false)),btn('Submit for review',()=>save(true),'primary')));
    await display();
  }
  async function library(body){
    const data=await api('/api/library');
    const items=grid();
    body.append(title('Licensed releases'),items);
    if(!data.items.length)items.append(note('Your library is empty.'));
    for(const item of data.items){
      const panel=preview(item);panel.append(btn('Open release',()=>open('Store',item.id),'primary'));items.append(panel);
    }
    if(data.created.length)body.append(title('Creator analytics'));
    for(const x of data.created)body.append(card(row(title(x.title),tag(x.status)),note(x.reason),
      note(x.views+' views · '+x.paid+' paid · '+x.refunded+' refunded · '+x.disputed+' disputed'),btn('Edit release',()=>open('Create',x))));
    if(data.payouts.length)body.append(title('Creator share'));
    for(const p of data.payouts)body.append(note(date(p.created)+' · '+money(p.amount)+' · '+p.status));
    body.append(title('Billing history'));
    if(!data.orders.length)body.append(note('No orders.'));
    for(const order of data.orders){
      const line=row(note(date(order.created)+' · '+order.terms.title+' · '+money(order.amount)),tag(order.status));
      if(order.payment)line.append(link('Test receipt','/api/billing/receipt/'+order.id));
      body.append(line);
    }
    body.append(title('Usage and credits'),note(data.credits+' credits available'));
    for(const o of data.credit_ledger)body.append(note(date(o.created)+' · '+o.reason+' · '+o.delta+' credits · Balance '+o.balance));
    for(const o of data.usage_events.filter(e=>!e.meter.startsWith('view:')))body.append(note(date(o.created)+' · '+o.meter+' × '+o.units+' · '+o.cost+' credits'));
    for(const sub of data.subscriptions)body.append(note(sub.plan+' · '+(sub.active?'Ends '+date(sub.expiry):'Reversed')));
  }
  function accountAccess(body,initial){
    const email=field('Email','','email'),password=field('Password','','password');
    const name=field('Pilot name'),code=field('Verification code');
    email.input.autocomplete='username';email.input.maxLength=254;
    name.input.autocomplete='nickname';name.input.maxLength=60;
    code.input.autocomplete='one-time-code';code.input.spellcheck=false;
    const modes={login:'Sign in',signup:'Create account',verify:'Verify and sign in',
      forgot:'Request a code',reset:'Set new password'};
    const login=async()=>{
      await api('/api/auth/login',{email:email.input.value.trim(),password:password.input.value});
      location.reload();
    };
    function show(mode,message=''){
      const signup=mode==='signup',verify=mode==='verify',reset=mode==='reset',forgot=mode==='forgot';
      const form=el('form','hub-card account-access');
      const status=note(message),error=el('p','notice');
      status.setAttribute('role','status');error.setAttribute('role','alert');
      const action=el('button','primary',modes[mode]);action.type='submit';
      const switchTo=(text,next)=>button(text,()=>show(next),'quiet');
      const links=row();
      const address=()=>email.input.value.trim();
      const send=()=>api('/api/auth/forgot',{email:address()});
      const delivery=me.cloud?'Ask your administrator about code delivery.':
        'Local mode uses a private mail outbox. On the server, run the command below with your email and the same MAIL_OUTBOX setting.';
      const credentialRequired=!forgot&&(!verify||!password.input.value);
      email.input.required=true;
      password.input.required=true;
      password.input.autocomplete=signup||reset?'new-password':'current-password';
      password.firstChild.textContent=reset?'New password':'Password';
      code.input.value='';code.input.required=true;
      code.firstChild.textContent=reset?'Reset code':'Verification code';
      form.append(title(verify?'Verify your email':forgot?'Recover your account':reset?'Reset password':signup?'Create your pilot account':'Sign in to SpaceForge'),status);
      if(verify&&password.input.value)form.append(note(address()));
      else form.append(email);
      if(signup)form.append(name);
      if(verify||reset){
        form.append(note(delivery));
        if(!me.cloud)form.append(el('code','mail-help','python3 -m spaceforge_mvp.product.manage mail YOUR_EMAIL'));
        form.append(note('Paste only the code. It expires in 30 minutes.'),code);
      }
      if(credentialRequired)form.append(password);
      if(signup||reset)form.append(note('Use at least 10 characters and no more than 72 bytes.'));
      if(forgot)form.append(note('Verified accounts receive a password reset code. Pending accounts receive an email verification code.'));
      form.append(error,action);
      if(mode==='login'){
        links.append(switchTo('Sign up','signup'),switchTo('Forgot password?','forgot'),switchTo('Verify email','verify'));
      }else{
        links.append(switchTo('Back to sign in','login'));
        if(reset)links.append(switchTo('Use verification code','verify'));
        if(verify||reset)links.append(btn('Resend code',async()=>{
          error.textContent='';
          if(!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(address())){
            if(email.isConnected)email.input.reportValidity();
            else error.textContent='Enter a valid email address.';
            return;
          }
          try{
            await send();status.textContent='If the address is registered, a new code has been issued.';
          }catch(err){
            error.textContent=err.message;
          }
        },'quiet'));
      }
      if(me.github&&(signup||mode==='login'))form.append(link('Continue with GitHub','/api/auth/github'));
      form.append(links);
      form.onsubmit=e=>{
        e.preventDefault();
        if(action.disabled)return;
        error.textContent='';status.textContent='';
        busy(action,'Working…',async()=>{
          try{
            if(!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(address()))throw Error('Enter a valid email address.');
            if(forgot){
              await send();password.input.value='';
              return show('reset','If registered, use the code for your account. For a pending signup, choose Use verification code.');
            }
            const secret=password.input.value.trim();
            if(secret.length<10||new TextEncoder().encode(secret).length>72)
              throw Error('Use at least 10 characters and no more than 72 bytes.');
            if(signup){
              await api('/api/auth/register',{email:address(),password:secret,name:name.input.value.trim()});
              return show('verify','Account created. Enter your verification code.');
            }
            if(verify||reset){
              const token=code.input.value.trim();
              if(!/^[A-Za-z0-9_-]{43}$/.test(token))throw Error('Paste the full code without the delivery label.');
              if(reset)await api('/api/auth/reset',{token,password:secret});
              else await api('/api/auth/verify',{token});
            }
            await login();
          }catch(err){
            if(mode==='login'&&err.message==='Verify your email before signing in.')return show('verify',err.message);
            if((verify||reset)&&err.message==='Invalid credentials.'){
              password.input.value='';
              return show('login','Code accepted. Sign in with your current email and password.');
            }
            error.textContent=err.message;
          }
        });
      };
      body.replaceChildren(form);
      if(body.isConnected){dlg.scrollTop=0;(verify||reset?code:email).input.focus();}
    }
    show(initial==='signup'?'signup':'login');
  }
  async function account(body,mode){
    const user=me.account;
    if(!user)return accountAccess(body,mode);
    const name=field('Pilot name',user.name);
    body.append(row(title(user.name),tag(user.role),tag(me.plan)),note(user.email),name,row(btn('Save profile',async()=>{
      await api('/api/me/profile',{name:name.input.value});await open('Account');
    }),btn('Sign out',async()=>{await api('/api/auth/logout',{});location.reload();})));
    if(!me.cloud){
      const runId=field('Guest run ID');
      body.append(row(runId,btn('Import local run',async()=>{
        if(await confirmChange('Move this run?','This removes the run from the guest library.','Import')){
          await api('/api/me/import',{id:runId.input.value});toast('Imported into Saved runs.');
        }
      })));
    }
    body.append(title('Compute and plans'),note('Current balance · '+me.credits+' credits. Local training remains free. Limits below apply to cloud runs. Memberships are prepaid, with no automatic renewal.'));
    for(const [id,p] of Object.entries(me.pricing.plans))body.append(note(id+' · '+p.episodes+' attempts · '+p.exports+' videos per run · '+p.cloud_runs+' stored runs'+(p.hd?' · HD export':'')+(p.commercial?' · Commercial · API access':'')));
    for(const [id,cost] of Object.entries(me.pricing.meters))body.append(note(id.replaceAll('_',' ')+' · '+cost+' credits per unit'));
    if(me.payment!=='disabled')for(const [id,p] of Object.entries(me.pricing.products)){
      body.append(btn('Test '+id+' · '+money(p.amount),()=>checkout(id)));
    }
    if(me.plan==='studio'){
      const token=field('New API key');
      token.input.readOnly=true;token.input.autocomplete='off';
      body.append(btn('Rotate 30-day API key',async()=>{token.input.value=(await api('/api/me/key',{})).api_key;}),token);
    }
    body.append(row(link('Export account data','/api/me/export'),btn('Delete account',async()=>{
      if(await confirmChange('Permanently delete your account?','Runs and progress will be removed. Financial and audit records are retained.','Delete account')){
        await api('/api/me/delete',{id:user.id});location.reload();
      }
    },'danger')));
  }
  async function admin(body){
    const data=await api('/api/admin');
    const decide=async(id,action,reason='')=>{await api('/api/admin/listings/'+id,{action,reason});await open('Admin');};
    body.append(title('Review queue'));
    if(!data.pending.length)body.append(note('No submissions awaiting review.'));
    for(const x of data.pending){
      const reason=field('Decision notes');
      body.append(card(title(x.title),note(x.description),note(money(x.price_minor)+' · v'+x.version),...x.preview.map(p=>row(art(p),note(p.summary+' · '+p.reference))),
        reason,row(btn('Inspect flight',()=>load(x.physics_spec[0])),btn('Approve release',()=>decide(x.id,'approve',reason.input.value),'primary'),btn('Reject',()=>decide(x.id,'reject',reason.input.value),'danger'))));
    }
    for(const x of data.reports)body.append(card(title('Content report'),note(x.body),note(x.listing)));
    body.append(title('Published content'));
    for(const x of data.listings.filter(x=>x.status==='approved')){
      const why=field('Takedown reason');
      const line=row(note(x.title),why,btn('Withdraw',()=>decide(x.id,'takedown',why.input.value),'danger'));
      if(data.users)line.append(btn(x.featured?'Unfeature':'Feature',()=>decide(x.id,x.featured?'unfeature':'feature')));
      body.append(line);
    }
    if(!data.users)return;
    body.append(title('Orders'));
    for(const o of data.orders){
      const item=row(note(o.terms.title+' · '+money(o.amount)+' · '+o.status));
      if(o.status==='paid')item.append(btn('Refund test order',async()=>{
        if(await confirmChange('Issue a full refund?',o.terms.title+' · '+money(o.amount),'Refund')){
          await api('/api/billing/refund',{id:o.id});await open('Admin');
        }
      },'danger'));
      body.append(item);
    }
    body.append(title('Accounts'));
    for(const user of data.users){
      const entry=row(note(user.email),tag(user.role));
      if(user.role!=='admin'){
        const role=select('Role',{user:'User',creator:'Creator',moderator:'Moderator'},user.role);
        entry.append(role,btn('Set role',async()=>{await api('/api/admin/role',{id:user.id,role:role.input.value});await open('Admin');}));
      }
      body.append(entry);
    }
    const code=field('Coupon code'),percent=field('Discount %',10,'number'),uses=field('Uses',1,'number'),expiry=field('Expiry','','date');
    body.append(title('Coupons'),row(code,percent,uses,expiry),btn('Add coupon',async()=>{
      await api('/api/admin/coupons',{id:code.input.value,percent:+percent.input.value,uses:+uses.input.value,expiry:expiry.input.valueAsNumber/1000});await open('Admin');
    }));
    for(const x of data.coupons)body.append(note(x.id+' · '+x.percent+'% · '+x.uses+' left'));
    body.append(title('Creator payouts'));
    for(const x of data.payouts)body.append(note(x.owner+' · '+money(x.amount)+' · '+x.status));
    body.append(title('Audit log'));
    for(const x of data.audit_logs)body.append(note(date(x.created)+' · '+x.action+' · '+x.subject));
  }
  SF.product={debrief,selection:()=>selection,select:parsed=>{selection={challenge:parsed.challenge||'',listing:parsed.listing||''};},open};
  $('hubBtn').onclick=$('challengeBtn').onclick=()=>open();
  $('accountEntry').onclick=()=>open('Account');
  $('signupEntry').onclick=()=>open('Account','signup');
  const entry=new URLSearchParams(location.search).get('account');
  if(entry==='login'||entry==='signup'){
    history.replaceState(null,'','/');open('Account',entry);
  }else if(new URLSearchParams(location.search).get('billing')){
    history.replaceState(null,'','/');open('Library');
  }else refresh().catch(()=>{$('saveMode').textContent='Account service unavailable';});
})();
