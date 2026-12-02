/* Redimo Studio navigation for ordinary HTML links, including offline guides. */
(() => {
  const selector = 'a';
  const originals = new WeakMap();
  function prepare(link) {
    if (!(link instanceof HTMLAnchorElement)) return;
    const saved = originals.get(link);
    if (saved) {
      for (const [name, value] of Object.entries(saved)) {
        if (value === null) link.removeAttribute(name);
        else link.setAttribute(name, value);
      }
      originals.delete(link);
    }
    if (!link.hasAttribute('href') || link.hasAttribute('download') ||
        link.closest('[data-rd-navigation="managed"]')) return;
    let url;
    try { url = new URL(link.href); } catch { return; }
    const localFile = url.protocol === 'file:' && location.protocol === 'file:';
    if (!localFile && !['https:', 'http:'].includes(url.protocol)) return;
    originals.set(link, {target: link.getAttribute('target'), rel: link.getAttribute('rel')});
    if (localFile) {
      link.removeAttribute('target');
      return;
    }
    if (url.origin === location.origin) {
      link.removeAttribute('target');
    } else {
      link.target = '_blank';
      link.relList.remove('opener');
      link.relList.add('noopener');
    }
  }
  function scan(node) {
    if (node.matches?.(selector)) prepare(node);
    node.querySelectorAll?.(selector).forEach(prepare);
  }
  scan(document);
  new MutationObserver(records => {
    for (const record of records) {
      if (record.type === 'attributes') scan(record.target);
      else record.addedNodes.forEach(scan);
    }
  }).observe(document.documentElement, {
    subtree: true, childList: true, attributes: true,
    attributeFilter: ['href', 'download', 'data-rd-navigation']
  });
})();
