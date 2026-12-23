// The shared context's mark: whether a host's global `args.global` is there, when the context
// began, its clock now, and the latest start of a fetch whose address begins with `args.resource`.
(() => {
  const prefix = String(args.resource || "");
  const starts = performance
    .getEntriesByType("resource")
    .filter((e) => prefix && e.name.startsWith(prefix))
    .map((e) => e.startTime);
  return {
    global: Boolean(args.global) && typeof globalThis[args.global] !== "undefined",
    origin: performance.timeOrigin,
    now: performance.now(),
    latestFetch: Math.max(-1, ...starts),
  };
})()
