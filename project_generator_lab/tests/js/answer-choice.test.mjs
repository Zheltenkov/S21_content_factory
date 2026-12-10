import assert from 'node:assert/strict';
import {test} from 'node:test';
import {page} from './page.mjs';

test('typing an independent answer visibly selects own answer without submitting anything', () => {
  const js = page();
  js(`S.thread={id:'t', answer_revision:'base'}; post=()=>{throw new Error('must not submit')};`);
  const node = js('answerControls')({id: 'r'}, {number: 1, question: 'Какую среду используем?', options: ['Локальную', 'Облачную']});
  const inputs = node.byTag('input');
  assert.equal(inputs.length, 4);
  assert.ok(inputs.every((input) => input.getAttribute('type') === 'radio' && !input.checked));
  const text = node.byTag('textarea')[0];
  text.value = 'Свою среду, без доступа к сети';
  text.listeners.input[0]();
  assert.equal(inputs.filter((input) => input.checked).length, 1);
  assert.equal(inputs.find((input) => input.checked).value, 'custom');
  assert.match(node.byTag('legend')[0].textContent, /один вариант/);
});
