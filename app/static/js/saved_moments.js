/* Student bookmarks belong to this browser and authenticated account. */
window.aelmsModules.register(document.currentScript, function (scope) {
  'use strict';
  const notebook = document.querySelector('[data-saved-notebook]');
  const summary = document.querySelector('[data-notebook-summary]');
  const reader = document.querySelector('[data-moment-reader]');
  const feedbackScope = document.querySelector('[data-moment-feedback-account]');
  const account = notebook?.dataset.savedNotebook || reader?.dataset.momentReader ||
    summary?.dataset.notebookSummary || feedbackScope?.dataset.momentFeedbackAccount;
  if (!account) return;

  const storageKey = 'aelms.student-notebook.v1.' + account;
  const limit = 50;
  const idPattern = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;
  const documentPattern = /^[a-f0-9]{64}$/i;
  function isReaderPath(path) {
    if (typeof path !== 'string') return false;
    const parts = path.split('/');
    if (parts[4] === 'workbook') parts.splice(4, 1);
    return parts.length === 8 && parts[0] === '' && parts[1] === 'student' &&
      parts[2] === 'groups' && parts[4] === 'units' && parts[6] === 'lessons' &&
      [parts[3], parts[5], parts[7]].every(value => idPattern.test(value));
  }
  function isFeedbackPath(path) {
    if (typeof path !== 'string') return false;
    const parts = path.split('/');
    return parts[0] === '' && parts[1] === 'student' && parts[2] === 'groups' &&
      idPattern.test(parts[3]) && idPattern.test(parts[5]) &&
      (parts.length === 6 && parts[4] === 'assignments' ||
        parts.length === 7 && parts[4] === 'speaking' && parts[6] === 'receipt');
  }
  function readMoments() {
    let entries;
    try {
      entries = JSON.parse(localStorage.getItem(storageKey));
    } catch (_) { return []; }
    if (!Array.isArray(entries)) return [];
    return entries.slice(0, limit).filter(entry => {
      if (!entry || !idPattern.test(entry.id) || typeof entry.title !== 'string' ||
          typeof entry.note !== 'string' || (entry.course !== undefined && typeof entry.course !== 'string')) return false;
      if (entry.kind === 'feedback') return isFeedbackPath(entry.path);
      return isReaderPath(entry.path) && documentPattern.test(entry.document) &&
        Number.isSafeInteger(entry.page) && entry.page > 0 && typeof entry.unit === 'string' &&
        (!entry.pin || (typeof entry.pin === 'string' && Number.isFinite(entry.seconds) && entry.seconds >= 0));
    });
  }
  function writeMoments(entries) {
    try {
      localStorage.setItem(storageKey, JSON.stringify(entries));
      return true;
    } catch (_) { return false; }
  }
  function relativeTime(seconds) {
    const whole = Math.floor(seconds);
    return Math.floor(whole / 60) + ':' + String(whole % 60).padStart(2, '0');
  }

  const momentKind = entry => entry.kind === 'feedback' ? 'feedback' : entry.pin ? 'clip' : 'page';
  const workbookLabel = (notebook || document.querySelector('[data-moment-dialog]'))?.dataset.workbookLabel;
  const sourceText = entry => [
    entry.course, entry.path?.split('/')[4] === 'workbook' && workbookLabel,
    entry.unit, entry.pin && relativeTime(entry.seconds)
  ].filter(Boolean).join(' · ');
  const momentHref = entry => entry.path + (entry.kind === 'feedback' ? '#teacher-feedback' : '#moment-' + entry.id);
  const pageTitle = (label, number) => label.replace('%(page)s', number);
  const displayTitle = (entry, label) => momentKind(entry) === 'page' ? pageTitle(label, entry.page) : entry.title;
  const practiceHash = '#practice-';
  const legacyCorrectionHash = '#correction-';
  const practiceHref = (link, id) => link.pathname + practiceHash + id;
  const canPractise = entry => momentKind(entry) !== 'page';
  function linkedExampleId() {
    for (const prefix of [practiceHash, legacyCorrectionHash]) {
      if (location.hash.startsWith(prefix)) return location.hash.slice(prefix.length);
    }
    return null;
  }
  // The feedback POST redirects back to the Student route. Keep the local
  // bookmark in the browser fragment only, never in form fields or telemetry.
  const feedbackForm = document.querySelector('.activity-research-feedback form');
  if (feedbackForm && (notebook || reader)) {
    scope.listen(feedbackForm, 'submit', () => {
      const id = notebook ? linkedExampleId() :
        location.hash.startsWith('#moment-') ? location.hash.slice('#moment-'.length) : null;
      if (!id || !idPattern.test(id)) return;
      const action = new URL(feedbackForm.action);
      action.hash = location.hash;
      feedbackForm.action = action.href;
    });
  }
  function localDay(offset = 0) {
    const day = new Date();
    day.setDate(day.getDate() + offset);
    return [day.getFullYear(), day.getMonth() + 1, day.getDate()]
      .map(value => String(value).padStart(2, '0')).join('-');
  }
  function exampleFor(entry) {
    if (canPractise(entry) && typeof entry.example?.sentence === 'string' && entry.example.sentence.trim()) {
      return entry.example;
    }
    return null;
  }
  function reviewDay(entry) {
    const day = exampleFor(entry)?.reviewOn;
    return typeof day === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(day) ? day : null;
  }
  function dueExamples(entries, today = localDay()) {
    return entries.map(entry => ({entry, day:reviewDay(entry)}))
      .filter(item => item.day && item.day <= today)
      .sort((left, right) => left.day.localeCompare(right.day))
      .map(item => item.entry);
  }
  const countMessage = (element, count) => count === 1 ? element.dataset.one : element.dataset.many.replace('%(count)s', count);
  if (summary) {
    const latest = summary.querySelector('[data-notebook-latest]');
    const review = summary.querySelector('[data-notebook-review]');
    const reviewLabel = review?.querySelector('[data-notebook-review-label]');
    function showLatest() {
      const entries = readMoments();
      const [entry] = entries;
      if (review) {
        const due = dueExamples(entries);
        review.hidden = !due.length;
        if (due.length) {
          review.href = practiceHref(review, due[0].id);
          reviewLabel.textContent = countMessage(reviewLabel, due.length);
        }
      }
      latest.hidden = !entry;
      if (!entry) {
        latest.removeAttribute('href');
        latest.textContent = '';
        return;
      }
      latest.href = momentHref(entry);
      latest.textContent = displayTitle(entry, summary.dataset.pageLabel);
    }
    scope.listen(window, 'storage', event => { if (event.key === storageKey) showLatest(); });
    scope.listen(window, 'pageshow', showLatest);
    scope.listen(document, 'visibilitychange', () => { if (!document.hidden) showLatest(); });
    showLatest();
  }

  if (notebook) {
    const libraryHeading = notebook.querySelector('[data-moment-library-heading]');
    const queue = notebook.querySelector('[data-notebook-queue]');
    const queueList = queue.querySelector('[data-notebook-queue-list]');
    const queueRow = queue.querySelector('[data-notebook-queue-row]');
    const queueCount = queue.querySelector('[data-notebook-queue-count]');
    const queueStart = queue.querySelector('[data-notebook-review-start]');
    const list = notebook.querySelector('[data-moment-list]');
    const rowTemplate = notebook.querySelector('[data-moment-row]');
    const search = notebook.querySelector('[data-moment-search]');
    const tools = notebook.querySelector('[data-moment-tools]');
    const filters = [...notebook.querySelectorAll('[data-moment-filter]')];
    const empty = notebook.querySelector('[data-moment-empty]');
    const noResults = notebook.querySelector('[data-moment-no-results]');
    const status = notebook.querySelector('[data-notebook-status]');
    const undo = notebook.querySelector('[data-moment-undo]');
    const panel = notebook.querySelector('[data-example-panel]');
    const heading = panel.querySelector('#example-title');
    const exampleForm = panel.querySelector('[data-example-form]');
    const exampleInput = panel.querySelector('#example-sentence');
    const exampleTomorrow = panel.querySelector('[data-example-tomorrow]');
    const exampleError = panel.querySelector('[data-example-error]');
    const exampleSaved = panel.querySelector('[data-example-saved]');
    const reviewDone = panel.querySelector('[data-example-review-done]');
    const reviewNext = panel.querySelector('[data-example-review-next]');
    const reviewStatus = panel.querySelector('[data-example-review-status]');
    const conversation = panel.querySelector('[data-moment-conversation]');
    const reply = conversation.querySelector('[data-moment-reply]');
    const choices = conversation.querySelector('[data-moment-choices]');
    const cardsSource = document.querySelector('[data-moment-practice-cards]');
    const cards = cardsSource ? JSON.parse(cardsSource.textContent) : [];
    const normalizePhrase = value => value.toLowerCase().replace(/’/g, "'").replace(/[.!?,]+/g, '').replace(/\s+/g, ' ').trim();
    const exercises = cards.map(card => ({...card, match:normalizePhrase(card.phrase)}));
    let removed = null;
    let exampleId = null;
    let activeExercise = null;
    let kind = 'all';
    function exerciseFor(entry) {
      if (momentKind(entry) !== 'clip' || entry.caption === false) return null;
      const caption = normalizePhrase(entry.title);
      return exercises.find(card => (' ' + caption + ' ').includes(' ' + card.match + ' '));
    }
    function prepareConversation(entry) {
      activeExercise = exerciseFor(entry);
      conversation.hidden = !activeExercise;
      conversation.open = false;
      reply.textContent = '';
      reply.removeAttribute('data-result');
      choices.replaceChildren();
      if (!activeExercise) return;
      conversation.querySelector('[data-moment-situation]').textContent = activeExercise.situation;
      conversation.querySelector('[data-moment-prompt]').textContent = activeExercise.prompt;
      for (const [index, [text]] of activeExercise.choices.entries()) {
        const choice = document.createElement('button');
        choice.type = 'button';
        choice.className = 'btn btn--secondary';
        choice.textContent = text;
        choice.dataset.choice = String(index);
        choice.setAttribute('aria-pressed', 'false');
        choices.append(choice);
      }
    }
    function openExample(entry, fromLink = false) {
      exampleId = entry.id;
      if (linkedExampleId() !== exampleId) {
        history.replaceState(history.state, '', location.pathname + location.search + practiceHash + exampleId);
      }
      const type = momentKind(entry);
      panel.dataset.kind = type;
      status.textContent = '';
      heading.textContent = heading.dataset[type];
      for (const icon of panel.querySelectorAll('[data-example-icon]')) icon.hidden = icon.dataset.exampleIcon !== type;
      panel.querySelector('[data-example-title]').textContent = entry.title;
      panel.querySelector('[data-example-source]').href = momentHref(entry);
      const sourceLabel = panel.querySelector('[data-example-source-label]');
      sourceLabel.textContent = type === 'clip'
        ? sourceLabel.dataset.clip.replace('%(time)s', relativeTime(entry.seconds))
        : sourceLabel.dataset.feedback;
      const note = panel.querySelector('[data-example-note]');
      note.textContent = entry.note;
      note.hidden = !entry.note;
      for (const copy of panel.querySelectorAll('[data-example-label], #example-instructions')) {
        copy.textContent = copy.dataset[type];
      }
      const previous = panel.querySelector('[data-example-previous]');
      const example = exampleFor(entry);
      const scheduledDay = reviewDay(entry);
      const ready = Boolean(scheduledDay && scheduledDay <= localDay());
      previous.open = ready;
      previous.hidden = !example;
      previous.querySelector('p').textContent = example?.sentence || '';
      reviewDone.hidden = !ready;
      reviewNext.hidden = true;
      reviewStatus.textContent = '';
      exampleInput.value = '';
      exampleTomorrow.checked = !example || Boolean(scheduledDay && scheduledDay > localDay());
      exampleForm.hidden = false;
      exampleError.hidden = true;
      exampleSaved.hidden = true;
      prepareConversation(entry);
      panel.hidden = false;
      render();
      if (!fromLink || !feedbackForm) heading.focus();
    }
    function closeExample() {
      const previous = exampleId;
      exampleId = null;
      activeExercise = null;
      panel.hidden = true;
      if (linkedExampleId() !== null) {
        history.replaceState(history.state, '', location.pathname + location.search);
      }
      render();
      const button = list.querySelector(`[data-moment-id="${previous}"] [data-moment-practice]`);
      (button || notebook.querySelector('h2')).focus();
    }
    function openLinkedExample() {
      const id = linkedExampleId();
      if (id === null || exampleId === id) return;
      const entry = readMoments().find(item => item.id === id && canPractise(item));
      if (entry) openExample(entry, true);
      else status.textContent = exampleError.dataset.missing;
    }
    function renderQueue(entries) {
      queue.hidden = !entries.length;
      queueList.replaceChildren();
      if (!entries.length) return;
      queueCount.textContent = countMessage(queueCount, entries.length);
      for (const entry of entries.slice(0, 3)) {
        const row = queueRow.content.firstElementChild.cloneNode(true);
        row.querySelector('[data-queue-open]').dataset.queueOpen = entry.id;
        row.querySelector('[data-queue-title]').textContent = entry.title;
        for (const icon of row.querySelectorAll('[data-queue-icon]')) {
          icon.hidden = icon.dataset.queueIcon !== momentKind(entry);
        }
        queueList.append(row);
      }
    }
    function openDueExample(id) {
      const entries = dueExamples(readMoments());
      const entry = id ? entries.find(item => item.id === id) : entries[0];
      if (entry) openExample(entry);
      else if (exampleId) closeExample();
      else {
        render();
        (queue.hidden ? libraryHeading.querySelector('h2') : queueStart).focus();
      }
    }
    function render() {
      const query = search.value.trim().toLocaleLowerCase();
      const entries = readMoments();
      const visible = entries.filter(entry => {
        return (kind === 'all' || kind === momentKind(entry)) &&
          [displayTitle(entry, notebook.dataset.pageLabel), entry.course || '', entry.unit || '', entry.note, exampleFor(entry)?.sentence || '']
            .some(text => text.toLocaleLowerCase().includes(query));
      });
      const panelOpen = Boolean(exampleId);
      libraryHeading.hidden = panelOpen;
      queue.hidden = true;
      tools.hidden = panelOpen || !entries.length;
      empty.hidden = panelOpen || Boolean(entries.length);
      noResults.hidden = panelOpen || !entries.length || Boolean(visible.length);
      undo.hidden = panelOpen || !removed;
      list.hidden = panelOpen;
      if (panelOpen) return;
      list.replaceChildren();
      const rows = document.createDocumentFragment();
      const today = localDay();
      const due = dueExamples(entries, today);
      const dueIds = new Set(due.map(entry => entry.id));
      renderQueue(due);
      for (const entry of visible) {
        const row = rowTemplate.content.firstElementChild.cloneNode(true);
        row.dataset.momentId = entry.id;
        const link = row.querySelector('[data-moment-link]');
        const source = row.querySelector('[data-moment-source]');
        const note = row.querySelector('[data-moment-note]');
        const open = row.querySelector('[data-moment-open]');
        const type = momentKind(entry);
        for (const icon of row.querySelectorAll('[data-note-kind]')) icon.hidden = icon.dataset.noteKind !== type;
        for (const label of row.querySelectorAll('[data-open-kind]')) label.hidden = label.dataset.openKind !== type;
        link.href = open.href = momentHref(entry);
        link.textContent = displayTitle(entry, notebook.dataset.pageLabel);
        source.textContent = sourceText(entry);
        note.textContent = entry.note;
        note.hidden = !entry.note;
        row.querySelector('[data-moment-practice]').hidden = !canPractise(entry);
        const ready = dueIds.has(entry.id);
        row.querySelector('[data-example-due]').hidden = !ready;
        const label = row.querySelector('[data-practice-label]');
        label.textContent = label.dataset[ready ? 'review' : type] || '';
        row.querySelector('[data-moment-note-input]').value = entry.note;
        rows.append(row);
      }
      list.append(rows);
    }
    scope.listen(queueStart, 'click', () => openDueExample());
    scope.listen(queueList, 'click', event => {
      const row = event.target.closest('[data-queue-open]');
      if (row) openDueExample(row.dataset.queueOpen);
    });
    scope.listen(panel.querySelector('[data-example-back]'), 'click', closeExample);
    scope.listen(reviewNext, 'click', () => openDueExample());
    scope.listen(reviewDone, 'click', () => {
      const entries = readMoments();
      const entry = entries.find(item => item.id === exampleId);
      const day = entry && reviewDay(entry);
      if (!day || day > localDay()) {
        reviewDone.hidden = true;
        reviewStatus.textContent = entry ? reviewStatus.dataset.reviewed : exampleError.dataset.missing;
      } else {
        const reviewed = {...entry, example:{...entry.example, reviewOn:null}};
        if (!writeMoments(entries.map(item => item === entry ? reviewed : item))) {
          reviewStatus.textContent = notebook.dataset.failed;
          return;
        }
        reviewDone.hidden = true;
        reviewStatus.textContent = reviewStatus.dataset.reviewed;
      }
      reviewNext.hidden = !dueExamples(entries).some(item => item.id !== exampleId);
      reviewStatus.focus();
    });
    scope.listen(exampleForm, 'submit', event => {
      event.preventDefault();
      const sentence = exampleInput.value.trim().slice(0, 200);
      const entries = readMoments();
      const entry = entries.find(item => item.id === exampleId && canPractise(item));
      const example = {sentence, reviewOn: exampleTomorrow.checked ? localDay(1) : null};
      let error;
      if (!sentence) error = exampleError.dataset.empty;
      else if (!entry) error = exampleError.dataset.missing;
      else if (!writeMoments(entries.map(item => item === entry ? {...item, example} : item))) error = notebook.dataset.failed;
      if (error) {
        exampleError.textContent = error;
        exampleError.hidden = false;
        if (!sentence) exampleInput.focus();
        return;
      }
      exampleSaved.querySelector('[data-example-saved-sentence]').textContent = sentence;
      exampleSaved.querySelector('[data-example-scheduled]').hidden = !example.reviewOn;
      reviewDone.hidden = true;
      reviewNext.hidden = !dueExamples(entries).some(item => item.id !== exampleId);
      reviewStatus.textContent = '';
      exampleForm.hidden = true;
      exampleSaved.hidden = false;
      exampleSaved.focus();
    });
    scope.listen(choices, 'click', event => {
      const choice = event.target.closest('[data-choice]');
      if (!choice || !activeExercise) return;
      const index = Number(choice.dataset.choice);
      for (const button of choices.children) {
        button.setAttribute('aria-pressed', String(button === choice));
      }
      reply.textContent = activeExercise.choices[index][1];
      reply.dataset.result = index === activeExercise.answer ? 'fits' : 'retry';
    });
    scope.listen(search, 'input', render);
    for (const button of filters) {
      scope.listen(button, 'click', () => {
        kind = button.dataset.momentFilter;
        for (const item of filters) item.setAttribute('aria-pressed', String(item === button));
        render();
      });
    }
    scope.listen(list, 'submit', event => {
      const form = event.target.closest('[data-moment-note-form]');
      if (!form) return;
      event.preventDefault();
      const row = form.closest('[data-moment-id]');
      const note = form.querySelector('[data-moment-note-input]').value.trim().slice(0, 200);
      const entries = readMoments();
      const entry = entries.find(item => item.id === row.dataset.momentId);
      if (!entry || !writeMoments(entries.map(item => item === entry ? {...item, note} : item))) {
        status.textContent = notebook.dataset.failed;
        return;
      }
      status.textContent = '';
      render();
      (list.querySelector(`[data-moment-id="${entry.id}"] [data-moment-link]`) || search).focus();
    });
    scope.listen(list, 'click', event => {
      const practiceButton = event.target.closest('[data-moment-practice]');
      if (practiceButton) {
        const id = practiceButton.closest('[data-moment-id]').dataset.momentId;
        const entry = readMoments().find(item => item.id === id && canPractise(item));
        if (entry) openExample(entry);
        return;
      }
      const button = event.target.closest('[data-moment-remove]');
      if (!button) return;
      const row = button.closest('[data-moment-id]');
      const entries = readMoments();
      const entry = entries.find(item => item.id === row.dataset.momentId);
      if (!entry || !writeMoments(entries.filter(item => item !== entry))) {
        status.textContent = notebook.dataset.failed;
        return;
      }
      removed = entry;
      status.textContent = notebook.dataset.removed;
      render();
      undo.focus();
    });
    scope.listen(undo, 'click', () => {
      if (!removed) return;
      const entries = readMoments();
      if (entries.length >= limit) {
        status.textContent = notebook.dataset.limit;
        return;
      }
      if (!writeMoments([removed, ...entries])) {
        status.textContent = notebook.dataset.failed;
        return;
      }
      const restoredId = removed.id;
      removed = null;
      status.textContent = '';
      render();
      (list.querySelector(`[data-moment-id="${restoredId}"] [data-moment-link]`) || search).focus();
    });
    scope.listen(window, 'storage', event => { if (event.key === storageKey) render(); });
    scope.listen(window, 'pageshow', () => { render(); openLinkedExample(); });
    scope.listen(window, 'hashchange', openLinkedExample);
    render();
    notebook.hidden = false;
    openLinkedExample();
  }

  const dialogue = document.querySelector('[data-moment-dialog]');
  if (typeof dialogue?.showModal !== 'function') return;
  const title = dialogue.querySelector('#moment-dialog-title');
  const description = dialogue.querySelector('#moment-dialog-description');
  const reference = dialogue.querySelector('[data-moment-reference]');
  const confirmForm = dialogue.querySelector('[data-moment-confirm]');
  const confirmButton = dialogue.querySelector('[data-moment-confirm-button]');
  const finished = dialogue.querySelector('[data-moment-finished]');
  const notebookLink = finished.querySelector('[data-moment-open-notebook]');
  const startPractice = finished.querySelector('[data-moment-start-practice]');
  const startLabel = startPractice.querySelector('[data-start-practice-label]');
  const error = dialogue.querySelector('[data-moment-error]');
  const noteInput = dialogue.querySelector('#moment-private-note');
  let pending = null;
  let opener = null;

  function showUnavailable(button, message) {
    opener = button;
    renderDialog('unavailable', null, message);
  }
  function savedCopy(values, entries) {
    if (values.kind === 'feedback') return entries.find(entry => entry.kind === 'feedback' && entry.path === values.path);
    const unitPath = path => path.slice(0, path.lastIndexOf('/lessons/'));
    return entries.find(entry => entry.kind !== 'feedback' && unitPath(entry.path) === unitPath(values.path) &&
      entry.document === values.document && entry.page === values.page && entry.pin === values.pin && entry.seconds === values.seconds);
  }
  function renderDialog(mode, item, message) {
    const confirmation = mode === 'confirm';
    const success = mode === 'saved' || mode === 'duplicate';
    const type = item && momentKind(item);
    dialogue.dataset.state = mode;
    title.textContent = title.dataset[(confirmation ? type : mode) + 'Title'];
    description.textContent = message || description.dataset[(confirmation ? type : 'done') + 'Description'];
    dialogue.querySelector('[data-moment-symbol="bookmark"]').hidden = success;
    dialogue.querySelector('[data-moment-symbol="success"]').hidden = !success;
    reference.hidden = !item;
    if (item) {
      for (const icon of reference.querySelectorAll('[data-moment-reference-icon]')) {
        icon.hidden = icon.dataset.momentReferenceIcon !== type;
      }
      reference.querySelector('[data-moment-reference-title]').textContent = item.title;
      reference.querySelector('[data-moment-reference-source]').textContent = sourceText(item);
    }
    confirmForm.hidden = !confirmation;
    finished.hidden = confirmation;
    const showPractice = Boolean(success && item.id && canPractise(item));
    notebookLink.hidden = showPractice;
    startPractice.hidden = !showPractice;
    if (showPractice) {
      startPractice.href = practiceHref(startPractice, item.id);
      startLabel.textContent = startLabel.dataset[type];
    }
    error.hidden = true;
    error.textContent = '';
    if (confirmation) {
      confirmButton.textContent = confirmButton.dataset[type + 'Label'];
      noteInput.placeholder = type === 'feedback' ? noteInput.dataset.feedbackPlaceholder : noteInput.dataset.bookPlaceholder;
    }
    if (!dialogue.open) dialogue.showModal();
    title.focus({preventScroll:true});
  }
  function askToSave(values, button) {
    opener = button;
    pending = values;
    noteInput.value = '';
    const existing = savedCopy(values, readMoments());
    renderDialog(existing ? 'duplicate' : 'confirm', existing || values);
  }
  scope.listen(confirmForm, 'submit', event => {
    event.preventDefault();
    if (!pending || dialogue.dataset.state !== 'confirm') return;
    const entries = readMoments();
    const values = pending;
    const existing = savedCopy(values, entries);
    if (existing) {
      renderDialog('duplicate', existing);
      return;
    }
    if (entries.length >= limit || typeof crypto.randomUUID !== 'function') {
      error.textContent = entries.length >= limit ? error.dataset.limit : error.dataset.failed;
      error.hidden = false;
      return;
    }
    const entry = {id:crypto.randomUUID(), note:noteInput.value.trim().slice(0, 200), ...values};
    if (!writeMoments([entry, ...entries])) {
      error.textContent = error.dataset.failed;
      error.hidden = false;
      return;
    }
    pending = null;
    renderDialog('saved', entry);
  });
  for (const button of dialogue.querySelectorAll('[data-moment-close]')) {
    scope.listen(button, 'click', () => dialogue.close());
  }
  scope.listen(dialogue, 'close', () => {
    pending = null;
    opener?.focus({preventScroll:true});
    opener = null;
  });
  if (feedbackScope) {
    function revealButton() {
      const button = document.querySelector('[data-moment-save-feedback]');
      if (button) button.hidden = false;
    }
    revealButton();
    scope.listen(document, 'aelms:communication-updated', revealButton);
    scope.listen(document, 'click', event => {
      const button = event.target.closest('[data-moment-save-feedback]');
      if (!button || !isFeedbackPath(button.dataset.feedbackPath)) return;
      askToSave({kind:'feedback', path:button.dataset.feedbackPath, title:button.dataset.feedbackTitle,
        course:button.dataset.feedbackCourse}, button);
    });
  }

  if (!reader || !isReaderPath(reader.dataset.momentPath)) return;
  const {momentPath:path, momentDocument:pdf, momentCourse:course, momentUnit:unit} = reader.dataset;
  const scroller = reader.querySelector('.sf-scroll');
  const pageButton = reader.querySelector('[data-moment-save-page]');
  const source = {path, document:pdf, course, unit};
  function currentPage() {
    const viewport = scroller.getBoundingClientRect();
    const line = viewport.top + viewport.height / 3;
    let visible = null;
    for (const page of scroller.querySelectorAll('[data-pdf-viewer] > [data-book-page]')) {
      const bounds = page.getBoundingClientRect();
      if (bounds.top <= line && bounds.bottom > line) return page;
      if (!visible && bounds.bottom > viewport.top && bounds.top < viewport.bottom) visible = page;
    }
    return visible;
  }
  if (pageButton) {
    pageButton.hidden = false;
    scope.listen(pageButton, 'click', () => {
      const page = currentPage();
      if (!page) {
        showUnavailable(pageButton, description.dataset.noPage);
        return;
      }
      const number = Number(page.dataset.bookPage);
      askToSave({...source, page:number, title:pageTitle(reader.dataset.momentPageLabel, number)}, pageButton);
    });
  }
  for (const dialog of reader.querySelectorAll('[data-media-player]')) {
    const button = dialog.querySelector('[data-moment-save-media]');
    if (!button) continue;
    button.hidden = false;
    scope.listen(button, 'click', () => {
      const pin = document.getElementById(dialog.dataset.activePin);
      const page = pin?.closest('[data-book-page]');
      const medium = dialog.querySelector('audio:not([hidden]),video:not([hidden])');
      if (!page || !reader.contains(page) || !medium || medium.readyState < 1) {
        showUnavailable(button, description.dataset.noMedia);
        return;
      }
      const visibleCaption = dialog.querySelector('[data-media-caption]:not([hidden])');
      const caption = visibleCaption?.textContent.trim();
      const title = (caption || pin.dataset.mediaTitle || button.textContent.trim())
        .replace(/\s+/g, ' ').slice(0, 220);
      const seconds = Math.floor(medium.currentTime);
      medium.pause();
      askToSave({...source, page:Number(page.dataset.bookPage), pin:pin.id, seconds, title, caption:Boolean(caption)}, button);
    });
  }

  const openSavedMoment = () => {
    if (!location.hash.startsWith('#moment-')) return;
    const id = location.hash.slice('#moment-'.length);
    const entry = readMoments().find(item => item.id === id && item.path === path && item.document === pdf);
    const page = entry && scroller.querySelector(`[data-pdf-viewer] > [data-book-page="${entry.page}"]`);
    if (!page) {
      showUnavailable(pageButton, description.dataset.missing);
      return;
    }
    page.scrollIntoView({block:'start', behavior:'instant'});
    if (!entry.pin) return;
    const pin = document.getElementById(entry.pin);
    if (pin?.matches('[data-play-pin]') && page.contains(pin)) {
      pin.dispatchEvent(new CustomEvent('aelms:open-saved-media', {bubbles:true, detail:entry.seconds}));
    } else {
      showUnavailable(pageButton, description.dataset.missing);
    }
  };
  scope.listen(window, 'hashchange', openSavedMoment);
  scope.requestAnimationFrame(openSavedMoment);
});
