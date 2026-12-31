// target: bp
// Clicks the first element matching `args.selector` (tabs, buttons and radios by default), inside
// the last `args.within` when given, whose text is one of `args.labels` in any case.
(() => {
  const want = (args.labels || []).map((t) => String(t).trim().toLowerCase());
  const root = args.within ? Array.from(document.querySelectorAll(args.within)).pop() : document;
  const selector = args.selector || "[role=tab], button, [role=radio]";
  const text = (e) => (e.innerText || e.textContent || "").trim().toLowerCase();
  const it = root && Array.from(root.querySelectorAll(selector)).find((e) => want.includes(text(e)));
  if (it) setTimeout(() => it.click(), 0);
  return Boolean(it);
})()
