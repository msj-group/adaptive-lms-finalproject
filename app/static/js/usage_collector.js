/* Page resource scope. */
window.aelmsModules.register(document.currentScript, function (pageScope, pageScript) {
/* Versioned research observations for desktop, tablet and phone browsers.
 * Native click/change/submit activation covers mouse, touch and keyboard.
 * No business request is intercepted.
 * Closed semantic codes only: never read text, answers, URLs, key identities,
 * coordinates, file names, recordings or account/message field values.
 * Research questionnaire interactions are excluded from the observation stream.
 * The bounded acknowledgement outbox is best-effort; phone delivery is not assured.
 */
(function () {
  "use strict";
  var configNode = document.getElementById("research-collector-config");
  var config;
  try { config = configNode ? JSON.parse(configNode.textContent) : window.researchCollectorConfig; }
  catch (_) { return; }
  if (!config || typeof config.schema_version !== "string" ||
      typeof config.scope_token !== "string" || !config.scope_token ||
      !window.fetch || !window.crypto || !window.crypto.getRandomValues) return;

  var CONTEXTS = ["dashboard", "course_list", "course", "settings", "activity_list", "records",
    "lesson", "reader", "search", "assignment", "quiz", "listening", "speaking", "attendance",
    "grades", "announcement", "calendar", "discussion", "messaging", "notifications", "help", "unknown"];
  var ACTIONS = ["navigate", "open", "close", "search", "save", "submit", "answer", "complete",
    "undo_complete", "start", "next", "previous", "retry", "upload", "download", "play", "pause",
    "replay", "seek", "record", "send", "help", "revise", "unknown"];
  var DETAILS = ["visible", "hidden", "busy", "idle", "playing", "buffering", "paused", "ended",
    "started", "finished", "timeout", "network_unknown", "unknown", "changed", "opened", "replay",
    "playback_error", "background", "delivery_gap", "clock_unknown", "phone", "tablet", "desktop",
    "device_unknown", "pointer_supported", "pointer_unsupported", "media_supported", "media_unsupported",
    "visible_supported", "visible_unsupported"];
  var TYPES = ["context_enter", "context_leave", "visible_interval", "action_intent", "request_start",
    "request_finish", "revision_count", "ordinary_help", "media_interval", "media_action",
    "observation_gap", "measurement_support"];
  var UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
  var OUTBOX = "researchCollectorOutbox", SCOPE = "researchCollectorScope", TAB = "researchCollectorTab";
  var policy = config.policy || {};
  var BATCH_SIZE = bounded(policy.batch_size, 1, 50, 30);
  var MAX_BUFFER = bounded(policy.max_buffer, BATCH_SIZE, 200, 200);
  var MAX_ATTEMPTS = 4, MAX_AGE_MS = 1800000, REQUEST_MS = 15000;
  var RETRY_MS = [3000, 12000, 30000], DRAIN_MS = 750;
  var drainTimer = 0, resumeAt = 0;
  var stopped = false, sequence = 0, buffer = [], dropped = 0;
  var sending = false, memoryOutbox = [], storageAvailable = true;
  var inFlightBatches = new Set();
  var pageRef = uuid(), tabRef = uuid();
  // Server contexts can also be session-scoped UUIDv5 references.
  var contextUUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[45][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
  var baseRef = [config.activity_ref, config.book_ref].find(function (ref) { return contextUUID.test(ref); }) || uuid();
  var contextRef = baseRef, navigationRequest = null, readerObserver;
  var readerPages = new WeakSet();
  var page = code(config.page_code, CONTEXTS), context = code(config.context_code, CONTEXTS);
  var activity = code(config.activity_code, CONTEXTS);
  var clock = null, clockBusy = false;
  var viewportTimer = null, declaredViewport = null;
  var visibleStart = document.visibilityState === "visible" ? Date.now() : null;
  var activeContextNode = null;
  var formActions = new WeakMap(), formReservations = new WeakMap(), nodeContexts = new WeakMap(), mediaStates = new WeakMap();
  var pendingRequests = new Map(), revisionTimers = new WeakMap();

  function bounded(value, low, high, fallback) {
    return Number.isInteger(value) && value >= low && value <= high ? value : fallback;
  }
  function code(value, list) { return list.indexOf(value) >= 0 ? value : "unknown"; }
  function uuid() {
    if (window.crypto.randomUUID) return window.crypto.randomUUID();
    var bytes = new Uint8Array(16); window.crypto.getRandomValues(bytes);
    bytes[6] = (bytes[6] & 15) | 64; bytes[8] = (bytes[8] & 63) | 128;
    var text = Array.prototype.map.call(bytes, function (n) { return (n + 256).toString(16).slice(1); }).join("");
    return text.slice(0, 8) + "-" + text.slice(8, 12) + "-" + text.slice(12, 16) + "-" + text.slice(16, 20) + "-" + text.slice(20);
  }
  function guard(fn) { return function (event) { try { fn(event); } catch (_) { /* LMS remains usable. */ } }; }
  function ownScope() {
    try { return !storageAvailable || window.sessionStorage.getItem(SCOPE) === config.scope_token; }
    catch (_) { return true; }
  }
  function readOutbox() {
    if (!storageAvailable) return memoryOutbox;
    try {
      var list = JSON.parse(window.sessionStorage.getItem(OUTBOX) || "[]");
      return Array.isArray(list) ? list : [];
    } catch (_) { storageAvailable = false; return memoryOutbox; }
  }
  function writeOutbox(list) {
    memoryOutbox = list;
    if (storageAvailable) {
      try { window.sessionStorage.setItem(OUTBOX, JSON.stringify(list)); }
      catch (_) { storageAvailable = false; }
    }
  }
  function ownEntry(entry) {
    return entry && entry.scope === config.scope_token && UUID.test(entry.batch_ref) &&
      Array.isArray(entry.events) && entry.events.length > 0 && entry.events.length <= BATCH_SIZE &&
      Number.isInteger(entry.created_at_ms) && Number.isInteger(entry.attempts) && entry.attempts >= 0;
  }
  function stop() {
    stopped = true; buffer = []; dropped = 0;
    pageScope.clearTimeout(drainTimer);
    // Late responses must never erase a newer login/configuration's outbox.
    writeOutbox(readOutbox().filter(function (entry) { return !ownEntry(entry); }));
  }
  function envelope(fields) {
    return Object.assign({schema_version: config.schema_version, scope_token: config.scope_token}, fields || {});
  }
  function sameOriginPath(url) {
    try { var parsed = new URL(url, window.location.href); return parsed.origin === window.location.origin; }
    catch (_) { return false; }
  }
  function post(url, body, keepalive) {
    if (!sameOriginPath(url)) return Promise.reject(new Error("invalid_endpoint"));
    // Older mobile browsers can cancel a page but cannot combine two signals.
    // Let pageScope supply its own signal there, so calibration cannot abort setup.
    var canCombine = window.AbortSignal && typeof window.AbortSignal.any === "function";
    var controller = window.AbortController && (keepalive || canCombine) ? new AbortController() : null;
    var timer = controller ? pageScope.setTimeout(function () { controller.abort(); }, REQUEST_MS) : null;
    return pageScope.fetch(url, {method: "POST", credentials: "same-origin", keepalive: !!keepalive,
      signal: controller ? controller.signal : undefined,
      headers: {"Content-Type": "application/json", "X-CSRFToken": config.csrf}, body: JSON.stringify(body)})
      .then(function (response) { if (timer) pageScope.clearTimeout(timer); return response; }, function (error) {
        if (timer) pageScope.clearTimeout(timer); throw error;
      });
  }
  function jsonPost(url, body, terminalErrors) {
    return post(url, envelope(body), false).then(function (response) {
      return response.json().then(function (data) {
        if (data.scope_valid === false || data.collecting === false) stop();
        if (!response.ok && !(terminalErrors && response.status < 500 && response.status !== 429)) throw new Error("request_unconfirmed");
        return data;
      });
    });
  }
  function clockFields() {
    if (clock && Math.abs((Date.now() - clock.wall) - (window.performance.now() - clock.mono)) > 100) clock = null;
    return clock ? {clock_offset_ms: clock.offset, clock_uncertainty_ms: clock.uncertainty} : {};
  }
  function calibrateClock() {
    if (clockBusy || stopped || !config.clock_url) return;
    clockBusy = true;
    var before = Date.now(), started = window.performance.now();
    Promise.resolve().then(function () {
      return jsonPost(config.clock_url, {client_at_ms: before});
    }).then(function (data) {
      var elapsed = window.performance.now() - started, after = Date.now();
      if (Number.isInteger(data.server_now_ms) && elapsed < 10000 && Math.abs(after - before - elapsed) <= 100) {
        clockFields();
        var recovered = clock === null;
        clock = {offset: Math.round(data.server_now_ms - (before + after) / 2), uncertainty: Math.ceil(elapsed / 2) + 1,
          wall: after, mono: window.performance.now()};
        if (recovered) {
          // Fresh measurements after recovery; never rewrite a previously queued batch's clock.
          declareMeasurementSupport();
          record("context_enter", {detail_code: "visible"});
          if (!pageScope.signal.aborted) flush(false);
        }
      } else { clock = null; }
    }).catch(function () { clock = null; }).then(function () { clockBusy = false; });
  }
  function record(type, fields) {
    if (stopped || !ownScope() || TYPES.indexOf(type) < 0) return;
    fields = fields || {};
    var event = {event_uid: UUID.test(fields.event_uid) ? fields.event_uid : uuid(), event_type: type, page_code: page, context_code: context,
      activity_code: activity, context_ref: contextRef, client_at_ms: Date.now(),
      client_sequence: ++sequence, page_ref: pageRef, tab_ref: tabRef};
    ["action_ref", "attempt_ref"].forEach(function (key) { if (UUID.test(fields[key])) event[key] = fields[key]; });
    if (ACTIONS.indexOf(fields.action_code) >= 0) event.action_code = fields.action_code;
    if (DETAILS.indexOf(fields.detail_code) >= 0) event.detail_code = fields.detail_code;
    if (Number.isInteger(fields.count) && fields.count >= 1 && fields.count <= 1000) event.count = fields.count;
    if (Number.isInteger(fields.client_at_ms)) event.client_at_ms = fields.client_at_ms;
    if (Number.isInteger(fields.interval_started_at_ms) && fields.interval_started_at_ms <= event.client_at_ms &&
        event.client_at_ms - fields.interval_started_at_ms <= 45000) event.interval_started_at_ms = fields.interval_started_at_ms;
    buffer.push(event);
    while (buffer.length > MAX_BUFFER) { buffer.shift(); dropped += 1; }
    if (buffer.length >= BATCH_SIZE) flush(false);
  }
  function viewportClass() {
    var width = window.innerWidth || 0;
    return width > 0 ? (width < 640 ? "phone" : width < 1024 ? "tablet" : "desktop") : "device_unknown";
  }
  function declareViewport(force) {
    var next = viewportClass();
    if (force || next !== declaredViewport) {
      declaredViewport = next;
      record("measurement_support", {detail_code: next});
    }
  }
  function declareMeasurementSupport() {
    record("measurement_support", {detail_code: document.visibilityState ? "visible_supported" : "visible_unsupported"});
    // API availability is not evidence of a physical mouse. Semantic action
    // collection does not require PointerEvent or record pressed keys.
    record("measurement_support", {detail_code: window.PointerEvent ? "pointer_supported" : "pointer_unsupported"});
    record("measurement_support", {detail_code: typeof document.createElement("audio").canPlayType === "function" ? "media_supported" : "media_unsupported"});
    // These are coarse viewport classes, not physical device identification.
    // A narrow desktop window can report phone; never use this as a fingerprint.
    declareViewport(true);
  }
  // Keep the existing tab/session boundary and immutable timestamps on every retry.
  // Count queued events, so a few small page transitions cannot evict a full batch.
  function pendingBatches(now) {
    var size = 0;
    var list = readOutbox().filter(function (entry) {
      if (!ownEntry(entry)) return false;
      if (now - entry.created_at_ms > MAX_AGE_MS ||
          (entry.attempts >= MAX_ATTEMPTS && !inFlightBatches.has(entry.batch_ref) && !(entry.nextAt > now))) {
        dropped += entry.events.length;
        return false;
      }
      size += entry.events.length;
      return true;
    });
    while (buffer.length) {
      var events = buffer.splice(0, BATCH_SIZE);
      size += events.length;
      while (size > MAX_BUFFER && list.length) {
        // Prefer an expired retry over a request still awaiting its first response.
        var oldest = list.findIndex(function (item) {
          return !inFlightBatches.has(item.batch_ref) && !(item.nextAt > now);
        });
        var removed = list.splice(Math.max(0, oldest), 1)[0];
        size -= removed.events.length;
        dropped += removed.events.length;
      }
      list.push({scope: config.scope_token, batch_ref: uuid(), events: events,
        created_at_ms: now, attempts: 0, dropped: Math.min(dropped, 100000), clock: clockFields()});
      dropped = 0;
    }
    writeOutbox(list);
    return list;
  }
  function scheduleDrain(delay) {
    if (stopped || pageScope.signal.aborted || !ownScope()) return;
    pageScope.clearTimeout(drainTimer);
    drainTimer = pageScope.setTimeout(guard(function () { drain(false); }), Math.max(0, delay));
  }
  function settleEntry(batchRef, data) {
    var acknowledged = [];
    [data.accepted_event_uids, data.rejected_event_uids].forEach(function (list) {
      if (Array.isArray(list)) acknowledged = acknowledged.concat(list.filter(function (id) { return UUID.test(id); }));
    });
    writeOutbox(readOutbox().filter(function (entry) {
      if (!ownEntry(entry) || entry.batch_ref !== batchRef) return true;
      entry.events = entry.events.filter(function (event) { return acknowledged.indexOf(event.event_uid) < 0; });
      return entry.events.length > 0;
    }));
  }
  function deliver(entry, list) {
    inFlightBatches.add(entry.batch_ref);
    entry.attempts += 1;
    // The next page in this tab must allow time for an outstanding acknowledgement.
    entry.nextAt = Date.now() + REQUEST_MS;
    writeOutbox(list);
    var attempt = entry.attempts;
    var body = envelope(Object.assign({batch_ref: entry.batch_ref, attempt_ref: uuid(), client_now_ms: Date.now(),
      events: entry.events, dropped_client: entry.dropped}, entry.clock || {}));
    // These small, bounded batches can complete across a workspace page change.
    return post(config.batch_url, body, true).then(function (response) {
      if (response.status === 429) {
        var seconds = Number(response.headers.get("Retry-After")) || 60;
        resumeAt = Date.now() + Math.min(MAX_AGE_MS, Math.max(1000, seconds * 1000));
      }
      return response.json().then(function (data) {
        if (!ownScope() || stopped) return;
        if (data.scope_valid === false || data.collecting === false) { stop(); return; }
        if (response.ok) settleEntry(entry.batch_ref, data);
      });
    }).catch(function () { /* Missing acknowledgements stay queued. */ }).finally(function () {
      inFlightBatches.delete(entry.batch_ref);
      if (!ownScope() || stopped) return;
      var pending = readOutbox();
      var remaining = pending.find(function (item) { return ownEntry(item) && item.batch_ref === entry.batch_ref; });
      if (remaining && remaining.attempts === attempt) {
        remaining.nextAt = Math.max(resumeAt, Date.now() + (RETRY_MS[attempt - 1] || 0));
        writeOutbox(pending);
      }
      if (pending.length) scheduleDrain(DRAIN_MS);
    });
  }
  function drain(urgent, list) {
    if (stopped || !ownScope() || pageScope.signal.aborted || navigator.onLine === false) return;
    var now = Date.now();
    if (resumeAt > now) { scheduleDrain(resumeAt - now); return; }
    if (sending && !urgent) return;
    list = list || pendingBatches(now);
    var next = Infinity;
    var eligible = list.filter(function (entry) {
      if (inFlightBatches.has(entry.batch_ref)) return false;
      if (entry.nextAt > now) { next = Math.min(next, entry.nextAt); return false; }
      return entry.attempts < MAX_ATTEMPTS;
    });
    if (!eligible.length) {
      if (next < Infinity) scheduleDrain(next - now);
      return;
    }
    if (urgent) return deliver(eligible[eligible.length - 1], list);
    sending = true;
    return deliver(eligible[0], list).finally(function () {
      sending = false;
    });
  }
  function flush(urgent) {
    if (stopped || !ownScope() || pageScope.signal.aborted) return;
    drain(urgent, pendingBatches(Date.now()));
  }

  function insideResearch(node) { return !!(node && node.closest && node.closest("[data-research-exclude],[data-required-device-setup]")); }
  function visible(node) { return node && !node.hidden && node.getClientRects().length > 0; }
  function detectContext() {
    var declared = document.querySelector("[data-research-context]:not([hidden])");
    var next = declared && visible(declared) ? code(declared.getAttribute("data-research-context"), CONTEXTS) : code(config.context_code, CONTEXTS);
    var node = declared && visible(declared) ? declared : null;
    var announcement = document.querySelector("[data-announcement-popup][open] [data-announcement-reader]");
    var reader = document.querySelector("[data-atlas-reader]");
    var search = document.querySelector("[data-workspace-search][open]");
    if (visible(search)) { next = "search"; node = search; }
    else if (visible(announcement)) { next = "announcement"; node = announcement; }
    else if (visible(reader)) { next = "reader"; node = reader; }
    else if (visible(document.querySelector("[data-student-reader]"))) {
      next = "reader"; node = document.querySelector("[data-student-reader]");
    }
    if (next === context && node === activeContextNode) return;
    closeVisibleInterval();
    mediaTick();
    record("context_leave", {detail_code: "finished"});
    context = next; activity = next === "reader" ? code(config.activity_code, CONTEXTS) : next;
    contextRef = next === config.context_code || next === "reader" && UUID.test(config.book_ref)
      ? baseRef : (node && nodeContexts.get(node) || uuid());
    activeContextNode = node;
    if (node) nodeContexts.set(node, contextRef);
    record("context_enter", {detail_code: "started"});
  }
  function closeVisibleInterval() {
    if (visibleStart === null) return;
    var now = Date.now(), elapsed = now - visibleStart;
    if (elapsed > 0 && elapsed <= 45000) {
      record("visible_interval", {interval_started_at_ms: visibleStart, client_at_ms: now, detail_code: "visible"});
    } else if (elapsed > 45000 || elapsed < 0) {
      record("observation_gap", {detail_code: elapsed < 0 ? "clock_unknown" : "background"});
      if (elapsed < 0) clock = null;
    }
    visibleStart = document.visibilityState === "visible" ? now : null;
  }
  var ACTION_MAP = {
    lesson_complete: "complete", lesson_undo_complete: "undo_complete", lesson_open: "open", course_open: "open",
    course_outline: "navigate", activity_open: "open", activity_filter: "search", search_submit: "search", search_result: "open",
    quiz_start: "start", listening_start: "start", quiz_save: "save", listening_save: "save",
    quiz_submit: "submit", listening_submit: "submit", quiz_previous: "previous", listening_previous: "previous",
    quiz_next: "next", listening_next: "next", listening_save_next: "next", quiz_question_jump: "navigate",
    quiz_bookmark: "save", assignment_submit: "submit", speaking_submit: "upload", speaking_file_select: "upload",
    speaking_record_start: "record", speaking_record_stop: "record", speaking_record_again: "retry",
    material_download: "download", material_external_link: "open", discussion_reply: "send", message_send: "send",
    notification_open: "open", notification_read: "save", nav_logout: "close",
    help_open: "help", nav_help: "help", nav_search: "search", notification_read_all: "save"
  };
  function actionCode(node) {
    if (!node) return null;
    if (node.matches("[data-media-play]")) {
      var host = node.closest("[data-course-media]");
      var media = host && host.querySelector("audio:not([hidden]),video:not([hidden])");
      return media && !media.paused ? "pause" : "play";
    }
    if (node.matches("[data-media-skip],[data-media-seek]")) return "seek";
    if (node.matches("[data-play-pin],[data-reader-next]")) return "open";
    if (node.matches("[data-close-player],[data-close-outline]")) return "close";
    if (node.matches("[data-reader-fullscreen],[data-media-fullscreen],[data-media-pip]")) return "open";
    if (node.matches("[data-quiz-save-retry]")) return "retry";
    var explicit = node.getAttribute("data-research-action");
    if (ACTIONS.indexOf(explicit) >= 0) return explicit;
    var identity = node.getAttribute("data-research-id") || node.getAttribute("data-research-form");
    if (Object.prototype.hasOwnProperty.call(ACTION_MAP, identity)) return ACTION_MAP[identity];
    if (/^nav_(dashboard|courses|activities|records|calendar|messages|settings|notifications|account|display|more|assignments|quizzes|listening|speaking|attendance|grades|announcements|discussions|logout)$/.test(identity || "")) return "navigate";
    if (node.matches('a[href],summary')) return node.matches('summary') ? 'open' : 'navigate';
    if (node.matches('button,input[type="button"],input[type="submit"]')) return 'unknown';
    if (node.matches('form')) return 'submit';
    return null;
  }
  function activate(action, detail) {
    var ref = uuid(); record("action_intent", {action_ref: ref, action_code: action, detail_code: detail});
    if (action === "help") record("ordinary_help", {action_ref: ref, action_code: "help", detail_code: "opened"});
    return {action_ref: ref, action_code: action, at: Date.now()};
  }
  function hiddenReference(form, name, value) {
    var field = form.querySelector("input[type='hidden'][name='" + name + "']");
    if (!field) { field = document.createElement("input"); field.type = "hidden"; field.name = name; form.appendChild(field); }
    field.value = value;
  }
  function beginRequest(options) {
    options = options || {};
    var form = options.form;
    var action = form && formActions.get(form);
    if (!action && UUID.test(options.action_ref) && ACTIONS.indexOf(options.action_code) >= 0) {
      action = {action_ref: options.action_ref, action_code: options.action_code};
    }
    if (!action && form && actionCode(form)) {
      action = activate(actionCode(form)); formActions.set(form, action);
    }
    if (!action && ACTIONS.indexOf(options.action_code) >= 0) action = activate(options.action_code);
    if (!action) return null;
    var reserved = form && formReservations.get(form);
    if (options.reuse_reserved && reserved && reserved.used && pendingRequests.has(reserved.attempt_ref)) {
      return reserved.attempt_ref;
    }
    var attempt = reserved && !reserved.used && reserved.action_ref === action.action_ref ? reserved.attempt_ref : uuid();
    if (reserved) reserved.used = true;
    pendingRequests.set(attempt, {action_ref: action.action_ref, action_code: action.action_code, at: Date.now()});
    record("request_start", {action_ref: action.action_ref, attempt_ref: attempt, action_code: action.action_code, detail_code: "started"});
    if (form && (form.getAttribute("method") || "get").toLowerCase() === "post") {
      hiddenReference(form, "research_action_ref", action.action_ref);
      hiddenReference(form, "research_attempt_ref", attempt);
      hiddenReference(form, "research_context_ref", contextRef);
      hiddenReference(form, "research_scope_token", config.scope_token);
      hiddenReference(form, "research_context_code", context);
    }
    return attempt;
  }
  function finishRequest(attempt, detail) {
    var request = pendingRequests.get(attempt);
    if (!request || ["finished", "timeout", "network_unknown", "unknown"].indexOf(detail) < 0) return;
    record("request_finish", {action_ref: request.action_ref, attempt_ref: attempt, action_code: request.action_code, detail_code: detail,
      interval_started_at_ms: request.at});
    pendingRequests.delete(attempt);
  }
  function onClick(event) {
    if (!event.target || insideResearch(event.target)) return;
    var target = event.target.closest("a, button, summary, input[type='submit'], input[type='button'], [data-research-action]");
    if (!target || target.disabled) return;
    var action = actionCode(target);
    if (!action) return;
    var logical = activate(action, target.hasAttribute("data-research-learning") ? "started" : null);
    var form = target.form;
    if (form) formActions.set(form, logical);
  }
  function onSubmit(event) {
    var form = event.target;
    if (!form || insideResearch(form)) return;
    var action = actionCode(form);
    if (!action) return;
    var logical = formActions.get(form);
    if (!logical || Date.now() - logical.at > 1000) { logical = activate(action); formActions.set(form, logical); }
    // Prepare join hints before a progressive owner constructs FormData. A
    // cancelled/confirmation-delayed submit is not an observed request start.
    var reservation = {action_ref: logical.action_ref, attempt_ref: uuid(), used: false};
    formReservations.set(form, reservation);
    if ((form.getAttribute("method") || "get").toLowerCase() === "post") {
      hiddenReference(form, "research_action_ref", reservation.action_ref);
      hiddenReference(form, "research_attempt_ref", reservation.attempt_ref);
      hiddenReference(form, "research_context_ref", contextRef);
      hiddenReference(form, "research_scope_token", config.scope_token);
      hiddenReference(form, "research_context_code", context);
    }
    Promise.resolve().then(guard(function () {
      if (!event.defaultPrevented && !reservation.used) beginRequest({form: form});
      flush(true);
    }));
  }
  var REVISIONS = {quiz_option: 1, listening_option: 1, search_filter: 1, activity_filter: 1};
  function onChange(event) {
    var target = event.target;
    if (target && !insideResearch(target) && target.matches("[data-media-seek],[data-media-speed],[data-audio-speed-select]")) {
      var action = target.matches("[data-media-seek]") ? "seek" : "revise";
      var logicalMedia = activate(action);
      record("media_action", {action_ref: logicalMedia.action_ref, action_code: action, detail_code: "started"});
      return;
    }
    if (!target || insideResearch(target)) return;
    // Whitelist controls, never inspect values or infer which option was selected.
    if (!target.matches("select, input[type='radio'], input[type='checkbox']")) return;
    if (!REVISIONS[target.getAttribute('data-research-id')]) { activate('revise'); return; }
    var logical = activate(target.getAttribute("data-research-id") === "quiz_option" || target.getAttribute("data-research-id") === "listening_option" ? "answer" : "search");
    if (target.form) formActions.set(target.form, logical);
    var pending = revisionTimers.get(target) || {count: 0, timer: null};
    if (pending.timer) pageScope.clearTimeout(pending.timer);
    pending.count = Math.min(1000, pending.count + 1);
    pending.timer = pageScope.setTimeout(guard(function () {
      record("revision_count", {action_ref: logical.action_ref, action_code: "revise", detail_code: "changed", count: pending.count});
      revisionTimers.delete(target);
    }), 250);
    revisionTimers.set(target, pending);
  }

  function mediaInterval(node, now) {
    var state = mediaStates.get(node);
    if (!state) return;
    if (state.since === null) {
      // Resuming a visible tab does not necessarily fire play/playing again.
      // Start a fresh interval, never bridge time while the tab was hidden.
      if (document.visibilityState === "visible" && !node.paused && !node.ended) state.since = now;
      return;
    }
    var elapsed = now - state.since;
    if (elapsed > 0 && elapsed <= 45000) {
      record("media_interval", {interval_started_at_ms: state.since, client_at_ms: now, detail_code: state.kind});
    }
    state.since = document.visibilityState === "visible" && !node.paused && !node.ended ? now : null;
  }
  function bindMedia() {
    document.querySelectorAll("audio[data-research-media],video[data-research-media]").forEach(function (node) {
      if (mediaStates.has(node)) return;
      var state = {since: null, kind: "playing", hadPlayback: false, ended: false}; mediaStates.set(node, state);
      ["play", "playing", "waiting", "stalled", "pause", "ended", "error", "seeked"].forEach(function (type) {
        pageScope.listen(node, type, guard(function () {
          var now = Date.now(); mediaInterval(node, now);
          if (type === "play") {
            record("media_action", {action_code: state.ended ? "replay" : "play", detail_code: state.ended ? "replay" : "started"});
            state.hadPlayback = true; state.ended = false;
          } else if (type === "error") record("media_action", {detail_code: "playback_error"});
          else if (type === "seeked") record("media_action", {action_code: "seek", detail_code: "started"});
          else if (type === "pause" || type === "ended") record("media_action", {action_code: "pause", detail_code: type === "ended" ? "ended" : "paused"});
          // Seeking a stalled player is not evidence that playback recovered.
          if (type === "waiting" || type === "stalled") state.kind = "buffering";
          else if (type === "playing") state.kind = "playing";
          state.ended = type === "ended" || state.ended;
          state.since = document.visibilityState === "visible" && !node.paused && !node.ended ? now : null;
        }));
      });
    });
  }
  function mediaTick() {
    document.querySelectorAll("audio[data-research-media],video[data-research-media]").forEach(function (node) { mediaInterval(node, Date.now()); });
  }

  function bindReaderPages() {
    if (!UUID.test(config.book_ref) || !window.IntersectionObserver) return;
    var reader = document.querySelector('[data-student-reader], .worksheet-reader');
    if (!reader) return;
    if (!readerObserver) {
      readerObserver = pageScope.createObserver(IntersectionObserver, guard(function (entries) {
        if (context !== "reader" || document.visibilityState !== "visible") return;
        entries.forEach(function (entry) {
          if (!entry.isIntersecting) return;
          var ordinal = Number(entry.target.dataset.bookPage);
          if (Number.isInteger(ordinal) && ordinal >= 1 && ordinal <= 1000) {
            record("context_enter", {detail_code: "opened", count: ordinal});
          }
        });
      }), {rootMargin: "-35% 0px -35% 0px"});
    }
    reader.querySelectorAll("[data-book-page]").forEach(function (node) {
      if (!readerPages.has(node)) { readerPages.add(node); readerObserver.observe(node); }
    });
  }

  function heartbeat() {
    if (stopped || !ownScope()) { stop(); return; }
    closeVisibleInterval(); mediaTick();
    pendingRequests.forEach(function (request, attempt) {
      if (Date.now() - request.at > 120000) finishRequest(attempt, "timeout");
    });
    flush(false);
  }
  try {
    try {
      window.sessionStorage.setItem(SCOPE, config.scope_token);
      var existingTab = window.sessionStorage.getItem(TAB);
      if (UUID.test(existingTab)) tabRef = existingTab;
      else window.sessionStorage.setItem(TAB, tabRef);
    } catch (_) { storageAvailable = false; }
    if (pendingBatches(Date.now()).length) scheduleDrain(DRAIN_MS);
    declareMeasurementSupport();
    record("context_enter", {detail_code: "started"});
    if (page === 'notifications' && UUID.test(config.device_launch_ref)) {
      record('context_enter', {event_uid:config.device_launch_ref, detail_code:'opened'});
      var launchURL = new URL(location.href);
      if (launchURL.searchParams.has('device_launch')) {
        launchURL.searchParams.delete('device_launch');
        history.replaceState(history.state, '', launchURL);
      }
    }
    pageScope.listen(document, "click", guard(onClick), true);
    pageScope.listen(document, "toggle", guard(function (event) {
      if (event.target && event.target.matches("[data-focus-outline]")) activate(event.target.open ? "open" : "close");
    }), true);
    pageScope.listen(document, "change", guard(onChange), true);
    pageScope.listen(document, "submit", guard(onSubmit), true);
    pageScope.listen(window, "resize", guard(function () {
      if (viewportTimer) pageScope.clearTimeout(viewportTimer);
      viewportTimer = pageScope.setTimeout(guard(function () {
        viewportTimer = null; declareViewport(false);
      }), 250);
    }));
    pageScope.listen(window, "online", guard(function () { calibrateClock(); flush(false); }));
    pageScope.listen(document, "visibilitychange", guard(function () {
      closeVisibleInterval(); mediaTick();
      if (document.visibilityState === "visible") { visibleStart = Date.now(); calibrateClock(); flush(false); }
      else { visibleStart = null; record('observation_gap', {detail_code:'background'}); flush(true); }
    }));
    var leavePage = guard(function () {
      closeVisibleInterval(); mediaTick(); record("context_leave", {detail_code: "finished"}); visibleStart = null; flush(true);
    });
    pageScope.listen(window, 'pagehide', leavePage);
    pageScope.listen(document, 'aelms:navigation-start', guard(function () {
      if (navigationRequest) finishRequest(navigationRequest, "unknown");
      navigationRequest = beginRequest({action_code: "navigate"});
    }));
    pageScope.listen(document, 'aelms:page-leaving', guard(function () {
      if (navigationRequest) finishRequest(navigationRequest, "finished");
      navigationRequest = null;
      leavePage();
    }));
    pageScope.listen(document, 'aelms:navigation-end', guard(function () {
      if (navigationRequest) { finishRequest(navigationRequest, "unknown"); navigationRequest = null; flush(true); }
    }));
    pageScope.listen(window, "pageshow", guard(function (event) {
      if (event.persisted) { visibleStart = Date.now(); record("context_enter", {detail_code: "started"}); calibrateClock(); flush(false); }
    }));
    bindMedia(); detectContext(); bindReaderPages(); calibrateClock();
    if (window.MutationObserver) {
      var mutationPending = false;
      pageScope.createObserver(MutationObserver, guard(function () {
        if (mutationPending) return; mutationPending = true;
        pageScope.setTimeout(guard(function () { mutationPending = false; detectContext(); bindMedia(); bindReaderPages(); }), 100);
      })).observe(document.getElementById("workspace-content") || document.body,
        {childList: true, subtree: true, attributes: true, attributeFilter: ["hidden", "open", "data-research-context", "data-recorder-state"]});
    }
    window.researchCollector = Object.freeze({beginRequest: beginRequest, finishRequest: finishRequest,
      actionFor: function (form) { var action = formActions.get(form); return action ? action.action_ref : null; }});
    pageScope.setInterval(guard(heartbeat), bounded(policy.flush_ms, 5000, 30000, 15000));
    pageScope.setInterval(guard(calibrateClock), 300000);
    pageScope.setTimeout(guard(function () { flush(false); }), 1000);
  } catch (_) { stop(); }
}());
});
