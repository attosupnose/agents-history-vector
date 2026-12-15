"""Human-readable manual refresh output; JSON remains the CLI default."""
from datetime import datetime


def machine_name(value):
    return 'Этот ПК' if value == 'local' else value or 'Неизвестный ПК'


def seconds(value):
    return f'{value or 0:.2f} с'


class RefreshReporter:
    def __init__(self,write=None):
        self.write=write or (lambda text:print(text,flush=True))
        self.issues={}
        self.reported=set()
        self.write('\nОбновление: '+datetime.now().astimezone().strftime('%d.%m.%Y %H:%M:%S %z'))

    def __call__(self,event):
        status=event.get('status')
        machine=event.get('machine')
        label=machine_name(machine)
        agent={'codex':'Codex','claude':'Claude','zcode':'Zcode'}.get(event.get('agent'),event.get('agent',''))
        source=event.get('source','')
        if status in ('skipped','unavailable','missing'):
            reason=event.get('reason') or event.get('error') or 'папки журналов не найдены'
            reason=reason.replace(': paused',': на паузе').replace(': poweroff',': выключена').replace(': saved',': сохранена')
            issue=('ОШИБКА: ' if status=='unavailable' else 'пропуск: ')+reason
            self.issues.setdefault(machine,set()).add(issue)
            key=(machine,issue)
            if key not in self.reported:
                self.reported.add(key);self.write(f'{label}: {issue}')
        elif status in ('checking_local','syncing'):
            action='проверка файлов' if status=='checking_local' else 'загрузка по SSH'
            self.write(f'{label} / {agent} [{source}]: {action}…')
        elif status=='ready':
            inventory=event.get('inventory',{})
            count=inventory.get('files_found')
            self.write(f'{label} / {agent}: найдено файлов {count if count is not None else "неизвестно"}')
        elif event.get('stage')=='vectors':
            self.write('Векторизация: '+event.get('device','cpu')+'…')
        elif status=='processing':
            self.write('Чтение статистики токенов…')
        elif 'file' in event and event.get('error'):
            self.write(f'ОШИБКА файла {event["file"]}: {event["error"]}')
        elif 'units_added' in event:
            self.write(f'Векторизация: сообщений {event.get("messages_added",0)}, векторов {event["units_added"]}; прошло {seconds(event.get("elapsed_seconds"))}')
        elif source=='Общая история Claude':
            self.write(f'Проверка дублей Claude: {seconds(event.get("elapsed_seconds"))}')
        elif source=='Codex usage':
            self.write(f'Токены: обработано записей {event.get("records",0)}')
        elif source=='Zcode SQLite':
            self.write(f'Zcode: обработано частей {event.get("parts_processed",0)}, добавлено записей {event.get("messages_added",0)}')
        elif source=='Индекс по датам':
            self.write(f'Индекс векторов по датам: обработано до № {event.get("copied_through",0)}')
        elif 'files_found' in event and 'messages_added' in event and not status:
            self.write(f'Импорт: добавлено записей {event["messages_added"]}; прошло {seconds(event.get("elapsed_seconds"))}')

    def finish(self,result):
        imported=result.get('import',{});vectors=result.get('vectors',{});timings=result.get('timings',{})
        if result.get('status')=='already_running':
            self.write('Пропуск: другое обновление уже выполняется.');return
        machines={}
        for row in imported.get('source_results',[]):
            machine=machines.setdefault(row['machine'],dict(new_files=0,changed_files=0,messages_added=0,errors=0,elapsed_seconds=0.,sources=[]))
            machine['sources'].append(row)
            for key in ('new_files','changed_files','messages_added','errors','elapsed_seconds'):
                machine[key]+=row.get(key,0)
        vector_machines={row['machine']:row for row in vectors.get('machine_results',[])}
        self.write('\nИтог по машинам:')
        for machine in dict.fromkeys([*machines,*self.issues,*vector_machines]):
            row=machines.get(machine);vec=vector_machines.get(machine,{})
            self.write(machine_name(machine)+':')
            if row:
                self.write(f'  Файлы: новых {row["new_files"]}, изменено {row["changed_files"]}. Добавлено записей: {row["messages_added"]}. Чтение: {seconds(row["elapsed_seconds"])}.')
                for source in row['sources']:
                    self.write(f'    {source["agent"]} [{source["source"]}]: новых файлов {source.get("new_files",0)}, изменено {source.get("changed_files",0)}, записей +{source.get("messages_added",0)}; {seconds(source.get("elapsed_seconds"))}')
                if row['errors']:self.write(f'  Ошибок чтения: {row["errors"]}.')
            for issue in sorted(self.issues.get(machine,())):self.write('  '+issue)
            if row or vec:
                self.write(f'  Векторизация: сообщений {vec.get("messages_added",0)}, векторов {vec.get("units_added",0)}.')
        self.write(f'\nИмпорт всего: записей +{imported.get("messages_added",0)}; {seconds(timings.get("import_seconds"))} (включая проверку источников и токенов).')
        self.write(f'Ошибки: файлов {imported.get("errors",0)}, источников {imported.get("source_errors",0)}; пропущено источников {imported.get("source_skips",0)}.')
        if vectors.get('idle'):
            self.write(f'Векторы: новых нет, очередь пуста; {seconds(timings.get("vector_seconds"))}. Модель не загружалась.')
        elif vectors.get('status')=='already_running':
            self.write('Векторизация пропущена: другой процесс уже выполняет обновление.')
        elif vectors:
            self.write(f'Векторы всего: сообщений {vectors.get("messages_added",0)}, векторов {vectors.get("units_added",0)}; {seconds(timings.get("vector_seconds"))}, устройство {vectors.get("device","?")}. Время общее для всех машин.')
            self.write(f'  Модель: {seconds(vectors.get("model_seconds"))}; подготовка: {seconds(vectors.get("selection_seconds"))}; расчёт: {seconds(vectors.get("embedding_seconds"))}; SQLite: {seconds(vectors.get("database_seconds"))}; счётчики: {seconds(vectors.get("coverage_seconds"))}.')
        else:self.write('Векторизация не запускалась: исчерпан лимит времени.')
        state=result.get('status','completed')
        state={'completed':'завершено','paused':'лимит времени, продолжится следующим запуском'}.get(state,state)
        if imported.get('errors') or imported.get('source_errors'):state+='; с ошибками, см. выше'
        self.write(f'Итого: {seconds(timings.get("total_seconds"))}; {state}.')
