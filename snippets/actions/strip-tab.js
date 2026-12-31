// target: qam
// Clicks a tab of the strip by its place, counting from the end when `args.index` is negative,
// or the tab holding the element matching `args.holding`. Answers how many tabs there are.
(() => {
  const tabs = Array.from(document.querySelectorAll("[role=tab]"));
  const held = args.holding ? document.querySelector(args.holding) : null;
  const byPlace = tabs[args.index < 0 ? tabs.length + args.index : args.index];
  const tab = args.holding ? held?.closest("[role=tab], [tabindex], button") : byPlace;
  tab?.click();
  return tab ? tabs.length : 0;
})()
