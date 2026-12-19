'use strict';
const $ = id => document.getElementById(id);
const state = {offset:0,more:false,selected:null,session:null,sessionPage:0,request:0,contextRequest:0,finalId:null,projects:[],included:new Set(),excluded:new Set(),view:'context',collapsed:new Map(),searchController:null,searchId:null,pageSize:Math.max(1,Math.min(3,Math.floor((innerHeight-180)/300)))};
function checked(name){return [...document.querySelectorAll('input[name="'+name+'"]:checked')].map(el=>el.value);}
function contextFilters(){return {authors:JSON.stringify(checked('context-author')),types:JSON.stringify(checked('context-type'))};}
function resetCollapsed(){state.collapsed.clear();$('reset-threads').hidden=true;}
const engines={codex:'Codex',zcode:'Zcode',claude:'Claude',opencode:'OpenCode'};
function engine(message){const label=engines[message.agent]||message.agent||message.session_id.split(':')[0];return label+(message.machine&&message.machine!=='local'?' · '+message.machine:'');}
const roles={user:uiText('Пользователь'),assistant:uiText('Агент'),tool:uiText('Инструмент')};
function node(tag,cls,text){const el=document.createElement(tag);if(cls)el.className=cls;if(text!==undefined)el.textContent=text;return el;}
function date(value){if(!value)return uiText('Без даты');const d=new Date(value);return isNaN(d)?value:d.toLocaleString(uiLocale,{day:'2-digit',month:'2-digit',year:'numeric',hour:'2-digit',minute:'2-digit'});}
function projectName(value){return value?value.replace(/[\\/]+$/,'').split(/[\\/]/).pop()||value:uiText('Без проекта');}
function error(message=''){$('error').hidden=!message;$('error').textContent=message;}
function categories(){return [...document.querySelectorAll('input[name="category"]:checked')].map(el=>el.value);}
function category(message){return message.kind==='turn_end'?'turn_end':message.kind==='reasoning'?'reasoning':message.role;}
function badge(message){return category(message)==='turn_end'?uiText('Конец хода'):category(message)==='reasoning'?uiText('Рассуждение'):message.channel==='final'?uiText('Агент · final'):roles[message.role]||message.role;}
async function api(path,params={},options={}){
  const response=await fetch(path+'?'+new URLSearchParams(params),options);
  let data;try{data=await response.json();}catch(e){throw new Error(uiText('Сервер вернул некорректный ответ (HTTP ')+response.status+').');}
  if(!response.ok)throw new Error(data.error||uiText('Ошибка запроса (HTTP ')+response.status+').');return data;
}
function searchBusy(busy){
  $('search-spinner').hidden=!busy;$('cancel-search').hidden=!busy;
  $('results').setAttribute('aria-busy',String(busy));$('results').classList.toggle('search-pending',busy);
  $('search-submit').textContent=busy?uiText('Найти заново'):uiText('Найти');
}
function cancelSearch(message=uiText('Поиск отменён')){
  if(!state.searchController)return;
  const id=state.searchId;state.request++;state.searchController.abort();state.searchController=null;state.searchId=null;
  searchBusy(false);$('result-summary').textContent=message;
  api('/api/search/cancel',{request_id:id},{signal:AbortSignal.timeout(5000)}).catch(()=>{});
}
$('cancel-search').addEventListener('click',()=>cancelSearch());
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&state.searchController)cancelSearch();});
function renderSourceUpdate(data){
  const item=node('div','stat source-update');const value=data.sources_updated_at;
  item.tabIndex=0;item.append(node('strong','',value?new Date(value).toLocaleDateString(uiLocale):'—'),node('span','',uiText('обновление источников')));
  const lines=(data.sources||[]).map(s=>(engines[s.agent]||s.agent)+' · '+s.machine+' · '+s.id+': '+(s.last_success_at?date(s.last_success_at):uiText('ещё не завершено'))+' · '+s.status+(s.status!=='ok'?uiText(' · проверка ')+date(s.updated_at):'')+(s.error?' · '+s.error:''));
  const hint=uiText('Последнее успешное обновление каждого источника\n')+lines.join('\n');
  item.title=hint;item.setAttribute('aria-label',hint);item.append(node('div','source-tooltip',hint));$('stats').append(item);
}

function marked(el,text){let highlight=false;for(const part of text.split(/([\ue000\ue001])/)){if(part==='\ue000')highlight=true;else if(part==='\ue001')highlight=false;else el.append(highlight?node('mark','',part):document.createTextNode(part));}}
function theme(value){document.documentElement.dataset.theme=value;$('theme-toggle').textContent=value==='dark'?uiText('Светлая тема'):uiText('Тёмная тема');$('theme-toggle').setAttribute('aria-pressed',String(value==='dark'));try{localStorage.setItem('agent-logs-theme',value);}catch(e){}}
let savedTheme='dark';try{savedTheme=localStorage.getItem('agent-logs-theme')||'dark';}catch(e){}theme(savedTheme==='light'?'light':'dark');
$('theme-toggle').addEventListener('click',()=>theme(document.documentElement.dataset.theme==='dark'?'light':'dark'));
function renderProjects(){const filter=$('project-query').value.toLocaleLowerCase('ru');$('project-list').replaceChildren();for(const path of state.projects){if(filter&&!path.toLocaleLowerCase('ru').includes(filter))continue;const row=node('div','project-option');const text=node('span','project-name',projectName(path));text.title=path;text.append(node('small','',path));const include=node('button','project-include','+');include.type='button';include.setAttribute('aria-label',uiText('Включить проект ')+path);include.setAttribute('aria-pressed',String(state.included.has(path)));const exclude=node('button','project-exclude','−');exclude.type='button';exclude.setAttribute('aria-label',uiText('Исключить проект ')+path);exclude.setAttribute('aria-pressed',String(state.excluded.has(path)));include.addEventListener('click',()=>{state.included.has(path)?state.included.delete(path):state.included.add(path);state.excluded.delete(path);renderProjects();filterChanged();});exclude.addEventListener('click',()=>{state.excluded.has(path)?state.excluded.delete(path):state.excluded.add(path);state.included.delete(path);renderProjects();filterChanged();});row.append(text,include,exclude);$('project-list').append(row);}if(!$('project-list').children.length)$('project-list').append(node('p','project-help',uiText('Проекты не найдены.')));$('project-summary').textContent=(state.included.size?uiText('Выбрано: ')+state.included.size:uiText('Все проекты'))+(state.excluded.size?uiText(' · исключено: ')+state.excluded.size:'');renderQuickSummary();}
async function refresh(){try{const data=await api('/api/status');$('stats').replaceChildren();for(const [key,label]of [['sessions',uiText('сессий')],['messages',uiText('записей истории')],['files',uiText('файлов')]]){const item=node('div','stat');item.append(node('strong','',data.counts[key].toLocaleString(uiLocale)),node('span','',label));$('stats').append(item);}for(const machine of data.machines||[])ensureFilterChoice('machine',machine,machineName(machine));for(const agent of data.engines||[])ensureFilterChoice('engine',agent.agent,engines[agent.agent]||agent.agent);renderSourceUpdate(data);state.projects=data.projects;renderProjects();const sem=data.semantic;$('semantic-status').textContent=sem?`${uiText('По смыслу:')} ${sem.indexed_messages.toLocaleString(uiLocale)} / ${sem.eligible_messages.toLocaleString(uiLocale)} ${uiText('сообщений ·')} ${sem.units.toLocaleString(uiLocale)} ${uiText('векторов')}`:uiText('Векторный индекс ещё не создан');const run=data.last_run;const labels={completed:uiText('завершён'),paused:uiText('продолжится следующим запуском'),running:uiText('выполняется'),failed:uiText('завершился с ошибкой'),interrupted:uiText('был прерван')};const added=run&&Object.hasOwn(run.stats,'messages_added')?uiText(' · добавлено ')+run.stats.messages_added+uiText(' сообщений'):'';$('import-status').textContent=run?`${uiText('Последний импорт')} ${labels[run.status]||run.status} · ${date(run.finished_at||run.started_at)}${added}${data.counts.import_errors?uiText(' · пропущено записей: ')+data.counts.import_errors:''}`:uiText('История ещё не импортирована.');}catch(e){error(e.message);}}
function clearContext(){state.contextRequest++;state.selected=null;state.finalId=null;state.session=null;$('context-title').textContent=uiText('Переписка');$('open-session').hidden=true;$('jump-final').hidden=true;$('session-pager').hidden=true;$('session-pager-bottom').hidden=true;const empty=node('div','empty compact');empty.append(node('h3','',uiText('Выбери сообщение')),node('p','',uiText('Здесь появится переписка с выбранными типами сообщений.')));$('context').replaceChildren(empty);}
function filterChanged(){resetCollapsed();pendingFilters();}
function dateBound(value,inclusiveEnd=false){if(!value)return '';const d=new Date(value+'T00:00:00');if(inclusiveEnd)d.setDate(d.getDate()+1);return d.toISOString();}
async function runSearch(reset=true,last=false){cancelSearch('');if(reset){state.offset=0;state.knownTotal=null;}error();if($('since').value&&$('until').value&&$('since').value>$('until').value){error(uiText('Дата «С» должна быть не позже даты «По».'));return;}const revision=state.filterRevision;const ticket=++state.request;const controller=new AbortController();state.searchController=controller;state.searchId=crypto.randomUUID();const started=Date.now();searchBusy(true);const update=()=>{if(ticket!==state.request)return;$('result-summary').textContent=uiText('Ищем… ')+Math.floor((Date.now()-started)/1000)+uiText(' с');};update();const ticker=setInterval(update,1000);let timedOut=false;const timeout=setTimeout(()=>{timedOut=true;controller.abort();api('/api/search/cancel',{request_id:state.searchId},{signal:AbortSignal.timeout(5000)}).catch(()=>{});},50000);try{const data=await api('/api/search',{request_id:state.searchId,q:$('query').value,session_id:$('session-filter').value,include_subagents:$('include-subagents').checked?'1':'0',last:last?'1':'0',engines:JSON.stringify(checked('engine')),machines:JSON.stringify(filterSelection('machine')),authors:JSON.stringify(filterSelection('search-author')),mode:$('mode').value,group_threads:$('group-threads').checked?'1':'0',collapsed_threads:JSON.stringify(Object.fromEntries(state.collapsed)),sort:$('sort').value,include_internal:$('include-internal').checked?'1':'0',projects:JSON.stringify([...state.included]),exclude_projects:JSON.stringify([...state.excluded]),exclude_sessions:JSON.stringify([...state.excludedSessions]),categories:JSON.stringify(categories()),since:dateBound($('since').value),until:dateBound($('until').value,true),limit:state.pageSize,offset:state.offset},{signal:controller.signal});if(ticket!==state.request)return;state.more=data.has_more;state.offset=data.offset??state.offset;if(data.total_exact!==false)state.knownTotal=data.total;else if(state.knownTotal!=null){data.total=state.knownTotal;data.page_count=Math.ceil(data.total/state.pageSize);data.total_exact=true;}renderPages(data);$('recent-search-note').hidden=!data.recent_requests;$('results').replaceChildren();$('result-summary').textContent=`${data.recent_requests?uiText('Мои последние запросы · сессий')+(data.total_exact===false?uiText(' не менее'):''):data.candidate_total?uiText('Ближайших результатов'):data.total_exact===false?uiText('Найдено не менее'):uiText('Всего')} ${data.total||0} · ${Math.round(data.elapsed_ms||0)} ${uiEnglish?'ms':'мс'}`;renderResults(data.results);appliedFilters(revision);if(!data.results.length){const empty=node('div','empty');empty.append(node('h3','',uiText('Совпадений не найдено')),node('p','',categories().length?uiText('Попробуй меньше слов, другие проекты или режим «Точная подстрока».'):uiText('Выбери хотя бы один тип сообщений.')));$('results').append(empty);}}catch(e){if(ticket===state.request){error(timedOut?uiText('Поиск превысил 50 секунд. Уточни запрос или выбери поиск по словам.'):e.name==='TypeError'?uiText('Нет связи с сервером поиска. Проверь, запущен ли он.'):e.message);$('result-summary').textContent=uiText('Ошибка поиска');}}finally{clearInterval(ticker);clearTimeout(timeout);if(ticket===state.request){state.searchController=null;state.searchId=null;searchBusy(false);}}}
function renderResults(results){
  for(const result of results){
    const item=node('div','result'+(result.id===state.selected?' selected':''));item.dataset.id=result.id;
    const top=node('div','result-top');top.append(messageTags(result));
    if(typeLabel(result)!==uiText('Сообщение'))top.append(node('span','badge '+category(result),typeLabel(result)));
    top.append(node('span','',date(result.timestamp)));
    const snippet=node('div','snippet');marked(snippet,result.snippet);
    if(result.distance!==undefined)top.append(node('span','',`${uiText('Сходство')} ${Math.round((1-result.distance)*100)}%`));
    item.append(top,snippet,sessionActions(result));
    item.addEventListener('click',event=>{if(event.target.closest('button,input,a,label')||window.getSelection()?.toString())return;showContext(result.id);});
    const card=node('article','result-card');card.append(item);
    const actions=node('div','result-actions');const open=node('button','quiet open-context',uiText('Открыть переписку'));open.type='button';open.addEventListener('click',()=>showContext(result.id));
    const label=node('label','collapse-thread');const checkbox=node('input');checkbox.type='checkbox';checkbox.checked=state.collapsed.get(result.session_id)===result.id;checkbox.setAttribute('aria-label',uiText('Свернуть этот тред, оставить сообщение ')+result.id);
    checkbox.addEventListener('change',()=>{if(checkbox.checked)state.collapsed.set(result.session_id,result.id);else state.collapsed.delete(result.session_id);$('reset-threads').hidden=!state.collapsed.size;pendingFilters();});
    label.append(checkbox,document.createTextNode(uiText('Свернуть этот тред')));actions.append(open,label);card.append(actions);$('results').append(card);
  }
}
function renderMessages(data,selected){
  $('context').replaceChildren();
  for(const message of data.messages){
    const article=node('article','message '+category(message)+(message.id===selected?' selected':''));article.dataset.id=message.id;
    const meta=node('div','message-meta');meta.append(messageTags(message));
    if(typeLabel(message)!==uiText('Сообщение'))meta.append(node('span','badge '+category(message),typeLabel(message)));
    meta.append(node('span','',date(message.timestamp)));
    if(message.kind==='tool_call'||message.kind==='tool_output')meta.append(node('span','',message.kind==='tool_call'?uiText('Вызов'):uiText('Результат')));
    if(message.channel&&message.channel!=='final'&&message.kind!=='reasoning'&&message.kind!=='turn_end')meta.append(node('span','',message.channel));
    const body=node('pre','',message.text);article.append(meta,body);
    if(message.has_more){
      let position=message.next_start;const more=node('button','load-more',uiText('Показать ещё'));more.type='button';
      more.addEventListener('click',async()=>{more.disabled=true;try{const next=await api('/api/message',{id:message.id,start:position});body.append(document.createTextNode(next.text));position=next.next_start;more.hidden=!next.has_more;}catch(e){error(e.message);}finally{more.disabled=false;}});article.append(more);
    }
    article.append(sessionActions(message));$('context').append(article);
  }
  if(!data.messages.length)$('context').append(node('div','empty compact',uiText('Нет сообщений с выбранными фильтрами.')));
}
async function showContext(id){
  const ticket=++state.contextRequest;error();try{const message=await api('/api/message',{id,limit:1});if(ticket!==state.contextRequest)return;state.session=message.session_id;state.selected=id;await showSession(0,id);
  document.querySelectorAll('.result').forEach(el=>el.classList.toggle('selected',Number(el.dataset.id)===id));
  const final=await api('/api/final',{id});if(state.selected!==id)return;state.finalId=final.message_id;$('jump-final').hidden=!final.found;
  }catch(e){error(e.message);}
}
async function showSession(page=0,anchor=null){
  if(!state.session)return;const ticket=++state.contextRequest;state.view='session';error();
  $('context').setAttribute('aria-busy','true');
  try{const data=await api('/api/session',{id:state.session,page,anchor:anchor||'',include_subagents:$('include-subagents').checked?'1':'0',viewport_height:innerHeight,viewport_width:$('context').clientWidth,...contextFilters()});
    if(ticket!==state.contextRequest)return;state.session=data.session_id;state.sessionPage=data.page;state.selected=data.selected_id;
    renderSessionHeading(data.session);
    $('open-session').hidden=true;state.finalId=data.final_message_id;$('jump-final').hidden=!state.finalId;
    renderMessages(data,data.selected_id);renderSessionPages(data);
    requestAnimationFrame(()=>{const target=anchor?$('context').querySelector('.selected'):document.querySelector('.context-pane');target?.scrollIntoView({block:'start',behavior:'instant'});});
  }catch(e){if(ticket===state.contextRequest)error(e.message);}finally{if(ticket===state.contextRequest)$('context').setAttribute('aria-busy','false');}
}
async function openSessionId(){const value=$('session-filter').value.trim();if(!value){error(uiText('Укажи ID сессии или имя JSONL-файла.'));return;}state.session=value;state.selected=null;await showSession();}
$('open-session-id').addEventListener('click',openSessionId);
$('clear-session-id').addEventListener('click',()=>{$('session-filter').value='';filterChanged();});
$('session-filter').addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();openSessionId();}});
$('search-form').addEventListener('submit',e=>{e.preventDefault();$('project-panel').open=false;resetCollapsed();runSearch();});$('refresh').addEventListener('click',refresh);
for(const id of ['mode','since','until','sort','include-internal','group-threads'])$(id).addEventListener('change',filterChanged);
document.querySelectorAll('input[name="category"],input[name="engine"],input[name="machine"],input[name="search-author"]').forEach(el=>el.addEventListener('change',()=>{renderQuickSummary();filterChanged();}));
$('project-query').addEventListener('input',renderProjects);$('reset-projects').addEventListener('click',()=>{state.included.clear();state.excluded.clear();renderProjects();filterChanged();});
document.querySelectorAll('[data-query]').forEach(el=>el.addEventListener('click',()=>{$('query').value=el.dataset.query;resetCollapsed();runSearch();}));
$('open-session').addEventListener('click',()=>showSession(0,state.selected));
$('jump-final').addEventListener('click',()=>{if(state.finalId)showSession(0,state.finalId);});
function paging(container,current,last,exact,go,label){
  container.pagerState=[current,last,exact,go,label];container.replaceChildren();container.hidden=!last;if(!last)return;
  const add=(target,text,page,disabled,aria)=>{const b=node('button','page-number'+(page===current&&/^\d+$/.test(text)?' active':''),text);b.type='button';b.disabled=disabled;b.setAttribute('aria-label',aria+' '+label);b.title=aria+' '+label;if(page===current&&/^\d+$/.test(text))b.setAttribute('aria-current','page');b.addEventListener('click',()=>go(page));target.append(b);};
  add(container,'⇤',1,current===1,uiText('Первая страница'));add(container,'←',current-1,current===1,uiText('Предыдущая страница'));
  const numbers=node('div','page-numbers');container.append(numbers);
  const width=container.clientWidth||container.parentElement.clientWidth;
  const radius=width>=560?2:width>=420?1:0;
  const visible=new Set([1,current]);
  for(let n=Math.max(1,current-radius);n<=Math.min(last,current+radius);n++)visible.add(n);
  if(current===1&&last>1)visible.add(2);
  if(exact)visible.add(last);
  else if(current<last)visible.add(current+1);
  let previous=0;
  for(const n of [...visible].filter(n=>n>=1&&n<=last).sort((a,b)=>a-b)){
    if(previous&&n>previous+1)numbers.append(node('span','page-ellipsis','…'));
    add(numbers,String(n),n,false,uiText('Страница ')+n);previous=n;
  }
  container.append(node('span','page-summary',current+(exact?' / '+last:' / …')));
  add(container,'→',current+1,current>=last,uiText('Следующая страница'));add(container,'⇥',-1,exact&&current>=last,uiText('Последняя страница'));
}
function renderPages(data){const current=Math.floor(state.offset/state.pageSize)+1;for(const id of ['search-pager','search-pager-bottom'])paging($(id),current,data.page_count||0,data.total_exact!==false,n=>{if(n===-1)runSearch(false,true);else{state.offset=(n-1)*state.pageSize;runSearch(false);}document.querySelector('.results-pane').scrollIntoView({block:'start'});},uiText('результатов'));}
function renderSessionPages(data){for(const id of ['session-pager','session-pager-bottom'])paging($(id),data.page+1,data.page_count,true,n=>showSession(n===-1?-1:n-1),uiText('сессии'));}
document.querySelectorAll('input[name="context-author"],input[name="context-type"]').forEach(el=>el.addEventListener('change',()=>{if(state.session)showSession(0);}));
$('include-subagents').addEventListener('change',()=>{resetCollapsed();pendingFilters();if(state.session)showSession(0);});
$('reset-threads').addEventListener('click',()=>{resetCollapsed();pendingFilters();});
$('session-filter').addEventListener('change',filterChanged);


$('query').addEventListener('input',()=>{if(!$('query').value.trim()){resetCollapsed();runSearch();}});
