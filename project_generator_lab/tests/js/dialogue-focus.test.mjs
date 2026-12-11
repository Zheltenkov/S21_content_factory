import assert from 'node:assert/strict';
import {test} from 'node:test';
import {page} from './page.mjs';

function setup() {
  const js=page({dom:true});
  js(`S.thread={id:'t1',runs:['r1'],draft:{title:'Мой исходный проект',outcomes:'Сохранённый ОР'},fields:{title:'Название',outcomes:'ОР'},messages:[],answer_revision:'rev'};
    S.runs={r1:{id:'r1',created_at:'2026-12-11T00:00:00Z',status:'input_review',events:[],request:{brief:{outcomes:'Сохранённый ОР'},materials:[],resolved_questions:[]},input_attempts:[],input_card:{claims:[],questions:[{question:'Кто готовит данные?',options:['Выдаём готовые','Готовит участник','Собираем вместе'],key:'data'},{question:'Где запускаем?',options:['Локально','На стенде','В браузере'],key:'place'}]}}};
    render=()=>{}; Content.items=()=>[]; Content.active=()=>false;`);
  return js;
}
const run=(js)=>js('S.runs.r1');
const button=(node,text)=>node.byTag('button').find(n=>n.textContent===text);

test('dialogue starts with exactly one question and no input paraphrase or list',()=>{
  const js=setup();
  assert.equal(js('timeline()').length,0);
  const q=js('askNowBlock')(run(js));
  assert.equal(q.textContent.split('Кто готовит данные?').length-1,1);
  assert.doesNotMatch(q.textContent,/Где запускаем|Все вопросы|Мой исходный проект|Сохранённый ОР/);
  assert.equal(q.byTag('input').length,3);
});

test('saved answer disappears, next question is shown once, saved context survives',async()=>{
  const js=setup();
  js(`post=async()=>({...S.thread,draft:{...S.thread.draft,notes:'Ответ методолога: выдаём готовые данные'},messages:[
    {id:'h1',role:'methodologist',run_id:'r1',text:'Вопрос 1: Выдаём готовые'},
    {id:'a1',role:'assistant',run_id:'r1',text:'Ответ сохранён',status:'applied',answers:[{number:1,question:'Кто готовит данные?',answer:'Выдаём готовые'}],patches:[{origin:'answer',question_numbers:[1]}],notes:[]}]});`);
  const choice=js('answerControls')(run(js),js('questionsOf(S.runs.r1)[0]'));
  choice.byTag('input')[0].listeners.change[0]();
  await button(choice,'Сохранить ответ').listeners.click[0]();
  assert.equal(js('timeline()').length,0);
  const q=js('askNowBlock')(run(js));
  assert.doesNotMatch(q.textContent,/Кто готовит данные|Выдаём готовые/);
  assert.equal(q.textContent.split('Где запускаем?').length-1,1);
  assert.match(js('S.thread.draft.notes'),/выдаём готовые/);
  js(`S.thread.messages.push({id:'a2',role:'assistant',run_id:'r1',status:'applied',answers:[{number:2}],patches:[],notes:[]});`);
  assert.equal(js('askNowBlock')(run(js)),null);
});

test('pending, rejected and mixed requests remain visible until resolved',()=>{
  const js=setup();
  js(`S.thread.messages=[{id:'h',role:'methodologist',run_id:'r1'}, {id:'a',role:'assistant',run_id:'r1',status:'pending',answers:[{number:1}],patches:[{origin:'answer'}],notes:[]}];`);
  assert.equal(js('settledAnswerMessages().size'),0);
  js(`S.thread.messages[1].status='applied'; S.thread.messages[1].patches.push({origin:'request'});`);
  assert.equal(js('settledAnswerMessages().size'),0);
});

test('questions do not linger during generation or after approval',()=>{
  const js=setup();
  for(const status of ['running','approved','failed','interrupted']) {
    js(`S.runs.r1.status=${JSON.stringify(status)}`);
    assert.equal(js('askNowBlock')(run(js)),null);
  }
});

function conceptSetup(js) {
  js(`S.runs.r1.status='review'; S.runs.r1.concept={title:'Название',student_result:'Результат',tasks:[{title:'Задание',action:'Исходное действие',deliverable:'Отчёт',peer_check:'Сверка',independent_choice:'Выбор',support:'Источник',hours:2,outcome_numbers:[1]}]};`);
}

test('manual editor keeps exact text on failed submission and leaves OR and neighbours intact',async()=>{
  const js=setup();conceptSetup(js);
  js(`globalThis.requests=[];post=async(url,body)=>{requests.push({url,body});throw new Error('Нет связи')};`);
  let editor=js('conceptEditor')(run(js));
  const action=editor.byTag('textarea').find(n=>n.getAttribute('id')==='concept-task-0-action');
  action.value='  Текст методолога.\nДругая строка.  '; action.listeners.input[0]();
  await button(editor,'Сохранить правки замысла').listeners.click[0]();
  assert.match(editor.textContent,/Ваш черновик сохранён/);
  const request=js('requests[0]');
  assert.equal(request.url,'api/threads/t1/concept');
  assert.equal(request.body.concept.tasks[0].action,action.value);
  assert.equal(request.body.before.tasks[0].action,'Исходное действие');
  assert.deepEqual(Array.from(request.body.concept.tasks[0].outcome_numbers),[1]);
  assert.equal(js('S.runs.r1.concept.tasks[0].action'),'Исходное действие');
  editor=js('conceptEditor')(run(js));
  assert.equal(editor.byTag('textarea').find(n=>n.getAttribute('id')==='concept-task-0-action').value,action.value);
  await button(editor,'Сохранить правки замысла').listeners.click[0]();
  assert.equal(js('requests[0].body.request_id'),js('requests[1].body.request_id'));
});

test('stale concept editor refuses to send and retains local text',async()=>{
  const js=setup();conceptSetup(js);
  js(`post=()=>{throw new Error('Must not send stale text')};`);
  const editor=js('conceptEditor')(run(js));
  js(`S.thread.answer_revision='new revision';`);
  await button(editor,'Сохранить правки замысла').listeners.click[0]();
  assert.match(editor.textContent,/Входы или замысел изменились/);
});


test('unsaved concept cannot be approved and can be explicitly discarded',()=>{
  const js=setup(); conceptSetup(js);
  const editor=js('conceptEditor')(run(js));
  const input=editor.byTag('textarea')[0]; input.value='Новая редакция'; input.listeners.input[0]();
  assert.equal(js('canAdvanceQuestions')(run(js)),false);
  button(editor,'Отменить мои правки').listeners.click[0]();
  js(`$('#composerText').value='';`);
  assert.equal(js('canAdvanceQuestions')(run(js)),true);
});


test('a fast completed stage refreshes its next action instead of keeping a stale progress label',async()=>{
  const js=setup();
  js(`waiting=()=>{};done=()=>{};remember=()=>{};schedulePoll=()=>{};refreshBudget=()=>{};Content.refresh=async()=>{};
    globalThis.advanceUrl='';post=async(url)=>{advanceUrl=url;return {...S.thread,next_step:{title:'Идёт разбор',action:null}}};
    refreshRuns=async()=>{S.runs.r1.status='review'};
    api=async()=>({...S.thread,next_step:{title:'Замысел готов',action:'approve'}});`);
  await js('advance')( 'resume','Повторная проверка');
  assert.equal(js('S.thread.next_step.action'),'approve');
  assert.equal(js('advanceUrl'),'api/threads/t1/advance');
});
