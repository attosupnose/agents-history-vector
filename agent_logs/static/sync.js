'use strict';
(() => {
  const el = id => document.getElementById(id);
  const labels = {running:'Выполняется',completed:'Завершён',paused:'Продолжится',error:'Ошибка',failed:'Ошибка',outside_window:'Вне окна',already_running:'Уже выполняется',interrupted:'Прерван'};
  const sources = {ui:'Из интерфейса',cli:'Вручную · CLI',scheduled:'По расписанию',archive:'Архив · импорт'};
  let selected = null, active = null, timer = null, loading = false, page=0, pages=1, pageSize=8, logRun=null;
  function message(text='') {el('sync-error').textContent=text;el('sync-error').hidden=!text;}
  async function request(path, options) {
    const response=await fetch(path,options);
    const data=await response.json();
    if(!response.ok)throw new Error(data.error||'Ошибка загрузки синхронизации');
    return data;
  }
  function formatDate(value) {return value?new Date(value).toLocaleString('ru-RU',{weekday:'short',day:'2-digit',month:'2-digit',year:'numeric',hour:'2-digit',minute:'2-digit',second:'2-digit'}):'—';}
  function element(tag, text, cls) {
    const item=document.createElement(tag);item.textContent=text;
    if(cls)item.className=cls;return item;
  }
  async function loadLog(id) {
    const data=await request('/api/sync?id='+encodeURIComponent(id));
    if(selected!==id)return;
    const log=el('sync-log'), changed=logRun!==id, atEnd=log.scrollHeight-log.scrollTop-log.clientHeight<40;
    el('sync-log-title').textContent='Лог синка · '+(labels[data.status]||data.status);
    el('sync-log-meta').textContent=formatDate(data.started_at);
    log.textContent=data.log||'Ожидаем первые записи…';
    if(changed)log.scrollTop=data.status==='running'?log.scrollHeight:0;
    else if(atEnd&&data.status==='running')log.scrollTop=log.scrollHeight;
    logRun=id;
  }
  function render(runs) {
    const list=el('sync-runs');list.replaceChildren();
    if(!runs.length) {list.append(element('p','Запусков пока нет. Нажми «Запустить синк» или открой предыдущий журнал расписания ниже.','sync-note'));return;}
    for(const run of runs) {
      const button=element('button','', 'sync-run');button.type='button';
      button.classList.toggle('selected',run.id===selected);
      button.setAttribute('aria-pressed',String(run.id===selected));
      const top=element('span','','sync-run-top');
      top.append(element('strong',formatDate(run.started_at)),element('span',labels[run.status]||run.status,'sync-badge sync-'+run.status));
      const summary=run.result||{}, imported=summary.import||{}, vectors=summary.vectors||{};
      const duration=summary.timings?.total_seconds??summary.timings?.import_seconds;
      const detail=[sources[run.source]||run.source];
      if(run.legacy&&run.legacy_kind!=='import')detail.push('Краткий журнал');
      if(duration!==undefined)detail.push(duration.toLocaleString('ru-RU')+' с');
      if(summary.import)detail.push('Записей: '+(imported.messages_added||0));
      if(summary.vectors)detail.push('Векторов: '+(vectors.units_added||0));
      if(imported.errors||imported.source_errors)detail.push('Ошибок: '+((imported.errors||0)+(imported.source_errors||0)));
      button.append(top,element('span',detail.join(' · '),'sync-run-detail'));
      if(summary.error)button.append(element('span',summary.error,'sync-run-detail'));
      button.addEventListener('click',async()=>{selected=run.id;render(runs);try{message();await loadLog(selected);}catch(e){message(e.message);}});
      list.append(button);
    }
  }
  function schedule() {
    clearTimeout(timer);
    if(!el('sync-panel').hidden)timer=setTimeout(load,active?1500:10000);
  }
  function pagerBusy(busy) {
    el('sync-pager').setAttribute('aria-busy',String(busy));
    el('sync-first').disabled=el('sync-prev').disabled=busy||page===0;
    el('sync-next').disabled=el('sync-last').disabled=busy||page>=pages-1;
  }
  async function load() {
    if(loading)return;
    loading=true;
    pagerBusy(true);
    const requestedSize=pageSize;
    try {
      const data=await request('/api/sync?page='+page+'&page_size='+pageSize);active=data.active;
      page=data.page;pages=data.page_count;
      if(!data.runs.some(run=>run.id===selected))selected=data.runs[0]?.id||null;
      render(data.runs);
      el('sync-page-info').textContent=(page+1)+' / '+pages+' · запусков: '+data.total.toLocaleString('ru-RU');
      el('sync-start').disabled=!!active;
      el('sync-start').textContent=active?'Синк выполняется…':'Запустить синк';
      el('sync-status').textContent=active?'Синк выполняется · лог обновляется автоматически.':'Ручной запуск: до 240 с, в любое время.';
      if(selected)await loadLog(selected);
      message();
    } catch(e) {message(e.message);}
    finally {loading=false;pagerBusy(false);if(pageSize!==requestedSize)load();else schedule();}
  }
  function switchTab(sync, focus=false) {
    el('search-panel').hidden=sync;el('sync-panel').hidden=!sync;
    document.body.classList.toggle('sync-view',sync);
    for(const [id,on] of [['tab-search',!sync],['tab-sync',sync]]) {
      el(id).setAttribute('aria-selected',String(on));el(id).tabIndex=on?0:-1;
      if(on&&focus)el(id).focus();
    }
    clearTimeout(timer);
    if(sync)load();
  }
  el('tab-search').addEventListener('click',()=>switchTab(false));
  el('tab-sync').addEventListener('click',()=>switchTab(true));
  for(const id of ['tab-search','tab-sync'])el(id).addEventListener('keydown',event=>{
    if(['ArrowLeft','ArrowRight','Home','End'].includes(event.key)) {
      event.preventDefault();switchTab(event.key==='Home'?false:event.key==='End'?true:id==='tab-search',true);
    }
  });
  el('sync-refresh').addEventListener('click',load);
  for(const [id,getPage] of [['sync-first',()=>0],['sync-prev',()=>page-1],['sync-next',()=>page+1],['sync-last',()=>pages-1]]){
    el(id).addEventListener('click',()=>{if(loading)return;page=getPage();selected=null;load();});
  }
  new ResizeObserver(()=>{
    const height=el('sync-runs').clientHeight;
    if(!height)return;
    const size=Math.max(1,Math.min(50,Math.floor(height/64)));
    if(size!==pageSize){pageSize=size;page=0;load();}
  }).observe(el('sync-runs'));
  el('sync-start').addEventListener('click',async()=>{
    el('sync-start').disabled=true;message();
    let failure='';
    try {
      const data=await request('/api/sync',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});
      selected=data.id;
      page=0;
    }catch(e){failure=e.message;}
    finally {await load();if(failure)message(failure);}
  });
})();
