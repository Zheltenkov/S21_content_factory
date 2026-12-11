import assert from 'node:assert/strict';
import {test} from 'node:test';
import {page} from './page.mjs';

function screen() {
  const js = page({dom:true});
  js(`globalThis.crypto={randomUUID:(()=>{let n=0;return()=> 'request-'+ ++n})()};
    S.thread={id:'thread-a',runs:['run-a'],fields:{outcomes:'ОР',tools:'Инструменты',constraints:'Ограничения'},
      draft:{outcomes:'Объяснять выбор',tools:'Python',constraints:'Без сети'},messages:[],draft_changes:[],pending_fields:[]};
    S.runs={'run-a':{id:'run-a',status:'input_review',request:{brief:{...S.thread.draft},resolved_questions:[]},
      input_card:{claims:[],questions:[]},input_attempts:[]}};
    render=()=>{}; refreshBudget=()=>{};`);
  const open = (key='tools') => {
    js(`S.fieldEdit='card:${key}'`);
    return js('fieldNode')(key,'card');
  };
  return {js,open};
}
const btn = (node, text) => node.byTag('button').find(b => b.textContent === text);
function type(node, text) { const el=node.byTag('textarea')[0]; el.value=text; el.listeners.input[0](); }
const submit = node => node.byTag('form')[0].listeners.submit[0]({preventDefault(){}});

test('one current card edits source fields, folds outcomes and does not repeat historical inputs', () => {
  const {js}=screen();
  const card=js('decisionSummary(S.runs["run-a"])');
  assert.equal(card.byTag('button').filter(b=>b.getAttribute('aria-label')?.endsWith('в карточке')).length,2);
  const outcomes = card.byTag('button').find(b=>b.textContent.startsWith('Образовательные результаты'));
  assert.equal(outcomes.getAttribute('aria-expanded'),'false');
  outcomes.listeners.click[0]();
  js(`S.thread.draft.outcomes='Новая формулировка'`);
  assert.match(js('decisionSummary(S.runs["run-a"])').textContent,/Новая формулировка/);
  js(`S.thread.runs.push('run-b'); S.runs['run-b']={id:'run-b'}`);
  const historical=js('decisionSummary(S.runs["run-a"])');
  assert.equal(historical,null);
});

test('inline draft survives closing, rerender and project switching', () => {
  const {js,open}=screen(); let node=open(); type(node,'  Моя инструкция\nбез потерь  ');
  btn(node,'Закрыть').listeners.click[0]();
  js(`S.thread.id='thread-b'`); assert.equal(open().byTag('textarea')[0].value,'Python');
  js(`S.thread.id='thread-a'`); node=open(); assert.equal(node.byTag('textarea')[0].value,'  Моя инструкция\nбез потерь  ');
  assert.equal(js('canAdvanceQuestions(S.runs["run-a"])'),false);
  btn(node,'Удалить черновик').listeners.click[0](); assert.equal(open().byTag('textarea')[0].value,'Python');
});

test('network failure retains draft and retry identity; save changes one field', async () => {
  const {js,open}=screen();
  js(`globalThis.calls=[];post=async(url,body)=>{calls.push({url,body});throw new Error('Нет сети')}`);
  let node=open();type(node,'SQLite'); await submit(node);
  assert.match(node.textContent,/Нет сети.*черновике/);
  node=open();await submit(node);
  assert.equal(js('calls[0].body.request_id'),js('calls[1].body.request_id'));
  assert.equal(js('calls[0].body.before'),'Python'); assert.equal(js('calls[0].body.run_id'),'run-a');
  js(`post=async(url,body)=>({...S.thread,draft:{...S.thread.draft,[body.field]:body.value},draft_changes:[body.field]})`);
  await submit(node);
  assert.equal(js('S.thread.draft.tools'),'SQLite');assert.equal(js('S.thread.draft.outcomes'),'Объяснять выбор');
  assert.equal(js('S.thread.draft.constraints'),'Без сети');
  assert.match(js('briefChangeNotice(S.runs["run-a"])').textContent,/пока основаны на прежних/);
});

test('late save response never replaces a different project',async()=>{
  const {js,open}=screen();js(`globalThis.finish=null;post=()=>new Promise(r=>{finish=r})`);
  const node=open();type(node,'SQLite');const pending=submit(node);
  js(`S.thread={id:'thread-b'};finish({id:'thread-a'})`);await pending;
  assert.equal(js('S.thread.id'),'thread-b');
});

test('stale input needs explicit reconciliation and retains own wording',async()=>{
  const {js,open}=screen();let node=open();type(node,'SQLite');
  js(`S.thread.draft.tools='Excel';post=async()=>{throw new Error('Поле уже изменилось')};api=async()=>S.thread`);
  node=open(); assert.match(node.textContent,/Поле изменилось/);
  await submit(node);assert.equal(js('S.thread.draft.tools'),'Excel');
  await btn(node,'Сверить с текущим значением').listeners.click[0]();
  assert.equal(node.byTag('textarea')[0].value,'SQLite');assert.match(node.textContent,/Текущее значение: Excel/);
  js(`globalThis.sent=null;post=async(url,body)=>{sent=body;return {...S.thread,draft:{...S.thread.draft,tools:body.value}}}`);
  await submit(node);assert.equal(js('sent.before'),'Excel');assert.equal(js('S.thread.draft.tools'),'SQLite');
});

test('next-step footer does not duplicate the question card',()=>{
  const {js}=screen();
  js(`S.thread.next_step={action:'confirm_inputs',button:'Подготовить замысел',title:'Входы разобраны',text:'Проверьте данные',route:''};
    S.runs['run-a'].input_card.questions=[{question:'Кто готовит кейс?',why:'Материалы',options:[]}];`);
  const node=js('nextStepMessage(S.runs["run-a"],S.thread.next_step)');
  assert.doesNotMatch(node.textContent,/Ответить на вопрос/);
});

test('opening an editor in additional inputs keeps the section expanded after rerender',()=>{
  const {js}=screen();
  js(`S.thread.fields.student_result='Итоговая сдача';S.thread.draft.student_result='Отчёт'`);
  let node=js('decisionSummary(S.runs["run-a"])');
  node.byTag('button').find(b=>b.textContent.startsWith('Остальные входные данные')).listeners.click[0]();
  node=js('decisionSummary(S.runs["run-a"])');
  node.byTag('button').find(b=>b.getAttribute('aria-label')==='Изменить: Итоговая сдача в карточке').listeners.click[0]();
  node=js('decisionSummary(S.runs["run-a"])');
  assert.equal(node.byTag('button').find(b=>b.textContent.startsWith('Остальные входные данные')).getAttribute('aria-expanded'),'true');
  assert.equal(node.byTag('form').length,1);assert.equal(node.byTag('textarea')[0].value,'Отчёт');
});
