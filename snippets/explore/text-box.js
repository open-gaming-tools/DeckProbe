// target: bp
// The box of the first visible element, top to bottom, whose whole text is `args.text` (any case).
(() => {
  const wanted = String(args.text || "").trim().toLowerCase();
  const leaves = Array.from(document.querySelectorAll("*"))
    .filter((e) => e.children.length === 0 && (e.textContent || "").trim().toLowerCase() === wanted)
    .sort((a, b) => a.getBoundingClientRect().top - b.getBoundingClientRect().top);
  for (let el = leaves[0], i = 0; el && i < 6; el = el.parentElement, i++) {
    const r = el.getBoundingClientRect();
    if (r.width > 20) return { x: r.x, y: r.y, w: r.width, h: r.height };
  }
  return null;
})()
