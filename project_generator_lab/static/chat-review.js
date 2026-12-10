/* Project-wide review in the content chat. A GET reads the saved report. Only an
   explicit button press may start a model call or request a proposed edit. */
'use strict';

const ProjectReview = (() => {
  const recommendations = {insufficient: 'Недостаточно подтверждённых данных', rework: 'Требуется доработка',
    targeted_revision: 'Нужна адресная доработка', preliminary: 'Предварительная оценка',
    ready_recommended: 'Рекомендовано к рассмотрению', stale: 'Заключение относится к прежней версии'};
  let current = null;

  function visible(entry) {
    return current === entry && S.content === entry.draft && S.thread?.id === entry.thread;
  }
  function complete() {
    const data = current && visible(current) && current.data;
    return Boolean(data?.state === 'complete' && data.use_model && !data.summary?.stale);
  }
  function button(title, click, disabled = false, primary = false) {
    return h('button', {type: 'button', class: 'button small' + (primary ? ' primary' : ''), text: title, disabled, onClick: click});
  }
  function findingCard(entry, finding, enabled) {
    // The proposal endpoint reuses a decision for this exact finding and snapshot.
    // Surface the existing decision instead of presenting a button that does nothing.
    const decision = entry.draft.messages?.find((m) => {
      const ref = m.evaluation_finding;
      return m.role === 'assistant' && ref?.report_id === entry.data.id &&
        ref.snapshot_digest === entry.data.snapshot.digest && ref.finding_id === finding.id;
    });
    const status = {pending: 'Предложение ожидает вашего решения в чате.', applied: 'Правка применена.',
      rejected: 'Предложение отклонено.'};
    return h('div', {class: 'card-row finding'},
      h('span', {class: 'hint', text: `Критерии ${finding.criteria.join(', ')}`}),
      h('strong', {text: finding.title}), h('p', {text: finding.reason}),
      finding.suggestion && h('p', {text: 'Предложение: ' + finding.suggestion}),
      decision ? h('p', {class: 'hint', text: status[decision.status] || decision.text || 'Ответ по замечанию сохранён в чате.'})
        : enabled && button('Предложить правку', () => propose(entry, finding), Boolean(entry.operation)));
  }
  function verdictLabel(item, expert) {
    if (item.state === 'assessed') return expert ? 'Рассмотрено' :
      ({1: 'Выполнено', 0: 'Выполнено частично', '-1': 'Выявлено несоответствие'}[item.mark] || 'Оценка отсутствует');
    return {pending: 'Ожидает проверки', not_applicable: 'Неприменимо', no_data: 'Нет данных',
      unverified: 'Недостаточно подтверждений', error: 'Ошибка проверки'}[item.state] || 'Статус неизвестен';
  }
  function criteriaList(title, items, expert) {
    return h('details', {class: 'goals'}, h('summary', {text: title}), items.map((item) =>
      h('div', {class: 'card-row'}, h('strong', {text: `${item.criterion}. ${item.title}`}),
        h('span', {class: 'hint', text: verdictLabel(item, expert)}),
        item.reason && h('p', {text: item.reason}),
        expert && item.suggestion && h('p', {text: 'Предложение: ' + item.suggestion}))));
  }
  function paint(entry) {
    const data = entry.data;
    const summary = data?.summary;
    const running = data?.state === 'running';
    const hasFindings = Boolean(data?.state === 'complete' && !summary?.stale && summary?.findings?.length);
    // Let a pending, outdated or actionable assessment take precedence over accepting the whole draft.
    entry.onPriority?.(Boolean(!data || entry.error || running || ['partial', 'interrupted'].includes(data.state) || summary?.stale || hasFindings));
    const actions = [];
    const body = [];
    if (entry.operation) body.push(h('p', {role: 'status', text: entry.operation}));
    if (entry.error) body.push(h('p', {role: 'alert', text: entry.error}));
    if (!data && !entry.error) body.push(h('p', {role: 'status', text: 'Загружаю сохранённую проверку…'}));
    if (data) {
      if (running) body.push(h('p', {role: 'status', text: `Проверка выполняется · ${data.progress} из ${data.total} критериев.`}));
      else if (!data.exists) body.push(h('p', {text: 'Проверка этого проекта ещё не запускалась.'}));
      else {
        const status = {partial: 'Проверка завершилась частично.', interrupted: 'Проверка прервана.'}[data.state];
        if (status) body.push(h('p', {text: status}));
        if (summary?.stale) body.push(h('p', {class: 'hint', text: 'Отчёт относится к прежней версии проекта или правил. Проверьте текущую версию.'}));
        if (!data.use_model) body.push(h('p', {class: 'hint', text: 'Выполнена проверка кодом. Содержательная оценка моделью ещё не проводилась.'}));
      }
      if (summary && !running) {
        body.push(h('strong', {text: recommendations[summary.recommendation] || 'Заключение проверки'}),
          h('p', {text: `Оценены ${summary.assessed} из ${summary.applicable} применимых основных критериев. Без оценки — ${summary.unverified}.`}));
        if (summary.unverified && summary.counts) {
          const statuses = {unverified: 'недостаточно подтверждений', no_data: 'нет исходных данных',
            error: 'сбой проверки', pending: 'ожидают проверки'};
          const breakdown = Object.entries(statuses).filter(([state]) => summary.counts[state])
            .map(([state, label]) => `${label} — ${summary.counts[state]}`).join(', ');
          body.push(h('p', {class: 'hint', text: `Почему нет оценки: ${breakdown}. Основание указано в строке критерия. Эти пункты влияют на полноту проверки.`}));
        }
        const findings = summary.findings || [];
        if (findings.length) {
          const pending = entry.draft.messages?.some((m) => m.status === 'pending');
          const enabled = data.state === 'complete' && !summary.stale && data.model_ready && !entry.error && !pending;
          const list = h('details', {class: 'goals', open: entry.expanded, onToggle: (e) => { entry.expanded = e.target.open; }},
            h('summary', {text: `Замечания и предложения · ${findings.length}`}),
            findings.map((f) => findingCard(entry, f, enabled)));
          if (hasFindings) {
            const guide = pending ? 'В чате уже есть предложение правки. Сначала примените или отклоните его.'
              : data.model_ready ? 'Выберите замечание и запросите правку. В чате появится предложение: его можно проверить, применить или отклонить. После изменения текста повторите проверку 1–56.'
              : 'Замечания можно прочитать. Для подготовки предложений по исправлению требуется подключение модели.';
            body.push(h('p', {text: guide}));
            actions.push(button('Разобрать замечания', () => {
              list.open = true; entry.expanded = true;
              list.firstElementChild?.focus();
              list.scrollIntoView?.({block: 'start'});
            }, false, true));
          }
          body.push(list);
        }
        if (summary.criteria?.length) body.push(criteriaList('Результаты по критериям 1–40', summary.criteria, false));
        if (summary.expert_notes?.length) body.push(criteriaList(
          `Экспертные замечания · 41–56 · рассмотрено ${summary.reviewed} из ${summary.review_total}`, summary.expert_notes, true));
      }
      if (!running && (!data.exists || data.state !== 'complete' || summary?.stale || (!data.use_model && data.model_ready))) {
        const label = data.state === 'partial' || data.state === 'interrupted' ? 'Продолжить проверку' : 'Проверить проект';
        actions.push(button(`${label} ${data.model_ready ? 'с моделью' : 'кодом'}`, () => start(entry), Boolean(entry.operation || entry.error), true));
      }
    }
    if (entry.recoverDraft) actions.push(button('Обновить проект', () => reloadDraft(entry), Boolean(entry.operation), true));
    else if ((entry.error || data) && !running) actions.push(button('Обновить статус', () => read(entry), entry.loading || Boolean(entry.operation), Boolean(entry.error)));
    const params = new URLSearchParams({run: entry.draft.id});
    if (entry.thread) params.set('thread', entry.thread);
    actions.push(h('a', {class: 'chip-action ghost', href: 'evaluation?' + params.toString(), target: '_blank', rel: 'noopener', text: 'Подробный отчёт'}));
    entry.host.replaceChildren(h('div', {class: 'card-head'}, h('strong', {text: 'Проверка проекта по 56 критериям'})),
      h('div', {class: 'card-row'}, h('p', {class: 'hint', text: 'Критерии 1–40 определяют рекомендацию. По критериям 41–56 методолог получает экспертные замечания.'}), body),
      h('div', {class: 'card-foot'}, actions));
  }
  async function reloadDraft(entry) {
    if (!visible(entry) || entry.operation) return;
    entry.operation = 'Загружаю изменения проекта…';
    paint(entry);
    try {
      const draft = await api(`api/content/${encodeURIComponent(entry.draft.id)}`);
      if (visible(entry)) { S.content = draft; render(); }
    } catch (e) {
      entry.error = e.message;
    } finally {
      entry.operation = '';
      if (visible(entry)) paint(entry);
    }
  }
  async function read(entry) {
    if (!visible(entry) || entry.loading || entry.operation) return;
    entry.loading = true;
    clearTimeout(entry.timer);
    try {
      const data = await api(entry.url + '/chat');
      if (!visible(entry)) return;
      entry.data = data;
      entry.error = '';
      if (data.state === 'running') entry.timer = setTimeout(() => read(entry), 3500);
    } catch (e) {
      if (visible(entry)) {
        entry.data = null;
        entry.error = 'Не удалось получить статус проверки. ' + e.message;
      }
    } finally {
      entry.loading = false;
      if (visible(entry)) {
        paint(entry);
        const run = latest();
        if (run) renderHeader(run);
      }
    }
  }
  async function start(entry) {
    if (!visible(entry) || !entry.data || entry.loading || entry.operation || entry.data.state === 'running') return;
    entry.operation = 'Запускаю проверку проекта…';
    paint(entry);
    try {
      await post(entry.url, {use_model: entry.data.model_ready, approved_files: entry.data.snapshot?.approved_files ?? null});
    } catch (e) {
      entry.error = e.message;
    } finally {
      entry.operation = '';
      if (visible(entry)) {
        if (entry.error) paint(entry);
        else await read(entry);
      }
    }
  }
  async function propose(entry, finding) {
    if (!visible(entry) || entry.operation || entry.loading || entry.error || entry.data.state !== 'complete' || entry.data.summary.stale) return;
    entry.operation = 'Готовлю предложение. Решение о применении останется за вами.';
    paint(entry);
    try {
      const draft = await post(entry.url + '/proposal', {report_id: entry.data.id,
        snapshot_digest: entry.data.snapshot.digest, finding_id: finding.id});
      if (visible(entry)) { S.content = draft; render(true); }
    } catch (e) {
      entry.error = e.message;
      // Another tab may have opened a proposal or edited the draft. Refresh both
      // messages and assessment before offering another paid request.
      entry.recoverDraft = true;
    } finally {
      entry.operation = '';
      if (visible(entry)) paint(entry);
    }
  }
  function panel(onPriority) {
    if (!S.content?.next_step?.project_review) return null;
    if (!current || !visible(current)) {
      if (current) clearTimeout(current.timer);
      current = {draft: S.content, thread: S.thread?.id, url: `api/content/${encodeURIComponent(S.content.id)}/evaluation`,
        host: h('section', {class: 'card', id: 'project-review', tabindex: '-1', 'aria-label': 'Проверка проекта по 56 критериям'}), data: null,
        operation: '', error: '', loading: false, expanded: false, timer: null};
      read(current);
    }
    current.onPriority = onPriority;
    paint(current);
    return current.host;
  }
  function openFromReport(runId) {
    if (!runId) return;
    if (latest()?.id !== runId) {
      notifyConv('Ссылка ведёт к отчёту другой версии. В чате открыта текущая версия проекта. Её замечания и правки относятся только к ней.');
      return;
    }
    if (!current || !visible(current)) {
      notifyConv('Разбор замечаний в чате доступен, когда собран черновик проекта. Отчёт можно открыть по ссылке «Проверка по 56 критериям».');
      return;
    }
    current.expanded = true;
    paint(current);
    current.host.focus();
    current.host.scrollIntoView({block: 'start'});
  }
  // The detailed dashboard opens in another tab. Re-read its saved result when the methodologist returns.
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible' && current && visible(current) && !current.recoverDraft) read(current);
  });
  return {panel, complete, openFromReport};
})();
