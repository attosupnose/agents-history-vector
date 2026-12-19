'use strict';
(() => {
  const form = document.getElementById('schedule-form');
  const start = document.getElementById('schedule-start');
  const end = document.getElementById('schedule-end');
  const zone = document.getElementById('schedule-zone');
  const remove = document.getElementById('schedule-remove');
  const output = document.getElementById('schedule-result');
  for (let hour=0; hour<24; hour++) {
    for (const select of [start,end]) select.add(new Option(String(hour).padStart(2,'0')+':00',hour));
  }
  let busy = false;
  let loaded = false;
  async function update(payload) {
    if (busy) return;
    busy = true;
    for (const el of form.querySelectorAll('button,select')) el.disabled = true;
    output.textContent = uiText('Загрузка…');
    try {
      const response = await fetch('/api/schedule',payload ? {
        method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload)
      } : {});
      const data = await response.json();
      if (!response.ok) throw new Error(data.error);
      if (!data.supported) {
        output.textContent = uiText('Планировщик доступен только в Windows');
        return;
      }
      start.value = data.start_hour;
      end.value = data.end_hour;
      zone.value = data.timezone;
      output.textContent = uiText(data.installed?'Установлено':'Не установлено');
      loaded = true;
      for (const el of form.querySelectorAll('button,select')) el.disabled = false;
      remove.disabled = !data.installed;
    } catch (error) {
      output.textContent = error.message;
      loaded = false;
      if (payload) for (const el of form.querySelectorAll('button,select')) el.disabled = false;
    } finally {busy = false;}
  }
  document.getElementById('tab-sync').addEventListener('schedule-open',()=>{if (!loaded) update();});
  form.onsubmit = event => {
    event.preventDefault();
    if (+start.value >= +end.value) {
      output.textContent = uiText('Начало должно быть раньше окончания');
      return;
    }
    update({operation:'install',start_hour:+start.value,end_hour:+end.value,timezone:zone.value});
  };
  remove.onclick = () => update({operation:'remove'});
})();
