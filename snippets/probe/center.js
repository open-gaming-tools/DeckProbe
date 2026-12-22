// target: sjc
// Scrolls the first row to the centre and reports its scroll container before and after.
(() => {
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
  const before = {
    ancTag: box.tagName,
    ancClass: box.className,
    ancScrollTop: box.scrollTop,
    ancScrollHeight: box.scrollHeight,
    ancClientHeight: box.clientHeight,
    elRect: el.getBoundingClientRect().toJSON(),
  };
  el.scrollIntoView({ block: "center", behavior: "auto" });
  return { before, after: { ancScrollTop: box.scrollTop, elRect: el.getBoundingClientRect().toJSON() } };
})()
