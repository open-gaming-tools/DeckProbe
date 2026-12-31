// target: sjc
// Where the project's mount sits among the viewport's children, and whether it comes before the
// element `args.before` names, when one is set.
(() => {
  const doc = SteamUIStore.WindowStore.GamepadUIMainWindowInstance.BrowserWindow.document;
  const mount = doc.getElementById(args.mount);
  const viewport = doc.querySelector(args.viewport);
  if (!mount || !viewport) return { hasMount: !!mount, hasViewport: !!viewport };
  const children = Array.from(viewport.children);
  const mountIdx = children.indexOf(mount);
  const order = () => {
    const before = args.before ? doc.querySelector(args.before) : null;
    if (!before) return { beforeIdx: -1, mountBefore: null };
    const beforeIdx = children.indexOf(before);
    return { beforeIdx, mountBefore: mountIdx > -1 && beforeIdx > -1 && mountIdx < beforeIdx };
  };
  return {
    hasMount: true,
    hasViewport: true,
    mountParentClass: mount.parentElement?.className ?? null,
    mountIdx,
    ...order(),
    viewportChildren: children.map((c) => c.className),
  };
})()
