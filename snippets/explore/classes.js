// target: bp
// Class names used in the document's stylesheets, with how many rules name each one.
// args: pattern (case-insensitive), limit (default 500)
(() => {
  const pattern = args.pattern ? new RegExp(args.pattern, "i") : null;
  const counts = new Map();
  const wanted = (name) => !pattern || pattern.test(name);
  const count = (name) => counts.set(name, (counts.get(name) || 0) + 1);
  const namesIn = (rule) =>
    Array.from(String(rule.selectorText || "").matchAll(/\.(-?[_a-zA-Z][\w-]*)/g), (m) => m[1]);
  const visit = (rules) => {
    for (const rule of rules) {
      if (rule.cssRules) visit(rule.cssRules);
      namesIn(rule).filter(wanted).forEach(count);
    }
  };
  const readable = (sheet) => {
    try {
      visit(sheet.cssRules);
      return true;
    } catch {
      return false;
    }
  };
  const unreadable = Array.from(document.styleSheets).filter((sheet) => !readable(sheet)).length;
  const names = Array.from(counts.keys()).sort();
  const limit = args.limit || 500;
  return {
    sheets: document.styleSheets.length,
    unreadableSheets: unreadable,
    count: names.length,
    truncated: names.length > limit,
    classes: Object.fromEntries(names.slice(0, limit).map((n) => [n, counts.get(n)])),
  };
})()
