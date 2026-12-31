// target: sjc
// Layout and scroll facts for the mount and up to 20 of its ancestors.
(() => {
  const doc = SteamUIStore.WindowStore.GamepadUIMainWindowInstance.BrowserWindow.document;
  const mount = doc.getElementById(args.mount);
  if (!mount) return { error: "no-mount" };
  const orNull = (v) => v || null;
  const orZero = (v) => v || 0;
  const describe = (el) => {
    const cs = getComputedStyle(el);
    return {
      tag: el.tagName,
      id: orNull(el.id),
      cls: orNull(el.className),
      rect: el.getBoundingClientRect().toJSON(),
      transform: orNull(cs.transform),
      position: orNull(cs.position),
      overflowY: orNull(cs.overflowY),
      overflowX: orNull(cs.overflowX),
      willChange: orNull(cs.willChange),
      contain: orNull(cs.contain),
      scrollTop: orZero(el.scrollTop),
      scrollHeight: orZero(el.scrollHeight),
      clientHeight: orZero(el.clientHeight),
    };
  };
  const out = [];
  for (let cur = mount; cur && cur !== doc && out.length < 20; cur = cur.parentElement) out.push(describe(cur));
  out.push({ docElement: describe(doc.documentElement) });
  out.push({ body: describe(doc.body) });
  return out;
})()
