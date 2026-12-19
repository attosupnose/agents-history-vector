'use strict';
function usageNumber(value,digits=0){return value===null||value===undefined?'—':Number(value).toLocaleString(uiLocale,{maximumFractionDigits:digits});}
function usageSeconds(value){return value===null||value===undefined?'—':usageNumber(value/1000,1)+uiText(' с');}
function statisticsDetails(label,headers,rows){
    const details=node('details','statistics-details');details.append(node('summary','',label));
    const wrap=node('div','statistics-table-scroll many-sources');const table=node('table','statistics-table statistics-detail-table');const head=node('thead');const tr=node('tr');
    for(const label of headers){const th=node('th','',label);th.scope='col';tr.append(th);}head.append(tr);table.append(head);
    const body=node('tbody');for(const values of rows){const row=node('tr');for(const value of values)row.append(node('td','',String(value)));body.append(row);}table.append(body);wrap.append(table);details.append(wrap);return details;
}
function renderUsageDetails(data,body){
    if(!data.usage)return;
    const u=data.usage;
    const backfill=u.codex_backfill;
    if(data.totals.shared_history_copies)body.append(node('p','statistics-note',(uiEnglish?`Shared Claude history: ${statisticsNumber(data.totals.shared_history_copies)} duplicates. Search, counts and new vectors count each once. Branch context is preserved.`:`Общая история веток Claude: ${statisticsNumber(data.totals.shared_history_copies)} повторных вхождений. Поиск, счетчики и новые векторы учитывают их один раз; полный контекст каждой ветки сохранен.`)));
    body.append(node('p','statistics-note',uiText('Ввод включает чтение и запись кеша. Рассуждения входят в вывод; в общий расход их повторно не прибавляем. «—» означает отсутствие поля в логах. Доля кеша рассчитана по записям с известными вводом и cache-read.')));
    body.append(node('p','statistics-note',uiText('Cost-state — снимки расчета агента; ветки могут включать общий прежний расход, поэтому сумма снимков не равна расходу API. Токены API дедуплицированы отдельно. Сумма времени параллельных запросов отличается от времени по часам.')));
    body.append(node('p','statistics-note',(uiEnglish?`Codex usage: ${statisticsNumber(backfill.scanned_files)} / ${statisticsNumber(backfill.files)} files read. Active files will update on the next pass.`:`Учет Codex: прочитано ${statisticsNumber(backfill.scanned_files)} / ${statisticsNumber(backfill.files)} файлов. Изменения активных файлов попадут в следующий проход.`)));
    if(u.reported_state_totals.unknown_model_sessions)body.append(node('p','statistics-note',uiText('В расчете стоимости Claude есть сессии с неизвестными тарифами. Суммы cost-state могут быть неполными; это расчет самого агента из логов.')));
    const models=u.models.map(m=>[engines[m.agent]||m.agent,m.model,m.provider||'—',statisticsNumber(m.records),usageNumber(m.input_total),usageNumber(m.cache_read),usageNumber(m.cache_write),usageNumber(m.output),usageNumber(m.reasoning),usageSeconds(m.duration_ms)]);
    if(models.length)body.append(statisticsDetails(uiText('Модели и провайдеры · ')+models.length,[uiText('Агент'),uiText('Модель'),uiText('Провайдер'),'Usage',uiText('Ввод'),uiText('Кеш: чтение'),uiText('Кеш: запись'),uiText('Вывод'),uiText('Рассуждения'),uiText('API-время')],models));
    if(data.machines.length>data.agents.length)body.append(statisticsDetails(uiText('По компьютерам'),[uiText('Агент'),uiText('ПК'),uiText('Сессии'),uiText('Записи')],data.machines.map(m=>[engines[m.agent]||m.agent,m.machine,statisticsNumber(m.sessions),statisticsNumber(m.messages)])));
    const sourceLabels={ok:uiText('Обновлен'),missing:uiText('Не найден'),paused:uiText('Продолжится'),syncing:uiText('Сбор'),error:uiText('Ошибка'),disabled:uiText('Отключен'),removed:uiText('Убран из конфига')};
    if(data.sources.length)body.append(statisticsDetails(uiText('Источники · ')+data.sources.length,[uiText('Агент'),uiText('ПК / id'),uiText('Подключение'),uiText('Состояние'),uiText('Файлы: прочитано / найдено'),uiText('Зеркало SSH'),uiText('Уникальные записи'),uiText('Последний сбор')],data.sources.map(s=>[engines[s.agent]||s.agent,s.machine+' / '+s.id,s.transport,sourceLabels[s.status]||s.status,statisticsNumber(s.complete_files)+' / '+statisticsNumber(s.inventory?.files_found??s.files),s.transport==='ssh'?statisticsNumber(s.inventory?.cached_files??s.files):'—',statisticsNumber(s.messages),date(s.updated_at)+(s.error?' · '+s.error:'')])));
    if(data.sources.length)body.append(node('p','statistics-note',uiText('Состояние источника относится к сбору файлов. Число записей показывает первое сохраненное местоположение; копии Claude с теми же ID не увеличивают историю и расход. «archive» — архив на основном ПК, исходный компьютер в этих копиях может быть неизвестен.')));
    if(u.limits.length)body.append(statisticsDetails(uiText('Снимки лимитов из журналов'),[uiText('Агент / ПК'),uiText('Окно'),uiText('Использовано'),uiText('Сброс'),uiText('Снимок')],u.limits.map(l=>[engines[l.agent]+' / '+l.machine,(l.window_minutes||'?')+uiText(' мин · ')+l.window,usageNumber(l.used_percent,2)+'%',l.resets_at?date(l.resets_at):'—',date(l.observed_at)])));
}
