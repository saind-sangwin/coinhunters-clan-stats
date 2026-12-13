'use strict';
window.HQ=(()=>{
  const e=element, b=button, el=(tag,cls,...children)=>{
    const n=e(tag,null,cls);n.append(...children);return n
  };
  const small=t=>e('small',t,'hq-muted'), strong=t=>e('strong',t);
  const box=(...children)=>el('section','hq-card',...children);
  const line=(...children)=>el('div','hq-line',...children);
  const note=t=>e('p',t,'hq-note');
  const num=n=>Number.isFinite(n)?n.toLocaleString('ru-RU'):'—';
  const short=n=>Number.isFinite(n)?statShort(n):'—';
  const date=t=>t?new Date(t*1000).toLocaleString('ru-RU',{day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'}):'—';
  const skills={'aegis-cold':'Защита от холода','aegis-gas':'Защита от газа','aegis-heat':'Защита от жары','aegis-radiation':'Защита от радиации','aegis-rain':'Защита от дождя','aegis-spores':'Защита от спор','aegis-storm':'Защита от бури',dominion:'Владычество',landlord:'Землевладелец',quartermaster:'Интендант',vitality:'Живучесть'};
  const roles={Leader:'Глава',Veteran:'Ветеран',Member:'Участник',Officer:'Офицер'};
  const missions={'supply-run':'Снабжение','war-chest':'Военная казна','scrap-drive':'Сбор лома'};
  const nav=[
    ['map','Земли','M3 5l6-2 6 2 6-2v16l-6 2-6-2-6 2z M9 3v16 M15 5v16'],
    ['people','Состав','M9 10a4 4 0 110-8 4 4 0 010 8z M2 21v-2a7 7 0 0114 0v2 M16 3a4 4 0 010 7 M18 13a7 7 0 014 7'],
    ['clan','Клан','M12 2L3 5v6q0 7 9 11 9-4 9-11V5z M8 11l3 3 5-6'],
    ['stats','Статистика','M3 21V3 M3 21h18 M8 16v-5 M13 16V5 M18 16V8']
  ];
  let data, opponents, nowDiff=0, page='map', version=0, filter='live', mode='sieges';
  let fighter='',team='', search='', sort='power', stat='detail', mapState={}, control;
  let fetched=0, lastOthers=0, refreshing=false, syncing=false, historyMine=true, hidden=false;
  const now=()=>Math.floor((Date.now()+nowDiff)/1000);
  const land=k=>data.lands.find(x=>x.region===k);
  const label=k=>data.points.find(p=>p.id===k)?.label||k||'Вне карты';
  const leader=z=>z.scores.find(s=>s.leader);
  const mine=z=>z.scores.find(s=>s.mine);
  const active=z=>z.status==='siege';
  const order=z=>z?.order&&(!z.order.expires||z.order.expires>now())?z.order:null;
  const group=()=>team?(opponents?.groups.find(g=>g.tag===team)?.people||[]).map(([region,name])=>({region,name})):data.people;
  const empty=t=>el('div','hq-empty',note(t));
  function pic(key){
    const img=e('img',null,'hq-pic');img.alt='';img.src='/art/locations/'+encodeURIComponent(key)+'.png';
    img.onerror=()=>img.hidden=true;return img
  }
  function select(options,value,fn,aria){
    const input=e('select',null,'hq-select');input.setAttribute('aria-label',aria);
    for(const [k,label] of options)input.add(new Option(label,k));
    input.value=value;input.onchange=()=>fn(input.value);return input
  }
  function choices(list,selected,fn){
    const bar=e('div',null,'hq-switch');
    for(const [k,title] of list){
      const button=b(title,()=>fn(k));button.setAttribute('aria-pressed',String(k===selected));bar.append(button)
    }
    return bar
  }
  function dialog(title,...children){
    const d=e('dialog',null,'hq-dialog'), close=b('×',()=>d.close(),'hq-x');
    close.setAttribute('aria-label','Закрыть');
    d.setAttribute('aria-label',title);
    d.append(el('div','hq-top',e('h2',title),close),el('div','hq-scroll',...children));
    d.onclose=()=>d.remove();document.body.append(d);d.showModal();return d
  }
  function remaining(t,brief){
    const n=Math.floor(t-now());
    if(n<=0)return brief?'…':'Ждём итог';
    const h=Math.floor(n/3600),m=Math.floor(n%3600/60);
    if(h>=24)return Math.floor(h/24)+'д '+h%24+'ч';
    if(h)return h+'ч '+m+'м';
    return m+':'+String(n%60).padStart(2,'0')
  }
  function clock(t,brief=false){
    if(!t)return small('—');
    const n=e('span',remaining(t,brief),brief?'hq-tiny':'hq-time');
    n.dataset.until=t;return n
  }
  function tick(){
    if(document.hidden)return;
    document.querySelectorAll('[data-until]').forEach(n=>{
      const t=Number(n.dataset.until),s=remaining(t,n.classList.contains('hq-tiny')||n.classList.contains('land-countdown'));
      if(s!==n.textContent)n.textContent=s
    })
  }
  function deny(text){
    hidden=true;version++;data=null;opponents=null;mapState={};tabs.hidden=true;
    document.querySelectorAll('dialog[open]').forEach(d=>d.close());
    frame('Статистика клана',text||'Откройте приложение заново для проверки доступа.');
    view.append(b('Проверить доступ',()=>location.reload(),'hq-primary'))
  }
  async function request(body){
    const r=await fetch('/api',{method:'POST',cache:'no-store',redirect:'error',headers:{'Content-Type':'application/json',Authorization:tg.initData},body:JSON.stringify(body)});
    if(r.status===401||r.status===403&&(!body.part||body.part==='overview')){deny();throw Error()}
    if(!r.ok)throw Error(String(r.status));return r.json()
  }
  const get=(part,more={})=>request({route:'hq',part,...more});
  function accept(result){
    if(hidden)return;
    if(data&&data.clan.tag!==result.clan.tag){location.reload();return}
    data=result;nowDiff=result.now*1000-Date.now();
    const name=document.querySelector('header b');name.textContent=data.clan.tag+' · '+data.clan.name;
    const warnings=[];
    if(!data.at||now()-data.at>300)warnings.push('Карта устарела · '+date(data.at));
    if(!data.rosterAt||now()-data.rosterAt>300)warnings.push('Состав · '+date(data.rosterAt));
    $('notice').textContent=warnings.join(' · ')
  }
  function navigation(){
    tabs.hidden=false;tabs.replaceChildren();
    for(const [key,text,path] of nav){
      const x=b('',()=>open(key));x.setAttribute('aria-current',String(page===key));
      const ns='http://www.w3.org/2000/svg',svg=document.createElementNS(ns,'svg'),p=document.createElementNS(ns,'path');
      svg.setAttribute('viewBox','0 0 24 24');svg.setAttribute('aria-hidden','true');p.setAttribute('d',path);
      svg.append(p);x.append(svg,e('span',text));tabs.append(x)
    }
  }
  async function refresh(){
    if(hidden||refreshing||document.hidden)return;
    refreshing=true;fetched=Date.now();
    try{
      const result=await get('overview');
      if(hidden)return;
      accept(result);
      if(page==='map'||page==='stats'&&stat==='missed')live();
      if(page==='people'&&!view.contains(document.activeElement))people();
      if(page==='stats'&&['week','impact'].includes(stat))loadWeeks();
    }catch{
      if(!hidden)$('notice').textContent=data?'Не удалось обновить штаб. Показан последний снимок.':'Данные штаба пока недоступны.'
    }finally{refreshing=false}
  }
  async function rivals(){
    if(hidden||Date.now()-lastOthers<60000)return;
    lastOthers=Date.now();
    try{opponents=await get('opponents')}catch{opponents={groups:[],missing:['позиции соперников']}}
    if(hidden)return;
    if(page==='map'&&mode==='fighter'&&control&&!view.querySelector('.map-tools')?.contains(document.activeElement))filterTools();
    if(page==='map'&&showingList)cards();
    if(panel?.d.open)panel.draw()
  }
  async function homes(){
    if(syncing||hidden||Date.now()<retryHomes||data.homesAt&&now()-data.homesAt<300)return;
    syncing=true;retryHomes=Date.now()+60000;
    try{
      let result;
      do{
        result=await get('shelters');
        if(result.pending)await new Promise(r=>setTimeout(r,2200))
      }while(result.pending&&!hidden&&!document.hidden&&['map','stats'].includes(page));
      if(!hidden&&!result.pending&&result.now>=data.now){accept(result);live()}
    }catch{if(!hidden)$('notice').textContent='Сводка по убежищам временно недоступна.'}
    finally{syncing=false;if(!hidden){paint();if(panel?.d.open)panel.draw()}}
  }
  let showingList=false, previousSelection='', selected='', query='', focusLand=false, rosterTop=0;
  let panel=null, retryHomes=0;
  const lootCache=new Map();
  const point=k=>data?.points.find(p=>p.id===k);
  const me=()=>data.people.find(p=>p.name===data.viewerName);
  const here=k=>data.people.filter(p=>p.region===k);
  const units=k=>data.apartments?.[k]||[];
  const flats=k=>units(k).reduce((n,x)=>n+x[1],0);
  const byTime=(a,b)=>(a.end||Infinity)-(b.end||Infinity);
  const byPriority=(a,b)=>(order(a)?.priority||99)-(order(b)?.priority||99)||byTime(a,b);
  const left=x=>x.used==null?'Нет точной оценки':(x.capacity-x.used)+' из '+x.capacity;
  function suggested(){
    const live=data.lands.filter(z=>active(z)&&order(z)?.priority!==-1).sort(byTime);
    const jobs=data.lands.filter(z=>order(z)?.priority>0).sort(byPriority);
    return jobs.find(z=>order(z).fighter&&order(z).fighter===data.viewerName)
      ||jobs.find(z=>!order(z).fighter)||live[0]||jobs[0]
  }
  function balance(z){
    const us=mine(z), top=leader(z);
    if(!active(z))return status(z);
    if(!us)return top?'Лидер '+top.tag:'Нет лидера';
    const next=z.scores.find(s=>!s.mine);
    if(top?.mine&&next&&us.damage>next.damage)return 'Впереди на '+short(us.damage-next.damage);
    if(top&&!top.mine&&top.damage>us.damage)return 'Отстаём на '+short(top.damage-us.damage);
    return status(z)
  }
  function briefing(){
    const host=view.querySelector('.land-brief');if(!host)return;
    const user=me(), goal=suggested();
    const personal=data.lands.filter(active).flatMap(z=>(strikes(z)?.owners||[])
      .filter(x=>x.name===user?.name&&x.used!=null&&x.capacity>x.used).map(x=>[z,x]));
    const key=goal?.region||user?.region;
    host.replaceChildren();
    if(point(key)){
      const target=order(goal);
      const title=target?(target.fighter&&target.fighter===user?.name?'Ваша цель':'Цель клана'):'Ближайшая осада';
      const row=b('',()=>showLand(key),'brief-main');
      row.append(e('span',goal?title:'Вы здесь'),strong(label(key)));
      if(goal?.end)row.append(clock(goal.end));
      host.append(row)
    }
    const more=e('div',null,'brief-more');
    if(user&&point(user.region)){
      const location=b('Вы · '+label(user.region),()=>showLand(user.region,'players'),'brief-location');
      location.title=label(user.region);more.append(location)
    }
    if(personal.length){
      const count=personal.reduce((s,[,x])=>s+x.capacity-x.used,0);
      const mine=b('≈ '+count+' уд.',()=>{
        const list=e('div');dialog('Мои удары',small('Расчётный остаток по согласованным данным осад'),list);
        for(const [z,x] of personal)list.append(b(label(z.region)+' · '+left(x),()=>{list.closest('dialog').close();showLand(z.region,'homes')},'hq-link'))
      });
      mine.setAttribute('aria-label','Мои удары из убежищ · осталось примерно '+count);more.append(mine)
    }
    const m=data.mission;
    if(m?.key){
      const task=b('',()=>open('clan'),'brief-task');
      task.append(e('span',missions[m.key]||'Задание'),strong(num(m.progressPoints)+'/'+num(m.requiredPoints)));
      more.append(task)
    }
    if(more.childElementCount)host.append(more);
    host.hidden=!host.childElementCount
  }
  function live(){
    if(!data||hidden)return;
    if(page==='map'){
      briefing();
      if(showingList)cards();else paint()
      rivals();
      if(!syncing&&Date.now()>retryHomes)homes()
    }
    if(page==='stats'&&stat==='missed'){missed();homes()}
    if(panel?.d.open)panel.draw()
  }
  function open(key){
    if(hidden||!data)return;
    if(page==='people')rosterTop=window.scrollY;
    page=key;version++;control=null;
    frame(nav.find(row=>row[0]===key)[1]);view.dataset.section=key;
    navigation();window.scrollTo(0,0);
    if(key==='map'){
      const change=choices([['map','Карта'],['list','Список']],showingList?'list':'map',k=>{
        if(showingList===(k==='list'))return;
        if(showingList)previousSelection=selected;
        showingList=k==='list';focusLand=!!selected;
        if(showingList&&selected&&selected!==previousSelection&&!filtered().some(x=>x.region===selected)){filter='all';query=''}
        open('map')
      });
      view.append(el('div','land-title',e('h2','Земли'),change),e('div',null,'land-brief'));
      briefing();
      if(showingList)sieges();else map();
      rivals();homes()
    }
    if(key==='people'){people();window.scrollTo(0,rosterTop)}
    if(key==='clan')clan();
    if(key==='stats')stats()
  }
  function groupsAt(k){
    const list=[{tag:data.clan.tag,people:data.people.map(r=>[r.region,r.name])},...(opponents?.groups||[])];
    return list.map(g=>[g.tag,g.people.filter(([region])=>region===k).map(x=>x[1])]).filter(g=>g[1].length)
  }
  function status(z){
    if(z.status==='owned')return z.mine?'Наша земля':'Владелец · '+(z.tag||'—');
    if(z.status==='free')return 'Свободна';
    if(leader(z)?.mine)return 'Мы лидируем';
    return (mine(z)?'Мы участвуем':'Урон клана не зафиксирован')+(leader(z)?' · лидер '+leader(z).tag:' · лидер не определён')
  }
  function strikes(z){
    const owners=z.strikes?.homes;
    if(!owners)return null;
    const cap=owners.reduce((s,r)=>s+r.capacity,0);
    const used=owners.some(r=>r.used==null)?null:owners.reduce((s,r)=>s+r.used,0);
    return {owners,cap:z.strikes.capacity??cap,used:'used' in z.strikes?z.strikes.used:used,missed:owners.filter(r=>r.used!=null&&r.used<r.capacity)}
  }
  const timers=new Set(['sieges']);
  function stamp(z){
    const live=active(z),free=z.status==='free',own=z.status==='owned'&&z.mine;
    const tag=live?'Осада':free?'Своб.':own?'Наша':'Занята';
    const chip=e('span',null,'land-stamp');
    chip.dataset.status=live?'siege':free?'free':own?'ours':'owned';
    chip.append(strong(tag));
    if(!free&&z.end){
      const t=e('span',remaining(z.end,true),'land-countdown');t.dataset.until=z.end;chip.append(t)
    }
    return chip
  }
  function pinMarker(pin,p){
    const k=p.id,z=land(k),job=order(z);
    const person=mode==='fighter'?group().find(x=>x.name===fighter):null;
    const chosen=(person?.region||selected)===k;
    pin.replaceChildren();
    pin.classList.toggle('land-selected',chosen);
    pin.classList.toggle('land-muted',mode==='orders'&&!job);
    pin.dataset.tone=!z?'none':z.mine||leader(z)?.mine?'us':active(z)?'war':z.status;
    const count=mode==='homes'?flats(k):here(k).length;
    const caption=mode==='homes'?'квартир':'наших';
    const flag=mode==='fighter'?(strikeBadge(z,person)||(chosen?'★':'')):mode==='orders'?(job?(job.priority<0?'⛔':'★'+job.priority):''):
      mode==='sieges'&&job?(job.priority<0?'⛔':'★'+job.priority):count;
    if(timers.has(mode)&&z&&['free','owned','siege'].includes(z.status))pin.append(stamp(z));
    if(flag){
      const marker=e('span',flag,'cw-flag');
      if(typeof flag==='string')marker.classList.add('land-star');
      marker.onclick=ev=>{
        ev.stopPropagation();showLand(k,mode==='homes'?'homes':strikeBadge(z,person)?'homes':typeof flag==='number'||person?'players':'siege')
      };
      pin.append(marker)
    }
    pin.setAttribute('aria-label',[p.label,z&&status(z),job&&badge(job.priority),
      mode==='homes'&&!data.apartments?'квартиры уточняются':caption+' '+count].filter(Boolean).join(' · '))
  }
  function filterTools(){
    const host=view.querySelector('.map-tools');
    if(!host)return;
    const layers=choices([['sieges','Осады'],['players','Игроки'],['homes','Убежища']],mode,k=>{
      mode=k;team='';fighter='';filterTools();paint();if(k==='homes')homes()
    });
    const more=b('•••',()=>{
      const d=dialog('На карте');
      const content=d.querySelector('.hq-scroll');
      for(const [k,title] of [['orders','Приказы клана'],['fighter','Найти бойца']]){
        content.append(b(title,()=>{d.close();mode=k;filterTools();paint();if(k==='fighter')center(group().find(p=>p.name===fighter)?.region,2)},'hq-link'))
      }
      content.append(note('Кнопка с часами включает статусы и таймеры для выбранного слоя. Красная метка — идёт осада, бирюзовая — свободная земля. Синяя и зелёная показывают время до освобождения чужой и нашей земли. Звезда отмечает приоритет.'),
        small('Карта · '+date(data.at)+'\nПозиции · '+date(data.rosterAt)+'\nКвартиры · '+date(data.homesAt)));
      if(opponents?.missing?.length)content.append(note('Нет данных · '+opponents.missing.join(', ')))
    },'layer-more');
    more.setAttribute('aria-label','Приказы, поиск бойца и обозначения');
    const mask=b('',()=>{
      if(timers.has(mode))timers.delete(mode);else timers.add(mode);
      mask.setAttribute('aria-pressed',String(timers.has(mode)));paint()
    },'time-mask');
    mask.title='Статусы и таймеры';mask.setAttribute('aria-label',mask.title);
    mask.setAttribute('aria-pressed',String(timers.has(mode)));mask.append(e('span'));
    layers.append(more,mask);host.replaceChildren(layers);
    if(mode==='fighter'){
      if(team&&!opponents?.groups.some(g=>g.tag===team))team='';
      const who=group();
      if(!who.some(p=>p.name===fighter))fighter=(!team&&me()?.name)||who[0]?.name||'';
      host.append(small('★ позиция · ✓ использовано · число — остаток ударов · ? нет точной оценки'));
      const locate=()=>{const q=point(group().find(x=>x.name===fighter)?.region);if(q){selected=q.id;center(q.id,2)}paint()};
      host.append(line(select([['',data.clan.tag],...(opponents?.groups||[]).map(g=>[g.tag,g.tag])],team,k=>{team=k;fighter='';filterTools();locate()},'Клан бойца'),
        select(who.map(p=>[p.name,p.name]),fighter,k=>{fighter=k;locate()},'Боец')))
    }
  }
  function center(key,zoom){
    const q=point(key);
    if(!q||!control)return;
    mapState.center={x:q.x/100,y:q.y/100};
    control.resize(zoom||mapState.scale||1,mapState.center)
  }
  function paint(){
    if(!control||showingList||page!=='map'||!view.querySelector('.land-preview'))return;
    control.draw();
    const host=view.querySelector('.land-preview');
    const goal=suggested(),person=group().find(x=>x.name===fighter);
    const k=mode==='fighter'?person?.region:selected||goal?.region||me()?.region;
    host.replaceChildren();
    if(mode==='orders'){
      const jobs=data.lands.filter(order).sort(byPriority);
      host.append(b('★ Приказы клана · '+jobs.length,()=>{filter='orders';query='';showingList=true;open('map')},'hq-link'))
    }else if(mode==='homes'&&!data.apartments){
      host.append(small(syncing?'Сверяем квартиры…':'Нет актуальных данных о квартирах'))
    }else if(!point(k))host.append(small(mode==='fighter'?'Боец вне карты':'Выберите локацию'));
    else {
      const z=land(k),n=mode==='homes'?'Квартир · '+flats(k):'Наших на месте · '+here(k).length;
      const row=b('',()=>showLand(k,mode==='fighter'?'players':mode==='homes'?'homes':'siege'),'land-row');
      row.append(pic(k),el('span','land-text',strong(label(k)),small(n)),z?.end?clock(z.end):small('Подробнее ›'));host.append(row)
    }
  }
  function map(){
    const host=e('section',null,'cw-map hq-map');
    view.append(host);
    const first=!mapState.scale;
    ClanWorld.mount(host,{
      state:mapState,title:'Земли',points:data.points,minimumWidth:88,hint:'',select:k=>showLand(k,mode==='homes'?'homes':'siege'),mark:pinMarker,
      onMapError:()=>{if(!host.isConnected)return;showingList=true;filter='all';open('map');$('notice').textContent='Карта не загрузилась. Открыт список.'},
      onReady(c){control=c}
    });
    const zoom=host.querySelector('.cw-zoom');
    zoom.prepend(host.querySelector('.cw-bar button:last-child'));
    host.querySelector('.cw-bar').remove();
    host.querySelector('.cw-modes').replaceWith(e('div',null,'map-tools'));
    host.append(e('div',null,'land-preview'));
    filterTools();paint();
    if(first){
      const goal=suggested();
      selected=selected||goal?.region||me()?.region||'';
      const ideal=Math.min(450,control.viewport.clientWidth);
      if(point(selected)){
        const width=control.world.clientWidth;
        const scale=timers.has(mode)||order(goal)||width<190?Math.max(1,ideal/width):1;
        center(selected,Math.min(3.5,Math.round(scale*4)/4));paint()
      }
    }else if(focusLand){center(selected);focusLand=false}
  }
  const filters={live:'Осады',own:'Наши',all:'Все',free:'Свободные',next:'Освобождение',orders:'Приказы'};
  function filtered(){
    const match={live:active,own:z=>z.mine||mine(z),all:()=>true,free:z=>z.status==='free',next:z=>z.status==='owned',orders:z=>order(z)};
    const q=query.trim().toLowerCase();
    return data.points.map(p=>land(p.id)||{region:p.id,scores:[],status:'special'}).filter(match[filter])
      .filter(z=>!q||[label(z.region),z.tag,...z.scores.map(x=>x.tag),...groupsAt(z.region).flatMap(x=>x[1]),...units(z.region).map(x=>x[0])].join(' ').toLowerCase().includes(q))
      .sort(filter==='orders'?byPriority:byTime)
  }
  function card(z){
    const key=z.region,job=order(z),st=strikes(z);
    const row=b('',()=>showLand(key,mode==='homes'?'homes':'siege'),'land-row');
    row.dataset.key=key;row.classList.toggle('current',selected===key);
    const title=strong((job?badge(job.priority)+' · ':'')+label(key));
    const description=[z.status==='special'?'':balance(z),'Наших · '+here(key).length];
    if(mode==='homes'&&data.apartments)description.push('Квартир · '+flats(key));
    const text=el('span','land-text',title,small(description.filter(Boolean).join(' · ')));
    if(st?.cap)text.append(small('Из убежищ · '+(st.used??'?')+' / '+st.cap+' уд.'));
    if(job)text.append(e('span',[job.fighter||'Весь клан',job.text].filter(Boolean).join(' · '),'hq-gold'));
    if(st?.missed.some(x=>x.name===data.viewerName))text.append(small('Ваши удары · ≈ '+left(st.missed.find(x=>x.name===data.viewerName))));
    row.append(pic(key),text,z.end?clock(z.end):small('›'));
    return row
  }
  function cards(){
    const list=view.querySelector('.hq-lands');if(!list)return;
    const rows=filtered();
    list.replaceChildren(...rows.map(card));
    if(!rows.length)list.append(empty(query?'Ничего не найдено.':'По этому фильтру нет территорий.'));
    view.querySelector('.hq-snapshot').textContent=filters[filter]+' · '+rows.length+'　'+(filter==='orders'?'По приоритету':filter==='free'?'': 'Сначала ближайшие');
    if(focusLand){
      const chosen=list.querySelector('.current');
      if(chosen&&chosen.getBoundingClientRect().bottom>tabs.getBoundingClientRect().top)
        chosen.scrollIntoView({block:'center'});
      focusLand=false
    }
  }
  function sieges(){
    const pick=k=>{filter=k;view.querySelector('.list-modes').replaceWith(switcher());cards()};
    function switcher(){
      const bar=choices(['live','own','all'].map(k=>[k,filters[k]]),filter,pick);
      bar.classList.add('list-modes');
      const more=b('•••',()=>{
        const d=dialog('Показать земли');
        for(const k of ['free','next','orders'])d.querySelector('.hq-scroll').append(b(filters[k],()=>{d.close();pick(k)},'hq-link'))
      },'layer-more');
      more.setAttribute('aria-label','Другие фильтры');
      more.setAttribute('aria-pressed',String(!['live','own','all'].includes(filter)));
      bar.append(more);return bar
    }
    const searchBox=e('input',null,'hq-select');searchBox.type='search';searchBox.value=query;
    searchBox.placeholder='Локация, игрок или клан';searchBox.setAttribute('aria-label',searchBox.placeholder);
    searchBox.oninput=()=>{query=searchBox.value;cards()};
    view.append(switcher(),searchBox,e('small','','hq-snapshot'),e('div',null,'hq-lands'),small('Карта · '+date(data.at)+'　Осады · '+date(data.siegeAt)));
    cards()
  }
  function showLand(key,initial='siege'){
    if(!point(key))return;
    selected=key;
    if(showingList)cards();else{paint();if(control)center(key)}
    const body=e('div',null,'land-body'),d=dialog(label(key),body);
    d.classList.add('land-sheet');
    d.querySelector('.hq-top').prepend(pic(key));
    let tab=(!land(key)&&initial==='siege')?'loot':initial;
    const content=e('section',null,'land-panel');
    const hero=e('div',null,'land-hero');
    const bar=choices([['siege',active(land(key)||{})?'Осада':'Земля'],['players','Игроки'],['homes','Убежища'],['loot','Добыча']],tab,k=>{
      tab=k;draw();d.querySelector('.hq-scroll').scrollTop=0
    });
    bar.classList.add('land-tabs');
    body.append(hero,bar,content);
    function draw(){
      if(!d.open||hidden)return;
      const z=land(key),job=order(z),st=z&&strikes(z);
      const pos=d.querySelector('.hq-scroll').scrollTop;
      const timer=z?.end?clock(z.end):small('');
      hero.replaceChildren(line(strong('Наших на месте · '+here(key).length),timer));
      if(job)hero.append(e('b',badge(job.priority)+' · '+(job.fighter||'Весь клан'),'hq-gold'));
      if(z)hero.append(note(active(z)?(mine(z)?'Урон клана · '+num(mine(z).damage):'Урон клана не зафиксирован'):status(z)));
      for(const [i,x] of [...bar.children].entries())x.setAttribute('aria-pressed',String(tab===['siege','players','homes','loot'][i]));
      content.replaceChildren();
      if(tab==='siege'){
        if(!z)content.append(note('Эта локация не участвует в осадах.'));
        else{
          if(job){
            if(job.text)content.append(note(job.text));
            if(job.expires)content.append(small('Приказ до '+date(job.expires)));
            if(job.chat)content.append(note('План из чата · '+num(job.planned)+' урона'))
          }
          if(z.end)content.append(small((active(z)?'Конец осады':'Освобождение')+' · '+date(z.end)));
          if(active(z)){
            preparation(z,content,st);content.append(strong(balance(z)));
            for(const s of z.scores)content.append(line(e('span',(s.leader?'♛ ':'')+s.tag+(s.mine?' · мы':'')),strong(num(s.damage))));
            if(!st)content.append(small(!z.strikes?'Нет совпадающего снимка участников и урона.':'Ожидаем сверку убежищ.'));
            else if(!st.cap)content.append(small('Нет учтённых убежищ для ударов.'));
            else{
              const summary=b('',()=>bar.children[2].click(),'land-hits');
              summary.append(strong('Удары из убежищ ›'));
              if(st.used!=null)summary.append(meter(st.cap-st.used,st.cap),e('span','Осталось · '+(st.cap-st.used)+' из '+st.cap+' · оценка'));
              else summary.append(small('Нет однозначной оценки остатка'));
              content.append(summary)
            }
          }
          if(data.canEdit)content.append(b(job?'Изменить приказ':'Назначить цель',()=>editOrder(z,d),'hq-primary'));
          if(z.forecast){
            const gap=Math.max(0,z.forecast.target-(mine(z)?.damage||0));
            content.append(disclosure('Ориентир · '+short(z.forecast.target),el('div','',note((active(z)?'До ориентира · '+short(gap)+'\n':'')+'Соперник · '+z.forecast.tag),
              small('Оценка по истории за 60 дней, доступу кланов и текущему урону. Запас · 1 млрд.'))))
          }
          if(z.rep!=null)content.append(small('Репутация территории · '+z.rep));
          if(z.strikes?.players?.length){
            content.append(strong('Вклад в осаду'));
            for(const x of z.strikes.players)content.append(line(e('span',x.name),strong(x.hits+' уд. · '+short(x.damage))))
          }
        }
      }
      if(tab==='players'){
        const groups=groupsAt(key);
        if(!groups.length)content.append(note('Нет отметок в доступных составах.'));
        for(const [tag,names] of groups){
          content.append(e('h3',tag+' · '+names.length));
          for(const name of names){
            const matches=tag===data.clan.tag?here(key).filter(p=>p.name===name):[];
            content.append(matches.length===1?b(name+'  ›',()=>profile(matches[0]),'land-member'):note(name+(opponents?.groups.find(g=>g.tag===tag)?.last?.[name]?' · вход '+ago(opponents.groups.find(g=>g.tag===tag).last[name]):'')))
          }
        }
        content.append(small('Учитываются наш клан, владельцы земель и участники осад. Позиции · '+date(data.rosterAt)));
        if(opponents?.missing.length)content.append(small('Нет данных · '+opponents.missing.join(', ')))
      }
      if(tab==='homes'){
        if(data.apartments){
          content.append(strong('Квартир клана · '+flats(key)));
          for(const [name,count] of units(key))content.append(line(e('span',name),strong(count+' кв.')));
          content.append(small('Сверка квартир · '+date(data.homesAt)));
          if(st?.cap){
            content.append(strong('Остаток ударов · оценка'));
            for(const x of st.owners)content.append(line(e('span',x.name),strong(left(x))));
            content.append(small('По числу попаданий и урону. Уровень квартиры влияет на число ударов. Квартиры на продаже исключены из расчёта ударов.'))
          }else if(z&&active(z))content.append(small(st?'Нет учтённых убежищ для ударов.':'Нет совпадающего снимка участников и урона.'))
        }else content.append(note(syncing?'Загружаем убежища…':'Нет актуальной сверки квартир.'),b('Проверить ещё раз',()=>{retryHomes=0;homes();draw()},'hq-link'))
      }
      if(tab==='loot')showLoot(key,content);
      d.querySelector('.hq-scroll').scrollTop=pos
    }
    panel={d,draw};
    d.addEventListener('close',()=>{if(panel?.d===d)panel=null});
    draw()
  }
  async function showLoot(key,host){
    const resultBox=e('div',null,'land-panel');host.append(resultBox);
    resultBox.append(note('Загружаем добычу…'));
    try{
      const cached=lootCache.get(key);
      if(!cached||Date.now()>cached.until)lootCache.set(key,{until:Date.now()+300000,items:request({route:'world',layer:'loot',region:key})});
      const result=await lootCache.get(key).items;
      if(!resultBox.isConnected)return;
      resultBox.replaceChildren(strong('Добыча и шансы'));
      for(const row of result.items){
        const img=e('img',null,'hq-pic');img.alt='';if(row.image)img.src=row.image;else img.hidden=true;
        resultBox.append(line(img,e('span',row.name),strong(num(row.chance)+'%')))
      }
      if(!result.items.length)resultBox.append(note('Нет таблицы добычи.'))
    }catch{
      lootCache.delete(key);
      resultBox.replaceChildren(b('Повторить запрос добычи',()=>{resultBox.remove();showLoot(key,host)},'hq-link'))
    }
  }
  function meter(value,total){
    const bar=e('i');
    bar.style.width=(total>0?Math.max(0,Math.min(100,value*100/total)):0)+'%';
    return el('div','stat-track',bar)
  }
  async function save(values,d,button,done){
    button.disabled=true;
    try{
      const result=await get('order',values);
      accept(result);const showing=d.open;d.close();if(!hidden&&showing)done()
    }catch{
      button.disabled=false;
      d.querySelector('.hq-scroll').append(note('Не удалось сохранить. Проверьте права главы и актуальность данных.'))
    }
  }
  function editOrder(z,parent){
    const old=order(z);
    const level=select([['1','1 · Главная'],['2','2 · Важная'],['3','3 · Резерв'],['-1','⛔ Не атакуем']],String(old?.priority||1),()=>{},'Приоритет');
    const member=select([['','Весь клан'],...data.people.map(p=>[p.name,p.name])],old?.fighter||'',()=>{},'Исполнитель');
    const text=e('textarea',null,'hq-select');
    text.maxLength=180;text.value=old?.text||'';text.placeholder='Задача для участников';
    const store=priority=>save({priority,region:z.region,text:text.value,fighter:member.value},d,submit,()=>{
      parent.close();live();showLand(z.region)
    });
    const submit=b('Сохранить приказ',()=>store(Number(level.value)),'hq-primary');
    const d=dialog(label(z.region),small('Приоритет'),level,small('Кому'),member,text,
      note('Виден только вашему клану в штабе. Срок действия — '+(active(z)?'до конца осады.':'24 часа.')),submit);
    if(old?.expires)d.querySelector('.hq-scroll').append(b('Снять приказ',()=>store(0),'hq-link'))
  }
  function people(){
    const input=e('input',null,'hq-select');input.type='search';input.placeholder='Боец или локация';input.value=search;
    input.setAttribute('aria-label',input.placeholder);
    const list=e('div',null,'hq-roster'),counter=small('');
    function draw(){
      const sorted=data.people.filter(p=>(p.name+' '+label(p.region)).toLowerCase().includes(search.toLowerCase().trim()))
        .sort((a,b)=>sort==='name'?a.name.localeCompare(b.name,'ru'):sort==='region'?label(a.region).localeCompare(label(b.region),'ru'):(b[sort]||0)-(a[sort]||0));
      counter.textContent='Состав · '+sorted.length+' из '+data.people.length+'　'+date(data.rosterAt);
      list.replaceChildren();
      for(const p of sorted){
        const row=b('',()=>profile(p),'hq-person');
        row.append(pic(p.region||'unknown'),el('span','hq-stack',strong((p.role==='Leader'?'♛ ':p.role==='Veteran'?'★ ':'')+p.name),small(label(p.region)+(order(land(p.region))?' · ★ Цель':''))),
          el('span','hq-stack',strong(short(p.power)),small(p.title||roles[p.role]||'—')));
        list.append(row)
      }
      if(!sorted.length)list.append(empty('Никого не нашли.'))
    }
    input.oninput=()=>{search=input.value;draw()};
    const orderBy=select([['power','Сила'],['weekly','Очки недели'],['name','Имя'],['region','Локация'],['last','Время входа']],sort,k=>{sort=k;draw()},'Сортировка');
    view.replaceChildren(line(input,orderBy),counter,list);draw()
  }
  function profile(p){
    const d=dialog(titleOf(p),box(line(pic(p.region||'unknown'),strong(label(p.region))),note((roles[p.role]||p.role||'Участник')+(p.recruit?' · Новобранец':'')),
      line(small('Сила'),strong(num(p.power))),line(small('Оружие'),strong((p.weapon||'—')+(p.level!=null?' · '+p.level:''))),
      line(small('Очки недели'),strong(num(p.weekly))),line(small('Очки за всё время'),strong(num(p.lifetime)))));
    const content=d.querySelector('.hq-scroll');
    content.append(note('Последний вход · '+ago(p.last)+'　Убежища · '+date(p.checked)));
    if(data.canEdit)content.append(syncButton(p.name));
    if(head()&&p.linked)content.append(b('Отозвать привязку',()=>{
      const c=dialog('Отозвать привязку?',strong(p.name),action('Подтвердить','unlink',()=>({name:p.name}),()=>{c.close();d.close();open('people')}))
    },'hq-link'));
    if(data.points.some(q=>q.id===p.region))content.append(b('Показать на карте',()=>{
      d.close();panel?.d.close();showingList=false;selected=p.region;mode='fighter';team='';fighter=p.name;open('map');
      center(p.region,2.5)
    },'hq-primary'));
    const details=b('Вклад за 7 дней',async()=>{
      details.disabled=true;
      try{
        const v=await request({route:'reports',view:'hq',days:7});
        if(!d.open)return;
        const matches=v.stats.rows.filter(r=>r.name===p.name);
        if(matches.length===1)memberStats(matches[0],7,statTotals(v.stats.rows));else details.textContent='Нет однозначного совпадения'
      }catch{details.textContent='Не удалось загрузить вклад'}
      finally{details.disabled=false}
    },'hq-link');content.append(details)
  }
  function clan(){
    const c=data.clan,owned=data.lands.filter(z=>z.mine).length;
    const kpis=el('div','hq-kpis');
    for(const [title,value,sub] of [['Уровень',num(c.level),num(c.xp)+' / '+num(c.xpNext)+' XP'],['Репутация',num(c.reputation)],
      ['Земли',owned+' / '+num(c.landCap)],['Состав',data.people.length+' / '+num(c.seats)],['Казна · монеты',short(c.treasuryCoins),num(c.treasuryCoins)],['Хранилище · HUNT',num(c.storageHunt)]]){
      const cell=box(small(title),strong(value));if(sub)cell.append(small(sub));kpis.append(cell)
    }

    const m=data.mission;
    if(m?.key)view.append(el('section','hq-card clan-mission',line(strong(missions[m.key]||'Задание клана'),e('b',num(m.rewardHunt)+' HUNT','hq-gold')),
      meter(m.progressPoints,m.requiredPoints),line(small(num(m.progressPoints)+' / '+num(m.requiredPoints)+' очк.'),small(m.status==='completed'?'Выполнено':'До '+date(Date.parse(m.expiresAt)/1000)))));
    view.append(kpis);clanTools();
    const levels=box();
    for(const [k,v] of Object.entries(c.skills))levels.append(line(e('span',(k===data.skill?'★ ':'')+(skills[k]||k)),strong('Ур. '+v)));
    if(head()){
      const choice=select([['','Без цели'],...Object.keys(c.skills).map(k=>[k,skills[k]||k])],data.skill||'',()=>{},'Цель развития');
      levels.append(b('Выбрать цель развития',()=>{
        const commit=b('Сохранить цель',()=>save({region:'skill',skill:choice.value},d,commit,()=>open('clan')),'hq-primary');
        const d=dialog('Цель развития',choice,note('Отметка для клана. Ресурсы не расходуются.'),commit)
      },'hq-link'))
    }
    const ranking=box(strong('Рейтинг кланов'),note('Загрузка…'));
    view.append(disclosure('Навыки · '+(skills[data.skill]||data.skill||'без цели'),levels),ranking);
    resultInto(ranking,'ranking',result=>{
      const grid=el('div','hq-table');
      const table=e('table'),head=e('tr');
      for(const k of ['#','Клан','Ур.','Реп.','Состав','Земли','Сила'])head.append(e('th',k));
      table.append(head);
      for(const r of result.rows){
        const tr=e('tr',null,r.mine?'hq-mine':'');
        for(const value of [r.rank,r.tag,r.level,num(r.reputation),r.membersCount+'/'+r.seats,r.lands+'/'+r.cap,short(r.totalPower)])tr.append(e('td',value));
        tr.title=r.name;table.append(tr)
      }
      grid.append(table);ranking.replaceChildren(strong('Рейтинг кланов'),small('По репутации · лимиты земель по уровню'),grid)
    })
  }
  async function resultInto(host,part,render){
    try{const value=await get(part);if(host.isConnected)render(value)}
    catch{host.replaceChildren(b('Повторить загрузку',()=>resultInto(host,part,render),'hq-link'))}
  }
  function switches(){
    const list=[['detail','Вклад'],['week','Неделя'],['impact','Эффективность'],['history','Захваты'],['missed','Удары']];
    list.push(['plan','Доли HUNT']);
    return choices(list,stat,k=>{stat=k;open('stats')})
  }
  function report(v){
    if(!data){
      if(v.screen==='distribution')clanBreakdown(v);else clanStatistics(v);
      view.prepend(b('Загрузить штаб',start,'hq-link'));return
    }
    if(v.screen==='distribution'){stat='plan';clanBreakdown(v)}
    else{stat='detail';clanStatistics(v);view.querySelector('.cw-launch')?.remove()}
    $('title').textContent=stat==='plan'?'Распределение HUNT':'Статистика';view.prepend(switches());navigation();window.scrollTo(0,0)
  }
  function resetTime(){
    const day=new Date(now()*1000);
    day.setUTCHours(0,0,0,0);
    day.setUTCDate(day.getUTCDate()+(8-day.getUTCDay())%7);
    if(day.getTime()+3600000<=now()*1000)day.setUTCDate(day.getUTCDate()+7);
    return 'Сброс · '+date(day.getTime()/1000)+'–'+new Date(+day+3600000).toLocaleTimeString('ru-RU',{hour:'2-digit',minute:'2-digit'})+' · местное время'
  }
  const titleOf=p=>[p.name,p.title].filter(Boolean).join(' · ');
  const head=()=>data.isLeader??data.canEdit;
  const badge=n=>n===-1?'⛔ Не атакуем':n?'★ '+n:'Без приказа';
  const ago=t=>!t?'нет данных':now()-t<3600?Math.max(0,Math.floor((now()-t)/60))+' мин назад':date(t);
  const action=(text,part,args,done,style='hq-link')=>{
    const btn=b(text,async()=>{
      btn.disabled=true;
      try{
        const response=await get(part,args());
        if(hidden)return;
        accept(response);btn.disabled=false;done()
      }catch(err){
        btn.disabled=false;btn.textContent=String(err).includes('429')?'Подождите минуту':'Не удалось · повторить'
      }
    },style);return btn
  };
  function strikeBadge(z,person){
    if(!z||!active(z)||team||!person||!data.canEdit&&(!data.verified||person.name!==data.viewerName))return '';
    const st=strikes(z);if(!st)return '?';
    const x=st.owners.find(r=>r.name===person.name);
    return !x?'':x.used==null?'?':x.used===x.capacity?'✓':String(x.capacity-x.used)
  }
  function preparation(z,host,st){
    if(st?.cap){
      host.append(line(strong('Из убежищ'),strong(st.used==null?'Неясно':st.used+' из '+st.cap+' · оценка')));
      if(data.canEdit&&st.missed.length)host.append(note('Ещё могут помочь · '+st.missed.map(x=>x.name+' ×'+(x.capacity-x.used)).join(', ')))
    }
    if(data.verified&&z.event&&z.end>now()){
      const answer=z.myAnswer||{};
      const form=box(strong('Моя готовность'),small('Ответы видит руководство. Обновлено · '+date(answer.at)));
      for(const [field,title] of [['attending','Успею'],['bomb','Бомбы'],['dynamite','Динамит']]){
        const row=line(strong(title));
        for(const v of [true,false]){
          const btn=action(v?'Да':'Нет','ready',()=>({region:z.region,event:z.event,answer:{[field]:v}}),()=>panel?.draw(),'hq-vote');
          btn.setAttribute('aria-pressed',String(answer[field]===v));row.append(btn)
        }
        form.append(row)
      }
      host.append(form)
    }
    if(data.canEdit&&z.answers){
      const list=e('div');
      for(const p of z.answers){
        const flag=k=>p[k]==null?'—':(p[k]?'да':'нет')+(now()-(p[k+'At']||p.at)>3600?'*':'');
        list.append(line(strong(p.name),small(date(p.at))),note('Успеет · '+flag('attending')+'　💣 '+flag('bomb')+'　🧨 '+flag('dynamite')))
      }
      list.append(small('— нет ответа　* ответ старше часа'));
      host.append(disclosure('Готовность · '+z.answers.length+' из '+data.people.length,list))
    }
    for(const l of z.limits||[])host.append(small(l.tag+(l.blocked?' · захват ограничен лимитом':' · при победе освободится '+label(l.release))))
  }
  function syncButton(name){
    const btn=action(name?'Обновить убежища':'Проверить все убежища','refresh',()=>({name}),async()=>{
      btn.disabled=true;
      try{
        while(data.progress?.running&&btn.isConnected&&!hidden){
          btn.textContent='Проверка · '+data.progress.done+' / '+data.progress.total;
          await new Promise(r=>setTimeout(r,2300));
          if(btn.isConnected&&!hidden)accept(await get('overview'))
        }
        if(btn.isConnected)btn.textContent=data.progress?.ok?'Обновлено · '+date(data.people.find(p=>p.name===name)?.checked||data.homesAt):'Проверка неполная'
      }catch{btn.textContent='Проверить повторно'}finally{btn.disabled=false}
    });return btn
  }
  function manage(){
    const d=dialog('Управление кланом'),host=d.querySelector('.hq-scroll');
    function done(){d.close();lastOthers=0;open('clan')}
    const tags=e('input',null,'hq-select');tags.value=(data.watch||[]).join(', ');tags.maxLength=180;
    const threshold=e('input',null,'hq-select');threshold.type='number';threshold.min='0';threshold.max='100';threshold.value=data.margin??25;
    const checkbox=e('input');checkbox.type='checkbox';checkbox.checked=data.reminders;
    host.append(box(small('Соперники · до 8 тегов через запятую'),tags,
      small('Допустимое отставание от победителя, %'),threshold,
      el('label','hq-line',checkbox,e('span','Напоминания в чат за 90, 30 и 10 минут и об освобождении земель')),
      action('Сохранить','settings',()=>({watch:tags.value.split(',').map(t=>t.trim()).filter(Boolean),margin:Number(threshold.value),reminders:checkbox.checked}),done,'hq-primary')));
    host.append(strong('Заявки на привязку'),small('Сверьте Telegram ID с участником до подтверждения.'));
    for(const r of data.requests||[]){
      const buttons=line();
      for(const ok of [true,false])buttons.append(action(ok?'Подтвердить':'Отклонить','decide',()=>({key:r.key,approve:ok}),done));
      host.append(box(strong(r.name),small((r.handle?'@'+r.handle+' · ':'')+r.tg+' · '+date(r.at)),buttons))
    }
    if(!data.requests?.length)host.append(note('Заявок нет'))
  }
  function clanTools(){
    if(data.verified===false){
      const link=box(strong('Подтвердить игровой ник'),note('Подтверждение откроет опросы и личные отметки. В чате клана доступна команда /link игровой_ник.'));
      if(data.requested)link.append(small('Ожидает подтверждения руководством'));
      else if(data.viewerName&&data.people.find(p=>p.name===data.viewerName)?.role==='Leader')link.append(small('Главе нужно отправить /link в чат клана. Заявку подтверждает владелец группы.'));
      else if(data.viewerName)link.append(action('Запросить привязку · '+data.viewerName,'bind',()=>({name:data.viewerName}),()=>open('clan')));
      view.append(link)
    }
    if(head())view.append(actionPanel());
    if(data.canEdit)view.append(syncButton());
    const rivalsBox=box(strong('Соперники'));
    for(const tag of data.watch||[]){
      const r=opponents?.groups?.find(x=>x.tag===tag),i=r?.info;
      const summary=e('div');
      if(i){
        summary.append(note('Репутация · '+num(i.reputation)+'　Опыт · '+short(i.xp)+'　Казна · '+short(i.treasuryCoins)));
        for(const [k,v] of Object.entries(r.skills||{}))summary.append(line(e('span',skills[k]||k),strong(num(v))))
      }
      const counts=new Map();for(const [k] of r?.people||[])counts.set(k,(counts.get(k)||0)+1);
      for(const [k,n] of [...counts].sort((a,b)=>b[1]-a[1]))summary.append(b(label(k)+' · '+n,()=>showLand(k,'players'),'hq-link'));
      if(!r)summary.append(small('Нет свежих данных'));
      summary.append(b('Победы и урон',()=>{
        const panel=e('div');dialog('Захваты · '+tag,panel);
        resultInto(panel,'history',({rows})=>{
          for(const row of rows.filter(x=>x.tag===tag).slice(0,40))panel.append(line(e('span',label(row.region)+' · '+date(row.at)),strong(short(row.damage))));
          if(!panel.children.length)panel.append(note('Нет записей'))
        })
      },'hq-link'));
      rivalsBox.append(disclosure(tag+' · '+(r?r.people.length+' на карте':'—'),summary))
    }
    if(data.watch?.length)view.append(rivalsBox)
  }
  function actionPanel(){return b('Управление кланом'+(data.requests?.length?' · '+data.requests.length:''),manage,'hq-link')}
  let week=0,compare=1,weekly=null,weekSerial=0;
  const day=t=>new Date(t*1000).toLocaleDateString('ru-RU',{day:'2-digit',month:'2-digit',year:'2-digit',timeZone:'UTC'});
  const period=w=>day(w.week)+' — '+day(w.week+518400);
  async function loadWeeks(){
    const host=view.querySelector('.week-results'),serial=++weekSerial;
    if(!host)return;
    if(!weekly)host.replaceChildren(note('Сверяем снимки…'));
    try{
      const result=await get('weeks',{index:week,compare});
      if(!host.isConnected||serial!==weekSerial)return;
      weekly=result;drawWeek()
    }catch{if(host.isConnected)host.replaceChildren(b('Загрузить текущую неделю',()=>{week=0;compare=1;loadWeeks()},'hq-link'))}
  }
  let missionMode=false, impactPage='players', battleFilter='all', playerSort='useful';
  const delta=n=>(n>0?'+':'')+num(n);
  const compactPeriod=w=>day(w.week).slice(0,5)+' – '+day(w.week+518400).slice(0,5);
  function datePick(periods,chosen,other=false){
    const opts=periods.flatMap((x,i)=>other&&i===week?[]:[[String(i),stat==='week'&&periods.length>1?compactPeriod(x):(i===0?'Сейчас · ':'')+period(x)]]);
    return select(opts,String(chosen),k=>{
      if(other)compare=+k;
      else{week=+k;compare=week+1<periods.length?week+1:Math.max(0,week-1);battleFilter='all'}
      weekly=null;loadWeeks()
    },other?'Неделя для сравнения':'Игровая неделя')
  }
  function weekInfo(w){
    return b(w.waiting?'Ждём сброса':!w.at?'Нет снимка':w.partial?'Неполные данные':'О неделе',()=>{
      const info=box(strong(period(w)+' · UTC'),note('Последний снимок состава · '+(w.at?date(w.at):'нет данных')));
      if(w.waiting)info.append(note('Игра ещё не подтвердила сброс очков.'));
      if(w.partial)info.append(note('Есть пропуск в наблюдениях или не удалось подтвердить границу недели. Показаны известные результаты.'));
      info.append(note('Итог берётся из последнего достоверного снимка перед сбросом. В миссиях каждый взнос относится к неделе, когда его сделали.'));
      if(!week)info.append(small(resetTime()));
      dialog('Игровая неделя',info)
    },'wk-info'+(w.partial||w.waiting?' wk-gap':''))
  }
  function taskList(tasks){
    const list=e('div',null,'wk-tasks');
    for(const t of tasks){
      const name=missions[t.key]||t.key;
      list.append(line(strong(name),strong(num(t.points)+' очк.')),small('Первый взнос за неделю · '+date(t.at)),
        small('Монеты · '+num(t.coins)+'　Предметы · '+num(t.items)))
    }
    return list
  }
  function drawWeek(){
    const host=view.querySelector('.week-results');if(!host||!weekly)return;
    const {periods,events,missions:ledger}=weekly,w=periods[week],prev=periods[compare];
    if(!w){host.replaceChildren(note('За этот период нет снимков'));return}
    host.replaceChildren();
    if(stat==='impact'){
      host.append(datePick(periods,week));impact(host,weekly.people,events,w,periods);return
    }
    const mode=choices([['all','Все очки'],['missions','Миссии']],missionMode?'missions':'all',k=>{missionMode=k==='missions';drawWeek()});
    host.append(mode);
    const current=missionMode?ledger:w, prior=missionMode?ledger?.previous:prev;
    if(!current){host.append(note('Нет сведений о взносах.'));return}
    const people=missionMode?current.people:weekly.people;
    const fields=el('div','wk-fields',el('label','',small((!week?'Сейчас':'Неделя')+' · '+new Date(w.week*1000).getUTCFullYear()),datePick(periods,week)));
    if(periods.length>1&&prev)fields.append(el('label','',small('Сравнить · '+new Date(prev.week*1000).getUTCFullYear()),datePick(periods,compare,true)));
    host.append(fields);
    const total=current.total,old=prior?.total;
    const hero=el('section','wk-summary',line(small(missionMode?'Вклад в миссии':'Очки клана'),weekInfo({...w,partial:current.partial})));
    const metrics=line(e('strong',total==null?'Нет данных':num(total)+' очк.','wk-total'));
    if(old!=null&&total!=null)metrics.append(e('b',delta(total-old)+' очк.','wk-diff'));
    hero.append(metrics);
    if(prior)hero.append(small('Для сравнения · '+(old==null?'нет данных':num(old)+' очк.'+(prior.partial?' · неполные данные':''))));
    if(missionMode){
      if(current.tasks.length){
        const totals=el('div','',small('Участники · '+num(current.count)+'　Монеты · '+num(current.coins)+'　Предметы · '+num(current.items)),taskList(current.tasks));
        hero.append(disclosure('По заданиям · '+current.tasks.length,totals))
      }
      if(current.unassigned)hero.append(small('Не удалось определить участника · '+num(current.unassigned)+' очк.'));
      if(!current.tasks.length&&total===0)hero.append(small(current.partial?'В доступной истории взносов нет.':'За неделю взносов не было.'))
    }else if(w.at)hero.append(small('Снимок · '+date(w.at)));
    host.append(hero);
    const fmt=(n,t)=>!Number.isFinite(n)?'—':statPercent?statShare(n,t):num(n);
    const list=e('section',null,'wk-table');
    host.append(line(strong(missionMode?'Взносы игроков':'Участники'),statUnits(drawWeek)),list);
    for(const p of people){
      if(p.points==null&&p.previous==null)continue;
      const row=b('',()=>{
        const info=box(line(small(period(w)),strong(fmt(p.points,total))));
        if(missionMode&&p.tasks.length)info.append(taskList(p.tasks));
        if(prev){
          info.append(line(small(period(prev)),strong(fmt(p.previous,old))));
          if(missionMode&&p.previousTasks.length)info.append(taskList(p.previousTasks))
        }
        if(p.joined)info.append(small('В клане с '+day(Date.parse(p.joined)/1000)));
        dialog(titleOf(p),info)
      },'hq-week');
      const diff=p.points!=null&&p.previous!=null?p.points-p.previous:null;
      const bar=e('i');bar.style.width=(total?100*(p.points||0)/total:0)+'%';
      row.append(line(e('span',titleOf(p)),strong(fmt(p.points,total))),el('div','stat-track',bar));
      if(prev)row.append(small('Сравнение · '+fmt(p.previous,old)+(diff==null?'':'　'+delta(diff)+' очк.')));
      list.append(row)
    }
    if(!list.children.length)list.remove()
  }
  const categories=[['useful','Полезный'],['other','Прочий'],['unknown','Неясно']];
  const efficiency=p=>p.damage?(p.unknown===p.damage?'—':(p.unknown?'от ':'')+statShare(p.useful,p.damage)):'—';
  function meter(p){
    const track=e('div',null,'eff-track');
    track.setAttribute('role','img');
    track.setAttribute('aria-label',categories.map(([key,title])=>title+' '+num(p[key]||0)).join(', '));
    for(const [key] of categories){
      if(!p[key]||!p.damage)continue;
      const piece=e('i',null,'eff-'+key);
      piece.style.width=100*p[key]/p.damage+'%';track.append(piece)
    }
    return track
  }
  function legend(p){
    return el('div','eff-legend',...categories.map(([key,title])=>el('div','',
      el('span','',e('i',null,'eff-'+key),title),strong(short(p[key]||0)))))
  }
  function impact(host,people,events,w,periods){
    const results=people.filter(x=>x.damage>0);
    const sums={damage:0,useful:0,unknown:0,other:0};
    for(const p of results)for(const k of Object.keys(sums))sums[k]+=p[k]||0;
    const wins=events.filter(z=>z.won===true).length;
    const losses=events.filter(z=>z.won===false&&z.damage>0).length;
    const explain=()=>{
      const rules=box(strong('Полезный урон'),note('Приказы ① и ②, победы и борьба с отставанием до '+data.margin+'% от урона победителя. Один удар учитывается один раз.'),
        strong('Прочий'),note('Урон вне этих условий при известном приказе и результате.'),
        strong('Неясно'),note('Не хватает данных о приказе или результате, либо осада пересекла границу недели. «От» означает минимальную подтверждённую долю, прочерк — оценка пока невозможна.'),
        small('Всего урона · '+num(sums.damage)),...categories.map(([k,title])=>line(small(title),strong(num(sums[k])))),
        small('Очки недели · '+num(w.total)+'　Снимок · '+(w.at?date(w.at):'—')));
      dialog('Как считается доля',rules)
    };
    const hero=el('section','wk-summary eff-hero',line(small('Доля полезного урона'),weekInfo(w)));
    const ratio=b((sums.damage&&sums.unknown===sums.damage?'Нет оценки':efficiency(sums))+'  ⓘ',explain,'eff-ratio');ratio.setAttribute('aria-label','Как считается доля · '+efficiency(sums));
    hero.append(line(ratio,small('Всего · '+short(sums.damage))),meter(sums),legend(sums));
    const summary=b('',()=>{impactPage='events';battleFilter='all';drawWeek()},'eff-score');
    summary.append(strong('Осады · '+events.length),e('span','Победы '+wins),e('span','Поражения '+losses),e('span','›'));
    hero.append(summary);
    if(events.length>wins+losses)hero.append(small('Без урона или итога · '+(events.length-wins-losses)));
    host.append(hero);
    const sections=[['players','Бойцы'],['events','Осады']];
    if(data.canEdit)sections.push(['tools','Анализ']);
    if(!data.canEdit&&impactPage==='tools')impactPage='players';
    host.append(choices(sections,impactPage,k=>{impactPage=k;drawWeek()}));
    if(impactPage==='tools'){leadReports(host,people,w,periods);return}
    const list=e('section',null,'wk-table');let limit=8;
    function more(rows,render){
      const draw=()=>{
        list.replaceChildren();
        for(const row of rows.slice(0,limit))list.append(render(row));
        if(rows.length>limit)list.append(b('Показать ещё · '+(rows.length-limit),()=>{limit+=8;draw()},'hq-link'));
        if(!rows.length)list.append(note('Нет результатов за этот период.'))
      };draw()
    }
    function result(z){return z.won===true?'Победа':z.place?'Место '+z.place:z.damage===0?'Без урона':'Нет итога'}
    function siege(z){
      const info=box(line(pic(z.region),strong(result(z)),small(date(z.end))),
        line(small('Урон клана'),strong(num(z.damage))),line(small('Победитель'),strong(z.winner||'—')),
        line(small('Отставание'),strong(z.gap==null?'—':statShare(z.gap,1))));
      if(z.changes.length){
        info.append(strong('На финише · '+badge(z.changes.at(-1)[1])));
        for(const [at,prio,text,who] of z.changes)info.append(note(date(at)+' · '+[badge(prio),text,who].filter(Boolean).join(' · ')))
      }else info.append(small('История приказов отсутствует'));
      const rows=results.map(p=>[p,p.rows.find(a=>a.at===z.end&&a.region===z.region)]).filter(([,r])=>r).sort((a,b)=>b[1].damage-a[1].damage);
      if(rows.length)info.append(strong('Вклад бойцов'));
      for(const [p,r] of rows)info.append(line(e('span',p.name),strong(num(r.damage))));
      dialog(label(z.region),info)
    }
    function player(p){
      const info=box(line(strong('Полезный урон'),strong(efficiency(p))),meter(p),
        ...categories.map(([key,title])=>line(small(title),strong(num(p[key])))),
        line(small('Всего'),strong(num(p.damage))),line(small('Очки недели'),strong(num(p.points))));
      if(data.canEdit)info.append(line(small('Со всеми вторыми местами'),strong(num(p.wide))));
      if(flag(p))info.append(note('На проверку · весь урон по одной неприоритетной земле'));
      info.append(strong('По осадам'));
      for(const r of p.rows){
        const z=events.find(x=>x.end===r.at&&x.region===r.region);
        const part=el('div','eff-detail',line(e('span',label(r.region)),strong(short(r.damage))),
          small(date(r.at)+' · '+(z?result(z)+' · ':'')+'Удары '+num(r.hits)),meter(r),
          small(categories.filter(([k])=>r[k]).map(([k,t])=>t+' '+num(r[k])).join(' · ')));
        info.append(part)
      }
      dialog(titleOf(p),info)
    }
    function flag(p){return data.canEdit&&!w.partial&&p.other===p.damage&&new Set(p.rows.map(r=>r.region)).size===1}
    if(impactPage==='events'){
      const groups=[['all','Все осады'],['won','Победы'],['lost','Поражения'],['rest','Прочие']];
      const rows=events.filter(z=>battleFilter==='all'||battleFilter===(z.won===true?'won':z.won===false&&z.damage>0?'lost':'rest'));
      host.append(line(strong('Журнал · '+rows.length),select(groups,battleFilter,k=>{battleFilter=k;drawWeek()},'Итог осады')),list);
      more(rows,z=>{
        const btn=b('',()=>siege(z),'eff-row');
        btn.append(pic(z.region),el('div','eff-name',strong(label(z.region)),small(date(z.end)+' · '+short(z.damage))),e('b',result(z),z.won?'eff-win':''),e('span','›'));
        return btn
      });return
    }
    const options=[['useful','Полезный урон'],['damage','Весь урон'],['ratio','Доля полезного']];
    const score=p=>playerSort==='ratio'?(p.unknown===p.damage?-1:p.useful/p.damage):p[playerSort];
    results.sort((a,b)=>score(b)-score(a)||b.damage-a.damage||a.name.localeCompare(b.name));
    host.append(line(strong('Бойцы · '+results.length),select(options,playerSort,k=>{playerSort=k;drawWeek()},'Сортировка бойцов')),list);
    more(results,p=>{
      const btn=b('',()=>player(p),'eff-row');
      const name=el('div','eff-name',line(strong(p.name),small((p.unknown===p.damage?'Неясно':short(p.useful))+' из '+short(p.damage))),meter(p));
      if(flag(p))name.append(e('small','На проверку','hq-gold'));
      btn.append(name,e('b',efficiency(p),p.unknown?'eff-unsure':'eff-win'),e('span','›'));
      return btn
    })
  }
  function leadReports(host,people,w,periods){
    const list=e('div');
    const low=e('input',null,'hq-select');low.type='number';low.min='0';low.value=0;
    const roster=e('div');
    function filter(){
      roster.replaceChildren();
      for(const p of people){
        const current=data.people.find(x=>x.name===p.name);
        const reasons=[];
        if(week===0&&current?.last&&now()-current.last>3*86400)reasons.push('вход · '+date(current.last));
        if(p.points!=null&&p.points<=Number(low.value))reasons.push(num(p.points)+' очк.');
        if(reasons.length)roster.append(line(strong(titleOf(p)),small(reasons.join(' · ')+(Date.parse(p.joined)/1000>w.start?' · новичок':''))))
      }
      if(!roster.children.length)roster.append(note('Совпадений нет'))
    }
    low.oninput=filter;filter();list.append(small('Очков не больше указанного или последний вход больше 3 суток назад для текущей недели'),low,roster);
    host.append(disclosure('Низкая активность',list));
    const calc=e('div');
    const money=(p,k)=>p.at?num(p.income?.[k]||0):'—';
    for(const [key,title] of [['hunt','HUNT'],['reputation','Репутация']]){
      const full=periods.slice(1).filter(x=>x.at&&!x.partial).map(x=>x.income?.[key]||0);
      calc.append(line(strong(title),strong(money(w,key))),small('Земли · '+money(w,'land-yield-'+key)+'　Задания · '+money(w,'mission-completed-'+key)));
      if(full.length)calc.append(note('В среднем · '+num(Math.round(100*full.reduce((a,b)=>a+b,0)/full.length)/100)+'　Лучший итог · '+num(Math.max(...full))+'　Недель · '+full.length))
    }
    const cap=data.clan.landCap;
    if(data.yieldInterval&&cap&&data.tiers?.length>=cap&&data.yieldHunt){
      const ticks=Math.floor(604800000/data.yieldInterval);
      calc.append(note('Ориентир при непрерывном удержании '+cap+' лучших земель за 7 дней · '+num(ticks*cap*data.yieldHunt)+' HUNT и '+num(ticks*data.tiers.slice(0,cap).reduce((a,b)=>a+b,0))+' базовой репутации. Без перерывов, заданий и бонусов.'))
    }
    host.append(disclosure('Доход клана',calc));
    if(!head())return;
    const field=(title,value)=>{
      const x=e('input',null,'hq-select');x.type='number';x.min=0;x.value=value;x.setAttribute('aria-label',title);return x
    };
    const bank=field('Банк HUNT',w.income?.['land-yield-hunt']||0),limit=field('Потолок на игрока',0),threshold=field('Порог клана',0),points=field('Порог очков',0),percent=field('Доля полезного урона',0);
    const selectTitle=select([['','Все титулы'],...Array.from(new Set(people.map(p=>p.title).filter(Boolean))).map(t=>[t,t])],'',calculate,'Титул');
    const out=e('div'),sim=e('div');
    sim.append(note('Пробный расчёт без выплат. До порога клана доли по очкам, после — по полезному урону с потолком. Ноль отключает ограничение. Неясные результаты исключены.'));
    for(const x of [bank,threshold,limit,percent,points]){
      sim.append(small(x.getAttribute('aria-label')+([limit,threshold].includes(x)?', млрд':'')),x);x.oninput=calculate
    }
    sim.append(small('К кому применить порог очков'),selectTitle,out);
    function calculate(){
      out.replaceChildren();
      if(w.partial||!w.at){out.append(note('Для моделирования нужна неделя без пропусков.'));return}
      const pool=people.filter(p=>p.points!=null&&!p.unknown&&
        (selectTitle.value&&p.title!==selectTitle.value||p.points>=+points.value)&&
        (!+percent.value||p.damage&&p.useful*100/p.damage>=+percent.value));
      const byDamage=pool.reduce((s,p)=>s+p.useful,0)>=+threshold.value*1e9;
      const weights=pool.map(p=>byDamage?Math.min(p.useful,+limit.value>0?limit.value*1e9:Infinity):p.points);
      const total=weights.reduce((a,b)=>a+b,0);
      out.append(note(!total?'Нет подходящих результатов':byDamage?'По полезному урону':'По очкам'));
      if(total)pool.forEach((p,i)=>{if(weights[i])out.append(line(strong(p.name),small((Math.max(0,bank.value)*weights[i]/total).toFixed(3)+' HUNT')))})
    }
    calculate();host.append(disclosure('Модель распределения HUNT',sim))
  }
  function planHistory(host,{cycles}){
    const day=t=>new Date(t*1000).toLocaleDateString('ru-RU',{day:'2-digit',month:'2-digit',timeZone:'Asia/Novosibirsk'});
    const menu=e('div',null,'cycle-list'),body=e('div');
    function choose(i){
      const c=cycles[i];
      for(const [j,x] of [...menu.children].entries())x.setAttribute('aria-pressed',String(i===j));
      body.replaceChildren();
      if(c.state==='missing'){
        body.append(empty('За этот период нет снимка задания.'));return
      }
      if(c.warnings.length)body.append(el('div','cycle-alert',strong('Неполные данные'),...c.warnings.map(note)));
      if(c.plan){clanBreakdown({viewer:true,screen:'distribution',breakdown:c.plan},body);return}
      if(c.state==='summary'){
        const caption=c.finished==='expired'?'Задание не выполнено':c.finished==='completed'?'Награда клана · '+num(c.paid)+' HUNT':'Итог не подтверждён';
        body.append(box(strong(c.name),note(caption)));return
      }
      const summary=box(strong(c.name),note('Собрано · '+num(c.points)+' из '+num(c.goal)+' очк.'));
      if(c.state==='active')summary.append(small('Награда за выполнение · '+num(c.reward)+' HUNT'));
      summary.append(small(c.state==='expired'?'Задание не выполнено. Награды нет.':'Распределение доступно после подтверждения награды.'));
      body.append(summary);
      if(c.people?.length){
        const rows=box(strong('Вклад в задание'));
        for(const p of c.people)rows.append(line(e('span',p.name),strong(num(p.points)+' · '+statShare(p.points,c.points))));
        body.append(rows)
      }
    }
    for(const [i,c] of cycles.entries()){
      const row=b('',()=>choose(i),'cycle-row');
      const title=c.start?day(c.start)+' – '+day(c.end):i?'Задание −'+i:'Текущее';
      const flag=c.state==='missing'?'Нет данных':c.warnings.length?'Неполные данные':
        c.state==='active'?'В процессе':c.state==='expired'?'Не выполнено':num(c.plan.total)+' HUNT';
      row.dataset.quality=['missing','expired'].includes(c.state)&&!c.warnings?.length?'none':c.warnings.length?'partial':'ok';
      row.append(el('span','',small((i?'':'Сейчас · ')+title),strong(c.name||'Задание')),e('span',flag));
      menu.append(row)
    }
    host.replaceChildren(menu,small('Границы заданий · 07:00 по Новосибирску'),body);choose(0)
  }
  function stats(){
    view.append(switches());
    if(stat==='plan'&&head()){
      const host=e('section',null,'plan-history');host.append(note('Загружаем задания…'));view.append(host);
      resultInto(host,'plans',result=>planHistory(host,result));return
    }
    if(stat==='detail'||stat==='plan'){load({route:stat==='plan'?'huntplan':'reports',days:statsDays});return}
    if(['week','impact'].includes(stat)){
      view.append(el('section','week-results'));weekly=null;loadWeeks()
    }
    if(stat==='history'){
      const list=box(note('Загружаем историю…'));view.append(list);
      resultInto(list,'history',result=>{
        let count=20;
        function draw(){
          const rows=result.rows.filter(r=>!historyMine||r.mine);
          list.replaceChildren(choices([['ours','Наши победы'],['all','Все захваты']],historyMine?'ours':'all',k=>{historyMine=k==='ours';count=20;draw()}),small('В истории игры · '+rows.length));
          for(const r of rows.slice(0,count))list.append(el('div','hq-win',pic(r.region),el('div','hq-stack',strong(label(r.region)),small(r.tag+' · '+date(r.at))),el('div','hq-stack',strong(short(r.damage)),small(num(r.hunt)+' HUNT · '+num(r.rep)+' реп.'))));
          if(count<rows.length)list.append(b('Ещё захваты',()=>{count+=20;draw()},'hq-link'));
          if(!rows.length)list.append(note('Захватов в доступной истории нет.'))
        }
        draw()
      })
    }
    if(stat==='missed'){view.append(e('div',null,'hq-missed'));missed();homes()}
  }
  function missed(){
    const host=view.querySelector('.hq-missed');if(!host)return;
    const rows=data.lands.filter(active).sort(byPriority);
    host.replaceChildren(note('Текущие осады · сначала приоритетные. Указан расчётный остаток ударов на момент сверки, без квартир на продаже.'));
    for(const z of rows){
      const st=strikes(z),target=order(z);
      const row=box(line(pic(z.region),strong((target?badge(target.priority)+' · ':'')+label(z.region)),clock(z.end)));
      if(!st)row.append(small('Пока нет согласованных данных.'));
      else{
        if(st.cap)row.append(small('Использовано · '+(st.used??'?')+' / '+st.cap+' по клану'));
        for(const p of st.owners)row.append(line(e('span',p.name),strong(p.used==null?'Неясно':(p.capacity-p.used)+' из '+p.capacity)));
        if(!st.cap)row.append(small('Нет учтённых убежищ'))
      }
      host.append(row)
    }
    if(!rows.length)host.append(empty('Сейчас нет активных осад.'));
    if(data.canEdit){
      const finish=b('Завершённые приоритетные осады',()=>{
        const list=e('div');dialog('Остатки ударов',note('За 30 дней · до 60 последних целей. Сопоставлены убежища на момент наблюдения и итоговый урон каждого бойца.'),list);
        list.append(note('Загрузка…'));
        resultInto(list,'finished',result=>{
          list.replaceChildren();
          for(const r of result.rows){
            const summary=box(strong(badge(r.priority)+' · '+label(r.region)),small('Конец · '+date(r.end)+' · убежища на '+date(r.observed)));
            if(!r.homes)summary.append(note('Нет полного итогового снимка.'));
            else if(!r.homes.length)summary.append(note('Нет учтённых убежищ.'));
            else for(const x of r.homes)summary.append(line(e('span',x.name),strong(x.used==null?'Неясно':(x.capacity-x.used)+' из '+x.capacity)));
            list.append(summary)
          }
          if(!result.rows.length)list.append(note('Нет завершённых целей. Отсчёт начинается с первой сверки приоритетной осады и убежищ в штабе.'))
        })
      },'hq-link');
      host.firstChild.after(finish)
    }
  }
  async function start(){
    document.body.classList.add('statistics-viewer','hq');
    frame('Штаб клана','Загружаем карту…');
    await refresh();
    if(hidden)return;
    if(!data){
      view.append(b('Попробовать снова',start,'hq-primary'),b('Открыть статистику',()=>load({route:'reports',days:7}),'hq-link'));return
    }
    open(page);
    setInterval(tick,1000);
    const update=()=>{if(!document.hidden&&Date.now()-fetched>=60000)refresh()};
    setInterval(update,60000);document.addEventListener('visibilitychange',update)
  }
  return {start,report,request,deny,current:()=>version}
})();
