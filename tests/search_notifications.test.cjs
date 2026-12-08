const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('web/design.js', 'utf8');

function harness(result) {
  const nodes = new Map();
  const notifications = [], rendered = {payers: null, results: []};
  const $ = selector => {
    if (!nodes.has(selector)) nodes.set(selector, {value:'', textContent:'', hidden:true,
      replaceChildren(){}, append(node){ if (selector === '#order-search-results') rendered.results.push(node); }, setAttribute(){}});
    return nodes.get(selector);
  };
  const context = {$, URLSearchParams, searchRequest:0, activeSearch:null,
    api:async () => result, notify:(...args) => notifications.push(args),
    renderPayerSummary(payers){ rendered.payers = payers; }, renderSearchResult(item){ return item; }};
  vm.createContext(context);
  return {$, context, notifications, rendered};
}
const run = (context) => vm.runInContext(source.slice(source.indexOf('async function searchLogs('),
  source.indexOf("$('#order-search-form').addEventListener")) + '\nsearchLogs()', context);

test('no matches and drive warnings are reported in the search status line', async () => {
  const {$, context, notifications} = harness({query:'MISSING', start:'2026-12-08', end:'2026-12-08', total:0,
    files_searched:3, results:[], payers:[], truncated:false, warnings:['Epayer: folder unavailable']});
  $('#order-search-query').value = 'MISSING';
  await run(context);
  assert.match($('#order-search-status').textContent, /No matches for “MISSING” in 3 log files, 2026-12-08\./);
  assert.match($('#order-search-status').textContent, /Epayer: folder unavailable/);
  assert.equal(notifications.length, 0);
  assert.equal($('#search-progress').hidden, true);
});

test('matches render their payers first and name how many payers were linked', async () => {
  const payer = {main_payer:'BANCO DOS', py_code:'12204', matches:1, reasons:['Py Code 12204 appears in the log']};
  const {$, context, rendered} = harness({query:'ABC123', start:'2026-12-01', end:'2026-12-08', total:1,
    files_searched:9, results:[{id:'a', payers:[payer]}], payers:[payer], truncated:false, warnings:[]});
  $('#order-search-query').value = 'ABC123';
  await run(context);
  assert.deepEqual(rendered.payers, [payer]);
  assert.equal(rendered.results.length, 1);
  assert.match($('#order-search-status').textContent, /1 match for “ABC123” in 9 log files, 2026-12-01 to 2026-12-08 · 1 payer linked\./);
});

test('queries shorter than three characters are not sent', async () => {
  let called = false;
  const {$, context, notifications} = harness({});
  context.api = async () => { called = true; };
  $('#order-search-query').value = 'ab';
  await run(context);
  assert.equal(called, false);
  assert.match(notifications[0][0], /at least 3 characters/);
});
