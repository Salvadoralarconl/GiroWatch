const fs=require('fs'),vm=require('vm'),assert=require('node:assert/strict');
const source=fs.readFileSync('web/design.js','utf8');
const block=source.slice(source.indexOf("      const label=document.createElement('span');",source.indexOf('for(const app of sortMonitoringApplications')),source.indexOf('      const processing=',source.indexOf('for(const app of sortMonitoringApplications')));
for(const [color,tone,text] of [['green','stable','No errors'],['yellow','warning','Warning'],['red','error','Error']]){
 const context={app:{color,process_running:false},tone,document:{createElement:()=>({setAttribute(){}})}};
 vm.createContext(context);vm.runInContext(block+';globalThis.result={label:label.textContent,dot:dot.className};',context);
 assert.equal(context.result.label,text);assert.equal(context.result.dot,`status-dot ${tone}-dot`);
}
console.log('Stopped applications retain their green, warning, or red log assessment.');
