import assert from 'node:assert/strict';
import {test} from 'node:test';
import {page} from './page.mjs';

const turn = () => new Promise((resolve) => setImmediate(resolve));
const report = {exists: true, id: 'report', state: 'complete', use_model: true, model_ready: true,
  snapshot: {digest: 'sha', approved_files: ['materials/guide.md']}, summary: {stale: false,
    recommendation: 'targeted_revision', assessed: 26, applicable: 40, unverified: 14,
    findings: [{id: 'cause', title: 'Стартовые файлы', criteria: [15, 16], reason: 'В описи нет файла',
      suggestion: '<script>alert(1)</script>'}]}};
function setup(result) {
  const js = page();
  js(`S.thread = {id:'thread',runs:[]}; S.content = {id:'r1',exists:true,messages:[],next_step:{project_review:true}};
    const calls = []; let reply = ${JSON.stringify(result)};
    api = async url => {calls.push(['GET',url]); return reply};
    post = async (url,body) => {calls.push(['POST',url,body]); return {id:'r1',marker:'proposal'}};
    render = () => {};`);
  return js;
}
function click(node, label) {
  const b = node.byTag('button').find((x) => x.textContent === label);
  assert.ok(b, label);
  return b.listeners.click[0]();
}

test('complete project fetches status once and proposes only the selected group for the same snapshot', async () => {
  const js = setup(report);
  const panel = js('ProjectReview.panel()');
  js('ProjectReview.panel()');
  await turn();
  assert.equal(js('calls.length'), 1);
  assert.equal(js('calls[0][1]'), 'api/content/r1/evaluation/chat');
  assert.match(panel.textContent, /26 из 40/);
  assert.match(panel.textContent, /15, 16/);
  assert.equal(panel.byTag('script').length, 0);
  assert.equal(js('ProjectReview.complete()'), true);
  await click(panel, 'Предложить правку');
  assert.deepEqual(JSON.parse(js('JSON.stringify(calls[1])')), ['POST', 'api/content/r1/evaluation/proposal',
    {report_id: 'report', snapshot_digest: 'sha', finding_id: 'cause'}]);
  assert.equal(js('S.content.marker'), 'proposal');
  assert.equal(js('calls.length'), 2);  // No apply or advance request.
});

test('stale and interrupted reports can resume with the approved-file contract but cannot propose an edit', async () => {
  for (const variant of [{...report, state: 'interrupted'}, {...report, summary: {...report.summary, stale: true}}]) {
    const js = setup(variant);
    const panel = js('ProjectReview.panel()');
    await turn();
    assert.equal(js('ProjectReview.complete()'), false);
    assert.ok(!panel.byTag('button').some((b) => b.textContent === 'Предложить правку'));
    await click(panel, variant.state === 'interrupted' ? 'Продолжить проверку с моделью' : 'Проверить проект с моделью');
    assert.deepEqual(JSON.parse(js('JSON.stringify(calls[1])')), ['POST', 'api/content/r1/evaluation',
      {use_model: true, approved_files: ['materials/guide.md']}]);
  }
});

test('a proposal is unavailable while a patch awaits a decision and double clicks request one proposal', async () => {
  const js = setup(report);
  js("S.content.messages = [{status:'pending'}]");
  const panel = js('ProjectReview.panel()');
  await turn();
  assert.ok(!panel.byTag('button').some((b) => b.textContent === 'Предложить правку'));
  js("S.content = {...S.content,messages:[]};");
  const refreshed = js('ProjectReview.panel()');
  await turn();
  js('let finish; post = (url, body) => { calls.push(["POST",url,body]); return new Promise(resolve => {finish = resolve}) }');
  const b = refreshed.byTag('button').find((el) => el.textContent === 'Предложить правку');
  const first = b.listeners.click[0]();
  await b.listeners.click[0]();
  assert.equal(js('calls.filter(c=>c[0]==="POST").length'), 1);
  js('S.content = {id:"other"}; finish({id:"r1"})');
  await first;
  assert.equal(js('S.content.id'), 'other');
});

test('failed status read offers a retry and never initiates a paid operation', async () => {
  const js = setup(report);
  js('api = async () => {throw Error("HTTP 503")}');
  const panel = js('ProjectReview.panel()');
  await turn();
  assert.match(panel.textContent, /HTTP 503/);
  assert.deepEqual(panel.byTag('button').map((b) => b.textContent), ['Обновить статус']);
  js('api = async () => reply;');
  await click(panel, 'Обновить статус');
  assert.match(panel.textContent, /Нужна адресная доработка/);
  js('S.content.next_step.project_review = false;');
  assert.equal(js('ProjectReview.panel()'), null);
});

test('the current decision is displayed by report, snapshot and cause; another report can make a fresh proposal', async () => {
  const js = setup(report);
  js(`S.content.messages = [{role: 'assistant', status: null, text: 'Какой файл получают участники?',
    evaluation_finding:{report_id:'report', snapshot_digest:'sha', finding_id:'cause'}}]`);
  const panel = js('ProjectReview.panel()');
  await turn();
  assert.match(panel.textContent, /Какой файл получают участники/);
  assert.ok(!panel.byTag('button').some((b) => b.textContent === 'Предложить правку'));
  js('reply = {...reply, id:"later"};');
  await click(panel, 'Обновить статус');
  assert.ok(panel.byTag('button').some((b) => b.textContent === 'Предложить правку'));
});

test('a cross-tab proposal conflict reloads the content messages and reassesses eligibility', async () => {
  const js = setup(report);
  const panel = js('ProjectReview.panel()');
  await turn();
  js(`post = async () => {throw Error("Уже есть предложение")};
    api = async url => {calls.push(['GET',url]); return url.endsWith('/chat') ? reply :
     {...S.content, messages:[{role:'assistant',status:'pending'}]}};`);
  await click(panel, 'Предложить правку');
  assert.match(panel.textContent, /Уже есть предложение/);
  await click(panel, 'Обновить проект');
  const updated = js('ProjectReview.panel()');
  await turn();
  assert.equal(js('S.content.messages[0].status'), 'pending');
  assert.deepEqual(JSON.parse(js('JSON.stringify(calls.slice(-2).map(c=>c[1]))')),
    ['api/content/r1','api/content/r1/evaluation/chat']);
  assert.ok(!updated.byTag('button').some((b) => b.textContent === 'Предложить правку'));
});

test('a completed review prioritizes repair even when the authorship route still asks to accept the text', async () => {
  const js = setup(report);
  js(`S.content.content_version = '0.14'; S.content.handoff = {};
    S.content.next_step = {project_review:true, action:'approve_support', button:'Принять текст',
    title:'Текст подготовлен', text:'Проверьте текст', bundle_written:true, bundle_revision:'sha'}`);
  const view = js('Content.nextStep()');
  await turn();
  const alternative = view.byTag('details').find((d) => d.byTag('button').some((b) => b.textContent === 'Принять текст'));
  assert.ok(alternative);
  assert.equal(alternative.open, false);
  assert.ok(alternative.byTag('button').some((b) => b.textContent === 'Согласовать комплект целиком'));
  const panel = view.byTag('section').find((s) => s.getAttribute('id') === 'project-review');
  const list = panel.byTag('details').find((d) => d.textContent.includes('Замечания и предложения'));
  await click(panel, 'Разобрать замечания');
  assert.equal(list.open, true);
  assert.equal(js('calls.length'), 1);
  js("reply = {...reply,summary:{...reply.summary,findings:[],recommendation:'ready_recommended'}}");
  await click(panel, 'Обновить статус');
  assert.equal(alternative.open, true);
  assert.equal(alternative.byTag('summary')[0].hidden, true);
  assert.ok(!panel.byTag('button').some((b) => b.textContent === 'Разобрать замечания'));
  js("reply = {...reply,state:'partial'}");
  await click(panel, 'Обновить статус');
  assert.equal(alternative.open, false);
  assert.ok(panel.byTag('button').some((b) => b.textContent === 'Продолжить проверку с моделью'));
  js("api = async () => {throw Error('HTTP 503')}");
  await click(panel, 'Обновить статус');
  assert.equal(alternative.open, false);
  assert.ok(panel.byTag('button').find((b) => b.textContent === 'Обновить статус').classList.contains('primary'));
});

test('opening a dashboard link with different run and thread ids can only focus its current run', async () => {
  const js = setup(report);
  js(`S.thread.runs=['old','r1']; S.runs.r1 = {id:'r1'}; let notices=[]; renderHeader = () => {};
    notifyConv = (msg) => notices.push(msg);
    const host = ProjectReview.panel(); let scrolled = 0;
    host.focus = () => {}; host.scrollIntoView = () => {scrolled += 1};`);
  await turn();
  js("ProjectReview.openFromReport('old')");
  assert.equal(js('scrolled'), 0);
  assert.match(js('notices.join("")'), /другой версии/);
  js("ProjectReview.openFromReport('r1')");
  assert.equal(js('scrolled'), 1);
  assert.equal(js('calls.length'), 1);
  assert.equal(js("host.byTag('details')[0].getAttribute('open')"), '');
});

test('individual verdicts and expert opinions are readable in chat and expert notes have no repair action', async () => {
  const summary = {...report.summary, reviewed: 1, review_total: 16,
    counts: {assessed: 26, unverified: 10, no_data: 3, error: 1},
    criteria: [{criterion: 15, title: 'Материалы', state: 'assessed', mark: 0},
      {criterion: 22, title: 'Среда', state: 'no_data', mark: null, reason: 'Укажите конфигурацию среды.'}],
    expert_notes: [{criterion: 41, title: 'Подача', state: 'assessed', reason: 'Есть повод прочесть следующую главу', suggestion: ''}]};
  const js = setup({...report,summary});
  const panel = js('ProjectReview.panel()');
  await turn();
  const [base, expert] = panel.byTag('details').slice(-2);
  assert.match(base.textContent, /15. МатериалыВыполнено частично/);
  assert.match(base.textContent, /22. СредаНет данных/);
  assert.match(base.textContent, /Укажите конфигурацию среды/);
  assert.match(panel.textContent, /Без оценки — 14.*недостаточно подтверждений — 10, нет исходных данных — 3, сбой проверки — 1/);
  assert.match(expert.textContent, /рассмотрено 1 из 16/);
  assert.match(expert.textContent, /41. ПодачаРассмотреноЕсть повод/);
  assert.equal(expert.byTag('button').length, 0);
});
