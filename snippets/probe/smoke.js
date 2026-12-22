// target: sjc
// Pass or fail: the mount is there with rows and cards, and before the element `args.before` names,
// when one is set.
(() => {
  const doc = SteamUIStore.WindowStore.GamepadUIMainWindowInstance.BrowserWindow.document;
  const mount = doc.getElementById(args.mount);
  const viewport = doc.querySelector(args.viewport);
  const within = (sel) => (mount ? mount.querySelectorAll(sel).length : 0);
  const inOrder = (list, first, second) => {
    const i = list.indexOf(first);
    const j = list.indexOf(second);
    return i > -1 && j > -1 && i < j;
  };
  const outOfOrder = () => {
    const before = args.before ? doc.querySelector(args.before) : null;
    if (!mount || !viewport || !before) return false;
    return !inOrder(Array.from(viewport.children), mount, before);
  };
  const rows = within(args.row);
  const cards = within(args.card);
  const checks = [
    [!mount, "mount-missing"],
    [!viewport, "viewport-missing"],
    [outOfOrder(), "mount-not-before"],
    [rows === 0, "no-rows"],
    [cards === 0, "no-cards"],
  ];
  const failures = checks.filter(([failed]) => failed).map(([, name]) => name);
  return {
    pass: failures.length === 0,
    failures,
    rowCount: rows,
    cardCount: cards,
    focusedCards: within(`${args.card}.${args.focus}`),
  };
})()
