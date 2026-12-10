import assert from 'node:assert/strict';
import {test} from 'node:test';
import {page} from './page.mjs';

test('three substantive choices stay in the card; unknown is a skipped status, not a choice', () => {
  const js = page();
  js(`S.thread={id:'t', answer_revision:'base'}; post=()=>{throw new Error('must not submit')};`);
  const node = js('answerControls')({id: 'r'}, {number: 1, question: 'Какую среду используем?', options: ['Локальную. Участник настраивает её сам.', 'Облачную. Доступ выдаёт организатор.', 'Готовый образ. Участник запускает его локально.']});
  const inputs = node.byTag('input');
  assert.equal(inputs.length, 3);
  assert.ok(inputs.every((input) => input.getAttribute('type') === 'radio' && !input.checked));
  assert.equal(node.byTag('textarea').length, 0);
  assert.doesNotMatch(node.textContent, /Свой ответ/);
  assert.ok(!inputs.some((input) => input.value === 'unknown'));
  assert.match(node.textContent, /нижнем поле чата/);
  assert.match(node.byTag('legend')[0].textContent, /один вариант/);
});

test('old separate text is copied to the composer without overwriting text, sending, or deleting the saved copy', async () => {
  const js = page({dom: true});
  js(`S.thread={id:'t', runs:['r'], answer_revision:'base'}; S.runs={r:{id:'r'}};
      post=()=>{throw new Error('must not submit')}; autoGrow=()=>{};
      $('#composerText').value='Уже написанное сообщение'; $('#composerText').focus=()=>{};
      $('#composerText').setSelectionRange=()=>{};`);
  const run = js('latest()'), question = {number: 2, question: 'Какая среда?', options: ['Локальная']};
  const key = js('answerDraftKey')(run, question);
  js('keepAnswerDraft')(key, {mode: 'custom', text: 'Без сети, локальный CSV', revision: 'base'});
  const node = js('answerControls')(run, question);
  assert.equal(node.byTag('textarea').length, 0);
  await node.byTag('button').find((b) => b.textContent === 'Перенести текст в чат').listeners.click[0]();
  assert.equal(js("$('#composerText').value"), 'Уже написанное сообщение\nВопрос 2: Без сети, локальный CSV');
  assert.equal(js('answerDraft')(key).text, 'Без сети, локальный CSV');
});

test('saving a choice does not append hidden legacy text and retains its saved copy', async () => {
  const js = page({dom: true});
  js(`S.thread={id:'t', runs:['r'], answer_revision:'base'}; S.runs={r:{id:'r'}};
      render=()=>{}; globalThis.calls=[]; post=async(url,body)=>{calls.push(body);return S.thread};`);
  const run = js('latest()'), question = {number: 1, question: 'Какая среда?', options: ['Локальная']};
  const key = js('answerDraftKey')(run, question);
  js('keepAnswerDraft')(key, {mode: 'custom', text: 'Старый черновик', revision: 'base'});
  const node = js('answerControls')(run, question);
  node.byTag('input')[0].listeners.change[0]();
  await node.byTag('button').find((b) => b.textContent === 'Сохранить ответ').listeners.click[0]();
  assert.equal(js('calls[0].answer'), 'Локальная');
  assert.equal(js('answerDraft')(key).text, 'Старый черновик');
});
