// target: sjc
// Box and chosen computed styles of the elements matching `args.selector` on the main window.
// args: selector, props (comma-separated), limit (default 20), chain (ancestor levels, default 0)
(() => {
  const win = SteamUIStore.WindowStore.GamepadUIMainWindowInstance.BrowserWindow;
  const props = String(args.props || "transform,transformOrigin,objectPosition,opacity,animationName")
    .split(",")
    .map((p) => p.trim())
    .filter(Boolean);
  const round = (n) => Math.round(n * 100) / 100;
  const snap = (el) => {
    const cs = win.getComputedStyle(el);
    const r = el.getBoundingClientRect();
    const out = {
      tag: el.tagName.toLowerCase(),
      cls: String(el.className || "").slice(0, 80),
      top: round(r.top),
      left: round(r.left),
      width: round(r.width),
      height: round(r.height),
    };
    for (const p of props) out[p] = cs[p];
    return out;
  };
  const ancestors = (el) => {
    const out = [];
    for (let p = el.parentElement; p && out.length < args.chain; p = p.parentElement) out.push(snap(p));
    return out;
  };
  const entry = (el, i) => (args.chain ? { i, ...snap(el), ancestors: ancestors(el) } : { i, ...snap(el) });
  const found = Array.from(win.document.querySelectorAll(args.selector)).slice(0, args.limit || 20);
  const elements = found.map(entry);
  return { selector: args.selector, count: elements.length, elements };
})()
