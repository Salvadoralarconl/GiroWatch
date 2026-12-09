/* Services: server applications and background programs. Separate from payer Monitoring; log monitoring only (no Run or Restart). */
'use strict';
let servicesData=null,servicesLoading=false,serviceDetailsId=null,serviceDetailsSnapshot='';
const serviceScanRequested=new Map();
const SERVICE_SELECTIONS={fixed:'Fixed file name',dated:'Newest dated file',newest:'Newest matching file'};
let servicePresets={log4j:'Date, time and level (log4j)',dotted:'yyyy.MM.dd  HH:mm:ss',us_time:'MM/dd/yyyy h:mm:ss AM',errstop:'ErrStop - MM/dd/yyyy (every entry is an error)',quoted:'"MM/dd/yyyy  HH:mm:ss message"',plain:'Plain lines (one entry per line)'};
const serviceElement=(tag,className,text)=>{const node=document.createElement(tag);if(className)node.className=className;if(text!==undefined&&text!==null)node.textContent=text;return node;};
const servicePill=(text,tone)=>serviceElement('span',`pill ${tone}`,text);
function serviceTime(value) {
  if(!value)return '—';
  const date=new Date(value);if(Number.isNaN(date.getTime()))return value;
  const today=new Date().toDateString()===date.toDateString();
  return today?date.toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'}):date.toLocaleString([],{month:'short',day:'numeric',hour:'2-digit',minute:'2-digit'});
}
function serviceAgo(value) {
  if(!value)return '—';
  const seconds=Math.max(0,(Date.now()-Date.parse(value))/1000);
  if(Number.isNaN(seconds))return value;
  if(seconds<60)return 'Just now';
  if(seconds<3600)return `${Math.floor(seconds/60)} min ago`;
  if(seconds<86400)return `${Math.floor(seconds/3600)} h ago`;
  return `${Math.floor(seconds/86400)} d ago`;
}
// Status vocabulary: findings, scan condition and availability are separate facts and never share a colour meaning "healthy".
function serviceFindingsTone(findings){return findings.errors?'error':findings.warnings?'warning':'neutral';}
function serviceConditionTone(state){return {catching_up:'warning',locked:'warning'}[state]||'neutral';}
function serviceAvailabilityTone(availability){return {ok:'stable',error:'error',warming:'warning'}[availability.state]||'neutral';}
function serviceAvailabilityText(availability){
  if(availability.state==='stale')return `Stale · last ${availability.status} ${serviceTime(availability.reported_at)}`;
  return availability.reported_at?`${availability.label} · ${serviceTime(availability.reported_at)}`:availability.label;
}

const serviceActions=document.createElement('div');
serviceActions.className='custom-select-menu application-actions-menu';
serviceActions.setAttribute('popover','manual');serviceActions.setAttribute('role','group');
document.body.append(serviceActions);
let serviceActionsTrigger=null;
function closeServiceActions(restore=false){if(serviceActions.matches(':popover-open'))serviceActions.hidePopover();serviceActionsTrigger?.setAttribute('aria-expanded','false');if(restore)serviceActionsTrigger?.focus();}
function openServiceActions(trigger,service) {
  if(serviceActions.matches(':popover-open')&&serviceActionsTrigger===trigger){closeServiceActions();return;}
  closeServiceActions();serviceActionsTrigger=trigger;
  serviceActions.setAttribute('aria-label',`${service.name} actions`);serviceActions.replaceChildren();
  for(const action of ['Scan','Errors','Logs','Configure']) {
    const item=serviceElement('button',null,action);item.type='button';
    item.disabled=action==='Scan'&&(!service.enabled||service.scanning||service.queued);
    item.addEventListener('click',async()=>{
      closeServiceActions();
      if(action==='Errors')return openServiceDetails(service.id,'errors');
      if(action==='Logs')return openServiceLog(service.id,{});
      if(action==='Configure')return openServiceConfig(service.id);
      await scanService(service.id);
    });
    serviceActions.append(item);
  }
  serviceActions.showPopover();
  // Right-aligned to the trigger so a wider menu grows to the left, clamped to the viewport.
  const rect=trigger.getBoundingClientRect(),box=serviceActions.getBoundingClientRect();
  serviceActions.style.left=`${Math.max(8,Math.min(rect.right-box.width,innerWidth-box.width-8))}px`;
  serviceActions.style.top=`${Math.max(8,rect.bottom+box.height+6>innerHeight?rect.top-box.height-6:rect.bottom+6)}px`;
  trigger.setAttribute('aria-expanded','true');
  serviceActions.querySelector('button:not(:disabled)')?.focus();
}
document.addEventListener('pointerdown',event=>{if(serviceActions.matches(':popover-open')&&!serviceActions.contains(event.target)&&!serviceActionsTrigger?.contains(event.target))closeServiceActions();});
serviceActions.addEventListener('keydown',event=>{
  const items=[...serviceActions.querySelectorAll('button:not(:disabled)')],index=items.indexOf(document.activeElement);
  if(event.key==='Escape'){event.preventDefault();closeServiceActions(true);}
  else if(['ArrowDown','ArrowUp'].includes(event.key)&&items.length){event.preventDefault();items[(index+(event.key==='ArrowDown'?1:-1)+items.length)%items.length].focus();}
  else if(event.key==='Tab')closeServiceActions();
});
window.addEventListener('hashchange',()=>closeServiceActions());

async function scanService(id) {
  serviceScanRequested.set(id||'*',Date.now()+1500);
  try {await api('/api/service-scan',id?{id}:{});}
  catch(error){notify(error.message,null,true);}
  await refreshServices();
}
function serviceIsScanning(service){return service.scanning||service.queued||(serviceScanRequested.get(service.id)||0)>Date.now()||(serviceScanRequested.get('*')||0)>Date.now();}

async function refreshServices() {
  if(servicesLoading||serviceActions.matches(':popover-open'))return;
  servicesLoading=true;
  try {
    servicesData=await api('/api/services');
    renderServices();renderServiceSettings();
    if(sourceConfigArea!=='logs'&&!document.querySelector('.source-configuration').hidden&&$('.sonda-shell').dataset.page==='configuration')renderSourceConfiguration();
    if(serviceDetailsId&&serviceDetailsDialog.open&&!serviceDetailsDialog.contains(document.activeElement?.closest('select'))&&!document.querySelector('#custom-select-menu:popover-open'))await loadServiceDetails(serviceDetailsId,true);
  } catch(error) {$('#sources-countdown').textContent='Unavailable';$('#sources-countdown').title=error.message;}
  finally {servicesLoading=false;}
}
// Log sources are drawn inside the Monitoring view's category boxes. The Logs box below them is the log library (log-library.js).
const SOURCE_BOX_LABELS={operations:'Operational activity',customers:'Customer-related activity',webservices:'Web service payers'};
function renderServices() {
  const services=servicesData.services;
  const busy=servicesData.scanning||(serviceScanRequested.get('*')||0)>Date.now();
  // Top bar mirrors Monitoring's: automatic state plus Scan now.
  const scanNow=$('#sources-scan-now');
  renderScanButton(scanNow,'Scan now',busy);scanNow.disabled=busy||!services.some(item=>item.enabled);
  $('#sources-countdown').textContent=busy?'Scanning…':servicesData.settings.automatic?'Watching':'Paused';
  // Web service payers are drawn in the Payers list by design.js, with the interface row markup.
  window.appendWebServiceRows?.();
  for(const category of ['operations','customers']) {
    const container=document.querySelector(`[data-sources="${category}"]`);
    const shown=services.filter(item=>item.category===category);
    container.replaceChildren();
    if(!shown.length)continue;
    const table=serviceElement('div','source-strips');
    const rows=serviceElement('div','source-lines');rows.setAttribute('role','list');rows.setAttribute('aria-label',`${category} log sources`);
    table.append(rows);container.append(table);
    renderServiceRows(rows,shown);
  }
}
// Quiet lines: one table row per source with name, status chip, last write and Actions; a rounded bar shows the status colour.
// Errors and warnings come from findings; a source that cannot be read is grey, never green.
// The colour reflects the source's red window (latest scan, today since 12:00 AM, or a look-back): red if it holds an error, otherwise green.
// Earlier findings stay listed in the details with their own status.
function serviceStripStatus(service) {
  const state=service.condition.state;
  if(!service.enabled)return {tone:'neutral',label:'Monitoring off'};
  if(service.alert?.errors)return {tone:'error',label:'Error'};
  if(state==='unavailable')return {tone:'neutral',label:'Unavailable'};
  if(state==='locked')return {tone:'neutral',label:'Locked'};
  if(state==='not_scanned')return {tone:'neutral',label:'Not scanned'};
  if(service.findings.rules_needed)return {tone:'neutral',label:'Rules needed'};
  return {tone:'stable',label:'No errors'};
}
function serviceShortAgo(value) {
  if(!value)return '—';
  const seconds=Math.max(0,(Date.now()-Date.parse(value))/1000);
  if(Number.isNaN(seconds))return '—';
  return seconds<60?'now':seconds<3600?`${Math.floor(seconds/60)} min`:seconds<86400?`${Math.floor(seconds/3600)} h`:`${Math.floor(seconds/86400)} d`;
}
function renderServiceRows(rows,services) {
  for(const service of services) {
    const status=serviceStripStatus(service),scanning=serviceIsScanning(service)&&service.enabled;
    const row=serviceElement('div',`source-strip source-${status.tone}`);row.setAttribute('role','listitem');row.tabIndex=0;row.setAttribute('aria-haspopup','dialog');
    row.classList.toggle('application-scanning',scanning);row.setAttribute('aria-busy',String(scanning));
    const name=serviceElement('span','source-strip-name',service.name);
    // Web service payers sit in the Payers box next to the interfaces, so each row says which kind it is.
    if(service.category==='webservices')name.prepend(serviceElement('span','payer-kind payer-kind-webservice','Web service'));
    const label=serviceElement('span','source-strip-chip',status.label);
    const button=serviceElement('button','monitoring-run-button');button.type='button';
    const buttonText=serviceElement('span',null,'Actions');buttonText.style.whiteSpace='nowrap';button.append(buttonText);
    button.setAttribute('aria-label',`Actions for ${service.name}`);button.setAttribute('aria-expanded','false');button.setAttribute('aria-haspopup','true');
    button.addEventListener('click',()=>openServiceActions(button,service));
    const timer=serviceElement('span','source-strip-ago',scanning?'Scanning':service.activity.quiet?'Quiet':serviceShortAgo(service.activity.last_write));
    timer.title=service.activity.last_write?`Last log write ${new Date(service.activity.last_write).toLocaleString()}`:'No log write seen';
    row.append(name,timer,label,button);
    const lastScan=service.last_window;
    row.title=[service.alert?`Red when an error is found in the ${service.alert.window} (now: ${service.alert.errors})`:'',
      lastScan?`Last scan: ${lastScan.errors} error${lastScan.errors===1?'':'s'}, ${lastScan.warnings} warning${lastScan.warnings===1?'':'s'}`:'Not scanned yet',
      `Open findings: ${service.findings.label}`,`Scan: ${service.condition.label}${service.condition.detail?` (${service.condition.detail})`:''}`,
      `Availability: ${serviceAvailabilityText(service.availability)}`].join('\n');
    row.setAttribute('aria-label',`${service.name}: ${status.label}; ${service.findings.label}; scan ${service.condition.label}; ${service.availability.label}`);
    row.addEventListener('click',event=>{if(!event.target.closest('button'))openServiceDetails(service.id);});
    row.addEventListener('keydown',event=>{if(event.target===row&&['Enter',' '].includes(event.key)){event.preventDefault();openServiceDetails(service.id);}});
    rows.append(row);
  }
}

// ---- Details ----------------------------------------------------------------
const serviceDetailsDialog=serviceElement('dialog','application-log-dialog service-dialog');
serviceDetailsDialog.setAttribute('aria-labelledby','service-details-title');
// Open full log is a full-width bar fixed to the bottom, as in the Payers quick view.
serviceDetailsDialog.innerHTML='<header><h2 id="service-details-title">Service</h2><button type="button" aria-label="Close service details">×</button></header><div class="service-dialog-body"></div><footer class="payer-details-footer"><button type="button" class="test-model payer-full-log">Open full log</button></footer>';
document.body.append(serviceDetailsDialog);
// With one source it opens that log; with several, the log window lets you choose the source.
serviceDetailsDialog.querySelector('.payer-full-log').addEventListener('click',()=>{if(serviceDetailsId)openServiceLog(serviceDetailsId,{});});
serviceDetailsDialog.querySelector('header button').addEventListener('click',()=>serviceDetailsDialog.close());
serviceDetailsDialog.addEventListener('close',()=>{serviceDetailsId=null;});
// 'errors' (from Actions) shows only the error findings; the row click shows the full details.
let serviceDetailsMode='all';
async function openServiceDetails(id,mode='all') {
  serviceDetailsId=id;serviceDetailsMode=mode;serviceDetailsSnapshot='';
  serviceDetailsDialog.querySelector('.service-dialog-body').replaceChildren(serviceElement('p','service-log-note','Loading…'));
  if(!serviceDetailsDialog.open)serviceDetailsDialog.showModal();
  await loadServiceDetails(id);
}
function serviceFact(list,label,value,detail) {
  const box=serviceElement('div');const term=serviceElement('dt',null,label),data=serviceElement('dd');
  if(value instanceof Node)data.append(value);else data.textContent=value||'—';
  if(detail)data.append(serviceElement('small',null,detail));
  box.append(term,data);list.append(box);
}
async function loadServiceDetails(id,quiet=false) {
  let result;
  try {result=await api(`/api/service?${new URLSearchParams({id})}`);}
  catch(error){if(!quiet)serviceDetailsDialog.querySelector('.service-dialog-body').replaceChildren(serviceElement('p','service-log-note',error.message));return;}
  if(serviceDetailsId!==id)return;
  // Polling only redraws when something changed, so focus and clicks are not interrupted.
  const snapshot=JSON.stringify(result);
  if(quiet&&snapshot===serviceDetailsSnapshot)return;
  serviceDetailsSnapshot=snapshot;
  servicePresets=result.presets||servicePresets;
  const {service,sources,findings}=result;
  const body=serviceDetailsDialog.querySelector('.service-dialog-body');const scroll=body.scrollTop;
  serviceDetailsDialog.querySelector('h2').textContent=serviceDetailsMode==='errors'?`${service.name} · Errors`:service.name;
  if(serviceDetailsMode==='errors') {
    const errors=findings.filter(item=>item.severity==='Error');
    const summary=serviceElement('p','service-log-note',
      `${service.alert.errors?`${service.alert.errors===1?'1 error in the '+service.alert.window+' turns':service.alert.errors+' errors in the '+service.alert.window+' turn'} this row red.`:`No errors in the ${service.alert.window}.`} Errors marked Resolved stay listed but no longer count.`);
    const list=serviceElement('div','service-findings');
    for(const finding of errors)list.append(renderServiceFinding(service,finding));
    const warnings=findings.length-errors.length;
    if(!errors.length)list.append(serviceElement('p','service-log-note',service.last_success_at?'No errors found in scanned entries.':'No scan has completed yet.'));
    const more=serviceElement('button','test-model',warnings?`Show all details (${warnings} warning${warnings===1?'':'s'})`:'Show all details');more.type='button';
    more.addEventListener('click',()=>openServiceDetails(service.id));
    body.replaceChildren(summary,list,more);
    body.scrollTop=scroll;
    return;
  }
  const facts=serviceElement('dl','service-facts');
  serviceFact(facts,'Findings',servicePill(service.findings.label,serviceFindingsTone(service.findings)));
  serviceFact(facts,'Scan condition',servicePill(service.condition.label,serviceConditionTone(service.condition.state)),service.condition.detail);
  serviceFact(facts,'Availability',servicePill(service.availability.state==='stale'?'Stale':service.availability.label,serviceAvailabilityTone(service.availability)),
    [service.availability.reported_at?`Reported ${new Date(service.availability.reported_at).toLocaleString()}.`:'',service.availability.detail].filter(Boolean).join(' '));
  serviceFact(facts,'Last log write',service.activity.last_write?new Date(service.activity.last_write).toLocaleString():'—',
    service.activity.quiet?`No writes for more than ${service.activity.quiet_minutes} minutes. A quiet log does not prove the service stopped.`:'');
  serviceFact(facts,'Last scan',service.last_scan_at?new Date(service.last_scan_at).toLocaleString():'Not scanned');
  serviceFact(facts,'Last successful read',service.last_success_at?new Date(service.last_success_at).toLocaleString():'—');
  const sourcesHeading=serviceElement('h3',null,`Sources (${sources.length})`);
  const table=serviceElement('table','service-sources');
  table.innerHTML='<thead><tr><th>Source</th><th>Current file</th><th>Scan</th><th>Coverage</th><th></th></tr></thead><tbody></tbody>';
  for(const source of sources) {
    const tr=document.createElement('tr');
    const td=(text,small)=>{const cell=serviceElement('td',null,text);if(small)cell.append(serviceElement('small',null,small));tr.append(cell);return cell;};
    td(source.label);
    td(source.active_file||'No matching file',[source.active_path,source.last_write?`Written ${serviceTime(source.last_write)}`:''].filter(Boolean).join(' · '));
    const condition=td('');condition.append(servicePill(source.condition.label,serviceConditionTone(source.condition.state)));
    if(source.condition.detail)condition.append(serviceElement('small',null,source.condition.detail));
    const coverage=source.coverage;
    const coverageText=coverage?(coverage.partial?`From ${coverage.start_time?serviceTime(coverage.start_time):'byte '+coverage.start_offset.toLocaleString()} · earlier content not scanned`:'Whole current file'):'—';
    const gaps=source.gaps.map(gap=>`Gap ${serviceTime(gap.at)}: ${gap.reason}`).join(' ');
    const coverageCell=td(coverageText,[coverage?.reason,source.unread_bytes?`${source.unread_bytes.toLocaleString()} bytes still to read`:'' ].filter(Boolean).join(' '));
    if(gaps)coverageCell.append(serviceElement('small','service-gap',gaps));
    const open=serviceElement('button','test-model','View log');open.type='button';open.disabled=!source.active_file;
    open.addEventListener('click',()=>openServiceLog(service.id,{source:source.id,label:source.label}));
    const action=document.createElement('td');action.append(open);tr.append(action);
    table.tBodies[0].append(tr);
  }
  if(!sources.length){const tr=document.createElement('tr');const cell=serviceElement('td',null,'Not scanned yet.');cell.colSpan=5;tr.append(cell);table.tBodies[0].append(tr);}
  const findingsHeading=serviceElement('h3',null,`Findings today (${findings.length})`);
  const list=serviceElement('div','service-findings');
  for(const finding of findings)list.append(renderServiceFinding(service,finding));
  if(!findings.length)list.append(serviceElement('p','service-log-note',service.last_success_at?'No errors or warnings today.':'No scan has completed yet.'));
  // Web service payers also show their payer codes from Contacts.
  const codes=service.category==='webservices'&&window.payerCodesSection?await payerCodesSection(service.name):null;
  if(serviceDetailsId!==id)return;
  body.replaceChildren(...[facts,codes,findingsHeading,list,sourcesHeading,table].filter(Boolean));
  body.scrollTop=scroll;
}
function renderServiceFinding(service,finding) {
  const card=serviceElement('article',`service-finding ${finding.severity==='Error'?'finding-error':'finding-warning'}${finding.status==='Resolved'?' resolved':''}`);
  const text=serviceElement('div');
  const heading=serviceElement('p');heading.append(servicePill(finding.severity,finding.severity==='Error'?'error':'warning'),document.createTextNode(' '+finding.message));
  text.append(heading,serviceElement('small',null,[finding.source,`${(finding.today||0).toLocaleString()} today`,
    `last ${serviceTime(finding.last_seen)}`,finding.threshold?`threshold ${finding.threshold.count} in ${finding.threshold.minutes} min`:''].filter(Boolean).join(' · ')));
  if(finding.refs?.length)text.append(serviceElement('small',null,`Affected: ${finding.refs.slice(-8).join(', ')}${finding.ref_total>8?` and others (${finding.ref_total.toLocaleString()} seen)`:''}`));
  if(finding.notes)text.append(serviceElement('small',null,finding.notes));
  const actions=serviceElement('div','service-finding-actions');
  const label=serviceElement('label','error-info-field');label.setAttribute('aria-label',`Status for ${finding.message}`);
  const select=document.createElement('select');select.setAttribute('aria-label','Finding status');
  for(const value of ['Active','Investigating','Resolved'])select.add(new Option(value,value));
  select.value=finding.status;select.dataset.status=finding.status;
  select.addEventListener('change',async()=>{
    select.disabled=true;
    try{await api('/api/service-finding-status',{id:finding.id,status:select.value});finding.status=select.value;await refreshServices();}
    catch(error){select.value=finding.status;notify(error.message,null,true);}
    finally{select.dataset.status=select.value;select.disabled=false;}
  });
  label.append(select);
  const view=serviceElement('button','test-model','View log');view.type='button';
  view.addEventListener('click',()=>openServiceLog(service.id,{finding:finding.id,label:finding.message}));
  actions.append(label,view);
  card.append(text,actions);
  if(finding.suggestion) {
    const suggestion=serviceElement('small','service-suggestion',finding.suggestion+' ');
    const add=serviceElement('button','test-model','Review a rule');add.type='button';
    add.addEventListener('click',()=>openServiceConfig(service.id,{match:finding.match||finding.message.slice(0,120),severity:'Ignore',message:''}));
    suggestion.append(add);card.append(suggestion);
  }
  if(finding.excerpt)card.append(serviceElement('pre',null,finding.excerpt));
  return card;
}

// ---- Read-only log viewer ------------------------------------------------------
const serviceLogDialog=serviceElement('dialog','application-log-dialog service-dialog');
serviceLogDialog.setAttribute('aria-labelledby','service-log-title');
serviceLogDialog.innerHTML='<header><h2 id="service-log-title">Logs</h2><button type="button" aria-label="Close logs">×</button></header><div class="service-log-toolbar"></div><p class="service-log-note" role="status"></p><pre class="service-log-lines" tabindex="0"></pre>';
document.body.append(serviceLogDialog);
serviceLogDialog.querySelector('header button').addEventListener('click',()=>serviceLogDialog.close());
let serviceLogShown=null;
attachLogTools(serviceLogDialog,{lead:serviceLogDialog.querySelector('.service-log-toolbar'),
  refresh:()=>serviceLogShown?loadServiceLog(serviceLogShown.id,serviceLogShown.target):Promise.resolve()});
async function openServiceLog(id,target) {
  const service=servicesData?.services.find(item=>item.id===id);
  serviceLogDialog.querySelector('h2').textContent=`${service?.name||'Service'} · Logs`;
  const toolbar=serviceLogDialog.querySelector('.service-log-toolbar');toolbar.replaceChildren();
  const note=serviceLogDialog.querySelector('.service-log-note'),pre=serviceLogDialog.querySelector('pre');
  note.textContent='Loading…';pre.replaceChildren();
  if(!serviceLogDialog.open)serviceLogDialog.showModal();
  if(!target.finding&&!target.source) {
    // Logs from the Actions menu: choose a source, newest content first.
    try {
      const details=await api(`/api/service?${new URLSearchParams({id})}`);
      if(!details.sources.length){note.textContent='Scan this service before opening its logs.';return;}
      const select=document.createElement('select');select.setAttribute('aria-label','Log source');
      for(const source of details.sources)select.add(new Option(source.label,source.id));
      select.addEventListener('change',()=>loadServiceLog(id,{source:select.value}));
      toolbar.append(select);
      target={source:details.sources[0].id};
    } catch(error){note.textContent=error.message;return;}
  }
  await loadServiceLog(id,target);
}
async function loadServiceLog(id,target) {
  serviceLogShown={id,target};
  const note=serviceLogDialog.querySelector('.service-log-note'),pre=serviceLogDialog.querySelector('pre');
  note.textContent='Loading…';pre.replaceChildren();
  try {
    const result=await api(`/api/service-log?${new URLSearchParams({id,finding:target.finding||'',source:target.source||''})}`);
    if(!result.available){note.textContent=result.note;return;}
    const parts=[result.file,'Read-only',target.finding?'Full log · finding highlighted':result.truncated_before?'Newest 8 MB of a large file':'Full log'];
    if(result.truncated_before)parts.push('earlier lines not shown');
    if(result.truncated_after)parts.push('later lines not shown');
    if(result.note)parts.push(result.note);
    parts.push('sensitive values are redacted');
    note.textContent=parts.join(' · ');
    let marked=null;
    result.lines.forEach((line,index)=>{
      if(index)pre.append('\n');
      if(line.target){marked=serviceElement('mark',null,line.text);pre.append(marked);}else pre.append(line.text);
    });
    if(marked)marked.scrollIntoView({block:'center'});else pre.scrollTop=pre.scrollHeight;
  } catch(error){note.textContent=error.message;}
}

// ---- Configure ---------------------------------------------------------------
const serviceConfigDialog=serviceElement('dialog','new-profile-dialog service-config-dialog');
serviceConfigDialog.setAttribute('aria-labelledby','service-config-title');
serviceConfigDialog.innerHTML=`<div class="new-profile-header"><div><h2 id="service-config-title">Configure service</h2><p>Log monitoring only. GiroWatch never starts, stops or restarts services.</p></div><button type="button" class="close-profile-dialog" aria-label="Close configure service">×</button></div>
<div class="new-profile-body">
  <div class="service-config-grid"><label>Service name<input data-field="name" maxlength="120" autocomplete="off"></label><label>Log folder<input data-field="root" maxlength="400" placeholder="S:\\GIROSOL\\ERRORLOG\\AgentService" autocomplete="off"></label></div>
  <div class="service-config-grid"><label>Monitoring box<select data-field="category" aria-label="Monitoring box"><option value="operations">Operations</option><option value="customers">Agents</option><option value="webservices">Payers (web service)</option></select><small>Choose by the log's purpose and owner, not its file name.</small></label><label>Systems label<select data-field="group" aria-label="Systems label"><option value="Service">Service</option><option value="Office">Office</option></select><small>Only used in the Systems box.</small></label></div>
  <div><label>Files<small>Folder: leave blank for the log folder, or * to treat each subfolder as its own source. Use {date} in dated names and {folder} for the subfolder name.</small></label><div class="service-file-rules"></div><button type="button" class="add-example" data-add-file>+ Add file rule</button></div>
  <div class="service-config-grid"><label>Include filters<input data-field="include" placeholder="*.log, *.txt"></label><label>Exclude filters<input data-field="exclude" placeholder="*.gz, *bkp*"></label></div>
  <label class="service-check"><input type="checkbox" data-field="recursive"> Search subfolders for the newest matching file</label>
  <div class="service-config-grid"><label>Parser<select data-field="format" aria-label="Parser preset"></select></label><label>WEBMONITOR name<input data-field="webmonitor" maxlength="120" placeholder="Leave blank if not confirmed"><small>Exact name used in WEBMONITOR. Blank shows Not checked.</small></label></div>
  <label class="service-check"><input type="checkbox" data-field="level_rules"> Treat ERROR entries as errors and WARN entries as warnings</label>
  <div><label>Error rules<small>Rules match text in an entry. Explicit rules win over the level; an Ignore rule silences that entry. A threshold only opens a finding after that many matches within the window.</small></label><div class="error-rule-rows service-rule-rows"></div><button type="button" class="add-example" data-add-rule>+ Add error rule</button></div>
  <div class="service-config-grid"><label>Quiet warning after (minutes)<input type="number" min="0" max="10080" data-field="quiet_minutes"><small>0 turns it off.</small></label><label class="service-check"><input type="checkbox" data-field="enabled"> Monitoring on</label></div>
</div>
<div class="new-profile-footer"><span role="status"></span><div><button type="button" class="test-model" data-delete>Delete service</button><button type="button" class="test-model" data-cancel>Cancel</button><button type="button" class="configuration-save" data-save>Save service</button></div></div>`;
document.body.append(serviceConfigDialog);
let serviceConfigProfile=null;
const configField=name=>serviceConfigDialog.querySelector(`[data-field="${name}"]`);
serviceConfigDialog.querySelector('.close-profile-dialog').addEventListener('click',()=>serviceConfigDialog.close());
serviceConfigDialog.querySelector('[data-cancel]').addEventListener('click',()=>serviceConfigDialog.close());
function addServiceFileRule(rule={folder:'',selection:'fixed',name:''}) {
  const row=serviceElement('div','service-file-rule');
  const folder=document.createElement('input');folder.placeholder='Folder (blank or *)';folder.value=rule.folder;folder.setAttribute('aria-label','File rule folder');
  const selection=document.createElement('select');selection.setAttribute('aria-label','File selection');
  for(const [value,label] of Object.entries(SERVICE_SELECTIONS))selection.add(new Option(label,value));selection.value=rule.selection;
  const name=document.createElement('input');name.placeholder='AgentService.log or customer-{date}.log';name.value=rule.name;name.setAttribute('aria-label','File name or pattern');
  const remove=serviceElement('button',null,'Remove');remove.type='button';remove.addEventListener('click',()=>row.remove());
  row.append(folder,selection,name,remove);serviceConfigDialog.querySelector('.service-file-rules').append(row);
}
function fillServiceRules(rules) {
  const list=serviceConfigDialog.querySelector('.service-rule-rows');
  fillErrorRules(rules,list);
  [...list.querySelectorAll('.error-editor-row')].forEach((row,index)=>addRuleThreshold(row,rules[index]?.threshold));
}
function addRuleThreshold(row,threshold) {
  const box=serviceElement('div','service-rule-threshold');
  const count=document.createElement('input');count.type='number';count.min='2';count.placeholder='Count';count.value=threshold?.count||'';count.setAttribute('aria-label','Threshold count');
  const minutes=document.createElement('input');minutes.type='number';minutes.min='1';minutes.placeholder='Minutes';minutes.value=threshold?.minutes||'';minutes.setAttribute('aria-label','Threshold minutes');
  box.append('Open only after',count,'matches within',minutes,'minutes');
  row.querySelector('.rule-options').before(box);
}
configField('category').addEventListener('change',()=>{configField('group').disabled=configField('category').value!=='systems';});
serviceConfigDialog.querySelector('[data-add-file]').addEventListener('click',()=>addServiceFileRule());
serviceConfigDialog.querySelector('[data-add-rule]').addEventListener('click',()=>{
  const list=serviceConfigDialog.querySelector('.service-rule-rows');
  const rules=readServiceRules(true);fillServiceRules([...rules,{}]);
});
function readServiceRules(keepEmpty=false) {
  return [...serviceConfigDialog.querySelectorAll('.service-rule-rows .error-editor-row')].map(row=>{
    const inputs=row.querySelectorAll(':scope > input'),count=Number(row.querySelector('[aria-label="Threshold count"]').value),minutes=Number(row.querySelector('[aria-label="Threshold minutes"]').value);
    const rule={match:inputs[0].value.trim(),severity:row.querySelector('select').value,message:inputs[1].value.trim(),notes:row.querySelector('textarea').value,case_sensitive:row.querySelector('[type=checkbox]').checked};
    if(count||minutes)rule.threshold={count,minutes};
    return rule;
  }).filter(rule=>keepEmpty||rule.match||rule.message);
}
const splitPatterns=value=>value.split(',').map(item=>item.trim()).filter(Boolean);
async function openServiceConfig(id,draftRule,defaults={}) {
  serviceConfigDialog.querySelector('.new-profile-footer > span').textContent='';
  let profile={name:'',root:'',files:[{folder:'',selection:'fixed',name:''}],include:['*.log','*.txt'],exclude:['*.gz','*.zip','*.bak','*bkp*','*old*','*.tmp','*.btr','*.mkd','.ds_store'],recursive:false,format:'log4j',level_rules:true,rules:[],quiet_minutes:0,webmonitor:'',enabled:true};
  if(id) {
    try {const result=await api(`/api/service?${new URLSearchParams({id})}`);profile=result.profile;servicePresets=result.presets||servicePresets;}
    catch(error){notify(error.message,null,true);return;}
  }
  if(!id)profile={...profile,...defaults};
  serviceConfigProfile=profile;
  serviceConfigDialog.querySelector('h2').textContent=id?`Configure ${profile.name}`:'Add log source';
  configField('name').value=profile.name;configField('root').value=profile.root;
  configField('include').value=profile.include.join(', ');configField('exclude').value=profile.exclude.join(', ');
  configField('recursive').checked=profile.recursive;configField('level_rules').checked=profile.level_rules;
  configField('category').value=['operations','customers','webservices'].includes(profile.category)?profile.category:'operations';configField('group').value=profile.group||'Service';
  configField('group').disabled=configField('category').value!=='systems';
  configField('quiet_minutes').value=profile.quiet_minutes;configField('webmonitor').value=profile.webmonitor;configField('enabled').checked=profile.enabled;
  const format=configField('format');format.replaceChildren(...Object.entries(servicePresets).map(([value,label])=>new Option(label,value)));format.value=profile.format;
  serviceConfigDialog.querySelector('.service-file-rules').replaceChildren();profile.files.forEach(addServiceFileRule);
  fillServiceRules(draftRule?[...profile.rules,draftRule]:profile.rules);
  serviceConfigDialog.querySelector('[data-delete]').hidden=!id;
  if(serviceDetailsDialog.open)serviceDetailsDialog.close();
  serviceConfigDialog.showModal();
  if(draftRule)serviceConfigDialog.querySelector('.service-rule-rows .error-editor-row:last-child input')?.focus();
}
serviceConfigDialog.querySelector('[data-save]').addEventListener('click',async event=>{
  const button=event.currentTarget,status=serviceConfigDialog.querySelector('.new-profile-footer > span');
  const profile={id:serviceConfigProfile?.id,name:configField('name').value,root:configField('root').value,
    files:[...serviceConfigDialog.querySelectorAll('.service-file-rule')].map(row=>({folder:row.children[0].value.trim(),selection:row.children[1].value,name:row.children[2].value.trim()})),
    include:splitPatterns(configField('include').value),exclude:splitPatterns(configField('exclude').value),recursive:configField('recursive').checked,
    format:configField('format').value,level_rules:configField('level_rules').checked,rules:readServiceRules(),
    quiet_minutes:Number(configField('quiet_minutes').value||0),webmonitor:configField('webmonitor').value,enabled:configField('enabled').checked,
    category:configField('category').value,group:configField('group').value,alert_minutes:serviceConfigProfile?.alert_minutes||0,run_start:serviceConfigProfile?.run_start||''};
  button.disabled=true;status.textContent='Saving…';
  try {await api('/api/service-profile',{action:'save',profile});serviceConfigDialog.close();notify(`${profile.name} saved.`);await refreshServices();}
  catch(error){status.textContent=error.message;}
  finally{button.disabled=false;}
});
serviceConfigDialog.querySelector('[data-delete]').addEventListener('click',async()=>{
  if(!serviceConfigProfile?.id||!confirm(`Delete ${serviceConfigProfile.name}? Its findings and scan history in GiroWatch are removed. Log files are not touched.`))return;
  try {await api('/api/service-profile',{action:'delete',id:serviceConfigProfile.id});serviceConfigDialog.close();notify(`${serviceConfigProfile.name} deleted.`);await refreshServices();}
  catch(error){notify(error.message,null,true);}
});

// ---- Discover ----------------------------------------------------------------
const serviceDiscoverDialog=serviceElement('dialog','new-profile-dialog service-config-dialog');
serviceDiscoverDialog.setAttribute('aria-labelledby','service-discover-title');
serviceDiscoverDialog.innerHTML=`<div class="new-profile-header"><div><h2 id="service-discover-title">Discover services</h2><p>Lists candidates from a log folder (read-only). Nothing is monitored until you tick a candidate and add it.</p></div><button type="button" class="close-profile-dialog" aria-label="Close discover">×</button></div>
<div class="new-profile-body"><div class="service-config-grid"><label>Log folder<input data-discover-root autocomplete="off"></label><div class="service-discover-find"><button type="button" class="test-model" data-find>Find candidates</button></div></div><p class="service-log-note" role="status" data-discover-status></p><div class="service-candidates"></div></div>
<div class="new-profile-footer"><span role="status"></span><div><button type="button" class="test-model" data-cancel>Cancel</button><button type="button" class="configuration-save" data-add disabled>Add selected</button></div></div>`;
document.body.append(serviceDiscoverDialog);
let discoverCandidates=[];
serviceDiscoverDialog.querySelector('.close-profile-dialog').addEventListener('click',()=>serviceDiscoverDialog.close());
serviceDiscoverDialog.querySelector('[data-cancel]').addEventListener('click',()=>serviceDiscoverDialog.close());
function describeFiles(files){return files.map(rule=>`${rule.folder==='*'?'Each subfolder: ':rule.folder?rule.folder+'\\':''}${rule.name} (${SERVICE_SELECTIONS[rule.selection].toLowerCase()})`).join('; ');}
async function findServiceCandidates() {
  const status=serviceDiscoverDialog.querySelector('[data-discover-status]'),list=serviceDiscoverDialog.querySelector('.service-candidates');
  status.textContent='Reading the folder… This can take a while on a network drive.';list.replaceChildren();
  try {
    const result=await api('/api/service-discover',{root:serviceDiscoverDialog.querySelector('[data-discover-root]').value});
    servicePresets=result.presets||servicePresets;discoverCandidates=result.candidates;
    status.textContent=`${result.candidates.length} candidates. Recommended ones were agreed for the first review; check each file rule and parser before adding.`;
    result.candidates.forEach((candidate,index)=>{
      const row=serviceElement('div','service-candidate');
      const check=document.createElement('input');check.type='checkbox';check.disabled=candidate.configured;check.dataset.index=index;check.setAttribute('aria-label',`Add ${candidate.profile.name}`);
      check.addEventListener('change',updateDiscoverButton);
      const name=serviceElement('div');const nameInput=document.createElement('input');nameInput.value=candidate.profile.name;nameInput.setAttribute('aria-label','Service name');nameInput.dataset.name=index;
      const tags=serviceElement('small');
      if(candidate.recommended)tags.append(servicePill('Recommended','investigating'));
      if(candidate.inactive)tags.append(servicePill('Inactive','neutral'));
      if(candidate.configured)tags.append(servicePill('Already added','stable'));
      tags.append(document.createTextNode(candidate.last_write?`Last write ${serviceTime(candidate.last_write)}`:''));
      name.append(nameInput,tags);
      const files=serviceElement('div',null,describeFiles(candidate.profile.files));
      files.append(serviceElement('small',null,[candidate.profile.webmonitor?`WEBMONITOR: ${candidate.profile.webmonitor}`:'WEBMONITOR: not mapped',...candidate.notes].join(' · ')));
      const parser=document.createElement('select');parser.setAttribute('aria-label',`Parser for ${candidate.profile.name}`);parser.dataset.parser=index;
      for(const [value,label] of Object.entries(servicePresets))parser.add(new Option(label,value));parser.value=candidate.profile.format;
      row.append(check,name,files,parser);list.append(row);
    });
    if(!result.candidates.length)status.textContent='No log candidates were found in that folder.';
  } catch(error){status.textContent=error.message;}
  updateDiscoverButton();
}
function updateDiscoverButton(){const count=serviceDiscoverDialog.querySelectorAll('.service-candidate input[type=checkbox]:checked').length;const button=serviceDiscoverDialog.querySelector('[data-add]');button.disabled=!count;button.textContent=count?`Add ${count} selected`:'Add selected';}
serviceDiscoverDialog.querySelector('[data-find]').addEventListener('click',findServiceCandidates);
serviceDiscoverDialog.querySelector('[data-discover-root]').addEventListener('keydown',event=>{if(event.key==='Enter'){event.preventDefault();findServiceCandidates();}});
serviceDiscoverDialog.querySelector('[data-add]').addEventListener('click',async event=>{
  const button=event.currentTarget,status=serviceDiscoverDialog.querySelector('.new-profile-footer > span');
  const profiles=[...serviceDiscoverDialog.querySelectorAll('.service-candidate input[type=checkbox]:checked')].map(check=>{
    const index=Number(check.dataset.index);
    return {...discoverCandidates[index].profile,name:serviceDiscoverDialog.querySelector(`[data-name="${index}"]`).value,format:serviceDiscoverDialog.querySelector(`[data-parser="${index}"]`).value};
  });
  button.disabled=true;status.textContent='Adding…';
  try {const result=await api('/api/service-add',{profiles});serviceDiscoverDialog.close();notify(`Added ${result.added.join(', ')}. Use Scan to read them.`);await refreshServices();}
  catch(error){status.textContent=error.message;button.disabled=false;}
});
$('#services-discover')?.addEventListener('click',()=>{
  serviceDiscoverDialog.querySelector('[data-discover-root]').value=servicesData?.discover_root||'';
  serviceDiscoverDialog.querySelector('.service-candidates').replaceChildren();
  serviceDiscoverDialog.querySelector('[data-discover-status]').textContent='';
  serviceDiscoverDialog.querySelector('.new-profile-footer > span').textContent='';
  updateDiscoverButton();serviceDiscoverDialog.showModal();
});
$('#sources-scan-now').addEventListener('click',()=>scanService(null));

// ---- Configuration page: Operations and Agents areas (Logs is drawn by log-library.js) -------
const SOURCE_AREA_NAMES={operations:'Operations',customers:'Agents',webservices:'Web service payer'};
const SOURCE_AREA_EMPTY={operations:'No Operations sources yet. Use + to add one. Payers are configured under Payers.',
  customers:'No Agents sources yet. Use + to add one.',webservices:'No web service payers yet. Use + to add one.'};
let sourceConfigArea='',sourceConfigSelected='',sourceConfigTab='errors';
for(const tab of document.querySelectorAll('[data-source-tab]'))tab.addEventListener('click',()=>{
  sourceConfigTab=tab.dataset.sourceTab;
  for(const other of document.querySelectorAll('[data-source-tab]')){const selected=other===tab;other.classList.toggle('selected',selected);other.setAttribute('aria-selected',String(selected));}
  renderSourceConfiguration();
});
async function renderSourceConfiguration(area=sourceConfigArea) {
  sourceConfigArea=area;
  document.querySelector('.source-config-tabs').hidden=area==='logs';
  if(area==='logs')return window.renderLogLibraryConfig?.();
  if(!servicesData){try{servicesData=await api('/api/services');}catch(error){notify(error.message,null,true);return;}}
  const members=servicesData.services.filter(item=>item.category===area);
  if(!members.some(item=>item.id===sourceConfigSelected))sourceConfigSelected=members[0]?.id||'';
  document.querySelector('[data-source-config-title]').textContent=`${SOURCE_AREA_NAMES[area]} sources`;
  document.querySelector('[data-source-config-count]').textContent=members.length;
  const list=document.querySelector('[data-source-config-list]');list.replaceChildren();
  for(const item of members) {
    const button=serviceElement('button',`profile-folder${item.id===sourceConfigSelected?' selected':''}`);button.type='button';
    button.innerHTML='<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 7V5a1 1 0 0 1 1-1h5l2 3h9a1 1 0 0 1 1 1v11a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1Z"/><path d="M3 9h18"/></svg><span><strong></strong><small></small></span>';
    button.querySelector('strong').textContent=item.name;
    button.querySelector('small').textContent=item.enabled?'Monitoring on':'Monitoring off';
    button.setAttribute('aria-pressed',String(item.id===sourceConfigSelected));
    button.addEventListener('click',()=>{sourceConfigSelected=item.id;renderSourceConfiguration();});
    list.append(button);
  }
  if(!members.length)list.append(serviceElement('p','no-profiles','No sources yet. Use + to add one.'));
  const detail=document.querySelector('[data-source-config-detail]');detail.replaceChildren();
  if(!sourceConfigSelected) {
    detail.append(serviceElement('p','service-log-note',SOURCE_AREA_EMPTY[area]));
  } else {
    let result;
    try{result=await api(`/api/service?${new URLSearchParams({id:sourceConfigSelected})}`);}catch(error){detail.append(serviceElement('p','service-log-note',error.message));return;}
    const profile=result.profile;
    sourceRulesProfile=profile;sourceRulesList=null;
    if(sourceConfigTab==='details') {
      // Source details tab: one editable setting per row, saved with Save source details.
      detail.append(renderSourceDetailsForm(profile));
    } else {
      // Errors tab: the same editable error-rule rows as the payer Errors tab.
      const head=serviceElement('div','error-editor-head');head.append(serviceElement('span',null,'Match text'),serviceElement('span',null,'Severity'),serviceElement('span',null,'Display message'));
      const list=serviceElement('div','error-rule-rows');
      fillErrorRules(profile.rules,list);
      const add=serviceElement('button','add-example','+ Add error rule');add.type='button';
      add.addEventListener('click',()=>{fillErrorRules([...readRules(list),{}],list);sourceRulesDirty(true);});
      list.addEventListener('input',()=>sourceRulesDirty(true));list.addEventListener('change',()=>sourceRulesDirty(true));
      detail.append(head,list,add);
      sourceRulesList=list;
    }
  }
  const footer=serviceElement('div','configuration-card-footer');
  const status=serviceElement('span','preview-label',sourceConfigSelected?'Saved profile':'Not configured');status.setAttribute('role','status');
  const actions=serviceElement('div','configuration-actions');
  if(sourceConfigSelected&&sourceConfigTab==='details'){
    const save=serviceElement('button','configuration-save','Save source details');save.type='button';save.addEventListener('click',saveSourceDetails);actions.append(save);
  }
  if(sourceConfigSelected&&sourceConfigTab==='errors'){
    const save=serviceElement('button','configuration-save','Save error rules');save.type='button';save.addEventListener('click',saveSourceRules);actions.append(save);
  }
  footer.append(status,actions);detail.append(footer);
  sourceRulesStatus=status;
}
let sourceRulesProfile=null,sourceRulesList=null,sourceRulesStatus=null,sourceRulesChanged=false,sourceDetailsForm=null;
function renderSourceDetailsForm(profile) {
  const form=serviceElement('div','source-details-form');sourceDetailsForm=form;
  const row=(label,control,help)=>{const wrap=serviceElement('label','source-detail-row');wrap.append(serviceElement('span',null,label),control);if(help)wrap.append(serviceElement('small',null,help));form.append(wrap);return control;};
  const input=(name,value,placeholder='')=>{const field=document.createElement('input');field.dataset.detail=name;field.value=value??'';field.placeholder=placeholder;field.autocomplete='off';return field;};
  row('Source name',input('name',profile.name));
  row('Log folder',input('root',profile.root,'S:\\GIROSOL\\ERRORLOG'));
  const files=serviceElement('div','source-detail-files');
  const addFile=rule=>{
    const line=serviceElement('div','service-file-rule');
    const folder=input('',rule.folder,'Folder (blank or *)');folder.setAttribute('aria-label','File rule folder');
    const selection=document.createElement('select');selection.setAttribute('aria-label','File selection');
    for(const [value,label] of Object.entries(SERVICE_SELECTIONS))selection.add(new Option(label,value));selection.value=rule.selection;
    const name=input('',rule.name,'IncomingJobDistProcess.log or name-{date}.log');name.setAttribute('aria-label','File name or pattern');
    const remove=serviceElement('button','test-model','Remove');remove.type='button';remove.addEventListener('click',()=>{line.remove();sourceRulesDirty(true);});
    line.append(folder,selection,name,remove);files.insertBefore(line,files.lastElementChild);
  };
  const add=serviceElement('button','add-example','+ Add file rule');add.type='button';add.addEventListener('click',()=>{addFile({folder:'',selection:'fixed',name:''});sourceRulesDirty(true);});
  files.append(add);profile.files.forEach(addFile);
  row('Files',files,'Folder: blank for the log folder, * for each subfolder. Use {date} in dated names.');
  const parser=document.createElement('select');parser.dataset.detail='format';parser.setAttribute('aria-label','Parser');
  for(const [value,label] of Object.entries(servicePresets))parser.add(new Option(label,value));parser.value=profile.format;
  row('Parser',parser);
  const levels=document.createElement('input');levels.type='checkbox';levels.dataset.detail='level_rules';levels.checked=profile.level_rules;
  row('Assess ERROR and WARN levels',levels,`${profile.rules.length} error rule${profile.rules.length===1?'':'s'} are set in the Errors tab.`);
  row('WEBMONITOR name',input('webmonitor',profile.webmonitor,'Leave blank if not confirmed'),'Exact name used in WEBMONITOR. Blank shows Not checked.');
  const enabled=document.createElement('input');enabled.type='checkbox';enabled.dataset.detail='enabled';enabled.checked=profile.enabled;
  row('Monitoring on',enabled);
  const alert=document.createElement('select');alert.dataset.detail='alert_minutes';alert.setAttribute('aria-label','Turn red for errors in');
  for(const [value,label] of [[0,'The latest scan (about 1 minute)'],[-1,'Today (since 12:00 AM)'],[60,'The last hour'],[1440,'The last 24 hours'],[10080,'The last 7 days']])alert.add(new Option(label,String(value)));
  alert.value=String(profile.alert_minutes||0);
  if(alert.value!==String(profile.alert_minutes||0)){alert.add(new Option(`The last ${profile.alert_minutes} minutes`,String(profile.alert_minutes)));alert.value=String(profile.alert_minutes);}
  row('Turn red for errors in',alert,'Errors marked Resolved do not keep it red.');
  const quiet=input('quiet_minutes',profile.quiet_minutes);quiet.type='number';quiet.min='0';quiet.max='10080';
  row('Quiet warning after (minutes)',quiet,'0 turns it off.');
  form.addEventListener('input',()=>sourceRulesDirty(true));form.addEventListener('change',()=>sourceRulesDirty(true));
  return form;
}
async function saveSourceDetails(event) {
  if(!sourceRulesProfile||!sourceDetailsForm)return;
  const field=name=>sourceDetailsForm.querySelector(`[data-detail="${name}"]`);
  const profile={...sourceRulesProfile,name:field('name').value,root:field('root').value,format:field('format').value,
    level_rules:field('level_rules').checked,webmonitor:field('webmonitor').value,enabled:field('enabled').checked,
    alert_minutes:Number(field('alert_minutes').value),
    quiet_minutes:Number(field('quiet_minutes').value||0),
    files:[...sourceDetailsForm.querySelectorAll('.service-file-rule')].map(line=>({folder:line.children[0].value.trim(),selection:line.children[1].value,name:line.children[2].value.trim()}))};
  const button=event.currentTarget;button.disabled=true;
  try {await api('/api/service-profile',{action:'save',profile});sourceRulesDirty(false);notify('Source details saved.');await refreshServices();}
  catch(error){if(sourceRulesStatus)sourceRulesStatus.textContent=error.message;}
  finally{button.disabled=false;}
}
function sourceRulesDirty(changed){sourceRulesChanged=changed;if(sourceRulesStatus)sourceRulesStatus.textContent=changed?'Unsaved changes':'Saved profile';}
async function saveSourceRules(event) {
  if(!sourceRulesProfile||!sourceRulesList)return;
  const button=event.currentTarget;button.disabled=true;
  // Thresholds are set in Edit configuration; keep them for rules whose match text is unchanged.
  const thresholds=new Map(sourceRulesProfile.rules.filter(rule=>rule.threshold).map(rule=>[rule.match,rule.threshold]));
  const rules=readRules(sourceRulesList).map(rule=>thresholds.has(rule.match)?{...rule,threshold:thresholds.get(rule.match)}:rule);
  try {await api('/api/service-profile',{action:'save',profile:{...sourceRulesProfile,rules}});sourceRulesDirty(false);notify('Error rules saved.');await refreshServices();}
  catch(error){if(sourceRulesStatus)sourceRulesStatus.textContent=error.message;}
  finally{button.disabled=false;}
}
window.renderSourceConfiguration=renderSourceConfiguration;
document.querySelector('[data-source-config-add]').addEventListener('click',()=>sourceConfigArea==='logs'?window.addLibraryLog?.():openServiceConfig(null,null,{category:sourceConfigArea}));

// ---- Settings (account pop-up) ---------------------------------------------------
let serviceSettingsSaving=false;
function renderServiceSettings() {
  if(!servicesData||serviceSettingsSaving)return;
  const settings=servicesData.settings;
  $('#services-automatic').checked=settings.automatic;
  $('#services-poll').value=String(settings.poll_seconds);$('#services-fresh').value=String(settings.webmonitor_fresh_hours);
  $('#services-settings-state').textContent=settings.automatic?`On · checks for new log content every ${settings.poll_seconds<60?settings.poll_seconds+' seconds':settings.poll_seconds/60+' minute'+(settings.poll_seconds===60?'':'s')}`:'Off · use Scan on the Services page';
}
async function saveServiceSettings(change) {
  serviceSettingsSaving=true;
  try {servicesData=await api('/api/service-settings',change);}
  catch(error){$('#services-settings-state').textContent=error.message;}
  finally{serviceSettingsSaving=false;renderServiceSettings();if(servicesData)renderServices();}
}
$('#services-automatic').addEventListener('change',event=>saveServiceSettings({automatic:event.target.checked}));
$('#services-poll').addEventListener('change',event=>saveServiceSettings({poll_seconds:Number(event.target.value)}));
$('#services-fresh').addEventListener('change',event=>saveServiceSettings({webmonitor_fresh_hours:Number(event.target.value)}));

const servicesVisible=()=>$('.sonda-shell').dataset.page==='sources';
window.addEventListener('hashchange',()=>{if(servicesVisible())refreshServices();});
setInterval(()=>{if(!document.hidden&&servicesVisible())refreshServices();},3000);
refreshServices();
