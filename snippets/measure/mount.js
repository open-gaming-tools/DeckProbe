// target: bp
// Goes through the routes in `args.nav`, then reports how long `args.mount` took to appear, the
// longest gap over ten frames, the counts of `args.groups`, `args.cards` and `args.featured`, and the heap.
(async () => {
  const later = (ms) => new Promise((done) => setTimeout(done, ms));
  const count = (sel) => (sel ? document.querySelectorAll(sel).length : 0);
  const go = async () => {
    if (typeof Router === "undefined" || !Router?.Navigate) return;
    for (const route of args.nav) {
      Router.Navigate(route);
      await later(400);
    }
  };
  const appeared = async () => {
    const deadline = Date.now() + 8000;
    while (Date.now() < deadline && !document.querySelector(args.mount)) await later(80);
  };
  const longestGap = () =>
    new Promise((done) => {
      let gap = 0;
      let last = performance.now();
      let frames = 0;
      const tick = (t) => {
        gap = Math.max(gap, t - last);
        last = t;
        frames += 1;
        return frames < 10 ? requestAnimationFrame(tick) : done(gap);
      };
      requestAnimationFrame(tick);
    });
  const start = performance.now();
  await go().catch(() => {});
  await appeared();
  const mountMs = +(performance.now() - start).toFixed(1);
  const gap = await longestGap();
  const mem = performance.memory;
  return {
    mountMs,
    groups: count(args.groups),
    cards: count(args.cards),
    featured: count(args.featured),
    maxFrameGapMs: +gap.toFixed(1),
    usedJSHeapMB: mem ? +(mem.usedJSHeapSize / 1048576).toFixed(2) : null,
  };
})()
