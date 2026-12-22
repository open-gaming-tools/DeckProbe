// target: mainmenu
// Clicks the topmost visible button of the main menu, Home in every language.
(() => {
  const selector = 'button, [role="button"], .Focusable, [tabindex]:not([tabindex="-1"])';
  const big = (r) => r.width >= 40 && r.height >= 20;
  const visible = (cs) => cs.visibility !== "hidden" && cs.display !== "none" && cs.opacity !== "0";
  const usable = (el) => {
    try {
      return big(el.getBoundingClientRect()) && visible(getComputedStyle(el));
    } catch {
      return false;
    }
  };
  const top = (el) => el.getBoundingClientRect().top;
  const candidates = Array.from(document.querySelectorAll(selector)).filter(usable);
  if (!candidates.length) return "empty";
  candidates.sort((a, b) => top(a) - top(b));
  candidates[0].click();
  return "clicked";
})()
