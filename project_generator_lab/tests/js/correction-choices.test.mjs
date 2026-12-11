import assert from 'node:assert/strict';
import {test} from 'node:test';
import {page} from './page.mjs';

function setup() {
  const js = page({dom:true});
  js(`S.thread={id:'t',runs:['r'],answer_revision:'v',draft_changes:[],messages:[],draft:{notes:'Ответ человека',start_level:'basic'},fields:{start_level:'Стартовый уровень',notes:'Уточнения'}};
    S.runs={r:{id:'r',status:'review',concept:{title:'Замысел',tasks:[{action:'Исходное действие',peer_check:'Исходная проверка',outcome_numbers:[1],hours:2},{action:'Соседнее задание'}]},review:{findings:[{message:'Нет проверки',suggestion:'Сверить результат',evidence_ids:['form.start_level'],concept_locations:['tasks.1']}]}}};
    globalThis.crypto={randomUUID:()=> 'test-uuid'};Content.active=()=>false;startConceptEdit=()=>{};openBriefEditor=(field)=>{globalThis.openedField=field};
    globalThis.result={run_id:'r',revision:'v',task_number:1,options:[1,2,3].map(n=>({title:'Способ '+n,explanation:'Проверяем результат способом '+n,edits:[{field:'peer_check',value:'Новая проверка '+n}]}))};`);
  return js;
}
const button=(node,text)=>node.byTag('button').find(n=>n.textContent===text);

test('three alternatives have no preselection and choosing stages only the target field', async()=>{
  const js=setup();js(`post=async()=>result`);
  const chooser=js('correctionChooser(latest(),"finding",0,1)');
  await new Promise(setImmediate);
  assert.equal(chooser.byTag('input').length,3);
  const open=button(chooser,'Открыть выбранную правку');
  assert.equal(open.disabled,true);
  chooser.byTag('input')[1].listeners.change[0]();
  assert.equal(open.disabled,false);
  assert.match(chooser.textContent,/Предлагаемый текст.*Новая проверка 2/);
  assert.equal(js('latest().concept.tasks[0].peer_check'),'Исходная проверка');
  open.listeners.click[0]();
  const draft=js('store.get("concept-draft.t.r")');
  assert.equal(draft.concept.tasks[0].peer_check,'Новая проверка 2');
  assert.equal(draft.concept.tasks[0].action,'Исходное действие');
  assert.equal(draft.concept.tasks[1].action,'Соседнее задание');
  assert.deepEqual(Array.from(draft.concept.tasks[0].outcome_numbers),[1]);
  assert.equal(js('latest().concept.tasks[0].peer_check'),'Исходная проверка');
});

test('existing human draft is not overwritten by model alternatives',()=>{
  const js=setup();js(`store.set('concept-draft.t.r',{before:latest().concept,revision:'v',concept:JSON.parse(JSON.stringify(latest().concept))});
    let draft=store.get('concept-draft.t.r');draft.concept.tasks[0].peer_check='Моя ручная правка';store.set('concept-draft.t.r',draft);`);
  assert.throws(()=>js('stageCorrection(latest(),result,result.options[0])'),/уже есть ваша правка/);
  assert.equal(js('store.get("concept-draft.t.r").concept.tasks[0].peer_check'),'Моя ручная правка');
});

test('brief alternative opens exactly its field as an unsaved draft',()=>{
  const js=setup();js(`result.task_number=null;result.options[0].edits=[{field:'start_level',value:'intermediate'}];`);
  js('stageCorrection(latest(),result,result.options[0])');
  assert.equal(js('openedField'),'start_level');
  assert.equal(js('S.thread.draft.start_level'),'basic');
  assert.equal(js('store.get(briefDraftKey("t","r","start_level")).raw'),'intermediate');
  assert.throws(()=>js('stageCorrection(latest(),result,result.options[0])'),/уже есть ваш черновик/);
});

test('late options for another project do not open or edit anything',async()=>{
  const js=setup();js(`post=()=>new Promise(resolve=>{globalThis.resolveOptions=resolve})`);
  const chooser=js('correctionChooser(latest(),"finding",0,1)');
  js(`S.thread.id='another-project';resolveOptions(result)`);
  await new Promise(setImmediate);
  assert.equal(chooser.byTag('input').length,0);
  assert.equal(js('store.get("concept-draft.t.r",null)'),null);
});

test('model error offers retry and manual editing without a fabricated choice',async()=>{
  const js=setup();js(`post=async()=>{throw new Error('Нет связи')}`);
  const chooser=js('correctionChooser(latest(),"finding",0,1)');
  await new Promise(setImmediate);
  assert.equal(chooser.byTag('input').length,0);
  assert.match(chooser.textContent,/Нет связи/);
  assert.ok(button(chooser,'Повторить запрос вариантов'));
  assert.ok(button(chooser,'Исправить вручную'));
});

test('stale alternatives and protected fields cannot be staged',()=>{
  const js=setup();js(`result.revision='old'`);
  assert.throws(()=>js('stageCorrection(latest(),result,result.options[0])'),/Обновите варианты/);
  js(`result.revision='v';result.options[0].edits=[{field:'outcome_numbers',value:'2'}]`);
  assert.throws(()=>js('stageCorrection(latest(),result,result.options[0])'),/защищённое поле/);
  assert.equal(js('store.get("concept-draft.t.r",null)'),null);
});
