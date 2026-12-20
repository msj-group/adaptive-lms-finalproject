/* Student help is opt-in. Each tip has its own version and browser/account scope. */
window.aelmsModules.register(document.currentScript, function (scope) {
  'use strict';
  const dialog = document.querySelector('[data-guide-owner]');
  const library = document.querySelector('[data-saved-notebook]');
  const owner = dialog?.dataset.guideOwner || library?.dataset.savedNotebook;
  if (!owner) return;

  const prefix = 'aelms.student-guide.' + owner + '.';
  const key = topic => prefix + topic + '.v1';
  const localReads = new Set();
  const libraryBadge = library?.querySelector('[data-guide-notebook]');
  const launcher = document.querySelector('[data-guide-open="all"]');
  const tips = Array.from(document.querySelectorAll('.learn-tip[data-guide-open]'));
  const pages = Array.from(dialog?.querySelectorAll('[data-guide-page]') || []);
  const topic = page => page.dataset.guidePage;
  const number = new Intl.NumberFormat(document.documentElement.lang || 'en');

  function seen(name) {
    if (localReads.has(name)) return true;
    try { return localStorage.getItem(key(name)) === '1'; }
    catch (_) { return false; }
  }
  function refresh() {
    if (libraryBadge) libraryBadge.hidden = seen('notebook');
    for (const tip of tips) {
      const known = seen(tip.dataset.guideOpen);
      tip.querySelector('.learn-tip-badge').hidden = known;
      tip.querySelector('.learn-tip-info').hidden = !known;
    }
    if (!launcher) return;
    const remaining = pages.filter(page => !seen(topic(page))).length;
    launcher.querySelector('.learn-guide-fresh').hidden = !remaining;
    launcher.querySelector('.learn-guide-return').hidden = !!remaining;
    const count = launcher.querySelector('.learn-guide-count');
    count.textContent = number.format(remaining);
    count.hidden = !remaining;
  }
  function markSeen(name) {
    if (seen(name)) return;
    try { localStorage.setItem(key(name), '1'); }
    catch (_) { localReads.add(name); }
    refresh();
  }
  refresh();
  scope.listen(window, 'pageshow', refresh);
  scope.listen(window, 'storage', event => {
    if (!event.key || event.key.startsWith(prefix)) refresh();
  });
  if (libraryBadge) {
    const details = libraryBadge.closest('details');
    const summary = libraryBadge.closest('summary');
    function reflectHelpState() {
      // The collector reads the intended action before the browser toggles details.
      summary.dataset.researchAction = details.open ? 'close' : 'help';
      if (details.open) markSeen('notebook');
    }
    reflectHelpState();
    scope.listen(details, 'toggle', reflectHelpState);
  }
  if (!dialog || typeof dialog.showModal !== 'function') return;

  const back = dialog.querySelector('[data-guide-back]');
  const forward = dialog.querySelector('[data-guide-forward]');
  const position = dialog.querySelector('[data-guide-position]');
  let steps = [];
  let index = 0;
  let opener;

  function display(step) {
    index = step;
    const current = steps[index];
    const last = index === steps.length - 1;
    for (const page of pages) {
      page.hidden = page !== current;
    }
    dialog.setAttribute('aria-labelledby', current.querySelector('h2').id);
    dialog.setAttribute('aria-describedby', current.querySelector('p').id);
    const leavingBack = !index && document.activeElement === back;
    back.hidden = !index;
    position.hidden = steps.length === 1;
    position.textContent = number.format(index + 1) + ' / ' + number.format(steps.length);
    forward.querySelector('[data-guide-next]').hidden = last;
    forward.querySelector('[data-guide-done]').hidden = !last;
    forward.dataset.researchAction = last ? 'close' : 'next';
    if (!dialog.open) dialog.showModal();
    if (leavingBack) forward.focus({preventScroll:true});
    dialog.scrollTop = 0;
    markSeen(topic(current));
  }

  for (const trigger of document.querySelectorAll('[data-guide-open]')) {
    const name = trigger.dataset.guideOpen;
    const selection = name === 'all' ? pages : pages.filter(page => topic(page) === name);
    if (!selection.length) continue;
    trigger.hidden = false;
    scope.listen(trigger, 'click', () => {
      if (dialog.open) return;
      opener = trigger;
      steps = selection;
      display(Math.max(0, steps.findIndex(page => !seen(topic(page)))));
    });
  }
  scope.listen(back, 'click', () => { if (index > 0) display(index - 1); });
  scope.listen(forward, 'click', () => {
    if (index + 1 < steps.length) display(index + 1);
    else dialog.close();
  });
  scope.listen(dialog.querySelector('[data-guide-dismiss]'), 'click', () => dialog.close());
  scope.listen(dialog, 'close', () => {
    if (!dialog.open && opener?.isConnected) opener.focus({preventScroll:true});
  });
  // Escape dismisses the guide without also collapsing the reader outline.
  scope.listen(dialog, 'keydown', event => {
    if (event.key === 'Escape') event.stopPropagation();
  });
  scope.signal.addEventListener('abort', () => { if (dialog.open) dialog.close(); }, {once:true});
});
