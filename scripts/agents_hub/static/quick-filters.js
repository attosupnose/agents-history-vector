'use strict';
// Shared metadata actions for search cards and full conversation messages.
const machineLabels={local:uiText('Этот ПК')};
function machineName(value){return Object.hasOwn(machineLabels,value)?machineLabels[value]:value||uiText('Этот ПК');}
function filterSelection(name){const all=[...document.querySelectorAll('input[name="'+name+'"]')];const chosen=all.filter(el=>el.checked).map(el=>el.value);return chosen.length===all.length?null:chosen;}
function ensureFilterChoice(name,value,label){
  const existing=[...document.querySelectorAll('input[name="'+name+'"]')];let input=existing.find(el=>el.value===value);
  if(input)return input;
  const parent=name==='machine'?$('machine-filters'):document.querySelector('.engine-filters');
  const chip=node('label','type-chip');input=node('input');input.type='checkbox';input.name=name;input.value=value;input.checked=existing.every(el=>el.checked);
  input.addEventListener('change',()=>{renderQuickSummary();filterChanged();});chip.append(input,document.createTextNode(label));parent.append(chip);return input;
}
function metadataButton(kind,value,label,extra=''){
  const button=node('button','meta-filter '+extra,label+' ▾');button.type='button';button.dataset.facet=kind;button.dataset.value=value;
  button.title=(kind==='project'?value:label)+uiText(' · изменить фильтр поиска');button.setAttribute('aria-haspopup','menu');button.setAttribute('aria-expanded','false');
  button.addEventListener('click',event=>{event.stopPropagation();openFacetMenu(button,kind,value,label);});return button;
}
function messageTags(message){
  const tags=node('div','message-tags');
  tags.append(metadataButton('project',message.project||'',projectName(message.project),'project-tag'),metadataButton('author',message.role==='user'?'user':'agent',message.role==='user'?uiText('Пользователь'):uiText('Агент')));
  return tags;
}
function typeLabel(message){return message.kind==='reasoning'?uiText('Рассуждение'):message.kind==='turn_end'?uiText('Конец хода'):message.role==='tool'||['tool_call','tool_output'].includes(message.kind)?uiText('Инструмент'):message.channel==='final'?'Final':uiText('Сообщение');}
const facetMenu=node('div','facet-menu');facetMenu.id='facet-menu';facetMenu.hidden=true;facetMenu.setAttribute('role','menu');document.body.append(facetMenu);
let facetOpener=null;
function closeFacetMenu(restoreFocus=false){facetMenu.hidden=true;if(facetOpener){facetOpener.setAttribute('aria-expanded','false');if(restoreFocus&&facetOpener.isConnected)facetOpener.focus();}facetOpener=null;}
function openFacetMenu(opener,kind,value,label){
  const wasOpen=facetOpener===opener&&!facetMenu.hidden;closeFacetMenu();if(wasOpen)return;
  facetOpener=opener;opener.setAttribute('aria-expanded','true');facetMenu.replaceChildren(node('div','facet-menu-title',({project:uiText('Проект'),engine:uiText('Агент'),machine:uiText('Место поиска'),author:uiText('Автор')})[kind]+' · '+label));
  for(const [action,text]of [['only',uiText('Искать только: ')+label],['exclude',uiText('Исключить из поиска')],['add',uiText('Добавить к выбранным')]]){
    const button=node('button','facet-action',text);button.type='button';button.setAttribute('role','menuitem');button.dataset.action=action;
    button.addEventListener('click',()=>{closeFacetMenu();applyFacet(kind,value,action);});facetMenu.append(button);
  }
  facetMenu.hidden=false;positionFacetMenu();
  facetMenu.querySelector('button').focus();
}
function positionFacetMenu(){
  if(facetMenu.hidden||!facetOpener)return;
  if(!facetOpener.isConnected){closeFacetMenu();return;}
  const rect=facetOpener.getBoundingClientRect();const width=facetMenu.offsetWidth;const height=facetMenu.offsetHeight;
  facetMenu.style.left=Math.max(8,Math.min(rect.left,window.innerWidth-width-8))+'px';facetMenu.style.top=Math.max(8,Math.min(rect.bottom+6,window.innerHeight-height-8))+'px';
}
function applyFacet(kind,value,action){
  if(kind==='project'){
    if(action==='only'){state.included.clear();state.excluded.clear();state.included.add(value);}
    else if(action==='exclude'){state.included.delete(value);state.excluded.add(value);}
    else{state.excluded.delete(value);state.included.add(value);}
  }else{
    const name=kind==='author'?'search-author':kind==='engine'?'engine':'machine';
    if(kind!=='author')ensureFilterChoice(name,value,kind==='machine'?machineName(value):engines[value]||value);
    for(const input of document.querySelectorAll('input[name="'+name+'"]')){
      if(action==='only')input.checked=input.value===value;
      else if(input.value===value)input.checked=action==='add';
    }
  }
  renderProjects();renderQuickSummary();resetCollapsed();pendingFilters();
}
function renderQuickSummary(){
  const panel=$('active-filters');panel.replaceChildren();
  function chip(text,title,remove){const button=node('button','active-filter',text+' ×');button.type='button';button.title=title;button.setAttribute('aria-label',uiText('Убрать фильтр ')+title);button.addEventListener('click',()=>{remove();renderProjects();resetCollapsed();pendingFilters();});panel.append(button);}
  for(const project of state.included)chip(uiText('Проект: ')+projectName(project),project||uiText('Без проекта'),()=>state.included.delete(project));
  for(const project of state.excluded)chip(uiText('Без проекта: ')+projectName(project),project||uiText('Без проекта'),()=>state.excluded.delete(project));
  for(const sid of state.excludedSessions||[])chip(uiText('Без сессии: ')+sid,sid,()=>{state.excludedSessions.delete(sid);saveExcludedSessions();syncSessionButtons();});
  for(const [name,title]of [['engine',uiText('агента')],['machine',uiText('места')],['search-author',uiText('автора')]]){
    for(const input of document.querySelectorAll('input[name="'+name+'"]:not(:checked)')){
      const label=name==='machine'?machineName(input.value):name==='engine'?(engines[input.value]||input.value):input.value==='user'?uiText('Пользователь'):uiText('Агент');
      chip(uiText('Без ')+title+': '+label,label,()=>{input.checked=true;});
    }
  }
  if(panel.children.length){const reset=node('button','quiet',uiText('Сбросить быстрые фильтры'));reset.type='button';reset.addEventListener('click',()=>{state.included.clear();state.excluded.clear();state.excludedSessions.clear();saveExcludedSessions();syncSessionButtons();document.querySelectorAll('input[name="engine"],input[name="machine"],input[name="search-author"]').forEach(el=>el.checked=true);renderProjects();resetCollapsed();pendingFilters();});panel.append(reset);}
  panel.hidden=!panel.children.length;
}
document.addEventListener('pointerdown',event=>{
  if(!facetMenu.contains(event.target)&&!event.target.closest('.meta-filter'))closeFacetMenu();
  const projects=$('project-panel');if(projects.open&&!projects.contains(event.target))projects.open=false;
});
document.addEventListener('keydown',event=>{
  if(event.key==='Escape'){closeFacetMenu(true);$('project-panel').open=false;}
  if(!facetMenu.hidden&&['ArrowDown','ArrowUp','Home','End'].includes(event.key)){
    event.preventDefault();const buttons=[...facetMenu.querySelectorAll('button')];let index=buttons.indexOf(document.activeElement);
    index=event.key==='Home'?0:event.key==='End'?buttons.length-1:(index+(event.key==='ArrowDown'?1:-1)+buttons.length)%buttons.length;buttons[index].focus();
  }
});
window.addEventListener('resize',positionFacetMenu);
window.addEventListener('scroll',positionFacetMenu,true);
