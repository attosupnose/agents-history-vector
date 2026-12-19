'use strict';
const favoriteSessions=new Set(),favoritePending=new Set();
let favoriteRows=[],favoritesReady=false;
state.excludedSessions=new Set();state.filterRevision=0;state.searchDirty=false;
try{const saved=JSON.parse(localStorage.getItem('agent-logs-excluded-sessions')||'[]');if(Array.isArray(saved))for(const id of saved.slice(0,200))if(typeof id==='string'&&id.length<=2048)state.excludedSessions.add(id);}catch(e){}
function saveExcludedSessions(){try{localStorage.setItem('agent-logs-excluded-sessions',JSON.stringify([...state.excludedSessions]));}catch(e){}}
function pendingFilters(){
  state.filterRevision++;state.searchDirty=true;cancelSearch(uiText('Фильтры изменены'));
  $('results-update').classList.add('needs-update');$('results-update').textContent=uiText('Обновить •');$('filters-pending').hidden=false;
  for(const id of ['search-pager','search-pager-bottom'])$(id).querySelectorAll('button').forEach(b=>b.disabled=true);
  renderQuickSummary();syncSessionButtons();
}
function appliedFilters(revision){
  if(revision!==state.filterRevision)return;
  state.searchDirty=false;$('results-update').classList.remove('needs-update');$('results-update').textContent=uiText('Обновить');$('filters-pending').hidden=true;
}
function excludeSession(sid){
  if(state.excludedSessions.size>=200&&!state.excludedSessions.has(sid)){error(uiText('Можно исключить до 200 сессий. Убери ненужные исключения.'));return;}
  state.excludedSessions.add(sid);saveExcludedSessions();resetCollapsed();pendingFilters();
}
function sessionActions(message){
  const row=node('div','session-footer');row.dataset.sessionId=message.session_id;
  const uuid=message.session_id.match(/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/i)?.[0]||message.session_id.split(':').at(-1);
  const agent=message.agent||message.session_id.split(':')[0];
  const agentTag=metadataButton('engine',agent,engines[agent]||agent,'session-agent');
  const machineTag=metadataButton('machine',message.machine||'local',machineName(message.machine),'session-machine');
  const id=node('button','session-id');id.type='button';id.dataset.copySession=uuid;
  id.title=uiText('Скопировать UUID сессии: ')+uuid;
  id.setAttribute('aria-label',id.title);
  const copyIcon=node('span','session-copy-icon','⧉');copyIcon.setAttribute('aria-hidden','true');
  const feedback=node('span','sr-only');feedback.setAttribute('role','status');
  id.append(node('strong','session-id-value',uuid),copyIcon,feedback);
  id.addEventListener('click',async event=>{
    event.stopPropagation();id.disabled=true;
    try{await copySessionId(uuid);id.classList.add('copied');copyIcon.textContent='✓';feedback.textContent=uiText('UUID сессии скопирован');id.title=uiText('Скопировано: ')+uuid;}
    catch(e){error(uiText('Не удалось скопировать ID сессии. Разреши браузеру доступ к буферу обмена или выдели ID вручную.'));}
    finally{id.disabled=false;setTimeout(()=>{id.classList.remove('copied');copyIcon.textContent='⧉';feedback.textContent='';id.title=uiText('Скопировать UUID сессии: ')+uuid;},1600);}
  });
  const star=node('button','session-favorite');star.type='button';star.dataset.favorite=message.session_id;
  star.addEventListener('click',()=>toggleFavorite(message.session_id));
  const minus=node('button','session-exclude','−');minus.type='button';minus.dataset.excludeSession=message.session_id;
  minus.title=uiText('Исключить эту сессию и её субагентов из поиска');minus.setAttribute('aria-label',uiText('Исключить сессию ')+message.session_id);
  minus.addEventListener('click',()=>excludeSession(message.session_id));row.append(agentTag,machineTag,id,star,minus);
  updateSessionButtons(row);return row;
}
async function copySessionId(value){
  try{if(navigator.clipboard?.writeText){await navigator.clipboard.writeText(value);return;}}catch(e){}
  const selection=window.getSelection(),ranges=selection?[...Array(selection.rangeCount)].map((_,i)=>selection.getRangeAt(i).cloneRange()):[];
  const focus=document.activeElement,helper=node('textarea','clipboard-helper');helper.value=value;helper.readOnly=true;
  document.body.append(helper);
  try{helper.select();if(!document.execCommand('copy'))throw new Error('Clipboard unavailable');}
  finally{helper.remove();focus?.focus({preventScroll:true});if(selection){selection.removeAllRanges();for(const range of ranges)selection.addRange(range);}}
}
function updateSessionButtons(root){
  for(const b of root.querySelectorAll('[data-favorite]')){
    const sid=b.dataset.favorite,active=favoriteSessions.has(sid);b.textContent=active?'★':'☆';b.classList.toggle('is-favorite',active);
    b.setAttribute('aria-pressed',String(active));b.setAttribute('aria-label',(active?uiText('Убрать из избранного сессию '):uiText('Добавить в избранное сессию '))+sid);
    b.title=active?uiText('Убрать сессию из избранного'):uiText('Добавить сессию в избранное');b.disabled=!favoritesReady||favoritePending.has(sid);
  }
  for(const b of root.querySelectorAll('[data-exclude-session]'))b.disabled=state.excludedSessions.has(b.dataset.excludeSession);
  for(const b of root.querySelectorAll('[data-rename-favorite]'))b.disabled=favoritePending.has(b.dataset.renameFavorite);
}
function syncSessionButtons(){updateSessionButtons(document);$('favorites-count').textContent=String(favoriteSessions.size);}
async function loadFavorites(){
  const data=await api('/api/favorites');favoriteRows=data.sessions;favoriteSessions.clear();for(const row of favoriteRows)favoriteSessions.add(row.session_id);
  favoritesReady=true;syncSessionButtons();renderFavorites();
  if(state.sessionInfo&&state.session===state.sessionInfo.session_id)renderSessionHeading({...state.sessionInfo,title:favoriteRows.find(row=>row.session_id===state.session)?.title||''});
}
async function toggleFavorite(sid){
  if(favoritePending.has(sid))return;favoritePending.add(sid);syncSessionButtons();
  try{await api('/api/favorites',{}, {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({session_id:sid,favorite:!favoriteSessions.has(sid)})});await loadFavorites();}
  catch(e){error(e.message);}finally{favoritePending.delete(sid);syncSessionButtons();}
}
function renderFavorites(){
  const body=$('favorites-body');body.replaceChildren();
  if(!favoriteRows.length){body.append(node('p','favorites-empty',uiText('Нажми ☆ под сообщением, чтобы сохранить сессию.')));return;}
  for(const row of favoriteRows){
    const item=node('article','favorite-row');
    const open=node('button','favorite-open',(row.title||projectName(row.launch_project))+workingFolderSuffix(row));open.type='button';
    open.title=uiText('Запуск: ')+(row.launch_project||uiText('неизвестно'))+uiText('\nПоследняя рабочая папка: ')+(row.project||uiText('неизвестно'));
    open.append(node('span','favorite-location',uiText('Запуск: ')+projectName(row.launch_project)+' · '+(engines[row.agent]||row.agent)+' · '+machineName(row.machine)),node('span','favorite-id',row.session_id));
    open.addEventListener('click',()=>{$('favorites-dialog').close();state.session=row.session_id;state.selected=null;showSession();});
    const rename=node('button','quiet favorite-rename',uiText('Переименовать'));rename.type='button';rename.dataset.renameFavorite=row.session_id;rename.setAttribute('aria-expanded','false');
    const editor=favoriteEditor(row,rename);editor.hidden=true;
    rename.addEventListener('click',()=>{editor.hidden=!editor.hidden;rename.setAttribute('aria-expanded',String(!editor.hidden));if(!editor.hidden){editor.querySelector('input').focus();editor.querySelector('input').select();}});
    const remove=node('button','session-favorite is-favorite','★');remove.type='button';remove.dataset.favorite=row.session_id;remove.addEventListener('click',()=>toggleFavorite(row.session_id));
    item.append(open,rename,remove,editor);body.append(item);
  }
  updateSessionButtons(body);
}
function workingFolderSuffix(info){
  const key=value=>(value||'').replace(/[\\/]+/g,'/').replace(/\/$/,'');
  return info.project&&key(info.project)!==key(info.launch_project)?' ('+projectName(info.project)+')':'';
}
function renderSessionHeading(info){
  state.sessionInfo=info;
  const folders=projectName(info.launch_project)+workingFolderSuffix(info);
  $('context-title').textContent=uiText('Сессия · ')+(info.title?info.title+' · ':'')+folders;
  $('context-title').title=info.session_id+uiText('\nЗапуск: ')+(info.launch_project||uiText('неизвестно'))+uiText('\nПоследняя рабочая папка: ')+(info.project||uiText('неизвестно'));
}
function favoriteEditor(row,opener){
  const form=node('form','favorite-editor');const input=node('input');input.type='text';input.maxLength=160;input.value=row.title||'';input.placeholder=uiText('Авто: ')+projectName(row.launch_project);input.setAttribute('aria-label',uiText('Название избранной сессии'));
  const hint=node('small','favorite-name-hint',uiText('Пустое имя — название папки запуска.'));
  const save=node('button','quiet',uiText('Сохранить'));save.type='submit';const cancel=node('button','quiet',uiText('Отмена'));cancel.type='button';
  const warning=node('span','favorite-name-error');warning.setAttribute('role','alert');
  cancel.addEventListener('click',()=>{input.value=row.title||'';warning.textContent='';form.hidden=true;opener.setAttribute('aria-expanded','false');opener.focus();});
  form.addEventListener('submit',async e=>{e.preventDefault();if(favoritePending.has(row.session_id))return;favoritePending.add(row.session_id);save.disabled=true;cancel.disabled=true;syncSessionButtons();warning.textContent='';
    try{await api('/api/favorites',{}, {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({session_id:row.session_id,title:input.value})});await loadFavorites();}
    catch(e){warning.textContent=e.message;}finally{favoritePending.delete(row.session_id);save.disabled=false;cancel.disabled=false;syncSessionButtons();}
  });
  form.append(input,save,cancel,hint,warning);return form;
}
$('results-update').addEventListener('click',()=>{resetCollapsed();runSearch();});
$('favorites-open').addEventListener('click',async()=>{$('favorites-dialog').showModal();try{await loadFavorites();}catch(e){$('favorites-body').replaceChildren(node('p','error',e.message));}});
$('favorites-close').addEventListener('click',()=>$('favorites-dialog').close());
$('favorites-dialog').addEventListener('click',e=>{if(e.target===$('favorites-dialog')){const r=e.target.getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)e.target.close();}});
window.addEventListener('resize',()=>{for(const id of ['search-pager','search-pager-bottom','session-pager','session-pager-bottom']){const el=$(id);if(el.pagerState)paging(el,...el.pagerState);}if(state.searchDirty)for(const id of ['search-pager','search-pager-bottom'])$(id).querySelectorAll('button').forEach(b=>b.disabled=true);});
api('/api/version').then(data=>{$('site-version').textContent='v'+data.version;}).catch(()=>{});
loadFavorites().catch(e=>error(e.message));renderQuickSummary();refresh();runSearch();
