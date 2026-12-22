// target: qam
// Theme variables on the root element, and the colours of the elements in `args.selectors`.
// args: selectors (comma-separated), vars (comma-separated custom property names)
(() => {
  const list = (text) =>
    String(text || "")
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);
  const colours = (el) => (el ? { bg: getComputedStyle(el).backgroundColor, color: getComputedStyle(el).color } : null);
  const root = getComputedStyle(document.documentElement);
  return {
    selectors: Object.fromEntries(list(args.selectors).map((sel) => [sel, colours(document.querySelector(sel))])),
    vars: Object.fromEntries(
      list(args.vars)
        .map((name) => [name, root.getPropertyValue(name).trim()])
        .filter(([, value]) => value),
    ),
    panelBackgrounds: Array.from(document.querySelectorAll("div"))
      .slice(0, 80)
      .map((el) => getComputedStyle(el).backgroundColor)
      .filter((c) => c && c !== "rgba(0, 0, 0, 0)")
      .slice(0, 8),
  };
})()
