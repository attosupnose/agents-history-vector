'use strict';
let statisticsRequest=0;
const statisticsTypes=[['user',uiText('Мои сообщения')],['assistant',uiText('Ответы агента')],['final','Final'],['reasoning',uiText('Рассуждения')],['tool_call',uiText('Вызовы тулов')],['tool_output',uiText('Результаты тулов')],['turn_end',uiText('Конец хода')],['other',uiText('Служебный контекст / прочее')]];
function statisticsNumber(value){return Number(value||0).toLocaleString(uiLocale);}
function renderStatistics(data){
    const usageMap=new Map((data.usage?.agents||[]).map(item=>[item.agent,item]));const stateMap=new Map((data.usage?.reported_states||[]).map(item=>[item.agent,item]));for(const item of data.agents){item.usage=usageMap.get(item.agent)||{};item.reportedState=stateMap.get(item.agent)||{};}data.totals.usage=data.usage?.totals||{};data.totals.reportedState=data.usage?.reported_state_totals||{};const columns=[...data.agents,data.totals];
    const body=$('statistics-body');body.replaceChildren();
    const summary=node('p','statistics-summary');summary.append(node('strong','',statisticsNumber(data.totals.messages)),document.createTextNode(uiText(' записей истории · ')+statisticsNumber(data.totals.sessions)+uiText(' сессий')));
    const wrap=node('div','statistics-table-scroll'+(data.agents.length>2?' many-sources':''));
    const table=node('table','statistics-table');
    const head=node('thead');const header=node('tr');const name=node('th','',uiText('Показатель'));name.scope='col';header.append(name);
    for(const item of data.agents){const cell=node('th','',engines[item.agent]||item.agent);cell.scope='col';header.append(cell);}
    const all=node('th','statistics-total',uiText('Всего'));all.scope='col';header.append(all);head.append(header);table.append(head);
    const rows=node('tbody');
    function section(label){const row=node('tr','statistics-section');const cell=node('th','',label);cell.colSpan=columns.length+1;row.append(cell);rows.append(row);}
    function metric(label,get,cls=''){const row=node('tr',cls);const cell=node('th','',label);cell.scope='row';row.append(cell);for(let i=0;i<columns.length;i++){const value=node('td',i===columns.length-1?'statistics-total':'',get(columns[i]));row.append(value);}rows.append(row);}
    metric(uiText('Всего записей'),item=>statisticsNumber(item.messages),'statistics-main-row');
    metric(uiText('Сессии'),item=>statisticsNumber(item.sessions));
    metric(uiText('Проекты'),item=>statisticsNumber(item.projects));
    metric(uiText('Файлы с сообщениями'),item=>statisticsNumber(item.files));
    section(uiText('Токены и кеш'));
    metric(uiText('Вызовы / дельты с usage'),item=>usageNumber(item.usage.records));
    for(const [key,label] of [['input_total',uiText('Ввод, всего')],['input_uncached',uiText('Ввод без кеша')],['cache_read',uiText('Кеш: чтение')],['cache_write',uiText('Кеш: запись')],['cache_write_5m',uiText('Запись кеша: 5 мин')],['cache_write_1h',uiText('Запись кеша: 1 час')],['output',uiText('Вывод, включая рассуждения')],['reasoning',uiText('Из вывода: рассуждения')]])metric(label,item=>usageNumber(item.usage[key]));
    metric(uiText('Доля чтения кеша'),item=>item.usage.cache_hit_percent===null||item.usage.cache_hit_percent===undefined?'—':usageNumber(item.usage.cache_hit_percent,2)+'%');
    metric(uiText('Сумма времени API-запросов'),item=>usageSeconds(item.usage.duration_ms));
    metric(uiText('Сумма времени до первого токена'),item=>usageSeconds(item.usage.ttft_ms));
    metric(uiText('Поиск / загрузка веб-страниц'),item=>usageNumber(item.usage.web_search_requests)+' / '+usageNumber(item.usage.web_fetch_requests));
    metric(uiText('Повторы API-запросов'),item=>usageNumber(item.usage.retries));
    metric(uiText('Превышения контекста'),item=>usageNumber(item.usage.context_exceeded));
    metric(uiText('Отмены пользователем'),item=>usageNumber(item.usage.cancellations));
    section(uiText('Дополнительные показатели из cost-state'));
    metric(uiText('Расчет агента, USD'),item=>usageNumber(item.reportedState.reported_cost_usd,4));
    metric(uiText('API-время, включая повторы'),item=>usageSeconds(item.reportedState.api_duration_ms));
    metric(uiText('API-время без повторов'),item=>usageSeconds(item.reportedState.api_no_retries_ms));
    metric(uiText('Время сессий из cost-state'),item=>usageSeconds(item.reportedState.total_duration_ms));
    metric(uiText('Время тулов'),item=>usageSeconds(item.reportedState.tool_duration_ms));
    metric(uiText('Добавлено / удалено строк'),item=>usageNumber(item.reportedState.lines_added)+' / '+usageNumber(item.reportedState.lines_removed));
    section(uiText('Типы записей'));
    for(const [key,label] of statisticsTypes)metric(label,item=>statisticsNumber(item.types[key]));
    section(uiText('Служебные сессии'));
    metric(uiText('Записи в скрытых служебных сессиях'),item=>statisticsNumber(item.internal_messages));
    metric(uiText('Скрытые служебные сессии'),item=>statisticsNumber(item.internal_sessions));
    section(uiText('Поиск по смыслу'));
    metric(uiText('Полностью индексировано / доступно'),item=>statisticsNumber(item.semantic_indexed)+' / '+statisticsNumber(item.semantic_eligible));
    metric(uiText('Векторные фрагменты'),item=>statisticsNumber(item.semantic_units));
    section(uiText('Период истории'));
    metric(uiText('Первое сообщение'),item=>item.first_at?date(item.first_at).replace(', ','\n'):'—','statistics-date-row');
    metric(uiText('Последнее сообщение'),item=>item.last_at?date(item.last_at).replace(', ','\n'):'—','statistics-date-row');
    table.append(rows);wrap.append(table);
    const note=node('p','statistics-note',uiText('Типы записей складываются в общий счетчик; Final учтен отдельно от обычных ответов. Служебные сессии — часть общего числа и по умолчанию скрыты в поиске. Проект, общий для нескольких агентов, в колонке «Всего» учитывается один раз.'));
    body.append(summary);if(data.agents.length>2)body.append(node('p','statistics-note statistics-mobile-hint',uiText('Таблицу можно прокрутить по горизонтали.')));body.append(wrap,note);renderUsageDetails(data,body);
    if(!data.agents.length)body.append(node('p','statistics-note',uiText('История еще не импортирована.')));
    const future=['claude','opencode'].filter(agent=>!data.agents.some(item=>item.agent===agent));
    if(future.length)body.append(node('p','statistics-note',future.map(agent=>engines[agent]).join(uiText(' и '))+uiText(' — источники пока не подключены.')));
    $('statistics-updated').textContent=uiText('Снимок базы: ')+date(data.generated_at);
    const headline=document.querySelector('#stats .stat:nth-child(2) strong');if(headline)headline.textContent=statisticsNumber(data.totals.messages);
}
async function loadStatistics(){
    const ticket=++statisticsRequest;$('statistics-refresh').disabled=true;$('statistics-updated').textContent=uiText('Загружаем…');
    try{const data=await api('/api/statistics');if(ticket!==statisticsRequest)return;renderStatistics(data);}
    catch(e){if(ticket!==statisticsRequest)return;const message=node('p','error',e.message);message.setAttribute('role','alert');$('statistics-body').replaceChildren(message);$('statistics-updated').textContent=uiText('Не удалось загрузить статистику');}
    finally{if(ticket===statisticsRequest)$('statistics-refresh').disabled=false;}
}
$('statistics-open').addEventListener('click',()=>{if(!$('statistics-dialog').open){$('statistics-dialog').showModal();$('statistics-dialog').scrollTop=0;}loadStatistics();});
$('statistics-close').addEventListener('click',()=>$('statistics-dialog').close());
$('statistics-refresh').addEventListener('click',loadStatistics);
$('statistics-dialog').addEventListener('click',event=>{const dialog=$('statistics-dialog');const bounds=dialog.getBoundingClientRect();if(event.target===dialog&&(event.clientX<bounds.left||event.clientX>bounds.right||event.clientY<bounds.top||event.clientY>bounds.bottom))dialog.close();});
