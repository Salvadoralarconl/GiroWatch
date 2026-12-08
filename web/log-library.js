/* Logs box: a library of reference logs. Not monitored: no scans, statuses or alerts; Open reads the end of the log. */
'use strict';
let logLibrary=null,logLibraryFilter='',libraryConfigSelected='';
const libraryCategory=id=>logLibrary?.categories.find(item=>item.id===id);
// Colours go through CSSOM: the page's CSP blocks inline style attributes.
function libraryDot(color){const dot=serviceElement('span','log-category-dot');dot.style.setProperty('--log-color',color||'#8a94a6');return dot;}
async function loadLogLibrary() {
  try {logLibrary=await api('/api/log-library');}
  catch(error){document.querySelector('[data-log-library]')?.replaceChildren(serviceElement('p','services-empty',error.message));return;}
  renderLogLibrary();
}
function renderLogLibrary() {
  // The Logs box was removed from the Logs page; the list is still edited in Configuration › Logs.
  const filters=document.querySelector('[data-log-filters]'),grid=document.querySelector('[data-log-library]');
  if(!filters||!grid)return;
  if(!logLibraryFilter||!libraryCategory(logLibraryFilter))logLibraryFilter='';
  filters.replaceChildren();
  for(const category of [{id:'',name:'All'},...logLibrary.categories]) {
    const button=serviceElement('button',null,category.name);button.type='button';
    button.setAttribute('aria-pressed',String(category.id===logLibraryFilter));
    if(category.color)button.prepend(libraryDot(category.color));
    button.addEventListener('click',()=>{logLibraryFilter=category.id;renderLogLibrary();});
    filters.append(button);
  }
  grid.replaceChildren();
  const shown=logLibrary.logs.filter(item=>!logLibraryFilter||item.category===logLibraryFilter)
    .sort((a,b)=>a.name.localeCompare(b.name,undefined,{sensitivity:'base'}));
  for(const item of shown) {
    const category=libraryCategory(item.category);
    const card=serviceElement('div','log-card');card.setAttribute('role','listitem');
    const dot=libraryDot(category?.color);dot.title=category?.name||'No category';
    const text=serviceElement('div','log-card-text');
    text.append(serviceElement('strong',null,item.name),serviceElement('small',null,category?.name||'No category'));
    text.title=item.path;
    const open=serviceElement('button','monitoring-run-button','Open');open.type='button';
    open.setAttribute('aria-label',`Open ${item.name}`);
    open.addEventListener('click',()=>openLibraryLog(item));
    card.append(dot,text,open);grid.append(card);
  }
  if(!shown.length)grid.append(serviceElement('p','services-empty',logLibrary.logs.length?'No logs in this category.':'No logs yet. Add them in Configuration › Logs.'));
}

// ---- Read-only viewer ------------------------------------------------------------
const libraryDialog=serviceElement('dialog','application-log-dialog service-dialog');
libraryDialog.setAttribute('aria-labelledby','library-log-title');
// Toolbar: the shared search and Refresh bar, with Open file location beside Refresh. The note line only shows loading and problems.
libraryDialog.innerHTML='<header><h2 id="library-log-title">Log</h2><button type="button" aria-label="Close log">×</button></header><p class="service-log-note" role="status" hidden></p><pre class="service-log-lines" tabindex="0"></pre>';
document.body.append(libraryDialog);
libraryDialog.querySelector('header button').addEventListener('click',()=>libraryDialog.close());
let libraryOpen=null;
attachLogTools(libraryDialog,{refresh:()=>loadLibraryLog()});
{
  const reveal=serviceElement('button','log-tool-button','Open file location');reveal.type='button';reveal.dataset.libraryReveal='';
  libraryDialog.querySelector('[data-log-refresh]').before(reveal);
}
function libraryNote(text){const note=libraryDialog.querySelector('.service-log-note');note.textContent=text;note.hidden=!text;}
async function loadLibraryLog() {
  const pre=libraryDialog.querySelector('pre');pre.textContent='';libraryNote('Loading…');
  try {
    const result=await api(`/api/log-library-view?${new URLSearchParams({id:libraryOpen.id})}`);
    if(!result.available){libraryNote(result.note);return;}
    libraryNote(result.truncated_before?'Newest 8 MB of a large file · earlier lines not shown':'');pre.textContent=result.lines.join('\n');pre.scrollTop=pre.scrollHeight;
    pre.title=`${result.file} · last written ${new Date(result.modified*1000).toLocaleString()}`;
  } catch(error){libraryNote(error.message);}
}
function openLibraryLog(item) {
  libraryOpen=item;libraryDialog.querySelector('h2').textContent=item.name;
  if(!libraryDialog.open)libraryDialog.showModal();
  loadLibraryLog();
}
libraryDialog.querySelector('[data-library-reveal]').addEventListener('click',async()=>{
  try{await api('/api/log-library-reveal',{id:libraryOpen.id});}catch(error){libraryNote(error.message);}
});

// ---- Configuration › Logs: logs on the left, the selected log and the categories on the right ----
async function renderLogLibraryConfig() {
  if(!logLibrary){try{logLibrary=await api('/api/log-library');}catch(error){notify(error.message,null,true);return;}}
  if(libraryConfigSelected!=='new'&&!logLibrary.logs.some(item=>item.id===libraryConfigSelected))libraryConfigSelected=logLibrary.logs[0]?.id||'new';
  document.querySelector('[data-source-config-title]').textContent='Logs';
  document.querySelector('[data-source-config-count]').textContent=logLibrary.logs.length;
  const list=document.querySelector('[data-source-config-list]');list.replaceChildren();
  for(const item of [...logLibrary.logs].sort((a,b)=>a.name.localeCompare(b.name,undefined,{sensitivity:'base'}))) {
    const button=serviceElement('button',`profile-folder${item.id===libraryConfigSelected?' selected':''}`);button.type='button';
    button.append(libraryDot(libraryCategory(item.category)?.color));
    const text=serviceElement('span');text.append(serviceElement('strong',null,item.name),serviceElement('small',null,libraryCategory(item.category)?.name||''));
    button.append(text);button.setAttribute('aria-pressed',String(item.id===libraryConfigSelected));
    button.addEventListener('click',()=>{libraryConfigSelected=item.id;renderLogLibraryConfig();});
    list.append(button);
  }
  if(!logLibrary.logs.length)list.append(serviceElement('p','no-profiles','No logs yet. Use + to add one.'));
  const detail=document.querySelector('[data-source-config-detail]');detail.replaceChildren();
  const entry=logLibrary.logs.find(item=>item.id===libraryConfigSelected)||{id:'',name:'',path:'',category:logLibrary.categories[0]?.id||''};
  detail.append(libraryLogForm(entry),libraryCategoryEditor());
}
function libraryStatus(text){const node=document.querySelector('[data-source-config-detail] [data-library-status]');if(node)node.textContent=text;}
function libraryLogForm(entry) {
  const form=serviceElement('div','source-details-form');
  form.append(serviceElement('h3',null,entry.id?entry.name:'New log'));
  const row=(label,control,help)=>{const wrap=serviceElement('label','source-detail-row');wrap.append(serviceElement('span',null,label),control);if(help)wrap.append(serviceElement('small',null,help));form.append(wrap);return control;};
  const name=row('Log name',Object.assign(document.createElement('input'),{value:entry.name,maxLength:80,autocomplete:'off'}));
  const path=row('File or folder',Object.assign(document.createElement('input'),{value:entry.path,autocomplete:'off',placeholder:'S:\\GIROSOL\\ERRORLOG\\Example.log'}),
    'A full path. For a folder, its newest .log or .txt file is shown.');
  const category=document.createElement('select');category.setAttribute('aria-label','Category');
  for(const item of logLibrary.categories)category.add(new Option(item.name,item.id));
  category.value=entry.category;row('Category',category);
  const footer=serviceElement('div','configuration-card-footer');
  const status=serviceElement('span','preview-label',entry.id?'Saved':'Not saved yet');status.dataset.libraryStatus='';status.setAttribute('role','status');
  const actions=serviceElement('div','configuration-actions');
  if(entry.id) {
    const remove=serviceElement('button','test-model','Remove log');remove.type='button';
    remove.addEventListener('click',async()=>{
      if(!confirm(`Remove ${entry.name} from the Logs box? The log file itself is not touched.`))return;
      try{logLibrary=await api('/api/log-library',{action:'delete',id:entry.id});libraryConfigSelected='';await renderLogLibraryConfig();renderLogLibrary();notify('Log removed.');}
      catch(error){libraryStatus(error.message);}
    });
    actions.append(remove);
  }
  const save=serviceElement('button','configuration-save','Save log');save.type='button';
  save.addEventListener('click',async()=>{
    save.disabled=true;
    try {
      logLibrary=await api('/api/log-library',{action:'save',log:{id:entry.id||null,name:name.value,path:path.value,category:category.value}});
      libraryConfigSelected=entry.id||logLibrary.logs.find(item=>item.name.toLowerCase()===name.value.trim().toLowerCase())?.id||'';
      await renderLogLibraryConfig();renderLogLibrary();notify('Log saved.');
    } catch(error){libraryStatus(error.message);}
    finally{save.disabled=false;}
  });
  actions.append(save);footer.append(status,actions);
  form.addEventListener('input',()=>{status.textContent='Unsaved changes';});form.addEventListener('change',()=>{status.textContent='Unsaved changes';});
  form.append(footer);
  return form;
}
function libraryCategoryEditor() {
  const box=serviceElement('div','source-details-form library-categories');
  box.append(serviceElement('h3',null,'Categories'),serviceElement('small',null,'Each log box shows its category colour. A category that still has logs cannot be removed.'));
  const rows=serviceElement('div','library-category-rows');
  const addRow=item=>{
    const line=serviceElement('div','library-category-row');line.dataset.id=item.id||'';
    const color=Object.assign(document.createElement('input'),{type:'color',value:item.color||'#2f7de1'});color.setAttribute('aria-label','Category colour');
    const name=Object.assign(document.createElement('input'),{value:item.name||'',maxLength:80,autocomplete:'off',placeholder:'Category name'});name.setAttribute('aria-label','Category name');
    const remove=serviceElement('button','test-model','Remove');remove.type='button';remove.addEventListener('click',()=>{line.remove();status.textContent='Unsaved changes';});
    line.append(color,name,remove);rows.append(line);
  };
  logLibrary.categories.forEach(addRow);
  const add=serviceElement('button','add-example','+ Add category');add.type='button';
  add.addEventListener('click',()=>{addRow({});status.textContent='Unsaved changes';rows.lastElementChild.querySelector('input:not([type=color])').focus();});
  const footer=serviceElement('div','configuration-card-footer');
  const status=serviceElement('span','preview-label','Saved');status.setAttribute('role','status');
  const save=serviceElement('button','configuration-save','Save categories');save.type='button';
  save.addEventListener('click',async()=>{
    save.disabled=true;
    const categories=[...rows.children].map(line=>({id:line.dataset.id||null,color:line.children[0].value,name:line.children[1].value}));
    try{logLibrary=await api('/api/log-library',{action:'categories',categories});await renderLogLibraryConfig();renderLogLibrary();notify('Categories saved.');}
    catch(error){status.textContent=error.message;}
    finally{save.disabled=false;}
  });
  rows.addEventListener('input',()=>{status.textContent='Unsaved changes';});
  const actions=serviceElement('div','configuration-actions');actions.append(save);footer.append(status,actions);
  box.append(rows,add,footer);
  return box;
}
window.renderLogLibraryConfig=renderLogLibraryConfig;
window.addLibraryLog=()=>{libraryConfigSelected='new';renderLogLibraryConfig();};
window.addEventListener('hashchange',()=>{if($('.sonda-shell').dataset.page==='sources')loadLogLibrary();});
loadLogLibrary();
