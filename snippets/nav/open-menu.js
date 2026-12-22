// target: sjc
// Opens the client's main menu through the first entry point it has, and says which one.
(() => {
  const ways = [
    ["OpenMainMenu", "open-instance"],
    ["OnMainMenuButtonPressed", "open-button"],
    ["OnSteamButtonPressed", "open-steam"],
  ];
  const open = () => {
    const main = SteamUIStore?.WindowStore?.GamepadUIMainWindowInstance;
    const found = main && ways.find(([method]) => typeof main[method] === "function");
    if (!found) return "no-entrypoint";
    main[found[0]]();
    return found[1];
  };
  try {
    return open();
  } catch {
    return "err";
  }
})()
