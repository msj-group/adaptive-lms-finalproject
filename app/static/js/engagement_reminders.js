/* Operational presence and voluntary exit confirmation, not research evidence. */
(() => {
  'use strict';
  if (window.aelmsEngagement) return;
  const settings = {...document.currentScript.dataset};
  const actor = document.querySelector('meta[name="aelms-device-account"]')?.content;
  const accountMatches = () => actor && document.querySelector('meta[name="aelms-device-account"]')?.content === actor;
  const t = value => window.aelmsUI?.t(value) || value;
  const approved = new WeakSet();
  let surveyShown = false, confirmationShown = false, activeDialog = null, visit = null;
  let sending = false, loggingOut = false;
  const endpoint = settings.presenceUrl;

  async function pulse(extra = {}) {
    if (!accountMatches() || loggingOut) return null;
    const setup = document.querySelector('[data-required-device-setup]');
    const body = {visible:document.visibilityState === 'visible' && (!setup || setup.dataset.complete === 'true'),
      survey_expected:Boolean(document.getElementById('research-collector-config')),
      survey_shown:surveyShown, confirmation_shown:confirmationShown, visit, ...extra};
    const response = await fetch(endpoint, {method:'POST', credentials:'same-origin', cache:'no-store', keepalive:true,
      headers:{'Content-Type':'application/json', 'X-CSRFToken':document.querySelector('meta[name="csrf-token"]')?.content || ''},
      body:JSON.stringify(body), signal:AbortSignal.timeout(2500)});
    if (!response.ok || !accountMatches()) return null;
    const result = await response.json();
    if (result.visit && visit && visit !== result.visit) {
      // A genuine new visit resets acknowledgements; navigation within a visit does not.
      surveyShown = confirmationShown = false;
    }
    visit = result.visit || visit;
    return result;
  }
  function safelyPulse(extra) { return pulse(extra).catch(() => null); }
  async function heartbeat() {
    if (sending || document.visibilityState !== 'visible') return;
    sending = true;
    try { await safelyPulse(); } finally { sending = false; }
  }
  function acknowledge(form) {
    confirmationShown = true;
    let input = form.querySelector('input[name="engagement_confirmed"]');
    if (!input) {
      input = document.createElement('input'); input.type = 'hidden'; input.name = 'engagement_confirmed';
      form.appendChild(input);
    }
    input.value = '1';
    safelyPulse({confirmation_shown:true});
  }
  function confirmExit(reason, form) {
    return new Promise(resolve => {
      if (activeDialog) { resolve(false); return; }
      const dialog = document.createElement('dialog');
      dialog.className = 'engagement-confirmation';
      dialog.setAttribute('aria-labelledby', 'engagement-exit-title');
      const heading = document.createElement('h2'); heading.id = 'engagement-exit-title';
      heading.textContent = t(reason === 'task' ? 'Would you like to try a short activity?' : 'Would you like to continue a little longer?');
      const message = document.createElement('p');
      message.textContent = t(reason === 'task'
        ? 'You have not completed a learning activity during this visit. You can continue a lesson or finish a short task before leaving.'
        : 'The experience survey has not appeared during this visit. You can continue learning or leave now.');
      const note = document.createElement('p'); note.className = 'engagement-confirmation__note';
      note.textContent = t('The survey may not appear during every visit. Participation is optional.');
      const actions = document.createElement('form'); actions.method = 'dialog';
      const stay = document.createElement('button'); stay.type = 'submit'; stay.value = 'stay'; stay.autofocus = true;
      stay.className = 'btn btn--primary'; stay.textContent = t('Continue learning');
      const leave = document.createElement('button'); leave.type = 'submit'; leave.value = 'leave';
      leave.className = 'btn btn--secondary'; leave.textContent = t('Leave now');
      actions.append(stay, leave); dialog.append(heading, message, note, actions);
      const origin = document.activeElement;
      dialog.addEventListener('close', () => {
        const leaving = dialog.returnValue === 'leave';
        activeDialog = null; dialog.remove();
        if (origin?.isConnected) origin.focus();
        resolve(leaving);
      }, {once:true});
      document.body.appendChild(dialog);
      try {
        dialog.showModal(); activeDialog = dialog;
        requestAnimationFrame(() => {
          if (dialog.open && document.visibilityState === 'visible') acknowledge(form);
        });
      } catch (_) { dialog.remove(); resolve(true); }
    });
  }
  window.aelmsEngagement = {heartbeat};
  document.addEventListener('aelms:device-setup-state', event => {
    if (event.detail.complete) heartbeat();
  });
  window.addEventListener('aelms:survey-rendered', () => {
    if (!accountMatches()) return;
    surveyShown = true; safelyPulse({survey_shown:true});
  });
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') heartbeat();
    // A hidden page is only a hint. The server requires a full departure grace.
  });
  window.addEventListener('pageshow', heartbeat);
  document.addEventListener('submit', async event => {
    const form = event.target;
    if (!accountMatches() || !(form instanceof HTMLFormElement) || settings.role !== 'student' || event.defaultPrevented) return;
    const target = new URL(form.action, location.href);
    if (target.origin !== location.origin || target.pathname !== settings.logoutPath || form.method.toLowerCase() !== 'post') return;
    if (approved.has(form)) { loggingOut = true; return; }
    // The existing unsaved-work confirmation has already obtained this decision.
    if (form.hasAttribute('data-research-resuming-submit')) {
      acknowledge(form); loggingOut = true; return;
    }
    event.preventDefault();
    const submitter = event.submitter;
    const state = await safelyPulse();
    if (state?.enabled && state.exit_reason && !confirmationShown) {
      if (!await confirmExit(state.exit_reason, form)) return;
    }
    approved.add(form);
    form.requestSubmit(submitter || undefined);
  });
  setInterval(heartbeat, 30000);
  heartbeat();
})();
