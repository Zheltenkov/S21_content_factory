import assert from 'node:assert/strict';
import {test} from 'node:test';
import {page} from './page.mjs';

function setup() {
  const js = page({dom: true});
  js(`S.thread = {id: 't1', runs: ['r1'], draft_changes: [], draft: {title: 'Проект'}};
      S.runs = {r1: {id: 'r1', status: 'review', input_card: {}, request: {brief: {}}}};
      render = () => {}; remember = () => {}; schedulePoll = () => {};
      refreshRuns = async () => {}; Content.refresh = async () => {}; Content.load = async () => null;`);
  return js;
}

test('milestones count saved planned tasks and do not confuse completed reports with quality approval', () => {
  const js = setup(), run = js('latest()');
  run.status = 'approved';
  const content = {id: 'r1', exists: true, handoff: {tasks: [{number: 3}, {number: 7}]},
    tasks: [{number: 3, status: 'draft'}, {number: 99, status: 'approved'}], next_step: {}};
  const calculate = js('journeyState');
  let state = calculate(run, content);
  assert.equal(state.current, 2);
  assert.match(state.count, /1 из 2/);
  assert.match(state.status, /Первое задание готово/);
  content.tasks[0].status = 'approved';
  content.next_step.bundle_written = true;
  content.review = {};
  content.review_stale = true;
  assert.equal(calculate(run, content, true).current, 4);
  content.review_stale = false;
  state = calculate(run, content, true);
  assert.equal(state.current, -1);
  assert.match(state.status, /Решение.*методолог/);
  assert.doesNotMatch(state.status, /проект прошёл|нет замечаний/i);
  assert.equal(calculate(run, {...content, id: 'other'}).count, '');
});

test('no sample is counted while it is running or after provider failure', () => {
  const js = setup(), run = js('latest()');
  run.status = 'approved';
  const content = {id: 'r1', exists: true, handoff: {tasks: [{number: 1}]}, tasks: [], busy: 'Готовлю первое задание'};
  assert.match(js('journeyState')(run, content).status, /Готовлю первое задание/);
  assert.match(js('journeyState')(run, content).count, /0 из 1/);
  run.status = 'interrupted';
  assert.match(js('journeyState')(run, null).status, /остановлена/);
});

test('approve only is separate from approve and sample', async () => {
  const js = setup(), calls = [];
  js('advance = async (...args) => globalThis.only(...args)');
  js('globalThis').only = (...args) => calls.push(args);
  const node = js('nextStepMessage(latest(), {action: "approve", title: "Замысел готов", text: "", route: ""})');
  const buttons = node.byTag('button');
  assert.ok(buttons.some((b) => b.textContent === 'Согласовать и подготовить первое задание'));
  const only = buttons.find((b) => b.textContent === 'Только согласовать');
  await only.listeners.click[0]();
  assert.deepEqual(calls, [['approve', 'Только согласовать']]);
});

test('a failed approval never starts a task and recovers committed server state', async () => {
  const js = setup(), calls = [];
  js('globalThis').postFake = async (path) => { calls.push(path); throw new Error('lost acknowledgement'); };
  js('globalThis').recover = async () => ({id: 't1', runs: ['r1'], draft_changes: [], draft: {}});
  js('post = globalThis.postFake; api = globalThis.recover;');
  await js('approveAndSample(latest())');
  assert.deepEqual(calls, ['api/threads/t1/advance']);
  assert.equal(js('S.sending'), false);
});

test('approval precedes sample start and late results never replace another project', async () => {
  const js = setup(), calls = [];
  js('globalThis').postFake = async (path) => {
    calls.push(path);
    if (path.includes('/threads/')) return {id: 't1', runs: ['r1'], draft_changes: [], draft: {}};
    js(`S.thread = {id: 't2', runs: ['r2']}; S.runs.r2 = {id: 'r2'}; S.content = {id: 'r2'};`);
    return {id: 'r1', exists: true};
  };
  js('post = globalThis.postFake;');
  await js('approveAndSample(latest())');
  assert.deepEqual(calls, ['api/threads/t1/advance', 'api/content/r1/start-sample']);
  assert.equal(js('S.content.id'), 'r2');
  assert.equal(js('S.thread.id'), 't2');
});

test('early sample is offered only when advertised by the server', () => {
  const js = setup();
  js(`S.content = {id: 'r1', exists: false, sample_available: true, next_step: {action: 'start'}}`);
  assert.match(js('Content.nextStep()').textContent, /Подготовить образец первого задания/);
  assert.match(js('Content.nextStep()').textContent, /Начать с выбора стиля и названия/);
});
