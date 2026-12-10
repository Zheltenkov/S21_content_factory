import assert from 'node:assert/strict';
import {test} from 'node:test';
import {page} from './page.mjs';

function screen() {
  const js=page({dom:true});
  js(`globalThis.crypto={randomUUID:(()=>{let n=0;return()=> 'request-'+ ++n})()};
    S.thread={id:'thread',runs:['run'],answer_revision:'rev1',draft_changes:[],fields:{outcomes:'ОР',tools:'Инструменты'},
      draft:{title:'Разбор интервью',outcomes:'Обосновывать выводы',tools:'Таблицы',student_result:'Отчёт с выводами'},messages:[]};
    S.runs={run:{id:'run',status:'input_review',request:{brief:{...S.thread.draft},resolved_questions:[]},
      input_card:{claims:[],questions:[{question:'Откуда берём интервью?',why:'Выбираем материал',options:['Ваши интервью','Учебные интервью','Участник проводит сам']},
        {question:'Кто проверяет выводы?',why:'Выбираем проверку',options:['Другой участник','Методолог','Обсуждаем вместе']}]}}};
    $('#composerText').value='Вопрос 1: ';render=()=>{};`);
  return js;
}
function saveAnswer(js, number=1, answer='Учебные интервью', state='answered',status='applied') {
  js(`S.thread.messages.push({run_id:'run',status:${JSON.stringify(status)},patches:[],answers:[{
    number:${number},question:questionsOf(latest())[${number-1}].question,answer:${JSON.stringify(answer)},state:${JSON.stringify(state)}}]})`);
}
const textOf = nodes => nodes.map(n=>n.textContent).join('\n');

test('live card uses only saved inputs and decisions, and does not call a model',()=>{
  const js=screen();
  const q=js('questionsOf(latest())[0]');
  js('keepAnswerDraft')(js('answerDraftKey')(js('latest()'),q),{mode:'2',text:''});
  let text=textOf(js('projectSnapshot(latest())'));
  assert.match(text,/Обосновывать выводы/);assert.match(text,/Отчёт с выводами/);
  assert.doesNotMatch(text,/Участник проводит сам/);
  saveAnswer(js);
  text=textOf(js('projectSnapshot(latest())'));
  assert.match(text,/Сохранено уточнений: 1/);assert.match(text,/Учебные интервью/);
  js(`S.thread.draft.outcomes='Проверять выводы на данных';S.thread.draft_changes=['outcomes'];
    S.runs.run.concept={student_result:'Старый результат',tasks:[{action:'Старое действие'}]}`);
  text=textOf(js('projectSnapshot(latest())'));
  assert.match(text,/Проверять выводы на данных/);assert.match(text,/новой версии/);
  assert.doesNotMatch(text,/Старое действие|Старый результат/);
});

test('unknown and pending decisions do not count as confirmed answers',()=>{
  const js=screen();saveAnswer(js,1,'Пока неизвестно','unknown');saveAnswer(js,2,'Обсудим вместе','answered','pending');
  const text=textOf(js('projectSnapshot(latest())'));
  assert.match(text,/Сохранено уточнений: 0/);assert.match(text,/открытых условий: 1/);assert.match(text,/ждут решения: 1/);
  assert.match(js('askNowBlock(latest())').textContent,/Открытое условие сохранено/);
});

test('saved question is collapsed and can be reopened without changing the saved answer',()=>{
  const js=screen();saveAnswer(js);
  const saved=js('savedDecisions(latest())'), row=saved.byTag('details')[0];
  assert.notEqual(row.getAttribute('open'),'true');
  assert.match(row.textContent,/Учебные интервью/);
  row.byTag('button')[0].listeners.click[0]();
  const editor=js('askNowBlock(latest())');
  assert.match(editor.textContent,/Меняем сохранённый ответ/);assert.match(editor.textContent,/Откуда берём интервью/);
  assert.equal(js('S.thread.messages[0].answers[0].answer'),'Учебные интервью');
  const options=editor.byTag('input');options[0].listeners.change[0]();
  assert.equal(js('canAdvanceQuestions(latest())'),false,'a changed answer must not disappear on next stage');
});

test('successful correction collapses editor and advances only the automatic question prefix',async()=>{
  const js=screen();saveAnswer(js);
  js(`startQuestionEdit(latest(),questionsOf(latest())[0]);post=async()=>({...S.thread,answer_revision:'rev2'});`);
  const editor=js('askNowBlock(latest())');editor.byTag('input')[0].listeners.change[0]();
  await editor.byTag('button').find(b=>b.textContent==='Сохранить ответ').listeners.click[0]();
  assert.equal(js('S.questionEdit'),null);assert.equal(js('$("#composerText").value'),'');
  assert.equal(js('askNowPrefill(latest(), "")'),'Вопрос 2: ');
  assert.doesNotMatch(js('askNowBlock(latest())').textContent,/Меняем сохранённый ответ/);
});

test('failed correction preserves current answer and any human prose in the composer',async()=>{
  const js=screen();saveAnswer(js);
  js(`startQuestionEdit(latest(),questionsOf(latest())[0]);$('#composerText').value='Я добавлю важное условие';post=async()=>{throw new Error('Ошибка сети')}`);
  const editor=js('askNowBlock(latest())');editor.byTag('input')[0].listeners.change[0]();
  await editor.byTag('button').find(b=>b.textContent==='Сохранить ответ').listeners.click[0]();
  assert.equal(js('S.thread.messages[0].answers[0].answer'),'Учебные интервью');
  assert.equal(js('$("#composerText").value'),'Я добавлю важное условие');
  assert.match(js('askNowBlock(latest())').textContent,/Ошибка сети/);
  js(`S.thread.id='another'`);assert.equal(js('editingQuestion(latest())'),null);
});

test('leaving answer correction clears only its automatic question number',()=>{
  const js=screen();saveAnswer(js);
  js('startQuestionEdit(latest(),questionsOf(latest())[0])');
  let node=js('askNowBlock(latest())');
  node.byTag('button').find(b=>b.textContent==='Вернуться к вопросам').listeners.click[0]();
  assert.equal(js('$("#composerText").value'),'');assert.equal(js('askNowPrefill(latest(), "")'),'Вопрос 2: ');
  js(`startQuestionEdit(latest(),questionsOf(latest())[0]);$('#composerText').value='Моё дополнительное условие'`);
  node=js('askNowBlock(latest())');node.byTag('button').find(b=>b.textContent==='Вернуться к вопросам').listeners.click[0]();
  assert.equal(js('$("#composerText").value'),'Моё дополнительное условие');
});

test('field editing folds the question area without discarding a selected answer',()=>{
  const js=screen();
  const control=js('answerControls(latest(),questionsOf(latest())[0])');control.byTag('input')[1].listeners.change[0]();
  js(`S.fieldEdit='card:outcomes';renderAskNow(latest())`);
  const area=js('$("#askNow")');assert.match(area.textContent,/Вопросы свёрнуты/);
  assert.equal(area.children[0].tagName,'DETAILS');assert.notEqual(area.children[0].getAttribute('open'),'true');
  assert.equal(js('answerDraft(answerDraftKey(latest(),questionsOf(latest())[0])).mode'),'1');
});

test('nearest goal follows actual work, and has no invented completion percentage',()=>{
  const js=screen(),run=js('latest()'),state=js('journeyState');
  assert.match(state(run,null).goal,/получить первое задание/);
  const content={id:'run',exists:true,handoff:{tasks:[{number:1}]},tasks:[{number:1,status:'draft'}],next_step:{}};
  assert.match(state(run,content).goal,/Первое задание готово/);
  content.tasks[0].status='approved';assert.match(state(run,content).goal,/собрать проект целиком/);
  content.next_step.bundle_written=true;assert.match(state(run,content).goal,/проверить готовый проект/);
  assert.doesNotMatch(state(run,content).goal,/%/);
  run.status='failed';assert.match(state(run,null).goal,/продолжить подготовку/);
});

test('preview and questions share reading space without clearing answer drafts',()=>{
  const js=screen();
  js(`$('#projectSnapshot').open=true;renderAskNow(latest())`);
  const folded=js('$("#askNow")').children[0];assert.equal(folded.tagName,'DETAILS');
  assert.match(folded.textContent,/Вернуться к вопросам проекта/);
  folded.open=true;folded.listeners.toggle[0]();
  assert.equal(js('$("#projectSnapshot").open'),false);
});

test('free-form reply does not repopulate the composer with an obsolete question while sending',()=>{
  const js=screen();
  js(`autoGrow=()=>{};$('#composerText').value='';S.sending=true;renderAskNow(latest())`);
  assert.equal(js('$("#composerText").value'),'');
  saveAnswer(js,1,'Python знаком, CSV пока нет','answered','pending');
  js('S.sending=false;renderAskNow(latest())');
  assert.equal(js('$("#composerText").value'),'Вопрос 2: ');
  js(`$('#composerText').value='Мой начатый ответ';renderAskNow(latest())`);
  assert.equal(js('$("#composerText").value'),'Мой начатый ответ');
});

test('moving to content removes only a bare question template, never a handwritten reply',()=>{
  const js=screen();
  js(`autoGrow=()=>{};S.content={id:'run',exists:true};$('#composerText').value='Вопрос 1: ';renderAskNow(latest())`);
  assert.equal(js('$("#composerText").value'),'');
  js(`$('#composerText').value='Вопрос 1: моё важное уточнение';renderAskNow(latest())`);
  assert.equal(js('$("#composerText").value'),'Вопрос 1: моё важное уточнение');
});
