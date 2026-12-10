/* The native page jump also works while the reader stays expanded. */
window.aelmsModules.register(document.currentScript, function(scope) {
  'use strict';
  const reader = document.querySelector('[data-teacher-reader]');
  if (!reader) return;
  const form = reader.querySelector('[data-book-jump]');
  const field = form.elements.namedItem('page');
  const target = number => {
    const url = new URL(form.action);
    url.searchParams.set('page', number);
    return url.href;
  };
  scope.listen(form, 'submit', event => {
    const root = document.documentElement;
    if (event.defaultPrevented || !window.aelmsReaderNavigate ||
        (document.fullscreenElement !== root && !root.hasAttribute('data-reader-expanded'))) return;
    event.preventDefault();
    window.aelmsReaderNavigate(target(field.value));
  });
  const legacy = /^#teacher-book-page-(\d+)$/.exec(location.hash);
  const number = Number(legacy?.[1]);
  if (number >= 1 && number <= Number(field.max) && number !== field.valueAsNumber) {
    location.replace(target(number));
  }
});
