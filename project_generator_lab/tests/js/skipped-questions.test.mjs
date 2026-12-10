import assert from 'node:assert/strict';
import {test} from 'node:test';
import {page} from './page.mjs';

function setup() {
  const js = page({dom: true});
  js(`S.thread={id:'t',runs:['r'],messages:[],answer_revision:'base'};
      S.runs={r:{id:'r',status:'input_review',request:{brief:{outcomes:'ОР'},resolved_questions:[]},
        input_card:{questions:[{question:'Какая среда?',key:'env',options:['Локальная','Облачная','Готовый образ']}]}}};
      $('#composerText').value=''; $('#composerText').focus=()=>{};`);
  return js;
}

test('unanswered question becomes unknown on a saved transition, not while it is being shown', () => {
  const js = setup(), run = js('latest()');
  assert.equal(js('skippedAnswers')(run).length, 0);
  assert.equal(js('unansweredQuestions')(run).length, 1);
  run.input_approved_at = '2026-12-10T12:00:00Z';
  assert.equal(js('skippedAnswers')(run)[0].state, 'unknown');
  assert.equal(js('unansweredQuestions')(run).length, 0);
  assert.equal(js('questionUnknown')(run, {number: 1}), true);
  assert.match(js('savedDecisions')(run).textContent, /Пока неизвестно/);
});

test('a real applied or pending reply is not overwritten by the skip default', () => {
  for (const status of ['pending', 'applied']) {
    const js = setup(), run = js('latest()');
    run.input_approved_at = 'saved';
    js('S.thread').messages = [{run_id:'r',status,patches:[],answers:[{number:1,question:'Какая среда?',answer:'Облачная',state:'answered'}]}];
    assert.equal(js('skippedAnswers')(run).length, 0);
    assert.equal(js('questionUnknown')(run, {number:1}), false);
  }
});

test('unsent text and unsaved selected option prevent a false skip', () => {
  const js = setup(), run = js('latest()');
  js("$('#composerText').value='Вопрос 1: Облачная с доступом организатора'");
  assert.equal(js('canAdvanceQuestions')(run), false);
  js("$('#composerText').value='Вопрос 1:'");
  assert.equal(js('canAdvanceQuestions')(run), true);
  const q = js('questionsOf')(run)[0];
  js('keepAnswerDraft')(js('answerDraftKey')(run,q), {mode:'1',text:''});
  assert.equal(js('canAdvanceQuestions')(run), false);
});

test('an accidental unsaved choice can be cleared before continuing with unknown', () => {
  const js = setup(), run = js('latest()'), question = js('questionsOf')(run)[0];
  const node = js('answerControls')(run, question);
  node.byTag('input')[0].listeners.change[0]();
  assert.equal(js('canAdvanceQuestions')(run), false);
  node.byTag('button').find((b) => b.textContent === 'Снять выбор').listeners.click[0]();
  assert.equal(js('canAdvanceQuestions')(run), true);
});

test('removing a reserved legacy option never rebinds a saved selection to different wording', async () => {
  const js = setup(), run = js('latest()');
  run.input_card.questions[0].options = ['Локальная', 'Пока неизвестно', 'Готовый образ'];
  const q = js('questionsOf')(run)[0];
  js('keepAnswerDraft')(js('answerDraftKey')(run,q), {mode:'2',text:'',revision:'base'});
  js('globalThis.sent=[]; post=async(url,body)=>{sent.push(body);return S.thread}; render=()=>{};');
  const node = js('answerControls')(run,q);
  assert.equal(node.byTag('input').find((input) => input.checked).value, '2');
  await node.byTag('button').find((b) => b.textContent === 'Сохранить ответ').listeners.click[0]();
  assert.equal(js('sent[0].answer'), 'Готовый образ');
});
