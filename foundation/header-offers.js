// Shared hover preview. The native controls own selection and committed clicks.
const selector = '[data-rd-locale-trigger], [data-rd-theme-trigger]';
let preview;
let timer;

function surface(trigger) {
  const language = trigger.closest('details');
  const box = document.getElementById(trigger.getAttribute('aria-controls'));
  if (!box) return;
  const host = language || trigger.closest('.rd-theme-toggle');
  if (!host) return;
  return {trigger, host, box, language};
}
function open(menu) {
  return menu.language ? menu.language.open : !menu.box.hidden;
}
function show(menu, visible) {
  if (menu.language) menu.language.open = visible;
  else {
    menu.box.hidden = !visible;
    menu.host.classList.toggle('is-open', visible);
    menu.trigger.setAttribute('aria-expanded', String(visible));
  }
}
function endPreview() {
  clearTimeout(timer);
  if (preview) show(preview, false);
  preview = undefined;
}
document.addEventListener('pointerover', event => {
  if (event.pointerType !== 'mouse' || !(event.target instanceof Element)) return;
  if (preview?.host.contains(event.target)) { clearTimeout(timer); return; }
  const trigger = event.target.closest(selector);
  if (!trigger) return;
  endPreview();
  const menu = surface(trigger);
  if (!menu || open(menu)) return;
  // A panel pinned by click or keyboard stays open until explicitly dismissed.
  if ([...document.querySelectorAll(selector)].some(other => {
    const sibling = surface(other);
    return sibling && sibling.host !== menu.host && open(sibling);
  })) return;
  show(menu, true);
  preview = menu;
});
document.addEventListener('pointerout', event => {
  if (!preview || !preview.host.contains(event.target) ||
      (event.relatedTarget instanceof Node && preview.host.contains(event.relatedTarget))) return;
  clearTimeout(timer);
  timer = setTimeout(() => {
    if (preview && !preview.box.contains(document.activeElement)) endPreview();
  }, 220);
});
document.addEventListener('click', event => {
  if (!preview) return;
  if (preview.trigger.contains(event.target) && open(preview)) {
    // Cancel the native summary toggle or the existing theme toggle exactly once.
    event.preventDefault();
    event.stopPropagation();
    clearTimeout(timer);
    const menu = preview;
    preview = undefined;
    if (event.detail === 0 && !menu.language) {
      menu.box.querySelector('[aria-selected=true]')?.focus({preventScroll:true});
    }
  } else if (!preview.host.contains(event.target)) endPreview();
  else {clearTimeout(timer);preview = undefined;}
}, true);
document.addEventListener('focusin',event=>{
  if(preview && !preview.host.contains(event.target))endPreview();
});
document.addEventListener('keydown', event => {
  if (event.key !== 'Escape') return;
  if (preview) {
    const menu=preview;
    const restore=menu.host.contains(document.activeElement);
    endPreview();
    if(restore)menu.trigger.focus({preventScroll:true});
  }
});
document.addEventListener('astro:before-swap', endPreview);
window.addEventListener('pagehide', endPreview);
