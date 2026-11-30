/* Device-specific setup is mandatory where supported; only the user grants OS permissions. */
(() => {
  'use strict';
  const device = window.aelmsDevicePush;
  const install = window.aelmsInstallApp;
  if (!device || !install || device.setup) return;
  let action = '', refreshing = false, unsupportedActor = null;
  const actor = () => document.querySelector('meta[name="aelms-device-account"]')?.content;
  const copy = (dialog, key) => dialog.querySelector('template[data-setup-copy]').content.querySelector(`[data-copy="${key}"]`)?.textContent || '';
  function platform() {
    const ua = navigator.userAgent;
    const embedded = /; wv\)|FBAN|FBAV|Instagram|MicroMessenger|Line\//.test(ua);
    const ios = /iPhone|iPad|iPod/.test(ua) || navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1;
    const android = /Android/i.test(ua);
    const safari = !embedded && /Safari/.test(ua) && !/Chrome|Chromium|CriOS|FxiOS|Edg|OPR/.test(ua);
    const chromium = !embedded && /Chrome|Chromium|Edg|SamsungBrowser/.test(ua);
    const os = ios ? (/iPad/.test(ua) || navigator.platform === 'MacIntel' ? 'ipad' : 'iphone') :
      android ? 'android' : /Windows/.test(ua) ? 'windows' : /Mac/.test(ua) ? 'mac' : /Linux|CrOS/.test(ua) ? 'linux' : 'device';
    const browser = /Edg/.test(ua) ? 'Edge' : /SamsungBrowser/.test(ua) ? 'Samsung Internet' :
      /Firefox|FxiOS/.test(ua) ? 'Firefox' : /Chrome|Chromium|CriOS/.test(ua) ? 'Chrome' : safari ? 'Safari' : '';
    const guide = ios ? (safari ? 'ios-safari' : 'ios-other') : android ?
      (chromium ? 'android-chromium' : 'android-other') : os === 'mac' && safari ? 'mac-safari' :
      chromium ? 'desktop-chromium' : 'desktop-other';
    return {os, browser, guide, embedded, blocked:ios ? 'ios-blocked' : android ? 'android-blocked' :
      os === 'mac' && safari ? 'mac-blocked' : 'desktop-blocked'};
  }
  function critical() {
    const recorder = document.querySelector('[data-speaking-recorder]')?.dataset.recorderState;
    return !!document.querySelector('[data-quiz-timer]') || ['requesting','recording','uploading'].includes(recorder) ||
      !!document.querySelector('dialog[open]:not(#required-device-setup)');
  }
  function complete(dialog, value) {
    const previous = dialog.dataset.complete === 'true';
    dialog.dataset.complete = String(value);
    if (value && dialog.open) dialog.close();
    if (previous !== value) document.dispatchEvent(new CustomEvent('aelms:device-setup-state', {detail:{complete:value}}));
  }
  function refresh() {
    if (refreshing) return;
    const dialog = document.getElementById('required-device-setup');
    if (!dialog) return;
    refreshing = true;
    try {
      const p = platform(), app = install.getStatus(), push = device.getStatus();
      if (app.installed && (push.subscribed || !push.supported && unsupportedActor === actor())) { complete(dialog, true); return; }
      if (!app.installed && app.checking && !app.canPrompt) return;
      if (app.installed && !push.checked && push.message === 'Checking this device…') return;
      if (critical()) { complete(dialog, true); return; }
      complete(dialog, false);
      const text = key => copy(dialog, key);
      dialog.querySelector('[data-setup-device]').textContent = [text(p.os),p.embedded ? text('in_app') : p.browser].filter(Boolean).join(' · ');
      let guide, title, description, status = '', button;
      const unsupported = app.installed && !push.supported;
      if (!app.installed) {
        action = app.canPrompt ? 'install' : 'recheck'; guide = p.guide;
        title = 'install_title'; description = 'install_description'; button = app.canPrompt ? 'install' : 'check';
        status = 'open_app';
      } else if (unsupported) {
        action = 'waive'; title = 'unsupported_title'; description = 'unsupported_description'; button = 'continue';
      } else {
        const blocked = push.permission === 'denied';
        action = blocked || push.disabled || !push.checked || !push.available ? 'recheck' : 'enable';
        title = 'notify_title'; description = blocked ? 'blocked' : 'notify_description';
        guide = blocked ? p.blocked : null; button = action === 'enable' ? 'enable' : 'check';
        if (!push.checked || !push.available) status = push.message === 'Checking this device…' ? 'waiting' : 'error';
      }
      dialog.querySelector('[data-setup-step]').textContent = text(app.installed ? 'step_notify' : 'step_install');
      dialog.querySelector('[data-setup-title]').textContent = text(title);
      dialog.querySelector('[data-setup-description]').textContent = text(description);
      dialog.querySelector('[data-setup-status]').textContent = status ? text(status) : '';
      dialog.querySelectorAll('[data-setup-guide]').forEach(node => { node.hidden = node.dataset.setupGuide !== guide; });
      const primary = dialog.querySelector('[data-setup-primary]');
      primary.textContent = text(button); primary.disabled = app.busy || push.busy;
      primary.setAttribute('aria-busy', String(app.busy || push.busy));
      dialog.querySelector('[data-setup-recheck]').hidden = action === 'recheck' || action === 'waive';
      if (!dialog.open && document.visibilityState === 'visible') {
        document.querySelectorAll('audio,video').forEach(media => media.pause());
        dialog.showModal();
      }
    } finally { refreshing = false; }
  }
  document.addEventListener('cancel', event => {
    if (event.target.id === 'required-device-setup') event.preventDefault();
  }, true);
  document.addEventListener('close', event => {
    if (event.target.id !== 'required-device-setup' || event.target.dataset.complete !== 'true') refresh();
  }, true);
  document.addEventListener('click', event => {
    const primary = event.target.closest('[data-setup-primary]');
    const recheck = event.target.closest('[data-setup-recheck]');
    if (!primary && !recheck) return;
    const dialog = event.target.closest('[data-required-device-setup]');
    if (!dialog) return;
    if (primary && action === 'waive') { unsupportedActor = actor(); complete(dialog, true); return; }
    if (primary && action === 'install') {
      install.requestInstall().catch(() => { dialog.querySelector('[data-setup-status]').textContent = copy(dialog,'error'); });
    } else if (primary && action === 'enable') {
      // Delegation stays synchronous inside the user's activation gesture.
      document.querySelector('#workspace-notifications-panel [data-device-toggle]')?.click();
    } else { install.checkInstallation(); device.refresh(true); }
  });
  ['aelms:device-status','aelms:install-status','aelms:page-ready'].forEach(name => document.addEventListener(name, refresh));
  window.addEventListener('pageshow', refresh);
  window.addEventListener('focus', refresh);
  document.addEventListener('visibilitychange', refresh);
  device.setup = {refresh};
  refresh();
})();
