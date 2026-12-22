// target: sjc
// The fields of the object at `args.path`, plain values shown and nested ones summed up. When the
// path holds a list, the first item whose `where` field equals the given value, or the first item.
// args: path, where ("field=value"), filter (case-insensitive pattern)
(() => {
  const lookup = (path) =>
    String(path || "")
      .split(".")
      .filter(Boolean)
      .reduce((o, k) => o?.[k], globalThis);
  const found = lookup(args.path);
  if (found == null) return { path: args.path, error: "nothing at this path" };
  const pick = (list) => {
    const [field, wanted] = String(args.where || "").split("=");
    const index = field ? list.findIndex((item) => item && String(item[field]) === wanted) : 0;
    return { index, value: list[index] };
  };
  const { index, value } = Array.isArray(found) ? pick(found) : { index: null, value: found };
  if (index < 0) return { path: args.path, error: `no item with ${args.where}`, length: found.length };
  const pattern = new RegExp(args.filter || "", "i");
  const kindOf = (v) => (Array.isArray(v) ? "array" : typeof v);
  const summaries = {
    array: (v) => `[array ${v.length}]`,
    object: (v) => (v === null ? v : "[object]"),
    function: () => "[function]",
  };
  const shown = (v) => (summaries[kindOf(v)] || ((x) => x))(v);
  const read = (key) => {
    try {
      return shown(value[key]);
    } catch {
      return "[unreadable]";
    }
  };
  const keys = [];
  for (const key in value) keys.push(key);
  const wanted = keys.sort().filter((key) => pattern.test(key));
  const fields = Object.fromEntries(wanted.map((key) => [key, read(key)]));
  return { path: args.path, index, count: wanted.length, fields };
})()
