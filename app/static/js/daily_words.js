/* The server supplies the daily queue, civil day, and available intervals. */
window.aelmsModules.register(document.currentScript, function (scope) {
  'use strict';
  const root = document.querySelector('[data-word-day]');
  if (!root) return;
  const store = root.wordAccount;
  const dayMs = 86400000;
  const language = document.documentElement.lang || 'en';
  const dateFormat = new Intl.DateTimeFormat(language, {day: 'numeric', month: 'short', timeZone: 'UTC'});
  const numbers = new Intl.NumberFormat(language);
  const find = name => root.querySelector('[data-day-' + name + ']');
  const dialog = root.querySelector('dialog');
  const title = root.querySelector('h2');
  const initialTitle = title.textContent;
  const hint = find('hint');
  const intro = hint.textContent;
  const add = find('add');
  const start = find('start');
  const reveal = find('reveal');
  const options = find('options');
  const ratings = [...options.querySelectorAll('[data-rating]')];
  const paper = root.querySelector('.word-day__paper');
  const error = find('error');
  let active = null;
  let busy = false;
  let currentDay;

  function dateLabel(day, now) {
    return day === now + 1 ? root.dataset.tomorrow : dateFormat.format(day * dayMs);
  }
  function updateSummary(state) {
    const ready = Boolean(state.card);
    currentDay = state.day;
    start.hidden = !ready;
    start.textContent = state.done ? start.dataset.resume : start.dataset.start;
    if (add) add.hidden = !!state.count;
    find('check').hidden = ready || !state.count;
    root.classList.toggle('is-complete', !ready && !!state.count);
    title.textContent = initialTitle;
    if (!state.count) {
      hint.textContent = intro;
    } else if (ready) {
      hint.textContent = root.dataset.count.replace('%(done)s', numbers.format(state.done))
        .replace('%(total)s', numbers.format(state.total));
    } else {
      title.textContent = state.done ? root.dataset.done : root.dataset.wait;
      hint.textContent = root.dataset.return.replace('%(date)s', dateLabel(state.nextDay, state.day));
    }
    root.hidden = !state.count && !add;
  }
  store.subscribe((state, action) => {
    if (!state) {
      if (dialog.open) dialog.close();
      root.hidden = true;
      return;
    }
    const changed = dialog.open && action !== 'rate' && (currentDay !== state.day || !state.count ||
      active?.id !== state.card?.id || active?.revision !== state.card?.revision);
    updateSummary(state);
    if (changed) {
      dialog.close();
      if (state.card) hint.textContent = root.dataset.conflict;
    } else if (dialog.open && active && action !== 'rate') {
      showProgress(state);
    } else if (dialog.open && !active && !state.card) {
      finish();
    }
  });

  function showProgress(state) {
    const step = find('step');
    step.textContent = step.dataset.pattern.replace('%(current)s', numbers.format(state.done + 1))
      .replace('%(total)s', numbers.format(state.total));
    const markers = find('markers');
    markers.replaceChildren();
    for (let i = 0; i < state.total; i++) {
      const mark = document.createElement('span');
      mark.className = i < state.done ? 'is-done' : i === state.done ? 'is-current' : '';
      markers.append(mark);
    }
  }
  function showCard(state) {
    active = state.card;
    find('content').hidden = false;
    find('finish').hidden = true;
    showProgress(state);
    find('term').textContent = active.term;
    find('meaning').textContent = find('example').textContent = '';
    find('prompt').hidden = reveal.hidden = false;
    find('answer').hidden = options.hidden = true;
    error.textContent = '';
    if (!dialog.open) dialog.showModal();
    dialog.scrollTop = paper.scrollTop = 0;
    find('term').focus({preventScroll: true});
  }
  function finish() {
    active = null;
    find('content').hidden = true;
    find('finish').hidden = false;
    find('result').textContent = title.textContent;
    find('next').textContent = hint.textContent;
    find('result').focus();
  }
  scope.listen(start, 'click', async () => {
    if (dialog.open || busy) return;
    start.disabled = true;
    try {
      const synced = await store.refresh();
      if (synced && !scope.signal.aborted && store.state?.card) showCard(store.state);
    } finally { start.disabled = false; }
  });
  function alignAnswer() {
    if (!dialog.open || !active || options.hidden || paper.scrollHeight <= paper.clientHeight) return;
    paper.scrollTop += find('meaning').getBoundingClientRect().top - paper.getBoundingClientRect().top - 12;
  }
  scope.listen(matchMedia('(orientation: landscape)'), 'change', alignAnswer);
  scope.listen(reveal, 'click', () => {
    if (!active || busy || reveal.hidden) return;
    find('meaning').textContent = active.meaning;
    find('example').textContent = active.example;
    find('example').hidden = !active.example;
    for (const button of ratings) {
      button.querySelector('span').textContent = dateLabel(currentDay + store.state.intervals[button.dataset.rating], currentDay);
    }
    reveal.hidden = find('prompt').hidden = true;
    options.hidden = find('answer').hidden = false;
    find('meaning').focus();
    alignAnswer();
  });
  async function rate(choice) {
    if (!active || busy || options.hidden || !dialog.open) return;
    busy = true;
    error.textContent = '';
    dialog.setAttribute('aria-busy', 'true');
    for (const button of ratings) button.disabled = true;
    try {
      const state = await store.change({action: 'rate', id: active.id, revision: active.revision,
        day: currentDay, choice});
      if (scope.signal.aborted || !dialog.open) return;
      if (state.card) showCard(state);
      else finish();
    } catch (err) {
      if (!scope.signal.aborted) error.textContent = err.message === 'changed'
        ? root.dataset.conflict : root.dataset.saveError;
    } finally {
      busy = false;
      dialog.removeAttribute('aria-busy');
      for (const button of ratings) button.disabled = false;
    }
  }
  for (const button of ratings) scope.listen(button, 'click', () => rate(button.dataset.rating));
  scope.listen(find('close'), 'click', () => { if (!busy) dialog.close(); });
  scope.listen(find('dismiss'), 'click', () => dialog.close());
  scope.listen(dialog, 'cancel', e => { if (busy) e.preventDefault(); });
  scope.listen(dialog, 'close', () => {
    if (dialog.open) return;
    active = null;
    for (const name of ['term', 'meaning', 'example']) find(name).textContent = '';
    if (!root.hidden) (start.hidden ? title : start).focus({preventScroll: true});
  });
  title.tabIndex = -1;
});
