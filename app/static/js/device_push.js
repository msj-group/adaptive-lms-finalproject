/* Device permission is requested only after an explicit Enable click. */
(() => {
  'use strict';
  if (window.aelmsDevicePush) return;
  const urls = {...document.currentScript.dataset};
  const remembered = new Set();
  const synced = new Map();
  const t = value => window.aelmsUI?.t(value) || value;
  let busy = false;
  let state;
  let stateActor;
  let refreshId = 0;
  let pendingRefresh;
  let lastStatus = {checked:false, message:'Checking this device…', subscribed:false, disabled:true};
  const account = () => document.querySelector('meta[name="aelms-device-account"]');
  const installed = () => window.aelmsInstallApp?.getStatus().running === true;
  const supported = () => isSecureContext && 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window;
  function preference() { try { return localStorage.getItem('aelms.device.remember') !== '0'; } catch (_) { return true; } }
  function csrf() { return document.querySelector('meta[name="csrf-token"]')?.content || ''; }
  async function send(url, body, token = csrf()) {
    const response = await fetch(url, {method:'POST', credentials:'same-origin', cache:'no-store',
      headers:{'Content-Type':'application/json','X-CSRFToken':token},body:JSON.stringify(body), signal:AbortSignal.timeout(12000)});
    const result = await response.json().catch(() => ({}));
    if (!response.ok) {
      const error = new Error(result.error || t('Please sign in again and try once more.'));
      error.code = result.code;
      throw error;
    }
    return result;
  }
  async function remember() {
    const meta = account();
    if (!meta?.content || meta.dataset.remembered === 'true' || remembered.has(meta.content) || !installed() || !preference()) return;
    const actor = meta.content;
    try { await send(urls.rememberUrl, {}); remembered.add(actor); }
    catch (_) { /* Native sign-in remains available if storage is restricted. */ }
  }
  function paint(message, enabled = false, disabled = false, failed = false) {
    enabled = enabled && supported() && Notification.permission === 'granted';
    lastStatus = {checked:stateActor === account()?.content && !!state,
      message, subscribed:enabled, disabled:disabled || busy, failed};
    document.querySelectorAll('[data-device-menu-label]').forEach(label => {
      label.textContent = t(enabled ? 'Device notifications' : 'Enable notifications');
    });
    document.querySelectorAll('[data-device-header]').forEach(button => {
      button.hidden = enabled;
    });
    document.querySelectorAll('[data-device-notifications]').forEach(panel => {
      panel.querySelector('[data-device-status]').textContent = t(message);
      const button = panel.querySelector('[data-device-toggle]');
      button.hidden = enabled;
      button.disabled = disabled || busy;
      button.setAttribute('aria-busy', String(busy));
    });
    document.dispatchEvent(new CustomEvent('aelms:device-status', {detail:status()}));
  }
  function status() {
    const current = stateActor === account()?.content;
    return {...lastStatus, checked:current && lastStatus.checked,
      subscribed:current && lastStatus.subscribed && supported() && Notification.permission === 'granted',
      supported:supported(), available:current && !!state?.enabled,
      busy, permission:supported() ? Notification.permission : 'unsupported'};
  }
  function paintSubscription(subscribed) {
    subscribed = subscribed && Notification.permission === 'granted';
    if (Notification.permission === 'denied') {
      paint('Notifications are blocked. Allow them in your browser or device settings.', subscribed, !subscribed);
      return;
    }
    paint(subscribed ? 'Notifications are enabled on this device.' : 'Turn on device notifications to receive your updates.', subscribed);
  }
  function refresh(force = false) {
    if (busy) return;
    const actor = account()?.content;
    if (pendingRefresh && pendingRefresh.actor === actor) return pendingRefresh.promise;
    if (force === true) synced.delete(actor);
    const check = {actor};
    pendingRefresh = check;
    check.promise = inspect(actor).finally(() => {
      if (pendingRefresh === check) pendingRefresh = undefined;
    });
    return check.promise;
  }
  async function inspect(actor) {
    const requestId = ++refreshId;
    const checkbox = document.querySelector('[data-remember-device]');
    if (checkbox && installed() && preference()) checkbox.checked = true;
    remember();
    if (!supported()) { paint('Device notifications are not supported in this browser.', false, true); return; }
    if (!actor) { state = undefined; stateActor = undefined; return; }
    const isCurrent = () => requestId === refreshId && actor === account()?.content;
    const verified = stateActor === actor && lastStatus.subscribed;
    const language = document.documentElement.lang === 'ar' ? 'ar' : 'en';
    if (synced.get(actor) === language && stateActor === actor && state && !state.renew) {
      paintSubscription(state.subscribed);
      return;
    }
    try {
      const response = await fetch(urls.statusUrl, {credentials:'same-origin', cache:'no-store', signal:AbortSignal.timeout(8000)});
      const result = await response.json();
      if (!isCurrent()) return;
      if (!response.ok) throw new Error('Device subscription status unavailable');
      state = result; stateActor = actor;
      if (!state.enabled) { paint('Device notifications are not available yet.', false, true); return; }
      let subscription;
      if (Notification.permission === 'granted') {
        let registration = await bounded(navigator.serviceWorker.getRegistration('/'));
        if (!registration?.active && state.optedIn) registration = await bounded(navigator.serviceWorker.ready);
        subscription = await bounded(registration?.pushManager.getSubscription());
        if (!isCurrent()) return;
        if (subscription && !state.optedIn) {
          const restored = await send(urls.restoreUrl, subscription.toJSON());
          if (!isCurrent()) return;
          state = restored;
        }
        if (state.optedIn && (!subscription || !state.subscribed)) {
          // A changed or expired endpoint is a transport issue, not a new opt-in.
          const config = state;
          busy = true;
          paint('Preparing device notifications…');
          try {
            const worker = await readyWorker();
            if (!isCurrent() || Notification.permission !== 'granted') return;
            if (subscription && !config.subscribed) await bounded(subscription.unsubscribe());
            if (!isCurrent()) return;
            subscription = await bounded(worker.pushManager.getSubscription());
            subscription ||= await bounded(worker.pushManager.subscribe({userVisibleOnly:true, applicationServerKey:publicKey(config.publicKey)}));
            if (!isCurrent()) return;
            state = await send(urls.renewUrl, subscription.toJSON());
          } catch (_) {
            if (isCurrent()) paint('Device notifications could not be saved. Please try again.');
          } finally {
            busy = false;
            if (isCurrent()) paintSubscription(state.subscribed && !!subscription && state !== config);
            else refresh();
          }
          return;
        }
      }
      state.subscribed = state.subscribed && !!subscription;
      if (state.subscribed && state.language !== language) await send(urls.languageUrl, {});
      if (state.subscribed && state.renew && Notification.permission === 'granted') {
        if (isCurrent()) state = await send(urls.renewUrl, subscription.toJSON());
      }
      if (!isCurrent()) return;
      synced.set(actor, language);
      paintSubscription(state.subscribed);
    } catch (_) {
      if (isCurrent()) paint('Could not check notifications. Reopen this page to try again.',
        verified, true);
    }
  }
  function publicKey(value) {
    const raw = atob(value.replace(/-/g,'+').replace(/_/g,'/') + '='.repeat((4-value.length%4)%4));
    return Uint8Array.from(raw, char => char.charCodeAt(0));
  }
  function bounded(work) {
    let timer;
    return Promise.race([work, new Promise((_, reject) => {
      timer = setTimeout(() => reject(new Error('Device subscription check timed out')), 6000);
    })]).finally(() => clearTimeout(timer));
  }
  async function readyWorker() {
    const registration = await bounded(navigator.serviceWorker.ready).catch(() => {
      throw new Error(t('Close all Youth Learn windows and reopen the app to finish this update.'));
    });
    const ready = await new Promise(resolve => {
      const channel = new MessageChannel();
      const timer = setTimeout(() => { channel.port1.close(); resolve(false); }, 2000);
      channel.port1.onmessage = event => { clearTimeout(timer); channel.port1.close(); resolve(event.data?.push === 1); };
      registration.active?.postMessage({type:'push-capability'}, [channel.port2]);
    });
    if (!ready) throw new Error(t('Close all Youth Learn windows and reopen the app to finish this update.'));
    return registration;
  }
  document.addEventListener('click', async event => {
    const button = event.target.closest('[data-device-toggle]');
    if (!button || button.hidden || busy) return;
    enable();
  });
  async function enable() {
    if (busy || !supported() || !state?.enabled || stateActor !== account()?.content) return;
    const actor = account()?.content, token = csrf();
    const checkActor = () => {
      if (actor !== account()?.content) throw new DOMException('Account changed', 'AbortError');
    };
    refreshId += 1;
    pendingRefresh = undefined;
    busy = true;
    paint('Preparing device notifications…');
    try {
      // Keep the permission request inside the user's click, before async work.
      const permission = Notification.permission === 'granted' ? 'granted' : await Notification.requestPermission();
      if (permission !== 'granted') throw new Error(t('Notifications were not enabled. You can choose again in device settings.'));
      const registration = await readyWorker();
      checkActor();
      let subscription = await bounded(registration.pushManager.getSubscription());
      if (subscription && state.optedIn && !state.subscribed) {
        await bounded(subscription.unsubscribe());
        checkActor();
        subscription = null;
      }
      subscription ||= await bounded(registration.pushManager.subscribe({userVisibleOnly:true, applicationServerKey:publicKey(state.publicKey)}));
      checkActor();
      const destination = state.optedIn ? urls.renewUrl : urls.subscribeUrl;
      let result;
      try { result = await send(destination, subscription.toJSON(), token); }
      catch (error) {
        if (error.code !== 'renew_subscription') throw error;
        checkActor();
        await bounded(subscription.unsubscribe());
        subscription = await bounded(registration.pushManager.subscribe({userVisibleOnly:true, applicationServerKey:publicKey(state.publicKey)}));
        checkActor();
        result = await send(destination, subscription.toJSON(), token);
      }
      checkActor();
      state = result;
      busy = false;
      paintSubscription(state.subscribed);
      synced.delete(actor);
      await refresh();
    } catch (error) {
      busy = false;
      if (actor !== account()?.content) { refresh(); return; }
      paint(error.message || 'Device notifications could not be saved. Please try again.', false, false, true);
    }
  }
  document.addEventListener('change', event => {
    if (!event.target.matches('[data-remember-device]')) return;
    try { localStorage.setItem('aelms.device.remember', event.target.checked ? '1' : '0'); } catch (_) { /* Preference only. */ }
  });
  document.addEventListener('aelms:page-ready', refresh);
  document.addEventListener('beforetoggle', event => {
    if (event.target.id === 'workspace-notifications-panel' && event.newState === 'open') {
      synced.delete(account()?.content);
      refresh();
    }
  }, true);
  window.addEventListener('pageshow', refresh);
  window.addEventListener('focus', () => refresh(true));
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') refresh(true);
  });
  window.addEventListener('appinstalled', remember);
  window.aelmsDevicePush = {refresh, getStatus:status, enable};
  refresh();
})();
