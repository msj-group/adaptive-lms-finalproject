/* Persistent install affordance across the application's native soft navigation. */
(() => {
  'use strict';
  if (window.aelmsInstallApp) return;
  const script = document.currentScript;
  const workerURL = script.dataset.workerUrl;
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
  window.aelmsInstallApp = {refresh, getStatus:status, requestInstall, checkInstallation};
  if (window.isSecureContext && 'serviceWorker' in navigator) {
    // Registration changes no account, notification or device permission.
    navigator.serviceWorker.register(workerURL, {scope:'/'}).catch(() => {});
  }
  refresh();
  checkInstallation();
})();
