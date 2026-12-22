// target: sjc
// With `args.action` "start", registers a callback on `args.path` (a `RegisterFor...` method) that
// keeps the latest payload; with "collect", returns that payload, unregisters and cleans up.
(() => {
  const slot = "__deckprobe_event";
  const unregister = (kept) => {
    try {
      kept?.registration?.unregister?.();
    } catch {}
  };
  const collect = () => {
    const kept = globalThis[slot];
    unregister(kept);
    delete globalThis[slot];
    const payload = kept?.payload;
    return { path: args.path, fired: payload !== undefined, event: kept ? payload : null };
  };
  const plain = (v) => (v && typeof v === "object" ? "[object]" : v);
  const flat = (e) =>
    e && typeof e === "object" ? Object.fromEntries(Object.keys(e).map((k) => [k, plain(e[k])])) : { value: e };
  const start = () => {
    const parts = String(args.path || "").split(".").filter(Boolean);
    const owner = parts.slice(0, -1).reduce((o, k) => o?.[k], globalThis);
    const method = parts[parts.length - 1];
    if (typeof owner?.[method] !== "function") return { path: args.path, error: "not a function" };
    const kept = { payload: undefined };
    kept.registration = owner[method]((e) => {
      kept.payload = flat(e);
    });
    globalThis[slot] = kept;
    return { path: args.path, started: true };
  };
  return args.action === "collect" ? collect() : start();
})()
