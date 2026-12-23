// target: qam
// Whether the last element matching `args.selector` has a size: a tab kept mounted while hidden
// still matches, but only the one on screen has a box.
(() => {
  const found = Array.from(document.querySelectorAll(args.selector)).pop();
  return Boolean(found) && found.getBoundingClientRect().width > 0;
})()
