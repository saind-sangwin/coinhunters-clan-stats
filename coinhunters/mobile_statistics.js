'use strict';
const tg=window.Telegram?.WebApp, $=id=>document.getElementById(id);
const view=$('view'), tabs=$('nav');
let lastActivation=null;
function element(tag,text,cls){
  const node=document.createElement(tag);
  if(text!=null)node.textContent=text;
  if(cls)node.className=cls;
  return node;
}
function button(label,fn,cls){
  const node=element('button',label,cls);node.type='button';node.onclick=event=>{lastActivation={node,at:performance.now()};return fn.call(node,event)};return node;
}
function disclosure(label,content,open=false){
  const d=element('details',null,'read-detail');d.open=open;d.append(element('summary',label),content);return d;
}
function clanBreakdown(v,host){
  const view=host||$('view');

  const s=v.breakdown,territory=v.screen==='territory';
  if(!host)frame(territory?'Убежища клана':'Распределение HUNT');

  if(s.clan)view.append(element('p',s.clan,'stat-clan'));
  if(s.note)view.append(element('p',s.note,'stat-panel'));
  if(s.message){view.append(element('p',s.message));return}
  const box=element('section',null,'stat-panel');
  box.append(element('h2',territory?'Владения клана':s.name));
  const cards=element('div',null,'stat-kpis');
  for(const [name,value] of (territory?[['Убежища',s.total],['Локации',s.rows.length]]:[['К распределению',statNumber(s.total)+' HUNT'],['Участники',s.rows.length]])){
    const cell=element('div',null,'stat-kpi');cell.append(element('small',name),element('strong',value));cards.append(cell)
  }
  box.append(cards);view.append(box);
  if(!territory)view.append(element('p','План за завершённое задание. Уже сделанные выплаты не вычтены.','meta'));
  const controls=element('div',null,'tools'),results=element('section',null,'stat-panel');
  if(territory)view.append(controls);else view.append(statUnits(()=>draw(false)));view.append(results);
  function draw(byOwner){
    controls.replaceChildren();results.replaceChildren();
    if(territory)for(const [flag,label] of [[false,'Локации'],[true,'Владельцы']]){
      const b=button(label,()=>draw(flag),byOwner===flag?'primary':'');b.setAttribute('aria-pressed',String(byOwner===flag));controls.append(b)
    }
    const rows=territory?(byOwner?s.members:s.rows):s.rows;
    results.append(element('h2',territory?(byOwner?'Убежища по владельцам':'Убежища по локациям'):'Доли награды'));
    for(const r of rows){
      const count=territory?r.total:r.amount, share=s.total?count/s.total:0;
      const detail=element('details',null,'read-detail'),summary=element('summary'),line=element('div',null,'stat-topline');
      if(territory&&!byOwner&&r.image){const img=element('img');img.src=r.image;img.alt='';line.append(img)}
      line.append(element('span',r.name,'grow'),element('strong',!territory&&statPercent?statShare(count,s.total):statNumber(count)+(territory?' шт.':' HUNT')));
      const track=element('div',null,'stat-track'),bar=element('i');bar.style.width=100*share+'%';track.append(bar);
      summary.append(line,track);detail.append(summary);
      if(territory&&!byOwner)for(const [name,n] of r.owners)detail.append(element('p',name+' · '+n));
      else if(territory)detail.append(element('p','Ур. 1 · '+r.l1+'   /   Ур. 2 · '+r.l2+'   /   Налоговые доли · '+r.shares));
      else detail.append(element('p','Вклад: '+statNumber(r.points)+' очк. · '+statShare(r.points,s.points)),element('p','Раздачи: '+(r.batches.join(' + ')||'0')+' HUNT'));
      results.append(detail)
    }
    if(!rows.length)results.append(element('p','Пока нет сохранённых данных.'))
  }
  draw(false)
}
const statMetrics={
  missions:['Вклад в миссии','очк.'],damage:['Урон в осадах','урона'],coins:['В казну','монет'],hunt:['Получено HUNT','HUNT'],
  mission_coins:['Монеты в миссиях','монет'],items:['Предметы в миссиях','шт.'],hits:['Удары в осадах','уд.'],
  sieges:['Участия в осадах','уч.'],xp:['Опыт','XP'],internal_xp:['XP от раздач','XP']
};
let statsMetric='missions', statsDays=7;
const statNumber=n=>new Intl.NumberFormat('ru-RU',{maximumFractionDigits:3}).format(n);
let statPercent=false;
const statRatioFormat=new Intl.NumberFormat('ru-RU',{maximumFractionDigits:2});
function statShare(value,total){
  if(!Number.isFinite(value)||!Number.isFinite(total)||total<=0)return '—';
  const ratio=100*value/total;
  if(ratio!==0&&Math.abs(ratio)<0.01)return ratio<0?'>−0,01%':'<0,01%';
  return statRatioFormat.format(ratio)+'%'
}
function statUnits(change){
  const selector=element('div',null,'stat-periods stat-units');
  selector.setAttribute('role','group');selector.setAttribute('aria-label','Отображение статистики');
  for(const [percent,title] of [[false,'Числа'],[true,'Проценты']]){
    const btn=button(title,()=>{
      if(statPercent===percent)return;
      statPercent=percent;
      for(const node of selector.children)node.setAttribute('aria-pressed',String(node===btn));
      change()
    });
    btn.setAttribute('aria-pressed',String(statPercent===percent));selector.append(btn)
  }
  return selector
}
function statTotals(rows){
  return Object.fromEntries(Object.keys(statMetrics).map(k=>[k,rows.reduce((sum,r)=>sum+(r[k]||0),0)]))
}
const statShort=n=>Math.abs(n)<10000?statNumber(n):new Intl.NumberFormat('ru-RU',{notation:'compact',maximumFractionDigits:1}).format(n);
function statDate(at,opts){return new Date(at*1000).toLocaleString('ru-RU',{timeZone:'UTC',...opts})}
function statSeries(v,key){
  const source=new Map(v.series.map(p=>[p.at,p.values[key]||0]));
  if(!source.size)return [];
  const hourly=v.days===1,step=hourly?3600:86400;
  const start=v.days?Math.floor((v.stats.now-v.days*86400)/step)*step:Math.min(...source.keys());
  const health=v.stats.statuses.find(s=>s[0]=== (['damage','hits','sieges'].includes(key)?'sieges':'ledger'));
  const points=[];
  for(let at=start;at<=v.stats.now;){
    points.push({at,value:source.get(at)||0,uncovered:Boolean(v.days && health?.[1] && at+step<=health[1] && !v.series.some(p=>p.at===at && key in p.values))});
    if(v.days)at+=step;
    else{const next=new Date(at*1000);next.setUTCMonth(next.getUTCMonth()+1);at=next.getTime()/1000}
  }
  return points;
}
function trendChart(v,key,total){
  const points=statSeries(v,key),box=element('section',null,'stat-panel');
  box.append(element('h2','Динамика'),element('div',statMetrics[key][0]+' · '+(v.days===1?'по часам':v.days?'по дням':'по месяцам')+' · UTC','meta'));
  if(!points.some(p=>p.value)){box.append(element('p','За этот период нет записанных значений.','meta'));return box}
  const chart=element('div',null,'stat-plot'),bars=element('div',null,'stat-bars');
  const range=element('input');range.type='range';range.min=0;range.max=points.length-1;range.step=1;
  range.setAttribute('aria-label','Интервал графика');
  const label=element('output',null,'stat-tip'),axis=element('div',null,'stat-axis');
  const date=at=>statDate(at,v.days===1?{day:'numeric',month:'short',hour:'2-digit',minute:'2-digit'}:v.days?{day:'numeric',month:'short'}:{month:'short',year:'numeric'});
  const max=Math.max(...points.map(p=>p.value),0),min=Math.min(...points.map(p=>p.value),0),span=max-min;
  for(const p of points){
    const col=element('div',null,p.uncovered?'stat-col missing':'stat-col'),bar=element('i');
    bar.style.bottom=(100*(Math.min(0,p.value)-min)/span)+'%';
    bar.style.height=(100*Math.abs(p.value)/span)+'%';if(p.value<0)bar.className='negative';
    col.append(bar);bars.append(col)
  }
  const chosen=i=>{const p=points[i];range.value=i;label.textContent=date(p.at)+' · '+(p.uncovered?'до начала наблюдений':statNumber(p.value)+' '+statMetrics[key][1]+(statPercent&&total>0?' · '+statShare(p.value,total)+' от итога':''));range.setAttribute('aria-valuetext',label.textContent);Array.from(bars.children).forEach((n,j)=>n.classList.toggle('on',i===j))};
  range.oninput=()=>chosen(Number(range.value));chosen(points.map(p=>p.value!==0).lastIndexOf(true));
  chart.append(bars,range);axis.append(element('span',date(points[0].at)),element('span',date(points.at(-1).at)));box.append(chart,axis,label);
  if(points.some(p=>p.uncovered))box.append(element('div','Штриховка — до начала наблюдений.','meta'));
  return box;
}
function memberStats(row,days,totals){
  const dialog=element('dialog',null,'stat-dialog'),close=button('Закрыть',()=>dialog.close());
  dialog.setAttribute('aria-label','Карточка участника');
  dialog.append(element('h2',row.name),element('p',days?'Последние '+days+' дн.':'Вся собранная история','meta'));
  const grid=element('div',null,'stat-kpis');
  for(const [key,[name,unit]] of Object.entries(statMetrics)){
    const cell=element('div',null,'stat-kpi'),value=statNumber(row[key]||0);
    cell.append(element('small',name),element('strong',statPercent?statShare(row[key]||0,totals[key]):value),element('small',statPercent?value+' '+unit:unit));grid.append(cell)
  }
  if(statPercent)dialog.append(element('p','Доля от итога клана по каждому показателю','meta'));
  dialog.append(grid,close);document.body.append(dialog);dialog.onclose=()=>dialog.remove();dialog.showModal()
}
function clanStatistics(v){
  statsDays=v.days;frame('Статистика клана');
  if(v.viewer){
    $('title').textContent=v.stats?.clan||'Статистика клана';
    if(v.mission){
      const m=v.mission,card=element('section',null,'stat-panel mission-card');
      card.append(element('h2',m.name),element('p',(m.complete?'Выполнено · ':'')+statNumber(m.points)+' из '+statNumber(m.goal)+' очк.'));
      const track=element('div',null,'stat-track'),bar=element('i');
      bar.style.width=Math.min(100,100*m.points/m.goal)+'%';track.append(bar);card.append(track);view.append(card);
    }
  }
  const periods=element('div',null,'stat-periods');
  for(const [n,label] of [[1,'24 ч'],[7,'7 дн.'],[30,'30 дн.'],[90,'90 дн.'],[0,'Всё время']]){
    const b=button(label,()=>load({route:'reports',days:n}));b.setAttribute('aria-pressed',String(n===v.days));periods.append(b)
  }
  view.append(periods);
  if(!v.stats){view.append(element('p','Статистика появится после первого сбора данных.'));return}
  const data=v.stats,rows=data.rows;
  const totals=statTotals(rows);
  const kpis=element('div',null,'stat-kpis'),focus=element('div');
  if(!v.viewer)view.append(element('p',data.clan,'stat-clan'));
  let updateUnits;
  view.append(statUnits(()=>updateUnits()));
  if(v.member){
    const personal=button('',()=>memberStats(v.member,v.days,totals),'personal-stats');
    personal.append(element('span','Мой вклад'),element('strong',v.member.name+'  ›'));
    view.append(personal);
  }
  view.append(kpis,focus);
  function select(key){
    statsMetric=key;kpis.replaceChildren();focus.replaceChildren();
    const main=['missions','damage','coins','hunt'];
    const personalShares=[];
    const tile=k=>{
      const item=button('',()=>select(k),'stat-kpi');item.setAttribute('aria-pressed',String(k===key));
      item.dataset.metric=k;item.append(element('small',statMetrics[k][0]),element('strong',statShort(totals[k])));
      if(v.member){
        const share=element('span','Вы · '+statShare(v.member[k]||0,totals[k]),'meta');
        share.hidden=!statPercent;personalShares.push(share);item.append(share)
      }
      return item
    };
    kpis.append(...main.map(tile));
    if(document.body.classList.contains('hq')){
      const more=element('div',null,'stat-kpis');
      more.append(...Object.keys(statMetrics).filter(k=>!main.includes(k)).map(tile));
      const details=disclosure(main.includes(key)?'Другие показатели':statMetrics[key][0]+' · '+statNumber(totals[key]),more);
      focus.append(details)
    }else{
      const picker=element('select');picker.setAttribute('aria-label','Показатель статистики');
      for(const [k,[name]] of Object.entries(statMetrics)){const option=element('option',name);option.value=k;picker.append(option)}
      picker.value=key;picker.onchange=()=>select(picker.value);
      focus.append(picker)
    }
    const chart=trendChart(v,key,totals[key]);

    const ranked=rows.slice().sort((a,b)=>b[key]-a[key]||a.name.localeCompare(b.name,'ru')),leader=element('section',null,'stat-panel');
    leader.append(element('h2','Вклад участников'),element('div',statMetrics[key][0]+' · всего '+statNumber(totals[key])+' '+statMetrics[key][1],'meta'));
    const search=element('input');search.type='search';search.placeholder='Найти участника';search.setAttribute('aria-label','Поиск по участникам');
    const content=element('div'),max=Math.max(1,...ranked.map(r=>Math.abs(r[key]||0)));let limit=5;
    const hint=element('div',null,'meta');leader.append(hint);
    function draw(){
      hint.textContent=statPercent?(totals[key]>0?'Доля от итога клана за выбранный период':'Нет положительного итога для расчёта долей'):'';
      content.replaceChildren();const found=ranked.filter(r=>r.name.toLocaleLowerCase().includes(search.value.trim().toLocaleLowerCase()));
      for(const r of found.slice(0,limit)){
        const b=button('',()=>memberStats(r,v.days,totals),'stat-rank'),line=element('div'),track=element('div',null,'stat-track'),bar=element('i');
        const value=r[key]||0,base=statPercent?totals[key]:max;
        line.append(element('span',r.name),element('strong',statPercent?statShare(value,base):statNumber(value)));
        bar.style.width=(base>0?Math.min(100,100*Math.abs(value)/base):0)+'%';track.append(bar);b.append(line,track);content.append(b)
      }
      if(!found.length)content.append(element('p','Нет участников по этому запросу.'));
      if(found.length>limit)content.append(button('Показать ещё · '+(found.length-limit),()=>{limit+=10;draw()}))
    }
    updateUnits=()=>{
      for(const share of personalShares)share.hidden=!statPercent;
      const range=chart.querySelector('input[type=range]');
      if(range)range.oninput();
      draw()
    };
    search.oninput=()=>{limit=5;draw()};leader.append(search,content);draw();focus.append(leader,chart)
  }
  select(statsMetric);
  const sources=element('div'),names={roster:'Состав',ledger:'Журнал',mission:'Миссии',sieges:'Осады'};
  sources.append(element('p','Нулевое значение означает отсутствие записанного события. Урон и удары отнесены к дате окончания осады.'));
  for(const [source,first,last,error,gaps] of data.statuses){
    sources.append(element('p',(names[source]||source)+' · '+(last?statDate(last,{day:'numeric',month:'short',hour:'2-digit',minute:'2-digit'})+' UTC':'нет обновлений')+(gaps?' · возможные пропуски: '+gaps:'')+(error?' · ошибка сбора':'')))
  }
  if(data.error||data.unresolved||data.statuses.some(s=>s[3]||s[4]))view.append(element('p','Данные могут быть неполными. Подробности — в источниках.','meta'));
  if(data.unresolved)sources.append(element('p','Событий без однозначного участника: '+data.unresolved));
  view.append(disclosure('Источники и полнота данных',sources));

}
