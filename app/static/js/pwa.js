/* Persistent install affordance across the application's native soft navigation. */
(() => {
  'use strict';
  if (window.aelmsInstallApp) return;
  const script = document.currentScript;
  const workerURL = script.dataset.workerUrl;
  const versionURL = script.dataset.versionUrl;
  const uiMeta = () => document.querySelector('meta[name="youth-ui"]');
  const loadedRevision = uiMeta()?.content;
  let pendingRevision = '', checking = false, touched = false;
  let replacing = false;
  const hasUpdate = () => !!pendingRevision;
  function safeToRefresh() {
    if (!uiMeta()?.hasAttribute('data-refresh-home') || document.hidden || touched ||
        location.search || location.hash || document.documentElement.hasAttribute('data-app-navigating')) return false;
    if (document.querySelector('dialog[open], .activity-research-feedback, .workspace-unsaved, [contenteditable="true"], details[open]')) return false;
    // Device setup can leave a busy button inside an already closed dialog.
    if (Array.from(document.querySelectorAll('[popover], [aria-busy="true"]')).some(el => el.getClientRects().length)) return false;
    if (document.activeElement?.matches('input,textarea,select,[contenteditable]')) return false;
    if (Array.from(document.querySelectorAll('input:not([type=hidden]),textarea,select')).some(field => {
      // A closed settings panel can have a device preference selected by script.
      if (!field.getClientRects().length) return false;
      // Installed apps preselect this preference. User changes set touched above.
      if (field.matches('input[type="checkbox"][data-remember-device]')) return false;
      if (field.type === 'checkbox' || field.type === 'radio') return field.checked !== field.defaultChecked;
      if (field.tagName === 'SELECT') return Array.from(field.options).some(o => o.selected !== o.defaultSelected);
      return field.value !== field.defaultValue || ['email','password'].includes(field.type) && !!field.value;
    })) return false;
    return !Array.from(document.querySelectorAll('audio,video')).some(media => !media.paused);
  }
  function applyRevision(revision) {
    if (!loadedRevision || !/^[a-f0-9]{20}$/.test(revision) || revision === loadedRevision) return;
    pendingRevision = revision;
    if (replacing || !safeToRefresh()) return;
    try {
      // One attempt per deployment even with a stale proxy or mixed workers.
      const key = 'aelms.auto-update';
      if (sessionStorage.getItem(key) === revision) return;
      sessionStorage.setItem(key, revision);
    } catch (_) { return; }
    replacing = true;
    location.replace(location.href);
  }
  async function checkVersion() {
    if (!versionURL || !loadedRevision || document.hidden || checking || !navigator.onLine || replacing) return;
    checking = true;
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 6000);
    try {
      const response = await fetch(versionURL, {credentials:'omit', cache:'no-store', redirect:'error',
        signal:controller.signal});
      if (response.ok) {
        const {revision} = await response.json();
        applyRevision(revision);
      }
    } catch (_) { /* Leave this page usable until connectivity returns. */ }
    finally { clearTimeout(timer); checking = false; }
  }
  for (const event of ['input','change','submit']) {
    document.addEventListener(event, e => { if (e.isTrusted || event === 'submit') touched = true; }, true);
  }
  document.addEventListener('aelms:page-ready', () => {
    touched = false;
    applyRevision(uiMeta()?.content);
  });
  document.addEventListener('aelms:navigation-end', () => {
    if (pendingRevision) applyRevision(pendingRevision);
  });
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) checkVersion();
  });
  window.addEventListener('pageshow', event => { if (event.persisted) checkVersion(); });
  window.addEventListener('online', checkVersion);
  let promptEvent = null;
  let installationConfirmed = false;
  let prompting = false;
  let installOpener = null;
  let relatedInstalled = false;
  let checkingRelated = false;
  const fullscreen = matchMedia('(display-mode: fullscreen)');
  const fullscreenAtLaunch = fullscreen.matches;
  const confirmedKey = 'aelms.install-confirmed.v1';
  try { installationConfirmed = localStorage.getItem(confirmedKey) === '1'; } catch (_) { /* Optional evidence only. */ }
  // An Android launch screen belongs to Chrome's installed WebAPK. This
  // one-time hint for returning installs makes no claim about its actual icon.
  const launchKey = 'aelms.launch-guide.learn-1';
  const androidChrome = /Android/i.test(navigator.userAgent) && /Chrome\//.test(navigator.userAgent)
    && !/EdgA|SamsungBrowser|OPR\/|Firefox\/|; wv\)/i.test(navigator.userAgent);
  let showLaunchGuide = false;
  try {
    if (androidChrome && runningApp() && !localStorage.getItem(launchKey)) {
      if (installationConfirmed) showLaunchGuide = true;
      else localStorage.setItem(launchKey, '1');
    }
  } catch (_) { /* Don't repeat a device hint when storage is unavailable. */ }
  const seenKey = 'aelms.interface-revision';
  let updated = false;
  try {
    const previous = localStorage.getItem(seenKey);
    updated = !!previous && previous !== loadedRevision && runningApp();
    if (loadedRevision && !previous) localStorage.setItem(seenKey, loadedRevision);
  } catch (_) { /* Updating works without a persistent notice. */ }
  function showUpdate() {
    const notice = document.querySelector('[data-pwa-update]');
    if (!notice) return;
    const guide = androidChrome && runningApp() && showLaunchGuide;
    notice.hidden = !updated && !guide;
    if (notice.hidden) return;
    notice.querySelector('[data-pwa-updated]').hidden = !updated;
    notice.querySelector('[data-pwa-launch]').hidden = updated;
    notice.querySelector('[data-pwa-android]').hidden = !androidChrome;
    // The initial render and pageshow may both run on the same document.
    // Mark the hint as seen for future launches, but keep this one readable.
    try {
      if (guide) localStorage.setItem(launchKey, '1');
      if (updated) localStorage.setItem(seenKey, loadedRevision);
    } catch (_) { /* The notice is still dismissible. */ }
  }
  function hideLaunchGuide() {
    showLaunchGuide = false;
    try { localStorage.setItem(launchKey, '1'); } catch (_) { /* Current visit only. */ }
  }
  document.addEventListener('click', event => {
    if (!event.target.closest('[data-pwa-dismiss]')) return;
    updated = false;
    if (showLaunchGuide) hideLaunchGuide();
    showUpdate();
  });
  document.addEventListener('aelms:page-ready', showUpdate);
  window.addEventListener('pageshow', showUpdate);
  function status() {
    return {installed:runningApp() || installationConfirmed || relatedInstalled,
      running:runningApp(),
      canPrompt:!!promptEvent, checking:checkingRelated, busy:prompting};
  }
  async function checkInstallation() {
    if (checkingRelated || !navigator.getInstalledRelatedApps || !window.isSecureContext) return;
    checkingRelated = true;
    try {
      const apps = await Promise.race([navigator.getInstalledRelatedApps(),
        new Promise(resolve => setTimeout(() => resolve(null), 2500))]);
      if (apps) {
        relatedInstalled = apps.some(app => app.platform === 'webapp' &&
          (!app.url || new URL(app.url, location.href).origin === location.origin));
        if (relatedInstalled) installationConfirmed = true;
      }
    } catch (_) { /* Standalone and native appinstalled remain valid evidence. */ }
    finally { checkingRelated = false; refresh(); }
  }
  function syncSystemColor() {
    const meta = document.querySelector('meta[name="theme-color"]');
    const color = getComputedStyle(document.body).backgroundColor;
    if (meta && color && color !== 'rgba(0, 0, 0, 0)' && color !== 'transparent') meta.content = color;
  }
  function runningApp() {
    return navigator.standalone === true || matchMedia('(display-mode: standalone)').matches
      || fullscreenAtLaunch && fullscreen.matches && !document.fullscreenElement;
  }
  function refresh() {
    syncSystemColor();
    if (runningApp() && !installationConfirmed) {
      installationConfirmed = true;
      try { localStorage.setItem(confirmedKey, '1'); } catch (_) { /* Current-app evidence remains. */ }
    }
    document.querySelectorAll('[data-pwa-install]').forEach(button => {
      button.hidden = !window.isSecureContext || status().installed;
      button.disabled = prompting;
      button.setAttribute('aria-busy', String(prompting));
    });
    document.dispatchEvent(new CustomEvent('aelms:install-status', {detail:status()}));
  }
  window.addEventListener('beforeinstallprompt', event => {
    event.preventDefault(); promptEvent = event; installationConfirmed = relatedInstalled = false;
    try { localStorage.removeItem(confirmedKey); } catch (_) { /* The browser signal still wins. */ }
    refresh();
  });
  window.addEventListener('appinstalled', () => {
    promptEvent = null; installationConfirmed = true;
    if (androidChrome) hideLaunchGuide();
    try { localStorage.setItem(confirmedKey, '1'); } catch (_) { /* Current-session proof remains. */ }
    refresh();
    closeGuide();
  });
  const display = matchMedia('(display-mode: standalone), (display-mode: fullscreen)');
  display.addEventListener('change', refresh);
  document.addEventListener('DOMContentLoaded', refresh);
  document.addEventListener('aelms:page-ready', refresh);
  window.addEventListener('pageshow', () => { refresh(); checkInstallation(); });
  window.addEventListener('focus', checkInstallation);
  new MutationObserver(syncSystemColor).observe(document.documentElement,
    {attributes:true, attributeFilter:['data-theme']});
  function closeGuide() {
    const dialog = document.getElementById('pwa-install-help');
    if (dialog?.hasAttribute('open')) {
      if (typeof dialog.close === 'function') dialog.close();
      else { dialog.removeAttribute('open'); installOpener?.focus(); }
    }
  }
  function showGuide(button, failed = false) {
    const dialog = document.getElementById('pwa-install-help');
    if (!dialog) return;
    installOpener = button.closest('[data-account-menu]')?.querySelector('summary') || button;
    const agent = navigator.userAgent;
    const ios = /iPad|iPhone|iPod/.test(agent) ||
      (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
    const safariMac = /Macintosh|Mac OS X/.test(agent) && /Safari/.test(agent) && !/Chrome|Chromium|Edg|OPR/.test(agent);
    const platform = ios ? 'ios' : /Android/i.test(agent) ? 'android' :
      safariMac ? 'mac' : /Windows/.test(agent) && /Firefox\//.test(agent) ? 'firefox' : 'desktop';
    dialog.querySelectorAll('[data-pwa-guide]').forEach(guide => { guide.hidden = guide.dataset.pwaGuide !== platform; });
    const status = dialog.querySelector('[data-pwa-prompt-failed]');
    if (status) status.hidden = !failed;
    if (!dialog.hasAttribute('open')) {
      if (typeof dialog.showModal === 'function') dialog.showModal();
      else { dialog.setAttribute('aria-modal','false'); dialog.setAttribute('open',''); dialog.querySelector('[data-pwa-close]')?.focus(); }
    }
  }
  document.addEventListener('close', event => {
    if (event.target.id === 'pwa-install-help' && installOpener?.isConnected && !installOpener.hidden) installOpener.focus();
  }, true);
  document.addEventListener('keydown', event => {
    const dialog = document.getElementById('pwa-install-help');
    if (event.key === 'Escape' && dialog?.hasAttribute('open') && typeof dialog.close !== 'function') {
      closeGuide();
    }
  });
  async function requestInstall() {
    if (!promptEvent || prompting) return false;
    const pending = promptEvent; promptEvent = null;
    prompting = true; refresh();
    try { await pending.prompt(); return (await pending.userChoice)?.outcome === 'accepted'; }
    finally { prompting = false; refresh(); }
  }
  document.addEventListener('click', async event => {
    const close = event.target.closest('[data-pwa-close]');
    if (close) { closeGuide(); return; }
    const button = event.target.closest('[data-pwa-install]');
    if (!button || prompting) return;
    button.closest('[data-account-menu]')?.removeAttribute('open');
    if (promptEvent) {
      try { await requestInstall(); }
      catch (_) { if (button.isConnected) showGuide(button, true); }
      return;
    }
    showGuide(button);
  });
  window.aelmsInstallApp = {refresh, getStatus:status, requestInstall, checkInstallation, hasUpdate};
  if (window.isSecureContext && 'serviceWorker' in navigator) {
    // Registration changes no account, notification or device permission.
    navigator.serviceWorker.register(workerURL, {scope:'/', updateViaCache:'none'}).then(reg => {
      // Recheck a long-lived installation on return, never reload another
      // document or force a new worker into a quiz or recording.
      let lastCheck = Date.now();
      const checkOnReturn = () => {
        if (document.hidden || !navigator.onLine || reg.waiting || reg.installing ||
            Date.now() - lastCheck < 3600000) return;
        lastCheck = Date.now();
        reg.update().catch(() => {});
      };
      document.addEventListener('visibilitychange', checkOnReturn);
      window.addEventListener('online', checkOnReturn);
    }).catch(() => {});
  }
  showUpdate();
  refresh();
  checkInstallation();
})();
