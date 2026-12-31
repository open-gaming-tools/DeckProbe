// target: sjc
// The members of the object at `args.path` and of its prototypes, each with its kind. Accessors are
// reported as such and never called.
// args: path (dotted, from the global object), filter (case-insensitive pattern)
(() => {
  const lookup = (path) =>
    String(path || "")
      .split(".")
      .filter(Boolean)
      .reduce((o, k) => o?.[k], globalThis);
  const value = lookup(args.path);
  if (value == null) return { path: args.path, error: "nothing at this path" };
  const pattern = new RegExp(args.filter || "", "i");
  const kind = (v) => {
    if (Array.isArray(v)) return "array";
    return v === null ? "null" : typeof v;
  };
  const describe = (d) => (d.get || d.set ? "accessor" : kind(d.value));
  const prototypes = () => {
    const stop = [Object.prototype, Function.prototype];
    const out = [];
    for (let o = Object(value); o && !stop.includes(o) && out.length < 10; o = Object.getPrototypeOf(o)) out.push(o);
    return out;
  };
  const members = {};
  const add = (o, key) => {
    if (!(key in members)) members[key] = describe(Object.getOwnPropertyDescriptor(o, key));
  };
  for (const o of prototypes()) {
    for (const key of Object.getOwnPropertyNames(o).filter((k) => pattern.test(k))) add(o, key);
  }
  const names = Object.keys(members).sort();
  return {
    path: args.path,
    type: typeof value,
    count: names.length,
    members: Object.fromEntries(names.map((k) => [k, members[k]])),
  };
})()
