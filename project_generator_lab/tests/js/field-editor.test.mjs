import assert from 'node:assert/strict';
import {test} from 'node:test';
import {page} from './page.mjs';

function screen() {
  const js = page({dom: true});
  js(`globalThis.crypto = {randomUUID: (() => { let n=0; return () => 'request-'+(++n); })()};
    document.body = h('div');
    const originalCreateElement = document.createElement;
    document.createElement = (tag) => {
      const el = originalCreateElement(tag); el.focus = () => {};
      el.showModal = () => { el.open = true; };
      el.remove = () => { document.body.children = document.body.children.filter(x => x !== el); };
      el.close = () => { el.open = false; (el.listeners.close || []).forEach(f => f()); };
      return el;
    };
    S.content = {id:'run-a', exists:true, busy:'', handoff:{tasks:[{number:2,hours:2,outcome_numbers:[1]}], outcomes:['Объяснять выбор']},
      tasks:[{number:2,title:'Выбор',result:'src/result.md',status:'draft'}], materials:[],
      messages:[{id:'written',role:'assistant',part:'task:2',text:'Задание готово',patches:[],notes:[]}]};
    render = () => {};
  `);
  const open = () => {
    const card = js('Content.items()[0].node()');
    const button = card.byTag('button').find(x => x.getAttribute('data-field') === 'result');
    assert.notEqual(button.disabled, true);
    button.listeners.click[0]();
    return js('document.body').byTag('dialog')[0];
  };
  return {js, open};
}
const button = (dialog, text) => dialog.byTag('button').find(b => b.textContent === text);
function type(dialog, value) {
  const input = dialog.byTag('textarea')[0]; input.value = value; input.listeners.input[0]();
}

test('closing the editor preserves a draft and switching projects isolates it', () => {
  const {js, open} = screen();
  let dialog = open(); type(dialog, 'Моя точная формулировка');
  button(dialog, 'Закрыть и сохранить черновик').onclick();
  js("S.content.id='run-b'"); dialog = open();
  assert.equal(dialog.byTag('textarea')[0].value, 'src/result.md');
  button(dialog, 'Закрыть и сохранить черновик').onclick();
  js("S.content.id='run-a'"); dialog = open();
  assert.equal(dialog.byTag('textarea')[0].value, 'Моя точная формулировка');
  button(dialog, 'Удалить черновик').onclick();
  assert.equal(open().byTag('textarea')[0].value, 'src/result.md');
});

test('failed sending retains exact text and retry identity, touching no other fields', async () => {
  const {js, open} = screen();
  js(`globalThis.calls=[]; post=async(address,body) => { calls.push({address,body}); throw new Error('Сеть недоступна'); };`);
  let dialog = open(); type(dialog, '  Мой текст\nбез сокращения  ');
  await button(dialog, 'Сохранить предложение правки').onclick();
  assert.match(dialog.textContent, /Сеть недоступна/);
  const first = js('calls[0]');
  assert.equal(first.body.value, '  Мой текст\nбез сокращения  ');
  assert.equal(js('S.content.tasks[0].result'), 'src/result.md');
  button(dialog, 'Закрыть и сохранить черновик').onclick(); dialog = open();
  assert.equal(dialog.byTag('textarea')[0].value, first.body.value);
  await button(dialog, 'Сохранить предложение правки').onclick();
  assert.equal(js('calls[1].body.request_id'), first.body.request_id);
  assert.equal(js('calls[1].body.field'), 'result');
});

test('busy generation permits editing and local saving but prevents sending a competing edit', async () => {
  const {js, open} = screen();
  js("S.content.busy='Подготовка'; post=async () => { throw new Error('Нельзя вызывать'); };");
  const dialog = open(); type(dialog, 'Пока модель работает');
  await button(dialog, 'Сохранить предложение правки').onclick();
  assert.match(dialog.textContent, /Генерация ещё идёт/);
  button(dialog, 'Закрыть и сохранить черновик').onclick();
  assert.equal(open().byTag('textarea')[0].value, 'Пока модель работает');
});

test('stale recovered drafts keep their original base until explicitly reconciled', async () => {
  const {js, open} = screen();
  let dialog = open(); type(dialog, 'Вариант из старой редакции');
  button(dialog, 'Закрыть и сохранить черновик').onclick();
  js("S.content.tasks[0].result='Новая редакция'"); dialog = open();
  await button(dialog, 'Сохранить предложение правки').onclick();
  assert.match(dialog.textContent, /Сначала сверьте/);
  button(dialog, 'Закрыть и сохранить черновик').onclick(); dialog = open();
  assert.match(dialog.textContent, /Поле изменилось после сохранения/);
  js("globalThis.sent=null; post=async(address,body) => { sent=body; return S.content; };");
  dialog.byTag('input')[0].checked = true;
  await button(dialog, 'Сохранить предложение правки').onclick();
  assert.equal(js('sent.before'), 'Новая редакция');
  assert.equal(js('sent.value'), 'Вариант из старой редакции');
});

test('storage failure is visible instead of promising persistence after closing the tab', () => {
  const {js, open} = screen();
  js("localStorage.setItem=() => { throw new Error('Quota'); };");
  const dialog = open(); type(dialog, 'Текст остаётся в памяти');
  assert.match(dialog.textContent, /только до закрытия вкладки/);
});
