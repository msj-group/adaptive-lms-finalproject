/* Page resource scope. */
window.aelmsModules.register(document.currentScript, function (pageScope, pageScript) {
/* Presentation enhancements only. Contact search reads the existing scoped GET
   endpoint without storing content. Native POST, CSRF and nonce protection remain authoritative. */
(function () {
  "use strict";
  var t = window.aelmsUI ? window.aelmsUI.t : function (text) { return text; };
  var emojiCatalog;
  var disposeMessages;
  function enhanceMessages(root) {
  if (disposeMessages) disposeMessages();
  var cleanup = [];
  function listen(target, type, handler, options) {
    pageScope.listen(target, type, handler, options);
    cleanup.push(function () { target.removeEventListener(type, handler, options); });
  }

  root.querySelectorAll("[data-conversation-panel]").forEach(function (panel) {
    var search = panel.querySelector("[data-conversation-search]");
    var input = panel.querySelector("[data-conversation-query]");
    var status = panel.querySelector("[data-conversation-status]");
    var tabs = Array.from(panel.querySelectorAll("[data-chat-tab]"));
    var current = panel.dataset.initialTab || "chats";
    var contacts = panel.querySelector(".messenger-contacts");
    var contactTimer, contactController, contactSequence = 0;
    if (!search || !input || !status) return;
    search.hidden = false;
    panel.querySelector("[data-chat-tabs]").hidden = false;
    function cancelContactSearch() {
      pageScope.clearTimeout(contactTimer);
      contactSequence += 1;
      if (contactController) contactController.abort();
      contactController = null;
      contacts?.removeAttribute("aria-busy");
    }
    cleanup.push(cancelContactSearch);
    async function loadContacts() {
      if (current !== "contacts" || !contacts || !window.fetch || !window.AbortController) return;
      cancelContactSearch();
      var request = new AbortController(); contactController = request;
      var revision = contactSequence;
      var url = new URL(search.action, location.origin);
      url.searchParams.set("q", input.value.trim());
      status.hidden = false; status.textContent = t("Searching…");
      contacts.setAttribute("aria-busy", "true");
      try {
        var response = await pageScope.fetch(url.href, {credentials:"same-origin", cache:"no-store", signal:request.signal});
        if (request.signal.aborted || revision !== contactSequence || current !== "contacts") return;
        if (response.redirected || response.status === 401 || response.status === 403) {
          status.textContent = t("Your session may have ended. Reload the page to sign in again."); return;
        }
        if (!response.ok) throw new Error("Search unavailable");
        var page = new DOMParser().parseFromString(await response.text(), "text/html");
        var incoming = page.querySelector(".messenger-contacts");
        if (!incoming || request.signal.aborted || revision !== contactSequence || current !== "contacts") throw new Error("Search unavailable");
        contacts.replaceChildren(...Array.from(incoming.childNodes));
        var count = contacts.querySelectorAll("[data-contact-row]").length;
        status.textContent = count ? t(count === 1 ? "%(count)s match in the loaded list." : "%(count)s matches in the loaded list.", {count:count}) : t("No matching people.");
      } catch (error) {
        if (!request.signal.aborted && revision === contactSequence) status.textContent = t("Search could not load. Try again.");
      } finally {
        if (contactController === request) { contactController = null; contacts.removeAttribute("aria-busy"); }
      }
    }
    function filter() {
      if (panel.hasAttribute("data-contacts-search-only") && current === "chats") {
        panel.querySelectorAll("[data-conversation-row]").forEach(function (row) { row.hidden = false; });
        status.hidden = true;
        return;
      }
      var query = input.value.trim().toLocaleLowerCase();
      var rows = Array.from(panel.querySelectorAll(current === "chats" ? "[data-conversation-row]" : "[data-contact-row]"));
      var visible = 0;
      rows.forEach(function (row) {
        row.hidden = !row.textContent.toLocaleLowerCase().includes(query);
        if (!row.hidden) visible += 1;
      });
      status.hidden = !query;
      status.textContent = visible ? t(visible === 1 ? "%(count)s match in the loaded list." : "%(count)s matches in the loaded list.", {count:visible}) : t("No matches in this list. Search by name to find someone else.");
    }
    function activate(name) {
      if (name !== "contacts") cancelContactSearch();
      current = name;
      var prompt = t(name === "contacts" ? "Search people" : "Search conversations");
      input.placeholder = prompt;
      search.querySelector("label").textContent = prompt;
      search.hidden = panel.hasAttribute("data-contacts-search-only") && name === "chats";
      panel.querySelector("[data-contact-search-submit]").hidden = name !== "contacts";
      tabs.forEach(function (tab) { tab.setAttribute("aria-selected", String(tab.dataset.chatTab === name)); tab.tabIndex = tab.dataset.chatTab === name ? 0 : -1; });
      panel.querySelectorAll("[data-chat-panel]").forEach(function (section) { section.hidden = section.dataset.chatPanel !== name; section.setAttribute("role", "tabpanel"); });
      filter();
      document.dispatchEvent(new Event('aelms:communication-mounted'));
      if (name === "contacts" && input.value.trim() && window.fetch) loadContacts();
    }
    tabs.forEach(function (tab, index) {
      pageScope.listen(tab, "click", function () { activate(tab.dataset.chatTab); });
      pageScope.listen(tab, "keydown", function (event) {
        var forward = getComputedStyle(panel).direction === "rtl" ? "ArrowLeft" : "ArrowRight";
        var backward = forward === "ArrowLeft" ? "ArrowRight" : "ArrowLeft";
        var next = event.key === "Home" ? 0 : event.key === "End" ? tabs.length - 1 : event.key === forward ? (index + 1) % tabs.length : event.key === backward ? (index + tabs.length - 1) % tabs.length : null;
        if (next !== null) { event.preventDefault(); activate(tabs[next].dataset.chatTab); tabs[next].focus(); }
      });
    });
    pageScope.listen(input, "input", function () {
      filter();
      if (current === "contacts" && window.fetch && window.AbortController) {
        cancelContactSearch(); contactTimer = pageScope.setTimeout(loadContacts, 250);
      }
    });
    pageScope.listen(panel, 'aelms:communication-updated', filter);
    pageScope.listen(input, "keydown", function (event) { if (event.key === "Enter" && current === "chats" && !event.isComposing) { event.preventDefault(); filter(); } });
    pageScope.listen(search, "submit", function (event) {
      if (current === "chats") { event.preventDefault(); filter(); }
      else if (window.fetch && window.AbortController) { event.preventDefault(); loadContacts(); }
    });
    activate(current);
  });

  var timeline = root.querySelector("[data-message-timeline]");
  var latestButton = root.querySelector('[data-message-latest]');
  var unseenMessages = false;
  var followTimeline = false;
  function nearBottom() {
    return !timeline || timeline.scrollHeight - timeline.scrollTop - timeline.clientHeight < 100;
  }
  function scrollToBottom() {
    if (timeline) timeline.scrollTop = timeline.scrollHeight;
  }
  function updateBottomButton() {
    if (latestButton) latestButton.hidden = !unseenMessages || !!root.querySelector('[data-thread-query]')?.value.trim();
  }
  if (latestButton) pageScope.listen(latestButton, 'click', function () {
    scrollToBottom();
    unseenMessages = false;
    updateBottomButton();
    timeline.focus({preventScroll:true});
  });
  if (timeline) {
    var acknowledgedCursor, ackPending = false, retryAcknowledgement;
    async function acknowledgeNotices() {
      var marker = timeline.querySelector('[data-notification-cursor]');
      var csrf = document.querySelector('meta[name="csrf-token"]')?.content;
      var cursor = marker?.dataset.notificationCursor;
      if (!cursor || !csrf || cursor === acknowledgedCursor || ackPending || document.hidden ||
          !timeline.isConnected || !timeline.getClientRects().length || !nearBottom() ||
          root.querySelector('[data-thread-query]')?.value.trim()) return;
      ackPending = true;
      pageScope.clearTimeout(retryAcknowledgement);
      try {
        var response = await pageScope.fetch(marker.dataset.notificationAckUrl, {
          method: 'POST', credentials: 'same-origin', cache: 'no-store',
          body: new URLSearchParams({cursor, csrf_token: csrf})
        });
        if (response.redirected || [400, 401, 403, 404].includes(response.status)) return;
        if (!response.ok) throw new Error('Acknowledgement unavailable');
        var result = await response.json();
        acknowledgedCursor = cursor;
        document.dispatchEvent(new CustomEvent('aelms:notification-count', {detail: result.unread_count}));
        document.dispatchEvent(new Event('aelms:communication-mounted'));
        if (timeline.querySelector('[data-notification-cursor]')?.dataset.notificationCursor !== cursor) {
          retryAcknowledgement = pageScope.setTimeout(acknowledgeNotices, 0);
        }
      } catch (_) {
        retryAcknowledgement = pageScope.setTimeout(acknowledgeNotices, 5000);
      } finally {
        ackPending = false;
      }
    }
    listen(document, 'visibilitychange', acknowledgeNotices);
    listen(window, 'online', acknowledgeNotices);
    cleanup.push(function () { pageScope.clearTimeout(retryAcknowledgement); });
    // Respect message deep links and older-page reading positions.
    if (location.hash) {
      var linkedMessage = null;
      try { linkedMessage = document.getElementById(decodeURIComponent(location.hash.slice(1))); } catch (_) { /* Leave malformed fragments to the browser. */ }
      if (linkedMessage && timeline.contains(linkedMessage)) linkedMessage.scrollIntoView({block:"center"});
    } else if (timeline.dataset.latestPage === "true") {
      scrollToBottom();
    }
    followTimeline = nearBottom();
    pageScope.listen(timeline, "scroll", function () {
      followTimeline = nearBottom();
      if (followTimeline) { unseenMessages = false; updateBottomButton(); acknowledgeNotices(); }
    }, {passive:true});
    pageScope.listen(timeline, 'aelms:communication-updated', function (event) {
      if (event.detail?.newMessages && !event.detail.following) unseenMessages = true;
      updateBottomButton();
      acknowledgeNotices();
    });
    acknowledgeNotices();
  }

  root.querySelectorAll("[data-message-form]").forEach(function (form) {
    var input = form.querySelector("[data-message-input]");
    var count = form.querySelector("[data-message-count]");
    var shortcut = form.querySelector("[data-message-shortcut]");
    var submit = form.querySelector("button[type='submit']");
    if (!input) return;
    var minimum = parseFloat(getComputedStyle(input).minHeight) || 48;
    var maximum = parseFloat(getComputedStyle(input).maxHeight) || 176;
    function updateInput() {
      var follow = nearBottom();
      input.style.height = "auto";
      input.style.height = Math.min(maximum, Math.max(minimum, input.scrollHeight + 2)) + "px";
      if (count) count.textContent = input.value.length + " / " + input.maxLength;
      if (follow) scrollToBottom();
    }
    pageScope.listen(input, "input", updateInput);
    listen(window, "resize", function () {
      var follow = followTimeline;
      updateInput();
      if (follow) scrollToBottom();
    });
    pageScope.listen(input, "keydown", function (event) {
      // Enter sends; Shift+Enter inserts a newline. IME composition never sends.
      if (event.key === "Enter" && !event.shiftKey && !event.isComposing && event.keyCode !== 229 && !event.repeat) {
        event.preventDefault();
        if (input.value.trim() && !form.hasAttribute("aria-busy")) form.requestSubmit(submit);
      }
    });
    if (shortcut) shortcut.hidden = false;
    updateInput();
    var invalid = form.querySelector("[aria-invalid='true']");
    if (invalid) invalid.focus();
    setupEmoji(form, input);
  });


  function catalog(url) {
    if (!emojiCatalog) emojiCatalog = pageScope.fetch(url, {credentials:"omit", cache:"force-cache"}).then(function (response) {
      if (!response.ok) throw new Error(t("Emoji unavailable"));
      return response.json();
    }).then(function (data) { return data.groups.flatMap(function (group) { return group.emoji.map(function (emoji) { return {glyph:emoji[0], name:emoji[1], search:(emoji[1] + " " + emoji[2] + " " + group.name + " " + t(group.name)).toLocaleLowerCase(), group:group.name}; }); }); }).catch(function (error) { emojiCatalog = null; throw error; });
    return emojiCatalog;
  }
  function setupEmoji(form, input) {
    var toggle = form.querySelector("[data-emoji-toggle]");
    var panel = form.querySelector("[data-emoji-panel]");
    if (!toggle || !panel) return;
    var search = panel.querySelector("[data-emoji-search]");
    var category = panel.querySelector("[data-emoji-category]");
    var shortcuts = panel.querySelector("[data-emoji-shortcuts]");
    var tone = panel.querySelector("[data-emoji-tone]");
    var grid = panel.querySelector("[data-emoji-grid]");
    var status = panel.querySelector("[data-emoji-status]");
    var more = panel.querySelector("[data-emoji-more]");
    // Keep the picker inside the shared glass workspace as the draft/composer grows.
    var messageWorkspace = form.closest(".messenger");
    function fitPicker() {
      if (panel.hidden || !messageWorkspace) return;
      var top = messageWorkspace.getBoundingClientRect().top;
      var bottom = form.getBoundingClientRect().top - 8;
      panel.style.setProperty("--message-picker-room", Math.max(0, bottom - top - 8) + "px");
    }
    if (typeof ResizeObserver === "function" && messageWorkspace) {
      var pickerSize = pageScope.createObserver(ResizeObserver, fitPicker);
      pickerSize.observe(messageWorkspace);
      pickerSize.observe(form);
      cleanup.push(function () { pickerSize.disconnect(); });
    }
    listen(window, "resize", fitPicker);
    pageScope.listen(input, "input", function () { pageScope.requestAnimationFrame(fitPicker); });
    var data, visible = [], limit = 80, caretStart = input.selectionStart, caretEnd = input.selectionEnd;
    function rememberCaret() { caretStart = input.selectionStart; caretEnd = input.selectionEnd; }
    ["select", "input", "keyup", "click", "blur"].forEach(function (event) { pageScope.listen(input, event, rememberCaret); });
    function close(restore) { panel.hidden = true; toggle.setAttribute("aria-expanded", "false"); if (restore) toggle.focus(); }
    function selectCategory(value) {
      if (!data) return;
      category.value = value;
      shortcuts.querySelectorAll("button").forEach(function (button) {
        button.setAttribute("aria-pressed", String(button.dataset.emojiGroup === value));
      });
      limit = 80; grid.scrollTop = 0; render();
    }
    shortcuts.querySelectorAll("button").forEach(function (button) {
      pageScope.listen(button, "click", function () { selectCategory(button.dataset.emojiGroup); });
    });
    function render() {
      var query = search.value.trim().toLocaleLowerCase();
      visible = data.filter(function (emoji) {
        if (category.value && emoji.group !== category.value) return false;
        var tones = Array.from(emoji.glyph).filter(function (char) { return char.codePointAt(0) >= 0x1f3fb && char.codePointAt(0) <= 0x1f3ff; });
        if (tone.value === "base" && tones.length || tone.value !== "all" && tone.value !== "base" && !tones.some(function (char) { return char.codePointAt(0) === 0x1f3fa + Number(tone.value); })) return false;
        return !query || emoji.search.includes(query) || emoji.glyph.includes(query);
      });
      var fragment = document.createDocumentFragment();
      visible.slice(0, limit).forEach(function (emoji) {
        var button = document.createElement("button"); button.type = "button"; button.textContent = emoji.glyph; button.title = emoji.name; button.setAttribute("aria-label", emoji.name);
        pageScope.listen(button, "click", function () {
          if (input.value.length - (caretEnd - caretStart) + emoji.glyph.length > input.maxLength) { status.textContent = t("Your message is at the character limit."); return; }
          input.setRangeText(emoji.glyph, caretStart, caretEnd, "end"); rememberCaret(); input.dispatchEvent(new Event("input", {bubbles:true})); input.focus({preventScroll:true});
        }); fragment.appendChild(button);
      });
      grid.replaceChildren(fragment);
      more.hidden = visible.length <= limit;
      status.textContent = visible.length ? t("%(shown)s of %(total)s emoji", {shown:Math.min(limit,visible.length),total:visible.length}) : t("No matching emoji.");
    }
    toggle.hidden = false;
    pageScope.listen(toggle, "click", async function () {
      if (!panel.hidden) { close(false); return; }
      panel.hidden = false; fitPicker(); toggle.setAttribute("aria-expanded", "true"); search.focus();
      if (!data) {
        status.textContent = t("Loading emoji…");
        try {
          data = await catalog(panel.dataset.emojiUrl);
          Array.from(new Set(data.map(function (emoji) { return emoji.group; }))).forEach(function (name) { var option = document.createElement("option"); option.value = name; option.textContent = t(name); category.appendChild(option); });
        } catch (_) { status.textContent = t("Emoji could not be loaded. Close the picker and try again."); return; }
      }
      render();
    });
    panel.querySelector("[data-emoji-close]").addEventListener("click", function () { close(true); });
    [search, tone].forEach(function (field) { pageScope.listen(field, field === search ? "input" : "change", function () { if (data) { limit = 80; grid.scrollTop = 0; render(); } }); });
    pageScope.listen(more, "click", function () { var top = grid.scrollTop; limit += 80; render(); grid.scrollTop = top; });
    listen(document, "pointerdown", function (event) { if (!panel.hidden && !panel.contains(event.target) && !toggle.contains(event.target)) close(false); });
    listen(document, "keydown", function (event) { if (event.key === "Escape" && !panel.hidden) { event.preventDefault(); close(true); } });
    pageScope.listen(form, "submit", function () { close(false); });
  }

  var threadQuery = root.querySelector("[data-thread-query]");
  var searchToggle = root.querySelector("[data-thread-search-toggle]");
  if (threadQuery && searchToggle && timeline) {
    var searchPanel = root.querySelector("[data-thread-search]");
    var threadStatus = root.querySelector("[data-thread-search-status]");
    function filterMessages() {
      var query = threadQuery.value.trim().toLocaleLowerCase(), count = 0, day;
      Array.from(timeline.children).forEach(function (child) {
        if (child.matches(".messenger-date")) { day = child; day.hidden = !!query; }
        else if (child.matches(".messenger-bubble")) {
          var body = child.querySelector(".messenger-bubble__body, textarea");
          child.hidden = !!query && !(body ? body.value || body.textContent : "").toLocaleLowerCase().includes(query);
          if (!child.hidden) { count++; if (day) day.hidden = false; }
        }
      });
      var result = "";
      if (query) {
        if (!count) result = t("No matches");
        else if (count === 1) result = t("One matching message on this page");
        else result = t("%(count)s matching messages on this page", {count:count});
      }
      if (threadStatus.textContent !== result) threadStatus.textContent = result;
      updateBottomButton();
    }
    searchToggle.hidden = false;
    pageScope.listen(searchToggle, "click", function () { searchPanel.hidden = !searchPanel.hidden; searchToggle.setAttribute("aria-expanded", String(!searchPanel.hidden)); if (!searchPanel.hidden) threadQuery.focus(); else { threadQuery.value = ""; filterMessages(); } });
    pageScope.listen(threadQuery, "input", filterMessages);
    pageScope.listen(timeline, 'aelms:communication-updated', filterMessages);
  }
  var infoToggle = root.querySelector("[data-thread-info-toggle]");
  if (infoToggle) { infoToggle.hidden = false; pageScope.listen(infoToggle, "click", function () { var info = root.querySelector("[data-thread-info]"); info.hidden = !info.hidden; infoToggle.setAttribute("aria-expanded", String(!info.hidden)); }); }
  // Move the existing action nodes into a native modal on small screens.
  // Never clone forms, tokens or controls; this is the same authorized POST.
  var actionSheet = document.createElement("dialog");
  actionSheet.className = "messenger-action-sheet";
  actionSheet.setAttribute("aria-labelledby", "message-actions-title");
  actionSheet.innerHTML = '<header><h2 id="message-actions-title"></h2><button type="button" class="messenger-icon-button" data-message-sheet-close></button></header>';
  var sheetClose = actionSheet.querySelector("[data-message-sheet-close]");
  sheetClose.textContent = "×";
  sheetClose.setAttribute("aria-label", t("Close actions"));
  document.body.appendChild(actionSheet);
  var sheetOwner = null;
  var sheetMenu = null;
  var sheetFocus = null;
  function closeActions() { if (actionSheet.open) actionSheet.close(); }
  pageScope.listen(sheetClose, "click", closeActions);
  pageScope.listen(actionSheet, "close", function () {
    if (sheetOwner && sheetMenu) { sheetOwner.appendChild(sheetMenu); sheetOwner.open = false; }
    var returnTo = sheetFocus;
    sheetOwner = sheetMenu = sheetFocus = null;
    if (returnTo && returnTo.isConnected) returnTo.focus({preventScroll:true});
  });
  pageScope.listen(actionSheet, "click", function (event) {
    if (event.target !== actionSheet) return;
    var bounds = actionSheet.getBoundingClientRect();
    if (event.clientY < bounds.top || event.clientX < bounds.left || event.clientX > bounds.right) closeActions();
  });
  var mobileActions = window.matchMedia("(max-width:760px)");
  listen(mobileActions, "change", closeActions);
  listen(root, "toggle", function (event) {
      var details = event.target;
      if (!details.matches('.messenger-message-actions,.messenger-header-actions')) return;
      if (!details.open) return;
      root.querySelectorAll(".messenger-message-actions[open], .messenger-header-actions[open]").forEach(function (other) { if (other !== details) other.open = false; });
      if (mobileActions.matches && typeof actionSheet.showModal === "function") {
        if (actionSheet.open) return;
        sheetOwner = details; sheetMenu = details.querySelector(".messenger-action-menu"); sheetFocus = details.querySelector("summary");
        actionSheet.querySelector("h2").textContent = t(details.matches(".messenger-message-actions") ? "Message actions" : "Conversation actions");
        actionSheet.appendChild(sheetMenu); actionSheet.showModal(); sheetClose.focus();
        return;
      }
      if (timeline && details.matches(".messenger-message-actions")) { var menu = details.querySelector(".messenger-action-menu"); details.toggleAttribute("data-menu-below", details.getBoundingClientRect().top - menu.offsetHeight < timeline.getBoundingClientRect().top + 8); }
  }, true);
  listen(root, "keydown", function (event) {
    var details = event.target.closest('.messenger-message-actions,.messenger-header-actions');
    if (event.key === "Escape" && details?.open && !actionSheet.open) { event.preventDefault(); details.open = false; details.querySelector("summary").focus(); }
  });
  listen(document, "click", function (event) { if (actionSheet.open) return; root.querySelectorAll(".messenger-message-actions[open], .messenger-header-actions[open]").forEach(function (details) { if (!details.contains(event.target)) details.open = false; }); });
  disposeMessages = function () {
    closeActions();
    cleanup.forEach(function (release) { release(); });
    actionSheet.remove();
    disposeMessages = null;
  };
  }
  window.aelmsEnhanceMessages = enhanceMessages;
  window.aelmsDisposeMessages = function () { if (disposeMessages) disposeMessages(); };
  enhanceMessages(document);
})();

});
