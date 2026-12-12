/* One visual indicator for foreground work in the current document. */
(() => {
  "use strict";
  const busySelector = '[aria-busy="true"]:not(.workspace-mobile-nav *), [data-recorder-state="uploading"]';
  const pageImage = '[data-pdf-viewer] .ce-sheet > img, .cb-reader .ce-sheet > img, [data-worksheet-sheet] > img';
  const readerPages = '.sf-reader [data-pdf-viewer], .cb-reader .ce-pages, .worksheet-reader__pages';
  const pendingImages = new Set();
  const regionWaits = new Map();
  const observedImages = new WeakSet();
  const visibleImages = new WeakSet();
  const topLayer = [
    CSS.supports('selector(:modal)') && 'dialog:modal',
    CSS.supports('selector(:popover-open)') && ':popover-open',
  ].filter(Boolean).join(',');
  let overlay, frame, delay, nativeTimer, destination, navigationBody;
  let nativeSource, hasBusyControls;

  function visible(node) {
    if (!node?.isConnected || node.closest('[hidden]')) return false;
    const box = node.getBoundingClientRect();
    return box.width > 0 && box.height > 0 && box.bottom > 0 && box.right > 0 &&
      box.top < innerHeight && box.left < innerWidth && getComputedStyle(node).visibility === "visible";
  }

  function syncRegionWaits(regions, template) {
    for (const [region, wait] of regionWaits) {
      if (regions.has(region)) continue;
      clearTimeout(wait.timer);
      wait.indicator?.remove();
      regionWaits.delete(region);
    }
    for (const region of regions) {
      if (regionWaits.has(region)) continue;
      const wait = {};
      regionWaits.set(region, wait);
      wait.timer = setTimeout(() => {
        if (!region.isConnected) return;
        const indicator = template.content.firstElementChild.cloneNode(true);
        indicator.classList.add('app-wait--region');
        indicator.querySelector('[role=status]').textContent = template.dataset.label;
        indicator.hidden = false;
        wait.indicator = indicator;
        region.append(indicator);
      }, 150);
    }
  }

  function update() {
    frame = 0;
    const template = document.querySelector('[data-app-wait-template]');
    if (!template) return;
    const controls = document.querySelectorAll(busySelector);
    hasBusyControls = controls.length > 0;
    const regions = new Set();
    for (const image of pendingImages) {
      const sheet = image.closest('[data-worksheet-sheet], .ce-sheet');
      if (sheet && visible(image)) regions.add(sheet);
    }
    const busy = Array.from(controls).filter(node => {
      if (node === nativeSource || node.closest('[data-course-media], audio, video') ||
          node.querySelector('.workspace-submitting') || !visible(node)) return false;
      const region = node.closest('[data-player-worksheet], [data-notification-preview-body]');
      if (region) regions.add(region);
      return !region;
    });
    syncRegionWaits(regions, template);
    const navigating = navigationBody && (navigationBody === document.body || !document.querySelector(readerPages));
    const inTopLayer = topLayer && busy.find(node => node.closest(topLayer));
    const source = (navigating && destination?.isConnected && destination) ||
      (nativeTimer && nativeSource?.isConnected && nativeSource) ||
      inTopLayer || busy[0];
    if (!navigating && !nativeTimer && !source) {
      clearTimeout(delay);
      delay = 0;
      if (overlay) overlay.hidden = true;
      return;
    }
    if (!delay && (!overlay || overlay.hidden)) {
      delay = setTimeout(() => {
        delay = 0;
        if (!overlay) overlay = template.content.firstElementChild.cloneNode(true);
        overlay.hidden = false;
        update();
      }, 150);
      return;
    }
    if (overlay && !overlay.hidden) {
      const layer = source && topLayer && source.closest(topLayer);
      const parent = layer || document.body;
      if (overlay.parentNode !== parent) parent.append(overlay);
      const label = overlay.querySelector('[role=status]');
      if (label.textContent !== template.dataset.label) label.textContent = template.dataset.label;
    }
  }

  function schedule() { if (!frame) frame = requestAnimationFrame(update); }

  function finishNative() {
    clearTimeout(nativeTimer);
    nativeTimer = 0;
    schedule();
  }

  function startNative(source, url) {
    if (navigationBody || url.origin !== location.origin ||
        /\.(pdf|csv|zip|mp3|mp4|wav|webm|xlsx|docx)$/i.test(url.pathname) ||
        /\/(download|file|audio|photo|stream)(\/|$)/.test(url.pathname)) return;
    clearTimeout(nativeTimer);
    nativeSource = source;
    nativeTimer = setTimeout(finishNative, 20000);
    schedule();
  }

  document.addEventListener('aelms:navigation-start', event => {
    navigationBody = document.body;
    destination = event.detail?.source;
    finishNative();
  });
  document.addEventListener('aelms:navigation-end', () => {
    navigationBody = null;
    destination = null;
    schedule();
  });
  window.addEventListener('click', event => {
    if (event.defaultPrevented || event.button !== 0 ||
        event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    const link = event.target.closest?.('a[href]');
    if (!link || link.hasAttribute('download') || (link.target && link.target !== '_self')) return;
    const url = new URL(link.href);
    if (url.hash && url.pathname === location.pathname && url.search === location.search) return;
    if (!window.NavigationPrecommitController || /\/(login|logout)(\/|$)/.test(url.pathname)) startNative(link, url);
  });
  window.addEventListener('submit', event => {
    const form = event.target, button = event.submitter;
    queueMicrotask(() => {
      const method = button?.getAttribute('formmethod') || form.method;
      const target = button?.getAttribute('formtarget') || form.target;
      if (event.defaultPrevented || method.toLowerCase() === 'dialog' || (target && target !== '_self')) return;
      startNative(form, new URL(button?.getAttribute('formaction') || form.action, location.href));
    });
  });
  window.addEventListener('pageshow', event => {
    if (!navigationBody || event.persisted) {
      nativeSource = null;
      finishNative();
    }
  });

  function trackImage(image, pending) {
    if (pendingImages.has(image) === pending) return;
    if (pending) pendingImages.add(image);
    else pendingImages.delete(image);
    schedule();
  }
  const images = window.IntersectionObserver && new IntersectionObserver(entries => {
    for (const entry of entries) {
      const image = entry.target;
      if (entry.isIntersecting) visibleImages.add(image);
      else visibleImages.delete(image);
      trackImage(image, entry.isIntersecting && image.hasAttribute('src') && !image.complete);
    }
  }, {threshold: .15});
  function observeImages(root) {
    if (!images) return;
    const candidates = root.matches?.(pageImage) ? [root] : root.querySelectorAll(pageImage);
    for (const image of candidates) {
      if (observedImages.has(image)) continue;
      observedImages.add(image);
      images.observe(image);
    }
  }
  for (const event of ['load', 'error']) {
    document.addEventListener(event, ({target}) => {
      if (pendingImages.has(target)) trackImage(target, false);
    }, true);
  }

  new MutationObserver(records => {
    for (const record of records) {
      if (record.attributeName === 'src' && visibleImages.has(record.target)) {
        trackImage(record.target, record.target.hasAttribute('src') && !record.target.complete);
      }
      for (const node of record.addedNodes) {
        if (node.nodeType === Node.ELEMENT_NODE && node !== overlay) observeImages(node);
      }
      for (const node of record.removedNodes) {
        if (node.nodeType !== Node.ELEMENT_NODE || node.isConnected) continue;
        for (const image of pendingImages) if (node.contains(image)) pendingImages.delete(image);
        if (images) {
          const removedImages = node.matches(pageImage) ? [node] : node.querySelectorAll('img');
          for (const image of removedImages) {
            if (!observedImages.delete(image)) continue;
            visibleImages.delete(image);
            images.unobserve(image);
          }
        }
      }
    }
    if (records.some(record => !overlay?.contains(record.target))) schedule();
  }).observe(document.documentElement, {
    subtree: true, childList: true, attributes: true,
    attributeFilter: ['aria-busy', 'data-recorder-state', 'hidden', 'open', 'src'],
  });
  function layoutChanged() {
    if (hasBusyControls || pendingImages.size || navigationBody || nativeTimer) schedule();
  }
  window.addEventListener('resize', layoutChanged);
  window.addEventListener('scroll', layoutChanged, {capture:true, passive:true});
  observeImages(document);
  schedule();
})();
