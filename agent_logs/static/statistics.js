'use strict';
let statisticsRequest=0;
const statisticsTypes=[['user','Мои сообщения'],['assistant','Ответы агента'],['final','Final'],['reasoning','Рассуждения'],['tool_call','Вызовы тулов'],['tool_output','Результаты тулов'],['turn_end','Конец хода'],['other','Служебный контекст / прочее']];
function statisticsNumber(value){return Number(value||0).toLocaleString('ru-RU');}
function renderStatistics(data){
    const usageMap=new Map((data.usage?.agents||[]).map(item=>[item.agent,item]));const stateMap=new Map((data.usage?.reported_states||[]).map(item=>[item.agent,item]));for(const item of data.agents){item.usage=usageMap.get(item.agent)||{};item.reportedState=stateMap.get(item.agent)||{};}data.totals.usage=data.usage?.totals||{};data.totals.reportedState=data.usage?.reported_state_totals||{};const columns=[...data.agents,data.totals];
    const body=$('statistics-body');body.replaceChildren();
    const summary=node('p','statistics-summary');summary.append(node('strong','',statisticsNumber(data.totals.messages)),document.createTextNode(' записей истории · '+statisticsNumber(data.totals.sessions)+' сессий'));
    const wrap=node('div','statistics-table-scroll'+(data.agents.length>2?' many-sources':''));
    const table=node('table','statistics-table');
    const head=node('thead');const header=node('tr');const name=node('th','','Показатель');name.scope='col';header.append(name);
    for(const item of data.agents){const cell=node('th','',engines[item.agent]||item.agent);cell.scope='col';header.append(cell);}
    const all=node('th','statistics-total','Всего');all.scope='col';header.append(all);head.append(header);table.append(head);
    const rows=node('tbody');
    function section(label){const row=node('tr','statistics-section');const cell=node('th','',label);cell.colSpan=columns.length+1;row.append(cell);rows.append(row);}
    function metric(label,get,cls=''){const row=node('tr',cls);const cell=node('th','',label);cell.scope='row';row.append(cell);for(let i=0;i<columns.length;i++){const value=node('td',i===columns.length-1?'statistics-total':'',get(columns[i]));row.append(value);}rows.append(row);}
    metric('Всего записей',item=>statisticsNumber(item.messages),'statistics-main-row');
    metric('Сессии',item=>statisticsNumber(item.sessions));
    metric('Проекты',item=>statisticsNumber(item.projects));
    metric('Файлы с сообщениями',item=>statisticsNumber(item.files));
    section('Токены и кеш');
    metric('Вызовы / дельты с usage',item=>usageNumber(item.usage.records));
    for(const [key,label] of [['input_total','Ввод, всего'],['input_uncached','Ввод без кеша'],['cache_read','Кеш: чтение'],['cache_write','Кеш: запись'],['cache_write_5m','Запись кеша: 5 мин'],['cache_write_1h','Запись кеша: 1 час'],['output','Вывод, включая рассуждения'],['reasoning','Из вывода: рассуждения']])metric(label,item=>usageNumber(item.usage[key]));
    metric('Доля чтения кеша',item=>item.usage.cache_hit_percent===null||item.usage.cache_hit_percent===undefined?'—':usageNumber(item.usage.cache_hit_percent,2)+'%');
    metric('Сумма времени API-запросов',item=>usageSeconds(item.usage.duration_ms));
    metric('Сумма времени до первого токена',item=>usageSeconds(item.usage.ttft_ms));
    metric('Поиск / загрузка веб-страниц',item=>usageNumber(item.usage.web_search_requests)+' / '+usageNumber(item.usage.web_fetch_requests));
    metric('Повторы API-запросов',item=>usageNumber(item.usage.retries));
    metric('Превышения контекста',item=>usageNumber(item.usage.context_exceeded));
    metric('Отмены пользователем',item=>usageNumber(item.usage.cancellations));
    section('Дополнительные показатели из cost-state');
    metric('Расчет агента, USD',item=>usageNumber(item.reportedState.reported_cost_usd,4));
    metric('API-время, включая повторы',item=>usageSeconds(item.reportedState.api_duration_ms));
    metric('API-время без повторов',item=>usageSeconds(item.reportedState.api_no_retries_ms));
    metric('Время сессий из cost-state',item=>usageSeconds(item.reportedState.total_duration_ms));
    metric('Время тулов',item=>usageSeconds(item.reportedState.tool_duration_ms));
    metric('Добавлено / удалено строк',item=>usageNumber(item.reportedState.lines_added)+' / '+usageNumber(item.reportedState.lines_removed));
    section('Типы записей');
    for(const [key,label] of statisticsTypes)metric(label,item=>statisticsNumber(item.types[key]));
    section('Служебные сессии');
    metric('Записи в скрытых служебных сессиях',item=>statisticsNumber(item.internal_messages));
    metric('Скрытые служебные сессии',item=>statisticsNumber(item.internal_sessions));
    section('Поиск по смыслу');
    metric('Полностью индексировано / доступно',item=>statisticsNumber(item.semantic_indexed)+' / '+statisticsNumber(item.semantic_eligible));
    metric('Векторные фрагменты',item=>statisticsNumber(item.semantic_units));
    section('Период истории');
    metric('Первое сообщение',item=>item.first_at?date(item.first_at).replace(', ','\n'):'—','statistics-date-row');
    metric('Последнее сообщение',item=>item.last_at?date(item.last_at).replace(', ','\n'):'—','statistics-date-row');
    table.append(rows);wrap.append(table);
    const note=node('p','statistics-note','Типы записей складываются в общий счетчик; Final учтен отдельно от обычных ответов. Служебные сессии — часть общего числа и по умолчанию скрыты в поиске. Проект, общий для нескольких агентов, в колонке «Всего» учитывается один раз.');
    body.append(summary);if(data.agents.length>2)body.append(node('p','statistics-note statistics-mobile-hint','Таблицу можно прокрутить по горизонтали.'));body.append(wrap,note);renderUsageDetails(data,body);
    if(!data.agents.length)body.append(node('p','statistics-note','История еще не импортирована.'));
    const future=['claude','opencode'].filter(agent=>!data.agents.some(item=>item.agent===agent));
    if(future.length)body.append(node('p','statistics-note',future.map(agent=>engines[agent]).join(' и ')+' — источники пока не подключены.'));
    $('statistics-updated').textContent='Снимок базы: '+date(data.generated_at);
    const headline=document.querySelector('#stats .stat:nth-child(2) strong');if(headline)headline.textContent=statisticsNumber(data.totals.messages);
}
async function loadStatistics(){
    const ticket=++statisticsRequest;$('statistics-refresh').disabled=true;$('statistics-updated').textContent='Загружаем…';
    try{const data=await api('/api/statistics');if(ticket!==statisticsRequest)return;renderStatistics(data);}
    catch(e){if(ticket!==statisticsRequest)return;const message=node('p','error',e.message);message.setAttribute('role','alert');$('statistics-body').replaceChildren(message);$('statistics-updated').textContent='Не удалось загрузить статистику';}
    finally{if(ticket===statisticsRequest)$('statistics-refresh').disabled=false;}
}
$('statistics-open').addEventListener('click',()=>{if(!$('statistics-dialog').open){$('statistics-dialog').showModal();$('statistics-dialog').scrollTop=0;}loadStatistics();});
$('statistics-close').addEventListener('click',()=>$('statistics-dialog').close());
$('statistics-refresh').addEventListener('click',loadStatistics);
$('statistics-dialog').addEventListener('click',event=>{const dialog=$('statistics-dialog');const bounds=dialog.getBoundingClientRect();if(event.target===dialog&&(event.clientX<bounds.left||event.clientX>bounds.right||event.clientY<bounds.top||event.clientY>bounds.bottom))dialog.close();});
