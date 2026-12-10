import assert from 'node:assert/strict';
import {test} from 'node:test';
import {page} from './page.mjs';

test('switching plan rows isolates handwritten inputs and restoring the draft preserves them', () => {
  const js = page({dom: true});
  js(`const inputs = new Map();
    form().elements = {namedItem(name) {
      if (!inputs.has(name)) inputs.set(name, h('textarea', {value: ''}));
      return inputs.get(name);
    }};
    renderOutcomes = syncGroup = syncSampling = countMore = refreshIntakeWorkload = () => {};
    renderMaterials = renderCurriculum = () => {};
    S.curriculum = {sha256: 'first-plan', rows: [{id:'a', title:'A'}, {id:'b', title:'B'}]};
    S.rowId='a'; applyRow(); field('constraints').value=' Только локальные данные ';
    field('notes').value='Проверить лицензию'; saveIntake();
    S.rowId='b'; applyRow();`);
  assert.equal(js("field('notes').value"), '');
  js("field('notes').value='Другое ограничение'; saveIntake(); S.rowId='a'; applyRow(); S.rowDrafts={}; restoreIntake();");
  assert.equal(js("field('constraints').value"), ' Только локальные данные ');
  assert.equal(js("field('notes').value"), 'Проверить лицензию');
  js("S.curriculum.sha256='another-plan'; applyRow();");
  assert.equal(js("field('constraints').value"), '');
});

test('a rerender retains a human correction and a competing decision leaves it available for recovery', () => {
  const js = page({dom: true});
  js(`S.content={id:'run-a', exists:true, messages:[{role:'assistant', id:'proposal-1', status:'pending', text:'Правка',
    patches:[{part:'task:2', field:'result', label:'Формат сдачи', before:'Было', after:'Предложение'}], notes:[]}]};
    S.editing='proposal-1';`);
  const card = () => js('Content.items()[0].node()');
  const editor = card().byTag('textarea')[0];
  editor.listeners.input[0]({target: {value:'Мой текст'}});
  js('S.editing=null');
  assert.equal(card().byTag('textarea')[0].value, 'Мой текст');
  js("S.content.messages[0].status='rejected'");
  assert.match(card().textContent, /Мой текст/);
  js("S.content.id='other'; S.content.messages[0].status='pending'");
  assert.equal(card().byTag('textarea').length, 0);
});
