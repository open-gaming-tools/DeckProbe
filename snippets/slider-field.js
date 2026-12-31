// target: qam
// Widths of slider rows inside `args.scope`: label, children box and track.
// args: scope (selector), max (rows to report, default 4)
(() => {
  const scope = document.querySelector(args.scope || "body");
  if (!scope) return { error: `scope not found: ${args.scope}` };
  const sliders = Array.from(scope.querySelectorAll(".SliderControl, .SliderControlPanelGroup"));
  if (!sliders.length) return { error: "no slider in scope", scope: args.scope };
  const LABEL = '[class*="FieldLabel" i]';
  const ancestors = (el, max) => {
    const out = [];
    for (let p = el.parentElement; p && out.length < max; p = p.parentElement) out.push(p);
    return out;
  };
  const rowOf = (slider) => ancestors(slider, 8).find((row) => row.querySelector(LABEL)) || null;
  const width = (el) => (el ? Math.round(el.getBoundingClientRect().width) : null);
  const sample = (slider, row) => {
    const label = row.querySelector(LABEL);
    const rect = slider.getBoundingClientRect();
    return {
      labelText: (label?.textContent || "").trim().slice(0, 80),
      labelW: width(label),
      childrenW: width(row.querySelector('[class*="FieldChildrenInner" i], [class*="FieldChildren" i]')),
      slider: { x: Math.round(rect.x), w: Math.round(rect.width) },
      rowCls: String(row.className || "").slice(0, 160),
    };
  };
  const samples = sliders
    .slice(0, args.max || 4)
    .map((slider) => [slider, rowOf(slider)])
    .filter(([, row]) => row)
    .map(([slider, row]) => sample(slider, row));
  return { scope: args.scope, count: sliders.length, samples };
})()
