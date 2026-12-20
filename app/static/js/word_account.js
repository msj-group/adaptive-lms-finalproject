/* The page owns its in-memory snapshot. No new word text is cached on the device. */
window.aelmsModules.register(document.currentScript, function (scope) {
  'use strict';
  const root = document.querySelector('[data-word-day]');
  if (!root) return;
  const owner = root.dataset.wordDay;
  const notice = document.querySelector('[data-word-sync]');
  const retry = notice.querySelector('button');
  const loading = document.querySelector('[data-word-loading]');
  const retryLabel = retry.textContent;
  const legacy = document.querySelector('[data-word-import]');
  const transfer = legacy.querySelector('button');
  const legacyText = legacy.querySelector('p');
  const legacyPrompt = legacyText.textContent;
  const storageKey = 'aelms.student-words.v1:' + owner;
  const listeners = new Set();
  let state, reading, writing = false, pending = false, channel;
  let lastCheck = 0;

  function publish(next, action) {
    state = next;
    loading.hidden = true;
    for (const listener of listeners) listener(state, action);
  }

  function oldCards() {
    // Only an explicit import reads device words into the account.
    let raw;
    try { raw = localStorage.getItem(storageKey); } catch { return; }
    if (!raw) return;
    const cards = JSON.parse(raw);
    if (!Array.isArray(cards)) throw new Error('invalid');
    if (cards.length) return {raw, cards};
  }

  function checkLegacy() {
    try {
      const before = oldCards();
      legacy.hidden = !before || localStorage.getItem(storageKey + ':imported') ===
        JSON.stringify(before.cards.map(card => card.id));
      legacyText.textContent = legacyPrompt;
      transfer.hidden = false;
    } catch {
      legacy.hidden = false;
      transfer.hidden = true;
      legacyText.textContent = legacy.dataset.invalid;
    }
  }

  async function request(payload) {
    const headers = {'X-Word-Owner': owner, 'Accept': 'application/json'};
    const options = {headers, cache: 'no-store', credentials: 'same-origin', redirect: 'manual'};
    if (payload) {
      headers['X-CSRFToken'] = document.querySelector('meta[name="csrf-token"]').content;
      headers['Content-Type'] = 'application/json';
      options.method = 'POST';
      options.body = JSON.stringify(payload);
    } else if (state) headers['X-Word-Version'] = state.version;
    const timeout = new AbortController();
    const timer = scope.setTimeout(() => timeout.abort(), payload?.action === 'import' ? 30000 : 12000);
    // Older mobile browsers cannot combine the page and request signals.
    // Forward cancellation for this request only, including during body parsing.
    const cancel = () => timeout.abort();
    if (scope.signal.aborted) cancel();
    else scope.signal.addEventListener('abort', cancel, {once: true});
    try {
      const response = await window.fetch(root.dataset.wordsUrl, {...options, signal: timeout.signal});
      if (response.status === 204 && !payload) return null;
      if (response.type === 'opaqueredirect' || [401, 403].includes(response.status)) {
        throw new Error('session');
      }
      if (!response.headers.get('Content-Type')?.includes('application/json')) {
        throw new Error(response.status === 400 ? 'session' : 'unavailable');
      }
      const data = await response.json();
      if (!response.ok || !data.version) {
        const problem = new Error(data.error || 'unavailable');
        problem.responded = true;
        throw problem;
      }
      return data;
    } finally {
      scope.signal.removeEventListener('abort', cancel);
      scope.clearTimeout(timer);
    }
  }

  function warn(err) {
    loading.hidden = true;
    notice.hidden = false;
    retry.textContent = err.message === 'session' ? notice.dataset.reload : retryLabel;
    notice.querySelector('p').textContent = err.message === 'session'
      ? notice.dataset.session : notice.dataset.unavailable;
    if (err.message === 'session') {
      publish(null);
      legacy.hidden = true;
    }
  }

  function refresh() {
    if (scope.signal.aborted) return;
    if (writing) { pending = true; return; }
    if (reading) return reading;
    const active = request().then(next => {
      if (scope.signal.aborted || active !== reading) return false;
      notice.hidden = true;
      if (next) {
        if (!state) checkLegacy();
        publish(next);
      }
      lastCheck = Date.now();
      return true;
    }).catch(err => {
      if (!scope.signal.aborted && active === reading) warn(err);
    }).finally(() => {
      if (reading === active) reading = null;
    });
    reading = active;
    return active;
  }

  async function change(payload, form) {
    if (writing || scope.signal.aborted) throw new Error('unavailable');
    writing = true;
    reading = null; // A GET issued before this write cannot replace its result.
    let attempt;
    const collector = window.researchCollector;
    if (form) {
      try { attempt = collector?.beginRequest({form}); } catch { /* Optional measurement. */ }
    }
    let outcome = 'network_unknown';
    try {
      const next = await request(payload);
      if (scope.signal.aborted) return;
      outcome = 'finished';
      notice.hidden = true;
      publish(next, payload.action);
      lastCheck = Date.now();
      try { channel?.postMessage('changed'); } catch { /* Account save already succeeded. */ }
      return next;
    } catch (err) {
      if (err.responded) outcome = 'finished';
      if (!scope.signal.aborted) {
        if (err.message === 'session') warn(err);
        else pending = true;
      }
      throw err;
    } finally {
      if (attempt) {
        try { collector.finishRequest(attempt, outcome); } catch { /* Optional measurement. */ }
      }
      writing = false;
      if (pending) { pending = false; refresh(); }
    }
  }

  root.wordAccount = Object.freeze({
    change, refresh,
    get state() { return state; },
    subscribe(listener) {
      listeners.add(listener);
      if (state) listener(state);
    }
  });
  scope.listen(transfer, 'click', async () => {
    if (writing || transfer.disabled) return;
    transfer.disabled = true;
    try {
      const before = oldCards();
      if (!before) return checkLegacy();
      const result = await change({action: 'import', cards: before.cards});
      if (!result || scope.signal.aborted) return;
      // Retain the original as a local backup. Never resubmit it automatically.
      try {
        if (localStorage.getItem(storageKey) === before.raw) {
          localStorage.setItem(storageKey + ':imported', JSON.stringify(before.cards.map(card => card.id)));
        }
      } catch { /* Retrying the same import is idempotent. */ }
      transfer.hidden = true;
      legacyText.textContent = legacy.dataset.success;
      scope.setTimeout(() => { legacy.hidden = true; }, 4500);
    } catch (err) {
      legacyText.textContent = err.message === 'full' ? legacy.dataset.full :
        err.message === 'invalid' ? legacy.dataset.invalid : legacy.dataset.failure;
    } finally { transfer.disabled = false; }
  });
  scope.listen(retry, 'click', async () => {
    if (retry.textContent === notice.dataset.reload) return location.reload();
    retry.disabled = true;
    try { await refresh(); } finally { retry.disabled = false; }
  });
  function resume() {
    if (!document.hidden && Date.now() - lastCheck > 500) refresh();
  }
  scope.listen(window, 'focus', resume);
  scope.listen(document, 'visibilitychange', resume);
  scope.listen(window, 'pageshow', event => { if (event.persisted) refresh(); });
  scope.listen(window, 'online', refresh);
  scope.listen(window, 'storage', event => {
    if (state && (!event.key || event.key.startsWith(storageKey))) checkLegacy();
  });
  try {
    channel = new BroadcastChannel('student-words:' + owner);
    scope.listen(channel, 'message', () => { if (!document.hidden) refresh(); });
    scope.signal.addEventListener('abort', () => channel.close(), {once: true});
  } catch { /* Focus and visible-page refresh also work without BroadcastChannel. */ }
  scope.setInterval(() => { if (!document.hidden && Date.now() - lastCheck >= 25000) refresh(); }, 30000);
  loading.hidden = false;
  refresh();
});
