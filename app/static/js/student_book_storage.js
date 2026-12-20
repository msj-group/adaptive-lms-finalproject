/* Keep authorized book rasters with the Student's browser profile, outside the service worker. */
window.aelmsModules.register(document.currentScript, function (scope) {
  'use strict';
  const panel = document.querySelector('[data-book-device]');
  if (!panel || !window.isSecureContext || !('caches' in window)) return;

  const reader = panel.closest('[data-student-reader]');
  const plan = JSON.parse(panel.querySelector('[data-book-device-plan]').textContent);
  const {readerOwner, bookGroup, bookKind, bookVersion} = panel.dataset;
  const prefix = 'aelms-book-pages-v1:' + readerOwner + ':' + bookGroup + ':' + bookKind + ':';
  const cacheName = prefix + bookVersion;
  const disabledKey = cacheName + ':disabled';
  const sources = new Map();
  for (const row of plan) {
    const numbers = row.pages || Array.from({length:row.last - row.first + 1}, (_, index) => row.first + index);
    for (const number of numbers) {
      if (!sources.has(number)) sources.set(number, row.path.slice(0, -1) + number);
    }
  }
  if (!sources.size) return;

  const progress = panel.querySelector('[data-book-device-progress]');
  const status = panel.querySelector('[data-book-device-status]');
  const save = panel.querySelector('[data-book-device-save]');
  const pause = panel.querySelector('[data-book-device-pause]');
  const remove = panel.querySelector('[data-book-device-remove]');
  const saved = new Set();
  const inflight = new Map();
  const keyRoot = location.origin + '/.aelms/book-pages/';
  const pageKey = number => keyRoot + number;
  let available = true;
  let disabled = false;
  let running = false;
  let paused = false;
  try { disabled = localStorage.getItem(disabledKey) === '1'; } catch (_) { /* Storage can be restricted. */ }
  const initial = readSavedPages(true);
  const outline = panel.closest('[data-focus-outline]');
  if (outline) scope.listen(outline, 'toggle', async () => {
    await initial;
    if (outline.open && available && !scope.signal.aborted && !running && !remove.disabled) {
      await readSavedPages(false);
    }
  });

  async function readSavedPages(firstOpen) {
    try {
      const names = await caches.keys();
      if (firstOpen) {
        for (const name of names) {
          if (name.startsWith(prefix) && name !== cacheName) await caches.delete(name);
        }
      }
      // Other tabs may have saved or removed pages since the reader opened.
      const cache = !disabled && names.includes(cacheName) ? await caches.open(cacheName) : null;
      const keys = cache ? await cache.keys() : [];
      if (scope.signal.aborted || running || remove.disabled || (cache && disabled)) return;
      saved.clear();
      for (const item of keys) {
        const number = Number(item.url.slice(keyRoot.length));
        if (item.url.startsWith(keyRoot) && sources.has(number)) saved.add(number);
      }
      panel.hidden = false;
      update(paused ? status.dataset.paused : null);
    } catch (_) { if (firstOpen) available = false; }
  }
  scope.listen(window, 'storage', event => {
    if (event.key !== disabledKey) return;
    disabled = event.newValue === '1';
    if (disabled) {
      saved.clear();
      paused = false;
      update(status.dataset.removed);
    }
  });
  function update(message) {
    const complete = saved.size === sources.size;
    progress.max = sources.size;
    progress.value = saved.size;
    progress.hidden = !running && !saved.size;
    save.hidden = complete || running;
    pause.hidden = !running;
    pause.setAttribute('aria-disabled', paused && running ? 'true' : 'false');
    remove.hidden = running || !saved.size;
    const count = status.dataset.count.replace('%(saved)s', saved.size).replace('%(total)s', sources.size);
    status.textContent = message === status.dataset.paused && !complete
      ? message + ' ' + count
      : message || (complete ? status.dataset.ready : count);
  }
  function setDisabled(value) {
    disabled = value;
    try {
      if (value) localStorage.setItem(disabledKey, '1');
      else localStorage.removeItem(disabledKey);
    } catch (_) { /* A private browsing session can reject preferences. */ }
  }
  function canStore() {
    if (disabled || !available || scope.signal.aborted) return false;
    try { return localStorage.getItem(disabledKey) !== '1'; }
    catch (_) { return true; }
  }
  async function readPage(number, source) {
    const cache = canStore() ? await caches.open(cacheName).catch(() => null) : null;
    if (cache) {
      const copy = await cache.match(pageKey(number)).catch(() => null);
      if (copy) {
        saved.add(number);
        return copy.blob();
      }
      saved.delete(number);
    }
    const response = await scope.fetch(source, {credentials:'same-origin', redirect:'error', cache:'no-store'});
    if (!response.ok || response.headers.get('Content-Type')?.split(';')[0] !== 'image/jpeg') {
      throw new Error('Book page unavailable');
    }
    const image = await response.blob();
    if (cache && canStore() && response.headers.get('X-AELMS-Book-Page') === bookVersion) {
      const copy = new Response(image, {headers:{'Content-Type':'image/jpeg'}});
      try { await cache.put(pageKey(number), copy); saved.add(number); }
      catch (_) { /* Browser storage is optional. The current page still renders. */ }
    }
    return image;
  }
  function getPage(number, source) {
    if (!inflight.has(number)) {
      const request = readPage(number, source).finally(() => inflight.delete(number));
      inflight.set(number, request);
    }
    return inflight.get(number);
  }

  reader.aelmsDisplayBookPage = async image => {
    const number = Number(image.closest('[data-book-page]')?.dataset.bookPage);
    const destination = image.dataset.pdfSrc;
    await initial;
    if (!sources.has(number) || !canStore()) {
      if (!scope.signal.aborted) image.src = destination;
      return;
    }
    try {
      const data = await getPage(number, destination);
      if (scope.signal.aborted) return;
      const object = URL.createObjectURL(data);
      const release = () => {
        URL.revokeObjectURL(object);
        image.removeEventListener('load', release);
        image.removeEventListener('error', fallback);
        scope.signal.removeEventListener('abort', release);
      };
      const fallback = () => {
        release();
        if (!scope.signal.aborted) image.src = destination;
      };
      image.addEventListener('load', release);
      image.addEventListener('error', fallback);
      scope.signal.addEventListener('abort', release, {once:true});
      image.src = object;
      if (!running) update();
    } catch (_) {
      if (!scope.signal.aborted) image.src = destination;
    }
  };

  scope.listen(save, 'click', async () => {
    if (running) return;
    const focusAction = document.activeElement === save;
    running = true;
    paused = false;
    setDisabled(false);
    update();
    if (focusAction) pause.focus({preventScroll:true});
    for (const [number, url] of sources) {
      if (paused || !canStore()) break;
      if (saved.has(number)) continue;
      try { await getPage(number, url); }
      catch (_) { break; }
      if (!saved.has(number)) break;
      update();
    }
    running = false;
    if (!scope.signal.aborted) {
      const returnFocus = document.activeElement === pause;
      update(saved.size === sources.size ? null : paused ? status.dataset.paused : status.dataset.incomplete);
      if (returnFocus) (save.hidden ? remove : save).focus({preventScroll:true});
    }
  });
  scope.listen(pause, 'click', () => {
    if (!running || paused) return;
    paused = true;
    update(status.dataset.paused);
  });
  scope.listen(remove, 'click', async () => {
    const prompt = remove.dataset.removePrompt;
    const confirmed = window.aelmsConfirm
      ? await window.aelmsConfirm(prompt, remove.textContent.trim(), 'Cancel')
      : window.confirm(prompt);
    if (!confirmed || scope.signal.aborted || running || remove.disabled) return;
    setDisabled(true);
    remove.disabled = true;
    try {
      await caches.delete(cacheName);
      saved.clear();
      paused = false;
      update(status.dataset.removed);
      save.focus({preventScroll:true});
    } catch (_) { update(status.dataset.incomplete); }
    finally { remove.disabled = false; }
  });
  scope.listen(window, 'pageshow', event => {
    if (event.persisted) location.reload();
  });
});
