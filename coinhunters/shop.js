(() => {
  const tg = window.Telegram?.WebApp;
  const endpoint = '/shop/api';
  const kinds = {condo:'Убежища',chip:'Чипы',box:'Сундуки'};
  const sections = {lots:'Рынок',bids:'Покупают',mine:'Мои заявки'};
  const standard = {common:'Обычные',uncommon:'Необычные',rare:'Редкие',epic:'Эпические',legendary:'Легендарные'};
  const rarities = {
    condo:{yellow:'Жёлтые',green:'Зелёные',blue:'Синие',purple:'Фиолетовые'},
    chip:standard,
    box:{...standard,wooden:'Деревянные',silver:'Серебряные',champion:'Чемпионские'},
  };
  const selected = {condo:'',chip:'',box:''};
  let picking;
  const icons = {
    shop:'M3 10v10h18V10M2 10l2-7h16l2 7a3.3 3.3 0 0 1-6.7 0 3.3 3.3 0 0 1-6.6 0A3.3 3.3 0 0 1 2 10ZM9 20v-5h6v5',
    refresh:'M21 11a9 9 0 1 0-2 7M21 4v7h-7',
    search:'M18 10a8 8 0 1 1-16 0 8 8 0 1 1 16 0ZM16 16l6 6',
    down:'M8 3v18l-5-5M13 6h8m-8 5h6m-6 5h4',
    up:'M8 21V3L3 8M13 6h4m-4 5h6m-6 5h8',
    next:'m9 6 6 6-6 6',close:'M6 6l12 12M18 6 6 18',plus:'M12 4v16M4 12h16',
    back:'m15 6-6 6 6 6',ok:'m4 13 5 5L20 6',
  };
  const svg = k => '<svg aria-hidden="true" viewBox="0 0 24 24"><path d="'+icons[k]+'"/></svg>';
  const esc = s => String(s??'').replace(/[<>&"']/g,c=>({'<':'&lt;','>':'&gt;','&':'&amp;','"':'&quot;',"'":'&#39;'}[c]));
  const $ = id => document.getElementById(id);
  const time = t => new Date(t*1000).toLocaleTimeString('ru-RU',{hour:'2-digit',minute:'2-digit'});
  const price = n => String(n).replace('.',',');
  const cash = n => '<b class="cost">'+price(n)+' <small>HUNT</small></b>';
  let data, mode='lots', kind='condo', query='', ascending=true, dialog='', choice='', target='', busy=false, timer;
  const title = () => 'Витрина';
  document.body.className='shop';
  document.body.innerHTML='<main id="shoproot"></main><dialog id="sheet" aria-labelledby="sheetname"></dialog><div id="toast" role="status" hidden></div>';
  const root=$('shoproot'), sheet=$('sheet');
  function toast(text) {
    clearTimeout(timer);
    $('toast').textContent=text;
    $('toast').hidden=false;
    timer=setTimeout(()=>$('toast').hidden=true,4200);
  }
  function fail(message) {
    if (sheet.open && $('error')) $('error').textContent=message;
    else if (data) toast(message);
    else root.innerHTML='<div class="empty">'+esc(message)+'<button data-action="refresh">Повторить</button></div>';
  }
  if (!tg?.initData) {
    root.innerHTML='<div class="empty">Откройте витрину из чата с ботом в Telegram.</div>';
    return;
  }
  tg.ready();tg.expand();
  try {tg.setHeaderColor('#12151b');tg.setBackgroundColor('#12151b');} catch {}
  async function request(body={},quiet=false) {
    if(busy) return;
    busy=true;
    document.body.classList.add('loading');
    try {
      const res=await fetch(endpoint,{method:'POST',redirect:'error',cache:'no-store',
        headers:{Authorization:tg.initData,'Content-Type':'application/json'},body:JSON.stringify(body),
        signal:AbortSignal.timeout(16000)});
      if (res.status===401) return fail('Сессия истекла. Откройте витрину заново в Telegram.');
      const json=await res.json();
      if(!res.ok) return fail(json.error || 'Не удалось обновить данные.');
      if(quiet && (sheet.open || document.activeElement?.tagName==='INPUT')) return;
      data=json;
      if(body.op==='create'){
        hide();
        mode='mine'; query='';
        const row=data.mine.find(o=>o.id===data.created);
        toast(body.lot ? (row?.waiting?'Предложение сохранено. Проверяем логин продавца.':'Предложение сохранено без уведомления.') : 'Заявка опубликована в разделе «Покупают».');
        tg.HapticFeedback?.notificationOccurred('success');
      } else if(body.op==='cancel') {
        hide();toast('Заявка снята');
      }
      paint();
      if (body.op==='create') {
        window.scrollTo(0,0);
        if(data.mine.some(o=>o.waiting)) setTimeout(()=>request({},true),5000);
      }
    } catch {
      if(!quiet) fail(body.op?'Проверьте «Мои заявки» перед повтором.':'Не удалось загрузить рынок. Проверьте соединение.');
    } finally {
      busy=false;
      document.body.classList.remove('loading');
    }
  }
  function image(sku) {
    const p=data.products[sku];
    return '<span class="art '+p.color+'"><img loading="lazy" alt="" src="'+p.icon+'"></span>';
  }
  function tabs(items,active,action){
    return Object.entries(items).map(([k,v])=>'<button data-action="'+action+'" data-value="'+k+'" aria-pressed="'+(k===active)+'">'+v+'</button>').join('');
  }
  function categories(what,action){
    return '<div class="kinds">'+tabs(kinds,what,action)+'</div>';
  }
  function rarityMenu(cat,filters,id){
    const active=filters[cat];
    const options=Object.entries({'':'Все',...rarities[cat]}).map(([key,label])=>
      '<option value="'+key+'" '+(key===active?'selected':'')+'>'+label+'</option>').join('');
    return '<label class="rarity" data-color="'+active+'"><span>Редкость</span>'+
      '<select id="'+id+'" aria-label="Редкость">'+options+'</select>'+svg('next')+'</label>';
  }
  function bindRarity(id,cat,filters,draw){
    $(id).onchange=e=>{
      filters[cat]=e.target.value;
      e.target.parentElement.dataset.color=e.target.value;
      draw();
    };
  }
  function fits(product,cat,filters){
    return product.kind===cat && (!filters[cat] || product.color===filters[cat]);
  }
  function fresh(k){
    return data.times[k] && data.now-data.times[k]<=data.fresh;
  }
  function match(sku,search,who=''){
    return (data.products[sku].label+' '+who).toLowerCase().includes(search.trim().toLowerCase().replace(/^@/,''));
  }
  function paint(){
    const stamp=data.times[kind];
    const notice=mode==='lots' ? (stamp?'Цены на '+time(stamp):'Ожидаем данные') : mode==='mine'?'Заявки действуют 7 дней':'Заявки игроков';
    root.innerHTML='<div class="top"><div class="brand">'+svg('shop')+'</div><div class="grow"><h1>'+title()+'</h1><span class="hint">'+notice+'</span></div>'+
      '<button class="icon" data-action="refresh" aria-label="Обновить">'+svg('refresh')+'</button></div>'+
      '<nav>'+tabs(sections,mode,'section')+'</nav>'+
      (mode==='mine'?'<div class="pref"><div class="grow">Уведомления продавцу<div class="hint">'+(data.login?'@'+esc(data.login)+' · по совпадению логина':'Нужен username в Telegram')+'</div></div><button class="switch" data-action="alerts" role="switch" aria-checked="'+data.enabled+'" aria-label="Уведомления продавцу"></button></div>':
      categories(kind,'kind')+'<div class="find"><label>'+svg('search')+'<input type="search" id="search" placeholder="Предмет или логин" value="'+esc(query)+'"></label></div>'+
      '<div class="filters">'+rarityMenu(kind,selected,'rarity')+'<button class="sort" data-action="sort">'+svg(ascending?'down':'up')+'Цена</button></div>')+
      (mode==='lots'&&!fresh(kind)?'<p class="warn">Данные обновляются. Встречные предложения пока недоступны.</p>':'')+
      '<div id="rows"></div><footer><button data-action="new" class="primary">'+svg('plus')+'Заявка на покупку</button><div class="hint">Все сделки проходят в игре</div></footer>';
    if($('search')){
      $('search').oninput=e=>{query=e.target.value;rows();};
      bindRarity('rarity',kind,selected,rows);
    }
    rows();
  }
  function rows(){
    if(mode==='mine'){
      $('rows').innerHTML=data.mine.map(o=>{
        const sold=o.lot && fresh(data.products[o.sku].kind) && !data.lots[o.lot];
        const status=o.waiting?'Проверяем логины…':o.sent?'Уведомлено продавцов · '+o.sent:'Без уведомления';
        return '<article><div class="line">'+image(o.sku)+'<div class="grow"><small>'+(o.lot?'Встречная цена':'Покупка · '+o.qty+' шт.')+'</small><strong>'+esc(data.products[o.sku].label)+'</strong></div>'+cash(o.price)+'</div>'+
          (o.lot?'<div class="hint">'+esc(o.seller || 'Без логина')+' · цена продавца '+price(o.ask)+' HUNT'+(sold?' · лот снят или изменён':'')+'</div>':'')+
          '<div class="between"><div class="hint">'+status+'<br>До '+new Date((o.at+604800)*1000).toLocaleDateString('ru-RU')+'</div><button data-action="remove" data-value="'+o.id+'">Снять</button></div></article>';
      }).join('') || '<div class="empty">У вас пока нет заявок.<br>Предложите свою цену на рынке или выберите предмет для покупки.</div>';
      return;
    }
    const selling=mode==='lots';
    const items=(selling?Object.entries(data.lots).map(([token,o])=>({...o,token})):data.bids)
      .filter(o=>fits(data.products[o.sku],kind,selected) && match(o.sku,query,o.seller||o.login))
      .sort((a,b)=> (ascending?1:-1)*(Number(a.price)-Number(b.price)));
    $('rows').innerHTML='<div class="count">'+(selling?'Предложения':'Заявки')+' · '+items.length+'<span>За 1 шт.</span></div>'+ (items.map(o=>{
      const who=selling?o.seller:o.login;
      const own=who && who.replace(/^@/,'').toLowerCase()===data.login;
      const label=selling?(own?'Ваш лот':esc(who || 'Без логина')):(o.qty+' шт. · @'+esc(who));
      const action=selling?'offer':'contact';
      return '<button class="line" data-action="'+action+'" data-value="'+esc(o.token||who)+'" '+(own||selling&&!fresh(kind)?'disabled':'')+'>'+
        image(o.sku)+'<span class="grow"><strong>'+esc(data.products[o.sku].label)+'</strong><span class="hint">'+label+'</span></span>'+
        '<span class="amount">'+cash(o.price)+'<span class="link">'+(own?'Вы':selling?'Своя цена':'Написать')+'</span></span></button>';
    }).join('') || '<div class="empty">'+(query||selected[kind]?'По этим фильтрам ничего не найдено.':selling?'Пока нет лотов в этой категории.':'Здесь пока нет заявок на покупку.')+'</div>');
  }
  function show(name,body,back=false){
    sheet.innerHTML='<div class="sheethead">'+(back?'<button class="icon" aria-label="Назад" data-action="new">'+svg('back')+'</button>':'')+'<h2 id="sheetname">'+name+'</h2><button class="icon" aria-label="Закрыть" data-action="hide">'+svg('close')+'</button></div>'+body+'<div id="error" role="alert"></div>';
    if(!sheet.open) sheet.showModal();
    sheet.scrollTop=0;
    tg.BackButton?.show();
  }
  function hide(){
    sheet.close(); tg.BackButton?.hide();dialog='';target='';
  }
  function picker(cat){
    if(!dialog) picking={...selected};
    dialog='pick';target='';
    show('Что хотите купить?',categories(cat,'pickKind')+'<input type="search" id="look" placeholder="Название предмета">'+
      '<div class="filters">'+rarityMenu(cat,picking,'pickRarity')+'</div><div id="options"></div>');
    const draw=()=>{
      $('options').innerHTML=Object.entries(data.products).filter(([key,p])=>fits(p,cat,picking) && match(key,$('look').value)).map(([key,p])=>
        '<button class="line" data-action="choose" data-value="'+key+'">'+image(key)+'<strong class="grow">'+esc(p.label)+'</strong>'+svg('next')+'</button>').join('') || '<div class="empty">Нет такого предмета</div>';
    };
    bindRarity('pickRarity',cat,picking,draw);
    $('look').oninput=draw;draw();
  }
  function form(sku,lot=''){
    dialog='form';target=lot;choice=sku;
    const p=data.products[sku], item=data.lots[lot];
    const text=lot?'Предложить цену':'Заявка на покупку';
    const warning=!data.login?'Укажите username в Telegram и откройте витрину заново.':
      lot?(!item.seller?'У продавца нет логина. Отправить уведомление невозможно.':'Продавец получит вашу цену и @'+esc(data.login)+', если он уже заходил в бот и его логин совпадает с Telegram.'):
      'Ваш @'+esc(data.login)+' увидят в разделе «Покупают». Бот уведомит продавцов такого предмета с совпадающим логином.';
    show(text,'<div class="line selected">'+image(sku)+'<div class="grow"><strong>'+esc(p.label)+'</strong>'+
      (lot?'<div class="hint">'+esc(item.seller||'Без логина')+' · '+price(item.price)+' HUNT</div>':'')+'</div></div>'+
      '<form id="order"><label>Цена за штуку, HUNT<input required inputmode="decimal" id="price" maxlength="18" placeholder="0"></label>'+
      (lot?'':'<label>Количество<input required type="number" inputmode="numeric" min="1" max="999" value="1" id="qty"></label><output id="total"></output>')+
      '<p class="hint">'+warning+' Сделка проходит в игре.</p>'+
      '<button type="submit" class="primary" '+(!data.login?'disabled':'')+'>'+(lot?'Сохранить предложение':'Опубликовать на 7 дней')+'</button></form>',!lot);
    if(!lot) $('order').oninput=()=>{
      const n=Number($('price').value.replace(',','.'))*Number($('qty').value);
      $('total').textContent=Number.isFinite(n) && n>0?'Итого '+n.toLocaleString('ru-RU',{maximumFractionDigits:8})+' HUNT':'';
    };
    $('order').onsubmit=e=>{
      e.preventDefault();
      request({op:'create',sku,lot,price:$('price').value.trim(),qty:lot?1:Number($('qty').value)});
    };
  }
  const back=()=>dialog==='form'&&!target?picker(data.products[choice].kind):hide();
  tg.BackButton?.onClick(back);
  sheet.oncancel=e=>{e.preventDefault();back();};
  document.addEventListener('click',e=>{
    const btn=e.target.closest('[data-action]');
    if(!btn || busy)return;
    const {action,value}=btn.dataset;
    if(action==='refresh')return request();
    if(action==='hide')return hide();
    if(action==='new')return picker(dialog==='form'?data.products[choice].kind:kind);
    if(action==='pickKind')return picker(value);
    if(action==='choose')return form(value);
    if(action==='offer')return form(data.lots[value].sku,value);
    if(action==='contact')return tg.openTelegramLink('https://t.me/'+value);
    if(action==='remove')return show('Снять заявку?','<p>'+esc(data.products[data.mine.find(o=>o.id===Number(value)).sku].label)+'</p><button class="primary" data-action="confirm" data-value="'+value+'">Снять заявку</button>');
    if(action==='confirm')return request({op:'cancel',id:Number(value)});
    if(action==='alerts')return request({op:'alerts',enabled:!data.enabled});
    if(action==='sort')ascending=!ascending;
    if(action==='section'){mode=value;query='';ascending=mode!=='bids';}
    if(action==='kind'){kind=value;query='';}
    paint();window.scrollTo(0,0);
    if(action==='section')request({},true);
  });
  root.innerHTML='<div class="empty">Загружаем рынок…</div>';
  request();
  setInterval(()=>{
    if(data && !document.hidden && !sheet.open && document.activeElement?.tagName!=='INPUT') request({},true);
  },30000);
})();
