// target: sjc
// Every `[data-tab-id]` tab on the main window and the app ids drawn under each one.
(() => {
  const win = SteamUIStore?.WindowStore?.GamepadUIMainWindowInstance?.BrowserWindow || window;
  const doc = win.document;
  const appsUnder = (tab) => {
    const panel = tab.closest(".Panel") || tab;
    const ids = Array.from(panel.querySelectorAll("[data-appid], [data-app-id]"))
      .slice(0, 2000)
      .map((el) => Number(el.getAttribute("data-appid") || el.getAttribute("data-app-id")));
    return Array.from(new Set(ids)).filter(Boolean);
  };
  return Array.from(doc.querySelectorAll("[data-tab-id]")).map((tab) => ({
    id: tab.getAttribute("data-tab-id") || "",
    name: (tab.innerText || "").trim() || tab.getAttribute("aria-label") || "",
    apps: appsUnder(tab),
  }));
})()
