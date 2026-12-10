// The E profile exposes qualitative evidence and proposed edits, never grades or gates.
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {test} from 'node:test';
import vm from 'node:vm';

class Element {
  constructor() { this.children=[]; this.attributes={}; }
  setAttribute(key,value) { this.attributes[key]=value; }
  addEventListener() {}
  append(...values) { this.children.push(...values); }
  replaceChildren(...values) { this.children=values; }
  set textContent(value) { this.children=[String(value)]; }
  get textContent() { return this.children.map((v)=>typeof v==='string'?v:v.textContent).join(''); }
  set innerHTML(value) { throw new Error(`Unsafe HTML rendering: ${value}`); }
}
function browser() {
  const nodes=new Map();
  const context=vm.createContext({document:{createElement:()=>new Element(),querySelector:(id)=>{
    if(!nodes.has(id)) nodes.set(id,new Element()); return nodes.get(id);
  }},location:{search:''},window:{addEventListener(){}},URLSearchParams,encodeURIComponent,console});
  vm.runInContext(readFileSync(new URL('../../static/engagement.js',import.meta.url),'utf8'),context);
  return (expression)=>vm.runInContext(expression,context);
}

test('risk card presents one observation, source context and a concrete edit without a grade',()=>{
  const js=browser();
  const card=js(`Engagement.card({id:'E3',title:'Самостоятельное решение',question:'Есть ли выбор?'},
    {state:'risk',mark:-1,score:0,reason:'Рецепт заранее задаёт ответ',suggestion:'Попросить сравнить два решения',
    evidence:[{unit:'task:1:steps',quote:'Повторите последовательность'}]},
    [{id:'task:1:steps',title:'Задание 1',text:'Начало. Повторите последовательность. Конец.'}])`);
  assert.match(card.textContent,/Есть риск.*Рецепт заранее задаёт ответ.*Попросить сравнить два решения/s);
  assert.match(card.textContent,/Открыть контекст цитаты.*Начало.*Конец/s);
  assert.doesNotMatch(card.textContent,/балл|блокиров|−1|-1|0%/i);
});

test('missing evidence and unsupported status remain visibly distinct from project defects',()=>{
  const js=browser();
  for(const [state,title] of [['no_data','Нужно уточнение'],['unverified','Вывод не подтверждён'],['error','Сбой проверки'],['not_applicable','Неприменимо']]) {
    const card=js(`Engagement.card({id:'E1',title:'Аудитория',question:''},{state:'${state}',reason:'Наблюдение',evidence:[]})`);
    assert.match(card.textContent,new RegExp(title));
    assert.doesNotMatch(card.textContent,/Есть риск|Есть основание/);
  }
});

test('source and model HTML are literal text without executable markup',()=>{
  const js=browser();
  const card=js(`Engagement.card({id:'E2',title:'<img src=x onerror=alert(1)>',question:''},
    {state:'risk',reason:'<script>alert(2)</script>',suggestion:'<svg onload=alert(3)>',
    evidence:[{unit:'file:README.md',quote:'<iframe src=x>'}]})`);
  assert.match(card.textContent,/<script>alert\(2\)<\/script>/);
  assert.match(card.textContent,/<iframe src=x>/);
});

test('six standalone cards stay actionable for complete and stale reports without any core dashboard writes',()=>{
  const js=browser();
  js(`Engagement.render({exists:true,state:'complete',phase:'done',model_ready:true,calls:2,
    summary:{stale:true,progress:6},profile:{version:'E-1.0',criteria:Array.from({length:6},(_,i)=>({id:'E'+(i+1),title:'Признак',question:''}))},
    verdicts:[],snapshot:{units:[],limitations:[]}})`);
  assert.equal(js("document.querySelector('#engagementCards').children.length"),6);
  assert.equal(js("document.querySelector('#engagementStale').hidden"),false);
  assert.equal(js("document.querySelector('#engagementStart').disabled"),false);
  assert.equal(js("document.querySelector('#engagementStop').hidden"),true);
  assert.equal(js("document.querySelector('#engagementExports').hidden"),false);
});

test('running and disconnected states do not present a failed educational result',()=>{
  const js=browser();
  js(`Engagement.render({exists:true,state:'running',phase:'critique',model_ready:true,calls:1,
    summary:{stale:false,progress:0},profile:{version:'E-1.0',criteria:[]},snapshot:{}})`);
  assert.equal(js("document.querySelector('#engagementStart').disabled"),true);
  assert.equal(js("document.querySelector('#engagementStop').hidden"),false);
  assert.match(js("document.querySelector('#engagementState').textContent"),/Проверка выводов/);
  js("Engagement.render({exists:false,model_ready:false,profile:{criteria:[]}})");
  assert.match(js("document.querySelector('#engagementMeta').textContent"),/подключение к модели/);
  assert.equal(js("document.querySelector('#engagementExports').hidden"),true);
});
