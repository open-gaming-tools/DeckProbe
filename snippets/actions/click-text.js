// target: bp
// Clicks the focusable around the innermost element whose whole text is one of `args.texts`,
// inside `args.within` when given; a section already open is left open. Says whether it found one.
(() => {
  const want = (args.texts || []).map((t) => String(t).trim());
  const root = args.within ? document.querySelector(args.within) : document;
  const whole = (e) => e.textContent.trim();
  const leaf = (e) => want.includes(whole(e)) && !Array.from(e.children).some((c) => whole(c) === whole(e));
  const found = root && Array.from(root.querySelectorAll("*")).find(leaf);
  const it = found?.closest("button, [role=button], [role=tab], [role=radio], .Focusable, [tabindex]");
  if (it && it.getAttribute("aria-expanded") !== "true") setTimeout(() => it.click(), 0);
  return Boolean(it);
})()
