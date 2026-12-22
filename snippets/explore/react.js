// target: sjc
// The React components above the first element matching `args.selector`: name, key and prop names.
// args: selector, depth (default 25)
(() => {
  const main = globalThis.SteamUIStore?.WindowStore?.GamepadUIMainWindowInstance?.BrowserWindow?.document;
  const el = document.querySelector(args.selector) || main?.querySelector(args.selector);
  if (!el) return { selector: args.selector, error: "no element matches" };
  // React keeps its record of a DOM node on the node itself, and that record points back to it.
  const node = Object.keys(el)
    .map((k) => el[k])
    .find((v) => v?.stateNode === el);
  if (!node) return { selector: args.selector, error: "the element has no React node" };
  const nameOf = (type) => {
    if (typeof type === "string") return type;
    return type.displayName || type.name || type.render?.displayName || type.render?.name || type.type?.name || "(anonymous)";
  };
  const propNames = (props) => (props && typeof props === "object" ? Object.keys(props).sort() : []);
  const describe = (n) => ({
    name: nameOf(n.type),
    kind: typeof n.type === "string" ? "element" : "component",
    key: n.key ?? null,
    props: propNames(n.memoizedProps),
  });
  const ancestry = (start, depth) => {
    const out = [];
    for (let n = start; n && out.length < depth; n = n.return) out.push(n);
    return out;
  };
  const chain = ancestry(node, args.depth || 25)
    .filter((n) => n.type)
    .map(describe);
  return { selector: args.selector, count: chain.length, chain };
})()
