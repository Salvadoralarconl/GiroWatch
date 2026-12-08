const fs=require('fs'),vm=require('vm'),assert=require('node:assert/strict');
const source=fs.readFileSync('web/design.js','utf8');
const line=source.split('\n').find(line=>line.includes('badge(item.status,'));
for(const [status,expected] of [['Active','error'],['Resolved','stable'],['Investigating','investigating']]){
 let actual;vm.runInNewContext(line,{item:{status},badge:(text,tone)=>({text,tone}),cell:()=>({append:result=>actual=result})});
 assert.equal(actual.tone,expected,`${status} badge tone`);
}
console.log('Home incident status badges use their matching status colors.');
