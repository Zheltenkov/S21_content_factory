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
    $('#composerText').value='Вопрос 1: ';$('#composerText').style={};render=()=>{};`);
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
  assert.match(text,/Данные проекта/);assert.doesNotMatch(text,/Обосновывать выводы|Отчёт с выводами/);
  assert.doesNotMatch(text,/Участник проводит сам/);
  saveAnswer(js);
  text=textOf(js('projectSnapshot(latest())'));
  assert.match(text,/Сохранено уточнений: 1/);assert.doesNotMatch(text,/Учебные интервью/);
  js(`S.thread.draft.outcomes='Проверять выводы на данных';S.thread.draft_changes=['outcomes'];
    S.runs.run.concept={student_result:'Старый результат',tasks:[{action:'Старое действие'}]}`);
  js(`S.open.set('brief-outcomes-run',true)`);
  text=js('decisionSummary(latest())').textContent;
  assert.match(text,/Проверять выводы на данных/);assert.match(text,/Правки сохранены/);
  assert.doesNotMatch(text,/Старое действие|Старый результат/);
});

test('unknown and pending decisions do not count as confirmed answers',()=>{
  const js=screen();saveAnswer(js,1,'Пока неизвестно','unknown');saveAnswer(js,2,'Обсудим вместе','answered','pending');
  const text=textOf(js('projectSnapshot(latest())'));
  assert.match(text,/Сохранено уточнений: 0/);assert.match(text,/открытых условий: 1/);assert.match(text,/ждут решения: 1/);
  assert.equal(js('askNowBlock(latest())'),null);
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
  assert.equal(js('questionContext(latest(),unansweredQuestions(latest())[0]).number'),2);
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
  assert.equal(js('$("#composerText").value'),'');assert.equal(js('questionContext(latest(),unansweredQuestions(latest())[0]).number'),2);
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

test('compact progress follows real work without a goal headline',()=>{
  const js=screen(),run=js('latest()'),state=js('journeyState');
  assert.equal(state(run,null).current,1);
  assert.equal(state(run,null).count,'');
  const content={id:'run',exists:true,handoff:{tasks:[{number:1}]},tasks:[{number:1,status:'draft'}],next_step:{}};
  assert.equal(state(run,content).current,1);
  run.status='approved';assert.equal(state(run,content).current,2);
  content.tasks[0].status='approved';assert.equal(state(run,content).current,3);
  content.next_step.bundle_written=true;assert.equal(state(run,content).current,4);
  assert.match(state(run,content).count,/Подготовлено 1 из 1/);
  assert.equal('goal' in state(run,content),false);
});

test('brief shortcut is not a second preview and does not hide current questions',()=>{
  const js=screen();
  js(`$('#projectSnapshot').open=true;renderAskNow(latest())`);
  const question=js('$("#askNow")').children[0];assert.equal(question.tagName,'DIV');
  assert.match(question.textContent,/Откуда берём интервью/);
});

test('free-form reply does not repopulate the composer with an obsolete question while sending',()=>{
  const js=screen();
  js(`autoGrow=()=>{};$('#composerText').value='';S.sending=true;renderAskNow(latest())`);
  assert.equal(js('$("#composerText").value'),'');
  saveAnswer(js,1,'Python знаком, CSV пока нет','answered','pending');
  js('S.sending=false;renderAskNow(latest())');
  assert.equal(js('$("#composerText").value'),'');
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

test('answer area never repeats a saved answer and disappears after the final answer',()=>{
  const js=screen();saveAnswer(js,1,'Учебные интервью');
  const current=js('askNowBlock(latest())');
  assert.match(current.textContent,/Кто проверяет выводы/);
  assert.doesNotMatch(current.textContent,/Уточнение сохранено|Учебные интервью/);
  saveAnswer(js,2,'Другой участник');
  assert.equal(js('askNowBlock(latest())'),null);
  assert.match(js('savedDecisions(latest())').textContent,/Учебные интервью|Другой участник/);
});

test('empty programme fields are optional and never replace project outcomes',()=>{
  const js=screen();
  js(`S.thread.fields.program_outcomes='ОР программы';S.thread.fields.customer_requirements='Требования заказчика';
    S.thread.draft.program_outcomes='';S.thread.draft.customer_requirements='';S.open.set('brief-extra-run',true)`);
  let card=js('decisionSummary(latest())');
  card.byTag('button').find(b=>b.textContent.startsWith('Образовательные результаты')).listeners.click[0]();
  assert.match(js('decisionSummary(latest())').textContent,/Обосновывать выводы/);
  assert.doesNotMatch(card.textContent,/Результаты всей программы|Требования заказчика/);
  js(`S.open.set('brief-empty-run',true)`);card=js('decisionSummary(latest())');
  assert.match(card.textContent,/Результаты всей программы \(не этого проекта\)/);
  js(`S.open.set('brief-empty-run',false);S.thread.draft.program_outcomes='Проектировать решение целиком'`);
  card=js('decisionSummary(latest())');
  assert.match(card.textContent,/Проектировать решение целиком/);
  assert.match(card.textContent,/Обосновывать выводы/);
});

test('fact questions do not claim that a nonexistent choice can be saved',()=>{
  const js=screen();js('S.runs.run.input_card.questions[0].options=[]');
  const control=js('answerControls(latest(),questionsOf(latest())[0])');
  assert.match(control.textContent,/Готовлю варианты ответа/);
  assert.match(control.textContent,/нижнем поле чата/);
  assert.doesNotMatch(control.textContent,/Сохранение варианта|Сохранить ответ/);
});

test('importance stays with its source question after optional context is omitted',()=>{
  const js=screen();js(`S.runs.run.input_attempts=[{questions:[
    {key:'programme',question:'Результаты программы?',blocking:true},
    {key:'source',question:'Откуда берём интервью?',blocking:false}]}];
    S.runs.run.input_card.questions=[{key:'source',question:'Откуда берём интервью?',options:[]}]`);
  assert.equal(js('questionsOf(latest())[0].important'),false);
});

test('legacy optional programme question is not asked again or renumbered',()=>{
  const js=screen();js(`S.runs.run.input_card.questions=[
    {key:'program.outcomes',question:'Результаты всей программы?',depends_on:[],options:[],blocking:false},
    {key:'audience',question:'С чего начнём?',options:['С примера','С практики'],blocking:false}]`);
  assert.deepEqual(Array.from(js('unansweredQuestions(latest())'),q=>q.number),[2]);
  assert.equal(js('questionsOf(latest()).length'),2);
  js(`S.runs.run.input_card.questions[0].blocking=true`);
  assert.deepEqual(Array.from(js('unansweredQuestions(latest())'),q=>q.number),[1,2]);
});

test('new-policy critical questions remain visible after demo mode clears blocking',()=>{
  const js=screen();js(`S.runs.run.prompt_version='1.4';S.runs.run.input_card.questions=[];
    S.runs.run.concept={questions:[{key:'program.outcomes',question:'Нужно обязательное условие программы',
      depends_on:['program_outcomes'],blocking:false,options:[]}]}`);
  assert.equal(js('unansweredQuestions(latest()).length'),1);
  assert.match(js('askNowBlock(latest())').textContent,/обязательное условие/);
});
