// target: bp
// Focuses the last element matching `args.selector`, so a key sent next reaches it; says whether
// there was one.
(() => {
  const found = Array.from(document.querySelectorAll(args.selector)).pop();
  found?.focus();
  return Boolean(found);
})()
