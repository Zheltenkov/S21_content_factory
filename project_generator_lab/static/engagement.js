/* Independent E diagnostics. Every model-provided string is rendered as text. */
'use strict';
const Engagement = (() => {
  const find = (selector) => document.querySelector(selector);
  const runId = new URLSearchParams(location.search).get('run') || '';
  const valid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(runId);
  const url = `api/content/${encodeURIComponent(runId)}/engagement`;
  const labels = {pending:'Ещё не проверено',supported:'Есть основание в проекте',risk:'Есть риск',no_data:'Нужно уточнение',not_applicable:'Неприменимо',unverified:'Вывод не подтверждён',error:'Сбой проверки'};
  let report = null, timer = null, working = false, loaded = false;
  const repairs = new Map();

  function node(tag, text = '', className = '') {
    const result = document.createElement(tag);
    result.textContent = text;
    if (className) result.setAttribute('class',className);
    return result;
  }

  function card(criterion, result, units = []) {
    const value = result || {state:'pending',reason:'Запустите проверку, чтобы получить наблюдения по этому признаку.',evidence:[]};
    const article = node('article','','engagement-card');
    article.append(node('h3',`${criterion.id}. ${criterion.title}`));
    const tone = value.state === 'risk' ? 'warn' : value.state === 'supported' ? 'ok' : '';
    article.append(node('span',labels[value.state] || 'Вывод не подтверждён',`badge ${tone}`));
    article.append(node('p',criterion.question,'muted'),node('p',value.reason || 'Основание ещё не сформировано.'));
    if (value.suggestion) article.append(node('h4','Предлагаемая правка или уточнение'),node('p',value.suggestion));
    const repair = repairs.get(criterion.id);
    if (repair) article.append(repairCard(repair));
    const sameFinding = Boolean(repair && repair.report_id === report?.id && repair.snapshot_digest === report?.snapshot?.digest);
    const usableProposal = sameFinding && !repair.stale && repair.state === 'proposed' && repair.preservation?.state !== 'conflict';
    if (value.state === 'risk' && value.evidence?.length && !usableProposal) {
      const scope = node('select');
      const automatic = node('option','По цитатам'); automatic.value = ''; scope.append(automatic);
      const available = new Set(units.map((unit) => unit.part).filter((part) => part && part !== 'full' && /^(task:|material:)/.test(part)));
      if (units.some((unit) => unit.id === 'file:README.md')) ['summary','frame','theory'].forEach((part) => available.add(part));
      for (const part of available) {
        const label = part.startsWith('task:') ? `Задание ${part.split(':')[1]}` : ({summary:'Название и аннотация',frame:'Введение и инструкция',theory:'Теория (все разделы)'}[part] || part);
        const option = node('option',label); option.value = part; scope.append(option);
      }
      const scopeLabel = node('label','Область правки '); scopeLabel.append(scope); article.append(scopeLabel);
      const button = node('button','Предложить правку по замечанию');
      const processing = [...repairs.values()].some((r) => ['proposing','applying','applied','checking'].includes(r.state));
      button.disabled = Boolean(working || processing || report?.summary?.stale || report?.state !== 'complete');
      button.addEventListener('click',() => proposeRepair(criterion.id,scope.value));
      article.append(button);
    }
    for (const reference of value.evidence || []) {
      const source = units.find((unit) => unit.id === reference.unit);
      const evidence = node('div','','evidence');
      evidence.append(node('span',source?.title || reference.unit,'muted'),node('blockquote',reference.quote));
      if (source) {
        const details = node('details');
        const at = source.text.indexOf(reference.quote);
        const excerpt = at < 0 ? '' : source.text.slice(Math.max(0,at-300),at+reference.quote.length+300);
        details.append(node('summary','Открыть контекст цитаты'),node('pre',excerpt));
        evidence.append(details);
      }
      article.append(evidence);
    }
    return article;
  }

  function repairCard(repair) {
    const box = node('div','','evidence');
    const states = {proposing:'Подготавливается предложение',proposed:'Предложение готово',applying:'Применяется правка',applied:'Правка применена',
      checking:'Повторная проверка E1–E6 и 1–56',needs_input:'Нужно уточнение методолога',complete:'Повторная проверка завершена',partial:'Проверка завершена частично',interrupted:'Работа прервана',error:'Предложение не подготовлено'};
    box.append(node('h4',states[repair.state] || repair.state));
    for (const patch of repair.patches || []) {
      const detail = node('details');
      const text = (value) => Array.isArray(value) ? value.join('\n') : value;
      detail.append(node('summary',patch.label),node('h4','До'),node('pre',text(patch.before)),node('h4','Предложение'),node('pre',text(patch.after)));
      box.append(detail);
    }
    for (const note of repair.notes || []) box.append(node('p',note,'muted'));
    for (const clarification of repair.clarifications || []) {
      const detail = node('details');
      detail.append(node('summary','Ответ методолога и источники'),node('p',clarification.answer));
      for (const source of clarification.sources) detail.append(node('h4',source.title),node('p',source.reference),
        node('pre',source.text || 'Текст не приложен; документ по адресу автоматически не прочитан.'));
      box.append(detail);
    }
    if (repair.state === 'needs_input') {
      const answer = node('textarea'); answer.placeholder = 'Ответ на уточнение'; answer.maxLength = 4000;
      const title = node('input'); title.placeholder = 'Название источника'; title.maxLength = 200;
      const reference = node('input'); reference.placeholder = 'Ссылка или обозначение документа'; reference.maxLength = 2000;
      const excerpt = node('textarea'); excerpt.placeholder = 'Выдержка из источника (если есть)'; excerpt.maxLength = 12000;
      for (const [label, input] of [['Ответ методолога',answer],['Источник',title],['Где находится источник',reference],['Текст источника',excerpt]]) {
        const field = node('label',label); field.append(input); box.append(field);
      }
      box.append(node('p','Ссылка сама по себе не подтверждает чтение документа. Добавьте нужный фрагмент. Уточнение не меняет утверждённые ОР.','muted'));
      const respond = node('button','Сохранить ответ и подготовить правку');
      respond.disabled = Boolean(working || repair.stale || report?.summary?.stale || report?.state !== 'complete'
        || [...repairs.values()].some((r) => ['proposing','applying','applied','checking'].includes(r.state)));
      respond.addEventListener('click',() => {
        if (!answer.value?.trim() || (title.value?.trim() || '').length < 3 || (reference.value?.trim() || '').length < 3) {
          error('Заполните ответ, название источника и ссылку или обозначение документа.'); return;
        }
        return respondToClarification(repair,{answer:answer.value.trim(),sources:[{title:title.value.trim(),reference:reference.value.trim(),text:excerpt.value?.trim() || ''}]});
      });
      box.append(respond);
    }
    if (repair.preservation) {
      const messages = {preserved:'Проверяющая модель не обнаружила изменения утверждённых требований.',conflict:'Предложение противоречит утверждённым требованиям.',unverified:'Сохранение ОР и ограничений не подтверждено.'};
      box.append(node('p',messages[repair.preservation.state]),node('p',repair.preservation.reason));
    }
    if (repair.checked_assessment) box.append(node('p',`После правки · ${labels[repair.checked_assessment.state] || repair.checked_assessment.state}`),node('p',repair.checked_assessment.reason));
    if (repair.core_state) box.append(node('p',`Проверка 1–56 · ${repair.core_state === 'complete' ? 'завершена' : 'завершена частично'}`));
    if (repair.stale) box.append(node('p','Предложение относится к прежнему тексту, входам или правилам. Для новой правки проверьте текущую версию.','notice warning'));
    if (repair.state === 'proposed' || repair.after_digest && ['partial','interrupted','applied'].includes(repair.state)) {
      const button = node('button',repair.after_digest ? 'Продолжить повторную проверку' : 'Применить и перепроверить');
      const uncertain = !repair.after_digest && repair.preservation?.state === 'unverified';
      const conflict = !repair.after_digest && (!repair.preservation || repair.preservation.state === 'conflict');
      let confirmation = null;
      if (uncertain) {
        confirmation = node('input'); confirmation.type = 'checkbox';
        const label = node('label','Я вручную сверил(а) сохранение ОР и ограничений '); label.append(confirmation); box.append(label);
        confirmation.addEventListener('change',() => { button.disabled = working || repair.stale || !confirmation.checked; });
      }
      button.disabled = working || repair.stale || conflict || uncertain;
      button.addEventListener('click',() => repairAction(repair,Boolean(confirmation?.checked)));
      box.append(button);
    }
    return box;
  }

  async function proposeRepair(criterion, target = '') {
    if (working || !report?.id) return;
    working = true;
    try {
      const result = await request(`${url}/repairs`,{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({request_id:crypto.randomUUID(),report_id:report.id,criterion,snapshot_digest:report.snapshot.digest,target_parts:target ? [target] : []})});
      repairs.set(criterion,result);
      error();
    } catch (failure) { error(failure.message); }
    finally { working = false; render(report); schedule(); }
  }

  async function respondToClarification(repair, clarification) {
    if (working || !report?.id) return;
    working = true;
    try {
      const result = await request(`${url}/repairs`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({
        request_id:crypto.randomUUID(),report_id:report.id,criterion:repair.criterion,snapshot_digest:report.snapshot.digest,
        target_parts:repair.target_parts || [],responds_to:repair.id,clarification})});
      repairs.set(repair.criterion,result); error();
    } catch (failure) { error(failure.message); }
    finally { working = false; render(report); schedule(); }
  }

  async function repairAction(repair, confirmed = false) {
    if (working) return;
    working = true;
    try {
      const result = await request(`${url}/repairs/${encodeURIComponent(repair.id)}/apply`,{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({confirm_unverified_contract:confirmed})});
      repairs.set(repair.criterion,result);
      window.dispatchEvent(new Event('project-content-checked'));
      error();
    } catch (failure) { error(failure.message); }
    finally { working = false; await refresh(); }
  }

  function error(text = '') {
    find('#engagementError').textContent = text;
    find('#engagementError').hidden = !text;
  }

  function render(data) {
    report = data;
    const running = data.exists && data.state === 'running';
    find('#engagementStart').disabled = working || running || !data.model_ready;
    find('#engagementStart').textContent = data.exists ? 'Проверить текущую версию E1–E6' : 'Проверить интерес к проекту';
    find('#engagementStop').hidden = !running;
    find('#engagementStop').disabled = working;
    find('#engagementForce').disabled = working || running;
    find('#engagementState').textContent = !data.exists ? 'Ещё не проверено' : running ? (data.phase === 'analysis' ? 'Анализ проекта' : 'Проверка выводов') :
      {complete:'Диагностика завершена',partial:'Проверка завершена частично',interrupted:'Проверка прервана'}[data.state] || 'Ожидание';
    find('#engagementStale').hidden = !data.summary?.stale;
    find('#engagementMeta').textContent = !data.model_ready ? 'Для E1–E6 требуется подключение к модели.' : !data.exists ?
      'Проверка запускается отдельно. Совпадающий готовый отчёт открывается повторно.' :
      `${data.profile.version} · Рассмотрено ${data.summary.progress} из 6 признаков · ${data.phase === 'critique' && running ? 'Критик сверяет выводы с источниками' : 'Наблюдения для обсуждения с методологом'}`;
    find('#engagementCards').replaceChildren(...data.profile.criteria.map((criterion) => card(criterion,
      (data.verdicts || []).find((value) => value.criterion === criterion.id),data.snapshot?.units || [])));
    const notes = [...(data.snapshot?.limitations || []),...(data.notes || []),...(data.history_warnings || [])];
    find('#engagementNotes').replaceChildren(...notes.map((text) => node('li',text)));
    find('#engagementNotes').hidden = !notes.length;
    find('#engagementExports').hidden = !data.exists;
    find('#engagementMd').href = `${url}/export/md`;
    find('#engagementJson').href = `${url}/export/json`;
  }

  async function request(path, options = {}) {
    const response = await fetch(path,{credentials:'same-origin',...options});
    const body = await response.json();
    if (!response.ok) throw new Error(response.status === 401 ? 'Войдите в приложение и откройте проект снова.' : typeof body.detail === 'string' ? body.detail : `Запрос E1–E6 не выполнен (${response.status}).`);
    return body;
  }

  function schedule() {
    clearTimeout(timer);
    if (report?.state === 'running' || [...repairs.values()].some((r) => ['proposing','applied','checking'].includes(r.state))) timer = setTimeout(refresh,2000);
  }

  async function refresh() {
    if (working) return;
    working = true;
    try {
      const data = await request(url);
      loaded = true;
      error();
      report = data;
      try {
        const history = await request(`${url}/repairs`);
        const changed = history.some((repair) => repairs.get(repair.criterion)?.state !== repair.state);
        repairs.clear();
        for (const repair of history) repairs.set(repair.criterion,repair);
        if (changed) window.dispatchEvent(new Event('project-content-checked'));
      } catch (failure) { error(`Не удалось прочитать предложения правок. ${failure.message}`); }
      await showContracts();
    } catch (failure) {
      error(failure.message);
    } finally {
      working = false;
      if (report) render(report);
      schedule();
    }
  }

  async function showContracts() {
    const target = find('#taskContractList');
    if (!target) return;
    try {
      const data = await request(`api/content/${encodeURIComponent(runId)}/task-contracts`);
      const cards = data.tasks.map((task) => {
        const box = node('article','','evidence');
        box.append(node('h3',`Задание ${task.number}. ${task.title}`));
        for (const [label, value] of [['ОР',task.outcomes.join('\n')],['Действие',task.action],['Сдача',task.deliverable],['Проверка пиром',task.peer_check],
          ['Самостоятельное решение',task.independent_choice],['Исходные данные и опоры',task.support],['Входная подготовка',task.prerequisites],
          ['Инструменты',task.tools],['Общие ограничения',task.constraints],['Формат работы',task.format],['Связь с программой',task.program_link],['Плановое время',`${task.hours} ч`]]) {
          box.append(node('h4',label),node('p',value || 'В замысле не уточнено'));
        }
        for (const question of task.questions) box.append(node('p',question,'muted'));
        return box;
      });
      target.replaceChildren(node('p',data.note,'muted'),...cards);
    } catch (failure) { target.replaceChildren(node('p',`Контракты недоступны. ${failure.message}`)); }
  }

  async function change(suffix, body) {
    if (working) return;
    working = true;
    clearTimeout(timer);
    if (report) render(report);
    try {
      report = await request(url+suffix,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
      error();
    } catch (failure) {
      error(failure.message);
    } finally {
      working = false;
      if (report) render(report);
      schedule();
    }
  }

  function init() {
    if (!find('#engagementPanel')) return;
    if (!valid) { error('Откройте E1–E6 из проекта с подготовленным контентом.'); return; }
    find('#engagementStart').addEventListener('click',() => change('',{force:find('#engagementForce').checked}));
    find('#engagementStop').addEventListener('click',() => change('/stop',{}));
    find('#engagementRefresh').addEventListener('click',refresh);
    window.addEventListener('beforeunload',() => clearTimeout(timer));
    refresh();
  }
  init();
  return {card,render,labels,get loaded() { return loaded; }};
})();
