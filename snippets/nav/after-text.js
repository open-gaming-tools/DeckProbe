// target: bp
// The centre of the element right after the focusable one holding the text `args.text` (any case),
// as JSON; null when there is none.
(() => {
  const wanted = String(args.text || "").toLowerCase();
  const matches = (node) => (node.textContent || "").trim().toLowerCase() === wanted;
  const textNode = () => {
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    for (let node = walker.nextNode(); node; node = walker.nextNode()) if (matches(node)) return node;
    return null;
  };
  const focusable = (el) => !!el.getAttribute && el.getAttribute("tabindex") !== null;
  const holder = (start) => {
    let el = start;
    for (let i = 0; i < 5 && el && !focusable(el); i++) el = el.parentElement;
    return el;
  };
  const anchor = textNode();
  if (!anchor) return null;
  const next = holder(anchor.parentElement)?.nextElementSibling;
  if (!next) return null;
  const r = next.getBoundingClientRect();
  return JSON.stringify({ x: Math.round(r.x + r.width / 2), y: Math.round(r.y + r.height / 2) });
})()
