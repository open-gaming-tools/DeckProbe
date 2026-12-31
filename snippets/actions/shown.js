// target: qam
// Whether the last element matching `args.selector` is on screen: its box has a width.
(() => {
  const found = Array.from(document.querySelectorAll(args.selector)).pop();
  return Boolean(found) && found.getBoundingClientRect().width > 0;
})()
