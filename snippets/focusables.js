// target: sjc
// Every card-sized focusable panel on the main window, with its focus pseudo-element style.
(() => {
  const win = SteamUIStore.WindowStore.GamepadUIMainWindowInstance.BrowserWindow;
  const out = [];
  for (const el of win.document.querySelectorAll("div.Panel.Focusable")) {
    const r = el.getBoundingClientRect();
    if (r.width < 120 || r.height < 150) continue;
    const after = getComputedStyle(el, "::after");
    out.push({
      cls: el.className,
      rect: { w: r.width, h: r.height, top: r.top, left: r.left },
      pseudoAfter: { bg: after.backgroundImage || after.background, opacity: after.opacity, anim: after.animationName },
    });
  }
  return out.slice(0, 40);
})()
