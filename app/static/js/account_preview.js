(() => {
  "use strict";
  window.addEventListener("pageshow", event => {
    if (event.persisted) window.location.reload();
  });
  document.addEventListener("submit", event => {
    const form = event.target;
    if (form.hasAttribute("data-preview-exit")) return;
    const method = event.submitter?.getAttribute("formmethod") || form.method;
    if (method.toLowerCase() !== "get" && method.toLowerCase() !== "dialog") {
      event.preventDefault();
      event.stopImmediatePropagation();
    }
  }, true);
})();
