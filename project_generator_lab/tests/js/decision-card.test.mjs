import assert from 'node:assert/strict';
import {test} from 'node:test';
import {page} from './page.mjs';

function setup() {
  const js = page({dom: true});
  js(String.raw`S.thread={id:'thread-a',runs:['run-a'],messages:[],answer_revision:'r'.repeat(64),draft:{notes:''}};
    S.runs={'run-a':{id:'run-a',request:{brief:{outcomes:'Сравнивать SQL-запросы\nОбъяснять выбор индекса'},resolved_questions:[]},
      input_card:{summary:'Полная техническая интерпретация',claims:[{area:'outcomes',kind:'given',text:'Служебная интерпретация ОР'},
      {area:'constraints',kind:'unknown',text:'Среда неизвестна'}],questions:[{question:'Какой доступ к сети?',why:'Нужен для материалов',key:'network',options:['Есть доступ','Нет доступа']}],off_topic:[]},input_attempts:[]}};
    render=()=>{};`);
  return js;
}
const run = (js) => js('S.runs["run-a"]');
const question = (js) => js('questionsOf(S.runs["run-a"])[0]');
const controls = (js) => js('answerControls')(run(js), question(js));
const click = async (node) => node.listeners.click[0]();

test('compact summary counts unknown saved answers and does not call them confirmed conditions', () => {
  const js=setup();
  js(`S.thread.messages=[{run_id:'run-a',status:'applied',patches:[],answers:[{question:'Источник?',answer:'Пока неизвестно',state:'unknown'}]}]`);
  assert.match(js('decisionSummary')(run(js)).textContent, /неизвестных уточнений: 1/);
  js(`S.thread.messages.push({run_id:'run-a',status:'applied',patches:[],answers:[{question:'Источник?',answer:'Приложенный CSV',state:'answered'}]})`);
  assert.doesNotMatch(js('decisionSummary')(run(js)).textContent, /неизвестных уточнений: 1/);
});

test('compact card preserves exact outcomes while full claims start collapsed', () => {
  const js=setup();
  const node=js('cardMessage')(run(js),1);
  assert.match(node.textContent,/Сравнивать SQL-запросы/);
  assert.match(node.textContent,/Объяснять выбор индекса/);
  assert.match(node.textContent,/Среда неизвестна/);
  assert.doesNotMatch(node.textContent,/Служебная интерпретация ОР/);
  assert.doesNotMatch(node.textContent,/Полная техническая интерпретация/);
  assert.equal(node.byTag('button').find((n)=>n.textContent.includes('Как я понял')).getAttribute('aria-expanded'),'false');
});

test('choice has no default and does not submit, custom text persists per exact question and project', () => {
  const js=setup(); let node=controls(js);
  assert(node.byTag('input').every((n)=>!n.checked));
  js('post=()=>{throw new Error("unexpected send")};');
  node.byTag('input')[0].listeners.change[0]();
  node.byTag('textarea')[0].value='Только документация';
  node.byTag('textarea')[0].listeners.input[0]();
  node=controls(js);
  assert.equal(node.byTag('input')[0].checked,true);
  assert.equal(node.byTag('textarea')[0].value,'Только документация');
  js("S.thread.id='thread-b'");
  assert.equal(controls(js).byTag('textarea')[0].value,'');
  js("S.thread.id='thread-a'; S.runs['run-a'].input_card.questions[0].question='Другая формулировка'");
  assert.equal(controls(js).byTag('textarea')[0].value,'');
});

test('explicit save sends bound deterministic answer and never starts a generation stage', async () => {
  const js=setup();
  js('globalThis.calls=[]; post=async (url,body)=>{calls.push({url,body});return {...S.thread};};');
  const node=controls(js); node.byTag('input')[1].listeners.change[0]();
  await click(node.byTag('button')[0]);
  const calls=JSON.parse(js('JSON.stringify(calls)'));
  assert.equal(calls.length,1);
  assert.equal(calls[0].url,'api/threads/thread-a/answers');
  assert.equal(calls[0].body.answer,'Нет доступа');
  assert.equal(calls[0].body.revision,'r'.repeat(64));
  assert.equal(calls[0].body.number,1);
  assert.equal(calls[0].body.key,'network');
  assert.equal(calls[0].body.unknown,false);
  assert.match(calls[0].body.request_id,/^[0-9a-f-]{36}$/);
});

test('failed answer keeps draft and retry id, unknown remains explicitly unknown', async () => {
  const js=setup();
  js('globalThis.calls=[]; post=async (url,body)=>{calls.push(body); throw new Error("Нет связи")};');
  let node=controls(js); node.byTag('input').at(-1).listeners.change[0]();
  await click(node.byTag('button')[0]);
  assert.match(node.textContent,/Ответ остался в этом окне/);
  node=controls(js); await click(node.byTag('button')[0]);
  assert.equal(js('calls[0].request_id'),js('calls[1].request_id'));
  assert.equal(js('calls[1].unknown'),true);
  assert.equal(js('calls[1].answer'),'Пока неизвестно');
  js(`S.thread.messages=[{run_id:'run-a',status:'applied',answers:[{question:'Доступ?',answer:'Пока неизвестно:',state:'unknown'}]}]`);
  assert.match(js('savedDecisions')(run(js)).textContent,/условие открыто/);
});

test('late answer response cannot replace another project', async () => {
  const js=setup();
  js('globalThis.finish=null; post=()=>new Promise((r)=>{finish=r});');
  const node=controls(js); node.byTag('input')[0].listeners.change[0]();
  const done=click(node.byTag('button')[0]);
  js("S.thread={id:'thread-b'}; finish({id:'thread-a'});");
  await done;
  assert.equal(js('S.thread.id'),'thread-b');
});

test('preview shows actual text, refreshes after same-count edits, and ignores old project response', async () => {
  const js=setup();
  js(`S.tab='preview'; S.content={id:'content-a',exists:true,tasks:[{number:1,result:'v1'}],messages:[],handoff:{tasks:[{},{}]}};
    globalThis.pending=[]; globalThis.panelCalls=0; renderPanel=()=>{panelCalls++};
    fetch=(url)=>new Promise((resolve)=>pending.push({url,resolve}));`);
  assert.match(js('previewTab()[0].textContent'),/Частичный черновик/);
  js("S.content.id='content-b'; pending[0].resolve({ok:true,text:async()=> 'Wrong project'});");
  await new Promise((r)=>setTimeout(r,0));
  assert.equal(js('panelCalls'),0);
  js('previewTab(); pending[1].resolve({ok:true,text:async()=> "Actual project text"});');
  await new Promise((r)=>setTimeout(r,0));
  assert.match(js('previewTab()[0].textContent'),/Actual project text/);
  js("S.content.tasks[0].result='v2'; previewTab();");
  assert.equal(js('pending.length'),3);
});


test('blocked browser storage warns that answer draft will not survive closing the tab', () => {
  const js=setup();
  js('localStorage.setItem=()=>{throw new Error("blocked")};');
  const node=controls(js); node.byTag('input')[0].listeners.change[0]();
  assert.match(node.textContent,/Не закрывайте вкладку/);
  assert.equal(controls(js).byTag('input')[0].checked,true);
});


test('unknown resolution is not labelled answered and can be clarified again', () => {
  const js=setup();
  js(`S.thread.messages=[{run_id:'run-a',status:'applied',patches:[],answers:[{number:1,question:'Какой доступ к сети?',answer:'Пока неизвестно',state:'unknown'}]}];`);
  const node=js('questionsBlock')(run(js),js('questionsOf')(run(js)));
  assert.match(node.textContent,/Условие открыто/);
  assert.match(node.textContent,/Уточнить открытое условие/);
  assert.doesNotMatch(node.textContent,/Отвечено/);
});


test('answer uses render-time revision and retries remain bound until explicit reconciliation', async () => {
  const js=setup();
  js('globalThis.calls=[]; post=async(url,body)=>{calls.push(body); throw new Error("409 stale")};');
  let node=controls(js); node.byTag('input')[0].listeners.change[0]();
  js("S.thread.answer_revision='s'.repeat(64);");
  await click(node.byTag('button').find((b)=>b.textContent==='Сохранить ответ'));
  assert.equal(js('calls[0].revision'),'r'.repeat(64));
  node=controls(js);
  assert.match(node.textContent,/Входные данные изменились/);
  await click(node.byTag('button').find((b)=>b.textContent==='Сохранить ответ'));
  assert.equal(js('calls[1].revision'),'r'.repeat(64));
  await click(node.byTag('button').find((b)=>b.textContent==='Сверено с текущими входами'));
  await click(node.byTag('button').find((b)=>b.textContent==='Сохранить ответ'));
  assert.equal(js('calls[2].revision'),'s'.repeat(64));
  assert.notEqual(js('calls[1].request_id'),js('calls[2].request_id'));
});
