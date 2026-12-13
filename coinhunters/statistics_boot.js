'use strict';
let busy=null;
function frame(title,note=''){
  $('title').textContent=title;
  $('notice').textContent=note;
  view.replaceChildren();
}
async function load(body){
  const serial=HQ.current();
  if(busy===serial)return;
  busy=serial;
  $('notice').textContent='Загружаем статистику…';
  try{
    const result=await HQ.request({...body,view:'hq'});
    if(serial!==HQ.current())return;
    if(!result.viewer)throw Error();
    renderStatisticsApp(result);
  }catch{
    if(serial===HQ.current()){
      $('notice').textContent='Не удалось загрузить статистику.';
      view.append(button('Повторить',()=>load(body)));
    }
  }finally{if(busy===serial)busy=null}
}
function renderStatisticsApp(v){
  if(v.screen==='access'){HQ.deny(v.text);return}
  HQ.report(v);
}
$('close').onclick=()=>tg?.close();
tg?.ready();tg?.expand();
if(tg?.initData)HQ.start();
else frame('Статистика клана','Откройте приложение в Telegram.');
