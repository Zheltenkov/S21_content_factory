import assert from 'node:assert/strict';
import {test} from 'node:test';
import {readFileSync} from 'node:fs';
import {page} from './page.mjs';

function workspace() {
  const js = page({dom:true});
  js(`S.thread={id:'t',runs:['r'],draft_changes:[],messages:[],draft:{},fields:{bonus:'Бонус',notes:'Уточнения'}};
    S.runs={r:{id:'r',status:'review',request:{brief:{outcomes:'Проверяет результат'}},events:[],
      concept:{tasks:[{action:'Проверить данные'}]},review:{summary:'Есть замечание',outcomes:[],findings:[{
        message:'Результат пока не проверяется',suggestion:'Добавить проверку исходных строк',
        evidence_ids:['form.bonus','form.nonexistent'],concept_locations:['tasks.1']}]}}};`);
  return js;
}

test('finding shows the proposed change and links only to existing source fields and tasks', () => {
  const js=workspace(), row=js('reviewMessage(latest(),1)');
  assert.match(row.textContent,/Что исправить.*Добавить проверку исходных строк/);
  assert.match(row.textContent,/Изменить исходные данные/);
  assert.match(row.textContent,/Исправить задание 1/);
  assert.doesNotMatch(row.textContent,/nonexistent/);
  assert.equal(Boolean(row.byTag('button').find(b=>b.textContent==='Исправить задание 1').disabled),false);
});

test('new answers mark previous findings stale and prevent editing against the wrong input snapshot', () => {
  const js=workspace();js(`S.thread.draft_changes=['constraints'];S.thread.next_step={action:'version',button:'Учесть уточнения'};`);
  const row=js('reviewMessage(latest(),1)');
  assert.match(row.textContent,/После проверки сохранены новые уточнения/);
  assert.match(row.textContent,/относятся к прежним входам/);
  assert.equal(row.byTag('button').find(b=>b.textContent==='Исправить задание 1').disabled,true);
  assert.ok(row.byTag('button').find(b=>b.textContent==='Учесть уточнения'));
});

test('clarifications alone allow a guarded text correction with review instead of regeneration', () => {
  const js=workspace();js(`S.thread.draft_changes=['notes'];S.thread.next_step={action:'new_version',button:'Пересоздать'};`);
  const row=js('reviewMessage(latest(),1)');
  assert.match(row.textContent,/Задания заново не создаются/);
  assert.ok(row.byTag('button').find(b=>b.textContent==='Внести правку и перепроверить'));
  assert.equal(Boolean(row.byTag('button').find(b=>b.textContent==='Исправить задание 1').disabled),false);
  js(`S.thread.messages=[{status:'pending'}]`);
  assert.equal(js('manualCorrectionAllowed(latest())'),false,'a pending suggestion is not an approved clarification');
});

test('opening a source correction leaves preview mode and targets exactly the chosen field', () => {
  const js=workspace();
  js(`S.tab='preview';renderPanel=()=>{};toggleDrawer=()=>{};`);
  js('openBriefEditor')('bonus');
  assert.equal(js('S.tab'),'fields');assert.equal(js('S.fieldEdit'),'panel:bonus');
  assert.equal(js('S.thread.draft.bonus'),undefined,'navigation must not approve a suggested value');
});

test('discussing a finding prepares an editable message without sending or changing a neighbour', () => {
  const js=workspace();js(`globalThis.sent=false;addToComposer=(text)=>{$('#composerText').value=text};post=()=>{sent=true};`);
  const row=js('findingActions(latest(),latest().review.findings[0])');
  row.byTag('button').find(b=>b.textContent==='Обсудить исправление').listeners.click[0]();
  assert.match(js('$("#composerText").value'),/Добавить проверку исходных строк/);
  assert.equal(js('sent'),false);assert.equal(js('latest().concept.tasks[0].action'),'Проверить данные');
});

test('missing recommendation is explicit rather than an invented repair', () => {
  const js=workspace();js(`S.runs.r.review.findings[0].suggestion=''`);
  assert.match(js('reviewMessage(latest(),1)').textContent,/не предложил конкретной правки/);
});

test('source editor and result preview have distinct entry points without a duplicate preview tab', () => {
  const html=readFileSync(new URL('../../static/chat.html',import.meta.url),'utf8');
  assert.match(html,/id="editBriefButton"[^>]*>.*Редактировать данные/);
  assert.match(html,/id="previewButton"[^>]*>Текст проекта/);
  assert.doesNotMatch(html,/data-tab="preview"/);
});
