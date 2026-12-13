/* The pupil continues only in the installed app with a registered push subscription. */
(() => {
  'use strict';
  const device = window.aelmsDevicePush;
  const install = window.aelmsInstallApp;
  if (!device || !install || device.setup) return;

  // Names shown by the browser or operating system, independent of the LMS language.
  const languages = ['ar', 'en', 'fr'];
  const menu = {
    share: ['مشاركة', 'Share', 'Partager'],
    more: ['المزيد', 'More', 'Plus'],
    add_home: ['إضافة إلى الشاشة الرئيسية', 'Add to Home Screen', 'Sur l’écran d’accueil'],
    open_webapp: ['فتح كتطبيق ويب', 'Open as Web App', 'Ouvrir comme app web'],
    edit_actions: ['تعديل الإجراءات', 'Edit Actions', 'Modifier les actions'],
    add: ['إضافة', 'Add', 'Ajouter'],
    install_shortcut: ['التثبيت وإنشاء اختصار', 'Install and create shortcut', 'Installer et créer un raccourci'],
    install: ['تثبيت', 'Install', 'Installer'],
    add_page_to: ['إضافة الصفحة إلى', 'Add page to', 'Ajouter la page à'],
    home_screen: ['الشاشة الرئيسية', 'Home screen', 'Écran d’accueil'],
    add_automatically: ['إضافة تلقائيًا', 'Add automatically', 'Ajouter automatiquement'],
    file: ['ملف', 'File', 'Fichier'],
    add_dock: ['إضافة إلى Dock', 'Add to Dock', 'Ajouter au Dock'],
    cast_share: ['البث والحفظ والمشاركة', 'Cast, save, and share', 'Caster, enregistrer et partager'],
    install_youth: ['تثبيت Youth Learn', 'Install Youth Learn', 'Installer Youth Learn'],
    more_tools: ['المزيد من الأدوات', 'More tools', 'Outils supplémentaires'],
    apps: ['التطبيقات', 'Apps', 'Applications'],
    install_site: ['تثبيت هذا الموقع كتطبيق', 'Install this site as an app', 'Installer ce site en tant qu’application'],
    settings: ['الإعدادات', 'Settings', 'Réglages'],
    system_settings: ['إعدادات النظام', 'System Settings', 'Réglages Système'],
    notifications: ['الإشعارات', 'Notifications', 'Notifications'],
    allow_notifications: ['السماح بالإشعارات', 'Allow Notifications', 'Autoriser les notifications'],
    allow: ['سماح', 'Allow', 'Autoriser'],
    privacy: ['الخصوصية', 'Privacy', 'Confidentialité'],
  };

  function menuLanguage() {
    const language = (navigator.language || navigator.languages?.[0] || 'en').split('-')[0].toLowerCase();
    return languages.includes(language) ? language : 'en';
  }

  function menuText(text, language, os) {
    const index = languages.indexOf(language);
    return text.replace(/\{([a-z_]+)\}/g, (placeholder, key) => {
      let label = menu[key]?.[index];
      if (language === 'fr') {
        if (key === 'settings' && !['iphone','ipad','mac'].includes(os)) label = 'Paramètres';
        if (key === 'add_home' && os === 'android') label = 'Ajouter à l’écran d’accueil';
      }
      return label ? '\u2068' + label + '\u2069' : placeholder;
    });
  }

  let action = '', refreshing = false, unsupportedTeacher = null;
  let welcomeCheck;
  const actor = () => document.querySelector('meta[name="aelms-device-account"]')?.content;
  const copy = (dialog, key) => dialog.querySelector('template[data-setup-copy]').content
    .querySelector(`[data-copy="${key}"]`)?.textContent || '';

  function platform() {
    const ua = navigator.userAgent;
    const ios = /iPhone|iPad|iPod/.test(ua) || navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1;
    const android = /Android/.test(ua);
    const embedded = /; wv\)|FBAN|FBAV|Instagram|MicroMessenger|Line\/|TikTok|Snapchat/.test(ua)
      || ios && !/Safari|CriOS|FxiOS|EdgiOS|OPiOS/.test(ua) && !navigator.standalone;
    const edge = /Edg(?:A|iOS)?\//.test(ua);
    const firefox = /Firefox\/|FxiOS\//.test(ua);
    const samsung = /SamsungBrowser\//.test(ua);
    const safari = /Safari\//.test(ua) && !/Chrome|Chromium|CriOS|FxiOS|Edg|OPR|OPiOS/.test(ua);
    const chromium = /Chrome\/|Chromium\/|CriOS\//.test(ua);
    const os = ios ? (/iPad/.test(ua) || navigator.platform === 'MacIntel' ? 'ipad' : 'iphone')
      : android ? 'android' : /Windows/.test(ua) ? 'windows' : /Mac/.test(ua) ? 'mac'
      : /CrOS/.test(ua) ? 'chromeos' : /Linux/.test(ua) ? 'linux' : 'device';
    const browser = embedded ? 'in_app' : edge ? 'edge' : firefox ? 'firefox' : samsung ? 'samsung'
      : /OPR\/|OPiOS\//.test(ua) ? 'opera' : safari ? 'safari' : chromium ? 'chrome' : '';
    let guide = 'desktop-other';
    if (ios) guide = safari && !embedded ? 'ios-safari' : 'ios-other';
    else if (android) guide = embedded ? 'android-other' : edge ? 'android-edge'
      : samsung ? 'android-samsung' : firefox ? 'android-firefox' : chromium ? 'android-chrome' : 'android-other';
    else if (!embedded) guide = os === 'mac' && safari ? 'mac-safari' : edge ? 'desktop-edge'
      : chromium ? 'desktop-chrome' : 'desktop-other';
    const blocked = ios ? 'ios-blocked' : android ? 'android-blocked'
      : os === 'mac' && safari ? 'mac-blocked' : 'desktop-blocked';
    return {os, browser, guide, blocked};
  }

  function critical() {
    const recorder = document.querySelector('[data-speaking-recorder]')?.dataset.recorderState;
    return !!document.querySelector('[data-quiz-timer]') || ['requesting','recording','uploading'].includes(recorder) ||
      !!document.querySelector('dialog[open]:not(#required-device-setup)');
  }

  function showProjectWelcome() {
    const dialog = document.getElementById('project-welcome');
    const account = actor();
    if (!dialog || !account || document.visibilityState !== 'visible' || critical()) return;
    if (welcomeCheck?.account !== account) welcomeCheck = {account, state:'ready'};
    const check = welcomeCheck;
    if (check.state === 'show') {
      dialog.showModal();
      check.state = 'done';
      return;
    }
    if (check.state !== 'ready' || Date.now() < (check.retryAfter || 0)) return;
    check.state = 'pending';
    const token = document.querySelector('meta[name="csrf-token"]')?.content || '';
    fetch(dialog.dataset.welcomeUrl, {method:'POST', cache:'no-store', credentials:'same-origin',
      headers:{'X-CSRFToken':token}, signal:AbortSignal.timeout(8000)})
      .then(response => {
        if (!response.ok) throw new Error('Welcome announcement unavailable');
        return response.json();
      })
      .then(result => {
        check.state = result.show ? 'show' : 'done';
        refresh();
      })
      .catch(() => { check.state = 'ready'; check.retryAfter = Date.now() + 15000; });
  }

  function complete(dialog, value) {
    const previous = dialog.dataset.complete === 'true';
    dialog.dataset.complete = String(value);
    if (dialog.hasAttribute('data-student-setup')) {
      document.querySelector('[data-student-device-content]')?.toggleAttribute('inert', !value);
    }
    if (value && dialog.hasAttribute('open')) {
      if (typeof dialog.close === 'function') dialog.close();
      else dialog.removeAttribute('open');
    }
    if (previous !== value) document.dispatchEvent(new CustomEvent('aelms:device-setup-state', {detail:{complete:value}}));
  }

  function refresh() {
    if (refreshing) return;
    const dialog = document.getElementById('required-device-setup');
    if (!dialog) return;
    refreshing = true;
    try {
      const student = dialog.hasAttribute('data-student-setup');
      const p = platform(), app = install.getStatus(), push = device.getStatus();
      const inApp = student ? app.running : app.installed;
      if (inApp && (push.subscribed || !student && !push.supported && unsupportedTeacher === actor())) {
        complete(dialog, true);
        if (student) showProjectWelcome();
        return;
      }
      if (inApp && push.permission === 'granted' && !push.checked && push.message === 'Checking this device…') return;
      if (!student && (critical() || !inApp && app.checking && !app.canPrompt ||
          inApp && !push.checked && push.message === 'Checking this device…')) {
        if (critical()) complete(dialog, true);
        return;
      }
      complete(dialog, false);

      const language = menuLanguage();
      if (dialog.dataset.menuLanguage !== language) {
        dialog.querySelectorAll('[data-setup-instruction]').forEach(node => {
          node.textContent = menuText(node.dataset.setupInstruction, language, p.os);
        });
        dialog.dataset.menuLanguage = language;
      }
      const text = key => menuText(copy(dialog, key), language, p.os);
      dialog.dataset.step = inApp ? '2' : '1';
      dialog.querySelector('[data-setup-device]').textContent = [text(p.os), text(p.browser)].filter(Boolean).join(' · ');
      let guide = '', title, description, status = '', button = 'check';
      action = 'recheck';
      const waiting = inApp && !push.checked && push.message === 'Checking this device…';
      if (!inApp) {
        title = app.installed && student ? 'open_title' : 'install_title';
        description = app.installed && student ? 'open_description' : 'install_description';
        if (!window.isSecureContext) {
          description = 'secure_description';
        } else if (app.installed && student) {
          status = 'return_icon';
        } else if (app.canPrompt || app.busy) {
          action = 'install';
          button = 'install';
          description = 'install_direct_description';
        } else {
          guide = p.guide;
        }
      } else if (!push.supported) {
        title = 'unsupported_title';
        description = student ? 'unsupported_description' : 'teacher_unsupported_description';
        if (student) guide = p.os === 'iphone' || p.os === 'ipad' ? 'ios-unsupported'
          : p.os === 'android' ? 'android-other' : p.os === 'mac' && p.browser === 'safari' ? 'mac-unsupported' : 'desktop-other';
        else { action = 'waive'; button = 'continue'; }
      } else {
        title = 'notify_title';
        description = 'notify_description';
        if (push.permission === 'denied') {
          description = 'blocked';
          guide = p.blocked;
        } else if (waiting || push.busy) {
          status = 'waiting';
        } else if (push.checked && push.available && !push.disabled) {
          description = push.permission === 'granted' ? 'connect_description' : 'notify_description';
          action = 'enable';
          button = 'enable';
          if (push.failed) status = 'error';
        } else {
          status = 'error';
        }
      }
      dialog.querySelector('[data-setup-title]').textContent = text(title);
      dialog.querySelector('[data-setup-description]').textContent = text(description);
      dialog.querySelector('[data-setup-status]').textContent = status ? text(status) : '';
      dialog.querySelectorAll('[data-setup-guide]').forEach(node => { node.hidden = node.dataset.setupGuide !== guide; });
      const primary = dialog.querySelector('[data-setup-primary]');
      primary.textContent = text(button);
      primary.disabled = waiting || app.busy || push.busy;
      primary.setAttribute('aria-busy', String(waiting || app.busy || push.busy));
      const copyButton = dialog.querySelector('[data-setup-copy-link]');
      copyButton.hidden = !window.isSecureContext || !(guide.endsWith('-other') || guide.endsWith('-unsupported'));
      if (!dialog.hasAttribute('open') && document.visibilityState === 'visible') {
        document.querySelectorAll('audio,video').forEach(media => media.pause());
        if (typeof dialog.showModal === 'function') dialog.showModal();
        else {
          dialog.setAttribute('open', '');
          dialog.setAttribute('aria-modal', 'true');
          dialog.classList.add('device-setup-legacy');
          primary.focus();
        }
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
    const button = event.target.closest('[data-setup-primary],[data-setup-copy-link]');
    const dialog = button?.closest('[data-required-device-setup]');
    if (!dialog || button.disabled) return;
    const status = dialog.querySelector('[data-setup-status]');
    if (button.hasAttribute('data-setup-copy-link')) {
      if (!navigator.clipboard) { status.textContent = copy(dialog, 'copy_manually'); return; }
      navigator.clipboard.writeText(new URL(dialog.dataset.setupHome, location.href).href)
        .then(() => { status.textContent = copy(dialog, 'copied'); })
        .catch(() => { status.textContent = copy(dialog, 'copy_manually'); });
    } else if (button.hasAttribute('data-setup-primary') && action === 'waive' && !dialog.hasAttribute('data-student-setup')) {
      unsupportedTeacher = actor();
      complete(dialog, true);
    } else if (button.hasAttribute('data-setup-primary') && action === 'install') {
      install.requestInstall().catch(() => { status.textContent = copy(dialog, 'error'); });
    } else if (button.hasAttribute('data-setup-primary') && action === 'enable') {
      device.enable();
    } else {
      install.checkInstallation();
      device.refresh(true);
    }
  });
  ['aelms:device-status','aelms:install-status','aelms:page-ready'].forEach(name => document.addEventListener(name, refresh));
  window.addEventListener('pageshow', refresh);
  window.addEventListener('focus', refresh);
  document.addEventListener('visibilitychange', refresh);
  device.setup = {refresh};
  refresh();
})();
