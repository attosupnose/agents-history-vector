// Shared by the history UI and Dashboard's four global pages.
(() => {
const bar = document.createElement('div');
bar.className = 'project-location';
bar.setAttribute('aria-label', uiText('Папка проекта на диске'));
const label = document.createElement('span');
label.textContent = uiText('Папка проекта:');
const link = document.createElement('a');
link.className = 'project-folder-link';
link.title = uiText('Открыть папку проекта в Проводнике на этом ПК');
const status = document.createElement('span');
status.className = 'project-folder-status';
status.setAttribute('role', 'status');
bar.append(label, link, status);
const tabs = document.querySelector('.global-tabs');
if (tabs) tabs.before(bar);
else document.querySelector('header').after(bar);

let opening = false;
link.addEventListener('click', async event => {
  event.preventDefault();
  if (opening) return;
  opening = true;
  link.setAttribute('aria-disabled', 'true');
  status.textContent = uiText('Открываем…');
  try {
    const response = await fetch('/api/project/open', {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}'
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || uiText('Не удалось открыть папку'));
    status.textContent = uiText('Открыто в Проводнике');
  } catch (error) {
    status.textContent = error.message;
  } finally {
    opening = false;
    link.removeAttribute('aria-disabled');
  }
});
fetch('/api/project').then(async response => {
  const project = await response.json();
  if (!response.ok) throw new Error(project.error || uiText('Не удалось получить путь проекта'));
  link.textContent = project.path;
  link.href = project.uri;
}).catch(error => { status.textContent = error.message; });
})();
