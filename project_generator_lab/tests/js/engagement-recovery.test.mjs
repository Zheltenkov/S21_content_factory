import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {test} from 'node:test';
import vm from 'node:vm';

// Exercise the actual initialization and saved-history path without a model or server.
class Node {
  constructor(tag) { this.tag=tag; this.children=[]; this.listeners={}; }
  setAttribute() {}
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children=nodes; }
  addEventListener(name,callback) { this.listeners[name]=callback; }
  set textContent(value) { this.children=[String(value)]; }
  get textContent() { return this.children.map((node)=>typeof node==='string'?node:node.textContent).join(''); }
}

function descend(node) {
  return [node,...node.children.filter((child)=>typeof child!=='string').flatMap(descend)];
}

async function screen(repair) {
  const nodes=new Map(), calls=[];
  const report={id:'report-current',exists:true,state:'complete',model_ready:true,
    profile:{version:'E-1.0',criteria:[{id:'E4',title:'Подготовка',question:''}]},
    summary:{stale:false,progress:6},snapshot:{digest:'snapshot-current',units:[]},
    verdicts:[{criterion:'E4',state:'risk',reason:'Не хватает опоры',suggestion:'Уточнить источник',
      evidence:[{unit:'task:1:steps',quote:'Используйте руководство'}]}]};
  const context=vm.createContext({document:{createElement:(tag)=>new Node(tag),querySelector:(id)=>{
    if(!nodes.has(id)) nodes.set(id,new Node('div')); return nodes.get(id);
  }},location:{search:'?run=11111111-1111-1111-1111-111111111111'},
  window:{addEventListener(){},dispatchEvent(){}},Event:class {},URLSearchParams,encodeURIComponent,
  crypto:{randomUUID:()=> '22222222-2222-2222-2222-222222222222'},
  setTimeout(){},clearTimeout(){},console,
  fetch:async(path,options)=>{
    calls.push({path,options});
    const body=path.endsWith('/repairs')&&options?.method==='POST'?{...repair,id:'next-repair',state:'proposing',clarifications:[]}:
      path.endsWith('/task-contracts')?{tasks:[],note:''}:
      path.endsWith('/apply')?{...repair,state:'checking'}:path.endsWith('/repairs')?[repair]:report;
    return {ok:true,json:async()=>body};
  }});
  vm.runInContext(readFileSync(new URL('../../static/engagement.js',import.meta.url),'utf8'),context);
  await new Promise(setImmediate);
  return {nodes,calls,all:()=>descend(nodes.get('#engagementCards'))};
}

const current={id:'repair',criterion:'E4',report_id:'report-current',snapshot_digest:'snapshot-current',patches:[]};

test('saved interrupted, needs-input and stale proposals allow a new explicit attempt',async()=>{
  for(const saved of [{state:'interrupted'},{state:'needs_input'},
    {state:'proposed',stale:true,preservation:{state:'preserved'}},
    {state:'proposed',report_id:'report-previous',preservation:{state:'preserved'}}]) {
    const page=await screen({...current,...saved});
    const retry=page.all().find((node)=>node.tag==='button'&&node.textContent==='Предложить правку по замечанию');
    assert.ok(retry,JSON.stringify(saved));
    assert.equal(retry.disabled,false);
  }
});

test('unverified preservation requires an explicit human confirmation and sends it to the server',async()=>{
  const page=await screen({...current,state:'proposed',preservation:{state:'unverified',reason:'Нет достаточных оснований'}});
  const button=page.all().find((node)=>node.tag==='button'&&node.textContent==='Применить и перепроверить');
  const checkbox=page.all().find((node)=>node.tag==='input'&&node.type==='checkbox');
  assert.equal(button.disabled,true);
  checkbox.checked=true;
  checkbox.listeners.change();
  assert.equal(button.disabled,false);
  await button.listeners.click();
  const apply=page.calls.find((call)=>call.path.endsWith('/apply'));
  assert.deepEqual(JSON.parse(apply.options.body),{confirm_unverified_contract:true});
});

test('an evidenced contract conflict cannot be applied through the interface',async()=>{
  const page=await screen({...current,state:'proposed',preservation:{state:'conflict',reason:'Практика заменена пересказом'}});
  const apply=page.all().find((node)=>node.tag==='button'&&node.textContent==='Применить и перепроверить');
  assert.equal(apply.disabled,true);
  assert.ok(page.all().find((node)=>node.tag==='button'&&node.textContent==='Предложить правку по замечанию'));
});

test('reply form saves the answer, source and parent link in one explicit proposal',async()=>{
  const page=await screen({...current,state:'needs_input',target_parts:['task:1']});
  for(const [placeholder,value] of [['Ответ на уточнение','Схема выдаётся вместе с данными.'],['Название источника','Схема событий'],
    ['Ссылка или обозначение документа','https://example.org/schema'],['Выдержка из источника (если есть)','Каждое событие имеет время и статус.']]) {
    page.all().find((node)=>node.placeholder===placeholder).value=value;
  }
  const button=page.all().find((node)=>node.tag==='button'&&node.textContent==='Сохранить ответ и подготовить правку');
  assert.equal(button.disabled,false);
  await button.listeners.click();
  const call=page.calls.find((call)=>call.options?.method==='POST');
  const body=JSON.parse(call.options.body);
  assert.equal(body.responds_to,'repair');
  assert.equal(body.snapshot_digest,'snapshot-current');
  assert.equal(body.clarification.sources[0].reference,'https://example.org/schema');
  assert.equal(body.clarification.sources[0].text,'Каждое событие имеет время и статус.');
  assert.deepEqual(body.target_parts,['task:1']);
});

test('empty source does not launch a paid proposal, and stale replies are disabled',async()=>{
  const page=await screen({...current,state:'needs_input'});
  page.all().find((node)=>node.placeholder==='Ответ на уточнение').value='Ответ без источника';
  await page.all().find((node)=>node.tag==='button'&&node.textContent==='Сохранить ответ и подготовить правку').listeners.click();
  assert.equal(page.calls.filter((call)=>call.options?.method==='POST').length,0);
  assert.match(page.nodes.get('#engagementError').textContent,/источника/);
  const stale=await screen({...current,state:'needs_input',stale:true});
  assert.equal(stale.all().find((node)=>node.tag==='button'&&node.textContent==='Сохранить ответ и подготовить правку').disabled,true);
});
