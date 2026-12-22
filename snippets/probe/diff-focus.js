// target: sjc
// Layout of the mount, the viewport and the first row before and after the first card takes focus.
// It moves focus and adds the focus class to that card.
(async () => {
  const doc = SteamUIStore.WindowStore.GamepadUIMainWindowInstance.BrowserWindow.document;
  const mount = doc.getElementById(args.mount);
  const viewport = doc.querySelector(args.viewport);
  if (!mount) return { error: "no-mount" };
  const snap = (el) => {
    const r = el.getBoundingClientRect();
    const cs = getComputedStyle(el);
    return {
      tag: el.tagName,
      id: el.id || null,
      cls: el.className || null,
      rect: { top: r.top, left: r.left, width: r.width, height: r.height },
      transform: cs.transform || null,
      overflowY: cs.overflowY || null,
      scrollTop: el.scrollTop || 0,
    };
  };
  const firstTen = (list) => Array.from(list).slice(0, 10).map(snap);
  const ancestors = () => {
    const chain = [];
    for (let cur = mount; cur && chain.length < 30; cur = cur.parentElement) chain.push(snap(cur));
    return chain;
  };
  const sample = () => {
    const first = mount.querySelector(args.row);
    const parts = [
      ["mount", mount, snap],
      ["viewport", viewport, snap],
      ["mountParent", mount.parentElement, snap],
      ["viewportChildren", viewport, (el) => firstTen(el.children)],
      ["firstRow", first, snap],
      ["firstRowCards", first, (el) => firstTen(el.querySelectorAll(args.card))],
    ];
    const out = parts.filter(([, el]) => el).map(([name, el, read]) => ({ name, v: read(el) }));
    out.push({ name: "ancestors", v: ancestors() });
    return out;
  };
  const before = sample();
  const card = mount.querySelector(args.card);
  if (card) {
    card.focus();
    card.classList.add(args.focus);
  }
  await new Promise((done) => setTimeout(done, 200));
  return { before, after: sample() };
})()
