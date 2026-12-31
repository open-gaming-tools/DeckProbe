// target: sjc
// Scrolls the first row to the centre, then reports where it is after `gapMs` and twice that.
(async () => {
  const doc = SteamUIStore.WindowStore.GamepadUIMainWindowInstance.BrowserWindow.document;
  const mount = doc.getElementById(args.mount);
  if (!mount) return { error: "no-mount" };
  const el = mount.querySelector(args.row) || mount;
  const scrolls = (node) =>
    /(auto|scroll)/.test(getComputedStyle(node).overflowY || "") && node.scrollHeight > node.clientHeight;
  const parents = (node) => {
    const out = [];
    for (let cur = node; cur && cur !== doc.body; cur = cur.parentElement) out.push(cur);
    return out;
  };
  const scroller = (node) => parents(node).find(scrolls) || doc.scrollingElement || doc.documentElement;
  const box = scroller(el);
  const where = () => ({ ancScrollTop: box.scrollTop, elTop: el.getBoundingClientRect().top });
  const later = () => new Promise((done) => setTimeout(done, args.gapMs || 300));
  const before = where();
  el.scrollIntoView({ block: "center", behavior: "auto" });
  await later();
  const mid = where();
  await later();
  return { before, mid, after: where() };
})()
