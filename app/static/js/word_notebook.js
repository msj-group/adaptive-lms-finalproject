/* Account vocabulary. Search and free practice remain local to the current page. */
window.aelmsModules.register(document.currentScript, function (scope) {
  'use strict';
  const root = document.querySelector('[data-word-notebook]');
  if (!root) return;

  const find = name => root.querySelector(`[data-${name}]`);
  const store = document.querySelector('[data-word-day]').wordAccount;
  const pageSize = 8;
  const numbers = new Intl.NumberFormat(document.documentElement.lang || 'en');
  const list = find('words-list');
  const rowTemplate = find('word-row');
  const search = find('words-search');
  const clear = find('words-clear');
  const previousPage = find('words-prev');
  const nextPage = find('words-next');
  const add = find('words-add');
  const startReview = find('words-review');
  const status = find('words-status');
  const editor = find('word-editor');
  const form = find('word-form');
  const save = find('word-save');
  const remove = find('word-remove');
  const confirmation = find('word-confirm');
  const error = find('word-error');
  const fieldError = find('field-error');
  const fields = Array.from(form.querySelectorAll('[data-word-input]'));
  const review = find('word-review');
  const reviewBody = review.querySelector('.word-notebook__card');
  const reveal = find('word-reveal');
  const next = find('word-next');
  let cards = [];
  let matches = [];
  let page = 0;
  let original = null;
  let editTrigger = add;
  let busy = false;
  let restoreAfterEdit = null;
  let reviewCards = [];
  let reviewIndex = 0;

  const clean = value => value.replace(/[\u200b\u200e\u200f\u2060\ufeff]/g, '').trim();
  const normalize = value => clean(value).normalize('NFC').toLowerCase()
    .replace(/[‘’]/g, "'").replace(/\s+/g, ' ');
  // Searching without Arabic vowel marks should also find a vocalised meaning.
  const searchable = value => normalize(value).replace(/[\u0640\u064b-\u0652\u0670]/g, '');

  function renderPage() {
    page = Math.max(0, Math.min(page, Math.ceil(matches.length / pageSize) - 1));
    const first = page * pageSize;
    const last = Math.min(first + pageSize, matches.length);
    const count = find('words-count');
    count.hidden = find('words-pager').hidden = matches.length <= pageSize;
    if (!count.hidden) {
      count.textContent = last === first + 1 ? cardPosition(last, matches.length) : count.dataset.range
        .replace('%(first)s', numbers.format(first + 1))
        .replace('%(last)s', numbers.format(last))
        .replace('%(count)s', numbers.format(matches.length));
    }
    previousPage.disabled = !page;
    nextPage.disabled = last >= matches.length;
    const fragment = document.createDocumentFragment();
    for (const card of matches.slice(first, last)) {
      const row = rowTemplate.content.cloneNode(true);
      const term = row.querySelector('[data-word-term]');
      term.textContent = card.term;
      term.id = 'notebook-word-' + fragment.childElementCount;
      row.querySelector('[data-word-meaning]').textContent = card.meaning;
      const example = row.querySelector('[data-word-example]');
      example.textContent = card.example;
      example.closest('p').hidden = !card.example;
      const edit = row.querySelector('[data-word-edit]');
      edit.dataset.wordEdit = card.id;
      edit.setAttribute('aria-describedby', term.id);
      fragment.append(row);
    }
    list.replaceChildren(fragment);
  }

  function render() {
    if (!cards.length) search.value = '';
    const query = searchable(search.value);
    matches = query ? cards.filter(card => [card.term, card.meaning, card.example]
      .some(value => searchable(value).includes(query))) : cards;
    const label = find('review-label');
    label.textContent = query ? label.dataset.filtered : label.dataset.all;
    clear.hidden = !search.value;
    startReview.hidden = !cards.length;
    startReview.disabled = !matches.length;
    find('words-search-box').hidden = !cards.length;
    find('words-empty').hidden = Boolean(cards.length) || add.disabled;
    find('words-no-results').hidden = !cards.length || Boolean(matches.length);
    renderPage();
  }

  function refresh(state) {
    // The previous confirmation no longer describes a change from another device.
    status.textContent = '';
    if (!state) {
      if (editor.open) editor.close();
      if (review.open) review.close();
      original = null;
      cards = [];
      add.disabled = true;
      root.hidden = true;
    } else {
      root.hidden = false;
      add.disabled = false;
      cards = state.cards;
    }
    render();
    if (review.open && reviewCards.some(card => {
      const latest = cards.find(item => item.id === card.id);
      return !latest || hasChanged(card, latest);
    })) {
      review.close();
      if (!add.disabled) status.textContent = root.dataset.reviewChanged;
    }
  }

  const hasChanged = (a, b) => fields.some(field => a[field.name] !== b[field.name]);
  const isDirty = () => fields.some(field => field.value !== (original?.[field.name] || ''));
  function clearError() {
    error.textContent = '';
    fieldError.textContent = '';
    for (const field of fields) {
      field.removeAttribute('aria-invalid');
      field.removeAttribute('aria-describedby');
    }
  }

  function invalid(field, message) {
    field.setAttribute('aria-invalid', 'true');
    field.setAttribute('aria-describedby', fieldError.id);
    field.closest('label').after(fieldError);
    fieldError.textContent = message;
    field.focus();
  }

  function showEditor(card, opener) {
    original = card || null;
    editTrigger = opener;
    restoreAfterEdit = null;
    const title = find('word-editor-title');
    title.textContent = card ? title.dataset.edit : title.dataset.add;
    form.hidden = false;
    confirmation.hidden = true;
    remove.hidden = !card;
    clearError();
    save.textContent = card ? save.dataset.edit : save.dataset.new;
    for (const field of fields) field.value = card?.[field.name] || '';
    editor.showModal();
    if (matchMedia('(pointer:fine)').matches) fields[0].focus();
  }

  function setBusy(value) {
    busy = value;
    editor.setAttribute('aria-busy', String(value));
    for (const button of editor.querySelectorAll('button')) button.disabled = value;
    for (const field of fields) field.readOnly = value;
    save.textContent = value ? save.dataset.busy : original ? save.dataset.edit : save.dataset.new;
  }

  async function changeCard(values) {
    if (busy) return;
    clearError();
    setBusy(true);
    const request = {action: original ? (values ? 'edit' : 'remove') : 'add'};
    if (original) {
      request.id = original.id;
      request.revision = original.revision;
    }
    if (values) request.values = values;
    const index = matches.findIndex(card => card.id === original?.id);
    const neighbor = (matches[index + 1] || matches[index - 1])?.id;
    try {
      const result = await store.change(request, values ? form : null);
      if (scope.signal.aborted || !editor.open) return;
      restoreAfterEdit = values ? result.changed : neighbor;
    } catch (problem) {
      if (scope.signal.aborted || !editor.open) return;
      if (problem.message === 'duplicate') invalid(fields[0], root.dataset.duplicate);
      else if (['full', 'changed'].includes(problem.message)) error.textContent = root.dataset[problem.message];
      else error.textContent = root.dataset.saveError;
      return;
    } finally { setBusy(false); }
    if (values && !original) {
      search.value = '';
      page = 0;
    }
    render();
    editor.close();
    status.textContent = values ? root.dataset.saved : root.dataset.removed;
  }

  scope.listen(add, 'click', () => showEditor(null, add));
  function applySearch() {
    page = 0;
    status.textContent = '';
    render();
  }
  scope.listen(search, 'input', applySearch);
  scope.listen(clear, 'click', () => {
    search.value = '';
    applySearch();
    search.focus();
  });
  function movePage(delta) {
    page += delta;
    status.textContent = '';
    renderPage();
    list.querySelector('[data-word-edit]')?.focus();
  }
  scope.listen(previousPage, 'click', () => movePage(-1));
  scope.listen(nextPage, 'click', () => movePage(1));
  scope.listen(list, 'click', event => {
    const button = event.target.closest('[data-word-edit]');
    if (!button) return;
    const card = cards.find(item => item.id === button.dataset.wordEdit);
    if (card) showEditor(card, button);
  });
  scope.listen(form, 'submit', event => {
    event.preventDefault();
    clearError();
    const values = Object.fromEntries(fields.map(field => [field.name, clean(field.value)]));
    const missing = fields.find(field => field.required && !values[field.name]);
    if (missing) return invalid(missing, missing.dataset.required);
    changeCard(values);
  });
  scope.listen(form, 'input', clearError);
  scope.listen(remove, 'click', () => {
    find('word-delete-term').textContent = original.term;
    form.hidden = true;
    confirmation.hidden = false;
    error.textContent = '';
    find('word-keep').focus();
  });
  function cancelRemoval() {
    confirmation.hidden = true;
    form.hidden = false;
    error.textContent = '';
    remove.focus();
  }
  scope.listen(find('word-keep'), 'click', cancelRemoval);
  scope.listen(find('word-delete'), 'click', () => changeCard(null));
  async function closeEditor() {
    if (busy) return;
    if (!confirmation.hidden) return cancelRemoval();
    if (isDirty()) {
      const discard = window.aelmsConfirm
        ? await window.aelmsConfirm(root.dataset.discard, root.dataset.discardLabel, root.dataset.continue)
        : window.confirm(root.dataset.discard);
      if (!discard) return;
    }
    editor.close();
  }
  scope.listen(editor, 'cancel', event => {
    event.preventDefault();
    closeEditor();
  });
  scope.listen(window, 'beforeunload', event => {
    if (editor.open && (busy || isDirty())) {
      event.preventDefault();
      event.returnValue = '';
    }
  });
  scope.listen(editor, 'close', () => {
    if (editor.open) return;
    for (const field of fields) field.value = '';
    const updated = Array.from(list.querySelectorAll('[data-word-edit]'))
      .find(button => button.dataset.wordEdit === restoreAfterEdit);
    (updated || (editTrigger.isConnected ? editTrigger : add)).focus();
  });
  scope.listen(editor.querySelector('[data-word-close]'), 'click', closeEditor);
  scope.listen(review.querySelector('[data-word-close]'), 'click', () => review.close());

  function cardPosition(position, total) {
    return find('word-progress').dataset.label.replace('%(current)s', numbers.format(position))
      .replace('%(total)s', numbers.format(total));
  }

  function showReviewCard() {
    const card = reviewCards[reviewIndex];
    find('word-progress').textContent = cardPosition(reviewIndex + 1, reviewCards.length);
    find('review-progress').max = reviewCards.length;
    find('review-progress').value = reviewIndex;
    find('review-term').textContent = card.term;
    find('review-meaning').textContent = '';
    find('review-example').textContent = '';
    find('review-answer').hidden = true;
    find('review-prompt').hidden = false;
    reveal.hidden = false;
    next.hidden = true;
    reviewBody.scrollTop = 0;
  }

  scope.listen(startReview, 'click', () => {
    if (!matches.length) return;
    status.textContent = '';
    reviewCards = matches.slice();
    reviewIndex = 0;
    showReviewCard();
    review.showModal();
    find('review-term').focus();
  });
  function alignAnswer() {
    if (!review.open || next.hidden || reviewBody.scrollHeight <= reviewBody.clientHeight) return;
    const meaning = find('review-meaning');
    reviewBody.scrollTop += meaning.getBoundingClientRect().top - reviewBody.getBoundingClientRect().top - 14;
  }
  scope.listen(matchMedia('(orientation: landscape)'), 'change', alignAnswer);
  scope.listen(reveal, 'click', () => {
    const card = reviewCards[reviewIndex];
    const meaning = find('review-meaning');
    meaning.textContent = card.meaning;
    const example = find('review-example');
    example.textContent = card.example;
    example.hidden = !card.example;
    find('review-answer').hidden = false;
    find('review-prompt').hidden = true;
    reveal.hidden = true;
    next.textContent = reviewIndex + 1 === reviewCards.length ? next.dataset.finish : next.dataset.next;
    next.dataset.researchAction = next.dataset.researchV2Action =
      reviewIndex + 1 === reviewCards.length ? 'complete' : 'next';
    next.hidden = false;
    find('review-progress').value = reviewIndex + 1;
    meaning.focus();
    alignAnswer();
  });
  scope.listen(next, 'click', () => {
    reviewIndex += 1;
    if (reviewIndex === reviewCards.length) {
      review.close();
      status.textContent = root.dataset.complete;
      return;
    }
    showReviewCard();
    find('review-term').focus();
  });
  scope.listen(review, 'close', () => {
    if (review.open) return;
    reviewCards = [];
    for (const name of ['review-term', 'review-meaning', 'review-example']) find(name).textContent = '';
    (startReview.hidden ? add : startReview.disabled ? search : startReview).focus();
  });
  store.subscribe(refresh);
});
