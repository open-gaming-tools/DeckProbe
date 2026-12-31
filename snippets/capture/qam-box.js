// target: qam
// The box of the Quick Access panel on screen: the client's own panel first, then the element
// `args.scope` names, widened to parents that are not much wider.
(() => {
  const known = [
    '[id^="quickaccess_content_"]',
    '[class*="quickaccessmenu_PanelOuterNav"]',
    '[class*="QuickAccess"][class*="Panel"]',
    "#QuickAccess-Menu",
    "#QuickAccess-NA",
  ];
  // The menu keeps the content of every tab, so a match can be one that is not on screen.
  const onScreen = (el) => el.getBoundingClientRect().width > 50;
  const first = (selector) => Array.from(document.querySelectorAll(selector)).find(onScreen);
  const byClass = () =>
    Array.from(document.querySelectorAll("[class]")).find((c) => /quickaccess/i.test(String(c.className)));
  const panel = () => [...known, args.scope].map(first).find(Boolean) || byClass();
  const parentBoxes = (el) => {
    const out = [];
    for (let p = el.parentElement; p && out.length < 4; p = p.parentElement) out.push(p.getBoundingClientRect());
    return out;
  };
  const shown = (r) => r.width > 0 && r.height > 0;
  const widened = (el) => {
    let box = el.getBoundingClientRect();
    for (const r of parentBoxes(el).filter(shown)) {
      if (r.width > box.width * 1.15) break;
      box = r;
    }
    return box;
  };
  const el = panel();
  if (!el) return null;
  const box = widened(el);
  return {
    x: Math.max(0, Math.floor(box.left)),
    y: Math.max(0, Math.floor(box.top)),
    width: Math.max(1, Math.ceil(box.width)),
    height: Math.max(1, Math.ceil(box.height)),
    scale: 1,
  };
})()
