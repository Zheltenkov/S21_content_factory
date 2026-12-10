// Expert cards must remain unscored even if an older response contains numeric marks.
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {test} from 'node:test';
import vm from 'node:vm';

class Element {
  constructor() { this.children = []; this.attributes = {}; }
  setAttribute(key, value) { this.attributes[key] = value; }
  addEventListener() {}
  append(...values) { this.children.push(...values); }
  replaceChildren(...values) { this.children = values; }
  set textContent(value) { this.children = [String(value)]; }
  get textContent() { return this.children.map((v) => typeof v === 'string' ? v : v.textContent).join(''); }
}
function evaluator() {
  const nodes = new Map();
  const context = vm.createContext({document:{createElement:() => new Element(),querySelector:(id) => { if (!nodes.has(id)) nodes.set(id,new Element()); return nodes.get(id); }},
    location:{search:''},window:{addEventListener() {}},URLSearchParams,encodeURIComponent,console});
  vm.runInContext(readFileSync(new URL('../../static/evaluation.js',import.meta.url),'utf8'),context);
  return (expression) => vm.runInContext(expression,context);
}

test('expert badge ignores old numeric grades and does not present pass or failure',() => {
  const js = evaluator();
  for (const mark of [-1,0,1,null]) {
    const node = js(`badge({criterion:41,state:'assessed',mark:${mark},confirmed_blocker:true})`);
    assert.equal(node.textContent,'Экспертное наблюдение');
    assert.equal(node.attributes.class,'badge');
  }
  assert.match(js("badge({criterion:3,state:'assessed',mark:-1})").textContent,/-1/);
});

test('expert rubric uses qualitative guidance without numeric scale or critical badge',() => {
  const js = evaluator();
  js("data={verdicts:[{criterion:41,state:'assessed',mark:-1,confirmed_blocker:true,evidence:[],reason:'Уточнить разнообразие данных'}],snapshot:{units:[]}}");
  const card = js("criterionCard({number:41,title:'Данные и примеры',section:'Качество',fulfilled:'Ориентир',partial:'Уточнение',failed:'Проблема',requires_confirmation:''})");
  assert.match(card.textContent,/Уточнить разнообразие данных/);
  assert.match(card.textContent,/Ориентиры для обсуждения/);
  assert.doesNotMatch(card.textContent,/Критическое замечание|\+1:|−1:|0:/);
});

test('one finding presents all affected criteria as links without repeating a penalty',() => {
  const js=evaluator();
  const card=js("findingCard({title:'Одна отсутствующая зависимость',level:'critical',reason:'Одна причина',criteria:[9,12,16,31,32,34],suggestion:'Исправить ссылку',evidence:[]})");
  assert.equal((card.textContent.match(/Критический дефект/g)||[]).length,1);
  assert.match(card.textContent,/Связанные критерии/);
  assert.doesNotMatch(card.textContent,/\d+%|штраф:|баллов/);
});

test('a refuted suggestion is not shown as a project edit for an ungraded requirement', () => {
  const js = evaluator();
  js("data={verdicts:[{criterion:26,state:'unverified',reason:'При сверке расхождение не подтвердилось.',suggestion:'Удалите допустимый ответ.',method:'model',evidence:[]}],snapshot:{units:[]}}");
  const card = js("criterionCard({number:26,title:'Согласованность',section:'Проверка',fulfilled:'Да',partial:'Частично',failed:'Нет'})");
  assert.match(card.textContent, /расхождение не подтвердилось/);
  assert.doesNotMatch(card.textContent, /Удалите допустимый ответ|Что изменить/);
});

test('unconfirmed remarks remain visible for review and cannot look like accepted defects',() => {
  const js=evaluator();
  js("renderFindings({findings:[],incomplete:true,review_queue:[{criterion:28,reason:'Цитату надо проверить'}]})");
  assert.match(js("$('#findings').textContent"),/не подтверждение готовности/);
  assert.match(js("$('#reviewQueue').textContent"),/Цитата не подтверждена/);
});

test('a cause card retains each criterion observation under one shared cause',()=>{
  const js=evaluator();
  const card=js(`findingCard({title:'Общая причина',level:'defect',basis:'shared_cause',reason:'Нет обещанной схемы',criteria:[12,34],
    observations:[{criterion:12,reason:'Опора не выдана',suggestion:'Выдать схему'},{criterion:34,reason:'Инструкция ссылается на опору',suggestion:'Указать место выдачи'}]})`);
  assert.match(card.textContent,/Одна причина.*Критерий 12.*Опора не выдана.*Критерий 34.*место выдачи/s);
});

test('citation audit makes old and corrected references visible without rendering model HTML',()=>{
  const js=evaluator();
  js(`data={batch_audits:[{citation_changes:[{location:'outcome:1:result:0',before:{unit:'wrong',quote:'<script>old</script>'},
    after:{unit:'task:1:expected',quote:'Дословный результат задания'}}]}]}; renderEvidenceAudit()`);
  assert.match(js("$('#evidenceAudit').textContent"),/Исправленные ссылки на цитаты: 1.*Было: wrong.*<script>old<\/script>.*Стало: task:1:expected/s);
});

test('unknown conditions request clarification rather than a content change',()=>{
  const js=evaluator();
  js("data={verdicts:[{criterion:22,state:'no_data',mark:null,reason:'Среда неизвестна',suggestion:'Укажите правила среды',evidence:[]}]}");
  const card=js("criterionCard({number:22,title:'Среда',section:'Совместимость',fulfilled:'Да',partial:'Частично',failed:'Нет'})");
  assert.match(card.textContent,/Что уточнить для проверки.*Укажите правила среды/);
  assert.doesNotMatch(card.textContent,/Что изменить/);
});

test('citation explanation is shown as plain text alongside the two source versions',()=>{
  const js=evaluator();
  js(`data={batch_audits:[{citation_changes:[{location:'outcome:2:peer:0',before:{unit:'old',quote:'old'},
    after:{unit:'task:2:check',quote:'new'},explanation:'<em>Проверяется обоснование решения</em>'}]}]}; renderEvidenceAudit()`);
  assert.match(js("$('#evidenceAudit').textContent"),/Связь с требованием: <em>Проверяется обоснование решения<\/em>/);
});

test('ambiguous cause binding is visible without silently merging findings or changing recommendation',()=>{
  const js=evaluator();
  js(`data={snapshot:{units:[{id:'task:1:steps',title:'Задание 1: действие',text:'Собери цепочку и сохрани результат.'}]}};
    var reportSummary={findings:[],incomplete:true,finding_count:3,recommendation:'targeted_revision',review_queue:[],
      cause_identity_gaps:[{criteria:[6,12,34],reason:'Нужна привязка к конкретной исходной опоре.',
        anchor:{unit:'task:1:steps',quote:'Собери цепочку и сохрани результат.'}}]};
    var originalSummary=JSON.stringify(reportSummary); renderFindings(reportSummary);`);
  const queue=js("$('#reviewQueue')");
  assert.match(queue.textContent,/Требуется уточнить общую причину/);
  assert.match(queue.textContent,/Критерий 6.*Критерий 12.*Критерий 34/);
  assert.match(queue.textContent,/Нужна привязка к конкретной исходной опоре/);
  assert.match(queue.textContent,/Задание 1: действие.*Собери цепочку и сохрани результат/);
  assert.match(queue.textContent,/Не установлено, дубли это или разные причины/);
  assert.match(queue.textContent,/не объединены автоматически; число групп и рекомендация не изменены/);
  assert.equal(js('JSON.stringify(reportSummary)'),js('originalSummary'));
});

test('cause metadata uses literal text for malicious model labels, reason and source quote',()=>{
  const js=evaluator();
  js(`data={snapshot:{units:[{id:'task:1:steps',title:'<img src=x onerror=alert(1)>',text:'<script>source</script>'}]}};
    renderFindings({findings:[],incomplete:true,cause_identity_gaps:[{criteria:[6,12],
      reason:'<img src=x onerror=alert(2)>',anchor:{unit:'task:1:steps',quote:'<script>source</script>'}}]});`);
  const queue=js("$('#reviewQueue')");
  assert.match(queue.textContent,/<img src=x onerror=alert\(2\)>/);
  assert.match(queue.textContent,/<script>source<\/script>/);
  function noHTML(node) {
    if (typeof node !== 'object' || node == null) return;
    assert.equal('innerHTML' in node,false);
    for (const child of node.children || []) noHTML(child);
  }
  noHTML(queue);
});

test('legacy summaries and report switches clear optional cause metadata without leaving a stale warning',()=>{
  const js=evaluator();
  js("data={snapshot:{units:[]}}; renderFindings({findings:[],cause_identity_gaps:[{criteria:[6,12],reason:'Старый вопрос'}]})");
  assert.match(js("$('#reviewQueue').textContent"),/Старый вопрос/);
  js("renderFindings({findings:[],incomplete:true,review_queue:[]})");
  assert.equal(js("$('#reviewQueue').textContent"),'');
  assert.doesNotMatch(js("$('#reviewQueue').textContent"),/Требуется уточнить общую причину/);
});
